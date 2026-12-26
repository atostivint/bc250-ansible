# #240 — Expérimentation Dory2.0-4B (Looped / GATED_DELTA_NET) sur la BC-250

Campagne du **26/12/2026** (mesures **17:42–18:21 UTC**), carte BC-250 en UMA 512 (`MemTotal` 15 559 028 KiB ≈ 14,84 Gio), carte libre après arrêt de `llama-swap` (GTT de base 13 185 024 B). Tous les essais ont utilisé des serveurs et binaires **standalone** sous `/var/tmp/bench-dory2/` ; **aucune configuration de production n'a été modifiée**. Aucun POST `/admin/wake`, aucun cycle d'alimentation.

> Unités : Gio/Mio binaires pour la mémoire ; Go décimaux pour les tailles de fichiers GGUF (comme le ticket). GTT = `/sys/class/drm/card0/device/mem_info_gtt_used`, RSS/HWM = `/proc/<pid>/status`, MemAvailable = `/proc/meminfo`, températures = `hwmon2` (amdgpu, edge) et `hwmon3` (k10temp, Tctl).
> Mémoire unifiée : le GTT et le RSS du processus peuvent recouvrir les mêmes pages ; ne pas les additionner.

## 0. Synthèse — recommandation **NO-GO**

1. **Le backend Vulkan du fork ne prend pas en charge le GDP de Dory2.0 : les 330 nœuds `GATED_DELTA_NET` sont exécutés sur CPU** (fallback du planificateur ggml), pas sur `Vulkan0`. Ce n'est pas un aléa d'implémentation : le fork contient un garde explicite « Limit rectangular GDN to CPU, CUDA and Metal » (`ggml-backend.cpp:1050`) ; Dory2 est un GDN **rectangulaire** (q : tête 64, v : tête 32). Les boucles `k` et les autres opérations (MUL_MAT, SSM_CONV, FLASH_ATTN, RMS_NORM…) tournent bien sur Vulkan, mais chaque couche GDP repasse par le CPU avec copie des états à chaque pas.
2. **Qualité Chantier B (5 tests, notation `grade_b.py`)** : **3,25/5** aux trois paliers `k=1/2/4` en BF16 officiel. Le tool-calling (**T2**) n'émet qu'**un seul** appel d'outil (`read_file`) sur les deux demandés, à tous les `k` (0,25 pt). **T3** échoue au critère heuristique « français » du notateur pour le BF16 (texte pourtant en français correct) ; **T4** passe au notateur à `k=2/4`, mais le code `k=1` est **foncièrement faux** (verrou recréé à chaque appel). En Q4_K_M local : 2,75 / 3,25 / 4,25 sur 5.
3. **Performance** : décodage BF16 officiel **25,4 t/s (k=1) → 17,3 t/s (k=2) → 10,5 t/s (k=4)** en `llama-bench` ; préfill 326 → 223 → 135 t/s (ub 512). En Q4_K_M local : **44,0 → 30,0 → 18,0 t/s**. C'est très loin de `NVIDIA-Nemotron-3.5-Bolt-E4B` (5/5, 68 t/s, 5,1 Go) et `Qwen3.6-35B-A3B` (5/5, 93–108 t/s, 10,1 Go), pour une note de qualité inférieure.
4. **Empreinte** : BF16 officiel = **8,24 Go** (7,67 Gio de poids), GTT 7 888,7 Mio à 4 k de contexte, **9,15 Gio à 131 072**, temps réel chargé 10,5–15 s ; k=4 à 131 072 charge à **10,83 Gio de GTT** et ne laisse que **2,02 Gio** de MemAvailable. Le BF16 ne tient pas dans le pack permanent #219. Les quants locaux Q4_K_M (2,69 Go, GTT 2,49–2,52 Gio) et Q8_0 (4,39 Go) tiennent, mais ne sont **pas des artefacts officiels** (voir §1) et le tool-calling reste cassé.
5. **Verdict** : **NO-GO** pour une intégration dans `llama-swap` / le pack permanent en l'état. À reconsidérer seulement si un noyau Vulkan GDP **rectangulaire** (S_k=64 ≠ S_v=32) est ajouté au fork ou en amont, puis campagne rejouée. Détail des conditions au §8.

---

## 1. Sources, modèle et build

### 1.1 Fork

- Dépôt `https://github.com/shan18/llama.cpp.git`, branche `nemotron-academia`, clone `--single-branch` dans `/var/tmp/bench-dory2/src/llama.cpp`.
- **HEAD mesuré : `957aeb2e512bf105175ef5992d61d4e1842c9755`** (2026-12-17 15:43:50 -0500, Shantanu Acharya, « Merge branch 'rectangular-gdn' into nemotron-academia »), soit **plus récent** que le commit de référence du ticket (`c7a2009584dce855eb7dece379010e89f1ceb521`). `git ls-remote` confirmait la même tête de branche le 26/12.
- Build hôte (Bazzite 45, gcc 16.2.1, cmake 4.5.1 + ninja de `~/.local/bin`, en-têtes Vulkan de `/home/infra/bc250-bench/preon_env/Vulkan-Headers/include`, `/usr/lib64/libvulkan.so.1`), recette :

```bash
cmake -S src/llama.cpp -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DGGML_VULKAN=ON -DGGML_NATIVE=OFF \
  -DVulkan_INCLUDE_DIR=/home/infra/bc250-bench/preon_env/Vulkan-Headers/include \
  -DVulkan_LIBRARY=/usr/lib64/libvulkan.so.1 \
  -DLLAMA_CURL=OFF -DLLAMA_BUILD_SERVER=ON -DLLAMA_BUILD_TOOLS=ON \
  -DLLAMA_BUILD_TESTS=ON -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_APP=OFF \
  -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF \
  -DCMAKE_INSTALL_RPATH='$ORIGIN' -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON
cmake --build build --target llama-server llama-bench llama-quantize llama-cli test-backend-ops -j 8
```

