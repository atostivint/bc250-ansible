"""Verrouillage statique du rebase v4 des patches Vulkan (ticket #368).

Les quatre patches archivés dans `roles/bc250_node/files/patches/` sont
rebasés sur llama.cpp `a08d6ab729313aececdd998b2c803edce9600b87` : ce module
vérifie, sans réseau ni dépôt llama.cpp, leur contenu exact (taille, lignes,
SHA256, nombre de fichiers/hunks), la chaîne des blobs `index` pré/post qui
prouve l'ordre d'application, la ref amont et le défaut `v4` du workflow,
ainsi que le pin courant v4 dans `00_core.yml` (release construite par le run
52114222397, phase 2 faite ; historique v3 conservé). Stdlib uniquement (la CI
n'installe ni pyyaml ni ansible).
"""

from __future__ import annotations

import hashlib
import re
import unittest

from tests._helpers import RACINE, ROLE, _lire

PATCHES = ROLE / "files/patches"
WORKFLOW = RACINE / ".github/workflows/build-llama-patched.yml"
README_PATCHES = PATCHES / "README.md"
DEFAUTS = ROLE / "defaults/main/00_core.yml"
RAPPORT = RACINE / "docs/bc250/issue-368-rebase-v4.md"

COMMIT_V4 = "a08d6ab729313aececdd998b2c803edce9600b87"
VERSION_V4 = "patched-a08d6ab7-v4"
PIN_V3 = "patched-ca717f3-v3"
SHA256_V4 = "ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2"
SHA256_V3 = "a2d51e71a7e310cfb3d8deda2f79dcbea5c7651585329750a1c8ddf8449232ff"
RUN_CI_V4 = "52114222397"
URL_V4 = (
    "https://github.com/atostivint/bc250-ansible/releases/download/"
    "patched-a08d6ab7-v4/llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz"
)

#: Ordre impératif d'application sur a08d6ab7.
ORDRE = (
    "bc250-vulkan-opt-v2.patch",
    "fa-fix.patch",
    "loyal-puli-hadamard.patch",
    "rms-norm-wg1024.patch",
)

