#!/usr/bin/env python3
"""Harness sandboxé de bench d'un GGUF candidat BC-250 (#418).

Le script évalue un modèle **hors catalogue de production** sans jamais écrire
dans ``/var/lib/bc250/models`` ni toucher aux defaults du rôle :

  python3 scripts/bench_candidat.py --dry-run --url https://exemple.invalid/modele.gguf \
      --id mon-modele --expected-size 1073741824

  python3 scripts/bench_candidat.py https://exemple.invalid/modele.gguf \
      --id mon-modele --out-jsonl /var/tmp/bc250-bench/verdicts.jsonl \
      --out-yaml /var/tmp/bc250-bench/extraits-mon-modele.yaml

Étapes : garde disque (taille via en-tête ou ``--expected-size`` + marge),
téléchargement ``.part`` + rename atomique dans un bac temporaire, serveur
``llama-server`` éphémère isolé (port dédié, ``-c 32768``, KV ``q8_0/q4_0``
puis un seul repli ``q4_0/q4_0``, ``--cache-ram 0``, garde ``MemAvailable``
> 512 Mio avant et pendant), banc standard puis profil ``agent-code``, verdict
et, en cas de succès, SHA256 + extraits YAML « à valider ».

Aucune exécution réelle n'est faite par les tests : sondes, téléchargement,
lanceur de processus, client HTTP et bancs sont injectables. L'exécution sur
la carte est différée à une fenêtre opérateur (voir
``docs/bc250/issue-418-bench-candidat.md``).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

_ICI = pathlib.Path(__file__).resolve().parent
if str(_ICI) not in sys.path:
    sys.path.insert(0, str(_ICI))

import bench_catalogue as catalogue
import bench_modele as bench

RACINE = _ICI.parent
DEFAUTS = RACINE / "roles/bc250_node/defaults/main"
DEFAULT_WORK_DIR = "/var/tmp/bc250-bench"
#: Verrou de session écrit par bc250-bench-guard (#453, #359 §6.3 étage 2).
DEFAULT_SESSION_STOP_PATH = "/var/tmp/bc250-opt-audit/SESSION_STOP"
DEFAULT_PORT = 18090
PORT_PROD = 8080
#: llama-swap réserve sa plage dynamique à partir de `startPort: 18100`
#: (templates/llama-swap.yaml.j2). Tout port >= cette borne est refusé.
PLAGE_SWAP_START = 18100
DEFAULT_LLAMA_SERVER = (
    "/usr/local/lib/bc250/llama.cpp/llama-patched-a08d6ab7-v4/llama-server"
)
PROD_MODELS_DIR = "/var/lib/bc250/models"
CTX_SERVEUR = 32768
SEUIL_MEM_DEFAUT_MIB = 512
MARGE_DISQUE_DEFAUT_MIB = 1024
DECODE_MIN_DEFAUT = 15.0
QUALITE_MIN_DEFAUT = 1.0
PREFILL_DEFAUT = (8000, 16000)
CHUNK_TELECHARGEMENT = 1024 * 1024

#: Matrice de presets sûrs du ticket : KV asymétrique puis un seul repli
#: symétrique q4_0. L'ordre est contractuel (le repli n'est tenté qu'après
#: échec du premier démarrage).
PRESETS_KV = (
    {"nom": "q8_0/q4_0", "k": "q8_0", "v": "q4_0"},
    {"nom": "q4_0/q4_0", "k": "q4_0", "v": "q4_0"},
)


class CandidatError(RuntimeError):
    """Erreur de configuration ou de bac candidat."""


class DisqueInsuffisant(CandidatError):
    """Espace libre inférieur à la taille attendue + marge de sécurité."""

    def __init__(self, requis: int, libre: int, taille, marge: int):
        self.requis = requis
        self.libre = libre
        self.taille = taille
        self.marge = marge
        super().__init__(
            f"espace disque insuffisant : requis {requis} octets, libre {libre} octets"
        )


class TailleInconnue(CandidatError):
    """Taille attendue absente (ni paramètre ni Content-Length)."""


class TelechargementErreur(CandidatError):
    """Téléchargement incomplet, interrompu ou réponse HTTP inattendue."""


class TelechargementAnnule(CandidatError):
    """Annulation demandée par l'opérateur."""


class GardeMemoireDepassee(RuntimeError):
    """MemAvailable sous le seuil (ou sonde mémoire indisponible)."""

    def __init__(self, mesure_mib, seuil_mib: int):
        self.mesure_mib = mesure_mib
        self.seuil_mib = seuil_mib
        super().__init__(
            f"MemAvailable {mesure_mib!r} Mio sous le seuil strict > {seuil_mib} Mio"
        )


class SessionStopPresent(CandidatError):
    """SESSION_STOP présent : session BC-250 arrêtée par le garde (#453)."""


def verifier_session_stop(chemin=DEFAULT_SESSION_STOP_PATH):
    """Refuse tout lancement si le verrou SESSION_STOP existe (#453).

    Le verrou est écrit par scripts/bc250_bench_guard.py à l'étage 2
    (#359 §6.3) ; sa suppression relève d'une validation opérateur explicite.
    """
    if not chemin:
        return None
    p = pathlib.Path(chemin)
    if not p.exists():
        return p
    motif = ""
    try:
        lignes = p.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        motif = lignes[0].strip() if lignes else ""
    except OSError:
        motif = ""
    raise SessionStopPresent(
        f"SESSION_STOP présent ({p}) : {motif or 'arrêt de session BC-250'} ; "
        "refus avant tout lancement, validation opérateur requise (#453)"
    )


class ServerStartError(RuntimeError):
    """Échec de démarrage du serveur éphémère."""

    def __init__(self, message: str, oom: bool = False):
        self.oom = bool(oom)
        super().__init__(message)


class ModelIdInvalide(CandidatError):
    """Identifiant de modèle refusé (vide, commence par '-', caractères de contrôle)."""


def _est_nombre(valeur) -> bool:
    return isinstance(valeur, (int, float)) and not isinstance(valeur, bool)


def _contient_oom(texte) -> bool:
    bas = str(texte or "").lower()
    return any(
        motif in bas
        for motif in (
            "out of memory",
            "outofdevicememory",
            "oom-kill",
            "oom kill",
            "failed to allocate",
            "allocation failed",
            "memoire insuffisante",
            "mémoire insuffisante",
        )
    )


def _dans_prod(chemin, prod_dir=None) -> bool:
    """Vrai si ``chemin`` est égal à ou contenu dans le catalogue de production."""
    prod = pathlib.Path(prod_dir if prod_dir is not None else PROD_MODELS_DIR)
    try:
        c = os.path.normcase(os.path.realpath(str(chemin)))
        p = os.path.normcase(os.path.realpath(str(prod)))
        return os.path.commonpath([c, p]) == p
    except (OSError, ValueError):
        return False


def _arreter_sans_lever(serveur) -> None:
    if serveur is None:
        return
    try:
        serveur.arreter()
    except Exception:  # noqa: BLE001, S110 - le nettoyage ne masque jamais l'erreur
        pass


def _supprimer_sans_toucher_prod(chemin, prod_dir=None) -> None:
    if chemin is None:
        return
    p = pathlib.Path(chemin)
    if _dans_prod(p, prod_dir):
        return
    try:
        if p.is_symlink() or p.is_file():
            p.unlink()
        elif p.is_dir():
            shutil.rmtree(p)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Garde disque et téléchargement atomique
# ---------------------------------------------------------------------------


def _parent_existant(chemin) -> pathlib.Path:
    """Point existant dont dépend le volume d'écriture, sans jamais créer ``chemin``.

    Si ``chemin`` existe déjà (répertoire, point de montage ou lien symbolique),
    on renvoie son chemin résolu pour mesurer le volume où les fichiers seront
    réellement écrits. Sinon on remonte les parents jusqu'au premier existant,
    là aussi résolu.
    """
    p = pathlib.Path(chemin)
    if p.exists():
        return p.resolve()
    parent = p.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    return parent.resolve() if parent.exists() else parent


