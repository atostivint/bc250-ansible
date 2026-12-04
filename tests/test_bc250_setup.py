"""Le playbook de configuration BC-250 reste sûr sur une image atomique.

`test_bc250_node.py` verrouille le playbook de MESURE (lecture seule). Ici, ce
sont les invariants du playbook qui ÉCRIT (`bc250-setup.yml`) qu'on tient :

1. **Aucun `dnf`/`package`.** Bazzite est une image atomique : `ansible_pkg_mgr`
   remonte `dnf5`, un `dnf: name=…` sort en succès et ne persiste rien. Un rôle
   qui « installe » par dnf sur cet hôte ment sur son propre résultat.
2. **Tout artefact téléchargé est épinglé par SHA256.** Le rôle installe des
   binaires en root sur une carte sans Secure Boot : une URL sans condensat est
   une porte ouverte, et une version « latest » rend l'hôte non reproductible.
3. **Les gabarits référencés existent.** Un renommage de fichier ne se voit pas
   au lint ; il se voit au run, sur la cible, une fois le reste appliqué.
4. **Les étapes non automatisées restent écrites.** Gouverneur GPU, 40 CU,
   réglages par jeu : si le rapport cesse de les nommer, elles disparaissent du
   seul endroit qui les rappelle à l'opérateur.

Le test lit les fichiers en TEXTE : le job de CI n'installe ni
pyyaml ni ansible.
"""

from __future__ import annotations

import pathlib
import re
import unittest

RACINE = pathlib.Path(__file__).resolve().parents[1]
ROLE = RACINE / "roles/bc250_node"
PLAYBOOK = RACINE / "playbooks/bc250-setup.yml"

MODULES_INTERDITS = (
    "ansible.builtin.dnf",
    "ansible.builtin.dnf5",
    "ansible.builtin.package",
    "ansible.builtin.yum",
    "community.general.rpm_ostree_pkg",
)


def _lire(chemin: pathlib.Path) -> str:
    return chemin.read_text(encoding="utf-8")


def _fichiers_taches() -> dict[str, str]:
    return {p.name: _lire(p) for p in sorted((ROLE / "tasks").glob("*.yml"))}


class ImageAtomique(unittest.TestCase):
    """Sur Bazzite, un gestionnaire de paquets qui « réussit » ne persiste rien."""

    def setUp(self) -> None:
        self.taches = _fichiers_taches()

    def test_aucun_module_de_paquet(self):
        coupables = {
            nom: [m for m in MODULES_INTERDITS if m in texte]
            for nom, texte in self.taches.items()
        }
        coupables = {k: v for k, v in coupables.items() if v}
        self.assertEqual(
            coupables,
            {},
            f"module de paquet sur une image atomique (il ne persiste rien) : {coupables}",
        )

    def test_aucune_mise_a_jour_implicite(self):
        # `state: latest` sur une cible non reproductible = dérive silencieuse.
        for nom, texte in self.taches.items():
            self.assertNotIn(
                "state: latest",
                texte,
                f"{nom} : `state: latest` rend l'hôte non reproductible",
            )


