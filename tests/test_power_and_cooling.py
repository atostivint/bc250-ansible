"""Refroidissement, ventilo, gouverneur GPU et gestion de l'énergie.

Le firmware de la carte ne tient pas le S3 : masquer les cibles systemd ne
suffit pas, GNOME a son propre minuteur et continue d'appeler logind. Il faut
que logind DÉCLARE ne pas savoir suspendre. Côté refroidissement, la table du
gouverneur et la fancurve sont réconciliées depuis le rôle, pas posées à la
main.
"""

from __future__ import annotations

import unittest

from tests._helpers import ROLE, _lire, _lire_defauts


def _bloc_de_tache(texte: str, marqueur: str) -> str:
    """Bloc d'une tâche qui contient `marqueur`, découpé sans YAML.

    Les tâches commencent toutes par « - name: » en colonne 0 : découper le
    texte là-dessus suffit à isoler la tâche, sans dépendre de PyYAML (voir
    `.orchestrator/decisions.md`, décision 4).
    """
    for bloc in texte.split("\n- name:"):
        if marqueur in bloc:
            return bloc
    raise AssertionError(f"aucune tâche ne référence {marqueur}")


class CourbeDeVentilationSansIndiceHwmon(unittest.TestCase):
    """L'unité de ventilation ne doit plus figer un index hwmon.

    Les indices `/sys/class/hwmon/hwmonN` changent d'un boot à l'autre : la
    condition comme la restauration doivent retrouver le NCT6686 par son nom
    (`name`), exactement comme `bc250-fancurve.py.j2` le fait déjà.
    """

    def setUp(self) -> None:
        self.unite = _lire(ROLE / "templates/bc250-fancurve.service.j2")
        self.cooling = _lire(ROLE / "tasks/cooling.yml")
        self.handlers = _lire(ROLE / "handlers/main.yml")

    def test_aucun_indice_hwmon_en_dur(self):
        # Couvre hwmon1 comme tout autre numéro : aucun chemin indexé.
        self.assertNotRegex(self.unite, r"hwmon\d")
        # La directive elle-même doit avoir disparu (le commentaire qui
        # l'explique a le droit de la nommer).
        self.assertFalse(
            [
                ligne
                for ligne in self.unite.splitlines()
                if ligne.strip().startswith("ConditionPathExists")
            ],
            "ConditionPathExists ne doit plus garder l'unité",
        )

    def test_execstoppost_resout_nct6686_par_nom(self):
        self.assertIn("ExecStopPost=", self.unite)
        ligne = next(
            l for l in self.unite.splitlines() if l.startswith("ExecStopPost=")
        )
        # Balaie les répertoires hwmon et filtre sur le nom du Super I/O.
        self.assertIn("/sys/class/hwmon/hwmon*", ligne)
        self.assertIn("nct6686", ligne)
        self.assertIn("name", ligne)
        # Restaure bien le mode automatique du firmware sur PWM2.
        self.assertIn("pwm2_enable", ligne)
        self.assertIn("echo 2 >", ligne)
        # `$$` : systemd ne doit pas interpréter `$(cat …)` comme le sien.
        self.assertIn("$$(cat", ligne)

    def test_notifie_le_handler_au_changement_de_l_unite(self):
        bloc = _bloc_de_tache(self.cooling, "src: bc250-fancurve.service.j2")
        self.assertIn("notify: Redémarrer la courbe de ventilation", bloc)
        # Le handler notifié existe réellement dans handlers/main.yml.
        self.assertIn("- name: Redémarrer la courbe de ventilation", self.handlers)


def _fonction_bash(texte: str, nom: str) -> str:
    """Corps d'une fonction bash, découpé en texte.

    Une fonction du script commence par « nom() { » en colonne 0 et se termine
    par l'accolade fermante seule en colonne 0 — les blocs internes (if/fi,
    for/done) ne produisent jamais cette ligne. Aucun shell ni PyYAML n'est
    invoqué (voir `.orchestrator/decisions.md`, décision 4).
    """
    debut = texte.find(f"\n{nom}() {{")
    if debut < 0:
        raise AssertionError(f"fonction {nom}() absente du script")
    fin = texte.find("\n}\n", debut)
    if fin < 0:
        raise AssertionError(f"fonction {nom}() non fermée")
    return texte[debut : fin + 2]


