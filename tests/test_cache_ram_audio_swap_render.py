"""Ticket #370 : rendu Jinja/YAML de `llama-swap.yaml.j2` (cache_ram, audio.swap).

Les tests historiques du dépôt lisent le TEXTE sans PyYAML ni Jinja (la CI
n'installe ni l'un ni l'autre). Ce module-ci ajoute une preuve de RENDU
optionnelle : si `jinja2` et `pyyaml` sont présents (poste de dev), il rend le
gabarit avec les defaults du rôle, valide le YAML et vérifie les défauts
(cache_ram 0, audio.swap true) puis les surcharges par modèle et audio.swap
false. En CI sans ces modules, ces tests sont ignorés (skip) sans casser les
tests texte, qui restent la garde de référence.
"""

from __future__ import annotations

import copy
import unittest

from tests._helpers import DEFAUTS, ROLE, _lire

try:  # pragma: no cover - dépend de l'environnement
    import jinja2
    import yaml
except ImportError:  # pragma: no cover
    jinja2 = None
    yaml = None

TEMPLATE = ROLE / "templates/llama-swap.yaml.j2"
RENDU_POSSIBLE = jinja2 is not None and yaml is not None


def _bool_ansible(valeur: object) -> bool:
    if isinstance(valeur, bool):
        return valeur
    if isinstance(valeur, (int, float)):
        return bool(valeur)
    return str(valeur).strip().lower() in {"1", "true", "yes", "on"}


def _environnement() -> jinja2.Environment:
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False)
    env.filters["bool"] = _bool_ansible
    env.filters["dict2items"] = lambda d: [{"key": k, "value": v} for k, v in d.items()]
    return env


def _remplacer_chat(modele: dict, chat: str) -> dict:
    """Résout les `{{ bc250_audio_chat_model }}` des données comme le fait Ansible."""
    copie = copy.deepcopy(modele)
    for cle, valeur in list(copie.items()):
        if isinstance(valeur, str):
            copie[cle] = valeur.replace("{{ bc250_audio_chat_model }}", chat)
    return copie


def _charger_contexte() -> dict:
    variables: dict = {}
    for fichier in sorted(DEFAUTS.glob("*.yml")):
        contenu = yaml.safe_load(_lire(fichier))
        if isinstance(contenu, dict):
            variables.update(contenu)
    chat = variables["bc250_audio_chat_model"]
    modeles = [_remplacer_chat(m, chat) for m in variables["bc250_swap_models"]]
    variables["bc250_swap_models"] = modeles
    identifiants = [str(m["id"]) for m in modeles] + [
        "SenseNova-Loop-9B-abliterated-Q4_K_M",
        "Olala-v1.0-mini-7A1B-q5_k_m",
        "Mistral-Multimodal-Embed-1B-Q8_0",
        "Z-Image-Turbo",
        "stt-fr",
        "tts-fr",
    ]
    variables.update(
        {
            "bc250_model_ids_active": identifiants,
            "bc250_audio_group_members": ["stt-fr", "tts-fr", "LFM3-Audio-2B-Q4_K_M"],
            "bc250_swap_pack_members": [
                "NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL",
                "bge-m3-q8_0",
            ],
            "bc250_swap_heavy_members": [
                "Qwen3.6-35B-A3B-UD-IQ2_XXS",
                "Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M",
            ],
            "bc250_llama_bin": "/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3/llama-server",
            "bc250_models_dir": "/var/lib/bc250/models",
            "bc250_llama_swap_api_key": "",
        }
    )
    return variables


def _rendre(variables: dict) -> dict:
    texte = _environnement().from_string(_lire(TEMPLATE)).render(**variables)
    donnees = yaml.safe_load(texte)
    assert isinstance(donnees, dict), "le rendu doit être un mapping YAML"
    return donnees


@unittest.skipUnless(RENDU_POSSIBLE, "jinja2/pyyaml absents (CI texte seule)")
class RenduCacheRamAudioSwap(unittest.TestCase):
    def setUp(self) -> None:
        self.base = _charger_contexte()

    def test_rendu_defaut_cache_ram_zero_et_audio_swap_true(self) -> None:
        donnees = _rendre(self.base)
        modeles = donnees["models"]
        for entree in self.base["bc250_swap_models"]:
            identifiant = str(entree["id"])
            self.assertIn(identifiant, modeles, msg=identifiant)
            cmd = " ".join(str(modeles[identifiant]["cmd"]).split())
            self.assertIn("--cache-ram 0 --metrics", cmd, msg=identifiant)
        for identifiant in (
            "SenseNova-Loop-9B-abliterated-Q4_K_M",
            "Olala-v1.0-mini-7A1B-q5_k_m",
        ):
            self.assertIn(identifiant, modeles, msg=identifiant)
            cmd = " ".join(str(modeles[identifiant]["cmd"]).split())
            self.assertIn("--cache-ram 0 --metrics", cmd, msg=identifiant)
        groupes = donnees["routing"]["router"]["settings"]["groups"]
        self.assertIs(groupes["audio"]["swap"], True)
        self.assertIs(groupes["chat"]["swap"], True)
        self.assertIs(groupes["heavy"]["swap"], True)
        self.assertIs(groupes["pack"]["swap"], False)

    def test_rendu_surcharge_cache_ram_par_modele_et_audio_swap_false(self) -> None:
        variables = copy.deepcopy(self.base)
        variables["bc250_swap_cache_ram"] = 768
        par_id = {str(m["id"]): m for m in variables["bc250_swap_models"]}
        par_id["gpt-oss-20b-MXFP4"]["cache_ram"] = 512
        par_id["LFM2.5-24B-A2B-UD-Q3_K_XL"]["cache_ram"] = 0
        # Inkling reste sans clé `cache_ram` → doit hériter de 768.
        variables["bc250_audio_swap"] = False
        variables["bc250_sensenova_cache_ram"] = 256
        # Olala reste sans clé dédiée → doit hériter du défaut global 768.
        donnees = _rendre(variables)
        modeles = donnees["models"]

        def cmd(identifiant: str) -> str:
            return " ".join(str(modeles[identifiant]["cmd"]).split())

        self.assertIn("--cache-ram 512 --metrics", cmd("gpt-oss-20b-MXFP4"))
        self.assertNotIn("--cache-ram 768 --metrics", cmd("gpt-oss-20b-MXFP4"))
        self.assertIn("--cache-ram 0 --metrics", cmd("LFM2.5-24B-A2B-UD-Q3_K_XL"))
        self.assertIn("--cache-ram 768 --metrics", cmd("Inkling-2-Mini-UD-IQ2_XXS"))
        self.assertIn(
            "--cache-ram 256 --metrics",
            cmd("SenseNova-Loop-9B-abliterated-Q4_K_M"),
        )
        self.assertIn("--cache-ram 768 --metrics", cmd("Olala-v1.0-mini-7A1B-q5_k_m"))
        for identifiant in modeles:
            if str(modeles[identifiant].get("cmd", "")).find("llama-server") == -1:
                continue
            self.assertRegex(
                cmd(identifiant),
                r"--cache-ram \d+ --metrics",
                msg=identifiant,
            )
        groupes = donnees["routing"]["router"]["settings"]["groups"]
        self.assertIs(groupes["audio"]["swap"], False)
        self.assertIs(groupes["chat"]["swap"], True)
        self.assertIs(groupes["heavy"]["swap"], True)
        self.assertIs(groupes["pack"]["swap"], False)


if __name__ == "__main__":
    unittest.main()
