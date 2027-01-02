#!/usr/bin/env python3
import json, os, re, socket, subprocess, sys, time, http.client, signal, statistics
from pathlib import Path

BASE = Path("/var/tmp/bc250-opt-audit")
BIN = Path("/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3/llama-server")
OUT_DIR = Path("/var/tmp/bc250-opt-audit/issue-372/qual")
OUT_DIR.mkdir(parents=True, exist_ok=True)
PORT = 18082

MODELS = [
    {"label": "reap-iq4xs", "path": "/var/tmp/bc250-opt-audit/models-hf/qwen4-35b-a3b-reap-20b-12gb-iq4_xs.gguf", "port": 18082, "ctk": "q8_0", "ctv": "q4_0", "ctx": 32768, "extra": []},
    {"label": "reap-q4km", "path": "/var/tmp/bc250-opt-audit/models-hf/qwen4-35b-a3b-reap-20b-12gb-q4_k_m.gguf", "port": 18082, "ctk": "q8_0", "ctv": "q4_0", "ctx": 32768, "extra": []},
    {"label": "qwen4-iq1s", "path": "/var/lib/bc250/models/Qwen4-35B-A3B-UD-IQ1_S-00001-of-00002.gguf", "port": 18083, "ctk": "q4_0", "ctv": "q4_0", "ctx": 32768, "extra": ["-lm", "mmap", "-lzm", "on", "-ot", "per_layer_token_embd=CPU"]},
]

T1_SYS = """Tu extrais des faits mémorisables d'un chunk de texte pour Hindsight.
Règles :
- Réponds UNIQUEMENT avec un objet JSON valide, sans texte avant ou après, sans balises Markdown.
- Format attendu : {"facts": [{"what": "...", "when": "...", "where": "...", "who": "...", "why": "...", "fact_kind": "event" ou "conversation", "fact_type": "world" ou "assistant", "entities": ["..."]}]}
- Écris chaque fait dans la même langue que le texte source (français). Ne traduis pas.
- "what" : 1 à 2 phrases concises et complètes. "when", "where", "who", "why" : "N/A" si absent.
- N'extrais que les faits significatifs et durables. Ignore les salutations et le bruit.
- Distingue les faits confirmés des hypothèses : ne transforme jamais un souhait ou une possibilité non confirmée en fait certain ; conserve les mots de modalité ("peut-être", "non confirmé").
- fact_type vaut "world" pour les faits objectifs, décisions et préférences.
- entities est un tableau de chaînes simples (noms, lieux, technologies)."""

T1_USER = """Date de l'événement : lundi 21 décembre 2026.

Extrais les faits du chunk suivant :
---
Réunion d'exploitation du 21 décembre 2026. Le serveur bc250-node-2 tourne avec le noyau 7.2.15 et 512 Mio de VRAM dédiée. La passerelle bc250-gateway expose le port 8100 dans le cluster k3s. Décision : l'équipe abandonne Qwen3.5-4B pour l'ingestion Hindsight au profit de Nemotron 3.5 Bolt E4B, à compter du 5 décembre 2026. Léa souhaite peut-être migrer la base PostgreSQL vers un autre nœud le mois prochain, mais la date n'est pas confirmée.
---"""

TOOLS_T2 = [
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Lit le contenu d'un fichier texte sur la carte BC-250.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Chemin absolu du fichier"},
            "max_lines": {"type": "integer", "description": "Nombre maximal de lignes à lire"}
        }, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "search_web",
        "description": "Recherche sur le web et renvoie des résultats.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Requête de recherche"},
            "max_results": {"type": "integer", "description": "Nombre de résultats"}
        }, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "run_command",
        "description": "Exécute une commande shell et renvoie sa sortie.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string", "description": "Commande shell à exécuter"},
            "timeout_s": {"type": "integer", "description": "Délai maximal en secondes"}
        }, "required": ["command"]}}},
]
T2_SYS = "Tu es un agent. Tu appelles les outils disponibles sans texte superflu."
T2_USER = ("Tu dois vérifier le contenu du fichier /etc/bc250/uma-size puis récupérer la valeur GTT avec la commande "
           "cat /sys/class/drm/card0/device/mem_info_gtt_total. Utilise exactement deux appels d'outils : read_file pour le fichier, "
           "puis run_command pour la commande. N'invente aucun autre outil et n'ajoute aucun texte.")

T3_SYS = "Tu es un assistant technique francophone. Tu réponds en français naturel, sans inventer."
T3_USER = """Résume le log ci-dessous en 4 puces maximum, en français naturel. Distingue clairement l'avertissement bénin de l'erreur fatale. N'ajoute aucune information absente du log.
---
[WARNING]: Deprecated parameter 'sudo_user' in task 'Install packages', use 'become_user' instead.
TASK [bc250_node : Démarrer llama-swap] ***
changed: [bc250]
fatal: [bc250]: FAILED! => {"changed": true, "msg": "Unable to start service llama-swap: Unit llama-swap.service not found."}
PLAY RECAP ***
bc250 : ok=12 changed=3 unreachable=0 failed=1 skipped=1 rescued=0 ignored=0
---"""

