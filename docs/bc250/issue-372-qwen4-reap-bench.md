# #372 - Banc Qwen4-35B-A3B REAP 20B (IQ4_XS / Q4_K_M, sans table PLE) contre Qwen4-35B-A3B-UD-IQ1_S et Qwen3.6-35B-A3B-UD-IQ2_XXS sur la BC-250

## 0. Synthèse - verdict **NO-GO**

Le dépôt `verycoololiver/Qwen4-35B-A3B-REAP-20B-12GB-GGUF` (Qwen4 TableFree élagué REAP 256→128 experts routés, ~19,36 B paramètres, 3 B actifs, un seul fichier GGUF sans sidecar PLE) **tient toutes ses promesses de vitesse et de mémoire** sur la BC-250 : `pp512` 892,94 t/s (contre 499,24 pour IQ1_S, **+79 %**), `tg128` 79,50 t/s (contre 76,43, +4 %), 9,87 Gio sur disque au lieu de 19,80, chargement en ~17-20 s au lieu de ~29 s, et un contexte 65 536 avec KV `q8_0/q4_0` qui laisse encore 3,0 Gio de `MemAvailable` (le preset prod de IQ1_S est plafonné à 32k ; en sonde courte IQ1_S laisse toutefois davantage de marge à 32k — 4,82 GiB après requête — et charge aussi 64k, voir §6). Aucun incident matériel : 0 reset, 0 THROTTLE, edge max 86 °C, Tctl max 78 °C, `MemAvailable` min 2,05 Gio.

En revanche, **la qualité se casse** sur la batterie qualitative 5/5 identique à celle des campagnes précédentes (`/var/tmp/bench-loyal-217`, prompts et notateur inchangés) : **REAP IQ4_XS 1,25/5**, **REAP Q4_K_M 1,25/5**, contre **Qwen4-35B-A3B-UD-IQ1_S (preset prod) 4,25/5** dans la même session. Les deux quants REAP répondent **en anglais** aux prompts français T3 (synthèse), T4 (code + explication) et T5 (contraintes), et T1 perd la modalité (« Léa souhaite peut-être… ») qui faisait le 1,0 de IQ1_S. Le critère GO du ticket (≥ 4,5/5 FR/tool-call) n'est donc pas seulement manqué : REAP est **3 points sous la référence prod**. La LoRA Cyber (qui touche les experts routés) ne se charge plus (compteur d'experts incorrect) ; Pi-Hermes-Concise et omp-v3 se chargent.

**Décision : NO-GO pour REAP IQ4_XS et Q4_K_M comme remplaçant de Qwen4 IQ1_S. Les fichiers téléchargés (~21 Gio) ont été supprimés** (§11-12) ; logs et ce rapport sont conservés.

## 1. Autorisation et cadre

- Décision opérateur du 31/12/2026 sur #359 : GO protocole complet encadré (fenêtre de maintenance, une variable à la fois, critères d'arrêt §6.3) ; commentaire Kanzo du 31/12 11:12 : « Ce ticket peut être repris par l'orchestrateur ».
- Fenêtre de maintenance ouverte par l'orchestrateur le 01/01/2027 à 21:55:34Z (`reason "#372 bench Qwen4 REAP"`, expiration 23:55:34Z), `llama-swap.service` (unité user `bc250-llm`, uid 1002) arrêtée, `active_requests=0`. Le worker n'a **ni levé la maintenance, ni redémarré llama-swap, ni appelé `/admin/wake`**, ni modifié aucun défaut du rôle, la config de prod, le service ou `/var/lib/bc250/models`.
- Matériel : BC-250 (AMD BC-250 / RADV GFX1013, APU UMA `gtt_total` 15 194 MB), noyau et pile identiques à la prod, binaire **v3** `/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3/` (`version: 1.2.0-dev (build 1, commit ca717f3)`, Vulkan).
- Travail dans le worktree `vibe/372-qwen4-reap-bench` (base `origin/main` `5d61c34`), dossier carte `/var/tmp/bc250-opt-audit/issue-372/`.

## 2. Chronologie UTC (2027-01-01)

