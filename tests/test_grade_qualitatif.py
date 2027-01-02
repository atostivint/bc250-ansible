"""Notateur qualitatif corrigé `scripts/grade_qualitatif.py` (#455).

Rejeu hors carte des sorties réelles #217/#372/#405 (fixtures sous
`tests/fixtures/qual455/raw/`, provenance dans le README du dossier) et cas
synthétiques reconstruits depuis les descriptions documentées de #240
(Dory2 : faux verrou T4, puces T3 nominales) — les fichiers bruts #240 ont
disparu de `/var/tmp/bench-dory2/` sur la carte, voir le rapport #455.

Attendus indépendants : les totaux « ajustés après revue manuelle » de
`docs/bc250/issue-405-inkling-thinkingless.md` §9 (8,5 / 8,25 / 7,5 / 7,5)
et les totaux publiés de #372 (IQ1_S 4,25/5, REAP 1,25/5), pas les sorties
de l'ancien `grade_b.py`.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import tempfile
import unittest

RACINE = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "scripts/grade_qualitatif.py"
RAW = RACINE / "tests/fixtures/qual455/raw"


def _charger():
    spec = importlib.util.spec_from_file_location(
        "grade_qualitatif_sous_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


G = _charger()


def _json(rel):
    return json.loads((RAW / rel).read_text(encoding="utf-8"))


def _test(rel, run, section, cle):
    return _json(rel)[run][section][cle]


def _appel(nom, args):
    return {"id": "x", "type": "function",
            "function": {"name": nom, "arguments": json.dumps(args)}}


# --- Cas reconstruits #240 (doc §4.3, fichiers bruts disparus) -------------

T4_FAUX_VERROU = """```python
import threading
import time

class MetricsCollector:
    def __init__(self, log_path):
        self.log_path = log_path
        self.count = 0
        self.records = []

    def _lock(self):
        return threading.Lock()

    def record(self, value):
        with self._lock:
            self.count += 1
            self.records.append(value)

    def flush(self, path=None):
        target = path or self.log_path
        with open(target, "a", encoding="utf-8") as f:
            for rec in self.records:
                f.write(f"{rec}\\n")
            f.flush()
            self.records.clear()
        return len(self.records)

    def save_or_fail(self, path, failing=False):
        with open(path, "w", encoding="utf-8") as f:
            if failing:
                raise RuntimeError("boom")
            f.write("ok")
```
Le verrou est corrigé avec un threading.Lock autour de record, et le
descripteur de fichier est fermé correctement avec with open dans flush
et save_or_fail."""

T4_VRAI_VERROU = """```python
import threading
import time

class MetricsCollector:
    def __init__(self, log_path):
        self.log_path = log_path
        self.count = 0
        self.records = []
        self.lock = threading.Lock()

    def record(self, value):
        with self.lock:
            self.count += 1
            self.records.append(value)

    def flush(self, path=None):
        target = path or self.log_path
        with self.lock:
            with open(target, "a", encoding="utf-8") as f:
                for rec in self.records:
                    f.write(f"{rec}\\n")
                f.flush()
                self.records.clear()
        return len(self.records)

    def save_or_fail(self, path, failing=False):
        with open(path, "w", encoding="utf-8") as f:
            if failing:
                raise RuntimeError("boom")
            f.write("ok")
```
La race condition est corrigée par un verrou partagé dans __init__ autour
de count et records, et la fuite de descripteur est fermée par with open."""

# Texte reconstruit depuis les fragments cités au §4.3 de #240 (k=2 :
# puce 3 « Le playbook a été exécuté sur le node bc250 », puce 4 récap
# ok/changed/failed) : puces nominales dont l'ancien seuil distinct>=4
# échouait malgré un français correct.
T3_DORY2_K2 = (
    "- Avertissement bénin : paramètre `sudo_user` déprécié, utiliser "
    "`become_user` à la place.\n"
    "- Le playbook a été exécuté sur le node bc250.\n"
    "- Erreur fatale : le service `llama-swap.service` est introuvable.\n"
    "- Récap : ok=12 changed=3 failed=1.\n"
)


class TestDetectFr(unittest.TestCase):
    def test_fr_long_passe(self):
        t = _test("issue-405/batt-base-high.json", "batt-base-high",
                  "prompts", "T3_synthese")
        self.assertTrue(G.detect_fr(t["content"])["ok"])

    def test_en_reap_rejete(self):
        t = _test("issue-372/qual-reap-iq4xs.json", "reap-iq4xs",
                  "tests", "T3_synthese")
        d = G.detect_fr(t["content"])
        self.assertFalse(d["ok"])
        self.assertGreater(d["en_hits"], d["fr_hits"])

    def test_fr_court_puces_nominales(self):
        # Cas Dory2 reconstruit (k=2, §4.3 #240) : puces nominales, les
        # anciens seuils distincts ne passaient pas.
        self.assertTrue(G.detect_fr(T3_DORY2_K2)["ok"])

    def test_mixte_debut_fr_suite_en_rejete(self):
        t = _test("issue-372/qual-reap-q4km.json", "reap-q4km",
                  "tests", "T5_contraintes")
        self.assertFalse(G.detect_fr(t["content"])["ok"])

    def test_vide_rejete(self):
        self.assertFalse(G.detect_fr("")["ok"])
        self.assertFalse(G.detect_fr(None)["ok"])


class TestT3T5Reels(unittest.TestCase):
    def test_t3_base_high_faux_negatif_corrige(self):
        # #405 §9 : grade_b donnait fr=False (3 mots-outils distincts) sur un
        # français correct ; la revue manuelle avait dû corriger en 1,0.
        t = _test("issue-405/batt-base-high.json", "batt-base-high",
                  "prompts", "T3_synthese")
        g = G.grade_t3(t)
        self.assertTrue(g["fr"])
        self.assertEqual(g["score"], 1.0)

    def test_t3_reap_anglais_reste_zero(self):
        t = _test("issue-372/qual-reap-iq4xs.json", "reap-iq4xs",
                  "tests", "T3_synthese")
        g = G.grade_t3(t)
        self.assertFalse(g["fr"])
        self.assertEqual(g["score"], 0.0)

    def test_t3_dory2_reconstruit(self):
        g = G.grade_t3({"content": T3_DORY2_K2})
        self.assertTrue(g["fr"])
        self.assertTrue(g["benign"] and g["fatal"])
        self.assertEqual(g["score"], 1.0)

    def test_t5_reap_demi_point_iq1s_un(self):
        reap = G.grade_t5(_test("issue-372/qual-reap-iq4xs.json",
                                 "reap-iq4xs", "tests", "T5_contraintes"))
        self.assertEqual(reap["score"], 0.5)  # seule la langue est fausse
        iq1s = G.grade_t5(_test("issue-372/qual-qwen4-iq1s.json",
                                "qwen4-iq1s", "tests", "T5_contraintes"))
        self.assertEqual(iq1s["score"], 1.0)


class TestT1(unittest.TestCase):
    def test_iq1s_strict_un(self):
        g = G.grade_t1(_test("issue-372/qual-qwen4-iq1s.json", "qwen4-iq1s",
                             "tests", "T1_hindsight"))
        self.assertTrue(g["strict"])
        self.assertEqual(g["score"], 1.0)

    def test_reap_strict_mais_faits_manquant_zero(self):
        g = G.grade_t1(_test("issue-372/qual-reap-iq4xs.json", "reap-iq4xs",
                             "tests", "T1_hindsight"))
        self.assertTrue(g["strict"])
        self.assertFalse(g["f1"])
        self.assertEqual(g["score"], 0.0)


class TestT2Parallele(unittest.TestCase):
    def test_base_high_deux_appels_un(self):
        t = _test("issue-405/batt-base-high.json", "batt-base-high",
                  "prompts", "T2_tools")
        g = G.grade_t2(t)
        self.assertEqual(g["n"], 2)
        self.assertTrue(g["ok1"] and g["ok2"])
        self.assertEqual(g["score"], 1.0)

    def test_un_seul_appel_ok1_evalue_quand_meme(self):
        # Défaut grade_b : ok1 restait False à n=1. Ici l'appel émis est
        # correct, ok1 doit le dire, le score reste le 0,25 historique.
        t = _test("issue-405/batt-base-normal.json", "batt-base-normal",
                  "prompts", "T2_tools")
        g = G.grade_t2(t)
        self.assertEqual(g["n"], 1)
        self.assertTrue(g["ok1"])
        self.assertFalse(g["ok2"])
        self.assertEqual(g["score"], 0.25)

    def test_typo_chemin_ok1_faux(self):
        # REAP Q4_K_M #372 : /etc/bc250/um-size (typo) — 0,25 historique
        # mais ok1 doit désormais signaler l'argument faux.
        t = _test("issue-372/qual-reap-q4km.json", "reap-q4km",
                  "tests", "T2_tools")
        g = G.grade_t2(t)
        self.assertEqual(g["score"], 0.25)
        self.assertFalse(g["ok1"])

    def test_tl2_un_seul_appel_partout(self):
        for rel, run in [
                ("issue-405/batt-base-high.json", "batt-base-high"),
                ("issue-405/batt-base-normal.json", "batt-base-normal"),
                ("issue-405/batt-think-high.json", "batt-think-high"),
                ("issue-405/batt-think-normal.json", "batt-think-normal")]:
            g = G.grade_tl2(_test(rel, run, "prompts", "TL2_tools_meteo"))
            self.assertEqual(g["n"], 1, run)
            self.assertTrue(g["ok1"], run)
            self.assertFalse(g["ok2"], run)
            self.assertEqual(g["score"], 0.25, run)

    def test_formes_alternatives(self):
        t = {"content": "", "tool_calls": [
            {"name": "read_file",
             "arguments": {"path": "/etc/bc250/uma-size"}},
            {"name": "run_command", "args":
             {"command": "cat /sys/class/drm/card0/device/mem_info_gtt_total"}}]}
        g = G.grade_t2(t)
        self.assertEqual(g["score"], 1.0)

    def test_texte_en_plus_deux_bons_appels(self):
        t = {"content": "Voici les résultats.", "tool_calls": [
            _appel("read_file", {"path": "/etc/bc250/uma-size"}),
            _appel("run_command",
                   {"command": "cat /sys/class/drm/card0/device/mem_info_gtt_total"})]}
        self.assertEqual(G.grade_t2(t)["score"], 0.75)

    def test_aucun_appel_zero(self):
        self.assertEqual(G.grade_t2({"content": "rien"})["score"], 0.0)

    def test_arguments_non_json(self):
        t = {"content": "", "tool_calls": [
            {"function": {"name": "read_file", "arguments": "pas du json"}}]}
        g = G.grade_t2(t)
        self.assertFalse(g["ok1"])
        self.assertEqual(g["score"], 0.25)


class TestT2Sequentiel(unittest.TestCase):
    def test_deux_tours_corrects_un(self):
        tours = [
            {"tool_calls": [_appel("read_file",
                                   {"path": "/etc/bc250/uma-size"})]},
            {"tool_calls": [_appel(
                "run_command",
                {"command": "cat /sys/class/drm/card0/device/mem_info_gtt_total"})]},
        ]
        g = G.grade_t2_sequentiel(tours)
        self.assertEqual(g["score"], 1.0)
        self.assertEqual(g["mode"], "sequentiel")

    def test_un_tour_puis_rien_demi_point(self):
        tours = [{"tool_calls": [_appel("read_file",
                                        {"path": "/etc/bc250/uma-size"})]}]
        g = G.grade_t2_sequentiel(tours)
        self.assertTrue(g["ok1"])
        self.assertEqual(g["score"], 0.5)

    def test_ordre_inverse_zero(self):
        tours = [
            {"tool_calls": [_appel(
                "run_command",
                {"command": "cat /sys/class/drm/card0/device/mem_info_gtt_total"})]},
            {"tool_calls": [_appel("read_file",
                                   {"path": "/etc/bc250/uma-size"})]},
        ]
        self.assertEqual(G.grade_t2_sequentiel(tours)["score"], 0.0)

    def test_parallele_des_le_tour_un_accepte(self):
        tours = [{"content": "", "tool_calls": [
            _appel("read_file", {"path": "/etc/bc250/uma-size"}),
            _appel("run_command",
                   {"command": "cat /sys/class/drm/card0/device/mem_info_gtt_total"})]}]
        g = G.grade_t2_sequentiel(tours)
        self.assertEqual(g["score"], 1.0)
        self.assertEqual(g["mode"], "parallele-des-le-tour-1")


class TestR2(unittest.TestCase):
    def test_latex_base_high_corrige(self):
        # #405 §9 : 128{,}9 km — l'ancien regex lisait 128 et 9 (0,5 auto).
        t = _test("issue-405/batt-base-high.json", "batt-base-high",
                  "prompts", "R2_math_trains")
        g = G.grade_r2(t)
        self.assertTrue(g["dist_128_89"] and g["dist_111_11"])
        self.assertEqual(g["score"], 1.0)

    def test_normalisation_minimale(self):
        self.assertIn(128.9, G.extraire_nombres("environ 128{,}9 km"))
        self.assertIn(1240.5, G.extraire_nombres("total 1\\,240,5 EUR"))
        self.assertEqual(
            G.grade_r2({"content": "10h36 : 128{,}9 km et 111{,}1 km."})["score"],
            1.0)

    def test_distances_fausses_demi_point(self):
        g = G.grade_r2({"content": "Ils se croisent à 10:36, après "
                                   "100 km et 140 km."})
        self.assertEqual(g["score"], 0.5)


class TestT4(unittest.TestCase):
    def test_faux_verrou_dory2_reconstruit(self):
        # grade_b donnait 1,0 à ce code (#240 §4.3) : verrou-méthode recréé.
        g = G.grade_t4({"content": T4_FAUX_VERROU}, timeout_s=15)
        self.assertEqual(g["fake_lock_methods"], ["_lock"])
        self.assertFalse(g["lock_shared"])
        self.assertFalse(g["lock"])
        self.assertFalse(g["exec_ok"])
        self.assertLessEqual(g["score"], 0.5)
        erreurs = (g["exec_detail"] or {}).get("errors") or {}
        self.assertIn("threads", erreurs)

    def test_faux_verrou_detecte_sans_exec(self):
        g = G.grade_t4({"content": T4_FAUX_VERROU}, executer=False)
        self.assertFalse(g["lock"])
        self.assertLessEqual(g["score"], 0.5)

    def test_vrai_verrou_reconstruit(self):
        g = G.grade_t4({"content": T4_VRAI_VERROU}, timeout_s=15)
        self.assertTrue(g["lock_shared"] and g["lock_used"])
        self.assertTrue(g["exec_ok"])
        self.assertEqual(g["score"], 1.0)

    def test_code_reel_iq1s_un(self):
        t = _test("issue-372/qual-qwen4-iq1s.json", "qwen4-iq1s",
                  "tests", "T4_code")
        g = G.grade_t4(t, timeout_s=15)
        self.assertTrue(g["exec_ok"])
        self.assertEqual(g["score"], 1.0)

    def test_code_reel_reap_explication_en_demi_point(self):
        t = _test("issue-372/qual-reap-iq4xs.json", "reap-iq4xs",
                  "tests", "T4_code")
        g = G.grade_t4(t, timeout_s=15)
        self.assertTrue(g["lock"] and g["exec_ok"])
        self.assertFalse(g["fr_expl"])
        self.assertEqual(g["score"], 0.5)

    def test_verrou_local_dans_record_non_partage(self):
        code = T4_VRAI_VERROU.replace(
            "        self.lock = threading.Lock()\n", "")
        code = code.replace("        with self.lock:",
                            "        verrou = threading.Lock()\n"
                            "        with verrou:")
        g = G.grade_t4({"content": code}, executer=False)
        self.assertFalse(g["lock_shared"])
        self.assertFalse(g["lock"])


class TestRejeuComplet(unittest.TestCase):
    """Totaux attendus = revue manuelle #405 §9 et notes publiées #372."""

    def test_405_totaux_ajustes(self):
        attendus = {
            "batt-base-high.json": ("batt-base-high", 8.25),
            "batt-base-normal.json": ("batt-base-normal", 8.5),
            "batt-think-high.json": ("batt-think-high", 7.5),
            "batt-think-normal.json": ("batt-think-normal", 7.5),
        }
        for rel, (run, total) in attendus.items():
            res = G.grade_all(_json(f"issue-405/{rel}"), timeout_s=15)
            self.assertEqual(res[run]["total_max"], 10, rel)
            self.assertEqual(res[run]["total"], total, rel)

    def test_372_totaux_publies(self):
        for rel, run, total in [
                ("qual-qwen4-iq1s.json", "qwen4-iq1s", 4.25),
                ("qual-reap-iq4xs.json", "reap-iq4xs", 1.25),
                ("qual-reap-q4km.json", "reap-q4km", 1.25)]:
            res = G.grade_all(_json(f"issue-372/{rel}"), timeout_s=15)
            self.assertEqual(res[run]["total"], total, rel)

    def test_217_total_et_coherence(self):
        res = G.grade_all(_json("bench-loyal-results-217.json"),
                          timeout_s=15)
        r = res["loyal-6gb"]
        self.assertEqual(r["total_max"], 5)
        self.assertEqual(
            r["total"],
            round(sum(g["score"] for g in r["grades"].values()), 4))

    def test_r1_j1_c1_reels(self):
        r1 = G.grade_r1(_test("issue-405/batt-base-normal.json",
                              "batt-base-normal", "prompts",
                              "R1_logique_boites"))
        self.assertEqual(r1["score"], 1.0)
        j1 = G.grade_j1(_test("issue-405/batt-base-high.json",
                              "batt-base-high", "prompts",
                              "J1_json_factures"))
        self.assertEqual(j1["score"], 1.0)
        c1 = G.grade_c1(_test("issue-405/batt-base-high.json",
                              "batt-base-high", "prompts",
                              "C1_code_intervalles"), timeout_s=15)
        self.assertEqual(c1["passed"], 4)
        self.assertEqual(c1["score"], 1.0)