T4_CODE = '''import threading
import time

class MetricsCollector:
    def __init__(self, log_path):
        self.log_path = log_path
        self.count = 0
        self.records = []

    def record(self, value):
        self.count += 1
        self.records.append(value)

    def flush(self, path=None):
        target = path or self.log_path
        f = open(target, "a", encoding="utf-8")
        for rec in self.records:
            f.write(f"{rec}\\n")
        f.flush()
        self.records.clear()
        return len(self.records)

    def save_or_fail(self, path, failing=False):
        f = open(path, "w", encoding="utf-8")
        if failing:
            raise RuntimeError("boom")
        f.write("ok")
        f.close()

def worker(collector, n):
    for i in range(n):
        collector.record(i)

def main():
    c = MetricsCollector("/tmp/metrics.log")
    threads = [threading.Thread(target=worker, args=(c, 1000)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    c.flush()
    c.save_or_fail("/tmp/state.txt", failing=True)
'''
T4_SYS = "Tu es un développeur Python expérimenté. Réponds en français, de façon concise."
T4_USER = """Le code Python ci-dessous contient deux bugs : une race condition et une fuite de descripteur de fichier. Corrige-les tous les deux. Donne d'abord le code corrigé complet dans un bloc de code Python, puis une explication courte en français (2 phrases maximum).

```python
""" + T4_CODE + """```"""

T5_SYS = "Tu respectes strictement les contraintes de format."
T5_USER = "Écris exactement trois phrases en français sur les avantages d'un serveur local. N'utilise pas de puces, n'utilise pas le mot « Docker ». Ne rends rien d'autre."

TESTS = [
    {"id": "T1_hindsight", "system": T1_SYS, "user": T1_USER, "max_tokens": 700},
    {"id": "T2_tools", "system": T2_SYS, "user": T2_USER, "max_tokens": 350, "tools": TOOLS_T2},
    {"id": "T3_synthese", "system": T3_SYS, "user": T3_USER, "max_tokens": 450},
    {"id": "T4_code", "system": T4_SYS, "user": T4_USER, "max_tokens": 1000},
    {"id": "T5_contraintes", "system": T5_SYS, "user": T5_USER, "max_tokens": 220},
]

def read_int(path):
    try:
        return int(Path(path).read_text().strip())
    except Exception:
        return None

