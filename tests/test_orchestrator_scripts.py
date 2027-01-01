"""Scripts hors dépôt `.orchestrator/` durcis par #454 : tests hors carte.

`card-preflight.py` et `bc250-admin.py` vivent dans
`C:\\Users\\elekt\\Projets\\BC250\\.orchestrator\\` (gitignored, jamais
commités) : ces tests les importent par chemin depuis le worktree et sont
**ignorés proprement (skip) si ces scripts sont absents** d'un clone nu du
dépôt — la suite reste ainsi verte partout. Aucun SSH réel, aucun accès
réseau : collectes simulées, gateway factice. Un sentinelle factice
vérifie qu'aucune clé ne peut entrer dans maintenance-audit.jsonl.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

RACINE = pathlib.Path(__file__).resolve().parents[1]


def _trouver_orchestrator():
    """Localise .orchestrator (hors dépôt) depuis un checkout ou un worktree.

    Ordre : $BC250_ORCHESTRATOR_DIR, parent du checkout principal (git
    common dir du worktree -> dépôt bc250-ansible -> projet parent),
    parent de ce dépôt, chemin projet connu de cette machine.
    """
    import os
    candidats = []
    if os.environ.get("BC250_ORCHESTRATOR_DIR"):
        candidats.append(pathlib.Path(os.environ["BC250_ORCHESTRATOR_DIR"]))
    try:
        proc = subprocess.run(
            ["git", "-C", str(RACINE), "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, timeout=15)
        if proc.returncode == 0 and proc.stdout.strip():
            commun = pathlib.Path(proc.stdout.strip())
            if not commun.is_absolute():
                commun = (RACINE / commun).resolve()
            candidats.append(commun.resolve().parent.parent / ".orchestrator")
    except Exception:
        pass
    candidats.append(RACINE.parent / ".orchestrator")
    candidats.append(pathlib.Path(r"C:\Users\elekt\Projets\BC250\.orchestrator"))
    for candidat in candidats:
        if (candidat / "card-preflight.py").exists():
            return candidat
    return candidats[0]


ORCH = _trouver_orchestrator()
SCRIPT_PREFLIGHT = ORCH / "card-preflight.py"
SCRIPT_ADMIN = ORCH / "bc250-admin.py"
SCRIPTS_PRESENT = SCRIPT_PREFLIGHT.exists() and SCRIPT_ADMIN.exists()


def _charger(nom, chemin):
    spec = importlib.util.spec_from_file_location(nom, chemin)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _modules():
    preflight = _charger("card_preflight_sous_test_454", SCRIPT_PREFLIGHT)
    admin = _charger("bc250_admin_sous_test_454", SCRIPT_ADMIN)
    return preflight, admin


GIB = 1024 ** 3


def _sortie_remote(*, var_free=30_000_000_000, boot="boot-abc", session_stop=None,
                   procs_pack=False, mem_kb=20_000_000, temp_mc=55000):
    lignes = [
        f"MemTotal: 32768000 kB",
        f"MemAvailable: {mem_kb} kB",
        f"TEMP amdgpu temp1_input {temp_mc}",
        "TEMP k10temp temp1_input 60000",
        f"DFVAR_AVAIL {var_free}",
        f"BOOTID {boot}",
        "UPTIME_S 12345.6",
        "THERMAL_STATE NOMINAL",
        "NVME_DEVICE /dev/nvme0n1",
        "NVME critical_warning : 0x00",
        "NVME unsafe_shutdowns : 7",
        "NVME media_errors : 0",
    ]
    if session_stop is not None:
        lignes.append(f"SESSION_STOP_PRESENT {session_stop}")
    if procs_pack:
        lignes.append("PROC 111 /x/llama-server -m NVIDIA-Nemotron-3.5-Bolt-E4B.gguf")
        lignes.append("PROC 222 /x/llama-server -m bge-m3-q8_0.gguf")
    return "\n".join(lignes) + "\n"


def _etat(var_free=30_000_000_000, boot="boot-abc", session_stop=None):
    return {
        "var_free_bytes": var_free,
        "boot_id": boot,
        "uptime_s": 12345.6,
        "thermal_state": "NOMINAL",
        "session_stop": session_stop,
        "nvme": {"device": "/dev/nvme0n1", "unsafe_shutdowns": 7},
    }


class HorlogeFactice:
    def __init__(self, pas=10.0):
        self.t = 0.0
        self.pas = float(pas)

    def __call__(self):
        courant = self.t
        self.t += self.pas
        return courant


@unittest.skipUnless(SCRIPTS_PRESENT, "scripts .orchestrator absents (clone nu)")
class TestPreflightParsing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preflight, _admin = _modules()

    def test_parse_card_state_complet(self):
        etat = self.preflight.parse_card_state(_sortie_remote())
        self.assertEqual(etat["var_free_bytes"], 30_000_000_000)
        self.assertEqual(etat["boot_id"], "boot-abc")
        self.assertEqual(etat["uptime_s"], 12345.6)
        self.assertEqual(etat["thermal_state"], "NOMINAL")
        self.assertIsNone(etat["session_stop"])
        self.assertEqual(etat["nvme"]["unsafe_shutdowns"], 7)
        self.assertEqual(etat["nvme"]["critical_warning"], 0)
        self.assertEqual(etat["nvme"]["media_errors"], 0)

    def test_parse_card_state_vide(self):
        etat = self.preflight.parse_card_state("")
        self.assertIsNone(etat["var_free_bytes"])
        self.assertIsNone(etat["boot_id"])
        self.assertEqual(etat["nvme"], {})

    def test_session_stop_present_dans_parse(self):
        etat = self.preflight.parse_card_state(
            _sortie_remote(session_stop="2027-01-02T00:00:00Z SESSION_STOP reason=edge_spike_93C"))
        self.assertIn("edge_spike_93C", etat["session_stop"])

    def test_evaluate_cas_nominal_ready(self):
        mem = {"MemAvailable": 20 * GIB, "MemTotal": 32 * GIB}
        temps = [{"sensor": "amdgpu", "input": "temp1_input", "c": 55.0}]
        ready, reasons, info = self.preflight.evaluate_preflight(
            mem=mem, temps=temps, procs=[], card_state=_etat())
        self.assertTrue(ready, reasons)
        self.assertEqual(reasons, [])
        self.assertFalse(info["pack_only"])

    def test_var_insuffisant_bloquant(self):
        mem = {"MemAvailable": 20 * GIB}
        ready, reasons, _info = self.preflight.evaluate_preflight(
            mem=mem, temps=[], procs=[], card_state=_etat(var_free=10 * GIB))
        self.assertFalse(ready)
        self.assertTrue(any("var libre" in r for r in reasons), reasons)

    def test_var_illisible_bloquant_puis_desactivable(self):
        mem = {"MemAvailable": 20 * GIB}
        ready, reasons, _ = self.preflight.evaluate_preflight(
            mem=mem, temps=[], procs=[], card_state=_etat(var_free=None))
        self.assertFalse(ready)
        self.assertTrue(any("var libre illisible" in r for r in reasons), reasons)
        ready2, reasons2, _ = self.preflight.evaluate_preflight(
            mem=mem, temps=[], procs=[], card_state=_etat(var_free=None),
            min_var_gb=0)
        self.assertTrue(ready2, reasons2)

    def test_session_stop_bloquant_meme_pack_only(self):
        mem = {"MemAvailable": 3 * GIB}  # pack_only tolère la mémoire basse
        procs = ["llama-server -m NVIDIA-Nemotron-3.5-Bolt-E4B.gguf"]
        ready, reasons, info = self.preflight.evaluate_preflight(
            mem=mem,
            temps=[{"sensor": "amdgpu", "input": "temp1_input", "c": 83.0}],
            procs=procs,
            card_state=_etat(session_stop="reason=edge_sustained"))
        self.assertTrue(info["pack_only"])
        self.assertFalse(ready)
        self.assertTrue(any("SESSION_STOP" in r for r in reasons), reasons)

    def test_pack_only_sans_session_stop_reste_ready(self):
        mem = {"MemAvailable": 3 * GIB}
        procs = ["llama-server -m NVIDIA-Nemotron-3.5-Bolt-E4B.gguf"]
        ready, reasons, info = self.preflight.evaluate_preflight(
            mem=mem,
            temps=[{"sensor": "amdgpu", "input": "temp1_input", "c": 83.0}],
            procs=procs, card_state=_etat())
        self.assertTrue(info["pack_only"])
        self.assertTrue(ready, reasons)

    def test_boot_id_mismatch_bloquant(self):
        mem = {"MemAvailable": 20 * GIB}
        ready, reasons, _ = self.preflight.evaluate_preflight(
            mem=mem, temps=[], procs=[], card_state=_etat(boot="boot-NEW"),
            expect_boot_id="boot-OLD")
        self.assertFalse(ready)
        self.assertTrue(any("boot_id changé" in r for r in reasons), reasons)
        ready2, _, _ = self.preflight.evaluate_preflight(
            mem=mem, temps=[], procs=[], card_state=_etat(boot="boot-OLD"),
            expect_boot_id="boot-OLD")
        self.assertTrue(ready2)

    def test_boot_id_illisible_bloquant_si_attendu(self):
        # Revue #454 : expect_boot_id fourni + boot_id None/vide => fail-closed
        # (avant : ready=true, fail-open).
        mem = {"MemAvailable": 20 * GIB}
        for boot_absent in (None, ""):
            ready, reasons, _ = self.preflight.evaluate_preflight(
                mem=mem, temps=[], procs=[], card_state=_etat(boot=boot_absent),
                expect_boot_id="boot-OLD")
            self.assertFalse(ready, boot_absent)
            self.assertTrue(any("boot_id illisible" in r for r in reasons), reasons)
        # Sans attente explicite, l'absence reste informative (logique historique).
        ready2, reasons2, _ = self.preflight.evaluate_preflight(
            mem=mem, temps=[], procs=[], card_state=_etat(boot=None))
        self.assertTrue(ready2, reasons2)

    def test_non_pack_bloquant(self):
        mem = {"MemAvailable": 20 * GIB}
        ready, reasons, _ = self.preflight.evaluate_preflight(
            mem=mem, temps=[],
            procs=["llama-server -m Muse-Glimmer.gguf"],
            card_state=_etat())
        self.assertFalse(ready)
        self.assertTrue(any("non-pack" in r for r in reasons), reasons)

    def test_help_affiche_min_var_gb(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PREFLIGHT), "--help"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--min-var-gb", proc.stdout)
        self.assertIn("--no-wake", proc.stdout)


@unittest.skipUnless(SCRIPTS_PRESENT, "scripts .orchestrator absents (clone nu)")
class TestWait0(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _pf, cls.admin = _modules()

    def test_http500_puis_ok_distinction(self):
        reponses = iter([
            (500, "boom"),
            (500, "boom"),
            (200, {"active_requests": 2, "maintenance": {"enabled": True}}),
            (200, {"active_requests": 0, "maintenance": {"enabled": True}}),
        ])
        logs = []
        ok, motif = self.admin.wait_for_zero(
            fetch_status=lambda: next(reponses), limit_s=900, poll_s=10,
            sleep_fn=lambda _s: None, log_fn=logs.append)
        self.assertTrue(ok, motif)
        self.assertEqual(motif, "active_requests=0")
        self.assertEqual(sum("ERREUR" in l for l in logs), 2)

    def test_http500_persistant_echec_explicite(self):
        appels = []

        def fetch():
            appels.append(1)
            return 500, "boom"

        ok, motif = self.admin.wait_for_zero(
            fetch_status=fetch, limit_s=900, poll_s=10,
            sleep_fn=lambda _s: None, log_fn=lambda _l: None,
            max_http_errors=3)
        self.assertFalse(ok)
        self.assertIn("gateway_http_error", motif)
        self.assertIn("500", motif)
        self.assertEqual(len(appels), 3)

    def test_reseau_none_puis_ok(self):
        reponses = iter([(None, "timeout"), (200, {"active_requests": 0})])
        ok, motif = self.admin.wait_for_zero(
            fetch_status=lambda: next(reponses), limit_s=900, poll_s=10,
            sleep_fn=lambda _s: None, log_fn=lambda _l: None)
        self.assertTrue(ok, motif)

    def test_busy_timeout_explicite(self):
        horloge = HorlogeFactice(pas=10.0)
        ok, motif = self.admin.wait_for_zero(
            fetch_status=lambda: (200, {"active_requests": 2}),
            limit_s=25, poll_s=10, sleep_fn=lambda _s: None,
            monotonic_fn=horloge, log_fn=lambda _l: None)
        self.assertFalse(ok)
        self.assertIn("timeout", motif)
        self.assertIn("active_requests=2", motif)


@unittest.skipUnless(SCRIPTS_PRESENT, "scripts .orchestrator absents (clone nu)")
class TestRestoreEtAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preflight, cls.admin = _modules()

    def _fakes(self, appels, start_ok=True, health_code="200"):
        def run_ssh(host, cmd):
            appels.append(("ssh", host, cmd))
            if "start llama-swap" in cmd:
                return ("active\n" if start_ok else "inactive\n", "", True, "")
            if "8080/health" in cmd:
                return (health_code, "", True, "")
            return "", "", False, "?"

        def gateway(path, key=None, payload=None, timeout=15):
            appels.append(("gw", path, payload))
            if path == "/admin/maintenance":
                return 200, {"maintenance": {"enabled": False}}
            if path == "/health":
                return 200, {"status": "ok"}
            if path == "/admin/status":
                return 200, {"maintenance": {"enabled": False}, "active_requests": 0}
            return 404, {}

        def preflight_fn(host):
            appels.append(("preflight", host))
            return {"ready": True, "reasons": []}

        return run_ssh, gateway, preflight_fn

    def test_restore_sequence_complete_mockee(self):
        with tempfile.TemporaryDirectory() as tmp:
            appels = []
            run_ssh, gateway, pf = self._fakes(appels)
            audit_path = pathlib.Path(tmp) / "maintenance-audit.jsonl"
            logs = []
            ok, steps = self.admin.restore(
                key="SENTINEL-SECRET-KEY", host="bc250",
                call_fn=gateway, run_ssh_fn=run_ssh, preflight_fn=pf,
                audit_path=audit_path, actor="testeur",
                sleep_fn=lambda _s: None, log_fn=logs.append)
            self.assertTrue(ok, logs)
            self.assertEqual(
                steps,
                ["start_llama_swap", "card_health_8080", "maint_off",
                 "gateway_verify", "preflight_summary"])
            # Ordre global : ssh start, ssh health, maint-off, /health, /admin/status, preflight.
            kinds = [a[0] if a[0] != "gw" else a[1] for a in appels]
            self.assertIn("start llama-swap", appels[0][2])
            self.assertIn("/admin/maintenance", kinds)
            self.assertLess(kinds.index("/admin/maintenance"), kinds.index("/health"))
            self.assertLess(kinds.index("/health"), kinds.index("/admin/status"))
            self.assertEqual(appels[-1][0], "preflight")
            # Revue #454 : le maint-off de restore envoie bien {"enabled": False}.
            appels_maint = [a for a in appels if a[0] == "gw" and a[1] == "/admin/maintenance"]
            self.assertEqual(len(appels_maint), 1)
            self.assertEqual(appels_maint[0][2], {"enabled": False})
            # Audit : aucune clé, événements présents.
            texte = audit_path.read_text(encoding="utf-8")
            self.assertNotIn("SENTINEL-SECRET-KEY", texte)
            entrees = [json.loads(l) for l in texte.splitlines() if l.strip()]
            evenements = [e["event"] for e in entrees]
            self.assertIn("maint_off", evenements)
            self.assertIn("restore_result", evenements)
            self.assertTrue(all(e["actor"] == "testeur" for e in entrees))

    def test_restore_start_echec_arrete_avant_maint_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            appels = []
            run_ssh, gateway, pf = self._fakes(appels, start_ok=False)
            ok, steps = self.admin.restore(
                key="SENTINEL-SECRET-KEY", call_fn=gateway, run_ssh_fn=run_ssh,
                preflight_fn=pf,
                audit_path=pathlib.Path(tmp) / "audit.jsonl",
                sleep_fn=lambda _s: None, log_fn=lambda _l: None)
            self.assertFalse(ok)
            self.assertEqual(steps, ["start_llama_swap"])
            self.assertFalse(any(a[0] == "gw" for a in appels))

    def test_restore_health_8080_echec_pas_de_maint_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            appels = []
            run_ssh, gateway, pf = self._fakes(appels, health_code="000")
            ok, steps = self.admin.restore(
                key="SENTINEL-SECRET-KEY", call_fn=gateway, run_ssh_fn=run_ssh,
                preflight_fn=pf,
                audit_path=pathlib.Path(tmp) / "audit.jsonl",
                sleep_fn=lambda _s: None, log_fn=lambda _l: None,
                health_attempts=2, health_poll_s=0)
            self.assertFalse(ok)
            self.assertEqual(steps, ["start_llama_swap", "card_health_8080"])
            self.assertFalse(any(a[0] == "gw" and a[1] == "/admin/maintenance" for a in appels))

    def test_audit_redacte_les_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = pathlib.Path(tmp) / "audit.jsonl"
            self.admin.audit_log(
                "maint_on", audit_path=audit_path, actor="testeur",
                reason="Bearer SENTINELABC token=SENTINEL2",
                ttl_seconds=7200, result="HTTP 200")
            texte = audit_path.read_text(encoding="utf-8")
            self.assertNotIn("SENTINELABC", texte)
            self.assertNotIn("SENTINEL2", texte)
            self.assertIn("***", texte)
            entree = json.loads(texte.splitlines()[0])
            self.assertEqual(entree["ttl_seconds"], 7200)
            self.assertEqual(entree["event"], "maint_on")

    def test_audit_masque_secrets_nus_uuid_hex(self):
        # Revue #454 : sentinelles NUES (non labellisées) UUID + hex 32,
        # masquées dans maintenance-audit.jsonl comme dans _redact direct.
        uuid_nu = "123e4567-e89b-12d3-a456-426614174000"
        hex_nu = "0123456789abcdef0123456789abcdef"
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = pathlib.Path(tmp) / "maintenance-audit.jsonl"
            self.admin.audit_log(
                "maint_on", audit_path=audit_path, actor="testeur",
                reason=f"campagne {uuid_nu} puis {hex_nu} fin",
                result="HTTP 200")
            texte = audit_path.read_text(encoding="utf-8")
            self.assertNotIn(uuid_nu, texte)
            self.assertNotIn(hex_nu, texte)
            self.assertIn("***", texte)
            redige = self.admin._redact(f"{uuid_nu} {hex_nu}")
            self.assertNotIn(uuid_nu, redige)
            self.assertNotIn(hex_nu, redige)

    def test_maint_set_journalise_sans_cle(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = pathlib.Path(tmp) / "audit.jsonl"

            def gateway(_path, key=None, payload=None, timeout=15):
                return 200, {"maintenance": {"enabled": True}}

            st, _body = self.admin.maint_set(
                True, key="SENTINEL-SECRET-KEY", reason="campagne #454",
                ttl_seconds=7200, call_fn=gateway, audit_path=audit_path,
                actor="testeur")
            self.assertEqual(st, 200)
            texte = audit_path.read_text(encoding="utf-8")
            self.assertNotIn("SENTINEL", texte)
            entree = json.loads(texte.splitlines()[-1])
            self.assertEqual(entree["event"], "maint_on")
            self.assertEqual(entree["ttl_seconds"], 7200)

    def test_main_restore_dry_run_ne_recupere_pas_la_cle(self):
        tampon = io.StringIO()
        with mock.patch.object(
                self.admin.cp, "fetch_admin_key",
                side_effect=AssertionError("clé interdite en dry-run")):
            with contextlib.redirect_stdout(tampon):
                rc = self.admin.main(["restore", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("start_llama_swap", tampon.getvalue())

    def test_main_help_sans_cle(self):
        tampon = io.StringIO()
        with contextlib.redirect_stdout(tampon):
            rc = self.admin.main(["--help"])
        self.assertEqual(rc, 0)
        self.assertIn("restore", tampon.getvalue())

    def test_preflight_summary_session_stop(self):
        vus = {}

        def collect(host, remote=None):
            vus["remote"] = remote
            return _sortie_remote(session_stop="reason=edge_spike_93C"), "", True, ""

        resume = self.admin.preflight_summary("bc250", collect_fn=collect)
        self.assertFalse(resume["ready"])
        self.assertTrue(any("SESSION_STOP" in r for r in resume["reasons"]), resume)
        self.assertIn("/var/tmp/bc250-opt-audit/SESSION_STOP", vus["remote"])
        self.assertNotIn("__SESSION_STOP_PATH__", vus["remote"])

    def test_preflight_summary_injoignable(self):
        def collect(_host, remote=None):
            return "", "", False, "unreachable/asleep: ssh"

        resume = self.admin.preflight_summary("bc250", collect_fn=collect)
        self.assertFalse(resume["ready"])
        self.assertFalse(resume["reachable"])

    def test_admin_help_et_dry_run_subprocess(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_ADMIN), "--help"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("restore", proc.stdout)
        proc2 = subprocess.run(
            [sys.executable, str(SCRIPT_ADMIN), "restore", "--dry-run"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        self.assertIn("start llama-swap", proc2.stdout)


if __name__ == "__main__":
    unittest.main()