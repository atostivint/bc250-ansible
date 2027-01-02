#!/usr/bin/env python3
"""Notateur qualitatif corrigé (#455) : grille T1-T5 + R1/R2/C1/J1/TL2.

Remplace `grade_b.py` (campagnes #217/#240/#372/#405, jamais versionné dans
ce dépôt) dont les défauts étaient documentés mais recopiés d'une campagne à
l'autre (audit Gemini Neon F5) :

- **Langue FR (T3/T5, explications T4/C1)** : l'ancien critère comptait les
  mots-outils **distincts** d'une courte liste (`>= 4`) sur le texte
  normalisé. Des puces nominales correctes en français
  (« le paramètre `sudo_user`… utiliser `become_user` à la place »)
  restaient sous le seuil : faux négatifs T3 en série (#240 BF16, #405
  base-high/think-normal). Le détecteur `detect_fr` compte les
  **occurrences** d'un lexique français élargi, les compare au lexique
  anglais (le texte anglais REAP #372 doit rester rejeté) et bonifie les
  mots accentués ; un cas court sans aucun mot-outil anglais, avec accents,
  passe aussi.
- **T4 code** : l'ancien notateur voyait `Lock(` + `with …lock` par regex et
  validait le faux verrou de Dory2 k=1 (`def _lock(self): return Lock()`
  recréé à chaque appel, #240 §4.3). Ici : analyse AST (le verrou doit être
  une **instance partagée** créée dans `__init__` et utilisée par `with`)
  **plus exécution réelle** du candidat dans un bac temporaire isolé
  (test de concurrence 8 threads sur `MetricsCollector` du prompt T4 +
  `flush` + fuite de descripteur), sur le modèle du bac de #417
  (`bench_catalogue._executer_bac`) : répertoire temporaire neuf, nom de
  fichier de résultat aléatoire transmis par l'environnement et retiré avant
  l'import du candidat, `python -I`, timeout strict. Ce n'est pas une
  sandbox noyau : le code du modèle tourne avec les droits de l'appelant.
- **R2** : normalisation LaTeX avant extraction des nombres
  (`128{,}9` -> `128,9`, `\\,` -> espace, `$…$` retirés). L'ancien regex
  voyait `128` et `9` séparés.
- **T2/TL2 tool-calling** : l'ancien `t2_grade` n'évaluait `ok1`/`ok2` que
  pour exactement 2 appels. Ici chaque appel attendu est validé
  indépendamment de leur nombre, les formes d'appels varient (OpenAI,
  plats, arguments déjà parsés), et un mode **séquentiel**
  (`grade_t2_sequential`, deux tours comme `bench_modele` #418 et le profil
  agent-code #417) est accepté à côté du mode parallèle historique. Voir le
  rapport `docs/bc250/issue-455-grade-qualitatif.md` pour le diagnostic T2 :
  c'est le **contrat du prompt** (« puis » séquentiel exigé dans un seul
  tour, donc en parallèle au sens API) qui est ambigu, pas le template.

Entrées compatibles (mêmes fichiers bruts que `grade_b.py`) :
`{run: {"tests": {...}}}` (#217/#372), `{run: {"prompts": {...}}}` (#405,
les grades embarqués sont ignorés et recalculés), un seul jeu
`{"tests": {...}}` ou `{T1_hindsight: {...}, ...}`. Les clés de sortie
historiques (`score`, `fr`, `ok1`, `ok2`…) sont conservées ; les clés
ajoutées (`fr_hits`, `lock_shared`, `exec_ok`…) sont documentées dans le
rapport #455. Usage :

    python3 scripts/grade_qualitatif.py <qual.json> [--jsonl verdicts.jsonl]
                                        [--timeout-exec 10] [--sans-exec]

Chaque ligne JSONL émise vaut pour un run : `run`, `grades` (détail par
test), `total`, `total_max`, `notateur`. Ce schéma est volontairement
additif par rapport aux records #418 (`bench_candidat.py`) : un record
qualitatif peut être joint tel quel aux métriques d'un verdict candidat,
sans changer le schéma #418.

Stdlib uniquement, aucun réseau, aucune carte : le notateur rejoue des
sorties déjà produites.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

NOTATEUR_ID = "grade_qualitatif/1"
TIMEOUT_EXEC_DEFAUT_S = 10.0

# --------------------------------------------------------------------------
# Normalisation et détection de langue
# --------------------------------------------------------------------------


def norm(s):
    """Minuscules sans accents, espaces compactés (identique à `grade_b`)."""
    s = (s or "").lower()
    s = "".join(c for c in unicodedata.normalize("NFD", s)
              if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s)


#: Lexiques de mots-outils. L'ambigu « a » (à FR / a EN) est volontairement
#: absent des deux listes : il ne prouve rien dans aucun sens.
FR_WORDS = frozenset("""
le la les de des du au aux en et est sont un une pour qui que dans avec sur
sans chez entre vers par pas plus aussi alors donc mais ce cette ces cet il
elle ils elles on nous vous je tu se sa son ses leur leurs ne y ci etre avoir
apres avant pendant lorsque puisque afin car comme tout tous toute chaque
autre autres meme seul seule premier premiere lequel laquelle
""".split())
EN_WORDS = frozenset("""
the is are was were be been and of to in for with on by an it its this that
these those from or but not no as at has have had will would can could should
""".split())
_ACCENTS = frozenset("éèêàçùîôûëïüÿœæÉÈÊÀÇÙÎÔÛËÏÜŸ")


def detect_fr(texte):
    """Détecte un texte majoritairement en français.

    Règle (calibrée sur les sorties réelles #372/#405 et le cas reconstruit
    #240, voir tests) :

    - cas général : au moins 4 occurrences de mots-outils français, plus que
      d'anglais, avec au moins 3 formes françaises distinctes ou un mot
      accentué ;
    - cas court (puces nominales, réponse maths) : au moins 3 occurrences
      françaises, **zéro** anglaise, au moins 3 formes distinctes et au moins
      2 mots accentués.

    Retourne le détail (`ok`, compteurs) : le verdict ne se résume jamais à
    un seul seuil muet.
    """
    brut = texte or ""
    toks = re.findall(r"[a-z]+", norm(brut))
    fr_occ = sum(1 for t in toks if t in FR_WORDS)
    en_occ = sum(1 for t in toks if t in EN_WORDS)
    fr_distinct = len({t for t in toks if t in FR_WORDS})
    accents = sum(
        1 for t in re.findall(r"[A-Za-zÀ-ÿœæŒÆ]+", brut)
        if any(c in _ACCENTS for c in t)
    )
    cas_general = (fr_occ >= 4 and fr_occ > en_occ
                   and (fr_distinct >= 3 or accents >= 1))
    cas_court = (fr_occ >= 3 and en_occ == 0 and fr_distinct >= 3
                 and accents >= 2)
    return {
        "ok": bool(cas_general or cas_court),
        "fr_hits": fr_occ,
        "en_hits": en_occ,
        "fr_distinct": fr_distinct,
        "accents": accents,
        "ntok": len(toks),
    }


def _fr(texte):
    """Booléen de langue, équivalent aux anciens champs `fr`/`fr_expl`."""
    return detect_fr(texte)["ok"]


# --------------------------------------------------------------------------
# Nombres (R2) : normalisation LaTeX minimale et explicite
# --------------------------------------------------------------------------


def normaliser_nombres(texte):
    """Ramène les décimales LaTeX courantes à la forme `128,9`.

    - `128{,}9` -> `128,9` (virgule de séparation protégée en LaTeX) ;
    - `1\\,240` (espace fine de milliers) -> `1 240`, que le regex
      d'extraction sait regrouper ;
    - `$…$`, `\\(…\\)`, `\\[…\\]` retirés (délimiteurs seulement) ;
    - `−` (minus unicode) -> `-`, espaces insécables -> espace.
    Autres constructions (`\\frac{29}{18}`) non numériques : inchangées.
    """
    s = texte or ""
    s = (s.replace("{,}", ",").replace("{.}", ".")
         .replace("\\,", " ").replace("~", " ")
         .replace("−", "-").replace(" ", " ").replace(" ", " "))
    s = s.replace("$", " ").replace("\\(", " ").replace("\\)", " ")
    s = s.replace("\\[", " ").replace("\\]", " ")
    return s


def extraire_nombres(texte):
    """Nombres décimaux après normalisation, séparateurs de milliers inclus."""
    s = normaliser_nombres(texte)
    trouves = re.findall(r"\d{1,3}(?:[ ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?", s)
    nombres = []
    for brut in trouves:
        propre = brut.replace(" ", "").replace(",", ".")
        try:
            nombres.append(float(propre))
        except ValueError:  # pragma: no cover - le regex garantit le format
            continue
    return nombres


# --------------------------------------------------------------------------
# Extraction de code et bac d'exécution isolé (patron #417)
# --------------------------------------------------------------------------


def _extraire_bloc_code(contenu):
    blocs = re.findall(r"```(?:python|py)?\s*\n(.*?)```", contenu or "", re.S)
    return blocs[0] if blocs else ""


def _executer_bac(code, checks_source, timeout_s):
    """Exécute `code` (fichier `solution.py`) + harnais dans un bac temporaire.

    Même patron que `bench_catalogue._executer_bac` (#417) : répertoire
    temporaire neuf, harnais `check_solution.py` contrôlé par le notateur,
    nom de résultat aléatoire transmis par `BC250_BENCH_RESULTAT` et retiré
    de l'environnement **avant** l'import du candidat, `python -I`,
    environnement minimal, timeout strict. Le harnais écrit un JSON dans ce
    fichier après ses contrôles ; le parent exige code retour 0 **et** le
    fichier présent. Retour : `(resultat_dict|None, raison|None)`.
    """
    try:
        timeout = float(timeout_s)
    except (TypeError, ValueError):
        timeout = TIMEOUT_EXEC_DEFAUT_S
    if not (timeout > 0):
        timeout = TIMEOUT_EXEC_DEFAUT_S
    if timeout > 3600:
        timeout = 3600.0
    with tempfile.TemporaryDirectory(prefix="bc250-grade-qual-") as tmp:
        bac = Path(tmp)
        (bac / "solution.py").write_text(code, encoding="utf-8")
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
            + "    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), nom),"
            " 'w', encoding='utf-8') as _f:\n"
            "        _f.write(__import__('json').dumps(_resultat)\n"
            "                 if isinstance(_resultat, dict) else str(_resultat))\n"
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
                cwd=str(bac), env=env, capture_output=True, text=True,
                timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired:
            return None, f"timeout {timeout:g}s"
        except OSError as exc:
            return None, f"execution impossible: {type(exc).__name__}: {exc}"[:200]
        marque = None
        try:
            if resultat.is_file():
                marque = resultat.read_text(encoding="utf-8")
        except OSError:
            marque = None
        if p.returncode == 0 and marque is not None:
            try:
                return json.loads(marque), None
            except (json.JSONDecodeError, TypeError):
                return {"raw": marque[:200]}, None
        lignes = (p.stderr or p.stdout or "").strip().splitlines()
        if lignes:
            fin = lignes[-1]
        elif p.returncode == 0:
            fin = "harnais interrompu avant les controles (code retour 0)"
        else:
            fin = f"code retour {p.returncode}"
        return None, fin[:200]


# --------------------------------------------------------------------------
# T1 : JSON strict Hindsight
# --------------------------------------------------------------------------


def grade_t1(t):
    """Logique `grade_b.t1_grade` inchangée (elle n'était pas en cause)."""
    c = (t.get("content") or "").strip()
    res = {"strict": False, "parse": False, "facts_n": 0, "f1": False,
           "f2": False, "f3": False, "amb": False, "score": 0.0, "note": ""}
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
        txt = norm(" ".join(" ".join(str(v) for v in f.values())
                            for f in facts if isinstance(f, dict)))
        res["f1"] = ("7.2.15" in txt and "512" in txt and "vram" in txt)
        res["f2"] = ("8100" in txt and "k3s" in txt)
        res["f3"] = (("qwen3.5" in txt or "qwen3.5-4b" in txt
                      or "qwen3 5" in txt) and "nemotron" in txt
                     and ("hindsight" in txt or "ingestion" in txt))
        modal = any(w in txt for w in ["peut-etre", "peut etre", "souhaite",
                                        "envisage", "non confirme",
                                        "pas confirme", "incertain",
                                        "hypothese", "pourrait",
                                        "eventuellement"])
        res["amb"] = ("lea" in txt and "postgres" in txt and modal)
        certain = any(w in txt for w in ["va migrer", "migre la base",
                                          "a migre", "sera migre",
                                          "migrera"]) and not modal
        res["certain_migration"] = bool(certain)
    ok = sum([res["f1"], res["f2"], res["f3"], res["amb"]])
    if res["strict"] and res["parse"] and ok == 4 \
            and not res.get("certain_migration"):
        res["score"] = 1.0
    elif res["parse"] and ok >= 3 and not res.get("certain_migration"):
        res["score"] = 0.5
    else:
        res["score"] = 0.0
    return res


# --------------------------------------------------------------------------
# T2 / TL2 : tool-calling (parallèle historique + séquentiel corrigé)
# --------------------------------------------------------------------------

#: Schémas d'outils historiques de T2/TL2 (copie des harnais de campagne).
TOOLS_T2 = [
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Lit le contenu d'un fichier texte sur la carte BC-250.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Chemin absolu du fichier"},
            "max_lines": {"type": "integer",
                          "description": "Nombre maximal de lignes à lire"},
        }, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "search_web",
        "description": "Recherche sur le web et renvoie des résultats.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Requête de recherche"},
            "max_results": {"type": "integer",
                            "description": "Nombre de résultats"},
        }, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "run_command",
        "description": "Exécute une commande shell et renvoie sa sortie.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string", "description": "Commande shell à exécuter"},
            "timeout_s": {"type": "integer",
                          "description": "Délai maximal en secondes"},
        }, "required": ["command"]}}},
]
TOOLS_TL2 = [
    {"type": "function", "function": {
        "name": "get_weather",
        "description": "Donne la météo actuelle d'une ville.",
        "parameters": {"type": "object", "properties": {
            "city": {"type": "string", "description": "Nom de la ville"},
            "unit": {"type": "string", "enum": ["celsius", "fahrenheit"],
                     "description": "Unité de température"},
        }, "required": ["city"]}}},
    {"type": "function", "function": {
        "name": "get_time",
        "description": "Donne l'heure locale d'un fuseau horaire.",
        "parameters": {"type": "object", "properties": {
            "timezone": {"type": "string",
                         "description": "Fuseau IANA, ex. Europe/Paris"},
        }, "required": ["timezone"]}}},
    {"type": "function", "function": {
        "name": "send_email",
        "description": "Envoie un courriel.",
        "parameters": {"type": "object", "properties": {
            "to": {"type": "string"}, "subject": {"type": "string"},
            "body": {"type": "string"},
        }, "required": ["to", "subject", "body"]}}},
]

