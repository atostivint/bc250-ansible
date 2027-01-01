#!/usr/bin/env python3
"""Harnais de sécurité GPU versionné ``bc250-bench-guard`` (#453, #359 §6).

Remplace les scripts jetables ``/var/tmp/bc250-opt-audit/{monitor,waitcool,
run_cmd}.sh`` de la nuit du 01→02/01/2027 par un outil du dépôt, en Python
stdlib uniquement (compatible carte Bazzite et poste Windows pour les tests).
Il applique *mécaniquement* les seuils #359 §6.3, sans dépendre de la
discipline de l'opérateur du moment (le 01/01 à 22:59:23Z, edge a touché
90 °C dans #405 sans que la session soit coupée).

Logger 1 Hz
-----------
Statut capteurs lu depuis des chemins configurables (défauts carte :
``hwmon2/temp1_input`` edge, ``hwmon3/temp1_input`` Tctl,
``hwmon2/power1_average`` en µW converti en W, ``pp_dpm_sclk`` SCLK en MHz
sans index DPM — la ligne marquée ``*`` est préférée —, ``MemAvailable``
de meminfo, ``/run/bc250-thermal.state``). CSV normalisé
``utc,edge_c,tctl_c,power_w,sclk_mhz,memavail_kb,thermal_state`` écrit avec
``flush`` + ``sync`` (fsync) après chaque ligne pour survivre à un reset.

Régulation en deux étages
-------------------------
Étage 1 — throttle/pause (ajout opérateur du 02/01) : ``edge ≥ 88 °C``
(ou ``Tctl ≥ 86 °C``) pendant ≥ 2 échantillons consécutifs (1 Hz nominal)
suspend le run en cours (SIGTERM du processus de test, SIGKILL après
``kill_grace_s``), journalise la pause, attend le refroidissement
(``edge ≤ 72 °C`` et ``Tctl ≤ 80 °C``, configurables) puis relance
automatiquement le même run (``max_restarts``, défaut 2, budget temps total
optionnel). Aucun ``SESSION_STOP`` à cet étage.

Étage 2 — STOP dur de session : ``edge ≥ 90 °C`` ×3 échantillons
consécutifs, pic dur ``edge ≥ 93 °C`` (1 échantillon), ``Tctl ≥ 88 °C``
×2, ``MemAvailable < 300 Mo``, THROTTLE garde-fou ≥ 3 en 5 min
(paramétrable ; comptés : les épisodes THROTTLE du garde-fou thermique et
les pauses d'étage 1), ou ``boot_id`` changé (reset carte). Au
déclenchement : écriture *atomique* de ``SESSION_STOP`` (motif +
horodatage UTC, défaut ``/var/tmp/bc250-opt-audit/SESSION_STOP``), SIGTERM
puis SIGKILL (~5 s) du groupe de processus de test, abort définitif.

Priorité des bandes (hystérésis) : un échantillon dans la bande STOP
(``edge ≥ 90`` / ``Tctl ≥ 88``) alimente le compteur STOP et ne déclenche
pas la pause d'étage 1 ; si le compteur de pause était déjà ≥ 2 et que
l'échantillon retombe dans la bande pause (88–89 / 86–87), la pause se
déclenche alors. Ainsi 90 °C ×3 s coupe la session, 88–89 °C ×2 s met
seulement en pause, et un pic isolé à 90 °C (1 s) ne coupe rien.

Mode ``run``
------------
Refus immédiat (code retour distinct 99) si ``SESSION_STOP`` existe ;
``waitcool`` avant le run (62/72 °C bancs modèles, 60/65 °C option tirs
froids) ; timeout du run type ``timeout -k 5`` (SIGTERM puis SIGKILL après
délai) ; collecte ``max_edge``/``max_tctl``/``min_avail`` ; relance auto
après pause d'étage 1 ; abort définitif (code dédié 98) à l'étage 2 ;
lignes ``START``/``END``/``PAUSE``/``RESTART`` horodatées UTC dans un log.

Codes retour du mode ``run`` : 99 = SESSION_STOP préexistant (refus),
98 = abort étage 2 (SESSION_STOP écrit), 97 = timeout waitcool/refroidissement
ou budget temps total épuisé, 96 = budget de relances après pauses épuisé,
124 = timeout du run enfant (comme ``timeout(1)``), sinon code retour de
l'enfant terminé normalement.

Testabilité hors carte : ``sensor_reader`` injectable (dossier de capteurs
simulés ou séquence pas-à-pas), ``popen_factory`` injectable (commande
enfant factice, p. ex. ``python -c`` qui dort), horloge monotone injectable
et ``poll_s`` réduisible pour accélérer les tests.

Exemples (sur la carte, fenêtre opérateur uniquement)::

    python3 scripts/bc250_bench_guard.py logger --csv /var/tmp/bc250-opt-audit/monitor.csv
    python3 scripts/bc250_bench_guard.py run -- timeout -k 5 480 llama-bench ...
"""
from __future__ import annotations

