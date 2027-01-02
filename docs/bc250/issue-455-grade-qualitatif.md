# #455 — Fiabilisation de la grille qualitative (`grade_b.py` / T2) et convergence #417/#418

**Statut : livré hors carte, aucun run GPU.** Le notateur `grade_b.py`
(campagnes #217/#240/#372/#405) n'a jamais été versionné dans ce dépôt et
ses défauts documentés ont été recopiés d'une campagne à l'autre (audit
Gemini Neon 02/01/2027, finding F5, ticket 3). Ce ticket versionne un
notateur corrigé, `scripts/grade_qualitatif.py` (stdlib uniquement),
rejoue les sorties réelles existantes et tranche le cas T2
(tool-calling).

## 1. Méthode d'audit

- Relu : ticket #455, audit F5, `docs/bc250/issue-240-dory2.md` §4,
  `issue-372-qwen4-reap-bench.md` §7, `issue-405-inkling-thinkingless.md`
  §3/§9, `issue-417-agent-code-bench.md`, `issue-418-bench-candidat.md`.
- Récupéré en **lecture seule** sur la carte (SSH `scp`, aucune écriture,
  aucun `/admin/wake`) : `grade_b.py` et `bench_loyal.py` de
  `/var/tmp/bench-loyal-217/`, les JSON qual de
  `/var/tmp/bc250-opt-audit/issue-372/qual/` et `issue-405/qual/`, les
  harnais `bench_qual.py` (#372) et `battery405.py` (#405). Copies sous
  `tests/fixtures/qual455/raw/` (provenance dans le `README.md` du dossier).
- Rejoué l'ancien et le nouveau notateur sur ces fichiers bruts ;
  attendus indépendants = totaux publiés de #372 et totaux « ajustés après
  revue manuelle » de #405 §9, jamais la sortie de `grade_b.py`.

## 2. Constat T2 — c'est le prompt, pas le template

Prompt historique exact (`bench_loyal.py`, repris par `battery405.py`),
`tool_choice: "auto"`, un seul tour :

> « Utilise exactement deux appels d'outils : read_file pour le fichier,
> **puis** run_command pour la commande. »

Au sens API, deux `tool_calls` dans un même message assistant sont des
appels **parallèles** ; « puis » se lit **séquentiel**. Le contrat exige
donc implicitement du parallèle sans le dire. Preuves dans les
raisonnements bruts de #405 :

- TL2 base-high : « We can call both in parallel? They said get_weather
  then get_time, sequential… » → n'émet que `get_weather`.
- T2 base-normal : « They said "puis" (then), implying sequential… do
  read_file first, then run_command after » → 1 appel.
- TL2 base-normal, T2/TL2 think-* : même délibération, même arrêt au
  premier appel.
- Seul base-high T2 tranche le parallèle (« These are dependent? Not
  really… I'll make the two calls ») → 2 appels corrects, 1,0.

Le template Jinja et le serveur sont **innocentés** : `finish_reason=
tool_calls` partout, arguments JSON valides, et base-high prouve que le
même template sait émettre deux appels structurés dans un tour. Bilan :
T2 réussit **1 fois sur 14 runs** (#217 ×1, #240 ×6, #372 ×3, #405 ×4),
TL2 **0/4**. Cause principale : contrat ambigu ; secondaire : tendance
des modèles à attendre le résultat du premier outil (comportement
séquentiel appris). `grade_b` n'est pas la cause du 0,25 — il applique le
contrat parallèle ; son défaut est de ne pas évaluer `ok1`/`ok2` à n=1.

Correctif harnais (constantes du nouveau script, à choisir, jamais
mélangées) : `T2_USER_PARALLELE` / `TL2_USER_PARALLELE` (« dans un seul
et même message, exactement deux appels parallèles et indépendants »)
pour le mode un-tour, ou `T2_USER_SEQUENTIEL` / `TL2_USER_SEQUENTIEL`
(un appel à la fois, résultat injecté entre les tours — aligné sur
`bench_modele.py` #418 et le profil agent-code #417 multi-tour, chemin
recommandé). Le notateur accepte les deux modes (`grade_t2`,
`grade_t2_sequentiel` ; un parallèle réussi dans un harnais séquentiel
vaut 1,0, mode signalé).

## 3. Corrections du notateur (`scripts/grade_qualitatif.py`)

- **T3/T5, explications** : `detect_fr` compte les **occurrences** d'un
  lexique FR élargi, les compare au lexique EN et bonifie les mots
  accentués (cas court sans mot EN accepté). L'ancien critère (≥4
  mots-outils *distincts* d'une courte liste) rejetait des puces
  nominales correctes (#240 BF16, #405 base-high/think-normal). Le texte
  anglais REAP (#372) reste rejeté — aucun faux positif.
- **T4** : analyse AST (le verrou doit être une instance partagée créée
  dans `__init__` et utilisée par `with self.x:` ou `acquire/release` ;
  un verrou créé par méthode ou en variable locale est rejeté) **plus
  exécution réelle** en bac temporaire isolé (patron #417 : nom de
  résultat aléatoire, `python -I`, timeout) — 8 threads × 250 `record()`,
  `flush` écrivant 2000 lignes, fuite de descripteur. Le faux verrou
  Dory2 k=1 (`def _lock(self): return Lock()`) échoue aux deux
  (`TypeError: 'method' object does not support the context manager
  protocol` à l'exécution). L'ancien regex `Lock(` + `with …lock`
  donnait 1,0 à ce code.
- **R2** : normalisation LaTeX (`128{,}9` → `128,9`, `\,`, `$…$`, espaces
  insécables) avant extraction des nombres. L'ancien regex lisait `128`
  et `9` séparés (0,5/1,0 à tort sur base-high #405).
- **T2/TL2** : chaque appel attendu validé indépendamment du nombre
  émis ; formes OpenAI/plates/arguments déjà parsés ; échelle historique
  conservée (2 corrects sans texte = 1,0 ; 1 émis au nom attendu = 0,25,
  l'écart d'arguments se lit dans `ok1`/`ok2` — ex. la typo de chemin
  REAP Q4_K_M `/etc/bc250/um-size`).
- **C1** : exécution en bac isolé comme #417 (le notateur #405 exécutait
  en processus).
- T1 : logique inchangée (elle n'était pas en cause).

## 4. Rejeu avant/après (sorties réelles)

| Campagne | Ancien | Nouveau |
|---|---|---|
| #372 `qwen4-iq1s` (prod) | 4,25/5 | **4,25/5** |
| #372 REAP IQ4_XS / Q4_K_M | 1,25/5 chacun | **1,25/5** |
| #217 loyal-6gb | 4,25/5 | **4,25/5** |
| #405 base-high | 6,75/10 auto (revue §9 : 8,25) | **8,25/10** |
| #405 base-normal | 8,5/10 | **8,5/10** |
| #405 think-high / think-normal | 7,5/10 / 6,5/10 auto (revue : 7,5/7,5) | **7,5/10 / 7,5/10** |

Le nouveau notateur reproduit les totaux ajustés après revue manuelle de
#405 sans régresser #372/#217. Note de rejeu Windows : l'ancien
`grade_b.py` doit être lancé avec `python -X utf8` (il lit en encodage
locale, mojibake sur les accents → modalité Léa manquée) ; le nouveau
script lit explicitement en UTF-8.

## 5. Compatibilité

Entrées acceptées : `{run: {tests: {...}}}` (#217/#372),
`{run: {prompts: {...}}}` (#405, grades embarqués ignorés et recalculés),
jeu unique `{tests: {...}}` ou `{T1_hindsight: {...}, ...}`. Les clés de
sortie historiques (`score`, `fr`, `ok1`, `ok2`…) sont conservées ; les
ajouts (`fr_hits`, `lock_shared`, `fake_lock_methods`, `exec_ok`,
`exec_detail`, `mode`, `nombres`…) sont explicites. Sortie JSONL : un
record par run (`run`, `notateur: grade_qualitatif/1`, `total`,
`total_max`, `grades`), **additif** au schéma #418 — le record
`bench_candidat.py` est inchangé et peut recevoir le record qualitatif
tel quel.

## 6. Limites

- **Aucun run GPU** : le prompt T2 corrigé n'a pas été re-mesuré sur
  carte ; le mode séquentiel est validé sur fixtures synthétiques.
- **Sorties #240 non récupérées** : `/var/tmp/bench-dory2/` n'existe plus
  sur la carte. Les cas Dory2 des tests (faux verrou, puces T3) sont des
  **reconstructions libellées** depuis `issue-240-dory2.md` §4.3.
- Sous Windows, `fd_exec` vaut `null` (pas de `/proc/self/fd`) : la fuite
  de descripteur est alors tranchée par AST seul ; sur la carte (Linux)
  le comptage FD du bac s'active.
- Le bac T4 suppose l'API du prompt historique (`MetricsCollector`,
  `record`/`flush`/`save_or_fail`, attributs `count`/`records`) ; un
  candidat renommant l'API échoue avec la raison dans `exec_detail`.

## 7. Fichiers

| Fichier | Rôle |
|---|---|
| `scripts/grade_qualitatif.py` | notateur corrigé (CLI + bibliothèque) |
| `tests/test_grade_qualitatif.py` | 46 tests (rejeux réels + cas reconstruits #240 + revue appariée) |
| `tests/fixtures/qual455/raw/` | artefacts carte copiés en lecture seule (provenance : `README.md` du dossier) |
| `docs/bc250/issue-455-grade-qualitatif.md` | ce rapport |
| `docs/bc250/issue-418-bench-candidat.md` | addendum convergence #455 |

Suite complète : `python -m pytest -q tests` → 606 passed (560 + 46).
Revue appariée #455 corrigée : dispatcher séquentiel `grade_all`/CLI
(entrées `{"tours": [...]}` ou listes de tours vers
`grade_t2_sequentiel`/`grade_tl2_sequentiel`, erreur explicite hors
T2/TL2), `ast.AnnAssign` reconnu dans l'analyse T4, score du parallèle
dès le tour 1 repris de `grade_tool_pair` (texte au tour 1 = 0,75),
records d'erreur émis dans le JSONL.