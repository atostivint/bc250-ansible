"""Invariants du playbook `playbooks/bc250-setup.yml`.

La carte dort par défaut : sans réveil, `gather_facts` échoue sur un hôte
éteint. Sans keep-awake, une extinction d'inactivité peut tomber au milieu d'un
`rpm-ostree` ou d'un téléchargement de 100 Go. Sans relâche, la carte reste
allumée pour rien.

Le playbook se termine par le rapport du rôle (`tasks/report.yml`) : c'est la
seule surface que l'opérateur lit vraiment, donc son check de service est
verrouillé ici aussi — un rapport qui interroge la mauvaise unité annonce
« service mort » sur une carte qui sert des modèles.
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import DEFAUTS, PLAYBOOK, ROLE, _fichiers_taches, _lire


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


class PreTachesSousFiltreDeTags(unittest.TestCase):
    """Toute pré-tâche doit survivre à `--tags`/`--skip-tags`.

    Sans `tags: [always]`, un run ciblé (`--tags inference,audio`) saute le
    `setup` et les tâches de réveil. Le pré-vol du rôle, importé en `always`,
    lit alors `ansible_facts['kernel']` et échoue sur une variable indéfinie.
    """

    def setUp(self) -> None:
        self.texte = _lire(PLAYBOOK)

    def _blocs_pre_taches(self) -> list[str]:
        pre = self.texte.split("pre_tasks:", 1)[1].split("\n  tasks:", 1)[0]
        return re.split(r"\n    - name: ", pre)[1:]

    def test_toutes_les_pre_taches_sont_taguees_always(self):
        blocs = self._blocs_pre_taches()
        self.assertGreaterEqual(len(blocs), 1)
        for bloc in blocs:
            nom = bloc.splitlines()[0].strip()
            self.assertIn(
                "tags: [always]",
                bloc,
                f"pré-tâche sautée par un run filtré : {nom}",
            )

    def test_les_faits_sont_collectes_meme_avec_tags(self):
        blocs = self._blocs_pre_taches()
        faits = [b for b in blocs if b.startswith("Faits de la carte")]
        self.assertEqual(len(faits), 1)
        self.assertIn("ansible.builtin.setup:", faits[0])
        self.assertIn("tags: [always]", faits[0])


class CheckDeServiceDuRapport(unittest.TestCase):
    """Le rapport interroge l'unité qui sert réellement le port 8080.

    `inference.yml` supprime l'unité SYSTÈME `llama-server` : `systemctl
    is-active llama-server` sans `--user` ne peut plus répondre qu'« inactive »
    et le rapport annonçait un service mort sur une carte qui servait des
    modèles. L'unité active est UTILISATEUR et dépend du mode : `llama-swap`
    quand `bc250_audio_router_enabled` (routeur vocal, `audio.yml`), sinon
    `llama-server`. Aucune de ces deux erreurs ne casse un lint ou un run : les
    deux se voient à l'œil, dans le rapport.
    """

    def setUp(self) -> None:
        self.rapport = _lire(ROLE / "tasks/report.yml")

    def test_interroge_l_unite_utilisateur_pas_l_unite_systeme(self):
        # L'ancienne forme (`cmd: systemctl is-active llama-server`) visait
        # l'unité système retirée par inference.yml.
        self.assertNotIn("cmd: systemctl is-active llama-server", self.rapport)
        self.assertIn("--user", self.rapport)
        self.assertIn("is-active", self.rapport)
        # Une unité utilisateur se joint par son bus, pas par `become_user`
        # (motif déjà imposé par inference.yml et audio.yml).
        self.assertIn("runuser", self.rapport)
        self.assertIn("XDG_RUNTIME_DIR=/run/user/{{ bc250_llama_uid }}", self.rapport)
        self.assertIn("DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{{ bc250_llama_uid }}/bus", self.rapport)

    def test_l_unite_depend_du_routeur_vocal(self):
        # Sans ce ternaire, un run `bc250_audio_router_enabled=true` rapporte
        # sur `llama-server`, que audio.yml vient justement d'arrêter.
        self.assertIn(
            "\"{{ 'llama-swap' if bc250_audio_router_enabled | bool else 'llama-server' }}\"",
            self.rapport,
        )
        self.assertIn("bc250_service_unit", self.rapport)
        self.assertIn("is-active\n      - \"{{ bc250_service_unit }}\"", self.rapport)

    def test_la_synthese_nomme_l_unite_interrogee(self):
        # Le libellé doit suivre la variable : « llama-server : active » quand
        # c'est llama-swap qui tourne serait un second mensonge.
        synthese = self.rapport.split("- name: Synthèse")[1]
        self.assertIn("bc250_service_unit", synthese)
        self.assertIn("bc250_service_state.stdout | default('inconnu')", synthese)

    def test_le_check_est_saute_sans_bus_utilisateur(self):
        # `bc250_llama_uid` n'existe qu'après inference.yml, et vaut 0 en
        # `--check` : interroger /run/user/0 donnerait « inactive » à tort.
        self.assertIn("bc250_llama_uid is defined", self.rapport)
        self.assertIn("not ansible_check_mode", self.rapport)


class MotsClesDeTacheJamaisDansLeModule(unittest.TestCase):
    """Un mot-clé de tâche imbriqué dans un module fait avorter l'apply.

    `environment`, `register`, `when`… sont des MOTS-CLÉS de tâche : ils se
    posent AU MÊME NIVEAU que la clé du module (`ansible.builtin.command:`),
    jamais en dessous. Un cran plus bas, `environment` devient un paramètre
    du module `command` et ansible-core >= 2.21 avorte le run avec
    « Unsupported parameters for (ansible.legacy.command) module:
    environment » (constaté sur un apply réel, TASK-024). Scan en TEXTE de
    tous les `roles/bc250_node/tasks/*.yml`.
    """

    MOTS_CLES = (
        "args",
        "become",
        "changed_when",
        "delay",
        "delegate_to",
        "environment",
        "failed_when",
        "ignore_errors",
        "loop",
        "no_log",
        "notify",
        "register",
        "retries",
        "run_once",
        "tags",
        "until",
        "vars",
        "when",
    )
    MODULE = re.compile(
        r"^(\s+)(?:ansible\.(?:builtin|legacy)\.)?(?:command|shell|script):\s*(?:#.*)?$"
    )
    MOT_CLE = re.compile(r"^(\s+)(" + "|".join(MOTS_CLES) + r")\s*:(\s|$)")

    def setUp(self) -> None:
        self.taches = _fichiers_taches()

    def test_aucun_mot_cle_de_tache_plus_profond_que_le_module(self):
        fautifs = []
        for nom, texte in self.taches.items():
            # Un bloc = une tâche : tout le texte jusqu'au `- name:` suivant.
            for bloc in re.split(r"\n\s*- name:", texte):
                lignes = bloc.splitlines()
                for i, ligne in enumerate(lignes):
                    module = self.MODULE.match(ligne)
                    if not module:
                        continue
                    profondeur = len(module.group(1))
                    for suivante in lignes[i + 1:]:
                        if not suivante.strip() or suivante.lstrip().startswith("#"):
                            continue  # vide ou commentaire : ne coupe pas le mapping
                        indent = len(suivante) - len(suivante.lstrip())
                        if indent <= profondeur:
                            break  # le mapping du module est terminé
                        if self.MOT_CLE.match(suivante):
                            fautifs.append(f"{nom} : {suivante.strip()}")
        self.assertEqual(
            fautifs,
            [],
            "mot-clé de tâche imbriqué dans les args d'un module "
            "command/shell/script (ansible-core >= 2.21 avorte l'apply) : "
            f"{fautifs}",
        )


class ReglesYamlLintProfilBasic(unittest.TestCase):
    """Filet local des deux règles `yaml` d'ansible-lint (profil `basic`).

    `yaml[truthy]` : une valeur NUE `on`/`off`/`yes`/`no` est un booléen
    YAML-1.1 — `lazy-mode: on` rendrait « True », pas la chaîne « on »
    qu'attend llama.cpp ; d'où `lazy-mode: "on"` dans les presets.
    `yaml[empty-lines]` : aucune ligne vide dans un bloc, y compris en fin
    de fichier (l'ancienne ligne 128 de clipstral.yml). ansible-lint ne
    tourne pas sur le poste Windows (pas de module `grp`) : ce scan en
    TEXTE de tous les `defaults/main/*.yml` et `tasks/*.yml` est le filet
    local — la CI reste le juge final.
    """

    VALEUR_TRUTHY = re.compile(r"^\s*\S.*:\s*(on|off|yes|no)\s*$")

    def setUp(self) -> None:
        self.defauts = {p.name: _lire(p) for p in sorted(DEFAUTS.glob("*.yml"))}
        self.taches = _fichiers_taches()

    def test_regles_yaml_truthy_et_empty_lines(self):
        # (a) yaml[truthy] : aucune valeur nue on/off/yes/no.
        truthy = []
        for dossier, fichiers in (
            ("defaults/main", self.defauts),
            ("tasks", self.taches),
        ):
            for nom, texte in fichiers.items():
                for n, ligne in enumerate(texte.splitlines(), start=1):
                    if self.VALEUR_TRUTHY.match(ligne):
                        truthy.append(f"{dossier}/{nom}:{n} : {ligne.strip()}")
        self.assertEqual(
            truthy,
            [],
            "valeur truthy nue on/off/yes/no (yaml[truthy] : booléen YAML-1.1 "
            "au lieu de la chaîne attendue, ex. lazy-mode: on -> \"True\") : "
            f"{truthy}",
        )
        # (b) yaml[empty-lines] : aucune ligne vide consécutive dans les
        # tâches. `split("\n")` et pas `splitlines()` : le saut de fin de
        # fichier produit une dernière ligne vide, donc UNE ligne vide en
        # FIN de fichier (l'ancien clipstral.yml:128) se lit comme deux
        # vides consécutives.
        vides = []
        for nom, texte in self.taches.items():
            lignes = texte.split("\n")
            for n in range(len(lignes) - 1):
                if lignes[n] == "" and lignes[n + 1] == "":
                    vides.append(f"tasks/{nom}:{n + 1}")
        self.assertEqual(
            vides,
            [],
            "lignes vides consécutives dans un bloc (yaml[empty-lines]) : "
            f"{vides}",
        )


class AuthentificationDesAppelsAdmin(unittest.TestCase):
    """bc250-gateway 0.3.0 exige une clé `high` sur /admin/* (401 sinon).

    Les trois appels admin (wake, keep-awake true, keep-awake false) doivent
    envoyer `Authorization: Bearer <clé>`. La clé vient d'une variable
    d'inventaire / `-e` ou, à défaut, de BC250_GATEWAY_ADMIN_KEY. Sans clé et
    avec keep-awake actif, le run échoue explicitement avant tout appel admin.
    /health reste public : aucun en-tête à y ajouter.
    """

    def setUp(self) -> None:
        self.texte = _lire(PLAYBOOK)
        self.blocs: dict[str, str] = {}
        for morceau in re.split(r"\n\s*- name: ", self.texte):
            lignes = morceau.splitlines()
            if lignes and lignes[0].strip():
                self.blocs[lignes[0].strip()] = morceau

    def _appels_admin(self) -> list[tuple[str, str]]:
        return [
            (nom, bloc)
            for nom, bloc in self.blocs.items()
            if "/admin/" in bloc and "ansible.builtin.uri:" in bloc
        ]

    def test_les_trois_appels_admin_portent_la_clé(self):
        appels = self._appels_admin()
        self.assertEqual(
            len(appels),
            3,
            "wake + keep-awake true + keep-awake false : 3 appels /admin/*",
        )
        for nom, bloc in appels:
            self.assertIn('headers: "{{ bc250_admin_headers }}"', bloc, nom)
            # -vvv / ANSIBLE_VERBOSITY=3 journaliserait la clé sans no_log.
            self.assertIn("no_log: true", bloc, nom)
        # Exactement 3 : les uri /admin/* ; jamais le garde-fou.
        self.assertEqual(self.texte.count("no_log: true"), 3)
        # L'en-tête est construit depuis la clé résolue, jamais en dur.
        self.assertIn(
            "'Authorization': 'Bearer ' ~ bc250_gateway_admin_key_resolved",
            self.texte,
        )

    def test_la_cle_se_resout_depuis_lenvironnement_sans_valeur_en_dur(self):
        self.assertIn("lookup('env', 'BC250_GATEWAY_ADMIN_KEY')", self.texte)
        # Le drapeau `true` de default() replie aussi la chaîne vide sur l'env.
        self.assertIn(
            "default(lookup('env', 'BC250_GATEWAY_ADMIN_KEY'), true)",
            self.texte,
        )
        # Aucun jeton littéral : `Bearer` n'apparaît que dans le gabarit.
        self.assertNotRegex(self.texte, r"Authorization:\s*Bearer\s+[A-Za-z0-9]")

    def test_gardefou_explicite_sans_cle_avec_keep_awake(self):
        garde = self.blocs["Clé admin passerelle disponible"]
        self.assertIn("ansible.builtin.assert:", garde)
        self.assertIn("bc250_gateway_admin_key_resolved | length > 0", garde)
        for indice in (
            "BC250_GATEWAY_ADMIN_KEY",
            "-e bc250_gateway_admin_key=",
            "-e bc250_keep_awake=false",
        ):
            self.assertIn(indice, garde)
        self.assertIn("bc250_keep_awake | default(true) | bool", garde)
        self.assertIn("tags: [always]", garde)
        self.assertIn("fail_msg: >-", garde)
        # Aucun secret dans ce garde-fou : no_log censurerait result['msg']
        # et masquerait le fail_msg explicite. Lui seul ne doit pas l'avoir.
        self.assertNotIn("no_log:", garde)
        # La carte dort encore : le garde-fou ne peut pas attendre SSH.
        self.assertIn("delegate_to: localhost", garde)
        # Il précède les appels admin.
        self.assertLess(
            self.texte.index("Clé admin passerelle disponible"),
            self.texte.index("/admin/wake"),
        )

    def test_mode_sans_passerelle_ne_demande_pas_de_cle(self):
        # -e bc250_keep_awake=false (mode CI) : les appels admin restent
        # conditionnés et le garde-fou est sauté, aucune clé n'est requise.
        for nom, bloc in self._appels_admin():
            self.assertIn("bc250_keep_awake | default(true) | bool", bloc, nom)
        garde = self.blocs["Clé admin passerelle disponible"]
        self.assertIn("when: bc250_keep_awake | default(true) | bool", garde)


class RenduReelDesGabaritsDeCle(unittest.TestCase):
    """Évalue les gabarits du playbook, pas seulement leur texte.

    Jinja2 est utilisé directement : aucune dépendance Ansible n'est ajoutée
    au dépôt, conformément à tests/_helpers.py. `lookup('env', ...)` est
    simulé par un dict passé en contexte — c'est exactement le contrat de
    l'env lookup Ansible (chaîne vide si la variable est absente). Si Jinja2
    manque dans l'environnement de test, ce test est sauté ; les assertions
    structurelles ci-dessus restent exécutées dans tous les cas.
    """

    def setUp(self) -> None:
        try:
            import jinja2
        except ImportError:
            self.skipTest("Jinja2 absent de l'environnement de test")
        self.env = jinja2.Environment()
        texte = _lire(PLAYBOOK)
        self.expr_cle = self._extraire(texte, "bc250_gateway_admin_key_resolved")
        self.expr_headers = self._extraire(texte, "bc250_admin_headers")

    @staticmethod
    def _extraire(texte: str, nom: str) -> str:
        # Les tests lisent le texte, pas le YAML (tests/_helpers.py) : on
        # récupère la valeur "{{ ... }}" telle qu'Ansible la compilera.
        trouve = re.search(r"^\s*" + re.escape(nom) + r':\s*"(.+)"\s*$', texte, re.MULTILINE)
        assert trouve is not None, f"variable {nom} absente du playbook"
        expression = trouve.group(1).strip()
        if expression.startswith("{{") and expression.endswith("}}"):
            expression = expression[2:-2].strip()
        return expression

    def _rendre(self, expression: str, environ: dict[str, str], **variables):
        def lookup(plugin: str, name: str) -> str:
            self.assertEqual(plugin, "env")
            return environ.get(name, "")

        return self.env.compile_expression(expression)(lookup=lookup, **variables)

    def _resoudre(self, environ: dict[str, str], **variables):
        cle = self._rendre(self.expr_cle, environ, **variables)
        headers = self._rendre(
            self.expr_headers,
            environ,
            bc250_gateway_admin_key_resolved=cle,
            **variables,
        )
        return cle, headers

    def test_env_seul_donne_le_bearer_de_lenv(self):
        cle, headers = self._resoudre({"BC250_GATEWAY_ADMIN_KEY": "cle-env"})
        self.assertEqual(cle, "cle-env")
        self.assertEqual(headers, {"Authorization": "Bearer cle-env"})

    def test_variable_inventaire_ou_extra_gagne_sur_lenv(self):
        cle, headers = self._resoudre(
            {"BC250_GATEWAY_ADMIN_KEY": "cle-env"},
            bc250_gateway_admin_key="cle-inventaire",
        )
        self.assertEqual(cle, "cle-inventaire")
        self.assertEqual(headers, {"Authorization": "Bearer cle-inventaire"})

    def test_variable_vide_replie_sur_lenv(self):
        # C'est le drapeau `true` de default() qui rend ce cas possible :
        # sans lui, la chaîne vide gagnerait et les headers seraient {}.
        cle, headers = self._resoudre(
            {"BC250_GATEWAY_ADMIN_KEY": "cle-env"},
            bc250_gateway_admin_key="",
        )
        self.assertEqual(cle, "cle-env")
        self.assertEqual(headers, {"Authorization": "Bearer cle-env"})

    def test_aucune_cle_donne_des_headers_vides(self):
        cle, headers = self._resoudre({})
        self.assertEqual(cle, "")
        self.assertEqual(headers, {})
