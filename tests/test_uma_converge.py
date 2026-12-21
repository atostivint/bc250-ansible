"""Coupe-circuit anti-boucle de `bc250-uma-converge`.

Le 2026-12-20, le fichier `/etc/bc250/uma-converge.disabled` existait depuis le
16/10 : après une coupure de prise, la carte est restée en split BIOS 8 Go
(MemTotal 7,8 Go) et aucun modèle 12 Go n'a pu charger. Ce fichier devait rester
**exclusivement** un geste manuel de l'opérateur, pas le produit d'un
coupe-circuit automatique.

Ces tests lisent le script en TEXTE : ni Ansible, ni root, ni exécution de
`bc250memcfg` / `systemctl reboot` (voir `tests/_helpers.py`).
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import ROLE, _lire

SCRIPT = ROLE / "files/bc250-uma-converge"


class CoupeCircuitUmaConverge(unittest.TestCase):
    """Le coupe-circuit arrête une boucle sans désactiver la convergence à vie."""

    def setUp(self) -> None:
        self.texte = _lire(SCRIPT)
        self.lignes = self.texte.splitlines()

    def _branche(self, condition: str) -> str:
        """Corps de la première branche `if` dont la condition contient `condition`."""
        debut = next(
            i for i, ligne in enumerate(self.lignes)
            if "if " in ligne and condition in ligne
        )
        corps: list[str] = []
        for ligne in self.lignes[debut:]:
            if corps and ligne.strip() == "fi":
                break
            corps.append(ligne)
        return "\n".join(corps)

    def test_abandon_temporaire_sans_desactivation(self):
        # 1. attempt(s) >= MAX_ATTEMPTS dans la fenêtre : on journalise, on
        #    sort 1, et surtout on ne touche PAS au fichier de désactivation.
        branche = self._branche('"$attempts" -ge "$MAX_ATTEMPTS"')
        self.assertIn("log ", branche, "l'abandon doit être journalisé")
        self.assertIn("abandon temporaire", branche)
        self.assertIn("exit 1", branche)
        self.assertNotIn(
            'touch "$DISABLE_FILE"',
            self.texte,
            "le coupe-circuit ne doit plus créer le fichier de désactivation",
        )
        self.assertNotIn("$TOOL", branche, "aucun écriture CMOS dans la branche d'abandon")
        self.assertNotIn("systemctl reboot", branche, "aucun reboot dans la branche d'abandon")

    def test_desactivation_manuelle_respectee(self):
        # 2. Fichier posé à la main par l'opérateur : lu, jamais modifié, sortie 0.
        branche = self._branche('-e "$DISABLE_FILE"')
        self.assertIn("log ", branche, "la désactivation manuelle doit être journalisée")
        self.assertIn("exit 0", branche)
        lignes_disable = [ligne for ligne in self.lignes if "DISABLE_FILE" in ligne]
        self.assertTrue(any("readonly DISABLE_FILE=" in l for l in lignes_disable))
        self.assertTrue(any('-e "$DISABLE_FILE"' in l for l in lignes_disable))
        # Le script ne fait que lire la constante : aucune écriture ne la cible.
        ecritures = [
            ligne for ligne in lignes_disable
            if re.search(r"\b(?:touch|rm|mv|truncate)\b|\>\s*\"?\$?DISABLE_FILE", ligne)
        ]
        self.assertEqual(
            ecritures,
            [],
            f"écriture interdite sur le fichier de désactivation manuelle : {ecritures}",
        )

    def test_purge_et_nouvelle_convergence(self):
        # 3. Après > 30 min, les entrées expirées sont purgées AVANT le
        #    décompte ; la porte retombe à 0 et la convergence peut repartir.
        self.assertIn("readonly WINDOW=1800", self.texte)
        self.assertIn("readonly MAX_ATTEMPTS=3", self.texte)
        purge = next(i for i, l in enumerate(self.lignes) if "now-win" in l)
        deconte = next(i for i, l in enumerate(self.lignes) if "wc -l" in l)
        self.assertLess(purge, deconte, "la purge doit précéder le décompte")

        porte = next(
            i for i, l in enumerate(self.lignes)
            if '"$attempts" -ge "$MAX_ATTEMPTS"' in l
        )
        outil = next(
            i for i, l in enumerate(self.lignes)
            if '"$TOOL" UMA_SIZE "$desired"' in l
        )
        reboot = next(i for i, l in enumerate(self.lignes) if "systemctl reboot" in l)
        self.assertLess(porte, outil, "l'écriture CMOS reste possible après la purge")
        self.assertLess(outil, reboot, "le reboot d'application suit l'écriture CMOS")


if __name__ == "__main__":
    unittest.main()
