"""Harnais de sécurité GPU `scripts/bc250_bench_guard.py` : tests hors carte (#453).

Aucune commande SSH, aucun lancement GPU, aucun accès aux capteurs réels :
les échantillons sont scriptés en mémoire (`ScriptedSensors`), l'enfant est
un `python -c` factice qui dort, et `SESSION_STOP` pointe dans un bac
temporaire. Couverture : (a) pic isolé 90 °C sans coupure, (b) 88–89 °C ×2 s
→ pause + reprise auto sans SESSION_STOP, (c) 90 °C ×3 s → SESSION_STOP +
enfant tué + run suivant refusé rc 99, (d) 93 °C ×1 s → SESSION_STOP,
(e) MemAvailable < 300 Mo → SESSION_STOP, (f) power_w/sclk_mhz normalisés,
(g) bench_candidat refuse si SESSION_STOP présent, (h) boot_id changé.
"""

from __future__ import annotations

import csv
import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest

RACINE = pathlib.Path(__file__).resolve().parents[1]
SCRIPT_GUARD = RACINE / "scripts" / "bc250_bench_guard.py"
SCRIPT_CANDIDAT = RACINE / "scripts" / "bench_candidat.py"


def _charger(nom, chemin):
    spec = importlib.util.spec_from_file_location(nom, chemin)
    module = importlib.util.module_from_spec(spec)
    # Requis par dataclasses + annotations futures hors sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


guard = _charger("bc250_bench_guard_sous_test", SCRIPT_GUARD)
candidat = _charger("bench_candidat_sous_test_453", SCRIPT_CANDIDAT)


def echantillon(edge=70.0, tctl=70.0, power_w=120.0, sclk_mhz=1185.0,
                memavail_kb=8_000_000, thermal_state="", boot_id="boot-A",
                utc="2027-01-02T00:00:00Z"):
    return guard.SensorSample(
        utc=utc, epoch_s=0.0, edge_c=edge, tctl_c=tctl, power_w=power_w,
        sclk_mhz=sclk_mhz, memavail_kb=memavail_kb,
        thermal_state=thermal_state, boot_id=boot_id,
    )


class ScriptedSensors:
    """Lecteur pas-à-pas : séquence scriptée, puis dernier échantillon répété."""

    def __init__(self, sequence):
        if not sequence:
            raise ValueError("séquence vide")
        self.sequence = list(sequence)
        self.index = 0
        self.appels = 0

    def __call__(self):
        self.appels += 1
        e = self.sequence[min(self.index, len(self.sequence) - 1)]
        self.index += 1
        return e


def config_test(tmp, **surcharges):
    kwargs = {
        "session_stop_path": str(pathlib.Path(tmp) / "SESSION_STOP"),
        "poll_s": 0.01,
        "kill_grace_s": 1.0,
        "run_timeout_s": 30.0,
        "waitcool_timeout_s": 5.0,
    }
    kwargs.update(surcharges)
    return guard.GuardConfig(**kwargs)


