#!/usr/bin/env python3
"""Banc standard d'un nouveau modele BC-250, avec son preset de production.

Usage :
  python3 scripts/bench_modele.py <id_du_modele> [--out rapport.json]

Mesure : 3 generations fixes de 256 jetons, prefill sur ~800 jetons, tool call
deux tours, francais, JSON strict, memoire disponible avant/apres chargement.
Priorite basse sur la passerelle ; keep-awake pose puis rendu.

Le rapport ajoute ce qui se compare d'un modele a l'autre : `load_s` (temps de
cold swap), `median_ttft_ms` avec `prompt_ms` / `predicted_ms` par mesure (le
TTFT est le prefill, insensible au reseau), `cache_reuse` = ratio de prefill
entre deux appels au meme prefixe (mesure du gain `--cache-reuse 256`) et un
snapshot `gpu` (carte DRM detectee, temperature, frequence) quand le noyau
l'expose. La sonde DRM cherche la carte AMD par `vendor`, jamais `card0` en dur.

Le ventilateur de qualite depend du format de sortie : prompts et drapeaux
sont enregistres avec les resultats. Ne pas publier un tok/s unique.
"""
import argparse
import json
import os
import statistics
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

GW = os.environ.get("BC250_GATEWAY", "https://bc250.blue-avior.ts.net")
SSH = os.environ.get("BC250_SSH", "infra@100.117.29.118")
EVICT = "LFM3-1.7B-Q4_K_M"

#: Sonde distante : mémoire vive + GPU, en `clé=valeur` sur la sortie standard.
#:
#: Le GPU BC-250 n'est pas toujours `card0` : l'ordre d'énumération DRM dépend
#: des pilotes chargés, et le banc lisait `gtt_used` sur une carte absente (donc
#: un zéro silencieux). On cherche donc la première carte DRM dont le `vendor`
#: vaut 0x1002 (AMD), puis on lit sa mémoire GTT et son hwmon amdgpu.
#: Une mesure absente n'émet rien : le champ disparaît du rapport plutôt que de
#: mentir avec une valeur inventée.
PROBE = """\
d=
for c in /sys/class/drm/card[0-9]*/device; do
  [ -r "$c/vendor" ] || continue
  [ "$(cat "$c/vendor" 2>/dev/null)" = "0x1002" ] || continue
  d=$c
  break
done
awk '/MemAvailable/{print "avail_mib=" int($2/1024)}' /proc/meminfo
[ -n "$d" ] || exit 0
echo "card=$(basename "$(dirname "$d")")"
[ -r "$d/mem_info_gtt_used" ] && echo "gtt_used=$(cat "$d/mem_info_gtt_used")"
for h in "$d"/hwmon/hwmon*; do
  [ -r "$h/temp1_input" ] && { echo "gpu_temp_milli=$(cat "$h/temp1_input")"; break; }
done
f=
for h in "$d"/hwmon/hwmon*; do
  [ -r "$h/freq1_input" ] && { f=$(( $(cat "$h/freq1_input") / 1000000 )); break; }
done
if [ -n "$f" ]; then
  echo "gpu_sclk_mhz=$f"
elif [ -r "$d/pp_dpm_sclk" ]; then
  echo "gpu_sclk_mhz=$(awk '/\\*/{print $2+0; exit}' "$d/pp_dpm_sclk")"
fi
"""

SYSTEM = {"role": "system", "content": "Tu réponds en français. Sois bref et précis."}
SPEED_USER = (
    "Écris un paragraphe de français sur la quantification des modèles de langage."
)
FR_USER = "Dans quelle ville se trouve la tour Eiffel ? Réponds en une phrase courte, en français."
JSON_USER = (
    'Réponds uniquement avec un objet JSON valide, sans texte autour, avec les clés '
    '"ville" et "pays" : la capitale de la France.'
)
TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Donne la météo d'une ville",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                       "required": ["city"]},
    },
}
FR_WORDS = {"le", "la", "les", "de", "des", "du", "à", "en", "est", "se", "dans",
            "pour", "une", "un", "et", "ville", "tour", "eiffel", "se trouve"}
EN_WORDS = {"the", "is", "in", "of", "and", "a", "to", "for", "it", "city",
            "tower", "eiffel", "located"}

#: Préfixe partagé par les requêtes concurrentes : il exerce le cache de
#: prompt (`--cache-reuse 256`) comme le banc standard. Aucun prompt Hindsight
#: n'est inventé ici : les chunks viennent toujours d'un fichier fourni par
#: l'opérateur (`--chunks-file`).
PREFIX_FILLER = "Le routeur d inference gere la memoire, la file, le cache et le contexte. " * 45