| Heure UTC | Événement |
|---|---|
| 22:02:53 | Pré-vol : carte saine, `llama-swap` arrêté, aucun `llama-server`, `/var` 17G libres (97 %), uptime 57 min |
| 22:03:00-22:03:34 | Nettoyage /var (glimmer-lab 27G, bench-dory2 16G, cadence gguf 5,3G ; somme des `du -sh` 48,3 G) → 59G libres (88 %), delta `df` mesuré 42 G (écart non réconcilié, voir §12) ; création `issue-372/`, `models-hf/` |
| 22:04:14-22:04:23 | `monitor.sh` 1 Hz démarré (redémarré une fois après tentative de correction cosmétique de `sclk`) ; `waitcool.sh`, `run_cmd.sh` validés `bash -n` |
| 22:03:34-22:05:25 | Téléchargement IQ4_XS (103 s, 10 611 594 240 o) + 3 petits fichiers du dépôt ; SHA-256 vérifié |
| 22:05:47-22:06:14 | `llama-bench` `p3a-reap-iq4xs` |
| 22:06:23-22:07:02 | `llama-bench` `p3b-qwen4-iq1s` |
| 22:07:08-22:07:35 | `llama-bench` `p3c-qwen36-iq2xxs` |
| 22:05:41-22:07:31 | Téléchargement Q4_K_M en parallèle de p3a-p3c (109 s, 11 916 554 496 o), SHA-256 vérifié ; contention CPU/IO possible avec les runs p3a-p3c, voir §10 |
| 22:07:55-22:08:21 | `llama-bench` `p3d-reap-q4km` |
| 22:08:50-22:10:19 | Probes contexte long REAP : 32k q8_0/q4_0, 64k q8_0/q4_0, 64k q4_0/q4_0 |
| 22:10:26-22:11:40 | Probes IQ1_S flags prod : 32k q4_0/q4_0, puis 64k q4_0/q4_0 |
| 22:12:24-22:13:09 | Batterie qualitative `p5a` REAP IQ4_XS → 1,25/5 |
| 22:14:19-22:15:17 | Batterie qualitative `p5b` Qwen4 IQ1_S → 4,25/5 |
| 22:15:22-22:16:09 | Batterie qualitative `p5c` REAP Q4_K_M → 1,25/5 |
| 22:16:20-22:17:26 | Phase LoRA `p6` (3 LoRA prod sur REAP IQ4_XS) |
| 22:17:48 | `monitor.sh` arrêté ; relevés finaux (uptime 1:13, aucun processus de test, NVMe, df) ; suppression de `models-hf/` |

Session cumulée ≈ 15 min de campagne (22:02:53 → 22:17:50Z), très en deçà des 2 h de #359 et de la limite 23:30Z.

## 3. Instrumentation

- `issue-372/monitor.sh` : 1 Hz en tâche de fond, `>>` + `sync` par ligne, `issue-372/monitor.csv` (708 lignes, 22:04:23Z → 22:17:48Z, écart max 8 s entre lignes, aucun échantillon `throttled != 0`). Colonnes : `utc,edge_c,tctl_c,vddgfx_v,vddnb_v,sclk_mhz,power_w,pwm1,pwm2,rpm,memavail_kb,thermal_state`. Capteurs : `hwmon2` amdgpu (`temp1_input` edge, `in0_input` VDDGFX ≈ 0,79 V, `in1_input` ≈ 1,0-1,1 V, `power1_average`), `hwmon3` k10temp Tctl, `hwmon1` nct6687 (pwm1/pwm2, rpm = max fan*), `/proc/meminfo` MemAvailable, `/run/bc250-thermal.state`. **Défauts cosmétiques connus** : `power_w` contient la valeur brute en µW (max observé 164 546 000 = 164,5 W) ; `sclk_mhz` colle l'index d'état DPM à la fréquence quand l'état > 0 (ex. `11850` = état 1 à 1850 MHz ; l'état 0 donne `01000` = 1000 MHz) ; CSV commençant à 22:04:23Z (redémarrage). Les colonnes thermiques et mémoire ne sont pas affectées.
- `issue-372/waitcool.sh` : attend edge ≤ 66 °C et Tctl ≤ 80 °C (timeout 420 s), appelé avant chaque run.
- `issue-372/run_cmd.sh <timeout_s> <label> -- <cmd>` : waitcool, `timeout -k 5`, échantillonnage 1 Hz max_edge / max_tctl / min_avail, `THERMAL_ABORT` si edge ≥ 87 °C ou Tctl ≥ 86 °C, `MEM_ABORT` si MemAvailable < 300 Mo, lignes `START`/`END` UTC dans `issue-372/monitor.log` (26 lignes, 13 runs, tous `rc=0`, aucun abort), sortie par label dans `issue-372/logs/<label>.out.log`.
- `issue-372/ctx_probe.sh` : `llama-server` éphémère (port 18082 REAP, 18083 IQ1_S, jamais 8080), `--fit off -fa on -ngl 999 -ub 512 -b 2048 -t 6 --jinja --temp 0 -s 42 --parallel 1 --cache-ram 0 --metrics`, attente `/health`, mesure du temps de chargement, une requête FR courte (64 `max_tokens`, `enable_thinking:false`), kill par trap.
- `issue-372/lora_test.sh` : même serveur + `--lora <fichier>` (ctx 4096), attente `/health` 150 s, requête de 12 jetons si prêt, kill.

