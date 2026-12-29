"""Ticket #203 : champ `engine: quarkstar` opt-in dans llama-swap.

Tests texte (CI sans PyYAML/Jinja) + preuve de rendu optionnelle si jinja2 et
PyYAML sont présents. Aucun téléchargement, build ou SSH : tout est hors-ligne.
"""

from __future__ import annotations

import copy
import re
import subprocess
import unittest

from tests._helpers import DEFAUTS, RACINE, ROLE, _lire, _lire_defauts

try:  # pragma: no cover - dépend de l'environnement
    import jinja2
    import yaml
except ImportError:  # pragma: no cover
    jinja2 = None
    yaml = None

RENDU_POSSIBLE = jinja2 is not None and yaml is not None

TEMPLATE = ROLE / "templates/llama-swap.yaml.j2"
FIXTURE_ORIGIN_MAIN = RACINE / "tests/fixtures/llama-swap.yaml.origin-main.j2"
QUARKSTAR_DEFAULTS = DEFAUTS / "27_quarkstar.yml"
QUARKSTAR_TASKS = ROLE / "tasks/quarkstar.yml"
MAIN_TASKS = ROLE / "tasks/main.yml"
RAPPORT = RACINE / "docs/bc250/issue-203-quarkstar-llamaswap.md"
README = RACINE / "README.md"
REF = "a18f173842c6f807b3256ddc313ffebba5e69617"


def _gabarit_origin_main() -> str:
    """Gabarit llama-swap d'origin/main (git si présent, fixture sinon)."""
    try:
        sortie = subprocess.run(
            ["git", "show", "origin/main:roles/bc250_node/templates/llama-swap.yaml.j2"],
            cwd=str(RACINE),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        if sortie.stdout:
            return sortie.stdout
    except (OSError, subprocess.CalledProcessError):
        pass
    return _lire(FIXTURE_ORIGIN_MAIN)

IDS = (
    "Qwen4-35B-A3B-QuarkStar",
    "Muse-Glimmer-1.5-30B-QuarkStar",
    "Qwen3.6-35B-A3B-QuarkStar-Q2",
    "Inkling-2-Mini-QuarkStar",
)


def _bool_ansible(valeur: object) -> bool:
    if isinstance(valeur, bool):
        return valeur
    if isinstance(valeur, (int, float)):
        return bool(valeur)
    return str(valeur).strip().lower() in {"1", "true", "yes", "on"}


def _environnement() -> jinja2.Environment:
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False)
    env.filters["bool"] = _bool_ansible
    env.filters["dict2items"] = lambda d: [{"key": k, "value": v} for k, v in d.items()]
    return env


def _contexte() -> dict:
    variables: dict = {}
    for fichier in sorted(DEFAUTS.glob("*.yml")):
        contenu = yaml.safe_load(_lire(fichier))
        if isinstance(contenu, dict):
            variables.update(contenu)
    chat = variables["bc250_audio_chat_model"]
    modeles = []
    for m in copy.deepcopy(variables["bc250_swap_models"]):
        for cle, valeur in list(m.items()):
            if isinstance(valeur, str):
                m[cle] = valeur.replace("{{ bc250_audio_chat_model }}", chat)
        modeles.append(m)
    variables["bc250_swap_models"] = modeles
    variables["bc250_q36_runtime_dir"] = (
        variables["bc250_q36_root"] + "/q36-" + variables["bc250_q36_git_ref"]
    )
    identifiants = [str(m["id"]) for m in modeles] + [
        "SenseNova-Loop-9B-abliterated-Q4_K_M",
        "Olala-v1.0-mini-7A1B-q5_k_m",
        "Mistral-Multimodal-Embed-1B-Q8_0",
        "Z-Image-Turbo",
        "stt-fr",
        "tts-fr",
    ]
    variables.update(
        {
            "bc250_model_ids_active": identifiants,
            "bc250_audio_group_members": ["stt-fr", "tts-fr", "LFM3-Audio-2B-Q4_K_M"],
            "bc250_swap_pack_members": [
                "NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL",
                "bge-m3-q8_0",
            ],
            "bc250_swap_heavy_members": [
                "Qwen3.6-35B-A3B-UD-IQ2_XXS",
                "Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M",
            ],
            "bc250_llama_bin": "/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3/llama-server",
            "bc250_models_dir": "/var/lib/bc250/models",
            "bc250_llama_swap_api_key": "",
        }
    )
    return variables


def _rendre(variables: dict) -> dict:
    texte = _environnement().from_string(_lire(TEMPLATE)).render(**variables)
    donnees = yaml.safe_load(texte)
    assert isinstance(donnees, dict)
    return donnees


def _cmd(modeles: dict, ident: str) -> str:
    return " ".join(str(modeles[ident]["cmd"]).split())