def _espace_libre_disque(chemin) -> int:
    """Octets libres sur le volume de ``chemin`` (remonte au parent existant)."""
    p = pathlib.Path(chemin)
    while not p.exists() and p != p.parent:
        p = p.parent
    return int(shutil.disk_usage(str(p)).free)


def resoudre_taille_attendue(url: str, expected_size=None, head_fn=None):
    """Taille attendue en octets : paramètre explicite, sinon en-tête Content-Length.

    Retourne ``None`` si la taille est inconnue (HEAD en échec, en-tête absent
    ou illisible). Ne lève jamais pour une erreur réseau de HEAD : l'appelant
    refuse alors le téléchargement sauf ``--allow-unknown-size`` explicite.
    """
    if expected_size is not None:
        if not isinstance(expected_size, int) or isinstance(expected_size, bool) or expected_size < 1:
            raise CandidatError("--expected-size doit être un entier strictement positif")
        return expected_size
    lecture = head_fn or _head_content_length
    try:
        valeur = lecture(url)
    except Exception:  # noqa: BLE001 - HEAD indisponible = taille inconnue
        return None
    if isinstance(valeur, bool):
        return None
    if isinstance(valeur, int):
        return valeur if valeur >= 1 else None
    if isinstance(valeur, str) and valeur.strip().isdigit():
        n = int(valeur.strip())
        return n if n >= 1 else None
    return None


def verifier_disque(taille_attendue, libre_octets, marge_octets) -> int:
    """Vérifie ``libre >= taille + marge`` avant toute écriture ; renvoie le requis."""
    if not _est_nombre(libre_octets) or libre_octets < 0:
        raise CandidatError("mesure d'espace libre invalide")
    if not isinstance(marge_octets, int) or isinstance(marge_octets, bool) or marge_octets < 0:
        raise CandidatError("marge disque invalide")
    if taille_attendue is None:
        raise TailleInconnue(
            "taille attendue inconnue (aucun --expected-size ni Content-Length) ; "
            "refus avant téléchargement sauf --allow-unknown-size"
        )
    if not isinstance(taille_attendue, int) or isinstance(taille_attendue, bool) or taille_attendue < 1:
        raise CandidatError("taille attendue invalide")
    requis = int(taille_attendue) + int(marge_octets)
    if int(libre_octets) < requis:
        raise DisqueInsuffisant(requis, int(libre_octets), taille_attendue, marge_octets)
    return requis


def _head_content_length(url: str):
    req = urllib.request.Request(
        url, method="HEAD", headers={"User-Agent": "bc250-bench-candidat/1"}
    )
    with urllib.request.urlopen(req, timeout=30) as reponse:
        brut = reponse.headers.get("Content-Length")
    return int(brut) if brut and str(brut).strip().isdigit() else None


def _ouvrir_http(url: str, headers, timeout):
    req = urllib.request.Request(url, headers=headers or {})
    return urllib.request.urlopen(req, timeout=timeout)


def _statut_reponse(reponse) -> int:
    statut = getattr(reponse, "status", None)
    if statut is None:
        getcode = getattr(reponse, "getcode", None)
        if callable(getcode):
            statut = getcode()
    try:
        return int(statut) if statut is not None else 200
    except (TypeError, ValueError):
        return 0


def nom_fichier_depuis_url(url: str) -> str:
    chemin = urllib.parse.urlparse(str(url)).path
    return urllib.parse.unquote(os.path.basename(chemin))


def valider_nom_fichier(nom: str) -> str:
    nom = str(nom or "")
    if not nom or nom in (".", ".."):
        raise CandidatError("nom de fichier candidat vide")
    if any(c in nom for c in ("/", "\\", "\x00")) or pathlib.Path(nom).is_absolute():
        raise CandidatError("nom de fichier candidat interdit (chemin)")
    if not nom.lower().endswith(".gguf"):
        raise CandidatError("le candidat doit être un fichier .gguf")
    return nom


def deriver_model_id(nom_fichier: str) -> str:
    nom = str(nom_fichier or "")
    return nom[:-5] if nom.lower().endswith(".gguf") else nom


def telecharger_candidat(
    url: str,
    dest_dir,
    filename: str,
    expected_size,
    *,
    open_fn=None,
    cancel_event=None,
    chunk_size: int = CHUNK_TELECHARGEMENT,
    timeout: float = 60.0,
):
    """Télécharge vers ``<filename>.part`` puis renomme atomiquement en ``.gguf``.

    Une partie ``.part`` existante est reprise avec ``Range: bytes=<offset>-``
    (206 ajouté, 200 réécrit depuis zéro). Toute erreur ou annulation supprime
    le ``.part`` et ne crée jamais le fichier final. Retourne le ``Path`` final.
    """
    dossier = pathlib.Path(dest_dir)
    filename = valider_nom_fichier(filename)
    final = dossier / filename
    part = dossier / (filename + ".part")
    ouvrir = open_fn or _ouvrir_http
    if not dossier.exists():
        raise CandidatError(f"bac de téléchargement absent : {dossier}")
    try:
        offset = part.stat().st_size if part.exists() else 0
        if expected_size is not None and offset > expected_size:
            part.unlink()
            offset = 0
        if expected_size is not None and offset == expected_size and offset > 0:
            os.replace(part, final)
            return final
        if cancel_event is not None and cancel_event.is_set():
            raise TelechargementAnnule("téléchargement annulé avant ouverture")
        headers = {"User-Agent": "bc250-bench-candidat/1"}
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"
        reponse = ouvrir(url, headers, timeout)
        try:
            statut = _statut_reponse(reponse)
            mode = "wb"
            if offset > 0 and statut == 206:
                mode = "ab"
            elif offset > 0 and statut == 200:
                offset = 0
                mode = "wb"
            elif offset > 0 and statut == 416:
                raise TelechargementErreur("HTTP 416 sur reprise .part")
            elif statut not in (200, 206):
                raise TelechargementErreur(f"HTTP inattendu au téléchargement : {statut}")
            with open(part, mode) as flux:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise TelechargementAnnule("téléchargement annulé")
                    bloc = reponse.read(chunk_size)
                    if not bloc:
                        break
                    flux.write(bloc)
                    if expected_size is not None and flux.tell() > expected_size:
                        raise TelechargementErreur("téléchargement plus grand que la taille attendue")
        finally:
            fermer = getattr(reponse, "close", None)
            if callable(fermer):
                fermer()
        taille = part.stat().st_size
        if expected_size is not None and taille != expected_size:
            raise TelechargementErreur(
                f"téléchargement incomplet : {taille} octets reçus, {expected_size} attendus"
            )
        os.replace(part, final)
        return final
    except Exception:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Sonde mémoire et serveur éphémère
# ---------------------------------------------------------------------------


def _mem_available_mib():
    """Lit ``MemAvailable`` local dans ``/proc/meminfo`` (MiB), ou ``None``."""
    try:
        with open("/proc/meminfo", encoding="utf-8") as flux:
            for ligne in flux:
                if ligne.startswith("MemAvailable:"):
                    morceaux = ligne.split()
                    if len(morceaux) >= 2:
                        return int(morceaux[1]) // 1024
    except (OSError, ValueError):
        return None
    return None