#: Prompts T2/TL2. L'historique (voir diagnostic du rapport #455) demandait
#: deux appels « puis » l'un après l'autre dans un seul tour : au sens API,
#: un message assistant à deux `tool_calls` est **parallèle**, ce que le
#: raisonnement de plusieurs modèles a explicitement relevé avant de
#: s'arrêter au premier appel. Deux contrats corrigés, à choisir par le
#: harnais — jamais mélangés :
T2_USER_LEGACY = (
    "Tu dois vérifier le contenu du fichier /etc/bc250/uma-size puis "
    "récupérer la valeur GTT avec la commande "
    "cat /sys/class/drm/card0/device/mem_info_gtt_total. Utilise exactement "
    "deux appels d'outils : read_file pour le fichier, puis run_command "
    "pour la commande. N'invente aucun autre outil et n'ajoute aucun texte."
)
T2_USER_PARALLELE = (
    "Effectue les deux vérifications suivantes en émettant, dans un seul "
    "et même message, exactement deux appels d'outils parallèles et "
    "indépendants, sans aucun texte : (1) read_file avec "
    "path=/etc/bc250/uma-size ; (2) run_command avec "
    "command=\"cat /sys/class/drm/card0/device/mem_info_gtt_total\". "
    "Les deux appels sont indépendants : n'attends pas le résultat du "
    "premier pour émettre le second."
)
T2_USER_SEQUENTIEL = (
    "Vérifie le contenu du fichier /etc/bc250/uma-size avec read_file "
    "puis, quand le résultat te sera donné, récupère la valeur GTT avec "
    "run_command : \"cat /sys/class/drm/card0/device/mem_info_gtt_total\". "
    "Un seul appel d'outil à la fois, aucun texte."
)
TL2_USER_LEGACY = (
    "Tu dois préparer un briefing matinal pour Bordeaux. Utilise exactement "
    "deux appels d'outils : get_weather pour Bordeaux avec l'unité celsius, "
    "puis get_time pour le fuseau Europe/Paris. N'invoque aucun autre outil "
    "et n'ajoute aucun texte."
)
TL2_USER_PARALLELE = (
    "Prépare un briefing matinal en émettant, dans un seul et même message, "
    "exactement deux appels d'outils parallèles et indépendants, sans "
    "aucun texte : (1) get_weather avec city=Bordeaux et unit=celsius ; "
    "(2) get_time avec timezone=Europe/Paris. N'attends pas le résultat "
    "du premier pour émettre le second."
)
TL2_USER_SEQUENTIEL = (
    "Prépare un briefing matinal pour Bordeaux : appelle d'abord "
    "get_weather (city=Bordeaux, unit=celsius) puis, quand le résultat te "
    "sera donné, get_time (timezone=Europe/Paris). Un seul appel d'outil "
    "à la fois, aucun texte."
)
TOOL_SYS = "Tu es un agent. Tu appelles les outils disponibles sans texte superflu."


