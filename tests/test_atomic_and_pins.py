"""Image atomique, épinglage SHA256 et gabarits du rôle BC-250.

Bazzite est une image atomique : `ansible_pkg_mgr` remonte `dnf5`, un
`dnf: name=…` sort en succès et ne persiste rien. Un rôle qui « installe » par
dnf sur cet hôte ment sur son propre résultat. Tout binaire installé en root
doit donc venir d'une URL épinglée par SHA256, et tout gabarit référencé doit
exister : un renommage de fichier ne se voit pas au lint, il se voit au run.
"""

from __future__ import annotations

import hashlib
import re
import unittest

from tests._helpers import (
    MODULES_INTERDITS,
    ROLE,
    _fichiers_taches,
    _lire,
    _lire_defauts,
)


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
        defauts = _lire_defauts()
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
        defauts = _lire_defauts()
        version = re.search(r'^bc250_llama_version:\s*"([A-Za-z0-9][A-Za-z0-9._-]*)"', defauts, re.MULTILINE)
        self.assertIsNotNone(version, "bc250_llama_version absent ou format invalide")
        self.assertIsNotNone(
            re.search(r'^bc250_llama_sha256:\s*"[0-9a-f]{64}"$', defauts, re.MULTILINE),
            "bc250_llama_sha256 absent ou incomplet",
        )
        url = re.search(r'^bc250_llama_url:\s*"([^"]+)"', defauts, re.MULTILINE)
        self.assertIsNotNone(url, "bc250_llama_url absent des defaults")
        self.assertIn("{{ bc250_llama_version }}", url.group(1))
        # Le pin courant est la release vérifiée patched-a08d6ab7-v4 (run 52114222397,
        # asset 15 642 988 octets, SHA256 contrôlé sur l'asset téléchargé,
        # SHA256SUMS.txt et le digest API GitHub).
        self.assertEqual(version.group(1), "patched-a08d6ab7-v4")
        self.assertIn(
            'bc250_llama_sha256: "ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2"',
            defauts,
        )
        rendue = url.group(1).replace("{{ bc250_llama_version }}", version.group(1))
        self.assertEqual(
            rendue,
            "https://github.com/atostivint/bc250-ansible/releases/download/"
            "patched-a08d6ab7-v4/llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz",
        )
        # Les anciens pins v3 et v2 restent documentés dans l'historique des
        # defaults, mais ne sont plus les versions épinglées.
        for ancienne_version, ancien_sha in (
            (
                "patched-ca717f3-v3",
                "a2d51e71a7e310cfb3d8deda2f79dcbea5c7651585329750a1c8ddf8449232ff",
            ),
            (
                "patched-ca717f3-v2",
                "7c48912b8ca86a2804d80fc8d3f525abb34d79522f20c6c47005f0b9e79a05df",
            ),
        ):
            self.assertNotIn(f'bc250_llama_version: "{ancienne_version}"', defauts)
            self.assertNotIn(f'bc250_llama_sha256: "{ancien_sha}"', defauts)
            self.assertIn(ancienne_version, defauts)
            self.assertIn(ancien_sha, defauts)
        # tasks/inference.yml consomme la variable, jamais l'URL amont codée en dur.
        inference = _lire(ROLE / "tasks/inference.yml")
        self.assertIn('url: "{{ bc250_llama_url }}"', inference)
        self.assertNotIn("ggml-org/llama.cpp/releases", self.texte)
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
        defauts = _lire_defauts()
        self.assertIn('bc250_llama_root: "/usr/local/lib/bc250/llama.cpp"', defauts)
        self.assertNotIn('bc250_llama_root: "{{ bc250_base_dir }}/llama.cpp"', defauts)