- Journal `/var/tmp/bench-dory2/logs/build-vulkan.log` : `CMAKE_RC=0` à 17:22:36 UTC, **`BUILD_RC=0` à 17:29:53 UTC** (shaderc vendu compilé par ExternalProject). Binaire : `llama-server version 1.2.0-dev (build 13459, commit 957aeb2e5)`, `ggml commit 957aeb2e5`.
- Périphérique Vulkan vu par le binaire : `AMD BC-250 (RADV GFX1013) (radv) | uma: 1 | rebar: 1 | fp16: 1 | bf16: 0 | fp8: 0 | warp size: 32 | shared memory: 65536 | int dot: 0 | matrix cores: none`, codegen shaderc. **Pas de bf16 natif sur gfx1013.**

### 1.2 GGUF — l'officiel est BF16 seulement ; quants locaux

- Le dépôt `nvidia/NVIDIA-Nemotron-Labs-Dory2.0-4B-GGUF` (API HF `/api/models/...`, 26/12) n'expose **qu'un seul GGUF** : `NVIDIA-Nemotron-Labs-Dory2.0-4B-BF16.gguf`, **8 243 634 912 octets (8,24 Go)**, LFS oid `9cbc59e3100d768affe4372fb0cc5cbc2ed28c3e19529171aadd254f344ccd17`. **Ni Q8_0 ni Q4_K_M officiels** contrairement à l'hypothèse du ticket (des quants communautaires existent chez des tiers, non utilisés ici).
- Téléchargé depuis le dépôt officiel, **SHA256 vérifié = oid LFS** (`9cbc59e3…ccd17`). Copie : `/var/tmp/bench-dory2/models/NVIDIA-Nemotron-Labs-Dory2.0-4B-BF16.gguf`.
- **Deux quants produits localement** avec le `llama-quantize` du fork (déterministes, sans imatrix) pour évaluer l'option basse empreinte :
  - `Dory2.0-4B-Q4_K_M-local.gguf` : **2 693 942 304 B (2,69 Go)**, 5,2204 BPW, 56,7 s (log `logs/quantize-q4km.log`, `rc=0`).
  - `Dory2.0-4B-Q8_0-local.gguf` : **4 386 262 048 B (4,39 Go)**, 8,5095 BPW, 9,0 s (log `logs/quantize-q80.log`, `rc=0`).
  - `llama-quantize` n'a aucune règle spécifique `DORY2` : ces quants sont des artefacts de campagne, **non officiels**, non éprouvés au-delà de ce rapport.
- Métadonnées GGUF (`logs/gguf_kv.py dump`, sortie intégrale dans §Annexe) : `general.architecture=dory2`, `block_count=52` (input 14, recurrent 24, output 14), `context_length=262144`, **`dory2.num_loops=4` par défaut**, `max_loops=4`, `recurrent_kv_cache_mode=per_loop`, `ssm.inner_size=3072`, `ssm.state_size=64`, `ssm.time_step_rank=96`, `ssm.group_count=8`, `ssm.householder_count=3`, `embedding_length=3072`, `head_count=24`, `head_count_kv=8`, `key/value_length=128`, pattern `M-M-M*-M-M-M*-M-M-M*-M-M-M*-M-M-M*-M-M-M-M*-M-M-M-M-`.

### 1.3 Paramètres de service

- `llama-server` : `--host 127.0.0.1 --port 18081 --model <gguf> --ctx-size 4096 --flash-attn on --n-gpu-layers 999 --cache-type-k q8_0 --cache-type-v q4_0 --temperature 0 --seed 42 --threads 6 --jinja --parallel 1 --cache-ram 0 --metrics --override-kv "dory2.num_loops=int:K,dory2.recurrent_kv_cache_mode=str:per_loop"` (les drapeaux du ticket + `--override-kv` documenté par la model card ; `k` réglé de 1 à 4 par cette clé, **jamais inventé** : num_loops et recurrent_kv_cache_mode sont les clés GGUF du modèle).
- `llama-bench` n'accepte pas `--override-kv` (vérifié dans l'aide) : `dory2.num_loops` a été **patcheé dans l'en-tête** du GGUF (uint32 à l'offset 1019 pour BF16, 986 pour les quants) via `logs/gguf_kv.py set`, puis restauré à 4 après chaque campagne (`DONE … restored=4`). `llama-bench` : `-ngl 999 -fa on -ctk q8_0 -ctv q4_0 -p 512 -n 128 -r 2 -ub 256|512 -t 6 -o json` ; perf logger : même commande avec `-r 1 -ub 512` et `GGML_VK_PERF_LOGGER=1`.

---

## 2. Support Vulkan des opérations GDP / boucles — **fallback CPU confirmé**

C'est le point central demandé par le ticket (« vérifier que le backend Vulkan supporte les ops GDP/looped sans fallback CPU ni NaN »). Réponse : **les boucles tournent sur Vulkan, le GDP non — fallback CPU systématique.**

### 2.1 Preuves

1. **`test-backend-ops test -b Vulkan0 -o GATED_DELTA_NET`** (log `logs/test-backend-gdn.log`, `rc=0`) : `Backend 1/2: Vulkan0`, **100 `OK`, 0 `FAIL`**, `Backend Vulkan0: OK`, `2/2 backends passed`. Mais ces tests ne couvrent que des GDP **carrés** (`head_size` q = v) ; les variantes `type_qkv=bf16` ressortent « not supported [Vulkan0] ». Le support Vulkan existe donc pour le GDN carré, pas pour le rectangulaire.
2. **Planificateur ggml** : le code du fork contient le garde suivant (`ggml/src/ggml-backend.cpp:1046-1056`, fork `957aeb2e5`) :

   ```cpp
   bool ggml_backend_dev_supports_op(ggml_backend_dev_t device, const struct ggml_tensor * op) {
       // Limit rectangular GDN to CPU, CUDA and Metal. Meta devices delegate to their constituent devices.
       if (op->op == GGML_OP_GATED_DELTA_NET && op->src[0]->ne[0] != op->src[2]->ne[0] && device->reg != nullptr) {
           const char * name = ggml_backend_reg_name(device->reg);
           if (strcmp(name, "CPU") != 0 && strcmp(name, "CUDA") != 0 && strcmp(name, "MTL") != 0) {
               return false;
           }
       }
       return device->iface.supports_op(device, op);
   }
   ```

   Dory2.0 est exactement dans ce cas : `build_gdp` appelle `build_delta_net(q,k,v,g,b,state)` avec q de dimension de tête `S_k=64` (`sk=ssm_d_state`, `hk=ssm_n_group=8`) et v de dimension `S_v=32` (`sv=ssm_d_inner/hv=3072/96`). `src[0]->ne[0]=64 != src[2]->ne[0]=32` ⇒ `Vulkan0` (nom ≠ CPU/CUDA/MTL) retourne `false`.
