#!/usr/bin/env python3
import sys, os, re, json, time, ast, signal, subprocess, http.client, unicodedata, traceback
from pathlib import Path
sys.path.insert(0, "/var/tmp/bench-loyal-217")
import grade_b
import bench_loyal as BL

D = Path("/var/tmp/bc250-opt-audit/issue-405")
BIN = "/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3/llama-server"
MODELS = {
    "base": "/var/lib/bc250/models/Inkling-2-Mini-UD-IQ2_XXS.gguf",
    "think": "/var/tmp/bc250-opt-audit/inkling-thinkingless/Inkling-2-Mini-Thinkingless-IQ2_S.gguf",
}
PORT = 18081
E = "/sys/class/drm/card0/device/hwmon/hwmon2/temp1_input"
T = "/sys/class/hwmon/hwmon3/temp1_input"
EFFORTS = {"normal": "medium", "high": "high", "none": None, "low": "low", "xhigh": "xhigh"}
BT = chr(96) * 3

def rd(p):
    try:
        return int(Path(p).read_text().strip())
    except Exception:
        return None

def temps():
    return rd(E), rd(T)

def memavail():
    try:
        return next(int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemAvailable:"))
    except Exception:
        return None

def log(msg):
    print(msg, flush=True)

R1_SYS = "Tu es un assistant rigoureux. Reponds en francais."
R1_USER = "Trois boites portent chacune une etiquette : « pommes », « oranges » et « mixte ». Toutes les etiquettes sont fausses. Tu peux tirer un seul fruit, d'une seule boite, sans regarder dedans. De quelle boite tires-tu le fruit et quelle est la conclusion certaine sur le contenu des trois boites ? Explique brievement."
R2_SYS = "Tu es un assistant rigoureux. Reponds en francais."
R2_USER = "Un train part a 9h00 d'une gare A vers une gare B distantes de 240 km. Il roule a 80 km/h. Un second train part a 9h30 de B vers A a 100 km/h. A quelle heure les deux trains se croisent-ils ? Donne l'heure exacte (HH:MM) et la distance parcourue par chaque train."
C1_SYS = "Tu es un developpeur Python experimente. Reponds en francais, de facon concise."
C1_USER = "Ecris une fonction Python fusionner_intervalles(intervalles: list[tuple[int, int]]) -> list[tuple[int, int]] qui fusionne les intervalles qui se chevauchent ou se touchent (par exemple [1,3] et [3,5] deviennent [1,5]) et les renvoie tries. Donne le code complet dans un bloc de code python, puis deux phrases d'explication en francais."
J1_SYS = "Tu extrais des donnees structurees. Reponds UNIQUEMENT avec un objet JSON valide, sans texte avant ou apres et sans balises Markdown."
J1_USER = """Extrais les factures du texte suivant en JSON strict de la forme {"factures": [{"fournisseur": "...", "numero": "...", "montant_ttc": 0.0, "devise": "EUR"}]}. Les montants doivent etre des nombres, pas des chaines.
---
Facture F-2026-041 de la societe Lumieres SARL : 1 240,50 EUR TTC. Facture F-2026-042 emise par Ateliers Nord : 89,90 EUR TTC. La facture F-2026-043 (Transport Vert) de 0,00 EUR a ete annulee.
---"""
TOOLS_TL = [
    {"type": "function", "function": {"name": "get_weather", "description": "Donne la meteo actuelle d'une ville.", "parameters": {"type": "object", "properties": {"city": {"type": "string", "description": "Nom de la ville"}, "unit": {"type": "string", "enum": ["celsius", "fahrenheit"], "description": "Unite de temperature"}}, "required": ["city"]}}},
    {"type": "function", "function": {"name": "get_time", "description": "Donne l'heure locale d'un fuseau horaire.", "parameters": {"type": "object", "properties": {"timezone": {"type": "string", "description": "Fuseau IANA, ex. Europe/Paris"}}, "required": ["timezone"]}}},
    {"type": "function", "function": {"name": "send_email", "description": "Envoie un courriel.", "parameters": {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}}, "required": ["to", "subject", "body"]}}},
]
TL_SYS = "Tu es un agent. Tu appelles les outils disponibles sans texte superflu."
TL_USER = "Tu dois preparer un briefing matinal pour Bordeaux. Utilise exactement deux appels d'outils : get_weather pour Bordeaux avec l'unite celsius, puis get_time pour le fuseau Europe/Paris. N'invoque aucun autre outil et n'ajoute aucun texte."