class ApprovisionnementEpingle(unittest.TestCase):
    """Tout binaire installé en root doit être vérifié par condensat."""

    def setUp(self) -> None:
        self.texte = "\n".join(_fichiers_taches().values())

    def test_chaque_get_url_a_un_checksum(self):
        blocs = re.split(r"\n\s*- name:", self.texte)
        fautifs = []
        for bloc in blocs:
            if "ansible.builtin.get_url" not in bloc:
                continue
            if "checksum:" not in bloc:
                fautifs.append(bloc.strip().splitlines()[0][:80])
        self.assertEqual(fautifs, [], f"get_url sans checksum : {fautifs}")

    def test_les_checksums_sont_des_sha256(self):
        # Les tâches référencent une variable (`sha256:{{ bc250_..._sha256 }}`) :
        # le condensat vit dans defaults/main.yml. Ce test relie les deux bouts —
        # une variable renommée côté tâche, ou un condensat tronqué côté defaults,
        # échoue ici au lieu de faire télécharger sans vérifier sur la cible.
        defauts = _lire(ROLE / "defaults/main.yml")
        variables = re.findall(r"checksum:\s*\"sha256:\{\{\s*([a-z0-9_]+)\s*\}\}\"", self.texte)
        self.assertTrue(variables, "aucun checksum sha256 référencé par les tâches")
        for variable in variables:
            correspondance = re.search(rf'^{variable}:\s*"([^"]+)"', defauts, re.MULTILINE)
            self.assertIsNotNone(
                correspondance, f"{variable} utilisé comme checksum mais absent des defaults"
            )
            condensat = correspondance.group(1)
            self.assertRegex(
                condensat,
                r"^[0-9a-f]{64}$",
                f"{variable} n'est pas un sha256 complet : {condensat}",
            )

    def test_url_de_llama_cpp_porte_la_version_epinglee(self):
        defauts = _lire(ROLE / "defaults/main.yml")
        self.assertRegex(defauts, r'bc250_llama_version:\s*"b[0-9]+"')
        self.assertRegex(defauts, r'bc250_llama_sha256:\s*"[0-9a-f]{64}"')
        # L'URL doit se construire À PARTIR de la variable, jamais d'un « latest »
        # qui ferait changer le binaire sous les pieds d'un run à l'autre.
        self.assertIn("{{ bc250_llama_version }}", self.texte)
        self.assertNotIn("/releases/latest/download/", self.texte)


class GabaritsEtService(unittest.TestCase):
    def setUp(self) -> None:
        self.taches = "\n".join(_fichiers_taches().values())

    def test_les_gabarits_references_existent(self):
        references = set(re.findall(r"src:\s*([a-zA-Z0-9_.-]+\.j2)", self.taches))
        self.assertTrue(references, "aucun gabarit .j2 référencé par les tâches")
        presents = {p.name for p in (ROLE / "templates").glob("*.j2")}
        manquants = references - presents
        self.assertEqual(manquants, set(), f"gabarits référencés mais absents : {manquants}")

    def test_unite_systemd_solide(self):
        unite = _lire(ROLE / "templates/llama-server.service.j2")
        for fragment in (
            "Restart=on-failure",
            "TimeoutStopSec=",
            "NoNewPrivileges=true",
            "WantedBy=default.target",
        ):
            self.assertIn(fragment, unite)
        # L'unité tourne en scope UTILISATEUR : une directive `User` ou
        # `Group` la ferait tourner en init_t (unités système), où le routeur
        # intégré ne peut pas joindre les ports éphémères de ses enfants
        # (HTTP 500 sur toute génération, vérifié le 31/10/2026).
        self.assertIsNone(re.search(r"^User\s*=", unite, re.MULTILINE))
        self.assertIsNone(re.search(r"^Group\s*=", unite, re.MULTILINE))
        self.assertIsNone(re.search(r"^SupplementaryGroups\s*=", unite, re.MULTILINE))
        self.assertNotIn("WantedBy=multi-user.target", unite)
        # La cible (modèle unique ou répertoire du routeur) vient d'une liste
        # calculée : une ligne `--model` en dur figerait le service sur un seul
        # fichier et casserait le mode routeur.
        self.assertIn("{{ bc250_llama_target_args | join(' ') }}", unite)
        self.assertIn("--port {{ bc250_llama_port }}", unite)

    def test_unite_installee_cote_utilisateur_et_linger(self):
        inf = _lire(ROLE / "tasks/inference.yml")
        # L'unité va dans le home du compte de service, pas dans /etc.
        self.assertIn("dest: \"{{ bc250_llama_unit_dir }}/llama-server.service\"", inf)
        self.assertNotIn("dest: /etc/systemd/system/llama-server.service", inf)
        # Sans linger, une unité utilisateur ne démarre pas au boot.
        self.assertIn("enable-linger", inf)
        self.assertIn("Linger=yes", inf)
        # L'ancienne unité système doit être retirée, sinon elle reprend le port.
        self.assertIn("Ancien fichier d'unité système retiré", inf)
        # Les handlers doivent viser le bus de l'utilisateur, pas celui de root.
        handlers = _lire(ROLE / "handlers/main.yml")
        self.assertIn("--user", handlers)
        self.assertIn("XDG_RUNTIME_DIR", handlers)
        self.assertIn("runuser", handlers)

    def test_memoire_reglee_avant_les_modeles(self):
        # Les 14B ne chargent pas (HTTP 500 sur le KV cache) sans le paramètre
        # ttm : l'ordre des imports n'est pas cosmétique.
        principal = _lire(ROLE / "tasks/main.yml")
        self.assertLess(
            principal.index("memory.yml"),
            principal.index("inference.yml"),
            "la mémoire doit être configurée avant la pile d'inférence",
        )

    def test_le_rapport_nomme_les_etapes_manuelles(self):
        rapport = _lire(ROLE / "tasks/report.yml")
        for fragment in ("Gouverneur GPU", "40 CU", "Redémarrer"):
            self.assertIn(fragment, rapport)
        self.assertIn("Redémarrer", rapport)


