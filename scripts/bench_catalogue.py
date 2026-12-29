#!/usr/bin/env python3
"""Banc comparatif des modèles du catalogue BC-250.

Usage :
  python3 scripts/bench_catalogue.py --dry-run --models id1,id2
  python3 scripts/bench_catalogue.py --out-jsonl /tmp/campagne.jsonl --out-md /tmp/campagne.md
  python3 scripts/bench_catalogue.py --skip-embeddings --reasoning-effort low \
      --out-jsonl /tmp/campagne.jsonl --out-md /tmp/campagne.md
  python3 scripts/bench_catalogue.py --profile agent-code --dry-run --models id1,id2
  python3 scripts/bench_catalogue.py --profile agent-code --models id1,id2 \
      --out-jsonl /tmp/agent-code.jsonl --out-md /tmp/agent-code.md

Profil `agent-code` (#417) : prefill longs 8k/16k déterministes (TTFT, débit,
ratio cache_reuse exposé par le serveur ou 0 explicite), scénario d'outils
multi-tours (read_file, edit_file, grep, run_command, list_files ; schémas
JSON stricts), patches Python vérifiés par exécution locale en bac temporaire
borné. Le profil `standard` (défaut) garde exactement son comportement.

Le script benche en séquence une liste de modèles du catalogue avec une grille
homogène et débruitée : `seed=42`, `temperature=0`, décodage prose + code,
prefill sur ~800 jetons, qualité FR / JSON strict / tool call deux tours, sonde
`MemAvailable` minimum, `gtt_used` maximum, température et SCLK maximum.

Il réutilise les helpers de `scripts/bench_modele.py` (sonde DRM, appels
`/admin/*`, génération, scores de qualité) sans modifier son API. Le
`keep-awake` est posé une seule fois pour toute la campagne et rendu dans un
`finally`, même si un modèle échoue ou si la campagne s'interrompt.

Chaque modèle est isolé : une erreur HTTP, un timeout ou un OOM est consigné
dans le JSONL (écrit et vidé après chaque modèle) et dans le tableau Markdown,
puis le lot continue. Aucune dépendance externe, aucun secret ni adresse privée
codée en dur : la passerelle et la cible SSH viennent de l'environnement via
`bench_modele`.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import json
import os
import pathlib
import re
import secrets
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

_ICI = pathlib.Path(__file__).resolve().parent
if str(_ICI) not in sys.path:
    sys.path.insert(0, str(_ICI))

import bench_modele as bench

RACINE = _ICI.parent
SWAP_DEFAUT = RACINE / "roles/bc250_node/defaults/main/25_swap_models.yml"

SEED = 42
TEMPERATURE = 0
MAX_TOKENS_DECODE = 256
MAX_TOKENS_PREFILL = 16
MAX_TOKENS_QUALITE = 512
MAX_TOKENS_TOOL_FINAL = 256
PREFILL_FILLER = ("Le routeur d inference gere la memoire, la file, le cache et le contexte. ") * 45
LOAD_USER = "Réponds par OK."
CODE_USER = (
    "Écris une fonction Python itérative qui calcule le n-ième nombre de Fibonacci, "
    "avec une brève explication en français."
)
TOOL_USER = "Quel temps fait-il à Rennes aujourd'hui ?"

TABLE_COLONNES = (
    "id", "decode_prose", "decode_code", "prefill_800", "ttft_ms",
    "mem_avail_min_mib", "gtt_used", "temp_max_c", "sclk_mhz", "qualite", "statut",
)
COLONNES_NUMERIQUES = {
    "decode_prose", "decode_code", "prefill_800", "ttft_ms",
    "mem_avail_min_mib", "gtt_used", "temp_max_c", "sclk_mhz",
}

_RE_ID = re.compile(r'^  - id: "?([^"\n]+)"?\s*$')
_RE_AUDIO = re.compile(r'^bc250_audio_chat_model:\s*"([^"]+)"', re.MULTILINE)

# --- Profil agent-code (#417) --------------------------------------------
PROFILES = ("standard", "agent-code")
PREFILL_TARGETS_DEFAUT = (8000, 16000)
MAX_TOKENS_PREFILL_AGENT = 16
MAX_TOKENS_TOOL_AGENT = 512
MAX_TOKENS_PATCH = 512
PATCH_TIMEOUT_S = 5.0
_CTX_CHARS_PAR_TOKEN = 4  # estimation grossière pour dimensionner le contexte

TABLE_COLONNES_AGENT = (
    "id", "decode_prose", "decode_code", "prefill_8k", "ttft_8k_ms",
    "prefill_16k", "ttft_16k_ms", "cache_reuse", "tool", "patch",
    "mem_avail_min_mib", "temp_max_c", "sclk_mhz", "statut",
)
COLONNES_NUMERIQUES_AGENT = {
    "decode_prose", "decode_code", "prefill_8k", "ttft_8k_ms",
    "prefill_16k", "ttft_16k_ms", "cache_reuse", "tool_ratio", "patch_ratio",
    "mem_avail_min_mib", "gtt_used", "temp_max_c", "sclk_mhz",
}
COLONNES_TRI_AGENT = set(TABLE_COLONNES_AGENT) | {"tool_ratio", "patch_ratio", "gtt_used"}

AGENT_SYSTEM = {
    "role": "system",
    "content": (
        "Tu es un agent de développement logiciel. Utilise les outils fournis quand "
        "c'est nécessaire et réponds brièvement en français."
    ),
}
AGENT_PREFILL_QUESTION = (
    "\n\n---\nD'après les modules ci-dessus, réponds en une phrase : quel module "
    "contient la fonction de facturation et que fait-elle ?"
)


class BenchError(RuntimeError):
    """Échec d'un appel au modèle (erreur renvoyée par la passerelle, etc.)."""


def _audio_chat_model(swap_path: pathlib.Path) -> str | None:
    """Résout `{{ bc250_audio_chat_model }}` depuis le fichier de defaults voisin."""
    voisin = pathlib.Path(swap_path).with_name("30_audio_and_s2s.yml")
    try:
        texte = voisin.read_text(encoding="utf-8")
    except OSError:
        return None
    m = _RE_AUDIO.search(texte)
    return m.group(1) if m else None


def _est_embedding(ident: str, bloc: str = "", catalogue_embeddings=()) -> bool:
    return (
        ident in catalogue_embeddings
        or "--embeddings" in (bloc or "")
        or "embed" in ident.lower()
        or ident.lower().startswith("bge-m3")
    )


def parse_swap_models(texte: str, audio_chat_model: str | None = None):
    """Extrait `[(id, est_embedding), ...]` du texte de `25_swap_models.yml`.

    Lecture texte sans PyYAML (même contrainte que les tests du rôle). Un bloc
    `- id:` s'étend jusqu'au suivant ; il porte `--embeddings` pour les serveurs
    d'embeddings, ce qui les distingue sans liste codée en dur.
    """
    debuts = [m.start() for m in re.finditer(r"^  - id:", texte, re.MULTILINE)]
    entrees: list[tuple[str, bool]] = []
    vus: set[str] = set()
    for i, debut in enumerate(debuts):
        fin = debuts[i + 1] if i + 1 < len(debuts) else len(texte)
        bloc = texte[debut:fin]
        premiere = bloc.splitlines()[0] if bloc else ""
        m = _RE_ID.match(premiere)
        if not m:
            continue
        ident = m.group(1).strip()
        if ident.startswith("{{") and ident.endswith("}}"):
            ident = audio_chat_model or ""
        if not ident or ident in vus:
            continue
        vus.add(ident)
        entrees.append((ident, _est_embedding(ident, bloc)))
    return entrees


def load_catalog_entries(swap_path: pathlib.Path = SWAP_DEFAUT):
    chemin = pathlib.Path(swap_path)
    texte = chemin.read_text(encoding="utf-8")
    return parse_swap_models(texte, _audio_chat_model(chemin))


def parse_models_file(chemin: pathlib.Path, catalogue_embeddings=()):
    chemin = pathlib.Path(chemin)
    texte = chemin.read_text(encoding="utf-8")
    if "bc250_swap_models:" in texte or re.search(r"^\s*-\s*id:", texte, re.MULTILINE):
        audio = _audio_chat_model(chemin)
        return [
            (ident, emb or _est_embedding(ident, "", catalogue_embeddings))
            for ident, emb in parse_swap_models(texte, audio)
        ]
    entrees: list[tuple[str, bool]] = []
    vus: set[str] = set()
    for ligne in texte.splitlines():
        ident = ligne.strip()
        if not ident or ident.startswith("#") or ident in vus:
            continue
        vus.add(ident)
        entrees.append((ident, _est_embedding(ident, "", catalogue_embeddings)))
    return entrees


def resolve_models(args, swap_path: pathlib.Path = SWAP_DEFAUT):
    """Résout la liste ordonnée des modèles et celle des embeddings ignorés."""
    catalogue: list[tuple[str, bool]] = []
    try:
        catalogue = load_catalog_entries(swap_path)
    except OSError:
        if not args.models and not args.models_file:
            raise ValueError(f"catalogue introuvable : {swap_path}") from None
    catalogue_emb = {ident for ident, emb in catalogue if emb}

    if args.models is not None:
        entrees: list[tuple[str, bool]] = []
        vus: set[str] = set()
        for brut in args.models.split(","):
            ident = brut.strip()
            if not ident or ident in vus:
                continue
            vus.add(ident)
            entrees.append((ident, _est_embedding(ident, "", catalogue_emb)))
    elif args.models_file:
        entrees = parse_models_file(args.models_file, catalogue_emb)
    else:
        entrees = catalogue

    if getattr(args, "skip_embeddings", False):
        modeles = [ident for ident, emb in entrees if not emb]
        ignores = [ident for ident, emb in entrees if emb]
    else:
        modeles = [ident for ident, _ in entrees]
        ignores = []
    return modeles, ignores


