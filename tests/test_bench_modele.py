"""Banc de modèle `scripts/bench_modele.py` : deux bugs qui mentaient.

1. **`/admin/wake` partait en GET.** La route n'accepte que `POST` ; sans corps,
   l'ancien `api()` choisissait `GET`, le routeur répondait 405 et le passage en
   `ready` n'avait jamais lieu — le banc mesurait un modèle resté froid.
2. **`memory()` lisait `card0` en dur.** L'ordre d'énumération DRM dépend des
   pilotes : sur la BC-250 le GPU est souvent `card1`, et le `gtt_used` sortait
   à zéro sans que rien ne le signale. La sonde cherche maintenant la carte AMD
   par `vendor` (`0x1002`).

Les enrichissements du rapport (cold swap, TTFT, ratio de cache-reuse, snapshot
GPU) sont tenus ici par un `main()` complet joué sur des doublures : aucun appel
réseau, aucun `ssh`, aucune passerelle touchée. Le module est chargé par chemin
(`scripts/` n'est pas un paquet) et reste sans dépendance externe — voir
`.orchestrator/decisions.md`, décision 4.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

RACINE = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "scripts/bench_modele.py"


def _charger_banc():
    spec = importlib.util.spec_from_file_location("bench_modele_sous_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = _charger_banc()


class _Reponse:
    """Doublure minimale de la réponse `urlopen` : `json.load(r)` lit `read()`."""

    def __init__(self, charge=None):
        self._brut = json.dumps({} if charge is None else charge).encode()

    def read(self):
        return self._brut

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _timings(prompt_ms, predicted_ms):
    return {
        "prompt_n": 800, "prompt_ms": prompt_ms, "prompt_per_second": 420.0,
        "predicted_n": 256, "predicted_ms": predicted_ms,
        "predicted_per_second": 23.5,
    }


class TestWakeEnPost(unittest.TestCase):
    """Bug 1 : `/admin/wake` doit partir en POST, même sans payload."""

    def _appel(self, *args, **kwargs):
        vues = []

        def faux_urlopen(req, timeout=None):
            vues.append(req)
            return _Reponse()

        with mock.patch.object(bench.urllib.request, "urlopen", faux_urlopen):
            bench.api(*args, **kwargs)
        return vues

    def test_wake_part_en_post_avec_corps_vide(self):
        req = self._appel("/admin/wake", {})[0]
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.data, b"{}")
        self.assertTrue(req.full_url.endswith("/admin/wake"))

    def test_status_reste_en_get_sans_corps(self):
        req = self._appel("/admin/status")[0]
        self.assertEqual(req.get_method(), "GET")
        self.assertIsNone(req.data)

    def test_methode_explicite_respectee(self):
        self.assertEqual(self._appel("/admin/wake", None, method="POST")[0].get_method(), "POST")


class TestDetectionDrm(unittest.TestCase):
    """Bug 2 : la sonde détecte la carte AMD au lieu de coder `card0`."""

    def test_sonde_ne_code_aucune_carte_en_dur(self):
        cmd = bench.PROBE
        self.assertIn("/sys/class/drm/card[0-9]*/device", cmd)
        self.assertIn('"0x1002"', cmd)  # vendor AMD
        self.assertNotIn("/sys/class/drm/card0/device", cmd)

    def test_memory_lit_gtt_et_gpu_de_la_carte_detectee(self):
        sortie = ("avail_mib=12000\ncard=card1\ngtt_used=2048\n"
                  "gpu_temp_milli=58000\ngpu_sclk_mhz=1850\n")
        with mock.patch.object(bench.subprocess, "run",
                               return_value=mock.Mock(stdout=sortie)) as run:
            mem = bench.memory()
        self.assertEqual(mem["avail_mib"], 12000)
        self.assertEqual(mem["gtt_used"], 2048)
        self.assertEqual(mem["gpu"], {"card": "card1", "temp_c": 58.0, "sclk_mhz": 1850})
        argv = run.call_args[0][0]
        self.assertEqual(argv[0], "ssh")
        self.assertEqual(argv[-1], bench.PROBE)

    def test_sans_carte_amd_le_bloc_gpu_est_absent(self):
        mem = bench.parse_probe("avail_mib=9000\n")
        self.assertEqual(mem, {"avail_mib": 9000, "gtt_used": 0})
        self.assertNotIn("gpu", mem)

    def test_sonde_muette_rend_none(self):
        self.assertIsNone(bench.parse_probe(""))
        self.assertIsNone(bench.parse_probe(None))

    def test_mesures_illisibles_ignorees_sans_casser_le_reste(self):
        mem = bench.parse_probe("avail_mib=7000\ncard=card2\ngtt_used=n/a\n"
                                "gpu_temp_milli=\ngpu_sclk_mhz=abc\n")
        self.assertEqual(mem["avail_mib"], 7000)
        self.assertEqual(mem["gtt_used"], 0)
        self.assertEqual(mem["gpu"], {"card": "card2"})


class TestMainBoutEnBout(unittest.TestCase):
    """Un `main()` complet sur doublures : structure et enrichissements du JSON."""

    def test_rapport_enrichi_sans_reseau(self):
        requetes = []
        memoire = [
            {"avail_mib": 12000, "gtt_used": 0},
            {"avail_mib": 9000, "gtt_used": 2048},
            {"avail_mib": 8000, "gtt_used": 3072,
             "gpu": {"card": "card1", "temp_c": 58.0, "sclk_mhz": 1850}},
        ]
        etat = {"prefill": 0}

        def faux_urlopen(req, timeout=None):
            requetes.append(req)
            if req.full_url.endswith("/admin/status"):
                return _Reponse({"state": "loading", "keep_awake": False})
            return _Reponse()

        def faux_generate(model, messages, max_tokens, **extra):
            texte = " ".join(str(m.get("content") or "") for m in messages)
            if "tools" in extra:
                msg = {"content": "", "tool_calls": [{
                    "id": "call_1", "type": "function",
                    "function": {"name": "get_weather",
                                 "arguments": json.dumps({"city": "Rennes"})}}]}
                return {"choices": [{"message": msg, "finish_reason": "tool_calls"}],
                        "timings": _timings(150, 900)}, 0.4
            if len(texte) > 1000:  # prefill sur préfixe long, joué deux fois
                etat["prefill"] += 1
                prompt_ms = 800 if etat["prefill"] == 1 else 200
                return {"choices": [{"message": {"content": "Paris."}, "finish_reason": "stop"}],
                        "timings": _timings(prompt_ms, 60)}, 0.3
            contenu = ('{"ville": "Paris", "pays": "France"}'
                       if extra.get("response_format")
                       else "La tour Eiffel se trouve dans la ville de Paris, en France.")
            return {"choices": [{"message": {"content": contenu}, "finish_reason": "stop"}],
                    "timings": _timings(120, 11000)}, 0.5

        with tempfile.TemporaryDirectory() as tmp:
            chemin = pathlib.Path(tmp) / "rapport.json"
            with (
                mock.patch.object(bench.urllib.request, "urlopen", faux_urlopen),
                mock.patch.object(bench, "generate", faux_generate),
                mock.patch.object(bench, "memory", side_effect=memoire),
                mock.patch.object(sys, "argv",
                                  ["bench_modele.py", "modele-test", "--out", str(chemin)]),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                bench.main()
            rapport = json.loads(chemin.read_text(encoding="utf-8"))

        # Le passage en ready passe bien par un POST /admin/wake.
        wake = [r for r in requetes if r.full_url.endswith("/admin/wake")]
        self.assertEqual(len(wake), 1)
        self.assertEqual(wake[0].get_method(), "POST")
        self.assertEqual(wake[0].data, b"{}")

        self.assertEqual(rapport["load_s"], 0.5)                    # cold swap
        self.assertEqual(rapport["median_ttft_ms"], 120.0)          # TTFT = prompt_ms
        for mesure in rapport["speed"]:
            self.assertEqual(mesure["prompt_ms"], 120)
            self.assertEqual(mesure["predicted_ms"], 11000)
            self.assertEqual(mesure["ttft_ms"], 120)
        self.assertEqual(rapport["prefill"]["predicted_ms"], 60)

        # 2e appel au même préfixe : 800 ms → 200 ms, gain 4x.
        self.assertEqual(rapport["cache_reuse"]["first_ms"], 800)
        self.assertEqual(rapport["cache_reuse"]["second_ms"], 200)
        self.assertEqual(rapport["cache_reuse"]["gain"], 4.0)

        self.assertEqual(rapport["gpu"], {"card": "card1", "temp_c": 58.0, "sclk_mhz": 1850})
        self.assertEqual(rapport["mem_delta_mib"], 3000)
        self.assertTrue(rapport["verdict"]["retention"])

        # keep-awake rendu en sortie, même quand le banc possède la veille.
        self.assertTrue(requetes[-1].full_url.endswith("/admin/keep-awake"))
        self.assertEqual(json.loads(requetes[-1].data), {"enabled": False})

    def test_snapshot_gpu_absent_quand_le_noyau_n_expose_rien(self):
        requetes = []

        def faux_urlopen(req, timeout=None):
            requetes.append(req)
            if req.full_url.endswith("/admin/status"):
                return _Reponse({"state": "ready", "keep_awake": True})
            return _Reponse()

        def faux_generate(model, messages, max_tokens, **extra):
            return {"choices": [{"message": {"content": "La ville de Paris, en France."},
                                 "finish_reason": "stop"}],
                    "timings": _timings(100, 500)}, 0.2

        with tempfile.TemporaryDirectory() as tmp:
            chemin = pathlib.Path(tmp) / "rapport.json"
            with (
                mock.patch.object(bench.urllib.request, "urlopen", faux_urlopen),
                mock.patch.object(bench, "generate", faux_generate),
                mock.patch.object(bench, "memory",
                                  return_value={"avail_mib": 10000, "gtt_used": 0}),
                mock.patch.object(sys, "argv",
                                  ["bench_modele.py", "modele-test", "--out", str(chemin)]),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                bench.main()
            rapport = json.loads(chemin.read_text(encoding="utf-8"))

        self.assertNotIn("gpu", rapport)
        # keep_awake déjà posé par un autre client : pas de veille à rendre.
        self.assertFalse(any(r.full_url.endswith("/admin/keep-awake") for r in requetes))
        self.assertFalse(any(r.full_url.endswith("/admin/wake") for r in requetes))


class TestConcurrentHindsight(unittest.TestCase):
    """Ticket #206 : les chunks viennent de l'opérateur, le débit est agrégé."""

    def test_chunks_file_liste_json_non_vide(self):
        with tempfile.TemporaryDirectory() as tmp:
            chemin = pathlib.Path(tmp) / "chunks.json"
            chemin.write_text(json.dumps(["chunk un", "  ", "chunk deux"]), encoding="utf-8")
            self.assertEqual(bench.charge_chunks(chemin), ["chunk un", "chunk deux"])
            chemin.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                bench.charge_chunks(chemin)
            chemin.write_text('["   "]', encoding="utf-8")
            with self.assertRaises(ValueError):
                bench.charge_chunks(chemin)

    def test_toutes_les_vagues_et_debit_agrege(self):
        # 5 chunks avec --concurrent 2 : trois vagues, mais un seul lot mur.
        ttfts = (100, 200, 300, 400, 500)
        reponses = iter([({"timings": _timings(t, 1000)}, 0.5) for t in ttfts])
        avec = mock.patch.object(bench, "generate",
                                 side_effect=lambda *a, **k: next(reponses))
        with avec:
            resultat = bench.concurrent_batch(
                "modele-test", ["a", "b", "c", "d", "e"], 2, [bench.SYSTEM])
        self.assertEqual(resultat["parallel"], 2)
        self.assertEqual(resultat["chunks"], 5)
        self.assertEqual(resultat["total_tokens"], 5 * 256)
        self.assertGreater(resultat["elapsed_s"], 0)
        self.assertGreater(resultat["tok_s_total"], 0)
        self.assertAlmostEqual(resultat["chunks_per_min"],
                               5 * 60 / resultat["elapsed_s"], delta=1.0)
        self.assertEqual(resultat["median_ttft_ms"], 300.0)
        self.assertEqual(len(resultat["requests"]), 5)

    def test_pool_map_rec_coit_tous_les_chunks_avec_n_workers(self):
        vus = []

        class FauxPool:
            def __init__(self, max_workers):
                vus.append(("workers", max_workers))

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def map(self, fonction, iterable):
                vus.append(("chunks", list(iterable)))
                return [fonction(x) for x in iterable]

        reponse = ({"timings": _timings(100, 500)}, 0.2)
        with (
            mock.patch.object(bench, "ThreadPoolExecutor", FauxPool),
            mock.patch.object(bench, "generate", return_value=reponse),
        ):
            resultat = bench.concurrent_batch(
                "modele-test", ["a", "b", "c", "d", "e"], 2, [bench.SYSTEM])
        self.assertEqual(vus[0], ("workers", 2))
        self.assertEqual(vus[1], ("chunks", ["a", "b", "c", "d", "e"]))
        self.assertEqual(resultat["chunks"], 5)
        self.assertEqual(len(resultat["requests"]), 5)

    def test_cli_refuse_les_entrees_invalides_avant_de_reveiller_la_carte(self):
        with tempfile.TemporaryDirectory() as tmp:
            un = pathlib.Path(tmp) / "un.json"
            neuf = pathlib.Path(tmp) / "neuf.json"
            un.write_text(json.dumps(["un"]), encoding="utf-8")
            neuf.write_text(json.dumps([str(i) for i in range(9)]), encoding="utf-8")
            cas = (
                (["bench_modele.py", "m", "--concurrent", "0"], "doit être >= 1"),
                (["bench_modele.py", "m", "--concurrent", "2"], "--chunks-file"),
                (["bench_modele.py", "m", "--concurrent", "9",
                  "--chunks-file", str(neuf)], "plafonné"),
                (["bench_modele.py", "m", "--concurrent", "2",
                  "--chunks-file", str(un)], "au moins 2"),
                (["bench_modele.py", "m", "--chunks-file", str(un)], "n'a aucun effet"),
            )
            for argv, message in cas:
                with (
                    mock.patch.object(sys, "argv", argv),
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as sortie,
                ):
                    bench.main()
                self.assertEqual(sortie.exception.code, 2, msg=message)

    def test_main_ecrit_le_bloc_concurrent_dans_le_rapport(self):
        with tempfile.TemporaryDirectory() as tmp:
            chunks = pathlib.Path(tmp) / "chunks.json"
            rapport = pathlib.Path(tmp) / "rapport.json"
            chunks.write_text(json.dumps([
                "premier", "deuxieme", "troisieme", "quatrieme", "cinquieme"]), encoding="utf-8")

            def faux_generate(model, messages, max_tokens, **extra):
                return ({"choices": [{"message": {"content": "Paris."},
                                      "finish_reason": "stop"}],
                         "timings": _timings(100, 500)}, 0.2)

            with (
                mock.patch.object(
                    bench.urllib.request, "urlopen",
                    lambda req, timeout=None: _Reponse({"state": "ready", "keep_awake": True})),
                mock.patch.object(bench, "generate", faux_generate),
                mock.patch.object(bench, "memory",
                                  return_value={"avail_mib": 10000, "gtt_used": 0}),
                mock.patch.object(sys, "argv", [
                    "bench_modele.py", "modele-test", "--out", str(rapport),
                    "--concurrent", "2", "--chunks-file", str(chunks)]),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                bench.main()
            donnees = json.loads(rapport.read_text(encoding="utf-8"))

        self.assertEqual(donnees["concurrent"]["chunks"], 5)
        self.assertEqual(len(donnees["concurrent"]["requests"]), 5)
        self.assertGreater(donnees["concurrent"]["tok_s_total"], 0)
        self.assertGreater(donnees["concurrent"]["chunks_per_min"], 0)


if __name__ == "__main__":
    unittest.main()