class TelemetrieMqtt(unittest.TestCase):
    """Le capteur HA est né d'un script posé à la main, perdu au reinstall.

    Le rôle le reprend le 16/11/2026. Deux invariants ne se voient pas dans un
    diff : (1) aucun identifiant MQTT ne doit entrer dans le dépôt — le script
    lit un fichier 0600 sur la carte, (2) la cadence doit être VÉRIFIÉE sur le
    minuteur chargé, pas seulement écrite dans l'unité (un fichier corrigé sans
    daemon-reload reste à 30 s en mémoire).
    """

    def setUp(self) -> None:
        self.defauts = _lire(ROLE / "defaults/main.yml")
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


class LeconsDeLaCarte(unittest.TestCase):
    """Deux pièges que seule l'exécution réelle a révélés (29/10/2026).

    Les réintroduire ne casserait aucun lint : le playbook « réussirait » et la
    carte resterait avec 3,7 Gio de GTT, ou un service en boucle sur 203/EXEC.
    """

    def test_ttm_passe_par_la_ligne_de_commande_noyau(self):
        # L'initramfs de Bazzite est préconstruit : un fichier dans
        # /etc/modprobe.d n'y est jamais recopié, donc `options ttm …` est
        # ignoré au boot. Le réglage doit passer par `rpm-ostree kargs`.
        taches = "\n".join(_fichiers_taches().values())
        self.assertIn("rpm-ostree kargs", taches)
        self.assertNotIn("/etc/modprobe.d/bc250-ttm.conf", taches)
        self.assertFalse((ROLE / "templates/bc250-ttm.conf.j2").exists())

    def test_binaires_hors_de_var_lib(self):
        # SELinux : /var/lib est étiqueté var_lib_t, non exécutable par un
        # service systemd (status=203/EXEC). /usr/local est usr_t et persistant.
        defauts = _lire(ROLE / "defaults/main.yml")
        self.assertIn('bc250_llama_root: "/usr/local/lib/bc250/llama.cpp"', defauts)
        self.assertNotIn('bc250_llama_root: "{{ bc250_base_dir }}/llama.cpp"', defauts)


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


class ModeRouteur(unittest.TestCase):
    """Un seul processus, tous les GGUF, chargés à la demande.

    Le routeur natif remplace llama-swap. Deux réglages sont vitaux sur 16 Go :
    `--models-max` (défaut amont 4, donc deux modèles de 12 Go chargés en même
    temps = serveur mort) et une marge mémoire qui fait décharger l'ancien avant
    que le nouveau ne rentre.
    """

    def setUp(self) -> None:
        self.defauts = _lire(ROLE / "defaults/main.yml")
        self.unite = _lire(ROLE / "templates/llama-server.service.j2")

    def test_routeur_actif_et_borne_a_un_modele(self):
        self.assertRegex(self.defauts, r"bc250_router_mode:\s*true")
        self.assertRegex(self.defauts, r"bc250_models_max:\s*1")
        self.assertRegex(self.defauts, r"bc250_models_memory_margin:\s*[0-9]+")

    def test_unite_ne_fixe_pas_un_modele_en_dur(self):
        # En mode routeur, `--model` en dur empêcherait tout autre modèle d'être
        # servi : l'unité doit passer par la liste d'arguments calculée.
        exec_start = self.unite.split("ExecStart=")[1].split("Restart=")[0]
        self.assertIn("bc250_llama_target_args", exec_start)
        self.assertNotIn("--model {{ bc250_models_dir }}", exec_start)

    def test_sante_interroge_le_catalogue_en_routeur(self):
        taches = _lire(ROLE / "tasks/inference.yml")
        self.assertIn("v1/models", taches)
        self.assertIn("bc250_router_mode", taches)