def format_plan(modeles, ignores, args) -> str:
    if getattr(args, "profile", "standard") == "agent-code":
        return format_plan_agent(modeles, ignores, args)
    lignes = [
        "=== bench_catalogue — plan d'exécution (dry-run) ===",
        f"Modèles ({len(modeles)}) : " + (", ".join(modeles) if modeles else "(aucun)"),
    ]
    if ignores:
        lignes.append(f"Ignorés — embeddings ({len(ignores)}) : " + ", ".join(ignores))
    lignes += [
        (
            f"Grille : seed={SEED}, temperature={TEMPERATURE}, "
            f"reasoning_effort={args.reasoning_effort or 'défaut passerelle'}"
        ),
        f"  - decode prose : {MAX_TOKENS_DECODE} jetons max, ignore_eos, timings_per_token",
        f"  - decode code  : {MAX_TOKENS_DECODE} jetons max, ignore_eos, timings_per_token",
        (
            f"  - prefill 800  : préfixe long (~800 jetons), {MAX_TOKENS_PREFILL} jetons générés, "
            "TTFT = prompt_ms"
        ),
        f"  - qualité      : FR, JSON strict, tool call 2 tours ({MAX_TOKENS_QUALITE} jetons max)",
        "  - mémoire/GPU  : MemAvailable min, gtt_used max, température max, SCLK max (sonde DRM)",
        "Keep-awake : posé une fois au début si inactif, rendu en finally",
        (
            f"Sorties : JSONL={args.out_jsonl or '(stdout uniquement)'} ; "
            f"MD={args.out_md or '(stdout)'}"
        ),
    ]
    if args.sort_by:
        lignes.append(f"Tri : {args.sort_by}")
    lignes.append("Aucun appel réseau/SSH : dry-run.")
    return "\n".join(lignes)


@contextlib.contextmanager
def keep_awake(api_fn=None):
    """Pose le keep-awake une seule fois pour la campagne et le rend en finally.

    `api_fn` est injectable pour les tests hors ligne ; par défaut c'est
    `bench_modele.api`, résolu à l'appel pour rester mockable.
    """
    appel = api_fn or bench.api
    status = appel("/admin/status")
    possede = not status.get("keep_awake", False)
    if status.get("state") != "ready":
        appel("/admin/wake", {})
    if possede:
        appel("/admin/keep-awake", {"enabled": True})
    try:
        yield possede
    finally:
        if possede:
            appel("/admin/keep-awake", {"enabled": False})


def _format_error(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:300]


def _check(reponse) -> None:
    if not isinstance(reponse, dict):
        raise BenchError(f"réponse invalide : {type(reponse).__name__}")
    if reponse.get("error"):
        raise BenchError(str(reponse["error"]))


def _tok_s(valeur, n, ms):
    if isinstance(valeur, (int, float)) and not isinstance(valeur, bool):
        return round(float(valeur), 1)
    if (
        isinstance(n, (int, float))
        and isinstance(ms, (int, float))
        and not isinstance(n, bool)
        and not isinstance(ms, bool)
        and ms > 0
    ):
        return round(float(n) / (float(ms) / 1000.0), 1)
    return None


def _nouveau_record(modele: str, reasoning_effort: str | None) -> dict:
    return {
        "model": modele,
        "ts": datetime.now(timezone.utc).isoformat(),
        "status": None,
        "error": None,
        "params": {
            "seed": SEED,
            "temperature": TEMPERATURE,
            "reasoning_effort": reasoning_effort,
            "max_tokens_decode": MAX_TOKENS_DECODE,
        },
        "load_s": None,
        "decode_prose": None,
        "decode_code": None,
        "prefill_800": None,
        "ttft_ms": None,
        "prefill_prompt_tok": None,
        "mem_avail_min_mib": None,
        "gtt_used": None,
        "temp_max_c": None,
        "sclk_mhz": None,
        "fr": None,
        "json": None,
        "tool": None,
        "qualite": None,
    }


def _lire_memoire(sonde):
    try:
        mesure = sonde()
    except Exception:  # noqa: BLE001 - une sonde en échec ne doit pas perdre le modèle
        return None
    return mesure if isinstance(mesure, dict) else None


def _absorber(rec: dict, mesure) -> None:
    """Met à jour les extrêmes mémoire/GPU à partir d'une mesure de `memory()`."""
    if not mesure:
        return
    avail = mesure.get("avail_mib")
    if isinstance(avail, (int, float)) and not isinstance(avail, bool):
        val = int(avail)
        rec["mem_avail_min_mib"] = (
            val if rec["mem_avail_min_mib"] is None else min(rec["mem_avail_min_mib"], val)
        )
    gtt = mesure.get("gtt_used")
    if isinstance(gtt, (int, float)) and not isinstance(gtt, bool):
        val = int(gtt)
        rec["gtt_used"] = val if rec["gtt_used"] is None else max(rec["gtt_used"], val)
    gpu = mesure.get("gpu") or {}
    temp = gpu.get("temp_c")
    if isinstance(temp, (int, float)) and not isinstance(temp, bool):
        val = round(float(temp), 1)
        rec["temp_max_c"] = val if rec["temp_max_c"] is None else max(rec["temp_max_c"], val)
    sclk = gpu.get("sclk_mhz")
    if isinstance(sclk, (int, float)) and not isinstance(sclk, bool):
        val = int(sclk)
        rec["sclk_mhz"] = val if rec["sclk_mhz"] is None else max(rec["sclk_mhz"], val)


def bench_model(
    modele: str,
    *,
    reasoning_effort: str | None = None,
    generate_fn=None,
    memory_fn=None,
) -> dict:
    """Mesure un modèle sur la grille homogène ; consigne l'erreur sans lever."""
    generate = generate_fn or bench.generate
    sonde_memoire = memory_fn or bench.memory
    rec = _nouveau_record(modele, reasoning_effort)

    def generer(messages, max_tokens, **extra):
        payload = {"seed": SEED, "temperature": TEMPERATURE}
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        payload.update(extra)
        reponse, ecoule = generate(modele, messages, max_tokens, **payload)
        _check(reponse)
        return reponse, ecoule

    def echantillon():
        _absorber(rec, _lire_memoire(sonde_memoire))

    try:
        _, load_s = generer([bench.SYSTEM, {"role": "user", "content": LOAD_USER}], 8)
        rec["load_s"] = load_s
        echantillon()

        r, _ = generer(
            [bench.SYSTEM, {"role": "user", "content": bench.SPEED_USER}],
            MAX_TOKENS_DECODE, ignore_eos=True, timings_per_token=True,
        )
        t = bench.timings(r)
        rec["decode_prose"] = _tok_s(
            t.get("predicted_per_second"), t.get("predicted_n"), t.get("predicted_ms")
        )
        echantillon()

        r, _ = generer(
            [bench.SYSTEM, {"role": "user", "content": CODE_USER}],
            MAX_TOKENS_DECODE, ignore_eos=True, timings_per_token=True,
        )
        t = bench.timings(r)
        rec["decode_code"] = _tok_s(
            t.get("predicted_per_second"), t.get("predicted_n"), t.get("predicted_ms")
        )
        echantillon()

        prefixe = [
            bench.SYSTEM,
            {"role": "user", "content": PREFILL_FILLER + " Quelle est la capitale de la France ?"},
        ]
        r, _ = generer(prefixe, MAX_TOKENS_PREFILL, timings_per_token=True)
        t = bench.timings(r)
        rec["prefill_800"] = _tok_s(
            t.get("prompt_per_second"), t.get("prompt_n"), t.get("prompt_ms")
        )
        prompt_ms = t.get("prompt_ms")
        rec["ttft_ms"] = (
            round(float(prompt_ms), 1)
            if isinstance(prompt_ms, (int, float)) and not isinstance(prompt_ms, bool)
            else None
        )
        rec["prefill_prompt_tok"] = t.get("prompt_n")
        echantillon()

        r, _ = generer(
            [bench.SYSTEM, {"role": "user", "content": TOOL_USER}],
            MAX_TOKENS_QUALITE, tools=[bench.TOOL],
        )
        calls = (r.get("choices") or [{}])[0].get("message", {}).get("tool_calls") or []
        args_ok = False
        for c in calls:
            try:
                a = json.loads(c["function"]["arguments"])
                args_ok = args_ok or (isinstance(a, dict) and bool(a.get("city")))
            except (KeyError, TypeError, json.JSONDecodeError):
                continue
        final = None
        if calls:
            msgs = [
                bench.SYSTEM,
                {"role": "user", "content": TOOL_USER},
                {"role": "assistant", "content": "", "tool_calls": calls},
                {
                    "role": "tool",
                    "tool_call_id": calls[0].get("id", "call_1"),
                    "content": "12 °C, ensoleillé à Rennes.",
                },
            ]
            final, _ = generer(msgs, MAX_TOKENS_TOOL_FINAL)
        texte_final = bench.content(final)[:160] if final else None
        rec["tool"] = {
            "calls": len(calls),
            "args_ok": args_ok,
            "final": texte_final,
            "ok": bool(calls and args_ok and texte_final),
        }

        r, _ = generer(
            [bench.SYSTEM, {"role": "user", "content": bench.FR_USER}], MAX_TOKENS_QUALITE
        )
        texte_fr = bench.content(r)
        rec["fr"] = dict(bench.fr_score(texte_fr), head=texte_fr[:160])

        r, _ = generer(
            [bench.SYSTEM, {"role": "user", "content": bench.JSON_USER}],
            MAX_TOKENS_QUALITE, response_format={"type": "json_object"},
        )
        texte_json = bench.content(r)
        rec["json"] = dict(bench.json_score(texte_json), head=texte_json[:160])

        echantillon()

        rec["qualite"] = {
            "fr": bool(rec["fr"]["ok"]),
            "json": bool(rec["json"]["ok"]),
            "tool": bool(rec["tool"]["ok"]),
        }
        rec["status"] = "ok"
    except Exception as exc:  # noqa: BLE001 - isole erreurs HTTP, timeout, OOM
        rec["status"] = "error"
        rec["error"] = _format_error(exc)
    return rec


def _record_erreur(modele: str, exc: BaseException, reasoning_effort: str | None) -> dict:
    rec = _nouveau_record(modele, reasoning_effort)
    rec["status"] = "error"
    rec["error"] = _format_error(exc)
    return rec


def _valeur_tri(rec: dict, colonne: str):
    if colonne == "id":
        return rec.get("model")
    if colonne == "statut":
        return rec.get("status")
    return rec.get(colonne)