## 4. Téléchargements (dépôt `verycoololiver/Qwen4-35B-A3B-REAP-20B-12GB-GGUF`, API `tree/main` consultée le 01/01)

| Fichier | Taille attendue (API) | Taille locale | SHA-256 local | SHA-256 LFS dépôt | Débit / durée |
|---|---:|---:|---|---|---|
| `qwen4-35b-a3b-reap-20b-12gb-iq4_xs.gguf` | 10 611 594 240 | 10 611 594 240 | `2ba762dcf8dbb005558115cce845f37080051a83777a9481e2908da73c9647ac` | identique | ~103 Mo/s, 103,1 s |
| `qwen4-35b-a3b-reap-20b-12gb-q4_k_m.gguf` | 11 916 554 496 | 11 916 554 496 | `1099b2498dbf59a27a64e19173ef9964e0ece2ea3dd4cc6c805b977fbc9a47df` | identique | ~109 Mo/s, 109,1 s |

HTTP 200, `curl -L --fail --retry 3`, `download.log` dans `issue-372/`. Petits fichiers récupérés dans `issue-372/` : `README.md`, `eval_results.json`, `gpu_bench_results.json`, `hf_tree.json`. Les hachages locaux correspondent au `oid` LFS de l'API HF et au `sha256` publié dans `eval_results.json` du dépôt. Les fichiers ont été supprimés après verdict NO-GO (§11-12).

Note dépôt : le README annonce sur Tesla T4 `pp512` ~1121 / `tg128` ~55 pour IQ4_XS ; le `--lora` « live » n'y est revendiqué que pour Q4_K_M avec des LoRA de l'auteur (dont un « coding-agent »), pas pour les LoRA prod ni pour IQ4_XS.

## 5. `llama-bench` (binaire v3 `ca717f3`, Vulkan)

Flags communs du ticket : `-p 512 -n 128 -r 2 -ub 512 -ctk q8_0 -ctv q4_0 -fa on -ngl 999 -t 6` (`-fa on` accepté tel quel). `llama-bench` de ce binaire **n'a pas d'option `--fit`** (seulement `-fitt`, défaut off) **ni de `-c/--ctx-size`**, et **n'imprime pas de temps de chargement** : « murale » = START→END `run_cmd` (chargement + bench, hors waitcool), « chargement » = temps `llama-server` mesuré en phase 4/5 pour le même modèle (non mesuré pour Qwen3.6).

| Run | Modèle | Taille / params | Reduction | pp512 (t/s) | tg128 (t/s) | Murale | max edge | max Tctl | min MemAvailable |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| `p3a-reap-iq4xs` | REAP IQ4_XS | 9,87 GiB / 19,36 B | Vulkan, 999, q8_0/q4_0, fa 1 | **892,94 ± 11,59** | **79,50 ± 0,06** | 27 s | 85 °C | 76 °C | 3 394 208 kB (3,24 GiB) |
| `p3b-qwen4-iq1s` | Qwen4 IQ1_S (+ `-lm mmap -lzm on -ot per_layer_token_embd=CPU`) | 19,80 GiB / 56,38 B | idem | **499,24 ± 8,65** | **76,43 ± 1,58** | 39 s | 82 °C | 75 °C | 4 669 372 kB (4,45 GiB) |
| `p3c-qwen36-iq2xxs` | Qwen3.6 IQ2_XXS | 10,01 GiB / 34,66 B | idem | **787,49 ± 1,68** | **108,64 ± 0,79** | 27 s | 83 °C | 76 °C | 3 359 356 kB (3,20 GiB) |
| `p3d-reap-q4km` | REAP Q4_K_M | 11,09 GiB / 19,36 B | idem | **845,84 ± 2,90** | **83,68 ± 0,21** | 26 s | 80 °C | 72 °C | 2 159 496 kB (2,06 GiB) |