3. **Trace d'ordonnancement** : `GGML_SCHED_DEBUG=2 ./build/bin/llama-bench -v -m …BF16.gguf -ngl 999 -fa on -ctk q8_0 -ctv q4_0 -p 8 -n 2 -r 1 -ub 8` (log `logs/sched-bench.err`, `rc=0`). Sur k=1 : 53 couches `assigned to device Vulkan0` (toutes), et **330 nœuds `(GATED_DELT)` tous dans des splits `## SPLIT #n: CPU # 6 inputs`**, avec états recopiés `CPU#cache_s_l0` puis `## SPLIT #n: Vulkan0 # 2 inputs` (copie retour `CPY cache_s_l0`). Extrait :

   ```
   ## SPLIT #2: CPU # 6 inputs: [ (reshaped) ( 72K)] [ (reshaped) ( 72K)] [ (view) (cont) (reshaped) ( 36K)] [ (reshaped) ( 1K)] [ (reshaped) ( 1K)] [cache_s_l0 (reshaped) (view) (reshaped) ( 768K)]
   node # 76 (GATED_DELT):   node_76 ( 804K) [  CPU  ] use=2,c=1: … CPU#cache_s_l0 (resh… ( 768K) [ NULL ]
   ## SPLIT #3: Vulkan0 # 2 inputs: [ (view) ( 768K)] [ (view) (view) ( 12K)]
   node # 79 (   CPY): cache_s_l0 (view) ( 768K) [Vulka] …
   ```

   Bilan des backends par opération (k=1) : CPU = 330 `GATED_DELT` + nœuds d'embedding initiaux (`GET_ROWS`, `DUP`, `SET_ROWS`) ; Vulkan = tout le reste (7 230 `MUL_MAT`, 4 635 `ADD`, 3 540 `MUL`, 1 950 `CPY`, 1 860 `SCALE`, 1 770 `RMS_NORM`, 330 `SSM_CONV`, 345 `SILU`/`SOFTPLUS`/`SIGMOID`/`RELU`/`SQR`, 90 `FLASH_ATTN`, etc.).
4. **`GGML_VK_PERF_LOGGER=1`** : sur les trois campagnes BF16 (k=1/2/4, fichiers `perf/bf16-k{1,2,4}-perf.err` : 3 144 / 4 585 / 7 467 blocs `Vulkan Timings`), **aucune ligne `GATED_DELTA_NET`** — cohérent avec une exécution hors Vulkan. Le coût du GDP n'est donc **pas mesurable** par ce journal ; il se paie sur le CPU en temps réel et en copies CPU↔GPU des tenseurs de convolution/état.
5. **Aucun NaN/Inf/assert** : `grep -i -E 'nan|inf|error|fail|abort|assert'` sur les logs serveur des 6 runs qualité ne ressort que la ligne de verbosité `common_params_print_info` (motif « inf » de « info »). Sorties cohérentes (JSON valides, textes FR propres). `llama-bench` rc=0 sur les 27 invocations JSON (3 modèles × 3 k × 3 runs).

### 2.2 Ce que le perf logger dit du coût Vulkan des boucles

Agrégat des blocs `Vulkan Timings` du run de décodage perf-logger (k=1/2/4, BF16, `-r 1`, ub 512) —`perf/bf16-k*-perf.err` :

| k (BF16) | temps Vulkan cumulé | part MUL_MAT (famille) | FLASH_ATTN_EXT | SSM_CONV | GATED_DELTA_NET |
|---|---:|---:|---:|---:|---:|
| 1 | 5,79 s | ≈ 80 % (MUL_MAT 38,8 % + MUL_MAT_VEC 20,8 % + MUL_MAT+RELU+SQR 10,5 % + MUL_MAT+MUL+ADD 8,0 % + MUL_MAT+ADD 5,9 % …) | 1,1 % | oui (petit) | **absent (CPU)** |
| 2 | 8,15 s | ≈ 81 % | 0,9 % | oui | **absent (CPU)** |
| 4 | 12,68 s | ≈ 81 % | 0,8 % | oui | **absent (CPU)** |

Le perf logger ralentit fortement le décodage par rapport au mode normal (BF16 tg : 14,09 / 9,17 / 5,65 t/s avec logger contre 25,44 / 17,30 / 10,54 t/s sans) : les chiffres de perf logger servent aux **parts relatives**, pas aux débits de référence. Les parties `SSM_CONV`, `RMS_NORM`, `CONCAT`, `REPEAT`, `COPY` restent marginales (< 2 % chacune) ; **le coût dominant est le matmul bf16 déquantifié/converti sur Vulkan** et le GDP sur CPU.

---

## 3. Benchmarks `llama-bench` (p 512 / n 128, r 2, `-fa on -ctk q8_0 -ctv q4_0 -ngl 999 -t 6`)

### 3.1 Débits mesurés (Vulkan, `backends=Vulkan` dans les JSON)

