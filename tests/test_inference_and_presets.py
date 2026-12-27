"""Pile d'inférence : llama-swap, presets, catalogue de modèles.

Le routeur natif sert tous les GGUF à la demande ; le contexte est un budget
PAR MODÈLE (presets `.ini`), pas une valeur globale. Les invariants verrouillés
ici sont ceux qui, cassés, rendent le service muet : `--model` en dur, marge
mémoire à zéro, `--cache-reuse`/`--slot-save-path` manquants, ou une clé d'API
activée par défaut qui casserait tous les clients au premier apply.
"""

from __future__ import annotations

import re
import unittest
from typing import ClassVar

from tests._helpers import DEFAUTS, ROLE, _fichiers_taches, _lire, _lire_defauts

#: Source de vérité des blocs `models:` de llama-swap pour le llama.cpp du chat
#: (les moteurs spéciaux — SenseNova, Olala, Clipstral, Z-Image, STT/TTS —
#: restent écrits en dur dans `templates/llama-swap.yaml.j2`).
SWAP_MODELS = DEFAUTS / "25_swap_models.yml"


def _entrees_swap() -> list[dict[str, object]]:
    """Entrées de `bc250_swap_models`, par lecture TEXTE (ni YAML ni Ansible).

    Le gabarit ne contient plus un bloc par modèle : il boucle sur cette liste.
    Le contrat de forme — clés obligatoires, ids uniques, poids présents au
    catalogue — se vérifie donc ici, en texte, comme le reste de la CI (voir
    `.orchestrator/decisions.md`, décision 4).
    """
    corps = _lire(SWAP_MODELS).split("\nbc250_swap_models:\n", 1)[1]
    entrees: list[dict[str, object]] = []
    courante: dict[str, object] = {}
    cle_section = ""
    for ligne in corps.splitlines():
        if ligne and not ligne.startswith(" "):
            break  # variable suivante du fichier de defaults
        nue = ligne.strip()
        if not nue or nue.startswith("#"):
            continue
        m = re.match(r"^  - id: (.+)$", ligne)
        if m:
            courante = {"id": m.group(1).strip().strip('"')}
            entrees.append(courante)
            cle_section = ""
            continue
        m = re.match(r"^    ([a-z_]+):\s*(.*)$", ligne)
        if m:
            cle, valeur = m.group(1), m.group(2).strip()
            courante[cle] = valeur.strip('"') if valeur else ({} if cle == "env" else [])
            cle_section = "" if valeur else cle
            continue
        m = re.match(r"^      - (.+)$", ligne)
        if m and cle_section:
            courante[cle_section].append(m.group(1).strip().strip('"'))
            continue
        m = re.match(r"^      ([A-Za-z_][A-Za-z0-9_]*):\s*(.+)$", ligne)
        if m and cle_section:
            courante[cle_section][m.group(1)] = m.group(2).strip().strip('"')
            continue
        raise AssertionError(f"ligne de bc250_swap_models non reconnue : {ligne!r}")
    return entrees


def _actif(entree: dict[str, object], cle: str, defaut: bool = True) -> bool:
    """Booléen d'une entrée : clé absente = défaut du gabarit, `false` = non."""
    if cle not in entree:
        return defaut
    return str(entree[cle]).strip().lower() != "false"


class ModeRouteur(unittest.TestCase):
    """Un seul processus, tous les GGUF, chargés à la demande.

    Le routeur natif remplace llama-swap. Deux réglages sont vitaux sur 16 Go :
    `--models-max` (défaut amont 4, donc deux modèles de 12 Go chargés en même
    temps = serveur mort) et une marge mémoire qui fait décharger l'ancien avant
    que le nouveau ne rentre.
    """

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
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


class PresetsParModele(unittest.TestCase):
    """Le contexte est un budget PAR MODÈLE, pas une valeur globale.

    Un `--ctx-size` unique pour tout le catalogue est faux : le KV coûte
    13,2 Kio/token sur gpt-oss-20b (attention hybride) contre 76,6 sur
    Qwen3-8B, mesuré sur la carte le 07/11/2026. La ligne de commande ayant la
    priorité la plus haute sur les presets, la garder dans l'unité rendrait le
    .ini décoratif.
    """

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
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
        bloc = self.defauts.split("bc250_router_presets:", 1)[1].split("\nbc250_router_preset_args:", 1)[0]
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

    def test_mellum_successeur_conserve_et_doublon_retire(self):
        # Le successeur Mellum2.1 reste déclaré au catalogue ; l'ancien doublon
        # direct (Mellum2 Instruct) et son preset ne sont plus publiés.
        catalogue = self.defauts.split("\nbc250_models:")[1]
        self.assertIn('name: "Mellum2.1-12B-A2.5B-Thinking-Q4_K_M.gguf"', catalogue)
        self.assertIn("ecc4d5b8107fc219e23c494b2d107552137637b6c6002ee713e0ba8af7fa2755", catalogue)
        self.assertRegex(catalogue, r"size_gib:\s*7\.52")
        self.assertNotIn('name: "Mellum2-12B-A2.5B-Instruct-Q4_K_M.gguf"', catalogue)
        presets = self.defauts.split("bc250_router_presets:", 1)[1].split("\nbc250_router_preset_args:", 1)[0]
        self.assertNotIn("Mellum2-12B-A2.5B-Instruct-Q4_K_M:", presets)

    def test_marge_memoire_toujours_au_dessus_du_plus_gros_preset(self):
        # Vérifié le 07/11/2026 : 1500 MiB de marge laisse charger le preset le
        # plus lourd (13 068 MiB) avec 2 242 MiB encore libres. Le test garde la
        # valeur non nulle : une marge à 0 supprime la décharge LRU.
        marge = int(re.search(r"bc250_models_memory_margin:\s*(\d+)", self.defauts).group(1))
        self.assertGreaterEqual(marge, 512)


class GardeMargeMemoireCtx(unittest.TestCase):
    """Plafond `ctx` des deux presets mesurés en danger OOM le 21/12/2026.

    Banc catalogue sur la BC-250 (15,2 Gio utilisables) : `gtt_used max =
    13 903 Mio` pour les deux, `MemAvailable min` tombée à 28 Mio pour
    gpt-oss-20b-MXFP4 à 65 536 et 14 Mio pour gemma-4-26B-A4B-it-UD-Q3_K_XL
    à 131 072. Les contextes sont divisés par deux ; `kv_type: q4_0` et
    `parallel: 1` restent inchangés.
    """

    #: id -> (ctx llama-swap attendu, c routeur natif attendu si déclaré)
    MODELES = {  # noqa: RUF012
        "gpt-oss-20b-MXFP4": ("32768", "32768"),
        "gemma-4-26B-A4B-it-UD-Q3_K_XL": ("65536", "65536"),
    }

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.entrees = {str(e["id"]): e for e in _entrees_swap()}
        self.presets = self.defauts.split("bc250_router_presets:", 1)[1].split(
            "\nbc250_router_preset_args:", 1
        )[0]

    def test_ctx_llama_swap_plafonne_avec_kv_et_slot_inchanges(self):
        for ident, (ctx, _) in self.MODELES.items():
            self.assertIn(ident, self.entrees, msg=ident)
            entree = self.entrees[ident]
            self.assertEqual(str(entree["ctx"]), ctx, msg=ident)
            self.assertEqual(entree["kv_type"], "q4_0", msg=ident)
            self.assertEqual(str(entree["parallel"]), "1", msg=ident)

    def test_ctx_routeur_natif_aligne_quand_le_preset_existe(self):
        # gpt-oss-20b-MXFP4 est le seul des deux déclaré dans le routeur natif.
        self.assertIn("  gpt-oss-20b-MXFP4:\n", self.presets)
        for ident, (_, c) in self.MODELES.items():
            marqueur = f"  {ident}:\n"
            if marqueur not in self.presets:
                continue
            bloc = re.split(r"\n  (?=\S)", self.presets.split(marqueur)[1])[0]
            lignes = [ligne.strip() for ligne in bloc.splitlines()]
            self.assertIn(f"c: {c}", lignes, msg=ident)
            self.assertIn("parallel: 1", lignes, msg=ident)
            self.assertIn("cache-type-k: q4_0", lignes, msg=ident)
            self.assertIn("cache-type-v: q4_0", lignes, msg=ident)


