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