| Variante (taille `model_size`) | k | ub | pp 512 (t/s) | tg 128 (t/s) | σ tg |
|---|---:|---:|---:|---:|---:|
| **BF16 officiel** (8 235 717 888 B) | 1 | 256 | 267,70 | 25,45 | 0,02 |
| | 1 | 512 | **326,05** | **25,44** | 0,22 |
| | 2 | 256 | 195,44 | 17,25 | 0,09 |
| | 2 | 512 | 222,59 | **17,30** | 0,05 |
| | 4 | 256 | 119,84 | 10,63 | 0,00 |
| | 4 | 512 | **135,05** | **10,54** | 0,10 |
| **Q8_0 local (non officiel)** (4 378 330 368 B) | 1 | 256 | 381,31 | 38,10 | 0,14 |
| | 1 | 512 | **445,63** | **38,50** | 0,33 |
| | 2 | 256 | 247,17 | 25,29 | 0,57 |
| | 2 | 512 | 276,12 | **26,49** | 0,38 |
| | 4 | 256 | 159,48 | 15,43 | 0,44 |
| | 4 | 512 | **182,37** | **16,24** | 0,05 |
| **Q4_K_M local (non officiel)** (2 686 010 624 B) | 1 | 256 | 371,06 | 42,56 | 0,08 |
| | 1 | 512 | **421,60** | **44,00** | 0,52 |
| | 2 | 256 | 224,99 | 27,81 | 0,39 |
| | 2 | 512 | 288,54 | **29,98** | 0,26 |
| | 4 | 256 | 173,89 | 17,55 | 0,12 |
| | 4 | 512 | **174,95** | **18,01** | 0,19 |

Avec `GGML_VK_PERF_LOGGER=1` (r 1, ub 512) : BF16 pp/tg = 312,12/14,09 (k=1), 211,84/9,17 (k=2), 130,07/5,65 (k=4) ; Q8_0 420,22/16,63, 280,81/11,19, 166,81/6,72 ; Q4_K_M 397,04/17,22, 271,34/11,51, 165,64/6,89.

### 3.2 Lecture

- **Le coût des boucles est celui attendu d'une réplication complète du bloc récurrent** : le réseau passe de 52 couches physiques à 52 + 24(k−1) couches virtuelles, soit 52 / 76 / 124 équivalents (×1,46 et ×2,38). Décodage BF16 : 25,44 / 1,46 = 17,4 prédit vs 17,30 mesuré (k=2) ; 25,44 / 2,38 = 10,7 prédit vs 10,54 mesuré (k=4). Q4_K_M : 44,00 → 29,98 → 18,01 (mêmes proportions, débits ×1,7). Le **préfill** suit la même loi (326 → 223 → 135 t/s).
- **Le fallback CPU du GDP n'est pas un effondrement visible sur k=1** (25,4 t/s BF16 pour 8,2 Go de poids ≈ bande passante mémoire), mais il plafonne le débit, interdit toute accélération du GDP sur les 40 CU et explique que le gain du quant Q4_K_M (×1,73 en tg) soit plus faible que la réduction de taille (×3). Le surcoût CPU n'a pas pu être isolé du reste (perf logger muet sur le GDP ; pas de `perf`/compteurs CPU pendant les runs).
- Comparaison : **Bolt-E4B 68 t/s** et **Qwen3.6-35B-A3B 93–108 t/s** ; Dory2 BF16 plafonne à **25,4 t/s** (k=1), **10,5–17,3 t/s** pour k=2/4 ; Q4_K_M monte à **44 t/s** (k=1) mais redescend à **18–30 t/s** pour k=2/4.

---

## 4. Suite qualitative Chantier B (prompts et notateur identiques à `/var/tmp/bench-loyal-217`)