class GardeMemoire:
    """Vérifie ``MemAvailable > seuil`` avant, pendant, et arrête le serveur si bas."""

    def __init__(self, probe_fn, seuil_mib: int = SEUIL_MEM_DEFAUT_MIB,
                 intervalle_s: float = 2.0, arret_fn=None):
        self._probe = probe_fn
        self.seuil_mib = int(seuil_mib)
        self.intervalle_s = float(intervalle_s)
        self._arret_fn = arret_fn
        self.min_mib = None
        self.depassee = False
        self.motif = None
        self._arret_signale = False
        self._stop = threading.Event()
        self._thread = None

    def _signaler(self, mesure_mib, motif: str) -> None:
        self.depassee = True
        self.motif = motif
        if _est_nombre(mesure_mib):
            valeur = int(mesure_mib)
            self.min_mib = valeur if self.min_mib is None else min(self.min_mib, valeur)
        if not self._arret_signale:
            self._arret_signale = True
            if self._arret_fn is not None:
                try:
                    self._arret_fn()
                except Exception:  # noqa: BLE001, S110
                    pass

    def verifier(self) -> int:
        try:
            mesure = self._probe()
        except Exception as exc:  # noqa: BLE001 - sonde en échec = garde non vérifiée
            self._signaler(None, f"sonde MemAvailable en échec : {type(exc).__name__}: {exc}")
            raise GardeMemoireDepassee(None, self.seuil_mib) from None
        if not _est_nombre(mesure):
            self._signaler(None, "sonde MemAvailable indisponible")
            raise GardeMemoireDepassee(None, self.seuil_mib)
        if float(mesure) <= float(self.seuil_mib):
            self._signaler(mesure, f"MemAvailable {mesure} Mio <= seuil {self.seuil_mib} Mio")
            raise GardeMemoireDepassee(mesure, self.seuil_mib)
        valeur = int(mesure)
        self.min_mib = valeur if self.min_mib is None else min(self.min_mib, valeur)
        return valeur

    def _boucle(self) -> None:
        while not self._stop.wait(max(0.01, self.intervalle_s)):
            try:
                self.verifier()
            except GardeMemoireDepassee:
                break

    def demarrer_surveillance(self) -> None:
        if self.intervalle_s <= 0 or (self._thread is not None and self._thread.is_alive()):
            return
        self._thread = threading.Thread(target=self._boucle, name="bc250-mem-guard", daemon=True)
        self._thread.start()

    def arreter(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=max(1.0, self.intervalle_s + 1.0))


def valider_port(port, prod_port: int = PORT_PROD) -> int:
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise CandidatError(f"port invalide : {port!r}")
    if port == prod_port:
        raise CandidatError(
            f"port {port} réservé à la production ; choisir un port dédié distinct"
        )
    if port >= PLAGE_SWAP_START:
        raise CandidatError(
            f"port {port} réservé à la plage llama-swap (>= {PLAGE_SWAP_START}) ; "
            f"choisir un port < {PLAGE_SWAP_START} hors production"
        )
    return port


def valider_model_id(model_id) -> str:
    """Refuse un identifiant vide, commençant par '-' (argparse de bench_modele) ou de contrôle."""
    ident = str(model_id if model_id is not None else "")
    if not ident.strip():
        raise ModelIdInvalide("identifiant de modèle vide")
    if ident.startswith("-"):
        raise ModelIdInvalide(
            "identifiant de modèle interdit : ne doit pas commencer par '-' "
            "(risque d'option argparse dans bench_modele)"
        )
    if any(c in ident for c in ("\x00", "\n", "\r", "\t")):
        raise ModelIdInvalide("identifiant de modèle interdit : caractère de contrôle")
    return ident


def construire_commande_serveur(llama_server, model_path, model_id: str, port: int, preset) -> list:
    """Commande llama-server éphémère, sans aucun chemin de production."""
    valider_port(port)
    return [
        str(llama_server),
        "--host", "127.0.0.1",
        "--port", str(port),
        "--alias", str(model_id),
        "--model", str(model_path),
        "-c", str(CTX_SERVEUR),
        "--n-gpu-layers", "999",
        "--flash-attn", "on",
        "--cache-type-k", str(preset["k"]),
        "--cache-type-v", str(preset["v"]),
        "--cache-ram", "0",
        "--parallel", "1",
        "--jinja",
        "--metrics",
    ]


class ServeurEphemere:
    """Lanceur réel abstrait : Popen + attente /health + arrêt propre idempotent.

    Jamais instancié par les tests : ils fournissent une fabrique factice.
    """

    def __init__(self, timeout_s: float = 300.0, intervalle_s: float = 0.5):
        self.timeout_s = float(timeout_s)
        self.intervalle_s = float(intervalle_s)
        self.proc = None
        self._log = None
        self._log_path = None
        self._port = None

    def _lire_fin_log(self) -> str:
        if self._log_path is None:
            return ""
        try:
            return pathlib.Path(self._log_path).read_text(encoding="utf-8", errors="replace")[-2000:]
        except OSError:
            return ""

    def _sante_ok(self) -> bool:
        if self._port is None:
            return False
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self._port}/health", timeout=2
            ) as reponse:
                return int(getattr(reponse, "status", 200)) == 200
        except Exception:  # noqa: BLE001
            return False

    def demarrer(self, cmd, log_path) -> None:
        chemin_log = pathlib.Path(log_path)
        chemin_log.parent.mkdir(parents=True, exist_ok=True)
        self._log_path = chemin_log
        self._log = open(chemin_log, "ab")  # noqa: SIM115 - fermé dans arreter()
        try:
            self._port = int(cmd[cmd.index("--port") + 1])
        except (ValueError, IndexError):
            self._port = None
        self.proc = subprocess.Popen(
            [str(c) for c in cmd],
            stdout=self._log,
            stderr=subprocess.STDOUT,
            start_new_session=(os.name == "posix"),
        )
        limite = time.monotonic() + self.timeout_s
        while time.monotonic() < limite:
            code = self.proc.poll()
            if code is not None:
                fin = self._lire_fin_log()
                self.arreter()
                raise ServerStartError(
                    f"llama-server arrêté au démarrage (code {code}) : {fin[-300:]}",
                    oom=_contient_oom(fin),
                )
            if self._sante_ok():
                return
            time.sleep(self.intervalle_s)
        self.arreter()
        raise ServerStartError(
            f"llama-server non prêt après {self.timeout_s:g}s : {self._lire_fin_log()[-300:]}"
        )

    def arreter(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is not None and proc.poll() is None:
            try:
                if os.name == "posix":
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    except (ProcessLookupError, PermissionError, OSError):
                        proc.terminate()
                else:
                    proc.terminate()
                proc.wait(timeout=10)
            except (subprocess.TimeoutExpired, OSError):
                try:
                    if os.name == "posix":
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    else:
                        proc.kill()
                except (ProcessLookupError, OSError):
                    pass
                try:
                    proc.wait(timeout=5)
                except (subprocess.TimeoutExpired, OSError):
                    pass
        if self._log is not None:
            try:
                self._log.close()
            except OSError:
                pass
            self._log = None

    def vivant(self) -> bool:
        return self.proc is not None and self.proc.poll() is None


# ---------------------------------------------------------------------------
# Client HTTP local et bancs
# ---------------------------------------------------------------------------


def _api_ephemere(path, payload=None, method=None):
    """Doublure locale des routes admin : serveur éphémère déjà prêt, pas de veille."""
    return {"state": "ready", "keep_awake": True}


def _post_llama(url: str, payload: dict, timeout_s: float):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "x-bc250-priority": "low"},
        method="POST",
    )
    debut = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as reponse:
            return json.load(reponse), round(time.time() - debut, 2)
    except urllib.error.HTTPError as exc:
        try:
            corps = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            corps = ""
        return {"error": f"HTTP {exc.code}: {corps}"}, round(time.time() - debut, 2)
    except Exception as exc:  # noqa: BLE001
        return {
            "error": f"{type(exc).__name__}: {exc}"[:300]
        }, round(time.time() - debut, 2)


def _adapter_rapport_standard(rapport: dict, model_id: str) -> dict:
    verdict = rapport.get("verdict") or {}
    load_error = rapport.get("load_error")
    median = rapport.get("median_gen_tok_s")
    statut = "ok" if not load_error and median is not None else "error"
    erreur = load_error
    if statut == "error" and not erreur:
        erreur = "banc_modele: métrique de décodage absente"
    outil = dict(rapport.get("tool") or {})
    outil["ok"] = bool(verdict.get("tool_ok"))
    return {
        "model": rapport.get("model") or model_id,
        "status": statut,
        "error": erreur,
        "exit_code": 0 if statut == "ok" else 1,
        "decode_prose": median,
        "decode_code": None,
        "prefill_800": (rapport.get("prefill") or {}).get("prefill_tok_s"),
        "ttft_ms": rapport.get("median_ttft_ms"),
        "tool": outil,
        "fr": rapport.get("fr") or {},
        "json": rapport.get("json") or {},
        "qualite": {
            "fr": bool(verdict.get("fr_ok")),
            "json": bool(verdict.get("json_ok")),
            "tool": bool(verdict.get("tool_ok")),
        },
        "raw_report": rapport,
    }


