"""Télémétrie MQTT : capteur de température poussé vers Home Assistant.

Le capteur est né d'un script posé à la main, perdu au reinstall. Deux
invariants ne se voient pas dans un diff : aucun identifiant MQTT ne doit
entrer dans le dépôt (le script lit un fichier 0600 sur la carte), et la
cadence doit être VÉRIFIÉE sur le minuteur chargé, pas seulement écrite dans
l'unité (un fichier corrigé sans daemon-reload reste à 30 s en mémoire).
"""

from __future__ import annotations

import unittest

from tests._helpers import ROLE, _lire, _lire_defauts


class TelemetrieMqtt(unittest.TestCase):
    """Le capteur HA est né d'un script posé à la main, perdu au reinstall.

    Le rôle le reprend le 16/11/2026. Deux invariants ne se voient pas dans un
    diff : (1) aucun identifiant MQTT ne doit entrer dans le dépôt — le script
    lit un fichier 0600 sur la carte, (2) la cadence doit être VÉRIFIÉE sur le
    minuteur chargé, pas seulement écrite dans l'unité (un fichier corrigé sans
    daemon-reload reste à 30 s en mémoire).
    """

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.taches = _lire(ROLE / "tasks/telemetry.yml")
        self.principal = _lire(ROLE / "tasks/main.yml")
        self.script = _lire(ROLE / "files/bc250-mqtt-temp.py")

    def test_importe_et_tagge(self):
        self.assertIn("import_tasks: telemetry.yml", self.principal)
        self.assertRegex(self.principal, r"import_tasks: telemetry\.yml\n\s+tags: \[telemetry\]")
        self.assertRegex(self.defauts, r"bc250_temp_enabled:\s*true")

    def test_cadence_15s_et_unites_derivees(self):
        self.assertRegex(self.defauts, r'bc250_temp_interval:\s*"15s"')
        for cle in ("bc250_temp_user:", "bc250_temp_user_home:", "bc250_temp_unit_dir:", "bc250_temp_env_file:"):
            self.assertIn(cle, self.defauts)
        for fragment in ("OnUnitActiveSec={{ bc250_temp_interval }}", "AccuracySec=3s", "Persistent=true"):
            self.assertIn(fragment, _lire(ROLE / "templates/bc250-temp.timer.j2"))

    def test_aucun_identifiant_dans_le_depot(self):
        # Le script porte des NOMS de variables, jamais de valeurs. Un mot de
        # passe ou un jeton collé ici serait publié dans le dépôt d'infra.
        self.assertIn('cfg["MQTT_PASS"]', self.script)
        self.assertNotRegex(self.script, r"MQTT_PASS\s*=\s*['\"]\S+")
        # Les COMMENTAIRES peuvent nommer le fichier, les tâches non : une
        # valeur codée en dur contournerait bc250_temp_env_file et risquerait
        # d'écraser les identifiants.
        lignes_actives = "\n".join(
            line for line in self.taches.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertNotIn("mqtt.env", lignes_actives.replace("bc250_temp_env_file", ""))
        # Le rôle ne fait QUE statuer sur la présence du fichier : pas de slurp,
        # pas de template qui écrirait des identifiants.
        self.assertIn("ansible.builtin.stat", lignes_actives)
        self.assertNotIn("ansible.builtin.slurp", self.taches)
        self.assertNotIn("auth/long_lived_access_token", self.taches)

    def test_absence_d_identifiants_fait_echouer_le_run(self):
        bloc = self.taches.split("Identifiants MQTT absents")[1].split("- name:")[0]
        self.assertIn("ansible.builtin.fail", bloc)
        self.assertIn("when: not bc250_temp_env_stat.stat.exists", bloc)

    def test_compte_humain_pas_compte_de_service(self):
        self.assertRegex(self.defauts, r'bc250_temp_user:\s*"\{\{\s*bc250_desktop_user\s*\}\}"')
        self.assertIn("XDG_RUNTIME_DIR=/run/user/{{ bc250_temp_uid }}", self.taches)
        self.assertIn("runuser", self.taches)
        # Le handler générique vise le bus de bc250-llm : il ne peut pas
        # recharger une unité qui tourne sous le compte bureau.
        handlers = _lire(ROLE / "handlers/main.yml")
        self.assertIn("Recharger systemd (unité utilisateur télémétrie)", handlers)
        self.assertIn("Redémarrer le minuteur de télémétrie", handlers)

    def test_l_effet_est_verifie_pas_le_fichier(self):
        self.assertIn("TimersMonotonic", self.taches)
        self.assertIn("ansible.builtin.assert", self.taches)
        self.assertIn("OnUnitActiveUSec=", self.taches)
        self.assertIn("enable-linger", self.taches)
        self.assertIn("'Linger=yes' not in bc250_temp_linger.stdout", self.taches)

    def test_ancien_drop_in_retire(self):
        self.assertIn("bc250-temp.timer.d/10-interval.conf", self.taches)
        self.assertIn("state: absent", self.taches)

    def test_le_registre_ne_crase_pas_le_boolean_de_configuration(self):
        # `bc250_temp_enabled` est la variable de configuration lue par main.yml
        # et report.yml. Un `register:` du même nom la remplace par un dict de
        # résultat et casse le rapport (trouvé par la revue par paire).
        self.assertNotIn("register: bc250_temp_enabled", self.taches)
        self.assertIn("register: bc250_temp_timer_enabled", self.taches)
        self.assertIn("bc250_temp_timer_enabled.stdout | default('')", self.taches)

    def test_droits_des_identifiants_verifies_sans_lire_le_contenu(self):
        # Un fichier 0644 exposerait le mot de passe MQTT à tous les comptes.
        bloc = self.taches.split("Identifiants MQTT lisibles seulement")[1].split("- name:")[0]
        for champ in ("stat.mode", "stat.pw_name", "stat.gr_name"):
            self.assertIn(champ, bloc)
        self.assertIn("'0600'", bloc)
        self.assertNotIn("slurp", bloc)

    def test_rapport_survit_a_un_tag_telemetry_skippe(self):
        # Avec --skip-tags telemetry, bc250_temp_active n'existe pas : le
        # rapport doit défauter le parent avant de lire .stdout.
        rapport = _lire(ROLE / "tasks/report.yml")
        self.assertIn("(bc250_temp_active | default({})).stdout", rapport)
        self.assertIn("bc250_temp_env_stat is defined", rapport)

    def test_script_rendu_identique_a_la_carte(self):
        # Empreinte relevée sur la carte le 16/11/2026. Si le fichier du rôle
        # diverge, un apply écraserait un script qui fonctionne.
        import hashlib

        digest = hashlib.sha256((ROLE / "files/bc250-mqtt-temp.py").read_bytes()).hexdigest()
        self.assertEqual(
            digest,
            "dc0d2afd705f9f2d4c923b2bd41f7d03b3297c862e200f233519d885cdd4e407",
        )
