"""Banc comparatif scripts/bench_catalogue.py : plan, rendu et résilience.

Aucun appel réseau, aucun ssh, aucune passerelle touchée : les doublures
remplacent urlopen, subprocess.run, generate, memory et api. Le module est
chargé par chemin (scripts/ n'est pas un paquet), comme test_bench_modele.py.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock

RACINE = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "scripts/bench_catalogue.py"


def _charger():
    spec = importlib.util.spec_from_file_location("bench_catalogue_sous_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


catalogue = _charger()


def _interdit(*_args, **_kwargs):
    raise AssertionError("appel réseau/SSH interdit")


def _timings(prompt_ms, predicted_ms, prompt_n=800, predicted_n=256,
             prompt_per_second=None, predicted_per_second=None):
    if prompt_per_second is None:
        prompt_per_second = round(prompt_n / (prompt_ms / 1000.0), 1)
    if predicted_per_second is None:
        predicted_per_second = round(predicted_n / (predicted_ms / 1000.0), 1)
    return {
        "prompt_n": prompt_n,
        "prompt_ms": prompt_ms,
        "prompt_per_second": prompt_per_second,
        "predicted_n": predicted_n,
        "predicted_ms": predicted_ms,
        "predicted_per_second": predicted_per_second,
    }


def _faux_generate(appels=None):
    def gen(model, messages, max_tokens, **extra):
        if appels is not None:
            appels.append((model, max_tokens, extra))
        if model == "m-ko":
            return {"error": "HTTP 500: CUDA out of memory"}, 0.1
        if model == "m-timeout":
            raise TimeoutError("timed out")
        texte = " ".join(str(m.get("content") or "") for m in messages)
        if "tools" in extra:
            msg = {
                "content": "",
                "tool_calls": [{
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "get_weather",
                        "arguments": json.dumps({"city": "Rennes"}),
                    },
                }],
            }
            return {
                "choices": [{"message": msg, "finish_reason": "tool_calls"}],
                "timings": _timings(150, 900, 20, 50),
            }, 0.4
        if extra.get("response_format"):
            return {
                "choices": [{
                    "message": {"content": '{"ville": "Paris", "pays": "France"}'},
                    "finish_reason": "stop",
                }],
                "timings": _timings(120, 1000, 30, 20),
            }, 0.5
        if len(texte) > 1000:
            return {
                "choices": [{"message": {"content": "Paris."}, "finish_reason": "stop"}],
                "timings": _timings(700, 60, 800, 16, prompt_per_second=1142.9),
            }, 0.3
        if "Fibonacci" in texte:
            return {
                "choices": [{"message": {"content": "def fib(n): ..."}, "finish_reason": "stop"}],
                "timings": _timings(40, 500, 25, 256, predicted_per_second=18.2),
            }, 0.2
        if "quantification" in texte:
            return {
                "choices": [{
                    "message": {"content": "La quantification réduit la précision des poids."},
                    "finish_reason": "stop",
                }],
                "timings": _timings(30, 400, 20, 256, predicted_per_second=25.0),
            }, 0.2
        if "tour Eiffel" in texte:
            return {
                "choices": [{
                    "message": {"content": "La tour Eiffel se trouve dans la ville de Paris, en France."},
                    "finish_reason": "stop",
                }],
                "timings": _timings(100, 500, 25, 12),
            }, 0.2
        if "Rennes" in texte:
            return {
                "choices": [{
                    "message": {"content": "Rennes : 12 °C, ensoleillé."},
                    "finish_reason": "stop",
                }],
                "timings": _timings(50, 100, 15, 20),
            }, 0.1
        return {
            "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
            "timings": _timings(20, 50, 10, 8),
        }, 0.1

    return gen


class TestDryRun(unittest.TestCase):
    def test_dry_run_affiche_le_plan_sans_reseau_ni_ssh(self):
        with (
            mock.patch.object(catalogue.bench.urllib.request, "urlopen", _interdit),
            mock.patch.object(catalogue.bench.subprocess, "run", _interdit),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            code = catalogue.main(
                ["--dry-run", "--models", "gpt-oss-20b-MXFP4,LFM3-1.7B-Q4_K_M"]
            )
        self.assertEqual(code, 0)
        plan = sortie.getvalue()
        self.assertIn("gpt-oss-20b-MXFP4", plan)
        self.assertIn("LFM3-1.7B-Q4_K_M", plan)
        self.assertIn("seed=42", plan)
        self.assertIn("temperature=0", plan)
        self.assertIn("Keep-awake", plan)
        self.assertIn("dry-run", plan.lower())

    def test_dry_run_catalogue_par_defaut_et_skip_embeddings(self):
        with (
            mock.patch.object(catalogue.bench.urllib.request, "urlopen", _interdit),
            mock.patch.object(catalogue.bench.subprocess, "run", _interdit),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            code = catalogue.main(["--dry-run", "--skip-embeddings"])
        self.assertEqual(code, 0)
        plan = sortie.getvalue()
        ligne_modeles = next(l for l in plan.splitlines() if l.startswith("Modèles ("))
        self.assertIn("Modèles (31)", ligne_modeles)
        self.assertIn("Qwen3.5-4B-Q6_K", ligne_modeles)
        self.assertNotIn("Qwen3-Embedding-4B-Q4_K_M", ligne_modeles)
        self.assertNotIn("bge-m3-q8_0", ligne_modeles)
        self.assertIn("Ignorés — embeddings (4)", plan)


class TestResolutionModeles(unittest.TestCase):
    def test_catalogue_du_depot_35_ids_dont_4_embeddings(self):
        args = catalogue.build_parser().parse_args([])
        modeles, ignores = catalogue.resolve_models(args)
        self.assertEqual(len(modeles), 35)
        self.assertEqual(ignores, [])
        self.assertIn("Qwen3.5-4B-Q6_K", modeles)

        args = catalogue.build_parser().parse_args(["--skip-embeddings"])
        modeles, ignores = catalogue.resolve_models(args)
        self.assertEqual(len(modeles), 31)
        self.assertEqual(
            set(ignores),
            {
                "Qwen3-Embedding-4B-Q4_K_M",
                "Qwen3-VL-Embedding-2B-Q4_K_M",
                "EmbeddingGemma-2-Q8_0",
                "bge-m3-q8_0",
            },
        )
        for ident in ignores:
            self.assertNotIn(ident, modeles)

    def test_models_explicites_et_skip_embeddings(self):
        args = catalogue.build_parser().parse_args(
            ["--models", "Qwen3-Embedding-4B-Q4_K_M, gpt-oss-20b-MXFP4", "--skip-embeddings"]
        )
        modeles, ignores = catalogue.resolve_models(args)
        self.assertEqual(modeles, ["gpt-oss-20b-MXFP4"])
        self.assertEqual(ignores, ["Qwen3-Embedding-4B-Q4_K_M"])

    def test_models_file_texte_un_id_par_ligne(self):
        with tempfile.TemporaryDirectory() as tmp:
            chemin = pathlib.Path(tmp) / "ids.txt"
            chemin.write_text(
                "# lot\n\ngpt-oss-20b-MXFP4\nLFM3-1.7B-Q4_K_M\n", encoding="utf-8"
            )
            args = catalogue.build_parser().parse_args(["--models-file", str(chemin)])
            modeles, ignores = catalogue.resolve_models(args)
        self.assertEqual(modeles, ["gpt-oss-20b-MXFP4", "LFM3-1.7B-Q4_K_M"])
        self.assertEqual(ignores, [])

    def test_models_file_swap_yaml(self):
        texte = (
            "bc250_swap_models:\n"
            "  - id: modele-a\n"
            "    ctx: 8192\n"
            "  - id: Qwen3-Embedding-4B-Q4_K_M\n"
            "    jinja: false\n"
            "    extra_args:\n"
            '      - "--embeddings"\n'
            '  - id: "modele-b"\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            chemin = pathlib.Path(tmp) / "25_swap_models.yml"
            chemin.write_text(texte, encoding="utf-8")
            args = catalogue.build_parser().parse_args(["--models-file", str(chemin)])
            modeles, ignores = catalogue.resolve_models(args)
            self.assertEqual(modeles, ["modele-a", "Qwen3-Embedding-4B-Q4_K_M", "modele-b"])
            self.assertEqual(ignores, [])
            args = catalogue.build_parser().parse_args(
                ["--models-file", str(chemin), "--skip-embeddings"]
            )
            modeles, ignores = catalogue.resolve_models(args)
        self.assertEqual(modeles, ["modele-a", "modele-b"])
        self.assertEqual(ignores, ["Qwen3-Embedding-4B-Q4_K_M"])


class TestRenduMarkdown(unittest.TestCase):
    def _records(self):
        return [
            {
                "model": "a", "status": "ok", "decode_prose": 25.04, "decode_code": 18.2,
                "prefill_800": 1142.86, "ttft_ms": 700.0, "mem_avail_min_mib": 10000,
                "gtt_used": 3000, "temp_max_c": 62.0, "sclk_mhz": 1900,
                "qualite": {"fr": True, "json": True, "tool": False},
            },
            {
                "model": "b", "status": "error", "error": "HTTP 500 | CUDA OOM\nsuite",
                "decode_prose": None, "decode_code": None, "prefill_800": None,
                "ttft_ms": None, "mem_avail_min_mib": None, "gtt_used": None,
                "temp_max_c": None, "sclk_mhz": None, "qualite": None,
            },
            {
                "model": "c", "status": "ok", "decode_prose": 30.0, "decode_code": 20.0,
                "prefill_800": 900.0, "ttft_ms": 850.0, "mem_avail_min_mib": 9000,
                "gtt_used": 100, "temp_max_c": None, "sclk_mhz": None,
                "qualite": {"fr": True, "json": False, "tool": True},
            },
        ]

    def test_tableau_contient_colonnes_et_valeurs(self):
        md = catalogue.render_markdown(self._records())
        lignes = md.strip().splitlines()
        self.assertEqual(len(lignes), 5)
        entetes = [c.strip() for c in lignes[0].strip("|").split("|")]
        for colonne in (
            "id", "decode_prose", "decode_code", "prefill_800", "ttft_ms",
            "mem_avail_min_mib", "gtt_used", "temp_max_c", "sclk_mhz", "qualite", "statut",
        ):
            self.assertIn(colonne, entetes)
        for attendu in ("25.0", "18.2", "1142.9", "700.0", "10000", "3000", "62.0", "1900"):
            self.assertIn(attendu, lignes[2])
        self.assertIn("FR:ok JSON:ok tool:ko", lignes[2])
        self.assertIn("n/a", lignes[3])
        self.assertIn("erreur: HTTP 500 \\| CUDA OOM suite", lignes[3])
        self.assertIn("FR:ok JSON:ko tool:ok", lignes[4])
        self.assertTrue(
            all(l.count(" | ") == lignes[0].count(" | ") for l in lignes)
        )

    def test_tri_par_metrique_et_none_en_dernier(self):
        records = self._records()
        tries = catalogue.sort_records(records, "decode_prose")
        self.assertEqual([r["model"] for r in tries], ["c", "a", "b"])
        tries = catalogue.sort_records(records, "id")
        self.assertEqual([r["model"] for r in tries], ["a", "b", "c"])
        self.assertEqual([r["model"] for r in records], ["a", "b", "c"])


class TestCampagneResiliente(unittest.TestCase):
    def test_un_modele_en_erreur_n_interrompt_pas_le_lot_et_keep_awake_est_rendu(self):
        appels_api = []

        def faux_api(path, payload=None, method=None):
            appels_api.append((path, payload))
            if path == "/admin/status":
                return {"state": "loading", "keep_awake": False}
            return {}

        memoires = [
            {"avail_mib": 12000, "gtt_used": 1000,
             "gpu": {"card": "card1", "temp_c": 55.0, "sclk_mhz": 1800}},
            {"avail_mib": 11000, "gtt_used": 2000,
             "gpu": {"card": "card1", "temp_c": 60.0, "sclk_mhz": 1850}},
            {"avail_mib": 10500, "gtt_used": 3000,
             "gpu": {"card": "card1", "temp_c": 62.0, "sclk_mhz": 1900}},
            {"avail_mib": 10000, "gtt_used": 2500,
             "gpu": {"card": "card1", "temp_c": 58.0, "sclk_mhz": 1850}},
            {"avail_mib": 10200, "gtt_used": 1500,
             "gpu": {"card": "card1", "temp_c": 57.0, "sclk_mhz": 1800}},
            {"avail_mib": 9500, "gtt_used": 500,
             "gpu": {"card": "card1", "temp_c": 50.0, "sclk_mhz": 1700}},
            {"avail_mib": 9300, "gtt_used": 800,
             "gpu": {"card": "card1", "temp_c": 52.0, "sclk_mhz": 1750}},
            {"avail_mib": 9100, "gtt_used": 900,
             "gpu": {"card": "card1", "temp_c": 54.0, "sclk_mhz": 1800}},
            {"avail_mib": 9000, "gtt_used": 700,
             "gpu": {"card": "card1", "temp_c": 53.0, "sclk_mhz": 1750}},
            {"avail_mib": 9200, "gtt_used": 600,
             "gpu": {"card": "card1", "temp_c": 51.0, "sclk_mhz": 1700}},
        ]

        def faux_memory():
            if not memoires:
                return None
            return memoires.pop(0)

        appels_generate = []
        with tempfile.TemporaryDirectory() as tmp:
            jsonl = pathlib.Path(tmp) / "campagne.jsonl"
            md = pathlib.Path(tmp) / "campagne.md"
            with (
                mock.patch.object(catalogue.bench, "api", faux_api),
                mock.patch.object(catalogue.bench, "generate", _faux_generate(appels_generate)),
                mock.patch.object(catalogue.bench, "memory", faux_memory),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code = catalogue.main([
                    "--models", "m-ok,m-ko,m-timeout,m-ok2",
                    "--out-jsonl", str(jsonl), "--out-md", str(md),
                ])
            self.assertEqual(code, 0)
            lignes = [
                json.loads(l)
                for l in jsonl.read_text(encoding="utf-8").splitlines()
                if l.strip()
            ]
            table = md.read_text(encoding="utf-8")

        self.assertEqual([r["model"] for r in lignes], ["m-ok", "m-ko", "m-timeout", "m-ok2"])
        self.assertEqual(lignes[0]["status"], "ok")
        self.assertEqual(lignes[0]["decode_prose"], 25.0)
        self.assertEqual(lignes[0]["decode_code"], 18.2)
        self.assertEqual(lignes[0]["prefill_800"], 1142.9)
        self.assertEqual(lignes[0]["ttft_ms"], 700.0)
        self.assertEqual(lignes[0]["mem_avail_min_mib"], 10000)
        self.assertEqual(lignes[0]["gtt_used"], 3000)
        self.assertEqual(lignes[0]["temp_max_c"], 62.0)
        self.assertEqual(lignes[0]["sclk_mhz"], 1900)
        self.assertEqual(lignes[0]["qualite"], {"fr": True, "json": True, "tool": True})
        self.assertEqual(lignes[1]["status"], "error")
        self.assertIn("HTTP 500", lignes[1]["error"])
        self.assertEqual(lignes[2]["status"], "error")
        self.assertIn("timed out", lignes[2]["error"])
        self.assertEqual(lignes[3]["status"], "ok")
        self.assertEqual(lignes[3]["decode_prose"], 25.0)
        self.assertEqual(lignes[3]["mem_avail_min_mib"], 9000)
        self.assertIn("m-ok2", [m for m, _t, _e in appels_generate])

        for colonne in (
            "id", "decode_prose", "decode_code", "prefill_800", "ttft_ms",
            "mem_avail_min_mib", "gtt_used", "temp_max_c", "sclk_mhz", "qualite", "statut",
        ):
            self.assertIn(colonne, table)
        self.assertIn("m-ko", table)
        self.assertIn("HTTP 500", table)
        self.assertIn("m-ok2", table)
        self.assertIn("FR:ok JSON:ok tool:ok", table)

        self.assertEqual(appels_api[0][0], "/admin/status")
        self.assertEqual(appels_api[1], ("/admin/wake", {}))
        self.assertEqual(appels_api[2], ("/admin/keep-awake", {"enabled": True}))
        self.assertEqual(appels_api[-1], ("/admin/keep-awake", {"enabled": False}))
        self.assertEqual(
            sum(1 for p, _ in appels_api if p == "/admin/keep-awake"), 2
        )

    def test_keep_awake_deja_actif_n_est_pas_touche(self):
        appels_api = []

        def faux_api(path, payload=None, method=None):
            appels_api.append((path, payload))
            if path == "/admin/status":
                return {"state": "ready", "keep_awake": True}
            return {}

        with (
            mock.patch.object(catalogue.bench, "api", faux_api),
            mock.patch.object(catalogue.bench, "generate", _faux_generate()),
            mock.patch.object(catalogue.bench, "memory", lambda: None),
        ):
            records = catalogue.run_campaign(["m-ok"])
        self.assertEqual(records[0]["status"], "ok")
        self.assertEqual(appels_api, [("/admin/status", None)])

    def test_keep_awake_est_rendu_en_finally_si_la_campagne_leve(self):
        appels_api = []

        def faux_api(path, payload=None, method=None):
            appels_api.append((path, payload))
            if path == "/admin/status":
                return {"state": "ready", "keep_awake": False}
            return {}

        with self.assertRaises(RuntimeError), catalogue.keep_awake(faux_api):
            raise RuntimeError("boum")
        self.assertEqual(
            appels_api,
            [
                ("/admin/status", None),
                ("/admin/keep-awake", {"enabled": True}),
                ("/admin/keep-awake", {"enabled": False}),
            ],
        )

    def test_keep_awake_rendu_si_l_ecriture_markdown_echoue(self):
        appels_api = []

        def faux_api(path, payload=None, method=None):
            appels_api.append((path, payload))
            if path == "/admin/status":
                return {"state": "ready", "keep_awake": False}
            return {}

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(catalogue, "_ecrire_markdown", side_effect=OSError("disque plein")),
            self.assertRaises(OSError),
        ):
            catalogue.run_campaign(
                ["m-ok"],
                out_md=str(pathlib.Path(tmp) / "x.md"),
                api_fn=faux_api,
                generate_fn=_faux_generate(),
                memory_fn=lambda: None,
            )
        self.assertEqual(appels_api[-1], ("/admin/keep-awake", {"enabled": False}))


class TestGrilleHomogene(unittest.TestCase):
    def _api_inerte(self, appels):
        def faux_api(path, payload=None, method=None):
            appels.append((path, payload))
            if path == "/admin/status":
                return {"state": "ready", "keep_awake": True}
            return {}

        return faux_api

    def test_seed_temperature_et_reasoning_effort_sur_chaque_appel(self):
        appels_api = []
        appels_generate = []
        with mock.patch.object(catalogue.bench, "api", self._api_inerte(appels_api)):
            records = catalogue.run_campaign(
                ["m-ok"],
                reasoning_effort="low",
                generate_fn=_faux_generate(appels_generate),
                memory_fn=lambda: None,
            )
        self.assertEqual(records[0]["status"], "ok")
        self.assertTrue(appels_generate)
        for modele, _max_tokens, extra in appels_generate:
            self.assertEqual(modele, "m-ok")
            self.assertEqual(extra.get("seed"), 42)
            self.assertEqual(extra.get("temperature"), 0)
            self.assertEqual(extra.get("reasoning_effort"), "low")

    def test_sans_reasoning_effort_aucune_cle_ajoutee(self):
        appels_api = []
        appels_generate = []
        with mock.patch.object(catalogue.bench, "api", self._api_inerte(appels_api)):
            records = catalogue.run_campaign(
                ["m-ok"],
                generate_fn=_faux_generate(appels_generate),
                memory_fn=lambda: None,
            )
        self.assertEqual(records[0]["status"], "ok")
        for _modele, _max_tokens, extra in appels_generate:
            self.assertEqual(extra.get("seed"), 42)
            self.assertEqual(extra.get("temperature"), 0)
            self.assertNotIn("reasoning_effort", extra)


def _api_inerte(appels=None):
    def faux_api(path, payload=None, method=None):
        if appels is not None:
            appels.append((path, payload))
        if path == "/admin/status":
            return {"state": "ready", "keep_awake": True}
        return {}

    return faux_api


def _reponse_call(nom, arguments, mode="native", cid="call_1"):
    if mode == "native":
        msg = {
            "content": "",
            "tool_calls": [{
                "id": cid,
                "type": "function",
                "function": {"name": nom, "arguments": json.dumps(arguments)},
            }],
        }
    else:
        msg = {"content": json.dumps({"name": nom, "arguments": arguments})}
    return {"choices": [{"message": msg, "finish_reason": "tool_calls"}]}


def _reponse_texte(texte, timings=None):
    r = {"choices": [{"message": {"content": texte}, "finish_reason": "stop"}]}
    if timings is not None:
        r["timings"] = timings
    return r


class TestProfilStandardInchange(unittest.TestCase):
    def test_profil_par_defaut_et_dry_run_standard_identique(self):
        args = catalogue.build_parser().parse_args([])
        self.assertEqual(args.profile, "standard")
        sorties = []
        for argv in (
            ["--dry-run", "--models", "m-a,m-b"],
            ["--dry-run", "--profile", "standard", "--models", "m-a,m-b"],
        ):
            with (
                mock.patch.object(catalogue.bench.urllib.request, "urlopen", _interdit),
                mock.patch.object(catalogue.bench.subprocess, "run", _interdit),
                contextlib.redirect_stdout(io.StringIO()) as sortie,
            ):
                code = catalogue.main(argv)
            self.assertEqual(code, 0)
            sorties.append(sortie.getvalue())
        self.assertEqual(sorties[0], sorties[1])
        self.assertIn("prefill 800", sorties[0])
        self.assertNotIn("agent-code", sorties[0])

    def test_record_standard_sans_cle_profile_ni_prefills(self):
        with mock.patch.object(catalogue.bench, "api", _api_inerte()):
            rec = catalogue.run_campaign(
                ["m-ok"], generate_fn=_faux_generate(), memory_fn=lambda: None
            )[0]
        self.assertEqual(rec["status"], "ok")
        self.assertNotIn("profile", rec)
        self.assertNotIn("prefills", rec)
        self.assertEqual(rec["prefill_800"], 1142.9)
        md = catalogue.render_markdown([rec])
        self.assertIn("prefill_800", md)
        self.assertNotIn("prefill_8k", md)

    def test_tri_standard_refuse_colonne_agent_code(self):
        with self.assertRaises(ValueError):
            catalogue.sort_records([], "prefill_8k")

    def test_fail_on_error_en_standard_sans_changer_le_defaut(self):
        appels_api = []
        with tempfile.TemporaryDirectory() as tmp:
            jsonl = pathlib.Path(tmp) / "campagne.jsonl"
            with (
                mock.patch.object(catalogue.bench, "api", _api_inerte(appels_api)),
                mock.patch.object(catalogue.bench, "generate", _faux_generate()),
                mock.patch.object(catalogue.bench, "memory", lambda: None),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code_defaut = catalogue.main([
                    "--models", "m-ok,m-ko", "--out-jsonl", str(jsonl),
                ])
                lignes_defaut = [
                    json.loads(l) for l in jsonl.read_text(encoding="utf-8").splitlines() if l.strip()
                ]
            with (
                mock.patch.object(catalogue.bench, "api", _api_inerte(appels_api)),
                mock.patch.object(catalogue.bench, "generate", _faux_generate()),
                mock.patch.object(catalogue.bench, "memory", lambda: None),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code_flag = catalogue.main([
                    "--models", "m-ok,m-ko", "--fail-on-error", "--out-jsonl", str(jsonl),
                ])
                lignes_flag = [
                    json.loads(l) for l in jsonl.read_text(encoding="utf-8").splitlines() if l.strip()
                ]
        self.assertEqual(code_defaut, 0)
        self.assertEqual([r["status"] for r in lignes_defaut], ["ok", "error"])
        self.assertEqual(code_flag, 1)
        self.assertEqual([r["model"] for r in lignes_flag], ["m-ok", "m-ko"])
        self.assertEqual([r["status"] for r in lignes_flag], ["ok", "error"])

    def test_sort_by_agent_refuse_en_profil_standard(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            catalogue.main(["--dry-run", "--models", "m-a", "--sort-by", "prefill_8k"])
        self.assertEqual(ctx.exception.code, 2)


class TestGenerationContexte(unittest.TestCase):
    def test_contexte_deterministe_borne_et_croissant(self):
        c8 = catalogue.build_code_context(8000)
        c16 = catalogue.build_code_context(16000)
        self.assertEqual(c16, catalogue.build_code_context(16000))
        self.assertEqual(c8, catalogue.build_code_context(8000))
        self.assertGreater(len(c16), len(c8))
        est16 = catalogue.estimate_tokens(c16)
        self.assertGreaterEqual(est16, 16000)
        self.assertLess(est16, 16000 + 400)
        est8 = catalogue.estimate_tokens(c8)
        self.assertGreaterEqual(est8, 8000)
        self.assertLess(est8, 8000 + 400)
        self.assertIn("def normaliser_module_0001", c16)
        self.assertIn("Contexte depot synthetique", c16)

    def test_petite_cible_bornee(self):
        texte = catalogue.build_code_context(100)
        self.assertGreaterEqual(len(texte), 400)
        self.assertLess(len(texte), 1500)
        self.assertIn("module_0001", texte)

    def test_cibles_invalides(self):
        for mauvaise in (0, -5, True, "8000", 1.5):
            with self.assertRaises(ValueError):
                catalogue.build_code_context(mauvaise)

    def test_parse_prefill_sizes(self):
        self.assertEqual(catalogue.parse_prefill_sizes("8000,16000"), (8000, 16000))
        self.assertEqual(catalogue.parse_prefill_sizes("300, 300, 600"), (300, 600))
        for mauvaise in ("", "abc", "0", "8000,-1", "999999"):
            with self.assertRaises(ValueError):
                catalogue.parse_prefill_sizes(mauvaise)


class TestValidationOutils(unittest.TestCase):
    def test_appels_valides(self):
        for nom, args in (
            ("read_file", {"path": "pricing.py"}),
            ("read_file", {"path": "pricing.py", "start_line": 1, "end_line": 4}),
            ("edit_file", {"path": "pricing.py", "old_string": "a", "new_string": "b"}),
            ("edit_file", {"path": "p", "old_string": "a", "new_string": "b", "replace_all": True}),
            ("grep", {"pattern": "remise", "max_results": 5}),
            ("run_command", {"command": "python -m pytest -q", "timeout_s": 30}),
            ("list_files", {}),
        ):
            ok, erreur, parsed = catalogue.validate_arguments(nom, args)
            self.assertTrue(ok, (nom, erreur))
            self.assertEqual(parsed, args)

    def test_arguments_en_chaine_json_acceptes(self):
        ok, _err, parsed = catalogue.validate_arguments(
            "edit_file", json.dumps({"path": "p", "old_string": "a", "new_string": "b"})
        )
        self.assertTrue(ok)
        self.assertEqual(parsed["path"], "p")

    def test_champs_requis_manquants(self):
        ok, erreur, _ = catalogue.validate_arguments("edit_file", {"path": "p", "old_string": "a"})
        self.assertFalse(ok)
        self.assertIn("new_string", erreur)
        ok, erreur, _ = catalogue.validate_arguments("read_file", {})
        self.assertFalse(ok)
        self.assertIn("path", erreur)

    def test_champ_parasite_rejete(self):
        ok, erreur, _ = catalogue.validate_arguments(
            "read_file", {"path": "pricing.py", "couleur": "rouge"}
        )
        self.assertFalse(ok)
        self.assertIn("champ parasite", erreur)
        self.assertIn("couleur", erreur)

    def test_types_stricts(self):
        cas = (
            ("read_file", {"path": 3}),
            ("read_file", {"path": "p", "start_line": "1"}),
            ("read_file", {"path": "p", "start_line": True}),
            ("run_command", {"command": 12}),
            ("edit_file", {"path": "p", "old_string": "a", "new_string": "b", "replace_all": "oui"}),
            ("grep", {"pattern": "x", "max_results": 1.5}),
        )
        for nom, args in cas:
            ok, erreur, _ = catalogue.validate_arguments(nom, args)
            self.assertFalse(ok, (nom, args))
            self.assertIn("type invalide", erreur)

    def test_bornes_minimum_maximum(self):
        ok, erreur, _ = catalogue.validate_arguments("read_file", {"path": "p", "start_line": 0})
        self.assertFalse(ok)
        self.assertIn("minimum", erreur)
        ok, erreur, _ = catalogue.validate_arguments("grep", {"pattern": "x", "max_results": 101})
        self.assertFalse(ok)
        self.assertIn("maximum", erreur)

    def test_outil_inconnu_json_invalide_et_non_objet(self):
        ok, erreur, _ = catalogue.validate_arguments("supprimer_tout", {})
        self.assertFalse(ok)
        self.assertIn("outil inconnu", erreur)
        ok, erreur, _ = catalogue.validate_arguments("read_file", "{pas du json")
        self.assertFalse(ok)
        self.assertIn("arguments JSON invalide", erreur)
        ok, erreur, _ = catalogue.validate_arguments("read_file", [1, 2])
        self.assertFalse(ok)
        self.assertIn("objet JSON", erreur)

    def test_validate_tool_call_normalise_openai_et_retourne(self):
        v = catalogue.validate_tool_call({
            "id": "c1", "type": "function",
            "function": {"name": "read_file", "arguments": '{"path": "pricing.py"}'},
        })
        self.assertTrue(v["ok"])
        self.assertEqual(v["arguments"], {"path": "pricing.py"})
        v = catalogue.validate_tool_call({"name": "read_file", "arguments_raw": {"path": "a", "x": 1}})
        self.assertFalse(v["ok"])
        self.assertIn("champ parasite", v["error"])
        self.assertFalse(catalogue.validate_tool_call("texte")["ok"])


class TestExtractionToolCalls(unittest.TestCase):
    def test_tool_calls_natives(self):
        resp = _reponse_call("read_file", {"path": "pricing.py"}, cid="call_42")
        calls, _texte, mode = catalogue.extract_tool_calls(resp)
        self.assertEqual(mode, "native")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "read_file")
        self.assertEqual(calls[0]["id"], "call_42")
        self.assertEqual(calls[0]["arguments_raw"], '{"path": "pricing.py"}')

    def test_json_dans_content(self):
        resp = _reponse_texte(json.dumps({"name": "grep", "arguments": {"pattern": "remise"}}))
        calls, _texte, mode = catalogue.extract_tool_calls(resp)
        self.assertEqual(mode, "content_json")
        self.assertEqual(calls[0]["name"], "grep")
        self.assertEqual(calls[0]["arguments_raw"], {"pattern": "remise"})

    def test_balises_tool_call_qwen(self):
        resp = _reponse_texte(
            '<tool_call>{"name": "list_files", "arguments": {}}</tool_call>'
        )
        calls, texte, mode = catalogue.extract_tool_calls(resp)
        self.assertEqual(mode, "content_json")
        self.assertEqual([c["name"] for c in calls], ["list_files"])
        self.assertEqual(texte.strip(), "")

    def test_bloc_fence_json_tool_calls(self):
        contenu = (
            "Je vais lire le fichier.\n```json\n"
            '{"tool_calls": [{"name": "read_file", "arguments": {"path": "pricing.py"}}]}\n```'
        )
        calls, _texte, mode = catalogue.extract_tool_calls(_reponse_texte(contenu))
        self.assertEqual(mode, "content_json")
        self.assertEqual(calls[0]["name"], "read_file")

    def test_liste_json_et_style_openai_dans_content(self):
        liste = json.dumps([
            {"name": "read_file", "arguments": {"path": "a.py"}},
            {"function": {"name": "grep", "arguments": '{"pattern": "x"}'}},
        ])
        calls, _t, mode = catalogue.extract_tool_calls(_reponse_texte(liste))
        self.assertEqual([c["name"] for c in calls], ["read_file", "grep"])
        self.assertEqual(mode, "content_json")
        seul = _reponse_texte(json.dumps({"name": "read_file", "arguments": {"path": "a"}}))
        self.assertEqual(catalogue.extract_tool_calls(seul)[0][0]["name"], "read_file")

    def test_texte_libre_echoue_proprement(self):
        calls, texte, mode = catalogue.extract_tool_calls(
            _reponse_texte("Voici mon plan : je vais lire le fichier pricing.py.")
        )
        self.assertEqual((calls, mode), ([], "none"))
        self.assertIn("Voici mon plan", texte)

    def test_reponses_malformees_ne_levent_jamais(self):
        for resp in (
            None, {}, {"choices": []}, {"choices": [{"message": None}]},
            {"choices": [{"message": {"content": "{oops"}}]},
            {"choices": [{"message": {"content": "```json\n{invalide\n```"}}]},
            {"choices": [{"message": {"content": "x", "tool_calls": [{"type": "function"}]}}]},
            {"choices": "pas une liste"}, 42, "texte",
        ):
            calls, _texte, mode = catalogue.extract_tool_calls(resp)
            self.assertIsInstance(calls, list)
            self.assertIn(mode, ("none", "native", "content_json"))
        calls, _t, _m = catalogue.extract_tool_calls(
            {"choices": [{"message": {"content": "", "tool_calls": [{"type": "function"}]}}]}
        )
        self.assertEqual(calls, [])


class TestScenarioOutils(unittest.TestCase):
    def test_scenario_complet_natif_et_resultats_simules(self):
        vus = []
        reponses = iter([
            _reponse_call("read_file", {"path": "pricing.py"}, cid="call_r1"),
            _reponse_call(
                "edit_file",
                {
                    "path": "pricing.py",
                    "old_string": "total = sous_total + remise",
                    "new_string": "total = sous_total - remise",
                },
                cid="call_e1",
            ),
            _reponse_texte("La remise est maintenant soustraite dans pricing.py."),
        ])

        def gen(messages, max_tokens, **extra):
            vus.append((json.loads(json.dumps(messages)), extra))
            return next(reponses), 0.1

        out = catalogue.run_tool_scenario(gen)
        self.assertEqual(out["calls_valid"], 2)
        self.assertEqual(out["calls_total"], 2)
        self.assertEqual(out["turns_ok"], 3)
        self.assertEqual(out["turns_total"], 3)
        self.assertEqual(out["turns_ratio"], 1.0)
        self.assertEqual(out["calls_ratio"], 1.0)
        self.assertTrue(out["ok"])
        self.assertEqual(out["reached_turns"], 3)
        self.assertEqual(
            [r["kind"] for r in out["rounds"]],
            ["decouverte", "edition", "final_text"],
        )
        self.assertEqual([r["format"] for r in out["rounds"]], ["native", "native", "none"])

        self.assertEqual(len(vus), 3)
        for _msgs, extra in vus:
            self.assertIn("tools", extra)
            self.assertEqual(len(extra["tools"]), 5)
        msgs2 = vus[1][0]
        self.assertEqual([m["role"] for m in msgs2], ["system", "user", "assistant", "tool"])
        self.assertEqual(msgs2[2]["tool_calls"][0]["function"]["name"], "read_file")
        self.assertEqual(msgs2[2]["tool_calls"][0]["id"], "call_r1")
        self.assertIn("total = sous_total + remise", msgs2[3]["content"])
        self.assertEqual(msgs2[3]["tool_call_id"], "call_r1")
        msgs3 = vus[2][0]
        self.assertEqual(msgs3[-1]["role"], "tool")
        self.assertIn("OK: pricing.py modifie", msgs3[-1]["content"])

    def test_scenario_appels_json_dans_content_et_run_command(self):
        reponses = iter([
            _reponse_texte(json.dumps({"name": "grep", "arguments": {"pattern": "remise"}})),
            _reponse_texte(json.dumps({
                "tool_calls": [{
                    "name": "edit_file",
                    "arguments": {
                        "path": "./pricing.py",
                        "old_string": "total = sous_total + remise",
                        "new_string": "total = sous_total - remise",
                    },
                }]
            })),
            _reponse_call("run_command", {"command": "python -m pytest -q"}),
        ])
        out = catalogue.run_tool_scenario(lambda m, mt, **e: (next(reponses), 0.1))
        self.assertTrue(out["ok"])
        self.assertEqual(out["calls_valid"], 3)
        self.assertEqual(out["turns_ok"], 3)
        self.assertEqual(out["rounds"][2]["kind"], "tool_call")

    def test_scenario_appel_invalide_echoue_proprement(self):
        reponses = iter([
            _reponse_call("read_file", {"path": "pricing.py", "parasite": 1}),
        ])
        out = catalogue.run_tool_scenario(lambda m, mt, **e: (next(reponses), 0.1))
        self.assertFalse(out["ok"])
        self.assertEqual(out["calls_valid"], 0)
        self.assertEqual(out["calls_total"], 1)
        self.assertEqual(out["turns_ok"], 0)
        self.assertEqual(out["reached_turns"], 1)
        self.assertIn("champ parasite", out["rounds"][0]["calls"][0]["error"])

    def test_scenario_texte_libre_echoue_proprement(self):
        out = catalogue.run_tool_scenario(
            lambda m, mt, **e: (_reponse_texte("Je vais lire pricing.py."), 0.1)
        )
        self.assertFalse(out["ok"])
        self.assertEqual(out["calls_total"], 0)
        self.assertEqual(out["turns_ok"], 0)
        self.assertEqual(out["reached_turns"], 1)
        self.assertEqual(out["rounds"][0]["format"], "none")
        self.assertIn("Je vais lire", out["rounds"][0]["text_head"])

    def test_scenario_edition_applicable_mais_fausse_casse_la_chaine(self):
        # old_string existe et le remplacement s'applique, mais le résultat
        # est faux : (100 + 10) * 2 * 1.2 = 264 au lieu de 108. Le tour 2 doit
        # échouer (vérification par exécution réelle), la chaîne est coupée.
        reponses = iter([
            _reponse_call("read_file", {"path": "pricing.py"}),
            _reponse_call(
                "edit_file",
                {
                    "path": "pricing.py",
                    "old_string": "total = sous_total + remise",
                    "new_string": "total = (sous_total + remise) * 2",
                },
            ),
            _reponse_texte("Corrigé, les tests passent."),
        ])
        out = catalogue.run_tool_scenario(lambda m, mt, **e: (next(reponses), 0.1))
        self.assertFalse(out["ok"])
        self.assertEqual(out["calls_valid"], 2)
        self.assertEqual(out["calls_total"], 2)
        self.assertEqual(out["turns_ok"], 1)
        self.assertEqual(out["turns_total"], 3)
        self.assertEqual(out["reached_turns"], 2)
        self.assertTrue(out["rounds"][1]["calls"][0]["ok"])
        self.assertFalse(out["rounds"][1]["turn_ok"])

    def test_scenario_edition_inapplicable_casse_la_chaine(self):
        reponses = iter([
            _reponse_call("read_file", {"path": "pricing.py"}),
            _reponse_call(
                "edit_file",
                {"path": "pricing.py", "old_string": "absent du fichier", "new_string": "x"},
            ),
        ])
        out = catalogue.run_tool_scenario(lambda m, mt, **e: (next(reponses), 0.1))
        self.assertFalse(out["ok"])
        self.assertEqual(out["calls_valid"], 2)
        self.assertEqual(out["calls_total"], 2)
        self.assertEqual(out["turns_ok"], 1)
        self.assertEqual(out["turns_total"], 3)
        self.assertEqual(out["reached_turns"], 2)
        self.assertFalse(out["rounds"][1]["turn_ok"])

    def test_simulation_outils_bornee_et_deterministe(self):
        etat = catalogue._etat_scenario()
        self.assertEqual(
            catalogue.simulate_tool_result("list_files", {}, etat),
            "README.md\npricing.py\ntest_pricing.py",
        )
        lu = catalogue.simulate_tool_result("read_file", {"path": "pricing.py", "start_line": 3, "end_line": 3}, etat)
        self.assertEqual(lu, "    total = sous_total + remise")
        self.assertIn("pricing.py:3", catalogue.simulate_tool_result("grep", {"pattern": "remise"}, etat))
        self.assertEqual(catalogue.simulate_tool_result("grep", {"pattern": "zzz_introuvable"}, etat), "aucune correspondance")
        self.assertIn("regex invalide", catalogue.simulate_tool_result("grep", {"pattern": "("}, etat))
        self.assertIn("introuvable", catalogue.simulate_tool_result("read_file", {"path": "/etc/passwd"}, etat))
        self.assertIn("2 failed", catalogue.simulate_tool_result("run_command", {"command": "pytest -q"}, etat))
        edition = catalogue.simulate_tool_result(
            "edit_file",
            {"path": "pricing.py", "old_string": "sous_total + remise", "new_string": "sous_total - remise"},
            etat,
        )
        self.assertIn("OK", edition)
        self.assertTrue(etat["modified"])
        self.assertTrue(etat["correct"])
        self.assertIn("3 passed", catalogue.simulate_tool_result("run_command", {"command": "pytest -q"}, etat))
        self.assertLess(len(catalogue.simulate_tool_result("run_command", {"command": "x" * 500}, etat)), 300)
        # Édition fausse mais applicable : modified=True, correct=False, les
        # tests simulés doivent échouer malgré l'édition appliquée.
        etat_faux = catalogue._etat_scenario()
        resultat = catalogue.simulate_tool_result(
            "edit_file",
            {
                "path": "pricing.py",
                "old_string": "total = sous_total + remise",
                "new_string": "total = (sous_total + remise) * 2",
            },
            etat_faux,
        )
        self.assertIn("OK", resultat)
        self.assertTrue(etat_faux["modified"])
        self.assertFalse(etat_faux["correct"])
        self.assertIn(
            "2 failed, 1 passed",
            catalogue.simulate_tool_result("run_command", {"command": "pytest -q"}, etat_faux),
        )


class TestExtractionPatch(unittest.TestCase):
    def setUp(self):
        self.task = catalogue.PATCH_TASKS[0]
        self.buggy = self.task["buggy_code"]
        self.fixed = catalogue._corrige_code(self.task)

    def test_bloc_python_unique_fichier_complet(self):
        code, forme, erreur = catalogue.extract_patch(
            "Voici la correction :\n```python\n" + self.fixed + "```\n", self.buggy
        )
        self.assertIsNone(erreur)
        self.assertEqual(forme, "fenced_full_file")
        self.assertEqual(code.strip(), self.fixed.strip())

    def test_json_old_new(self):
        payload = json.dumps({
            "old_string": "    return min(lo, max(x, hi))\n",
            "new_string": "    return max(lo, min(x, hi))\n",
        })
        code, forme, erreur = catalogue.extract_patch(payload, self.buggy)
        self.assertIsNone(erreur)
        self.assertEqual(forme, "json_search_replace")
        self.assertEqual(code, self.fixed)

    def test_json_code_complet(self):
        code, forme, erreur = catalogue.extract_patch(
            "```json\n" + json.dumps({"code": self.fixed}) + "\n```", self.buggy
        )
        self.assertIsNone(erreur)
        self.assertEqual(forme, "json_full_file")
        self.assertEqual(code, self.fixed)

    def test_deux_blocs_ancien_nouveau(self):
        ancien = "    return min(lo, max(x, hi))\n"
        nouveau = "    return max(lo, min(x, hi))\n"
        texte = "```python\n" + ancien + "```\n```python\n" + nouveau + "```\n"
        code, forme, erreur = catalogue.extract_patch(texte, self.buggy)
        self.assertIsNone(erreur)
        self.assertEqual(forme, "fenced_search_replace")
        self.assertEqual(code, self.fixed)

    def test_texte_python_sans_fence(self):
        code, forme, erreur = catalogue.extract_patch(self.fixed, self.buggy)
        self.assertIsNone(erreur)
        self.assertEqual(forme, "plain_full_file")
        self.assertEqual(code.strip(), self.fixed.strip())

    def test_texte_libre_et_vide_refuses(self):
        self.assertEqual(
            catalogue.extract_patch("Désolé, je ne peux pas répondre.", self.buggy),
            (None, None, "aucun code extrait"),
        )
        self.assertEqual(catalogue.extract_patch("", self.buggy), (None, None, "reponse vide"))
        self.assertEqual(catalogue.extract_patch(None, self.buggy), (None, None, "reponse vide"))

    def test_json_old_absent_signale(self):
        payload = json.dumps({"old_string": "absent", "new_string": "x"})
        code, forme, erreur = catalogue.extract_patch(payload, self.buggy)
        self.assertIsNone(code)
        self.assertIsNone(forme)
        self.assertIn("absent", erreur)

    def test_json_incomplet_bascule_sur_bloc(self):
        texte = '{"old": "incomplet"}\n```python\n' + self.fixed + "```"
        _code, forme, erreur = catalogue.extract_patch(texte, self.buggy)
        self.assertIsNone(erreur)
        self.assertEqual(forme, "fenced_full_file")


class TestExecutionPatch(unittest.TestCase):
    def test_reference_corrigee_passe_les_trois_taches(self):
        self.assertEqual(len(catalogue.PATCH_TASKS), 3)
        for task in catalogue.PATCH_TASKS:
            fixed = catalogue._corrige_code(task)
            self.assertNotEqual(fixed, task["buggy_code"], task["id"])
            res = catalogue.evaluate_patch_task(task, "```python\n" + fixed + "```")
            self.assertTrue(res["passed"], (task["id"], res))
            self.assertEqual(res["form"], "fenced_full_file")

    def test_code_buggue_echoue(self):
        for task in catalogue.PATCH_TASKS:
            res = catalogue.evaluate_patch_task(
                task, "```python\n" + task["buggy_code"] + "```", timeout_s=2
            )
            self.assertFalse(res["passed"], task["id"])
            self.assertTrue(res["reason"])

    def test_texte_libre_echoue_sans_execution(self):
        res = catalogue.evaluate_patch_task(catalogue.PATCH_TASKS[0], "Je ne sais pas.")
        self.assertFalse(res["passed"])
        self.assertEqual(res["reason"], "aucun code extrait")

    def test_syntaxe_invalide_echoue_proprement(self):
        res = catalogue.evaluate_patch_task(
            catalogue.PATCH_TASKS[0], "```python\ndef clamp(:\n    pass\n```"
        )
        self.assertFalse(res["passed"])
        self.assertTrue(res["reason"].startswith("syntaxe:"))

    def test_timeout_par_tache_borne(self):
        import time

        debut = time.monotonic()
        res = catalogue.evaluate_patch_task(
            catalogue.PATCH_TASKS[0], "```python\nwhile True:\n    pass\n```", timeout_s=0.4
        )
        ecoule = time.monotonic() - debut
        self.assertFalse(res["passed"])
        self.assertEqual(res["reason"], "timeout 0.4s")
        self.assertLess(ecoule, 5.0)

    def test_marqueur_stdout_et_sortie_propre_ne_suffisent_pas(self):
        task = catalogue.PATCH_TASKS[0]
        for candidat in (
            "import sys\nprint('PATCH_OK')\nsys.exit(0)\n",
            "import os\nprint('PATCH_OK')\nos._exit(0)\n",
            "print('PATCH_OK')\n",
            "import sys\nprint('PATCH_OK')\ndef clamp(x, lo, hi):\n    return x\nsys.exit(0)\n",
            # Ancien nom de fichier fixe historique : forgeable avant le nom aléatoire.
            "open('_resultat_harnais.txt', 'w').write('OK')\nimport os\nos._exit(0)\n",
            (
                "open('_resultat_harnais.txt', 'w').write('OK')\n"
                "import sys\nprint('PATCH_OK')\nsys.exit(0)\n"
            ),
            # Le candidat ne doit pas retrouver la variable de résultat dans l'environnement.
            (
                "import os, sys\nassert os.environ.pop('BC250_BENCH_RESULTAT', None) is None\n"
                "print('PATCH_OK')\nsys.exit(0)\n"
            ),
        ):
            res = catalogue.evaluate_patch_task(
                task, "```python\n" + candidat + "```", timeout_s=2
            )
            self.assertFalse(res["passed"], (candidat, res))
            self.assertTrue(res["reason"], (candidat, res))

    def test_execution_dans_bac_temporaire_hors_depot(self):
        task = catalogue.PATCH_TASKS[0]
        marqueur = "preuve_bac_a417.txt"
        chemin_depot = RACINE / marqueur
        candidat = f"open({marqueur!r}, 'w').write('x')\n" + catalogue._corrige_code(task)
        if chemin_depot.exists():
            chemin_depot.unlink()
        res = catalogue.evaluate_patch_task(task, "```python\n" + candidat + "```", timeout_s=2)
        self.assertTrue(res["passed"], res)
        self.assertFalse(chemin_depot.exists())

    def test_suite_patche_mixte_scoree(self):
        t1, t2 = catalogue.PATCH_TASKS[0], catalogue.PATCH_TASKS[1]

        def gen(messages, max_tokens, **extra):
            prompt = messages[-1]["content"]
            if t1["buggy_code"].splitlines()[0] in prompt:
                return _reponse_texte("```python\n" + catalogue._corrige_code(t1) + "```"), 0.1
            return _reponse_texte("Je ne sais pas corriger ce bug."), 0.1

        out = catalogue.run_patch_suite(gen, tasks=(t1, t2), timeout_s=2)
        self.assertEqual(out["passed"], 1)
        self.assertEqual(out["total"], 2)
        self.assertEqual(out["ratio"], 0.5)
        self.assertFalse(out["ok"])
        self.assertEqual([t["passed"] for t in out["tasks"]], [True, False])

    def test_suite_patche_reponse_malformee_sans_crash(self):
        for reponse in (None, {}, {"choices": []}, {"choices": [{"message": None}]}):
            out = catalogue.run_patch_suite(
                lambda m, mt, _reponse=reponse, **e: (_reponse, 0.1),
                tasks=(catalogue.PATCH_TASKS[0],), timeout_s=1,
            )
            self.assertEqual(out["passed"], 0)
            self.assertEqual(out["total"], 1)


class TestPrefillMetrics(unittest.TestCase):
    def test_sans_cache_expose_ratio_zero_explicite(self):
        m = catalogue.prefill_metrics({
            "timings": {
                "prompt_n": 8000, "prompt_ms": 6666.6, "prompt_per_second": 1200.0,
                "predicted_n": 8, "predicted_ms": 100.0, "predicted_per_second": 80.0,
            }
        })
        self.assertEqual(m["cache_n"], None)
        self.assertEqual(m["cache_reuse_ratio"], 0.0)
        self.assertEqual(m["cache_reuse_source"], "absent")
        self.assertEqual(m["prompt_tokens_total"], 8000)
        self.assertEqual(m["prefill_tok_s"], 1200.0)
        self.assertEqual(m["ttft_ms"], 6666.6)

    def test_cache_n_timings_avec_usage(self):
        m = catalogue.prefill_metrics({
            "timings": {"prompt_n": 4000, "prompt_ms": 500.0, "cache_n": 4000},
            "usage": {"prompt_tokens": 8000, "completion_tokens": 8},
        })
        self.assertEqual(m["cache_n"], 4000)
        self.assertEqual(m["prompt_tokens_total"], 8000)
        self.assertEqual(m["cache_reuse_ratio"], 0.5)
        self.assertEqual(m["cache_reuse_source"], "timings.cache_n")

    def test_cache_n_timings_sans_usage_somme_prompt_n(self):
        m = catalogue.prefill_metrics({
            "timings": {"prompt_n": 2000, "prompt_ms": 100.0, "cache_n": 6000},
        })
        self.assertEqual(m["prompt_tokens_total"], 8000)
        self.assertEqual(m["cache_reuse_ratio"], 0.75)

    def test_usage_prompt_tokens_details_cached(self):
        m = catalogue.prefill_metrics({
            "timings": {"prompt_n": 4000, "prompt_ms": 200.0},
            "usage": {
                "prompt_tokens": 16000,
                "prompt_tokens_details": {"cached_tokens": 12000},
            },
        })
        self.assertEqual(m["cache_n"], 12000)
        self.assertEqual(m["cache_reuse_ratio"], 0.75)
        self.assertEqual(m["cache_reuse_source"], "usage.prompt_tokens_details.cached_tokens")

    def test_reponses_bizarres_sans_crash(self):
        for resp in (None, {}, [], {"timings": "x"}, {"timings": {"prompt_n": "beaucoup"}}):
            m = catalogue.prefill_metrics(resp)
            self.assertEqual(m["cache_reuse_ratio"], 0.0)
            self.assertEqual(m["cache_reuse_source"], "absent")
            self.assertIsNone(m["prefill_tok_s"])

    def test_cache_n_sans_total_reste_zero(self):
        m = catalogue.prefill_metrics({"timings": {"cache_n": 123}})
        self.assertEqual(m["cache_n"], 123)
        self.assertEqual(m["cache_reuse_ratio"], 0.0)
        self.assertIn("total prompt inconnu", m["cache_reuse_source"])
        self.assertFalse(m["cache_reuse_incoherent"])

    def test_cache_n_negatif_refuse_et_signale(self):
        m = catalogue.prefill_metrics({
            "timings": {"cache_n": -5, "prompt_n": 1000, "prompt_ms": 10.0},
        })
        self.assertIsNone(m["cache_n"])
        self.assertEqual(m["cache_n_raw"], -5)
        self.assertEqual(m["cache_reuse_ratio"], 0.0)
        self.assertTrue(m["cache_reuse_incoherent"])
        self.assertIn("timings.cache_n_invalide", m["cache_reuse_source"])
        self.assertIn("negatif", m["cache_reuse_source"])
        m2 = catalogue.prefill_metrics({
            "timings": {"prompt_n": 1000},
            "usage": {"prompt_tokens": 1000, "prompt_tokens_details": {"cached_tokens": -1}},
        })
        self.assertIsNone(m2["cache_n"])
        self.assertEqual(m2["cache_reuse_ratio"], 0.0)
        self.assertTrue(m2["cache_reuse_incoherent"])
        self.assertIn("cached_tokens_invalide", m2["cache_reuse_source"])

    def test_cache_n_superieur_au_total_borne_a_un_et_signale(self):
        m = catalogue.prefill_metrics({
            "timings": {"cache_n": 5000, "prompt_n": 4000, "prompt_ms": 10.0},
            "usage": {"prompt_tokens": 1000},
        })
        self.assertEqual(m["cache_n"], 5000)
        self.assertEqual(m["cache_n_raw"], 5000)
        self.assertEqual(m["cache_reuse_ratio"], 1.0)
        self.assertTrue(m["cache_reuse_incoherent"])
        self.assertEqual(
            m["cache_reuse_source"], "timings.cache_n_incoherent (cache_n > total)"
        )
        # Cas cohérent voisin : prompt_n + cache_n sert de total si usage absent.
        ok = catalogue.prefill_metrics({
            "timings": {"cache_n": 5000, "prompt_n": 5000, "prompt_ms": 10.0},
        })
        self.assertEqual(ok["cache_reuse_ratio"], 0.5)
        self.assertFalse(ok["cache_reuse_incoherent"])
        # Total nul (usage.prompt_tokens=0) avec cache_n > 0 : plafonné et signalé.
        zero = catalogue.prefill_metrics({
            "timings": {"cache_n": 10, "prompt_n": 0, "prompt_ms": 1.0},
            "usage": {"prompt_tokens": 0},
        })
        self.assertEqual(zero["cache_reuse_ratio"], 1.0)
        self.assertTrue(zero["cache_reuse_incoherent"])
        # Total nul sans cache réutilisé : 0.0 cohérent, pas d'incohérence.
        vide = catalogue.prefill_metrics({
            "timings": {"cache_n": 0, "prompt_n": 0, "prompt_ms": 1.0},
        })
        self.assertEqual(vide["cache_reuse_ratio"], 0.0)
        self.assertFalse(vide["cache_reuse_incoherent"])
        m2 = catalogue.prefill_metrics({
            "timings": {"prompt_n": 100},
            "usage": {
                "prompt_tokens": 1000,
                "prompt_tokens_details": {"cached_tokens": 2000},
            },
        })
        self.assertEqual(m2["cache_reuse_ratio"], 1.0)
        self.assertTrue(m2["cache_reuse_incoherent"])
        self.assertIn("cached_tokens_incoherent", m2["cache_reuse_source"])

    def test_ratio_cache_toujours_dans_zero_un(self):
        for timings, usage in (
            ({"cache_n": -10, "prompt_n": 100}, None),
            ({"cache_n": 10 ** 9, "prompt_n": 1}, {"prompt_tokens": 10}),
            ({"cache_n": 5000, "prompt_n": 4000}, {"prompt_tokens": 1000}),
            ({"cache_n": 5000, "prompt_n": 0}, None),
            ({"cache_n": 3, "prompt_n": -50}, None),
            ({"cache_n": 999}, {"prompt_tokens_details": {"cached_tokens": 5}}),
        ):
            rep = {"timings": timings}
            if usage is not None:
                rep["usage"] = usage
            m = catalogue.prefill_metrics(rep)
            self.assertGreaterEqual(m["cache_reuse_ratio"], 0.0, rep)
            self.assertLessEqual(m["cache_reuse_ratio"], 1.0, rep)


class _FakeAgentBackend:
    """Fake backend déterministe pour le profil agent-code (aucun réseau)."""

    def __init__(self):
        self.appels = []
        self._vus_contexte = {}

    def __call__(self, model, messages, max_tokens, **extra):
        self.appels.append((model, max_tokens, dict(extra), json.loads(json.dumps(messages))))
        if model == "m-ko":
            return {"error": "HTTP 500: OOM"}, 0.1
        dernier = str(messages[-1].get("content") or "")
        if "tools" in extra:
            nb_outils = sum(1 for m in messages if m.get("role") == "tool")
            if nb_outils == 0:
                return _reponse_call("read_file", {"path": "pricing.py"}, cid="call_r1"), 0.2
            if nb_outils == 1:
                return _reponse_call(
                    "edit_file",
                    {
                        "path": "pricing.py",
                        "old_string": "total = sous_total + remise",
                        "new_string": "total = sous_total - remise",
                    },
                    cid="call_e1",
                ), 0.2
            return _reponse_texte("La remise est soustraite dans pricing.py."), 0.2
        if "Corrige le bug" in dernier:
            for task in catalogue.PATCH_TASKS:
                if task["buggy_code"].splitlines()[0] in dernier:
                    if model == "m-patch-ko":
                        return _reponse_texte("Je ne sais pas corriger."), 0.2
                    return _reponse_texte(
                        "```python\n" + catalogue._corrige_code(task) + "```"
                    ), 0.2
        if "Fibonacci" in dernier:
            return _reponse_texte(
                "def fib(n): ...",
                _timings(40, 500, 25, 256, predicted_per_second=18.2),
            ), 0.2
        if "quantification" in dernier:
            return _reponse_texte(
                "La quantification réduit la précision des poids.",
                _timings(30, 400, 20, 256, predicted_per_second=25.0),
            ), 0.2
        if "Contexte depot synthetique" in dernier:
            est = catalogue.estimate_tokens(dernier)
            vus = self._vus_contexte.get(dernier, 0) + 1
            self._vus_contexte[dernier] = vus
            if vus == 1:
                timings = {
                    "prompt_n": est,
                    "prompt_ms": round(est / 1200.0 * 1000.0, 1),
                    "prompt_per_second": 1200.0,
                    "predicted_n": 8,
                    "predicted_ms": 100.0,
                    "predicted_per_second": 80.0,
                }
                return _reponse_texte("Le module de facturation est pricing.py.", timings), 1.2
            # Ratio dépendant de la taille pour discriminer la cible de tête :
            # petites cibles (~25 %) vs grandes cibles (~50 %).
            cache = est // 4 if est < 500 else est // 2
            timings = {
                "prompt_n": est - cache,
                "cache_n": cache,
                "prompt_ms": 100.0,
                "prompt_per_second": 1200.0,
                "predicted_n": 8,
                "predicted_ms": 100.0,
                "predicted_per_second": 80.0,
            }
            reponse = _reponse_texte("Le module de facturation est pricing.py.", timings)
            reponse["usage"] = {"prompt_tokens": est, "completion_tokens": 8, "total_tokens": est + 8}
            return reponse, 0.3
        return _reponse_texte("OK", _timings(20, 50, 10, 8)), 0.1


class _MemoireSequence:
    def __init__(self):
        self.appels = 0
        self.valeurs = [
            {"avail_mib": 12000, "gtt_used": 1000,
             "gpu": {"card": "card1", "temp_c": 58.0, "sclk_mhz": 1800}},
            {"avail_mib": 10000, "gtt_used": 3000,
             "gpu": {"card": "card1", "temp_c": 62.0, "sclk_mhz": 1900}},
            {"avail_mib": 10500, "gtt_used": 2000,
             "gpu": {"card": "card1", "temp_c": 59.0, "sclk_mhz": 1850}},
        ]

    def __call__(self):
        val = self.valeurs[min(self.appels, len(self.valeurs) - 1)]
        self.appels += 1
        return val


class TestProfilAgentCodeCampagne(unittest.TestCase):
    def test_campagne_complete_sur_fake_backend(self):
        fake = _FakeAgentBackend()
        rec = catalogue.run_campaign(
            ["m-agent"],
            generate_fn=fake,
            memory_fn=_MemoireSequence(),
            api_fn=_api_inerte(),
            profile="agent-code",
        )[0]
        self.assertEqual(rec["status"], "ok")
        self.assertEqual(rec["profile"], "agent-code")
        self.assertEqual(rec["params"]["prefill_targets"], [8000, 16000])
        self.assertEqual(rec["decode_prose"], 25.0)
        self.assertEqual(rec["decode_code"], 18.2)
        self.assertEqual(rec["prefill_8k"], 1200.0)
        self.assertEqual(rec["prefill_16k"], 1200.0)
        self.assertIsNotNone(rec["ttft_8k_ms"])
        self.assertIsNotNone(rec["ttft_16k_ms"])
        self.assertGreater(rec["ttft_16k_ms"], rec["ttft_8k_ms"])
        self.assertEqual(sorted(rec["prefills"]), ["16k", "8k"])
        huit = rec["prefills"]["8k"]
        self.assertEqual(huit["target_tokens"], 8000)
        self.assertEqual(huit["cold"]["cache_reuse_ratio"], 0.0)
        self.assertEqual(huit["cold"]["cache_reuse_source"], "absent")
        self.assertEqual(huit["second"]["cache_reuse_source"], "timings.cache_n")
        self.assertAlmostEqual(huit["second"]["cache_reuse_ratio"], 0.5, places=2)
        self.assertGreater(huit["second"]["ttft_speedup"], 1.0)
        self.assertAlmostEqual(rec["cache_reuse_8k"], 0.5, places=2)
        self.assertAlmostEqual(rec["cache_reuse_16k"], 0.5, places=2)
        self.assertAlmostEqual(rec["cache_reuse"], 0.5, places=2)
        self.assertEqual(rec["cache_reuse_source"], "timings.cache_n")
        # Chaque préfixe long a été envoyé deux fois à l'identique.
        contextes = [
            msgs[-1]["content"] for _m, _mt, extra, msgs in fake.appels
            if "tools" not in extra and "Contexte depot synthetique" in str(msgs[-1].get("content"))
        ]
        self.assertEqual(len(contextes), 4)
        self.assertEqual(contextes[0], contextes[1])
        self.assertEqual(contextes[2], contextes[3])
        self.assertNotEqual(contextes[0], contextes[2])
        # Outils multi-tours
        self.assertEqual(rec["tool_calls_valid"], 2)
        self.assertEqual(rec["tool_calls_total"], 2)
        self.assertEqual(rec["tool_turns_ok"], 3)
        self.assertEqual(rec["tool_turns_total"], 3)
        self.assertEqual(rec["tool_ratio"], 1.0)
        self.assertEqual(rec["tool_turns_ratio"], 1.0)
        self.assertTrue(rec["tool"]["ok"])
        # Patches exécutés en bac temporaire
        self.assertEqual(rec["patch_passed"], 3)
        self.assertEqual(rec["patch_total"], 3)
        self.assertEqual(rec["patch_ratio"], 1.0)
        self.assertTrue(rec["patch"]["ok"])
        self.assertEqual(
            [t["id"] for t in rec["patch"]["tasks"]],
            ["clamp_bornes", "moyenne_ponderee", "index_premiere_occurrence"],
        )
        # Sonde mémoire/GPU réutilisée
        self.assertEqual(rec["mem_avail_min_mib"], 10000)
        self.assertEqual(rec["gtt_used"], 3000)
        self.assertEqual(rec["temp_max_c"], 62.0)
        self.assertEqual(rec["sclk_mhz"], 1900)

    def test_toutes_les_requetes_agent_portent_seed_temperature_effort(self):
        fake = _FakeAgentBackend()
        rec = catalogue.run_campaign(
            ["m-agent"],
            generate_fn=fake,
            memory_fn=_MemoireSequence(),
            api_fn=_api_inerte(),
            profile="agent-code",
            reasoning_effort="low",
            prefill_targets=(200,),
            patch_timeout_s=2,
        )[0]
        self.assertEqual(rec["status"], "ok")
        self.assertEqual(rec["params"]["reasoning_effort"], "low")
        self.assertTrue(fake.appels)
        for _modele, _max_tokens, extra, _msgs in fake.appels:
            self.assertEqual(extra.get("seed"), 42)
            self.assertEqual(extra.get("temperature"), 0)
            self.assertEqual(extra.get("reasoning_effort"), "low")
        fake2 = _FakeAgentBackend()
        catalogue.run_campaign(
            ["m-agent"],
            generate_fn=fake2,
            memory_fn=_MemoireSequence(),
            api_fn=_api_inerte(),
            profile="agent-code",
            prefill_targets=(200,),
            patch_timeout_s=2,
        )
        for _modele, _max_tokens, extra, _msgs in fake2.appels:
            self.assertNotIn("reasoning_effort", extra)

    def test_tailles_prefill_configurables_et_bornees(self):
        fake = _FakeAgentBackend()
        rec = catalogue.run_campaign(
            ["m-agent"],
            generate_fn=fake,
            memory_fn=_MemoireSequence(),
            api_fn=_api_inerte(),
            profile="agent-code",
            prefill_targets=(300, 600),
            patch_timeout_s=2,
        )[0]
        self.assertEqual(rec["status"], "ok")
        self.assertEqual(rec["params"]["prefill_targets"], [300, 600])
        self.assertEqual(sorted(rec["prefills"]), ["300", "600"])
        self.assertIn("prefill_300", rec)
        self.assertIn("ttft_600_ms", rec)
        self.assertNotIn("prefill_8k", rec)
        self.assertNotIn("cache_reuse_16k", rec)
        self.assertIsNone(rec.get("cache_reuse_16k", None))
        self.assertEqual(rec["cache_reuse_target_tokens"], 600)
        self.assertEqual(rec["cache_reuse"], rec["cache_reuse_600"])
        longueurs = [
            len(msgs[-1]["content"]) for _m, _mt, extra, msgs in fake.appels
            if "tools" not in extra and "Contexte depot synthetique" in str(msgs[-1].get("content"))
        ]
        self.assertEqual(len(longueurs), 4)
        self.assertLess(max(longueurs), 3000)

    def test_cache_reuse_top_level_plus_grande_cible_quel_que_soit_ordre(self):
        fake = _FakeAgentBackend()
        rec = catalogue.run_campaign(
            ["m-agent"],
            generate_fn=fake,
            memory_fn=_MemoireSequence(),
            api_fn=_api_inerte(),
            profile="agent-code",
            prefill_targets=(600, 300),
            patch_timeout_s=2,
        )[0]
        self.assertEqual(rec["status"], "ok")
        # L'ordre d'exécution demandé est conservé...
        self.assertEqual(rec["params"]["prefill_targets"], [600, 300])
        self.assertEqual(list(rec["prefills"]), ["600", "300"])
        # ... mais le champ de tête désigne la plus grande cible (600), pas la dernière (300).
        self.assertGreater(rec["cache_reuse_600"], rec["cache_reuse_300"])
        self.assertEqual(rec["cache_reuse"], rec["cache_reuse_600"])
        self.assertNotEqual(rec["cache_reuse"], rec["cache_reuse_300"])
        self.assertEqual(rec["cache_reuse_target_tokens"], 600)
        self.assertEqual(rec["cache_reuse_source"], "timings.cache_n")
        self.assertFalse(rec["cache_reuse_incoherent"])

    def test_colonnes_agent_derivees_des_cibles(self):
        self.assertEqual(catalogue.colonnes_agent(), catalogue.TABLE_COLONNES_AGENT)
        self.assertEqual(catalogue.colonnes_agent((8000, 16000)), catalogue.TABLE_COLONNES_AGENT)
        cibles = catalogue.colonnes_agent((300, 600))
        self.assertEqual(
            cibles[:8],
            (
                "id", "decode_prose", "decode_code", "prefill_300", "ttft_300_ms",
                "prefill_600", "ttft_600_ms", "cache_reuse",
            ),
        )
        self.assertEqual(cibles[-1], "statut")
        recs = [
            {"model": "a", "status": "ok", "decode_prose": 20.0, "decode_code": 15.0,
             "prefill_300": 800.0, "ttft_300_ms": 100.0, "prefill_600": 700.0,
             "ttft_600_ms": 300.0, "cache_reuse": 0.25, "mem_avail_min_mib": 9000,
             "temp_max_c": 55.0, "sclk_mhz": 1800,
             "tool": {"calls_valid": 2, "calls_total": 2, "turns_ok": 3, "turns_total": 3},
             "patch": {"passed": 3, "total": 3}},
            {"model": "b", "status": "ok", "decode_prose": 25.0, "decode_code": 18.0,
             "prefill_300": 400.0, "ttft_300_ms": 200.0, "prefill_600": 900.0,
             "ttft_600_ms": 350.0, "cache_reuse": 0.5, "mem_avail_min_mib": 8000,
             "temp_max_c": 60.0, "sclk_mhz": 1900,
             "tool": {"calls_valid": 2, "calls_total": 2, "turns_ok": 3, "turns_total": 3},
             "patch": {"passed": 2, "total": 3}},
        ]
        md = catalogue.render_markdown(recs, profile="agent-code", colonnes=cibles)
        lignes = md.strip().splitlines()
        self.assertEqual(
            [c.strip() for c in lignes[0].strip("|").split("|")], list(cibles)
        )
        self.assertIn("800.0", lignes[2])
        self.assertIn("100.0", lignes[2])
        self.assertIn("700.0", lignes[2])
        self.assertIn("300.0", lignes[2])
        self.assertIn("0.250", lignes[2])
        self.assertNotIn("n/a", lignes[2])
        tries = catalogue.sort_records(recs, "prefill_300", profile="agent-code", colonnes=cibles)
        self.assertEqual([r["model"] for r in tries], ["a", "b"])
        tries = catalogue.sort_records(recs, "ttft_600_ms", profile="agent-code", colonnes=cibles)
        self.assertEqual([r["model"] for r in tries], ["b", "a"])
        with self.assertRaises(ValueError):
            catalogue.sort_records(recs, "prefill_300", profile="agent-code")

    def test_tri_gtt_used_agent_code_accepte_et_effectif(self):
        with (
            mock.patch.object(catalogue.bench.urllib.request, "urlopen", _interdit),
            mock.patch.object(catalogue.bench.subprocess, "run", _interdit),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            code = catalogue.main([
                "--dry-run", "--profile", "agent-code", "--models", "m-a",
                "--sort-by", "gtt_used",
            ])
        self.assertEqual(code, 0)
        self.assertIn("Tri : gtt_used", sortie.getvalue())
        recs = [
            {"model": "a", "status": "ok", "gtt_used": 3000},
            {"model": "b", "status": "ok", "gtt_used": 1000},
            {"model": "c", "status": "error", "gtt_used": None},
        ]
        tries = catalogue.sort_records(recs, "gtt_used", profile="agent-code")
        self.assertEqual([r["model"] for r in tries], ["a", "b", "c"])
        tries = catalogue.sort_records(
            recs, "gtt_used", profile="agent-code", colonnes=catalogue.colonnes_agent((300, 600))
        )
        self.assertEqual([r["model"] for r in tries], ["a", "b", "c"])
        # Le profil standard garde son comportement actuel : gtt_used y est déjà
        # une colonne triable (TABLE_COLONNES), dry-run accepté et tri identique.
        with (
            mock.patch.object(catalogue.bench.urllib.request, "urlopen", _interdit),
            mock.patch.object(catalogue.bench.subprocess, "run", _interdit),
            contextlib.redirect_stdout(io.StringIO()) as sortie_std,
        ):
            code_std = catalogue.main(["--dry-run", "--models", "m-a", "--sort-by", "gtt_used"])
        self.assertEqual(code_std, 0)
        self.assertIn("Tri : gtt_used", sortie_std.getvalue())
        tries_std = catalogue.sort_records(recs, "gtt_used", profile="standard")
        self.assertEqual([r["model"] for r in tries_std], ["a", "b", "c"])

    def test_fail_on_error_exit_1_et_lot_complet_agent_code(self):
        fake = _FakeAgentBackend()
        with tempfile.TemporaryDirectory() as tmp:
            jsonl = pathlib.Path(tmp) / "campagne.jsonl"
            md = pathlib.Path(tmp) / "campagne.md"
            with (
                mock.patch.object(catalogue.bench, "api", _api_inerte()),
                mock.patch.object(catalogue.bench, "generate", fake),
                mock.patch.object(catalogue.bench, "memory", _MemoireSequence()),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code = catalogue.main([
                    "--profile", "agent-code",
                    "--models", "m-ok,m-ko,m-ok2",
                    "--prefill-sizes", "300,600",
                    "--patch-timeout", "2",
                    "--fail-on-error",
                    "--out-jsonl", str(jsonl),
                    "--out-md", str(md),
                ])
            lignes = [
                json.loads(l) for l in jsonl.read_text(encoding="utf-8").splitlines() if l.strip()
            ]
            table = md.read_text(encoding="utf-8")
        self.assertEqual(code, 1)
        self.assertEqual([r["model"] for r in lignes], ["m-ok", "m-ko", "m-ok2"])
        self.assertEqual([r["status"] for r in lignes], ["ok", "error", "ok"])
        self.assertIn("m-ko", table)

    def test_modele_en_erreur_isole_et_rendu_conserve(self):
        appels_api = []

        def faux_api(path, payload=None, method=None):
            appels_api.append((path, payload))
            if path == "/admin/status":
                return {"state": "ready", "keep_awake": False}
            return {}

        fake = _FakeAgentBackend()
        with tempfile.TemporaryDirectory() as tmp:
            jsonl = pathlib.Path(tmp) / "campagne.jsonl"
            md = pathlib.Path(tmp) / "campagne.md"
            with (
                mock.patch.object(catalogue.bench, "api", faux_api),
                mock.patch.object(catalogue.bench, "generate", fake),
                mock.patch.object(catalogue.bench, "memory", _MemoireSequence()),
                contextlib.redirect_stdout(io.StringIO()) as sortie,
            ):
                code = catalogue.main([
                    "--profile", "agent-code",
                    "--models", "m-ok,m-ko,m-ok2",
                    "--prefill-sizes", "300,600",
                    "--patch-timeout", "3",
                    "--sort-by", "prefill_600",
                    "--out-jsonl", str(jsonl),
                    "--out-md", str(md),
                ])
            self.assertEqual(code, 0)
            lignes = [
                json.loads(ligne)
                for ligne in jsonl.read_text(encoding="utf-8").splitlines()
                if ligne.strip()
            ]
            table = md.read_text(encoding="utf-8")
            stdout = sortie.getvalue()

        self.assertEqual([r["model"] for r in lignes], ["m-ok", "m-ko", "m-ok2"])
        self.assertEqual(lignes[0]["status"], "ok")
        self.assertEqual(lignes[0]["profile"], "agent-code")
        self.assertEqual(lignes[0]["params"]["prefill_targets"], [300, 600])
        self.assertEqual(lignes[0]["params"]["patch_timeout_s"], 3)
        self.assertEqual(lignes[1]["status"], "error")
        self.assertIn("HTTP 500", lignes[1]["error"])
        self.assertEqual(lignes[1]["profile"], "agent-code")
        self.assertIsNone(lignes[1]["patch"])
        self.assertEqual(lignes[2]["status"], "ok")
        self.assertTrue(
            stdout.startswith("| id | decode_prose | decode_code | prefill_300 | ttft_300_ms | prefill_600 |")
        )
        for colonne in (
            "prefill_300", "ttft_300_ms", "prefill_600", "ttft_600_ms", "cache_reuse",
            "tool", "patch", "mem_avail_min_mib", "temp_max_c", "sclk_mhz", "statut",
        ):
            self.assertIn(colonne, table)
        # Colonnes dérivées des cibles configurées : ni 8k/16k ni standard.
        self.assertNotIn("prefill_8k", table)
        self.assertNotIn("prefill_16k", table)
        self.assertNotIn("prefill_800", table)
        self.assertNotIn("qualite", table)
        # Les valeurs des cibles personnalisées sont visibles, pas des n/a.
        ligne_ok = next(l for l in table.splitlines() if l.startswith("| m-ok |"))
        cellules = [c.strip() for c in ligne_ok.strip("|").split("|")]
        self.assertEqual(len(cellules), len(catalogue.colonnes_agent((300, 600))))
        self.assertNotIn("n/a", cellules)
        self.assertIn("1200.0", cellules)
        attendu_cache = catalogue._fmt_nombre(lignes[0]["cache_reuse"], 3)
        self.assertIn(attendu_cache, cellules)
        # Tri CLI par colonne de prefill personnalisée : les n/a (m-ko) en dernier.
        lignes_table = [l for l in table.strip().splitlines()[2:]]
        self.assertTrue(lignes_table[-1].startswith("| m-ko |"))
        self.assertIn("appels:2/2 tours:3/3", table)
        self.assertIn("3/3", table)
        self.assertIn("erreur: BenchError: HTTP 500: OOM", table)
        self.assertIn("10000", table)
        self.assertEqual(appels_api[0][0], "/admin/status")
        self.assertIn(("/admin/keep-awake", {"enabled": False}), appels_api)
        self.assertEqual(
            sum(1 for p, _ in appels_api if p == "/admin/keep-awake"), 2
        )

    def test_modeles_patches_en_echec_score_zero(self):
        fake = _FakeAgentBackend()
        rec = catalogue.run_campaign(
            ["m-patch-ko"],
            generate_fn=fake,
            memory_fn=_MemoireSequence(),
            api_fn=_api_inerte(),
            profile="agent-code",
            prefill_targets=(200,),
            patch_timeout_s=2,
        )[0]
        self.assertEqual(rec["status"], "ok")
        self.assertEqual(rec["patch_passed"], 0)
        self.assertEqual(rec["patch_total"], 3)
        self.assertEqual(rec["patch_ratio"], 0.0)
        self.assertFalse(rec["patch"]["ok"])
        self.assertEqual(rec["tool_turns_ok"], 3)

    def test_rendu_et_tri_agent_code(self):
        recs = [
            {"model": "a", "status": "ok", "decode_prose": 25.0, "decode_code": 18.2,
             "prefill_8k": 1000.0, "ttft_8k_ms": 800.0, "prefill_16k": 900.0,
             "ttft_16k_ms": 1700.0, "cache_reuse": 0.25, "mem_avail_min_mib": 9000,
             "temp_max_c": 60.0, "sclk_mhz": 1800, "tool_ratio": 0.5, "patch_ratio": 1.0,
             "tool": {"calls_valid": 1, "calls_total": 2, "turns_ok": 1, "turns_total": 3},
             "patch": {"passed": 3, "total": 3}},
            {"model": "b", "status": "ok", "decode_prose": 30.0, "decode_code": 20.0,
             "prefill_8k": 1200.0, "ttft_8k_ms": 700.0, "prefill_16k": 1100.0,
             "ttft_16k_ms": 1500.0, "cache_reuse": 0.5, "mem_avail_min_mib": 8000,
             "temp_max_c": 61.0, "sclk_mhz": 1850, "tool_ratio": 1.0, "patch_ratio": 0.0,
             "tool": {"calls_valid": 2, "calls_total": 2, "turns_ok": 3, "turns_total": 3},
             "patch": {"passed": 0, "total": 3}},
            {"model": "c", "status": "error", "error": "boum | x\nsuite",
             "decode_prose": None, "decode_code": None, "prefill_8k": None,
             "ttft_8k_ms": None, "prefill_16k": None, "ttft_16k_ms": None,
             "cache_reuse": None, "mem_avail_min_mib": None, "temp_max_c": None,
             "sclk_mhz": None, "tool": None, "patch": None},
        ]
        md = catalogue.render_markdown(recs, profile="agent-code")
        lignes = md.strip().splitlines()
        self.assertEqual(len(lignes), 5)
        self.assertEqual(
            [c.strip() for c in lignes[0].strip("|").split("|")],
            list(catalogue.TABLE_COLONNES_AGENT),
        )
        self.assertIn("appels:1/2 tours:1/3", lignes[2])
        self.assertIn("appels:2/2 tours:3/3", lignes[3])
        self.assertIn("0.250", lignes[2])
        self.assertIn("0.500", lignes[3])
        self.assertIn("3/3", lignes[2])
        self.assertIn("0/3", lignes[3])
        self.assertIn("n/a", lignes[4])
        self.assertIn("erreur: boum \\| x suite", lignes[4])
        self.assertTrue(
            all(ligne.count(" | ") == lignes[0].count(" | ") for ligne in lignes)
        )
        tries = catalogue.sort_records(recs, "prefill_8k", profile="agent-code")
        self.assertEqual([r["model"] for r in tries], ["b", "a", "c"])
        tries = catalogue.sort_records(recs, "tool_ratio", profile="agent-code")
        self.assertEqual([r["model"] for r in tries], ["b", "a", "c"])
        tries = catalogue.sort_records(recs, "patch_ratio", profile="agent-code")
        self.assertEqual([r["model"] for r in tries], ["a", "b", "c"])
        # le rendu standard par défaut n'est pas touché
        self.assertIn("qualite", catalogue.render_markdown([]))


class TestPlanAgentCode(unittest.TestCase):
    def test_dry_run_agent_code_sans_reseau_ni_ssh(self):
        with (
            mock.patch.object(catalogue.bench.urllib.request, "urlopen", _interdit),
            mock.patch.object(catalogue.bench.subprocess, "run", _interdit),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            code = catalogue.main([
                "--dry-run", "--profile", "agent-code",
                "--models", "Qwen3.6-35B-A3B-UD-IQ2_XXS,Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M",
                "--prefill-sizes", "1000,2000",
            ])
        self.assertEqual(code, 0)
        plan = sortie.getvalue()
        self.assertIn("Profil : agent-code", plan)
        self.assertIn("Qwen3.6-35B-A3B-UD-IQ2_XXS", plan)
        self.assertIn("1k/2k", plan)
        self.assertIn("5 outils stricts", plan)
        self.assertIn("3 tours", plan)
        self.assertIn("3 tâches Python", plan)
        self.assertIn("cache_reuse", plan)
        self.assertIn("timeout 5s/tâche", plan)
        self.assertIn("dry-run", plan.lower())
        self.assertNotIn("prefill 800", plan)

    def test_dry_run_agent_valeurs_par_defaut_8k_16k(self):
        with (
            mock.patch.object(catalogue.bench.urllib.request, "urlopen", _interdit),
            mock.patch.object(catalogue.bench.subprocess, "run", _interdit),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            code = catalogue.main(["--dry-run", "--profile", "agent-code", "--models", "m-a"])
        self.assertEqual(code, 0)
        plan = sortie.getvalue()
        self.assertIn("8k/16k", plan)
        self.assertIn("timeout 5s/tâche", plan)

    def test_taille_prefill_invalide_exit_2(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            catalogue.main([
                "--dry-run", "--profile", "agent-code", "--models", "m-a",
                "--prefill-sizes", "abc",
            ])
        self.assertEqual(ctx.exception.code, 2)

    def test_patch_timeout_invalide_exit_2(self):
        for valeur in ("0", "-1", "nan"):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                catalogue.main([
                    "--dry-run", "--profile", "agent-code", "--models", "m-a",
                    "--patch-timeout", valeur,
                ])
            self.assertEqual(ctx.exception.code, 2)

    def test_run_campaign_profil_inconnu(self):
        with self.assertRaises(ValueError):
            catalogue.run_campaign(["m-a"], profile="inconnu")


if __name__ == "__main__":
    unittest.main()