def sort_records(records, sort_by: str | None, profile: str = "standard", colonnes=None):
    """Trie une copie : métriques numériques décroissantes (n/a en dernier)."""
    if not sort_by:
        return list(records)
    if profile == "agent-code":
        extras = {"tool_ratio", "patch_ratio", "gtt_used"}
        colonnes_tri = set(colonnes) | extras if colonnes else set(COLONNES_TRI_AGENT)
        numeriques = set(COLONNES_NUMERIQUES_AGENT)

        def est_numerique(colonne):
            return colonne in numeriques or colonne.startswith(
                ("prefill_", "ttft_", "cache_reuse_")
            )
    else:
        colonnes_tri, numeriques = set(TABLE_COLONNES), COLONNES_NUMERIQUES

        def est_numerique(colonne):
            return colonne in numeriques

    if sort_by not in colonnes_tri:
        raise ValueError(f"colonne de tri inconnue : {sort_by}")
    if est_numerique(sort_by):
        def est_nombre(r):
            v = _valeur_tri(r, sort_by)
            return isinstance(v, (int, float)) and not isinstance(v, bool)

        avec = [r for r in records if est_nombre(r)]
        sans = [r for r in records if not est_nombre(r)]
        avec.sort(key=lambda r: _valeur_tri(r, sort_by), reverse=True)
        return avec + sans
    return sorted(records, key=lambda r: str(_valeur_tri(r, sort_by) or ""))


def _echapper(texte) -> str:
    return " ".join(str(texte).splitlines()).replace("|", "\\|")


def _fmt_nombre(valeur, decimales=None) -> str:
    if valeur is None or isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return "n/a"
    if decimales is None:
        return str(round(valeur))
    return f"{float(valeur):.{decimales}f}"


def _format_qualite(rec: dict) -> str:
    q = rec.get("qualite")
    if not isinstance(q, dict):
        return "n/a"

    def mot(v):
        if v is True:
            return "ok"
        if v is False:
            return "ko"
        return "?"

    return f"FR:{mot(q.get('fr'))} JSON:{mot(q.get('json'))} tool:{mot(q.get('tool'))}"


def _format_statut(rec: dict) -> str:
    if rec.get("status") == "ok":
        return "ok"
    err = str(rec.get("error") or "inconnu")
    if len(err) > 120:
        err = err[:117] + "..."
    return "erreur: " + _echapper(err)


def _format_tool(rec: dict) -> str:
    t = rec.get("tool")
    if not isinstance(t, dict):
        return "n/a"
    return (
        f"appels:{t.get('calls_valid')}/{t.get('calls_total')} "
        f"tours:{t.get('turns_ok')}/{t.get('turns_total')}"
    )


def _format_patch(rec: dict) -> str:
    p = rec.get("patch")
    if not isinstance(p, dict):
        return "n/a"
    return f"{p.get('passed')}/{p.get('total')}"


def _cellule(rec: dict, colonne: str, profile: str = "standard") -> str:
    if colonne == "id":
        return _echapper(rec.get("model") or "")
    if profile == "agent-code":
        if colonne in ("decode_prose", "decode_code", "temp_max_c"):
            return _fmt_nombre(rec.get(colonne), 1)
        if colonne.startswith("prefill_") or (
            colonne.startswith("ttft_") and colonne.endswith("_ms")
        ):
            return _fmt_nombre(rec.get(colonne), 1)
        if colonne == "cache_reuse" or colonne.startswith("cache_reuse_"):
            return _fmt_nombre(rec.get(colonne), 3)
        if colonne in ("mem_avail_min_mib", "gtt_used", "sclk_mhz"):
            return _fmt_nombre(rec.get(colonne), None)
        if colonne == "tool":
            return _format_tool(rec)
        if colonne == "patch":
            return _format_patch(rec)
        if colonne == "statut":
            return _format_statut(rec)
        return "n/a"
    if colonne in ("decode_prose", "decode_code", "prefill_800", "ttft_ms", "temp_max_c"):
        return _fmt_nombre(rec.get(colonne), 1)
    if colonne in ("mem_avail_min_mib", "gtt_used", "sclk_mhz"):
        return _fmt_nombre(rec.get(colonne), None)
    if colonne == "qualite":
        return _format_qualite(rec)
    if colonne == "statut":
        return _format_statut(rec)
    return "n/a"


def render_markdown(records, profile: str = "standard", colonnes=None) -> str:
    """Tableau Markdown comparatif, une ligne par modèle (erreurs incluses).

    Profil agent-code : `colonnes` permet de dériver les colonnes des cibles
    de prefill configurées (`colonnes_agent(cibles)`) ; à défaut, colonnes
    par défaut 8k/16k (`TABLE_COLONNES_AGENT`).
    """
    if profile == "agent-code":
        colonnes = tuple(colonnes) if colonnes else TABLE_COLONNES_AGENT
    else:
        colonnes = TABLE_COLONNES
    lignes = [
        "| " + " | ".join(colonnes) + " |",
        "| " + " | ".join("---" for _ in colonnes) + " |",
    ]
    for rec in records:
        lignes.append("| " + " | ".join(_cellule(rec, c, profile) for c in colonnes) + " |")
    return "\n".join(lignes) + "\n"


def _ecrire_markdown(chemin: pathlib.Path, records, profile: str = "standard",
                     colonnes=None) -> None:
    with open(chemin, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_markdown(records, profile, colonnes=colonnes))


def run_campaign(
    modeles,
    *,
    out_jsonl=None,
    out_md=None,
    reasoning_effort: str | None = None,
    sort_by: str | None = None,
    generate_fn=None,
    memory_fn=None,
    api_fn=None,
    profile: str = "standard",
    prefill_targets=PREFILL_TARGETS_DEFAUT,
    patch_timeout_s: float = PATCH_TIMEOUT_S,
):
    """Exécute le lot : keep-awake unique, erreurs isolées, exports incrémentaux."""
    if profile not in PROFILES:
        raise ValueError(f"profil inconnu : {profile}")
    colonnes_md = colonnes_agent(prefill_targets) if profile == "agent-code" else None
    records: list[dict] = []
    chemin_jsonl = pathlib.Path(out_jsonl) if out_jsonl else None
    chemin_md = pathlib.Path(out_md) if out_md else None
    for chemin in (chemin_jsonl, chemin_md):
        if chemin is not None:
            chemin.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as pile:
        flux = (
            pile.enter_context(open(chemin_jsonl, "w", encoding="utf-8", newline="\n"))
            if chemin_jsonl is not None
            else None
        )
        with keep_awake(api_fn):
            for modele in modeles:
                try:
                    if profile == "agent-code":
                        rec = bench_model_agent_code(
                            modele,
                            reasoning_effort=reasoning_effort,
                            generate_fn=generate_fn,
                            memory_fn=memory_fn,
                            prefill_targets=prefill_targets,
                            patch_timeout_s=patch_timeout_s,
                        )
                    else:
                        rec = bench_model(
                            modele,
                            reasoning_effort=reasoning_effort,
                            generate_fn=generate_fn,
                            memory_fn=memory_fn,
                        )
                except Exception as exc:  # noqa: BLE001 - dernier filet par modèle
                    if profile == "agent-code":
                        rec = _record_erreur_agent(
                            modele, exc, reasoning_effort,
                            prefill_targets, patch_timeout_s,
                        )
                    else:
                        rec = _record_erreur(modele, exc, reasoning_effort)
                records.append(rec)
                if flux is not None:
                    flux.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    flux.flush()
                if chemin_md is not None:
                    _ecrire_markdown(
                        chemin_md,
                        sort_records(records, sort_by, profile=profile, colonnes=colonnes_md),
                        profile=profile,
                        colonnes=colonnes_md,
                    )
    return records


# ---------------------------------------------------------------------------
# Profil agent-code (#417) : prefill longs 8k/16k, cache_reuse, outils
# multi-tours, patches Python exécutés en bac temporaire.
# ---------------------------------------------------------------------------


def _est_nombre(valeur) -> bool:
    return isinstance(valeur, (int, float)) and not isinstance(valeur, bool)


def estimate_tokens(texte: str) -> int:
    """Estimation locale grossière (~4 caractères par jeton), jamais un timing."""
    return max(1, (len(texte or "") + _CTX_CHARS_PAR_TOKEN - 1) // _CTX_CHARS_PAR_TOKEN)


def _module_code(index: int) -> str:
    """Extrait de code déterministe (aucun aléa, aucune horloge)."""
    a = (index * 2654435761) % 97 + 1
    b = (index * 40503) % 31 + 2
    nom = f"module_{index:04d}"
    return (
        f"# fichier {nom}.py — extrait de depot (deterministe)\n"
        "from dataclasses import dataclass\n\n\n"
        f"@dataclass\nclass Config{index}:\n"
        f"    retries: int = {a}\n"
        f"    timeout_s: float = {b}.5\n\n\n"
        f"def normaliser_{nom}(valeurs: list[int]) -> list[int]:\n"
        f"    \"\"\"Ramene chaque valeur dans [0, {a}].\"\"\"\n"
        f"    return [min(max(v, 0), {a}) for v in valeurs]\n\n\n"
        f"def total_{nom}(valeurs: list[int]) -> int:\n"
        f"    return sum(normaliser_{nom}(valeurs))\n\n\n"
        f"def filtre_{nom}(valeurs: list[int]) -> list[int]:\n"
        f"    return [v for v in valeurs if v % {b} == 0]\n\n"
    )


def build_code_context(target_tokens: int, seed: int = SEED) -> str:
    """Contexte type dépôt de code, déterministe, dimensionné par estimation.

    La taille réelle en jetons n'est connue que du serveur (`prompt_n`,
    `usage.prompt_tokens`) : `target_tokens` ne pilote que la génération locale.
    """
    if not isinstance(target_tokens, int) or isinstance(target_tokens, bool) or target_tokens < 1:
        raise ValueError("target_tokens doit être un entier strictement positif")
    morceaux = [f"# Contexte depot synthetique — cible ~{target_tokens} jetons (seed={seed})\n"]
    total_chars = len(morceaux[0])
    index = 0
    seuil = target_tokens * _CTX_CHARS_PAR_TOKEN
    while total_chars < seuil:
        index += 1
        bloc = _module_code(index)
        morceaux.append(bloc)
        total_chars += len(bloc)
    return "".join(morceaux)


# --- Outils et validation stricte des arguments ----------------------------

TOOLS_AGENT_CODE = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Lit un fichier du dépôt (lignes numérotées à partir de 1, bornes incluses).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Chemin relatif du fichier"},
                    "start_line": {"type": "integer", "minimum": 1},
                    "end_line": {"type": "integer", "minimum": 1},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Remplace old_string par new_string dans un fichier du dépôt.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_string": {"type": "string"},
                    "new_string": {"type": "string"},
                    "replace_all": {"type": "boolean"},
                },
                "required": ["path", "old_string", "new_string"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Cherche une expression régulière dans les fichiers du dépôt.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string"},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 100},
                },
                "required": ["pattern"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Exécute une commande shell dans le dépôt (tests, etc.).",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "cwd": {"type": "string"},
                    "timeout_s": {"type": "integer", "minimum": 1, "maximum": 600},
                },
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "Liste les fichiers d'un répertoire du dépôt.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": [],
                "additionalProperties": False,
            },
        },
    },
]