class DefautsEtGardesOptIn(unittest.TestCase):
    def setUp(self) -> None:
        self.defauts = _lire(QUARKSTAR_DEFAULTS)
        self.taches = _lire(QUARKSTAR_TASKS)
        self.template = _lire(TEMPLATE)

    def test_garde_desactivee_par_defaut(self):
        self.assertRegex(self.defauts, r"(?m)^bc250_quarkstar_enabled:\s*false\s*$")
        self.assertIn('bc250_q36_bin: "/usr/local/bin/q36-server"', self.defauts)
        self.assertIn(f'bc250_q36_git_ref: "{REF}"', self.defauts)
        self.assertIn("bc250_quarkstar_models:", self.defauts)
        self.assertIn("engine: quarkstar", self.defauts)
        self.assertIn("{% if bc250_quarkstar_enabled | default(false) | bool %}", self.template)
        self.assertIn("{% set bc250_swap_models = bc250_swap_models + (bc250_quarkstar_models | default([])) %}", self.template)
        self.assertIn("{% for m in bc250_swap_models %}", self.template)

    def test_entrees_hors_de_bc250_swap_models_par_defaut(self):
        self.assertNotIn("\n  - id: Qwen4-35B-A3B-QuarkStar", _lire(DEFAUTS / "25_swap_models.yml"))
        self.assertNotIn("Qwen4-35B-A3B-QuarkStar", _lire(DEFAUTS / "10_models_catalog.yml"))
        self.assertNotIn("QuarkStar", _lire(DEFAUTS / "15_model_selection.yml"))

    def test_tache_importee_et_gardee(self):
        self.assertIn("import_tasks: quarkstar.yml", _lire(MAIN_TASKS))
        self.assertIn("when: bc250_quarkstar_enabled | bool", self.taches)
        self.assertIn("make vulkan-bc250", self.taches)
        self.assertIn("bc250_q36_git_ref", self.taches)
        self.assertIn("ansible.builtin.git:", self.taches)
        self.assertIn("rpm-ostree install --idempotent", self.taches)
        for fragment in ("glslangValidator", "vulkan/vulkan.h", "libvulkan.so.1", "libvulkan.so"):
            self.assertIn(fragment, self.taches)
        self.assertIn("owner: root", self.taches)
        self.assertIn('mode: "0755"', self.taches)
        self.assertIn("Redémarrer llama-swap (unité utilisateur)", self.taches)
        self.assertNotIn("ansible.builtin.get_url", self.taches)

    @unittest.skipUnless(yaml is not None, "pyyaml absent")
    def test_yaml_safe_load_des_fichiers_modifies(self):
        d27 = yaml.safe_load(_lire(QUARKSTAR_DEFAULTS))
        self.assertIsInstance(d27, dict)
        self.assertIs(d27["bc250_quarkstar_enabled"], False)
        self.assertEqual(d27["bc250_q36_git_ref"], REF)
        taches = yaml.safe_load(_lire(QUARKSTAR_TASKS))
        self.assertIsInstance(taches, list)
        self.assertEqual(len(taches), 1)
        self.assertEqual(taches[0]["when"], "bc250_quarkstar_enabled | bool")
        self.assertIsInstance(taches[0]["block"], list)
        self.assertIsInstance(yaml.safe_load(_lire(MAIN_TASKS)), list)

    def test_rapport_et_readme_presents(self):
        rapport = _lire(RAPPORT)
        for fragment in ("NON VÉRIFIÉS", "Protocole différé", "65,99", "a18f173842c6f807b3256ddc313ffebba5e69617", "bc250_quarkstar_enabled"):
            self.assertIn(fragment, rapport)
        self.assertIn("bc250_quarkstar_enabled", _lire(README))
        self.assertIn("issue-203-quarkstar-llamaswap.md", _lire(README))


