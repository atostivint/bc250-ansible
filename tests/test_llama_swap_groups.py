"""Groupes de routage llama-swap : `pack`/`heavy` et `routing.router.settings`.

llama-swap v273 ignore EN SILENCE un bloc `settings` place comme frere de
`router` (`routing.settings.groups` au lieu de `routing.router.settings.groups`) :
tous les modeles retombent alors dans le groupe par defaut, un seul charge a la
fois. Ce module verrouille l'indentation corrigee, les groupes `pack` (Nemotron
+ bge-m3 co-residents, ttl 0) et `heavy` (Qwen3.6 stock + Muse, ttl 300),
conditionnes aux modeles actifs, ainsi que les attributs d'exclusivite.

Lecture TEXTE uniquement, sans PyYAML ni Ansible (voir tests/_helpers.py).
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import DEFAUTS, ROLE, _lire
from tests.test_inference_and_presets import _entrees_swap

TEMPLATE = ROLE / "templates/llama-swap.yaml.j2"
SELECTION = DEFAUTS / "15_model_selection.yml"
SWAP = DEFAUTS / "25_swap_models.yml"

NEMOTRON = "NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL"
BGE = "bge-m3-q8_0"
QWEN36 = "Qwen3.6-35B-A3B-UD-IQ2_XXS"
MUSE = "Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M"
PACK = (NEMOTRON, BGE)
HEAVY = (QWEN36, MUSE)
GROUPES = ("chat", "audio", "pack", "heavy")


def _section_routing(swap: str) -> str:
    """Bloc `routing:` du gabarit, jusqu'a `models:` (exclu)."""
    m = re.search(r"(?ms)^routing:\n.*?(?=^models:\n)", swap)
    if m is None:
        raise AssertionError("section routing: introuvable dans le gabarit")
    return m.group(0)


def _bloc_groupe(routing: str, nom: str) -> str:
    """Lignes du groupe `nom` (en-tete a 8 espaces + proprietes a 10)."""
    lignes = routing.splitlines()
    entete = " " * 8 + nom + ":"
    debut = lignes.index(entete)
    bloc = [lignes[debut]]
    for ligne in lignes[debut + 1 :]:
        if not ligne.strip() or ligne.lstrip().startswith("#"):
            continue
        indent = len(ligne) - len(ligne.lstrip(" "))
        if indent <= 8:
            break
        bloc.append(ligne)
    return "\n".join(bloc)


def _definition(texte: str, nom: str) -> str:
    """Valeur brute d'une variable `nom: >-` de defaults, espaces normalises."""
    marqueur = f"{nom}: >-\n"
    debut = texte.index(marqueur) + len(marqueur)
    lignes: list[str] = []
    for ligne in texte[debut:].splitlines():
        if ligne and not ligne.startswith(" "):
            break
        lignes.append(ligne)
    return " ".join("\n".join(lignes).split())


