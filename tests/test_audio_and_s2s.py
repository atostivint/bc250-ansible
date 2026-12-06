"""Audio (STT/TTS) : pack audio.cpp derrière llama-swap, kokoro, aliases.

Les modèles étendus sont épinglés un par un ; un identifiant renommé côté
`defaults` sans l'être dans le routeur donne un alias qui pointe sur un
répertoire vide.
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import ROLE, _lire, _lire_defauts


class PackAudioEtendu(unittest.TestCase):
    """Pack STT + TTS étendu sur audio.cpp v0.9.7 (Vulkan) derrière llama-swap."""

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.audio = _lire(ROLE / "tasks/audio.yml")
        self.kokoro = _lire(ROLE / "templates/kokoro-server.json.j2")
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_audio_cpp_v0_9_7_et_repertoire_versionne(self):
        self.assertIn('bc250_audio_cpp_version: "v0.9.7"', self.defauts)
        self.assertIn("bc250_audio_cpp_dir:", self.defauts)
        self.assertIn("dest: \"{{ bc250_audio_cpp_dir }}\"", self.audio)
        self.assertIn("{{ bc250_audio_cpp_dir }}/audiocpp_server", self.swap)

    def test_sept_modeles_etendus_epingles(self):
        for model_id in (
            "parakeet-tdt-v3",
            "voxtral-asr",
            "qwen3-asr",
            "pocket-tts-fr",
            "voxtral-tts",
            "qwen3-tts",
            "chatterbox-tts",
        ):
            self.assertIn(f'id: "{model_id}"', self.defauts)
        bloc = self.defauts.split("bc250_audio_extra_models:")[1].split("bc250_s2s_enabled:")[0]
        sha_count = len(re.findall(r'sha256:\s*"[0-9a-f]{64}"', bloc))
        self.assertEqual(sha_count, 10)  # 7 modèles + 3 embeddings PocketTTS FR

    def test_aliases_llama_swap_et_config_audiocpp(self):
        self.assertIn("bc250_audio_extra_models", self.kokoro)
        self.assertIn("aliases:", self.swap)
        self.assertIn("{% for m in bc250_audio_extra_models %}", self.swap)


class ClipstralServeurDurci(unittest.TestCase):
    """Serveur d'embeddings Clipstral : inférence sérialisée, install idempotente.

    Deux requêtes concurrentes entraient en même temps dans PyTorch : chaque
    inférence lançait ses propres threads intra-op par-dessus le pool de threads
    de FastAPI (`--threads` largement dépassé). Le verrou et l'idempotence de
    l'install sont donc des invariants structurels, vérifiés ici en TEXTE.
    """

    def setUp(self) -> None:
        self.serveur = _lire(ROLE / "files/clipstral_server.py")
        self.tache = _lire(ROLE / "tasks/clipstral.yml")

    def test_verrou_autour_de_l_inference(self):
        self.assertIn("import threading", self.serveur)
        self.assertIn("threading.Lock()", self.serveur)
        # Le verrou doit englober l'inférence, pas seulement être déclaré.
        self.assertIn("with _INFERENCE_LOCK, torch.inference_mode():", self.serveur)
        # Une seule section critique, et elle est dans le handler.
        self.assertEqual(self.serveur.count("threading.Lock()"), 1)
        self.assertEqual(self.serveur.count("_INFERENCE_LOCK"), 2)

    def test_tokenizer_tronque_les_entrees(self):
        self.assertIn("truncation=True", self.serveur)
        bloc = self.serveur.split("toks = tokenizer(")[1].split(")")[0]
        self.assertIn("truncation=True", bloc)

    def _paquets_argv(self) -> dict[str, str]:
        bloc = self.tache.split("- pip\n")[1].split("changed_when:")[0]
        paquets = {}
        for spec in re.findall(r'- "([A-Za-z0-9_.\-]+==[^"]+)"', bloc):
            nom, _, version = spec.partition("==")
            paquets[nom] = version
        return paquets

    def _paquets_marqueur(self) -> dict[str, str]:
        bloc = self.tache.split("content: |")[1].split("owner: root")[0]
        paquets = {}
        for spec in re.findall(r"^\s*([A-Za-z0-9_.\-]+==\S+)\s*$", bloc, re.MULTILINE):
            nom, _, version = spec.partition("==")
            paquets[nom] = version
        return paquets

    def test_toutes_les_dependances_sont_epinglees(self):
        paquets = self._paquets_argv()
        for nom in (
            "torch",
            "torchvision",
            "transformers",
            "gguf",
            "pillow",
            "numpy",
            "opencv-python-headless",
            "fastapi",
            "uvicorn",
            "pydantic",
        ):
            self.assertIn(nom, paquets, f"{nom} doit figurer dans l'install uv")
            self.assertRegex(paquets[nom], r"^\d+\.\d+", f"{nom} doit être épinglé")
        # Plus aucun paquet nu ni contrainte flottante dans uv pip install.
        bloc = self.tache.split("- pip\n")[1].split("changed_when:")[0]
        self.assertNotRegex(bloc, r"(?m)^\s+- (fastapi|uvicorn|pydantic)\s*$")
        self.assertNotIn(">=", bloc)
        self.assertNotIn("<2", bloc)

    def test_install_idempotente_via_marqueur(self):
        self.assertIn(".bc250-clipstral-installed", self.tache)
        self.assertIn("register: bc250_clipstral_marker", self.tache)
        self.assertIn("not bc250_clipstral_marker.stat.exists", self.tache)
        install = self.tache.split("Dépendances CPU Clipstral")[1].split(
            "Écrire le marqueur"
        )[0]
        # L'install elle-même doit être conditionnée par le marqueur.
        self.assertIn("when:", install)
        self.assertIn("bc250_clipstral_marker.stat.exists", install)
        # Marqueur écrit seulement après l'install, et stable entre deux runs.
        marqueur = self.tache.split("Écrire le marqueur")[1]
        self.assertIn("ansible.builtin.copy", marqueur)
        self.assertIn("dest: \"{{ bc250_clipstral_root }}/.bc250-clipstral-installed\"", marqueur)
        self.assertIn("bc250_clipstral_marker.stat.exists", marqueur)

    def test_marqueur_reflete_exactement_les_versions_installees(self):
        self.assertEqual(self._paquets_argv(), self._paquets_marqueur())


class ServeurVocalPortEtIdempotence(unittest.TestCase):
    """Unité speech-to-speech : port du routeur paramétré, install idempotente.

    Deux régressions distinctes, visibles en lecture de TEXTE :

    - l'attente du routeur LLM en ``ExecStartPre`` codait ``8080`` en dur alors
      que le port vit dans ``bc250_llama_port`` : changer le port laissait
      l'unité boucler 180 s puis refuser de démarrer ;
    - ``uv pip install --reinstall`` du wheel qwentts repeignait le venv à
      chaque run, et les trois appels ``uv pip install`` coûtaient plusieurs
      minutes même quand tout était déjà satisfait. D'où le marqueur de
      versions, sur le même patron que ``tasks/clipstral.yml`` (TASK-007).
    """

    TACHE_MARQUEUR = "Marqueur d'installation du serveur vocal"
    TACHE_ECRITURE = "Écrire le marqueur d'installation du serveur vocal"
    INSTALLS = (
        "Torch CPU (évite ~3 Go de wheels CUDA inutiles sur gfx1013)",
        "Wheel CPU installé avant le paquet (le wheel PyPI est CUDA-only)",
        "Paquet speech-to-speech et backends épinglés",
    )

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.unite = _lire(ROLE / "templates/speech-to-speech.service.j2")
        self.taches = _lire(ROLE / "tasks/speech_to_speech.yml")

    # -- helpers ---------------------------------------------------------

    def _bloc(self, nom: str) -> str:
        """Texte de la tâche `nom`, jusqu'à la tâche suivante du même bloc."""
        debut = self.taches.index(f"- name: {nom}")
        suite = self.taches.find("\n    - name: ", debut)
        return self.taches[debut:suite if suite > -1 else len(self.taches)]

    def _version_defaut(self, variable: str) -> str:
        trouve = re.search(
            rf'^{variable}: "?([^"\s]+)"?\s*$', self.defauts, re.MULTILINE
        )
        self.assertIsNotNone(trouve, f"{variable} doit être défini dans les defaults")
        return trouve.group(1)

    def _pins(self, bloc: str) -> dict[str, str]:
        """Paquets épinglés d'un bloc : nom -> variable de version des defaults.

        Deux écritures cohabitent : les specs ``argv`` (entre guillemets, après
        ``- ``) et les lignes nues du contenu du marqueur.
        """
        motif = r'^\s*(?:- )?"?([A-Za-z0-9_.\-]+)==\{\{ (bc250_s2s_[a-z_]+) \}\}"?\s*$'
        return dict(re.findall(motif, bloc, re.MULTILINE))

    # -- port paramétré --------------------------------------------------

    def test_health_du_routeur_utilise_le_port_des_defaults(self):
        self.assertIn(
            "curl -fsS http://127.0.0.1:{{ bc250_llama_port }}/health", self.unite
        )
        self.assertEqual(self._version_defaut("bc250_llama_port"), "8080")
        # Plus aucun port du routeur recopié en dur dans une DIRECTIVE de
        # l'unité ; les commentaires peuvent, eux, citer la valeur par défaut.
        directives = "\n".join(
            ligne
            for ligne in self.unite.splitlines()
            if ligne.strip() and not ligne.lstrip().startswith("#")
        )
        self.assertNotIn("8080", directives)

    def test_port_realtime_toujours_parametre(self):
        self.assertIn(
            "--host {{ bc250_s2s_host }} --port {{ bc250_s2s_port }}", self.unite
        )
        self.assertEqual(self._version_defaut("bc250_s2s_port"), "8765")

    # -- installation idempotente ----------------------------------------

    def test_plus_de_reinstall_inconditionnel(self):
        self.assertNotIn("--reinstall", self.taches)
        # Le wheel qwentts reste épinglé par SHA256 (décision 2) : c'est le
        # `get_url` qui garantit le contenu, pas une réinstallation forcée.
        self.assertIn("checksum: \"sha256:{{ bc250_s2s_qwentts_sha256 }}\"", self.taches)

    def test_install_idempotente_via_marqueur(self):
        self.assertIn(".bc250-s2s-installed", self.taches)
        self.assertIn("register: bc250_s2s_marker", self.taches)
        self.assertIn("register: bc250_s2s_venv_python", self.taches)
        interpréteur = self._bloc("Interpréteur du venv du serveur vocal")
        self.assertIn('path: "{{ bc250_s2s_venv }}/bin/python"', interpréteur)

        for install in self.INSTALLS:
            bloc = self._bloc(install)
            with self.subTest(install=install):
                self.assertIn("when:", bloc)
                # Le marqueur ET l'interpréteur conditionnent chaque install.
                self.assertIn("not bc250_s2s_marker.stat.exists", bloc)
                self.assertIn("not bc250_s2s_venv_python.stat.exists", bloc)
                self.assertIn("not ansible_check_mode", bloc)

    def test_marqueur_ecrit_apres_les_installs(self):
        # Ordre : stat du marqueur < installs < écriture du marqueur. Sinon un
        # échec d'install laisserait un marqueur « installé » mensonger.
        rang_stat = self.taches.index(f"- name: {self.TACHE_MARQUEUR}")
        rangs_installs = [self.taches.index(f"- name: {n}") for n in self.INSTALLS]
        rang_ecriture = self.taches.index(f"- name: {self.TACHE_ECRITURE}")
        self.assertLess(rang_stat, min(rangs_installs))
        self.assertGreater(rang_ecriture, max(rangs_installs))

        ecriture = self._bloc(self.TACHE_ECRITURE)
        self.assertIn("ansible.builtin.copy", ecriture)
        self.assertIn('dest: "{{ bc250_s2s_root }}/.bc250-s2s-installed"', ecriture)
        self.assertIn("not bc250_s2s_marker.stat.exists", ecriture)

    def test_toutes_les_dependances_sont_epinglees_par_egale(self):
        for install in self.INSTALLS + (self.TACHE_ECRITURE,):
            bloc = self._bloc(install)
            with self.subTest(install=install):
                self.assertNotIn(">=", bloc)
                self.assertNotIn("<", bloc)
                self.assertNotIn("*", bloc)
        # Aucun paquet nu dans les argv d'install : chaque nom porte `==`.
        # (`uv`, `pip`, `install` et `--python` sont la mécanique de la
        # commande, pas des paquets.)
        mecanique = {"pip", "install", "uv"}
        for install in self.INSTALLS:
            nus = [
                nom
                for nom in re.findall(
                    r"(?m)^\s+- ([a-z][a-z0-9_.\-]*)\s*$", self._bloc(install)
                )
                if nom not in mecanique
            ]
            self.assertEqual(nus, [], f"paquets non épinglés dans {install}: {nus}")

    def test_marqueur_reflete_les_versions_reellement_installees(self):
        argv: dict[str, str] = {}
        for install in self.INSTALLS:
            argv.update(self._pins(self._bloc(install)))
        marqueur = self._pins(self._bloc(self.TACHE_ECRITURE))

        for paquet, variable in argv.items():
            with self.subTest(paquet=paquet):
                self.assertIn(paquet, marqueur, "le marqueur doit lister chaque pin")
                self.assertEqual(marqueur[paquet], variable)
        # Le wheel qwentts n'est pas dans un argv (`==`), il vient du fichier
        # SHA256 ; il doit tout de même figurer au marqueur.
        self.assertEqual(
            marqueur.get("qwentts_cpp_python"), "bc250_s2s_qwentts_version"
        )
        self.assertEqual(set(marqueur), set(argv) | {"qwentts_cpp_python"})

        for variable in marqueur.values():
            with self.subTest(variable=variable):
                self.assertRegex(self._version_defaut(variable), r"^\d+\.\d+")
