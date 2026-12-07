"""Vérification VA-API headless du pilote bc250 (TASK-029).

La vérification manuelle (`LIBVA_DRIVER_NAME=bc250 vainfo` dans un terminal
graphique) est remplacée, dans `roles/bc250_node/tasks/gaming.yml`, par une
vérification non interactive : vainfo est appelé directement sur le nœud DRM
du GPU AMD (`vainfo --display drm --device /dev/dri/renderD*`), nœud détecté
par son vendeur 0x1002 dans sysfs. Aucun nœud n'est supposé en dur, aucune
session graphique n'est requise — un simple SSH headless suffit.

Les tests lisent le fichier en TEXTE : le job de CI n'installe ni pyyaml ni
ansible (voir `.orchestrator/decisions.md`, décision 4).
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import ROLE, _lire


def _bloc_de_tache(texte: str, marqueur: str) -> str:
    """Bloc de la tâche qui contient `marqueur`, découpé sans YAML.

    Les tâches commencent toutes par « - name: » en colonne 0 : découper le
    texte là-dessus suffit à isoler la tâche, sans dépendre de PyYAML (voir
    `.orchestrator/decisions.md`, décision 4).
    """
    for bloc in texte.split("\n- name:"):
        if marqueur in bloc:
            return bloc
    raise AssertionError(f"aucune tâche ne référence {marqueur}")


class VaApiHeadless(unittest.TestCase):
    """vainfo s'adresse au nœud DRM directement, sans session graphique."""

    def setUp(self) -> None:
        self.gaming = _lire(ROLE / "tasks/gaming.yml")

    def test_vainfo_display_drm_sur_render_node_detecte(self):
        bloc = _bloc_de_tache(self.gaming, "Le pilote déclare ses profils")
        self.assertIn("vainfo --display drm", bloc)
        # Le device est le nœud retenu par la détection, pas un numéro en dur.
        self.assertRegex(bloc, r"--device /dev/dri/\{\{ bc250_render_node \}\}")
        self.assertNotRegex(bloc, r"--device /dev/dri/renderD\d")

    def test_libva_driver_name_bc250(self):
        # Forme littérale de la commande reproductible en SSH headless…
        self.assertIn("LIBVA_DRIVER_NAME=bc250", self.gaming)
        # …et forme structurée : `environment` reste un mot-clé de TÂCHE
        # (niché sous `command:`, le module le rejette), avec bc250.
        bloc = _bloc_de_tache(self.gaming, "Le pilote déclare ses profils")
        indent_cmd = re.search(
            r"^(\s*)ansible\.builtin\.command:", bloc, re.MULTILINE
        ).group(1)
        indent_env = re.search(
            r"^(\s*)environment:", bloc, re.MULTILINE
        ).group(1)
        self.assertEqual(indent_cmd, indent_env, "environment doit être au niveau de la tâche")
        self.assertRegex(bloc, r"(?m)^\s*LIBVA_DRIVER_NAME:\s*bc250$")

    def test_renderd_amd_detecte_par_vendeur_0x1002(self):
        bloc = _bloc_de_tache(self.gaming, "render du GPU AMD")
        self.assertIn("/sys/class/drm/renderD*", bloc)
        self.assertIn("device/vendor", bloc)
        self.assertIn("0x1002", bloc)
        self.assertIn("register: bc250_render_probe", bloc)
        # Le nœud détecté est injecté dans la commande vainfo via un fact.
        self.assertIn("bc250_render_node", self.gaming)
        self.assertRegex(self.gaming, r"bc250_render_node:\s*\"\{\{ bc250_render_probe\.stdout")

    def test_changed_when_false_et_non_bloquant(self):
        # La vérification ne doit rien changer et ne doit pas casser le play.
        for marqueur in ("render du GPU AMD", "Le pilote déclare ses profils"):
            bloc = _bloc_de_tache(self.gaming, marqueur)
            self.assertIn("changed_when: false", bloc)
            self.assertIn("failed_when: false", bloc)
        self.assertNotIn("failed_when: true", self.gaming)

    def test_aucune_session_graphique_requise(self):
        # Headless : pas de display X11/Wayland, pas de variable de session.
        self.assertNotRegex(self.gaming, r"--display\s+:0")
        self.assertNotIn("DISPLAY=", self.gaming)
        self.assertNotIn("XDG_SESSION_TYPE", self.gaming)
        self.assertNotIn("wayland", self.gaming.lower())

    def test_validation_pilote_et_profils_exposes(self):
        bloc = _bloc_de_tache(self.gaming, "Validation VA-API headless")
        # Le pilote bc250 ET les profils exposés (VAProfile) sont validés.
        self.assertIn("bc250", bloc)
        self.assertIn("VAProfile", bloc)
        # Diagnostic non bloquant : pas d'assert qui ferait échouer le play.
        self.assertNotIn("ansible.builtin.assert", bloc)

    def test_hors_mode_gaming_ne_bloque_pas(self):
        # Pas de nœud render AMD (carte hors mode gaming) : message de debug
        # conditionné, jamais un échec.
        bloc = _bloc_de_tache(self.gaming, "hors mode gaming")
        self.assertIn("when: bc250_render_node | length == 0", bloc)
        self.assertIn("ansible.builtin.debug", bloc)
        self.assertNotIn("failed_when", bloc)

    def test_register_vainfo_conserve_pour_le_rapport(self):
        # report.yml lit `bc250_vainfo` : le nom de registre ne doit pas changer.
        bloc = _bloc_de_tache(self.gaming, "Le pilote déclare ses profils")
        self.assertIn("register: bc250_vainfo", bloc)


if __name__ == "__main__":
    unittest.main()