class CorrectionsDeRevue(unittest.TestCase):
    """Six défauts trouvés à la relecture du rôle (29/10 et 07/12/2026), verrouillés.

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
        indent_cmd = re.search(r"^(\s*)ansible\.builtin\.command:", bloc, re.MULTILINE).group(1)
        indent_env = re.search(r"^(\s*)environment:", bloc, re.MULTILINE).group(1)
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

    def test_budget_disque_ne_s_applique_qu_avec_le_tag_models(self):
        # `preflight.yml` est importé avec `tags: [always]` : sans `when` sur la
        # tâche, le budget du catalogue complet était exigé même en
        # `--skip-tags models`, un run qui ne télécharge pourtant aucun poids —
        # la carte (~52 Gio libres) ne passait jamais ce chemin rapide.
        pre = _lire(ROLE / "tasks/preflight.yml")
        bloc = pre.split("- name: Espace disque pour les modèles", 1)[1]
        bloc = bloc.split("\n- name:", 1)[0]
        whens = [l.strip() for l in bloc.splitlines() if l.strip().startswith("when:")]
        self.assertTrue(whens, "la tâche « Espace disque pour les modèles » doit porter un when")
        self.assertTrue(
            any("ansible_skip_tags" in w and "'models'" in w for w in whens),
            "le when doit référencer ansible_skip_tags et le tag models "
            "(\"'models' not in ansible_skip_tags\")",
        )

    def test_shaders_hors_de_la_boucle_file_et_fichiers_deployes_sans_cr(self):
        # Deux constats du 07/12/2026, verrouillés ici.
        # 1. Ping-pong non idempotent (changed=2 à chaque apply, deux runs
        #    constatés) : la boucle `file` en 0755 et la copie récursive
        #    « Shaders du pilote » en 0644 se disputaient
        #    /usr/local/share/bc250/shaders. Ce répertoire est créé et
        #    possédé par la tâche copy : la boucle `file` ne garde que dri.
        gaming = _lire(ROLE / "tasks/gaming.yml")
        bloc = gaming.split("Répertoires d'accueil du pilote et de ses shaders")[1].split("- name:")[0]
        boucle = bloc.split("loop:", 1)[1]
        self.assertIn("/usr/local/lib64/dri", boucle)
        self.assertNotIn("/usr/local/share/bc250/shaders", boucle)
        # 2. `copy` transfère les octets tels quels : un fichier CRLF du
        #    working tree arriverait sur la carte avec un shebang `bash\r`
        #    (rc 127, vu en live avec bc250-mode). Tout fichier déployé
        #    depuis files/ doit rester sans aucun octet CR.
        fichiers = sorted(
            p
            for p in (ROLE / "files").rglob("*")
            if p.is_file() and "__pycache__" not in p.parts  # artefact local, non déployé
        )
        self.assertTrue(fichiers, "roles/bc250_node/files/ ne doit pas être vide")
        for fichier in fichiers:
            self.assertNotIn(b"\r", fichier.read_bytes(), f"{fichier.name} contient un octet CR")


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
        defauts = _lire_defauts()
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
        self.defauts = _lire_defauts()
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


class GenerationImagesZImageTurbo(unittest.TestCase):
    """Serveur sd-server (Vulkan) + Z-Image-Turbo opt-in derrière llama-swap."""

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.main = _lire(ROLE / "tasks/main.yml")
        self.image_gen = _lire(ROLE / "tasks/image_gen.yml")
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_generation_images_activee_et_binaire_sous_usr_local(self):
        # 10/12/2026 : Elektro a activé Z-Image-Turbo pour ses essais ; le
        # « opt-in par défaut » d'origine est devenu faux. Le test suit la
        # décision consignée dans defaults/main/60_extensions.yml.
        self.assertRegex(self.defauts, r"bc250_image_gen_enabled:\s*true")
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
        # Les moteurs SPÉCIAUX restent écrits en dur, HORS boucle : leurs
        # runtimes dédiés (fork SenseNova, Olala CPU, Clipstral en Python,
        # sd-server, whisper, audio.cpp) ne partagent pas la ligne de commande
        # du llama.cpp du chat, donc ils ne sont pas des entrées de données.
        donnees = _lire(SWAP_MODELS)
        for bloc in (
            "SenseNova-Loop-9B-abliterated-Q4_K_M:",
            "Olala-v1.0-mini-7A1B-q5_k_m:",
            "Mistral-Multimodal-Embed-1B-Q8_0:",
            "stt-fr:",
            "tts-fr:",
        ):
            self.assertIn(f"  {bloc}", self.swap)
            self.assertNotIn(bloc, donnees, msg=f"{bloc} doit rester hors de bc250_swap_models")
        self.assertIn("{{ bc250_sensenova_runtime_dir }}/llama-server", self.swap)
        self.assertIn("{{ bc250_olala_runtime_dir }}/llama-server", self.swap)
        self.assertIn("{{ bc250_clipstral_root }}/clipstral_server.py", self.swap)

    def test_zimage_vae_tiling_obligatoire_pour_1024(self):
        # #286 : sur UMA 512, 1024x1024 sans --vae-tiling tue sd-server par OOM
        # (GTT >= 13,26 Go, MemAvailable 66 Mo, OOM killer noyau) et 768 sans
        # tiling monte a 11,98 Go de GTT et 92 C edge ; avec tiling : 6,60 Go
        # de pic en 1024 (~101 s) et 6,49 Go en 768. Le tiling est donc requis.
        bloc = re.search(
            r"  Z-Image-Turbo:\n(.*?)    checkEndpoint: /v1/models",
            self.swap,
            re.DOTALL,
        )
        self.assertIsNotNone(bloc)
        self.assertIn("--vae-tiling", bloc.group(1))


class InklingEtArchitecturesExotiques(unittest.TestCase):
    """Inkling 2 Mini et architectures exotiques, binaire patché courant v4 a08d6ab7 (Qwen4 inclus)."""

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_inkling_quant_conserve_et_cache_prompt_amont(self):
        self.assertIn('bc250_llama_version: "patched-a08d6ab7-v4"', self.defauts)
        self.assertNotIn('bc250_llama_version: "patched-ca717f3-v3"', self.defauts)
        self.assertNotIn('bc250_llama_version: "patched-ca717f3-v2"', self.defauts)
        entrees = {e["id"]: e for e in _entrees_swap()}
        alias = "Inkling-2-Mini-UD-IQ2_XXS"
        self.assertIn(alias, entrees)
        entree = entrees[alias]
        # Le quant conservé garde son ubatch et ses checkpoints dédiés : le
        # runtime bouclé n'a pas les mêmes buffers que le tronc commun.
        self.assertEqual(entree["ubatch"], "{{ bc250_inkling_ubatch }}")
        self.assertEqual(entree["ctx_checkpoints"], "{{ bc250_inkling_ctx_checkpoints }}")
        self.assertEqual(entree["kv_type"], "q8_0")
        # Sans `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1`, le pilote Vulkan
        # réserve la mémoire hôte visible et le chargement échoue sur 16 Go
        # partagés : la variable est rendue en préfixe `env` par la boucle.
        self.assertEqual(entree["env"], {"GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM": "1"})
        self.assertNotIn(f"  {alias}:", self.swap, "bloc encore recopié en dur")
        self.assertNotIn("Inkling-2-Mini-UD-IQ3_XXS", entrees)
        self.assertIn("--cache-reuse {{ bc250_prompt_cache_reuse }}", self.swap)
        self.assertIn("{% for kv in m.env | dict2items %}", self.swap)

    def test_architectures_exotiques_catalogue_et_routeur(self):
        donnees = _lire(SWAP_MODELS)
        entrees = {e["id"]: e for e in _entrees_swap()}
        name = "nvidia_NVIDIA-Nemotron-Nano-9B-v2-Q4_K_M"
        self.assertIn(f'name: "{name}.gguf"', self.defauts)
        self.assertIn(f"- id: {name}", donnees)
        self.assertNotIn(f"  {name}:", self.swap, "bloc encore recopié en dur")
        # Lot 3 du 21/12/2026 : les trois architectures exotiques dominées ou
        # cassées (RWKV-7, Falcon-H1, BitNet) ne sont plus publiées.
        for retire in (
            "rwkv7-g1h-7.2b-20260710-ctx10240.i1-Q6_K",
            "Falcon-H1-7B-Instruct-Q6_K",
            "BitNet-b1.58-2B-4T-i2_s",
        ):
            self.assertNotIn(retire, entrees)
            self.assertNotIn(f"- id: {retire}", donnees)
        # Le gabarit garde le champ générique `gpu_layers` : même sans BitNet,
        # il ne doit pas figer `--n-gpu-layers 999` pour tous les modèles.
        self.assertIn("{{ m.gpu_layers | default(999) }}", self.swap)
        self.assertNotIn("--n-gpu-layers 999", self.swap)

    def test_tous_les_modeles_chat_ont_cache_reuse_et_slot_save_path(self):
        # Le contrat est passé des blocs en dur du gabarit aux entrées de
        # `25_swap_models.yml` : chaque modèle texte servi garde le cache de
        # prompt (`--cache-reuse`) et le slot sauvegardé, et chaque poids servi
        # existe au catalogue (sinon llama-swap liste un modèle orphelin).
        catalogue = self.defauts.split("\nbc250_models:")[1]
        entrees = _entrees_swap()
        self.assertGreaterEqual(len(entrees), 35, "catalogue swap complet")
        ids = [str(e["id"]) for e in entrees]
        self.assertEqual(len(ids), len(set(ids)), "ids uniques")
        # Serveurs d'EMBEDDINGS : ni cache de prompt ni slot sauvegardé (le KV
        # lexical n'est pas réutilisé d'une requête à l'autre).
        embeddings = {"Qwen3-Embedding-4B-Q4_K_M", "bge-m3-q8_0",
                      "Qwen3-VL-Embedding-2B-Q4_K_M", "EmbeddingGemma-2-Q8_0"}
        # 14/12/2026 : le preset audio temps réel est un session WebSocket
        # holdue pendant tout l'appel, pas une suite de requêtes indépendantes :
        # ni cache de prompt ni slot-save n'ont été mesurés sur ce GGUF.
        audio_realtime = {"LFM3-Audio-2B-Q4_K_M"}
        # Exception mesurée le 09/12/2026 : le cache de prompt 256 en plus du
        # KV q5_1 de 44 couches logiques a fait OOM-killer llama-server.
        # 11/12/2026 : ZAYA1.5 a ete bancé sans cache-reuse ni ngram ; les deux
        # ne sont pas mesurés sur ce GGUF, on ne les promouvoit pas par
        # harmonisation (cf. règle A/B du skill BC-250).
        sans_cache_reuse = {"Nanbeige4.3-3B-Q6_K", "Zaya1.5-8B-Diffusion-Q4_K_M",
                            "Luciole-8B-Instruct-1.1-Q4_K_M",
                            # 16/12/2026 : qwen35 hybride lineaire/attention,
                            # `--cache-reuse` est refuse par le contexte.
                            "Loyal-6GB",
                            # 20/12/2026 : muse-glimmer hybride SWA/global,
                            # llama.cpp refuse `--cache-reuse` sur ce contexte.
                            "Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M"}
        regardes = 0
        for entree in entrees:
            for cle in ("id", "name", "file", "ctx", "parallel"):
                self.assertIn(cle, entree, msg=f"{entree.get('id')} : `{cle}` manquant")
            self.assertTrue(str(entree["ctx"]).isdigit(), msg=str(entree["id"]))
            self.assertTrue(str(entree["parallel"]).isdigit(), msg=str(entree["id"]))
            self.assertTrue(str(entree["file"]).endswith(".gguf"), msg=str(entree["id"]))
            fichier = str(entree["file"])
            if "{{" in fichier:  # chat 4B : fichier dérivé de bc250_audio_chat_model
                continue
            self.assertIn(f'name: "{fichier}"', catalogue, msg=str(entree["id"]))
            if entree["id"] in embeddings:
                self.assertFalse(_actif(entree, "cache_reuse"), msg=str(entree["id"]))
                self.assertFalse(_actif(entree, "slot_save"), msg=str(entree["id"]))
                continue
            if entree["id"] in audio_realtime:
                self.assertFalse(_actif(entree, "cache_reuse"), msg=str(entree["id"]))
                self.assertFalse(_actif(entree, "slot_save"), msg=str(entree["id"]))
                continue
            regardes += 1
            self.assertTrue(_actif(entree, "slot_save"), msg=str(entree["id"]))
            if str(entree["id"]) in sans_cache_reuse:
                self.assertFalse(_actif(entree, "cache_reuse"), msg=str(entree["id"]))
                continue
            self.assertTrue(_actif(entree, "cache_reuse"), msg=str(entree["id"]))
        self.assertGreaterEqual(regardes, 25)
        # Le chat 4B du routeur vocal doit rester au catalogue lui aussi.
        self.assertIn('name: "Qwen3.5-4B-Q6_K.gguf"', catalogue)
        # Les deux gardes vivent dans la BOUCLE, pas dans chaque entrée.
        for garde in (
            (
                "{% if m.cache_reuse | default(true) | bool and "
                "bc250_prompt_cache_reuse | int > 0 %}"
            ),
            (
                "{% if m.slot_save | default(true) | bool and "
                "bc250_slot_save_path | length > 0 %}"
            ),
        ):
            self.assertIn(garde, self.swap)


class GardeVulkanQwen3Vl(unittest.TestCase):
    """TASK-031 : garde Vulkan conservée sur le modèle vision Qwen3-VL-8B.

    Le correctif TASK-031 (2026-12-08) avait été posé sur l'ancien modèle
    vision, tué par l'OOM-killer noyau au spawn sans la variable. Son
    remplaçant Qwen3VL-8B-Instruct (banc du 21/12/2026) garde la même garde :
    le gabarit rend `env KEY=value` en préfixe de la commande et
    `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1` force les tenseurs en VRAM
    device-local au lieu de la mémoire hôte visible (RAM système).
    """

    ID = "Qwen3VL-8B-Instruct-Q4_K_M"
    MMPROJ = "mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf"

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_qwen3_vl_budget_memoire_et_env_vulkan(self):
        entrees = {e["id"]: e for e in _entrees_swap()}
        self.assertIn(self.ID, entrees)
        entree = entrees[self.ID]
        # Projecteur présent ET câblé dans le catalogue (sinon le GGUF se
        # charge en texte seul, ou pire : chemin invalide = crash au spawn).
        self.assertEqual(entree["mmproj"], self.MMPROJ)
        catalogue = self.defauts.split("\nbc250_models:")[1]
        self.assertIn(f'name: "{self.ID}.gguf"', catalogue)
        self.assertIn(f'name: "{self.MMPROJ}"', catalogue)
        # Garde Vulkan : mémoire hôte visible désactivée, comme Inkling.
        self.assertEqual(
            entree["env"], {"GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM": "1"}
        )
        # Preset mesuré au banc du 21/12/2026 : 64k (58,2/58,5 tok/s, prefill
        # 505 tok/s, OCR/vision parfait en 4,0 s, MemAvailable min 3 790 Mio),
        # KV asymétrique K=q8_0 / V=q4_0, ubatch 384, batch 4096. Le banc
        # tournait avec `ngram-mod,ngram-simple`, mais SANS A/B contre l'absence
        # de ngram : audit #284 (Qwen3VL cité non validé) → spec_type retiré,
        # spec_ngram désactivé, aucune preuve écrite de gain.
        self.assertEqual(str(entree["ctx"]), "65536")
        self.assertEqual(str(entree["parallel"]), "1")
        self.assertEqual(entree["kv_type_k"], "q8_0")
        self.assertEqual(entree["kv_type_v"], "q4_0")
        self.assertNotIn("kv_type", entree)
        self.assertEqual(str(entree["ubatch"]), "384")
        self.assertEqual(str(entree["batch"]), "4096")
        self.assertNotIn("spec_type", entree)
        self.assertFalse(_actif(entree, "spec_ngram", defaut=False))
        # Le gabarit doit rendre ce env en préfixe de la commande du modèle.
        self.assertIn("{% if m.env is defined %}env", self.swap)
        self.assertIn("{% for kv in m.env | dict2items %}", self.swap)

    def test_tous_les_modeles_mmproj_ont_leur_projecteur_au_catalogue(self):
        # Non-régression généralisée : toute entrée `mmproj` référence un
        # fichier listé dans `10_models_catalog.yml` (téléchargé avec le
        # tag `models`), sinon llama-swap liste un modèle qui crashe au
        # spawn avec un chemin invalide.
        catalogue = self.defauts.split("\nbc250_models:")[1]
        vision = [
            e
            for e in _entrees_swap()
            if e.get("mmproj") and "{{" not in str(e["mmproj"])
        ]
        self.assertGreaterEqual(len(vision), 3, "modèles vision attendus")
        for entree in vision:
            self.assertIn(
                f'name: "{entree["mmproj"]}"',
                catalogue,
                msg=f'{entree["id"]} : mmproj {entree["mmproj"]} absent du catalogue',
            )


class Qwen4Promotion32k(unittest.TestCase):
    """Qwen4-35B-A3B IQ1_S servi à 32k avec la table PLE sur SSD."""

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_binaire_avec_tokenizer_qwen4(self):
        self.assertIn('bc250_llama_version: "patched-a08d6ab7-v4"', self.defauts)
        self.assertIn(
            'bc250_llama_sha256: "ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2"',
            self.defauts,
        )
        self.assertNotIn('bc250_llama_version: "patched-ca717f3-v3"', self.defauts)
        self.assertNotIn('bc250_llama_version: "patched-ca717f3-v2"', self.defauts)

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
        entrees = {e["id"]: e for e in _entrees_swap()}
        self.assertIn("Qwen4-35B-A3B-UD-IQ1_S", entrees)
        entree = entrees["Qwen4-35B-A3B-UD-IQ1_S"]
        self.assertEqual(str(entree["ctx"]), "32768")
        self.assertEqual(str(entree["parallel"]), "1")
        self.assertEqual(entree["kv_type"], "q4_0")
        # TASK-028 : ubatch 512 (`bc250_fast_ubatch`), mesuré en prefill +43 %.
        self.assertEqual(entree["ubatch"], "{{ bc250_fast_ubatch }}")
        # Le premier shard suffit : llama.cpp ouvre les suivants tout seul.
        self.assertEqual(entree["file"], "Qwen4-35B-A3B-UD-IQ1_S-00001-of-00002.gguf")
        self.assertEqual(
            entree["extra_args"],
            [
                "--fit off",
                "--load-mode mmap",
                "--lazy-mode on",
                "--override-tensor per_layer_token_embd=CPU",
            ],
        )
        # Le bloc est désormais RENDU par la boucle : le gabarit ne doit plus
        # recopier ni le bloc, ni ses flags, ni ses valeurs.
        self.assertIn("{% for m in bc250_swap_models %}", self.swap)
        self.assertIn("--ctx-size {{ m.ctx }} --parallel {{ m.parallel }}", self.swap)
        self.assertIn("--cache-type-k {{ m.kv_type }} --cache-type-v {{ m.kv_type }}", self.swap)
        self.assertIn("{% for a in m.extra_args | default([]) %}", self.swap)
        self.assertNotIn("  Qwen4-35B-A3B-UD-IQ1_S:", self.swap)
        self.assertNotIn("--override-tensor per_layer_token_embd=CPU", self.swap)
        self.assertNotIn("--ctx-size 32768", self.swap)
        # Un seul `cmd:` par modèle dans le gabarit : la boucle, puis les
        # moteurs spéciaux qui ont leur propre runtime.
        self.assertLessEqual(self.swap.count("cmd: >-"), 8)

    def test_preset_routeur_natif_reste_a_32k(self):
        self.assertIn("  Qwen4-35B-A3B-UD-IQ1_S:\n    c: 32768\n", self.defauts)


class Qwen4CyberLora(unittest.TestCase):
    """Variante Cyber servie par LoRA sur les poids Qwen4 IQ1_S du stock."""

    LORA = "Qwen4-35B-A3B-Cyber-LoRA.gguf"
    OID = "db31a6e7ae257a6ccc723ed8599ffc2ce14f911f6a0a871afd9277d6d7892533"
    ID = "Qwen4-35B-A3B-Cyber-LoRA"

    def setUp(self) -> None:
        self.defauts = _lire_defauts()

    def test_lora_catalogue_avec_son_oid(self):
        self.assertIn(f'name: "{self.LORA}"', self.defauts)
        self.assertIn(f'sha256: "{self.OID}"', self.defauts)

    def test_preset_llama_swap_reste_sur_la_base_stock(self):
        entrees = {e["id"]: e for e in _entrees_swap()}
        self.assertIn(self.ID, entrees)
        entree = entrees[self.ID]
        self.assertEqual(
            entree["file"], "Qwen4-35B-A3B-UD-IQ1_S-00001-of-00002.gguf"
        )
        self.assertEqual(str(entree["ctx"]), "32768")
        self.assertEqual(str(entree["parallel"]), "1")
        self.assertEqual(entree["kv_type"], "q4_0")
        self.assertIn(
            f"--lora /var/lib/bc250/models/{self.LORA}", entree["extra_args"]
        )
        for flag in ("--load-mode mmap", "--lazy-mode on",
                     "--override-tensor per_layer_token_embd=CPU"):
            self.assertIn(flag, entree["extra_args"])
        self.assertIn("Qwen4-35B-A3B-UD-IQ1_S", entrees)

    def test_preset_routeur_natif_porte_le_lora(self):
        self.assertIn(f"  {self.ID}:\n    c: 32768\n", self.defauts)
        self.assertIn(
            f"lora: /var/lib/bc250/models/{self.LORA}", self.defauts
        )


class SelfForge35BLora(unittest.TestCase):
    """Support de build SelfForge-35B gen-3.2 conservé, modèle retiré au lot 3.

    Le modèle n'est plus publié (swap, routeur natif, catalogue, sélection) ;
    le build local reste dormant, gardé par l'appartenance de l'ID à
    `bc250_model_ids_active` dans les tâches du rôle.
    """

    ID = "SelfForge-35B-LoRA"
    LORA = "selforge-lora-20261214/selfforge-gen3.2-lora-f16-filtered.gguf"

    def setUp(self) -> None:
        self.defauts = _lire_defauts()

    def test_modele_retire_des_structures_actives(self):
        catalogue = self.defauts.split("\nbc250_models:")[1].split("\nbc250_download_models:")[0]
        presets = self.defauts.split("bc250_router_presets:", 1)[1].split("\nbc250_router_preset_args:", 1)[0]
        selection = _lire(DEFAUTS / "15_model_selection.yml")
        self.assertNotIn(self.ID, {e["id"] for e in _entrees_swap()})
        self.assertNotIn(self.ID, catalogue)
        self.assertNotIn(f"  {self.ID}:\n", presets)
        self.assertNotIn(f'id: "{self.ID}"', selection)
        self.assertNotIn("selforge-lora-20261214", presets)

    def test_generation_reproductible_sans_torch(self):
        # Pas de GGUF converti publié : le rôle reconstruit le fichier sur une
        # carte neuve depuis le safetensors épinglé, avec un script stdlib
        # seulement (pas de torch/transformers/gguf à installer sur la carte).
        self.assertIn(
            'bc250_selforge_lora_source_url: '
            '"https://huggingface.co/joshuaswarren/SelfForge-35B/resolve/main/adapter_model.safetensors"',
            self.defauts,
        )
        self.assertIn(
            'bc250_selforge_lora_source_sha256: '
            '"890b7b9f526744a6013cebf262563189f25fa13d034f1de89da00b15fe93c098"',
            self.defauts,
        )
        self.assertIn(
            'bc250_selforge_lora_expected_sha256: '
            '"2d70f55cf45036f206a493134bc711f155611a07064ac9c7b6e2d2131e635e6a"',
            self.defauts,
        )
        self.assertIn(
            'bc250_selforge_lora_relative_dir: "selforge-lora-20261214"', self.defauts
        )
        self.assertIn(
            'bc250_selforge_lora_filename: "selfforge-gen3.2-lora-f16-filtered.gguf"',
            self.defauts,
        )
        self.assertIn("bc250_selforge_lora_expected_tensors: 668", self.defauts)
        self.assertIn("bc250_selforge_lora_expected_size: 197546528", self.defauts)
        for shard in (
            "Qwen4-35B-A3B-UD-IQ1_S-00001-of-00002.gguf",
            "Qwen4-35B-A3B-UD-IQ1_S-00002-of-00002.gguf",
        ):
            self.assertIn(f'  - "{shard}"', self.defauts)

        script = _lire(ROLE / "files/selfforge_lora_build.py")
        for interdit in (
            "import torch",
            "from torch",
            "import transformers",
            "from transformers",
            "import gguf",
            "from gguf",
            "import numpy",
            "from numpy",
        ):
            self.assertNotIn(interdit, script)
        self.assertIn("def base_tensor_names", script)
        self.assertIn("expected_sha256", script)
        self.assertIn("indexer", script)
        self.assertIn("reorder_v_index", script)

        taches = _lire(ROLE / "tasks/selforge_lora.yml")
        self.assertIn("checksum: \"sha256:{{ bc250_selforge_lora_source_sha256 }}\"", taches)
        self.assertIn("src: selfforge_lora_build.py", taches)
        self.assertIn("--expected-sha256", taches)
        self.assertIn("bc250_selforge_lora_expected_sha256", taches)
        self.assertIn("ansible.builtin.stat:", taches)
        self.assertIn("checksum_algorithm: sha256", taches)
        self.assertNotIn("pip install", taches)
        self.assertNotIn("rpm-ostree", taches)

        principal = _lire(ROLE / "tasks/main.yml")
        self.assertIn("import_tasks: selforge_lora.yml", principal)
        self.assertLess(principal.index("models.yml"), principal.index("selforge_lora.yml"))
        self.assertLess(principal.index("selforge_lora.yml"), principal.index("inference.yml"))
        self.assertRegex(
            principal.split("import_tasks: selforge_lora.yml", 1)[1].split("- name:")[0],
            r"tags:\s*\[models\]",
        )


class TASK028Qwen4BenchUb512(unittest.TestCase):
    """TASK-028 — banc live Qwen4-35B-A3B du 08/12/2026 (b12977, 32k, KV q4_0).

    Mesuré sur la BC-250 (prefill 13 249 jetons, 3 générations de 256 jetons) :
    ubatch 512 = prefill 537,8 tok/s contre 375,8 à ubatch 128 (+43 %), decode
    inchangé (61,7 vs 63,2 tok/s, dans le bruit), MemAvailable min 4,8 Gio
    (contre 5,0 Gio). `--spec-type draft-mtp` (n-max 3 et 4) mesuré en
    régression (52,5 / 43,3 tok/s decode) : le GGUF porte pourtant une tête
    nextn, mais le coût du brouillon dépasse le gain sur gfx1013/Vulkan.
    b13000 et b13077 (testés live, sha256 vérifié) : aucun gain significatif,
    `bc250_llama_version` était resté à b12977 à l'époque de ce banc (le pin
    courant est `patched-a08d6ab7-v4`). `--slot-save-path` : sauvegarde OK
    (162 Mo en 70 ms) mais pas de restauration mesurée au cold start à
    l'époque ; le ticket #284 l'active tout de même par défaut
    (`bc250_slot_save_path: "{{ bc250_slot_cache_dir }}"`), avec un cache
    purgé après 7 jours par systemd-tmpfiles.
    """

    QWEN4 = ("Qwen4-35B-A3B-UD-IQ1_S", "Qwen4-35B-A3B-Cyber-LoRA",
             "Qwen4-35B-A3B-Hermes-Concise-LoRA", "Qwen4-35B-A3B-OMP-v3-LoRA")

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_fast_ubatch_vaut_512(self):
        self.assertIn("bc250_fast_ubatch: 512", self.defauts)

    def test_ubatch_512_sur_les_deux_presets_swap_qwen4(self):
        entrees = {e["id"]: e for e in _entrees_swap()}
        for ident in self.QWEN4:
            self.assertIn(ident, entrees)
            self.assertEqual(
                entrees[ident]["ubatch"], "{{ bc250_fast_ubatch }}", msg=ident
            )

    def test_ubatch_size_512_dans_les_presets_routeur_qwen4(self):
        # Surcharge PAR MODÈLE : le tronc commun `[*]` reste à ubatch 128 pour
        # ne pas changer les autres modèles du routeur natif sans mesure.
        self.assertIn("  ubatch-size: 128\n", self.defauts)
        for ident in self.QWEN4:
            marqueur = f"  {ident}:\n"
            self.assertIn(marqueur, self.defauts)
            # Découpe au prochain bloc (ligne indentée de exactement 2 espaces).
            bloc = re.split(r"\n  (?=\S)", self.defauts.split(marqueur)[1])[0]
            self.assertIn("ubatch-size: 512", bloc, msg=ident)

    def test_pas_de_draft_mtp_dans_les_presets(self):
        self.assertNotIn("draft-mtp", self.defauts)
        self.assertNotIn("draft-mtp", self.swap)

    def test_slot_save_path_actif_avec_purge_7_jours(self):
        # Ticket #284 : le slot-save n'est plus vide, il pointe sur le cache
        # du rôle (/var/lib/bc250/slot-cache) purgé par tmpfiles.
        self.assertRegex(
            self.defauts,
            r'bc250_slot_save_path:\s*"\{\{\s*bc250_slot_cache_dir\s*\}\}"',
        )
        self.assertNotRegex(self.defauts, r'(?m)^bc250_slot_save_path:\s*""')
        self.assertRegex(self.defauts, r'bc250_slot_cache_max_age:\s*"7d"')

    def test_fix_task031_qwen3_vl_preserve(self):
        entrees = {e["id"]: e for e in _entrees_swap()}
        vl = entrees["Qwen3VL-8B-Instruct-Q4_K_M"]
        self.assertEqual(str(vl["ctx"]), "65536")
        self.assertEqual(vl["kv_type_k"], "q8_0")
        self.assertEqual(vl["kv_type_v"], "q4_0")
        self.assertIn("GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM", str(vl.get("env")))


class Qwen4LorasBanc09(unittest.TestCase):
    """Deux LoRA retenus le 09/12/2026 après banc de débit et de tâches."""

    ATTACHEES = {  # noqa: RUF012
        "Qwen4-35B-A3B-Hermes-Concise-LoRA": "Qwen4-35B-A3B-Pi-Hermes-Concise-LoRA-f16.gguf",
        "Qwen4-35B-A3B-OMP-v3-LoRA": "Qwen4-35B-A3B-omp-v3-lora-f16.gguf",
    }

    def setUp(self) -> None:
        self.defauts = _lire_defauts()

    def test_catalogue_avec_les_oid_du_banc(self):
        for oid in (
            "7c06997ce80fd4307ad54e1db1754282bf8e58aab2843725b64f637458e39ed8",
            "be8617a284b66a6ffbc9ddb370505af55902d5b25a7fd860abfdbda21024de16",
        ):
            self.assertIn(f'sha256: "{oid}"', self.defauts)

    def test_presets_llama_swap_pointent_la_base_stock(self):
        entrees = {e["id"]: e for e in _entrees_swap()}
        for ident, fichier in self.ATTACHEES.items():
            self.assertIn(ident, entrees)
            e = entrees[ident]
            self.assertEqual(e["file"], "Qwen4-35B-A3B-UD-IQ1_S-00001-of-00002.gguf")
            self.assertEqual(str(e["ctx"]), "32768")
            self.assertEqual(e["kv_type"], "q4_0")
            self.assertIn(f"--lora /var/lib/bc250/models/{fichier}", e["extra_args"])
        marc = "  Qwen4-35B-A3B-OMP-v3-LoRA:\n    c: 32768\n"
        self.assertIn(marc, self.defauts)


class Qwen4FitOffCoreDump(unittest.TestCase):
    """#194 — core-dump du 21/12/2026 dans la passe d'auto-fit de b12977.

    Pile du thread principal : ggml_abort → ggml_backend_sched_split_graph →
    llama_context::graph_reserve (resolve_fused_ops), via common_fit_apply.
    `--n-gpu-layers 999` est fixé par l'utilisateur : fit ne peut rien ajuster
    et ne fait que mesurer. `--fit off` retire cette passe fautive des deux
    côtés — argument long dans llama-swap, clé `fit` du preset `.ini` du
    routeur natif (`fit = off`). Chargement vérifié sur la carte avec
    `--fit off` ; les flags historiques restent tous en place.
    """

    #: Les quatre entrées Qwen4 (base stock + trois variantes LoRA).
    QWEN4 = TASK028Qwen4BenchUb512.QWEN4
    #: Flags qui doivent survivre au correctif (on ne corrige pas en retirant).
    FLAGS_HISTORIQUES = (
        "--load-mode mmap",
        "--lazy-mode on",
        "--override-tensor per_layer_token_embd=CPU",
    )

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.entrees = {str(e["id"]): e for e in _entrees_swap()}
        self.presets = self.defauts.split("bc250_router_presets:", 1)[1].split(
            "\nbc250_router_preset_args:", 1
        )[0]

    def _bloc_preset(self, ident: str) -> list[str]:
        """Lignes (strippées) du bloc de preset `ident` du routeur natif."""
        marqueur = f"  {ident}:\n"
        self.assertIn(marqueur, self.presets, msg=ident)
        # Découpe au prochain bloc (ligne indentée de exactement 2 espaces).
        bloc = re.split(r"\n  (?=\S)", self.presets.split(marqueur)[1])[0]
        return [ligne.strip() for ligne in bloc.splitlines()]

    def test_swap_qwen4_portent_fit_off(self):
        for ident in self.QWEN4:
            self.assertIn(ident, self.entrees, msg=ident)
            self.assertIn(
                "--fit off", self.entrees[ident]["extra_args"], msg=ident
            )

    def test_presets_routeur_qwen4_portent_fit_off(self):
        for ident in self.QWEN4:
            self.assertIn('fit: "off"', self._bloc_preset(ident), msg=ident)

    def test_flags_historiques_et_ubatch_conserves_sur_les_quatre(self):
        for ident in self.QWEN4:
            entree = self.entrees[ident]
            for flag in self.FLAGS_HISTORIQUES:
                self.assertIn(flag, entree["extra_args"], msg=f"{ident} : {flag} perdu")
            self.assertEqual(
                entree["ubatch"], "{{ bc250_fast_ubatch }}", msg=ident
            )
            lignes = self._bloc_preset(ident)
            for attendu in (
                "load-mode: mmap",
                'lazy-mode: "on"',
                "override-tensor: per_layer_token_embd=CPU",
                "ubatch-size: 512",
            ):
                self.assertIn(attendu, lignes, msg=f"{ident} : {attendu} perdu")

    def test_aucun_preset_qwen4_sans_fit_off(self):
        # Négatif générique : clé `fit` absente OU valeur autre que "off"
        # (ex. "on", vide) doit échouer pour chacun des quatre presets.
        for ident in self.QWEN4:
            valeurs = re.findall(
                r"^[ \t]*fit:[ \t]*(.*?)[ \t]*$",
                "\n".join(self._bloc_preset(ident)),
                re.MULTILINE,
            )
            self.assertTrue(valeurs, msg=f"{ident} : clé `fit` absente")
            for valeur in valeurs:
                self.assertEqual(
                    valeur.strip('"'),
                    "off",
                    msg=f"{ident} : fit={valeur!r} au lieu de \"off\"",
                )


class Qwen36DistillLora(unittest.TestCase):
    """LoRA Distill retenu le 09/12/2026 sur la base Qwen3.6 IQ2_XXS."""

    ID = 'Qwen3.6-35B-A3B-Distill-LoRA'
    FICHIER = 'lododo-Distill-v1.0-lora-f16.gguf'
    OID = '0deeac43ea7c5bb55027942296844b187c6a6d60a6fe6753a73cd75961143720'

    def setUp(self) -> None:
        self.defauts = _lire_defauts()

    def test_catalogue_avec_oid(self):
        self.assertIn(f'name: "{self.FICHIER}"', self.defauts)
        self.assertIn(f'sha256: "{self.OID}"', self.defauts)

    def test_preset_llama_swap_et_natif(self):
        # Ticket #204 (bench du 21/12/2026) : même base IQ2_XXS que le preset
        # stock → c 65536 (limite ~74k du KV q8_0/q4_0), KV K=q8_0 / V=q4_0,
        # ubatch 512. Le preset routeur natif est aligné sur le swap.
        entrees = {e['id']: e for e in _entrees_swap()}
        self.assertIn(self.ID, entrees)
        e = entrees[self.ID]
        self.assertEqual(e['file'], 'Qwen3.6-35B-A3B-UD-IQ2_XXS.gguf')
        self.assertEqual(str(e['ctx']), '65536')
        self.assertEqual(str(e['parallel']), '1')
        self.assertEqual(e['ubatch'], '{{ bc250_fast_ubatch }}')
        self.assertEqual(e['kv_type_k'], 'q8_0')
        self.assertEqual(e['kv_type_v'], 'q4_0')
        self.assertNotIn('kv_type', e)
        self.assertIn(f'--lora /var/lib/bc250/models/{self.FICHIER}', e['extra_args'])
        self.assertIn(f'  {self.ID}:\n    c: 65536\n', self.defauts)
        marqueur = f'  {self.ID}:\n'
        bloc = re.split(r'\n  (?=\S)', self.defauts.split(marqueur)[1])[0]
        for attendu in (
            '    c: 65536',
            '    parallel: 1',
            '    ubatch-size: 512',
            '    cache-type-k: q8_0',
            '    cache-type-v: q4_0',
            f'    lora: /var/lib/bc250/models/{self.FICHIER}',
        ):
            self.assertIn(attendu, bloc.splitlines(), msg=attendu)


class Loyal6GB(unittest.TestCase):
    """Loyal 6GB : runtime patché explicite, 64k, sans ngram ni cache-reuse."""

    ID = "Loyal-6GB"
    FILE = "loyal-6gb.gguf"
    SHA = "fd6c4ab8bad7bd626b70c14fe139818b2501c54ced96130672afc01aed8ec079"

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_catalogue_avec_sha_de_l_editeur(self):
        self.assertIn(f'name: "{self.FILE}"', self.defauts)
        self.assertIn(f'sha256: "{self.SHA}"', self.defauts)

    def test_preset_swap_porte_le_runtime_dedie(self):
        entrees = {e["id"]: e for e in _entrees_swap()}
        self.assertIn(self.ID, entrees)
        e = entrees[self.ID]
        self.assertEqual(e["file"], self.FILE)
        self.assertEqual(str(e["ctx"]), "65536")
        self.assertEqual(str(e["parallel"]), "1")
        self.assertEqual(e["kv_type"], "q8_0")
        self.assertEqual(str(e["ubatch"]), "{{ bc250_chat_ubatch }}")
        self.assertEqual(e["binary"], "{{ bc250_loyal_bin }}")
        self.assertEqual(e["env"], {"LD_LIBRARY_PATH": "{{ bc250_loyal_runtime_dir }}"})
        self.assertFalse(_actif(e, "spec_ngram", defaut=False))
        self.assertFalse(_actif(e, "cache_reuse"))

    def test_gabarit_utilise_le_binaire_par_defaut(self):
        # La boucle garde le binaire du chat quand `binary` est absent.
        self.assertIn("{{ m.binary | default(bc250_llama_bin) }}", self.swap)
        self.assertIn('bc250_loyal_runtime_dir: "/usr/local/lib/bc250/llama.cpp/loyal-1f1e6cb"', self.defauts)
        self.assertIn('bc250_loyal_bin: "{{ bc250_loyal_runtime_dir }}/llama-server"', self.defauts)


class MuseGlimmer15(unittest.TestCase):
    """Muse Glimmer 1.5 30B : DMix IQ3_M, 128k, KV asymétrique, ngram-mod 16/4."""

    ID = "Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M"
    FILE = "Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M.gguf"
    SHA = "caa785bfbc8557d1188c87276743e775d4f33dd549180b7628fa32135080ae14"

    def setUp(self) -> None:
        self.defauts = _lire_defauts()

    def test_catalogue_avec_sha(self):
        self.assertIn(f'name: "{self.FILE}"', self.defauts)
        self.assertIn(f'sha256: "{self.SHA}"', self.defauts)
        self.assertIn('size_gib: 11.58', self.defauts)

    def test_preset_swap(self):
        entrees = {e["id"]: e for e in _entrees_swap()}
        self.assertIn(self.ID, entrees)
        e = entrees[self.ID]
        self.assertEqual(e["file"], self.FILE)
        self.assertEqual(str(e["ctx"]), "131072")
        self.assertEqual(str(e["parallel"]), "1")
        self.assertEqual(e["kv_type_k"], "q8_0")
        self.assertEqual(e["kv_type_v"], "q4_0")
        self.assertNotIn("kv_type", e)
        # Ticket #204 (bench du 21/12/2026) : -ub 256 (prefill 138,8 → 149,0
        # t/s, +7,3 %, +123 Mio GTT), en évitant -ub 512 en soutenu sur Muse
        # (89 °C / 171 W). Batch 4096 conservé.
        self.assertEqual(str(e["ubatch"]), "256")
        self.assertEqual(str(e["batch"]), "4096")
        # Ticket #204 (bench du 21/12/2026) : ngram-mod 16/4 remplace
        # ngram-simple ; les deux paramètres passent par la boucle extra_args.
        self.assertEqual(e["spec_type"], "ngram-mod")
        self.assertEqual(
            e["extra_args"],
            ["--spec-ngram-mod-n-max 16", "--spec-ngram-mod-n-min 4"],
        )
        self.assertTrue(_actif(e, "spec_ngram", defaut=False))
        self.assertFalse(_actif(e, "cache_reuse"))


class ChampsSwapAvances(unittest.TestCase):
    """KV asymétrique, `--batch-size` et `--spec-type` configurable.

    Comme partout dans ce fichier, le contrat est vérifié en TEXTE (ni YAML ni
    moteur Jinja2) : ce sont les fragments conditionnels du gabarit qui sont
    verrouillés, avec les données qui les alimentent. Les entrées historiques
    (`kv_type`, `spec_ngram: true`) doivent rendre exactement les mêmes flags.
    """

    ID = "Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M"
    #: Ticket #206 : Nemotron aligné sur le banc du 21/12 (JSON 5/5).
    #: Lot 3 du 21/12/2026 : Qwen3VL et Devstral mesurés en K=q8_0 / V=q4_0.
    #: Ticket #204 (bench du 21/12/2026) : les deux Qwen3.6 (stock et Distill,
    #: même base IQ2_XXS) passent aussi en K=q8_0 / V=q4_0 (ΔPPL +0,09 %).
    ASYMETRIQUES = (
        "NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL",
        "Qwen3.6-35B-A3B-UD-IQ2_XXS",
        "Qwen3.6-35B-A3B-Distill-LoRA",
        ID,
        "Qwen3VL-8B-Instruct-Q4_K_M",
        "Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS",
    )
    AVEC_BATCH = (
        ID,
        "GLM-4.7-Flash-UD-IQ3_XXS",
        "Qwen3VL-8B-Instruct-Q4_K_M",
        "Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS",
    )
    #: Ticket #216 : GLM, gemma et les deux Qwen3.6 n'ont plus aucun spec_type
    #: ni spec_ngram actif. Audit #284 : Qwen3VL et Devstral perdent aussi leur
    #: spec_type (banc mesuré avec ngram mais sans A/B) ; Muse, preuve #204,
    #: est la seule entrée à porter un spec_type / spec_ngram actif.
    AVEC_SPEC_TYPE = (ID,)

    def setUp(self) -> None:
        self.boucle = _boucle_swap()
        self.entrees = {str(e["id"]): e for e in _entrees_swap()}

    def test_kv_asymetrique_avec_fallback_symetrique(self):
        self.assertIn(
            "{% if m.kv_type_k is defined and m.kv_type_v is defined %}"
            "--cache-type-k {{ m.kv_type_k }} --cache-type-v {{ m.kv_type_v }} "
            "{% elif m.kv_type is defined %}"
            "--cache-type-k {{ m.kv_type }} --cache-type-v {{ m.kv_type }} "
            "{% endif %}",
            self.boucle,
        )
        asymetriques = [i for i, e in self.entrees.items() if "kv_type_k" in e]
        self.assertEqual(asymetriques, list(self.ASYMETRIQUES))
        for ident in self.ASYMETRIQUES:
            e = self.entrees[ident]
            self.assertEqual(e["kv_type_k"], "q8_0", msg=ident)
            self.assertEqual(e["kv_type_v"], "q4_0", msg=ident)
            self.assertNotIn("kv_type", e, msg=ident)
        # GLM-4.7-Flash refuse le KV asymétrique : il reste en kv_type q4_0
        # symétrique, jamais en kv_type_k / kv_type_v.
        glm = self.entrees["GLM-4.7-Flash-UD-IQ3_XXS"]
        self.assertEqual(glm["kv_type"], "q4_0")
        self.assertNotIn("kv_type_k", glm)
        self.assertNotIn("kv_type_v", glm)
        # Rétrocompatibilité : aucune entrée historique ne mélange les deux
        # formes, donc le rendu `--cache-type-k X --cache-type-v X` reste.
        for ident, entree in self.entrees.items():
            if "kv_type" in entree:
                self.assertNotIn("kv_type_k", entree, msg=ident)
                self.assertNotIn("kv_type_v", entree, msg=ident)

    def test_batch_size_sans_valeur_implicite(self):
        self.assertIn(
            "{% if m.batch is defined %} --batch-size {{ m.batch }}{% endif %}",
            self.boucle,
        )
        self.assertEqual(self.boucle.count("--batch-size {{ m.batch }}"), 1)
        avec_batch = [i for i, e in self.entrees.items() if "batch" in e]
        self.assertEqual(avec_batch, list(self.AVEC_BATCH))
        for ident in self.AVEC_BATCH:
            self.assertEqual(str(self.entrees[ident]["batch"]), "4096", msg=ident)

    def test_spec_type_sous_garde_et_heritage_ngram_mod(self):
        self.assertIn(
            "{% if m.spec_type is defined and bc250_spec_ngram_enabled | bool %}"
            " --spec-type {{ m.spec_type }}{% else %}"
            "{% if m.spec_ngram | default(false) | bool and "
            "bc250_spec_ngram_enabled | bool %} --spec-type ngram-mod"
            "{% endif %}{% endif %}",
            self.boucle,
        )
        avec_spec_type = [i for i, e in self.entrees.items() if "spec_type" in e]
        self.assertEqual(avec_spec_type, list(self.AVEC_SPEC_TYPE))
        # Ticket #204 : Muse passe de ngram-simple à ngram-mod (16/4 en extra_args).
        self.assertEqual(self.entrees[self.ID]["spec_type"], "ngram-mod")
        # Audit #284 : plus aucune entrée en `ngram-mod,ngram-simple` (Qwen3VL
        # et Devstral l'ont perdu, faute d'A/B ngram écrit).
        self.assertEqual(
            [i for i, e in self.entrees.items()
             if e.get("spec_type") == "ngram-mod,ngram-simple"],
            [],
        )
        # `spec_ngram` n'est actif que sur les entrées à spec_type (Muse) : la
        # variante prime sur la valeur historique, une seule ligne `--spec-type`.
        for ident in self.AVEC_SPEC_TYPE:
            self.assertTrue(_actif(self.entrees[ident], "spec_ngram", defaut=False), msg=ident)
        for ident, entree in self.entrees.items():
            if ident not in self.AVEC_SPEC_TYPE:
                self.assertFalse(
                    _actif(entree, "spec_ngram", defaut=False), msg=ident
                )


class EnvironnementHeriteParLlamaSwap(unittest.TestCase):
    """L'unité llama-swap doit lire le MÊME fichier d'environnement.

    Les moteurs enfants (llama-server par modèle, STT, TTS) sont lancés par
    llama-swap : ils héritent de son environnement, pas de celui de l'unité
    llama-server. Sans `EnvironmentFile`, ni `LD_LIBRARY_PATH` (les .so à côté
    du binaire) ni `GGML_VK_VISIBLE_DEVICES=0` ne descendent jusqu'à eux, et un
    enfant qui retombe sur llvmpipe sert des tok/s catastrophiques sans la
    moindre erreur — le symptôme le plus coûteux à diagnostiquer du rôle.
    """

    ENV_FILE = "/etc/bc250/llama-server.env"
    HANDLER_SWAP = "Redémarrer llama-swap (unité utilisateur)"

    def setUp(self) -> None:
        self.unite_swap = _lire(ROLE / "templates/llama-swap.service.j2")
        self.unite_server = _lire(ROLE / "templates/llama-server.service.j2")
        self.inf = _lire(ROLE / "tasks/inference.yml")
        self.handlers = _lire(ROLE / "handlers/main.yml")

    def test_unite_llama_swap_lit_le_fichier_d_environnement(self):
        ligne = f"EnvironmentFile={self.ENV_FILE}"
        self.assertIn(ligne, self.unite_swap)
        # Même fichier que llama-server : deux sources divergeraient au premier
        # changement de `bc250_llama_bin_dir`.
        self.assertIn(ligne, self.unite_server)
        # La directive doit précéder `ExecStart=` : systemd lit l'environnement
        # au démarrage du processus, une ligne après ne sert à rien.
        self.assertLess(
            self.unite_swap.index(ligne),
            self.unite_swap.index("ExecStart="),
            "EnvironmentFile= doit précéder ExecStart= dans l'unité",
        )

    def test_handler_llama_swap_existe(self):
        self.assertIn(f"- name: {self.HANDLER_SWAP}", self.handlers)

    def test_changement_de_l_environnement_notifie_le_routeur(self):
        # Le bloc de la tâche qui écrit le fichier, découpé sur les `- name:`
        # de premier niveau (lecture TEXTE : ni YAML ni Ansible en CI).
        blocs = re.split(r"^- name: ", self.inf, flags=re.MULTILINE)
        cibles = [b for b in blocs if f"dest: {self.ENV_FILE}" in b]
        self.assertEqual(len(cibles), 1, f"une seule tâche doit écrire {self.ENV_FILE}")
        self.assertIn(self.HANDLER_SWAP, cibles[0], "le routeur doit être relancé lui aussi")
        self.assertIn("Redémarrer llama-server (unité utilisateur)", cibles[0])


def _boucle_swap() -> str:
    """Segment du gabarit rendu par la boucle `bc250_swap_models`.

    Entre `{% for m in bc250_swap_models %}` et son `{% endfor %}` : c'est le
    seul endroit où les blocs llama-server sont PARAMÉTRÉS. Les moteurs
    spéciaux (SenseNova, Olala, Clipstral, Z-Image, STT/TTS) restent écrits en
    dur en dessous, avec leur propre ligne de commande.
    """
    swap = _lire(ROLE / "templates/llama-swap.yaml.j2")
    debut = swap.index("{% for m in bc250_swap_models %}")
    # Le `{% endfor %}` de la boucle est le seul en colonne 0 : ceux des boucles
    # imbriquées (`m.env`, `m.extra_args`) sont en milieu de ligne.
    return swap[debut : swap.index("\n{% endfor %}", debut)]


def _bloc_ecrit_en_dur(identifiant: str) -> str:
    """Bloc d'un moteur hors boucle, de son en-tête au modèle suivant.

    Les blocs écrits en dur sont les clés de premier niveau de `models:`, donc
    indentées de deux espaces ; le bloc s'arrête à la clé suivante de même
    indentation (les `{% if %}` du gabarit, en colonne 0, restent dedans et sont
    sans effet sur la recherche de drapeaux). Les lignes de commentaire sont
    retirées : elles citent les drapeaux et fausseraient le comptage.
    """
    swap = _lire(ROLE / "templates/llama-swap.yaml.j2")
    entete = re.compile(rf"^  {re.escape(identifiant)}:\n", re.MULTILINE)
    trouve = entete.search(swap)
    if trouve is None:
        raise AssertionError(f"bloc introuvable dans le gabarit : {identifiant}")
    suivant = re.compile(r"^  [A-Za-z0-9_.-]+:\s*$", re.MULTILINE)
    fin = suivant.search(swap, trouve.end())
    bloc = swap[trouve.start() : fin.start() if fin else len(swap)]
    return "\n".join(
        ligne for ligne in bloc.splitlines() if not ligne.lstrip().startswith("#")
    )


#: Blocs hors boucle qui lancent un `llama-server` (forks dédiés) : ils exposent
#: /metrics comme le binaire du chat et reçoivent donc `--metrics`.
FORKS_LLAMA_SERVER = {
    "SenseNova-Loop-9B-abliterated-Q4_K_M": "bc250_sensenova_runtime_dir",
    "Olala-v1.0-mini-7A1B-q5_k_m": "bc250_olala_runtime_dir",
}

#: Blocs hors boucle qui ne sont PAS des `llama-server` : un drapeau inconnu y
#: ferait échouer le démarrage, donc `--metrics` doit rester absent.
SERVEURS_NON_LLAMA_SERVER = {
    "Mistral-Multimodal-Embed-1B-Q8_0": "clipstral_server.py",
    "Z-Image-Turbo": "bc250_sd_bin",
    "stt-fr": "whisper-server",
    "tts-fr": "audiocpp_server",
}


#: Audit #284 : `spec_ngram`/`spec_type` sont désormais OPT-IN et réservés aux
#: entrées qui ont une PREUVE ÉCRITE de gain n-gram dans le dépôt. Une seule :
#: Muse-Glimmer-1.5 (ticket #204, `spec_type: ngram-mod` 16/4 en extra_args,
#: +61,5 % en code, 20,8 → 33,6 t/s, 0 Mo RAM). Toutes les autres entrées —
#: y compris les six citées par l'audit (Nemotron-3.5-Bolt, Mellum2.1,
#: LFM2.5-24B, gpt-oss-20b, Qwen3VL, MiniCPM-V) et Qwen3.6/GLM/gemma désactivés
#: par #216, Loyal, ZAYA, Luciole, LFM3-Audio, Nanbeige, Nemotron-Cascade —
#: faute d'A/B écrit pour n-gram, l'harmonisation TASK-006 est retirée.
#: Qwen3VL et Devstral : le banc du 21/12/2026 a mesuré leur preset AVEC
#: `ngram-mod,ngram-simple` mais sans comparaison sans ngram (et #216 a mesuré
#: ngram-mod 16/4 négatif sur les modèles voisins) → pas de preuve de gain,
#: désactivés eux aussi en attendant un banc dédié.
AVEC_NGRAM_PREUVE = frozenset({"Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M"})

#: Modèles passés à deux slots : petits poids ou serveurs d'embeddings, donc
#: assez de marge VRAM pour deux fenêtres simultanées.
PARALLEL_DEUX = (
    "LFM3-1.7B-Q4_K_M",
    "Qwen3-Embedding-4B-Q4_K_M",
    "bge-m3-q8_0",
    "Qwen3-VL-Embedding-2B-Q4_K_M",
    "EmbeddingGemma-2-Q8_0",
)


class PresetsSwapOptimises(unittest.TestCase):
    """Observabilité, threads, ubatch dédié, n-gram et slots (TASK-006).

    Quatre réglages qui étaient codés en dur (`6` threads, `1024` d'ubatch) ou
    absents (`--metrics`, `--spec-type ngram-mod`, `--parallel 2`) passent par
    des variables ou par les données. Ce qui est verrouillé ici est le lien
    entre les deux : une valeur en dur dans le gabarit échappe à l'inventaire et
    ne se règle plus sans éditer le rôle. `--metrics` suit le BINAIRE : présent
    dans la boucle et sur les deux forks de `llama-server` écrits en dur
    (SenseNova-Loop, Olala), absent des serveurs qui n'en sont pas.
    """

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")
        self.donnees = _lire(SWAP_MODELS)
        self.dirs = _lire(ROLE / "tasks/dirs.yml")
        self.entrees = {str(e["id"]): e for e in _entrees_swap()}

    def test_metrics_sur_tous_les_presets_de_la_boucle(self):
        # `--metrics` = /metrics Prometheus sur chaque enfant. Sans lui, seul le
        # routeur natif est instrumenté (cf. `bc250_llama_args`) et llama-swap
        # reste une boîte noire pour Grafana.
        boucle = _boucle_swap()
        self.assertIn(
            "--cache-ram {{ m.cache_ram | default(bc250_swap_cache_ram) }} --metrics",
            boucle,
        )
        self.assertEqual(boucle.count("--metrics"), 1, "une seule ligne de commande par modèle")
        self.assertEqual(boucle.count("--cache-ram"), 1, "un seul --cache-ram par modèle")

    def test_metrics_sur_les_forks_hors_boucle_et_pas_ailleurs(self):
        # Hors boucle, le drapeau suit le BINAIRE et pas l'emplacement : les
        # deux forks de llama-server (SenseNova-Loop, Olala) l'acceptent et
        # l'exposent, les quatre autres serveurs (embeddings, images, STT, TTS)
        # ne parlent pas ce protocole et rejetteraient l'option.
        for identifiant, marqueur in FORKS_LLAMA_SERVER.items():
            bloc = _bloc_ecrit_en_dur(identifiant)
            self.assertIn(marqueur, bloc, f"{identifiant} : binaire attendu absent")
            variable = (
                "bc250_sensenova_cache_ram"
                if identifiant.startswith("SenseNova")
                else "bc250_olala_cache_ram"
            )
            self.assertIn(
                f"--cache-ram {{{{ {variable} | default(bc250_swap_cache_ram) }}}} --metrics",
                bloc,
                f"{identifiant} : --cache-ram/--metrics manquant ou en dur",
            )
            self.assertEqual(bloc.count("--metrics"), 1, f"{identifiant} : drapeau en double")
            self.assertEqual(bloc.count("--cache-ram"), 1, f"{identifiant} : --cache-ram en double")
        for identifiant, marqueur in SERVEURS_NON_LLAMA_SERVER.items():
            bloc = _bloc_ecrit_en_dur(identifiant)
            self.assertIn(marqueur, bloc, f"{identifiant} : binaire attendu absent")
            self.assertNotIn("--metrics", bloc, f"{identifiant} : pas un llama-server")
            self.assertNotIn("--cache-ram", bloc, f"{identifiant} : pas un llama-server")

    def test_cache_ram_parametre_par_modele_et_defaut_zero(self):
        # Ticket #370 : le cache prompt RAM est paramétrable par modèle dans
        # `bc250_swap_models` (`cache_ram:`) avec un défaut global à 0. Le banc
        # n'ayant mesuré aucun gain (cache_n=0 partout), aucune entrée du
        # catalogue ne doit l'activer aujourd'hui.
        self.assertRegex(self.defauts, r"(?m)^bc250_swap_cache_ram:\s*0\s*$")
        self.assertNotIn(
            "--cache-ram 0",
            self.swap,
            "gabarit : --cache-ram 0 figé (doit passer par m.cache_ram / bc250_swap_cache_ram)",
        )
        boucle = _boucle_swap()
        self.assertEqual(boucle.count("--cache-ram"), 1)
        self.assertIn(
            "--cache-ram {{ m.cache_ram | default(bc250_swap_cache_ram) }} --metrics",
            boucle,
        )
        entrees = self.donnees.split("\nbc250_swap_models:\n", 1)[1]
        self.assertNotIn("cache_ram:", entrees, "aucune entrée ne doit activer cache_ram sans mesure")

    def test_threads_cpu_tenus_par_une_variable(self):
        self.assertRegex(self.defauts, r"bc250_cpu_threads:\s*6\b")
        # Le gabarit (Olala, Clipstral, Whisper) porte les threads CPU via la
        # MÊME variable : un `6` en dur reviendrait à figer le nombre de cœurs
        # de la carte. Le lot 3 a retiré BitNet, dernier modèle du catalogue
        # avec des `--threads` explicites dans `bc250_swap_models`.
        motif = re.compile(r"--threads(?:-batch)?\s+(\{\{ bc250_cpu_threads \}\}|\d+)")
        valeurs = motif.findall(self.swap)
        self.assertGreaterEqual(len(valeurs), 1, "gabarit : aucun --threads trouve")
        for valeur in valeurs:
            self.assertEqual(valeur, "{{ bc250_cpu_threads }}", "gabarit : threads en dur")
        self.assertEqual(self.swap.count("{{ bc250_cpu_threads }}"), 4)
        self.assertNotIn("--threads", self.donnees)

    def test_ubatch_dedie_au_chat_vocal(self):
        self.assertRegex(self.defauts, r"bc250_audio_chat_ubatch:\s*1024\b")
        chat = self.entrees["{{ bc250_audio_chat_model }}"]
        self.assertEqual(chat["ubatch"], "{{ bc250_audio_chat_ubatch }}")
        self.assertNotIn("ubatch: 1024", self.donnees)

    def test_spec_ngram_actif_uniquement_sur_preuve_ecrite(self):
        # Audit #284 : l'harmonisation TASK-006 activait `ngram-mod` sur tout
        # modèle texte sans mesure. Désormais seul Muse-Glimmer-1.5 (preuve
        # écrite #204 : +61,5 % en code, ngram-mod 16/4) garde ngram actif ;
        # toutes les autres entrées restent à `spec_ngram: false` et sans
        # `spec_type`.
        actifs = set()
        for ident, entree in self.entrees.items():
            if _actif(entree, "spec_ngram", defaut=False):
                actifs.add(ident)
            else:
                self.assertNotIn(
                    "spec_type", entree,
                    msg=f"{ident} : spec_type actif sans preuve n-gram (#284)",
                )
        self.assertEqual(actifs, set(AVEC_NGRAM_PREUVE))
        # Le flag reste dans la boucle et sous la garde globale : réactiver un
        # modèle après un A/B dédié ne demande qu'une ligne dans les données.
        self.assertIn(
            "{% if m.spec_ngram | default(false) | bool and bc250_spec_ngram_enabled | bool %}"
            " --spec-type ngram-mod{% endif %}",
            _boucle_swap(),
        )

    def test_parallel_deux_sur_les_petits_modeles_et_embeddings(self):
        for ident in PARALLEL_DEUX:
            entree = self.entrees[ident]
            self.assertEqual(str(entree["parallel"]), "2", msg=ident)
            # `parallel` DIVISE le contexte : la fenêtre par slot vaut ctx/2, et
            # le KV suit `ctx` (donc coût mémoire inchangé). Un slot sous 4 096
            # tokens refuserait les documents que ces serveurs reçoivent.
            self.assertGreaterEqual(int(str(entree["ctx"])) // 2, 4096, msg=ident)
        self.assertIn("--ctx-size {{ m.ctx }} --parallel {{ m.parallel }}", self.swap)

    def test_slot_save_path_actif_et_purge_tmpfiles(self):
        # Ticket #284 : `--slot-save-path` est ACTIF par défaut sur le cache du
        # rôle (/var/lib/bc250/slot-cache), créé par `tasks/dirs.yml`.
        self.assertIn('bc250_slot_cache_dir: "{{ bc250_base_dir }}/slot-cache"', self.defauts)
        self.assertRegex(
            self.defauts,
            r'bc250_slot_save_path:\s*"\{\{\s*bc250_slot_cache_dir\s*\}\}"',
        )
        self.assertRegex(self.defauts, r'bc250_slot_cache_max_age:\s*"7d"')
        self.assertIn('path: "{{ bc250_slot_save_path }}"', self.dirs)
        self.assertIn("bc250_slot_save_path | length > 0", self.dirs)
        bloc = self.dirs.split("Cache des slots KV")[1]
        # Écrit par les llama-server enfants, donc propriété du compte du
        # service — pas de root:root qui rendrait la sauvegarde inopérante.
        self.assertIn('owner: "{{ bc250_llama_user }}"', bloc)
        self.assertIn('group: "{{ bc250_llama_user }}"', bloc)
        self.assertIn('mode: "0750"', bloc)
        # Ce compte n'existe qu'après `inference.yml` : la tâche vérifie sa
        # présence au lieu d'échouer le premier run.
        self.assertIn("ansible.builtin.getent", bloc)
        self.assertIn("bc250_slot_cache_owner.failed | default(true)", bloc)
        # Purge simple : règle systemd-tmpfiles type `d` avec âge 7d, déposée
        # par le rôle et appliquée par `systemd-tmpfiles --create` seulement au
        # changement, jamais en --check.
        self.assertIn("src: bc250-slot-cache.conf.j2", bloc)
        self.assertIn("dest: /etc/tmpfiles.d/bc250-slot-cache.conf", bloc)
        self.assertIn('mode: "0644"', bloc)
        self.assertIn("- systemd-tmpfiles", bloc)
        self.assertIn("- --create", bloc)
        self.assertIn("bc250_slot_tmpfiles_rule is changed", bloc)
        self.assertIn("not ansible_check_mode", bloc)
        # Revue #284 : quand le cache est désactivé (chemin vide), la règle
        # tmpfiles résiduelle est supprimée (state: absent), idempotent.
        self.assertIn("path: /etc/tmpfiles.d/bc250-slot-cache.conf", bloc)
        self.assertIn("state: absent", bloc)
        self.assertIn("bc250_slot_save_path | length == 0", bloc)
        regle = _lire(ROLE / "templates/bc250-slot-cache.conf.j2")
        self.assertIn(
            "d {{ bc250_slot_save_path }} 0750 {{ bc250_llama_user }} "
            "{{ bc250_llama_user }} {{ bc250_slot_cache_max_age }} -",
            regle,
        )
        # La garde du gabarit reste : sans chemin, aucun `--slot-save-path`
        # (et les tâches dirs.yml sont conditionnées au chemin non vide).
        self.assertIn(
            "{% if m.slot_save | default(true) | bool and "
            "bc250_slot_save_path | length > 0 %}",
            self.swap,
        )

    def test_variables_mortes_jamais_referencees(self):
        # `bc250_inkling_commit` et `bc250_inkling_runtime_dir` ne sont lues par
        # aucun gabarit ni aucune tâche : le runtime Inkling est le llama.cpp du
        # chat, pas un fork dédié (les deux entrées Inkling de
        # `bc250_swap_models` n'ont qu'un `env`). TASK-017 les a supprimées de
        # `defaults/main/00_core.yml` (merge `c7b3ade`) : ce test verrouille
        # l'absence de référence, pour qu'aucune réapparition ne passe inaperçue.
        textes = dict(_fichiers_taches())
        textes.update({p.name: _lire(p) for p in sorted((ROLE / "templates").glob("*.j2"))})
        for nom in ("bc250_inkling_commit", "bc250_inkling_runtime_dir"):
            for fichier, texte in textes.items():
                self.assertNotIn(nom, texte, msg=f"{nom} référencee dans {fichier}")


class DoublonsDirectsRetires(unittest.TestCase):
    """Lot 1 (21/12/2026) : les 4 doublons directs ne sont plus publiés."""

    RETIRES = (
        "Ternary-Bonsai-2-27B-Q2_0",
        "Ternary-Bonsai-2-9B-Q2_0",
        "Mellum2-12B-A2.5B-Instruct-Q4_K_M",
        "Nanbeige4.2-3B-Q4_K_M",
    )
    # Ternary-Bonsai-2.5-27B-Q2_0, successeur du lot 1, est lui-même retiré
    # par le lot 2 : il n'est plus attendu ici.
    SUCCESSEURS = (
        "Mellum2.1-12B-A2.5B-Thinking-Q4_K_M",
        "Nanbeige4.3-3B-Q6_K",
    )

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.entrees_swap = {str(e["id"]) for e in _entrees_swap()}

    def test_aucune_entree_active_ne_declare_les_retires(self):
        catalogue = self.defauts.split("\nbc250_models:")[1].split("\nbc250_download_models:")[0]
        presets = self.defauts.split("bc250_router_presets:", 1)[1].split("\nbc250_router_preset_args:", 1)[0]
        selection = _lire(DEFAUTS / "15_model_selection.yml")
        for ident in self.RETIRES:
            self.assertNotIn(ident, self.entrees_swap)
            self.assertNotIn(ident, catalogue)
            self.assertNotIn(ident, presets)
            self.assertNotIn(f'id: "{ident}"', selection)

    def test_les_successeurs_et_inkling_restent_intacts(self):
        catalogue = self.defauts.split("\nbc250_models:")[1].split("\nbc250_download_models:")[0]
        for ident in self.SUCCESSEURS:
            self.assertIn(ident, self.entrees_swap)
            self.assertIn(f'name: "{ident}.gguf"', catalogue)
        # Seul l'IQ2 reste : l'IQ3 est retiré au lot 3 du 21/12/2026.
        ident = "Inkling-2-Mini-UD-IQ2_XXS"
        self.assertIn(ident, self.entrees_swap)
        self.assertIn(f'name: "{ident}.gguf"', catalogue)
        self.assertNotIn("Inkling-2-Mini-UD-IQ3_XXS", self.entrees_swap)
        self.assertNotIn('name: "Inkling-2-Mini-UD-IQ3_XXS.gguf"', catalogue)


class ModelesRedondantsRetires(unittest.TestCase):
    """Lot 2 (21/12/2026) : les 5 gros modèles redondants ne sont plus publiés."""

    RETIRES = (
        "flint-UD-IQ2_XXS",
        "Ornith-1.5-35B-A3B-IQ2_S",
        "Ternary-Bonsai-2.5-27B-Q2_0",
        "Mistral-Small-3.2-24B-Instruct-2506-IQ3_XS",
        "DaisyRose-27B-Q2_K_XL",
    )
    FICHIERS_RETIRES = (
        "flint-UD-IQ2_XXS.gguf",
        "Ornith-1.5-35B-A3B-IQ2_S.gguf",
        "Ternary-Bonsai-2.5-27B-Q2_0.gguf",
        "mistralai_Mistral-Small-3.2-24B-Instruct-2506-IQ3_XS.gguf",
        "DaisyRose-27B-Q2_K_XL.gguf",
        "mmproj-DaisyRose-27B-BF16.gguf",
    )
    #: Modèles explicitement conservés par l'utilisateur : ident, fichier,
    #: URL, SHA256 et taille du catalogue doivent rester inchangés.
    CONSERVES = (
        ("OpenAI-20B-NEOPlus-Uncensored-IQ4_NL", "OpenAI-20B-NEOPlus-Uncensored-IQ4_NL.gguf",
         "https://huggingface.co/DavidAU/OpenAi-GPT-oss-20b-abliterated-uncensored-NEO-Imatrix-gguf/resolve/main/OpenAI-20B-NEOPlus-Uncensored-IQ4_NL.gguf",
         "274ffaaf0783270c071006842ffe60af73600fc63c2b6153c0701b596fc3b122", "11.0"),
        ("Ministral-3-14B-Instruct-2512-UD-Q4_K_XL", "Ministral-3-14B-Instruct-2512-UD-Q4_K_XL.gguf",
         "https://huggingface.co/unsloth/Ministral-3-14B-Instruct-2512-GGUF/resolve/main/Ministral-3-14B-Instruct-2512-UD-Q4_K_XL.gguf",
         "70b28fa330d8b4231f772ae557badabe68a648db1d9c6c9d509a1cde4df39a6e", "7.79"),
        ("MiniCPM-V-4.7-1B-Q8_0", "MiniCPM-V-4_7-1B-Q8_0.gguf",
         "https://huggingface.co/openbmb/MiniCPM-V-4.7-1B-gguf/resolve/main/MiniCPM-V-4_7-1B-Q8_0.gguf",
         "32322779352e9c6e7b9748ecbf62c9b8a6570bb8630fa4dddb9d0394528ea7fa", "1.01"),
        ("LightOnOCR-3-4B-Q4_K_M", "LightOnOCR-3-4B.Q4_K_M.gguf",
         "https://huggingface.co/prithivMLmods/LightOnOCR-3-4B-GGUF/resolve/main/LightOnOCR-3-4B.Q4_K_M.gguf",
         "65a9f78fd67102aeffa98790b3e3eeb33855ded764f94d1cdb42fd0532dda497", "2.52"),
    )
    #: Projecteurs des deux modèles conservés qui en portent un : côté swap,
    #: l'id porte la clé `mmproj` ; au catalogue, le projecteur est une entrée
    #: à part entière (nom, URL, SHA256, taille).
    MMPROJ: ClassVar[dict[str, tuple[str, str, str, str]]] = {
        "MiniCPM-V-4.7-1B-Q8_0": (
            "mmproj-MiniCPM-V-4_7-1B-f16-4x.gguf",
            "https://huggingface.co/openbmb/MiniCPM-V-4.7-1B-gguf/resolve/main/mmproj-model-f16-4x.gguf",
            "1e0ab439877e6896ded59ff24cdd242fdffb236394f6fc4a5b019cbd60bb5f4a", "0.84"),
        "LightOnOCR-3-4B-Q4_K_M": (
            "LightOnOCR-3-4B.mmproj-bf16.gguf",
            "https://huggingface.co/prithivMLmods/LightOnOCR-3-4B-GGUF/resolve/main/LightOnOCR-3-4B.mmproj-bf16.gguf",
            "4c4f14c8bda8cd67cf4822f99c7c57b6353fd4907cba38d5535987d0db06dd8e", "0.63"),
    }

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.entrees_swap = {str(e["id"]): e for e in _entrees_swap()}

    @staticmethod
    def _entree_catalogue(catalogue: str, fichier: str) -> str:
        """Bloc `- name` d'un fichier du catalogue (ses seules clés propres)."""
        for bloc in catalogue.split('\n  - name: "')[1:]:
            if bloc.startswith(fichier + '"'):
                lignes = []
                for ligne in bloc.splitlines()[1:]:
                    if ligne.startswith("    ") and ":" in ligne:
                        lignes.append(ligne)
                    else:
                        break  # commentaire ou entrée suivante
                return "\n".join(lignes)
        raise AssertionError(f"{fichier} absent du catalogue")

    def test_aucune_entree_active_ne_declare_les_retires(self):
        catalogue = self.defauts.split("\nbc250_models:")[1].split("\nbc250_download_models:")[0]
        presets = self.defauts.split("bc250_router_presets:", 1)[1].split("\nbc250_router_preset_args:", 1)[0]
        selection = _lire(DEFAUTS / "15_model_selection.yml")
        for ident in self.RETIRES:
            self.assertNotIn(ident, self.entrees_swap)
            self.assertNotIn(ident, catalogue)
            self.assertNotIn(ident, presets)
            self.assertNotIn(f'id: "{ident}"', selection)
        for fichier in self.FICHIERS_RETIRES:
            self.assertNotIn(f'name: "{fichier}"', catalogue)
            self.assertNotIn(fichier, selection)

    def test_les_modeles_conserves_restent_intacts(self):
        catalogue = self.defauts.split("\nbc250_models:")[1].split("\nbc250_download_models:")[0]
        selection = _lire(DEFAUTS / "15_model_selection.yml")
        for ident, fichier, url, sha256, taille in self.CONSERVES:
            self.assertIn(ident, self.entrees_swap)
            self.assertIn(f'id: "{ident}"', selection)
            # Contrôles dans l'entrée PROPRE au modèle : une URL ou un SHA
            # déplacé vers un autre modèle ne doit pas passer.
            bloc = self._entree_catalogue(catalogue, fichier)
            self.assertIn(f'url: "{url}"', bloc)
            self.assertIn(f'sha256: "{sha256}"', bloc)
            self.assertRegex(bloc, rf"size_gib:\s*{re.escape(taille)}\b")
            if ident in self.MMPROJ:
                mmproj, url_mmproj, sha_mmproj, taille_mmproj = self.MMPROJ[ident]
                self.assertEqual(self.entrees_swap[ident].get("mmproj"), mmproj)
                bloc_mmproj = self._entree_catalogue(catalogue, mmproj)
                self.assertIn(f'url: "{url_mmproj}"', bloc_mmproj)
                self.assertIn(f'sha256: "{sha_mmproj}"', bloc_mmproj)
                self.assertRegex(bloc_mmproj, rf"size_gib:\s*{re.escape(taille_mmproj)}\b")
        # Les deux modèles conservés sans projecteur n'en déclarent pas non plus.
        for ident in ("OpenAI-20B-NEOPlus-Uncensored-IQ4_NL", "Ministral-3-14B-Instruct-2512-UD-Q4_K_XL"):
            self.assertNotIn("mmproj", self.entrees_swap[ident])


class Lot3MenageCatalogueRetires(unittest.TestCase):
    """Lot 3 (21/12/2026) : les 12 modèles dominés ou cassés ne sont plus publiés.

    Banc catalogue du 21/12/2026 : échec de chargement (BitNet, SelfForge) ou
    domination vitesse/contexte/tool-call sur le même créneau. SelfForge est
    retiré par validation utilisateur du 21/12/2026 ; le build local reste
    dormant, gardé par l'appartenance de l'ID à `bc250_model_ids_active`.
    """

    RETIRES = (
        "BitNet-b1.58-2B-4T-i2_s",
        "Qwen3.5-9B-Q4_K_M",
        "Spark-X2.6-4B-Q4_K_M",
        "gemma-4-12b-it-Q4_K_M",
        "LFM2-8B-A1B-Q4_K_M",
        "Falcon-H1-7B-Instruct-Q6_K",
        "rwkv7-g1h-7.2b-20260710-ctx10240.i1-Q6_K",
        "Ministral-3-8B-Instruct-2512-UD-Q4_K_XL",
        "Cadence-9B-Q4_K_M",
        "Qwen3.8-27B-GSQ-RCO-IQ2_S",
        "Inkling-2-Mini-UD-IQ3_XXS",
        "SelfForge-35B-LoRA",
    )
    #: SelfForge ne produit pas de GGUF catalogué : sa reconstruction est
    #: locale et seule sa sortie F16 était référencée par le preset retiré.
    FICHIERS_RETIRES = (
        "BitNet-b1.58-2B-4T-i2_s.gguf",
        "Qwen3.5-9B-Q4_K_M.gguf",
        "Spark-X2.6-4B-Q4_K_M.gguf",
        "gemma-4-12b-it-Q4_K_M.gguf",
        "LFM2-8B-A1B-Q4_K_M.gguf",
        "Falcon-H1-7B-Instruct-Q6_K.gguf",
        "rwkv7-g1h-7.2b-20260710-ctx10240.i1-Q6_K.gguf",
        "Ministral-3-8B-Instruct-2512-UD-Q4_K_XL.gguf",
        "Cadence-9B-Q4_K_M.gguf",
        "Qwen3.8-27B-GSQ-RCO-IQ2_S.gguf",
        "Inkling-2-Mini-UD-IQ3_XXS.gguf",
    )
    #: Champions et dépendances conservés hors lot 3.
    CONSERVES = (
        "Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M",
        "GLM-4.7-Flash-UD-IQ3_XXS",
        "Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS",
        "Qwen3VL-8B-Instruct-Q4_K_M",
        "Mellum2.1-12B-A2.5B-Thinking-Q4_K_M",
        "Qwen3.6-35B-A3B-UD-IQ2_XXS",
        "Qwen3.6-35B-A3B-Distill-LoRA",
        "OpenAI-20B-NEOPlus-Uncensored-IQ4_NL",
        "gpt-oss-20b-MXFP4",
        "gemma-4-26B-A4B-it-UD-Q3_K_XL",
        "LFM2.5-24B-A2B-UD-Q3_K_XL",
        "Ministral-3-14B-Instruct-2512-UD-Q4_K_XL",
        "NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL",
        "LFM3-1.7B-Q4_K_M",
        "LFM3-Audio-2B-Q4_K_M",
        "Qwen3.5-4B-Q6_K",
        "Nanbeige4.3-3B-Q6_K",
        "Inkling-2-Mini-UD-IQ2_XXS",
        "ccore-web-coder-Q4_K_M",
        "granite-4.0-h-tiny-Q4_K_M",
        "LightOnOCR-3-4B-Q4_K_M",
        "MiniCPM-V-4.7-1B-Q8_0",
        "Loyal-6GB",
        "Qwen3-Embedding-4B-Q4_K_M",
        "Qwen3-VL-Embedding-2B-Q4_K_M",
        "EmbeddingGemma-2-Q8_0",
        "bge-m3-q8_0",
        "nvidia_Nemotron-Cascade-14B-Thinking-IQ4_XS",
        "Zaya1.5-8B-Diffusion-Q4_K_M",
        "Luciole-8B-Instruct-1.1-Q4_K_M",
        "Qwen4-35B-A3B-UD-IQ1_S",
        "Qwen4-35B-A3B-Cyber-LoRA",
        "Qwen4-35B-A3B-Hermes-Concise-LoRA",
        "Qwen4-35B-A3B-OMP-v3-LoRA",
    )
    #: Engines spéciaux hors boucle swap mais présents dans les bundles.
    CONSERVES_BUNDLES = (
        "SenseNova-Loop-9B-abliterated-Q4_K_M",
        "Olala-v1.0-mini-7A1B-q5_k_m",
        "Mistral-Multimodal-Embed-1B-Q8_0",
        "Z-Image-Turbo",
        "stt-fr",
        "tts-fr",
    )

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.catalogue = self.defauts.split("\nbc250_models:")[1].split(
            "\nbc250_download_models:"
        )[0]
        self.presets = self.defauts.split("bc250_router_presets:", 1)[1].split(
            "\nbc250_router_preset_args:", 1
        )[0]
        self.selection = _lire(DEFAUTS / "15_model_selection.yml")
        self.entrees = {str(e["id"]): e for e in _entrees_swap()}

    def test_aucune_entree_active_ne_declare_les_retires(self):
        for ident in self.RETIRES:
            self.assertNotIn(ident, self.entrees, msg=ident)
            self.assertNotIn(ident, self.catalogue, msg=ident)
            self.assertNotIn(ident, self.presets, msg=ident)
            self.assertNotIn(f'id: "{ident}"', self.selection, msg=ident)
        for fichier in self.FICHIERS_RETIRES:
            self.assertNotIn(f'name: "{fichier}"', self.catalogue, msg=fichier)
            self.assertNotIn(fichier, self.selection, msg=fichier)
        # Aucun chemin de LoRA SelfForge ne doit rester actif côté routeur.
        self.assertNotIn("selforge-lora-20261214", self.presets)

    def test_les_champions_conserves_restent_publies(self):
        # Le chat vocal est porté par l'entrée templatée
        # `{{ bc250_audio_chat_model }}` et non par une clé littérale.
        self.assertIn('bc250_audio_chat_model: "Qwen3.5-4B-Q6_K"', self.defauts)
        for ident in self.CONSERVES:
            if ident == "Qwen3.5-4B-Q6_K":
                self.assertIn("{{ bc250_audio_chat_model }}", self.entrees, msg=ident)
            else:
                self.assertIn(ident, self.entrees, msg=ident)
            self.assertIn(f'id: "{ident}"', self.selection, msg=ident)
        for ident in self.CONSERVES_BUNDLES:
            self.assertIn(f'id: "{ident}"', self.selection, msg=ident)
        # Les quatre Qwen4 (base + 3 LoRA) et Inkling IQ2 gardent leur entrée
        # swap et leurs fichiers dépendants au catalogue.
        for ident, fichier in (
            ("Qwen4-35B-A3B-UD-IQ1_S", "Qwen4-35B-A3B-UD-IQ1_S-00001-of-00002.gguf"),
            ("Qwen4-35B-A3B-Cyber-LoRA", "Qwen4-35B-A3B-Cyber-LoRA.gguf"),
            ("Qwen4-35B-A3B-Hermes-Concise-LoRA", "Qwen4-35B-A3B-Pi-Hermes-Concise-LoRA-f16.gguf"),
            ("Qwen4-35B-A3B-OMP-v3-LoRA", "Qwen4-35B-A3B-omp-v3-lora-f16.gguf"),
            ("Inkling-2-Mini-UD-IQ2_XXS", "Inkling-2-Mini-UD-IQ2_XXS.gguf"),
        ):
            self.assertIn(ident, self.entrees, msg=ident)
            self.assertIn(f'name: "{fichier}"', self.catalogue, msg=ident)


class Lot3GlmQwen3VlDevstral(unittest.TestCase):
    """Lot 3 (21/12/2026) : GLM-4.7-Flash, Qwen3VL-8B et Devstral-Small-2-24B.

    Qwen3VL-8B-Instruct remplace Qwen2.5-VL-7B-Instruct-Q4_K_M (dégradé 0/3
    en production). URLs, SHA256 et tailles sont ceux vérifiés au banc du
    21/12/2026 (qualité 3/3 + SHA256) : aucune valeur inventée.
    """

    ANCIEN_ID = "Qwen2.5-VL-7B-Instruct-Q4_K_M"

    #: id -> (fichier, url, sha256, taille_gib)
    FICHIERS = {  # noqa: RUF012
        "GLM-4.7-Flash-UD-IQ3_XXS": (
            "GLM-4.7-Flash-UD-IQ3_XXS.gguf",
            "https://huggingface.co/unsloth/GLM-4.7-Flash-GGUF/resolve/main/GLM-4.7-Flash-UD-IQ3_XXS.gguf",
            "36b022b9cc24dd09bac703def9b065267e7ea3e51367d927958baa21484d745c",
            "12.02",
        ),
        "Qwen3VL-8B-Instruct-Q4_K_M": (
            "Qwen3VL-8B-Instruct-Q4_K_M.gguf",
            "https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct-GGUF/resolve/main/Qwen3VL-8B-Instruct-Q4_K_M.gguf",
            "67d1659bfe71b89d50b45a4ad1a9e5b997e5bb16ce5da66a6a6167abd569e9e2",
            "4.68",
        ),
        "Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS": (
            "Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS.gguf",
            "https://huggingface.co/unsloth/Devstral-Small-2-24B-Instruct-2512-GGUF/resolve/main/Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS.gguf",
            "6ab6264a46f5c530cee3a999a57e828ed4609770d01172e8124c1876e80e6415",
            "8.76",
        ),
    }
    MMPROJ_QWEN3VL = (
        "mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf",
        "https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct-GGUF/resolve/main/mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf",
        "c6ba85508d82f42590e6eb77d5340369ab6fecf107a7561d809523d8aa5f3bfd",
        "0.70",
    )
    #: id -> (ctx, mmproj attendu ou None, mode KV)
    PRESETS = {  # noqa: RUF012
        "GLM-4.7-Flash-UD-IQ3_XXS": ("65536", None, "q4_0_symetrique"),
        "Qwen3VL-8B-Instruct-Q4_K_M": ("65536", "mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf", "q8_0_q4_0"),
        "Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS": ("32768", None, "q8_0_q4_0"),
    }
    #: Ticket #216 : GLM n-gram désactivé sur mesure Chantier 2. Audit #284 :
    #: Qwen3VL (cité non validé) et Devstral perdaient leur
    #: `ngram-mod,ngram-simple` — banc du 21/12 avec ngram mais sans A/B, donc
    #: aucune preuve écrite de gain → ngram désactivé sur les trois modèles.
    AVEC_NGRAM = ()

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.catalogue = self.defauts.split("\nbc250_models:")[1].split(
            "\nbc250_download_models:"
        )[0]
        self.presets = self.defauts.split("bc250_router_presets:", 1)[1].split(
            "\nbc250_router_preset_args:", 1
        )[0]
        self.selection = _lire(DEFAUTS / "15_model_selection.yml")
        self.entrees = {str(e["id"]): e for e in _entrees_swap()}

    @staticmethod
    def _entree_catalogue(catalogue: str, fichier: str) -> str:
        for bloc in catalogue.split('\n  - name: "')[1:]:
            if bloc.startswith(fichier + '"'):
                lignes = []
                for ligne in bloc.splitlines()[1:]:
                    if ligne.startswith("    ") and ":" in ligne:
                        lignes.append(ligne)
                    else:
                        break
                return "\n".join(lignes)
        raise AssertionError(f"{fichier} absent du catalogue")

    def test_catalogue_urls_sha256_et_tailles_exacts(self):
        entrees = list(self.FICHIERS.items()) + [
            ("Qwen3VL-8B-Instruct-Q4_K_M#mmproj", self.MMPROJ_QWEN3VL)
        ]
        for ident, (fichier, url, sha256, taille) in entrees:
            self.assertEqual(len(sha256), 64, msg=ident)
            self.assertRegex(sha256, r"^[0-9a-f]{64}$", msg=ident)
            self.assertIn(f'name: "{fichier}"', self.catalogue, msg=ident)
            bloc = self._entree_catalogue(self.catalogue, fichier)
            self.assertIn(f'url: "{url}"', bloc, msg=ident)
            self.assertIn(f'sha256: "{sha256}"', bloc, msg=ident)
            self.assertRegex(bloc, rf"size_gib:\s*{re.escape(taille)}\b", msg=ident)

    def test_presets_llama_swap_mesures(self):
        for ident, (ctx, mmproj, mode_kv) in self.PRESETS.items():
            self.assertIn(ident, self.entrees, msg=ident)
            e = self.entrees[ident]
            self.assertEqual(e["file"], self.FICHIERS[ident][0], msg=ident)
            self.assertEqual(str(e["ctx"]), ctx, msg=ident)
            self.assertEqual(str(e["parallel"]), "1", msg=ident)
            self.assertEqual(str(e["ubatch"]), "384", msg=ident)
            self.assertEqual(str(e["batch"]), "4096", msg=ident)
            if ident in self.AVEC_NGRAM:
                self.assertEqual(e["spec_type"], "ngram-mod,ngram-simple", msg=ident)
                self.assertTrue(_actif(e, "spec_ngram", defaut=False), msg=ident)
            else:
                self.assertNotIn("spec_type", e, msg=ident)
                self.assertFalse(_actif(e, "spec_ngram", defaut=False), msg=ident)
            if mmproj is None:
                self.assertNotIn("mmproj", e, msg=ident)
            else:
                self.assertEqual(e["mmproj"], mmproj, msg=ident)
            if mode_kv == "q4_0_symetrique":
                self.assertEqual(e["kv_type"], "q4_0", msg=ident)
                self.assertNotIn("kv_type_k", e, msg=ident)
                self.assertNotIn("kv_type_v", e, msg=ident)
            else:
                self.assertEqual(e["kv_type_k"], "q8_0", msg=ident)
                self.assertEqual(e["kv_type_v"], "q4_0", msg=ident)
                self.assertNotIn("kv_type", e, msg=ident)
        # Qwen3VL garde la garde Vulkan héritée de TASK-031.
        self.assertEqual(
            self.entrees["Qwen3VL-8B-Instruct-Q4_K_M"]["env"],
            {"GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM": "1"},
        )
        # Devstral : 32k pour garantir > 512 Mio de MemAvailable.
        self.assertEqual(
            str(self.entrees["Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS"]["ctx"]),
            "32768",
        )

    def test_bundles_et_presets_routeur_coherents(self):
        for ident in self.FICHIERS:
            self.assertIn(f'  {ident}:\n', self.presets, msg=ident)
        # Bloc EXACT de chaque bundle : l'id et ses fichiers doivent être
        # adjacents dans 15_model_selection.yml (une simple présence globale
        # laisserait passer des fichiers inversés entre deux bundles).
        for ident, fichier in (
            ("GLM-4.7-Flash-UD-IQ3_XXS", "GLM-4.7-Flash-UD-IQ3_XXS.gguf"),
            (
                "Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS",
                "Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS.gguf",
            ),
        ):
            self.assertIn(
                f'  - id: "{ident}"\n    files: ["{fichier}"]',
                self.selection,
                msg=ident,
            )
        self.assertIn(
            '  - id: "Qwen3VL-8B-Instruct-Q4_K_M"\n'
            '    files: ["Qwen3VL-8B-Instruct-Q4_K_M.gguf", "mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf"]',
            self.selection,
        )
        self.assertIn(
            'mmproj: "/var/lib/bc250/models/mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf"',
            self.presets,
        )
        # Presets routeur natif : contextes, KV, ubatch et batch mesurés.
        blocs = {
            "Qwen3VL-8B-Instruct-Q4_K_M": ("c: 65536", "q8_0", "q4_0"),
            "GLM-4.7-Flash-UD-IQ3_XXS": ("c: 65536", "q4_0", "q4_0"),
            "Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS": ("c: 32768", "q8_0", "q4_0"),
        }
        for ident, (c, kvk, kvv) in blocs.items():
            marqueur = f"  {ident}:\n"
            self.assertIn(marqueur, self.presets, msg=ident)
            bloc = re.split(r"\n  (?=\S)", self.presets.split(marqueur)[1])[0]
            self.assertIn(c, bloc, msg=ident)
            self.assertIn(f"cache-type-k: {kvk}", bloc, msg=ident)
            self.assertIn(f"cache-type-v: {kvv}", bloc, msg=ident)
            self.assertIn("ubatch-size: 384", bloc, msg=ident)
            self.assertIn("batch-size: 4096", bloc, msg=ident)

    def test_ancien_modele_vision_retire_des_structures_actives(self):
        self.assertNotIn(self.ANCIEN_ID, self.entrees)
        self.assertNotIn(self.ANCIEN_ID, self.catalogue)
        self.assertNotIn(self.ANCIEN_ID, self.presets)
        self.assertNotIn(f'id: "{self.ANCIEN_ID}"', self.selection)
        for fichier in (
            "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf",
            "mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf",
        ):
            self.assertNotIn(f'name: "{fichier}"', self.catalogue)
            self.assertNotIn(fichier, self.selection)
            self.assertNotIn(fichier, self.defauts.split("bc250_router_presets:", 1)[1])

class ReglagesTicket204(unittest.TestCase):
    """Ticket #204 — réglages du bench du 21/12/2026 (llama.cpp patché MoE v2).

    Appliqués dans `bc250_swap_models` et, quand il existe, le preset du
    routeur natif :

    - Muse-Glimmer-1.5 : `--spec-type ngram-mod --spec-ngram-mod-n-max 16
      --spec-ngram-mod-n-min 4` (+61,5 % en code, 20,8 → 33,6 t/s, 0 Mo RAM),
      KV K=q8_0 / V=q4_0 conservé (ΔPPL +0,16 %, +26 % tg @8k), `-ub 256`
      (prefill 138,8 → 149,0 t/s, +7,3 %, +123 Mio GTT ; -ub 512 évité en
      soutenu), batch 4096 / ctx 131072 inchangés ;
    - Qwen3.6-35B-A3B-UD-IQ2_XXS et Distill-LoRA (même base IQ2_XXS, LoRA
      41 Mo) : Daily Driver confirmé `-c 65536`, KV K=q8_0 / V=q4_0
      (ΔPPL +0,09 %, ~74k safe), `-ub 512` (prefill +90,2 %, +382 Mio GTT) ;
    - gemma-4-26B-A4B et GLM-4.7-Flash : KV q4_0 / q4_0 symétrique (GLM exige
      K=V, ΔPPL +0,47 %), ctx 65536 conservé (#192).
    """

    MUSE = "Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M"
    GLM = "GLM-4.7-Flash-UD-IQ3_XXS"
    GEMMA = "gemma-4-26B-A4B-it-UD-Q3_K_XL"
    QWEN36 = ("Qwen3.6-35B-A3B-UD-IQ2_XXS", "Qwen3.6-35B-A3B-Distill-LoRA")

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")
        self.entrees = {str(e["id"]): e for e in _entrees_swap()}
        self.presets = self.defauts.split("bc250_router_presets:", 1)[1].split(
            "\nbc250_router_preset_args:", 1
        )[0]

    def _bloc_routeur(self, ident: str) -> str:
        marqueur = f"  {ident}:\n"
        self.assertIn(marqueur, self.presets, msg=ident)
        return re.split(r"\n  (?=\S)", self.presets.split(marqueur)[1])[0]

    def test_muse_ngram_mod_16_4_et_kv_asymetrique(self):
        e = self.entrees[self.MUSE]
        self.assertEqual(e["spec_type"], "ngram-mod")
        self.assertTrue(_actif(e, "spec_ngram", defaut=False))
        # Les deux paramètres sont des flags de llama-server sous ngram-mod :
        # rendus par la boucle extra_args du gabarit, pas recopiés en dur.
        self.assertEqual(
            e["extra_args"],
            ["--spec-ngram-mod-n-max 16", "--spec-ngram-mod-n-min 4"],
        )
        self.assertIn("{% for a in m.extra_args | default([]) %}", self.swap)
        self.assertNotIn("--spec-ngram-mod-n-max", self.swap)
        self.assertNotIn("--spec-ngram-mod-n-min", self.swap)
        # Ticket #204 : ubatch 256 (valeur mesurée ; éviter 512 en soutenu),
        # batch 4096, ctx 131072 et KV asymétrique conservés.
        self.assertEqual(e["kv_type_k"], "q8_0")
        self.assertEqual(e["kv_type_v"], "q4_0")
        self.assertNotIn("kv_type", e)
        self.assertEqual(str(e["ctx"]), "131072")
        self.assertEqual(str(e["parallel"]), "1")
        self.assertEqual(str(e["ubatch"]), "256")
        self.assertEqual(str(e["batch"]), "4096")

    def test_qwen36_stock_et_distill_kv_asymetrique_et_ctx_65536(self):
        self.assertIn("bc250_fast_ubatch: 512", self.defauts)
        for ident in self.QWEN36:
            e = self.entrees[ident]
            self.assertEqual(str(e["ctx"]), "65536", msg=ident)
            self.assertEqual(str(e["parallel"]), "1", msg=ident)
            # -ub 512 : le retirer laisserait le gabarit retomber sur
            # bc250_fast_ubatch, mais on verrouille le choix explicite (+90,2 %).
            self.assertEqual(e["ubatch"], "{{ bc250_fast_ubatch }}", msg=ident)
            self.assertEqual(e["kv_type_k"], "q8_0", msg=ident)
            self.assertEqual(e["kv_type_v"], "q4_0", msg=ident)
            self.assertNotIn("kv_type", e, msg=ident)
            # Ticket #216 : ngram désactivé sur mesure Chantier 2 (-0,6 à -0,9 %).
            self.assertNotIn("spec_type", e, msg=ident)
            self.assertFalse(_actif(e, "spec_ngram", defaut=False), msg=ident)

    def test_qwen36_presets_routeur_natif_alignes(self):
        for ident in self.QWEN36:
            bloc = self._bloc_routeur(ident)
            lignes = [ligne.strip() for ligne in bloc.splitlines()]
            for attendu in (
                "c: 65536",
                "parallel: 1",
                "ubatch-size: 512",
                "cache-type-k: q8_0",
                "cache-type-v: q4_0",
            ):
                self.assertIn(attendu, lignes, msg=f"{ident} : {attendu}")

    def test_gemma_et_glm_kv_q4_0_symetrique_et_ctx_65536(self):
        for ident in (self.GEMMA, self.GLM):
            e = self.entrees[ident]
            self.assertEqual(str(e["ctx"]), "65536", msg=ident)
            self.assertEqual(str(e["parallel"]), "1", msg=ident)
            self.assertEqual(e["kv_type"], "q4_0", msg=ident)
            self.assertNotIn("kv_type_k", e, msg=ident)
            self.assertNotIn("kv_type_v", e, msg=ident)
        # gemma reste à l'ubatch 128 du tronc commun ; GLM garde 384/4096.
        self.assertEqual(self.entrees[self.GEMMA]["ubatch"], "{{ bc250_chat_ubatch }}")
        self.assertEqual(str(self.entrees[self.GLM]["ubatch"]), "384")
        self.assertEqual(str(self.entrees[self.GLM]["batch"]), "4096")
        # Preset routeur natif de GLM : toujours symétrique q4_0 / q4_0.
        bloc = self._bloc_routeur(self.GLM)
        lignes = [ligne.strip() for ligne in bloc.splitlines()]
        for attendu in ("c: 65536", "parallel: 1", "cache-type-k: q4_0", "cache-type-v: q4_0"):
            self.assertIn(attendu, lignes, msg=attendu)


class ReglagesTicket206(unittest.TestCase):
    """Ticket #206 — Nemotron 3.5 Bolt E4B : KV de la référence mesurée.

    Le seul changement de preset justifiable sans nouvelle mesure est
    l'alignement du V sur q4_0 : c'est la configuration du banc du 21/12/2026
    qui a produit le 5/5 en ingestion Hindsight FR. Les autres réglages
    (ctx 65 536, 2 slots, aucun sweep -ub ni --slot-save-path) sont verrouillés
    tels quels : un chiffre non mesuré n'entre pas dans le dépôt.
    """

    ID = "NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL"

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.donnees = _lire(SWAP_MODELS)
        self.entrees = {str(e["id"]): e for e in _entrees_swap()}

    def _bloc(self) -> str:
        """Commentaire de sources + lignes indentées de l'entrée Nemotron."""
        marqueur = f"  - id: {self.ID}"
        lignes = self.donnees.splitlines()
        fin = next(i for i, ligne in enumerate(lignes) if ligne == marqueur)
        debut = fin
        while debut > 0 and lignes[debut - 1].lstrip().startswith("#"):
            debut -= 1
        corps = [lignes[fin]]
        for ligne in lignes[fin + 1:]:
            if not ligne.startswith("    "):
                break
            corps.append(ligne)
        return "\n".join(lignes[debut:fin] + corps)

    def test_kv_reference_mesuree_sans_valeur_inventee(self):
        entree = self.entrees[self.ID]
        self.assertEqual(entree["kv_type_k"], "q8_0")
        self.assertEqual(entree["kv_type_v"], "q4_0")
        self.assertNotIn("kv_type", entree)
        # Audit #284 : le banc de référence #206 tournait SANS ngram ni
        # cache-reuse ; aucune preuve écrite de gain → ngram désactivé.
        self.assertFalse(_actif(entree, "spec_ngram", defaut=False))
        # Le banc n'a PAS mesuré le batching, ni de sweep -ub, ni le slot-save :
        # ces valeurs restent celles du déploiement (aucune invention).
        self.assertEqual(str(entree["ctx"]), "65536")
        self.assertEqual(str(entree["parallel"]), "2")
        self.assertNotIn("ubatch", entree)
        self.assertNotIn("batch", entree)
        self.assertNotIn("slot_save", entree)
        self.assertNotIn("extra_args", entree)
        bloc = self._bloc()
        self.assertIn("bench-b-results.json", bloc)
        self.assertIn("server-NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.log", bloc)
        for borne in ("0,704 s", "67,94 t/s", "5 102,9 Mio", "8 329,3 Mio"):
            self.assertIn(borne, bloc, msg=borne)

    def test_routeur_natif_aligne_si_un_preset_est_ajoute(self):
        # Le chemin actif est llama-swap. Un preset natif n'existe pas encore :
        # ce test ne le crée pas, il verrouille seulement son alignement futur.
        presets = self.defauts.split("bc250_router_presets:", 1)[1].split(
            "\nbc250_router_preset_args:", 1
        )[0]
        marqueur = f"  {self.ID}:\n"
        if marqueur not in presets:
            return
        bloc = re.split(r"\n  (?=\S)", presets.split(marqueur)[1])[0]
        lignes = [ligne.strip() for ligne in bloc.splitlines()]
        for attendu in ("c: 65536", "parallel: 2",
                        "cache-type-k: q8_0", "cache-type-v: q4_0"):
            self.assertIn(attendu, lignes, msg=attendu)


class ReglagesTicket216NgramOff(unittest.TestCase):
    """Ticket #216 — ngram désactivé sur les modèles où Chantier 2 le mesure négatif.

    Banc du 21/12/2026 avec `--spec-type ngram-mod` (16/4) : +61,5 % en code
    sur Muse-Glimmer-1.5 (conservé), mais -0,7 % à -1,7 % sur gemma-4-26B,
    -0,6 % à -0,9 % sur Qwen3.6-35B-A3B et -0,7 % à -6,1 % sur GLM-4.7-Flash.
    La désactivation est PAR MODÈLE ; l'audit #284 l'a généralisée à toutes
    les entrées sans preuve écrite de gain : Muse reste la seule active.
    """

    MUSE = "Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M"
    CIBLES = (
        "Qwen3.6-35B-A3B-UD-IQ2_XXS",
        "Qwen3.6-35B-A3B-Distill-LoRA",
        "gemma-4-26B-A4B-it-UD-Q3_K_XL",
        "GLM-4.7-Flash-UD-IQ3_XXS",
    )
    AVEC_NGRAM_MOD = (MUSE,)
    AVEC_SPEC_TYPE = ChampsSwapAvances.AVEC_SPEC_TYPE

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.boucle = _boucle_swap()
        self.entrees = {str(e["id"]): e for e in _entrees_swap()}

    def test_ngram_desactive_sur_les_quatre_modeles_chantier2(self):
        for ident in self.CIBLES:
            e = self.entrees[ident]
            self.assertNotIn("spec_type", e, msg=ident)
            self.assertFalse(_actif(e, "spec_ngram", defaut=False), msg=ident)
            for arg in e.get("extra_args", []):
                self.assertNotIn("--spec-type", str(arg), msg=ident)
                self.assertNotIn("--spec-ngram", str(arg), msg=ident)

    def test_seul_muse_porte_ngram_mod_16_4(self):
        avec_ngram_mod = [
            i for i, e in self.entrees.items() if str(e.get("spec_type", "")) == "ngram-mod"
        ]
        self.assertEqual(avec_ngram_mod, list(self.AVEC_NGRAM_MOD))
        avec_spec_type = [i for i, e in self.entrees.items() if "spec_type" in e]
        self.assertEqual(avec_spec_type, list(self.AVEC_SPEC_TYPE))
        muse = self.entrees[self.MUSE]
        self.assertEqual(muse["spec_type"], "ngram-mod")
        self.assertTrue(_actif(muse, "spec_ngram", defaut=False))
        self.assertEqual(
            muse["extra_args"],
            ["--spec-ngram-mod-n-max 16", "--spec-ngram-mod-n-min 4"],
        )
        # La garde globale reste activée pour Muse (preuve #204) ; l'audit #284
        # a désactivé `spec_ngram` sur tout le reste du catalogue (données),
        # sans toucher au commutateur global.
        self.assertRegex(self.defauts, r"bc250_spec_ngram_enabled:\s*true\b")

    def test_gabarit_ne_rend_aucun_flag_si_spec_ngram_absent_ou_faux(self):
        self.assertIn(
            "{% if m.spec_type is defined and bc250_spec_ngram_enabled | bool %}"
            " --spec-type {{ m.spec_type }}{% else %}"
            "{% if m.spec_ngram | default(false) | bool and "
            "bc250_spec_ngram_enabled | bool %} --spec-type ngram-mod"
            "{% endif %}{% endif %}",
            self.boucle,
        )
        # Avec bc250_spec_ngram_enabled=true, la garde ne rend `--spec-type`
        # que si `spec_type` est défini ou `spec_ngram` est vrai (défaut false).
        for ident in self.CIBLES:
            e = self.entrees[ident]
            rendu = (
                f" --spec-type {e['spec_type']}"
                if "spec_type" in e
                else (
                    " --spec-type ngram-mod"
                    if _actif(e, "spec_ngram", defaut=False)
                    else ""
                )
            )
            self.assertEqual(rendu, "", msg=ident)
        self.assertEqual(
            " --spec-type " + str(self.entrees[self.MUSE]["spec_type"]),
            " --spec-type ngram-mod",
        )
