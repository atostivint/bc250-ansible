import json, re, sys, ast, unicodedata
from pathlib import Path

def norm(s):
    s = (s or "").lower()
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s)

def t1_grade(t):
    c = (t.get("content") or "").strip()
    res = {"strict": False, "parse": False, "facts_n": 0, "f1": False, "f2": False, "f3": False, "amb": False, "score": 0.0, "note": ""}
    obj = None
    if c.startswith("{") and c.endswith("}") and "```" not in c:
        try:
            obj = json.loads(c)
            res["strict"] = True
        except Exception as e:
            res["note"] = "json err " + str(e)[:60]
    if obj is None:
        m = re.search(r"\{.*\}", c, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
            except Exception:
                obj = None
    if isinstance(obj, dict) and isinstance(obj.get("facts"), list):
        facts = obj["facts"]
        res["parse"] = True
        res["facts_n"] = len(facts)
        txt = norm(" ".join(" ".join(str(v) for v in f.values()) for f in facts if isinstance(f, dict)))
        res["f1"] = ("7.2.15" in txt and "512" in txt and "vram" in txt)
        res["f2"] = ("8100" in txt and "k3s" in txt)
        res["f3"] = (("qwen3.5" in txt or "qwen3.5-4b" in txt or "qwen3 5" in txt) and "nemotron" in txt and ("hindsight" in txt or "ingestion" in txt))
        modal = any(w in txt for w in ["peut-etre", "peut etre", "souhaite", "envisage", "non confirme", "pas confirme", "incertain", "hypothese", "pourrait", "eventuellement"])
        res["amb"] = ("lea" in txt and "postgres" in txt and modal)
        # flag certainty error: says migration done or certain without modal
        certain = any(w in txt for w in ["va migrer", "migre la base", "a migre", "sera migre", "migrera"]) and not modal
        res["certain_migration"] = bool(certain)
    ok = sum([res["f1"], res["f2"], res["f3"], res["amb"]])
    if res["strict"] and res["parse"] and ok == 4 and not res.get("certain_migration"):
        res["score"] = 1.0
    elif res["parse"] and ok >= 3 and not res.get("certain_migration"):
        res["score"] = 0.5
    else:
        res["score"] = 0.0
    return res

def t2_grade(t):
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
        if n1 == "read_file" and isinstance(a1, dict):
            ok = isinstance(a1.get("path"), str) and a1["path"] == "/etc/bc250/uma-size"
            for k in ("max_lines",):
                if k in a1: ok = ok and isinstance(a1[k], int)
            res["ok1"] = ok
        if n2 == "run_command" and isinstance(a2, dict):
            ok = isinstance(a2.get("command"), str) and "mem_info_gtt_total" in a2["command"] and "cat" in a2["command"]
            for k in ("timeout_s",):
                if k in a2: ok = ok and isinstance(a2[k], int)
            res["ok2"] = ok
        if res["ok1"] and res["ok2"]:
            res["score"] = 1.0 if res["content_len"] == 0 else 0.75
        elif res["ok1"] or res["ok2"]:
            res["score"] = 0.5
    elif len(parsed) == 1 and (parsed[0][0] in ("read_file","run_command")):
        res["score"] = 0.25
    return res

def t3_grade(t):
    c = (t.get("content") or "").strip()
    lines = [l for l in c.splitlines() if l.strip()]
    bullets = [l for l in lines if re.match(r"^\s*([-*•]|\d+[.)])\s+", l)]
    # top-level only rough
    n = len(bullets)
    txt = norm(c)
    benign = ("sudo_user" in txt or "deprecat" in txt or "obsolete" in txt or "avertissement" in txt)
    fatal = (("llama-swap" in txt or "llama swap" in txt) and any(w in txt for w in ["not found", "introuvable", "non trouve", "n'existe pas", "inexistant", "absent", "echoue", "echec", "failed", "erreur fatale", "impossible"]))
    fr = sum(w in txt.split() for w in ["le","la","les","de","des","du","est","et","un","une","pour"]) >= 4
    # sentence count if no bullets
    if n == 0:
        sents = [s for s in re.split(r"[.!?]+", txt) if s.strip()]
        fmt = len(sents) <= 4
    else:
        fmt = n <= 4
    res = {"bullets": n, "lines": len(lines), "format_ok": fmt, "benign": benign, "fatal": fatal, "fr": fr, "score": 0.0, "text": c[:260].replace("\n"," | ")}
    if fmt and benign and fatal and fr:
        res["score"] = 1.0
    elif (benign or fatal) and fr:
        res["score"] = 0.5
    else:
        res["score"] = 0.0
    return res

def t4_grade(t):
    c = (t.get("content") or "")
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", c, re.S)
    code = blocks[0] if blocks else ""
    res = {"has_block": bool(blocks), "parse": False, "lock": False, "fd": False, "fr_expl": False, "score": 0.0}
    if code:
        try:
            ast.parse(code)
            res["parse"] = True
        except Exception as e:
            res["parse_err"] = str(e)[:80]
        has_lock = bool(re.search(r"\b(Lock|RLock)\s*\(", code))
        uses_lock = bool(re.search(r"with\s+[^\n]*lock\s*:|\.acquire\s*\(|\.release\s*\(", code))
        res["lock"] = has_lock and uses_lock
        opens = len(re.findall(r"\bopen\s*\(", code))
        with_opens = len(re.findall(r"with\s+open\s*\(", code))
        has_finally = "finally:" in code and "close()" in code
        res["fd"] = (with_opens >= opens and opens >= 1) or (has_finally and bool(re.search(r"try\s*:", code)))
        # explanation: text outside blocks
        rest = re.sub(r"```.*?```", "", c, flags=re.S)
        rn = norm(rest)
        res["fr_expl"] = len(rn.strip()) > 25 and sum(w in rn.split() for w in ["le","la","les","de","des","du","est","et","corrige","verrou","lock","avec","fichier","ferme","finally"]) >= 3
    if res["parse"] and res["lock"] and res["fd"] and res["fr_expl"]:
        res["score"] = 1.0
    elif res["parse"] and (res["lock"] or res["fd"]):
        res["score"] = 0.5
    else:
        res["score"] = 0.0
    return res

def t5_grade(t):
    c = (t.get("content") or "").strip()
    txt = norm(c)
    # sentence count: split on punctuation followed by space/newline/end
    parts = [p.strip() for p in re.split(r"[.!?]+(?:\s+|$)", c.strip()) if p.strip()]
    # count terminal punctuation groups roughly
    n_sent = len(parts)
    lines = [l for l in c.splitlines() if l.strip()]
    bullets = any(re.match(r"^\s*([-*•]|\d+[.)])\s+", l) for l in lines)
    docker = "docker" in txt
    fr = sum(w in txt.split() for w in ["le","la","les","de","des","du","est","et","un","une","pour","serveur","local"]) >= 4
    violations = int(n_sent != 3) + int(bullets) + int(docker) + int(not fr) + int(len(c)==0)
    res = {"sentences": n_sent, "bullets": bullets, "docker": docker, "fr": fr, "len": len(c), "score": 0.0, "text": c[:200].replace("\n"," | ")}
    if violations == 0:
        res["score"] = 1.0
    elif violations == 1:
        res["score"] = 0.5
    else:
        res["score"] = 0.0
    return res

def main():
    path = Path(sys.argv[1])
    data = json.loads(path.read_text())
    for model, v in data.items():
        if "error" in v and not v.get("tests"):
            print(model, "ERROR", v["error"]); continue
        tests = v.get("tests", {})
        grades = {}
        if "T1_hindsight" in tests: grades["T1"] = t1_grade(tests["T1_hindsight"])
        if "T2_tools" in tests: grades["T2"] = t2_grade(tests["T2_tools"])
        if "T3_synthese" in tests: grades["T3"] = t3_grade(tests["T3_synthese"])
        if "T4_code" in tests: grades["T4"] = t4_grade(tests["T4_code"])
        if "T5_contraintes" in tests: grades["T5"] = t5_grade(tests["T5_contraintes"])
        total = sum(g["score"] for g in grades.values())
        print("="*100)
        print(f"{model} | score {total:.2f}/5 | load {v.get('load_s')}s | gtt {v.get('max_gtt_used_mb')}MB | minAvail {v.get('min_mem_available_mb')}MB")
        for k, g in grades.items():
            t = tests[{"T1":"T1_hindsight","T2":"T2_tools","T3":"T3_synthese","T4":"T4_code","T5":"T5_contraintes"}[k]]
            ttft = t.get("ttft_s"); tps = t.get("decode_tps")
            print(f"  {k}: score={g['score']} ttft={ttft and round(ttft,2)} tps={tps and round(tps,1)} n={t.get('predicted_n')} finish={t.get('finish_reason')} reasonLen={len(t.get('reasoning') or '')} | { {kk:vv for kk,vv in g.items() if kk not in ('score','text')} }")
        # print failures details
        for k in ("T1","T2","T3","T4","T5"):
            if k in grades and grades[k]["score"] < 1.0:
                t = tests[{"T1":"T1_hindsight","T2":"T2_tools","T3":"T3_synthese","T4":"T4_code","T5":"T5_contraintes"}[k]]
                if k in ("T3","T5"):
                    print("     ->", grades[k].get("text","")[:260])
    # summary table
    print("\nSUMMARY")
    for model, v in data.items():
        tests = v.get("tests", {})
        if not tests: continue
        grades = {}
        if "T1_hindsight" in tests: grades["T1"] = t1_grade(tests["T1_hindsight"])
        if "T2_tools" in tests: grades["T2"] = t2_grade(tests["T2_tools"])
        if "T3_synthese" in tests: grades["T3"] = t3_grade(tests["T3_synthese"])
        if "T4_code" in tests: grades["T4"] = t4_grade(tests["T4_code"])
        if "T5_contraintes" in tests: grades["T5"] = t5_grade(tests["T5_contraintes"])
        total = sum(g["score"] for g in grades.values())
        ttfts = [tests[k]["ttft_s"] for k in tests if tests[k].get("ttft_s")]
        tps = [tests[k]["decode_tps"] for k in tests if tests[k].get("decode_tps")]
        def med(a):
            a = sorted(a); return a[len(a)//2] if a else None
        print(f"{model} | " + " | ".join(f"{grades[k]['score']}" for k in ("T1","T2","T3","T4","T5") if k in grades) + f" | {total:.2f}/5 | medTTFT {med(ttfts) and round(med(ttfts),2)}s | medTPS {med(tps) and round(med(tps),1)} | gtt {v.get('max_gtt_used_mb')}MB | minAvail {v.get('min_mem_available_mb')}MB")

if __name__ == "__main__":
    main()