class CorrectionsDeRevue(unittest.TestCase):
    """Cinq défauts trouvés à la relecture du rôle (29/10/2026), verrouillés.

    Chacun a été reproduit avant d'être corrigé ; aucun n'était visible à
    `--syntax-check`.
    """

    def test_garde_noyau_compare_la_version_numerique(self):
        # `uname -r` porte un suffixe (`6.15.6-201.fc41`) : comparer le fact brut
        # à la liste noire ne correspond jamais.
        pre = _lire(ROLE / "tasks/preflight.yml")
        self.assertIn("bc250_kernel_numeric not in bc250_kernel_forbidden", pre)
        self.assertNotIn("ansible_facts['kernel'] not in", pre)

    def test_environment_est_un_mot_cle_de_tache(self):
        # Niché sous `command:`, `environment` devient un paramètre du module,
        # qui le rejette ; `failed_when: false` cachait l'erreur.
        gaming = _lire(ROLE / "tasks/gaming.yml")
        bloc = gaming.split("Le pilote déclare ses profils")[1].split("- name:")[0]
        indent_cmd = re.search(r"^(\s*)ansible\.builtin\.command:", bloc, re.M).group(1)
        indent_env = re.search(r"^(\s*)environment:", bloc, re.M).group(1)
        self.assertEqual(indent_cmd, indent_env, "environment doit être au niveau de la tâche")

    def test_pas_de_command_v_via_le_module_command(self):
        # `command -v` est une commande intégrée : le module `command` répond rc=2.
        gaming = _lire(ROLE / "tasks/gaming.yml")
        self.assertNotRegex(gaming, r'cmd:\s*"?command -v')

    def test_poids_avant_le_service(self):
        principal = _lire(ROLE / "tasks/main.yml")
        self.assertLess(principal.index("models.yml"), principal.index("inference.yml"))

    def test_service_sans_poids_ne_fait_pas_echouer_le_run(self):
        # `--skip-tags models` est l'étape 2 du plan de mise en service.
        inf = _lire(ROLE / "tasks/inference.yml")
        self.assertNotIn("Un serveur sans aucun poids ne sert à rien", inf)
        self.assertIn("bc250_ggufs.matched | int > 0", inf)

    def test_sante_du_service_fait_echouer_le_play(self):
        inf = _lire(ROLE / "tasks/inference.yml")
        bloc = inf.split("Attendre que le serveur réponde")[1]
        self.assertNotIn("failed_when: false", bloc)


class DurcissementDuRole(unittest.TestCase):
    """Reboot durable, rapport fidèle, GPU détecté, API authentifiée."""

    def test_reboot_deduit_de_l_etat_pas_du_changed(self):
        mem = _lire(ROLE / "tasks/memory.yml")
        self.assertIn("/proc/cmdline", mem)
        bloc = mem.split("Un redémarrage est nécessaire")[1]
        self.assertIn("bc250_cmdline.stdout", bloc)
        self.assertIn("mem_info_vram_total" , mem)

    def test_handlers_vides_avant_le_rapport(self):
        principal = _lire(ROLE / "tasks/main.yml")
        self.assertIn("flush_handlers", principal)
        self.assertLess(principal.index("flush_handlers"), principal.index("report.yml"))

    def test_gpu_detecte_et_non_suppose(self):
        pre = _lire(ROLE / "tasks/preflight.yml")
        self.assertIn("mem_info_vram_total", pre)
        self.assertIn("0x1002", pre)
        self.assertIn("bc250_drm_card:", pre)

    def test_api_key_conditionnelle_et_desactivee_par_defaut(self):
        # La clé est un changement COORDONNÉ (clients + serveur) : l'activer par
        # défaut casserait tous les clients au premier apply.
        defauts = _lire(ROLE / "defaults/main.yml")
        self.assertRegex(defauts, r"bc250_api_key_enabled:\s*false")
        self.assertIn("CASSE LES CLIENTS", defauts)
        unite = _lire(ROLE / "templates/llama-server.service.j2")
        self.assertIn("--api-key-file {{ bc250_api_key_file }}", unite)
        # Garde-fou : l'ajout de la clé reste conditionné par la variable.
        self.assertIn("{% if bc250_api_key_enabled | bool %}", unite)
        # La clé ne doit JAMAIS figurer en clair dans l'unité ni dans le dépôt.
        self.assertNotIn("--api-key ", unite)

    def test_cle_generee_sur_la_carte_en_0640(self):
        inf = _lire(ROLE / "tasks/inference.yml")
        self.assertIn("openssl rand", inf)
        self.assertIn("creates:", inf)
        self.assertIn("umask 077", inf)
        self.assertIn('mode: "0640"', inf)

    def test_lecture_de_la_cle_sans_log(self):
        inf = _lire(ROLE / "tasks/inference.yml")
        bloc = inf.split("Clé d'API lue pour le contrôle de santé")[1].split("- name:")[0]
        self.assertIn("no_log: true", bloc)


