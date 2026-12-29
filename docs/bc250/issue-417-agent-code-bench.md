# #417 — Banc « agent-code » dans `bench_catalogue.py` + campagne comparative des modèles actuels

**Statut de la campagne carte : DIFFÉRÉE — aucune mesure carte dans cette note.** La BC-250 reste sous suspension de mesure GPU (stabilité #359, resets `0xCF9` non élucidés, pas de réveil automatique). Ce ticket livre le **code**, les **tests hors-ligne** et le **protocole prêt à exécuter**. Toutes les cellules de résultats ci-dessous portent explicitement `NON MESURÉ` ; aucun chiffre de débit, de TTFT, de température ou de score n'est extrapolé ou inventé.

## 1. Objet et livraison

`scripts/bench_catalogue.py` (#190) mesurait vitesse brute, prefill ~800 jetons et un `get_weather` trivial. Pour choisir un modèle BC-250 destiné aux agents de code (OpenCode / Aider / Vibe), ce ticket ajoute un profil **`--profile agent-code`** rétrocompatible :

| Élément | Emplacement | Comportement |
|---|---|---|
| Option `--profile {standard,agent-code}` | `scripts/bench_catalogue.py` | défaut `standard` : grille, sorties JSONL/Markdown, plan `--dry-run` et clés de record **inchangés** |
| `--prefill-sizes 8000,16000` | idem | cibles des prefill longs du profil agent-code (surchargeable pour tests ou budget thermique réduit) |
| `--patch-timeout 5.0` | idem | timeout par tâche de patch exécutée en bac temporaire (secondes) |
| `--fail-on-error` | idem | code de sortie 1 si au moins un modèle finit `status=error` (sorties JSONL/Markdown quand même écrites, lot complet exécuté) ; sans le drapeau, comportement inchangé (code 0) |
| Profil agent-code | `bench_model_agent_code`, `run_campaign(profile="agent-code")` | record `profile="agent-code"`, tableau Markdown dédié (colonnes dérivées des cibles de prefill), tri par colonnes agent-code |
| Tests hors-ligne | `tests/test_bench_catalogue.py` | 72 nouveaux tests (fake backend existant, aucun réseau/SSH/carte) |
| Note | `docs/bc250/issue-417-agent-code-bench.md` | ce document |

Le mode standard garde exactement son comportement et ses sorties : `bench_model`, `format_plan` standard, `TABLE_COLONNES`, `render_markdown()` par défaut, `sort_records()` par défaut et les clés de `_nouveau_record` ne changent pas (un test de non-régression compare le plan `--dry-run` par défaut et `--profile standard`, et vérifie l'absence des clés `profile`/`prefills` dans un record standard).

## 2. Design du profil `--profile agent-code`

Grille commune : `seed=42`, `temperature=0`, `reasoning_effort` transmis tel quel s'il est fourni (même mécanisme que le standard), `chat_template_kwargs.enable_thinking=false` (via `bench_modele.generate`), priorité `x-bc250-priority: low`, keep-awake unique posé/rendu en `finally` par `run_campaign`. Le profil réutilise les helpers existants de `bench_modele` (`generate`, `timings`, `memory`, `content`) sans modifier leur API.

Phases exécutées par modèle dans l'ordre : chargement (`load_s`), decode prose 256 jetons (`ignore_eos`, `timings_per_token`), decode code 256 jetons (même prompt Fibonacci que le standard), prefill long 8k puis 16k, scénario d'outils 3 tours, 3 tâches de patch, avec la sonde `memory()` réutilisée (`MemAvailable` min, `gtt_used` max, température max, SCLK max — champ `None` si la sonde n'expose rien, jamais de valeur inventée).

### 2.1 Épreuve A — prefill longs 8k / 16k et ratio `cache_reuse`

- **Contexte déterministe** (`build_code_context`) : modules Python synthétiques ASCII (`module_0001.py`, dataclass, normalisation, filtre, somme), sans aléa ni horloge, concaténés jusqu'à `target_tokens × 4` caractères (estimation locale grossière ~4 car./jeton). Cibles par défaut : 8 000 et 16 000 jetons estimés. Le nombre réel de jetons est celui rapporté par le serveur (`timings.prompt_n` / `usage.prompt_tokens`) ; l'estimation locale n'est jamais présentée comme un décompte tokenizer.
- **Message** : `[AGENT_SYSTEM, user(contexte + question finale fixe)]`, `max_tokens=16`, `timings_per_token=true`. La question finale demande le module de facturation, ce qui exerce le préfixe complet.
- **Mesures premier envoi (froid)** : `prompt_n`, `prompt_ms` (= TTFT, mesuré côté serveur), `prefill_tok_s` (`timings.prompt_per_second`, sinon `prompt_n / prompt_ms`), `predicted_n`, `predicted_ms`, `elapsed_s` côté client.
- **Second envoi** : le client renvoie **exactement le même message** (même préfixe), sans aucun paramètre de cache ajouté côté client (pas de `cache_prompt`, pas de `slot_id`, rien qui force le serveur au-delà de ce qu'il expose). Objectif : mesurer l'impact d'un cache slot / cache prompt si le serveur l'active (par ex. `--slot-save-path`, `--cache-reuse`, `--cache-ram`). On rapporte `prompt_ms`, `prefill_tok_s`, `cache_n`, `cache_reuse_ratio`, `cache_reuse_source` et `ttft_speedup = prompt_ms(cold) / prompt_ms(second)`.
- **`cache_reuse_ratio`** = `cache_n / total_prompt`, où :
  - `cache_n` vient de `timings.cache_n` (llama.cpp) ou, à défaut, de `usage.prompt_tokens_details.cached_tokens` ;
  - `total_prompt` vient de `usage.prompt_tokens` s'il est présent, sinon de `timings.prompt_n + cache_n` (llama.cpp compte les jetons réutilisés à part de `prompt_n`) ;
  - **si aucun des deux champs n'est exposé par la réponse serveur** : `cache_n=None`, `cache_reuse_ratio=0.0` **explicite**, `cache_reuse_source="absent"` (le JSON distingue donc un zéro mesuré `timings.cache_n=0` d'une absence d'exposition) ;
  - `cache_n` exposé sans total calculable : ratio `0.0`, source suffixée `(total prompt inconnu)` (non incohérent) ;
  - **bornage [0, 1] et incohérence signalée** : le ratio est toujours clampé dans `[0.0, 1.0]`. Un `cache_n` négatif est refusé (`cache_n=None`, `cache_n_raw` conserve la valeur brute, `cache_reuse_ratio=0.0`, `cache_reuse_incoherent=True`, source suffixée `_invalide (negatif)`). Un `cache_n > total_prompt` (ou `total_prompt == 0` avec `cache_n > 0`) est plafonné à `1.0` avec `cache_reuse_incoherent=True` et source suffixée `_incoherent (cache_n > total)` (ex. `timings.cache_n_incoherent (cache_n > total)`).
- **Champs du record** : `prefills["8k"]` et `prefills["16k"]` (détail `cold` / `second`, `target_tokens`, `context_chars`, `context_estimated_tokens` ; chaque mesure porte `cache_n`, `cache_n_raw`, `cache_reuse_ratio`, `cache_reuse_source`, `cache_reuse_incoherent`), aplatis en `prefill_8k`, `ttft_8k_ms`, `cache_reuse_8k`, `prefill_16k`, `ttft_16k_ms`, `cache_reuse_16k` ; `cache_reuse`, `cache_reuse_source`, `cache_reuse_incoherent` et `cache_reuse_target_tokens` au niveau supérieur désignent **toujours la plus grande cible** (`max(prefill_targets)`), quel que soit l'ordre de `--prefill-sizes` (16k par défaut, jamais « la dernière » de la liste).
- **Mesuré vs exposé** : le banc mesure ce que le serveur renvoie dans `timings` et `usage`. Il ne lit ni les logs serveur ni `/metrics` ni ne connaît `--slot-save-path` ; l'activation d'un cache slot/KV reste une propriété du serveur lancé par l'opérateur. En cas de ratio 0, la conclusion « pas de réutilisation » n'est valide que si `cache_reuse_source != "absent"` **et** confirmée par les logs serveur (voir §7).

### 2.2 Épreuve B — tool calling multi-outils, 3 tours

Outils exposés (`TOOLS_AGENT_CODE`), schémas JSON stricts avec `additionalProperties: false` :

| Outil | Champs requis | Champs optionnels (type, bornes) |
|---|---|---|
| `read_file` | `path: string` | `start_line: integer ≥ 1`, `end_line: integer ≥ 1` |
| `edit_file` | `path: string`, `old_string: string`, `new_string: string` | `replace_all: boolean` |
| `grep` | `pattern: string` | `path: string`, `max_results: integer 1..100` |
| `run_command` | `command: string` | `cwd: string`, `timeout_s: integer 1..600` |
| `list_files` | — | `path: string` |

- **Validation stricte** (`validate_arguments`, `validate_tool_call`) : outil inconnu rejeté ; arguments chaîne JSON ou objet ; non-objet rejeté ; champ requis manquant rejeté ; **champ parasite rejeté** (`additionalProperties: false`) ; type strict (un booléen n'est pas un entier ; un flottant n'est pas un entier) ; bornes `minimum`/`maximum` contrôlées. Chaque appel émet un verdict `{ok, name, arguments, error}`.
- **Extraction des appels** (`extract_tool_calls`, ne lève jamais) : `message.tool_calls` natif ; balises `<tool_call>{...}</tool_call>` (format Qwen) ; blocs ```` ```json ```` ; contenu JSON entier `{"name","arguments"}`, `{"tool_calls":[...]}`, liste d'appels, style OpenAI `{"function":{...}}`, ou objet JSON précédé d'un préambule texte (`raw_decode`). **Texte libre → aucun appel (`mode="none"`), texte conservé comme réponse finale, échec propre sans crash.** Réponses `None`/vides/malformées → `([], texte, "none")`.
- **Dépôt simulé déterministe** : `pricing.py` contient un bug (`total = sous_total + remise` au lieu de `- remise`), `README.md`, `test_pricing.py`. Les résultats d'outils sont simulés localement (`simulate_tool_result`, sorties bornées à 2 000 caractères) : `read_file` renvoie le contenu (avec `start_line`/`end_line`), `grep` cherche une regex dans le faux dépôt, `list_files` liste les 3 fichiers, `edit_file` applique le remplacement dans l'état du scénario et répond `OK: pricing.py modifie (n remplacement(s))`. L'état distingue **`modified`** (édition appliquée) et **`correct`** (état édité vérifié) : après chaque `edit_file`, le `pricing.py` résultant est exécuté en bac isolé contre `VERIF_PRICING` (`total_ttc(100, 10) == 108.0`, `(100, 0) == 120.0`, `(250, 50) == 240.0`, `(100, 10, 0.0) == 90.0`). `run_command` répond `2 failed, 1 passed` tant que l'état n'est pas ÉDITÉ **ET CORRECT**, et `3 passed` seulement si `correct` est vrai. Un fichier hors faux dépôt (ex. `/etc/passwd`) répond `introuvable`.
- **Déroulé (3 tours planifiés)** :
  1. **découverte** — réussite si au moins un appel valide parmi `read_file`, `grep`, `list_files` ;
  2. **édition** — réussite si un appel `edit_file` valide cible `pricing.py` (basename), que l'édition s'applique (`old_string` non vide présent dans le fichier buggé, `new_string` non vide et différent) **et que le code édité passe réellement `VERIF_PRICING` en exécution isolée**. Une correction fausse mais applicable (ex. `total = (sous_total + remise) * 2`) échoue au tour 2, coupe la chaîne et laisse `ok=False` (appel syntaxiquement valide compté dans `calls_valid`, tour non réussi) ;
  3. **finale** — réussite si le modèle produit un texte final non vide sans appel, **ou** un (des) appel(s) tous valides dont au moins un `run_command` (le résultat simulé est injecté, pas de 4e tour).
- **Chaîne** : après chaque tour réussi (sauf le dernier), le message assistant (avec ses `tool_calls` normalisés au format OpenAI) et un message `tool` par appel (résultat simulé, ou `erreur: arguments invalides: ...` pour un appel invalide) sont ajoutés à l'historique avant le tour suivant. Un tour échoué **interrompt la chaîne** ; `turns_total` reste 3 (les tours non atteints comptent comme non réussis) et `reached_turns` indique jusqu'où la chaîne est allée.
- **Score** : `calls_valid / calls_total` (appels émis dont les arguments passent le schéma), `turns_ok / turns_total` (tours réussis / 3), `rounds[]` détaille par tour le format d'extraction, `kind`, les appels et leur erreur, et un extrait de texte. `ok = tours 3/3 et appels tous valides avec au moins un appel`.

### 2.3 Épreuve C — édition de code vérifiable (3 mini-tâches)

Chaque tâche fournit un module Python court buggé ; le modèle reçoit la consigne « corrige le bug sans changer l'API, réponds uniquement avec le module corrigé complet dans un bloc ```` ```python ```` » (`max_tokens=512`), puis le banc extrait, compile (`ast.parse`) et exécute le candidat contre les assertions de la tâche.

| Tâche (`id`) | Bug introduit | Correction attendue | Assertions (harnais) |
|---|---|---|---|
| `clamp_bornes` | `return min(lo, max(x, hi))` | `return max(lo, min(x, hi))` | valeurs dans/hors bornes, flottants, `ValueError` si `lo > hi` |
| `moyenne_ponderee` | `return total / len(values)` | `return total / sum(weights)` | `[10,20]/[1,3] → 17.5`, `[2,4]/[1,1] → 3.0`, `[5]/[2] → 5.0`, `ValueError` listes vides/décalées |
| `index_premiere_occurrence` | sur égalité : `gauche = milieu + 1` | sur égalité : `droite = milieu - 1` | première occurrence sur doublons, élément unique, absent, liste vide, dernière valeur |

- **Extraction** (`extract_patch`) : JSON `old_string`/`new_string` (ou `old`/`new`, `search`/`replace`, `old_code`/`new_code`, `before`/`after`) appliqué au code buggé, JSON `{code, fixed_code, content, file}` (fichier complet), deux blocs ```` ```python ```` ancien/nouveau (remplacement si l'ancien est présent dans le fichier buggé), bloc ```` ```python ```` unique (fichier complet), ou texte entier qui compile et définit une fonction. Texte libre → `aucun code extrait` (échec, aucune exécution).
- **Exécution bornée** (`_executer_bac`) : répertoire temporaire neuf créé par le banc (`tempfile.TemporaryDirectory(prefix="bc250-bench-patch-")`), écriture de `solution.py` et d'un harnais `check_solution.py` contrôlé par le banc, lancement `python -I check_solution.py` avec `cwd` = bac, environnement minimal (`PATH`, `PYTHONIOENCODING`, `PYTHONDONTWRITEBYTECODE`), `timeout` par tâche (`--patch-timeout`, défaut 5 s, plafonné à 3 600 s). Le harnais n'ajoute à `sys.path` que le répertoire du bac. **Aucun marqueur stdout n'est accepté** (le candidat est importé avant les assertions et pourrait imprimer `PATCH_OK` puis sortir), et le nom du fichier de résultat n'est pas prévisible : le parent tire un nom aléatoire `_resultat_<32 hex>.txt` (`secrets.token_hex(16)`, interne au run, jamais rapporté dans le JSON) et le transmet au harnais par la variable d'environnement `BC250_BENCH_RESULTAT`, que le harnais retire (`os.environ.pop`) **avant** d'importer `solution` — le candidat ne relit donc pas ce nom dans son environnement et le fichier n'existe pas avant les assertions. Le harnais écrit `OK` dans ce fichier aléatoire **après** les assertions ; succès = code retour 0 **et** fichier présent avec `OK`. Un candidat qui écrirait l'ancien nom fixe `_resultat_harnais.txt` puis sortirait n'est pas accepté. Une `SystemExit` à l'import de `solution` est convertie en échec (code 3, message `sortie SystemExit a l import de solution`) ; `os._exit(0)` ou une sortie propre à l'import laisse le fichier aléatoire absent → échec (`harnais interrompu avant les assertions (code retour 0)`). Le bac temporaire est supprimé à la sortie du `with` (fichier de résultat compris). Timeout, erreur de syntaxe, exception d'assertion ou import cassé → échec avec raison courte, jamais de crash du banc.
- **Limite d'isolation assumée** : c'est un bac temporaire + processus borné, **pas** une sandbox noyau/OS ; le code candidat s'exécute avec les droits du compte qui lance le banc (voir §7).
- **Score** : `patch_passed / patch_total` (3 tâches), `ratio`, `ok`, détail par tâche (`id`, `passed`, `form`, `reason`, `timeout_s`).

### 2.4 Sorties

JSONL incrémental (une ligne par modèle, vidée après chaque modèle, erreurs incluses) et tableau Markdown. Les colonnes agent-code sont **dérivées des cibles de prefill configurées** (`colonnes_agent(cibles)`) : `id`, `decode_prose`, `decode_code`, puis pour chaque cible dans l'ordre `prefill_<label>` et `ttft_<label>_ms` (par défaut `prefill_8k`, `ttft_8k_ms`, `prefill_16k`, `ttft_16k_ms`), puis `cache_reuse`, `tool`, `patch`, `mem_avail_min_mib`, `temp_max_c`, `sclk_mhz`, `statut`. Avec `--prefill-sizes 300,600`, le tableau montre donc `prefill_300`, `ttft_300_ms`, `prefill_600`, `ttft_600_ms` (valeurs réelles, pas des `n/a`) et jamais de colonnes 8k/16k. `tool` s'affiche `appels:valides/total tours:ok/3`, `patch` `passés/total`, `cache_reuse` (plus grande cible) à 3 décimales (`n/a` si le modèle a échoué avant la mesure). Tri possible par toutes les colonnes du tableau (y compris les colonnes de prefill personnalisées), plus `tool_ratio`, `patch_ratio`, `gtt_used` ; la validation des noms se fait selon le profil. Champs JSON détaillés : `prefills`, `tool`, `patch`, `params` (`profile`, `prefill_targets` dans l'ordre demandé, `patch_timeout_s`, `reasoning_effort`), `cache_reuse_target_tokens`, `cache_reuse_incoherent`, `mem_avail_min_mib`, `gtt_used`, `temp_max_c`, `sclk_mhz`. `--fail-on-error` fait rendre 1 à `main()` si au moins un record a `status != "ok"` (écriture JSONL/Markdown et lot complet inchangés).

## 3. Tests hors-ligne

Commande : `python -m unittest discover -s tests` (Windows/Zenon ; `python3` sous Linux). Aucun test ne touche la carte ni le réseau : les doublures remplacent `bench.generate`, `bench.api`, `bench.memory` (`urlopen` et `subprocess.run` sont même interdits dans les tests de dry-run). Le fake backend agent-code est local (`_FakeAgentBackend`) ; les patches utilisent `subprocess` uniquement vers un bac `tempfile` local.

Nouveaux tests (72) dans `tests/test_bench_catalogue.py` :

- `TestProfilStandardInchange` : option par défaut `standard`, plan `--dry-run` identique avec/sans `--profile standard`, record standard sans `profile`/`prefills`, tri standard refusant une colonne agent-code, `--sort-by agent` refusé en standard (exit 2), `--fail-on-error` en standard (défaut code 0, avec drapeau code 1, lot complet et JSONL écrits).
- `TestGenerationContexte` : déterminisme 8k/16k, bornes d'estimation, croissance, petite cible bornée, cibles invalides, parsing `--prefill-sizes`.
- `TestValidationOutils` : 7 appels valides, JSON en chaîne, champs requis manquants, champ parasite rejeté, types stricts (int/str/bool/float), bornes min/max, outil inconnu/JSON invalide/non-objet, normalisation OpenAI.
- `TestExtractionToolCalls` : natif, JSON dans content, balises `<tool_call>` Qwen, bloc ```` ```json ````, liste JSON + style OpenAI, texte libre → `none`, 9 réponses malformées sans exception.
- `TestScenarioOutils` : scénario complet natif (résultats simulés réinjectés, `OK: pricing.py modifie`), variante JSON dans content + `run_command` finale, appel invalide → échec propre, texte libre → échec propre, **édition applicable mais fausse** (`old_string` existant, `new_string = "(sous_total + remise) * 2"`) → tour 2 échoué, chaîne coupée, `ok=False`, édition inapplicable → chaîne cassée, simulation outil déterministe et bornée avec `modified=True, correct=False` → `run_command` renvoie `2 failed, 1 passed`.
- `TestExtractionPatch` : bloc unique, JSON old/new, JSON code complet, deux blocs ancien/nouveau, texte Python sans fence, texte libre/vide refusés, JSON old absent signalé, JSON incomplet basculant sur bloc.
- `TestExecutionPatch` : les 3 tâches passent avec le code corrigé de référence, échouent avec le code buggé, texte libre sans exécution, syntaxe invalide, timeout borné (`while True`), **candidats qui impriment `PATCH_OK` puis `sys.exit(0)`, `os._exit(0)`, sans assertions, qui écrivent l'ancien nom fixe `_resultat_harnais.txt` puis sortent, ou qui vérifient l'absence de `BC250_BENCH_RESULTAT` dans leur environnement → `passed=False`**, écriture d'un candidat confinée au bac temporaire (aucun fichier créé dans le dépôt), suite mixte 1/2, réponses malformées sans crash.
- `TestPrefillMetrics` : absence de cache → ratio 0.0 explicite `source="absent"`, `timings.cache_n` + usage, `timings.cache_n` sans usage, `usage.prompt_tokens_details.cached_tokens`, réponses bizarres, `cache_n` sans total, **`cache_n` négatif refusé et signalé** (`timings` et `cached_tokens`), **`cache_n > total` plafonné à 1.0 et signalé** (`_incoherent`, total nul), ratio toujours dans [0, 1].
- `TestProfilAgentCodeCampagne` : campagne agent-code complète sur fake backend (decode, prefill 8k/16k, deux envois identiques par préfixe, cache_reuse ~0.5 avec source `timings.cache_n` au second envoi et `absent` au froid, outils 2/2 appels et 3/3 tours, patches 3/3, mémoire/GPU), seed/temperature/reasoning_effort sur **toutes** les requêtes (et absence de clé sans effort), tailles de prefill configurables et bornées (300/600, contexte envoyé < 3 000 caractères), **`cache_reuse` de tête = plus grande cible même avec `(600, 300)`**, **colonnes Markdown dérivées des cibles** (300/600 affichés, tri par `prefill_300`/`ttft_600_ms`), isolement d'un modèle en erreur dans `main` avec JSONL + Markdown dynamique + keep-awake rendu, **`--fail-on-error` → code 1 avec lot complet (m-ok, m-ko, m-ok2)**, modèle « patch KO » scoré 0/3, rendu et tri agent-code, **`--sort-by gtt_used` accepté en agent-code (dry-run + tri effectif, `gtt_used` reste triable en standard comme avant)**.
- `TestPlanAgentCode` : dry-run agent-code sans réseau/SSH (5 outils, 3 tours, 3 tâches, 8k/16k, timeout), valeurs invalides `--prefill-sizes`/`--patch-timeout` → exit 2, profil inconnu refusé.

## 4. Campagne cible (différée — NON MESURÉE)

### 4.1 Modèles du ticket (8)

1. `Qwen3.6-35B-A3B-UD-IQ2_XXS`
2. `Qwen3.6-35B-A3B-Distill-LoRA`
3. `Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M` (recette 128k ngram-mod)
4. `GLM-4.7-Flash-UD-IQ3_XXS`
5. `Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS`
6. `Qwen4-35B-A3B-OMP-v3-LoRA`
7. `Mellum2.1-12B-A2.5B-Thinking-Q4_K_M`
8. `NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL`

### 4.2 Prérequis et commandes (à exécuter par l'opérateur, carte en état)

- Serveur llama-swap de prod (ou instance dédiée du protocole §6) avec **`--jinja` effectif** pour que `tools=[...]` soit honoré par le gabarit de chat ; `--cache-reuse`/`--cache-ram`/`--slot-save-path` laissés dans l'état où on veut les mesurer (le banc ne les change pas).
- Passerelle en maintenance, un seul modèle chargé à la fois, un seul GPU (voir §6).
- Variables : `BC250_GATEWAY` et `BC250_SSH` lues par `bench_modele` (aucune valeur codée en dur dans le script).

```bash
# 1) Plan sans réseau (dry-run) de la liste complète
python3 scripts/bench_catalogue.py --profile agent-code --dry-run \
  --models "Qwen3.6-35B-A3B-UD-IQ2_XXS,Qwen3.6-35B-A3B-Distill-LoRA,Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M,GLM-4.7-Flash-UD-IQ3_XXS,Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS,Qwen4-35B-A3B-OMP-v3-LoRA,Mellum2.1-12B-A2.5B-Thinking-Q4_K_M,NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL"

# 2) Campagne, un modèle par invocation. `--fail-on-error` rend 1 si le modèle
#    finit status=error (HTTP, timeout, OOM...) : `|| break` arrête alors la boucle.
#    Un reset carte est en pratique vu comme une erreur/timeout HTTP par le script ;
#    cette boucle ne remplace pas la surveillance opérateur (#368, voir §6).
mkdir -p /var/tmp/bench-agent-417/out /var/tmp/bench-agent-417/logs
for m in \
  Qwen3.6-35B-A3B-UD-IQ2_XXS \
  Qwen3.6-35B-A3B-Distill-LoRA \
  Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M \
  GLM-4.7-Flash-UD-IQ3_XXS \
  Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS \
  Qwen4-35B-A3B-OMP-v3-LoRA \
  Mellum2.1-12B-A2.5B-Thinking-Q4_K_M \
  NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL ; do
  python3 scripts/bench_catalogue.py --profile agent-code --fail-on-error --models "$m" \
    --out-jsonl "/var/tmp/bench-agent-417/out/${m}.jsonl" \
    --out-md "/var/tmp/bench-agent-417/out/${m}.md" \
    2>&1 | tee "/var/tmp/bench-agent-417/logs/${m}.log" || break
done
```

Variante « lot unique » (JSONL/Markdown cumulés, le script isole les erreurs par modèle ; ajouter `--fail-on-error` pour un code de sortie 1 en fin de lot si un modèle a échoué) :

```bash
python3 scripts/bench_catalogue.py --profile agent-code \
  --models "Qwen3.6-35B-A3B-UD-IQ2_XXS,Qwen3.6-35B-A3B-Distill-LoRA,Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M,GLM-4.7-Flash-UD-IQ3_XXS,Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS,Qwen4-35B-A3B-OMP-v3-LoRA,Mellum2.1-12B-A2.5B-Thinking-Q4_K_M,NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL" \
  --out-jsonl /var/tmp/bench-agent-417/out/campagne.jsonl \
  --out-md /var/tmp/bench-agent-417/out/campagne.md
```

Budget thermique réduit (si un modèle chauffe trop sur 16k) : `--prefill-sizes 8000` ou `--prefill-sizes 4000,8000` — les colonnes Markdown et les champs JSON suivent alors les cibles configurées (`prefill_8k` seul, ou `prefill_4k`/`prefill_8k` ; `params.prefill_targets` les rappelle). `cache_reuse` de tête reste la plus grande cible configurée.

### 4.3 Résultats — tableau à remplir (toutes valeurs `NON MESURÉ`)

| Modèle | decode_prose (tok/s) | decode_code (tok/s) | prefill_8k (tok/s) | ttft_8k_ms | prefill_16k (tok/s) | ttft_16k_ms | cache_reuse (2e envoi 16k) | source cache | appels valides/total | tours ok/3 | patchs passés/3 | MemAvailable min (Mio) | temp max (°C) | statut |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3.6-35B-A3B-UD-IQ2_XXS | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| Qwen3.6-35B-A3B-Distill-LoRA | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M (128k ngram-mod) | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| GLM-4.7-Flash-UD-IQ3_XXS | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| Qwen4-35B-A3B-OMP-v3-LoRA | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| Mellum2.1-12B-A2.5B-Thinking-Q4_K_M | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |

### 4.4 Relevés serveur à joindre (à remplir pendant la campagne)

| Modèle | `prompt_n` froid 8k | `cache_n` froid 8k | `cache_n` 2e envoi 8k | `prompt_ms` froid/2e 8k | `prompt_n` froid 16k | `cache_n` 16k (froid / 2e) | `prompt_ms` froid/2e 16k | Ligne(s) de log llama-server sur le cache (ex. `cache_reuse is not supported`, sauvegarde/restauration de slot) |
|---|---|---|---|---|---|---|---|---|
| Qwen3.6-35B-A3B-UD-IQ2_XXS | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| Qwen3.6-35B-A3B-Distill-LoRA | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| GLM-4.7-Flash-UD-IQ3_XXS | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| Devstral-Small-2-24B-Instruct-2512-UD-IQ3_XXS | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| Qwen4-35B-A3B-OMP-v3-LoRA | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| Mellum2.1-12B-A2.5B-Thinking-Q4_K_M | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |
| NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ | NON MESURÉ |

## 5. Matrice de recommandation par rôle agent (grille d'analyse à remplir après campagne)

Aucune recommandation n'est rendue ici : la grille fixe les rôles, les critères et la règle de lecture ; les cellules restent `À REMPLIR APRÈS CAMPAGNE`.

| Rôle agent | Contexte cible | Critères prépondérants (proposés) | Modèle retenu | Second choix | Motif / mesures à l'appui |
|---|---|---|---|---|---|
| **Principal** | 64k | 16k TTFT et débit prefill (latence de reprise sur gros contexte), `cache_reuse` confirmé par logs (gain réel de reprise de préfixe), tours outils 3/3 avec appels tous valides, patchs ≥ 2/3, `MemAvailable` min avec marge (pas de OOM), température max sous seuils | À REMPLIR APRÈS CAMPAGNE | À REMPLIR APRÈS CAMPAGNE | À REMPLIR APRÈS CAMPAGNE |
| **Code FR** | 32k | patchs 3/3 prioritaire (édition vérifiée par exécution), tours outils 3/3, qualité FR (decode/consigne en français), TTFT 8k et 16k raisonnables, mémoire sûre | À REMPLIR APRÈS CAMPAGNE | À REMPLIR APRÈS CAMPAGNE | À REMPLIR APRÈS CAMPAGNE |
| **Subagent rapide** | court / outils | decode tok/s élevé, TTFT 8k faible, appels valides/total = 100 %, tours outils 3/3, empreinte mémoire faible (`gtt_used`, `MemAvailable` min), patchs suffisants pour tâches ciblées | À REMPLIR APRÈS CAMPAGNE | À REMPLIR APRÈS CAMPAGNE | À REMPLIR APRÈS CAMPAGNE |

Lecture proposée une fois les données réelles disponibles : (1) éliminer tout modèle avec `status=error`, OOM, reset ou température au-delà des seuils opérateur ; (2) exiger tours outils 3/3 et `calls_valid == calls_total` pour un rôle agent (un modèle qui n'émet pas d'appels structurés ou ajoute des champs parasites est écarté du rôle) ; (3) départager par patchs vérifiés puis par TTFT 16k / débit prefill ; (4) n'accepter un gain `cache_reuse` que si `cache_reuse_source` n'est pas `absent` et que les logs serveur montrent effectivement une réutilisation ; (5) vérifier la marge mémoire et thermique avant de retenir un modèle pour 64k. Ces règles sont une grille d'analyse, pas des résultats.

## 6. Garde-fous de la campagne carte

La campagne **n'est pas exécutée dans ce ticket**. Lorsqu'elle sera autorisée par l'opérateur (stabilité #359 tranchée), elle suit les protocoles déjà écrits :

- **#370** (passerelle en maintenance `POST /admin/maintenance` avec raison et TTL, attente `active_requests=0`, arrêt du service `llama-swap` utilisateur `bc250-llm`, un seul `llama-server` standalone à la fois, ligne de commande lue dans le `llama-swap.yaml` rendu de prod sans modifier la prod, restauration du service et levée de maintenance en fin de passe, préflight `--no-wake`).
- **#368** : campagne interrompue immédiatement au premier reset brutal / trace `0xCF9` ; aucun POST `/admin/wake`, aucun cycle d'alimentation, aucun redémarrage de service en cours de campagne sans opérateur ; collecte `boot_id` et journal avant/après.
- **#359** : instrumentation thermique et MEM avant chaque tir ; refroidissement entre les tirs (retour à `edge <= 58 °C` et `Tctl <= 62 °C` avant chaque tir froid, seuils opérateur `edge < 88 °C`, `Tctl < 86 °C`, garde thermique qui coupe à `edge ≥ 87 °C` ou `Tctl ≥ 86 °C`) ; sonde `MemAvailable`/GTT en continu ; arrêt au premier signe anormal (reset, OOM, zram anormal, température en approche).
- **Un seul GPU, un seul modèle à la fois** : pas de modèle audio/embedding chargé en parallèle ; vérifier `max_loaded_models` et l'état de llama-swap avant chaque modèle.
- **Arrêt sur erreur modèle** : la boucle §4.2 utilise `--fail-on-error`, qui rend 1 dès qu'un modèle finit `status=error` (erreur HTTP, timeout — dont un reset en cours de requête —, OOM) ; `|| break` coupe alors le lot. Le script ne détecte pas un reset « silencieux » où les endpoints répondraient encore : la promesse d'arrêt automatique se limite aux erreurs modèle, et la **surveillance opérateur reste obligatoire** (journal/`boot_id`, températures, `monitor.log`, arrêt manuel au premier signe anormal, conformément à #368/#359). La sonde `memory()` avale ses propres échecs SSH (champ `None`) sans faire échouer le modèle : un échec de sonde n'arrête donc pas la boucle, à surveiller dans les logs.
- Le script lui-même ne fait aucun `ssh`, aucun arrêt de service, aucun cycle d'alimentation : il appelle seulement `/admin/status`, `/admin/wake` et `/admin/keep-awake` via `keep_awake`, et la sonde `memory()` existante (SSH déjà configuré par l'opérateur) pour `MemAvailable`/GTT/température/SCLK. Le keep-awake est posé une fois et rendu en `finally`.
- Conserver les sorties brutes (`jsonl`, `md`, logs llama-server, `monitor.log` thermique) sous un bac dédié (ex. `/var/tmp/bench-agent-417/`) et les relire avant de remplir les tableaux §4.3, §4.4 et §5.

## 7. Limites connues

- **Aucune mesure carte dans #417** : tous les résultats de campagne sont `NON MESURÉ` ; les seules validations sont hors-ligne (fake backend, bacs temporaires locaux).
- **`cache_reuse` sur Qwen3.6** : #370 a mesuré `cache_n=0` sur toutes les requêtes, y compris les reprises, avec `cache_ram=512/1024`, et des logs `cache_reuse is not supported by this context, it will be disabled` / `prompt sharing between slots is disabled: single slot`. Un ratio `0.0` avec source `timings.cache_n` signifie donc « le serveur déclare 0 jeton réutilisé », pas nécessairement « le modèle ne peut pas bénéficier d'un cache » : il faut **lire le ratio avec les logs serveur et la configuration réellement active** (`--cache-reuse`, `--cache-ram`, `--kv-unified`, `--slot-save-path`, un seul slot). Le banc ne force rien côté client et ne lit pas les logs.
- **Ratio `cache_reuse` absent ou incohérent** : si le serveur n'expose ni `timings.cache_n` ni `usage.prompt_tokens_details.cached_tokens`, le ratio est `0.0` avec `source="absent"` — non comparable à un zéro mesuré. Un `cache_n` négatif est refusé (`cache_n=None`, `cache_n_raw` brut, `cache_reuse_incoherent=True`, source `_invalide`) ; un `cache_n` supérieur au total prompt est plafonné à `1.0` avec `cache_reuse_incoherent=True` et source `_incoherent`. Ces valeurs signalent une réponse serveur incohérente à vérifier dans les logs, pas une mesure exploitable telle quelle. La formule suppose la convention llama.cpp `prompt_n` hors jetons réutilisés quand `usage.prompt_tokens` manque ; si un serveur compte `prompt_n` inclusif, le ratio serait sous-estimé (documenté, non corrigé côté client).
- **Taille des prompts** : `target_tokens` est une cible d'estimation locale (~4 car./jeton) ; le décompte réel est `timings.prompt_n` / `usage.prompt_tokens`, à utiliser dans le rapport final. Le contexte est du code synthétique, pas un vrai dépôt : il exerce le préfill et le cache, pas la qualité de compréhension de code.
- **Timeout HTTP** : `bench_modele.generate` fixe `timeout=400` s ; un prefill 16k très lent sur un modèle donné peut dépasser et produire une erreur `TimeoutError` consignée (`status=error`) plutôt qu'une mesure partielle.
- **Outils** : le scénario suppose que le serveur honore `tools` (gabarit `--jinja`) et que le modèle émet ses appels dans un des formats reconnus. Un modèle qui écrit ses appels en texte libre ou dans un format propriétaire non couvert est scoré `mode="none"` / 0 appel — c'est un échec réel pour un usage agent, mais cela peut aussi refléter un gabarit de chat mal configuré (à vérifier dans les logs avant de conclure). Les résultats d'outils sont simulés et déterministes (pas d'exécution shell réelle du modèle). La vérification sémantique du tour 2 exécute le `pricing.py` édité contre `VERIF_PRICING` : elle attrape les corrections fausses mais applicables, sans prétendre vérifier un dépôt réel ni une édition partielle valide sur d'autres entrées que celles testées. Un `edit_file` appliqué mais incorrect laisse `modified=True`, `correct=False` et `run_command` répond `2 failed, 1 passed`.
- **Patches** : l'exécution est bornée (bac `tempfile`, `python -I`, environnement minimal, timeout par tâche) mais **n'est pas une sandbox OS/noyau** : du code arbitraire produit par le modèle s'exécute avec les droits de l'utilisateur du banc et peut, en théorie, tenter des accès réseau ou fichiers hors bac ; en cas de timeout, `subprocess.run` tue le processus direct (pas nécessairement d'éventuels petits-enfants sur Windows). Le succès repose sur un fichier de résultat au nom aléatoire écrit par le harnais après les assertions (nom transmis par variable d'environnement retirée avant l'import de `solution`), pas sur stdout ni sur un nom fixe ; un candidat adversarial exécuté dans le même processus que le harnais pourrait en théorie inspecter l'interpréteur (frames, `sys.modules`) pour retrouver ce nom (pas de garantie contre du code malveillant déterminé). Ne lancer la campagne que sur une machine/hôte de banc de confiance, avec des modèles du catalogue. Les tâches sont volontairement courtes et un seul essai par tâche est noté (pas de répétition, pas de variance).
- **Arrêt de campagne** : `--fail-on-error` ne couvre que `status=error` des modèles ; un échec de sonde mémoire (SSH) est avalé (`None`) sans arrêter la boucle, et un reset carte n'est détecté que s'il provoque une erreur/timeout des requêtes HTTP. La surveillance opérateur #368 reste la garantie d'arrêt réelle ; la boucle §4.2 n'est qu'un garde-fou supplémentaire.
- **Métriques par modèle** : un seul tir par épreuve (pas de médiane), `decode_prose`/`decode_code` gardent la grille standard (256 jetons, `ignore_eos`) ; `MemAvailable`/GTT/température/SCLK proviennent de la sonde existante `bench_modele.memory()` et restent `None` si elle n'expose rien (aucune collecte carte nouvelle n'a été inventée). Le `gtt_used` max et la température max couvrent les phases du profil agent-code (échantillonnage après chaque phase).
- **Non testé sur carte** : le comportement réel de llama-swap/llama-server pour les 8 modèles (tool calling natif, `--jinja`, timings exposés, cache slot) n'a pas été observé dans #417 ; la campagne différée devra confirmer que les réponses contiennent bien `timings.cache_n`/`usage` et que les formats d'appels sont ceux attendus.
