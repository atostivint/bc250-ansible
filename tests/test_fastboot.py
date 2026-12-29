"""Ticket #415 : leviers fast-boot opt-in (suite audit #363).

Les tests historiques du dépôt lisent les fichiers en TEXTE (ni PyYAML ni
Ansible en CI). Ce module suit la même règle pour les garde-fous, et ajoute une
preuve de RENDU optionnelle (jinja2/pyyaml si présents) des templates modifiés
dans les deux modes : défaut sûr (comportement actuel inchangé) et opt-in.

Références : `docs/bc250/issue-363-fast-boot.md` (chiffres et décisions),
`docs/bc250/issue-415-fastboot.md` (implémentation, activation, rollback).
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import DEFAUTS, RACINE, ROLE, _lire, _lire_defauts

try:  # pragma: no cover - dépend de l'environnement
    import jinja2
    import yaml
except ImportError:  # pragma: no cover
    jinja2 = None
    yaml = None

RENDU_POSSIBLE = jinja2 is not None and yaml is not None

DEFAUTS_BOOT = DEFAUTS / "40_cooling_and_power.yml"
TACHES_FASTBOOT = ROLE / "tasks/fastboot.yml"
MAIN_TASKS = ROLE / "tasks/main.yml"
HANDLERS = ROLE / "handlers/main.yml"
TEMPLATE_SWAP = ROLE / "templates/llama-swap.service.j2"
TEMPLATE_UMA = ROLE / "templates/bc250-uma-converge.service.j2"
TEMPLATE_ENV = ROLE / "templates/llama-server.env.j2"
TEMPLATE_UDEV = ROLE / "templates/bc250-fastboot-io-scheduler.rules.j2"
RAPPORT = RACINE / "docs/bc250/issue-415-fastboot.md"
README = RACINE / "README.md"

VARIABLES_ATTENDUES = {
    "bc250_fastboot_grub_timeout_enabled": False,
    "bc250_fastboot_grub_timeout": 1,
    "bc250_fastboot_mask_units": [],
    "bc250_fastboot_mesa_shader_cache_enabled": False,
    "bc250_fastboot_btrfs_defrag_enabled": False,
    "bc250_fastboot_btrfs_defrag_min_free_pct": 20,
    "bc250_fastboot_io_scheduler_enabled": False,
    "bc250_fastboot_io_scheduler": "none",
    "bc250_uma_converge_early_boot": False,
}


def _bool_ansible(valeur: object) -> bool:
    if isinstance(valeur, bool):
        return valeur
    if isinstance(valeur, (int, float)):
        return bool(valeur)
    return str(valeur).strip().lower() in {"1", "true", "yes", "on"}


def _environnement() -> jinja2.Environment:
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False)
    env.filters["bool"] = _bool_ansible
    return env


def _lignes_actives(texte: str) -> str:
    return "\n".join(
        ligne for ligne in texte.splitlines()
        if not ligne.lstrip().startswith(("#", ";"))
    )


def _bloc(texte: str, marqueur: str) -> str:
    """Premier bloc de tâche/handler de premier niveau contenant `marqueur`.

    Les lignes de commentaire (qui précèdent la tâche suivante dans le
    découpage texte) sont ignorées pour ne pas confondre un commentaire
    d'en-tête avec le nom de la tâche.
    """
    for bloc in re.split(r"(?m)^- name:", texte)[1:]:
        actif = "\n".join(
            ligne for ligne in bloc.splitlines()
            if not ligne.lstrip().startswith("#")
        )
        if marqueur in actif:
            return "- name:" + bloc
    raise AssertionError(f"aucun bloc ne référence {marqueur}")


class DefautsFastbootOptIn(unittest.TestCase):
    """Tous les leviers sont opt-in, désactivés par défaut (#415)."""

    def setUp(self) -> None:
        self.defauts = _lire(DEFAUTS_BOOT)
        self.tous_defauts = _lire_defauts()

    def test_variables_et_defauts_surs_dans_le_fichier_theme(self):
        for variable, valeur in (
            ("bc250_fastboot_grub_timeout_enabled", "false"),
            ("bc250_fastboot_grub_timeout", "1"),
            ("bc250_fastboot_mask_units", "[]"),
            ("bc250_fastboot_mesa_shader_cache_enabled", "false"),
            ("bc250_fastboot_btrfs_defrag_enabled", "false"),
            ("bc250_fastboot_btrfs_defrag_min_free_pct", "20"),
            ("bc250_fastboot_io_scheduler_enabled", "false"),
            ("bc250_fastboot_io_scheduler", '"none"'),
            ("bc250_uma_converge_early_boot", "false"),
        ):
            with self.subTest(variable=variable):
                self.assertRegex(
                    self.defauts,
                    rf"(?m)^{re.escape(variable)}: {re.escape(valeur)}$",
                    f"{variable} doit valoir {valeur} par défaut",
                )
        self.assertIn(
            'bc250_fastboot_mesa_shader_cache_dir: '
            '"{{ bc250_llama_user_home }}/.cache/mesa_shader_cache"',
            self.defauts,
        )
        # Les variables sont fusionnées par Ansible depuis defaults/main/*.yml.
        for variable in list(VARIABLES_ATTENDUES) + [
            "bc250_fastboot_mesa_shader_cache_dir"
        ]:
            self.assertIn(variable, self.tous_defauts)

    def test_documentation_des_dangers_et_des_references(self):
        # Chaque levier renvoie à #415 et #363 ; les leviers écartés par #363
        # sont annoncés comme tels dans les commentaires.
        self.assertIn("#415", self.defauts)
        self.assertIn("#363", self.defauts)
        for mention in ("L3", "L4", "L5", "L7", "L8", "L9", "ENOSPC"):
            with self.subTest(mention=mention):
                self.assertIn(mention, self.defauts)
        self.assertIn("opt-in", self.defauts.lower())

    @unittest.skipUnless(yaml is not None, "pyyaml absent")
    def test_yaml_safe_load_des_defaults_modifies(self):
        variables: dict = {}
        for fichier in sorted(DEFAUTS.glob("*.yml")):
            contenu = yaml.safe_load(_lire(fichier))
            self.assertIsInstance(contenu, dict, msg=str(fichier))
            variables.update(contenu)
        for variable, attendu in VARIABLES_ATTENDUES.items():
            with self.subTest(variable=variable):
                self.assertEqual(variables[variable], attendu, msg=variable)
        self.assertEqual(
            variables["bc250_fastboot_mesa_shader_cache_dir"],
            "{{ bc250_llama_user_home }}/.cache/mesa_shader_cache",
        )

    @unittest.skipUnless(yaml is not None, "pyyaml absent")
    def test_yaml_safe_load_des_taches_et_handlers(self):
        for chemin in (TACHES_FASTBOOT, MAIN_TASKS, HANDLERS):
            with self.subTest(fichier=str(chemin)):
                donnees = yaml.safe_load(_lire(chemin))
                self.assertIsInstance(donnees, list, msg=str(chemin))


class TemplateLlamaSwapReseau(unittest.TestCase):
    """#415 : llama-swap n'attend plus network-online.target (unité utilisateur)."""

    def setUp(self) -> None:
        self.texte = _lire(TEMPLATE_SWAP)
        self.actif = _lignes_actives(self.texte)

    def test_plus_de_network_online_dans_les_directives_actives(self):
        self.assertIsNone(
            re.search(
                r"(?mi)^(After|Wants|Requires|BindsTo)=.*network-online\.target",
                self.actif,
            ),
            "network-online.target ne doit plus être une dépendance active",
        )

    def test_after_et_wants_network_target(self):
        self.assertRegex(self.actif, r"(?m)^After=network\.target\s*$")
        self.assertRegex(self.actif, r"(?m)^Wants=network\.target\s*$")
        # Le service reste une unité utilisateur sans privilèges ni attente
        # réseau forte : aucune directive système ajoutée.
        for directive in ("User=", "Group=", "Requires=", "BindsTo="):
            self.assertIsNone(
                re.search(rf"(?m)^{re.escape(directive)}", self.actif),
                msg=directive,
            )

    def test_service_et_env_conserves(self):
        self.assertIn("EnvironmentFile=/etc/bc250/llama-server.env", self.actif)
        self.assertIn("Restart=always", self.actif)
        self.assertIn("OOMPolicy=continue", self.actif)
        self.assertRegex(self.actif, r"(?m)^ExecStart=.*llama-swap")

    @unittest.skipUnless(RENDU_POSSIBLE, "jinja2/pyyaml absents (CI texte seule)")
    def test_rendu_jinja(self):
        rendu = _environnement().from_string(self.texte).render(
            bc250_audio_root="/opt/bc250/audio",
            bc250_audio_data_dir="/var/lib/bc250/audio",
        )
        actif = _lignes_actives(rendu)
        self.assertIn("After=network.target", actif)
        self.assertIn("Wants=network.target", actif)
        self.assertNotIn("network-online.target", actif)
        self.assertIn("ExecStart=/opt/bc250/audio/llama-swap", rendu)


class TemplateUmaConvergeEarlyBoot(unittest.TestCase):
    """#415 : early-boot opt-in, sémantique et défaut actuel préservés."""

    def setUp(self) -> None:
        self.texte = _lire(TEMPLATE_UMA)
        self.script = _lire(ROLE / "files/bc250-uma-converge")

    def test_variable_conditionnelle_et_branches_presentes(self):
        self.assertIn("{% if bc250_uma_converge_early_boot | bool %}", self.texte)
        self.assertIn("Before=sysinit.target", self.texte)
        self.assertIn("{% else %}", self.texte)
        self.assertIn("Before=network-pre.target multi-user.target", self.texte)
        self.assertIn("DefaultDependencies=no", self.texte)
        self.assertIn("ConditionPathExists=/etc/bc250/uma-size", self.texte)
        self.assertIn("After=local-fs.target systemd-remount-fs.service", self.texte)
        self.assertIn("ExecStart=/usr/local/sbin/bc250-uma-converge", self.texte)
        self.assertIn("WantedBy=multi-user.target", self.texte)

    def test_script_anti_boucle_toujours_present(self):
        # Aucune régression de la sémantique : le script porte toujours la
        # détection, le reboot unique et le coupe-circuit manuel.
        self.assertIn("MAX_ATTEMPTS=3", self.script)
        self.assertIn("WINDOW=1800", self.script)
        self.assertIn("UMA_SIZE", self.script)
        self.assertIn("DISABLE_FILE", self.script)

    @unittest.skipUnless(RENDU_POSSIBLE, "jinja2/pyyaml absents (CI texte seule)")
    def test_rendu_defaut_identique_a_l_ordonnancement_actuel(self):
        rendu = _environnement().from_string(self.texte).render(
            bc250_uma_converge_early_boot=False
        )
        self.assertIn("DefaultDependencies=no", rendu)
        self.assertIn("After=local-fs.target systemd-remount-fs.service", rendu)
        self.assertIn("Before=network-pre.target multi-user.target", rendu)
        self.assertNotIn("Before=sysinit.target", rendu)
        self.assertIn("ConditionPathExists=/etc/bc250/uma-size", rendu)
        self.assertIn("Type=oneshot", rendu)
        self.assertIn("ExecStart=/usr/local/sbin/bc250-uma-converge", rendu)
        self.assertIn("WantedBy=multi-user.target", rendu)

    @unittest.skipUnless(RENDU_POSSIBLE, "jinja2/pyyaml absents (CI texte seule)")
    def test_rendu_early_boot_garde_les_garde_fous(self):
        rendu = _environnement().from_string(self.texte).render(
            bc250_uma_converge_early_boot=True
        )
        self.assertIn("Before=sysinit.target", rendu)
        self.assertIn("DefaultDependencies=no", rendu)
        self.assertIn("After=local-fs.target systemd-remount-fs.service", rendu)
        self.assertIn("ConditionPathExists=/etc/bc250/uma-size", rendu)
        self.assertIn("ExecStart=/usr/local/sbin/bc250-uma-converge", rendu)
        self.assertIn("WantedBy=multi-user.target", rendu)
        # Le service reste avant network-pre et multi-user.
        ligne_before = next(l for l in rendu.splitlines() if l.startswith("Before="))
        self.assertIn("network-pre.target", ligne_before)
        self.assertIn("multi-user.target", ligne_before)
        self.assertIn("sysinit.target", ligne_before)


class TachesFastbootGardeEtIdempotence(unittest.TestCase):
    """Les tâches opt-in sont gardées, idempotentes et n'agissent pas par défaut."""

    def setUp(self) -> None:
        self.taches = _lire(TACHES_FASTBOOT)
        self.principal = _lire(MAIN_TASKS)
        self.handlers = _lire(HANDLERS)
        self.env_template = _lire(TEMPLATE_ENV)
        self.udev_template = _lire(TEMPLATE_UDEV)
        self.defauts = _lire_defauts()

    def test_importe_et_tague_dans_main(self):
        self.assertIn("ansible.builtin.import_tasks: fastboot.yml", self.principal)
        self.assertRegex(
            self.principal,
            r"import_tasks: fastboot\.yml\n\s+tags: \[fastboot\]",
        )

    def test_grub_timeout_garde_desactive_et_handler(self):
        bloc = _bloc(self.taches, "GRUB_TIMEOUT dans /etc/default/grub")
        self.assertIn("when: bc250_fastboot_grub_timeout_enabled | bool", bloc)
        self.assertIn("ansible.builtin.lineinfile", bloc)
        self.assertIn("path: /etc/default/grub", bloc)
        self.assertIn("create: true", bloc)
        self.assertIn("regexp: '^GRUB_TIMEOUT='", bloc)
        self.assertIn("line: \"GRUB_TIMEOUT={{ bc250_fastboot_grub_timeout }}\"", bloc)
        self.assertIn("(bc250_fastboot_grub_timeout | int) in [0, 1]", bloc)
        self.assertIn("register: bc250_fastboot_grub_var", bloc)
        self.assertIn("notify: Régénérer la configuration GRUB (fast-boot)", bloc)

        handler = _bloc(self.handlers, "Régénérer la configuration GRUB (fast-boot)")
        self.assertIn("/usr/bin/ujust regenerate-grub", handler)
        self.assertIn("when: bc250_fastboot_grub_timeout_enabled | bool", handler)
        self.assertIn("changed_when: true", handler)
        # Aucun autre bloc ne touche GRUB sans la garde opt-in.
        blocs_grub = [
            b for b in re.split(r"(?m)^- name:", self.taches)[1:]
            if "/etc/default/grub" in b or "GRUB_TIMEOUT" in b
        ]
        self.assertTrue(blocs_grub)
        self.assertIn("bc250_fastboot_grub_timeout_enabled | bool", blocs_grub[0])

    def test_masquage_liste_vide_whitelist_stricte(self):
        bloc = _bloc(self.taches, "Unités de boot lentes masquées")
        self.assertIn("when: bc250_fastboot_mask_units | length > 0", bloc)
        self.assertIn(
            "['NetworkManager-wait-online.service']",
            bloc,
        )
        self.assertNotIn(
            "'plymouth.service'", bloc,
            "plymouth.service n'existe pas sur Fedora/Bazzite (no-op silencieux)",
        )
        self.assertIn("ansible.builtin.assert", bloc)
        self.assertIn("ansible.builtin.systemd", bloc)
        self.assertIn("masked: true", bloc)
        self.assertIn("enabled: false", bloc)
        self.assertIn("state: stopped", bloc)
        self.assertIn('loop: "{{ bc250_fastboot_mask_units }}"', bloc)
        self.assertIn("item in (bc250_fastboot_present_units | default([]))", bloc)
        # La liste headless verrouillée par #205 n'est pas élargie ici.
        self.assertNotIn("NetworkManager-wait-online", _lire(ROLE / "tasks/headless.yml"))
        self.assertNotIn("plymouth", _lire(ROLE / "tasks/headless.yml"))
        # Défaut liste vide = aucune unité masquée.
        self.assertRegex(self.defauts, r"(?m)^bc250_fastboot_mask_units: \[\]$")
        # Le commentaire des defaults explique pourquoi Plymouth est exclu.
        self.assertIn("plymouth.service", self.defauts)
        self.assertIn("n'existe pas sur Fedora/Bazzite", self.defauts)

    def test_masquage_intersection_reelle_sur_sortie_systemctl(self):
        """Régression #415 : le filtre doit renvoyer les noms AVEC `.service`.

        L'ancien motif `(?m)^([^ ]+)[.]service` capturait le nom sans suffixe
        (`NetworkManager-wait-online`), l'intersection avec la whitelist
        (`NetworkManager-wait-online.service`) était donc toujours vide et la
        tâche de masquage ne s'exécutait jamais, silencieusement. Ce test
        exécute réellement le motif écrit dans la tâche sur une sortie
        `systemctl list-unit-files --type=service` réaliste, puis calcule
        l'intersection et la différence comme la tâche ; il échoue avec
        l'ancien motif.
        """
        bloc = _bloc(self.taches, "Unités fast-boot effectivement présentes")
        motif = re.search(r"regex_findall\('([^']+)'\)", bloc)
        self.assertIsNotNone(motif, "motif regex_findall introuvable dans la tâche")
        # Sortie réaliste Fedora/Bazzite : plymouth.service n'existe pas, les
        # unités réelles sont plymouth-start/quit-wait/quit/switch-root.
        sortie_systemctl = (
            "NetworkManager.service enabled\n"
            "NetworkManager-wait-online.service enabled\n"
            "plymouth-start.service static\n"
            "plymouth-quit-wait.service static\n"
            "plymouth-quit.service static\n"
            "plymouth-switch-root.service static\n"
            "sshd.service enabled\n"
            "bc250-uma-converge.service enabled"
        )
        noms_trouves = re.findall(motif.group(1), sortie_systemctl)
        self.assertIn("NetworkManager-wait-online.service", noms_trouves)
        self.assertNotIn("NetworkManager-wait-online", noms_trouves)

        # Construction équivalente exécutée par le test : whitelist ∩ trouvés.
        whitelist = ["NetworkManager-wait-online.service"]
        self.assertIn(
            "['NetworkManager-wait-online.service']",
            _bloc(self.taches, "Unités masquables strictement limitées"),
        )
        demandes = ["NetworkManager-wait-online.service", "plymouth.service"]
        presentes = [
            unite for unite in demandes
            if unite in whitelist and unite in noms_trouves
        ]
        self.assertEqual(presentes, ["NetworkManager-wait-online.service"])
        absentes = [unite for unite in demandes if unite not in presentes]
        self.assertEqual(absentes, ["plymouth.service"])

        if RENDU_POSSIBLE:
            # Exécute l'expression Jinja réellement présente dans la tâche
            # (`intersect` + `regex_findall`) avec les filtres Ansible simulés.
            expression = re.search(
                r"bc250_fastboot_present_units:\s*>-\s*\{\{(.+?)\}\}",
                bloc,
                flags=re.DOTALL,
            )
            self.assertIsNotNone(expression)
            env = _environnement()
            env.filters["regex_findall"] = (
                lambda valeur, motif_re: re.findall(motif_re, valeur)
            )
            env.filters["intersect"] = (
                lambda gauche, droite: [x for x in gauche if x in droite]
            )
            env.filters["difference"] = (
                lambda gauche, droite: [x for x in gauche if x not in droite]
            )
            rendu = env.from_string("{{" + expression.group(1) + "}}").render(
                bc250_fastboot_mask_units=demandes,
                bc250_fastboot_system_units={"stdout": sortie_systemctl},
            )
            self.assertEqual(rendu.strip(), "['NetworkManager-wait-online.service']")

    def test_udev_template_utf8_propre_sans_caractere_de_remplacement(self):
        brut = TEMPLATE_UDEV.read_bytes()
        brut.decode("utf-8")
        self.assertNotIn(b"\xef\xbf\xbd", brut)
        self.assertIn(
            b'ATTR{queue/scheduler}="{{ bc250_fastboot_io_scheduler }}"', brut
        )

    def test_mesa_environnement_conditionnel_et_repertoire(self):
        bloc = _bloc(self.taches, "Répertoire du cache de shaders Mesa")
        self.assertIn(
            "when: bc250_fastboot_mesa_shader_cache_enabled | bool", bloc
        )
        self.assertIn("path: \"{{ bc250_fastboot_mesa_shader_cache_dir }}\"", bloc)
        self.assertIn('owner: "{{ bc250_llama_user }}"', bloc)
        self.assertIn('group: "{{ bc250_llama_user }}"', bloc)
        self.assertIn('mode: "0750"', bloc)
        self.assertIn(
            "{% if bc250_fastboot_mesa_shader_cache_enabled | bool %}",
            self.env_template,
        )
        self.assertIn(
            "MESA_SHADER_CACHE_DIR={{ bc250_fastboot_mesa_shader_cache_dir }}",
            self.env_template,
        )
        # Le fichier d'environnement garde les variables existantes.
        self.assertIn("LD_LIBRARY_PATH={{ bc250_llama_bin_dir }}", self.env_template)
        self.assertIn("GGML_VK_VISIBLE_DEVICES=0", self.env_template)

    def test_btrfs_defrag_jamais_par_defaut_et_garde_espace_libre(self):
        bloc = _bloc(self.taches, "Défragmentation Btrfs des GGUF")
        self.assertIn("when: bc250_fastboot_btrfs_defrag_enabled | bool", bloc)
        self.assertIn("ansible.builtin.command", bloc)
        self.assertIn("df", bloc)
        self.assertIn("-P", bloc)
        self.assertIn("bc250_fastboot_btrfs_defrag_min_free_pct", bloc)
        self.assertIn("ansible.builtin.assert", bloc)
        self.assertIn("ansible.builtin.find", bloc)
        self.assertIn("btrfs", bloc)
        self.assertIn("filesystem", bloc)
        self.assertIn("defragment", bloc)
        self.assertIn("- -f", bloc)
        self.assertIn("loop: \"{{ bc250_fastboot_defrag_ggufs.files }}\"", bloc)
        self.assertIn("changed_when: true", bloc)
        self.assertRegex(
            self.defauts, r"(?m)^bc250_fastboot_btrfs_defrag_enabled: false$"
        )

    def test_scheduler_io_udev_opt_in_et_retrait(self):
        bloc = _bloc(self.taches, "Règle udev du scheduler I/O")
        self.assertIn("when: bc250_fastboot_io_scheduler_enabled | bool", bloc)
        self.assertIn(
            "src: bc250-fastboot-io-scheduler.rules.j2", bloc
        )
        self.assertIn(
            "dest: /etc/udev/rules.d/60-bc250-fastboot-io-scheduler.rules", bloc
        )
        self.assertIn("notify: Recharger les règles udev (fast-boot)", bloc)
        self.assertIn(
            "['none', 'mq-deadline', 'kyber', 'bfq']", bloc
        )
        retrait = _bloc(self.taches, "Règle udev du scheduler I/O retirée")
        self.assertIn("state: absent", retrait)
        self.assertIn(
            "when: not (bc250_fastboot_io_scheduler_enabled | bool)", retrait
        )
        self.assertIn(
            'KERNEL=="nvme[0-9]n[0-9]"', self.udev_template
        )
        self.assertIn(
            'ATTR{queue/scheduler}="{{ bc250_fastboot_io_scheduler }}"',
            self.udev_template,
        )
        self.assertIn('ACTION=="add|change"', self.udev_template)
        handler = _bloc(self.handlers, "Recharger les règles udev (fast-boot)")
        self.assertIn("/usr/bin/udevadm control --reload-rules", handler)
        self.assertIn("changed_when: true", handler)

    def test_aucune_tache_fastboot_sans_garde_opt_in(self):
        # Chaque bloc de premier niveau qui écrit (template/lineinfile/systemd/
        # command/file) est soit gardé par une variable opt-in, soit le retrait
        # idempotent de la règle udev quand désactivé.
        blocs = re.split(r"(?m)^- name:", self.taches)[1:]
        self.assertTrue(blocs)
        for bloc in blocs:
            nom = bloc.splitlines()[0].strip()
            with self.subTest(tache=nom):
                garde = (
                    "bc250_fastboot_grub_timeout_enabled | bool" in bloc
                    or "bc250_fastboot_mask_units | length > 0" in bloc
                    or "bc250_fastboot_mesa_shader_cache_enabled | bool" in bloc
                    or "bc250_fastboot_btrfs_defrag_enabled | bool" in bloc
                    or "bc250_fastboot_io_scheduler_enabled | bool" in bloc
                    or "not (bc250_fastboot_io_scheduler_enabled | bool)" in bloc
                )
                self.assertTrue(garde, f"tâche sans garde opt-in : {nom}")

    @unittest.skipUnless(RENDU_POSSIBLE, "jinja2/pyyaml absents (CI texte seule)")
    def test_rendu_env_mesa_desactive_et_active(self):
        variables = {
            "bc250_llama_bin_dir": "/usr/local/lib/bc250/llama.cpp/v/",
            "bc250_fastboot_mesa_shader_cache_dir": (
                "/home/bc250-llm/.cache/mesa_shader_cache"
            ),
        }
        env = _environnement()
        rendu_off = env.from_string(self.env_template).render(
            **variables, bc250_fastboot_mesa_shader_cache_enabled=False
        )
        self.assertNotIn("MESA_SHADER_CACHE_DIR", rendu_off)
        self.assertIn("GGML_VK_VISIBLE_DEVICES=0", rendu_off)
        rendu_on = env.from_string(self.env_template).render(
            **variables, bc250_fastboot_mesa_shader_cache_enabled=True
        )
        self.assertIn(
            "MESA_SHADER_CACHE_DIR=/home/bc250-llm/.cache/mesa_shader_cache",
            rendu_on,
        )
        self.assertIn("GGML_VK_VISIBLE_DEVICES=0", rendu_on)

    @unittest.skipUnless(RENDU_POSSIBLE, "jinja2/pyyaml absents (CI texte seule)")
    def test_rendu_udev_scheduler(self):
        env = _environnement()
        for scheduler in ("none", "mq-deadline"):
            with self.subTest(scheduler=scheduler):
                rendu = env.from_string(self.udev_template).render(
                    bc250_fastboot_io_scheduler=scheduler
                )
                self.assertIn(
                    f'ATTR{{queue/scheduler}}="{scheduler}"', rendu
                )
                self.assertIn('KERNEL=="nvme[0-9]n[0-9]"', rendu)


class DocumentationFastboot(unittest.TestCase):
    """README et rapport #415 documentent variables, limites et mesures différées."""

    def setUp(self) -> None:
        self.rapport = _lire(RAPPORT)
        self.readme = _lire(README)

    def test_rapport_couvre_chiffres_activation_rollback_et_mesures_differees(self):
        for fragment in (
            "#363",
            "#359",
            "101,1-137,2",
            "124,4",
            "NetworkManager-wait-online",
            "plymouth",
            "plymouth.service",
            "n'existe pas sur Fedora/Bazzite",
            "MESA_SHADER_CACHE_DIR",
            "btrfs filesystem defragment",
            "bc250_uma_converge_early_boot",
            "systemd-analyze time",
            "Qwen3.6",
            "Rollback",
            "Mesures différées",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, self.rapport)
        self.assertRegex(self.rapport, r"(?i)aucun (ssh|reboot|déploiement|mesure carte)")
        self.assertRegex(self.rapport, r"(?i)aucune mesure")

    def test_readme_documente_le_caractere_opt_in_et_non_deploye(self):
        self.assertIn("**Fast-Boot Levers (#415, opt-in", self.readme)
        for variable in VARIABLES_ATTENDUES:
            with self.subTest(variable=variable):
                self.assertIn(variable, self.readme)
        self.assertIn("not deployed", self.readme)
        self.assertIn("issue-415-fastboot.md", self.readme)
        self.assertIn("does not exist on Fedora/Bazzite", self.readme)


if __name__ == "__main__":
    unittest.main()