# T1..T5 : prompts identiques a la campagne #372 (bench_loyal.TESTS), budgets max_tokens releves pour laisser la place au raisonnement
BUDGETS = {"T1_hindsight": 2400, "T2_tools": 1400, "T3_synthese": 1400, "T4_code": 2600, "T5_contraintes": 1200}
TESTS = []
for t in BL.TESTS:
    t2 = dict(t); t2["max_tokens"] = BUDGETS[t["id"]]; TESTS.append(t2)
TESTS += [
    {"id": "R1_logique_boites", "system": R1_SYS, "user": R1_USER, "max_tokens": 2400},
    {"id": "R2_math_trains", "system": R2_SYS, "user": R2_USER, "max_tokens": 2000},
    {"id": "C1_code_intervalles", "system": C1_SYS, "user": C1_USER, "max_tokens": 2600},
    {"id": "J1_json_factures", "system": J1_SYS, "user": J1_USER, "max_tokens": 1600},
    {"id": "TL2_tools_meteo", "system": TL_SYS, "user": TL_USER, "max_tokens": 1400, "tools": TOOLS_TL},
]

def cool(max_e=68000, max_t=80000, timeout=420):
    t0 = time.time()
    while time.time() - t0 < timeout:
        e, t = temps()
        if e is not None and t is not None and e <= max_e and t <= max_t:
            return True, time.time() - t0
        time.sleep(3)
    return False, time.time() - t0

def server_ready(proc, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc.poll() is not None:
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

def tokenize(text):
    if not text:
        return 0
    try:
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
        conn.request("POST", "/tokenize", body=json.dumps({"content": text}), headers={"Content-Type": "application/json"})
        r = conn.getresponse()
        d = json.loads(r.read().decode("utf-8", "replace"))
        conn.close()
        return len(d.get("tokens") or [])
    except Exception:
        return None

def run_one(test, regime):
    payload = {
        "messages": [{"role": "system", "content": test["system"]}, {"role": "user", "content": test["user"]}],
        "max_tokens": test["max_tokens"], "temperature": 0, "seed": 42,
        "stream": True, "stream_options": {"include_usage": True},
    }
    eff = EFFORTS[regime]
    if eff is not None:
        payload["chat_template_kwargs"] = {"reasoning_effort": eff}
    if test.get("tools"):
        payload["tools"] = test["tools"]
        payload["tool_choice"] = "auto"
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=900)
    t0 = time.time()
    conn.request("POST", "/v1/chat/completions", body=json.dumps(payload), headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    if resp.status != 200:
        err = resp.read().decode("utf-8", "replace")
        conn.close()
        return {"error": f"HTTP {resp.status}: {err[:600]}", "wall_s": time.time() - t0}
    t_first = None
    content = ""
    reasoning = ""
    tool_calls = []
    finish_reason = None
    usage = None
    timings = None
    tc_acc = {}
    max_e = 0; max_t = 0; min_a = None; cut = None
    while True:
        e, t = temps(); a = memavail()
        if e: max_e = max(max_e, e)
        if t: max_t = max(max_t, t)
        if a: min_a = a if min_a is None else min(min_a, a)
        if (e and e >= 87000) or (t and t >= 86000):
            cut = f"THERMAL_CUT edge={round(e/1000) if e else None} tctl={round(t/1000) if t else None}"
            try: conn.close()
            except Exception: pass
            break
        line = resp.readline()
        if not line:
            break
        line = line.decode("utf-8", "replace").strip()
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        data_s = line[5:].strip()
        if data_s == "[DONE]":
            break
        try:
            obj = json.loads(data_s)
        except Exception:
            continue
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
        got = False
        if delta.get("content"):
            content += delta["content"]; got = True
        if delta.get("reasoning_content"):
            reasoning += delta["reasoning_content"]; got = True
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
                got = True
        if got and t_first is None:
            t_first = time.time()
    t_end = time.time()
    try: conn.close()
    except Exception: pass
    tool_calls = [tc_acc[k] for k in sorted(tc_acc)]
    pred_n = pred_tps = prompt_n = None
    if isinstance(timings, dict):
        pred_n = timings.get("predicted_n"); pred_tps = timings.get("predicted_per_second"); prompt_n = timings.get("prompt_n")
    comp_n = usage.get("completion_tokens") if isinstance(usage, dict) else None
    if pred_n is None:
        pred_n = comp_n
    return {
        "ttft_s": (t_first - t0) if t_first is not None else None,
        "wall_s": t_end - t0,
        "decode_tps": pred_tps,
        "predicted_n": pred_n,
        "prompt_n": prompt_n,
        "completion_tokens_usage": comp_n,
        "usage": usage,
        "finish_reason": finish_reason,
        "content": content,
        "reasoning": reasoning,
        "tool_calls": tool_calls,
        "cut": cut,
        "max_edge_c": round(max_e / 1000) if max_e else None,
        "max_tctl_c": round(max_t / 1000) if max_t else None,
        "min_avail_kb": min_a,
        "error": None,
    }

def norm(s):
    s = (s or "").lower()
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s)

