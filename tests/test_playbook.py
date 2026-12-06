"""Invariants du playbook `playbooks/bc250-setup.yml`.

La carte dort par défaut : sans réveil, `gather_facts` échoue sur un hôte
éteint. Sans keep-awake, une extinction d'inactivité peut tomber au milieu d'un
`rpm-ostree` ou d'un téléchargement de 100 Go. Sans relâche, la carte reste
allumée pour rien.
"""

from __future__ import annotations

import unittest

from tests._helpers import PLAYBOOK, _lire


class PlaybookDeConfiguration(unittest.TestCase):
    def setUp(self) -> None:
        self.texte = _lire(PLAYBOOK)

    def test_cible_le_groupe_bc250(self):
        self.assertRegex(self.texte, r"hosts:\s*bc250\b")

    def test_declare_become_et_differe_les_faits(self):
        self.assertRegex(self.texte, r"become:\s*true")
        # gather_facts: true collecterait les faits AVANT toute tâche : sur une
        # carte éteinte (le cas par défaut) le play mourrait là, sans avoir pu
        # la réveiller. Les faits sont donc collectés après le réveil.
        self.assertRegex(self.texte, r"gather_facts:\s*false")
        self.assertIn("ansible.builtin.setup:", self.texte)

    def test_compte_de_connexion_a_sudo_sans_mot_de_passe(self):
        # `infra` porte /etc/sudoers.d/50-infra-nopasswd sur la carte : exiger un
        # mot de passe (`-K`) ferait bloquer un run pour rien. L'en-tête doit le
        # dire, sinon la prochaine personne cherche pourquoi `become` passe.
        self.assertIn("NOPASSWD", self.texte)
        self.assertNotIn("-K", self.texte)

    def test_documente_le_reveil_et_les_options(self):
        # La carte dort par défaut : l'en-tête doit dire que le playbook la
        # réveille, et comment l'empêcher (-e bc250_keep_awake=false).
        self.assertIn("/admin/keep-awake", self.texte)
        self.assertIn("bc250_keep_awake=false", self.texte)
        self.assertIn("--skip-tags models", self.texte)
        self.assertIn("--check", self.texte)

    def test_appelle_le_role(self):
        # Le rôle est importé dans un `block` pour pouvoir relâcher le
        # keep-awake dans le `always`, même quand une tâche échoue.
        self.assertIn("name: bc250_node", self.texte)
        self.assertIn("import_role", self.texte)


class KeepAwakePendantLApplication(unittest.TestCase):
    """La carte dort par défaut : un apply doit la réveiller puis la relâcher.

    Sans réveil, `gather_facts` échoue sur un hôte éteint. Sans keep-awake, une
    extinction d'inactivité peut tomber au milieu d'un `rpm-ostree` ou d'un
    téléchargement de 100 Go. Sans relâche, la carte reste allumée pour rien.
    """

    def setUp(self) -> None:
        self.texte = _lire(PLAYBOOK)

    def test_reveil_avant_la_collecte_des_faits(self):
        self.assertIn("/admin/wake", self.texte)
        self.assertLess(
            self.texte.index("/admin/wake"),
            self.texte.index("ansible.builtin.setup:"),
            "le réveil doit précéder la collecte des faits",
        )

    def test_keep_awake_pose_puis_relache(self):
        self.assertIn("/admin/keep-awake", self.texte)
        self.assertIn("enabled: true", self.texte)
        self.assertIn("enabled: false", self.texte)
        # Le relâchement doit être dans un `always` : sinon un échec en cours de
        # route laisse la carte allumée indéfiniment.
        self.assertIn("always:", self.texte)
        self.assertLess(
            self.texte.index("enabled: true"),
            self.texte.index("always:"),
        )

    def test_desactivable_pour_une_carte_deja_allumee(self):
        self.assertRegex(self.texte, r"bc250_keep_awake \| default\(true\) \| bool")
        self.assertIn("bc250_keep_awake=false", self.texte)
