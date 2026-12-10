#!/usr/bin/env python3
"""A/B reproductible du décodage spéculatif n-gram sur la BC-250.

Mesure le même modèle avec le drafter OFF / ON / OFF, sur des prompts uniques
(par répétition) et `--cache-reuse 0` : avec le cache de prompt actif, un prompt
identique rejoué rend `prompt_n=1` et l'acceptation grimpe à chaque tour — le
gain apparent n'est alors pas celui du drafter. Inclut un contrôle de parité
octet pour octet entre les bras.

Usage (sur la carte, en SSH) :
    python3 scripts/bench_spec_ngram.py \
      --model NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL \
      --spec-type ngram-simple --out /tmp/bench-ngram.jsonl

Le script lance son propre `llama-server` jetable sur un port libre, ne touche
ni à llama-swap ni aux presets, et tue le serveur par PID issu du port.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

MODEL_DIR = "/var/lib/bc250/models"
DEFAULT_BIN = "/usr/local/lib/bc250/llama.cpp/llama-b12977/llama-server"
HOST = "127.0.0.1"


def pid_on_port(port: int) -> int | None:
    out = subprocess.run(["ss", "-ltnp"], capture_output=True, text=True).stdout
    match = re.search(r":" + str(port) + r"\s.*pid=(\d+)", out)
    return int(match.group(1)) if match else None


def wait_health(port: int, timeout: int = 150) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://{HOST}:{port}/health", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(1)
    return False


def generate(port: int, alias: str, messages: list[dict], max_tokens: int = 256) -> dict:
    body = {"model": alias, "messages": messages, "max_tokens": max_tokens,
            "temperature": 0, "ignore_eos": True}
    req = urllib.request.Request(
        f"http://{HOST}:{port}/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=240) as resp:
        payload = json.load(resp)
    text = payload["choices"][0]["message"]["content"]
    timing = payload.get("timings", {})
    return {
        "tps": round(timing.get("predicted_per_second", 0.0), 1),
        "draft_n": timing.get("draft_n", 0),
        "draft_accepted": timing.get("draft_n_accepted", 0),
        "prompt_n": timing.get("prompt_n"),
        "sha256_12": hashlib.sha256(text.encode()).hexdigest()[:12],
    }


def make_prompts(k: int) -> dict[str, list[dict]]:
    """Deux formes : texte neuf et reconstitution d'un contexte court répété.

    Les noms changent à chaque répétition pour empêcher le cache de prompter
    de réutiliser le tour précédent.
    """
    fresh = [{"role": "user", "content": (
        "Write a Python function implementing a %s. Include type hints and a docstring. "
        "Use distinct variable names X%d and Y%d."
        % (["binary search", "merge sort", "heap push", "linked list insert"][k % 4], k, k)
    )}]
    tag = ["ALPHA", "BRAVO", "CHARLIE"][k % 3]
    previous = "\n".join(
        "%s_%02d = step_%d(value_%d)" % (tag, i, i, i) for i in range(25)
    )
    repeat = [
        {"role": "user", "content": "Write 25 numbered lines. Output only the lines."},
        {"role": "assistant", "content": previous},
        {"role": "user", "content": (
            "Repeat verbatim the line %s_17 and the next 5 lines from your previous answer." % tag
        )},
    ]
    return {"fresh": fresh, "repeat": repeat}


def run_arm(args: argparse.Namespace, tag: str, extra: list[str], rows: list[dict]) -> None:
    alias = "specbench"
    cmd = [
        args.binary, "--host", HOST, "--port", str(args.port), "--alias", alias,
        "--model", f"{MODEL_DIR}/{args.model}.gguf",
        "--ctx-size", str(args.ctx), "--parallel", "1", "--cache-ram", "0",
        "--metrics", "--ubatch-size", "512", "--ctx-checkpoints", "0",
        "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
        "--flash-attn", "on", "--n-gpu-layers", "999", "--jinja",
        # Indispensable : sans ça, le gain mesuré vient du cache de prompt.
        "--cache-reuse", "0",
    ] + extra
    log = Path(args.log_dir) / f"specbench-{tag}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w") as handle:
        subprocess.Popen(cmd, stdout=handle, stderr=subprocess.STDOUT,
                         start_new_session=True)
    if not wait_health(args.port):
        raise RuntimeError(f"{tag}: serveur non sain ; voir {log}")
    try:
        for shape in ("fresh", "repeat"):
            for k in range(args.repeats):
                result = generate(args.port, alias, make_prompts(k)[shape])
                result.update(arm=tag, shape=shape, iteration=k, spec_type=tag)
                rows.append(result)
                print(tag, shape, k, result, flush=True)
    finally:
        pid = pid_on_port(args.port)
        if pid:
            os.kill(pid, signal.SIGTERM)
            for _ in range(25):
                if pid_on_port(args.port) is None:
                    break
                time.sleep(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="ID du GGUF servi (sans .gguf)")
    parser.add_argument("--spec-type", default="ngram-simple",
                        help="type passé à --spec-type dans le bras ON")
    parser.add_argument("--port", type=int, default=8097)
    parser.add_argument("--ctx", type=int, default=16384)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--binary", default=DEFAULT_BIN)
    parser.add_argument("--log-dir", default="/tmp")
    parser.add_argument("--out", default="/tmp/bench-spec-ngram.jsonl")
    args = parser.parse_args()

    rows: list[dict] = []
    arms = [("OFF", []), (args.spec_type, ["--spec-type", args.spec_type]), ("OFF2", [])]
    for tag, extra in arms:
        run_arm(args, tag, extra, rows)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")

    # Parité : pour une même forme et une même itération, les trois bras doivent
    # produire exactement les mêmes octets.
    mismatch = 0
    by_key: dict[tuple, set[str]] = {}
    for row in rows:
        by_key.setdefault((row["shape"], row["iteration"]), set()).add(row["sha256_12"])
    for key, hashes in by_key.items():
        if len(hashes) != 1:
            mismatch += 1
            print("PARITY_FAIL", key, sorted(hashes), flush=True)
    print("RESULT", out, "rows", len(rows), "parity_mismatch", mismatch, flush=True)


if __name__ == "__main__":
    main()
