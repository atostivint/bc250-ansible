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
        self.assertIn("Modèles (41)", ligne_modeles)
        self.assertIn("Qwen3.5-4B-Q6_K", ligne_modeles)
        self.assertNotIn("Qwen3-Embedding-4B-Q4_K_M", ligne_modeles)
        self.assertNotIn("bge-m3-q8_0", ligne_modeles)
        self.assertIn("Ignorés — embeddings (4)", plan)


class TestResolutionModeles(unittest.TestCase):
    def test_catalogue_du_depot_45_ids_dont_4_embeddings(self):
        args = catalogue.build_parser().parse_args([])
        modeles, ignores = catalogue.resolve_models(args)
        self.assertEqual(len(modeles), 45)
        self.assertEqual(ignores, [])
        self.assertIn("Qwen3.5-4B-Q6_K", modeles)

        args = catalogue.build_parser().parse_args(["--skip-embeddings"])
        modeles, ignores = catalogue.resolve_models(args)
        self.assertEqual(len(modeles), 41)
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


if __name__ == "__main__":
    unittest.main()