def mem_snapshot():
    return {
        "gtt_used": read_int("/sys/class/drm/card0/device/mem_info_gtt_used"),
        "vram_used": read_int("/sys/class/drm/card0/device/mem_info_vram_used"),
        "mem_available_kb": next((int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemAvailable:")), None),
    }

def server_ready(timeout=90, proc=None):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)
            c.request("GET", "/health")
            r = c.getresponse()
            body = r.read().decode("utf-8", "replace")
            c.close()
            if r.status == 200 and '"ok"' in body:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False

def run_test(test):
    payload = {
        "messages": [
            {"role": "system", "content": test["system"]},
            {"role": "user", "content": test["user"]},
        ],
        "max_tokens": test["max_tokens"],
        "temperature": 0,
        "seed": 42,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if test.get("tools"):
        payload["tools"] = test["tools"]
        payload["tool_choice"] = "auto"
    body = json.dumps(payload)
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=900)
    t0 = time.time()
    conn.request("POST", "/v1/chat/completions", body=body, headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    if resp.status != 200:
        err = resp.read().decode("utf-8", "replace")
        conn.close()
        return {"error": f"HTTP {resp.status}: {err[:500]}", "wall_s": time.time() - t0}
    t_first = None
    content = ""
    reasoning = ""
    tool_calls = []
    finish_reason = None
    usage = None
    timings = None
    raw_chunks = 0
    tc_acc = {}
    while True:
        line = resp.readline()
        if not line:
            break
        line = line.decode("utf-8", "replace").strip()
        if not line or line.startswith(":"):
            continue
        if not line.startswith("data:"):
            continue
        data_s = line[5:].strip()
        if data_s == "[DONE]":
            break
        try:
            obj = json.loads(data_s)
        except Exception:
            continue
        raw_chunks += 1
        if obj.get("timings"):
            timings = obj["timings"]
        if obj.get("usage"):
            usage = obj["usage"]
        ch = (obj.get("choices") or [None])[0]
        if not ch:
            continue
        if ch.get("finish_reason"):
            finish_reason = ch["finish_reason"]
        delta = ch.get("delta") or {}
        got_first = False
        if delta.get("content"):
            content += delta["content"]
            got_first = True
        if delta.get("reasoning_content"):
            reasoning += delta["reasoning_content"]
            got_first = True
        if delta.get("tool_calls"):
            for tc in delta["tool_calls"]:
                idx = tc.get("index", 0)
                slot = tc_acc.setdefault(idx, {"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["function"]["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["function"]["arguments"] += fn["arguments"]
                got_first = True
        if got_first and t_first is None:
            t_first = time.time()
    t_end = time.time()
    conn.close()
    tool_calls = [tc_acc[k] for k in sorted(tc_acc)]
    ttft_s = (t_first - t0) if t_first is not None else None
    wall_s = t_end - t0
    decode_s = (t_end - t_first) if t_first is not None else None
    pred_n = None
    pred_ms = None
    pred_tps = None
    prompt_n = None
    prompt_ms = None
    if isinstance(timings, dict):
        pred_n = timings.get("predicted_n")
        pred_ms = timings.get("predicted_ms")
        pred_tps = timings.get("predicted_per_second")
        prompt_n = timings.get("prompt_n")
        prompt_ms = timings.get("prompt_ms")
    if pred_tps is None and usage and decode_s and decode_s > 0:
        pred_n = usage.get("completion_tokens")
        pred_tps = pred_n / decode_s if pred_n else None
    return {
        "ttft_s": ttft_s, "wall_s": wall_s, "decode_s": decode_s,
        "decode_tps": pred_tps, "predicted_n": pred_n, "predicted_ms": pred_ms,
        "prompt_n": prompt_n, "prompt_ms": prompt_ms,
        "finish_reason": finish_reason,
        "content": content, "reasoning": reasoning,
        "tool_calls": tool_calls, "usage": usage, "timings": timings,
        "chunks": raw_chunks,
    }

def run_model(cfg, only_tests=None):
    global PORT
    name = cfg["label"]
    PORT = cfg["port"]
    args = [str(BIN), "--host", "127.0.0.1", "--port", str(PORT), "--model", cfg["path"],
            "--ctx-size", str(cfg["ctx"]), "--flash-attn", "on", "--n-gpu-layers", "999",
            "--cache-type-k", cfg["ctk"], "--cache-type-v", cfg["ctv"], "--temperature", "0", "--seed", "42",
            "--threads", "6", "--jinja", "--parallel", "1", "--cache-ram", "0", "--metrics",
            "--fit", "off", "--ubatch-size", "512", "--batch-size", "2048"] + cfg.get("extra", [])
    print("ARGS", " ".join(args), flush=True)
    log_path = OUT_DIR / ("server-" + name + ".log")
    logf = open(log_path, "w")
    before = mem_snapshot()
    t_load0 = time.time()
    proc = subprocess.Popen(args, stdout=logf, stderr=subprocess.STDOUT, cwd=str(OUT_DIR))
    result = {"model": name, "path": cfg["path"], "port": PORT, "ctk": cfg["ctk"], "ctv": cfg["ctv"], "ctx": cfg["ctx"], "args": args, "before": before, "tests": {}}
    try:
        ready = server_ready(timeout=180, proc=proc)
        result["load_s"] = round(time.time() - t_load0, 2)
        if not ready or proc.poll() is not None:
            result["error"] = f"server failed to start rc={proc.poll()}"
            return result
        time.sleep(0.5)
        after_load = mem_snapshot()
        try:
            rss_kb = next(int(l.split()[1]) for l in Path(f"/proc/{proc.pid}/status").read_text().splitlines() if l.startswith("VmRSS:"))
        except Exception:
            rss_kb = None
        result["after_load"] = after_load
        result["rss_mb"] = round(rss_kb / 1024, 1) if rss_kb else None
        min_avail = after_load["mem_available_kb"]
        max_gtt = after_load["gtt_used"]
        for test in TESTS:
            if only_tests and test["id"] not in only_tests:
                continue
            print(f"[{name}] {test['id']} ...", flush=True)
            r = run_test(test)
            snap = mem_snapshot()
            r["mem_after"] = snap
            if snap["mem_available_kb"]:
                min_avail = min(min_avail, snap["mem_available_kb"])
            if snap["gtt_used"]:
                max_gtt = max(max_gtt, snap["gtt_used"])
            result["tests"][test["id"]] = r
            print(f"[{name}] {test['id']} ttft={r.get('ttft_s')} tps={r.get('decode_tps')} err={r.get('error','')[:80]}", flush=True)
            time.sleep(0.3)
        result["min_mem_available_mb"] = round(min_avail / 1024, 1) if min_avail else None
        result["max_gtt_used_mb"] = round(max_gtt / 1048576, 1) if max_gtt else None
    finally:
        try:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=15)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        logf.close()
    return result

def main():
    labels = sys.argv[1:]
    for cfg in MODELS:
        name = cfg["label"]
        if labels and name not in labels:
            continue
        out_file = OUT_DIR / ("qual-" + name + ".json")
        if out_file.exists() and "FORCE" not in labels:
            print("skip existing", name, flush=True)
            continue
        res = run_model(cfg)
        out_file.write_text(json.dumps({name: res}, ensure_ascii=False, indent=2))
        print("DONE", name, "load", res.get("load_s"), "err", res.get("error"), flush=True)
        time.sleep(2)
    print("ALL DONE")

if __name__ == "__main__":
    main()