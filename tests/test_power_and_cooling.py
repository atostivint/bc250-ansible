"""Refroidissement, ventilo, gouverneur GPU et gestion de l'énergie.

Le firmware de la carte ne tient pas le S3 : masquer les cibles systemd ne
suffit pas, GNOME a son propre minuteur et continue d'appeler logind. Il faut
que logind DÉCLARE ne pas savoir suspendre. Côté refroidissement, la table du
gouverneur et la fancurve sont réconciliées depuis le rôle, pas posées à la
main.
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import RACINE, ROLE, _lire, _lire_defauts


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

    def test_handler_ne_ressuscite_pas_l_unite_si_desactivee(self):
        # `state: restarted` démarre aussi une unité arrêtée : le handler doit
        # donc être conditionné, sinon il relance la ventilation chez qui l'a
        # désactivée (la tâche « Courbe de ventilation active » la laisse
        # `stopped`). Dette de review TASK-008.
        bloc = _bloc_de_tache(self.handlers, "Redémarrer la courbe de ventilation")
        self.assertIn("name: bc250-fancurve.service", bloc)
        self.assertIn("state: restarted", bloc)
        self.assertIn("when: bc250_fan_curve_enabled | bool", bloc)
        # La variable conditionnée existe bien dans les defaults du rôle.
        self.assertIn("\nbc250_fan_curve_enabled: true\n", _lire_defauts())

    def test_meme_garde_sur_le_handler_thermique(self):
        # Sanity : le pattern conditionnel du garde-fou (TASK-009) ne doit pas
        # régresser en même temps.
        bloc = _bloc_de_tache(self.handlers, "Redémarrer le garde-fou thermique")
        self.assertIn("when: bc250_thermal_guard_enabled | bool", bloc)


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


def _tableau_bash(texte: str, nom: str) -> list[str]:
    """Entrées d'un tableau bash `nom=( … )`, lues en texte.

    Chaque entrée est écrite soit `"valeur"`, soit `'motif'`, suivie au besoin
    d'un commentaire de fin de ligne. Le tableau se termine par une accolade
    ronde seule en colonne 0. Aucun shell n'est invoqué (voir
    `.orchestrator/decisions.md`, décision 4).
    """
    debut = texte.find(f"{nom}=(")
    if debut < 0:
        raise AssertionError(f"tableau {nom} absent du script")
    debut = texte.index("(", debut) + 1
    fin = texte.find("\n)", debut)
    if fin < 0:
        raise AssertionError(f"tableau {nom} non fermé")
    entrees = []
    for ligne in texte[debut:fin].splitlines():
        ligne = ligne.strip()
        if not ligne:
            continue
        for guillemet in ('"', "'"):
            if ligne.startswith(guillemet):
                entrees.append(ligne[1 : ligne.index(guillemet, 1)])
                break
        else:
            entrees.append(ligne.split()[0])
    return entrees


# Motif de `comm` attendu par moteur natif : le nom du processus, tel que le
# noyau l'expose (tronqué à 15 caractères).
_MOTEURS_NATIFS = {
    "llama-server": "llama-server*",
    "llama-swap": "llama-swap*",
    "whisper-server": "whisper-server*",
    "audiocpp_server": "audiocpp_server*",
    "sd-server": "sd-server*",
}
# Servis par un interpréteur Python : `comm` vaut `python3` pour les deux, seule
# la sous-chaîne de ligne de commande les distingue.
_MOTEURS_PYTHON = {
    "clipstral_server": "clipstral_server.py",
    "speech-to-speech": "speech-to-speech",
}


class DocumentationDuGouverneur(unittest.TestCase):
    """Le README annonçait encore 2000 MHz @ 960 mV alors que le rôle a ramené
    le plafond à 1850 MHz @ 930 mV le 05/12/2026 (48 throttles, pics à 101 °C).

    La doc est dérivée des defaults pour qu'elle ne reparte pas en arrière.
    """

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.readme = _lire(RACINE / "README.md")
        self.plafond = int(
            re.search(r"(?m)^bc250_governor_max_mhz:\s*(\d+)\s*$", self.defauts).group(1)
        )
        palier = re.search(
            rf"(?m)^\s*- \{{ frequency: {self.plafond}, voltage: (\d+) \}}\s*$",
            self.defauts,
        )
        self.assertIsNotNone(
            palier, f"palier de tension {self.plafond} MHz absent des defaults"
        )
        self.tension = int(palier.group(1))

    def test_readme_annonce_le_plafond_et_la_tension_reels(self):
        self.assertEqual(self.plafond, 1850)
        self.assertEqual(self.tension, 930)
        self.assertIn(f"**{self.plafond} MHz @ {self.tension} mV**", self.readme)
        self.assertNotIn("2000 MHz @ 960 mV", self.readme)


class ParametresDeRampeDuGouverneur(unittest.TestCase):
    """#359 : le débit de montée du gouverneur est paramétrable sans changer
    le défaut déployé.

    Les resets matériels du 26–27/12/2026 sont survenus notamment ~20–30 s
    après le démarrage d'un llama-bench (montée en charge brutale). Le rôle
    expose donc le burst et la fenêtre de burst pour permettre un essai borné
    (ex. burst=20) sans toucher au template ; les valeurs par défaut restent
    exactement celles déployées (1 / 50 MHz/ms, 60 échantillons) tant
    qu'aucune mesure carte ne justifie un changement.
    """

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.gouverneur = _lire(
            ROLE / "templates/cyan-skillfish-governor-smu.toml.j2"
        )

    def test_defauts_identiques_aux_valeurs_deployees(self):
        for reglage in (
            "bc250_governor_ramp_normal: 1",
            "bc250_governor_ramp_burst: 50",
            "bc250_governor_burst_samples: 60",
        ):
            self.assertRegex(self.defauts, rf"(?m)^{re.escape(reglage)}$")

    def test_le_template_utilise_les_variables(self):
        self.assertIn(
            "normal = {{ bc250_governor_ramp_normal }}", self.gouverneur
        )
        self.assertIn(
            "burst = {{ bc250_governor_ramp_burst }}", self.gouverneur
        )
        self.assertIn(
            "burst-samples = {{ bc250_governor_burst_samples }}", self.gouverneur
        )
        # Aucune valeur de rampe ne doit rester figée dans le template : sinon
        # une variable de groupe ne serait jamais prise en compte.
        for litteral in ("normal = 1", "burst = 50", "burst-samples = 60"):
            self.assertNotIn(litteral, self.gouverneur)


class SurveillanceDesMoteursAvantExtinction(unittest.TestCase):
    """`bc250-busy` autorise l'extinction : il doit voir TOUS les moteurs.

    Le script ne regardait que `llama-server`. Un appel à whisper.cpp, à
    audio.cpp, à `sd-server`, à Clipstral ou à `speech-to-speech` ne comptait
    donc pas comme du travail, et la carte pouvait être coupée en pleine
    transcription. Les chemins (modèles, téléchargements) et le disque étaient
    figés : ils viennent désormais des variables du rôle, et le périphérique
    bloc est retrouvé à l'exécution (le M.2 peut changer de nom selon le port
    occupé et l'ordre de probe du noyau).
    """

    def setUp(self) -> None:
        self.script = _lire(ROLE / "templates/bc250-busy.sh.j2")
        self.libelles = _tableau_bash(self.script, "BACKEND_LABELS")
        self.comm = _tableau_bash(self.script, "BACKEND_COMM_PATTERNS")
        self.cmdline = _tableau_bash(self.script, "BACKEND_CMDLINE_PATTERNS")

    def test_tous_les_moteurs_sont_surveilles(self):
        attendus = set(_MOTEURS_NATIFS) | set(_MOTEURS_PYTHON)
        self.assertEqual(set(self.libelles), attendus)
        # Le message de refus nomme le moteur : sans libellé, la passerelle ne
        # peut plus expliquer pourquoi elle a gardé la carte allumée.
        for moteur in attendus:
            self.assertIn(moteur, self.script)

    def test_motifs_alignes_et_et_deux_formes(self):
        self.assertEqual(len(self.libelles), len(self.comm))
        self.assertEqual(len(self.libelles), len(self.cmdline))
        for i, moteur in enumerate(self.libelles):
            if moteur in _MOTEURS_NATIFS:
                # Binaire natif : `comm` suffit, pas de motif de ligne de
                # commande (le fichier ne doit pas être relu pour rien).
                self.assertEqual(self.comm[i], _MOTEURS_NATIFS[moteur])
                self.assertEqual(self.cmdline[i], "")
            else:
                # Interpréteur : `comm` reste le motif de python, et c'est la
                # sous-chaîne de ligne de commande qui identifie le moteur.
                self.assertRegex(self.comm[i], r"^python\*$")
                self.assertEqual(self.cmdline[i], _MOTEURS_PYTHON[moteur])

    def test_les_deux_formes_doivent_concorder(self):
        # Régression : un ET relâché en OU faisait compter un unique processus
        # Python pour TOUS les moteurs servis par Python.
        corps = _fonction_bash(self.script, "sample_backends")
        self.assertIn("BACKEND_COMM_PATTERNS[i]", corps)
        self.assertIn("BACKEND_CMDLINE_PATTERNS[i]", corps)
        self.assertLess(
            corps.index("BACKEND_CMDLINE_PATTERNS[i]"),
            corps.index("backend_cpu_us[i]=$(( backend_cpu_us[i] + ticks ))"),
            "la ligne de commande doit être vérifiée avant de compter le CPU",
        )
        self.assertIn("/cmdline", corps)

    def test_cpu_de_chaque_moteur_est_mesure_entre_deux_echantillons(self):
        self.assertEqual(
            self.script.count("\nsample_backends\n"),
            2,
            "deux appels sont nécessaires pour obtenir une consommation par seconde",
        )
        self.assertIn('t0_backends=("${backend_cpu_us[@]}")', self.script)
        self.assertIn("INFER_CPU_US", self.script)

    def test_aucun_chemin_ni_disque_en_dur(self):
        self.assertNotIn("/var/lib/bc250", self.script)
        self.assertNotIn("nvme0n1", self.script)
        for var in ("{{ bc250_base_dir }}", "{{ bc250_models_dir }}", "{{ bc250_downloads_dir }}"):
            self.assertIn(var, self.script)

    def test_disque_detecte_a_l_execution(self):
        detection = _fonction_bash(self.script, "disk_of")
        # Point de montage -> périphérique -> disque parent : les compteurs du
        # disque couvrent alors toutes ses partitions.
        self.assertIn("findmnt -T", detection)
        self.assertIn("lsblk -no PKNAME", detection)
        # Un montage non bloc (tmpfs, overlay) ne doit pas produire un nom
        # bidon : l'appelant retombe sur un autre chemin.
        self.assertIn("case \"$src\" in /dev/*)", detection)
        # Le disque retenu est celui des données du rôle, pas un nom figé.
        self.assertRegex(
            self.script,
            r'for dir in "\$MODELS" "\$DOWNLOADS" "\$BASE"; do\n  disk=\$\(disk_of "\$dir"\)',
        )
        self.assertIn('disk_label="les disques physiques"', self.script)

    def test_ecritures_lues_sur_le_disque_detecte(self):
        compteur = _fonction_bash(self.script, "sectors_written")
        self.assertIn("/proc/diskstats", compteur)
        self.assertIn('disque="${disk:-}"', compteur)
        self.assertIn(r"/^(loop|ram|zram|sr|fd)/", compteur)
        # Repli : sans disque identifiable, on surveille tous les disques
        # physiques plutôt que de rendre « libre » par accident.
        self.assertIn('if (disque != "") { if ($3 != disque) next }', compteur)
        self.assertIn('reasons+=("$write_kb Kio/s écrits sur $disk_label")', self.script)


def _valeur_defaut(defauts: str, nom: str) -> float:
    """Lit une valeur numérique des defaults en texte, sans PyYAML."""
    correspondance = re.search(rf"(?m)^{re.escape(nom)}:\s*([0-9.]+)", defauts)
    if correspondance is None:
        raise AssertionError(f"{nom} absent des defaults")
    return float(correspondance.group(1))


class ReactiviteDeLaCourbeSousChargeSoutenue(unittest.TestCase):
    """Banc du 2026-12-20 : 57 -> 90 °C en ~16 s sous 150-163 W.

    La boucle était figée à INTERVAL=3 s, GAIN=4 et EMERGENCY=88 °C : elle
    montait après le déclenchement du garde-fou (THROTTLE_C=90), qui verrouillait
    le GPU à 1200 MHz. Les trois constantes passent désormais par des variables
    du rôle, l'urgence étant avancée sous les 85 °C du gouverneur. En régime
    soutenu le PWM sature déjà à 255 : le gain porte sur le transitoire, pas sur
    la capacité de refroidissement.
    """

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.courbe = _lire(ROLE / "templates/bc250-fancurve.py.j2")

    def test_les_trois_variables_sont_dans_les_defaults(self):
        for variable, valeur in (
            ("bc250_fan_interval_s", "1.0"),
            ("bc250_fan_gain", "8.0"),
            ("bc250_fan_emergency_c", "82.0"),
        ):
            self.assertRegex(
                self.defauts,
                rf"(?m)^{variable}: {re.escape(valeur)}$",
                f"{variable} doit valoir {valeur} par défaut",
            )

    def test_le_template_utilise_les_variables(self):
        for variable in ("interval_s", "gain", "emergency_c"):
            self.assertIn("{{ bc250_fan_" + variable + " }}", self.courbe)
        for ligne_en_dur in ("INTERVAL = 3.0", "GAIN = 4.0", "EMERGENCY = 88.0"):
            self.assertNotIn(ligne_en_dur, self.courbe)

    def test_urgence_est_strictement_sous_les_seuils_de_throttle(self):
        urgence = _valeur_defaut(self.defauts, "bc250_fan_emergency_c")
        self.assertLess(urgence, 85, "doit précéder le throttle 85 °C du gouverneur")
        self.assertLess(
            urgence,
            _valeur_defaut(self.defauts, "bc250_thermal_guard_throttle_c"),
            "doit précéder le THROTTLE_C=90 du garde-fou",
        )

    def test_urgence_force_le_plafond_pwm(self):
        self.assertIn("CEILING = 255", self.courbe)
        self.assertIn("target = CEILING if temp >= EMERGENCY else", self.courbe)

    def test_garde_fous_preserves(self):
        # Résolution des capteurs par nom : les indices hwmon bougent au reboot.
        for capteur in ("nct6686", "amdgpu", "k10temp"):
            self.assertIn(f'find_hwmon("{capteur}")', self.courbe)
        # Failsafe lecture capteur : PWM au plafond.
        self.assertIn("write_int(PWM, CEILING)", self.courbe)
        # Restauration du mode firmware à la sortie, sur les deux signaux.
        self.assertIn("AUTO_ENABLE = 2", self.courbe)
        self.assertIn("write_int(PWM_EN, AUTO_ENABLE)", self.courbe)
        for signal in ("SIGTERM", "SIGINT"):
            self.assertIn(f"signal.signal(signal.{signal}, restore_auto)", self.courbe)


class CorrectifAcpiCstatesPstates(unittest.TestCase):
    """#367 : candidat ACPI C-states/P-states (e-tho/bc250-acpi-fix) désactivé.

    Le correctif tiers est épinglé (release v1.1.1 + SHA256), ne s'exécute
    jamais sans opt-in explicite (bc250_acpi_fix_enabled: false), sauvegarde
    grub.cfg/grubenv avant de régénérer la configuration, et ne redémarre ni
    ne touche au SMU/PCI. Aucun test matériel n'a été fait : le rapport porte
    le plan Phase 1/Phase 2, les garde-fous et le rollback.
    """

    ATTENDUS_DEFAUTS = {  # noqa: RUF012
        "bc250_acpi_fix_version": "v1.1.1",
        "bc250_acpi_fix_cpio_sha256": (
            "b2f5cd6279ef5992f6482a1702e1dd5c0ebeeaf950fde487d7556ef7a291956b"
        ),
        "bc250_acpi_fix_cpio_path": "/boot/acpi_override.cpio",
        "bc250_acpi_fix_grub_value": "../../acpi_override.cpio",
    }

    # Tailles et SHA256 des assets de la release v1.1.1 (API GitHub), cités
    # dans le rapport d'audit avec les trois tables SSDT.
    ASSETS_RELEASE = (
        "3 584 o",
        "1 019 o",
        "1 339 o",
        "60 o",
        "9cfc1a254ea8814988d5a700e2dba8ebbe4f290a3895435512ea8afa3ba6a46f",
        "cb3c96c622d2d653777020283c434f92c26bf2c83502a27d9a398f98424a771f",
        "c219ce775476725d49739024e149556228436a1c3faf0768a7c3eff9d85f66c2",
    )

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.taches = _lire(ROLE / "tasks/acpi.yml")
        self.principal = _lire(ROLE / "tasks/main.yml")
        self.rapport = _lire(RACINE / "docs/bc250/issue-367-acpi-undervolt.md")
        self.blocs = self.taches.split("\n- name:")[1:]
        # Lignes de code hors commentaires : les commentaires expliquent le
        # rollback (« puis redémarrer ») sans qu'aucune tâche ne redémarre.
        self.code = "\n".join(
            ligne
            for ligne in self.taches.splitlines()
            if not ligne.lstrip().startswith("#")
        )

    def test_desactive_par_defaut_et_epingle(self):
        self.assertRegex(self.defauts, r"(?m)^bc250_acpi_fix_enabled: false$")
        for variable, valeur in self.ATTENDUS_DEFAUTS.items():
            self.assertRegex(
                self.defauts,
                rf'(?m)^{variable}: "?{re.escape(valeur)}"?$',
                f"{variable} doit valoir {valeur}",
            )
        self.assertIn(
            'bc250_acpi_fix_cpio_url: "https://github.com/e-tho/bc250-acpi-fix/'
            'releases/download/{{ bc250_acpi_fix_version }}/acpi_override.cpio"',
            self.defauts,
        )
        # Jamais de pointeur mouvant sur la release.
        self.assertNotIn("releases/latest", self.defauts)

    def test_toutes_les_taches_sont_conditionnees(self):
        self.assertGreaterEqual(len(self.blocs), 6)
        for bloc in self.blocs:
            nom = bloc.splitlines()[0].strip()
            self.assertIn("when:", bloc, f"tâche sans condition : {nom}")
            self.assertIn(
                "bc250_acpi_fix_enabled | bool",
                bloc,
                f"tâche non conditionnée au booléen d'opt-in : {nom}",
            )

    def test_aucun_redemarrage_ni_smu_ni_pci(self):
        self.assertNotIn("ansible.builtin.systemd", self.code)
        self.assertNotIn("ansible.builtin.reboot", self.code)
        self.assertNotIn("ansible.builtin.service", self.code)
        for interdit in (
            "reboot",
            "shutdown",
            "poweroff",
            "systemctl",
            "bc250_smu",
            "bc250-detect",
            "bc250-apply",
            "modprobe",
            "insmod",
            "rmmod",
            "/dev/cpu",
            "0xb8",
            "0x50",
            "0x8f",
        ):
            self.assertNotIn(
                interdit,
                self.code.lower(),
                f"le candidat ne doit pas contenir {interdit!r}",
            )
        # Les deux seules commandes sont la lecture de grubenv et la
        # régénération GRUB de Bazzite.
        commandes = re.findall(r"ansible\.builtin\.command:", self.code)
        self.assertEqual(len(commandes), 2)
        self.assertIn("cmd: grub2-editenv /boot/grub2/grubenv list", self.code)
        self.assertIn("cmd: /usr/bin/ujust regenerate-grub", self.code)

    def test_telechargement_epingle_sha256_dans_boot(self):
        bloc = _bloc_de_tache(self.taches, "ansible.builtin.get_url")
        self.assertIn('checksum: "sha256:{{ bc250_acpi_fix_cpio_sha256 }}"', bloc)
        self.assertIn('dest: "{{ bc250_acpi_fix_cpio_path }}"', bloc)
        self.assertIn("owner: root", bloc)
        self.assertIn('mode: "0644"', bloc)
        self.assertIn("bc250_acpi_fix_enabled | bool", bloc)
        # Valeur GRUB relative à /boot/grub2 → /boot/acpi_override.cpio.
        self.assertEqual(
            self.ATTENDUS_DEFAUTS["bc250_acpi_fix_grub_value"],
            "../../"
            + self.ATTENDUS_DEFAUTS["bc250_acpi_fix_cpio_path"].rsplit("/", 1)[1],
        )

    def test_sauvegarde_grub_cfg_et_grubenv(self):
        repertoire = _bloc_de_tache(self.taches, "path: /var/backups/bc250-acpi")
        self.assertIn("state: directory", repertoire)
        # Les attributs d'origine sont relevés avant copie : aucun mode en dur,
        # pour que `cp -a` du .orig restaure exactement le fichier d'origine.
        releve = _bloc_de_tache(self.taches, "ansible.builtin.stat")
        self.assertIn("register: bc250_acpi_grub_files", releve)
        for chemin in ("/boot/grub2/grub.cfg", "/boot/grub2/grubenv"):
            self.assertIn(chemin, releve)
        copie = _bloc_de_tache(self.taches, "ansible.builtin.copy")
        self.assertIn("remote_src: true", copie)
        self.assertIn("force: false", copie)
        self.assertIn('src: "{{ item.item }}"', copie)
        self.assertIn('owner: "{{ item.stat.pw_name }}"', copie)
        self.assertIn('group: "{{ item.stat.gr_name }}"', copie)
        self.assertIn('mode: "{{ item.stat.mode }}"', copie)
        self.assertIn("bc250_acpi_grub_files.results | default([])", copie)
        self.assertNotIn("0600", self.taches)
        # Le rollback du rapport restaure ces sauvegardes avec `cp -a`
        # (propriétaire, groupe et mode d'origine préservés, pas de 0600 forcé).
        self.assertIn("/var/backups/bc250-acpi/grub.cfg.orig", self.rapport)
        self.assertIn("/var/backups/bc250-acpi/grubenv.orig", self.rapport)
        self.assertIn(
            "sudo cp -a /var/backups/bc250-acpi/grub.cfg.orig /boot/grub2/grub.cfg",
            self.rapport,
        )
        self.assertIn(
            "sudo cp -a /var/backups/bc250-acpi/grubenv.orig /boot/grub2/grubenv",
            self.rapport,
        )
        self.assertNotIn("install -m 0600", self.rapport)
        self.assertIn("modes-avant.txt", self.rapport)

    def test_variable_grub_et_regeneration_sur_changement(self):
        variable = _bloc_de_tache(self.taches, "ansible.builtin.lineinfile")
        self.assertIn("path: /etc/default/grub", variable)
        self.assertIn("create: true", variable)
        self.assertIn("regexp: '^GRUB_EARLY_INITRD_LINUX_CUSTOM='", variable)
        self.assertIn(
            "line: 'GRUB_EARLY_INITRD_LINUX_CUSTOM=\"{{ bc250_acpi_fix_grub_value }}\"'",
            variable,
        )
        lecture = _bloc_de_tache(self.taches, "grub2-editenv /boot/grub2/grubenv list")
        self.assertIn("changed_when: false", lecture)
        regeneration = _bloc_de_tache(self.taches, "/usr/bin/ujust regenerate-grub")
        self.assertIn("changed_when:", regeneration)
        # Pas de régénération à chaque apply : seulement si le cpio ou la
        # variable a changé, ou si early_initrd manque dans grubenv.
        self.assertIn("bc250_acpi_cpio is changed", regeneration)
        self.assertIn("bc250_acpi_grub_var is changed", regeneration)
        self.assertIn("early_initrd=", regeneration)
        self.assertIn("bc250_acpi_grubenv.stdout", regeneration)
        self.assertIn("bc250_acpi_fix_enabled | bool", regeneration)

    def test_import_tague_dans_tasks_main(self):
        self.assertRegex(
            self.principal,
            r"import_tasks: acpi\.yml\n\s+tags: \[acpi\]",
        )
        self.assertLess(
            self.principal.index("import_tasks: power.yml"),
            self.principal.index("import_tasks: acpi.yml"),
        )

    def test_yaml_valide_si_pyyaml_disponible(self):
        # La CI n'installe ni Ansible ni PyYAML (décision 4) : la validation
        # YAML complète est faite hors tests quand PyYAML est présent.
        import importlib.util

        if importlib.util.find_spec("yaml") is None:
            self.skipTest("PyYAML absent : validation YAML faite hors tests")
        import yaml

        attendus = {
            ROLE / "defaults/main/40_cooling_and_power.yml": dict,
            ROLE / "tasks/acpi.yml": list,
            ROLE / "tasks/main.yml": list,
        }
        for chemin, type_attendu in attendus.items():
            with self.subTest(fichier=chemin.name):
                self.assertIsInstance(yaml.safe_load(_lire(chemin)), type_attendu)

    def test_rapport_audit_plan_et_limites(self):
        for fragment in (
            "Phase 1",
            "Phase 2",
            "Garde-fous absolus",
            "Rollback exact",
            "Limites et éléments non vérifiés",
            "bc250_acpi_fix_enabled: false",
            "e-tho/bc250-acpi-fix",
            "v1.1.1",
            "0x414",
            "25b4153",  # revert C3 (freezes)
            "ujust regenerate-grub",
            "GRUB_EARLY_INITRD_LINUX_CUSTOM",
            "bc250_smu_oc",
            "1300 mV",
            "3500",
            "1120",
            "1080",
            "1040",
            "flock",
            "cyan-skillfish-governor-smu",
            "non testé",
        ):
            self.assertIn(
                fragment, self.rapport, f"le rapport doit documenter {fragment!r}"
            )
        for fragment in self.ASSETS_RELEASE:
            self.assertIn(fragment, self.rapport)
        self.assertIn(self.ATTENDUS_DEFAUTS["bc250_acpi_fix_cpio_sha256"], self.rapport)
        # Revue appariée : le dépôt e-tho/bc250-acpi-fix compte 5 commits
        # (8a49762, 25b4153, 5fafc82, 3246a3e, 4364b3a), pas 6.
        self.assertIn("5 commits", self.rapport)
        self.assertNotIn("6 commits", self.rapport)
        # Rollback : `cp -a` préserve les attributs d'origine, jamais install -m.
        self.assertIn("sudo cp -a /var/backups/bc250-acpi/grub.cfg.orig", self.rapport)
        self.assertIn("sudo cp -a /var/backups/bc250-acpi/grubenv.orig", self.rapport)
        self.assertNotIn("install -m 0600", self.rapport)