import argparse
import csv
import glob
import os
import re
import signal
import subprocess
import sys
import time
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SESSION_STOP = "/var/tmp/bc250-opt-audit/SESSION_STOP"
DEFAULT_CSV = "/var/tmp/bc250-opt-audit/monitor.csv"

RC_SESSION_STOP_PREEXISTING = 99
RC_SESSION_STOP_ABORT = 98
RC_WAIT_OR_BUDGET_TIMEOUT = 97
RC_RESTARTS_EXHAUSTED = 96
RC_RUN_TIMEOUT = 124

#: 300 Mo en kB (300 * 1024 = 307200), comme le Patch 4 de l'audit #453.
MEM_MIN_KB_DEFAULT = 300 * 1024

CSV_COLUMNS = ["utc", "edge_c", "tctl_c", "power_w", "sclk_mhz",
               "memavail_kb", "thermal_state"]


def utcnow_iso() -> str:
    """Horodatage UTC ISO-8601 secondes, suffixe Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Capteurs
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SensorPaths:
    """Chemins des fichiers capteurs (défauts = carte BC-250)."""

    edge_temp: str = "/sys/class/hwmon/hwmon2/temp1_input"
    tctl_temp: str = "/sys/class/hwmon/hwmon3/temp1_input"
    power: str = "/sys/class/hwmon/hwmon2/power1_average"
    #: Glob accepté : le premier fichier existant (trié) est lu.
    sclk: str = "/sys/class/drm/card*/device/pp_dpm_sclk"
    meminfo: str = "/proc/meminfo"
    thermal_state: str = "/run/bc250-thermal.state"
    boot_id: str = "/proc/sys/kernel/random/boot_id"


@dataclass
class SensorSample:
    utc: str
    epoch_s: float
    edge_c: float | None = None
    tctl_c: float | None = None
    power_w: float | None = None
    sclk_mhz: float | None = None
    memavail_kb: int | None = None
    thermal_state: str = ""
    boot_id: str = ""


def _read_text(path) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _read_first_existing(pattern_or_path) -> str | None:
    """Lit un chemin ou le premier fichier d'un glob (sclk multi-cartes)."""
    text = _read_text(pattern_or_path)
    if text is not None:
        return text
    if any(ch in str(pattern_or_path) for ch in "*?["):
        for candidat in sorted(glob.glob(str(pattern_or_path))):
            text = _read_text(candidat)
            if text is not None:
                return text
    return None


def parse_sclk_mhz(texte) -> float | None:
    """Extrait la SCLK en MHz de ``pp_dpm_sclk`` sans l'index DPM.

    Lignes attendues : ``0: 1185Mhz *``. La ligne marquée ``*`` (niveau
    courant) est préférée ; sinon la première fréquence lue. Le nombre
    devant ``:`` est un index DPM, jamais une fréquence.
    """
    if not texte:
        return None
    premiere = None
    for ligne in str(texte).splitlines():
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:MHz|Mhz|mhz)", ligne)
        if not m:
            continue
        valeur = float(m.group(1))
        if premiere is None:
            premiere = valeur
        if "*" in ligne:
            return valeur
    return premiere


def _parse_int(texte):
    if texte is None:
        return None
    m = re.search(r"-?\d+", str(texte))
    return int(m.group(0)) if m else None


def _millideg_to_c(texte):
    v = _parse_int(texte)
    return None if v is None else v / 1000.0


def _microwatt_to_w(texte):
    v = _parse_int(texte)
    return None if v is None else v / 1_000_000.0


def parse_memavail_kb(texte):
    if not texte:
        return None
    m = re.search(r"^MemAvailable:\s+(\d+)\s*kB", str(texte), re.MULTILINE)
    return int(m.group(1)) if m else None


def read_sensors(paths: SensorPaths | None = None, *, epoch_s: float | None = None) -> SensorSample:
    """Lit un échantillon capteurs normalisé ; champs illisibles = ``None``."""
    paths = paths or SensorPaths()
    now = time.time() if epoch_s is None else epoch_s
    thermal = _read_first_existing(paths.thermal_state)
    boot = _read_first_existing(paths.boot_id)
    return SensorSample(
        utc=datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        epoch_s=float(now),
        edge_c=_millideg_to_c(_read_first_existing(paths.edge_temp)),
        tctl_c=_millideg_to_c(_read_first_existing(paths.tctl_temp)),
        power_w=_microwatt_to_w(_read_first_existing(paths.power)),
        sclk_mhz=parse_sclk_mhz(_read_first_existing(paths.sclk)),
        memavail_kb=parse_memavail_kb(_read_first_existing(paths.meminfo)),
        thermal_state=thermal.strip() if thermal else "",
        boot_id=boot.strip() if boot else "",
    )