class TestCapteursEtCsv(unittest.TestCase):
    def test_f_normalisation_power_sclk_mem_thermal_boot(self):
        with tempfile.TemporaryDirectory() as tmp:
            racine = pathlib.Path(tmp)
            fichiers = {
                "edge": "88000\n",
                "tctl": "79000\n",
                "power": "164546000\n",
                "sclk": "0: 500Mhz\n1: 1185Mhz *\n",
                "meminfo": "MemTotal: 32000000 kB\nMemAvailable: 123456 kB\n",
                "thermal": "NOMINAL\n",
                "boot": "test-boot-id\n",
            }
            chemins = {}
            for nom, contenu in fichiers.items():
                p = racine / nom
                p.write_text(contenu, encoding="utf-8")
                chemins[nom] = str(p)
            capteurs = guard.SensorPaths(
                edge_temp=chemins["edge"], tctl_temp=chemins["tctl"],
                power=chemins["power"], sclk=chemins["sclk"],
                meminfo=chemins["meminfo"], thermal_state=chemins["thermal"],
                boot_id=chemins["boot"],
            )
            e = guard.read_sensors(capteurs, epoch_s=0)
            self.assertEqual(e.utc, "1970-01-01T00:00:00Z")
            self.assertAlmostEqual(e.edge_c, 88.0)
            self.assertAlmostEqual(e.tctl_c, 79.0)
            # µW → W : 164546000 µW = 164.546 W (pas la valeur brute µW).
            self.assertAlmostEqual(e.power_w, 164.546, places=6)
            # Ligne marquée * préférée, index DPM (0:/1:) jamais lu comme MHz.
            self.assertEqual(e.sclk_mhz, 1185)
            self.assertEqual(e.memavail_kb, 123456)
            self.assertEqual(e.thermal_state, "NOMINAL")
            self.assertEqual(e.boot_id, "test-boot-id")

            csv_path = racine / "monitor.csv"
            with guard.SensorCsvLogger(csv_path) as logger:
                logger.write(e)
            lignes = csv_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lignes[0], ",".join(guard.CSV_COLUMNS))
            reader = csv.DictReader(lignes)
            self.assertEqual(reader.fieldnames, guard.CSV_COLUMNS)
            row = next(reader)
            self.assertAlmostEqual(float(row["power_w"]), 164.5, places=1)
            self.assertEqual(float(row["sclk_mhz"]), 1185)

    def test_sclk_sans_etoile_premiere_frequence(self):
        self.assertEqual(guard.parse_sclk_mhz("0: 900Mhz\n1: 1185Mhz\n"), 900)
        self.assertIsNone(guard.parse_sclk_mhz("rien\n"))
        self.assertIsNone(guard.parse_sclk_mhz(""))

    def test_capteur_absent_ne_casse_pas_la_lecture(self):
        with tempfile.TemporaryDirectory() as tmp:
            absent = str(pathlib.Path(tmp) / "absent")
            capteurs = guard.SensorPaths(
                edge_temp=absent, tctl_temp=absent, power=absent, sclk=absent,
                meminfo=absent, thermal_state=absent, boot_id=absent,
            )
            e = guard.read_sensors(capteurs, epoch_s=0)
            self.assertIsNone(e.edge_c)
            self.assertIsNone(e.memavail_kb)
            self.assertEqual(e.thermal_state, "")