class PatchVulkanMoEArchive(unittest.TestCase):
    """Tickets #204/#368 — correctifs Vulkan archivés, octet pour octet.

    Les patches sont archivés dans `roles/bc250_node/files/patches/`,
    avec leur SHA256 et leur taille. Depuis le ticket #368 ils sont **rebasés
    sur `a08d6ab7`** : les quatre fichiers portent les blobs `index` et les
    numéros de ligne `@@` de `a08d6ab7`, et la release
    `patched-a08d6ab7-v4` a été construite par le run CI 52114222397 (succès)
    puis épinglée dans `00_core.yml` (tests d'épinglage ci-dessus). Le
    workflow CI `build-llama-patched.yml` les applique hors carte.
    Historique : `patched-ca717f3-v1` (v2 + fa-fix), `patched-ca717f3-v2`
    (trois premiers patches) puis `patched-ca717f3-v3` (run 51963427851, base
    `ca717f3`, pin précédent). Aucune tâche Ansible ne les copie ni ne les
    applique. Le déploiement et la validation sur la carte restent à faire
    (BLOQUÉ carte, endormie/injoignable le 27/12/2026).
    """

    PATCHES = ROLE / "files/patches"
    #: nom -> (taille en octets, SHA256 du patch archivé, rebasé #368 sur a08d6ab7)
    ATTENDUS = {  # noqa: RUF012
        "bc250-vulkan-opt-v2.patch": (
            28632,
            "17fe39d4d229bc623d913d79b14fbf9361552c4e7ac178f7918126774a9ce06b",
        ),
        "fa-fix.patch": (
            755,
            "a198d5a9b381fe6c740d6a096eb458a20602d16ba424443089d97e00ca3b2806",
        ),
        "loyal-puli-hadamard.patch": (
            7314,
            "2378b6d10a033ac017e4583896baff18429c1dc7f1f552e1cf0ca8de28f40d05",
        ),
        # Ticket #284 : patch corrigé en revue depuis l'arbre ca717f3 + 4
        # patches (fichier carte d'origine : 2 537 o, +12/−4, c49d7b65…, qui
        # oubliait la seconde boucle rms_norm_mul_rope). Rebasé #368 sur
        # a08d6ab7 : 3 572 octets, +13/−5, 44 lignes, LF sans CR (contexte
        # vide sans espace finale).
        "rms-norm-wg1024.patch": (
            3572,
            "3e0a600964a39e9d546b0c0fe20e3c6013e5a5afbf11a9a59561a64299c5c0da",
        ),
    }

    def test_patches_archives_octet_pour_octet(self):
        for nom, (taille, sha) in self.ATTENDUS.items():
            chemin = self.PATCHES / nom
            self.assertTrue(chemin.is_file(), f"{nom} absent de {self.PATCHES}")
            donnees = chemin.read_bytes()
            self.assertEqual(len(donnees), taille, msg=nom)
            self.assertEqual(hashlib.sha256(donnees).hexdigest(), sha, msg=nom)
            # Un patch stocké en CRLF ne s'appliquerait pas tel quel sur les
            # sources amont (et ferait échouer le contrôle CR de files/).
            self.assertNotIn(b"\r", donnees, msg=nom)

    def test_fa_fix_est_un_patch_separe_non_inclus_dans_v2(self):
        v2 = (self.PATCHES / "bc250-vulkan-opt-v2.patch").read_text(encoding="utf-8")
        fa = (self.PATCHES / "fa-fix.patch").read_text(encoding="utf-8")
        # fa-fix.patch cible ggml_vk_flash_attn (ligne 11560 sur a08d6ab7) pour
        # étendre la branche FA_SCALAR à AMD (VK_VENDOR_ID_AMD) ; v2 s'arrête à
        # la ligne 10835 et ne contient ni ces symboles ni ce hunk : il faut
        # l'appliquer EN PLUS de v2.
        self.assertIn("FA_SCALAR", fa)
        self.assertIn("VK_VENDOR_ID_AMD", fa)
        self.assertIn("ggml_vk_flash_attn", fa)
        self.assertNotIn("FA_SCALAR", v2)
        self.assertNotIn("VK_VENDOR_ID_AMD", v2)
        self.assertNotIn("ggml_vk_flash_attn", v2)
        self.assertNotIn("@@ -11560,", v2)
        for fichier in (
            "ggml/src/ggml-vulkan/ggml-vulkan.cpp",
            "ggml/src/ggml-vulkan/vulkan-shaders/mul_mat_vec_moe.comp",
            "ggml/src/ggml-vulkan/vulkan-shaders/mul_mat_vec_moe_dot.glsl",
        ):
            self.assertIn(f"diff --git a/{fichier} b/{fichier}", v2)
        self.assertIn("diff --git a/ggml/src/ggml-vulkan/ggml-vulkan.cpp b/ggml/src/ggml-vulkan/ggml-vulkan.cpp", fa)

    def test_rms_norm_wg1024_un_seul_fichier_hunks_et_garde_amd(self):
        # Ticket #226, archivé par #284 : workgroup rms_norm 1024 pour les lignes
        # larges, conditionné AMD + subgroup 32/64 + limite >= 1024, et borne de
        # fusion RMS_NORM_MUL_ROPE alignée sur 2 * block_size.
        rms = (self.PATCHES / "rms-norm-wg1024.patch").read_text(encoding="utf-8")
        lignes = rms.splitlines()
        hunks_fichiers = [l for l in lignes if l.startswith("diff --git ")]
        self.assertEqual(
            hunks_fichiers,
            ["diff --git a/ggml/src/ggml-vulkan/ggml-vulkan.cpp b/ggml/src/ggml-vulkan/ggml-vulkan.cpp"],
        )
        ajouts = sum(1 for l in lignes if l.startswith("+") and not l.startswith("+++"))
        retraits = sum(1 for l in lignes if l.startswith("-") and not l.startswith("---"))
        self.assertEqual((ajouts, retraits), (13, 5))
        for fragment in (
            "@@ -4562,9 +4562,14 @@",
            "@@ -4586,7 +4591,7 @@",
            "@@ -18647,8 +18652,11 @@",
            "void ggml_vk_load_shaders(",
            "ggml_vk_can_fuse_rms_norm_mul_rope(",
            "device->vendor_id == VK_VENDOR_ID_AMD",
            "device->subgroup_size == 32 || device->subgroup_size == 64",
            "maxComputeWorkGroupInvocations >= 1024",
            "rms_wide_block_1024 ? 1024u : 512u",
            "mul->ne[0] > 2 * (rms_wide_block_1024 ? 1024 : 512)",
        ):
            self.assertIn(fragment, rms, msg=fragment)
        # Revue #284 : la SECONDE boucle (pipelines fusionnés
        # pipeline_rms_norm_mul_rope_*) ne doit plus garder `128u << i` (512),
        # sinon la fusion autorisée jusqu'à 2*1024=2048 colonnes déborderait
        # rope_data_a[2*512]. Elle doit utiliser rms_block_sizes[i] comme la
        # première boucle.
        self.assertIn(
            "-            const uint32_t block_size = 128u << i;\n"
            "+            const uint32_t block_size = rms_block_sizes[i];\n"
            "             const std::string suffix = \"_\" + std::to_string(block_size);\n"
            "             ggml_vk_create_pipeline2(device, device->pipeline_rms_norm_mul_rope_f32_f32[i],",
            rms,
        )
        ajoutees = [l for l in lignes if l.startswith("+") and not l.startswith("+++")]
        self.assertFalse(
            [l for l in ajoutees if "128u << i" in l],
            "aucune ligne ajoutée ne doit garder 128u << i",
        )
        self.assertEqual(
            sum(1 for l in ajoutees if l[1:].strip() == "const uint32_t block_size = rms_block_sizes[i];"),
            2,
            "première ET seconde boucle doivent utiliser rms_block_sizes[i]",
        )
        # Le blob pré-image est fdc4ff8a3 (a08d6ab7 après v2 puis fa-fix) :
        # le patch s'applique APRÈS v2 + fa-fix, et en dernier dans le workflow
        # (loyal ne touche pas ggml-vulkan.cpp). Vérifié par application réelle
        # des 4 patches rebasés dans l'ordre sur a08d6ab7 (ticket #368).
        self.assertIn("index fdc4ff8a3..db85eb892 100644", rms)
        rms_patch = _lire(self.PATCHES / "README.md")
        self.assertIn(
            "`bc250-vulkan-opt-v2.patch` → `fa-fix.patch` → `loyal-puli-hadamard.patch` →\n`rms-norm-wg1024.patch`",
            rms_patch,
        )

    def test_origine_documentee_et_patch_non_deploye(self):
        readme = (self.PATCHES / "README.md").read_text(encoding="utf-8")
        for fragment in (
            "ca717f3",
            "a08d6ab7",
            "17fe39d4d229bc623d913d79b14fbf9361552c4e7ac178f7918126774a9ce06b",
            "a198d5a9b381fe6c740d6a096eb458a20602d16ba424443089d97e00ca3b2806",
            "2378b6d10a033ac017e4583896baff18429c1dc7f1f552e1cf0ca8de28f40d05",
            "28 632",
            "7 314",
            "EN PLUS",
            "BLOQUÉ",
            "patched-ca717f3-v1",
            "51163015822",
            "15 546 311",
            "50ddd7525e66f2bff479ab3650b9f9448e8cf95f6fe87bc83594ad47359b353c",
            "build-llama-patched.yml",
            # Release v2 (ticket #231) : asset, taille et SHA vérifiés.
            "patched-ca717f3-v2",
            "51315571395",
            "15 546 332",
            "7c48912b8ca86a2804d80fc8d3f525abb34d79522f20c6c47005f0b9e79a05df",
            "loyal-puli-hadamard.patch",
            # Ticket #284 : quatrième patch archivé (ticket #226), rebasé #368.
            "rms-norm-wg1024.patch",
            "3e0a600964a39e9d546b0c0fe20e3c6013e5a5afbf11a9a59561a64299c5c0da",
            "3 572",
            "patched-a08d6ab7-v4",
            # Le fichier carte d'origine (incomplet) reste documenté comme origine.
            "c49d7b65eddf35ce249ebddc618cd2760e6602348bd7245da9886cab820bbf73",
            "2 537",
            "pipeline_rms_norm_mul_rope_*",
            # Release v3 (ticket #284, phase 2) : run, asset, taille, SHA256 et
            # URL vérifiés puis épinglés.
            "patched-ca717f3-v3",
            "51963427851",
            "15 547 999",
            "a2d51e71a7e310cfb3d8deda2f79dcbea5c7651585329750a1c8ddf8449232ff",
            "llama-patched-ca717f3-v3-bin-ubuntu-vulkan-x64.tar.gz",
            (
                "https://github.com/atostivint/bc250-ansible/releases/download/"
                "patched-ca717f3-v3/llama-patched-ca717f3-v3-bin-ubuntu-vulkan-x64.tar.gz"
            ),
            # Release v4 (ticket #368, phase 2) : run, asset, taille, SHA256 et
            # URL vérifiés puis épinglés comme pin courant.
            "52114222397",
            "15 642 988",
            "ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2",
            "llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz",
            (
                "https://github.com/atostivint/bc250-ansible/releases/download/"
                "patched-a08d6ab7-v4/llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz"
            ),
        ):
            self.assertIn(fragment, readme, msg=fragment)
        # Les phases 2 v3 et v4 sont faites : le README ne doit plus présenter
        # la v4 comme non construite/non épinglée, ni la v3 comme non construite
        # ou le pin v2 comme courant.
        for obsolete in (
            "PAS ENCORE FAITE",
            "patched-ca717f3-v3` n'est pas encore construite",
            "reste volontairement sur `patched-ca717f3-v2`",
            "La v3 reste à dispatcher",
            "Release v3 (workflow prêt, PAS encore construite)",
            "PAS construite",
            "PAS épinglée",
            "n'est pas encore construite",
            "La v4 n'a pas encore été dispatchée",
            "sa release n'existe pas",
            "préparée, non construite",
            "diffèrent volontairement",
        ):
            self.assertNotIn(obsolete, readme, msg=obsolete)
        # Aucun patch n'est copié/appliqué par le rôle : le build CI le fait
        # hors carte, et le rôle consomme l'asset publié via ses pins réels.
        taches = "\n".join(_fichiers_taches().values())
        self.assertNotIn("files/patches", taches)
        self.assertNotIn("bc250-vulkan-opt-v2", taches)
        self.assertNotIn("fa-fix.patch", taches)
        self.assertNotIn("rms-norm-wg1024", taches)
        defauts = _lire_defauts()
        # Les patches restent hors des defaults Ansible aussi (seul le README
        # et le workflow les nomment) : le pin courant est v4.
        self.assertNotIn("rms-norm-wg1024", defauts)
        self.assertIn('bc250_llama_version: "patched-a08d6ab7-v4"', defauts)
        self.assertIn(
            'bc250_llama_sha256: "ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2"',
            defauts,
        )
        self.assertIn("bc250_llama_url:", defauts)
        self.assertNotIn('bc250_llama_version: "patched-ca717f3-v3"', defauts)