#: nom -> attendus statiques du patch rebasé (a08d6ab7).
ATTENDUS = {
    "bc250-vulkan-opt-v2.patch": {
        "octets": 28632,
        "lignes": 509,
        "sha256": "17fe39d4d229bc623d913d79b14fbf9361552c4e7ac178f7918126774a9ce06b",
        "fichiers": 3,
        "hunks": 10,
        "ajouts": 413,
        "retraits": 12,
        "index": {
            "ggml/src/ggml-vulkan/ggml-vulkan.cpp": ("3db0005f2", "b0e690734"),
            "ggml/src/ggml-vulkan/vulkan-shaders/mul_mat_vec_moe.comp": ("8857102e1", "92af938e4"),
            "ggml/src/ggml-vulkan/vulkan-shaders/mul_mat_vec_moe_dot.glsl": ("a35391f28", "605a87655"),
        },
        "entetes": [
            "@@ -2385,11 +2385,33 @@ struct vk_moe_vec_config {",
            "@@ -5243,7 +5265,7 @@ void ggml_vk_load_shaders(vk_device& device, vk_pipeline requested) {",
            "@@ -10457,8 +10479,8 @@ static bool ggml_vk_moe_vec_supported(const ggml_backend_vk_context * ctx, const",
            "@@ -10673,7 +10695,7 @@ static bool ggml_vk_moe_tensors_ok(const ggml_backend_vk_context * ctx, const gg",
            "@@ -10682,7 +10704,7 @@ static bool ggml_vk_moe_tensors_ok(const ggml_backend_vk_context * ctx, const gg",
            "@@ -10764,7 +10786,7 @@ static void ggml_vk_moe_down_sum(ggml_backend_vk_context * ctx, vk_context & sub",
            "@@ -10813,7 +10835,7 @@ static void ggml_vk_moe_gate_up(ggml_backend_vk_context * ctx, vk_context & subc",
            "@@ -28,7 +28,7 @@ layout(constant_id = 5) const bool BIAS = false;",
            "@@ -1,7 +1,7 @@",
            "@@ -147,6 +147,385 @@ void rows_dot(const uint ib_first, const uint b_base, const uint lane, inout flo",
        ],
    },
    "fa-fix.patch": {
        "octets": 755,
        "lignes": 13,
        "sha256": "a198d5a9b381fe6c740d6a096eb458a20602d16ba424443089d97e00ca3b2806",
        "fichiers": 1,
        "hunks": 1,
        "ajouts": 1,
        "retraits": 1,
        "index": {
            "ggml/src/ggml-vulkan/ggml-vulkan.cpp": ("b0e690734", "fdc4ff8a3"),
        },
        "entetes": [
            "@@ -11560,7 +11560,7 @@ void ggml_vk_flash_attn(ggml_backend_vk_context * ctx, vk_context& subctx, const",
        ],
    },
    "loyal-puli-hadamard.patch": {
        "octets": 7314,
        "lignes": 148,
        "sha256": "2378b6d10a033ac017e4583896baff18429c1dc7f1f552e1cf0ca8de28f40d05",
        "fichiers": 5,
        "hunks": 11,
        "ajouts": 35,
        "retraits": 11,
        "index": {
            "src/llama-graph.cpp": ("89c84075c", "8d78865d6"),
            "src/llama-graph.h": ("dd7b20a34", "81b7edf2d"),
            "src/llama-model.cpp": ("126434876", "52d7ea299"),
            "src/llama-model.h": ("ec15ae71f", "2a6fc5cb3"),
            "src/models/muse-glimmer.cpp": ("88311adb0", "6cadc5451"),
        },
        "entetes": [
            "@@ -1747,13 +1747,13 @@ void llm_graph_result::add_fused_node(llm_graph_fused_node result) {",
            "@@ -1847,7 +1847,7 @@ ggml_tensor * llm_graph_context::build_hadamard_input(",
            "@@ -1863,7 +1863,7 @@ ggml_tensor * llm_graph_context::build_hadamard_input(",
            "@@ -13,6 +13,7 @@",
            "@@ -1059,8 +1060,8 @@ public:",
            "@@ -1090,7 +1091,7 @@ public:",
            "@@ -2281,9 +2281,10 @@ void llama_model_base::load_hparams_hadamard(llama_model_loader & ml) {",
            "@@ -2325,6 +2326,7 @@ void llama_model_base::load_hparams_hadamard(llama_model_loader & ml) {",
            "@@ -2519,7 +2521,19 @@ void llama_model_base::load_tensors_hadamard() {",
            "@@ -800,6 +800,7 @@ struct llama_hadamard {",
            "@@ -52,6 +52,14 @@ void llama_model_muse_glimmer::load_arch_tensors(llama_model_loader &) {",
        ],
    },
    "rms-norm-wg1024.patch": {
        "octets": 3572,
        "lignes": 44,
        "sha256": "3e0a600964a39e9d546b0c0fe20e3c6013e5a5afbf11a9a59561a64299c5c0da",
        "fichiers": 1,
        "hunks": 3,
        "ajouts": 13,
        "retraits": 5,
        "index": {
            "ggml/src/ggml-vulkan/ggml-vulkan.cpp": ("fdc4ff8a3", "db85eb892"),
        },
        "entetes": [
            "@@ -4562,9 +4562,14 @@ void ggml_vk_load_shaders(vk_device& device, vk_pipeline requested) {",
            "@@ -4586,7 +4591,7 @@ void ggml_vk_load_shaders(vk_device& device, vk_pipeline requested) {",
            "@@ -18647,8 +18652,11 @@ bool ggml_vk_can_fuse_rms_norm_mul_rope(ggml_backend_vk_context * ctx, const str",
        ],
    },
}


def _index_par_fichier(patch: str) -> dict[str, tuple[str, str]]:
    """Associer chaque `diff --git` à ses blobs `index pre..post`."""
    fichier = None
    resultat: dict[str, tuple[str, str]] = {}
    for ligne in patch.splitlines():
        if ligne.startswith("diff --git a/"):
            # "diff --git a/<path> b/<path>" : les deux chemins sont identiques.
            morceaux = ligne.split(" ")
            assert morceaux[2].startswith("a/") and morceaux[3].startswith("b/")
            fichier = morceaux[2][2:]
        elif ligne.startswith("index "):
            m = re.match(r"^index ([0-9a-f]+)\.\.([0-9a-f]+) 100644$", ligne)
            assert m is not None, f"ligne index inattendue : {ligne!r}"
            assert fichier is not None, f"index sans diff --git : {ligne!r}"
            resultat[fichier] = (m.group(1), m.group(2))
    return resultat