def _executer_banc_standard(model_id: str, generate_fn, memory_fn, out_dir) -> dict:
    """Exécute réellement ``bench_modele.main`` sans passerelle ni SSH.

    Les globals du module sont patchés le temps de l'appel (api locale inerte,
    generate/memory injectés, EVICT = candidat pour le cold start) puis rendus.
    Le rapport JSON existant est converti en record JSONL écrit dans le bac.
    """
    dossier = pathlib.Path(out_dir)
    dossier.mkdir(parents=True, exist_ok=True)
    rapport_path = dossier / "bench_modele_standard.json"
    orig_api, orig_gen, orig_mem = bench.api, bench.generate, bench.memory
    orig_evict, orig_argv = bench.EVICT, list(sys.argv)
    try:
        bench.api = _api_ephemere
        bench.generate = generate_fn
        bench.memory = memory_fn
        bench.EVICT = model_id
        sys.argv = ["bench_modele.py", model_id, "--out", str(rapport_path)]
        with contextlib.redirect_stdout(io.StringIO()):
            bench.main()
    finally:
        bench.api, bench.generate, bench.memory = orig_api, orig_gen, orig_mem
        bench.EVICT = orig_evict
        sys.argv = orig_argv
    rapport = json.loads(rapport_path.read_text(encoding="utf-8"))
    record = _adapter_rapport_standard(rapport, model_id)
    with open(dossier / "standard_source.jsonl", "w", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def _executer_agent_code(
    model_id: str,
    generate_fn,
    memory_fn,
    out_dir,
    prefill_targets=PREFILL_DEFAUT,
    patch_timeout_s: float = catalogue.PATCH_TIMEOUT_S,
) -> dict:
    """Équivalent importé de ``bench_catalogue --profile agent-code --fail-on-error``."""
    dossier = pathlib.Path(out_dir)
    dossier.mkdir(parents=True, exist_ok=True)
    jsonl = dossier / "agent_code_source.jsonl"
    records = catalogue.run_campaign(
        [model_id],
        out_jsonl=str(jsonl),
        profile="agent-code",
        generate_fn=generate_fn,
        memory_fn=memory_fn,
        api_fn=_api_ephemere,
        prefill_targets=prefill_targets,
        patch_timeout_s=patch_timeout_s,
    )
    lignes = [ligne for ligne in jsonl.read_text(encoding="utf-8").splitlines() if ligne.strip()]
    if not lignes:
        return {"model": model_id, "status": "error", "error": "JSONL agent-code vide"}
    record = json.loads(lignes[-1])
    record["exit_code"] = 1 if any(r.get("status") != "ok" for r in records) else 0
    return record


def _normaliser_resultat_banc(resultat, model_id: str):
    if isinstance(resultat, tuple) and len(resultat) == 2:
        record, exit_code = resultat
    else:
        record, exit_code = resultat, None
    if not isinstance(record, dict):
        return {
            "model": model_id,
            "status": "error",
            "error": f"résultat de banc invalide : {type(record).__name__}",
            "exit_code": 1,
        }, 1
    if exit_code is None:
        exit_code = int(record.get("exit_code", 0 if record.get("status") == "ok" else 1))
    return record, int(exit_code)


def _record_erreur_banc(model_id: str, exc: BaseException) -> dict:
    return {
        "model": model_id,
        "status": "error",
        "error": f"{type(exc).__name__}: {exc}"[:300],
        "exit_code": 1,
    }


def _journaliser_et_relire(record: dict, chemin) -> dict:
    """Écrit le record dans le JSONL du bac puis le relit (source de vérité)."""
    p = pathlib.Path(chemin)
    with open(p, "w", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(record, ensure_ascii=False) + "\n")
    lignes = [ligne for ligne in p.read_text(encoding="utf-8").splitlines() if ligne.strip()]
    return json.loads(lignes[-1]) if lignes else record


# ---------------------------------------------------------------------------
# Verdict, hash et extraits YAML
# ---------------------------------------------------------------------------


def _ajouter_raison(reasons: list, code: str) -> None:
    if code not in reasons:
        reasons.append(code)


def evaluer_metriques(
    record: dict,
    rec_std,
    rec_agent,
    *,
    min_decode: float,
    min_qualite: float,
) -> None:
    """Renseigne métriques résumées et raisons de rejet (hors garde/OOM)."""
    reasons = record["reasons"]
    metrics = record["metrics"]
    if not isinstance(rec_std, dict) or rec_std.get("status") != "ok":
        return
    metrics["standard_exit_code"] = rec_std.get("exit_code", 0)
    dp = rec_std.get("decode_prose")
    if _est_nombre(dp):
        metrics["decode_prose"] = round(float(dp), 1)
    metrics["ttft_ms"] = rec_std.get("median_ttft_ms", rec_std.get("ttft_ms"))
    valeurs = [float(dp)] if _est_nombre(dp) else []
    mesures_decode = {
        "standard_decode_prose": _est_nombre(dp),
        "agent_decode_prose": False,
        "agent_decode_code": False,
    }
    if isinstance(rec_agent, dict) and rec_agent.get("status") == "ok":
        for cle in ("decode_prose", "decode_code"):
            valeur = rec_agent.get(cle)
            if _est_nombre(valeur):
                valeurs.append(float(valeur))
                metrics[cle] = round(float(valeur), 1)
                mesures_decode[f"agent_{cle}"] = True
        ttft_8k = rec_agent.get("ttft_8k_ms")
        if _est_nombre(ttft_8k):
            metrics["ttft_8k_ms"] = ttft_8k
        ttft_16k = rec_agent.get("ttft_16k_ms")
        if _est_nombre(ttft_16k):
            metrics["ttft_16k_ms"] = ttft_16k
    toutes_mesures = all(mesures_decode.values())
    metrics["decode_mesures"] = mesures_decode
    metrics["decode_mesures_presentes"] = toutes_mesures
    metrics["decode_tok_s"] = round(min(valeurs), 1) if valeurs else None
    if not toutes_mesures or not valeurs or min(valeurs) < float(min_decode):
        _ajouter_raison(reasons, "decode_insuffisant")

    if not isinstance(rec_agent, dict):
        # Le profil agent-code n'a pas tourné (déjà rejeté ou garde mémoire).
        return
    if rec_agent.get("status") != "ok":
        if rec_agent.get("exit_code", 1) != 0:
            _ajouter_raison(reasons, "banc_agent_erreur")
        return
    outil_std = (rec_std.get("tool") or {}).get("ok") is True
    outil_agent = (rec_agent.get("tool") or {}).get("ok") is True
    tool_ok = bool(outil_std and outil_agent)
    metrics["tool_ok"] = tool_ok
    metrics["tool_ratio"] = rec_agent.get("tool_ratio")
    if not tool_ok:
        _ajouter_raison(reasons, "tool_ko")

    fr_dict = rec_std.get("fr") if isinstance(rec_std.get("fr"), dict) else None
    json_dict = rec_std.get("json") if isinstance(rec_std.get("json"), dict) else None
    patch = rec_agent.get("patch") if isinstance(rec_agent.get("patch"), dict) else None
    patch_ratio = patch.get("ratio") if patch else None
    fr_present = fr_dict is not None and isinstance(fr_dict.get("ok"), bool)
    json_present = json_dict is not None and isinstance(json_dict.get("ok"), bool)
    patch_present = (
        patch is not None
        and isinstance(patch.get("ok"), bool)
        and _est_nombre(patch_ratio)
    )
    fr_ok = bool(fr_present and fr_dict.get("ok") is True)
    json_ok = bool(json_present and json_dict.get("ok") is True)
    patch_ok = bool(patch_present and patch.get("ok") is True and float(patch_ratio) > 0)
    metrics["patch_ratio"] = patch_ratio
    checks = {"fr": fr_ok, "json": json_ok, "patch": patch_ok}
    metrics["qualite_detail"] = checks
    metrics["qualite_metriques_presentes"] = bool(fr_present and json_present and patch_present)
    score = round(sum(1 for v in checks.values() if v) / len(checks), 3)
    metrics["quality_score"] = score
    if (
        not (fr_present and json_present and patch_present)
        or score <= 0
        or score + 1e-9 < float(min_qualite)
    ):
        _ajouter_raison(reasons, "qualite_insuffisante")


def calculer_sha256(chemin) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as flux:
        for bloc in iter(lambda: flux.read(CHUNK_TELECHARGEMENT), b""):
            h.update(bloc)
    return h.hexdigest()


def _yaml_chaine(valeur) -> str:
    return json.dumps(str(valeur), ensure_ascii=False)


def generer_extraits_yaml(
    model_id: str,
    filename: str,
    url: str,
    sha256: str,
    size_bytes: int,
    preset: dict,
) -> str:
    """Extraits YAML prêts à review pour les quatre fichiers de defaults.

    Un seul document YAML valide (clés de premier niveau distinctes), avec
    en-tête « À VALIDER ». Les clés des entrées sont strictement celles des
    entrées existantes des fichiers cibles ; rien n'est appliqué ni commité.
    """
    id_yaml = _yaml_chaine(model_id)
    file_yaml = _yaml_chaine(filename)
    k, v = str(preset["k"]), str(preset["v"])
    if k == v:
        swap_kv = f"    kv_type: {v}\n"
    else:
        swap_kv = f"    kv_type_k: {k}\n    kv_type_v: {v}\n"
    size_gib = f"{int(size_bytes) / (1024 ** 3):.2f}"
    return (
        "# ============================================================================\n"
        "# À VALIDER — extraits générés par scripts/bench_candidat.py (#418)\n"
        "# NE PAS APPLIQUER AUTOMATIQUEMENT : reporter ces blocs à la main dans les\n"
        "# defaults du rôle après revue et tests. Aucun commit/apply automatique.\n"
        "# Cibles : roles/bc250_node/defaults/main/10_models_catalog.yml  (bc250_models)\n"
        "#          roles/bc250_node/defaults/main/15_model_selection.yml (bc250_model_bundles)\n"
        "#          roles/bc250_node/defaults/main/25_swap_models.yml     (bc250_swap_models)\n"
        "#          roles/bc250_node/defaults/main/20_inference_presets.yml (bc250_router_presets)\n"
        f"# Preset KV mesuré : {preset['nom']}\n"
        "# ============================================================================\n"
        "\n"
        "# --- 10_models_catalog.yml : ajouter dans la liste bc250_models ---\n"
        "bc250_models:\n"
        f"  - name: {file_yaml}\n"
        f"    url: {_yaml_chaine(url)}\n"
        f"    sha256: {_yaml_chaine(sha256)}\n"
        f"    size_gib: {size_gib}\n"
        "\n"
        "# --- 15_model_selection.yml : ajouter dans la liste bc250_model_bundles ---\n"
        "bc250_model_bundles:\n"
        f"  - id: {id_yaml}\n"
        f"    files: [{file_yaml}]\n"
        "\n"
        "# --- 25_swap_models.yml : ajouter dans la liste bc250_swap_models ---\n"
        "bc250_swap_models:\n"
        f"  - id: {id_yaml}\n"
        f"    name: {_yaml_chaine(model_id + ' (candidat)')}\n"
        f"    file: {file_yaml}\n"
        f"    ctx: {CTX_SERVEUR}\n"
        "    parallel: 1\n"
        + swap_kv
        + "    spec_ngram: false\n"
        "\n"
        "# --- 20_inference_presets.yml : ajouter dans bc250_router_presets ---\n"
        "bc250_router_presets:\n"
        f"  {id_yaml}:\n"
        f"    c: {CTX_SERVEUR}\n"
        "    parallel: 1\n"
        f"    cache-type-k: {k}\n"
        f"    cache-type-v: {v}\n"
    )


def _ecrire_yaml_atomique(chemin, texte: str, prod_dir=None) -> None:
    """Écrit le YAML dans un fichier temporaire voisin puis ``os.replace`` atomique."""
    cible = pathlib.Path(chemin)
    if _dans_prod(cible, prod_dir):
        raise CandidatError(f"écriture dans le catalogue de production refusée : {cible}")
    cible.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=str(cible.parent),
            prefix=f".{cible.name}.",
            suffix=".tmp",
            delete=False,
        ) as flux:
            tmp = pathlib.Path(flux.name)
            flux.write(texte)
            flux.flush()
            os.fsync(flux.fileno())
        os.replace(tmp, cible)
        tmp = None
    finally:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass


