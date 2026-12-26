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

    def test_horloge_invalide_une_tentative_par_boot(self):
        # 4. RTC sans pile au boot / NTP plus tard : une horloge manifestement
        #    fausse (avant le seuil, entrées futures, ou horloge figée) limite
        #    à un essai par boot, avec un plafond global de MAX_ATTEMPTS.
        self.assertIn("readonly MIN_EPOCH=1796083200", self.texte)
        self.assertIn("readonly BOOT_ID_FILE=/proc/sys/kernel/random/boot_id", self.texte)
        self.assertIn("boot_id=", self.texte)
        self.assertIn('echo "$now $boot_id" >> "$ATTEMPTS"', self.texte)

        condition = next(
            i for i, ligne in enumerate(self.lignes)
            if "if " in ligne and '"$now" -lt "$MIN_EPOCH"' in ligne
        )
        self.assertIn('"$futur" -eq 1', self.lignes[condition])
        self.assertIn('"$trop_recent" -eq 1', self.lignes[condition])

        # Dans ce mode, une tentative déjà faite dans le boot courant abandonne
        # temporairement (exit 1) sans écrire le CMOS ni redémarrer.
        garde = next(
            i for i, ligne in enumerate(self.lignes)
            if "if " in ligne and '"$meme_boot" -eq 1' in ligne
        )
        self.assertGreater(garde, condition)
        corps = "\n".join(self.lignes[garde:garde + 4])
        self.assertIn("log ", corps)
        self.assertIn("abandon temporaire", corps)
        self.assertIn("exit 1", corps)
        self.assertNotIn("$TOOL", corps)
        self.assertNotIn("systemctl reboot", corps)

        # L'essai est enregistré avec le boot_id, après la branche d'abandon.
        ajout = next(
            i for i, ligne in enumerate(self.lignes)
            if 'echo "$now $boot_id" >> "$ATTEMPTS"' in ligne
        )
        self.assertGreater(ajout, garde)

    def test_entrees_futures_hors_fenetre(self):
        # 5. La purge ne garde que [now-WINDOW, now] : une entrée future
        #    (horloge revenue en arrière) ou trop ancienne est jetée.
        purge = next(ligne for ligne in self.lignes if "now-win" in ligne)
        self.assertIn("$1 >= now-win", purge)
        self.assertIn("$1 <= now", purge)
        # L'analyse signale les entrées futures/figées avant de compter.
        self.assertIn("ts >= now", self.texte)
        self.assertIn("trop_recent", self.texte)
        self.assertIn("readonly MIN_REBOOT_GAP=", self.texte)

    def test_desactivation_avant_toute_ecriture(self):
        # 6. .disabled sort 0 avant la lecture de l'horloge et l'écriture.
        disable = next(
            i for i, ligne in enumerate(self.lignes)
            if "if " in ligne and '-e "$DISABLE_FILE"' in ligne
        )
        ajout = next(
            i for i, ligne in enumerate(self.lignes)
            if '>> "$ATTEMPTS"' in ligne
        )
        self.assertLess(disable, ajout)

    def test_rtc_16_10_2026_sous_le_seuil_et_fichier_vide(self):
        # 7. La RTC fictive du 16/10/2026 (~1792108800) doit rester sous
        #    MIN_EPOCH, y compris un boot à +40 s (~1792110040) : sinon la
        #    branche « horloge plausible » compterait 3 essais et bloquerait.
        seuil = int(re.search(r"readonly MIN_EPOCH=(\d+)", self.texte).group(1))
        self.assertGreater(seuil, 1792110040)
        self.assertEqual(seuil, 1796083200)  # 2026-12-01
        # Une convergence réussie vide le compteur pour les réveils suivants.
        branche = self._branche('"$current" = "$desired"')
        self.assertIn('rm -f "$ATTEMPTS"', branche)
        self.assertIn("exit 0", branche)
        self.assertNotIn("$TOOL", branche)
        self.assertNotIn("systemctl reboot", branche)

    def test_horloge_invalide_plafond_global(self):
        # 8. Horloge figée sur plusieurs boots avec des boot_id distincts :
        #    le compteur global des tentatives plafonne à MAX_ATTEMPTS.
        branche = self._branche('"$tentatives" -ge "$MAX_ATTEMPTS"')
        self.assertIn("log ", branche)
        self.assertIn("abandon temporaire", branche)
        self.assertIn("exit 1", branche)
        self.assertNotIn("$TOOL", branche)
        self.assertNotIn("systemctl reboot", branche)
        # Le compteur vient de l'analyse des entrées dans la fenêtre.
        self.assertIn("tentatives++", self.texte)
        self.assertIn("read -r tentatives futur meme_boot trop_recent", self.texte)

    def test_boot_id_illisible_pas_de_meme_boot_permanent(self):
        # 9. Repli boot_id=inconnu : la comparaison meme_boot est ignorée,
        #    sinon tous les boots se croiraient dans le même boot.
        self.assertIn("boot_id=inconnu", self.texte)
        self.assertIn('boot != "inconnu" && bid == boot', self.texte)
        ligne = next(l for l in self.lignes if "meme_boot = 1" in l)
        self.assertIn('boot != "inconnu"', ligne)


if __name__ == "__main__":
    unittest.main()