class GardeFouThermique(unittest.TestCase):
    """Second filet thermique : `bc250-thermal-guard`.

    Arrêté en plein throttle, il laissait le GPU bloqué sur le plafond de
    sécurité (1200 MHz) au lieu de rendre le plafond nominal (1850 MHz). Et son
    `find_hwmon()` prenait le premier capteur lisible, qui peut appartenir au
    Super I/O du ventilateur plutôt qu'à l'AMDGPU.
    """

    def setUp(self) -> None:
        self.script = _lire(ROLE / "files/bc250-thermal-guard")

    def test_find_hwmon_filtre_sur_amdgpu(self):
        capteur = _fonction_bash(self.script, "find_hwmon")
        # Le nom du device est lu puis comparé : c'est lui qui identifie le
        # capteur, pas l'ordre d'énumération des hwmon.
        self.assertIn("/name", capteur)
        self.assertRegex(capteur, r'\[ "\$name" = "amdgpu" \]')
        # Le contrôle du nom passe AVANT la sélection de temp1_input.
        self.assertLess(
            capteur.index('"amdgpu"'),
            capteur.index("temp1_input"),
            "amdgpu doit être vérifié avant de retenir temp1_input",
        )

    def test_trap_de_sortie_restaure_le_plafond_nominal(self):
        for signal in ("TERM", "INT"):
            self.assertRegex(
                self.script, rf"(?m)^trap 'on_stop {signal}' {signal}$"
            )
        # Le trap doit être armé avant la boucle de surveillance.
        self.assertLess(
            self.script.index("trap 'on_stop TERM'"),
            self.script.index("while :; do"),
        )

        arret = _fonction_bash(self.script, "on_stop")
        self.assertIn("restore_normal", arret)
        self.assertIn("throttled=0", arret)
        self.assertIn("exit 0", arret)

        restauration = _fonction_bash(self.script, "restore_normal")
        self.assertIn('set_range "$MIN_MHZ" "$MAX_NORMAL"', restauration)
        self.assertIn("throttled=0", restauration)

    def test_le_throttle_reste_arme(self):
        # Régression : la restauration ne doit pas avoir désarmé le plafond.
        evaluation = _fonction_bash(self.script, "evaluate")
        self.assertIn('set_range "$MIN_MHZ" "$MAX_SAFE"', evaluation)
        self.assertIn("throttled=1", evaluation)


class RedemarrageDuGardeFouThermique(unittest.TestCase):
    """Une unité ou un script modifié doit être rejoué tout de suite.

    Sans notification, le fichier était bien déposé sur la carte mais le
    service continuait de tourner avec l'ancienne version jusqu'au prochain
    redémarrage manuel.
    """

    def setUp(self) -> None:
        self.cooling = _lire(ROLE / "tasks/cooling.yml")
        self.handlers = _lire(ROLE / "handlers/main.yml")

    def test_script_et_unite_notifient_le_handler(self):
        for marqueur in (
            "dest: /usr/local/bin/bc250-thermal-guard",
            "src: bc250-thermal-guard.service.j2",
        ):
            bloc = _bloc_de_tache(self.cooling, marqueur)
            self.assertIn("notify: Redémarrer le garde-fou thermique", bloc)

    def test_handler_redemarre_l_unite(self):
        self.assertIn("- name: Redémarrer le garde-fou thermique", self.handlers)
        bloc = _bloc_de_tache(self.handlers, "Redémarrer le garde-fou thermique")
        self.assertIn("name: bc250-thermal-guard.service", bloc)
        self.assertIn("state: restarted", bloc)
        # Ne pas ressusciter le service chez qui l'a désactivé : `state:
        # restarted` démarre aussi une unité arrêtée.
        self.assertIn("bc250_thermal_guard_enabled | bool", bloc)


