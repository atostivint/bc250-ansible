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