class SecondeRevue(unittest.TestCase):
    """Compte dédié, hygiène, test de fumée, CI (30/10/2026)."""

    def setUp(self):
        self.defauts = _lire(ROLE / "defaults/main.yml")
        self.inf = _lire(ROLE / "tasks/inference.yml")

    def test_service_hors_du_compte_de_connexion(self):
        self.assertNotRegex(self.defauts, r'bc250_llama_user:\s*"\{\{\s*bc250_desktop_user\s*\}\}"')
        # Compte NORMAL, pas `system: true` : une unité utilisateur a besoin d'un
        # gestionnaire d'utilisateur, donc d'un home et d'une session.
        self.assertNotIn("system: true", self.inf)
        self.assertIn("create_home: true", self.inf)
        self.assertIn("nologin", self.inf)
        # Le compte doit exister AVANT la clé dont il est le groupe.
        self.assertLess(
            self.inf.index("Compte du service llama-server"),
            self.inf.index("Droits de la clé"),
        )

    def test_decisions_utilisateur_non_prises_par_defaut(self):
        self.assertRegex(self.defauts, r"bc250_mask_auto_update:\s*false")
        self.assertRegex(self.defauts, r"bc250_models_prune:\s*false")

    def test_telechargements_hors_du_tmpfs(self):
        modeles = _lire(ROLE / "tasks/models.yml")
        self.assertIn("tmp_dest:", modeles)