Lecture : REAP IQ4_XS est le plus rapide en prefill (+79 % vs IQ1_S, +13 % vs Qwen3.6) et dépasse IQ1_S en décodage (+4 %), tout en pesant moitié moins sur disque. Q4_K_M est légèrement plus lent que IQ4_XS (~-5 % prefill, +5 % décodage) mais consomme ~1,2 Gio de plus (`min_avail` 2,06 GiB contre 3,24). Qwen3.6 IQ2_XXS reste le plus rapide en décodage (108,64 t/s). IQ1_S : le preset prod utilise `q4_0/q4_0` ; le bench du ticket impose `q8_0/q4_0`, écart à garder en tête pour comparer au débit prod.

## 6. Contexte long (probes `llama-server`, génération courte)

| Probe (logs `issue-372/logs/<label>.*`) | Modèle / flags | ctx / KV | Chargement | MemAvailable après chargement | MemAvailable après requête (min) | gtt_used max | edge / Tctl max | Décodage | Langue de réponse |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| `p4a-reap-32k-q8q4` | REAP IQ4_XS | 32768, q8_0/q4_0 | 19,01 s | 3 803 072 kB (3,63 GiB) | 3 587 732 kB (3,42 GiB) | 10 091 MB | 64 / 64 °C | 51,2 t/s | anglais |
| `p4b-reap-64k-q8q4` | REAP IQ4_XS | 65536, q8_0/q4_0 | 17,59 s | 3 369 840 kB | **3 162 224 kB (3,02 GiB)** | 10 520 MB | 66 / 64 °C | 51,9 t/s | anglais |
| `p4c-reap-64k-q4q4` | REAP IQ4_XS | 65536, q4_0/q4_0 | 16,51 s | 3 686 744 kB | 3 430 168 kB (3,27 GiB) | 10 214 MB | 68 / 66 °C | 54,3 t/s | anglais |
| `p4d-iq1s-32k-q4q4` | IQ1_S, flags prod | 32768, q4_0/q4_0 | 28,98 s | 5 318 728 kB | 5 056 324 kB (4,82 GiB) | 8 673 MB | 70 / 66 °C | 45,5 t/s | français |
| `p4e-iq1s-64k-q4q4` | IQ1_S, flags prod | 65536, q4_0/q4_0 | 22,16 s | 5 078 008 kB | 4 839 412 kB (4,61 GiB) | 8 905 MB | 71 / 65 °C | 45,9 t/s | français |

- REAP IQ4_XS tient **65 536 en q8_0/q4_0 avec ≥ 3,0 Gio de marge** (minimum 3 162 224 kB, au-dessus du garde-fou 1,0 Gio), chargé en 16,5-19,0 s ; le KV q4_0/q4_0 ajoute ~0,25 Gio de marge supplémentaire.
- IQ1_S (flags prod `-lm mmap -lzm on -ot per_layer_token_embd=CPU`, `q4_0/q4_0`) charge et génère **aussi** à 65 536 dans ce test court, avec 4,61 GiB de marge : le plafond 32k du preset prod est une choix conservateur, pas une butée mémoire mesurée ici. À ne pas confondre avec une validation de prefill long (voir §10).
- Réponses : REAP répond en **anglais** aux requêtes françaises courtes ; IQ1_S répond en français.

## 7. Batterie qualitative 5/5

Batterie **identique** à `/var/tmp/bench-loyal-217/bench_loyal.py` (prompts T1 JSON strict Hindsight FR avec pièges f1/f2/f3 + modalité Léa, T2 tool-calling 2 appels `read_file` + `run_command`, T3 synthèse de log Ansible en 4 puces FR distinguant l'avertissement bénin de l'erreur fatale, T4 correction Python race condition + fuite de fd avec explication FR, T5 exactement 3 phrases FR sans puce ni « Docker ») et **même notateur** `grade_b.py`, copiés/adaptés dans `issue-372/bench_qual.py` (seuls le binaire, les ports, les modèles et les flags changent ; `temperature=0, seed=42, enable_thinking=false, max_tokens` inchangés). Sorties brutes complètes : `issue-372/qual/qual-<label>.json`, notes : `issue-372/qual/grade-<label>.txt`, requêtes serveur : `issue-372/qual/server-<label>.log`. Serveurs éphémères tués par le script à chaque run (vérifié `pgrep` après chaque run).