class PatchesRebasesV4(unittest.TestCase):
    """Les 4 patches rebasés sur a08d6ab7, octet pour octet et dans l'ordre."""

    def setUp(self) -> None:
        self.textes = {nom: _lire(PATCHES / nom) for nom in ORDRE}

    def test_les_quatre_fichiers_existent_et_sont_rebases(self):
        presents = sorted(p.name for p in PATCHES.glob("*.patch"))
        self.assertEqual(presents, sorted(ORDRE))
        for nom, attendu in ATTENDUS.items():
            with self.subTest(patch=nom):
                chemin = PATCHES / nom
                donnees = chemin.read_bytes()
                self.assertEqual(len(donnees), attendu["octets"])
                self.assertEqual(donnees.count(b"\n"), attendu["lignes"])
                self.assertNotIn(b"\r", donnees)
                self.assertEqual(hashlib.sha256(donnees).hexdigest(), attendu["sha256"])
                lignes = donnees.decode("utf-8").splitlines()
                diff = [l for l in lignes if l.startswith("diff --git ")]
                hunks = [l for l in lignes if l.startswith("@@ ")]
                ajouts = [l for l in lignes if l.startswith("+") and not l.startswith("+++")]
                retraits = [l for l in lignes if l.startswith("-") and not l.startswith("---")]
                self.assertEqual(len(diff), attendu["fichiers"], msg=nom)
                self.assertEqual(len(hunks), attendu["hunks"], msg=nom)
                self.assertEqual((len(ajouts), len(retraits)), (attendu["ajouts"], attendu["retraits"]), msg=nom)

    def test_entetes_hunks_et_blobs_index_sur_a08d6ab7(self):
        for nom, attendu in ATTENDUS.items():
            with self.subTest(patch=nom):
                texte = self.textes[nom]
                for entete in attendu["entetes"]:
                    self.assertIn(entete, texte.splitlines(), msg=f"{nom}: {entete}")
                index = _index_par_fichier(texte)
                self.assertEqual(index, attendu["index"], msg=nom)
                for (pre, post), (_, attendu_post) in zip(index.values(), attendu["index"].values()):
                    self.assertIn(f"index {pre}..{post} 100644", texte)
                    self.assertEqual(post, attendu_post)

    def test_chaine_des_blobs_prouve_l_ordre_d_application(self):
        # ggml-vulkan.cpp : a08d6ab7 -> v2 -> fa-fix -> rms-norm.
        v2 = _index_par_fichier(self.textes["bc250-vulkan-opt-v2.patch"])
        fa = _index_par_fichier(self.textes["fa-fix.patch"])
        rms = _index_par_fichier(self.textes["rms-norm-wg1024.patch"])
        cle = "ggml/src/ggml-vulkan/ggml-vulkan.cpp"
        self.assertEqual(v2[cle][1], fa[cle][0], "fa-fix doit s'appliquer après v2")
        self.assertEqual(fa[cle][1], rms[cle][0], "rms-norm doit s'appliquer après v2 + fa-fix")
        # loyal-puli ne touche pas ggml-vulkan.cpp et vient après fa-fix.
        loyal = _index_par_fichier(self.textes["loyal-puli-hadamard.patch"])
        self.assertNotIn(cle, loyal)
        self.assertEqual(list(ORDRE), [
            "bc250-vulkan-opt-v2.patch",
            "fa-fix.patch",
            "loyal-puli-hadamard.patch",
            "rms-norm-wg1024.patch",
        ])

    def test_aucun_hunk_ne_reintroduit_les_symboles_amont_du_rebase(self):
        # Les symboles propres aux patches sont bien portés par les hunks
        # rebasés (aucun hunk retiré comme déjà intégré en amont).
        v2 = self.textes["bc250-vulkan-opt-v2.patch"]
        rms = self.textes["rms-norm-wg1024.patch"]
        loyal = self.textes["loyal-puli-hadamard.patch"]
        fa = self.textes["fa-fix.patch"]
        self.assertIn("ggml_vk_moe_vec_rows", v2)
        self.assertIn("key.ksplit", v2)
        self.assertIn("rms_wide_block_1024", rms)
        self.assertIn("2 * (rms_wide_block_1024 ? 1024 : 512)", rms)
        self.assertIn("per_weight", loyal)
        self.assertIn(".hadamard_d", loyal)
        self.assertIn("VK_VENDOR_ID_AMD", fa)
        self.assertIn("@@ -2385,11 +2385,33 @@ struct vk_moe_vec_config {", v2)