def _ajouter_record_jsonl(chemin, record: dict) -> None:
    p = pathlib.Path(chemin)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8", newline="\n") as flux:
        flux.write(json.dumps(record, ensure_ascii=False) + "\n")
        flux.flush()


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def _nom_sur(model_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(model_id or "")).strip("._") or "candidat"


def run_candidate(
    url: str,
    *,
    model_id=None,
    filename=None,
    work_dir=DEFAULT_WORK_DIR,
    port: int = DEFAULT_PORT,
    llama_server: str = DEFAULT_LLAMA_SERVER,
    expected_size=None,
    allow_unknown_size: bool = False,
    disk_margin_bytes: int = MARGE_DISQUE_DEFAUT_MIB * 1024 * 1024,
    min_decode: float = DECODE_MIN_DEFAUT,
    min_qualite: float = QUALITE_MIN_DEFAUT,
    mem_threshold_mib: int = SEUIL_MEM_DEFAUT_MIB,
    poll_interval_s: float = 2.0,
    server_timeout_s: float = 300.0,
    http_timeout_s: float = 400.0,
    download_timeout_s: float = 60.0,
    prefill_targets=PREFILL_DEFAUT,
    patch_timeout_s: float = catalogue.PATCH_TIMEOUT_S,
    prod_models_dir=None,
    out_jsonl=None,
    out_yaml=None,
    free_bytes_fn=None,
    head_fn=None,
    open_fn=None,
    mem_probe_fn=None,
    launcher_factory=None,
    http_post_fn=None,
    standard_bench_fn=None,
    agent_bench_fn=None,
    sha256_fn=None,
    cancel_event=None,
    now_fn=None,
    session_stop_path=DEFAULT_SESSION_STOP_PATH,
) -> dict:
    """Exécute le harness complet hors-ligne (dépendances injectables) et renvoie le record."""
    prod = pathlib.Path(prod_models_dir if prod_models_dir is not None else PROD_MODELS_DIR)
    work = pathlib.Path(work_dir)
    fichier = valider_nom_fichier(filename or nom_fichier_depuis_url(url))
    model = str(model_id if model_id is not None else deriver_model_id(fichier))
    out_jsonl_path = pathlib.Path(out_jsonl) if out_jsonl else work / "verdicts.jsonl"
    out_yaml_path = (
        pathlib.Path(out_yaml) if out_yaml else work / f"extraits-{_nom_sur(model)}.yaml"
    )
    horloge = now_fn or (lambda: datetime.now(timezone.utc).isoformat())
    maintenant = horloge()
    record = {
        "model": model,
        "url": str(url),
        "timestamp": maintenant,
        "ts": maintenant,
        "verdict": None,
        "ok": False,
        "reasons": [],
        "metrics": {
            "decode_prose": None,
            "decode_code": None,
            "decode_tok_s": None,
            "decode_mesures_presentes": None,
            "decode_mesures": None,
            "ttft_ms": None,
            "ttft_8k_ms": None,
            "ttft_16k_ms": None,
            "tool_ok": None,
            "tool_ratio": None,
            "patch_ratio": None,
            "quality_score": None,
            "mem_avail_min_mib": None,
            "standard": None,
            "agent_code": None,
            "standard_exit_code": None,
            "agent_exit_code": None,
            "seuils": {
                "decode_min_tok_s": float(min_decode),
                "qualite_min": float(min_qualite),
                "mem_seuil_mib": int(mem_threshold_mib),
                "marge_disque_octets": int(disk_margin_bytes),
            },
        },
        "sha256": None,
        "yaml_output": None,
        "preset_kv": None,
        "port": port,
        "work_dir": str(work),
    }
    reasons = record["reasons"]
    metrics = record["metrics"]
    metrics["session_stop_path"] = str(session_stop_path) if session_stop_path else None
    temp_root = None
    gguf_path = None
    launcher = None
    guard = None
    rec_agent = None
    work_prepare = False
    yaml_ecrit = False

    try:
        # Garde #453 : aucun lancement (ni disque, ni téléchargement, ni
        # serveur) si la session a été arrêtée par bc250-bench-guard.
        verifier_session_stop(session_stop_path)
        valider_port(port)
        valider_model_id(model)
        if not isinstance(disk_margin_bytes, int) or isinstance(disk_margin_bytes, bool) or disk_margin_bytes < 0:
            raise CandidatError("marge disque invalide")
        if not (0 <= float(min_qualite) <= 1):
            raise CandidatError("--min-qualite doit être dans [0, 1]")
        if float(min_decode) < 0:
            raise CandidatError("--min-decode doit être >= 0")
        if int(mem_threshold_mib) < 0:
            raise CandidatError("--mem-seuil-mib doit être >= 0")
        for chemin in (work, out_jsonl_path, out_yaml_path):
            if _dans_prod(chemin, prod):
                raise CandidatError(
                    f"écriture dans le catalogue de production refusée : {chemin}"
                )

        taille = resoudre_taille_attendue(url, expected_size, head_fn)
        metrics["taille_attendue_octets"] = taille
        # La sonde disque interroge le work-dir résolu s'il existe déjà (montage
        # ou lien symbolique compris), sinon son parent existant : aucun répertoire
        # de travail n'est créé avant que les gardes disque soient passées.
        sonde_disque = _parent_existant(work)
        libre = int(
            free_bytes_fn(sonde_disque)
            if free_bytes_fn
            else _espace_libre_disque(sonde_disque)
        )
        metrics["espace_libre_octets"] = libre
        if taille is None and not allow_unknown_size:
            raise TailleInconnue(
                "taille attendue inconnue (aucun --expected-size ni Content-Length) ; "
                "refus avant téléchargement sauf --allow-unknown-size"
            )
        if taille is None:
            requis = int(disk_margin_bytes)
            if libre < requis:
                raise DisqueInsuffisant(requis, libre, None, disk_margin_bytes)
        else:
            requis = verifier_disque(taille, libre, disk_margin_bytes)
        metrics["espace_requis_octets"] = requis

        work.mkdir(parents=True, exist_ok=True)
        work_prepare = True
        temp_root = pathlib.Path(tempfile.mkdtemp(prefix="candidat-", dir=str(work)))
        gguf_path = telecharger_candidat(
            url,
            temp_root,
            fichier,
            taille,
            open_fn=open_fn,
            cancel_event=cancel_event,
            timeout=download_timeout_s,
        )
        taille_reelle = gguf_path.stat().st_size
        metrics["taille_fichier_octets"] = taille_reelle

        holder = {}

        def arret_serveur():
            _arreter_sans_lever(holder.get("serveur"))

        guard = GardeMemoire(
            mem_probe_fn or _mem_available_mib,
            mem_threshold_mib,
            poll_interval_s,
            arret_serveur,
        )
        guard.verifier()

        fabrique = launcher_factory or (lambda: ServeurEphemere(timeout_s=server_timeout_s))
        launcher = fabrique()
        holder["serveur"] = launcher
        preset_utilise = None
        derniere_erreur = None
        dernier_oom = False
        commandes = []
        for idx, preset in enumerate(PRESETS_KV):
            guard.verifier()
            cmd = construire_commande_serveur(llama_server, gguf_path, model, port, preset)
            commandes.append(cmd)
            try:
                launcher.demarrer(cmd, str(temp_root / f"llama-server-{idx + 1}.log"))
                preset_utilise = preset
                break
            except Exception as exc:  # noqa: BLE001 - repli unique sur échec démarrage/OOM
                derniere_erreur = f"{type(exc).__name__}: {exc}"[:400]
                dernier_oom = bool(getattr(exc, "oom", False)) or _contient_oom(str(exc))
                _arreter_sans_lever(launcher)
        metrics["commandes_serveur"] = commandes
        metrics["presets_tentes"] = [p["nom"] for p in PRESETS_KV[: len(commandes)]]

        if preset_utilise is None:
            if guard.depassee:
                _ajouter_raison(reasons, "oom_guard")
            else:
                _ajouter_raison(reasons, "oom_serveur" if dernier_oom else "serveur_echec")
                if derniere_erreur:
                    metrics["erreur_serveur"] = derniere_erreur
        else:
            record["preset_kv"] = preset_utilise["nom"]
            metrics["preset_kv"] = dict(preset_utilise)
            guard.demarrer_surveillance()
            base_url = f"http://127.0.0.1:{port}"
            poster = http_post_fn or _post_llama

            def generate_fn(appel_modele, messages, max_tokens, **extra):
                guard.verifier()
                if not launcher.vivant():
                    raise CandidatError("serveur éphémère arrêté pendant le banc")
                payload = {
                    "model": appel_modele,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    # Même défaut que bench_modele.generate (#417) : thinking coupé.
                    # `extra` est appliqué après et peut donc le surcharger explicitement.
                    "chat_template_kwargs": {"enable_thinking": False},
                }
                payload.update(extra)
                return poster(base_url + "/v1/chat/completions", payload, http_timeout_s)

            def memory_fn():
                return {"avail_mib": guard.verifier()}

            rec_std = None
            standard_ok = False
            try:
                if standard_bench_fn is not None:
                    resultat = standard_bench_fn(model, generate_fn, memory_fn)
                else:
                    resultat = _executer_banc_standard(model, generate_fn, memory_fn, temp_root)
                rec_std, exit_std = _normaliser_resultat_banc(resultat, model)
            except (Exception, SystemExit) as exc:  # noqa: BLE001
                rec_std, exit_std = _record_erreur_banc(model, exc), 1
            rec_std = _journaliser_et_relire(rec_std, temp_root / "standard.jsonl")
            metrics["standard"] = rec_std
            metrics["standard_exit_code"] = int(exit_std)
            standard_ok = int(exit_std) == 0 and rec_std.get("status") == "ok"
            if not standard_ok:
                _ajouter_raison(reasons, "banc_standard_erreur")
                if rec_std.get("error") and not record.get("error"):
                    record["error"] = str(rec_std["error"])[:400]
            if rec_std.get("error") and _contient_oom(rec_std.get("error")):
                _ajouter_raison(reasons, "oom_serveur")

            if standard_ok and not guard.depassee:
                try:
                    if agent_bench_fn is not None:
                        resultat = agent_bench_fn(
                            model, generate_fn, memory_fn, prefill_targets, patch_timeout_s
                        )
                    else:
                        resultat = _executer_agent_code(
                            model, generate_fn, memory_fn, temp_root,
                            prefill_targets, patch_timeout_s,
                        )
                    rec_agent, exit_agent = _normaliser_resultat_banc(resultat, model)
                except (Exception, SystemExit) as exc:  # noqa: BLE001
                    rec_agent, exit_agent = _record_erreur_banc(model, exc), 1
                rec_agent = _journaliser_et_relire(rec_agent, temp_root / "agent_code.jsonl")
                metrics["agent_code"] = rec_agent
                metrics["agent_exit_code"] = int(exit_agent)
                if int(exit_agent) != 0 or rec_agent.get("status") != "ok":
                    _ajouter_raison(reasons, "banc_agent_erreur")
                    if rec_agent.get("error") and not record.get("error"):
                        record["error"] = str(rec_agent["error"])[:400]
                if rec_agent.get("error") and _contient_oom(rec_agent.get("error")):
                    _ajouter_raison(reasons, "oom_serveur")

            evaluer_metriques(
                record, rec_std, rec_agent, min_decode=min_decode, min_qualite=min_qualite
            )
            # Arrêt de la garde et contrôle final AVANT tout SHA/YAML persistant.
            if guard is not None:
                guard.arreter()
                metrics["mem_avail_min_mib"] = guard.min_mib
                if guard.depassee:
                    _ajouter_raison(reasons, "oom_guard")
                    if guard.motif and not record.get("error"):
                        record["error"] = guard.motif

            if not reasons:
                sha = sha256_fn(gguf_path) if sha256_fn else calculer_sha256(gguf_path)
                taille_reelle = gguf_path.stat().st_size
                # Dernier contrôle explicite après le hash : couvre une baisse de
                # mémoire survenue pendant le calcul qui a suivi l'arrêt de la boucle.
                if guard is not None:
                    guard.verifier()
                    if guard.depassee:
                        _ajouter_raison(reasons, "oom_guard")
                        if guard.motif and not record.get("error"):
                            record["error"] = guard.motif
                if not reasons:
                    texte_yaml = generer_extraits_yaml(
                        model, fichier, str(url), sha, taille_reelle, preset_utilise
                    )
                    _ecrire_yaml_atomique(out_yaml_path, texte_yaml, prod)
                    yaml_ecrit = True
                    # Re-contrôle après écriture atomique : si la garde tombe ici,
                    # le finally supprime le YAML et le SHA n'est pas publié.
                    if guard is not None:
                        guard.verifier()
                        if guard.depassee:
                            _ajouter_raison(reasons, "oom_guard")
                            if guard.motif and not record.get("error"):
                                record["error"] = guard.motif
                    if not reasons:
                        record["sha256"] = sha
                        record["yaml_output"] = str(out_yaml_path)
                        metrics["taille_fichier_octets"] = taille_reelle
                        record["ok"] = True

    except SessionStopPresent as exc:
        _ajouter_raison(reasons, "session_stop")
        record["error"] = str(exc)
    except ModelIdInvalide as exc:
        _ajouter_raison(reasons, "model_id_invalide")
        record["error"] = str(exc)
    except TailleInconnue as exc:
        _ajouter_raison(reasons, "taille_inconnue")
        record["error"] = str(exc)
    except DisqueInsuffisant as exc:
        _ajouter_raison(reasons, "disque_insuffisant")
        record["error"] = str(exc)
        metrics["espace_requis_octets"] = exc.requis
        metrics["espace_libre_octets"] = exc.libre
    except GardeMemoireDepassee as exc:
        _ajouter_raison(reasons, "oom_guard")
        record["error"] = str(exc)
        metrics["mem_avail_min_mib"] = guard.min_mib if guard is not None else exc.mesure_mib
    except TelechargementAnnule as exc:
        _ajouter_raison(reasons, "telechargement_annule")
        record["error"] = str(exc)
    except TelechargementErreur as exc:
        _ajouter_raison(reasons, "telechargement_echoue")
        record["error"] = str(exc)
    except Exception as exc:  # noqa: BLE001 - tout échec finit en rejet consigné
        if "catalogue de production" in str(exc):
            _ajouter_raison(reasons, "ecriture_catalogue_prod_refusee")
        else:
            _ajouter_raison(reasons, "exception")
        record["error"] = f"{type(exc).__name__}: {exc}"[:400]
    finally:
        if guard is not None:
            guard.arreter()
            metrics["mem_avail_min_mib"] = guard.min_mib
            if guard.depassee:
                _ajouter_raison(reasons, "oom_guard")
                if guard.motif and not record.get("error"):
                    record["error"] = guard.motif
        if launcher is not None:
            _arreter_sans_lever(launcher)
        if temp_root is not None:
            _supprimer_sans_toucher_prod(temp_root, prod)
        record["ok"] = bool(record["ok"] and not reasons)
        record["verdict"] = "accepte" if record["ok"] else "rejete"
        if not record["ok"]:
            if yaml_ecrit:
                _supprimer_sans_toucher_prod(out_yaml_path, prod)
            record["sha256"] = None
            record["yaml_output"] = None
        if _dans_prod(out_jsonl_path, prod):
            record["journal_erreur"] = "sortie JSONL dans le catalogue de production refusée"
        elif not work_prepare and not work.exists() and _dans_prod(out_jsonl_path, work):
            # Refus avant création du bac : ne pas recréer le work-dir pour le journal.
            record["journal_erreur"] = "bac de travail non créé (refus avant préparation)"
        else:
            try:
                _ajouter_record_jsonl(out_jsonl_path, record)
            except OSError as exc:
                record["journal_erreur"] = f"{type(exc).__name__}: {exc}"[:200]
    return record


