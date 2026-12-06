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

from tests._helpers import ROLE, _lire, _lire_defauts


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


class InklingEtArchitecturesExotiques(unittest.TestCase):
    """Inkling 2 Mini et architectures exotiques, binaire b12977 (Qwen4 inclus)."""

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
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
            m = re.match(r"^  ([^:\n]+):\s*$", blk, re.MULTILINE)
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
        self.defauts = _lire_defauts()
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
