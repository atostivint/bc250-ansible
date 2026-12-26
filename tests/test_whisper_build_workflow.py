"""Verrouillage du workflow CI de build whisper.cpp Vulkan (ticket #283).

Le build tourne sur GitHub Actions (ubuntu-24.04), pas sur la carte : ces tests
structurels vérifient le pin amont (v1.9.6), les options CMake (Vulkan, sans
native), les cibles, le layout de l'archive et l'absence de secret en dur,
sur le modèle de tests/test_llama_build_workflow.py. Stdlib uniquement.
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import RACINE, ROLE, _lire, _lire_defauts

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


SHASUM_VULKAN = "9fada88624df923e3fe32fd38a42cbb814135a191b51671c4efed741d6532f61"
TAILLE_ASSET = "12 537 455"
RUN_RELEASE = "51973266783"
ASSET_VULKAN = "whisper-vulkan-96ec4d9-bin-ubuntu-vulkan-x64.tar.gz"
ANCIEN_SHA_CPU = "a72becf15d7917f990f6313867a52638b82b7f9ef237fb0c980dac56a135781c"


class PinRoleWhisperVulkan(unittest.TestCase):
    """Le rôle épingle la release Vulkan produite par le workflow (ticket #283).

    La release `vulkan-96ec4d9` (run 51973266783) est publiée dans
    atostivint/bc250-ansible ; le rôle doit télécharger CET asset (URL, nom de
    fichier, checksum), le déballer sous un chemin versionné cohérent avec le
    top-level `whisper-vulkan-96ec4d9/` du tarball, et llama-swap doit lancer
    ce binaire avec son `LD_LIBRARY_PATH` et `--flash-attn`.
    """

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.audio = _lire(ROLE / "tasks/audio.yml")
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")
        self.doc = _lire(RACINE / "docs/bc250/issue-283-audio-vulkan.md")
        self.readme = _lire(RACINE / "README.md")
        self.workflow = _lire(WORKFLOW)

    def _version(self) -> str:
        trouve = re.search(
            r'^bc250_whisper_bin_version:\s*"([^"]+)"', self.defauts, re.MULTILINE
        )
        self.assertIsNotNone(trouve, "bc250_whisper_bin_version absent des defaults")
        return trouve.group(1)

    def _sha(self) -> str:
        trouve = re.search(
            r'^bc250_whisper_bin_sha256:\s*"([^"]+)"', self.defauts, re.MULTILINE
        )
        self.assertIsNotNone(trouve, "bc250_whisper_bin_sha256 absent des defaults")
        return trouve.group(1)

    def test_pins_defaults_release_vulkan(self):
        version = self._version()
        self.assertEqual(version, "vulkan-96ec4d9")
        # Même forme que la validation d'input du workflow et de son défaut :
        # le pin du rôle et la release publiée ne peuvent pas diverger.
        self.assertRegex(version, r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
        self.assertEqual(version, DEFAUT)
        self.assertEqual(self._sha(), SHASUM_VULKAN)
        self.assertRegex(self._sha(), r"^[0-9a-f]{64}$")
        # Plus aucun ancien pin CPU actif (archive amont ggml-org b5454)...
        self.assertNotIn('bc250_whisper_bin_version: "b5454"', self.defauts)
        self.assertNotIn(f'bc250_whisper_bin_sha256: "{ANCIEN_SHA_CPU}"', self.defauts)
        # ... mais il reste documenté en historique, avec la provenance publiée.
        self.assertIn("b5454", self.defauts)
        self.assertIn(ANCIEN_SHA_CPU, self.defauts)
        self.assertIn("atostivint/bc250-ansible", self.defauts)
        self.assertIn(RUN_RELEASE, self.defauts)
        self.assertIn(TAILLE_ASSET, self.defauts)
        self.assertIn("96ec4d9823e9d0211944172da35f9f29134af990", self.defauts)
        self.assertIn("--flash-attn", self.defauts)
        # Le modèle Whisper reste épinglé séparément (poids inchangé).
        self.assertIn(
            'bc250_whisper_model_sha256: "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"',
            self.defauts,
        )

    def test_tache_audio_telecharge_la_release_et_deballe_le_top_level_versionne(self):
        version = self._version()
        archive = f"whisper-{version}-bin-ubuntu-vulkan-x64.tar.gz"
        self.assertEqual(archive, ASSET_VULKAN)
        # URL : release du dépôt atostivint/bc250-ansible, version par variable.
        url = (
            "https://github.com/atostivint/bc250-ansible/releases/download/"
            "{{ bc250_whisper_bin_version }}/"
            "whisper-{{ bc250_whisper_bin_version }}-bin-ubuntu-vulkan-x64.tar.gz"
        )
        self.assertIn(url, self.audio)
        rendue = url.replace("{{ bc250_whisper_bin_version }}", version)
        self.assertEqual(
            rendue,
            "https://github.com/atostivint/bc250-ansible/releases/download/"
            f"{version}/{archive}",
        )
        self.assertIn(
            'dest: "{{ bc250_downloads_dir }}/whisper-{{ bc250_whisper_bin_version }}'
            '-bin-ubuntu-vulkan-x64.tar.gz"',
            self.audio,
        )
        self.assertIn('checksum: "sha256:{{ bc250_whisper_bin_sha256 }}"', self.audio)
        self.assertNotIn("ggml-org/whisper.cpp/releases", self.audio)
        self.assertNotIn("whisper-bin-ubuntu-x64", self.audio)

        get_url = self.audio.split("Archive whisper.cpp Vulkan épinglée", 1)[1].split(
            "- name:", 1
        )[0]
        self.assertIn("ansible.builtin.get_url:", get_url)
        self.assertIn("when: not ansible_check_mode", get_url)

        # unarchive : même archive, top-level `whisper-<version>/` du workflow,
        # `creates` sur le binaire réel => idempotent et check-mode safe.
        unarchive = self.audio.split("Serveur STT whisper.cpp Vulkan", 1)[1].split(
            "- name:", 1
        )[0]
        self.assertIn("ansible.builtin.unarchive:", unarchive)
        self.assertIn(
            'src: "{{ bc250_downloads_dir }}/whisper-{{ bc250_whisper_bin_version }}'
            '-bin-ubuntu-vulkan-x64.tar.gz"',
            unarchive,
        )
        self.assertIn('dest: "{{ bc250_audio_root }}/whisper"', unarchive)
        self.assertIn("remote_src: true", unarchive)
        self.assertIn(
            'creates: "{{ bc250_audio_root }}/whisper/whisper-{{ bc250_whisper_bin_version }}'
            '/whisper-server"',
            unarchive,
        )
        # Le workflow construit l'archive sous whisper-<VERSION>/ et le rôle
        # suit exactement ce top-level dans `creates`.
        self.assertIn('DIR="package/whisper-${VERSION}"', self.workflow)
        self.assertIn('ARCHIVE="whisper-${VERSION}-bin-ubuntu-vulkan-x64.tar.gz"', self.workflow)
        self.assertIn(f'default: "{version}"', self.workflow)

    def test_gabarit_stt_fr_pointe_vers_le_binaire_vulkan_avec_flash_attn(self):
        version = self._version()
        debut = self.swap.index('{% if "stt-fr" in bc250_model_ids_active %}')
        bloc = self.swap[debut : self.swap.index("{% endif %}", debut)]
        self.assertIn(
            "env LD_LIBRARY_PATH={{ bc250_audio_root }}/whisper/whisper-{{ bc250_whisper_bin_version }}",
            bloc,
        )
        self.assertIn(
            "{{ bc250_audio_root }}/whisper/whisper-{{ bc250_whisper_bin_version }}/whisper-server",
            bloc,
        )
        self.assertIn("--host 127.0.0.1 --port 18082", bloc)
        self.assertIn("--language fr --threads {{ bc250_cpu_threads }}", bloc)
        self.assertIn("--inference-path /v1/audio/transcriptions", bloc)
        # `--flash-attn` : drapeau booléen de whisper-server, validé tel quel
        # par la campagne #283 (doc) ; pas de valeur `on` comme llama-server.
        self.assertIn("--flash-attn", bloc)
        self.assertNotIn("--flash-attn on", bloc)
        self.assertNotIn("whisper-bin-ubuntu-x64", self.swap)
        # Chemins rendus cohérents : LD_LIBRARY_PATH = répertoire du binaire,
        # et binaire = chemin `creates` de la tâche unarchive.
        root = re.search(r'^bc250_audio_root:\s*"([^"]+)"', self.defauts, re.MULTILINE)
        self.assertIsNotNone(root)
        attendu = f"{root.group(1)}/whisper/whisper-{version}/whisper-server"
        self.assertIn("/whisper/whisper-{{ bc250_whisper_bin_version }}/whisper-server", bloc)
        self.assertEqual(attendu, f"/opt/bc250-audio/whisper/whisper-{version}/whisper-server")
        self.assertIn(
            'creates: "{{ bc250_audio_root }}/whisper/whisper-{{ bc250_whisper_bin_version }}'
            '/whisper-server"',
            self.audio,
        )
        # La doc #283 porte la commande mesurée avec `--flash-attn` (le drapeau
        # du gabarit vient de là, pas d'une supposition).
        self.assertRegex(
            self.doc,
            r"whisper-server [^\n]*--flash-attn[^\n]*--inference-path /v1/audio/transcriptions",
        )

    def test_doc_et_readme_publient_release_taille_sha_et_statut(self):
        for texte, nom in ((self.doc, "doc #283"), (self.readme, "README")):
            with self.subTest(document=nom):
                for fragment in (
                    "vulkan-96ec4d9",
                    RUN_RELEASE,
                    TAILLE_ASSET,
                    SHASUM_VULKAN,
                    ASSET_VULKAN,
                ):
                    self.assertIn(fragment, texte, msg=f"{nom} : {fragment} absent")
        # Statut explicite : release publiée + pin dans le rôle, déploiement
        # sur la carte encore à faire.
        self.assertIn("release publiée et pin dans le rôle", self.doc)
        self.assertIn("reste à faire", self.doc)
        self.assertIn("deployment to the board is still to be done", self.readme)
        # Les mesures historiques de la campagne ne sont pas réécrites.
        self.assertIn("0,5539–0,6379", self.doc)
        self.assertIn("~31,5×", self.doc)