# ---------------------------------------------------------------------------
# CLI et dry-run
# ---------------------------------------------------------------------------


def _resoudre_url(args) -> str:
    url = getattr(args, "url_option", None) or getattr(args, "url", None)
    if not url:
        raise ValueError("URL du candidat requise (positionnelle ou --url)")
    return str(url)


def _chemin_sortie(work_dir: str, valeur, defaut_relatif: str) -> str:
    if valeur:
        return str(valeur)
    return str(pathlib.Path(work_dir) / defaut_relatif)


def format_plan(args, *, free_bytes_fn=None, mem_probe_fn=None) -> str:
    """Plan dry-run complet : aucune résolution HEAD, aucun téléchargement, aucune écriture."""
    url = _resoudre_url(args)
    fichier = valider_nom_fichier(
        args.filename or nom_fichier_depuis_url(url)
    )
    model = valider_model_id(
        args.model_id if args.model_id is not None else deriver_model_id(fichier)
    )
    work = pathlib.Path(args.work_dir)
    out_jsonl = _chemin_sortie(args.work_dir, args.out_jsonl, "verdicts.jsonl")
    out_yaml = _chemin_sortie(
        args.work_dir, args.out_yaml, f"extraits-{_nom_sur(model)}.yaml"
    )
    marge = int(args.disk_margin_mib) * 1024 * 1024
    if args.expected_size is not None:
        taille_txt = f"{args.expected_size} octets (--expected-size)"
        requis = int(args.expected_size) + marge
        requis_txt = f"{requis} octets (taille + marge {args.disk_margin_mib} Mio)"
    else:
        taille_txt = (
            "inconnue (HEAD non appelé en dry-run ; refus au lancement sauf "
            "--allow-unknown-size)"
        )
        requis = marge if args.allow_unknown_size else None
        requis_txt = (
            f"marge seule {marge} octets (--allow-unknown-size)"
            if args.allow_unknown_size
            else "indéterminé (taille inconnue -> refus)"
        )
    try:
        sonde_disque = _parent_existant(work)
        libre = int(
            free_bytes_fn(sonde_disque)
            if free_bytes_fn
            else _espace_libre_disque(sonde_disque)
        )
        if requis is None:
            etat_disque = "REFUS prévu (taille inconnue)"
        elif libre >= requis:
            etat_disque = "OK"
        else:
            etat_disque = "REFUS prévu (espace libre insuffisant)"
        libre_txt = f"{libre} octets"
    except Exception as exc:  # noqa: BLE001
        libre_txt = f"indisponible ({type(exc).__name__}: {exc})"
        etat_disque = "INCONNU (sonde disque en échec -> refus au lancement)"
    try:
        mem = mem_probe_fn() if mem_probe_fn is not None else _mem_available_mib()
    except Exception:  # noqa: BLE001
        mem = None
    if _est_nombre(mem):
        mem_txt = (
            f"{int(mem)} Mio ({'OK' if int(mem) > args.mem_seuil_mib else 'REFUS prévu'})"
        )
    else:
        mem_txt = "indisponible (sonde en échec -> rejet oom_guard au lancement)"
    placeholder = work / "<bac-temporaire>" / fichier
    lignes = [
        "=== bench_candidat — plan d'exécution (dry-run) ===",
        f"Candidat : id={model} ; fichier={fichier}",
        f"URL : {url}",
        f"Répertoire de travail : {work}",
        f"Catalogue de production protégé (jamais écrit/supprimé) : {PROD_MODELS_DIR}",
        f"Port éphémère : {args.port} (production {PORT_PROD} distincte, 127.0.0.1 uniquement)",
        f"Taille attendue : {taille_txt}",
        f"Marge de sécurité disque : {args.disk_margin_mib} Mio ({marge} octets)",
        f"Espace requis : {requis_txt}",
        f"Espace libre mesuré : {libre_txt} -> {etat_disque}",
        f"MemAvailable mesuré : {mem_txt} ; seuil strict > {args.mem_seuil_mib} Mio avant et pendant",
        "Presets KV (matrice sûre, un seul repli) :",
    ]
    for idx, preset in enumerate(PRESETS_KV, 1):
        cmd = construire_commande_serveur(
            args.llama_server, placeholder, model, args.port, preset
        )
        lignes.append(f"  {idx}) {preset['nom']} — commande : {' '.join(cmd)}")
    lignes += [
        "Bancs (contre le serveur éphémère uniquement) :",
        "  1) standard : bench_modele.py (grille standard, sans passerelle/SSH) -> JSONL bac",
        (
            "  2) agent-code : bench_catalogue.run_campaign(profile='agent-code') "
            "(équivalent --profile agent-code --fail-on-error) -> JSONL bac"
        ),
        (
            f"Seuils verdict : rejet si OOM/garde mémoire, decode < {args.min_decode:g} tok/s, "
            f"tool-calling KO/score nul, qualité absente/0 ou < {args.min_qualite:g} "
            "(contrôle FR/JSON standard + patchs vérifiés agent-code ; defaut conservateur 1.0)"
        ),
        f"Sorties explicites : JSONL={out_jsonl} ; YAML (si accepté)={out_yaml}",
        "Nettoyage : arrêt serveur et suppression du bac/GGUF temporaires en finally.",
        "Aucun appel réseau, aucun processus lancé, aucune écriture : dry-run.",
    ]
    return "\n".join(lignes)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=(
            "Harness sandboxé de bench d'un GGUF candidat BC-250 : gardes disque/mémoire, "
            "serveur éphémère isolé, verdict JSONL, SHA256 et extraits YAML à valider."
        ),
        epilog=(
            "Exemple : python3 scripts/bench_candidat.py --dry-run "
            "--url https://exemple.invalid/modele.gguf --id mon-modele --expected-size 1073741824"
        ),
    )
    ap.add_argument("url", nargs="?", help="URL du GGUF candidat (ou utiliser --url)")
    ap.add_argument("--url", dest="url_option", help="URL du GGUF candidat")
    ap.add_argument("--id", dest="model_id", default=None, help="identifiant llama-swap candidat")
    ap.add_argument("--filename", default=None, help="nom du fichier GGUF temporaire")
    ap.add_argument("--work-dir", "--workdir", dest="work_dir", default=DEFAULT_WORK_DIR)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--llama-server", default=DEFAULT_LLAMA_SERVER)
    ap.add_argument(
        "--expected-size", "--expected-size-bytes", dest="expected_size", type=int, default=None
    )
    ap.add_argument("--allow-unknown-size", action="store_true")
    ap.add_argument("--disk-margin-mib", type=int, default=MARGE_DISQUE_DEFAUT_MIB)
    ap.add_argument("--mem-seuil-mib", type=int, default=SEUIL_MEM_DEFAUT_MIB)
    ap.add_argument("--min-decode", type=float, default=DECODE_MIN_DEFAUT)
    ap.add_argument("--min-qualite", type=float, default=QUALITE_MIN_DEFAUT)
    ap.add_argument("--mem-poll-s", type=float, default=2.0)
    ap.add_argument("--server-timeout", type=float, default=300.0)
    ap.add_argument("--http-timeout", type=float, default=400.0)
    ap.add_argument("--download-timeout", type=float, default=60.0)
    ap.add_argument("--prefill-sizes", default="8000,16000")
    ap.add_argument("--patch-timeout", type=float, default=catalogue.PATCH_TIMEOUT_S)
    ap.add_argument("--out-jsonl", default=None)
    ap.add_argument("--out-yaml", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--session-stop", default=DEFAULT_SESSION_STOP_PATH,
                    help="verrou SESSION_STOP du garde #453 (défaut " + DEFAULT_SESSION_STOP_PATH + ")")
    return ap