def api(path, payload=None, method=None):
    """Appel des routes `/admin/*` du routeur.

    `POST` dès qu'un corps est fourni — même vide (`{}`), et c'est le cas de
    `/admin/wake`, qui n'accepte que `POST` : sans corps, l'appel partait en
    GET, le routeur répondait 405 et le modèle n'était jamais chargé. `GET`
    reste le défaut des routes sans corps (`/admin/status`).
    """
    data = json.dumps(payload).encode() if payload is not None else None
    if method is None:
        method = "POST" if data is not None else "GET"
    req = urllib.request.Request(
        GW + path, data=data,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def generate(model, messages, max_tokens, **extra):
    p = {"model": model, "messages": messages, "max_tokens": max_tokens,
         "chat_template_kwargs": {"enable_thinking": False}}
    p.update(extra)
    req = urllib.request.Request(
        GW + "/v1/chat/completions", data=json.dumps(p).encode(),
        headers={"Content-Type": "application/json", "x-bc250-priority": "low"},
        method="POST",
    )
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=400) as r:
            return json.load(r), round(time.time() - t, 2)
    except urllib.error.HTTPError as e:
        return {"error": e.read().decode("utf-8", "replace")[:300]}, round(time.time() - t, 2)


def _as_int(value):
    """Entier ou `None` — une mesure illisible ne casse pas tout le rapport."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def parse_probe(text):
    """Lit la sortie `clé=valeur` de `PROBE`.

    Renvoie `None` quand la mémoire vive manque (SSH en échec : sonde muette),
    sinon `{"avail_mib", "gtt_used", "gpu"?}`. Le bloc `gpu` n'apparaît que si
    au moins une mesure GPU a été lue : `card`, `temp_c` (float, °C) et
    `sclk_mhz` (int, MHz) selon ce que le noyau expose.
    """
    fields = {}
    for line in (text or "").splitlines():
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if sep and key and value:
            fields[key] = value

    avail = _as_int(fields.get("avail_mib"))
    if avail is None:
        return None

    gpu = {}
    if fields.get("card"):
        gpu["card"] = fields["card"]
    temp_milli = _as_int(fields.get("gpu_temp_milli"))
    if temp_milli is not None:
        gpu["temp_c"] = round(temp_milli / 1000, 1)
    sclk = _as_int(fields.get("gpu_sclk_mhz"))
    if sclk is not None:
        gpu["sclk_mhz"] = sclk

    out = {"avail_mib": avail, "gtt_used": _as_int(fields.get("gtt_used")) or 0}
    if gpu:
        out["gpu"] = gpu
    return out


def memory():
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                        SSH, PROBE], capture_output=True, text=True, timeout=30,
                       check=False)
    return parse_probe(p.stdout)


def fr_score(text):
    words = set((text or "").lower().split())
    fr, en = len(words & FR_WORDS), len(words & EN_WORDS)
    return {"fr_hits": fr, "en_hits": en, "ok": fr >= 2 and fr > en}


def json_score(text):
    try:
        d = json.loads((text or "").strip().strip("`").removeprefix("json"))
        return {"ok": isinstance(d, dict) and "ville" in d and "pays" in d,
                "keys": sorted(d) if isinstance(d, dict) else None}
    except (json.JSONDecodeError, AttributeError, TypeError) as e:
        return {"ok": False, "error": str(e)[:100]}


def content(resp):
    ch = (resp.get("choices") or [{}])[0]
    return (ch.get("message") or {}).get("content") or ""


def timings(resp):
    """Bloc `timings` de llama.cpp, aplati en durées exploitables.

    `prompt_ms` = temps de traitement du préfixe, donc le TTFT de l'appel ;
    `predicted_ms` = temps de génération. Les deux sont en millisecondes
    mesurées côté serveur, insensibles au réseau — c'est ce qui rend le ratio
    de cache-reuse comparable d'un run à l'autre.
    """
    t = (resp or {}).get("timings") or {}
    return {k: t.get(k) for k in (
        "prompt_n", "prompt_ms", "prompt_per_second",
        "predicted_n", "predicted_ms", "predicted_per_second")}


def charge_chunks(path):
    """Chunks Hindsight FR réels, fournis par l'opérateur (liste JSON)."""
    with open(path, encoding="utf-8") as f:
        contenu = json.load(f)
    if not isinstance(contenu, list) or not contenu:
        raise ValueError("le fichier doit contenir une liste JSON non vide")
    chunks = [c.strip() for c in contenu if isinstance(c, str) and c.strip()]
    if not chunks:
        raise ValueError("aucun chunk texte dans le fichier")
    return chunks


