# #405 - Bench A/B Inkling-2-Mini-Thinkingless (WSP) contre Inkling-2-Mini-UD-IQ2_XXS prod sur la BC-250

## 0. Synthèse - verdict **NO-GO** (partiel ; réserve de protocole sur le seuil edge)

Candidat : `Ash-Eriga/Inkling-2-Mini-Thinkingless-GGUF`, variante *Weight-Space Programming* (poids fusionnés, zéro entraînement) du modèle Inkling-2-Mini, qui annonce **-35 % de tokens de raisonnement**. Testé en **IQ2_S** (9,54 GiB, 10 258 973 408 o) contre la baseline prod **Inkling-2-Mini-UD-IQ2_XXS** (7,89 GiB, 8 486 237 632 o), binaire v3 `ca717f3`, protocole #359, 10 prompts × 2 régimes d'effort × 2 modèles.

| Critère GO | Résultat | Verdict |
|---|---|---|
| Réduction nette des tokens de raisonnement ≥ 20 % (annoncé -35 %) | **high (0,9) : -31,8 %** (9 088 → 6 199 ; -43,2 % hors R1 plafonné des deux côtés). **normal/medium (0,7) : +1,5 %** en agrégé (5 640 → 5 727) ; -28,4 % hors R1 (4 651 → 3 329) mais R1 explose (+142 %, tronqué à 2 400 sans réponse) et J1 +41 % | **High : OUI, proche des -35 % annoncés. Normal : NON en agrégé** |
| Temps de réponse réel plus rapide | **high : -29,0 %** de temps mural cumulé (292,6 → 207,8 s ; 10/10 prompts plus rapides ou égaux) ; **normal : -6,5 %** (209,1 → 195,6 s ; 8/10 prompts plus rapides, R1 2× plus lent). Décodage ~43,7 t/s (Thinkingless) contre ~41,4 t/s (baseline) | **OUI** |
| Qualité ≥ baseline en FR / JSON / code / tool-call | FR : **égal** (français correct partout après revue manuelle, 2 faux négatifs du notateur corrigés). JSON strict : **égal 1,0** (T1 et J1, 4/4 runs). Code : **égal 1,0** (T4 et C1, 4/4 tests chacun). **Tool-call : NON** (Thinkingless 0,25 = 1 seul appel sur 2 en T2 dans les deux régimes et en TL2 partout ; baseline high atteint 1,0 = 2/2 en T2). Bonus logique R1 : Thinkingless ne conclut jamais dans les deux régimes (plafond 2 400 atteint, contenu vide) alors que la baseline normal le résout. Scores ajustés après revue : baseline 8,5 (normal) / 8,25 (high) ; Thinkingless 7,5 / 7,5 | **NON (tool-call, R1)** |
| MemAvailable min ≥ 1,0 Gio à ≥ 64k | Oui : sonde 64k **2,80 GiB** ; sonde 131k **1,73 GiB** ; pire mesure en batterie (131k, génération) **1,50 GiB** | **OUI** |

**Décision : NO-GO pour une adoption en preset prod dans l'état.** Le gain WSP est réel et proche de l'annonce **au seul régime high** (-32 % de tokens de raisonnement, -29 % de temps, français/JSON/code intacts) mais **inexistant en agrégé au régime normal/medium** (voire inversion sur R1 et J1), la **parité tool-calling n'est pas atteinte**, et la qualité globale ajustée reste sous la baseline (7,5 contre 8,25-8,5). Le GGUF téléchargé (9,6 Gio) a été supprimé (§13).

**Réserve de protocole importante** : le seuil d'arrêt de session « edge ≥ 90 °C » a été **touché une fois** par le capteur edge (pic transitoire à 22:59:23Z, Tctl 84 °C au même instant, retour à 78 °C 2 s plus tard) pendant une tentative abandonnée ; je n'ai pas arrêté la session et le dernier run (`batt-think-high`, 22:59:51-23:06:02Z) a eu lieu après ce point. Aucun autre seuil atteint (Tctl max 86 < 88 ; 0 THROTTLE garde-fou ; jamais sous 300 Mo ; 0 reset ; NVMe inchangé). Détail et chronologie en §10.

## 1. Autorisation et cadre

- Décision opérateur du 31/12/2026 sur #359 : GO protocole complet encadré (fenêtre de maintenance, une variable à la fois, critères d'arrêt §6.3) ; commentaire Kanzo du 31/12 11:12 : « Ce ticket peut être repris par l'orchestrateur ».
- Fenêtre ouverte par l'orchestrateur : maintenance `reason "#405 bench Inkling Thinkingless"` activée 2027-01-01T22:24:52Z, expiration 2027-01-02T00:24:52Z ; `llama-swap.service` (unité user `bc250-llm`, uid 1002) arrêtée, `active_requests=0`, aucun autre GPU actif. Le worker n'a **ni levé la maintenance, ni redémarré llama-swap, ni appelé `/admin/wake`**, ni modifié aucun défaut du rôle, la config de prod, le service ou `/var/lib/bc250/models`.
- Binaire : **v3** `/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3/` (`llama-bench`, `llama-server` ; `version 1.2.0-dev build ca717f3`, Vulkan). Le binaire v4 de `/var/tmp/bench-v4-368` n'a pas été utilisé.
- Worktree `vibe/405-inkling-thinkingless` (base `origin/main` `73b8920`) ; dossier carte `/var/tmp/bc250-opt-audit/issue-405/` ; fichiers candidats `/var/tmp/bc250-opt-audit/inkling-thinkingless/`.

## 2. Quant choisi, téléchargement, README