class CatalogueQuarkStar(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.texte = _lire(QUARKSTAR_DEFAULTS)
        if yaml is not None:
            cls.donnees = yaml.safe_load(cls.texte)
            cls.modeles = {m["id"]: m for m in cls.donnees["bc250_quarkstar_models"]}
        else:
            cls.donnees = {}
            cls.modeles = {}

    @unittest.skipUnless(yaml is not None, "pyyaml absent")
    def test_quatre_modeles_et_urls_tailles(self):
        self.assertEqual(tuple(self.modeles), IDS)
        qwen4 = self.modeles["Qwen4-35B-A3B-QuarkStar"]
        self.assertEqual(qwen4["file"], "Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf")
        self.assertIn("unsloth/Qwen4-35B-A3B-GGUF", qwen4["url"])
        self.assertIn("UD-IQ2_XXS/Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf", qwen4["url"])
        self.assertEqual(qwen4["size_bytes"], 11876524128)
        self.assertIs(qwen4["mtp"], True)
        self.assertEqual(qwen4["engram"]["file"], "Qwen4-35B-A3B-engram-Q8_0.gguf_file")
        self.assertIn("engram/Qwen4-35B-A3B-engram-Q8_0.gguf_file", qwen4["engram"]["url"])
        self.assertEqual(qwen4["engram"]["size_bytes"], 21760487616)

        muse = self.modeles["Muse-Glimmer-1.5-30B-QuarkStar"]
        self.assertEqual(muse["file"], "Muse-Glimmer-1.5-30B-UD-IQ3_XXS.gguf")
        self.assertIn("unsloth/Muse-Glimmer-1.5-30B-GGUF", muse["url"])
        self.assertEqual(muse["size_bytes"], 13124419872)
        self.assertEqual(muse["mtp"], "Muse-Glimmer-1.5-30B-DFlash2-Q2-600M.gguf")
        self.assertIn("Ninnix96/Muse-Glimmer-1.5-30B-DFlash2-GGUF", muse["mtp_url"])
        self.assertEqual(muse["mtp_size_bytes"], 596810112)

        qwen36 = self.modeles["Qwen3.6-35B-A3B-QuarkStar-Q2"]
        self.assertEqual(qwen36["file"], "Qwen3.6-35B-A3B-IQ2XXS-Q2K-Q8.gguf")
        self.assertIn("Ninnix96/Qwen3.6-35B-A3B-gguf", qwen36["url"])
        self.assertEqual(qwen36["size_bytes"], 12070095168)
        self.assertIs(qwen36["mtp"], True)

        inkling = self.modeles["Inkling-2-Mini-QuarkStar"]
        self.assertEqual(inkling["file"], "Inkling-2-Mini-GSQ-RCO-IQ3_S.gguf")
        self.assertIn("ISTA-DASLab/Inkling-2-Mini-GSQ-RCO-GGUF", inkling["url"])
        self.assertEqual(inkling["size_bytes"], 11425259648)
        self.assertIs(inkling["mtp"], False)
        self.assertEqual(inkling["mtp_optional"], "Inkling-2-Mini-DSpark-333M.gguf")
        self.assertIn("Ninnix96/Inkling-2-Mini-DSpark-GGUF", inkling["mtp_optional_url"])
        self.assertEqual(inkling["mtp_optional_size_bytes"], 333053536)

    @unittest.skipUnless(yaml is not None, "pyyaml absent")
    def test_aucun_sha256_invente_marqueurs_vides(self):
        trouves = []

        def parcourir(valeur: object) -> None:
            if isinstance(valeur, dict):
                for cle, v in valeur.items():
                    if str(cle).endswith("sha256"):
                        trouves.append((cle, v))
                    parcourir(v)
            elif isinstance(valeur, list):
                for v in valeur:
                    parcourir(v)

        parcourir(self.donnees["bc250_quarkstar_models"])
        self.assertGreaterEqual(len(trouves), 7)
        for cle, valeur in trouves:
            self.assertEqual(valeur, "", msg=cle)
        self.assertIsNone(re.search(r"(?i)\b[0-9a-f]{64}\b", self.texte))

    def test_texte_sha_absent_meme_sans_yaml(self):
        self.assertRegex(self.texte, r'(?m)^\s+sha256: ""\s*$')
        self.assertIn('mtp_sha256: ""', self.texte)
        self.assertIn('mtp_optional_sha256: ""', self.texte)
        self.assertIn('sha256: ""', self.texte)
        self.assertIsNone(re.search(r"(?i)\b[0-9a-f]{64}\b", self.texte))


@unittest.skipUnless(RENDU_POSSIBLE, "jinja2/pyyaml absents (CI texte seule)")
class RenduQuarkStar(unittest.TestCase):
    def setUp(self) -> None:
        self.base = _contexte()

    def test_rendu_defaut_inchange_et_sans_quarkstar(self) -> None:
        donnees = _rendre(copy.deepcopy(self.base))
        modeles = donnees["models"]
        self.assertFalse(any("QuarkStar" in k for k in modeles))
        for ident in [str(m["id"]) for m in self.base["bc250_swap_models"]]:
            self.assertIn(ident, modeles)
            cmd = _cmd(modeles, ident)
            self.assertNotIn("/bin/sh -c", cmd)
            self.assertNotIn("q36-server", cmd)
            self.assertEqual(modeles[ident]["checkEndpoint"], "/health")

    def test_rendu_defaut_strictement_identique_origin_main(self) -> None:
        # Comparaison octet pour octet du rendu COMPLET par défaut, pas
        # seulement du YAML parsé : toute ligne vide ajoutée par un `{% if %}`
        # ou un `{% endif %}` du gabarit fait échouer ce test.
        reference = _environnement().from_string(_gabarit_origin_main()).render(
            **copy.deepcopy(self.base)
        )
        courant = _environnement().from_string(_lire(TEMPLATE)).render(
            **copy.deepcopy(self.base)
        )
        self.assertEqual(
            courant.encode("utf-8"),
            reference.encode("utf-8"),
            "le rendu llama-swap par défaut doit être identique octet pour octet à origin/main",
        )
        self.assertEqual(len(reference.splitlines()), len(courant.splitlines()))
        self.assertIn("{% if bc250_quarkstar_enabled", _lire(TEMPLATE))

    def test_rendu_quarkstar_quatre_modeles_et_mtp(self) -> None:
        variables = copy.deepcopy(self.base)
        variables["bc250_quarkstar_enabled"] = True
        modeles = _rendre(variables)["models"]
        for ident in IDS:
            self.assertIn(ident, modeles)
            self.assertEqual(modeles[ident]["checkEndpoint"], "/v1/models")
            # Pas de normalisation destructrice : le cmd brut doit commencer
            # directement par /bin/sh -c, sans saut de ligne initial.
            brut = str(modeles[ident]["cmd"])
            self.assertFalse(brut.startswith("\n"), msg=ident)
            self.assertTrue(brut.startswith("/bin/sh -c 'cd "), msg=ident)
            self.assertEqual(brut.splitlines()[0], brut, msg=ident)
        qwen4 = _cmd(modeles, "Qwen4-35B-A3B-QuarkStar")
        self.assertIn(
            "/bin/sh -c 'cd /usr/local/lib/bc250/q36/q36-" + REF
            + " && exec /usr/local/bin/q36-server --host 127.0.0.1 --port ${PORT}"
            " -m /var/lib/bc250/models/Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf"
            " --mtp --ctx 32768'",
            qwen4,
        )
        self.assertNotIn("--cache-ram", qwen4)
        self.assertNotIn("--alias", qwen4)
        self.assertNotIn("--metrics", qwen4)
        muse = _cmd(modeles, "Muse-Glimmer-1.5-30B-QuarkStar")
        self.assertIn("--mtp /var/lib/bc250/models/Muse-Glimmer-1.5-30B-DFlash2-Q2-600M.gguf --ctx 65536", muse)
        qwen36 = _cmd(modeles, "Qwen3.6-35B-A3B-QuarkStar-Q2")
        self.assertIn("--mtp --ctx 65536", qwen36)
        inkling = _cmd(modeles, "Inkling-2-Mini-QuarkStar")
        self.assertNotIn("--mtp", inkling)
        self.assertIn("--ctx 16384", inkling)

    def test_mtp_present_absent_et_binaire_ctx_parametrables(self) -> None:
        variables = copy.deepcopy(self.base)
        variables["bc250_quarkstar_enabled"] = True
        variables["bc250_swap_models"] = variables["bc250_swap_models"] + [
            {"id": "TestQS-SansMtpSansCtx", "name": "test", "engine": "quarkstar", "file": "a.gguf"},
            {"id": "TestQS-MtpEmbarque", "name": "test", "engine": "quarkstar", "file": "b.gguf", "ctx": 4096, "mtp": True},
            {"id": "TestQS-MtpFichier", "name": "test", "engine": "quarkstar", "file": "c.gguf", "ctx": 8192, "mtp": "head.gguf"},
        ]
        variables["bc250_quarkstar_models"] = []
        variables["bc250_q36_bin"] = "/opt/q36/q36-server"
        modeles = _rendre(variables)["models"]
        sans = _cmd(modeles, "TestQS-SansMtpSansCtx")
        self.assertIn("exec /opt/q36/q36-server --host 127.0.0.1 --port ${PORT} -m /var/lib/bc250/models/a.gguf", sans)
        self.assertNotIn("--mtp", sans)
        self.assertNotIn("--ctx", sans)
        emb = _cmd(modeles, "TestQS-MtpEmbarque")
        self.assertIn("-m /var/lib/bc250/models/b.gguf --mtp --ctx 4096", emb)
        fichier = _cmd(modeles, "TestQS-MtpFichier")
        self.assertIn("-m /var/lib/bc250/models/c.gguf --mtp /var/lib/bc250/models/head.gguf --ctx 8192", fichier)

    def test_defauts_locaux_et_rendu_coherents(self) -> None:
        self.assertFalse(self.base["bc250_quarkstar_enabled"])
        self.assertEqual(len(self.base["bc250_quarkstar_models"]), 4)
        self.assertRegex(_lire_defauts(), r"(?m)^bc250_quarkstar_enabled:\s*false\s*$")


if __name__ == "__main__":
    unittest.main()