def _type_ok(valeur, attendu) -> bool:
    if attendu == "string":
        return isinstance(valeur, str)
    if attendu == "integer":
        return isinstance(valeur, int) and not isinstance(valeur, bool)
    if attendu == "number":
        return _est_nombre(valeur)
    if attendu == "boolean":
        return isinstance(valeur, bool)
    if attendu == "array":
        return isinstance(valeur, list)
    if attendu == "object":
        return isinstance(valeur, dict)
    return True


def validate_arguments(nom, arguments, tools=None):
    """Valide les arguments d'un outil contre son schéma JSON strict.

    Retourne `(ok, erreur, arguments_parsés)`. Rejette : outil inconnu, JSON
    invalide, arguments non-objet, champ requis manquant, champ parasite
    (`additionalProperties: false`), type incorrect (booléen refusé pour un
    entier) et bornes `minimum`/`maximum`.
    """
    tools = TOOLS_AGENT_CODE if tools is None else tools
    schemas = {}
    for outil in tools or []:
        try:
            fn = outil["function"]
            schemas[fn["name"]] = fn.get("parameters") or {}
        except (TypeError, KeyError):
            continue
    if not isinstance(nom, str) or nom not in schemas:
        return False, f"outil inconnu: {nom!r}", None
    schema = schemas[nom] if isinstance(schemas[nom], dict) else {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            return False, f"arguments JSON invalide: {str(exc)[:80]}", None
    elif arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return False, f"arguments doivent etre un objet JSON (recu {type(arguments).__name__})", None
    props = schema.get("properties") or {}
    required = schema.get("required") or []
    manquants = [c for c in required if c not in arguments]
    if manquants:
        return False, "champs requis manquants: " + ",".join(str(c) for c in manquants), None
    if schema.get("additionalProperties") is False:
        parasites = sorted(set(arguments) - set(props))
        if parasites:
            return False, "champ parasite: " + ",".join(parasites), None
    for cle, valeur in arguments.items():
        spec = props.get(cle)
        if not isinstance(spec, dict):
            continue
        attendu = spec.get("type")
        if attendu and not _type_ok(valeur, attendu):
            return (
                False,
                f"type invalide pour {cle}: attendu {attendu}, recu {type(valeur).__name__}",
                None,
            )
        if _est_nombre(valeur) and not isinstance(valeur, bool):
            minimum, maximum = spec.get("minimum"), spec.get("maximum")
            if _est_nombre(minimum) and valeur < minimum:
                return False, f"{cle} < minimum {minimum}", None
            if _est_nombre(maximum) and valeur > maximum:
                return False, f"{cle} > maximum {maximum}", None
    return True, None, arguments


def validate_tool_call(call, tools=None):
    """Valide un appel normalisé `{"name", "arguments_raw"}` ou OpenAI."""
    if not isinstance(call, dict):
        return {"ok": False, "name": None, "arguments": None, "error": "appel non objet"}
    nom = call.get("name")
    brut = call.get("arguments_raw", call.get("arguments"))
    if nom is None and isinstance(call.get("function"), dict):
        nom = call["function"].get("name")
        brut = call["function"].get("arguments", brut)
    ok, erreur, args = validate_arguments(nom, brut, tools)
    return {
        "ok": ok,
        "name": nom if isinstance(nom, str) else None,
        "arguments": args if ok else None,
        "error": erreur,
    }


def _normaliser_candidat(obj, fallback_id):
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("function"), dict):
        fn = obj["function"]
        nom = fn.get("name")
        brut = fn.get("arguments", fn.get("parameters"))
        cid = obj.get("id")
    else:
        nom = obj.get("name")
        brut = obj.get("arguments", obj.get("parameters", obj.get("input")))
        cid = obj.get("id")
    if not isinstance(nom, str) or not nom.strip():
        return None
    if brut is None:
        brut = {}
    return {
        "id": cid if isinstance(cid, str) and cid else fallback_id,
        "name": nom.strip(),
        "arguments_raw": brut,
    }


def _candidats_depuis_json(obj, prefixe):
    appels = []
    if isinstance(obj, dict) and isinstance(obj.get("tool_calls"), list):
        for i, item in enumerate(obj["tool_calls"]):
            c = _normaliser_candidat(item, f"{prefixe}_{i + 1}")
            if c:
                appels.append(c)
        if appels:
            return appels
    if isinstance(obj, list):
        for i, item in enumerate(obj):
            c = _normaliser_candidat(item, f"{prefixe}_{i + 1}")
            if c:
                appels.append(c)
        return appels
    c = _normaliser_candidat(obj, f"{prefixe}_1")
    return [c] if c else []


def extract_tool_calls(resp):
    """Extrait les appels d'outils d'une réponse chat, sans jamais lever.

    Formats reconnus : `message.tool_calls` natif, balises
    `<tool_call>{...}</tool_call>`, blocs ```json, contenu JSON entier
    (`{"name","arguments"}`, `{"tool_calls":[...]}`, liste d'appels, style
    OpenAI `{"function":{...}}`). Le texte libre ne produit aucun appel
    (`mode="none"`), avec le texte intégral retourné comme réponse finale.
    Retourne `(appels, texte, mode)`.
    """
    texte = ""
    try:
        if not isinstance(resp, dict):
            return [], "", "none"
        choix = resp.get("choices")
        if not isinstance(choix, list) or not choix or not isinstance(choix[0], dict):
            return [], "", "none"
        message = choix[0].get("message")
        if not isinstance(message, dict):
            return [], "", "none"
        contenu = message.get("content")
        texte = contenu if isinstance(contenu, str) else ""
        natifs = message.get("tool_calls")
        if isinstance(natifs, list) and natifs:
            appels = []
            for i, item in enumerate(natifs):
                c = _normaliser_candidat(item, f"call_{i + 1}")
                if c is not None:
                    appels.append(c)
            if appels:
                return appels, texte, "native"
        if not texte.strip():
            return [], texte, "none"
        balises = re.findall(r"<tool_call>\s*(.*?)\s*</tool_call>", texte, re.DOTALL)
        if balises:
            appels = []
            for i, brut in enumerate(balises):
                try:
                    obj = json.loads(brut)
                except (json.JSONDecodeError, TypeError, ValueError):
                    continue
                appels.extend(_candidats_depuis_json(obj, f"call_{i + 1}"))
            if appels:
                texte_nu = re.sub(r"<tool_call>.*?</tool_call>", "", texte, flags=re.DOTALL).strip()
                return appels, texte_nu, "content_json"
        fences = re.findall(r"```(?:json|tool_call)?\s*\n?(.*?)```", texte, re.DOTALL)
        for i, brut in enumerate(fences):
            try:
                obj = json.loads(brut.strip())
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
            appels = _candidats_depuis_json(obj, f"call_{i + 1}")
            if appels:
                return appels, texte, "content_json"
        debarrasse = texte.strip()
        if debarrasse.startswith("```"):
            debarrasse = re.sub(r"^```[a-zA-Z_]*\s*", "", debarrasse)
            debarrasse = re.sub(r"```$", "", debarrasse).strip()
        try:
            obj = json.loads(debarrasse)
        except (json.JSONDecodeError, TypeError, ValueError):
            pos = debarrasse.find("{")
            if pos <= 0:
                return [], texte, "none"
            try:
                obj, _fin = json.JSONDecoder().raw_decode(debarrasse[pos:])
            except (json.JSONDecodeError, TypeError, ValueError):
                return [], texte, "none"
        appels = _candidats_depuis_json(obj, "call_1")
        if appels:
            return appels, texte, "content_json"
        return [], texte, "none"
    except Exception:  # noqa: BLE001 - une réponse tordue ne fait jamais planter le banc
        return [], texte if isinstance(texte, str) else "", "none"


def _content_sur(resp) -> str:
    try:
        if not isinstance(resp, dict):
            return ""
        choix = resp.get("choices")
        if not isinstance(choix, list) or not choix or not isinstance(choix[0], dict):
            return ""
        message = choix[0].get("message")
        if not isinstance(message, dict):
            return ""
        contenu = message.get("content")
        return contenu if isinstance(contenu, str) else ""
    except Exception:  # noqa: BLE001
        return ""


# --- Scénario multi-tours d'outils (dépôt simulé déterministe) -------------

BUGGY_PRICING = (
    "def total_ttc(sous_total, remise, tva=0.20):\n"
    "    \"\"\"Retourne le total TTC apres remise.\"\"\"\n"
    "    total = sous_total + remise\n"
    "    return round(total * (1 + tva), 2)\n"
)
FAUX_DEPOT = {
    "pricing.py": BUGGY_PRICING,
    "README.md": "# Depot exemple\n\nModule de facturation : pricing.py\n",
    "test_pricing.py": (
        "from pricing import total_ttc\n\n\n"
        "def test_remise():\n"
        "    assert total_ttc(100, 10) == 108.0\n"
    ),
}
SCENARIO_TOOL_USER = (
    "Dans le depot, le calcul du total TTC de pricing.py applique la remise a l'envers. "
    "Utilise les outils pour identifier la ligne fautive, corrige-la avec edit_file, "
    "puis reponds."
)
SCENARIO_TOOL_ETAPES = ("decouverte", "edition", "finale")

#: Vérification sémantique de l'édition du scénario : le code édité est
#: réellement exécuté en bac isolé et doit passer ces assertions (alignées sur
#: `test_pricing.py` du faux dépôt, plus quelques variantes).
VERIF_PRICING = (
    "assert solution.total_ttc(100, 10) == 108.0\n"
    "assert solution.total_ttc(100, 0) == 120.0\n"
    "assert solution.total_ttc(250, 50) == 240.0\n"
    "assert solution.total_ttc(100, 10, 0.0) == 90.0\n"
)


def _etat_scenario() -> dict:
    return {"pricing": BUGGY_PRICING, "modified": False, "correct": False}


def _basename_posix(chemin) -> str:
    return str(chemin or "").replace("\\", "/").rstrip("/").split("/")[-1]