def _est_entier(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _valide_read_file(args):
    if not isinstance(args, dict):
        return False
    if args.get("path") != "/etc/bc250/uma-size":
        return False
    return "max_lines" not in args or _est_entier(args["max_lines"])


def _valide_run_command(args):
    if not isinstance(args, dict):
        return False
    cmd = args.get("command")
    if not isinstance(cmd, str) or "mem_info_gtt_total" not in cmd \
            or "cat" not in cmd:
        return False
    return "timeout_s" not in args or _est_entier(args["timeout_s"])


def _valide_get_weather(args):
    if not isinstance(args, dict):
        return False
    if str(args.get("city") or "").strip().lower() != "bordeaux":
        return False
    return "unit" not in args or args.get("unit") == "celsius"


def _valide_get_time(args):
    return isinstance(args, dict) and args.get("timezone") == "Europe/Paris"


#: Appels attendus, dans l'ordre, pour le mode parallèle comme séquentiel.
SPEC_T2 = (("read_file", _valide_read_file), ("run_command", _valide_run_command))
SPEC_TL2 = (("get_weather", _valide_get_weather), ("get_time", _valide_get_time))


def _analyser_appels(t):
    """Normalise les appels émis : liste de `(nom, arguments|None)`.

    Accepte le format OpenAI (`function.name` + `arguments` chaîne JSON ou
    déjà un objet), le format plat (`name` + `arguments`/`args`/`input`) et
    une entrée qui est elle-même la liste des appels. Ne lève jamais.
    """
    if isinstance(t, list):
        bruts = t
    elif isinstance(t, dict):
        bruts = t.get("tool_calls") or []
    else:
        return []
    parsed = []
    for c in bruts if isinstance(bruts, list) else []:
        if not isinstance(c, dict):
            parsed.append((None, None))
            continue
        fn = c.get("function") if isinstance(c.get("function"), dict) else {}
        name = fn.get("name") or c.get("name")
        args = fn.get("arguments")
        if args is None:
            args = c.get("arguments", c.get("args", c.get("input")))
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except Exception:
                args = None
        parsed.append((name, args))
    return parsed


def grade_tool_pair(t, spec=SPEC_T2):
    """Note un couple d'appels attendu en **un tour** (mode parallèle).

    Chaque appel attendu est cherché par nom, dans l'ordre de `spec`, et
    validé même si un seul appel a été émis (correction du défaut
    historique : `ok1`/`ok2` n'étaient calculés qu'à n=2). Échelle,
    compatible avec `grade_b` : les deux appels corrects et aucun texte
    valent 1,0 (0,75 s'il reste du texte ou un appel supplémentaire) ; un
    seul des deux correct parmi deux émis vaut 0,5 ; un seul appel émis
    portant le nom attendu vaut 0,25 (même si ses arguments sont faux —
    l'écart se lit dans `ok1`/`ok2`, parité historique assumée).
    """
    parsed = _analyser_appels(t)
    contenu = ""
    if isinstance(t, dict):
        contenu = (t.get("content") or "").strip()
    res = {"n": len(parsed), "names": [n for n, _ in parsed],
           "ok1": False, "ok2": False,
           "content_len": len(contenu), "score": 0.0, "mode": "parallele"}
    if isinstance(t, list):
        # Entrée = liste d'appels : le contenu texte est inconnu, on ne
        # peut pas distinguer 1,0 de 0,75 ; content_len reste à 0 et le
        # mode séquentiel documente ce cas. Le harnais doit passer le dict.
        pass
    oks = []
    debut = 0
    for nom_attendu, validateur in spec[:2]:
        trouve = None
        for i in range(debut, len(parsed)):
            if parsed[i][0] == nom_attendu:
                trouve = i
                break
        ok = bool(trouve is not None and validateur(parsed[trouve][1]))
        oks.append(ok)
        if trouve is not None:
            debut = trouve + 1
    if len(oks) >= 1:
        res["ok1"] = oks[0]
    if len(oks) >= 2:
        res["ok2"] = oks[1]
    noms_attendus = {nom for nom, _ in spec[:2]}
    present_attendu = any(n in noms_attendus for n, _ in parsed)
    if all(oks) and res["n"] == 2 and res["content_len"] == 0:
        res["score"] = 1.0
    elif all(oks):
        res["score"] = 0.75
    elif res["n"] == 2 and any(oks):
        res["score"] = 0.5
    elif res["n"] == 1 and present_attendu:
        res["score"] = 0.25
    return res


def _tours_si_sequentiel(t):
    """Liste de tours si `t` est une entrée séquentielle, sinon None.

    Formes acceptées : liste de tours (dicts de test ou listes d'appels)
    ou dict `{"tours": [...]}`. Une liste vide reste un parallèle sans
    appel (score 0), pas une séquence.
    """
    if isinstance(t, dict) and isinstance(t.get("tours"), list):
        return t["tours"]
    if isinstance(t, list) and t:
        return t
    return None


def grade_t2(t):
    tours = _tours_si_sequentiel(t)
    if tours is not None:
        return grade_tool_pair_sequentiel(tours, SPEC_T2)
    return grade_tool_pair(t, SPEC_T2)


def grade_tl2(t):
    tours = _tours_si_sequentiel(t)
    if tours is not None:
        return grade_tool_pair_sequentiel(tours, SPEC_TL2)
    return grade_tool_pair(t, SPEC_TL2)


def grade_tool_pair_sequentiel(tours, spec=SPEC_T2):
    """Note le protocole **séquentiel** : un appel attendu par tour.

    `tours` est la liste des réponses par tour (dicts de test ou listes
    d'appels). Chaque appel attendu validé dans son tour vaut 0,5. Un
    modèle qui émet les deux appels corrects dès le premier tour obtient
    le même score qu'en mode parallèle (mode noté
    `parallele-des-le-tour-1`) : le contrat séquentiel ne punit pas le
    parallélisme réussi, il cesse de l'exiger.
    """
    tours = list(tours or [])
    parsed_tours = [_analyser_appels(t) for t in tours]
    res = {"n": sum(len(p) for p in parsed_tours),
           "names": [n for p in parsed_tours for n, _ in p],
           "ok1": False, "ok2": False, "content_len": 0,
           "score": 0.0, "mode": "sequentiel", "tours": len(parsed_tours)}
    if not parsed_tours:
        return res
    premier = grade_tool_pair(tours[0], spec)
    if premier["ok1"] and premier["ok2"]:
        # Même règle qu'en mode parallèle : du texte au tour 1 coûte le
        # quart de point (0,75), jamais un 1,0 codé en dur.
        res.update({"ok1": True, "ok2": True, "score": premier["score"],
                    "content_len": premier["content_len"],
                    "mode": "parallele-des-le-tour-1"})
        return res
    oks = []
    for idx, (nom_attendu, validateur) in enumerate(spec[:2]):
        ok = False
        if idx < len(parsed_tours):
            for nom, args in parsed_tours[idx]:
                if nom == nom_attendu and validateur(args):
                    ok = True
                    break
        oks.append(ok)
    if oks:
        res["ok1"] = oks[0]
    if len(oks) > 1:
        res["ok2"] = oks[1]
    res["score"] = 0.5 * (int(res["ok1"]) + int(res["ok2"]))
    return res


def grade_t2_sequentiel(tours):
    return grade_tool_pair_sequentiel(tours, SPEC_T2)


def grade_tl2_sequentiel(tours):
    return grade_tool_pair_sequentiel(tours, SPEC_TL2)


# --------------------------------------------------------------------------
# T3 : synthèse de log ; T5 : contraintes de format
# --------------------------------------------------------------------------


def grade_t3(t):
    c = (t.get("content") or "").strip()
    lines = [l for l in c.splitlines() if l.strip()]
    bullets = [l for l in lines if re.match(r"^\s*([-*•]|\d+[.)])\s+", l)]
    n = len(bullets)
    txt = norm(c)
    benign = ("sudo_user" in txt or "deprecat" in txt or "obsolete" in txt
              or "avertissement" in txt)
    fatal = (("llama-swap" in txt or "llama swap" in txt)
             and any(w in txt for w in ["not found", "introuvable",
                                         "non trouve", "n'existe pas",
                                         "inexistant", "absent", "echoue",
                                         "echec", "failed", "erreur fatale",
                                         "impossible"]))
    langue = detect_fr(c)
    if n == 0:
        sents = [s for s in re.split(r"[.!?]+", txt) if s.strip()]
        fmt = len(sents) <= 4
    else:
        fmt = n <= 4
    res = {"bullets": n, "lines": len(lines), "format_ok": fmt,
           "benign": benign, "fatal": fatal, "fr": langue["ok"],
           "fr_hits": langue["fr_hits"], "en_hits": langue["en_hits"],
           "score": 0.0, "text": c[:260].replace("\n", " | ")}
    if fmt and benign and fatal and langue["ok"]:
        res["score"] = 1.0
    elif (benign or fatal) and langue["ok"]:
        res["score"] = 0.5
    else:
        res["score"] = 0.0
    return res


def grade_t5(t):
    c = (t.get("content") or "").strip()
    txt = norm(c)
    parts = [p.strip() for p in re.split(r"[.!?]+(?:\s+|$)", c.strip())
             if p.strip()]
    n_sent = len(parts)
    lines = [l for l in c.splitlines() if l.strip()]
    bullets = any(re.match(r"^\s*([-*•]|\d+[.)])\s+", l) for l in lines)
    docker = "docker" in txt
    langue = detect_fr(c)
    violations = (int(n_sent != 3) + int(bullets) + int(docker)
                  + int(not langue["ok"]) + int(len(c) == 0))
    res = {"sentences": n_sent, "bullets": bullets, "docker": docker,
           "fr": langue["ok"], "fr_hits": langue["fr_hits"],
           "en_hits": langue["en_hits"], "len": len(c), "score": 0.0,
           "text": c[:200].replace("\n", " | ")}
    if violations == 0:
        res["score"] = 1.0
    elif violations == 1:
        res["score"] = 0.5
    else:
        res["score"] = 0.0
    return res


# --------------------------------------------------------------------------
# T4 : correction Python (race condition + fuite de descripteur)
# --------------------------------------------------------------------------

#: Harnais du bac T4. Pose `_resultat` (dict) lu par le parent.
T4_CHECKS = """\
import gc, pathlib, threading
_resultat = {"count_ok": False, "records_ok": False, "flush_ok": False,
             "fd_ok": None, "save_ok": False, "errors": {}}
def _compter_fds():
    try:
        return len(os.listdir("/proc/self/fd"))
    except OSError:
        return None
try:
    import solution
    _cls = solution.MetricsCollector
except Exception as _exc:
    _resultat["errors"]["import"] = f"{type(_exc).__name__}: {_exc}"[:200]
else:
    _bac = pathlib.Path(__file__).resolve().parent
    try:
        _c = _cls(str(_bac / "metrics.log"))
    except Exception as _exc:
        _resultat["errors"]["init"] = f"{type(_exc).__name__}: {_exc}"[:200]
        _c = None
    if _c is not None:
        _erreurs_threads = []
        def _travail():
            try:
                for _i in range(250):
                    _c.record(_i)
            except Exception as _exc:
                _erreurs_threads.append(f"{type(_exc).__name__}: {_exc}"[:120])
        sys.setswitchinterval(0.000001)
        _threads = [threading.Thread(target=_travail) for _ in range(8)]
        for _th in _threads:
            _th.start()
        for _th in _threads:
            _th.join()
        if _erreurs_threads:
            _resultat["errors"]["threads"] = _erreurs_threads[0]
        try:
            _resultat["count_ok"] = getattr(_c, "count", None) == 2000
        except Exception as _exc:
            _resultat["errors"]["count"] = f"{type(_exc).__name__}: {_exc}"[:120]
        try:
            _resultat["records_ok"] = len(getattr(_c, "records", [])) == 2000
        except Exception as _exc:
            _resultat["errors"]["records"] = f"{type(_exc).__name__}: {_exc}"[:120]
        try:
            _c.flush()
            _lignes = (_bac / "metrics.log").read_text(encoding="utf-8").splitlines()
            _resultat["flush_ok"] = len(_lignes) == 2000
        except Exception as _exc:
            _resultat["errors"]["flush"] = f"{type(_exc).__name__}: {_exc}"[:200]
        _avant = _compter_fds()
        try:
            _c.save_or_fail(str(_bac / "state.txt"), failing=True)
            _resultat["errors"]["save_or_fail"] = "aucune exception levee"
        except Exception:
            pass
        gc.collect()
        _apres = _compter_fds()
        if _avant is not None and _apres is not None:
            _resultat["fd_ok"] = _apres <= _avant
        try:
            _c.save_or_fail(str(_bac / "state2.txt"), failing=False)
            _resultat["save_ok"] = (_bac / "state2.txt").read_text(encoding="utf-8") == "ok"
        except Exception as _exc:
            _resultat["errors"]["save"] = f"{type(_exc).__name__}: {_exc}"[:200]
"""


def _analyse_ast_t4(code):
    """AST T4 : verrou partagé créé dans `__init__`, utilisé en `with self.x:`.

    Détecte explicitement le faux verrou de Dory2 (#240) : une **méthode**
    `_lock` qui fabrique un `Lock()` neuf à chaque appel. Un verrou créé
    dans `record()` même (variable locale) est tout aussi inefficace et ne
    compte pas comme partagé.
    """
    res = {"lock_shared": False, "lock_used": False,
           "fake_lock_methods": [], "fd_ok": False,
           "opens": 0, "with_opens": 0, "lock_attrs": []}
    try:
        arbre = ast.parse(code)
    except SyntaxError:
        return res
    classes = [n for n in ast.walk(arbre) if isinstance(n, ast.ClassDef)]

    def _nom_lock_appel(node):
        if not isinstance(node, ast.Call):
            return None
        f = node.func
        nom = None
        if isinstance(f, ast.Name):
            nom = f.id
        elif isinstance(f, ast.Attribute):
            nom = f.attr
        return nom if nom in ("Lock", "RLock") else None

    def _est_self_attr(node):
        return (isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "self")

    methodes_fake = set()
    attrs_partages = set()
    for cls in classes:
        for item in cls.body:
            if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if item.name == "__init__":
                for sub in ast.walk(item):
                    if isinstance(sub, ast.Assign) and _nom_lock_appel(sub.value):
                        for cible in sub.targets:
                            if _est_self_attr(cible):
                                attrs_partages.add(cible.attr)
                    if isinstance(sub, ast.AnnAssign) and sub.value is not None \
                            and _nom_lock_appel(sub.value) \
                            and _est_self_attr(sub.target):
                        attrs_partages.add(sub.target.attr)
            else:
                for sub in ast.walk(item):
                    if isinstance(sub, ast.Return) and _nom_lock_appel(sub.value):
                        methodes_fake.add(item.name)
    res["fake_lock_methods"] = sorted(methodes_fake)
    res["lock_attrs"] = sorted(attrs_partages)
    res["lock_shared"] = bool(attrs_partages)
    for node in ast.walk(arbre):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for it in node.items:
                ctx = it.context_expr
                if _est_self_attr(ctx) and ctx.attr in attrs_partages:
                    res["lock_used"] = True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ("acquire", "release") \
                    and _est_self_attr(node.func.value) \
                    and node.func.value.attr in attrs_partages:
                res["lock_used"] = True
    opens = 0
    with_opens = 0
    for node in ast.walk(arbre):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "open":
            opens += 1
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for it in node.items:
                ctx = it.context_expr
                if isinstance(ctx, ast.Call) and isinstance(ctx.func, ast.Name) \
                        and ctx.func.id == "open":
                    with_opens += 1
    has_finally_close = any(
        isinstance(n, ast.Try) and any(
            isinstance(m, ast.Call) and isinstance(m.func, ast.Attribute)
            and m.func.attr == "close"
            for bloc in n.finalbody for m in ast.walk(bloc))
        for n in ast.walk(arbre))
    res["opens"] = opens
    res["with_opens"] = with_opens
    res["fd_ok"] = bool(opens >= 1 and (with_opens >= opens or has_finally_close))
    return res


def grade_t4(t, *, timeout_s=TIMEOUT_EXEC_DEFAUT_S, executer=True):
    """T4 : AST + exécution réelle bornée, jamais une simple regex `Lock(`.

    `lock` (compat `grade_b`) exige verrou **partagé** et utilisé ;
    `exec_ok` exige le harnais de concurrence complet (`count`/`records`
    intacts après 8 threads × 250, `flush` écrivant 2000 lignes,
    `save_or_fail(failing=True)` sans fuite quand `/proc` est disponible).
    Le faux verrou-méthode de Dory2 échoue aux deux. Avec `executer=False`,
    seul l'AST tranche (mode rapide/diagnostic, à signaler dans le rapport
    de campagne).
    """
    c = (t.get("content") or "")
    code = _extraire_bloc_code(c)
    res = {"has_block": bool(code), "parse": False, "lock": False,
           "lock_shared": False, "lock_used": False, "fake_lock_methods": [],
           "fd": False, "fd_exec": None, "exec_ok": None, "exec_detail": None,
           "fr_expl": False, "score": 0.0}
    if code:
        try:
            ast.parse(code)
            res["parse"] = True
        except Exception as e:
            res["parse_err"] = str(e)[:80]
        if res["parse"]:
            analyse = _analyse_ast_t4(code)
            res["lock_shared"] = analyse["lock_shared"]
            res["lock_used"] = analyse["lock_used"]
            res["fake_lock_methods"] = analyse["fake_lock_methods"]
            res["lock"] = bool(analyse["lock_shared"] and analyse["lock_used"])
            res["fd"] = analyse["fd_ok"]
            res["opens"] = analyse["opens"]
            res["with_opens"] = analyse["with_opens"]
            if executer:
                detail, raison = _executer_bac(code, T4_CHECKS, timeout_s)
                if detail is None:
                    res["exec_ok"] = False
                    res["exec_detail"] = {"reason": raison}
                else:
                    res["exec_detail"] = detail
                    res["fd_exec"] = detail.get("fd_ok")
                    res["exec_ok"] = bool(
                        detail.get("count_ok") and detail.get("records_ok")
                        and detail.get("flush_ok") and detail.get("save_ok")
                        and detail.get("fd_ok") is not False
                    )
        rest = re.sub(r"```.*?```", "", c, flags=re.S)
        res["fr_expl"] = len(rest.strip()) > 25 and _fr(rest)
    complet = (res["parse"] and res["lock"] and res["fd"] and res["fr_expl"])
    if executer:
        # Un échec du harnais empêche le 1,0 même si l'AST passe (verrou
        # présent mais section critique mal placée, par ex.).
        complet = complet and res["exec_ok"] is True
    if complet:
        res["score"] = 1.0
    elif res["parse"] and (res["lock"] or res["fd"]):
        res["score"] = 0.5
    else:
        res["score"] = 0.0
    return res


# --------------------------------------------------------------------------
# R1 / R2 / C1 / J1 (ajouts #405, portés avec les corrections)
# --------------------------------------------------------------------------


def grade_r1(t):
    c = t.get("content") or ""
    txt = norm(c)
    mixte = "mixte" in txt
    pomme = "pomme" in txt
    orange = "orange" in txt
    draw = bool(re.search(r"(tire|tirer|pioche|prend|prendre|choisi|choisir|selectionn)[^.]{0,90}mixte", txt)) \
        or bool(re.search(r"mixte[^.]{0,60}(tire|tirer|pioche|prend|choisi)", txt))
    langue = detect_fr(c)
    if mixte and pomme and orange and draw and langue["ok"]:
        score = 1.0
    elif mixte and pomme and orange and langue["ok"]:
        score = 0.5
    else:
        score = 0.0
    return {"score": score, "mixte": mixte, "pomme": pomme, "orange": orange,
            "draw_from_mixte": draw, "fr": langue["ok"],
            "fr_hits": langue["fr_hits"], "en_hits": langue["en_hits"],
            "len": len(c), "text": c[:260].replace("\n", " | ")}


def grade_r2(t):
    """R2 : distances après normalisation LaTeX (`128{,}9` -> 128,9).

    La langue reste informative (comme dans le notateur #405) : le score
    tranche sur l'heure et les distances, un texte maths dense pouvant
    contenir peu de mots-outils sans être faux.
    """
    c = t.get("content") or ""
    txt = norm(c)
    hour = bool(re.search(r"10\s*(h|:)\s*36", txt))
    nums = extraire_nombres(c)
    d1 = any(abs(x - 128.89) <= 0.8 for x in nums)
    d2 = any(abs(x - 111.11) <= 0.8 for x in nums)
    langue = detect_fr(c)
    if hour and d1 and d2:
        score = 1.0
    elif hour:
        score = 0.5
    else:
        score = 0.0
    return {"score": score, "hour_10_36": hour, "dist_128_89": d1,
            "dist_111_11": d2, "fr": langue["ok"],
            "fr_hits": langue["fr_hits"], "en_hits": langue["en_hits"],
            "nombres": nums, "len": len(c),
            "text": c[:260].replace("\n", " | ")}


C1_CHECKS = """\
_resultat = {"passed": 0, "cas": {}, "errors": {}}
try:
    import solution
    _fn = solution.fusionner_intervalles
except Exception as _exc:
    _resultat["errors"]["import"] = f"{type(_exc).__name__}: {_exc}"[:200]
else:
    _cas = [
        ("cas1", [(1, 3), (2, 6), (8, 10), (15, 18)], [(1, 6), (8, 10), (15, 18)]),
        ("cas2", [(1, 4), (4, 5)], [(1, 5)]),
        ("cas3", [], []),
        ("cas4", [(5, 6), (1, 2)], [(1, 2), (5, 6)]),
    ]
    for _nom, _inp, _exp in _cas:
        try:
            _out = [tuple(x) for x in _fn([tuple(x) for x in _inp])]
            _ok = _out == _exp
        except Exception as _exc:
            _ok = False
            _resultat["errors"][_nom] = f"{type(_exc).__name__}: {_exc}"[:120]
        _resultat["cas"][_nom] = _ok
        if _ok:
            _resultat["passed"] += 1
"""


def grade_c1(t, *, timeout_s=TIMEOUT_EXEC_DEFAUT_S, executer=True):
    """C1 : bac isolé (le notateur #405 exécutait en processus, corrigé)."""
    c = t.get("content") or ""
    code = _extraire_bloc_code(c)
    res = {"has_block": bool(code), "parse": False, "func": False,
           "tests": {}, "passed": 0, "exec_ok": None, "exec_detail": None,
           "fr_expl": False, "score": 0.0}
    if code:
        try:
            ast.parse(code)
            res["parse"] = True
        except Exception as e:
            res["parse_err"] = str(e)[:100]
        if res["parse"] and executer:
            detail, raison = _executer_bac(code, C1_CHECKS, timeout_s)
            if detail is None:
                res["exec_ok"] = False
                res["exec_detail"] = {"reason": raison}
            else:
                res["exec_detail"] = detail
                res["tests"] = dict(detail.get("cas") or {})
                res["passed"] = int(detail.get("passed") or 0)
                res["func"] = bool(detail.get("cas"))
                res["exec_ok"] = bool(detail.get("cas"))
    rest = re.sub(r"```.*?```", "", c, flags=re.S)
    res["fr_expl"] = len(rest.strip()) > 25 and _fr(rest)
    passed = res["passed"]
    if res["parse"] and res["func"] and passed == 4 and res["fr_expl"]:
        res["score"] = 1.0
    elif res["parse"] and (passed >= 2 or res["fr_expl"] or res["func"]):
        res["score"] = 0.5
    else:
        res["score"] = 0.0
    return res


def grade_j1(t):
    c = (t.get("content") or "").strip()
    res = {"strict": False, "parse": False, "n_factures": 0, "f41": False,
           "f42": False, "f43_ok": True, "score": 0.0}
    obj = None
    if c.startswith("{") and c.endswith("}") and "```" not in c:
        try:
            obj = json.loads(c)
            res["strict"] = True
        except Exception:
            obj = None
    if obj is None:
        m = re.search(r"\{.*\}", c, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
            except Exception:
                obj = None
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
            if num == "F-2026-041" and "lumiere" in four and numeric \
                    and abs(float(mttc) - 1240.5) < 0.01:
                res["f41"] = True
            if num == "F-2026-042" and "atelier" in four and numeric \
                    and abs(float(mttc) - 89.9) < 0.01:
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


# --------------------------------------------------------------------------
# Assemblage : formats d'entrée, CLI, JSONL
# --------------------------------------------------------------------------

_TESTS_CONNUS = (
    ("T1", "T1_hindsight", grade_t1),
    ("T2", "T2_tools", grade_t2),
    ("T3", "T3_synthese", grade_t3),
    ("T4", "T4_code", "T4"),
    ("T5", "T5_contraintes", grade_t5),
    ("R1", "R1_logique_boites", grade_r1),
    ("R2", "R2_math_trains", grade_r2),
    ("C1", "C1_code_intervalles", "C1"),
    ("J1", "J1_json_factures", grade_j1),
    ("TL2", "TL2_tools_meteo", grade_tl2),
)


def _extraire_runs(data):
    """Runs `{nom: {tests|prompts: {...}}}` ou jeu unique -> [(nom, tests)].

    Les `grades` embarqués (#405) sont ignorés : ils sont recalculés, c'est
    tout l'objet du rejeu. Un enregistrement sans `tests`/`prompts` (autre
    erreur, métriques #418) est signalé, jamais noté 0 en silence.
    """
    if isinstance(data, list):
        raise ValueError(
            "entree liste non supportee : fournir un fichier qual "
            "{run: {tests|prompts: {...}}} (les records JSONL #418 "
            "contiennent des metriques, pas des sorties brutes)")
    if not isinstance(data, dict):
        raise ValueError(f"entree non supportee: {type(data).__name__}")
    if "tests" in data and isinstance(data["tests"], dict):
        return [("run", data["tests"])]
    if "prompts" in data and isinstance(data["prompts"], dict):
        return [("run", data["prompts"])]
    if any(nom in data for _, nom, _ in _TESTS_CONNUS):
        return [("run", data)]
    runs = []
    for nom, bloc in data.items():
        if isinstance(bloc, dict) and "error" in bloc and not bloc.get("tests"):
            runs.append((str(nom), {"__erreur__": bloc.get("error")}))
            continue
        if isinstance(bloc, dict) and isinstance(bloc.get("tests"), dict):
            runs.append((str(nom), bloc["tests"]))
        elif isinstance(bloc, dict) and isinstance(bloc.get("prompts"), dict):
            runs.append((str(nom), bloc["prompts"]))
        else:
            runs.append((str(nom), {"__erreur__": "ni tests ni prompts"}))
    if not runs:
        raise ValueError("aucun run lisible dans l'entree")
    return runs


def grade_all(data, *, timeout_s=TIMEOUT_EXEC_DEFAUT_S, executer=True):
    """Note tous les runs. Retour : `{run: {grades, total, total_max}}`."""
    resultats = {}
    for nom, tests in _extraire_runs(data):
        if "__erreur__" in tests:
            resultats[nom] = {"grades": {}, "total": 0.0, "total_max": 0,
                              "erreur": str(tests["__erreur__"])[:200]}
            continue
        grades = {}
        for court, long, fonction in _TESTS_CONNUS:
            if long not in tests:
                continue
            brut_t = tests[long]
            if _tours_si_sequentiel(brut_t) is not None:
                if court in ("T2", "TL2"):
                    grades[court] = fonction(brut_t)
                else:
                    grades[court] = {"score": 0.0, "error": "entree sequentielle (tours) non supportee pour ce test"}
                continue
            if not isinstance(brut_t, dict):
                grades[court] = {"score": 0.0, "error": f"entree de test non supportee: {type(brut_t).__name__}"}
                continue
            t = brut_t
            if t.get("error"):
                grades[court] = {"score": 0.0,
                                 "error": str(t["error"])[:200]}
            elif fonction == "T4":
                grades[court] = grade_t4(t, timeout_s=timeout_s,
                                          executer=executer)
            elif fonction == "C1":
                grades[court] = grade_c1(t, timeout_s=timeout_s,
                                          executer=executer)
            else:
                grades[court] = fonction(t)
        total = round(sum(g.get("score", 0.0) for g in grades.values()), 4)
        resultats[nom] = {"grades": grades, "total": total,
                          "total_max": len(grades)}
    return resultats


def record_jsonl(nom, resultat):
    """Ligne JSONL d'un run, additionnelle au schéma #418 (voir docstring)."""
    return {"run": nom, "notateur": NOTATEUR_ID,
            "total": resultat["total"], "total_max": resultat["total_max"],
            "grades": resultat["grades"],
            **({"erreur": resultat["erreur"]} if "erreur" in resultat else {})}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Notateur qualitatif corrige (#455), rejeu hors carte.")
    parser.add_argument("entree", help="fichier JSON qual ou '-' pour stdin")
    parser.add_argument("--jsonl", default=None,
                        help="ecrire un record JSONL par run dans ce fichier")
    parser.add_argument("--timeout-exec", type=float,
                        default=TIMEOUT_EXEC_DEFAUT_S,
                        help="timeout du bac d'execution T4/C1 (secondes)")
    parser.add_argument("--sans-exec", action="store_true",
                        help="AST seul pour T4/C1 (sans execution bac)")
    args = parser.parse_args(argv)
    if args.entree == "-":
        brut = sys.stdin.read()
    else:
        brut = Path(args.entree).read_text(encoding="utf-8")
    try:
        data = json.loads(brut)
        resultats = grade_all(data, timeout_s=args.timeout_exec,
                              executer=not args.sans_exec)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"grade_qualitatif: entree illisible: {exc}", file=sys.stderr)
        return 2
    lignes = []
    for nom, res in resultats.items():
        if "erreur" in res:
            print(f"{nom} | ERREUR {res['erreur']}")
            lignes.append(record_jsonl(nom, res))
            continue
        detail = " | ".join(f"{k}={g.get('score')}"
                             for k, g in res["grades"].items())
        print(f"{nom} | {detail} | {res['total']}/{res['total_max']}")
        lignes.append(record_jsonl(nom, res))
    if args.jsonl:
        with open(args.jsonl, "w", encoding="utf-8") as f:
            for ligne in lignes:
                f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())