class PasDeVeille(unittest.TestCase):
    """Le firmware de la carte ne tient pas le S3 (constaté le 29/10/2026).

    Masquer les cibles systemd ne suffit pas : GNOME a son propre minuteur et

    continue d'appeler logind. Il faut que logind DÉCLARE ne pas savoir
    suspendre, sinon la machine part en veille et ne revient pas.
    """

    def test_taches_importees_et_taguees(self):
        principal = _lire(ROLE / "tasks/main.yml")
        self.assertIn("power.yml", principal)
        self.assertRegex(principal, r"import_tasks: power\.yml\n\s+tags: \[power\]")

    def test_sleep_conf_interdit_la_veille(self):
        taches = _lire(ROLE / "tasks/power.yml")
        self.assertIn("AllowSuspend=no", taches)
        self.assertIn("/etc/systemd/sleep.conf.d/", taches)
        # IdleAction=ignore : sans ça, logind suspend sur inactivité même
        # quand l'interface ne propose plus le bouton.
        self.assertIn("IdleAction=ignore", taches)

    def test_cibles_de_veille_masquees(self):
        taches = _lire(ROLE / "tasks/power.yml")
        for cible in ("sleep.target", "suspend.target", "hibernate.target", "hybrid-sleep.target"):
            self.assertIn(cible, taches)
        self.assertIn("masked: true", taches)

    def test_verifie_l_effet_au_lieu_de_le_supposer(self):
        # Un drop-in ignoré ne produit aucune erreur : seule la lecture de
        # CanSuspend dit si la configuration a été prise.
        taches = _lire(ROLE / "tasks/power.yml")
        self.assertIn("CanSuspend", taches)
        self.assertIn("ATTENTION", taches)


class ReconciliationEtOptimisations(unittest.TestCase):
    """Dérive réconciliée (gouverneur, fancurve) et optimisations d'inférence."""

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.cooling = _lire(ROLE / "tasks/cooling.yml")
        self.s2s = _lire(ROLE / "tasks/speech_to_speech.yml")
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_gouverneur_gere_et_table_presente(self):
        self.assertTrue((ROLE / "templates/cyan-skillfish-governor-smu.toml.j2").is_file())
        self.assertIn("cyan-skillfish-governor-smu.toml.j2", self.cooling)
        self.assertIn("bc250_governor_managed: true", self.defauts)
        self.assertIn("bc250_governor_safe_points:", self.defauts)

    def test_fancurve_chemin_aligne(self):
        unite = _lire(ROLE / "templates/bc250-fancurve.service.j2")
        self.assertIn("dest: /usr/local/bin/bc250-fancurve.py", self.cooling)
        self.assertIn("ExecStart=/usr/local/bin/bc250-fancurve.py", unite)

    def test_speech_a_la_demande_et_sudoers_valide(self):
        self.assertTrue((ROLE / "templates/bc250-speech.j2").is_file())
        self.assertIn("bc250_s2s_on_demand: true", self.defauts)
        self.assertIn("src: bc250-speech.j2", self.s2s)
        self.assertIn("validate: /usr/sbin/visudo -cf %s", self.s2s)
        self.assertIn("bc250_s2s_on_demand | bool", self.s2s)

    def test_reglages_inference_dans_defaults_et_llama_swap(self):
        for var in (
            "bc250_fast_ubatch:",
            "bc250_prompt_cache_reuse:",
            "bc250_spec_ngram_enabled:",
        ):
            self.assertIn(var, self.defauts)
        self.assertIn("--cache-reuse {{ bc250_prompt_cache_reuse }}", self.swap)
        self.assertIn("--spec-type ngram-mod", self.swap)
        self.assertIn("--ubatch-size {{ bc250_fast_ubatch }}", self.swap)
