"""Verrouillage du workflow CI de build whisper.cpp Vulkan (ticket #283).

Le build tourne sur GitHub Actions (ubuntu-24.04), pas sur la carte : ces tests
structurels vérifient le pin amont (v1.9.6), les options CMake (Vulkan, sans
native), les cibles, le layout de l'archive et l'absence de secret en dur,
sur le modèle de tests/test_llama_build_workflow.py. Stdlib uniquement.
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import RACINE, _lire

WORKFLOW = RACINE / ".github/workflows/build-whisper-vulkan.yml"
COMMIT_PINNE = "96ec4d9823e9d0211944172da35f9f29134af990"
ARCHIVE = "whisper-${VERSION}-bin-ubuntu-vulkan-x64.tar.gz"
DEFAUT = "vulkan-96ec4d9"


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


class WorkflowBuildWhisperVulkan(unittest.TestCase):
    """Structure de `.github/workflows/build-whisper-vulkan.yml`."""

    def setUp(self) -> None:
        self.assertTrue(WORKFLOW.is_file(), f"{WORKFLOW} absent")
        self.texte = _lire(WORKFLOW)
        self.blocs = _blocs_run(self.texte)

    def test_declencher_manuel_avec_input_version(self):
        self.assertIn("workflow_dispatch:", self.texte)
        self.assertIn("type: string", self.texte)
        self.assertIn(f'default: "{DEFAUT}"', self.texte)
        self.assertRegex(self.texte, re.compile(r"^\s+version:\s*$", re.MULTILINE))
        self.assertIn("runs-on: ubuntu-24.04", self.texte)
        self.assertIn("permissions:", self.texte)
        self.assertIn("contents: write", self.texte)

    def test_commit_amont_pinned_et_checkout_dedie(self):
        self.assertIn("repository: ggml-org/whisper.cpp", self.texte)
        self.assertIn(f"ref: {COMMIT_PINNE}", self.texte)
        self.assertIn("path: whisper.cpp", self.texte)
        self.assertIn("fetch-depth: 1", self.texte)
        self.assertIn("persist-credentials: false", self.texte)
        self.assertIn("actions/checkout@v4", self.texte)
        # v1.9.6 : tag annoté dont le commit est 96ec4d9... (vérifié sur le
        # dépôt amont le 26/12/2026) ; les notes de release le nomment.
        self.assertIn("(v1.9.6)", self.texte)

    def test_options_cmake_et_cibles_de_build(self):
        self.assertTrue(self.blocs, "aucun bloc run: | trouvé")
        configure = next(b for b in self.blocs if "cmake -S whisper.cpp" in b)
        for option in (
            "-G Ninja",
            "-DGGML_VULKAN=ON",
            "-DCMAKE_BUILD_TYPE=Release",
            "-DGGML_NATIVE=OFF",
            "-DCMAKE_INSTALL_RPATH='$ORIGIN'",
            "-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON",
            "-DWHISPER_CURL=OFF",
            "-DWHISPER_BUILD_TESTS=OFF",
            "-DWHISPER_BUILD_EXAMPLES=ON",
            "-DWHISPER_BUILD_SERVER=ON",
        ):
            self.assertIn(option, configure, msg=option)
        compilation = next(b for b in self.blocs if "cmake --build whisper.cpp/build" in b)
        for cible in ("whisper-server", "whisper-cli"):
            self.assertIn(cible, compilation, msg=cible)
        self.assertIn("-j 2", compilation)
        deps = next(b for b in self.blocs if "apt-get install" in b)
        for paquet in ("cmake", "ninja-build", "glslc", "libvulkan-dev"):
            self.assertIn(paquet, deps, msg=paquet)
        self.assertIn("glslc --version", self.texte)
        self.assertIn("cmake --version", self.texte)

    def test_archive_top_level_et_verifications(self):
        self.assertIn(ARCHIVE, self.texte)
        self.assertIn("cp -a whisper.cpp/build/bin/.", self.texte)
        self.assertIn("tar -C package -czf", self.texte)
        self.assertIn('sha256sum "$ARCHIVE" > SHA256SUMS.txt', self.texte)
        self.assertIn("lib(ggml|whisper)", self.texte)
        self.assertIn("ldd ./whisper-server", self.texte)
        self.assertIn("$GITHUB_STEP_SUMMARY", self.texte)
        # Le top-level doit être whisper-<version>/, comme l'archive amont.
        self.assertIn('DIR="package/whisper-${VERSION}"', self.texte)
        self.assertIn('tar -tzf "$ARCHIVE" | grep -Fx "whisper-${VERSION}/$binaire"', self.texte)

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
        for fragment in (COMMIT_PINNE, "(v1.9.6)", "GGML_VULKAN=ON", "GGML_NATIVE=OFF"):
            self.assertIn(fragment, publication, msg=fragment)
        # Les backticks Markdown du résumé sont échappés pour bash : sans le
        # backslash, `cmd` serait exécuté en substitution de commande après
        # la publication de la release (et ferait échouer le job).
        self.assertIn('echo "Asset : \\`$ARCHIVE\\`"', publication)
        self.assertIn('echo "SHA256 : \\`$(cat SHA256SUMS.txt)\\`"', publication)
        for bloc in self.blocs:
            for i, c in enumerate(bloc):
                if c == "`":
                    self.assertGreater(i, 0, msg="backtick non échappé dans un bloc run:")
                    self.assertEqual(
                        bloc[i - 1], "\\", msg="backtick non échappé dans un bloc run:"
                    )
        self.assertNotIn("secrets.", self.texte)
        # Toute interpolation ${{ }} doit passer par env:, jamais dans un run:.
        for bloc in self.blocs:
            self.assertNotIn("${{", bloc, msg="interpolation non sûre dans un bloc run:")
            self.assertIn("set -euo pipefail", bloc, msg="set -euo pipefail absent")