# ---------------------------------------------------------------------------
# Configuration des seuils
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GuardConfig:
    session_stop_path: str = DEFAULT_SESSION_STOP
    sensors: SensorPaths = field(default_factory=SensorPaths)
    poll_s: float = 1.0
    # Étage 1 — pause/throttle (échantillons consécutifs au rythme 1 Hz).
    pause_edge_c: float = 88.0
    pause_edge_samples: int = 2
    pause_tctl_c: float = 86.0
    pause_tctl_samples: int = 2
    resume_edge_c: float = 72.0
    resume_tctl_c: float = 80.0
    # Étage 2 — STOP dur de session.
    stop_edge_c: float = 90.0
    stop_edge_samples: int = 3
    stop_edge_spike_c: float = 93.0
    stop_tctl_c: float = 88.0
    stop_tctl_samples: int = 2
    mem_min_kb: int = MEM_MIN_KB_DEFAULT
    throttle_max: int = 3
    throttle_window_s: float = 300.0
    kill_grace_s: float = 5.0
    # Attente de refroidissement avant run.
    waitcool_edge_c: float = 62.0
    waitcool_tctl_c: float = 72.0
    cold_edge_c: float = 60.0
    cold_tctl_c: float = 65.0
    waitcool_timeout_s: float = 1800.0
    # Run enfant.
    run_timeout_s: float = 480.0
    max_restarts: int = 2
    total_budget_s: float | None = None

    def waitcool_thresholds(self, cold: bool = False):
        if cold:
            return (self.cold_edge_c, self.cold_tctl_c)
        return (self.waitcool_edge_c, self.waitcool_tctl_c)


# ---------------------------------------------------------------------------
# Moteur de seuils (machine à états pure, testable pas à pas)
# ---------------------------------------------------------------------------

@dataclass
class GuardEvent:
    kind: str  # "pause" (étage 1) | "stop" (étage 2)
    reason: str
    sample: SensorSample | None = None


class GuardEngine:
    """Évalue les seuils #359 §6.3 sur une séquence d'échantillons.

    ``feed(sample)`` met à jour les compteurs d'hystérésis et renvoie un
    ``GuardEvent`` ou ``None``. ``observe_cooldown(sample)`` n'évalue que
    les conditions dures (attente de refroidissement / waitcool).
    """

    def __init__(self, config: GuardConfig | None = None, now_fn=None):
        self.config = config or GuardConfig()
        self._now = now_fn or time.monotonic
        self._boot_baseline: str | None = None
        self._edge_pause_streak = 0
        self._edge_stop_streak = 0
        self._tctl_pause_streak = 0
        self._tctl_stop_streak = 0
        self._throttle_times: deque[float] = deque()
        self._prev_throttle_state = False
        self._stop_event: GuardEvent | None = None
        self.pause_count = 0

    # -- suivi boot_id ---------------------------------------------------
    def observe_boot(self, sample: SensorSample) -> bool:
        """True si le boot_id a changé depuis le premier échantillon vu."""
        boot = (sample.boot_id or "").strip()
        if not boot:
            return False
        if self._boot_baseline is None:
            self._boot_baseline = boot
            return False
        return boot != self._boot_baseline

    # -- compteurs ---------------------------------------------------------
    def _update_streaks(self, sample: SensorSample) -> None:
        cfg = self.config
        if sample.edge_c is None:
            self._edge_pause_streak = 0
            self._edge_stop_streak = 0
        else:
            self._edge_pause_streak = (
                self._edge_pause_streak + 1 if sample.edge_c >= cfg.pause_edge_c else 0
            )
            self._edge_stop_streak = (
                self._edge_stop_streak + 1 if sample.edge_c >= cfg.stop_edge_c else 0
            )
        if sample.tctl_c is None:
            self._tctl_pause_streak = 0
            self._tctl_stop_streak = 0
        else:
            self._tctl_pause_streak = (
                self._tctl_pause_streak + 1 if sample.tctl_c >= cfg.pause_tctl_c else 0
            )
            self._tctl_stop_streak = (
                self._tctl_stop_streak + 1 if sample.tctl_c >= cfg.stop_tctl_c else 0
            )

    def _register_throttle(self, now: float) -> int:
        """Enregistre un événement THROTTLE/pause et renvoie le compte fenêtre."""
        fenetre = self.config.throttle_window_s
        while self._throttle_times and now - self._throttle_times[0] > fenetre:
            self._throttle_times.popleft()
        self._throttle_times.append(now)
        return len(self._throttle_times)

    def _make_stop(self, reason: str, sample: SensorSample) -> GuardEvent:
        self._stop_event = GuardEvent(kind="stop", reason=reason, sample=sample)
        return self._stop_event

    def _hard_reason(self, sample: SensorSample) -> str | None:
        """Raison d'arrêt dur pour cet échantillon, seuils §6.3 (hors THROTTLE)."""
        cfg = self.config
        if sample.memavail_kb is not None and sample.memavail_kb < cfg.mem_min_kb:
            return f"memavail_low_{sample.memavail_kb}kB_lt_{cfg.mem_min_kb}kB"
        if sample.edge_c is not None:
            if sample.edge_c >= cfg.stop_edge_spike_c:
                return f"edge_spike_{sample.edge_c:g}C_ge_{cfg.stop_edge_spike_c:g}C"
            if self._edge_stop_streak >= cfg.stop_edge_samples:
                return (
                    f"edge_sustained_{sample.edge_c:g}C_x{cfg.stop_edge_samples}s"
                )
        if sample.tctl_c is not None and self._tctl_stop_streak >= cfg.stop_tctl_samples:
            return f"tctl_sustained_{sample.tctl_c:g}C_x{cfg.stop_tctl_samples}s"
        return None

    def _check_thermal_episode(self, sample: SensorSample, now: float) -> GuardEvent | None:
        est_throttle = "THROTTLE" in (sample.thermal_state or "").upper()
        front = est_throttle and not self._prev_throttle_state
        self._prev_throttle_state = est_throttle
        if not front:
            return None
        compte = self._register_throttle(now)
        if compte >= self.config.throttle_max:
            return self._make_stop(
                f"thermal_guard_throttle_x{compte}_in_{self.config.throttle_window_s:g}s",
                sample,
            )
        return None

    # -- évaluation --------------------------------------------------------
    def feed(self, sample: SensorSample) -> GuardEvent | None:
        if self._stop_event is not None:
            return self._stop_event
        now = self._now()
        if self.observe_boot(sample):
            return self._make_stop(
                f"boot_id_changed_{self._boot_baseline}_to_{(sample.boot_id or '').strip()}",
                sample,
            )
        self._update_streaks(sample)
        raison_dure = self._hard_reason(sample)
        if raison_dure:
            return self._make_stop(raison_dure, sample)
        ev = self._check_thermal_episode(sample, now)
        if ev is not None:
            return ev
        # Étage 1 : bande pause uniquement (les échantillons en bande STOP
        # sont réservés à l'hystérésis d'arrêt dur, voir docstring module).
        cfg = self.config
        parties = []
        if (
            sample.edge_c is not None
            and sample.edge_c < cfg.stop_edge_c
            and self._edge_pause_streak >= cfg.pause_edge_samples
        ):
            parties.append(f"edge_pause_{sample.edge_c:g}C_x{cfg.pause_edge_samples}s")
        if (
            sample.tctl_c is not None
            and sample.tctl_c < cfg.stop_tctl_c
            and self._tctl_pause_streak >= cfg.pause_tctl_samples
        ):
            parties.append(f"tctl_pause_{sample.tctl_c:g}C_x{cfg.pause_tctl_samples}s")
        if not parties:
            return None
        compte = self._register_throttle(now)
        if compte >= cfg.throttle_max:
            return self._make_stop(
                f"throttle_escalation_x{compte}_in_{cfg.throttle_window_s:g}s",
                sample,
            )
        self._edge_pause_streak = 0
        self._tctl_pause_streak = 0
        self.pause_count += 1
        return GuardEvent(kind="pause", reason="+".join(parties), sample=sample)

    def observe_cooldown(self, sample: SensorSample) -> GuardEvent | None:
        """Pendant waitcool/refroidissement : seules les conditions dures comptent."""
        if self._stop_event is not None:
            return self._stop_event
        now = self._now()
        if self.observe_boot(sample):
            return self._make_stop(
                f"boot_id_changed_{self._boot_baseline}_to_{(sample.boot_id or '').strip()}",
                sample,
            )
        self._update_streaks(sample)
        raison_dure = self._hard_reason(sample)
        if raison_dure:
            return self._make_stop(raison_dure, sample)
        return self._check_thermal_episode(sample, now)