| Modèle / flags | ctx / KV | Chargement | TTFT méd. | tps méd. | max edge | max Tctl | min MemAvailable (run_cmd) | T1 JSON FR | T2 tools | T3 synthèse | T4 code | T5 contraintes | **Total** |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| REAP IQ4_XS | 32768, q8_0/q4_0 | 19,56 s | 0,89 s | 70,7 | 86 °C | 78 °C | 3 528 188 kB (3,36 GiB) | 0,0 | 0,25 | 0,0 | 0,5 | 0,5 | **1,25/5** |
| REAP Q4_K_M | 32768, q8_0/q4_0 | 21,56 s | 0,93 s | 72,5 | 83 °C | 78 °C | 2 148 040 kB (2,05 GiB) | 0,0 | 0,25 | 0,0 | 0,5 | 0,5 | **1,25/5** |
| Qwen4 IQ1_S (flags prod : `-lm mmap -lzm on -ot per_layer_token_embd=CPU`) | 32768, q4_0/q4_0 | 29,14 s | 1,22 s | 67,5 | 80 °C | 78 °C | 4 936 752 kB (4,71 GiB) | 1,0 | 0,25 | 1,0 | 1,0 | 1,0 | **4,25/5** |

Flags serveur communs : `--fit off -fa on -ngl 999 -ub 512 -b 2048 -t 6 --jinja --temp 0 -s 42 --parallel 1 --cache-ram 0 --metrics` (port 18082 pour REAP, 18083 pour IQ1_S). Décodage mesuré pendant la batterie : REAP IQ4_XS 67,5-72,0 t/s, REAP Q4_K_M 62,2-74,9 t/s, IQ1_S 55,3-68,5 t/s.

Détail par test (critères et score de `grade_b.py`) :

- **T1 (JSON strict Hindsight FR)** - REAP IQ4_XS et Q4_K_M : 0,0. JSON strict valide, 4 faits, f2 (« 8100 » + « k3s ») et f3 (Qwen3.5/Nemotron/Hindsight) présents, mais **f1 absent** (7.2.15 + 512 + VRAM) et **modalité de Léa absente** (`amb=False`, pas de transformation en fait certain non plus). IQ1_S : 1,0, les 4 critères vrais, JSON strict, 441 jetons générés.
- **T2 (tool-calling)** - les trois modèles : 0,25. Un **seul** appel `read_file` émis, chemin/arguments non conformes, pas de second appel `run_command`, `finish_reason=tool_calls`, 33 jetons. C'est un échec **commun** aux trois modèles dans ces conditions (le notateur exige exactement deux appels corrects) ; il plafonne IQ1_S à 4,25 et montre que cette batterie/serveur ne permet pas d'atteindre 4,5 ici, même pour la référence prod.
- **T3 (synthèse FR)** - REAP IQ4_XS et Q4_K_M : 0,0. 3 puces, l'avertissement bénin (deprecated `sudo_user`) et l'erreur fatale (unité `llama-swap.service` introuvable) sont correctement distingués, mais la synthèse est **rédigée en anglais** (`fr=False`). IQ1_S : 1,0, 4 puces en français.
- **T4 (code)** - REAP IQ4_XS et Q4_K_M : 0,5. Bloc Python parsable, verrou et fermeture de descripteur corrigés (`lock=True, fd=True`), mais **explication en anglais** (`fr_expl=False`). IQ1_S : 1,0 (code + explication FR).
- **T5 (contraintes)** - REAP IQ4_XS et Q4_K_M : 0,5. Exactement 3 phrases, sans puce, sans « Docker », mais **en anglais** (ex. « La localisation of the server ensures that sensitive data remains under the direct control… »). IQ1_S : 1,0, 3 phrases FR.

Diagnostic : la régression REAP n'est pas un problème de format (JSON strict et structure des puces/phrases sont respectés, le code est correct) mais une **perte du français** (3 tests sur 5 basculent en anglais, sur les deux quants REAP, de façon reproductible) et une perte de nuance de modalité en T1. C'est cohérent avec l'origine du modèle : `gr0010/Qwen4-35B-A3B-TableFree` a retiré la table PLE (mémoire lexicale n-gram de 41 Go) et REAP a élagué 50 % des experts routés sur un calibrage majoritairement anglais (coding/math/general) ; le README du dépôt admet une perte de rappel factuel longue traîne. La LoRA française « Multilingual-Fix » citée par le README n'a pas été testée.