class PresetsParModele(unittest.TestCase):
    """Le contexte est un budget PAR MODÈLE, pas une valeur globale.

    Un `--ctx-size` unique pour tout le catalogue est faux : le KV coûte
    13,2 Kio/token sur gpt-oss-20b (attention hybride) contre 76,6 sur
    Qwen3-8B, mesuré sur la carte le 07/11/2026. La ligne de commande ayant la
    priorité la plus haute sur les presets, la garder dans l'unité rendrait le
    .ini décoratif.
    """

    def setUp(self) -> None:
        self.defauts = _lire(ROLE / "defaults/main.yml")
        self.unite = _lire(ROLE / "templates/llama-server.service.j2")
        self.inf = _lire(ROLE / "tasks/inference.yml")

    def test_presets_actives_et_declares(self):
        self.assertRegex(self.defauts, r"bc250_router_preset_enabled:\s*true")
        self.assertRegex(self.defauts, r"bc250_router_preset_path:")
        # Invariant : chaque preset declare explicitement un contexte ET un
        # nombre de slots -- sans `parallel`, un preset retombe a un seul slot.
        #
        # Les VALEURS, elles, sont des mesures : gpt-oss est passe a
        # 65 536 / 1 le 11/11/2026 (131 072 demandait 13 081 MiB et le noyau
        # tuait l'enfant, d'ou un 502 en aval ; a 4 slots la requete ne recevait
        # que 32 768 tokens et un agent etait refuse en 400). Qwen3-8B a quitte
        # le catalogue le 13/11/2026. Figer ici un chiffre ou un nom de modele
        # transforme un releve en regression : ce test garde la forme.
        bloc = self.defauts.split("bc250_router_presets:")[1].split("\n\n")[0]
        presets = re.findall(r"^  ([^\s:]+):\n((?:    [^\n]*(?:\n|$))+)", bloc, re.MULTILINE)
        noms = {nom for nom, _ in presets}
        self.assertIn("gpt-oss-20b-MXFP4", noms)
        self.assertGreaterEqual(len(presets), 2, "le routeur sert au moins deux presets")
        for nom, corps in presets:
            self.assertRegex(
                corps, re.compile(r"^[ \t]*c:[ \t]*\d+[ \t]*$", re.MULTILINE),
                f"{nom} doit declarer un contexte `c`",
            )
            self.assertRegex(
                corps, re.compile(r"^[ \t]*parallel:[ \t]*\d+[ \t]*$", re.MULTILINE),
                f"{nom} doit declarer `parallel`",
            )

    def test_unite_retire_ctx_size_quand_presets_actifs(self):
        # La priorité CLI > preset est la règle amont : garder --ctx-size
        # écraserait silencieusement chaque section du .ini.
        garde = "{% if not (bc250_router_mode | bool and bc250_router_preset_enabled | bool) %}"
        self.assertIn(garde, self.unite)
        debut = self.unite.index(garde)
        fin = self.unite.index("{% endif %}", debut)
        self.assertIn("--ctx-size {{ bc250_llama_ctx }}", self.unite[debut:fin])

    def test_gabarit_presets_present_et_ecrit_avant_l_unite(self):
        self.assertTrue((ROLE / "templates/models.ini.j2").is_file())
        self.assertIn("src: models.ini.j2", self.inf)
        self.assertLess(
            self.inf.index("src: models.ini.j2"),
            self.inf.index("src: llama-server.service.j2"),
            "le .ini doit être écrit avant le démarrage de l'unité",
        )

    def test_preset_global_porte_la_configuration_d_instance(self):
        # Les enfants du routeur n'héritent PAS des `--cache-type-*` du routeur :
        # un `[*]` réduit à `c` fait partir les instances en KV f16 — le double
        # du q8_0 — et le preset le plus lourd échoue alors en OOM Vulkan.
        # Vérifié sur la carte le 07/11/2026, les deux sens.
        bloc = self.defauts.split("bc250_router_preset_global:")[1].split("bc250_router_presets:")[0]
        self.assertRegex(bloc, r"cache-type-k:\s*q8_0")
        self.assertRegex(bloc, r"cache-type-v:\s*q8_0")
        self.assertRegex(bloc, r"n-gpu-layers:")

    def test_mellum_declare_et_presepte(self):
        # Le modèle de code du nœud doit exister des DEUX côtés : sans entrée de
        # catalogue il apparaît orphelin dans le rapport ; sans preset il se fait
        # dimensionner par `--fit` au plus grand contexte qui rentre.
        catalogue = self.defauts.split("\nbc250_models:")[1]
        self.assertIn('name: "Mellum2-12B-A2.5B-Instruct-Q4_K_M.gguf"', catalogue)
        self.assertIn("b04281c27de5d968d577f310d982273b1b13bdbd8117b3ecffffeebfe222f0a7", catalogue)
        self.assertRegex(catalogue, r"size_gib:\s*7\.52")
        presets = self.defauts.split("bc250_router_presets:")[1].split("\n\n")[0]
        self.assertIn("Mellum2-12B-A2.5B-Instruct-Q4_K_M:", presets)

    def test_marge_memoire_toujours_au_dessus_du_plus_gros_preset(self):
        # Vérifié le 07/11/2026 : 1500 MiB de marge laisse charger le preset le
        # plus lourd (13 068 MiB) avec 2 242 MiB encore libres. Le test garde la
        # valeur non nulle : une marge à 0 supprime la décharge LRU.
        marge = int(re.search(r"bc250_models_memory_margin:\s*(\d+)", self.defauts).group(1))
        self.assertGreaterEqual(marge, 512)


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


