#!/usr/bin/env python3
"""Banc comparatif des modèles du catalogue BC-250.

Usage :
  python3 scripts/bench_catalogue.py --dry-run --models id1,id2
  python3 scripts/bench_catalogue.py --out-jsonl /tmp/campagne.jsonl --out-md /tmp/campagne.md
  python3 scripts/bench_catalogue.py --skip-embeddings --reasoning-effort low \
      --out-jsonl /tmp/campagne.jsonl --out-md /tmp/campagne.md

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
import contextlib
import json
import pathlib
import re
import sys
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


def sort_records(records, sort_by: str | None):
    """Trie une copie : métriques numériques décroissantes (n/a en dernier)."""
    if not sort_by:
        return list(records)
    if sort_by not in TABLE_COLONNES:
        raise ValueError(f"colonne de tri inconnue : {sort_by}")
    if sort_by in COLONNES_NUMERIQUES:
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


def _cellule(rec: dict, colonne: str) -> str:
    if colonne == "id":
        return _echapper(rec.get("model") or "")
    if colonne in ("decode_prose", "decode_code", "prefill_800", "ttft_ms", "temp_max_c"):
        return _fmt_nombre(rec.get(colonne), 1)
    if colonne in ("mem_avail_min_mib", "gtt_used", "sclk_mhz"):
        return _fmt_nombre(rec.get(colonne), None)
    if colonne == "qualite":
        return _format_qualite(rec)
    if colonne == "statut":
        return _format_statut(rec)
    return "n/a"


def render_markdown(records) -> str:
    """Tableau Markdown comparatif, une ligne par modèle (erreurs incluses)."""
    lignes = [
        "| " + " | ".join(TABLE_COLONNES) + " |",
        "| " + " | ".join("---" for _ in TABLE_COLONNES) + " |",
    ]
    for rec in records:
        lignes.append("| " + " | ".join(_cellule(rec, c) for c in TABLE_COLONNES) + " |")
    return "\n".join(lignes) + "\n"


def _ecrire_markdown(chemin: pathlib.Path, records) -> None:
    with open(chemin, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_markdown(records))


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
):
    """Exécute le lot : keep-awake unique, erreurs isolées, exports incrémentaux."""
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
                    rec = bench_model(
                        modele,
                        reasoning_effort=reasoning_effort,
                        generate_fn=generate_fn,
                        memory_fn=memory_fn,
                    )
                except Exception as exc:  # noqa: BLE001 - dernier filet par modèle
                    rec = _record_erreur(modele, exc, reasoning_effort)
                records.append(rec)
                if flux is not None:
                    flux.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    flux.flush()
                if chemin_md is not None:
                    _ecrire_markdown(chemin_md, sort_records(records, sort_by))
    return records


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
        "--out-jsonl",
        default=None,
        help="export incrémental JSONL (une ligne par modèle, vidé après chaque modèle)",
    )
    ap.add_argument("--out-md", default=None, help="tableau Markdown comparatif")
    ap.add_argument(
        "--sort-by",
        choices=TABLE_COLONNES,
        default=None,
        help="trie le tableau Markdown (métriques décroissantes, id/statut croissants)",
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
    if args.dry_run:
        print(format_plan(modeles, ignores, args))
        return 0
    records = run_campaign(
        modeles,
        out_jsonl=args.out_jsonl,
        out_md=args.out_md,
        reasoning_effort=args.reasoning_effort,
        sort_by=args.sort_by,
    )
    print(render_markdown(sort_records(records, args.sort_by)), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
