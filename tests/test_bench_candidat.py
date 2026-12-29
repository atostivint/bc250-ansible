"""Harness candidat `scripts/bench_candidat.py` : tests hors-ligne (#418).

Aucun réseau, aucun processus réel, aucun fichier hors bac temporaire des
tests : sondes disque/mémoire, en-tête, téléchargement, lanceur de serveur,
client HTTP et bancs sont remplacés par des doublures. Les tests d'intégration
des grilles patchent `_executer_bac` pour ne lancer aucun sous-processus.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

try:
    import yaml
except ImportError:  # PyYAML n'est pas installé par le job CI du rôle
    yaml = None

RACINE = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "scripts/bench_candidat.py"


def _charger():
    spec = importlib.util.spec_from_file_location("bench_candidat_sous_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


candidat = _charger()


def _interdit(*_args, **_kwargs):
    raise AssertionError("appel réseau/processus interdit")


class _ReponseTelechargement:
    """Doublure minimale de réponse HTTP pour `read()`/`close()`."""

    def __init__(self, contenu: bytes, status: int = 200, max_bloc=None):
        self._flux = io.BytesIO(contenu)
        self.status = status
        self._max_bloc = max_bloc
        self.closed = False

    def read(self, n=-1):
        if self._max_bloc is not None:
            n = self._max_bloc if n is None or n < 0 else min(n, self._max_bloc)
        return self._flux.read(n)

    def close(self):
        self.closed = True


class _FauxServeur:
    """Lanceur factice : simule prêt, échec au démarrage ou OOM."""

    def __init__(self, echecs=0, oom=False):
        self.echecs = int(echecs)
        self.oom = bool(oom)
        self.commandes = []
        self.demarrages = 0
        self.arrets = 0
        self.actif = False
        self.log_paths = []

    def demarrer(self, cmd, log_path):
        self.demarrages += 1
        self.commandes.append(list(cmd))
        self.log_paths.append(str(log_path))
        pathlib.Path(log_path).write_text("journal faux serveur\n", encoding="utf-8")
        if self.demarrages <= self.echecs:
            raise candidat.ServerStartError("échec simulé au démarrage", oom=self.oom)
        self.actif = True

    def arreter(self):
        self.arrets += 1
        self.actif = False

    def vivant(self):
        return self.actif


def _timings(prompt_ms=50, predicted_ms=1000, prompt_n=100, predicted_n=256,
             predicted_per_second=25.0, prompt_per_second=None):
    if prompt_per_second is None:
        prompt_per_second = round(prompt_n / max(prompt_ms, 1) * 1000.0, 1)
    return {
        "prompt_n": prompt_n,
        "prompt_ms": prompt_ms,
        "prompt_per_second": prompt_per_second,
        "predicted_n": predicted_n,
        "predicted_ms": predicted_ms,
        "predicted_per_second": predicted_per_second,
    }


def _reponse_texte(texte, timings):
    return {
        "choices": [{"message": {"content": texte}, "finish_reason": "stop"}],
        "timings": timings,
    }


def _reponse_outil(nom, arguments, cid="call_1"):
    return {
        "choices": [{
            "message": {
                "content": "",
                "tool_calls": [{
                    "id": cid,
                    "type": "function",
                    "function": {"name": nom, "arguments": json.dumps(arguments)},
                }],
            },
            "finish_reason": "tool_calls",
        }],
        "timings": _timings(20, 100),
    }


def _http_faux(decode_tps=25.0, tools_ok=True, patch_ok=True, fr_ok=True,
               json_ok=True, appels=None):
    """Client HTTP local factice couvrant grille standard et agent-code."""

    def poster(url, payload, timeout):
        if appels is not None:
            appels.append((url, payload))
        messages = payload.get("messages") or []
        dernier = str(messages[-1].get("content") or "") if messages else ""
        outils = payload.get("tools") or []

        if "Corrige le bug" in dernier:
            for task in candidat.catalogue.PATCH_TASKS:
                if task["buggy_code"] in dernier:
                    code = candidat.catalogue._corrige_code(task) if patch_ok else task["buggy_code"]
                    return (
                        _reponse_texte("```python\n" + code + "\n```", _timings(300, 1000)),
                        0.2,
                    )
            return _reponse_texte("je ne sais pas", _timings(100, 100)), 0.1

        if outils:
            noms = [o.get("function", {}).get("name") for o in outils]
            if "get_weather" in noms:
                if not tools_ok:
                    return _reponse_texte("Rennes a beau temps", _timings(50, 100)), 0.1
                if any(m.get("role") == "tool" for m in messages):
                    return _reponse_texte("Rennes : 12 °C, ensoleillé.", _timings(50, 100)), 0.1
                return _reponse_outil("get_weather", {"city": "Rennes"}), 0.2
            if "read_file" in noms:
                if not tools_ok:
                    return _reponse_texte("Je vais lire le fichier.", _timings(50, 100)), 0.1
                tool_msgs = [m for m in messages if m.get("role") == "tool"]
                if not tool_msgs:
                    return _reponse_outil("read_file", {"path": "pricing.py"}), 0.2
                dernier_outil = str(tool_msgs[-1].get("content") or "")
                if "OK: pricing.py modifie" in dernier_outil:
                    return _reponse_texte(
                        "La remise est maintenant soustraite dans pricing.py.", _timings(50, 100)
                    ), 0.1
                return _reponse_outil(
                    "edit_file",
                    {
                        "path": "pricing.py",
                        "old_string": "    total = sous_total + remise\n",
                        "new_string": "    total = sous_total - remise\n",
                    },
                    cid="call_edit",
                ), 0.2

        if payload.get("response_format"):
            contenu = '{"ville": "Paris", "pays": "France"}' if json_ok else "pas du json"
            return _reponse_texte(contenu, _timings(40, 200)), 0.1
        if "tour Eiffel" in dernier:
            contenu = (
                "La tour Eiffel se trouve dans la ville de Paris, en France."
                if fr_ok else "The Eiffel Tower is located in Paris city."
            )
            return _reponse_texte(contenu, _timings(100, 400)), 0.1
        if "Fibonacci" in dernier or "quantification" in dernier:
            return _reponse_texte(
                "La quantification réduit la précision des poids.",
                _timings(30, 4000, predicted_per_second=float(decode_tps)),
            ), 0.2
        if len(dernier) > 1000:
            # Prefill standard ou long agent-code : le nombre réel importe peu ici.
            return _reponse_texte("Paris.", _timings(650, 80, prompt_n=800, prompt_per_second=1230.0)), 0.2
        return _reponse_texte("OK", _timings(20, 50)), 0.1

    return poster


def _std_ok(**surcharges):
    rec = {
        "status": "ok",
        "decode_prose": 25.0,
        "decode_code": None,
        "ttft_ms": 321.0,
        "tool": {"ok": True},
        "fr": {"ok": True},
        "json": {"ok": True},
        "qualite": {"fr": True, "json": True, "tool": True},
    }
    rec.update(surcharges)
    return rec


def _agent_ok(**surcharges):
    rec = {
        "status": "ok",
        "decode_prose": 24.0,
        "decode_code": 21.0,
        "tool": {"ok": True},
        "patch": {"ok": True, "passed": 3, "total": 3, "ratio": 1.0},
        "tool_ratio": 1.0,
        "patch_ratio": 1.0,
        "ttft_8k_ms": 800.0,
        "ttft_16k_ms": 1500.0,
    }
    rec.update(surcharges)
    return rec


def _std_fn(rec=None):
    rec = rec if rec is not None else _std_ok()
    return lambda _model, _gen, _mem: rec


def _agent_fn(rec=None):
    rec = rec if rec is not None else _agent_ok()
    return lambda _model, _gen, _mem, _prefill, _timeout: rec


def _args_candidat(tmp, **surcharges):
    """Paramètres run_candidate par défaut : bac temporaire, doublures, catalogue factice."""
    tmp = pathlib.Path(tmp)
    prod = tmp / "prod-modele"
    prod.mkdir(exist_ok=True)
    (prod / "sentinel-prod.gguf").write_text("poids de production", encoding="utf-8")
    data = b"GGUF-CANDIDAT-DEMO"
    appels_http = []
    faux = _FauxServeur()
    kwargs = {
        "model_id": "candidat-demo",
        "work_dir": str(tmp / "work"),
        "expected_size": len(data),
        "disk_margin_bytes": 4096,
        "prod_models_dir": str(prod),
        "out_jsonl": str(tmp / "verdicts.jsonl"),
        "out_yaml": str(tmp / "extraits.yaml"),
        "free_bytes_fn": lambda _chemin: 100 * 1024 * 1024,
        "open_fn": lambda url, headers, timeout: _ReponseTelechargement(data),
        "mem_probe_fn": lambda: 2048,
        "launcher_factory": lambda: faux,
        "poll_interval_s": 0,
        "http_post_fn": _http_faux(appels=appels_http),
        "standard_bench_fn": _std_fn(),
        "agent_bench_fn": _agent_fn(),
        "now_fn": lambda: "2026-12-29T00:00:00+00:00",
    }
    kwargs.update(surcharges)
    return kwargs, faux, prod, data, appels_http


class TestGardeDisque(unittest.TestCase):
    def test_libre_insuffisant_refuse_avant_telechargement(self):
        with tempfile.TemporaryDirectory() as tmp:
            telecharge = mock.Mock(side_effect=AssertionError("téléchargement interdit"))
            kwargs, faux, prod, _data, _appels = _args_candidat(
                tmp,
                free_bytes_fn=lambda _chemin: 1024,
                open_fn=telecharge,
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("disque_insuffisant", record["reasons"])
            telecharge.assert_not_called()
            self.assertEqual(faux.demarrages, 0)
            self.assertFalse((pathlib.Path(tmp) / "work").exists())
            self.assertFalse((pathlib.Path(tmp) / "work" / "candidat.gguf").exists())
            lignes = (pathlib.Path(tmp) / "verdicts.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(json.loads(lignes[-1])["verdict"], "rejete")
            self.assertEqual((prod / "sentinel-prod.gguf").read_text(encoding="utf-8"), "poids de production")

    def test_borne_exacte_taille_plus_marge(self):
        marge = 4096
        self.assertEqual(candidat.verifier_disque(1000, 1000 + marge, marge), 1000 + marge)
        with self.assertRaises(candidat.DisqueInsuffisant):
            candidat.verifier_disque(1000, 1000 + marge - 1, marge)

    def test_taille_inconnue_refusee_sans_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            telecharge = mock.Mock(side_effect=AssertionError("téléchargement interdit"))
            kwargs, faux, _prod, _data, _appels = _args_candidat(
                tmp,
                expected_size=None,
                head_fn=lambda _url: None,
                open_fn=telecharge,
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("taille_inconnue", record["reasons"])
            telecharge.assert_not_called()
            self.assertEqual(faux.demarrages, 0)
            self.assertFalse((pathlib.Path(tmp) / "work").exists())

    def test_taille_inconnue_allow_unknown_size_documente(self):
        with tempfile.TemporaryDirectory() as tmp:
            telecharge = mock.Mock(side_effect=AssertionError("téléchargement interdit"))
            kwargs, _faux, _prod, _data, _appels = _args_candidat(
                tmp,
                expected_size=None,
                head_fn=lambda _url: None,
                allow_unknown_size=True,
                free_bytes_fn=lambda _chemin: 512,  # sous la marge (1 Gio par défaut)
                disk_margin_bytes=1024,
                open_fn=telecharge,
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertIn("disque_insuffisant", record["reasons"])
            telecharge.assert_not_called()
            self.assertFalse((pathlib.Path(tmp) / "work").exists())

    def test_sonde_disque_sur_parent_existant_et_refus_sans_creer_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            vus = []
            work = pathlib.Path(tmp) / "absent" / "work"
            kwargs, _faux, _prod, _data, _appels = _args_candidat(
                tmp,
                work_dir=str(work),
                out_jsonl=str(pathlib.Path(tmp) / "verdicts.jsonl"),
                free_bytes_fn=lambda chemin: (vus.append(pathlib.Path(chemin)), 1024)[1],
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertIn("disque_insuffisant", record["reasons"])
            self.assertEqual(len(vus), 1)
            self.assertTrue(vus[0].exists())
            self.assertNotEqual(vus[0].resolve(), work.resolve())
            self.assertFalse(work.exists())

    def test_refus_avant_bac_ne_recree_pas_work_meme_avec_jsonl_defaut(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp) / "work-absent"
            kwargs, _faux, _prod, _data, _appels = _args_candidat(
                tmp,
                work_dir=str(work),
                out_jsonl=None,
                out_yaml=None,
                free_bytes_fn=lambda _chemin: 1024,
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertIn("disque_insuffisant", record["reasons"])
            self.assertFalse(work.exists())
            self.assertIn("bac de travail non créé", record.get("journal_erreur", ""))

    def test_sonde_disque_sur_work_existant_resolu(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp) / "work"
            work.mkdir()
            vus = []
            kwargs, _faux, _prod, _data, _appels = _args_candidat(
                tmp,
                work_dir=str(work),
                free_bytes_fn=lambda chemin: (vus.append(pathlib.Path(chemin)), 1024)[1],
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertIn("disque_insuffisant", record["reasons"])
            self.assertEqual(vus, [work.resolve()])
            self.assertNotEqual(vus[0], work.parent.resolve())
            self.assertTrue(work.exists())

    def test_sonde_disque_sur_lien_symbolique_resolu(self):
        with tempfile.TemporaryDirectory() as tmp:
            cible = pathlib.Path(tmp) / "cible"
            cible.mkdir()
            lien = pathlib.Path(tmp) / "lien"
            try:
                os.symlink(cible, lien, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("création de lien symbolique indisponible")
            vus = []
            kwargs, _faux, _prod, _data, _appels = _args_candidat(
                tmp,
                work_dir=str(lien),
                free_bytes_fn=lambda chemin: (vus.append(pathlib.Path(chemin)), 1024)[1],
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertIn("disque_insuffisant", record["reasons"])
            self.assertEqual(vus, [cible.resolve()])

    def test_taille_resolue_par_head_et_priorite_parametre(self):
        vus = []

        def head(url):
            vus.append(url)
            return 12345

        self.assertEqual(
            candidat.resoudre_taille_attendue("https://exemple.invalid/a.gguf", None, head),
            12345,
        )
        self.assertEqual(vus, ["https://exemple.invalid/a.gguf"])
        self.assertEqual(
            candidat.resoudre_taille_attendue("https://exemple.invalid/a.gguf", 99, _interdit),
            99,
        )
        self.assertIsNone(
            candidat.resoudre_taille_attendue(
                "https://exemple.invalid/a.gguf", None, lambda _u: (_ for _ in ()).throw(OSError("off"))
            )
        )


class TestGardeMemoire(unittest.TestCase):
    def test_sous_seuil_avant_lancement_aucun_demarrage(self):
        with tempfile.TemporaryDirectory() as tmp:
            fabrique = mock.Mock(side_effect=AssertionError("lanceur interdit"))
            kwargs, _faux, _prod, _data, _appels = _args_candidat(
                tmp,
                mem_probe_fn=lambda: 512,  # seuil strict > 512 : 512 refuse
                launcher_factory=fabrique,
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("oom_guard", record["reasons"])
            fabrique.assert_not_called()
            self.assertEqual(record["metrics"]["mem_avail_min_mib"], 512)

    def test_sonde_indisponible_refusee(self):
        with tempfile.TemporaryDirectory() as tmp:
            kwargs, faux, _prod, _data, _appels = _args_candidat(
                tmp, mem_probe_fn=lambda: None
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertIn("oom_guard", record["reasons"])
            self.assertEqual(faux.demarrages, 0)

    def test_baisse_pendant_banc_arrete_serveur_et_rejette(self):
        with tempfile.TemporaryDirectory() as tmp:
            mesures = iter([2048, 4096, 100])

            def sonde():
                try:
                    return next(mesures)
                except StopIteration:
                    return 100

            def banc_std(_model, _gen, mem):
                mem()  # consomme 4096 puis retombe à 100 : GardeMemoireDepassee
                return _std_ok()

            kwargs, faux, _prod, _data, _appels = _args_candidat(
                tmp,
                mem_probe_fn=sonde,
                standard_bench_fn=banc_std,
                agent_bench_fn=lambda *_a: (_ for _ in ()).throw(
                    AssertionError("agent-code ne doit pas tourner sous garde")
                ),
            )
            # Consomme 2048 au précheck, 4096 au précheck du preset, 100 dans mem().
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertIn("oom_guard", record["reasons"])
            self.assertEqual(record["verdict"], "rejete")
            self.assertEqual(faux.demarrages, 1)
            self.assertGreaterEqual(faux.arrets, 1)
            self.assertFalse(faux.actif)

    def test_garde_directe_sous_seuil_signale_arret(self):
        arrets = []
        garde = candidat.GardeMemoire(lambda: 100, 512, 0, lambda: arrets.append(1))
        with self.assertRaises(candidat.GardeMemoireDepassee):
            garde.verifier()
        self.assertTrue(garde.depassee)
        self.assertEqual(arrets, [1])
        self.assertEqual(garde.min_mib, 100)


class TestPresetsServeur(unittest.TestCase):
    def test_commande_exacte_port_dedie_ctx_kv_cache_ram(self):
        cmd = candidat.construire_commande_serveur(
            "/tmp/llama-server",
            "/tmp/bac/candidat.gguf",
            "candidat-demo",
            18090,
            candidat.PRESETS_KV[0],
        )
        self.assertEqual(cmd[0], "/tmp/llama-server")
        self.assertEqual(cmd[cmd.index("--host") + 1], "127.0.0.1")
        self.assertEqual(cmd[cmd.index("--port") + 1], "18090")
        self.assertNotEqual(cmd[cmd.index("--port") + 1], str(candidat.PORT_PROD))
        self.assertEqual(cmd[cmd.index("--model") + 1], "/tmp/bac/candidat.gguf")
        self.assertEqual(cmd[cmd.index("--alias") + 1], "candidat-demo")
        self.assertEqual(cmd[cmd.index("-c") + 1], "32768")
        self.assertEqual(cmd[cmd.index("--cache-type-k") + 1], "q8_0")
        self.assertEqual(cmd[cmd.index("--cache-type-v") + 1], "q4_0")
        self.assertEqual(cmd[cmd.index("--cache-ram") + 1], "0")
        self.assertEqual(cmd[cmd.index("--parallel") + 1], "1")
        self.assertIn("--jinja", cmd)
        self.assertIn("--metrics", cmd)
        # Aucun chemin de production ni de cache persistant dans la commande.
        self.assertNotIn(candidat.PROD_MODELS_DIR, " ".join(cmd))
        self.assertNotIn("--slot-save-path", cmd)

    def test_matrice_deux_presets_et_un_seul_repli(self):
        self.assertEqual([p["nom"] for p in candidat.PRESETS_KV], ["q8_0/q4_0", "q4_0/q4_0"])
        self.assertEqual(candidat.PRESETS_KV[0], {"nom": "q8_0/q4_0", "k": "q8_0", "v": "q4_0"})
        self.assertEqual(candidat.PRESETS_KV[1], {"nom": "q4_0/q4_0", "k": "q4_0", "v": "q4_0"})

    def test_repli_unique_apres_echec_oom_du_premier(self):
        with tempfile.TemporaryDirectory() as tmp:
            faux = _FauxServeur(echecs=1, oom=True)
            kwargs, _faux_defaut, _prod, _data, _appels = _args_candidat(
                tmp, launcher_factory=lambda: faux
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "accepte")
            self.assertEqual(record["preset_kv"], "q4_0/q4_0")
            self.assertEqual(faux.demarrages, 2)
            self.assertEqual(len(faux.commandes), 2)
            self.assertEqual(faux.commandes[0][faux.commandes[0].index("--cache-type-k") + 1], "q8_0")
            self.assertEqual(faux.commandes[0][faux.commandes[0].index("--cache-type-v") + 1], "q4_0")
            self.assertEqual(faux.commandes[1][faux.commandes[1].index("--cache-type-k") + 1], "q4_0")
            self.assertEqual(faux.commandes[1][faux.commandes[1].index("--cache-type-v") + 1], "q4_0")
            self.assertIn("kv_type: q4_0", pathlib.Path(record["yaml_output"]).read_text(encoding="utf-8"))

    def test_echec_des_deux_presets_rejette_sans_troisieme_tentative(self):
        with tempfile.TemporaryDirectory() as tmp:
            faux = _FauxServeur(echecs=5, oom=True)
            kwargs, _faux_defaut, _prod, _data, _appels = _args_candidat(
                tmp, launcher_factory=lambda: faux
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("oom_serveur", record["reasons"])
            self.assertEqual(faux.demarrages, 2)
            self.assertEqual(len(faux.commandes), 2)
            self.assertFalse(faux.actif)

    def test_plage_ports_llama_swap_refusee(self):
        self.assertEqual(candidat.PLAGE_SWAP_START, 18100)
        with self.assertRaises(candidat.CandidatError):
            candidat.valider_port(candidat.PLAGE_SWAP_START)
        with self.assertRaises(candidat.CandidatError):
            candidat.valider_port(18200)
        self.assertEqual(candidat.valider_port(candidat.DEFAULT_PORT), 18090)
        self.assertEqual(candidat.valider_port(18089), 18089)

    def test_port_prod_refuse(self):
        with self.assertRaises(candidat.CandidatError):
            candidat.valider_port(candidat.PORT_PROD)
        with tempfile.TemporaryDirectory() as tmp:
            kwargs, faux, _prod, _data, _appels = _args_candidat(tmp, port=candidat.PORT_PROD)
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertIn("exception", record["reasons"])
            self.assertEqual(faux.demarrages, 0)


class TestVerdictsEtYaml(unittest.TestCase):
    def _run(self, tmp, **surcharges):
        kwargs, faux, prod, data, appels = _args_candidat(tmp, **surcharges)
        record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
        return record, faux, prod, data, appels

    def test_passage_sha256_et_extraits_yaml_valides(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, faux, prod, data, appels = self._run(tmp)
            self.assertEqual(record["verdict"], "accepte", record)
            self.assertEqual(record["reasons"], [])
            self.assertEqual(record["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(record["metrics"]["decode_tok_s"], 21.0)
            self.assertTrue(record["metrics"]["tool_ok"])
            self.assertEqual(record["metrics"]["quality_score"], 1.0)
            self.assertGreaterEqual(faux.arrets, 1)
            self.assertFalse(faux.actif)
            for chemin in faux.log_paths:
                self.assertFalse(pathlib.Path(chemin).exists())
            work = pathlib.Path(tmp) / "work"
            self.assertEqual(list(work.glob("**/*.gguf")), [])
            self.assertEqual(list(work.glob("**/*.part")), [])
            yaml_path = pathlib.Path(record["yaml_output"])
            self.assertTrue(yaml_path.exists())
            self.assertNotEqual(yaml_path.resolve(), (candidat.DEFAUTS / "10_models_catalog.yml").resolve())
            texte = yaml_path.read_text(encoding="utf-8")
            self.assertIn("À VALIDER", texte)
            self.assertIn("NE PAS APPLIQUER AUTOMATIQUEMENT", texte)
            # JSONL verdict : un enregistrement complet, relu depuis disque.
            lignes = (pathlib.Path(tmp) / "verdicts.jsonl").read_text(encoding="utf-8").splitlines()
            enregistre = json.loads(lignes[-1])
            self.assertEqual(enregistre["verdict"], "accepte")
            self.assertEqual(enregistre["sha256"], record["sha256"])
            self.assertEqual(enregistre["timestamp"], "2026-12-29T00:00:00+00:00")
            self.assertEqual(enregistre["preset_kv"], "q8_0/q4_0")
            # Le catalogue factice n'a pas été touché.
            self.assertEqual(
                sorted(p.name for p in prod.iterdir()), ["sentinel-prod.gguf"]
            )
            self.assertEqual((prod / "sentinel-prod.gguf").read_text(encoding="utf-8"), "poids de production")
            self.assertEqual(appels, [])  # bancs injectés : aucun client HTTP appelé

    @unittest.skipIf(yaml is None, "PyYAML absent (non requis par la CI du rôle)")
    def test_extraits_yaml_parsables_et_conformes_aux_cles_cibles(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, _faux, _prod, _data, _appels = self._run(tmp)
            extraits = yaml.safe_load(pathlib.Path(record["yaml_output"]).read_text(encoding="utf-8"))
            self.assertEqual(
                set(extraits),
                {"bc250_models", "bc250_model_bundles", "bc250_swap_models", "bc250_router_presets"},
            )
            d10 = yaml.safe_load((candidat.DEFAUTS / "10_models_catalog.yml").read_text(encoding="utf-8"))
            d15 = yaml.safe_load((candidat.DEFAUTS / "15_model_selection.yml").read_text(encoding="utf-8"))
            d25 = yaml.safe_load((candidat.DEFAUTS / "25_swap_models.yml").read_text(encoding="utf-8"))
            d20 = yaml.safe_load((candidat.DEFAUTS / "20_inference_presets.yml").read_text(encoding="utf-8"))
            cles10 = {k for e in d10["bc250_models"] for k in e}
            cles15 = {k for e in d15["bc250_model_bundles"] for k in e}
            cles25 = {k for e in d25["bc250_swap_models"] if isinstance(e, dict) for k in e}
            cles20 = {k for e in d20["bc250_router_presets"].values() for k in e}

            entree10 = extraits["bc250_models"][0]
            self.assertLessEqual(set(entree10), cles10)
            self.assertEqual(entree10["name"], "candidat.gguf")
            self.assertEqual(entree10["url"], "https://exemple.invalid/candidat.gguf")
            self.assertEqual(entree10["sha256"], record["sha256"])
            self.assertIsInstance(entree10["size_gib"], float)

            entree15 = extraits["bc250_model_bundles"][0]
            self.assertLessEqual(set(entree15), cles15)
            self.assertEqual(entree15, {"id": "candidat-demo", "files": ["candidat.gguf"]})

            entree25 = extraits["bc250_swap_models"][0]
            self.assertLessEqual(set(entree25), cles25)
            self.assertEqual(entree25["id"], "candidat-demo")
            self.assertEqual(entree25["file"], "candidat.gguf")
            self.assertEqual(entree25["ctx"], 32768)
            self.assertEqual(entree25["parallel"], 1)
            self.assertEqual(entree25["kv_type_k"], "q8_0")
            self.assertEqual(entree25["kv_type_v"], "q4_0")
            self.assertIs(entree25["spec_ngram"], False)

            preset20 = extraits["bc250_router_presets"]["candidat-demo"]
            self.assertLessEqual(set(preset20), cles20)
            self.assertEqual(preset20["c"], 32768)
            self.assertEqual(preset20["parallel"], 1)
            self.assertEqual(preset20["cache-type-k"], "q8_0")
            self.assertEqual(preset20["cache-type-v"], "q4_0")

    @unittest.skipIf(yaml is None, "PyYAML absent (non requis par la CI du rôle)")
    def test_yaml_repli_symetrique_utilise_kv_type(self):
        texte = candidat.generer_extraits_yaml(
            "candidat-demo", "candidat.gguf", "https://exemple.invalid/candidat.gguf",
            "a" * 64, 1024, candidat.PRESETS_KV[1],
        )
        extraits = yaml.safe_load(texte)
        entree25 = extraits["bc250_swap_models"][0]
        self.assertEqual(entree25["kv_type"], "q4_0")
        self.assertNotIn("kv_type_k", entree25)
        self.assertEqual(extraits["bc250_router_presets"]["candidat-demo"]["cache-type-k"], "q4_0")

    def test_decode_sous_15_rejette_et_nettoie(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, faux, prod, _data, _appels = self._run(
                tmp, agent_bench_fn=_agent_fn(_agent_ok(decode_prose=14.0, decode_code=18.0))
            )
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("decode_insuffisant", record["reasons"])
            self.assertIsNone(record["sha256"])
            self.assertIsNone(record["yaml_output"])
            self.assertFalse((pathlib.Path(tmp) / "extraits.yaml").exists())
            self.assertEqual(list((pathlib.Path(tmp) / "work").glob("**/*.gguf")), [])
            self.assertGreaterEqual(faux.arrets, 1)
            self.assertEqual((prod / "sentinel-prod.gguf").read_text(encoding="utf-8"), "poids de production")

    def test_seuil_decode_configurable(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, _faux, _prod, _data, _appels = self._run(
                tmp,
                agent_bench_fn=_agent_fn(_agent_ok(decode_prose=14.0, decode_code=18.0)),
                min_decode=12.0,
            )
            self.assertEqual(record["verdict"], "accepte", record)

    def test_mesure_decode_agent_code_absente_rejette(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, _faux, _prod, _data, _appels = self._run(
                tmp,
                agent_bench_fn=_agent_fn(_agent_ok(decode_prose=24.0, decode_code=None)),
            )
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("decode_insuffisant", record["reasons"])
            self.assertIs(record["metrics"]["decode_mesures_presentes"], False)
            self.assertIs(record["metrics"]["decode_mesures"]["agent_decode_code"], False)
            self.assertIs(record["metrics"]["decode_mesures"]["standard_decode_prose"], True)
            self.assertIs(record["metrics"]["decode_mesures"]["agent_decode_prose"], True)

    def test_tool_ko_rejette(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, _faux, _prod, _data, _appels = self._run(
                tmp, agent_bench_fn=_agent_fn(_agent_ok(tool={"ok": False}, tool_ratio=0.0))
            )
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("tool_ko", record["reasons"])

    def test_tool_standard_ko_rejette(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, _faux, _prod, _data, _appels = self._run(
                tmp, standard_bench_fn=_std_fn(_std_ok(tool={"ok": False}))
            )
            self.assertIn("tool_ko", record["reasons"])

    def test_qualite_absente_ou_zero_rejette(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, _faux, _prod, _data, _appels = self._run(
                tmp,
                standard_bench_fn=_std_fn(_std_ok(fr={"ok": False}, json={"ok": False})),
                agent_bench_fn=_agent_fn(
                    _agent_ok(patch={"ok": False, "passed": 0, "total": 3, "ratio": 0.0})
                ),
            )
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("qualite_insuffisante", record["reasons"])
            self.assertEqual(record["metrics"]["quality_score"], 0.0)

    def test_qualite_critere_configurable(self):
        with tempfile.TemporaryDirectory() as tmp:
            defaut, _f, _p, _d, _a = self._run(
                tmp,
                out_jsonl=str(pathlib.Path(tmp) / "defaut.jsonl"),
                out_yaml=str(pathlib.Path(tmp) / "defaut.yaml"),
                standard_bench_fn=_std_fn(_std_ok(json={"ok": False})),
            )
            self.assertIn("qualite_insuffisante", defaut["reasons"])
            with tempfile.TemporaryDirectory() as tmp2:
                relaxe, _f2, _p2, _d2, _a2 = self._run(
                    tmp2,
                    standard_bench_fn=_std_fn(_std_ok(json={"ok": False})),
                    min_qualite=0.66,
                )
                self.assertEqual(relaxe["verdict"], "accepte", relaxe)

    def test_metrique_qualite_absente_rejette_meme_seuil_relaxe(self):
        with tempfile.TemporaryDirectory() as tmp:
            std = _std_ok()
            std.pop("fr")
            record, _faux, _prod, _data, _appels = self._run(
                tmp,
                standard_bench_fn=_std_fn(std),
                min_qualite=0.1,
            )
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("qualite_insuffisante", record["reasons"])
            self.assertIs(record["metrics"]["qualite_metriques_presentes"], False)

    def test_banc_standard_en_erreur_rejette_proprement(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, faux, _prod, _data, _appels = self._run(
                tmp, standard_bench_fn=_std_fn({"status": "error", "error": "HTTP 500"})
            )
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("banc_standard_erreur", record["reasons"])
            self.assertIsNone(record["metrics"]["agent_code"])
            self.assertGreaterEqual(faux.arrets, 1)

    def test_serveur_erreur_non_oom_rejette(self):
        with tempfile.TemporaryDirectory() as tmp:
            faux = _FauxServeur(echecs=5, oom=False)
            kwargs, _f2, _prod, _data, _appels = _args_candidat(
                tmp, launcher_factory=lambda: faux
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("serveur_echec", record["reasons"])
            self.assertFalse(faux.actif)
            self.assertEqual(faux.demarrages, 2)


class TestNettoyageEtProtectionProd(unittest.TestCase):
    def test_exception_apres_verdict_nettoie_et_rejette(self):
        with tempfile.TemporaryDirectory() as tmp:
            def sha_boom(_chemin):
                raise RuntimeError("boom hash")

            kwargs, faux, prod, _data, _appels = _args_candidat(tmp, sha256_fn=sha_boom)
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("exception", record["reasons"])
            self.assertGreaterEqual(faux.arrets, 1)
            self.assertFalse(faux.actif)
            for chemin in faux.log_paths:
                self.assertFalse(pathlib.Path(chemin).exists())
            work = pathlib.Path(tmp) / "work"
            self.assertEqual(list(work.glob("**/*.gguf")), [])
            self.assertEqual(list(work.glob("**/*.part")), [])
            self.assertEqual(list(work.glob("**/candidat-*")), [])
            self.assertFalse((pathlib.Path(tmp) / "extraits.yaml").exists())
            lignes = (pathlib.Path(tmp) / "verdicts.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(json.loads(lignes[-1])["verdict"], "rejete")
            self.assertEqual(
                sorted(p.name for p in prod.iterdir()), ["sentinel-prod.gguf"]
            )

    def test_baisse_memoire_pendant_sha_ne_laisse_aucun_yaml(self):
        with tempfile.TemporaryDirectory() as tmp:
            memoire = {"mib": 2048}

            def sha_avec_chute(_chemin):
                memoire["mib"] = 100
                return "a" * 64

            kwargs, faux, prod, _data, _appels = _args_candidat(
                tmp,
                mem_probe_fn=lambda: memoire["mib"],
                sha256_fn=sha_avec_chute,
                poll_interval_s=0.01,
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("oom_guard", record["reasons"])
            self.assertIsNone(record["sha256"])
            self.assertIsNone(record["yaml_output"])
            self.assertFalse((pathlib.Path(tmp) / "extraits.yaml").exists())
            self.assertFalse((pathlib.Path(tmp) / "work" / "extraits-candidat-demo.yaml").exists())
            self.assertEqual(list((pathlib.Path(tmp) / "work").glob("**/*.gguf")), [])
            self.assertGreaterEqual(faux.arrets, 1)
            self.assertEqual(
                sorted(p.name for p in prod.iterdir()), ["sentinel-prod.gguf"]
            )

    def test_yaml_supprime_si_garde_tombe_juste_apres_ecriture(self):
        with tempfile.TemporaryDirectory() as tmp:
            memoire = {"mib": 2048}
            vraie_ecriture = candidat._ecrire_yaml_atomique

            def ecrire_puis_chute(chemin, texte, prod_dir=None):
                vraie_ecriture(chemin, texte, prod_dir)
                memoire["mib"] = 100

            kwargs, faux, prod, _data, _appels = _args_candidat(
                tmp, mem_probe_fn=lambda: memoire["mib"]
            )
            with mock.patch.object(
                candidat, "_ecrire_yaml_atomique", side_effect=ecrire_puis_chute
            ):
                record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("oom_guard", record["reasons"])
            self.assertIsNone(record["sha256"])
            self.assertIsNone(record["yaml_output"])
            self.assertFalse((pathlib.Path(tmp) / "extraits.yaml").exists())
            self.assertGreaterEqual(faux.arrets, 1)
            self.assertEqual(
                sorted(p.name for p in prod.iterdir()), ["sentinel-prod.gguf"]
            )

    def test_ecriture_yaml_atomique_sans_residu_si_replace_echoue(self):
        with tempfile.TemporaryDirectory() as tmp:
            cible = pathlib.Path(tmp) / "extraits.yaml"
            with (
                mock.patch.object(candidat.os, "replace", side_effect=OSError("replace KO")),
                self.assertRaises(OSError),
            ):
                candidat._ecrire_yaml_atomique(cible, "bc250_models: []\n")
            self.assertFalse(cible.exists())
            self.assertEqual(list(pathlib.Path(tmp).iterdir()), [])
            candidat._ecrire_yaml_atomique(cible, "bc250_models: []\n")
            self.assertTrue(cible.exists())
            self.assertEqual(list(pathlib.Path(tmp).iterdir()), [cible])

    def test_surveillance_memoire_en_tache_de_fond_arrete_le_serveur(self):
        with tempfile.TemporaryDirectory() as tmp:
            memoire = {"mib": 2048}
            kwargs, faux, prod, _data, _appels = _args_candidat(
                tmp,
                mem_probe_fn=lambda: memoire["mib"],
                poll_interval_s=0.01,
            )

            def banc_attente(_model, _gen, _mem):
                memoire["mib"] = 100  # chute pendant que la boucle de fond sonde
                limite = time.monotonic() + 2.0
                while faux.actif and time.monotonic() < limite:
                    time.sleep(0.005)
                return _std_ok()

            kwargs["standard_bench_fn"] = banc_attente
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("oom_guard", record["reasons"])
            self.assertFalse(faux.actif)
            self.assertGreaterEqual(faux.arrets, 1)
            self.assertFalse((pathlib.Path(tmp) / "extraits.yaml").exists())
            self.assertEqual(
                sorted(p.name for p in prod.iterdir()), ["sentinel-prod.gguf"]
            )

    def test_model_id_tiret_refuse_sans_work_ni_serveur(self):
        with tempfile.TemporaryDirectory() as tmp:
            kwargs, faux, _prod, _data, _appels = _args_candidat(tmp, model_id="-h")
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("model_id_invalide", record["reasons"])
            self.assertIn("ne doit pas commencer par '-'", record["error"])
            self.assertEqual(faux.demarrages, 0)
            self.assertFalse((pathlib.Path(tmp) / "work").exists())

    def test_systemexit_du_banc_converti_en_banc_standard_erreur(self):
        with tempfile.TemporaryDirectory() as tmp:
            def banc_systemexit(_model, _gen, _mem):
                raise SystemExit(0)

            kwargs, faux, _prod, _data, _appels = _args_candidat(
                tmp, standard_bench_fn=banc_systemexit
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("banc_standard_erreur", record["reasons"])
            self.assertIn("SystemExit", record["error"])
            self.assertGreaterEqual(faux.arrets, 1)

    def test_globals_bench_et_argv_restaures_apres_exception(self):
        originaux = (
            candidat.bench.api,
            candidat.bench.generate,
            candidat.bench.memory,
            candidat.bench.EVICT,
            list(sys.argv),
        )
        with tempfile.TemporaryDirectory() as tmp:
            def gen_qui_leve(_model, _messages, _max_tokens, **_extra):
                raise RuntimeError("boom generate")

            with self.assertRaises(RuntimeError):
                candidat._executer_banc_standard(
                    "candidat-demo", gen_qui_leve, lambda: {"avail_mib": 2048}, tmp
                )
            self.assertIs(candidat.bench.api, originaux[0])
            self.assertIs(candidat.bench.generate, originaux[1])
            self.assertIs(candidat.bench.memory, originaux[2])
            self.assertEqual(candidat.bench.EVICT, originaux[3])
            self.assertEqual(sys.argv, originaux[4])

            with self.assertRaises(SystemExit):
                candidat._executer_banc_standard(
                    "-h", gen_qui_leve, lambda: {"avail_mib": 2048}, tmp
                )
            self.assertIs(candidat.bench.api, originaux[0])
            self.assertIs(candidat.bench.generate, originaux[1])
            self.assertIs(candidat.bench.memory, originaux[2])
            self.assertEqual(candidat.bench.EVICT, originaux[3])
            self.assertEqual(sys.argv, originaux[4])

    def test_cli_id_tiret_refuse_par_argparse(self):
        with tempfile.TemporaryDirectory() as tmp:
            sortie_err = io.StringIO()
            with contextlib.redirect_stderr(sortie_err), self.assertRaises(SystemExit) as ctx:
                candidat.main(
                    [
                        "--dry-run",
                        "--url", "https://exemple.invalid/candidat.gguf",
                        "--id=-h",
                        "--work-dir", str(pathlib.Path(tmp) / "absent"),
                    ],
                    free_bytes_fn=lambda _chemin: 10 * 1024 * 1024,
                    mem_probe_fn=lambda: 2048,
                )
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("identifiant de modèle interdit", sortie_err.getvalue())

    def test_exception_du_banc_en_plein_milieu_nettoie(self):
        with tempfile.TemporaryDirectory() as tmp:
            def banc_qui_leve(_model, _gen, _mem):
                raise RuntimeError("coupure au milieu du banc")

            kwargs, faux, prod, _data, _appels = _args_candidat(
                tmp, standard_bench_fn=banc_qui_leve
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("banc_standard_erreur", record["reasons"])
            self.assertGreaterEqual(faux.arrets, 1)
            self.assertFalse(faux.actif)
            for chemin in faux.log_paths:
                self.assertFalse(pathlib.Path(chemin).exists())
            self.assertEqual(list((pathlib.Path(tmp) / "work").glob("**/*.gguf")), [])
            self.assertEqual(
                sorted(p.name for p in prod.iterdir()), ["sentinel-prod.gguf"]
            )

    def test_travail_dans_catalogue_prod_refuse_sans_ecriture(self):
        with tempfile.TemporaryDirectory() as tmp:
            prod = pathlib.Path(tmp) / "prod"
            prod.mkdir()
            sentinelle = prod / "sentinel.gguf"
            sentinelle.write_text("prod", encoding="utf-8")
            out_safe = pathlib.Path(tmp) / "rejets.jsonl"
            kwargs, _faux, _p, _data, _appels = _args_candidat(
                tmp,
                work_dir=str(prod / "work"),
                prod_models_dir=str(prod),
                out_jsonl=str(out_safe),
                out_yaml=str(prod / "extrait.yaml"),
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("ecriture_catalogue_prod_refusee", record["reasons"])
            self.assertEqual(sorted(p.name for p in prod.iterdir()), ["sentinel.gguf"])
            self.assertEqual(sentinelle.read_text(encoding="utf-8"), "prod")
            self.assertFalse((prod / "work").exists())
            self.assertTrue(out_safe.exists())

    def test_sortie_yaml_dans_catalogue_prod_refusee(self):
        with tempfile.TemporaryDirectory() as tmp:
            kwargs, faux, prod, _data, _appels = _args_candidat(
                tmp, out_yaml=str(pathlib.Path(tmp) / "prod-modele" / "extrait.yaml")
            )
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("ecriture_catalogue_prod_refusee", record["reasons"])
            self.assertEqual(faux.demarrages, 0)
            self.assertEqual(sorted(p.name for p in prod.iterdir()), ["sentinel-prod.gguf"])

    def test_les_defaults_du_role_ne_sont_jamais_modifies(self):
        defaults = candidat.DEFAUTS
        avant = {p.name: p.read_bytes() for p in defaults.glob("*.yml")}
        with tempfile.TemporaryDirectory() as tmp:
            kwargs, _faux, _prod, _data, _appels = _args_candidat(tmp)
            record = candidat.run_candidate("https://exemple.invalid/candidat.gguf", **kwargs)
            self.assertEqual(record["verdict"], "accepte")
        apres = {p.name: p.read_bytes() for p in defaults.glob("*.yml")}
        self.assertEqual(avant, apres)


class TestTelechargement(unittest.TestCase):
    def test_succes_atomique_sans_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = b"0123456789" * 100
            vus = []

            vrai_replace = os.replace

            def replace(src, dst):
                vus.append((pathlib.Path(src).name, pathlib.Path(src).exists(),
                            pathlib.Path(dst).exists()))
                return vrai_replace(src, dst)

            with mock.patch.object(candidat.os, "replace", side_effect=replace):
                final = candidat.telecharger_candidat(
                    "https://exemple.invalid/a.gguf",
                    tmp,
                    "a.gguf",
                    len(data),
                    open_fn=lambda url, headers, timeout: _ReponseTelechargement(data),
                )
            self.assertEqual(final.read_bytes(), data)
            self.assertFalse((pathlib.Path(tmp) / "a.gguf.part").exists())
            self.assertEqual(vus, [("a.gguf.part", True, False)])

    def test_reprise_part_avec_range_206(self):
        with tempfile.TemporaryDirectory() as tmp:
            part = pathlib.Path(tmp) / "a.gguf.part"
            part.write_bytes(b"debut-")
            vus = []

            def ouvrir(url, headers, timeout):
                vus.append(headers)
                return _ReponseTelechargement(b"suite", status=206)

            final = candidat.telecharger_candidat(
                "https://exemple.invalid/a.gguf", tmp, "a.gguf", 11, open_fn=ouvrir
            )
            self.assertEqual(vus[0].get("Range"), "bytes=6-")
            self.assertEqual(final.read_bytes(), b"debut-suite")
            self.assertFalse(part.exists())

    def test_serveur_ignore_range_200_reecrit(self):
        with tempfile.TemporaryDirectory() as tmp:
            part = pathlib.Path(tmp) / "a.gguf.part"
            part.write_bytes(b"ancien")
            final = candidat.telecharger_candidat(
                "https://exemple.invalid/a.gguf",
                tmp,
                "a.gguf",
                7,
                open_fn=lambda url, headers, timeout: _ReponseTelechargement(b"nouveau", status=200),
            )
            self.assertEqual(final.read_bytes(), b"nouveau")

    def test_echec_en_cours_nettoie_part_et_aucun_final(self):
        class FluxCasse(_ReponseTelechargement):
            def __init__(self):
                super().__init__(b"abc")
                self.appels = 0

            def read(self, n=-1):
                self.appels += 1
                if self.appels == 1:
                    return b"abc"
                raise OSError("coupure réseau")

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(OSError):
                candidat.telecharger_candidat(
                    "https://exemple.invalid/a.gguf",
                    tmp,
                    "a.gguf",
                    100,
                    open_fn=lambda url, headers, timeout: FluxCasse(),
                    chunk_size=16,
                )
            self.assertFalse((pathlib.Path(tmp) / "a.gguf").exists())
            self.assertFalse((pathlib.Path(tmp) / "a.gguf.part").exists())

    def test_taille_incomplete_nettoie_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(candidat.TelechargementErreur):
                candidat.telecharger_candidat(
                    "https://exemple.invalid/a.gguf",
                    tmp,
                    "a.gguf",
                    100,
                    open_fn=lambda url, headers, timeout: _ReponseTelechargement(b"court"),
                )
            self.assertFalse((pathlib.Path(tmp) / "a.gguf").exists())
            self.assertFalse((pathlib.Path(tmp) / "a.gguf.part").exists())

    def test_annulation_nettoie_part(self):
        class Annulation:
            def __init__(self):
                self.n = 0

            def is_set(self):
                self.n += 1
                return self.n > 1

        reponse = _ReponseTelechargement(b"x" * 100, max_bloc=4)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(candidat.TelechargementAnnule):
                candidat.telecharger_candidat(
                    "https://exemple.invalid/a.gguf",
                    tmp,
                    "a.gguf",
                    100,
                    open_fn=lambda url, headers, timeout: reponse,
                    cancel_event=Annulation(),
                )
            self.assertFalse((pathlib.Path(tmp) / "a.gguf").exists())
            self.assertFalse((pathlib.Path(tmp) / "a.gguf.part").exists())
            self.assertTrue(reponse.closed)

    def test_echec_rename_nettoie_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.object(candidat.os, "replace", side_effect=OSError("rename KO")),
                self.assertRaises(OSError),
            ):
                candidat.telecharger_candidat(
                    "https://exemple.invalid/a.gguf",
                    tmp,
                    "a.gguf",
                    3,
                    open_fn=lambda url, headers, timeout: _ReponseTelechargement(b"abc"),
                )
            self.assertFalse((pathlib.Path(tmp) / "a.gguf").exists())
            self.assertFalse((pathlib.Path(tmp) / "a.gguf.part").exists())

    def test_nom_fichier_chemin_refuse(self):
        for mauvais in ("../a.gguf", "/tmp/a.gguf", "a\\b.gguf", "a.bin", ""):
            with self.assertRaises(candidat.CandidatError):
                candidat.valider_nom_fichier(mauvais)


class TestCliResumeJournal(unittest.TestCase):
    def test_cli_stdout_expose_journal_erreur_non_vide(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            data = b"GGUF-CANDIDAT-DEMO"
            blocage = tmp / "blocage"
            blocage.write_text("fichier, pas un répertoire", encoding="utf-8")
            faux = _FauxServeur()
            sortie = io.StringIO()
            with contextlib.redirect_stdout(sortie):
                code = candidat.main(
                    [
                        "https://exemple.invalid/candidat.gguf",
                        "--id", "candidat-demo",
                        "--expected-size", str(len(data)),
                        "--disk-margin-mib", "0",
                        "--mem-poll-s", "0",
                        "--work-dir", str(tmp / "work"),
                        "--out-jsonl", str(blocage / "verdicts.jsonl"),
                        "--out-yaml", str(tmp / "extraits.yaml"),
                    ],
                    free_bytes_fn=lambda _chemin: 100 * 1024 * 1024,
                    open_fn=lambda url, headers, timeout: _ReponseTelechargement(data),
                    mem_probe_fn=lambda: 2048,
                    launcher_factory=lambda: faux,
                    http_post_fn=_http_faux(),
                    standard_bench_fn=_std_fn(),
                    agent_bench_fn=_agent_fn(),
                    now_fn=lambda: "2026-12-29T00:00:00+00:00",
                )
            self.assertEqual(code, 0)  # candidat accepté : code de sortie inchangé
            lignes = [ligne for ligne in sortie.getvalue().splitlines() if ligne.strip()]
            resume = json.loads(lignes[-1])
            self.assertEqual(resume["model"], "candidat-demo")
            self.assertEqual(resume["verdict"], "accepte")
            self.assertEqual(resume["reasons"], [])
            self.assertIn("sha256", resume)
            self.assertTrue(resume["sha256"])
            self.assertIn("yaml_output", resume)
            self.assertIn("journal_erreur", resume)
            self.assertTrue(resume["journal_erreur"])
            self.assertNotIn("error", resume)

    def test_cli_stdout_expose_journal_erreur_et_error_apres_refus_precoce(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            work = tmp / "work-absent"
            sortie = io.StringIO()
            with contextlib.redirect_stdout(sortie):
                code = candidat.main(
                    [
                        "https://exemple.invalid/candidat.gguf",
                        "--id", "candidat-demo",
                        "--expected-size", "18",
                        "--disk-margin-mib", "1",
                        "--mem-poll-s", "0",
                        "--work-dir", str(work),
                    ],
                    free_bytes_fn=lambda _chemin: 1024,
                    open_fn=_interdit,
                    mem_probe_fn=lambda: 2048,
                    launcher_factory=_interdit,
                    http_post_fn=_interdit,
                    standard_bench_fn=_interdit,
                    agent_bench_fn=_interdit,
                )
            self.assertEqual(code, 1)
            self.assertFalse(work.exists())
            lignes = [ligne for ligne in sortie.getvalue().splitlines() if ligne.strip()]
            resume = json.loads(lignes[-1])
            self.assertEqual(resume["verdict"], "rejete")
            self.assertIn("disque_insuffisant", resume["reasons"])
            self.assertIn("journal_erreur", resume)
            self.assertTrue(resume["journal_erreur"])
            self.assertIn("error", resume)
            self.assertTrue(resume["error"])


class TestIntegrationBancsReelsAvecFauxHttp(unittest.TestCase):
    """Exécute réellement bench_modele.main et bench_catalogue agent-code sur faux HTTP."""

    def test_bench_standard_et_agent_code_collectes_sans_processus(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                candidat.catalogue, "_executer_bac", return_value={"ok": True, "reason": None}
            ):
                kwargs, faux, prod, data, appels = _args_candidat(
                    tmp,
                    standard_bench_fn=None,
                    agent_bench_fn=None,
                    prefill_targets=(300, 600),
                    patch_timeout_s=1.0,
                )
                record = candidat.run_candidate(
                    "https://exemple.invalid/candidat.gguf", **kwargs
                )
            self.assertEqual(record["verdict"], "accepte", record)
            self.assertEqual(record["reasons"], [])
            self.assertEqual(record["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(record["metrics"]["standard"]["status"], "ok")
            self.assertEqual(record["metrics"]["agent_code"]["status"], "ok")
            self.assertEqual(record["metrics"]["standard_exit_code"], 0)
            self.assertEqual(record["metrics"]["agent_exit_code"], 0)
            self.assertEqual(record["metrics"]["quality_score"], 1.0)
            self.assertTrue(record["metrics"]["tool_ok"])
            self.assertEqual(record["metrics"]["patch_ratio"], 1.0)
            self.assertEqual(record["metrics"]["decode_tok_s"], 25.0)
            self.assertGreaterEqual(faux.demarrages, 1)
            self.assertGreaterEqual(faux.arrets, 1)
            self.assertTrue(appels)
            self.assertGreaterEqual(len(appels), 20)
            for url, payload in appels:
                self.assertTrue(url.startswith("http://127.0.0.1:18090/v1/chat/completions"))
                self.assertEqual(
                    payload.get("chat_template_kwargs"),
                    {"enable_thinking": False},
                    payload,
                )
            self.assertEqual(
                sorted(p.name for p in prod.iterdir()), ["sentinel-prod.gguf"]
            )

    def test_bench_reel_decode_faible_rejette(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                candidat.catalogue, "_executer_bac", return_value={"ok": True, "reason": None}
            ):
                kwargs, _faux, _prod, _data, _appels = _args_candidat(
                    tmp,
                    standard_bench_fn=None,
                    agent_bench_fn=None,
                    http_post_fn=_http_faux(decode_tps=10.0),
                    prefill_targets=(300, 600),
                    patch_timeout_s=1.0,
                )
                record = candidat.run_candidate(
                    "https://exemple.invalid/candidat.gguf", **kwargs
                )
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("decode_insuffisant", record["reasons"])
            self.assertIsNone(record["sha256"])


class TestCliDryRun(unittest.TestCase):
    def test_dry_run_exit_zero_sans_reseau_processus_ni_ecriture(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp) / "work-absent"
            sortie = io.StringIO()
            with (
                mock.patch.object(candidat.urllib.request, "urlopen", _interdit),
                mock.patch.object(candidat.subprocess, "Popen", _interdit),
                mock.patch.object(candidat.bench.subprocess, "run", _interdit),
                mock.patch.object(candidat.bench.urllib.request, "urlopen", _interdit),
                contextlib.redirect_stdout(sortie),
            ):
                code = candidat.main(
                    [
                        "--dry-run",
                        "https://exemple.invalid/candidat.gguf",
                        "--id", "candidat-demo",
                        "--expected-size", "1048576",
                        "--work-dir", str(work),
                        "--out-jsonl", str(pathlib.Path(tmp) / "v.jsonl"),
                        "--out-yaml", str(pathlib.Path(tmp) / "e.yaml"),
                    ],
                    free_bytes_fn=lambda _chemin: 10 * 1024 * 1024,
                    mem_probe_fn=lambda: 2048,
                    head_fn=_interdit,
                    open_fn=_interdit,
                    launcher_factory=_interdit,
                    http_post_fn=_interdit,
                    standard_bench_fn=_interdit,
                    agent_bench_fn=_interdit,
                )
            self.assertEqual(code, 0)
            plan = sortie.getvalue()
            self.assertIn("dry-run", plan)
            self.assertIn("18090", plan)
            self.assertIn("-c 32768", plan)
            self.assertIn("--cache-ram 0", plan)
            self.assertIn("q8_0/q4_0", plan)
            self.assertIn("q4_0/q4_0", plan)
            self.assertIn("repli", plan)
            self.assertIn("decode < 15", plan)
            self.assertIn("qualité", plan)
            self.assertIn("v.jsonl", plan)
            self.assertIn("e.yaml", plan)
            self.assertIn("Aucun appel réseau", plan)
            self.assertFalse(work.exists())
            self.assertFalse((pathlib.Path(tmp) / "v.jsonl").exists())
            self.assertFalse((pathlib.Path(tmp) / "e.yaml").exists())

    def test_dry_run_taille_inconnue_n_appelle_pas_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            sortie = io.StringIO()
            with contextlib.redirect_stdout(sortie):
                code = candidat.main(
                    [
                        "--dry-run",
                        "--url", "https://exemple.invalid/candidat.gguf",
                        "--work-dir", str(pathlib.Path(tmp) / "absent"),
                    ],
                    free_bytes_fn=lambda _chemin: 10 * 1024 * 1024,
                    mem_probe_fn=lambda: 2048,
                    head_fn=_interdit,
                    open_fn=_interdit,
                    launcher_factory=_interdit,
                    http_post_fn=_interdit,
                )
            self.assertEqual(code, 0)
            plan = sortie.getvalue()
            self.assertIn("HEAD non appelé en dry-run", plan)
            self.assertIn("REFUS prévu (taille inconnue)", plan)

    def test_dry_run_port_prod_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                candidat.main(
                    [
                        "--dry-run",
                        "--url", "https://exemple.invalid/candidat.gguf",
                        "--port", str(candidat.PORT_PROD),
                        "--work-dir", str(pathlib.Path(tmp) / "absent"),
                    ],
                    free_bytes_fn=lambda _chemin: 10 * 1024 * 1024,
                    mem_probe_fn=lambda: 2048,
                )
            self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
