"""Verrouillage du workflow CI de build llama.cpp patché (ticket #215).

Le build tourne sur GitHub Actions (ubuntu-24.04), pas sur la carte : ces tests
structurels vérifient le pin amont, l'ordre des patches, les options CMake,
le layout de l'archive et l'absence de secret en dur. Stdlib uniquement : la CI
n'installe ni pyyaml ni ansible (cf. tests/_helpers.py).
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import RACINE, _lire

WORKFLOW = RACINE / ".github/workflows/build-llama-patched.yml"
README_PATCHES = RACINE / "roles/bc250_node/files/patches/README.md"
COMMIT_PINNE = "a08d6ab729313aececdd998b2c803edce9600b87"
#: Base historique de la v3 (release précédente, avant le pin v4).
COMMIT_V3 = "ca717f3052fc52acb9c0849df901ced6dab34150"
VERSION_V4 = "patched-a08d6ab7-v4"
VERSION_V3 = "patched-ca717f3-v3"
SHA256_PIN_V4 = "ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2"
SHA256_PIN_V3 = "a2d51e71a7e310cfb3d8deda2f79dcbea5c7651585329750a1c8ddf8449232ff"
PATCH_V2 = "bc250-vulkan-opt-v2.patch"
PATCH_FA = "fa-fix.patch"
PATCH_LOYAL_PULI = "loyal-puli-hadamard.patch"
#: Ticket #226, archivé par #284 : quatrième patch, appliqué après les trois autres.
PATCH_RMS_NORM = "rms-norm-wg1024.patch"
ARCHIVE = "llama-${VERSION}-bin-ubuntu-vulkan-x64.tar.gz"


def _blocs_run(texte: str) -> list[str]:
    """Extraire le corps des `run: |` du workflow (sans dépendance YAML)."""
    lignes = texte.splitlines()
    blocs: list[str] = []
    i = 0
    while i < len(lignes):
        m = re.match(r"^(\s*)run: \|[-+]?\s*$", lignes[i])
        if not m:
            i += 1
            continue
        indent = len(m.group(1))
        corps: list[str] = []
        i += 1
        while i < len(lignes):
            ligne = lignes[i]
            if ligne.strip() and len(ligne) - len(ligne.lstrip()) <= indent:
                break
            corps.append(ligne)
            i += 1
        blocs.append("\n".join(corps))
    return blocs


class WorkflowBuildLlamaPatche(unittest.TestCase):
    """Structure du workflow `.github/workflows/build-llama-patched.yml`."""

    def setUp(self) -> None:
        self.assertTrue(WORKFLOW.is_file(), f"{WORKFLOW} absent")
        self.texte = _lire(WORKFLOW)
        self.blocs = _blocs_run(self.texte)

    def test_declencher_manuel_avec_input_version(self):
        self.assertIn("workflow_dispatch:", self.texte)
        self.assertIn("type: string", self.texte)
        # Ticket #368 : le défaut du workflow est la v4 (quatre patches rebasés
        # sur a08d6ab7), construite par le run 52114222397 (succès) et épinglée
        # dans 00_core.yml : défaut du workflow et pin courant coïncident.
        self.assertIn(f'default: "{VERSION_V4}"', self.texte)
        self.assertNotIn('default: "patched-ca717f3-v1"', self.texte)
        self.assertNotIn('default: "patched-ca717f3-v3"', self.texte)
        defauts = _lire(RACINE / "roles/bc250_node/defaults/main/00_core.yml")
        version = re.search(r'^bc250_llama_version:\s*"([^"]+)"', defauts, re.MULTILINE)
        self.assertIsNotNone(version, "bc250_llama_version absent des defaults")
        self.assertEqual(version.group(1), VERSION_V4)
        self.assertIn(f'bc250_llama_sha256: "{SHA256_PIN_V4}"', defauts)
        self.assertNotIn(f'bc250_llama_version: "{VERSION_V3}"', defauts)
        self.assertNotIn(f'bc250_llama_sha256: "{SHA256_PIN_V3}"', defauts)
        self.assertIn(f'default: "{version.group(1)}"', self.texte)
        self.assertRegex(self.texte, re.compile(r"^\s+version:\s*$", re.MULTILINE))
        self.assertIn("runs-on: ubuntu-24.04", self.texte)
        self.assertIn("permissions:", self.texte)
        self.assertIn("contents: write", self.texte)

    def test_commit_amont_pinned_et_checkout_dedie(self):
        self.assertIn("repository: ggml-org/llama.cpp", self.texte)
        self.assertIn(f"ref: {COMMIT_PINNE}", self.texte)
        # La v4 épingle a08d6ab7 exactement, pas l'ancienne base v3 ni master.
        self.assertNotIn(f"ref: {COMMIT_V3}", self.texte)
        self.assertNotIn("ref: master", self.texte)
        self.assertIn("path: llama.cpp", self.texte)
        self.assertIn("fetch-depth: 1", self.texte)
        self.assertIn("persist-credentials: false", self.texte)
        # Les patches viennent du checkout du dépôt courant (avant le second checkout).
        self.assertIn("actions/checkout@v4", self.texte)

    def test_patches_appliques_dans_l_ordre_v2_fa_fix_loyal_puli_rms(self):
        applications = [
            ligne.strip()
            for ligne in self.texte.splitlines()
            if "git -C llama.cpp apply" in ligne
        ]
        self.assertEqual(len(applications), 4, msg=applications)
        self.assertIn(PATCH_V2, applications[0])
        self.assertIn(PATCH_FA, applications[1])
        self.assertIn(PATCH_LOYAL_PULI, applications[2])
        # Ticket #284 : rms-norm-wg1024 (ticket #226) s'applique APRÈS les trois.
        self.assertIn(PATCH_RMS_NORM, applications[3])
        for ligne in applications:
            self.assertIn("$GITHUB_WORKSPACE/roles/bc250_node/files/patches/", ligne)
        # set -e garantit l'échec du job si l'un des quatre patches ne s'applique pas.
        self.assertTrue(all("set -euo pipefail" in bloc for bloc in self.blocs))

    def test_options_cmake_et_cibles_de_build(self):
        self.assertTrue(self.blocs, "aucun bloc run: | trouvé")
        configure = next(b for b in self.blocs if "cmake -S llama.cpp" in b)
        for option in (
            "-G Ninja",
            "-DGGML_VULKAN=ON",
            "-DGGML_NATIVE=OFF",
            "-DCMAKE_INSTALL_RPATH='$ORIGIN'",
            "-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON",
            "-DLLAMA_CURL=OFF",
            "-DLLAMA_BUILD_TESTS=ON",
            "-DLLAMA_BUILD_EXAMPLES=ON",
            "-DLLAMA_BUILD_UI=OFF",
            "-DLLAMA_USE_PREBUILT_UI=OFF",
        ):
            self.assertIn(option, configure, msg=option)
        compilation = next(b for b in self.blocs if "cmake --build llama.cpp/build" in b)
        for cible in ("llama-server", "llama-cli", "llama-bench", "test-backend-ops"):
            self.assertIn(cible, compilation, msg=cible)
        self.assertIn("-j 2", compilation)
        self.assertIn("glslc --version", self.texte)
        self.assertIn("cmake --version", self.texte)

    def test_archive_top_level_et_verifications(self):
        self.assertIn(ARCHIVE, self.texte)
        self.assertIn("cp -a llama.cpp/build/bin/.", self.texte)
        self.assertIn("tar -C package -czf", self.texte)
        self.assertIn('sha256sum "$ARCHIVE" > SHA256SUMS.txt', self.texte)
        self.assertIn("lib(ggml|llama)", self.texte)
        self.assertIn("ldd ./llama-server", self.texte)
        self.assertIn("$GITHUB_STEP_SUMMARY", self.texte)
        # Le top-level doit être llama-<version>/, attendu par tasks/inference.yml.
        self.assertIn('DIR="package/llama-${VERSION}"', self.texte)
        self.assertIn('tar -tzf "$ARCHIVE" | grep -Fx "llama-${VERSION}/$binaire"', self.texte)

    def test_validation_de_version_avant_tout_build(self):
        validation = next(b for b in self.blocs if "VERSION" in b and "=~" in b)
        self.assertIn(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", validation)
        self.assertIn("::error::", validation)
        self.assertIn("exit 1", validation)
        # Le garde-fou est le premier step du job.
        self.assertIn("Validation de l'input version", self.texte)
        self.assertLess(
            self.texte.index("Validation de l'input version"),
            self.texte.index("Checkout du dépôt bc250-ansible"),
        )

    def test_release_par_gh_token_sans_secret_en_dur(self):
        self.assertIn("GH_TOKEN: ${{ github.token }}", self.texte)
        self.assertIn("gh release view", self.texte)
        self.assertIn("gh release upload", self.texte)
        self.assertIn("--clobber", self.texte)
        self.assertIn("gh release create", self.texte)
        self.assertIn("gh api --silent", self.texte)
        self.assertIn('repos/${GITHUB_REPOSITORY}/git/ref/tags/${VERSION}', self.texte)
        self.assertIn("--verify-tag", self.texte)
        publication = next(b for b in self.blocs if "gh release create" in b)
        self.assertEqual(publication.count("gh release create"), 2, msg=publication)
        self.assertEqual(publication.count("--verify-tag"), 1, msg=publication)
        self.assertIn("SHA256SUMS.txt", self.texte)
        # Les notes de release nomment le commit amont v4 et les quatre
        # patches appliqués (dont rms-norm-wg1024, ticket #226/#284).
        self.assertIn(COMMIT_PINNE, publication)
        self.assertIn("rebasés v4, ticket #368", publication)
        for patch in (PATCH_V2, PATCH_FA, PATCH_LOYAL_PULI, PATCH_RMS_NORM):
            self.assertIn(patch, publication, msg=patch)
        self.assertNotIn("secrets.", self.texte)
        # Toute interpolation ${{ }} doit passer par env:, jamais dans un run:.
        for bloc in self.blocs:
            self.assertNotIn("${{", bloc, msg="interpolation non sûre dans un bloc run:")
            self.assertIn("set -euo pipefail", bloc, msg="set -euo pipefail absent")


class DocumentationWorkflow(unittest.TestCase):
    """Le README des patches documente la CI, la release publiée et le reste à faire carte."""

    def test_readme_decrit_le_workflow_et_la_release_publiee(self):
        readme = _lire(README_PATCHES)
        for fragment in (
            "Build CI and release (ticket #215)",
            "build-llama-patched.yml",
            "workflow_dispatch",
            COMMIT_PINNE[:7],
            COMMIT_PINNE,
            VERSION_V4,
            "llama-<version>-bin-ubuntu-vulkan-x64.tar.gz",
            "SHA256SUMS.txt",
            "-DCMAKE_INSTALL_RPATH='$ORIGIN'",
            "-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON",
            "--verify-tag",
            "bc250_llama_version",
            "bc250_llama_url",
            "bc250_llama_sha256",
            "BLOQUÉ",
            # Phase 2 : releases réellement publiées (v1 run 51163015822, puis
            # v2 run 51315571395) et consommées.
            "patched-ca717f3-v1",
            "51163015822",
            "15 546 311",
            "50ddd7525e66f2bff479ab3650b9f9448e8cf95f6fe87bc83594ad47359b353c",
            "patched-ca717f3-v2",
            "51315571395",
            "15 546 332",
            "7c48912b8ca86a2804d80fc8d3f525abb34d79522f20c6c47005f0b9e79a05df",
            PATCH_LOYAL_PULI,
            # Ticket #284 : quatrième patch archivé, ordre ; rebasé #368 sur
            # a08d6ab7 (nouveaux SHA/tailles des 4 patches).
            PATCH_RMS_NORM,
            "17fe39d4d229bc623d913d79b14fbf9361552c4e7ac178f7918126774a9ce06b",
            "28 632",
            "a198d5a9b381fe6c740d6a096eb458a20602d16ba424443089d97e00ca3b2806",
            "2378b6d10a033ac017e4583896baff18429c1dc7f1f552e1cf0ca8de28f40d05",
            "7 314",
            "3e0a600964a39e9d546b0c0fe20e3c6013e5a5afbf11a9a59561a64299c5c0da",
            "3 572",
            "docs/bc250/issue-368-rebase-v4.md",
            # Release v3 (run 51963427851) construite, vérifiée et épinglée.
            "patched-ca717f3-v3",
            "51963427851",
            "15 547 999",
            "a2d51e71a7e310cfb3d8deda2f79dcbea5c7651585329750a1c8ddf8449232ff",
            "llama-patched-ca717f3-v3-bin-ubuntu-vulkan-x64.tar.gz",
            "bc250-vulkan-opt-v2.patch` → `fa-fix.patch` → `loyal-puli-hadamard.patch` →\n`rms-norm-wg1024.patch`",
            # Release v4 (ticket #368, phase 2, run 52114222397) : asset,
            # taille, SHA256, URL vérifiés et épinglés comme pin courant.
            "52114222397",
            "15 642 988",
            "ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2",
            "llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz",
            (
                "https://github.com/atostivint/bc250-ansible/releases/download/"
                "patched-a08d6ab7-v4/llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz"
            ),
        ):
            self.assertIn(fragment, readme, msg=fragment)
        # Phases 2 v3 et v4 faites : plus aucune mention de v3 ou v4 « à
        # construire »/« non épinglée » ni de pin v2 présenté comme courant.
        for obsolete in (
            "PAS ENCORE FAITE",
            "patched-ca717f3-v3` n'est pas encore construite",
            "La v3 reste à dispatcher",
            "reste volontairement sur `patched-ca717f3-v2`",
            "Release v3 (workflow prêt, PAS encore construite)",
            "PAS construite",
            "PAS épinglée",
            "n'est pas encore construite",
            "La v4 n'a pas encore été dispatchée",
            "sa release n'existe pas",
            "préparée, non construite",
            "diffèrent volontairement",
        ):
            self.assertNotIn(obsolete, readme, msg=obsolete)