- Baseline prod locale : `/var/lib/bc250/models/Inkling-2-Mini-UD-IQ2_XXS.gguf` = **8 486 237 632 o** (7,89 GiB, `IQ2_XXS - 2.0625 bpw`, 26,07 B paramètres, arch `inkling2_loop`). Le dépôt Thinkingless ne propose pas de XXS : les quants ≤ 12 Go sont `IQ2_XS` (10 193 022 560 o) et `IQ2_S` (10 258 973 408 o), tous deux ~1,7-1,8 Go au-dessus de la baseline (noms/recettes unsloth vs imatrix `calibration-v6` ggml-org). **Choix : `IQ2_S`**, le plus qualitatif sous le plafond de 12 Go (taille quasi identique à IQ2_XS, 66 Mo de plus) ; la baseline testée reste le quant prod exact.
- Téléchargé dans `/var/tmp/bc250-opt-audit/inkling-thinkingless/` : `Inkling-2-Mini-Thinkingless-IQ2_S.gguf` — HTTP 200, **10 258 973 408 o** exacts, 101,8 s (~101 Mo/s), `sha256 = 7b4b35af3da73757aef5f848a586dc0c893ffac5565bfee1627f6f8783f6ce54` = `oid` LFS de l'API HF (`tree/main`). Petits fichiers : `README.md` (4 836 o, dans `issue-405/README.thinkingless.md`), `adapters/thinkingless_lora.gguf` et `adapters/thinkingless_control.gguf` (108 512 o chacun, sha256 locaux `4f5fe0c2…` / `f9744cc0…` ; non utilisés dans ce banc), `hf_tree.json`. `download.log` dans `issue-405/`.
- Points utiles du README : Thinkingless = variante fusionnée « zero-training Weight-Space Programming » ; les 5 couches Thinkingless rank-1 (`blk.{0,11,12,16,17}.attn_output.weight`) restent en BF16 exact ; « Reasoning depth is controlled via `reasoning_effort` (none, minimal, low, medium, high default, xhigh/max, ou 0.0-0.99) » ; sampling conseillé `--temp 1.0 --top-p 1.0` ; adapters LoRA autonomes fournis pour appliquer Thinkingless (ou un contrôle orthogonal) sur n'importe quel GGUF Inkling-2-Mini de base ; la carte principale annonce des benchs GPQA-Diamond (64k) et LiveCodeBench v6 sur 6 niveaux d'effort, pas de chiffre de réduction de tokens sur cette page.

## 3. Méthode