def concurrent_batch(model, chunks, n, prefix, max_tokens=512):
    """Tout le fichier de chunks, par vagues de `n` requêtes simultanées.

    `ThreadPoolExecutor(max_workers=n)` garde `n` requêtes en vol sur la liste
    ENTIÈRE : la vague suivante part dès qu'un slot se libère, sans temps mort.
    Les timings viennent du serveur (`prompt_ms`, `predicted_per_second`) et le
    débit agrégé du temps mur du lot complet : c'est le seul chiffre qui rend
    compte du continuous batching (un tok/s par requête ne le montre pas).
    """
    debut = time.perf_counter()

    def une(chunk):
        reponse, elapsed = generate(
            model, prefix + [{"role": "user", "content": chunk}], max_tokens)
        t = timings(reponse)
        return {"elapsed": elapsed, "error": reponse.get("error"),
                "prompt_ms": t.get("prompt_ms"), "prompt_n": t.get("prompt_n"),
                "predicted_n": t.get("predicted_n"),
                "predicted_ms": t.get("predicted_ms"),
                "gen_tok_s": t.get("predicted_per_second")}

    with ThreadPoolExecutor(max_workers=n) as pool:
        requetes = list(pool.map(une, chunks))
    # Une seule durée reportée, utilisée par tous les débits : le rapport
    # reste auto-cohérent (pas d'écart entre elapsed_s et chunks_per_min).
    duree = round(time.perf_counter() - debut, 6)
    tokens = sum(r["predicted_n"] or 0 for r in requetes)
    ttfts = [r["prompt_ms"] for r in requetes if r["prompt_ms"] is not None]
    return {"parallel": n, "chunks": len(requetes), "elapsed_s": duree,
            "total_tokens": tokens,
            "tok_s_total": round(tokens / duree, 1) if duree > 0 else None,
            "chunks_per_min": round(len(requetes) * 60 / duree, 1) if duree > 0 else None,
            "median_ttft_ms": round(statistics.median(ttfts), 1) if ttfts else None,
            "requests": requetes}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--out", default=None)
    ap.add_argument("--concurrent", type=int, default=1,
                    help="requêtes simultanées (continuous batching ; 1 = banc standard)")
    ap.add_argument("--chunks-file", default=None,
                    help="liste JSON de chunks Hindsight FR réels (jamais inventés ici)")
    args = ap.parse_args()

    chunks = []
    if args.concurrent < 1:
        ap.error("--concurrent doit être >= 1")
    if args.concurrent > 1:
        if not args.chunks_file:
            ap.error("--concurrent > 1 nécessite --chunks-file")
        if args.concurrent > 8:
            ap.error("--concurrent plafonné à 8 (max_concurrent Hindsight)")
        try:
            chunks = charge_chunks(args.chunks_file)
        except (OSError, ValueError) as e:
            ap.error(f"--chunks-file illisible : {e}")
        if len(chunks) < args.concurrent:
            ap.error(f"--chunks-file : {len(chunks)} chunks, il en faut au moins {args.concurrent}")
    elif args.chunks_file:
        ap.error("--chunks-file sans --concurrent > 1 n'a aucun effet")

    status = api("/admin/status")
    owned = not status.get("keep_awake", False)
    if status.get("state") != "ready":
        api("/admin/wake", {})
    if owned:
        api("/admin/keep-awake", {"enabled": True})

    out = {"model": args.model, "ts": datetime.now(timezone.utc).isoformat(),
           "gateway": GW, "baseline": None, "loaded": None, "speed": [],
           "prefill": None, "cache_reuse": None, "load_s": None,
           "median_ttft_ms": None, "tool": None, "fr": None, "json": None}
    try:
        generate(EVICT, [{"role": "user", "content": "Réponds par OK."}], 8)
        out["baseline"] = memory()

        # Cold swap : le premier appel du modele cible paie le chargement des
        # poids, donc l'elapsed de cet appel EST le temps de chargement.
        r, load_s = generate(args.model, [SYSTEM, {"role": "user", "content": "Réponds par OK."}], 8)
        out["load_error"] = r.get("error")
        out["load_s"] = load_s
        out["loaded"] = memory()

        ttfts = []
        for _ in range(3):
            r, elapsed = generate(
                args.model, [SYSTEM, {"role": "user", "content": SPEED_USER}], 256,
                ignore_eos=True, timings_per_token=True)
            t = timings(r)
            if t.get("prompt_ms") is not None:
                ttfts.append(t["prompt_ms"])
            out["speed"].append({"elapsed": elapsed, "gen_tok_s": t.get("predicted_per_second"),
                                 "tok": t.get("predicted_n"),
                                 "prompt_ms": t.get("prompt_ms"),
                                 "predicted_ms": t.get("predicted_ms"),
                                 "ttft_ms": t.get("prompt_ms"),
                                 "finish": (r.get("choices") or [{}])[0].get("finish_reason")})

        prefix = [SYSTEM, {"role": "user", "content": PREFIX_FILLER + " Quelle est la capitale de la France ?"}]
        r, elapsed = generate(args.model, prefix, 16, timings_per_token=True)
        t = timings(r)
        out["prefill"] = {"elapsed": elapsed, "prompt_tok": t.get("prompt_n"),
                          "prompt_ms": t.get("prompt_ms"), "ttft_ms": t.get("prompt_ms"),
                          "predicted_ms": t.get("predicted_ms"),
                          "prefill_tok_s": t.get("prompt_per_second"),
                          "gen_tok_s": t.get("predicted_per_second")}

        # Meme prefixe, deuxieme appel : sans cache-reuse le prefill est repaye
        # plein tarif, avec `--cache-reuse 256` il doit s'effondrer. Le ratio
        # first/second mesure le gain reel du banc, pas un tok/s isole.
        r, elapsed2 = generate(args.model, prefix, 16, timings_per_token=True)
        t2 = timings(r)
        first_ms = t.get("prompt_ms") or round(elapsed * 1000)
        second_ms = t2.get("prompt_ms") or round(elapsed2 * 1000)
        out["cache_reuse"] = {"first_ms": first_ms, "second_ms": second_ms,
                              "first_elapsed": elapsed, "second_elapsed": elapsed2,
                              "gain": round(first_ms / second_ms, 2) if second_ms else None}

        r, _ = generate(args.model, [SYSTEM, {"role": "user", "content": "Quel temps fait-il à Rennes aujourd'hui ?"}],
                        512, tools=[TOOL])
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
            msgs = [SYSTEM, {"role": "user", "content": "Quel temps fait-il à Rennes aujourd'hui ?"},
                    {"role": "assistant", "content": "", "tool_calls": calls},
                    {"role": "tool", "tool_call_id": calls[0].get("id", "call_1"),
                     "content": "12 °C, ensoleillé à Rennes."}]
            final, _ = generate(args.model, msgs, 256)
        out["tool"] = {"calls": len(calls), "args_ok": args_ok,
                       "final": content(final)[:160] if final else None}

        r, _ = generate(args.model, [SYSTEM, {"role": "user", "content": FR_USER}], 512)
        out["fr"] = dict(fr_score(content(r)), head=content(r)[:160])
        r, _ = generate(args.model, [SYSTEM, {"role": "user", "content": JSON_USER}],
                        512, response_format={"type": "json_object"})
        out["json"] = dict(json_score(content(r)), head=content(r)[:160])

        vals = [s["gen_tok_s"] for s in out["speed"] if s.get("gen_tok_s")]
        out["median_gen_tok_s"] = round(statistics.median(vals), 1) if vals else None
        out["median_ttft_ms"] = round(statistics.median(ttfts), 1) if ttfts else None
        b, a = out["baseline"], out["loaded"]
        out["mem_delta_mib"] = (b["avail_mib"] - a["avail_mib"]) if b and a else None

        # Continuous batching : uniquement si l'opérateur a fourni de vrais
        # chunks. Le débit agrégé est mesuré sur le temps mur du lot, après
        # que le banc standard a chargé et réchauffé le modèle.
        if args.concurrent > 1:
            out["concurrent"] = concurrent_batch(
                args.model, chunks, args.concurrent,
                [SYSTEM, {"role": "user", "content": PREFIX_FILLER}])

        # Snapshot GPU en fin de banc, quand la carte a travaille : temperature
        # et frequence lues par la meme detection DRM. Bloc absent si le noyau
        # n'expose rien — on ne fabrique pas de valeur.
        final = memory()
        if final and final.get("gpu"):
            out["gpu"] = final["gpu"]

        out["verdict"] = {
            "gen_ok": bool(out["median_gen_tok_s"] and out["median_gen_tok_s"] >= 10),
            "tool_ok": bool(out["tool"] and out["tool"]["args_ok"] and out["tool"]["final"]),
            "fr_ok": bool(out["fr"] and out["fr"]["ok"]),
            "json_ok": bool(out["json"] and out["json"]["ok"]),
        }
        out["verdict"]["retention"] = all(out["verdict"][k] for k in
                                         ("gen_ok", "tool_ok", "fr_ok", "json_ok"))
    finally:
        if owned:
            api("/admin/keep-awake", {"enabled": False})

    path = args.out or f"/tmp/bc250-bench-{args.model}-{datetime.now(timezone.utc).strftime('%Y%m%d')}.json"
    with open(path, "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({"rapport": path, "median_gen_tok_s": out.get("median_gen_tok_s"),
                      "prefill_tok_s": (out.get("prefill") or {}).get("prefill_tok_s"),
                      "load_s": out.get("load_s"), "ttft_ms": out.get("median_ttft_ms"),
                      "cache_gain": (out.get("cache_reuse") or {}).get("gain"),
                      "tok_s_total": (out.get("concurrent") or {}).get("tok_s_total"),
                      "chunks_per_min": (out.get("concurrent") or {}).get("chunks_per_min"),
                      "gpu": out.get("gpu"), "verdict": out.get("verdict")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