class ReconciliationEtOptimisations(unittest.TestCase):
    """Dérive réconciliée (gouverneur, fancurve) et optimisations d'inférence."""

    def setUp(self) -> None:
        self.defauts = _lire(ROLE / "defaults/main.yml")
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


class GenerationImagesZImageTurbo(unittest.TestCase):
    """Serveur sd-server (Vulkan) + Z-Image-Turbo opt-in derrière llama-swap."""

    def setUp(self) -> None:
        self.defauts = _lire(ROLE / "defaults/main.yml")
        self.main = _lire(ROLE / "tasks/main.yml")
        self.image_gen = _lire(ROLE / "tasks/image_gen.yml")
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_opt_in_par_defaut_et_binaire_sous_usr_local(self):
        self.assertIn("bc250_image_gen_enabled: false", self.defauts)
        m = re.search(r'bc250_sd_root:\s*"([^"]+)"', self.defauts)
        self.assertIsNotNone(m)
        self.assertTrue(m.group(1).startswith("/usr/local/"))

    def test_tache_importee_et_telechargements_epingles(self):
        self.assertIn("import_tasks: image_gen.yml", self.main)
        self.assertIn("bc250_image_gen_enabled | bool", self.image_gen)
        self.assertIn('tmp_dest: "{{ bc250_downloads_dir }}"', self.image_gen)
        get_urls = self.image_gen.count("ansible.builtin.get_url:")
        checksums = len(re.findall(r'checksum:\s*"sha256:\{\{', self.image_gen))
        self.assertEqual(get_urls, 4)
        self.assertEqual(checksums, get_urls)

    def test_entree_llama_swap_conditionnelle_et_sans_health(self):
        self.assertIn("{% if bc250_image_gen_enabled | bool %}", self.swap)
        self.assertIn("Z-Image-Turbo:", self.swap)
        self.assertIn("LD_LIBRARY_PATH={{ bc250_sd_install_dir }}", self.swap)
        self.assertIn("checkEndpoint: /v1/models", self.swap)


class PackAudioEtendu(unittest.TestCase):
    """Pack STT + TTS étendu sur audio.cpp v0.9.7 (Vulkan) derrière llama-swap."""

    def setUp(self) -> None:
        self.defauts = _lire(ROLE / "defaults/main.yml")
        self.audio = _lire(ROLE / "tasks/audio.yml")
        self.kokoro = _lire(ROLE / "templates/kokoro-server.json.j2")
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_audio_cpp_v0_9_7_et_repertoire_versionne(self):
        self.assertIn('bc250_audio_cpp_version: "v0.9.7"', self.defauts)
        self.assertIn("bc250_audio_cpp_dir:", self.defauts)
        self.assertIn("dest: \"{{ bc250_audio_cpp_dir }}\"", self.audio)
        self.assertIn("{{ bc250_audio_cpp_dir }}/audiocpp_server", self.swap)

    def test_sept_modeles_etendus_epingles(self):
        for model_id in (
            "parakeet-tdt-v3",
            "voxtral-asr",
            "qwen3-asr",
            "pocket-tts-fr",
            "voxtral-tts",
            "qwen3-tts",
            "chatterbox-tts",
        ):
            self.assertIn(f'id: "{model_id}"', self.defauts)
        bloc = self.defauts.split("bc250_audio_extra_models:")[1].split("bc250_s2s_enabled:")[0]
        sha_count = len(re.findall(r'sha256:\s*"[0-9a-f]{64}"', bloc))
        self.assertEqual(sha_count, 10)  # 7 modèles + 3 embeddings PocketTTS FR

    def test_aliases_llama_swap_et_config_audiocpp(self):
        self.assertIn("bc250_audio_extra_models", self.kokoro)
        self.assertIn("aliases:", self.swap)
        self.assertIn("{% for m in bc250_audio_extra_models %}", self.swap)