class WorkflowEtPinV4(unittest.TestCase):
    """Workflow v4 (ref a08d6ab7, défaut v4) et pin courant v4 (run 52114222397)."""

    def setUp(self) -> None:
        self.workflow = _lire(WORKFLOW)

    def test_workflow_epingle_a08d6ab7_et_defaut_v4(self):
        self.assertIn(f"ref: {COMMIT_V4}", self.workflow)
        self.assertIn(f'default: "{VERSION_V4}"', self.workflow)
        self.assertNotIn("ref: ca717f3052fc52acb9c0849df901ced6dab34150", self.workflow)
        self.assertNotIn('default: "patched-ca717f3-v3"', self.workflow)
        self.assertIn("VERSION: $" + "{{ inputs.version }}", self.workflow)
        # Notes de release : commit amont v4 exact + 4 patches + mention v4.
        notes = next(l for l in self.workflow.splitlines() if "NOTES=" in l)
        self.assertIn(COMMIT_V4, notes)
        self.assertIn("rebasés v4, ticket #368", notes)
        for nom in ORDRE:
            self.assertIn(nom, notes)

    def test_workflow_applique_les_quatre_patches_dans_l_ordre(self):
        applications = [
            l.strip() for l in self.workflow.splitlines() if "git -C llama.cpp apply" in l
        ]
        self.assertEqual(len(applications), 4, msg=applications)
        for ligne, nom in zip(applications, ORDRE):
            self.assertIn(f"roles/bc250_node/files/patches/{nom}", ligne)
            self.assertIn("$GITHUB_WORKSPACE", ligne)

    def test_pin_courant_est_v4_et_coherent_avec_url_sha_release(self):
        defauts = _lire(DEFAUTS)
        version = re.search(r'^bc250_llama_version:\s*"([^"]+)"', defauts, re.MULTILINE)
        self.assertIsNotNone(version, "bc250_llama_version absent des defaults")
        self.assertEqual(version.group(1), VERSION_V4)
        self.assertIn(f'bc250_llama_version: "{VERSION_V4}"', defauts)
        self.assertIn(f'bc250_llama_sha256: "{SHA256_V4}"', defauts)
        url = re.search(r'^bc250_llama_url:\s*"([^"]+)"', defauts, re.MULTILINE)
        self.assertIsNotNone(url, "bc250_llama_url absent des defaults")
        self.assertIn("{{ bc250_llama_version }}", url.group(1))
        self.assertEqual(url.group(1).replace("{{ bc250_llama_version }}", version.group(1)), URL_V4)
        # Le SHA courant est bien un condensat complet, pas une troncature.
        self.assertRegex(SHA256_V4, r"^[0-9a-f]{64}$")
        # Le pin v3 (release précédente) n'est plus qu'historique.
        self.assertNotIn(f'bc250_llama_version: "{PIN_V3}"', defauts)
        self.assertNotIn(f'bc250_llama_sha256: "{SHA256_V3}"', defauts)
        self.assertIn(PIN_V3, defauts)
        self.assertIn(SHA256_V3, defauts)
        # Le défaut du workflow coïncide avec le pin courant.
        self.assertIn(f'default: "{VERSION_V4}"', self.workflow)
        # Les patches restent hors des tâches et des defaults Ansible.
        taches = "\n".join(_lire(p) for p in sorted((ROLE / "tasks").glob("*.yml")))
        self.assertNotIn("files/patches", taches)
        for nom in ORDRE:
            self.assertNotIn(nom, taches)
            self.assertNotIn(nom, defauts)

    def test_readme_et_rapport_documentent_v4_et_le_reste_a_faire(self):
        readme = _lire(README_PATCHES)
        for fragment in (
            COMMIT_V4,
            VERSION_V4,
            "rebasés sur",
            "ni copiés ni appliqués par Ansible",
            "endormie",
            "injoignable",
            "Aucun gain de performance n'est annoncé pour `patched-a08d6ab7-v4`",
            # Phase 2 : release v4 construite (run 52114222397) et épinglée.
            RUN_CI_V4,
            "15 642 988",
            SHA256_V4,
            "llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz",
            URL_V4,
            "épinglée",
        ):
            self.assertIn(fragment, readme, msg=fragment)
        for nom, attendu in ATTENDUS.items():
            self.assertIn(nom, readme)
            self.assertIn(attendu["sha256"], readme)
        for taille in ("28 632", "755", "7 314", "3 572"):
            self.assertIn(taille, readme)
        for obsolete in ("PAS construite", "PAS épinglée", "non construite"):
            self.assertNotIn(obsolete, readme, msg=obsolete)
        rapport = _lire(RAPPORT)
        for fragment in (
            "368",
            COMMIT_V4,
            VERSION_V4,
            PIN_V3,
            "endormie",
            "injoignable",
            "Aucune mesure",
            "Aucune session SSH",
            "POST /admin/wake",
            "cycle d'alimentation",
            "git apply --check",
            "GGML_VK_SPIRV_OPT=0",
            "f8_e4m3",
            "GGML_VK_DISABLE_GRAPH_REPLAY",
            "RDNA1",
            "test-backend-ops",
            "parité greedy",
            "bench A/B",
            "phase 2",
            # Phase 2 : run, asset, taille, SHA256 et épinglage documentés.
            RUN_CI_V4,
            "15 642 988",
            SHA256_V4,
            URL_V4,
            "épinglée",
            "bc250_llama_version",
        ):
            self.assertIn(fragment, rapport, msg=fragment)
        for obsolete in ("release v4 non construite", "pins v3 inchangés", "PAS encore"):
            self.assertNotIn(obsolete, rapport, msg=obsolete)


if __name__ == "__main__":
    unittest.main()