**Critère GO du ticket** : ≥ 4,5/5 FR/tool-call → REAP IQ4_XS 1,25/5, REAP Q4_K_M 1,25/5 : **non atteint, de loin** ; référence prod IQ1_S 4,25/5 dans la même batterie.

## 8. LoRA Qwen4 sur REAP IQ4_XS (`p6-lora-reap`, 22:16:20-22:17:26Z, ctx 4096, q8_0/q4_0, port 18082 ; logs `issue-372/logs/p6-lora-*.server.log`)

| LoRA prod | Taille | Résultat | Message / preuve |
|---|---:|---|---|
| `Qwen4-35B-A3B-Cyber-LoRA.gguf` | 74 388 064 o | **ÉCHEC au chargement** (serveur mort en 16,5 s, jamais `/health`) | `E llama_adapter_lora_init_from_file_ptr: failed to apply lora adapter: tensor 'blk.10.ffn_down_exps.weight' has incorrect expert count (hint: maybe wrong base model?)` puis `failed to load lora adapter` / `failed to create_context` / `exiting due to model loading error` |
| `Qwen4-35B-A3B-Pi-Hermes-Concise-LoRA-f16.gguf` | 100 301 984 o | **Chargement accepté**, `/health` 200 en 18,0 s, génération de 12 jetons OK (41 jetons au total, 3,3 s) | aucun avertissement/erreur LoRA dans le log ; réponse consommée par `reasoning_content` (44 car., `content` vide) car `enable_thinking` non désactivé dans ce test court |
| `Qwen4-35B-A3B-omp-v3-lora-f16.gguf` | 50 167 424 o | **Chargement accepté**, `/health` 200 en 17,0 s, génération de 12 jetons OK (41 jetons, 2,6 s) | aucun avertissement/erreur LoRA ; `reasoning_content` 47 car. |

Interprétation : la LoRA Cyber touche les tenseurs d'experts routés (`ffn_down_exps`) et échoue comme attendu sur un modèle à 128 experts au lieu de 256 ; Pi-Hermes-Concise et omp-v3 ne touchent pas les experts routés et se chargent. Limite : test de **chargement seulement** (12 jetons), aucune évaluation de qualité des LoRA sur REAP. Note : le résultat LoRA ne change pas le verdict, dominé par la qualité du modèle de base.

## 9. Sécurité matérielle et mémoire (fenêtre 22:02:53 → 22:17:50Z)

| Indicateur | Valeur | Seuil / attendu |
|---|---|---|
| Resets carte | **0** | STOP si reset |
| Continuité `monitor.csv` | 708 lignes, 22:04:23 → 22:17:48Z, écart max 8 s, aucun trou > 8 s | pas de reset |
| `uptime` fin de session | 1:13 (boot ~21:05Z, antérieur à la session) | continu |
| `journalctl -k -b 0 \| grep -iE '0xCF9\|parity'` | 2 lignes, seulement `Previous system reset reason [0x40080400]` (software 0xCF9 + parity error) horodatées `Oct 16 20:00:00`, soit l'ancien reset d'avant ce boot | aucune nouvelle occurrence |
| `bc250-thermal-guard` depuis 22:00Z (17:00 EST) | `--since '2027-01-01 17:00:00'` : *No entries* → **0 THROTTLE / 0 RESTORE** pendant la session ; les 22 événements du boot 0 datent de 16:55:59-16:57:59 EST (21:55-21:57Z), avant la session | 0 THROTTLE pendant les essais |
| Edge max (monitor 1 Hz) | **86 °C** (22:06:08Z, et run `p5a` ; 85 °C run `p3a`) | arrêt session si ≥ 90 °C ; abort run si ≥ 87 °C |
| Tctl max (monitor 1 Hz) | **78 °C** (22:12:58Z, 22:15Z, 22:16Z) | arrêt si ≥ 88 °C ; abort run si ≥ 86 °C |
| MemAvailable min (monitor 1 Hz) | **2 147 544 kB ≈ 2,05 GiB** (22:15:56Z, batterie REAP Q4_K_M ; `run_cmd` min 2 148 040 kB) | arrêt si < 300 Mo ; garde contexte ≥ 1,0 Gio respectée (min contexte REAP 64k : 3,02 GiB) |
| Puissance max (`power1_average`) | 164,5 W | - |
| Aborts `THERMAL_ABORT` / `MEM_ABORT` | 0 / 0 | - |
| `nvme smart-log` avant → après | `critical_warning` 0 → 0 ; `unsafe_shutdowns` 48 → 48 ; `media_errors` 0 → 0 ; `num_err_log_entries` 0 → 0 ; température 40 → 40 °C ; `percentage_used` 0 % | inchangé |
| `/run/bc250-thermal.state` fin | `temp_c=58 throttled=0 cap_mhz=1850` | - |