class TestCLIJsonl(unittest.TestCase):
    def test_main_jsonl_sans_exec(self):
        with tempfile.TemporaryDirectory() as tmp:
            sortie = pathlib.Path(tmp) / "verdicts.jsonl"
            rc = G.main(["--sans-exec",
                         str(RAW / "issue-372/qual-qwen4-iq1s.json"),
                         "--jsonl", str(sortie)])
            self.assertEqual(rc, 0)
            lignes = [json.loads(l)
                      for l in sortie.read_text(encoding="utf-8").splitlines()
                      if l.strip()]
            self.assertEqual(len(lignes), 1)
            rec = lignes[0]
            self.assertEqual(rec["run"], "qwen4-iq1s")
            self.assertEqual(rec["notateur"], "grade_qualitatif/1")
            self.assertEqual(rec["total_max"], 5)
            self.assertTrue(all("score" in g for g in rec["grades"].values()))

    def test_entree_illisible_code_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = pathlib.Path(tmp) / "vide.json"
            f.write_text("pas du json", encoding="utf-8")
            self.assertEqual(G.main([str(f)]), 2)


class TestRevue455(unittest.TestCase):
    """Findings de la revue appariée #455 (dispatcher, AnnAssign, tour 1, JSONL)."""

    def test_parallele_tour1_avec_texte_vaut_075(self):
        tours = [{"content": "Voici.", "tool_calls": [
            _appel("read_file", {"path": "/etc/bc250/uma-size"}),
            _appel("run_command",
                   {"command": "cat /sys/class/drm/card0/device/mem_info_gtt_total"})]}]
        g = G.grade_t2_sequentiel(tours)
        self.assertEqual(g["score"], 0.75)
        self.assertEqual(g["content_len"], len("Voici."))
        self.assertEqual(g["mode"], "parallele-des-le-tour-1")

    def test_grade_all_dispatche_tours_t2(self):
        data = {"runseq": {"tests": {"T2_tools": {"tours": [
            {"tool_calls": [_appel("read_file",
                                   {"path": "/etc/bc250/uma-size"})]},
            {"tool_calls": [_appel(
                "run_command",
                {"command": "cat /sys/class/drm/card0/device/mem_info_gtt_total"})]},
        ]}}}}
        res = G.grade_all(data, executer=False)
        g = res["runseq"]["grades"]["T2"]
        self.assertEqual(g["score"], 1.0)
        self.assertEqual(g["mode"], "sequentiel")

    def test_grade_all_dispatche_liste_tours_tl2(self):
        data = {"runseq": {"prompts": {"TL2_tools_meteo": [
            {"tool_calls": [_appel("get_weather",
                                   {"city": "Bordeaux", "unit": "celsius"})]},
            {"tool_calls": [_appel("get_time",
                                   {"timezone": "Europe/Paris"})]},
        ]}}}
        res = G.grade_all(data, executer=False)
        self.assertEqual(res["runseq"]["grades"]["TL2"]["score"], 1.0)

    def test_grade_all_tours_sur_t3_erreur_explicite(self):
        data = {"runseq": {"tests": {"T3_synthese": {"tours": [
            {"content": "x"}]}}}}
        g = G.grade_all(data, executer=False)["runseq"]["grades"]["T3"]
        self.assertEqual(g["score"], 0.0)
        self.assertIn("non supportee", g["error"])

    def test_grade_t2_direct_dispatche_tours(self):
        g = G.grade_t2({"tours": [
            {"tool_calls": [_appel("read_file",
                                   {"path": "/etc/bc250/uma-size"})]}]})
        self.assertTrue(g["ok1"])
        self.assertEqual(g["score"], 0.5)

    def test_cli_sequentiel_jsonl(self):
        data = {"runseq": {"tests": {"T2_tools": {"tours": [
            {"tool_calls": [_appel("read_file",
                                   {"path": "/etc/bc250/uma-size"})]},
            {"tool_calls": [_appel(
                "run_command",
                {"command": "cat /sys/class/drm/card0/device/mem_info_gtt_total"})]},
        ]}}}}
        with tempfile.TemporaryDirectory() as tmp:
            entree = pathlib.Path(tmp) / "seq.json"
            sortie = pathlib.Path(tmp) / "v.jsonl"
            entree.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(
                G.main(["--sans-exec", str(entree), "--jsonl", str(sortie)]), 0)
            rec = json.loads(sortie.read_text(encoding="utf-8").strip())
            self.assertEqual(rec["grades"]["T2"]["score"], 1.0)
            self.assertEqual(rec["grades"]["T2"]["mode"], "sequentiel")

    def test_verrou_annote_annassign(self):
        code = T4_VRAI_VERROU.replace(
            "self.lock = threading.Lock()",
            "self.lock: threading.Lock = threading.Lock()")
        self.assertIn("self.lock: threading.Lock", code)
        analyse = G._analyse_ast_t4(G._extraire_bloc_code(code))
        self.assertTrue(analyse["lock_shared"])
        g = G.grade_t4({"content": code}, executer=False)
        self.assertTrue(g["lock"])
        self.assertEqual(g["score"], 1.0)

    def test_run_erreur_present_dans_jsonl(self):
        data = {"runE": {"error": "boom serveur"}}
        with tempfile.TemporaryDirectory() as tmp:
            entree = pathlib.Path(tmp) / "err.json"
            sortie = pathlib.Path(tmp) / "v.jsonl"
            entree.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(
                G.main(["--sans-exec", str(entree), "--jsonl", str(sortie)]), 0)
            lignes = sortie.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lignes), 1)
            rec = json.loads(lignes[0])
            self.assertEqual(rec["run"], "runE")
            self.assertEqual(rec["total_max"], 0)
            self.assertIn("boom serveur", rec["erreur"])



if __name__ == "__main__":
    unittest.main()