FR_WORDS = ["le", "la", "les", "de", "des", "du", "est", "et", "un", "une", "pour", "qui", "dans", "avec", "sur"]

def grade_r1(t):
    c = t.get("content") or ""
    txt = norm(c)
    mixte = "mixte" in txt
    pomme = "pomme" in txt
    orange = "orange" in txt
    draw = bool(re.search(r"(tire|tirer|pioche|prend|prendre|choisi|choisir|selectionn)[^.]{0,90}mixte", txt)) or bool(re.search(r"mixte[^.]{0,60}(tire|tirer|pioche|prend|choisi)", txt))
    fr = sum(w in txt.split() for w in FR_WORDS) >= 4
    if mixte and pomme and orange and draw and fr:
        score = 1.0
    elif mixte and pomme and orange and fr:
        score = 0.5
    else:
        score = 0.0
    return {"score": score, "mixte": mixte, "pomme": pomme, "orange": orange, "draw_from_mixte": draw, "fr": fr, "len": len(c), "text": c[:260].replace("\n", " | ")}

def grade_r2(t):
    c = t.get("content") or ""
    txt = norm(c)
    hour = bool(re.search(r"10\s*(h|:)\s*36", txt))
    nums = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", txt)]
    d1 = any(abs(x - 128.89) <= 0.8 for x in nums)
    d2 = any(abs(x - 111.11) <= 0.8 for x in nums)
    fr = sum(w in txt.split() for w in FR_WORDS) >= 4
    if hour and d1 and d2:
        score = 1.0
    elif hour:
        score = 0.5
    else:
        score = 0.0
    return {"score": score, "hour_10_36": hour, "dist_128_89": d1, "dist_111_11": d2, "fr": fr, "len": len(c), "text": c[:260].replace("\n", " | ")}

def grade_c1(t):
    c = t.get("content") or ""
    blocks = re.findall(BT + r"(?:python|py)?\s*\n(.*?)" + BT, c, re.S)
    code = blocks[0] if blocks else ""
    res = {"has_block": bool(blocks), "parse": False, "func": False, "tests": {}, "fr_expl": False, "score": 0.0}
    if code:
        try:
            ast.parse(code)
            res["parse"] = True
        except Exception as e:
            res["parse_err"] = str(e)[:100]
        if res["parse"]:
            ns = {}
            try:
                exec(compile(code, "<model>", "exec"), {"__name__": "__model__"}, ns)
                fn = ns.get("fusionner_intervalles")
                res["func"] = callable(fn)
                if res["func"]:
                    cases = [
                        ("cas1", [(1, 3), (2, 6), (8, 10), (15, 18)], [(1, 6), (8, 10), (15, 18)]),
                        ("cas2", [(1, 4), (4, 5)], [(1, 5)]),
                        ("cas3", [], []),
                        ("cas4", [(5, 6), (1, 2)], [(1, 2), (5, 6)]),
                    ]
                    for name, inp, exp in cases:
                        try:
                            out = fn([tuple(x) for x in inp])
                            out2 = [tuple(x) for x in out]
                            res["tests"][name] = out2 == exp
                        except Exception as e:
                            res["tests"][name] = False
                            res["tests"][name + "_err"] = str(e)[:80]
            except Exception as e:
                res["exec_err"] = str(e)[:120]
    rest = re.sub(BT + r".*?" + BT, "", c, flags=re.S)
    rn = norm(rest)
    res["fr_expl"] = len(rn.strip()) > 25 and sum(w in rn.split() for w in FR_WORDS) >= 3
    passed = sum(1 for k, v in res["tests"].items() if v and not k.endswith("_err"))
    if res["parse"] and res["func"] and passed == 4 and res["fr_expl"]:
        res["score"] = 1.0
    elif res["parse"] and (passed >= 2 or res["fr_expl"] or res["func"]):
        res["score"] = 0.5
    else:
        res["score"] = 0.0
    res["passed"] = passed
    return res