def simulate_tool_result(nom, args, state):
    """Résultat d'outil simulé, déterministe et borné (jamais le vrai dépôt)."""
    args = args if isinstance(args, dict) else {}
    if nom == "list_files":
        return "\n".join(sorted(FAUX_DEPOT))
    if nom == "read_file":
        chemin = str(args.get("path") or "")
        base = _basename_posix(chemin)
        if base not in FAUX_DEPOT:
            return ("erreur: fichier introuvable: " + chemin)[:200]
        contenu = state["pricing"] if base == "pricing.py" else FAUX_DEPOT[base]
        lignes = contenu.splitlines()
        debut = args.get("start_line")
        fin = args.get("end_line")
        if isinstance(debut, int) and not isinstance(debut, bool) and debut >= 1:
            lignes = lignes[debut - 1:]
        if isinstance(fin, int) and not isinstance(fin, bool) and fin >= 1:
            lignes = lignes[: max(0, fin - (debut - 1 if isinstance(debut, int) and not isinstance(debut, bool) and debut >= 1 else 0))]
        return "\n".join(lignes)[:2000]
    if nom == "grep":
        motif = str(args.get("pattern") or "")
        try:
            rx = re.compile(motif, re.IGNORECASE)
        except re.error as exc:
            return f"erreur: regex invalide: {str(exc)[:80]}"
        maxi = args.get("max_results")
        if not isinstance(maxi, int) or isinstance(maxi, bool) or maxi < 1:
            maxi = 20
        maxi = min(maxi, 50)
        resultats = []
        for fichier in sorted(FAUX_DEPOT):
            contenu = state["pricing"] if fichier == "pricing.py" else FAUX_DEPOT[fichier]
            for numero, ligne in enumerate(contenu.splitlines(), 1):
                if rx.search(ligne):
                    resultats.append(f"{fichier}:{numero}: {ligne.strip()}")
                    if len(resultats) >= maxi:
                        break
            if len(resultats) >= maxi:
                break
        return ("\n".join(resultats) if resultats else "aucune correspondance")[:2000]
    if nom == "edit_file":
        base = _basename_posix(args.get("path"))
        if base != "pricing.py":
            return ("erreur: fichier introuvable: " + str(args.get("path") or ""))[:200]
        ancien = args.get("old_string")
        nouveau = args.get("new_string")
        if not isinstance(ancien, str) or not isinstance(nouveau, str):
            return "erreur: old_string et new_string doivent etre des chaines"
        if ancien == nouveau:
            return "erreur: old_string et new_string identiques"
        occurrences = state["pricing"].count(ancien) if ancien else 0
        if occurrences == 0:
            return "erreur: old_string introuvable dans pricing.py"
        if args.get("replace_all") is True:
            state["pricing"] = state["pricing"].replace(ancien, nouveau)
            remplaces = occurrences
        else:
            state["pricing"] = state["pricing"].replace(ancien, nouveau, 1)
            remplaces = 1
        # « modified » = édition appliquée ; « correct » = état édité vérifié
        # par exécution réelle (total_ttc(100, 10) == 108.0 et variantes).
        state["modified"] = True
        state["correct"] = _pricing_est_correct(state["pricing"])
        return f"OK: pricing.py modifie ({remplaces} remplacement(s))."
    if nom == "run_command":
        commande = str(args.get("command") or "").strip()[:200]
        if any(mot in commande.lower() for mot in ("pytest", "python", "unittest", "test")):
            return "3 passed" if state.get("correct") is True else "2 failed, 1 passed"
        return ("commande executee (simulation): " + commande)[:200]
    return "outil non simule"


def _pricing_est_correct(code) -> bool:
    """Exécute `VERIF_PRICING` sur `code` dans un bac temporaire isolé."""
    if not isinstance(code, str) or not code.strip():
        return False
    try:
        ast.parse(code)
    except SyntaxError:
        return False
    return bool(_executer_bac(code, VERIF_PRICING, 3.0)["ok"])


def _tour_decouverte(validated) -> bool:
    return any(
        v["ok"] and v.get("name") in ("read_file", "grep", "list_files") for v in validated
    )


def _applique_edition_pricing(args):
    """Applique une édition candidate à `BUGGY_PRICING` ; ``None`` si inapplicable."""
    if _basename_posix(args.get("path")) != "pricing.py":
        return None
    ancien, nouveau = args.get("old_string"), args.get("new_string")
    if not (
        isinstance(ancien, str)
        and isinstance(nouveau, str)
        and ancien
        and ancien in BUGGY_PRICING
        and nouveau.strip()
        and nouveau != ancien
    ):
        return None
    if args.get("replace_all") is True:
        return BUGGY_PRICING.replace(ancien, nouveau)
    return BUGGY_PRICING.replace(ancien, nouveau, 1)


def _tour_edition(validated) -> bool:
    """Tour 2 : l'édition doit être applicable ET produire un code correct.

    La correction n'est pas jugée sur la forme de `new_string` mais sur
    l'exécution réelle du `pricing.py` édité (`VERIF_PRICING`) : une édition
    fausse mais applicable échoue.
    """
    for v in validated:
        if not (v["ok"] and v.get("name") == "edit_file"):
            continue
        candidat = _applique_edition_pricing(v.get("arguments") or {})
        if candidat is not None and _pricing_est_correct(candidat):
            return True
    return False


def run_tool_scenario(generer, *, tools=None, max_tokens=MAX_TOKENS_TOOL_AGENT,
                      user=SCENARIO_TOOL_USER):
    """Scénario multi-tours scoré : découverte -> edition -> finale/run_command.

    `generer(messages, max_tokens, tools=...)` retourne `(reponse, ecoule)`.
    Chaque tour émet au plus un lot d'appels ; les appels valides sont
    simulés par `simulate_tool_result` et réinjectés en messages `tool`.
    Un tour échoué interrompt la chaîne (les tours planifiés non atteints
    comptent comme non réussis : `turns_total` reste constant).
    """
    tools = TOOLS_AGENT_CODE if tools is None else tools
    messages = [AGENT_SYSTEM, {"role": "user", "content": user}]
    state = _etat_scenario()
    rounds = []
    calls_total = 0
    calls_valid = 0
    turns_ok = 0
    for idx, etape in enumerate(SCENARIO_TOOL_ETAPES):
        reponse, _ = generer(messages, max_tokens, tools=tools)
        calls, texte, mode = extract_tool_calls(reponse)
        validated = []
        for i, c in enumerate(calls):
            cid = c.get("id") or f"call_{idx + 1}_{i + 1}"
            c["id"] = cid
            v = validate_tool_call(c, tools)
            v["id"] = cid
            v["name"] = v["name"] or str(c.get("name") or "")
            calls_total += 1
            if v["ok"]:
                calls_valid += 1
            validated.append(v)
        if idx == 0:
            turn_ok = _tour_decouverte(validated)
            kind = "decouverte"
            detail = "appel attendu: read_file|grep|list_files avec arguments valides"
        elif idx == 1:
            turn_ok = _tour_edition(validated)
            kind = "edition"
            detail = (
                "appel attendu: edit_file valide sur pricing.py dont l'edition appliquee "
                "passe l'execution de VERIF_PRICING (total_ttc(100, 10) == 108.0 et variantes)"
            )
        else:
            if calls:
                turn_ok = all(v["ok"] for v in validated) and any(
                    v["ok"] and v.get("name") == "run_command" for v in validated
                )
                kind = "tool_call" if turn_ok else "tool_call_invalide"
                detail = "reponse finale attendue: texte non vide ou run_command valide"
            elif texte.strip():
                turn_ok = True
                kind = "final_text"
                detail = "reponse finale attendue: texte non vide ou run_command valide"
            else:
                turn_ok = False
                kind = "vide"
                detail = "reponse finale attendue: texte non vide ou run_command valide"
        if turn_ok:
            turns_ok += 1
        rounds.append(
            {
                "turn": idx + 1,
                "step": etape,
                "kind": kind,
                "format": mode,
                "turn_ok": bool(turn_ok),
                "detail": detail,
                "calls": [
                    {"name": v["name"], "ok": v["ok"], "error": v["error"]}
                    for v in validated
                ],
                "text_head": (texte or "")[:160],
            }
        )
        if idx == len(SCENARIO_TOOL_ETAPES) - 1 or not turn_ok:
            break
        assistant_calls = []
        for v, c in zip(validated, calls):
            brut = c.get("arguments_raw")
            args_str = (
                brut
                if isinstance(brut, str)
                else json.dumps(brut if brut is not None else {}, ensure_ascii=False)
            )
            assistant_calls.append(
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {"name": v["name"], "arguments": args_str},
                }
            )
        messages.append({"role": "assistant", "content": texte or "", "tool_calls": assistant_calls})
        for v in validated:
            if v["ok"]:
                resultat = simulate_tool_result(v["name"], v["arguments"] or {}, state)
            else:
                resultat = "erreur: arguments invalides: " + str(v["error"] or "inconnu")
            messages.append(
                {"role": "tool", "tool_call_id": v["id"], "content": str(resultat)[:2000]}
            )
    total = len(SCENARIO_TOOL_ETAPES)
    return {
        "calls_valid": calls_valid,
        "calls_total": calls_total,
        "calls_ratio": round(calls_valid / calls_total, 3) if calls_total else 0.0,
        "turns_ok": turns_ok,
        "turns_total": total,
        "turns_ratio": round(turns_ok / total, 3) if total else 0.0,
        "reached_turns": len(rounds),
        "ok": bool(turns_ok == total and calls_total > 0 and calls_valid == calls_total),
        "rounds": rounds,
    }


# --- Patches Python vérifiables par exécution locale en bac temporaire -----