def main(
    argv=None,
    *,
    free_bytes_fn=None,
    mem_probe_fn=None,
    head_fn=None,
    open_fn=None,
    launcher_factory=None,
    http_post_fn=None,
    standard_bench_fn=None,
    agent_bench_fn=None,
    sha256_fn=None,
    now_fn=None,
) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        url = _resoudre_url(args)
        if urllib.parse.urlparse(url).scheme not in ("http", "https"):
            raise ValueError("URL http(s) requise")
        valider_port(args.port)
        if args.model_id is not None:
            valider_model_id(args.model_id)
        if args.expected_size is not None and args.expected_size < 1:
            raise ValueError("--expected-size doit être strictement positif")
        if args.disk_margin_mib < 0:
            raise ValueError("--disk-margin-mib doit être >= 0")
        if args.min_decode < 0:
            raise ValueError("--min-decode doit être >= 0")
        if not (0 <= args.min_qualite <= 1):
            raise ValueError("--min-qualite doit être dans [0, 1]")
        if args.mem_seuil_mib < 0:
            raise ValueError("--mem-seuil-mib doit être >= 0")
        if args.mem_poll_s < 0:
            raise ValueError("--mem-poll-s doit être >= 0")
        if args.patch_timeout <= 0:
            raise ValueError("--patch-timeout doit être > 0")
        prefill = catalogue.parse_prefill_sizes(args.prefill_sizes)
    except (ValueError, CandidatError) as exc:
        ap.error(str(exc))

    if args.dry_run:
        try:
            print(format_plan(args, free_bytes_fn=free_bytes_fn, mem_probe_fn=mem_probe_fn))
        except CandidatError as exc:
            ap.error(str(exc))
        return 0

    try:
        record = run_candidate(
            url,
            model_id=args.model_id,
            filename=args.filename,
            work_dir=args.work_dir,
            port=args.port,
            llama_server=args.llama_server,
            expected_size=args.expected_size,
            allow_unknown_size=args.allow_unknown_size,
            disk_margin_bytes=args.disk_margin_mib * 1024 * 1024,
            min_decode=args.min_decode,
            min_qualite=args.min_qualite,
            mem_threshold_mib=args.mem_seuil_mib,
            poll_interval_s=args.mem_poll_s,
            server_timeout_s=args.server_timeout,
            http_timeout_s=args.http_timeout,
            download_timeout_s=args.download_timeout,
            prefill_targets=prefill,
            patch_timeout_s=args.patch_timeout,
            out_jsonl=args.out_jsonl,
            out_yaml=args.out_yaml,
            free_bytes_fn=free_bytes_fn,
            head_fn=head_fn,
            open_fn=open_fn,
            mem_probe_fn=mem_probe_fn,
            launcher_factory=launcher_factory,
            http_post_fn=http_post_fn,
            standard_bench_fn=standard_bench_fn,
            agent_bench_fn=agent_bench_fn,
            sha256_fn=sha256_fn,
            now_fn=now_fn,
            session_stop_path=args.session_stop,
        )
    except CandidatError as exc:
        ap.error(str(exc))
    resume = {
        "model": record["model"],
        "verdict": record["verdict"],
        "reasons": record["reasons"],
        "sha256": record["sha256"],
        "yaml_output": record["yaml_output"],
    }
    if record.get("journal_erreur"):
        resume["journal_erreur"] = record["journal_erreur"]
    if record.get("error"):
        resume["error"] = record["error"]
    print(json.dumps(resume, ensure_ascii=False))
    return 0 if record["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
