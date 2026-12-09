"""TASK-028 : la clé d'API protège aussi le routeur llama-swap (port 8080).

En mode routeur (`bc250_audio_router_enabled: true`, défaut), le port 8080 est
tenu par llama-swap, pas par l'unité `llama-server` : sans mesure dédiée,
`/metrics` et toute l'API répondent 200 SANS clé. llama-swap v273 supporte une
clé top-level `apiKeys` (internal/config/config.go@v273 : `yaml:"apiKeys"`) qui
garde toute son apiChain — inférence ET /metrics — via `Authorization: Bearer`
ou `x-api-key`.

Lecture TEXTE uniquement, comme tous les tests ici : aucun import yaml/ansible
(décision 4 — la CI n'installe ni pyyaml ni ansible).
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import ROLE, _lire, _lire_defauts

BLOC_CONDITIONNEL = re.compile(
    r"\{% if bc250_api_key_enabled \| bool.*?%\}.*?\{% endif %\}",
    re.DOTALL,
)


class CleApiRouteurLlamaSwap(unittest.TestCase):
    """flag à true -> `apiKeys` dans le gabarit rendu ; flag à false -> inchangé."""

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")
        self.audio = _lire(ROLE / "tasks/audio.yml")
        self.inference = _lire(ROLE / "tasks/inference.yml")
        self.main = _lire(ROLE / "tasks/main.yml")
        self.handlers = _lire(ROLE / "handlers/main.yml")

    def test_flag_desactive_par_defaut(self):
        # Changement coordonné (clients + serveur) : jamais un effet de bord.
        self.assertRegex(self.defauts, r"bc250_api_key_enabled:\s*false")
        self.assertIn("bc250_api_key_file:", self.defauts)

    def test_template_api_keys_conditionnel_au_flag(self):
        # flag à true -> le bloc apiKeys est rendu (la clé est lue, non vide).
        self.assertIn("{% if bc250_api_key_enabled | bool", self.swap)
        bloc = BLOC_CONDITIONNEL.search(self.swap)
        self.assertIsNotNone(bloc, "aucun bloc conditionnel sur bc250_api_key_enabled")
        self.assertIn("apiKeys:", bloc.group(0))
        # La clé est une clé top-level (colonne 0), pas enfouie dans un modèle.
        self.assertRegex(bloc.group(0), r"(?m)^apiKeys:$")

    def test_template_sans_le_flag_ne_contient_pas_api_keys(self):
        # flag à false -> comportement inchangé : apiKeys n'apparaît nulle part
        # hors du bloc conditionnel.
        sans_bloc = BLOC_CONDITIONNEL.sub("", self.swap)
        self.assertNotIn("apiKeys", sans_bloc)

    def test_cle_injectee_depuis_le_fichier_pas_en_clair(self):
        # La valeur vient d'une variable alimentée par slurp (tasks/audio.yml) :
        # aucun secret en clair dans le dépôt.
        self.assertIn('- "{{ bc250_llama_swap_api_key }}"', self.swap)
        self.assertNotRegex(self.swap, r'-\s*"[0-9a-f]{32,}"')

    def test_plusieurs_cles_client_sont_acceptees(self):
        # La passerelle a une clé par client : llama-swap doit toutes les
        # accepter, sinon seul un client peut parler au port 8080.
        self.assertIn("{% for cle in bc250_llama_swap_api_keys %}", self.swap)
        self.assertIn("bc250_llama_swap_api_keys:", self.audio)

    def test_audio_lit_la_cle_sans_log_avant_le_gabarit(self):
        bloc = self.audio.split("Clé d'API lue pour le routeur llama-swap")[1]
        bloc = bloc.split("- name:")[0]
        self.assertIn("ansible.builtin.slurp", bloc)
        self.assertIn('src: "{{ bc250_api_key_file }}"', bloc)
        self.assertIn("no_log: true", bloc)
        # La lecture précède le rendu du gabarit.
        self.assertLess(
            self.audio.index("Clé d'API lue pour le routeur llama-swap"),
            self.audio.index("src: llama-swap.yaml.j2"),
        )

    def test_audio_config_0640_quand_cle_active(self):
        # Le gabarit rend le secret dans llama-swap.yaml : 0640 si la clé est
        # active, 0644 sinon (comportement inchangé).
        bloc = self.audio.split("src: llama-swap.yaml.j2")[1].split("notify:")[0]
        self.assertIn("'0640' if bc250_api_key_enabled | bool else '0644'", bloc)

    def test_audio_gabarit_notifie_le_redemarrage_swap(self):
        bloc = self.audio.split("src: llama-swap.yaml.j2")[1].split("- name:")[0]
        self.assertIn("Redémarrer llama-swap (unité utilisateur)", bloc)
        self.assertIn("Redémarrer llama-swap (unité utilisateur)", self.handlers)

    def test_catalogue_routeur_envoie_le_bearer(self):
        # /v1/models est dans l'apiChain : avec apiKeys, la sonde doit présenter
        # la clé, sinon le play resterait bloqué sur un 401.
        bloc = self.audio.split("Catalogue du routeur vocal")[1].split("register:")[0]
        self.assertIn("Authorization", bloc)
        self.assertIn("Bearer", bloc)
        self.assertIn("bc250_swap_api_key_raw", bloc)
        self.assertIn("bc250_api_key_enabled | bool", bloc)

    def test_cle_generee_avant_audio(self):
        # inference.yml (génération de la clé) s'exécute avant audio.yml.
        self.assertIn("openssl rand", self.inference)
        self.assertLess(
            self.main.index("import_tasks: inference.yml"),
            self.main.index("import_tasks: audio.yml"),
        )


if __name__ == "__main__":
    unittest.main()