# ---------------------------------------------------------------------------
# SESSION_STOP (écriture atomique) et CSV synchronisé
# ---------------------------------------------------------------------------

def session_stop_exists(path) -> bool:
    return Path(path).exists()


def _fmt_valeur(v, digits=1) -> str:
    return "" if v is None else f"{v:.{digits}f}"


def write_session_stop(path, reason: str, sample: SensorSample | None = None,
                       utc: str | None = None) -> bool:
    """Écrit ``SESSION_STOP`` de façon atomique ; False si déjà présent."""
    cible = Path(path)
    if cible.exists():
        return False
    utc = utc or (sample.utc if sample else utcnow_iso())
    lignes = [f"{utc} SESSION_STOP reason={reason}"]
    if sample is not None:
        lignes.append(
            "edge_c={} tctl_c={} power_w={} sclk_mhz={} memavail_kb={} "
            "thermal_state={} boot_id={}".format(
                _fmt_valeur(sample.edge_c), _fmt_valeur(sample.tctl_c),
                _fmt_valeur(sample.power_w, 3),
                "" if sample.sclk_mhz is None else f"{sample.sclk_mhz:g}",
                "" if sample.memavail_kb is None else sample.memavail_kb,
                sample.thermal_state or "", sample.boot_id or "",
            )
        )
    cible.parent.mkdir(parents=True, exist_ok=True)
    temporaire = cible.with_name(f".{cible.name}.tmp{os.getpid()}")
    with open(temporaire, "w", encoding="utf-8", newline="\n") as flux:
        flux.write("\n".join(lignes) + "\n")
        flux.flush()
        os.fsync(flux.fileno())
    os.replace(temporaire, cible)
    try:  # sync du répertoire, best-effort (Windows : ignoré en silence)
        fd = os.open(str(cible.parent), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass
    return True


class SensorCsvLogger:
    """CSV capteurs avec ``flush`` + ``sync`` après chaque ligne."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._flux = open(self.path, "w", encoding="utf-8", newline="")
        self._writer = csv.writer(self._flux, lineterminator="\n")
        self._writer.writerow(CSV_COLUMNS)
        self._sync()

    def _sync(self):
        self._flux.flush()
        try:
            os.fsync(self._flux.fileno())
        except OSError:
            pass

    def write(self, sample: SensorSample) -> None:
        self._writer.writerow([
            sample.utc,
            _fmt_valeur(sample.edge_c),
            _fmt_valeur(sample.tctl_c),
            _fmt_valeur(sample.power_w, 1),
            "" if sample.sclk_mhz is None else f"{sample.sclk_mhz:g}",
            "" if sample.memavail_kb is None else int(sample.memavail_kb),
            sample.thermal_state or "",
        ])
        self._sync()

    def close(self):
        if not self._flux.closed:
            self._sync()
            self._flux.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# ---------------------------------------------------------------------------
# Terminaison de processus (groupe, SIGTERM puis SIGKILL après délai)
# ---------------------------------------------------------------------------

def _signal_group(proc, sig) -> None:
    if os.name == "posix":
        try:
            os.killpg(os.getpgid(proc.pid), sig)
            return
        except Exception:
            pass
    try:
        if sig == signal.SIGTERM:
            proc.terminate()
        elif sig == signal.SIGKILL:
            proc.kill()
        else:
            proc.send_signal(sig)
    except Exception:
        pass


def terminate_process(proc, grace_s: float = 5.0, *, sleep_fn=time.sleep,
                      monotonic_fn=time.monotonic) -> int | None:
    """SIGTERM au groupe, attente ``grace_s``, puis SIGKILL. Rend le rc."""
    if proc.poll() is not None:
        return proc.returncode
    _signal_group(proc, signal.SIGTERM)
    deadline = monotonic_fn() + max(float(grace_s), 0.0)
    while monotonic_fn() < deadline:
        if proc.poll() is not None:
            return proc.returncode
        sleep_fn(min(0.05, max(deadline - monotonic_fn(), 0.0)) or 0.01)
    if proc.poll() is None:
        _signal_group(proc, signal.SIGKILL)
    try:
        return proc.wait(timeout=5)
    except Exception:
        return proc.poll()


def _default_popen(cmd):
    kwargs = {}
    if os.name == "posix":
        kwargs["start_new_session"] = True
    else:  # Windows : nouveau groupe, terminaison via terminate()/kill()
        kwargs["start_new_session"] = True
    return subprocess.Popen(list(cmd), **kwargs)


# ---------------------------------------------------------------------------
# Mode logger seul
# ---------------------------------------------------------------------------

@dataclass
class LoggerResult:
    samples: int = 0
    pauses: list = field(default_factory=list)
    stop_reason: str | None = None
    preexisting_stop: bool = False


def run_logger(*, config: GuardConfig | None = None, sensor_reader=None,
               csv_path=None, max_samples=None, sleep_fn=time.sleep,
               monotonic_fn=time.monotonic, log_fn=print) -> LoggerResult:
    config = config or GuardConfig()
    reader = sensor_reader or (lambda: read_sensors(config.sensors))
    resultat = LoggerResult()
    if session_stop_exists(config.session_stop_path):
        resultat.preexisting_stop = True
        resultat.stop_reason = "session_stop_preexisting"
        log_fn(f"ABORT {utcnow_iso()} SESSION_STOP présent ({config.session_stop_path})")
        return resultat
    engine = GuardEngine(config, now_fn=monotonic_fn)
    logger_csv = SensorCsvLogger(csv_path) if csv_path else None
    try:
        while True:
            sample = reader()
            if logger_csv is not None:
                logger_csv.write(sample)
            resultat.samples += 1
            event = engine.feed(sample)
            if event is not None and event.kind == "pause":
                resultat.pauses.append({
                    "utc": sample.utc, "reason": event.reason,
                    "edge_c": sample.edge_c, "tctl_c": sample.tctl_c,
                })
                log_fn(f"PAUSE {sample.utc} {event.reason} "
                       f"edge={sample.edge_c} tctl={sample.tctl_c}")
            elif event is not None and event.kind == "stop":
                write_session_stop(config.session_stop_path, event.reason, sample)
                resultat.stop_reason = event.reason
                log_fn(f"SESSION_STOP {sample.utc} {event.reason}")
                break
            if max_samples is not None and resultat.samples >= max_samples:
                break
            sleep_fn(config.poll_s)
    finally:
        if logger_csv is not None:
            logger_csv.close()
    return resultat


# ---------------------------------------------------------------------------
# Mode run (waitcool + enfant gardé + throttle/pause + STOP dur)
# ---------------------------------------------------------------------------

@dataclass
class RunResult:
    rc: int
    reason: str
    attempts: int = 0
    pauses: list = field(default_factory=list)
    max_edge_c: float | None = None
    max_tctl_c: float | None = None
    min_memavail_kb: int | None = None
    child_rc: int | None = None
    session_stop_path: str = ""


def run_guarded(cmd, *, config: GuardConfig | None = None, sensor_reader=None,
                popen_factory=None, cold: bool = False, waitcool: bool = True,
                max_restarts=None, total_budget_s=None, csv_path=None,
                sleep_fn=time.sleep, monotonic_fn=time.monotonic,
                log_fn=print) -> RunResult:
    """Exécute ``cmd`` sous garde thermique (voir docstring module)."""
    config = config or GuardConfig()
    if max_restarts is None:
        max_restarts = config.max_restarts
    if total_budget_s is None:
        total_budget_s = config.total_budget_s
    reader = sensor_reader or (lambda: read_sensors(config.sensors))
    fabrique = popen_factory or _default_popen
    resultat = RunResult(rc=RC_SESSION_STOP_PREEXISTING,
                         reason="session_stop_preexisting",
                         session_stop_path=str(config.session_stop_path))
    if session_stop_exists(config.session_stop_path):
        log_fn(f"ABORT {utcnow_iso()} SESSION_STOP présent "
               f"({config.session_stop_path}) : refus, code {RC_SESSION_STOP_PREEXISTING}")
        return resultat

    engine = GuardEngine(config, now_fn=monotonic_fn)
    logger_csv = SensorCsvLogger(csv_path) if csv_path else None
    debut_total = monotonic_fn()
    deadline_total = (debut_total + total_budget_s) if total_budget_s else None

    def _stats(sample: SensorSample):
        if sample.edge_c is not None:
            resultat.max_edge_c = sample.edge_c if resultat.max_edge_c is None \
                else max(resultat.max_edge_c, sample.edge_c)
        if sample.tctl_c is not None:
            resultat.max_tctl_c = sample.tctl_c if resultat.max_tctl_c is None \
                else max(resultat.max_tctl_c, sample.tctl_c)
        if sample.memavail_kb is not None:
            resultat.min_memavail_kb = sample.memavail_kb \
                if resultat.min_memavail_kb is None \
                else min(resultat.min_memavail_kb, sample.memavail_kb)
        if logger_csv is not None:
            logger_csv.write(sample)

    def _wait_cool(edge_max, tctl_max, timeout_s):
        """Attend edge≤seuil et Tctl≤seuil ; conditions dures évaluées."""
        deadline = monotonic_fn() + timeout_s if timeout_s and timeout_s > 0 else None
        while True:
            sample = reader()
            _stats(sample)
            event = engine.observe_cooldown(sample)
            if event is not None and event.kind == "stop":
                write_session_stop(config.session_stop_path, event.reason, sample)
                return ("stop", event.reason, sample)
            if (sample.edge_c is not None and sample.tctl_c is not None
                    and sample.edge_c <= edge_max and sample.tctl_c <= tctl_max):
                return ("ok", None, sample)
            if deadline is not None and monotonic_fn() >= deadline:
                return ("timeout", None, sample)
            sleep_fn(config.poll_s)

    try:
        if waitcool:
            seuil_edge, seuil_tctl = config.waitcool_thresholds(cold=cold)
            log_fn(f"WAITCOOL {utcnow_iso()} edge<={seuil_edge:g} tctl<={seuil_tctl:g}")
            statut, raison, _ech = _wait_cool(seuil_edge, seuil_tctl,
                                              config.waitcool_timeout_s)
            if statut == "stop":
                resultat.rc, resultat.reason = RC_SESSION_STOP_ABORT, raison
                log_fn(f"SESSION_STOP {utcnow_iso()} {raison}")
                return resultat
            if statut == "timeout":
                resultat.rc = RC_WAIT_OR_BUDGET_TIMEOUT
                resultat.reason = "waitcool_timeout"
                log_fn(f"ABORT {utcnow_iso()} waitcool_timeout rc={resultat.rc}")
                return resultat

        relances = 0
        while True:
            if session_stop_exists(config.session_stop_path):
                resultat.rc = RC_SESSION_STOP_PREEXISTING
                resultat.reason = "session_stop_preexisting"
                log_fn(f"ABORT {utcnow_iso()} SESSION_STOP présent : refus rc=99")
                return resultat
            if deadline_total is not None and monotonic_fn() >= deadline_total:
                resultat.rc = RC_WAIT_OR_BUDGET_TIMEOUT
                resultat.reason = "total_budget_exceeded"
                log_fn(f"ABORT {utcnow_iso()} total_budget_exceeded rc={resultat.rc}")
                return resultat
            resultat.attempts += 1
            tentative = resultat.attempts
            log_fn(f"START {utcnow_iso()} attempt={tentative} cmd={list(cmd)!r}")
            proc = fabrique(list(cmd))
            deadline_run = (monotonic_fn() + config.run_timeout_s) \
                if config.run_timeout_s and config.run_timeout_s > 0 else None
            outcome, raison_event, child_rc = "exited", None, None
            while True:
                rc_poll = proc.poll()
                if rc_poll is not None:
                    child_rc, outcome = rc_poll, "exited"
                    break
                sample = reader()
                _stats(sample)
                event = engine.feed(sample)
                if event is not None and event.kind == "stop":
                    write_session_stop(config.session_stop_path, event.reason, sample)
                    log_fn(f"SESSION_STOP {sample.utc} {event.reason} "
                           f"edge={sample.edge_c} tctl={sample.tctl_c}")
                    child_rc = terminate_process(proc, config.kill_grace_s,
                                                 sleep_fn=sleep_fn,
                                                 monotonic_fn=monotonic_fn)
                    outcome, raison_event = "stop", event.reason
                    break
                if event is not None and event.kind == "pause":
                    rec = {"utc": sample.utc, "reason": event.reason,
                           "attempt": tentative, "edge_c": sample.edge_c,
                           "tctl_c": sample.tctl_c,
                           "pause_index": engine.pause_count}
                    resultat.pauses.append(rec)
                    log_fn(f"PAUSE {sample.utc} {event.reason} attempt={tentative} "
                           f"edge={sample.edge_c} tctl={sample.tctl_c} "
                           f"pauses_total={engine.pause_count}")
                    child_rc = terminate_process(proc, config.kill_grace_s,
                                                 sleep_fn=sleep_fn,
                                                 monotonic_fn=monotonic_fn)
                    outcome, raison_event = "pause", event.reason
                    break
                maintenant = monotonic_fn()
                if deadline_run is not None and maintenant >= deadline_run:
                    child_rc = terminate_process(proc, config.kill_grace_s,
                                                 sleep_fn=sleep_fn,
                                                 monotonic_fn=monotonic_fn)
                    outcome = "timeout"
                    break
                if deadline_total is not None and maintenant >= deadline_total:
                    child_rc = terminate_process(proc, config.kill_grace_s,
                                                 sleep_fn=sleep_fn,
                                                 monotonic_fn=monotonic_fn)
                    outcome = "budget"
                    break
                sleep_fn(config.poll_s)
            resultat.child_rc = child_rc
            log_fn(f"END {utcnow_iso()} attempt={tentative} outcome={outcome} "
                   f"child_rc={child_rc} max_edge={resultat.max_edge_c} "
                   f"max_tctl={resultat.max_tctl_c} min_avail_kb={resultat.min_memavail_kb}")
            if outcome == "stop":
                resultat.rc = RC_SESSION_STOP_ABORT
                resultat.reason = raison_event or "session_stop"
                return resultat
            if outcome == "timeout":
                resultat.rc, resultat.reason = RC_RUN_TIMEOUT, "run_timeout"
                return resultat
            if outcome == "budget":
                resultat.rc = RC_WAIT_OR_BUDGET_TIMEOUT
                resultat.reason = "total_budget_exceeded"
                return resultat
            if outcome == "pause":
                if relances >= max_restarts:
                    resultat.rc = RC_RESTARTS_EXHAUSTED
                    resultat.reason = "throttle_restarts_exhausted"
                    log_fn(f"ABORT {utcnow_iso()} throttle_restarts_exhausted "
                           f"max_restarts={max_restarts} rc={resultat.rc}")
                    return resultat
                relances += 1
                log_fn(f"COOLDOWN {utcnow_iso()} après pause #{relances} "
                       f"edge<={config.resume_edge_c:g} tctl<={config.resume_tctl_c:g}")
                statut, raison, _ech = _wait_cool(config.resume_edge_c,
                                                  config.resume_tctl_c,
                                                  config.waitcool_timeout_s)
                if statut == "stop":
                    resultat.rc, resultat.reason = RC_SESSION_STOP_ABORT, raison
                    log_fn(f"SESSION_STOP {utcnow_iso()} {raison}")
                    return resultat
                if statut == "timeout":
                    resultat.rc = RC_WAIT_OR_BUDGET_TIMEOUT
                    resultat.reason = "cooldown_timeout_after_pause"
                    return resultat
                log_fn(f"RESTART {utcnow_iso()} relance={relances}/{max_restarts} "
                       f"après pause ({raison_event})")
                continue
            # Enfant terminé de lui-même : son code est propagé.
            resultat.rc = child_rc if child_rc is not None else 0
            resultat.reason = "child_exited"
            return resultat
    finally:
        if logger_csv is not None:
            logger_csv.close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parser_commun():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--session-stop", default=DEFAULT_SESSION_STOP,
                    help=f"verrou SESSION_STOP (défaut {DEFAULT_SESSION_STOP})")
    ap.add_argument("--csv", default=DEFAULT_CSV,
                    help=f"CSV capteurs 1 Hz (défaut {DEFAULT_CSV}) ; vide = pas de CSV")
    ap.add_argument("--poll-s", type=float, default=1.0, help="intervalle de polling (s)")
    ap.add_argument("--edge-temp", default=SensorPaths.edge_temp)
    ap.add_argument("--tctl-temp", default=SensorPaths.tctl_temp)
    ap.add_argument("--power", default=SensorPaths.power)
    ap.add_argument("--sclk", default=SensorPaths.sclk)
    ap.add_argument("--meminfo", default=SensorPaths.meminfo)
    ap.add_argument("--thermal-state", default=SensorPaths.thermal_state)
    ap.add_argument("--boot-id", default=SensorPaths.boot_id)
    ap.add_argument("--mem-min-mib", type=float, default=MEM_MIN_KB_DEFAULT / 1024,
                    help="MemAvailable minimal en Mio (défaut 300)")
    ap.add_argument("--kill-grace-s", type=float, default=5.0,
                    help="délai SIGTERM→SIGKILL (s)")
    return ap


def build_parser():
    ap = argparse.ArgumentParser(
        prog="bc250_bench_guard",
        description="Logger capteurs 1 Hz + garde thermique 2 étages "
                    "(throttle/pause puis SESSION_STOP) pour benches BC-250 (#453).")
    sous = ap.add_subparsers(dest="mode", required=True)

    commun = _parser_commun()
    p_logger = sous.add_parser("logger", parents=[commun],
                               help="journalise les capteurs ; pause = log, STOP = SESSION_STOP")
    p_logger.add_argument("--max-samples", type=int, default=None,
                          help="arrêt après N échantillons (défaut : infini)")

    p_run = sous.add_parser("run", parents=[commun],
                            help="waitcool puis exécute la commande gardée après --")
    p_run.add_argument("--cold", action="store_true",
                       help="waitcool tirs froids 60/65 °C (défaut bancs modèles 62/72 °C)")
    p_run.add_argument("--no-waitcool", action="store_true",
                       help="saute le waitcool initial (tests/smoke)")
    p_run.add_argument("--waitcool-edge", type=float, default=None)
    p_run.add_argument("--waitcool-tctl", type=float, default=None)
    p_run.add_argument("--waitcool-timeout-s", type=float, default=1800.0)
    p_run.add_argument("--run-timeout-s", type=float, default=480.0,
                       help="timeout du run enfant, type timeout -k 5 (défaut 480 s)")
    p_run.add_argument("--max-restarts", type=int, default=2,
                       help="relances automatiques après pause d'étage 1 (défaut 2)")
    p_run.add_argument("--total-timeout-s", type=float, default=None,
                       help="budget temps total (s), calendar attempts+cooldowns")
    p_run.add_argument("cmd", nargs=argparse.REMAINDER,
                       help="commande à garder, après --")
    return ap


def _config_depuis_args(args) -> GuardConfig:
    capteurs = SensorPaths(
        edge_temp=args.edge_temp, tctl_temp=args.tctl_temp, power=args.power,
        sclk=args.sclk, meminfo=args.meminfo,
        thermal_state=args.thermal_state, boot_id=args.boot_id,
    )
    cfg = GuardConfig(
        session_stop_path=args.session_stop, sensors=capteurs,
        poll_s=args.poll_s, mem_min_kb=int(args.mem_min_mib * 1024),
        kill_grace_s=args.kill_grace_s,
    )
    if getattr(args, "waitcool_edge", None) is not None:
        cfg = replace(cfg, waitcool_edge_c=args.waitcool_edge)
    if getattr(args, "waitcool_tctl", None) is not None:
        cfg = replace(cfg, waitcool_tctl_c=args.waitcool_tctl)
    if getattr(args, "waitcool_timeout_s", None) is not None:
        cfg = replace(cfg, waitcool_timeout_s=args.waitcool_timeout_s)
    if getattr(args, "run_timeout_s", None) is not None:
        cfg = replace(cfg, run_timeout_s=args.run_timeout_s)
    if getattr(args, "max_restarts", None) is not None:
        cfg = replace(cfg, max_restarts=args.max_restarts)
    if getattr(args, "total_timeout_s", None) is not None:
        cfg = replace(cfg, total_budget_s=args.total_timeout_s)
    return cfg


def main(argv=None, *, sensor_reader=None, popen_factory=None,
         sleep_fn=None, monotonic_fn=None) -> int:
    args = build_parser().parse_args(argv)
    config = _config_depuis_args(args)
    kwargs = {}
    if sensor_reader is not None:
        kwargs["sensor_reader"] = sensor_reader
    if sleep_fn is not None:
        kwargs["sleep_fn"] = sleep_fn
    if monotonic_fn is not None:
        kwargs["monotonic_fn"] = monotonic_fn
    csv_path = args.csv or None
    if args.mode == "logger":
        res = run_logger(config=config, csv_path=csv_path,
                         max_samples=args.max_samples, **kwargs)
        if res.preexisting_stop:
            return RC_SESSION_STOP_PREEXISTING
        if res.stop_reason:
            return RC_SESSION_STOP_ABORT
        return 0
    # mode run
    cmd = list(args.cmd or [])
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        build_parser().error("mode run : commande requise après --")
    if popen_factory is not None:
        kwargs["popen_factory"] = popen_factory
    res = run_guarded(cmd, config=config, csv_path=csv_path, cold=args.cold,
                      waitcool=not args.no_waitcool, **kwargs)
    print(f"RESULT rc={res.rc} reason={res.reason} attempts={res.attempts} "
          f"pauses={len(res.pauses)} max_edge={res.max_edge_c} "
          f"max_tctl={res.max_tctl_c} min_avail_kb={res.min_memavail_kb}")
    return res.rc


if __name__ == "__main__":
    sys.exit(main())