class InklingEtArchitecturesExotiques(unittest.TestCase):
    """Inkling 2 Mini et architectures exotiques, binaire b12977 (Qwen4 inclus)."""

    def setUp(self) -> None:
        self.defauts = _lire(ROLE / "defaults/main.yml")
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_inkling_deux_quants_et_cache_prompt_amont(self):
        self.assertIn('bc250_llama_version: "b12977"', self.defauts)
        for alias in ("Inkling-2-Mini-UD-IQ2_XXS:", "Inkling-2-Mini-UD-IQ3_XXS:"):
            self.assertIn(alias, self.swap)
            bloc = self.swap.split(alias)[1].split("unloadTimeout:")[0]
            self.assertIn("{{ bc250_llama_bin }}", bloc)
            self.assertIn("--cache-reuse {{ bc250_prompt_cache_reuse }}", bloc)

    def test_architectures_exotiques_catalogue_et_routeur(self):
        for name in (
            "rwkv7-g1h-7.2b-20260710-ctx10240.i1-Q6_K",
            "Falcon-H1-7B-Instruct-Q6_K",
            "nvidia_NVIDIA-Nemotron-Nano-9B-v2-Q4_K_M",
            "BitNet-b1.58-2B-4T-i2_s",
        ):
            self.assertIn(f'name: "{name}.gguf"', self.defauts)
            self.assertIn(f"{name}:", self.swap)
        bitnet_bloc = self.swap.split("BitNet-b1.58-2B-4T-i2_s:")[1].split("unloadTimeout:")[0]
        self.assertIn("--n-gpu-layers 0", bitnet_bloc)

    def test_tous_les_modeles_chat_ont_cache_reuse_et_slot_save_path(self):
        blocks = re.split(r"(?m)(?=^  [A-Za-z0-9_{][^:\n]*:\s*$)", self.swap)
        checked = 0
        for blk in blocks:
            m = re.match(r"^  ([^:\n]+):\s*$", blk, re.M)
            if not m or "{{ bc250_llama_bin }}" not in blk:
                continue
            name = m.group(1).strip()
            if name in ("Qwen3-Embedding-4B-Q4_K_M", "bge-m3-q8_0"):
                continue
            checked += 1
            self.assertIn("--slot-save-path {{ bc250_slot_save_path }}", blk, msg=name)
            if not name.startswith("rwkv7-"):
                self.assertIn("--cache-reuse {{ bc250_prompt_cache_reuse }}", blk, msg=name)
        self.assertGreaterEqual(checked, 25)


class Qwen4Promotion32k(unittest.TestCase):
    """Qwen4-35B-A3B IQ1_S servi à 32k avec la table PLE sur SSD."""

    def setUp(self) -> None:
        self.defauts = _lire(ROLE / "defaults/main.yml")
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_binaire_avec_tokenizer_qwen4(self):
        self.assertIn('bc250_llama_version: "b12977"', self.defauts)
        self.assertIn(
            'bc250_llama_sha256: "0c594d3959fc30b3bec61f7a6a488552bc78d97f3793ebd9e96400a4c168381a"',
            self.defauts,
        )

    def test_deux_shards_catalogues_avec_leurs_oid(self):
        for name, oid in (
            (
                "Qwen4-35B-A3B-UD-IQ1_S-00001-of-00002.gguf",
                "83f6df72874c45d9340bb44a4de493a20484422035cb1c9b25cbf36d807a9a96",
            ),
            (
                "Qwen4-35B-A3B-UD-IQ1_S-00002-of-00002.gguf",
                "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4",
            ),
        ):
            self.assertIn(f'name: "{name}"', self.defauts)
            self.assertIn(f'sha256: "{oid}"', self.defauts)

    def test_preset_llama_swap_32k_ple_cpu(self):
        alias = "Qwen4-35B-A3B-UD-IQ1_S:"
        self.assertIn(alias, self.swap)
        bloc = self.swap.split(alias)[1].split("unloadTimeout:")[0]
        for arg in (
            "--ctx-size 32768",
            "--parallel 1",
            "--cache-type-k q4_0",
            "--cache-type-v q4_0",
            "--load-mode mmap",
            "--lazy-mode on",
            "--override-tensor per_layer_token_embd=CPU",
            "-00001-of-00002.gguf",
        ):
            self.assertIn(arg, bloc)

    def test_preset_routeur_natif_reste_a_32k(self):
        self.assertIn("  Qwen4-35B-A3B-UD-IQ1_S:\n    c: 32768\n", self.defauts)