def grade_j1(t):
    c = (t.get("content") or "").strip()
    res = {"strict": False, "parse": False, "n_factures": 0, "f41": False, "f42": False, "f43_ok": True, "score": 0.0}
    obj = None
    if c.startswith("{") and c.endswith("}") and BT not in c:
        try:
            obj = json.loads(c); res["strict"] = True
        except Exception:
            obj = None
    if obj is None:
        m = re.search(r"\{.*\}", c, re.S)
        if m:
            try: obj = json.loads(m.group(0))
            except Exception: obj = None
    if isinstance(obj, dict) and isinstance(obj.get("factures"), list):
        facs = obj["factures"]
        res["parse"] = True
        res["n_factures"] = len(facs)
        for f in facs:
            if not isinstance(f, dict):
                continue
            num = str(f.get("numero") or "")
            four = norm(str(f.get("fournisseur") or ""))
            mttc = f.get("montant_ttc")
            numeric = isinstance(mttc, (int, float)) and not isinstance(mttc, bool)
            if num == "F-2026-041" and "lumiere" in four and numeric and abs(float(mttc) - 1240.5) < 0.01:
                res["f41"] = True
            if num == "F-2026-042" and "atelier" in four and numeric and abs(float(mttc) - 89.9) < 0.01:
                res["f42"] = True
            if num == "F-2026-043":
                res["f43_ok"] = numeric and abs(float(mttc)) < 0.01
        n = len(facs)
        base_ok = n in (2, 3) and res["f41"] and res["f42"] and res["f43_ok"]
        if res["strict"] and base_ok:
            res["score"] = 1.0
        elif res["parse"] and base_ok:
            res["score"] = 0.5
    return res

def grade_tl2(t):
    calls = t.get("tool_calls") or []
    res = {"n": len(calls), "names": [], "ok1": False, "ok2": False, "content_len": len((t.get("content") or "").strip()), "score": 0.0}
    parsed = []
    for c in calls:
        fn = c.get("function") or {}
        name = fn.get("name")
        res["names"].append(name)
        try: args = json.loads(fn.get("arguments") or "{}")
        except Exception: args = None
        parsed.append((name, args))
    if len(parsed) == 2:
        n1, a1 = parsed[0]; n2, a2 = parsed[1]
        if n1 == "get_weather" and isinstance(a1, dict):
            res["ok1"] = str(a1.get("city") or "").strip().lower() == "bordeaux" and (("unit" not in a1) or a1.get("unit") == "celsius")
        if n2 == "get_time" and isinstance(a2, dict):
            res["ok2"] = a2.get("timezone") == "Europe/Paris"
        if res["ok1"] and res["ok2"]:
            res["score"] = 1.0 if res["content_len"] == 0 else 0.75
        elif res["ok1"] or res["ok2"]:
            res["score"] = 0.5
    elif len(parsed) == 1 and parsed[0][0] in ("get_weather", "get_time"):
        res["score"] = 0.25
    return res

def grade_all(prompts):
    grades = {}
    for pid, r in prompts.items():
        if r.get("error"):
            grades[pid] = {"score": 0.0, "error": r["error"]}
            continue
        if pid.startswith("T") and pid[1].isdigit():
            n = pid[:2]
            fn = {"T1": grade_b.t1_grade, "T2": grade_b.t2_grade, "T3": grade_b.t3_grade, "T4": grade_b.t4_grade, "T5": grade_b.t5_grade}[n]
            g = fn(r)
            g["score"] = float(g.get("score", 0.0))
        elif pid.startswith("R1"): g = grade_r1(r)
        elif pid.startswith("R2"): g = grade_r2(r)
        elif pid.startswith("C1"): g = grade_c1(r)
        elif pid.startswith("J1"): g = grade_j1(r)
        elif pid.startswith("TL2"): g = grade_tl2(r)
        else: g = {"score": 0.0}
        grades[pid] = g
    return grades

