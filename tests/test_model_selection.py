"""Publication et sélection des modèles : catalogue = poids réellement publiés.

Le catalogue `bc250_models` est la liste publique des GGUF téléchargeables.
`bc250_models_enabled` permets à un déployeur d'en activer une partie selon
l'espace disque : les fichiers non choisis ne sont ni téléchargés ni exposés
par llama-swap. Les tests lisent le dépôt en texte (ni YAML ni Ansible).
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import DEFAUTS, ROLE, _fichiers_taches, _lire

CATALOGUE = DEFAUTS / "10_models_catalog.yml"
SELECTION = DEFAUTS / "15_model_selection.yml"
SWAP = DEFAUTS / "25_swap_models.yml"


def _noms_catalogue() -> list[str]:
    corps = _lire(CATALOGUE).split("\nbc250_models:\n", 1)[1]
    return re.findall(r'^\s+- name: "([^"]+)"', corps, re.MULTILINE)


def _bundles() -> dict[str, list[str]]:
    corps = _lire(SELECTION).split("\nbc250_model_bundles:\n", 1)[1]
    bundles: dict[str, list[str]] = {}
    courant = None
    for ligne in corps.splitlines():
        m = re.match(r'^  - id: "([^"]+)"$', ligne)
        if m:
            courant = m.group(1)
            bundles[courant] = []
            continue
        m = re.match(r"^    files: \[(.*)\]$", ligne)
        if m and courant is not None:
            bundles[courant] = re.findall(r'"([^"]+)"', m.group(1))
    return bundles


class CataloguePublie(unittest.TestCase):
    def test_catalogue_et_poids_reels_sans_ecart(self):
        noms = _noms_catalogue()
        bundles = _bundles()
        fichiers = {f for fs in bundles.values() for f in fs}
        self.assertEqual(len(noms), 56, "catalogue = 56 GGUF publiés après retrait des lots 1 et 2 et ajout du lot 3")
        self.assertEqual(len(set(noms)), len(noms), "noms uniques")
        self.assertTrue(set(noms).issubset(fichiers),
                        "chaque GGUF du catalogue doit être dans un bundle")
        externes = {f for f in fichiers if "/" in f or f.endswith((".bin", "chatterbox-q8_0.gguf")) or "pocket-tts" in f or "parakeet" in f or "voxtral" in f or "qwen3-asr" in f or "qwen3-tts" in f or f.startswith("kokoro")}
        self.assertEqual(fichiers - set(noms), externes,
                         "seuls les moteurs hors catalogue GGUF peuvent avoir des fichiers externes")
        self.assertNotIn("Inkling-2-Mini-UD-Q3_K_XL-Loop.gguf", noms,
                         "ancien quant absent de la carte ne doit plus être publié")
        self.assertIn("SenseNova-Loop-9B-abliterated-Q4_K_M.gguf", noms)
        self.assertIn("SenseNova-Loop-9B-abliterated-drafter-2-Q4_K_M.gguf", noms)

    def test_tous_les_ids_servis_ont_un_bundle(self):
        ids_presets = re.findall(r'^  - id: "?([^"\n]+)"?$', _lire(SWAP), re.MULTILINE)
        ids_presets = [
            "Qwen3.5-4B-Q6_K" if ident.startswith("{{") else ident
            for ident in ids_presets
        ]
        ids_attendus = set(ids_presets) | {
            "SenseNova-Loop-9B-abliterated-Q4_K_M",
            "Olala-v1.0-mini-7A1B-q5_k_m",
            "Mistral-Multimodal-Embed-1B-Q8_0",
            "Z-Image-Turbo",
            "stt-fr",
            "tts-fr",
        }
        self.assertEqual(len(ids_attendus), 53)
        self.assertEqual(set(_bundles()), ids_attendus)

    def test_bundles_embarquent_mmproj_et_shards(self):
        bundles = _bundles()
        self.assertEqual(
            set(bundles["Qwen3VL-8B-Instruct-Q4_K_M"]),
            {"Qwen3VL-8B-Instruct-Q4_K_M.gguf",
             "mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf"},
        )
        self.assertIn("Qwen4-35B-A3B-UD-IQ1_S-00002-of-00002.gguf",
                      bundles["Qwen4-35B-A3B-UD-IQ1_S"])
        self.assertIn("lododo-Distill-v1.0-lora-f16.gguf",
                      bundles["Qwen3.6-35B-A3B-Distill-LoRA"])
        self.assertEqual(
            set(bundles["SenseNova-Loop-9B-abliterated-Q4_K_M"]),
            {"SenseNova-Loop-9B-abliterated-Q4_K_M.gguf",
             "SenseNova-Loop-9B-abliterated-drafter-2-Q4_K_M.gguf"},
        )


class SelectionDeployeur(unittest.TestCase):
    def test_selection_vide_par_defaut(self):
        self.assertRegex(_lire(SELECTION), r"bc250_models_enabled:\s*\[\]")

    def test_telechargement_budget_et_rapport_suivent_la_selection(self):
        modeles = _fichiers_taches()["models.yml"]
        self.assertIn('loop: "{{ bc250_models_active }}"', modeles)
        self.assertNotIn('loop: "{{ bc250_models }}"', modeles)
        preflight = _fichiers_taches()["preflight.yml"]
        self.assertIn("bc250_models_enabled | difference(bc250_model_ids_available)", preflight)
        self.assertIn('loop: "{{ bc250_models_active }}"', preflight)
        extensions = _lire(DEFAUTS / "60_extensions.yml")
        self.assertIn("bc250_models_total_gib: \"{{ bc250_models_active", extensions)

    def test_gabarit_llama_swap_ne_publie_que_les_ids_actifs(self):
        gabarit = _lire(ROLE / "templates/llama-swap.yaml.j2")
        self.assertIn("if (m.always | default(false) or m.id in bc250_model_ids_active)", gabarit)
        self.assertIn("m.id in bc250_model_ids_active", gabarit)
        self.assertIn('if "SenseNova-Loop-9B-abliterated-Q4_K_M" in bc250_model_ids_active', gabarit)
        self.assertIn('if "Olala-v1.0-mini-7A1B-q5_k_m" in bc250_model_ids_active', gabarit)

    def test_chat_vocal_toujours_actif(self):
        self.assertRegex(_lire(SWAP), r'id: "\{\{ bc250_audio_chat_model \}\}"\n'
                                    r'    name: "\{\{ bc250_audio_chat_model \}\}"\n'
                                    r'    file: "\{\{ bc250_audio_chat_model \}\}\.gguf"\n'
                                    r'    always: true')
        selection = _lire(SELECTION)
        self.assertIn("[bc250_audio_chat_model]", selection)

    def test_lora_selfforge_non_telecharge_si_modele_non_selectionne(self):
        taches = _fichiers_taches()["selforge_lora.yml"]
        self.assertEqual(taches.count("'SelfForge-35B-LoRA' in bc250_model_ids_active"), 5)


if __name__ == "__main__":
    unittest.main()