Protocole : serveur `:18081`, `--temp 0 -s 42 -c 4096 -fa on -ngl 999 -ctk q8_0 -ctv q4_0 --jinja`, requêtes streaming `temperature 0, seed 42`, `chat_template_kwargs.enable_thinking=false`, `max_tokens` 700/350/450/1000/220. Notation automatique par `grade_b.py` (copie de celui de #217) ; **lecture manuelle ajoutée** car l'heuristique « français » pénalise T3 et la regex « lock » valide un faux correctif T4.

### 4.1 Scores `grade_b.py` et débits

| Run | T1 JSON FR | T2 tools | T3 synthèse | T4 code | T5 contraintes | **Total** | medTPS (tests) | medTTFT | load |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BF16 k=1 | 1,0 | 0,25 | 0,0 | 1,0 | 1,0 | **3,25/5** | 25,3 | 1,51 s | 15,04 s |
| BF16 k=2 | 1,0 | 0,25 | 0,0 | 1,0 | 1,0 | **3,25/5** | 17,2 | 2,23 s | 11,03 s |
| BF16 k=4 | 1,0 | 0,25 | 0,0 | 1,0 | 1,0 | **3,25/5** | 10,6 | 3,81 s | 10,54 s |
| Q4_K_M k=1 | 1,0 | 0,25 | 0,0 | 0,5 | 1,0 | **2,75/5** | 39,4 | 1,12 s | 4,02 s |
| Q4_K_M k=2 | 1,0 | 0,25 | 0,0 | 1,0 | 1,0 | **3,25/5** | 25,9 | 1,74 s | 4,02 s |
| Q4_K_M k=4 | 1,0 | 0,25 | 1,0 | 1,0 | 1,0 | **4,25/5** | 15,8 | 2,74 s | 4,02 s |

*Q8_0 local : benchmarks seulement, pas de suite qualitative (limite de temps).*

### 4.2 Latences par test et par k (BF16 officiel)

| Test (n générés) | k=1 TTFT / débit / durée | k=2 | k=4 |
|---|---|---|---|
| T1 Hindsight JSON (n=434/439/512) | 3,31 s / 24,4 t/s / 21,04 s | 3,07 s / 17,0 t/s / 28,90 s | 4,67 s / 10,5 t/s / 53,27 s |
| T2 tool-call (n=34) | 2,81 s / 25,1 / 3,80 s | 4,07 s / 17,2 / 5,52 s | 6,63 s / 10,6 / 8,98 s |
| T3 synthèse FR (n=53/92/91) | 1,00 s / 25,5 / 3,04 s | 1,38 s / 17,2 / 6,66 s | 2,29 s / 10,6 / 10,82 s |
| T4 code Python (n=369/345/341) | 1,51 s / 25,3 / 16,04 s | 2,23 s / 17,3 / 22,16 s | 3,81 s / 10,6 / 35,91 s |
| T5 contraintes (n=34/42/39) | 0,60 s / 25,4 / 1,90 s | 0,86 s / 17,3 / 3,23 s | 1,40 s / 10,6 / 4,98 s |

Q4_K_M : k=1 débits 31,5–40,1 t/s (T1 3,16 s/16,26 s ; T4 1,12 s/8,93 s), k=2 22,2–27,3 t/s, k=4 14,8–16,8 t/s (T1 4,00 s/38,93 s ; T4 2,74 s/23,80 s).

### 4.3 Constat par test

- **T1 Hindsight JSON strict FR — 1,0 partout (6/6 runs).** JSON strict sans fences ni texte autour, clés demandées, **français correct**, faits fidèles, et **modalité préservée** : « Léa souhaite peut-être migrer la base PostgreSQL… la date n'est pas confirmée » reste une possibilité (aucun des runs ne la transforme en fait certain). `facts_n` : BF16 3/4/5 (k=1/2/4), Q4_K_M 3/4/4. Seul point de forme : ces modèles produisent 400–520 jetons en français pour 3–5 faits (verbeux).
- **T2 tool-call — 0,25 partout (6/6).** Un **seul** appel émis, `read_file({"path":"/etc/bc250/uma-size"})`, puis fin `tool_calls` ; jamais le second `run_command` demandé (`cat /sys/class/drm/card0/device/mem_info_gtt_total`). En Q4_K_M k=2/k=4, le modèle ajoute en plus du texte (« I will use the read_file tool… ») ; ce n'est pas un appel d'outil en plus. Le tool-calling multi-appels n'est pas fiable, indépendamment de `k`.
- **T3 synthèse FR — 0,0 (BF16 tous k, Q4_K_M k=1/2), 1,0 (Q4_K_M k=4).** Les sorties BF16 sont factuellement justes et en français (k=1 : 2 puces, avertissement bénin `sudo_user`→`become_user` puis erreur fatale `llama-swap.service` inexistant ; k=2/4 : 4 puces, la puce 3 (« Le playbook a été exécuté sur le node bc250 ») et la puce 4 (récap ok/changed/failed) sont des reformulations du `PLAY RECAP`, pas des inventions). L'échec vient du critère `fr` de `grade_b.py` (≥ 4 mots-outils parmi une liste, or les puces nominales en contiennent moins de 4) ; ce n'est pas une faute de langue. Q4_K_M k=4 passe ce seuil avec 4 puces.
- **T4 code Python — nuances importantes.**
  - **BF16 k=1 : le code est faux malgré le 1,0 automatique.** Le modèle écrit `with self._lock:` où `self._lock` est une **méthode** `def _lock(self): return threading.Lock()` : chaque appel crée un verrou neuf, jamais partagé, la race condition demeure. La fuite de descripteur est, elle, bien corrigée (`with open(...)`). Le notateur valide car il voit `Lock(` et `with … lock`.
  - **BF16 k=2 et k=4 : correction correcte** (`self.lock = threading.Lock()` dans `__init__`, section critique autour de `count/records`, `with open`), explications FR. Q4_K_M k=2/k=4 également corrects.
  - **Q4_K_M k=1 : 0,5** (pas d'explication FR hors bloc) et même défaut de verrou que BF16 k=1 (méthode `_lock` + `lock = threading.Lock()` local inutilisé).
  - Conclusion : sur ce test, `k≥2` corrige un défaut réel de `k=1`, conformément à l'argument « raisonnement par boucles ».
- **T5 contraintes négatives FR — 1,0 partout (6/6).** Exactement 3 phrases, aucune puce, mot « Docker » absent, français naturel (ex. BF16 k=1 : « Un serveur local permet de réduire les coûts d'infrastructure. Il offre une latence de connexion plus faible. Il facilite la gestion des applications privées. »).
- **Aucun mode de raisonnement visible** : `reasoning_content` vide et `enable_thinking=false` ; le modèle répond directement. Le comportement avec raisonnement activé (`--reasoning on`, temp 1.0/top_p 0.95 préconisés par la model card) n'a pas été testé : le protocole ticket impose `--temp 0 -s 42`.

### 4.4 Empreinte et thermique de la suite qualité (snapshots avant/après chaque test, JSON `results-*.json`)

| Run | GTT max (Mio) | MemAvailable min (Mio) | RSS HWM (Mio) | Edge max | Tctl max |
|---|---:|---:|---:|---:|---:|
| BF16 k=1 | 7 888,7 (7,70 Gio) | 5 162,0 | 235,0 | 70,0 °C | 70,8 °C |
| BF16 k=2 | 7 898,3 | 5 163,9 | 237,3 | 72,0 °C | 73,2 °C |
| BF16 k=4 | 7 917,7 | 5 031,8 | 242,1 | 75,0 °C | 77,4 °C |
| Q4_K_M k=1 | 2 549,9 (2,49 Gio) | 10 582,0 | 231,4 | 68,0 °C | 69,5 °C |
| Q4_K_M k=2 | 2 559,6 | 10 551,8 | 234,2 | 69,0 °C | 70,0 °C |
| Q4_K_M k=4 | 2 578,9 | 10 465,8 | 233,6 | 71,0 °C | 73,8 °C |

Lecture : à 4 096 de contexte, les boucles n'ajoutent quasi rien en GTT côté BF16 (+29 Mio de k=1 à k=4, poids partagés et KV d'attention marginale à cette taille) ni côté Q4_K_M (+29 Mio). Le RSS du processus reste ~230–242 Mio (le modèle vit en GTT/mémoire unifiée).

---

## 5. Contexte long 65 536 et 131 072 (serveur `:18081`, BF16 officiel, `per_loop`, CTK q8_0 / CTV q4_0)

Méthode (`logs/ctx_probe.py`) : serveur relancé avec `--ctx-size N`, chargement chronométré, puis requête unique à profondeur réelle **≈ 7 900 jetons** (« 8k ») et **≈ 31 500 jetons** (« 32k ») — profondeur des jetons réels vérifiée par `/tokenize`, la 2e requête réutilise le préfixe (`cache_n=7399`). Question finale : rédiger un paragraphe FR d'environ 80 mots ; décodage réel 63–96 jetons (les timings de 2 jetons d'un premier essai trop court ne sont pas retenus).

| Run (BF16) | ctx | load | GTT max | MemAvailable min | 8k : préfill / décodage | 32k : préfill / décodage | temps max |
|---|---:|---:|---:|---:|---|---|---|
| k=1 | 65 536 | 12,03 s | 9 119 223 808 B = **8,49 Gio** | 4 490 764 Ko = **4,28 Gio** | 7 915 jet. à **311,4 t/s** ; 74 jet. à **23,41 t/s** | 24 108 nouveaux jet. à **288,1 t/s** ; 63 jet. à **22,43 t/s** | 85 °C Tctl (monitor) |
| k=1 | 131 072 | 11,03 s | 9 822 679 040 B = **9,15 Gio** | 3 814 788 Ko = **3,64 Gio** | 7 915 jet. à **310,5 t/s** ; 74 jet. à **22,90 t/s** | 24 108 nouveaux jet. à **279,6 t/s** ; 63 jet. à **21,34 t/s** | ≤ 85 °C Tctl |
| k=4 | 65 536 | 12,03 s | 10 131 103 744 B = **9,44 Gio** | 3 369 860 Ko = **3,21 Gio** | 7 915 jet. à **130,8 t/s** ; 86 jet. à **9,95 t/s** | 24 108 nouveaux jet. à **116,3 t/s** ; 96 jet. à **8,98 t/s** | edge **86,0**, Tctl 85,0 |
| k=4 | 131 072 | 15,03 s | 11 633 311 744 B = **10,83 Gio** | 2 123 224 Ko = **2,02 Gio** | **non testé** (chargement seul) | non testé | 64,0 / 72,8 °C au chargement |

- **k=1** : les deux contextes chargent, préfill ~280–311 t/s et décodage ~21,3–23,4 t/s à 8k comme à 32k : aucune dégradation notable de débit entre 65 536 et 131 072, ni entre 8k et 32k de profondeur. Le surcoût mémoire du contexte 131 072 vs 65 536 vs 4 096 est de +0,66 Gio puis +0,79 Gio de GTT, et la marge MemAvailable tombe à 3,64 Gio à 131 072.
- **k=4** : à 65 536, tout passe (préfill ×0,42 vs k=1, décodage 9–10 t/s) mais la marge chute à 3,21 Gio et **la température edge atteint 86,0 °C** (cible campagne < 85 °C dépassée de 1 °C ; limites dures edge < 88 / Tctl < 86 respectées de justesse, Tctl max 85,0 °C). À 131 072, le serveur **charge** (15 s) avec **10,83 Gio de GTT et seulement 2,02 Gio de MemAvailable** : aucun prompt n'y a été envoyé par prudence mémoire/thermique (KV par boucle ×4 en mode `per_loop`). `last_loop` (cache KV partagé entre boucles) n'a pas été testé.
- **Profondeur testée** : les prompts atteignent ~7,9k et ~31,5k jetons ; le remplissage complet des fenêtres 65 536 / 131 072 (respectivement 65k et 131k jetons) n'a pas été exercé.

---

## 6. Thermique et mémoire globales de la campagne

- **Monitor** `logs/monitor.sh` (échantillon toutes les 5 s, `logs/monitor.csv`, 261 échantillons du **17:58:05Z au 18:19:51Z**, couvrant les contextes, les quants et les llama-bench) : **edge max 86,0 °C à 18:05:22Z**, **Tctl max 85,0 °C à 18:01:21Z**, **GTT max 10,83 Gio**, **MemAvailable min 2 073 Mio**, VRAM visible max 504 Mio.
- Un premier lancement du monitor (17:24:58–17:26:43Z pendant le build) s'est arrêté prématurément ; les températures des runs qualité antérieurs à 17:58 viennent des snapshots embarqués dans les JSON (`max_edge_c`, `max_tctl_c`, §4.4). Pendant le build : 61 °C edge / 71 °C Tctl max, relevés isolés.
- Toutes les limites dures opérateur (edge < 88 °C, Tctl < 86 °C) sont restées respectées, mais la cible « < 85 °C » a été **touchée/dépassée d'environ 1 °C en edge** lors du préfill 32k à k=4, 65 536. Aucun autre run n'a approché la limite (qualité max 75 °C edge ; quants ≤ 71 °C edge ; llama-bench Q4/Q8 bas).
- **Un seul travail GPU à la fois** : suites lancées séquentiellement (`bench_dory2` k=1 puis k=2 puis k=4 ; `run-bench` par modèle ; `ctx_probe` un par un). Arrêt des tests k=4 au-delà du chargement 131 072 acté pour préserver la marge thermique/mémoire.

---

## 7. Protocole opérateur et état final de la carte

- Préflight initial `card-preflight.py --no-wake --max-temp-c 85` : `ready:true` (exit 0), MemAvailable 7,2 Gio, edge 76 / k10 79,6 °C, seul le pack `NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL` chargé par `llama-swap`.
- **Maintenance gateway** `POST /admin/maintenance {"enabled":true,"reason":"#240 dory2","ttl_seconds":7200}` → HTTP 200 à 17:31:02Z (2e activation après restauration orchestrateur ; 1re à 17:14:30Z). Clé admin lue via BWS, jamais affichée.
- **`active_requests=0` attendu** avant tout arrêt : une requête Hindsight longue (démarrée avant la maintenance) a maintenu `active_requests=1` jusqu'à **17:42:22Z** ; le drainage a été attendu (aucun arrêt forcé de requête en vol). `llama-swap.service` arrêté en `bc250-llm` (uid 1002, bus utilisateur) : `stop_rc=0`, `inactive`, `pgrep -af 'llama-server|llama-swap'` vide, GTT retombé à 13 185 024 B, MemAvailable 13,2 Gio.
- Tous les runs sur le **bac à sable** `/var/tmp/bench-dory2/` (aucun fichier de rôle, de configuration de prod ou de modèle de prod touché ; `llama-swap` n'a pas été reconfiguré).
- **Restauration à 18:21:26Z** : `llama-swap.service` redémarré (`start_rc=0`, `active`), `http://127.0.0.1:8080/health` → **200**, gateway `POST /admin/maintenance {"enabled":false}` → 200, `/admin/status` : `maintenance.enabled=false`, `keep_awake=false`, `state=ready`, `active_requests=2` (Hindsight repris) ; `https://bc250.blue-avior.ts.net/health` → **200 `{"status":"ok","backend":"ready"}`**.
- **Préflight final** (après rechargement du pack, vérifié par l'orchestrateur et par le worker) : `card-preflight.py --no-wake --max-temp-c 85` → **`ready:true` (exit 0)**, MemAvailable 7,41 Gio, GTT 5,46 Gio (Nemotron 3.5 Bolt rechargé, pid 122906), amdgpu 81,0 °C, k10temp 85,0 °C, nct6686 85,0 °C (seuil pack toléré 90 °C). `llama-server` de test et `monitor.sh` arrêtés.
- **Logs bruts conservés** dans `/var/tmp/bench-dory2/` : `logs/` (build, clone, download, quantize, sched-bench, monitor.csv, ctx), `quality/` (results JSON, server logs, logs de run, `grade_b.py`), `perf/` (JSON + `.err` perf logger), `ctx/` (JSON + logs).

---

## 8. Recommandation GO/NO-GO et comparaison

| Modèle (moteur) | Qualité Chantier B | Décodage | Empreinte | Contexte | Verdict |
|---|---|---:|---|---|---|
| **Dory2.0-4B BF16 (fork 957aeb2e5, Vulkan+CPU GDP)** | **3,25/5** aux k=1,2,4 ; T2 1 seul outil ; T4 k=1 faux | **25,4 / 17,3 / 10,5 t/s** (k=1/2/4, ub 512) | 8,24 Go ; GTT 7,70–10,83 Gio ; MemAvail min 2,02 Gio | 65 536 et 131 072 chargés (k=1) ; 10,83 Gio à k=4/131k | **NO-GO** |
| Dory2.0-4B Q4_K_M local (non officiel) | 2,75 / 3,25 / **4,25/5** (k=1/2/4) ; T2 toujours 0,25 | 44,0 / 30,0 / 18,0 t/s | 2,69 Go ; GTT 2,49–2,52 Gio ; MemAvail min 10,2 Gio | non testé en contexte long | Pas d'intégration (artefact local, tool-call cassé, k≥2 coûteux) |
| Dory2.0-4B Q8_0 local (non officiel) | non testé | 38,5 / 26,5 / 16,2 t/s | 4,39 Go | non testé | info |
| **NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL** (réf. ticket) | **5/5** | **68 t/s** | **5,1 Go** | — | référence actuelle |
| **Qwen3.6-35B-A3B** (réf. ticket) | **5/5** | **93–108 t/s** | **10,1 Go** | — | référence actuelle |

**NO-GO** pour l'ajout au pack permanent #219 ou à `llama-swap` en l'état, pour quatre raisons indépendantes :
1. **Le GDP n'est pas sur Vulkan** (fallback CPU imposé par le fork pour le GDN rectangulaire) — l'objectif « ops GDP/looped sur Vulkan sans fallback » du ticket n'est pas atteint ; le coût réel des boucles est plombé par le CPU et ne peut pas être réduit par le réglage Vulkan.
2. **Tool-calling non fiable** : T2 = 0,25/1 à tous les k et tous les quants (un seul outil appelé sur deux), ce qui disqualifie Dory2 comme modèle agentique.
3. **Débit et qualité inférieurs aux références** : 3,25/5 maximum en BF16 (le 4,25/5 de Q4 k=4 n'est pas confirmé en BF16 et repose sur un seul run) contre 5/5 pour Bolt-E4B et Qwen3.6-35B-A3B, avec, face à Bolt-E4B (68 t/s), un débit 2,7× plus faible en BF16 k=1 (25,44 t/s) et, pour k=2/4, de 2,3× (Q4_K_M local 29,98 t/s à k=2) à 6,45× (BF16 10,54 t/s à k=4) plus faible.
4. **Empreinte** : BF16 8,24 Go et GTT jusqu'à 10,83 Gio à 131 072 k=4 (2,02 Gio de marge seulement), incompatible avec le pack permanent ; les quants locaux tiennent en mémoire mais ne sont pas officiels et ne règlent ni le point 1 ni le point 2.

**Conditions pour reconsidérer** : noyau Vulkan `GATED_DELTA_NET` rectangulaire (`S_k=64, S_v=32, H=96, n_tokens=3` par boucle) dans le fork/amont, avec support des états en GTT ; puis nouvelle campagne incluant un test tool-calling multi-tours réel, un raisonnement activé (temp 1.0/top_p 0.95) et le mode `last_loop` pour le contexte long.

---

## 9. Limites et éléments non vérifiés

- **Quants officiels absents** : le dépôt officiel ne fournit que BF16 ; Q8_0 et Q4_K_M ont été quantifiés localement avec le fork (sans imatrix), ne sont ni publiés ni validés au-delà des chiffres ci-dessus. Le Q8_0 n'a eu que `llama-bench`, pas la suite qualitative.
- **GDP sur CPU** : le coût exact du GDP (temps CPU et copies) n'a pas été quantifié séparément ; le perf logger Vulkan ne le voit pas. Pas de profilage `perf`/trace.
- **Contexte** : seules des profondeurs de ~7,9k et ~31,5k jetons ont été envoyées ; pas de remplissage complet 65 536/131 072. k=4 à 131 072 testé au chargement seulement (10,83 Gio GTT, 2,02 Gio disponibles). k=2 en contexte long non testé. Mode `last_loop` non testé. Le préfill 32k à k=4 a touché 86,0 °C edge (cible < 85 °C) ; aucun soak thermique long.
- **Qualité** : un seul run par test et par k, temp=0/seed=42 (protocole ticket), `enable_thinking=false` ; le mode raisonnement (recommandé par la model card à temp 1.0/top_p 0.95) n'a pas été évalué. 5 prompts Chantier B seulement, pas de benchmark agentique complet. Le notateur heuristique `grade_b.py` sur-pénalise T3 (mots-outils) et sur-valide T4 k=1 (regex verrou) : les scores automatisés doivent être lus avec la lecture manuelle du §4.3.
- **Bench** : `-r 2` (2 répétitions, σ fournis), un seul ub par mesure ; perf logger en `-r 1` avec forte surcharge (débits perf-logger non représentatifs).
- **Monitor** : CSV démarré à 17:58Z seulement (le premier processus lancé à 17:24 s'est arrêté vers 17:26) ; températures antérieures issues des snapshots JSON des tests ; pas de relevé continu pendant `llama-bench` Q4/Q8 (seuls les maxima du monitor et des runs qualité sont disponibles).
- **Carte** : UMA 512, la température finale après rechargement du pack est à 85 °C k10/nct (préflight `ready:true` car seuil pack +5 °C), ce qui est l'état normal du pack, pas une anomalie de la campagne.

---

## 10. Annexe — commandes clés et codes de sortie

| Étape | Commande (résumé) | rc |
|---|---|---:|
| Préflight initial | `python .orchestrator/card-preflight.py --no-wake --max-temp-c 85` | 0 |
| Auth gateway | `python .orchestrator/card-preflight.py --check-gateway-auth` | 0 |
| Maintenance on | `POST /admin/maintenance {"enabled":true,"reason":"#240 dory2","ttl_seconds":7200}` | 200 |
| Drain | poll `/admin/status` jusqu'à `active_requests=0` (atteint 17:42:22Z) | 0 |
| Stop llama-swap | `sudo -n -u bc250-llm … systemctl --user stop llama-swap.service` ; `is-active` → `inactive` | 0 |
| Clone fork | `git clone --branch nemotron-academia --single-branch https://github.com/shan18/llama.cpp.git` ; HEAD `957aeb2e5…` | 0 |
| Téléchargement BF16 | `curl -sSL -C - -o …BF16.gguf https://huggingface.co/nvidia/NVIDIA-Nemotron-Labs-Dory2.0-4B-GGUF/resolve/main/NVIDIA-Nemotron-Labs-Dory2.0-4B-BF16.gguf` ; `sha256sum` = oid LFS | 0 |
| Build | `logs/build.sh` (`cmake` + `cmake --build … -j 8`) ; `CMAKE_RC=0`, `BUILD_RC=0` 17:29:53Z | 0 |
| test-backend-ops | `test-backend-ops test -b Vulkan0 -o 'GATED_DELTA_NET'` : 100 OK, 0 FAIL, `Backend Vulkan0: OK` | 0 |
| Sched debug | `GGML_SCHED_DEBUG=2 llama-bench -v … -p 8 -n 2 -r 1 -ub 8` : 330 GATED_DELT sur CPU (k=1) | 0 |
| Qualité BF16 | `DORY_K=1|2|4 DORY_LABEL=dory2-bf16-k… python3 quality/bench_dory2.py` ; `python3 quality/grade_b.py results-…json` | 0 |
| Qualité Q4_K_M | idem avec `DORY_MODEL=…Q4_K_M-local.gguf`, labels `dory2-q4km-k1|2|4` | 0 |
| llama-bench | `bash logs/run-bench.sh <gguf> bf16|q4km|q80` (3 k × ub 256/512 + perf logger) ; tous `rc=0` | 0 |
| Quantize | `llama-quantize …BF16.gguf …Q4_K_M-local.gguf Q4_K_M 12` ; `…Q8_0-local.gguf Q8_0 12` | 0 |
| Contexte | `CTX_K=1|4 CTX_CTX=65536|131072 … python3 logs/ctx_probe.py` | 0 |
| Restauration | start `llama-swap.service` (`active`), `/health` 8080 = 200 ; `POST /admin/maintenance {"enabled":false}` = 200 ; gateway `/health` 200 ; préflight final `ready:true` exit 0 | 0 |

### Aide-mémoire GGUF Dory2 (dump `logs/gguf_kv.py`)

```
general.architecture = dory2 ; general.name = NVIDIA-Nemotron-Labs-Dory2.0-4B ; general.size_label = 4B ; general.file_type = 32
dory2.block_count = 52 ; dory2.context_length = 262144 ; dory2.embedding_length = 3072 ; dory2.feed_forward_length = 12288
dory2.attention.head_count = 24 ; head_count_kv = 8 ; key_length = 128 ; value_length = 128 ; rms_eps = 1e-05
dory2.input_layer_count = 14 ; recurrent_layer_count = 24 ; output_layer_count = 14 ; num_loops = 4 ; max_loops (conditioning) = 4
dory2.layer_pattern = M-M-M*-M-M-M*-M-M-M*-M-M-M*-M-M-M*-M-M-M-M*-M-M-M-M-
dory2.recurrent_kv_cache_mode = per_loop ; loop_conditioning.hidden_size = 256 ; loop_adapter_rank = 256 ; loop_input_mixing = true
dory2.ssm.conv_kernel = 4 ; inner_size = 3072 ; state_size = 64 ; time_step_rank = 96 ; group_count = 8 ; householder_count = 3
tokenizer.ggml.model = gpt2 ; pre = pixtral ; bos = 1 ; eos = 11 ; add_bos = false ; tokens = 131072
```
