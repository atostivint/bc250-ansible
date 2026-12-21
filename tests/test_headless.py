"""Nettoyage headless (#205) : services de bureau coupés, services vitaux gardés.

L'audit du 21/12/2026 sur Bazzite 45.20261105 estime ~54 Mio de PSS
récupérables en coupant les daemons de bureau/gaming inutiles à un nœud
d'inférence (estimation non re-mesurée, non garantie par le rôle). Seules les
unités SYSTÈME présentes sont masquées/désactivées/arrêtées ; gvfs-daemon et
mpris-proxy sont des unités utilisateur, hors périmètre de cette tâche. La
liste est une donnée d'audit, pas une préférence : elle est verrouillée ici, et
les services qui portent l'accès distant, le pare-feu, le disque, la thermique
ou llama-swap.service ne doivent jamais s'y glisser. Les tâches sont lues en
TEXTE, sans PyYAML ni Ansible (voir `.orchestrator/decisions.md`, décision 4).
"""

from __future__ import annotations

import unittest

from tests._helpers import RACINE, ROLE, _lire, _lire_defauts

#: Relevé sur la carte le 21/12/2026 (ticket #205).
SERVICES_A_DESACTIVER = (
    "input-remapper",
    "cardwired",
    "ds-inhibit",
    "tuned",
    "ModemManager",
    "cups",
    "avahi-daemon",
    "upower",
    "gvfs-daemon",
    "mpris-proxy",
    "rtkit-daemon",
    "dmemcg-booster-system",
)

#: Accès distant, réseau, disque, thermique/gouverneur, routeur d'inférence.
SERVICES_A_CONSERVER = (
    "tailscaled",
    "firewalld",
    "NetworkManager",
    "sshd",
    "smartd",
    "bc250-fancurve.service",
    "bc250-thermal-guard.service",
    "cyan-skillfish-governor-smu.service",
    "llama-swap.service",
)


def _liste_yaml(defauts: str, nom: str) -> list[str]:
    """Entrées d'une liste YAML de defaults, lues en texte.

    La liste commence par `nom:` en colonne 0 et chaque entrée par
    `  - valeur` ; la première ligne qui n'a pas cette forme termine la liste.
    """
    suite = defauts.split(f"\n{nom}:\n", 1)[1]
    valeurs: list[str] = []
    for ligne in suite.splitlines():
        if not ligne.startswith("  - "):
            break
        valeurs.append(ligne[4:].strip())
    return valeurs


def _bloc_de_tache(texte: str, marqueur: str) -> str:
    """Bloc de la première tâche qui contient `marqueur`, découpé en texte."""
    for bloc in texte.split("\n- name:"):
        if marqueur in bloc:
            return bloc
    raise AssertionError(f"aucune tâche ne référence {marqueur}")


class ServicesDuNettoyageHeadless(unittest.TestCase):
    """`tasks/headless.yml` masque la liste exacte de l'audit, rien de plus."""

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.taches = _lire(ROLE / "tasks/headless.yml")
        self.principal = _lire(ROLE / "tasks/main.yml")
        self.readme = _lire(RACINE / "README.md")

    def test_liste_des_services_desactives_verrouillee_sur_l_audit(self):
        self.assertRegex(self.defauts, r"(?m)^bc250_headless_cleanup: true$")
        self.assertEqual(
            tuple(_liste_yaml(self.defauts, "bc250_headless_disable_services")),
            SERVICES_A_DESACTIVER,
        )

    def test_services_a_conserver_hors_de_la_liste(self):
        # Normalisation du suffixe .service : la forme courte `bc250-fancurve`
        # doit être détectée comme équivalente à `bc250-fancurve.service`.
        desactiver = {
            nom.removesuffix(".service")
            for nom in _liste_yaml(self.defauts, "bc250_headless_disable_services")
        }
        conserver = {
            nom.removesuffix(".service")
            for nom in _liste_yaml(self.defauts, "bc250_headless_keep_services")
        }
        self.assertEqual(
            tuple(_liste_yaml(self.defauts, "bc250_headless_keep_services")),
            SERVICES_A_CONSERVER,
        )
        self.assertEqual(
            desactiver & conserver,
            set(),
            "un service à conserver figure dans la liste à masquer",
        )
        for vital in (
            "tailscaled",
            "firewalld",
            "NetworkManager",
            "sshd",
            "smartd",
            "bc250-fancurve.service",
            "bc250-thermal-guard.service",
            "cyan-skillfish-governor-smu.service",
            "llama-swap.service",
        ):
            self.assertIn(vital.removesuffix(".service"), conserver)

    def test_limite_unites_systeme_et_hors_perimetre_documentee(self):
        # Le rôle ne pilote que le gestionnaire SYSTÈME. gvfs-daemon et
        # mpris-proxy sont des unités utilisateur : hors périmètre de cette
        # tâche. L'estimation d'audit ~54 Mio de PSS n'est ni re-mesurée ni
        # garantie par le rôle, le README ne doit pas la présenter comme un gain.
        debut = self.readme.index("- **Headless Hygiene**:")
        section = self.readme[debut:].split("\n- **", 1)[0]
        self.assertIn("**system** units", section)
        self.assertIn("gvfs-daemon", section)
        self.assertIn("mpris-proxy", section)
        self.assertIn("user units", section)
        self.assertIn("out of scope", section)
        self.assertIn("un-remeasured estimate", section)
        self.assertIn("not a gain guaranteed by the role", section)
        self.assertNotIn("PSS freed", section)
        # Les commentaires du rôle portent la même limite.
        for doc in (self.taches, self.defauts):
            self.assertIn("gvfs-daemon et mpris-proxy", doc)
            self.assertIn("hors périmètre", doc)

    def test_taches_masquent_desactivent_et_arretent(self):
        bloc = _bloc_de_tache(self.taches, "ansible.builtin.systemd:")
        self.assertIn("masked: true", bloc)
        self.assertIn("enabled: false", bloc)
        self.assertIn("state: stopped", bloc)
        self.assertIn('loop: "{{ bc250_headless_disable_services }}"', bloc)
        self.assertIn("bc250_headless_cleanup | bool", bloc)
        self.assertNotIn("bc250_headless_keep_services", bloc)

    def test_unites_absentes_ignorees_pas_d_erreur(self):
        # Un service absent (ou unité utilisateur) ne doit pas faire échouer
        # l'apply : on constate l'état système en lecture seule, puis la boucle
        # systemd ne vise que les unités présentes.
        bloc = _bloc_de_tache(self.taches, "list-unit-files")
        self.assertIn("changed_when: false", bloc)
        self.assertIn("check_mode: false", bloc)
        self.assertIn("bc250_headless_cleanup | bool", bloc)
        self.assertIn("register: bc250_headless_system_units", bloc)
        self.assertIn("bc250_headless_present_services:", self.taches)
        bloc_systemd = _bloc_de_tache(self.taches, "ansible.builtin.systemd:")
        self.assertIn("item in (bc250_headless_present_services | default([]))", bloc_systemd)

    def test_importe_et_tague_dans_main(self):
        self.assertIn("headless.yml", self.principal)
        self.assertRegex(
            self.principal,
            r"import_tasks: headless\.yml\n\s+tags: \[headless\]",
        )


if __name__ == "__main__":
    unittest.main()