class RoutingEtGroupes(unittest.TestCase):
    """Indentation `routing.router.settings.groups` et groupes pack/heavy."""

    def setUp(self) -> None:
        self.swap = _lire(TEMPLATE)
        self.routing = _section_routing(self.swap)
        self.selection = _lire(SELECTION)
        self.modeles = _lire(SWAP)

    def test_settings_sous_router_et_groupes_a_huit_espaces(self):
        # Un `settings:` a 2 espaces est un FRERE de `router:` : llama-swap
        # l'ignore en silence et les groupes ne servent a rien.
        self.assertRegex(
            self.routing,
            r"(?m)^routing:\n"
            r"  router:\n"
            r"    use: group\n"
            r"    settings:\n"
            r"      groups:\n",
        )
        self.assertNotRegex(self.routing, r"(?m)^  settings:$")
        self.assertNotRegex(self.routing, r"(?m)^    groups:$")
        self.assertEqual(self.routing.count("    settings:"), 1)
        self.assertEqual(self.routing.count("      groups:"), 1)
        for nom in GROUPES:
            self.assertEqual(
                len(re.findall(rf"(?m)^        {re.escape(nom)}:$", self.routing)),
                1,
                msg=f"groupe {nom} attendu une seule fois a 8 espaces",
            )
        # Les cles de premier niveau autour ne doivent pas avoir bouge.
        for cle in (
            "healthCheckTimeout",
            "unloadTimeout",
            "listen",
            "startPort",
            "globalTTL",
            "routing",
            "models",
        ):
            self.assertRegex(self.swap, rf"(?m)^{re.escape(cle)}:")

    def test_blocs_groupes_et_exclusivite(self):
        attendus = {
            "chat": [
                "        chat:",
                "          swap: true",
                "          exclusive: true",
                "          persistent: false",
                "          members: [{{ bc250_audio_chat_model }}]",
            ],
            "audio": [
                "        audio:",
                "          swap: {{ bc250_audio_swap | bool | lower }}",
                "          exclusive: true",
                "          members: [{{ bc250_audio_group_members | join(', ') }}]",
            ],
            "pack": [
                "        pack:",
                "          swap: false",
                "          exclusive: true",
                "          persistent: false",
                "          members: [{{ bc250_swap_pack_members | join(', ') }}]",
            ],
            "heavy": [
                "        heavy:",
                "          swap: true",
                "          exclusive: true",
                "          persistent: false",
                "          members: [{{ bc250_swap_heavy_members | join(', ') }}]",
            ],
        }
        for nom, lignes in attendus.items():
            self.assertEqual(
                _bloc_groupe(self.routing, nom),
                "\n".join(lignes),
                msg=f"bloc du groupe {nom}",
            )

    def test_groupes_conditionnels_aux_membres_non_vides(self):
        # Chaque groupe optionnel n'est emis que si sa liste de membres n'est
        # pas vide : sans modele actif, le groupe ne doit pas etre rendu.
        for variable, nom in (
            ("bc250_audio_group_members", "audio"),
            ("bc250_swap_pack_members", "pack"),
            ("bc250_swap_heavy_members", "heavy"),
        ):
            m = re.search(
                r"\{% if " + re.escape(variable) + r" \| length > 0 %\}"
                r"(.*?)\{% endif %\}",
                self.routing,
                re.DOTALL,
            )
            self.assertIsNotNone(m, msg=f"condition manquante pour {nom}")
            self.assertRegex(
                m.group(1), rf"(?m)^        {re.escape(nom)}:$", msg=nom
            )
        hors_condition = re.sub(
            r"\{% if .*?%\}.*?\{% endif %\}", "", self.routing, flags=re.DOTALL
        )
        self.assertRegex(hors_condition, r"(?m)^        chat:$")
        for nom in ("audio", "pack", "heavy"):
            self.assertNotRegex(
                hors_condition,
                rf"(?m)^        {re.escape(nom)}:$",
                msg=f"{nom} doit rester sous condition de membres non vides",
            )

    def test_variables_membres_filtrees_sur_modeles_actifs(self):
        attendu_pack = (
            "{{ (['NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL'] if "
            "'NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL' in bc250_model_ids_active "
            "else []) + (['bge-m3-q8_0'] if 'bge-m3-q8_0' in "
            "bc250_model_ids_active else []) }}"
        )
        attendu_heavy = (
            "{{ (['Qwen3.6-35B-A3B-UD-IQ2_XXS'] if "
            "'Qwen3.6-35B-A3B-UD-IQ2_XXS' in bc250_model_ids_active else []) + "
            "(['Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M'] if "
            "'Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M' in bc250_model_ids_active "
            "else []) }}"
        )
        self.assertEqual(
            _definition(self.selection, "bc250_swap_pack_members"),
            attendu_pack,
        )
        self.assertEqual(
            _definition(self.selection, "bc250_swap_heavy_members"),
            attendu_heavy,
        )
        pack = _definition(self.selection, "bc250_swap_pack_members")
        heavy = _definition(self.selection, "bc250_swap_heavy_members")
        # Whisper/audio ne font pas partie du pack (conseil #219).
        self.assertNotIn("stt-fr", pack)
        self.assertNotIn("LFM3-Audio-2B-Q4_K_M", pack)
        # La variante Distill n'est pas membre de heavy.
        self.assertNotIn("Qwen3.6-35B-A3B-Distill-LoRA", heavy)

    def test_ttl_zero_seulement_pour_les_membres_du_pack(self):
        entrees = {str(e["id"]): e for e in _entrees_swap()}
        for ident in PACK:
            self.assertIn(ident, entrees, msg=ident)
            self.assertEqual(entrees[ident].get("ttl"), "0", msg=ident)
        for ident in HEAVY:
            self.assertIn(ident, entrees, msg=ident)
            self.assertEqual(
                entrees[ident].get("ttl", "300"),
                "300",
                msg=f"{ident} doit garder le ttl par defaut (300)",
            )


class AudioSwapVariable(unittest.TestCase):
    """Ticket #370 : `audio.swap` piloté par `bc250_audio_swap` (défaut true)."""

    def setUp(self) -> None:
        self.swap = _lire(TEMPLATE)
        self.audio = _lire(DEFAUTS / "30_audio_and_s2s.yml")

    def test_defaut_true_conserve_le_comportement(self):
        self.assertRegex(self.audio, r"(?m)^bc250_audio_swap:\s*true\s*$")

    def test_groupe_audio_consomme_la_variable_sans_litteral(self):
        bloc = _bloc_groupe(_section_routing(self.swap), "audio")
        self.assertIn("          swap: {{ bc250_audio_swap | bool | lower }}", bloc)
        self.assertNotIn("swap: true", bloc)
        self.assertNotIn("swap: false", bloc)
        self.assertIn("          exclusive: true", bloc)


if __name__ == "__main__":
    unittest.main()