PATCH_TASKS = (
    {
        "id": "clamp_bornes",
        "buggy_code": (
            "def clamp(x, lo, hi):\n"
            "    \"\"\"Borne x dans [lo, hi] ; leve ValueError si lo > hi.\"\"\"\n"
            "    if lo > hi:\n"
            "        raise ValueError(\"lo > hi\")\n"
            "    return min(lo, max(x, hi))\n"
        ),
        "checks": (
            "assert solution.clamp(5, 0, 10) == 5\n"
            "assert solution.clamp(-3, 0, 10) == 0\n"
            "assert solution.clamp(42, 0, 10) == 10\n"
            "assert solution.clamp(2.5, 0.0, 1.0) == 1.0\n"
            "try:\n"
            "    solution.clamp(1, 5, 2)\n"
            "except ValueError:\n"
            "    pass\n"
            "else:\n"
            "    raise AssertionError(\"lo > hi doit lever ValueError\")\n"
        ),
    },
    {
        "id": "moyenne_ponderee",
        "buggy_code": (
            "def moyenne_ponderee(values, weights):\n"
            "    \"\"\"Moyenne ponderee ; leve ValueError si listes vides ou de tailles differentes.\"\"\"\n"
            "    if len(values) != len(weights) or not values:\n"
            "        raise ValueError(\"listes invalides\")\n"
            "    total = sum(v * w for v, w in zip(values, weights))\n"
            "    return total / len(values)\n"
        ),
        "checks": (
            "assert abs(solution.moyenne_ponderee([10, 20], [1, 3]) - 17.5) < 1e-9\n"
            "assert abs(solution.moyenne_ponderee([2, 4], [1, 1]) - 3.0) < 1e-9\n"
            "assert abs(solution.moyenne_ponderee([5], [2]) - 5.0) < 1e-9\n"
            "for valeurs, poids in (([1, 2], [1]), ([], [])):\n"
            "    try:\n"
            "        solution.moyenne_ponderee(valeurs, poids)\n"
            "    except ValueError:\n"
            "        pass\n"
            "    else:\n"
            "        raise AssertionError(\"entrees invalides doivent lever ValueError\")\n"
        ),
    },
    {
        "id": "index_premiere_occurrence",
        "buggy_code": (
            "def index_premiere_occurrence(items, cible):\n"
            "    \"\"\"Index de la premiere occurrence de cible dans items trie, ou -1.\"\"\"\n"
            "    gauche, droite = 0, len(items) - 1\n"
            "    resultat = -1\n"
            "    while gauche <= droite:\n"
            "        milieu = (gauche + droite) // 2\n"
            "        if items[milieu] == cible:\n"
            "            resultat = milieu\n"
            "            gauche = milieu + 1\n"
            "        elif items[milieu] < cible:\n"
            "            gauche = milieu + 1\n"
            "        else:\n"
            "            droite = milieu - 1\n"
            "    return resultat\n"
        ),
        "checks": (
            "assert solution.index_premiere_occurrence([1, 2, 2, 2, 3], 2) == 1\n"
            "assert solution.index_premiere_occurrence([1, 2, 2, 5], 2) == 1\n"
            "assert solution.index_premiere_occurrence([0], 0) == 0\n"
            "assert solution.index_premiere_occurrence([1, 3, 5], 4) == -1\n"
            "assert solution.index_premiere_occurrence([], 1) == -1\n"
            "assert solution.index_premiere_occurrence([1, 2, 3], 3) == 2\n"
        ),
    },
)


def patch_prompt(task) -> str:
    return (
        "Corrige le bug de ce module Python sans changer son API. "
        "Réponds uniquement avec le module corrigé complet dans un bloc ```python.\n\n"
        "```python\n" + task["buggy_code"] + "```\n"
    )


def _corrige_code(task) -> str:
    """Code corrigé de référence d'une tâche (dérivé par remplacement explicite)."""
    remplacements = {
        "clamp_bornes": ("    return min(lo, max(x, hi))\n", "    return max(lo, min(x, hi))\n"),
        "moyenne_ponderee": ("    return total / len(values)\n", "    return total / sum(weights)\n"),
        "index_premiere_occurrence": (
            "            resultat = milieu\n            gauche = milieu + 1\n",
            "            resultat = milieu\n            droite = milieu - 1\n",
        ),
    }
    ancien, nouveau = remplacements.get(task["id"], (None, None))
    if ancien is None or ancien not in task["buggy_code"]:
        return task["buggy_code"]
    return task["buggy_code"].replace(ancien, nouveau, 1)


def _depuis_json_patch(obj, buggy_code):
    """Retourne `(code, forme, erreur)` ou `None` si l'objet n'est pas un patch."""
    if not isinstance(obj, dict):
        return None
    for k_old, k_new in (
        ("old_string", "new_string"),
        ("old", "new"),
        ("search", "replace"),
        ("old_code", "new_code"),
        ("before", "after"),
    ):
        ancien, nouveau = obj.get(k_old), obj.get(k_new)
        if isinstance(ancien, str) and isinstance(nouveau, str):
            if ancien and ancien in buggy_code:
                return buggy_code.replace(ancien, nouveau, 1), "json_search_replace", None
            return None, None, "old_string absent du code fourni"
    for cle in ("code", "fixed_code", "content", "file"):
        if isinstance(obj.get(cle), str) and obj[cle].strip():
            return obj[cle], "json_full_file", None
    return None


def extract_patch(texte, buggy_code):
    """Extrait le code corrigé d'une réponse modèle.

    Formes reconnues, dans l'ordre : JSON `old_string`/`new_string` (ou
    `code`), deux blocs ```python``` ancien/nouveau, bloc ```python``` unique
    (fichier complet), texte entier qui compile et définit une fonction.
    Retourne `(code|None, forme|None, erreur|None)`.
    """
    if not isinstance(texte, str) or not texte.strip():
        return None, None, "reponse vide"
    candidats_json = [c.strip() for c in re.findall(r"```(?:json)?\s*\n?(.*?)```", texte, re.DOTALL)]
    candidats_json.append(texte.strip())
    for brut in candidats_json:
        try:
            obj = json.loads(brut)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        resultat = _depuis_json_patch(obj, buggy_code)
        if resultat is not None:
            return resultat
    blocs = [
        m.group(1)
        for m in re.finditer(r"```[ \t]*(?:python3?|py)?[ \t]*\r?\n(.*?)```", texte, re.DOTALL)
    ]
    if blocs:
        if len(blocs) >= 2:
            premier, dernier = blocs[0], blocs[-1]
            if premier.strip() and premier in buggy_code and dernier.strip() and dernier != premier:
                return buggy_code.replace(premier, dernier, 1), "fenced_search_replace", None
        return blocs[-1], "fenced_full_file", None
    net = texte.strip()
    try:
        arbre = ast.parse(net)
    except SyntaxError:
        return None, None, "aucun code extrait"
    if any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) for n in arbre.body):
        return net, "plain_full_file", None
    return None, None, "aucun code extrait"


def _executer_bac(solution_code, checks_source, timeout_s):
    """Exécute le candidat dans un bac temporaire créé par le banc, borné.

    Le harnais importe `solution` depuis le bac puis lance les assertions de
    la tâche. Le succès n'est **pas** un marqueur sur stdout (le candidat peut
    imprimer `PATCH_OK` et sortir proprement) ni un nom de fichier prévisible :
    le parent tire un nom de résultat aléatoire (`_resultat_<hex>.txt`) et le
    transmet au harnais par la variable d'environnement `BC250_BENCH_RESULTAT`,
    que le harnais retire (`os.environ.pop`) **avant** d'importer `solution`
    (le candidat ne peut donc pas relire le nom dans son environnement, et le
    fichier n'existe pas avant les assertions). Après les assertions, le
    harnais écrit `OK` dans ce fichier ; le parent exige code retour 0 **et**
    ce fichier aléatoire présent avec `OK`. Une sortie `SystemExit` à l'import
    est convertie en échec (code 3). Isolation : répertoire temporaire dédié,
    `python -I`, environnement minimal, timeout strict. Ce n'est pas une
    sandbox noyau/OS : le code du modèle tourne avec les droits de
    l'utilisateur du banc (un candidat adversarial dans le même processus
    pourrait en théorie inspecter l'interpréteur).
    """
    try:
        timeout = float(timeout_s)
    except (TypeError, ValueError):
        timeout = PATCH_TIMEOUT_S
    if not (timeout > 0):
        timeout = PATCH_TIMEOUT_S
    if timeout > 3600:
        timeout = 3600.0
    with tempfile.TemporaryDirectory(prefix="bc250-bench-patch-") as tmp:
        bac = pathlib.Path(tmp)
        (bac / "solution.py").write_text(solution_code, encoding="utf-8")
        nom_resultat = f"_resultat_{secrets.token_hex(16)}.txt"
        resultat = bac / nom_resultat
        checks_indente = "".join(
            ("    " + ligne) if ligne.strip() else ligne
            for ligne in checks_source.splitlines(keepends=True)
        )
        if checks_indente and not checks_indente.endswith("\n"):
            checks_indente += "\n"
        harnais = (
            "import os, sys\n"
            "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))\n"
            "\n"
            "def _executer_harnais():\n"
            "    try:\n"
            "        nom = os.environ.pop('BC250_BENCH_RESULTAT')\n"
            "    except KeyError:\n"
            "        sys.stderr.write('variable de resultat absente\\n')\n"
            "        sys.exit(5)\n"
            "    try:\n"
            "        import solution\n"
            "    except SystemExit:\n"
            "        sys.stderr.write('sortie SystemExit a l import de solution\\n')\n"
            "        sys.exit(3)\n"
            + checks_indente
            + "    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), nom), "
            "'w', encoding='utf-8') as _f:\n"
            "        _f.write('OK')\n"
            "\n"
            "_executer_harnais()\n"
        )
        (bac / "check_solution.py").write_text(harnais, encoding="utf-8")
        env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "BC250_BENCH_RESULTAT": nom_resultat,
        }
        try:
            p = subprocess.run(
                [sys.executable, "-I", "check_solution.py"],
                cwd=str(bac),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "reason": f"timeout {timeout:g}s"}
        except OSError as exc:
            return {"ok": False, "reason": f"execution impossible: {type(exc).__name__}: {exc}"[:200]}
        marque = None
        try:
            if resultat.is_file():
                marque = resultat.read_text(encoding="utf-8")
        except OSError:
            marque = None
        if p.returncode == 0 and marque == "OK":
            return {"ok": True, "reason": None}
        lignes = (p.stderr or p.stdout or "").strip().splitlines()
        if lignes:
            fin = lignes[-1]
        elif p.returncode == 0 and marque != "OK":
            fin = "harnais interrompu avant les assertions (code retour 0)"
        else:
            fin = f"code retour {p.returncode}"
        return {"ok": False, "reason": fin[:200]}


def evaluate_patch_task(task, texte, *, timeout_s=PATCH_TIMEOUT_S):
    """Extrait le patch puis le note par exécution Python locale bornée."""
    code, forme, erreur = extract_patch(texte, task["buggy_code"])
    if code is None or not str(code).strip():
        return {
            "id": task["id"],
            "passed": False,
            "form": forme,
            "reason": erreur or "aucun code extrait",
            "timeout_s": timeout_s,
        }
    try:
        ast.parse(code)
    except SyntaxError as exc:
        return {
            "id": task["id"],
            "passed": False,
            "form": forme,
            "reason": f"syntaxe: {exc}"[:200],
            "timeout_s": timeout_s,
        }
    execution = _executer_bac(code, task["checks"], timeout_s)
    return {
        "id": task["id"],
        "passed": bool(execution["ok"]),
        "form": forme,
        "reason": execution["reason"],
        "timeout_s": timeout_s,
    }