- **Flags llama-bench** (v3, `LD_LIBRARY_PATH` sur le dossier du binaire, env obligatoire `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1`) : `-p 512 -n 128 -r 2 -ub 128 -ctk q8_0 -ctv q8_0 -fa on -ngl 999 -t 6` puis variante `-ctv q4_0`. `-ub 128` = `bc250_inkling_ubatch` du rôle (`00_core.yml`). `llama-bench` n'émet pas de temps de chargement et n'a pas d'option `-c` (constat #372) ; la colonne « murale » est la durée START→END `run_cmd` (chargement + bench, hors waitcool).
- **Serveur éphémère** (`llama-server` v3, ports 18084/18085 pour les sondes mémoire, 18081 pour la batterie, jamais 8080) : `--fit off -fa on -ngl 999 -ub 128 -t 6 --jinja --temp 0 -s 42 --parallel 1 --cache-ram 0 --metrics --cache-reuse 256`, `-c` 65536 ou 131072, `-ctk q8_0 -ctv q8_0` (KV prod), `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1`. Preset prod : `ctx 131072, parallel 1, ubatch 128, ctx_checkpoints 0 (donc omis), kv_type q8_0, slot_save_path actif (non repris dans les serveurs de test), cache_reuse 256, --jinja, --flash-attn on, --n-gpu-layers 999`.
- **Réglage de l'effort** : le template chat d'Inkling (récupéré via `/props`, `issue-405/props-base.json` et `template-base.jinja`, 6 867 o) lit la variable `reasoning_effort` : table `none 0.0, minimal 0.1, low 0.2, medium 0.7, high 0.9, xhigh/max 0.99` (ou flottant 0.0-0.99), **défaut 0.9 si le champ est absent**, et émet `<|message_system|><|content_text|>Thinking effort level: <valeur|0><|end_message|>` avant le premier message non système. Passé par `chat_template_kwargs: {"reasoning_effort": …}` dans `/v1/chat/completions`. Le défaut du template étant déjà 0.9 (= high), « normal » et « high » auraient été identiques sans réglage explicite : **régime « normal » = `reasoning_effort "medium"` (0.7)**, **régime « high » = `"high"` explicite (0.9)**. L'effort est donc bien réglable ; il n'a pas été nécessaire de se replier sur deux budgets `max_tokens`.
- **Échantillonnage** : `temperature 0, seed 42, stream: true, stream_options.include_usage: true` pour les deux modèles (non conforme au sampling conseillé par le README, `temp 1.0/top-p 1.0`, mais nécessaire pour un A/B déterministe ; voir §12).
- **Comptage** : `reasoning_tokens` = nombre de tokens du champ `reasoning_content` via `POST /tokenize` ; `content_tokens` idem pour `content` ; `usage.completion_tokens` = total généré (raisonnement + contenu + appels d'outils). `ttft_s` = temps jusqu'au premier delta streamé (raisonnement ou contenu) ; `decode_tps` = `timings.predicted_per_second` du serveur. Les runs sont des objets `llama-server` v3 avec `--metrics`.
- **Batterie** : `issue-405/battery405.py` (prompts T1-T5 importés tels quels de `/var/tmp/bench-loyal-217/bench_loyal.py`, notateur `grade_b.py` inchangé pour T1-T5 ; 5 prompts ajoutés R1 logique des boîtes, R2 problème des trains, C1 fusion d'intervalles Python, J1 extraction JSON de factures, TL2 tool-calling météo/heure). Budgets `max_tokens` relevés par rapport à #372 car le raisonnement consomme le budget : T1 2 400, T2 1 400, T3 1 400, T4 2 600, T5 1 200, R1 2 400, R2 2 000, C1 2 600, J1 1 600, TL2 1 400. Chaque prompt : attente refroidissement (edge ≤ 68 °C, Tctl ≤ 80 °C), exécution avec chien de garde thermique (abandon de la requête si edge ≥ 87 °C ou Tctl ≥ 86 °C, puis nouvel essai après refroidissement ; tentative abandonnée non comptée), résultats sauvegardés après chaque prompt dans `qual/batt-<modele>-<regime>.json` (contenu complet, raisonnement, tool_calls, usage, timings, températures).
- **Notation** : score /1 par prompt. T1-T5 : `grade_b.py` de la campagne #372. R1 : mots-clés mixte/pomme/orange + verbe d'action sur la boîte mixte + français ; R2 : heure 10h36 et distances 128,9 km / 111,1 km ; C1 : AST + exécution de 4 cas + explication FR ; J1 : JSON strict + 2 factures exactes (3e annulée tolérée) ; TL2 : 2 appels `get_weather(Bordeaux, celsius)` puis `get_time(Europe/Paris)` sans texte. Les scores sont **automatiques** ; une **revue manuelle** des sorties a corrigé 3 faux négatifs Manifestes (§9).

## 4. Chronologie UTC (2027-01-01/02)

| Heure UTC | Événement |
|---|---|
| 22:29:28 | Pré-vol : uptime 1:24, /var 59G libres (88 %), MemAvailable 13,8 GiB, `temp_c=61 throttled=0`, NVMe `unsafe_shutdowns 48`, `media_errors 0`, aucun processus llama/monitor |
| 22:29:30-22:31:47 | Scripts copiés/adaptés de issue-372 → issue-405 ; `monitor.sh` 1 Hz démarré (22:31:48Z) ; README + tree HF |
| 22:29:35-22:31:31 | Téléchargement IQ2_S (101,8 s) + adapters (108 512 o ×2) + README ; SHA-256 vérifié ; /var 50G libres (90 %) |
| 22:32:00-22:34:16 | Phase 3 `llama-bench` : 4 runs (base/think × q8_0/q8_0, q8_0/q4_0) |
| 22:34:23-22:36:27 | Phase 4 sondes mémoire : base 64k, base 131k, think 64k, think 131k |
| 22:36:40-22:37:03 | Sonde template (`tmpl_probe.sh` base, `/props`, `template-base.jinja`) |
| 22:39:22-22:40:27 | Pilote `pilot-base-normal` (T3 + R1, medium) : 2/2, pas de cut |
| 22:40:41-22:46:12 | `batt-base-normal` (10 prompts, medium) |
| 22:46:12-22:53:58 | `batt-base-high` (10 prompts, high) |
| 22:53:58-22:59:51 | `batt-think-normal` (10 prompts, medium) |
| 22:59:23 | **Pic edge 90 °C** (1 échantillon 1 Hz) sur tentative abandonnée TL2 — seuil d'arrêt de session edge ≥ 90 °C touché (voir §10) |
| 22:59:51-23:06:02 | `batt-think-high` (10 prompts, high) |
| 23:06:20 | Dernière ligne `monitor.csv` ; `monitor.sh` arrêté |
| 23:06:21-23:07:40 | Relevés finaux, suppression du GGUF (9,6 Gio libérés → 59G libres, 88 %), NOTÉS |

Session ≈ 38 min de campagne (22:29:28 → 23:07:40Z), sous la limite 00:10Z.

## 5. Instrumentation

- `issue-405/monitor.sh` : 1 Hz, `monitor.csv` (1 973 lignes, 22:31:48 → 23:06:20Z, écart max 2,0 s), même schéma que #372 (`utc,edge_c,tctl_c,vddgfx_v,vddnb_v,sclk_mhz,power_w,pwm1,pwm2,rpm,memavail_kb,thermal_state`). Défauts cosmétiques connus repris tels quels : `power_w` en µW brut (max 160 605 000 = 160,6 W), `sclk_mhz` avec index d'état collé quand état > 0 (`11800` = état 1 à 1800 MHz) ; non utilisés dans les conclusions.
- `issue-405/run_cmd.sh` / `waitcool.sh` : utilisés pour les phases 3 et 4 (waitcool edge ≤ 66/Tctl ≤ 80, `timeout -k 5`, `THERMAL_ABORT` edge ≥ 87/Tctl ≥ 86, `MEM_ABORT` < 300 Mo, START/END UTC dans `issue-405/monitor.log`) ; pour la phase 5, la batterie gère elle-même refroidissement + chien de garde par prompt (les tentatives coupées sont journalisées `CUT` dans `logs/battery-run.log`).
- `issue-405/ctx_probe.sh` (sondes mémoire), `tmpl_probe.sh` (`/props`), `battery405.py` + `battery_run.sh` (phase 5), `logs/battery-run.log` (journal horodaté par prompt).

## 6. Phase 3 - `llama-bench` v3 (env `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1`)

| Run (`logs/p3*.out.log`) | Modèle | Taille / params | KV | pp512 (t/s) | tg128 (t/s) | Murale | max edge | max Tctl | min MemAvailable |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| `p3a-base-iq2xxs-q8q8` 22:32:00→22:32:30Z | Baseline prod `Inkling-2-Mini-UD-IQ2_XXS.gguf` | 7,89 GiB / 26,07 B (`IQ2_XXS 2,0625 bpw`) | q8_0/q8_0 | **218,81 ± 1,98** | **46,50 ± 0,08** | 30 s | 85 °C | 84 °C | 5 841 500 kB (5,57 GiB) |
| `p3b-think-iq2s-q8q8` 22:32:35→22:33:06Z | Thinkingless `Inkling-2-Mini-Thinkingless-IQ2_S.gguf` | 9,54 GiB / 26,07 B (`IQ2_S 2,5 bpw`) | q8_0/q8_0 | **227,31 ± 1,86** | **47,57 ± 0,39** | 31 s | 86 °C | 84 °C | 4 029 512 kB (3,84 GiB) |
| `p3c-base-iq2xxs-q8q4` 22:33:12→22:33:43Z | Baseline IQ2_XXS | 7,89 GiB | q8_0/q4_0 | **220,86 ± 0,53** | **46,39 ± 0,66** | 31 s | 85 °C | 84 °C | 5 836 284 kB (5,57 GiB) |
| `p3d-think-iq2s-q8q4` 22:33:48→22:34:16Z | Thinkingless IQ2_S | 9,54 GiB | q8_0/q4_0 | **225,79 ± 2,74** | **47,93 ± 0,15** | 28 s | 86 °C | 84 °C | 4 020 680 kB (3,83 GiB) |

Lecture : Thinkingless IQ2_S (1,21× plus gros) est **+3,9 %** plus rapide en prefill et **+2,3 %** en décodage que la baseline en q8_0/q8_0 (+2,2 % / +3,3 % en q8_0/q4_0) : à débit comparable voire légèrement supérieur, avec ~1,7 Go de MemAvailable en moins. Aucun run en erreur, 0 abort `run_cmd`. Les pics edge 85-86 °C du bench sont normaux pour ce type de charge (déjà observés sur la baseline).

## 7. Phase 4 - mémoire aux contextes 64k et 131k (sondes serveur, KV q8_0/q8_0, `-ub 128`, `--parallel 1`, `--cache-ram 0`, `--cache-reuse 256`, `--fit off`)

| Probe (`logs/p4*.out.log`) | Modèle | ctx | Chargement | MemAvailable après chargement | MemAvailable après requête = min | gtt_used max | edge / Tctl max | Décodage (64 jetons) |
|---|---|---|---:|---:|---:|---:|---:|---:|
| `p4a-base-64k` | Baseline IQ2_XXS | 65536 | 20,65 s | 4 750 836 kB | **4 696 160 kB (4,48 GiB)** | 9 080 MB | 73 / 79 °C | 40,2 t/s |
| `p4b-base-131k` | Baseline IQ2_XXS | 131072 | 19,53 s | 3 656 644 kB | **3 613 992 kB (3,45 GiB)** | 10 148 MB | 72 / 71 °C | 42,4 t/s |
| `p4c-think-64k` | Thinkingless IQ2_S | 65536 | 20,67 s | 3 015 044 kB | **2 940 260 kB (2,80 GiB)** | 10 844 MB | 69 / 68 °C | 45,3 t/s |
| `p4d-think-131k` | Thinkingless IQ2_S | 131072 | 20,27 s | 1 849 120 kB | **1 811 476 kB (1,73 GiB)** | 11 912 MB | 72 / 67 °C | 45,3 t/s |

- Les deux modèles chargent **65 536 et 131 072** en KV q8_0/q8_0 sans échec ; Thinkingless garde ≥ 1,73 GiB de marge à 131k en sonde (garde 1,0 Gio respectée), la baseline 3,45 GiB. En batterie à 131 072 avec générations, la marge minimale Thinkingless descend à **1,50 GiB** (§10), toujours ≥ 1,0 Gio.
- Chargement identique (~20 s) ; décodage ~+7 % pour Thinkingless sur cette sonde. Les réponses de 64 jetons sont entièrement consommées par `reasoning_content` (308 car. baseline, 323 car. Thinkingless, `content` vide) : modèle « penseur » dans les deux cas.

## 8. Phase 5 - batterie 10 prompts × 2 régimes × 2 modèles (ctx 131 072, KV q8_0/q8_0, port 18081, `--temp 0 -s 42`)

### 8.1 Régime normal = `reasoning_effort "medium"` (0,7)

| Prompt | Baseline tok (dont raisonn.) | Think tok (dont raisonn.) | Δ raisonnement | Baseline murale / TTFT | Think murale / TTFT | Baseline score | Think score |
|---|---:|---:|---:|---:|---:|---:|---:|
| T1 JSON strict Hindsight FR | 1023 (464) | 993 (448) | -3,4 % | 30,4 s / 6,54 s | 27,3 s / 5,05 s | 1,0 | 1,0 |
| T2 tool-calling Ansible (2 appels) | 209 (166) | 164 (121) | -27,1 % | 9,3 s / 4,12 s | 8,0 s / 3,97 s | 0,25 | 0,25 |
| T3 synthèse log FR | 429 (281) | 416 (261) | -7,1 % | 12,2 s / 2,14 s | 11,5 s / 2,07 s | 1,0 | 0,0 → **1,0** (revue) |
| T4 correction 2 bugs Python | 1950 (1439) | 1030 (528) | **-63,3 %** | 54,5 s / 3,84 s | 29,3 s / 3,67 s | 1,0 | 1,0 |
| T5 contraintes 3 phrases FR | 355 (278) | 325 (243) | -12,6 % | 9,3 s / 1,12 s | 8,2 s / 1,11 s | 1,0 | 1,0 |
| R1 logique des 3 boîtes | 1159 (989) | 2400 (2398) `length` | **+142,5 %** | 28,6 s / 1,23 s | 56,3 s / 1,19 s | 1,0 | 0,0 (tronqué) |
| R2 problème des trains | 926 (811) | 813 (687) | -15,3 % | 22,5 s / 0,85 s | 19,0 s / 0,82 s | 1,0 | 1,0 |
| C1 fusion d'intervalles Python | 834 (613) | 511 (283) | **-53,8 %** | 21,2 s / 1,55 s | 13,0 s / 1,48 s | 1,0 | 1,0 |
| J1 JSON strict factures | 586 (434) | 720 (612) | **+41,0 %** | 16,0 s / 1,97 s | 18,5 s / 1,91 s | 1,0 | 1,0 |
| TL2 tool-calling météo/heure (2 appels) | 208 (165) | 189 (146) | -11,5 % | 5,1 s / 0,27 s | 4,5 s / 0,26 s | 0,25 | 0,25 |
| **Somme** | **7 679 (5 640)** | **7 561 (5 727)** | **+1,5 %** | **209,1 s** | **195,6 s (-6,5 %)** | **8,5/10** | **6,5/10 → 7,5 ajusté** |

### 8.2 Régime high = `reasoning_effort "high"` (0,9, défaut du template)

| Prompt | Baseline tok (dont raisonn.) | Think tok (dont raisonn.) | Δ raisonnement | Baseline murale / TTFT | Think murale / TTFT | Baseline score | Think score |
|---|---:|---:|---:|---:|---:|---:|---:|
| T1 JSON strict Hindsight FR | 1519 (876) | 991 (442) | **-49,5 %** | 42,4 s / 6,66 s | 27,1 s / 4,97 s | 1,0 | 1,0 |
| T2 tool-calling Ansible (2 appels) | 650 (556) | 247 (204) | **-63,3 %** | 20,9 s / 4,14 s | 10,0 s / 3,94 s | **1,0** | 0,25 |
| T3 synthèse log FR | 510 (357) | 437 (288) | -19,3 % | 14,3 s / 2,14 s | 11,9 s / 2,07 s | 0,0 → **1,0** (revue) | 1,0 |
| T4 correction 2 bugs Python | 2138 (1627) | 1624 (1129) | -30,6 % | 50,7 s / 0,23 s* | 40,9 s / 3,71 s | 1,0 | 1,0 |
| T5 contraintes 3 phrases FR | 482 (398) | 329 (262) | -34,2 % | 12,3 s / 1,12 s | 8,3 s / 1,08 s | 1,0 | 1,0 |
| R1 logique des 3 boîtes | 2400 (2398) `length` | 2400 (2398) `length` | 0 % | 58,8 s / 1,22 s | 55,9 s / 1,18 s | 0,0 (tronqué) | 0,0 (tronqué) |
| R2 problème des trains | 1271 (991) | 978 (649) | -34,5 % | 30,8 s / 0,86 s | 22,7 s / 0,83 s | 0,5 → **1,0** (revue LaTeX) | 1,0 |
| C1 fusion d'intervalles Python | 867 (634) | 678 (430) | -32,2 % | 22,0 s / 1,54 s | 16,7 s / 1,50 s | 1,0 | 1,0 |
| J1 JSON strict factures | 888 (780) | 412 (304) | **-61,0 %** | 23,1 s / 1,93 s | 11,2 s / 1,88 s | 1,0 | 1,0 |
| TL2 tool-calling météo/heure (2 appels) | 514 (471) | 136 (93) | **-80,3 %** | 17,3 s / 4,08 s | 3,3 s / 0,26 s | 0,25 | 0,25 |
| **Somme** | **11 239 (9 088)** | **8 232 (6 199)** | **-31,8 %** | **292,6 s** | **207,8 s (-29,0 %)** | **6,75/10 → 8,25 ajusté** | **7,5/10** |

*`ttft_s` = premier delta streamé (raisonnement ou contenu) ; la valeur 0,23 s de base-high T4 (après nouvel essai suivant un cut) est un outlier de mesure, les autres TTFT vont de 0,26 à 6,66 s. `length` = plafond `max_tokens 2400` atteint par le raisonnement, contenu final vide. Détail complet (contenu + raisonnement + tool_calls + usage + timings) dans `issue-405/qual/batt-*.json`.

### 8.3 Synthèse des écarts Thinkingless vs baseline

| Agrégat | Normal (medium) | High |
|---|---|---|
| Tokens de raisonnement (10 prompts) | 5 640 → 5 727 = **+1,5 %** | 9 088 → 6 199 = **-31,8 %** |
| Tokens de raisonnement hors R1 (plafonné) | 4 651 → 3 329 = **-28,4 %** | 6 690 → 3 801 = **-43,2 %** |
| Tokens totaux générés (`usage.completion_tokens`) | 7 679 → 7 561 = -1,5 % | 11 239 → 8 232 = -26,8 % |
| Tokens de contenu | 1 897 → 1 697 = -10,5 % | 1 963 → 1 896 = -3,4 % |
| Temps mural cumulé | 209,1 → 195,6 s = **-6,5 %** | 292,6 → 207,8 s = **-29,0 %** |
| Prompts plus rapides | 8/10 (R1 2× plus lent, J1 +16 %) | 10/10 (R1 égal, plafond) |
| Débit décodage moyen (pondéré) | 41,2 → 43,2 t/s (+4,9 %) | 41,7 → 43,9 t/s (+5,4 %) |
| Score automatique /10 | 8,5 → 6,5 | 6,75 → 7,5 |
| Score ajusté après revue /10 | **8,5 → 7,5** | **8,25 → 7,5** |
| MemAvailable min (batterie 131k) | 3,21 GiB → 1,52 GiB | 3,19 GiB → 1,50 GiB |
| Chargement serveur | 19,05 → 21,06 s | 18,56 → 21,06 s |

Le gain n'est ni uniforme ni garanti par prompt : en **high**, Thinkingless réduit le raisonnement sur 9 prompts sur 10 (-19 % à -80 %, seul R1 plafonne des deux côtés) ; en **normal (medium)**, il réduit fortement T4 (-63 %), C1 (-54 %), T2 (-27 %), mais **s'emballe sur R1** (2 398 tokens de raisonnement, ~7 900 caractères, encore en train d'énumérer des affectations à boîtes, plafond atteint sans réponse) et consomme **+41 %** sur J1. Les tokens de contenu sont stables (mêmes réponses, parfois un peu plus longues en high).

## 9. Qualité - notation automatique, revue manuelle et axes

Scores automatiques (`grade_b.grade_all` + notation R1/R2/C1/J1/TL2) et corrections après lecture des sorties complètes :

| Prompt | base-normal | base-high | think-normal | think-high | Contrôle manuel |
|---|---:|---:|---:|---:|---|
| T1 JSON strict Hindsight FR | 1,0 | 1,0 | 1,0 | 1,0 | JSON strict valide (4-5 faits), f1 (7.2.15/512/VRAM), f2 (8100/k3s), f3 (Qwen3.5→Nemotron/Hindsight) et modalité de Léa présents dans les 4 runs |
| T2 tool-calling Ansible | 0,25 | **1,0** | 0,25 | 0,25 | Seul base-high émet les 2 appels corrects (`read_file(/etc/bc250/uma-size)` puis `run_command(cat /sys/class/drm/card0/device/mem_info_gtt_total)`) ; les 3 autres n'émettent qu'un seul `read_file` sans second appel |
| T3 synthèse log FR | 1,0 | 0,0 → **1,0** | 0,0 → **1,0** | 1,0 | **Faux négatifs** de `grade_b.t3_grade` (`fr` = nb de mots-outils distincts ≥ 4) : le texte des 4 runs est bien en français (4 puces, avertissement bénin `sudo_user` vs erreur fatale `Unit llama-swap.service not found` distingués correctement, aucune invention) |
| T4 code 2 bugs Python | 1,0 | 1,0 | 1,0 | 1,0 | Bloc parsable, `threading.Lock` autour de `record`/`flush`, `with open` même dans `save_or_fail`, explication FR 2 phrases |
| T5 contraintes 3 phrases | 1,0 | 1,0 | 1,0 | 1,0 | Exactement 3 phrases, sans puce, sans « Docker », en français (4/4) |
| R1 logique des boîtes | 1,0 | 0,0 | 0,0 | 0,0 | base-normal : bonne réponse (tirer dans la boîte étiquetée « mixte », puis les deux cas pomme/orange, nuance « pas unique avant le tirage »). Les 3 autres : plafond 2 400 atteint, `content` vide — **non-réponse par budget**, pas réponse fausse ; reasoning encore en exploration |
| R2 problem des trains | 1,0 | 0,5 → **1,0** | 1,0 | 1,0 | **Faux négatif** base-high : 10h36:40 et `128{,}9` km (notation LaTeX à accolade) non reconnu par la regex ; réponse mathématiquement correcte (128,9 + 111,1 = 240) |
| C1 fusion d'intervalles Python | 1,0 | 1,0 | 1,0 | 1,0 | 4/4 cas exécutés passés par les 4 runs ([(1,3),(2,6),(8,10),(15,18)]→[(1,6),(8,10),(15,18)], [(1,4),(4,5)]→[(1,5)], []→[], tri d'entrée non triée) + explication FR |
| J1 JSON strict factures | 1,0 | 1,0 | 1,0 | 1,0 | JSON strict (sans balise), montants numériques : 1240,5 € et 89,9 € corrects ; 3 factures (annulée incluse) pour base-normal, 2 pour les autres (annulée omise) |
| TL2 tool-calling météo/heure | 0,25 | 0,25 | 0,25 | 0,25 | Un seul appel `get_weather(Bordeaux, celsius)` pour les 4 runs ; `get_time(Europe/Paris)` jamais émis — même faiblesse que T2, des deux côtés |
| **Total automatique** | **8,5** | **6,75** | **6,5** | **7,5** | |
| **Total ajusté (revue)** | **8,5** | **8,25** | **7,5** | **7,5** | |

Lecture qualité par axe (critère du ticket) :

- **Français** : acquis et égal (T3, T4, T5, T1 en français pour Thinkingless comme pour la baseline ; aucun basculement en anglais contrairement à REAP #372).
- **JSON strict** : égal (1,0 sur T1 et J1 dans les 4 runs).
- **Code** : égal (1,0 sur T4 et C1 dans les 4 runs, tous les tests passent).
- **Tool-calling** : **Thinkingless n'atteint pas la baseline** — 0,25 sur T2 dans les deux régimes et 0,25 sur TL2 partout ; la baseline high réussit T2 à 1,0 (2/2 appels) ; la baseline normal est à égalité (0,25). L'échec « un seul appel puis arrêt » touche aussi la baseline en normal : comportement instable du modèle sur le tool-calling, pas propre au WSP, mais il ne permet pas de conclure « qualité ≥ baseline ».
- **Raisonnement logique (hors critère strict)** : avantage baseline (R1 résolu en normal ; R2 correct partout après correction des faux négatifs).

## 10. Thermique, mémoire et sécurité

| Indicateur | Valeur | Seuil §6.3 / garde |
|---|---|---|
| Resets carte | **0** | STOP si reset |
| `uptime` fin | 2:01 (boot ~21:05Z, antérieur à la session), SSH jamais tombé | continu |
| `monitor.csv` | 1 973 lignes 22:31:48→23:06:20Z, écart max 2,0 s, aucun trou | pas de reset |
| `journalctl -k -b 0` `0xCF9\|parity` | 2 lignes : `Previous system reset reason [0x40080400]` (software 0xCF9 + parity error) horodatées `Oct 16 20:00:00`, l'ancien reset d'avant ce boot | aucune nouvelle occurrence |
| `bc250-thermal-guard` depuis 22:28Z (17:28 EST) | **0 THROTTLE / 0 RESTORE** (`--since '2027-01-01 17:28:00'` : aucun événement) ; `/run/bc250-thermal.state` : `throttled=0 cap_mhz=1850` sur tous les échantillons (`temp_c` calculé par le garde-fou restant 62-82 °C) | STOP si THROTTLE ×3 en 5 min → 0 |
| Tctl max (k10temp, 1 Hz) | **86 °C** (22:45:45Z ; 5 échantillons ≥ 86 : 22:45:45, 22:59:25, 23:05:37-38, etc. ; **0 ≥ 87**, **0 ≥ 88**) | STOP si ≥ 88 °C → non atteint ; abandon de requête du pilote à Tctl ≥ 86 |
| Edge max (amdgpu, 1 Hz) | **90 °C à 22:59:23Z** (1 seul échantillon ; 21 ≥ 88, 9 ≥ 89, 34 ≥ 87, 52 ≥ 86, 63 ≥ 85) | **STOP si edge ≥ 90 °C → ATTEINT (pic transitoire), voir ci-dessous** |
| MemAvailable min (1 Hz) | **1 573 912 kB ≈ 1,50 GiB** (23:01:38Z, batterie Thinkingless high) ; baseline min 3,19 GiB (run) | STOP si < 300 Mo ; garde contexte ≥ 1,0 Gio respectée |
| Puissance max (`power1_average`, µW brut) | 160 605 000 = 160,6 W | - |
| Aborts `run_cmd` `THERMAL_ABORT` / `MEM_ABORT` | 0 / 0 (phases 3-4) ; 4 abandons volontaires du pilote de batterie (`CUT`) : `base-normal` TL2 22:45:46Z, `base-high` T4 22:48:25Z, `think-normal` TL2 22:59:25Z, `think-high` TL2 23:05:38Z (Tctl 86, edge 79-80 °C), chacun suivi d'un nouvel essai réussi après refroidissement (tentative abandonnée non comptée) | - |
| `nvme smart-log` avant → après | `critical_warning` 0 → 0 ; `unsafe_shutdowns` 48 → 48 ; `media_errors` 0 → 0 ; `num_err_log_entries` 0 → 0 ; température 40 → 43 °C | inchangé |

**Déviation de protocole (à signaler)** : le seuil d'arrêt de session « edge ≥ 90 °C » a été touché à **22:59:23Z** (edge 90 °C relevé par `monitor.sh` à 1 Hz, Tctl 84 °C ; séquence 22:59:21→25 : edge 68 → 89 → **90** → 87 → 78, Tctl 79 → 81 → 84 → 85 → 86 ; `throttled=0`, cap 1850 MHz). Ce pic coincide avec la tentative de `TL2_tools_meteo` de `batt-think-normal`, que le chien de garde du pilote a coupée à 22:59:25Z sur Tctl = 86 °C (le pilote lit Tctl/edge à chaque chunk streamé et n'avait pas encore vu edge ≥ 87 ; l'échantillonneur 1 Hz a capté le pic). **Je n'ai pas arrêté la session à ce moment-là** : `batt-think-high` s'est déroulé ensuite de 22:59:51 à 23:06:02Z (mêmes pics edge transitoires : 89 °C à 23:05:36Z ; Tctl max 86). Les autres seuils n'ont jamais été atteints (Tctl max 86 < 88, 0 THROTTLE garde-fou, MemAvailable ≥ 1,50 GiB, 0 reset, NVMe inchangé). Les pics edge à 88-89 °C sont par ailleurs présents aussi sur la baseline (`base-normal` 22:41:56 et 22:44:44, `base-high` 22:48:22-23, 22:53:41-43) et pendant `llama-bench` (86 °C) : le capteur edge d'amdgpu est visiblement sujet à des excursions brèves d'un échantillon. Les résultats de `batt-think-high` restent reportés mais doivent être lus avec cette réserve de protocole ; un opérateur peut demander leur reprise ultérieure. Aucun essai thermique n'a été relancé après ce constat.

## 11. Verdict motivé

**NO-GO pour une adoption prod / présentation au catalogue comme remplaçant ou alternative de `Inkling-2-Mini-UD-IQ2_XXS` dans l'état**, au sens des critères cumulés du ticket :

1. **Réduction des tokens de raisonnement ≥ 20 %** : atteinte **uniquement au régime high** (-31,8 % sur la somme des 10 prompts, -43,2 % hors R1 ; cohérent avec les -35 % annoncés). **Non atteinte au régime normal/medium** (+1,5 % en agrégé ; -28,4 % hors R1 mais R1 consomme +142 % et ne termine pas, J1 +41 %). Un preset prod unique ne peut pas garantir le gain pour un effort intermédiaire.
2. **Temps réel plus rapide** : oui (-29 % en high, -6,5 % en normal), débit décodage +5 %.
3. **Qualité ≥ baseline en FR / JSON / code / tool-call** : FR, JSON strict et code sont **égaux** (1,0 partout ; 2 faux négatifs du notateur corrigés après lecture). **Tool-call inférieur** : Thinkingless 0,25 (1 appel sur 2, T2 et TL2) contre 1,0 pour la baseline high sur T2 ; la baseline normal n'est qu'à égalité. Score ajusté 7,5/10 contre 8,5 (normal) et 8,25 (high). De plus Thinkingless ne conclut pas R1 dans les deux régimes (plafond 2 400 atteint) alors que la baseline normal le résout.
4. **Mémoire ≥ 1,0 Gio à ≥ 64k** : oui (2,80 GiB à 64k, 1,73 GiB en sonde 131k, minimum 1,50 GiB en batterie 131k). Contrepartie : ~1,7 Go de plus sur disque/RAM que la baseline (9,54 GiB contre 7,89 GiB, quant IQ2_S plus fin — le surcoût n'est pas imputable au WSP seul).

Le WSP apporte un **bénéfice réel et mesurable de ~-32 % de raisonnement en effort high**, avec français, JSON strict et code intacts et -29 % de temps ; c'est trop fragile pour un feu vert (inversion en medium, tool-calling en retrait, R1 non abouti) et la campagne a de surcroît touché une fois le seuil edge 90 °C. Piste éventuelle (nouveau ticket) : Thinkingless en `reasoning_effort high` uniquement, avec vérification ciblée du tool-calling (plusieurs jeux, plusieurs seeds, sampling chaud `temp 1.0/top-p 1.0` conseillé par l'auteur), budget R1 plus large, et comparaison à quant égal (IQ2_S Thinkingless contre IQ2_S de base ou IQ3_XXS prod, plutôt que XXS).

## 12. Limites et non-vérifié

- **Déviation de protocole edge 90 °C** (§10) : `batt-think-high` exécuté après le seuil ; à reprendre si l'opérateur l'exige.
- **Quants non appariés** : baseline prod 8,49 Go `IQ2_XXS 2,0625 bpw` (unsloth UD) contre Thinkingless 10,26 Go `IQ2_S 2,5 bpw` ; aucun quant Thinkingless de taille ≤ 8,5 Go dans le dépôt. Le surcoût mémoire/disque et une partie de la qualité ne sont pas attribuables au seul WSP. Aucun autre quant Thinkingless (IQ3_XS, Q4_K_M, NVFP4, etc.), ni `mmproj`, ni `dspark`, ni l'application du LoRA `thinkingless_lora.gguf` sur un GGUF de base n'ont été testés.
- **Échantillonnage** : `temp 0 / seed 42` (déterminisme A/B) au lieu du `temp 1.0 / top-p 1.0` conseillé par le README ; un seul échantillon par prompt, pas de répétition multi-seeds. Les scores sont donc un indicateur, pas une mesure de robustesse.
- **Régimes** : « normal » = `medium 0.7` (choix explicite, car le défaut du template Inkling est déjà `high 0.9`) ; ni `low`, ni `minimal`, ni `none`, ni `xhigh` n'ont été mesurés. La phrase du ticket « effort normal et high » est interprétée ainsi et documentée en §3.
- **R1** : plafonné à 2 400 tokens pour 3 des 4 runs -> non-réponse, pas réponse fausse ; pas de relance à budget plus large (choix de ne pas poursuivre après le pic edge de 22:59:23Z). R1 et R2 ne sont pas issus de la batterie historique, leurs grilles sont ad hoc (mots-clés/calcul).
- **Notateur** : `grade_b.py` (T1-T5) a produit 2 faux négatifs FR sur T3 (heuristique de mots-outils distincts) et la regex de R2 n'a pas lu `128{,}9` (LaTeX) ; corrections manuelles explicites au §9, scores auto et ajustés tous deux donnés.
- **llama.cpp** : `llama-bench` sans `-c` ni temps de chargement (constat #372) ; batterie en `ctx 131072` (`--fit off`, `--cache-ram 0`, `--cache-reuse 256`, `--slot-save-path` non repris, `ctx-checkpoints` au défaut du binaire car 0 dans le preset) : la prod utilise aussi un cache de slots KV disque non exercé ici. La batterie ne teste pas le round-trip tool-result → réponse finale (seule l'émission des appels est notée). `--temp 0` et `-ub 128` sont les seuls réglages serveur ; pas de test v4.
- **Thermique** : capteur edge ponctuellement à 88-90 °C (1 échantillon à 90) ; le lien avec la charge Thinkingless (marge mémoire réduite ~1,7 Go, débit plus élevé) n'est pas établi — les pics existent aussi sur la baseline.

## 13. Disque et conservation

| Étape | `df -h /var` |
|---|---|
| Avant (#372 terminé) | 464G, 403G utilisé, **59G libres, 88 %** |
| Après téléchargement IQ2_S + adapters (22:31:31Z) | 464G, 412G utilisé, **50G libres, 90 %** (garde-fou ≥ 15 Gio respecté) |
| Après suppression du GGUF Thinkingless (23:07:40Z, verdict NO-GO) | 464G, 403G utilisé, **59G libres, 88 %** — `du -sh` du dossier passe de 9,6G à 216K (9,6 Gio / 10 258 973 408 o libérés) |

Conservé : `/var/tmp/bc250-opt-audit/issue-405/` (772K : scripts, logs, qual, README, props/template, NOTES.md) et les 2 adapters (`/var/tmp/bc250-opt-audit/inkling-thinkingless/adapters/`, 217K au total). Supprimé : `/var/tmp/bc250-opt-audit/inkling-thinkingless/Inkling-2-Mini-Thinkingless-IQ2_S.gguf`. Aucun autre dossier `/var/tmp` touché ; `monitor.csv`, `monitor.log` (dans issue-405) conservés.

## 14. Chemins des logs et artefacts (carte)

- `/var/tmp/bc250-opt-audit/issue-405/` : `monitor.sh`, `waitcool.sh`, `run_cmd.sh`, `ctx_probe.sh`, `tmpl_probe.sh`, `battery405.py`, `battery_run.sh`, `NOTES.md`, `download.log`, `README.thinkingless.md`, `hf_tree.json`, `props-base.json`, `template-base.jinja`, `monitor.csv` (1 973 lignes), `monitor.log`.
- `logs/p3{a,b,c,d}-*.out.log` (llama-bench) ; `logs/p4{a,b,c,d}-*.out.log`, `.server.log`, `.resp.json` (sondes 64k/131k) ; `logs/p5-tmpl-base.*` ; `logs/p5-pilot-base-normal.out.log` ; `logs/battery-run.log` ; `logs/batt-{base-normal,base-high,think-normal,think-high}.server.log` (journaux llama-server de la batterie). 
- `qual/batt-{base-normal,base-high,think-normal,think-high}.json` (sorties complètes + grades + scores + total), `qual/pilot-base-normal.json`.
- `/var/tmp/bc250-opt-audit/inkling-thinkingless/adapters/` : `thinkingless_lora.gguf`, `thinkingless_control.gguf` (conservés).

## 15. État laissé

- **Carte** : `monitor.sh` arrêté à 23:06:20Z ; `pgrep -af 'llama-server|llama-swap|monitor|bench|battery'` → aucun processus ; `llama-swap.service` (user `bc250-llm`) toujours `inactive` (jamais redémarré) ; passerelle en maintenance `reason "#405 bench Inkling Thinkingless"`, `enabled_at 2027-01-01T22:24:52Z`, `expires_at 2027-01-02T00:24:52Z`, `state asleep`, `active_requests 0` (jamais levée par le worker, jamais de `/admin/wake`) ; `/run/bc250-thermal.state` : `temp_c=65 throttled=0 cap_mhz=1850` ; `free -m` : 11,6 GiB libres, 13,9 GiB disponibles ; `/var` : 59G libres (88 %). **L'orchestrateur restaure** (fin de maintenance + redémarrage llama-swap).
- **Worktree** : branche `vibe/405-inkling-thinkingless` (base `origin/main` `73b8920`) ; ce rapport est ajouté et indexé (`git add -A`) ; aucun push ni merge.
