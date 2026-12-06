"""Télémétrie MQTT : capteur de température poussé vers Home Assistant.

Le capteur est né d'un script posé à la main, perdu au reinstall. Deux
invariants ne se voient pas dans un diff : aucun identifiant MQTT ne doit
entrer dans le dépôt (le script lit un fichier 0600 sur la carte), et la
cadence doit être VÉRIFIÉE sur le minuteur chargé, pas seulement écrite dans
l'unité (un fichier corrigé sans daemon-reload reste à 30 s en mémoire).
"""

from __future__ import annotations

import ast
import importlib.util
import pathlib
import re
import tempfile
import unittest

from tests._helpers import ROLE, _lire, _lire_defauts

SCRIPT = ROLE / "files/bc250-mqtt-temp.py"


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
        self.script = _lire(SCRIPT)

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

    def _arbre(self) -> ast.Module:
        return ast.parse(self.script)

    def _fonction(self, nom: str) -> ast.FunctionDef:
        for noeud in ast.walk(self._arbre()):
            if isinstance(noeud, ast.FunctionDef) and noeud.name == nom:
                return noeud
        self.fail(f"fonction {nom}() absente du script")

    def test_script_lit_le_sysfs_sans_forker_rocm_smi(self):
        # L'hôte est Vulkan-only : `rocm-smi` échoue à chaque passage. Forker
        # un binaire qui échoue toutes les 15 s coûtait un process raté avant
        # la même lecture sysfs — la température vient donc de l'amdgpu hwmon,
        # et le script ne lance plus aucun sous-processus.
        self.assertIn('SENSOR_GLOB = "card*/device/hwmon/hwmon*/temp1_input"', self.script)
        self.assertIn('PREFERRED_HWMON = "amdgpu"', self.script)
        # Le nom peut rester dans la docstring (il explique la décision), jamais
        # comme commande lancée : plus de littéral ni d'import de sous-processus.
        self.assertNotIn('"rocm-smi"', self.script)
        self.assertNotIn("subprocess", self.script)
        # Aucun fork, même déguisé (os.system, os.popen, Popen, run, ...).
        lecture = self._fonction("read_temp")
        for noeud in ast.walk(lecture):
            if isinstance(noeud, ast.Call) and isinstance(noeud.func, ast.Attribute):
                self.assertNotIn(
                    noeud.func.attr,
                    {"run", "system", "popen", "Popen", "check_output", "call"},
                    f"read_temp() ne doit forker aucun processus (attribut {noeud.func.attr})",
                )
        # Le glob sysfs est bien la première chose que fait la lecture (après
        # sa docstring) : pas de sonde préalable, pas de fork d'essai.
        corps = [
            noeud
            for noeud in lecture.body
            if not (isinstance(noeud, ast.Expr) and isinstance(noeud.value, ast.Constant))
        ]
        self.assertIsInstance(corps[0], ast.Assign)
        self.assertIn("glob", ast.dump(corps[0]), "read_temp() doit commencer par le glob sysfs")

    def test_lecture_sysfs_rend_la_temperature_et_prefere_amdgpu(self):
        # Comportement réel, pas une empreinte : hwmon1 est l'amdgpu à 42 °C,
        # hwmon0 un autre capteur de la carte à 61,5 °C. L'ordre du glob met
        # hwmon0 en tête ; la préférence amdgpu doit rendre 42.0, pas 61.5.
        module = self._charger_script()
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            module.DRM = base
            self.assertIsNone(module.read_temp(), "aucun capteur : pas de température")
            self._capteur(base, "card0", "hwmon0", "acp", 61_500)
            self._capteur(base, "card0", "hwmon1", "amdgpu", 42_000)
            self.assertEqual(module.read_temp(), 42.0)
            # Un capteur amdgpu illisible ne doit pas masquer le repli.
            (base / "card0/device/hwmon/hwmon1/temp1_input").write_text("illisible", encoding="utf-8")
            self.assertEqual(module.read_temp(), 61.5)

    def _capteur(self, base: pathlib.Path, carte: str, hwmon: str, nom: str, millidegres: int) -> None:
        dossier = base / carte / "device" / "hwmon" / hwmon
        dossier.mkdir(parents=True, exist_ok=True)
        (dossier / "name").write_text(f"{nom}\n", encoding="utf-8")
        (dossier / "temp1_input").write_text(f"{millidegres}\n", encoding="utf-8")

    def _charger_script(self):
        spec = importlib.util.spec_from_file_location("bc250_mqtt_temp_test", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_aucune_adresse_de_broker_dans_le_depot(self):
        # Le broker vient de l'environnement (BC250_MQTT_BROKER) ou du fichier
        # 0600 ; une adresse par défaut dans le script pointerait une carte
        # réinstallée vers un broker qui n'est pas le sien, et entrerait dans git.
        self.assertEqual(
            re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", self.script),
            [],
            "aucune adresse IPv4 en dur dans le script",
        )
        self.assertIn('BROKER_ENV = "BC250_MQTT_BROKER"', self.script)
        self.assertIn("os.environ.get(BROKER_ENV)", self.script)
        # Pas de second argument à cfg.get("MQTT_HOST", <défaut>).
        self.assertNotRegex(self.script, r"MQTT_HOST\"\s*,")
        # Le port par défaut est le port MQTT standard, pas une valeur privée.
        self.assertIn("MQTT_PORT_DEFAULT = 1883", self.script)
        principal = self._fonction("main")
        self.assertIn("if not host:", ast.unparse(principal), "un broker absent doit arrêter le run")

    def test_le_contrat_du_capteur_est_preserve(self):
        # Ce que l'empreinte SHA256 protégeait vraiment : le topic retained, la
        # découverte HA et l'expiration. Un apply ne doit pas casser le capteur.
        for fragment in (
            'STATE_TOPIC = f"bc250/{NODE}/gpu_temp"',
            'STATUS_TOPIC = f"bc250/{NODE}/status"',
            'DISCOVERY_TOPIC = f"homeassistant/sensor/{NODE}/{UID}/config"',
            '"expire_after": 180',
            '"unique_id": UID',
            "mqtt.CallbackAPIVersion.VERSION2",
        ):
            self.assertIn(fragment, self.script)
        self.assertIn("qos=1, retain=True", self.script)
