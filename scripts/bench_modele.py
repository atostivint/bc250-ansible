#!/usr/bin/env python3
"""Banc standard d'un nouveau modele BC-250, avec son preset de production.

Usage :
  python3 scripts/bench_modele.py <id_du_modele> [--out rapport.json]

Mesure : 3 generations fixes de 256 jetons, prefill sur ~800 jetons,
tool call deux tours, francais, JSON strict, memoire disponible avant/apres
chargement. Priorite basse sur la passerelle ; keep-awake pose puis rendu.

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
from datetime import datetime, timezone

GW = os.environ.get("BC250_GATEWAY", "https://bc250.blue-avior.ts.net")
SSH = os.environ.get("BC250_SSH", "infra@100.117.29.118")
EVICT = "LFM3-1.7B-Q4_K_M"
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


def api(path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        GW + path, data=data,
        headers={"Content-Type": "application/json"},
        method="POST" if data else "GET",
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


def memory():
    cmd = "awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo; " \
          "cat /sys/class/drm/card0/device/mem_info_gtt_used 2>/dev/null || echo 0"
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                        SSH, cmd], capture_output=True, text=True, timeout=30, check=False)
    parts = p.stdout.split()
    if len(parts) < 2:
        return None
    return {"avail_mib": int(parts[0]), "gtt_used": int(parts[1])}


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    status = api("/admin/status")
    owned = not status.get("keep_awake", False)
    if status.get("state") != "ready":
        api("/admin/wake")
    if owned:
        api("/admin/keep-awake", {"enabled": True})

    out = {"model": args.model, "ts": datetime.now(timezone.utc).isoformat(),
           "gateway": GW, "baseline": None, "loaded": None, "speed": [],
           "prefill": None, "tool": None, "fr": None, "json": None}
    try:
        generate(EVICT, [{"role": "user", "content": "Réponds par OK."}], 8)
        out["baseline"] = memory()

        r, _ = generate(args.model, [SYSTEM, {"role": "user", "content": "Réponds par OK."}], 8)
        out["load_error"] = r.get("error")
        out["loaded"] = memory()

        for _ in range(3):
            r, elapsed = generate(
                args.model, [SYSTEM, {"role": "user", "content": SPEED_USER}], 256,
                ignore_eos=True, timings_per_token=True)
            t = r.get("timings") or {}
            out["speed"].append({"elapsed": elapsed, "gen_tok_s": t.get("predicted_per_second"),
                                 "tok": t.get("predicted_n"), "finish": (r.get("choices") or [{}])[0].get("finish_reason")})

        filler = ("Le routeur d inference gere la memoire, la file, le cache et le contexte. ") * 45
        r, elapsed = generate(args.model,
                              [SYSTEM, {"role": "user", "content": filler + " Quelle est la capitale de la France ?"}],
                              16, timings_per_token=True)
        t = r.get("timings") or {}
        out["prefill"] = {"elapsed": elapsed, "prompt_tok": t.get("prompt_n"),
                          "prefill_tok_s": t.get("prompt_per_second"),
                          "gen_tok_s": t.get("predicted_per_second")}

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
        b, a = out["baseline"], out["loaded"]
        out["mem_delta_mib"] = (b["avail_mib"] - a["avail_mib"]) if b and a else None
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
                      "verdict": out.get("verdict")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