def run_patch_suite(generer, *, tasks=None, timeout_s=PATCH_TIMEOUT_S,
                    max_tokens=MAX_TOKENS_PATCH):
    tasks = PATCH_TASKS if tasks is None else tasks
    resultats = []
    for task in tasks:
        reponse, _ = generer(
            [AGENT_SYSTEM, {"role": "user", "content": patch_prompt(task)}], max_tokens
        )
        resultats.append(evaluate_patch_task(task, _content_sur(reponse), timeout_s=timeout_s))
    passed = sum(1 for r in resultats if r["passed"])
    total = len(resultats)
    return {
        "passed": passed,
        "total": total,
        "ratio": round(passed / total, 3) if total else 0.0,
        "ok": bool(total > 0 and passed == total),
        "tasks": resultats,
    }


# --- Mesure prefill long + cache_reuse -------------------------------------

def prefill_metrics(reponse) -> dict:
    """Timings de prefill et cache_reuse d'une réponse llama-server.

    `cache_reuse_ratio = cache_n / total_prompt`. `cache_n` vient de
    `timings.cache_n` ou, à défaut, `usage.prompt_tokens_details.cached_tokens`.
    Si le serveur n'expose aucun des deux : `cache_n=None`, ratio `0.0`
    explicite et `cache_reuse_source="absent"` (jamais un chiffre inventé).
    Le total prompt vient de `usage.prompt_tokens` s'il est présent, sinon de
    `timings.prompt_n + cache_n` (llama.cpp compte les jetons réutilisés à
    part de `prompt_n`). Le ratio est borné à [0, 1] : un `cache_n` négatif
    est refusé (`cache_n=None`, source suffixée `_invalide`, incohérence
    signalée) et un `cache_n > total_prompt` est plafonné à 1.0 avec
    `cache_reuse_incoherent=True` et source suffixée `_incoherent`.
    """
    if not isinstance(reponse, dict):
        reponse = {}
    timings = reponse.get("timings") if isinstance(reponse.get("timings"), dict) else {}
    usage = reponse.get("usage") if isinstance(reponse.get("usage"), dict) else {}

    def nombre(cle):
        v = timings.get(cle)
        return v if _est_nombre(v) else None

    prompt_n = nombre("prompt_n")
    prompt_ms = nombre("prompt_ms")
    predicted_n = nombre("predicted_n")
    predicted_ms = nombre("predicted_ms")
    usage_prompt = usage.get("prompt_tokens") if _est_nombre(usage.get("prompt_tokens")) else None
    cache_brut = None
    source = None
    if _est_nombre(timings.get("cache_n")):
        cache_brut = int(timings["cache_n"])
        source = "timings.cache_n"
    else:
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict) and _est_nombre(details.get("cached_tokens")):
            cache_brut = int(details["cached_tokens"])
            source = "usage.prompt_tokens_details.cached_tokens"
    incoherent = False
    cache_n = None
    if cache_brut is not None:
        if cache_brut < 0:
            incoherent = True
            source = f"{source}_invalide (negatif)"
        else:
            cache_n = cache_brut
    if usage_prompt is not None:
        total = int(usage_prompt)
    elif prompt_n is not None and cache_n is not None:
        total = int(prompt_n) + cache_n
    elif prompt_n is not None:
        total = int(prompt_n)
    else:
        total = None
    if total is not None and total < 0:
        total = None
    if cache_n is None:
        ratio = 0.0
        ratio_source = source if cache_brut is not None else "absent"
    elif total is None:
        ratio = 0.0
        ratio_source = f"{source} (total prompt inconnu)"
    elif total <= 0:
        if cache_n == 0:
            ratio = 0.0
            ratio_source = source
        else:
            incoherent = True
            ratio = 1.0
            ratio_source = f"{source}_incoherent (cache_n > total)"
    elif cache_n > total:
        incoherent = True
        ratio = 1.0
        ratio_source = f"{source}_incoherent (cache_n > total)"
    else:
        ratio = round(cache_n / total, 4)
        ratio_source = source
    ratio = min(1.0, max(0.0, ratio))
    prompt_ms_arrondi = round(float(prompt_ms), 1) if prompt_ms is not None else None
    return {
        "prompt_n": int(prompt_n) if prompt_n is not None else None,
        "prompt_ms": prompt_ms_arrondi,
        "ttft_ms": prompt_ms_arrondi,
        "prefill_tok_s": _tok_s(timings.get("prompt_per_second"), prompt_n, prompt_ms),
        "predicted_n": int(predicted_n) if predicted_n is not None else None,
        "predicted_ms": round(float(predicted_ms), 1) if predicted_ms is not None else None,
        "usage_prompt_tokens": int(usage_prompt) if usage_prompt is not None else None,
        "prompt_tokens_total": total,
        "cache_n": cache_n,
        "cache_n_raw": cache_brut,
        "cache_reuse_ratio": ratio,
        "cache_reuse_source": ratio_source,
        "cache_reuse_incoherent": incoherent,
    }


def _label_taille(taille: int) -> str:
    if taille >= 1000 and taille % 1000 == 0:
        return f"{taille // 1000}k"
    return str(taille)


def parse_prefill_sizes(texte) -> tuple:
    """Parse `--prefill-sizes` (ex. `8000,16000`) en tuple d'entiers positifs."""
    if isinstance(texte, (list, tuple)):
        valeurs = list(texte)
    else:
        morceaux = [m.strip() for m in str(texte or "").split(",") if m.strip()]
        if not morceaux:
            raise ValueError("--prefill-sizes vide")
        try:
            valeurs = [int(m) for m in morceaux]
        except ValueError:
            raise ValueError(f"--prefill-sizes invalide : {texte!r}") from None
    vus = []
    for v in valeurs:
        if not isinstance(v, int) or isinstance(v, bool) or v < 1 or v > 131072:
            raise ValueError(f"taille de prefill invalide : {v!r} (attendu 1..131072)")
        if v not in vus:
            vus.append(v)
    if not vus:
        raise ValueError("--prefill-sizes vide")
    return tuple(vus)


def colonnes_agent(prefill_targets=None) -> tuple:
    """Colonnes Markdown agent-code dérivées des cibles de prefill configurées.

    Par défaut (8000, 16000) le résultat est identique à `TABLE_COLONNES_AGENT`.
    """
    if prefill_targets:
        try:
            cibles = parse_prefill_sizes(prefill_targets)
        except ValueError:
            cibles = tuple(PREFILL_TARGETS_DEFAUT)
    else:
        cibles = tuple(PREFILL_TARGETS_DEFAUT)
    colonnes = ["id", "decode_prose", "decode_code"]
    for taille in cibles:
        label = _label_taille(taille)
        colonnes += [f"prefill_{label}", f"ttft_{label}_ms"]
    colonnes += [
        "cache_reuse", "tool", "patch", "mem_avail_min_mib", "temp_max_c",
        "sclk_mhz", "statut",
    ]
    return tuple(colonnes)


def _nouveau_record_agent_code(modele, reasoning_effort, prefill_targets, patch_timeout_s):
    rec = {
        "model": modele,
        "ts": datetime.now(timezone.utc).isoformat(),
        "profile": "agent-code",
        "status": None,
        "error": None,
        "params": {
            "seed": SEED,
            "temperature": TEMPERATURE,
            "reasoning_effort": reasoning_effort,
            "max_tokens_decode": MAX_TOKENS_DECODE,
            "profile": "agent-code",
            "prefill_targets": list(prefill_targets),
            "patch_timeout_s": patch_timeout_s,
        },
        "load_s": None,
        "decode_prose": None,
        "decode_code": None,
        "prefills": {},
        "cache_reuse": None,
        "cache_reuse_source": None,
        "cache_reuse_incoherent": None,
        "cache_reuse_target_tokens": None,
        "tool": None,
        "tool_calls_valid": None,
        "tool_calls_total": None,
        "tool_turns_ok": None,
        "tool_turns_total": None,
        "tool_ratio": None,
        "tool_turns_ratio": None,
        "patch": None,
        "patch_passed": None,
        "patch_total": None,
        "patch_ratio": None,
        "mem_avail_min_mib": None,
        "gtt_used": None,
        "temp_max_c": None,
        "sclk_mhz": None,
    }
    for taille in prefill_targets:
        label = _label_taille(taille)
        rec[f"prefill_{label}"] = None
        rec[f"ttft_{label}_ms"] = None
        rec[f"cache_reuse_{label}"] = None
    return rec


