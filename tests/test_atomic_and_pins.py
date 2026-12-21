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
    """Ticket #204 — correctifs Vulkan MoE v2 archivés, octet pour octet.

    Le binaire patché n'est pas encore construit ni déployé par le rôle
    (build hors carte, lot B BLOQUÉ) : seuls les deux patches sont versionnés
    dans `roles/bc250_node/files/patches/`, avec leur SHA256, leur taille et
    le commit amont de base annoncé par le ticket (`ca717f3`). Aucune tâche
    ne les copie : le binaire du chat reste le tarball amont `b12977`.
    """

    PATCHES = ROLE / "files/patches"
    #: nom -> (taille en octets, SHA256 de l'artefact fourni pour #204)
    ATTENDUS = {  # noqa: RUF012
        "bc250-vulkan-opt-v2.patch": (
            28620,
            "883b0c9d5d7b3955074534bd50b5e03a2e10b6ecab7df67faa674ed97e3cdf08",
        ),
        "fa-fix.patch": (
            751,
            "12c8818f133dcd690db054bcac826dcbc83264684264552575c2ded3d5429a2a",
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
        # fa-fix.patch cible ggml_vk_flash_attn (ligne 11121) pour étendre la
        # branche FA_SCALAR à AMD (VK_VENDOR_ID_AMD) ; v2 s'arrête à la ligne
        # 10544 et ne contient ni ces symboles ni ce hunk : il faut l'appliquer
        # EN PLUS de v2.
        self.assertIn("FA_SCALAR", fa)
        self.assertIn("VK_VENDOR_ID_AMD", fa)
        self.assertIn("ggml_vk_flash_attn", fa)
        self.assertNotIn("FA_SCALAR", v2)
        self.assertNotIn("VK_VENDOR_ID_AMD", v2)
        self.assertNotIn("ggml_vk_flash_attn", v2)
        self.assertNotIn("@@ -11121,", v2)
        for fichier in (
            "ggml/src/ggml-vulkan/ggml-vulkan.cpp",
            "ggml/src/ggml-vulkan/vulkan-shaders/mul_mat_vec_moe.comp",
            "ggml/src/ggml-vulkan/vulkan-shaders/mul_mat_vec_moe_dot.glsl",
        ):
            self.assertIn(f"diff --git a/{fichier} b/{fichier}", v2)
        self.assertIn("diff --git a/ggml/src/ggml-vulkan/ggml-vulkan.cpp b/ggml/src/ggml-vulkan/ggml-vulkan.cpp", fa)

    def test_origine_documentee_et_patch_non_deploye(self):
        readme = (self.PATCHES / "README.md").read_text(encoding="utf-8")
        for fragment in (
            "ca717f3",
            "883b0c9d5d7b3955074534bd50b5e03a2e10b6ecab7df67faa674ed97e3cdf08",
            "12c8818f133dcd690db054bcac826dcbc83264684264552575c2ded3d5429a2a",
            "EN PLUS",
            "BLOQUÉ",
        ):
            self.assertIn(fragment, readme, msg=fragment)
        # Aucun patch n'est encore copié/déployé par le rôle, et le binaire du
        # chat reste le tarball amont précompilé b12977 (pas de version ni de
        # SHA256 inventés pour un binaire patché inexistant).
        taches = "\n".join(_fichiers_taches().values())
        self.assertNotIn("files/patches", taches)
        self.assertNotIn("bc250-vulkan-opt-v2", taches)
        self.assertNotIn("fa-fix.patch", taches)
        defauts = _lire_defauts()
        self.assertIn('bc250_llama_version: "b12977"', defauts)
        self.assertIn(
            'bc250_llama_sha256: "0c594d3959fc30b3bec61f7a6a488552bc78d97f3793ebd9e96400a4c168381a"',
            defauts,
        )