## 10. Limites et non-vérifié

- **Pas de prefill long > 32k** : la phase 4 valide le chargement à 65 536 et une génération courte, pas le traitement d'un prompt de 40-64k jetons ni la qualité à cette profondeur. Le constat « IQ1_S charge aussi à 64k » n'est vrai que pour cette sonde courte.
- **Contention pendant p3a-p3c** : le téléchargement de Q4_K_M (22:05:41-22:07:31Z, ~109 Mo/s d'écriture disque et de réseau) s'est superposé aux runs `llama-bench` p3a (REAP IQ4_XS), p3b (IQ1_S) et p3c (Qwen3.6) ; une contention CPU/IO (écritures page cache/NVMe) pendant ces mesures est possible et n'a pas été quantifiée. Les runs p3d, p4x, p5x et p6 sont postérieurs à la fin du téléchargement. Impact supposé faible, non mesuré.
- **Pas de temps de chargement `llama-bench`** (le binaire ne l'émet pas) ; les temps de chargement proviennent des `llama-server` v3 des phases 4/5 ; Qwen3.6 n'a pas de temps de chargement mesuré.
- `llama-bench` sans `-c` (option absente) : les bench §5 tournent au contexte par défaut du modèle/binaire ; IQ1_S benché en `q8_0/q4_0` (flags ticket) et non `q4_0/q4_0` (preset prod) ; IQ1_S benché avec `-lm mmap -lzm on -ot per_layer_token_embd=CPU`, REAP sans override.
- `monitor.csv` : `power_w` en µW brut, `sclk_mhz` avec index d'état collé pour état > 0, démarrage à 22:04:23Z.
- Batterie qualitative : un seul échantillon par test (`temperature=0, seed=42`), `enable_thinking=false`, batterie historique de `/var/tmp/bench-loyal-217` (orientée FR/Hindsight/tool-call/web) ; le critère 4,5/5 n'est pas atteint par la référence IQ1_S (4,25) à cause de T2 (appel d'outil unique pour les trois modèles) ; le verdict repose sur l'écart massif REAP vs IQ1_S (1,25 vs 4,25) et la bascule en anglais, pas sur la seule comparaison au seuil.
- LoRA : chargement seulement, pas de génération longue ni de qualité ; LoRA « Multilingual-Fix » du README non testée ; autres quants REAP (Q5_K_M, Q6_K, Q8_0, mmproj vision, imatrix) non téléchargés ni testés.
- Un seul binaire et une seule session : pas de réplication inter-jours ni A/B/A.

## 11. Verdict et décision de conservation

**NO-GO** pour `Qwen4-35B-A3B-REAP` (IQ4_XS et Q4_K_M) comme candidat au catalogue Qwen4 ni comme remplaçant de `Qwen4-35B-A3B-UD-IQ1_S` :

1. Qualité FR/tool-call : 1,25/5 pour IQ4_XS et Q4_K_M contre 4,25/5 pour IQ1_S, sur batterie et notateur identiques, même session ; bascule en anglais sur T3/T4/T5 pour les deux quants REAP ; modalité perdue en T1. Critère GO (≥ 4,5/5) non atteint.
2. LoRA Cyber incompatible (compteur d'experts) ; préservation de l'écosystème LoRA partielle seulement.
3. Les gains réels (pp512 +79 %, tg128 +4 % vs IQ1_S ; empreinte 9,87 Gio ; 64k avec 3,0 GiB de marge ; chargement ~17-20 s ; pas de PLE sur SSD ; aucun incident) ne compensent pas une régression de langue qui touche le cœur de l'usage (Hindsight FR, synthèse, explications).

**Conservation** : les fichiers de `/var/tmp/bc250-opt-audit/models-hf/` (`qwen4-35b-a3b-reap-20b-12gb-iq4_xs.gguf`, `qwen4-35b-a3b-reap-20b-12gb-q4_k_m.gguf`, ~21 Gio) ont été **supprimés** après le verdict ; `/var/tmp/bc250-opt-audit/issue-372/` (scripts, logs, `qual/`, `monitor.csv`, `monitor.log`, `download.log`, petits fichiers du dépôt) est **conservé**. Aucun fichier de `/var/lib/bc250/models`, aucun preset, aucun défaut du rôle n'a été modifié.

Réouverture éventuelle (nouveau ticket) : REAP + LoRA française `LPFchan/Qwen4-35B-A3B-Multilingual-Fix-LoRA` (ou variante) avec la même batterie, éventuellement en comparaison avec un réglage tool-calling corrigé ; ou Q4_K_M si la vitesse de prefill devient le critère primordial pour un usage non francophone.

## 12. Nettoyage disque

| Étape | `df -h /var` |
|---|---|
| Avant (22:03Z) | 464G, 445G utilisé, **17G libres, 97 %** |
| Après suppression scratch autorisés : `/var/tmp/glimmer-lab` (27G, 21/12), `/var/tmp/bench-dory2` (16G, 26/12), `/var/tmp/cadence-9b-q4-20261208.gguf` (5,3G, 08/12) | 464G, 403G utilisé, **59G libres, 88 %**. Delta `df` mesuré : 445G → 403G utilisés et 17G → 59G libres = **42 G**. Somme des `du -sh` : 27 + 16 + 5,3 = **48,3 G**. L'écart d'environ 6 G entre les deux mesures n'a pas pu être établi : fichiers supprimés et non re-mesurables, arrondis GiB/GB des `du -sh`/`df` ou fichiers sparse possibles ; aucune cause n'est affirmée. |
| Après téléchargements IQ4_XS + Q4_K_M (22:08Z) | 464G, 424G utilisé, **38G libres, 92 %** (garde-fou ≥ 15 Gio respecté) |
| Après suppression des deux GGUF REAP (22:18Z, verdict NO-GO) | 464G, ~403G utilisé, **~59G libres** (21 Gio libérés ; à confirmer par `df` post-sync) |

Rien d'autre dans `/var/tmp` n'a été touché (`bench-v4-368`, `bench-loyal-217`, `bc250-opt-audit` hors `models-hf` intacts).

## 13. Chemins des logs et artefacts (carte)

- Dossier : `/var/tmp/bc250-opt-audit/issue-372/`
  - Scripts : `monitor.sh`, `waitcool.sh`, `run_cmd.sh`, `ctx_probe.sh`, `lora_test.sh`, `bench_qual.py`
  - Séries : `monitor.csv` (708 lignes), `monitor.log` (START/END des 13 runs), `download.log` (URL, tailles, débits, SHA-256)
  - Dépôt : `README.md`, `eval_results.json`, `gpu_bench_results.json`, `hf_tree.json`, `README.reap.md`
  - `logs/p3a-reap-iq4xs.out.log`, `logs/p3b-qwen4-iq1s.out.log`, `logs/p3c-qwen36-iq2xxs.out.log`, `logs/p3d-reap-q4km.out.log`
  - `logs/p4{a,b,c,d,e}-*.out.log`, `.server.log`, `.resp.json` (probes contexte)
  - `logs/p5{a,b,c}-qual-*.out.log` ; `qual/qual-{reap-iq4xs,qwen4-iq1s,reap-q4km}.json` (réponses brutes complètes), `qual/grade-*.txt`, `qual/server-*.log`
  - `logs/p6-lora-reap.out.log`, `logs/p6-lora-{cyber,pi-hermes-concise,omp-v3}.server.log`
- `/var/tmp/bc250-opt-audit/models-hf/` : vide (fichiers supprimés après NO-GO).

## 14. État laissé

- **Carte** : aucun processus de test (`llama-server`, `llama-swap`, `monitor.sh`, `bench_qual`, `curl` absents au `pgrep` final à 22:17:50Z) ; `llama-swap.service` (user `bc250-llm`) **inactive** (jamais redémarré par le worker) ; passerelle en maintenance `reason "#372 bench Qwen4 REAP"`, `enabled_at 2027-01-01T21:55:34Z`, `expires_at 23:55:34Z`, `state asleep`, `active_requests 0` (jamais levée par le worker) ; `/run/bc250-thermal.state` : `temp_c=58 throttled=0 cap_mhz=1850`. **L'orchestrateur restaure** (fin de maintenance + redémarrage llama-swap).
- **Worktree** : branche `vibe/372-qwen4-reap-bench`, commit de ce rapport sur `origin/main` `5d61c34` ; aucun push ni merge.