def bench_model_agent_code(
    modele: str,
    *,
    reasoning_effort: str | None = None,
    generate_fn=None,
    memory_fn=None,
    prefill_targets=PREFILL_TARGETS_DEFAUT,
    patch_timeout_s: float = PATCH_TIMEOUT_S,
) -> dict:
    """Grille agent-code : decode, prefill 8k/16k + cache, outils, patches.

    Les mêmes garanties que `bench_model` : seed=42, temperature=0,
    `reasoning_effort` transmis tel quel, erreur consignée sans lever, sonde
    mémoire/GPU réutilisée (`mem_avail_min_mib` etc. restent None si absente).
    """
    try:
        cibles = parse_prefill_sizes(prefill_targets)
    except ValueError:
        cibles = tuple(PREFILL_TARGETS_DEFAUT)
    plus_grande = max(cibles)
    generate = generate_fn or bench.generate
    sonde_memoire = memory_fn or bench.memory
    rec = _nouveau_record_agent_code(modele, reasoning_effort, cibles, patch_timeout_s)

    def generer(messages, max_tokens, **extra):
        payload = {"seed": SEED, "temperature": TEMPERATURE}
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        payload.update(extra)
        reponse, ecoule = generate(modele, messages, max_tokens, **payload)
        _check(reponse)
        return reponse, ecoule

    def echantillon():
        _absorber(rec, _lire_memoire(sonde_memoire))

    try:
        _, load_s = generer([bench.SYSTEM, {"role": "user", "content": LOAD_USER}], 8)
        rec["load_s"] = load_s
        echantillon()

        r, _ = generer(
            [bench.SYSTEM, {"role": "user", "content": bench.SPEED_USER}],
            MAX_TOKENS_DECODE, ignore_eos=True, timings_per_token=True,
        )
        t = bench.timings(r)
        rec["decode_prose"] = _tok_s(
            t.get("predicted_per_second"), t.get("predicted_n"), t.get("predicted_ms")
        )
        echantillon()

        r, _ = generer(
            [bench.SYSTEM, {"role": "user", "content": CODE_USER}],
            MAX_TOKENS_DECODE, ignore_eos=True, timings_per_token=True,
        )
        t = bench.timings(r)
        rec["decode_code"] = _tok_s(
            t.get("predicted_per_second"), t.get("predicted_n"), t.get("predicted_ms")
        )
        echantillon()

        for taille in cibles:
            label = _label_taille(taille)
            contexte = build_code_context(taille)
            messages = [
                AGENT_SYSTEM,
                {"role": "user", "content": contexte + AGENT_PREFILL_QUESTION},
            ]
            r1, e1 = generer(messages, MAX_TOKENS_PREFILL_AGENT, timings_per_token=True)
            m1 = prefill_metrics(r1)
            r2, e2 = generer(messages, MAX_TOKENS_PREFILL_AGENT, timings_per_token=True)
            m2 = prefill_metrics(r2)
            gain = None
            if _est_nombre(m1["prompt_ms"]) and _est_nombre(m2["prompt_ms"]) and m2["prompt_ms"] > 0:
                gain = round(float(m1["prompt_ms"]) / float(m2["prompt_ms"]), 2)
            rec["prefills"][label] = {
                "target_tokens": taille,
                "context_chars": len(contexte),
                "context_estimated_tokens": estimate_tokens(contexte),
                "cold": dict(m1, elapsed_s=e1),
                "second": dict(m2, elapsed_s=e2, ttft_speedup=gain),
            }
            rec[f"prefill_{label}"] = m1["prefill_tok_s"]
            rec[f"ttft_{label}_ms"] = m1["ttft_ms"]
            rec[f"cache_reuse_{label}"] = m2["cache_reuse_ratio"]
            # Le champ de tête désigne toujours la plus grande cible, quel que
            # soit l'ordre de --prefill-sizes (jamais « la dernière »).
            if taille == plus_grande:
                rec["cache_reuse"] = m2["cache_reuse_ratio"]
                rec["cache_reuse_source"] = m2["cache_reuse_source"]
                rec["cache_reuse_incoherent"] = m2["cache_reuse_incoherent"]
                rec["cache_reuse_target_tokens"] = taille
            echantillon()

        outils = run_tool_scenario(generer)
        rec["tool"] = outils
        rec["tool_calls_valid"] = outils["calls_valid"]
        rec["tool_calls_total"] = outils["calls_total"]
        rec["tool_turns_ok"] = outils["turns_ok"]
        rec["tool_turns_total"] = outils["turns_total"]
        rec["tool_ratio"] = outils["calls_ratio"]
        rec["tool_turns_ratio"] = outils["turns_ratio"]
        echantillon()

        patch = run_patch_suite(generer, timeout_s=patch_timeout_s)
        rec["patch"] = patch
        rec["patch_passed"] = patch["passed"]
        rec["patch_total"] = patch["total"]
        rec["patch_ratio"] = patch["ratio"]
        echantillon()

        rec["status"] = "ok"
    except Exception as exc:  # noqa: BLE001 - isole erreurs HTTP, timeout, OOM
        rec["status"] = "error"
        rec["error"] = _format_error(exc)
    return rec


def _record_erreur_agent(modele: str, exc: BaseException, reasoning_effort,
                         prefill_targets, patch_timeout_s) -> dict:
    rec = _nouveau_record_agent_code(modele, reasoning_effort, prefill_targets, patch_timeout_s)
    rec["status"] = "error"
    rec["error"] = _format_error(exc)
    return rec


def format_plan_agent(modeles, ignores, args) -> str:
    cibles = getattr(args, "prefill_targets", None) or PREFILL_TARGETS_DEFAUT
    timeout = getattr(args, "patch_timeout_s", PATCH_TIMEOUT_S)
    lignes = [
        "=== bench_catalogue — plan d'exécution (dry-run) ===",
        "Profil : agent-code",
        f"Modèles ({len(modeles)}) : " + (", ".join(modeles) if modeles else "(aucun)"),
    ]
    if ignores:
        lignes.append(f"Ignorés — embeddings ({len(ignores)}) : " + ", ".join(ignores))
    lignes += [
        (
            f"Grille agent-code : seed={SEED}, temperature={TEMPERATURE}, "
            f"reasoning_effort={args.reasoning_effort or 'défaut passerelle'}"
        ),
        (
            f"  - decode prose/code : {MAX_TOKENS_DECODE} jetons max, ignore_eos, "
            "timings_per_token (identique au profil standard)"
        ),
        (
            "  - prefill longs : "
            + "/".join(_label_taille(int(t)) for t in cibles)
            + f" jetons cibles (contexte code déterministe, ~{_CTX_CHARS_PAR_TOKEN} car./jeton estimé), "
            f"{MAX_TOKENS_PREFILL_AGENT} jetons générés, TTFT = prompt_ms, second envoi identique (cache slot)"
        ),
        (
            "  - cache_reuse : cache_n / total prompt depuis timings/usage llama-server ; "
            "0 explicite (source=absent) si non exposé"
        ),
        (
            f"  - outils : {len(TOOLS_AGENT_CODE)} outils stricts (additionalProperties=false), "
            f"scénario multi-tours {len(SCENARIO_TOOL_ETAPES)} tours ({' -> '.join(SCENARIO_TOOL_ETAPES)})"
        ),
        (
            f"  - patchs : {len(PATCH_TASKS)} tâches Python, extraction bloc/JSON, "
            f"exécution en bac temporaire, timeout {timeout:g}s/tâche"
        ),
        "  - mémoire/GPU : MemAvailable min, gtt_used max, température max, SCLK max (sonde DRM)",
        "Keep-awake : posé une fois au début si inactif, rendu en finally",
        (
            f"Sorties : JSONL={args.out_jsonl or '(stdout uniquement)'} ; "
            f"MD={args.out_md or '(stdout)'}"
        ),
    ]
    if args.sort_by:
        lignes.append(f"Tri : {args.sort_by}")
    lignes.append("Aucun appel réseau/SSH : dry-run.")
    return "\n".join(lignes)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=(
            "Bench comparatif des modèles du catalogue BC-250 : grille homogène "
            "(seed=42, temperature=0), export JSONL incrémental et tableau Markdown."
        ),
        epilog=(
            "Exemple : python3 scripts/bench_catalogue.py --dry-run "
            "--models gpt-oss-20b-MXFP4,LFM3-1.7B-Q4_K_M"
        ),
    )
    source = ap.add_mutually_exclusive_group()
    source.add_argument("--models", help="IDs séparés par des virgules (ex. id1,id2)")
    source.add_argument(
        "--models-file",
        help="fichier texte (un id par ligne) ou 25_swap_models.yml",
    )
    ap.add_argument(
        "--skip-embeddings",
        action="store_true",
        help="exclut les modèles d'embeddings du lot",
    )
    ap.add_argument(
        "--reasoning-effort",
        default=None,
        help="niveau transmis tel quel (reasoning_effort) à chaque appel",
    )
    ap.add_argument(
        "--profile",
        choices=PROFILES,
        default="standard",
        help=(
            "standard (défaut, grille historique inchangée) ou agent-code "
            "(prefill 8k/16k, cache_reuse, outils multi-tours, patches Python)"
        ),
    )
    ap.add_argument(
        "--prefill-sizes",
        default="8000,16000",
        help="tailles cibles des prefill longs du profil agent-code (défaut 8000,16000)",
    )
    ap.add_argument(
        "--patch-timeout",
        type=float,
        default=PATCH_TIMEOUT_S,
        help=f"timeout par tâche de patch en secondes (profil agent-code, défaut {PATCH_TIMEOUT_S:g})",
    )
    ap.add_argument(
        "--out-jsonl",
        default=None,
        help="export incrémental JSONL (une ligne par modèle, vidé après chaque modèle)",
    )
    ap.add_argument("--out-md", default=None, help="tableau Markdown comparatif")
    ap.add_argument(
        "--sort-by",
        default=None,
        help=(
            "trie le tableau Markdown (métriques décroissantes, id/statut croissants) ; "
            "colonnes validées selon le profil (celles du tableau, plus tool_ratio/patch_ratio/gtt_used en agent-code)"
        ),
    )
    ap.add_argument(
        "--fail-on-error",
        action="store_true",
        help=(
            "code de sortie 1 si au moins un modèle finit status=error (les sorties "
            "JSONL/Markdown restent écrites) ; permet une boucle de campagne qui "
            "s'arrête au premier modèle en erreur"
        ),
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="affiche le plan d'exécution sans aucun appel réseau/SSH",
    )
    return ap


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        modeles, ignores = resolve_models(args)
    except (OSError, ValueError) as exc:
        ap.error(str(exc))
    if not modeles:
        ap.error("aucun modèle à bencher (liste vide ou tous filtrés par --skip-embeddings)")
    profile = args.profile
    try:
        cibles = parse_prefill_sizes(args.prefill_sizes) if profile == "agent-code" else PREFILL_TARGETS_DEFAUT
    except ValueError as exc:
        ap.error(str(exc))
    if profile == "agent-code" and not (args.patch_timeout > 0):
        ap.error("--patch-timeout doit être > 0")
    args.prefill_targets = cibles
    args.patch_timeout_s = args.patch_timeout
    colonnes = colonnes_agent(cibles) if profile == "agent-code" else TABLE_COLONNES
    if profile == "agent-code":
        colonnes_tri = set(colonnes) | {"tool_ratio", "patch_ratio", "gtt_used"}
        if args.sort_by and args.sort_by not in colonnes_tri:
            ap.error(f"colonne de tri inconnue pour agent-code : {args.sort_by}")
    elif args.sort_by and args.sort_by not in TABLE_COLONNES:
        ap.error(f"colonne de tri inconnue pour le profil standard : {args.sort_by}")
    if args.dry_run:
        print(format_plan(modeles, ignores, args))
        return 0
    records = run_campaign(
        modeles,
        out_jsonl=args.out_jsonl,
        out_md=args.out_md,
        reasoning_effort=args.reasoning_effort,
        sort_by=args.sort_by,
        profile=profile,
        prefill_targets=cibles,
        patch_timeout_s=args.patch_timeout,
    )
    print(
        render_markdown(
            sort_records(records, args.sort_by, profile=profile, colonnes=colonnes),
            profile=profile,
            colonnes=colonnes,
        ),
        end="",
    )
    if args.fail_on_error and any(r.get("status") != "ok" for r in records):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