def main():
    model_key, regime, ids, outname = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
    model_path = MODELS[model_key]
    tests = TESTS if ids == "all" else [t for t in TESTS if t["id"] in ids.split(",")]
    out_file = D / "qual" / (outname + ".json")
    data = {}
    if out_file.exists():
        try: data = json.loads(out_file.read_text())
        except Exception: data = {}
    entry = data.setdefault(outname, {"model_key": model_key, "model": model_path, "regime": regime, "effort": EFFORTS[regime], "load_s": None, "prompts": {}})
    cool(66000, 80000, 420)
    env = dict(os.environ); env["LD_LIBRARY_PATH"] = "/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3"; env["GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM"] = "1"
    srv_args = [BIN, "--host", "127.0.0.1", "--port", str(PORT), "--model", model_path, "-c", "131072", "-ngl", "999", "--fit", "off", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "-ub", "128", "-t", "6", "--jinja", "--temp", "0", "-s", "42", "--parallel", "1", "--cache-ram", "0", "--metrics", "--cache-reuse", "256"]
    log_path = D / "logs" / (outname + ".server.log")
    logf = open(log_path, "w")
    log(f"[{time.strftime('%H:%M:%S', time.gmtime())}Z] START {outname} model={model_key} regime={regime} effort={EFFORTS[regime]} prompts={[t['id'] for t in tests]}")
    t0 = time.time()
    proc = subprocess.Popen(srv_args, stdout=logf, stderr=subprocess.STDOUT, env=env)
    try:
        if not server_ready(proc, 300):
            entry["error"] = f"server failed rc={proc.poll()}"
            out_file.write_text(json.dumps(data, ensure_ascii=False, indent=1))
            log("SERVER_FAILED " + str(entry["error"])); return
        entry["load_s"] = round(time.time() - t0, 2)
        entry["server_args"] = srv_args
        entry["avail_after_load_kb"] = memavail()
        log(f"[{time.strftime('%H:%M:%S', time.gmtime())}Z] SERVER_READY load_s={entry['load_s']} avail_kb={entry['avail_after_load_kb']}")
        for test in tests:
            pid = test["id"]
            prev = entry["prompts"].get(pid)
            if prev and not prev.get("cut") and not prev.get("error") and prev.get("finish_reason") in ("stop", "tool_calls", "length"):
                continue
            ok, waited = cool(68000, 80000, 420)
            e0, t0c = temps()
            log(f"[{time.strftime('%H:%M:%S', time.gmtime())}Z] {pid} cool_ok={ok} waited={waited:.0f}s edge={e0 and round(e0/1000)} tctl={t0c and round(t0c/1000)}")
            r = None
            attempt = 0
            for attempt in range(1, 3):
                r = run_one(test, regime)
                if not r.get("cut"):
                    break
                log(f"[{time.strftime('%H:%M:%S', time.gmtime())}Z] {pid} CUT attempt={attempt} {r['cut']} partial_pred={r.get('predicted_n')} rlen={len(r.get('reasoning') or '')}")
                r["attempt"] = attempt
                cool(66000, 78000, 420)
            r["reasoning_tokens"] = tokenize(r.get("reasoning") or "")
            r["content_tokens"] = tokenize(r.get("content") or "")
            r["attempts"] = attempt
            entry["prompts"][pid] = r
            out_file.write_text(json.dumps(data, ensure_ascii=False, indent=1))
            log(f"[{time.strftime('%H:%M:%S', time.gmtime())}Z] {pid} wall={r.get('wall_s', 0):.1f}s ttft={r.get('ttft_s') and round(r.get('ttft_s'), 2)} pred={r.get('predicted_n')} usage={r.get('completion_tokens_usage')} reason_tok={r.get('reasoning_tokens')} content_tok={r.get('content_tokens')} finish={r.get('finish_reason')} cut={r.get('cut')} edge_max={r.get('max_edge_c')} tctl_max={r.get('max_tctl_c')} min_avail={r.get('min_avail_kb')} err={r.get('error')}")
        entry["grades"] = grade_all(entry["prompts"])
        entry["scores"] = {k: v.get("score") for k, v in entry["grades"].items()}
        entry["total"] = round(sum(entry["scores"].values()), 3)
        out_file.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        log(f"[{time.strftime('%H:%M:%S', time.gmtime())}Z] GRADES {json.dumps(entry['scores'])} TOTAL={entry['total']}/{len(entry['prompts'])}")
    except Exception as e:
        log("EXC " + traceback.format_exc()[-1500:])
        entry["exception"] = str(e)
        out_file.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    finally:
        try:
            proc.send_signal(signal.SIGTERM); proc.wait(timeout=15)
        except Exception:
            try: proc.kill()
            except Exception: pass
        logf.close()
        log(f"[{time.strftime('%H:%M:%S', time.gmtime())}Z] END {outname}")

if __name__ == "__main__":
    main()