class TestGuardEngine(unittest.TestCase):
    def _engine(self, tmp, horloge=None, **kw):
        return guard.GuardEngine(
            config_test(tmp, **kw),
            now_fn=(lambda: horloge[0]) if horloge is not None else None,
        )

    def test_a_pic_isole_90c_1s_ne_coupe_pas(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            self.assertIsNone(eng.feed(echantillon(edge=90.0)))
            self.assertIsNone(eng.feed(echantillon(edge=85.0)))
            # Deux échantillons à 90 puis retombée : ni pause ni stop.
            self.assertIsNone(eng.feed(echantillon(edge=90.0)))
            self.assertIsNone(eng.feed(echantillon(edge=90.0)))
            self.assertIsNone(eng.feed(echantillon(edge=80.0)))

    def test_b_88_89c_2s_pause_sans_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            self.assertIsNone(eng.feed(echantillon(edge=88.0)))
            ev = eng.feed(echantillon(edge=89.0))
            self.assertIsNotNone(ev)
            self.assertEqual(ev.kind, "pause")
            self.assertIn("edge_pause", ev.reason)
            self.assertEqual(eng.pause_count, 1)

    def test_pause_tctl_86_87_puis_stop_88x2(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            self.assertIsNone(eng.feed(echantillon(tctl=86.0)))
            ev = eng.feed(echantillon(tctl=87.0))
            self.assertEqual(ev.kind, "pause")
            eng2 = self._engine(tmp)
            self.assertIsNone(eng2.feed(echantillon(tctl=88.0)))
            ev2 = eng2.feed(echantillon(tctl=88.0))
            self.assertEqual(ev2.kind, "stop")
            self.assertIn("tctl_sustained", ev2.reason)

    def test_c_moteur_90cx3_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            self.assertIsNone(eng.feed(echantillon(edge=90.0)))
            # Bande STOP prioritaire : pas de pause au 2e échantillon à 90 °C.
            self.assertIsNone(eng.feed(echantillon(edge=90.0)))
            ev = eng.feed(echantillon(edge=90.0))
            self.assertEqual(ev.kind, "stop")
            self.assertIn("edge_sustained", ev.reason)

    def test_d_pic_dur_93c_stop_immediat(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            ev = eng.feed(echantillon(edge=93.0))
            self.assertEqual(ev.kind, "stop")
            self.assertIn("edge_spike", ev.reason)

    def test_e_memavailable_basse_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            ev = eng.feed(echantillon(memavail_kb=200_000))  # < 300 Mio
            self.assertEqual(ev.kind, "stop")
            self.assertIn("memavail_low", ev.reason)
            self.assertIn("307200", ev.reason)

    def test_h_boot_id_change_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            self.assertIsNone(eng.feed(echantillon(boot_id="boot-A")))
            self.assertIsNone(eng.feed(echantillon(boot_id="boot-A")))
            ev = eng.feed(echantillon(boot_id="boot-B"))
            self.assertEqual(ev.kind, "stop")
            self.assertIn("boot_id_changed", ev.reason)

    def test_throttle_episodes_thermal_guard_escalade(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            self.assertIsNone(eng.feed(echantillon(thermal_state="THROTTLE")))
            self.assertIsNone(eng.feed(echantillon(thermal_state="THROTTLE")))
            self.assertIsNone(eng.feed(echantillon(thermal_state="NOMINAL")))
            self.assertIsNone(eng.feed(echantillon(thermal_state="THROTTLE")))
            self.assertIsNone(eng.feed(echantillon(thermal_state="NOMINAL")))
            ev = eng.feed(echantillon(thermal_state="THROTTLE"))
            self.assertEqual(ev.kind, "stop")
            self.assertIn("thermal_guard_throttle", ev.reason)

    def test_pauses_repetees_escaladent_en_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            horloge = [0.0]
            eng = self._engine(tmp, horloge=horloge)

            def pas(e):
                horloge[0] += 1.0
                return eng.feed(e)

            self.assertIsNone(pas(echantillon(edge=88.0)))
            self.assertEqual(pas(echantillon(edge=89.0)).kind, "pause")
            self.assertIsNone(pas(echantillon(edge=70.0)))
            self.assertIsNone(pas(echantillon(edge=88.0)))
            self.assertEqual(pas(echantillon(edge=89.0)).kind, "pause")
            self.assertIsNone(pas(echantillon(edge=70.0)))
            self.assertIsNone(pas(echantillon(edge=88.0)))
            ev = pas(echantillon(edge=89.0))
            self.assertEqual(ev.kind, "stop")
            self.assertIn("throttle_escalation", ev.reason)

    def test_cooldown_evalue_le_dur_pas_la_pause(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            self.assertIsNone(eng.observe_cooldown(echantillon(edge=88.0)))
            self.assertIsNone(eng.observe_cooldown(echantillon(edge=89.0)))
            self.assertEqual(eng.pause_count, 0)
            ev = eng.observe_cooldown(echantillon(edge=93.0))
            self.assertEqual(ev.kind, "stop")


class TestSessionStopFichier(unittest.TestCase):
    def test_ecriture_atomique_premier_stop_gagne(self):
        with tempfile.TemporaryDirectory() as tmp:
            stop = pathlib.Path(tmp) / "SESSION_STOP"
            ok = guard.write_session_stop(
                stop, "edge_spike_93C", echantillon(edge=93.0))
            self.assertTrue(ok)
            texte = stop.read_text(encoding="utf-8")
            self.assertIn("SESSION_STOP", texte)
            self.assertIn("edge_spike_93C", texte)
            self.assertIn("2027-01-02T00:00:00Z", texte)
            self.assertFalse(guard.write_session_stop(stop, "autre", None))
            self.assertIn("edge_spike_93C", stop.read_text(encoding="utf-8"))
            self.assertFalse(list(pathlib.Path(tmp).glob(".*tmp*")))


class TestTerminateProcess(unittest.TestCase):
    def test_sigterm_tue_enfant_factice(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            start_new_session=True,
        )
        try:
            rc = guard.terminate_process(proc, grace_s=2.0)
            self.assertIsNotNone(rc)
            self.assertIsNotNone(proc.poll())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


class TestRunGuarded(unittest.TestCase):
    def _fabrique_compteuse(self, appels):
        def fabrique(cmd):
            appels.append(list(cmd))
            return subprocess.Popen(cmd, start_new_session=True)
        return fabrique

    def test_b_pause_puis_reprise_auto_sans_session_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config_test(tmp)
            sequence = [
                echantillon(edge=85.0, tctl=78.0),
                echantillon(edge=88.0, tctl=80.0),
                echantillon(edge=89.0, tctl=81.0),   # pause (2 s à ≥88)
                echantillon(edge=80.0, tctl=79.0),   # cooldown insuffisant
                echantillon(edge=70.0, tctl=75.0),   # ≤72/≤80 : reprise
            ]
            appels = []
            log = []
            res = guard.run_guarded(
                [sys.executable, "-c", "import time; time.sleep(0.25)"],
                config=cfg, sensor_reader=ScriptedSensors(sequence),
                popen_factory=self._fabrique_compteuse(appels),
                waitcool=False, log_fn=log.append,
            )
            self.assertEqual(res.rc, 0, msg=f"log={log}")
            self.assertEqual(res.attempts, 2)
            self.assertEqual(len(appels), 2)
            self.assertEqual(len(res.pauses), 1)
            self.assertIn("edge_pause", res.pauses[0]["reason"])
            self.assertEqual(res.max_edge_c, 89.0)
            self.assertFalse(pathlib.Path(cfg.session_stop_path).exists())

    def test_c_90cx3_stop_tue_enfant_puis_run_suivant_rc99(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config_test(tmp)
            sequence = [echantillon(edge=90.0, tctl=84.0)] * 3
            appels = []
            log = []
            res = guard.run_guarded(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                config=cfg, sensor_reader=ScriptedSensors(sequence),
                popen_factory=self._fabrique_compteuse(appels),
                waitcool=False, log_fn=log.append,
            )
            self.assertEqual(res.rc, guard.RC_SESSION_STOP_ABORT)
            self.assertEqual(res.rc, 98)
            self.assertIn("edge_sustained", res.reason)
            self.assertEqual(res.pauses, [])
            self.assertIsNotNone(res.child_rc)
            stop = pathlib.Path(cfg.session_stop_path)
            self.assertTrue(stop.exists())
            self.assertIn("edge_sustained", stop.read_text(encoding="utf-8"))

            # Run suivant : refus immédiat rc 99, aucun enfant lancé.
            appels.clear()
            lecteur2 = ScriptedSensors([echantillon(edge=60.0, tctl=60.0)])
            res2 = guard.run_guarded(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                config=cfg, sensor_reader=lecteur2,
                popen_factory=self._fabrique_compteuse(appels),
                waitcool=False, log_fn=log.append,
            )
            self.assertEqual(res2.rc, 99)
            self.assertEqual(res2.reason, "session_stop_preexisting")
            self.assertEqual(appels, [])
            self.assertEqual(lecteur2.appels, 0)

    def test_waitcool_avant_run_et_seuils_froids(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config_test(tmp)
            self.assertEqual(cfg.waitcool_thresholds(cold=False), (62.0, 72.0))
            self.assertEqual(cfg.waitcool_thresholds(cold=True), (60.0, 65.0))
            sequence = [
                echantillon(edge=70.0, tctl=75.0),  # trop chaud (62/72)
                echantillon(edge=60.0, tctl=70.0),  # waitcool OK
            ]
            appels = []
            res = guard.run_guarded(
                [sys.executable, "-c", "pass"],
                config=cfg, sensor_reader=ScriptedSensors(sequence),
                popen_factory=self._fabrique_compteuse(appels),
                waitcool=True, log_fn=lambda _l: None,
            )
            self.assertEqual(res.rc, 0, msg=str(res))
            self.assertEqual(res.attempts, 1)
            self.assertEqual(len(appels), 1)

    def test_cli_logger_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            racine = pathlib.Path(tmp)
            csv_path = racine / "monitor.csv"
            sequence = ScriptedSensors([
                echantillon(edge=88.0), echantillon(edge=89.0),
                echantillon(edge=70.0),
            ])
            rc = guard.main(
                ["logger", "--session-stop", str(racine / "SESSION_STOP"),
                 "--csv", str(csv_path), "--poll-s", "0.01",
                 "--max-samples", "3"],
                sensor_reader=sequence,
            )
            self.assertEqual(rc, 0)
            lignes = csv_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lignes), 4)  # en-tête + 3 échantillons
            self.assertFalse((racine / "SESSION_STOP").exists())


class TestBenchCandidatSessionStop(unittest.TestCase):
    def test_g_defauts_coherents_avec_le_garde(self):
        self.assertEqual(candidat.DEFAULT_SESSION_STOP_PATH,
                         guard.DEFAULT_SESSION_STOP)
        self.assertEqual(candidat.DEFAULT_SESSION_STOP_PATH,
                         "/var/tmp/bc250-opt-audit/SESSION_STOP")

    def test_g_verifier_session_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            racine = pathlib.Path(tmp)
            self.assertIsNotNone(
                candidat.verifier_session_stop(racine / "absent"))
            self.assertIsNone(candidat.verifier_session_stop(None))
            stop = racine / "SESSION_STOP"
            stop.write_text(
                "2027-01-02T00:00:00Z SESSION_STOP reason=edge_spike_93C\n",
                encoding="utf-8")
            with self.assertRaises(candidat.SessionStopPresent) as ctx:
                candidat.verifier_session_stop(stop)
            self.assertIn("SESSION_STOP", str(ctx.exception))
            self.assertIn("edge_spike_93C", str(ctx.exception))

    def test_g_run_candidate_refuse_avant_tout_lancement(self):
        with tempfile.TemporaryDirectory() as tmp:
            racine = pathlib.Path(tmp)
            stop = racine / "SESSION_STOP"
            stop.write_text(
                "2027-01-02T00:00:00Z SESSION_STOP reason=tctl_sustained\n",
                encoding="utf-8")

            def interdit(*_args, **_kwargs):
                raise AssertionError("appel interdit après SESSION_STOP")

            record = candidat.run_candidate(
                "https://exemple.invalid/modele.gguf",
                model_id="candidat-demo",
                work_dir=str(racine / "work"),
                out_jsonl=str(racine / "verdicts.jsonl"),
                out_yaml=str(racine / "extraits.yaml"),
                session_stop_path=str(stop),
                free_bytes_fn=interdit,
                open_fn=interdit,
                mem_probe_fn=interdit,
                launcher_factory=interdit,
                now_fn=lambda: "2027-01-02T00:00:00+00:00",
            )
            self.assertEqual(record["verdict"], "rejete")
            self.assertIn("session_stop", record["reasons"])
            self.assertIn("SESSION_STOP", record["error"])
            self.assertFalse(record["ok"])
            self.assertFalse((racine / "work").exists())


if __name__ == "__main__":
    unittest.main()