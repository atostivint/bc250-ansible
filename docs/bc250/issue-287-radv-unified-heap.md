# #287 — A/B éphémère `radv_enable_unified_heap_on_apu` (Mesa RADV, BC-250 gfx1013)

Campagne du **27/12/2026** (maintenance gateway activée à **02:55:46 UTC**, levée à
**03:14:41 UTC** environ), carte BC-250 en UMA 512 (`MemTotal` 15 559 028 KiB ≈ 14,84 Gio,
`mem_info_vram_total` 536 870 912 B = 512 MiB, `mem_info_gtt_total` 15 932 444 672 B),
noyau `7.2.15-ogc1.1.fc45.x86_64`, `mesa-vulkan-drivers-26.2.6-2.fc45.x86_64`,
`mesa-dri-drivers-26.2.6-2.fc45.x86_64`, `vulkan-tools-1.4.350.0-2.fc45.x86_64`, binaire
`llama-patched-ca717f3-v3` (`/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3/`).
**Verdict : NO-GO provisoire.** Le heap unifié n'est pas le défaut sur Mesa 26.2.6
(split 2 heaps) ; la variable d'environnement par processus bascule bien vers un heap
unique, mais aucun gain n'est mesuré sur les deux modèles aboutis (Qwen3.6-35B-A3B :
pp512 **−4,2 %**, tg128 −0,6 % ; Qwen3VL-8B : pp512 −1,1 % dans le bruit, tg128 −0,6 % ;
GTT/VRAM/MemAvailable équivalents). **Aucun changement de rôle, aucun test modifié,
aucune écriture `/etc/drirc`** (le fichier est absent de la carte). Campagne partielle :
conditions `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1`, Muse-Glimmer et répétitions non
mesurées (voir §5 et §6).

## 0. Synthèse

1. **Défaut Mesa 26.2.6 : heap séparé, pas unifié.** `vulkaninfo` (GPU0 `AMD BC-250
   (RADV GFX1013)`, `driverInfo = Mesa 26.2.6`, `driverVersion = 26.2.6 (109060102)`,
   `apiVersion = 1.4.354`) expose **2 heaps et 11 memoryTypes** sans variable :
   - heap 0 : taille **5 489 770 496 B (5,11 GiB)**, flags `None` (hôte, sans
     `DEVICE_LOCAL`), budget à vide 5 483 560 960 B ;
   - heap 1 : taille **10 979 545 088 B (10,23 GiB)**, `MEMORY_HEAP_DEVICE_LOCAL_BIT`,
     budget à vide 10 967 121 920 B.
   La somme des deux heaps (16 469 315 584 B = 15,34 GiB) égale `gtt_total + vram_total` ;
   le split est fixe (1/3 sans `DEVICE_LOCAL`, 2/3 `DEVICE_LOCAL`), identique carte
   au repos (GTT 13 185 024 B) ou pack Nemotron chargé (GTT 5,49 Gio) ; seuls les budgets
   `VK_EXT_memory_budget` reflètent l'occupation courante.
2. **`radv_enable_unified_heap_on_apu=true` par processus : heap unique.**
   `memoryHeaps: count = 1`, **6 memoryTypes**, heap 0 = **16 469 315 584 B
   (15,34 GiB)** avec `DEVICE_LOCAL`, budget à vide 16 450 682 880 B. Tous les types
   sont dans le heap 0 : 0,1 `DEVICE_LOCAL` ; 2,3 `DEVICE_LOCAL|HOST_VISIBLE|
   HOST_COHERENT` ; 4 `DEVICE_LOCAL|DEVICE_COHERENT_AMD|DEVICE_UNCACHED_AMD` ;
   5 `0xc7` (`DEVICE_LOCAL|HOST_VISIBLE|HOST_COHERENT|DEVICE_COHERENT_AMD|
   DEVICE_UNCACHED_AMD`). `radv_enable_unified_heap_on_apu=false` redonne exactement
   la structure par défaut (2 heaps, 11 types). L'override par variable d'environnement
   du drirc fonctionne donc bien (la chaîne `radv_enable_unified_heap_on_apu` et sa
   description « Enable an unified heap with DEVICE_LOCAL on integrated GPUs » sont
   dans `/usr/lib64/libvulkan_radeon.so`).
3. **Pourquoi ce n'est pas le défaut** : dans `/usr/share/drirc.d/00-radv-defaults.conf`,
   l'option `radv_enable_unified_heap_on_apu=true` n'apparaît qu'à la **ligne 136**,
   dans le bloc `<application name="RDR2" ...>` (workaround jeu). Aucune autre
   occurrence dans `/usr/share/drirc.d/`, `/usr/share/vulkan/`, `/etc/vulkan/` ;
   `/etc/drirc` n'existe pas. Non modifié.
4. **A/B `llama-bench -p 512 -n 128 -r 5 -v` sur Qwen3.6-35B-A3B (IQ2_XXS, 10,01 GiB) :**
   défaut **787,93 ±5,92 t/s** pp512 / **111,63 ±0,38 t/s** tg128 ; heap unifié
   **755,19 ±5,32 t/s** pp512 (**−4,2 %**) / **110,95 ±0,25 t/s** tg128 (−0,6 %).
   Empreintes mémoire quasi identiques (GTT pic 11,04 vs 11,02 GB ; MemAvailable min
   3,24 vs 3,22 GB). Le heap unifié **régresse le prefill** sur ce modèle.
5. **A/B sur Qwen3VL-8B (Q4_K_M, 4,68 GiB, sans `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM`) :**
   défaut **545,40 ±23,30 t/s** pp512 / **68,49 ±0,28 t/s** tg128 ; heap unifié
   **539,43 ±30,00 t/s** pp512 (−1,1 %, dans le bruit) / **68,11 ±0,50 t/s** tg128
   (−0,6 %). GTT pic 5,122 vs 5,121 GB ; VRAM pic 525,9 vs 526,6 MB (proche du plafond
   de 536,9 MB du carveout VRAM 512 MiB) ; MemAvailable min 9,17 GB. Aucun spawn
   raté, aucun OOM avec `llama-bench` sans la garde (sans mmproj, cf. §6).
   Les temps de chargement plus bas du run unifié (3,37 s vs 9,07 s) sont
   **confondus par l'ordre/cache** (le run défaut est passé en premier) et ne sont
   pas attribués au heap unifié.
6. **Thermique** : runs 35B (MoE 3B actifs) max **84 °C edge / 81,2 °C Tctl** (limites
   respectées). Runs 8B : `q3vl_base` max **87,0 °C edge / 85,2 °C Tctl** (limite
   edge < 88 respectée de 1 °C), `q3vl_unified` max **89,0 °C edge / 85,8 °C Tctl**
   (**dépassement edge de 1 °C** au burst de démarrage pp512 : 61 → 89 °C en ~2,5 s
   depuis une carte au repos à 61 °C, Tctl 71,8 → 77 °C). Les répétitions
   `q3vl_base2` et `q3vl_unified2`, lancées après ajout d'une **garde thermique**
   (kill si edge ≥ 87,0 °C ou Tctl ≥ 85,5 °C), ont été **tuées par la garde** à edge
   88,0 / 89,0 °C (rc=137, 3,8 s, aucun résultat). Le refroidissement à 50 °C visé
   par le script n'est jamais atteint (plateau de repos ≈ 61 °C edge).
7. **Aucun `dmesg` anormal** : delta 0 ligne (amdgpu/ring/timeout/reset/fault/OOM)
   après chacun des 4 runs mesurés et après les 2 runs tués par la garde. Baseline
   2572 lignes (contient encore l'OOM-kill #286 de 02:38 UTC).
8. **Anomalie de chemins (déjà signalée #285, toujours présente)** : `Qwen3VL-8B-Instruct-Q4_K_M.gguf`
   (5 027 784 800 B) et `mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf` (752 289 728 B) sont
   **absents de `/var/lib/bc250/models/`** (où le preset les attend) et présents dans
   `/var/tmp/glimmer-lab/` ; ils ont été utilisés depuis là, sans rien copier en prod.
   `Inkling-2-Mini-UD-IQ2_XXS.gguf`, `Inkling-2-Mini-UD-IQ3_XXS.gguf` et
   `Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M.gguf` (12 438 030 432 B) sont bien dans
   `/var/lib/bc250/models/`. `/var` est à 97 % (18 G libres).

## 1. Protocole et incident

- **Préflight initial** (`card-preflight.py --no-wake`) : exit 0, `ready:true`,
  MemAvailable 7,7 GiB, GTT 5,49 GiB, VRAM 0,44 GiB, temp max 82,1 °C (nct 82,0 /
  amdgpu 79,0 / k10 82,1), pack Nemotron/Hindsight actif (`llama-server` PID 24294).
- **Maintenance gateway** : `POST /admin/maintenance {"enabled":true,"reason":"#287 radv","ttl_seconds":7200}`
  → HTTP 200, `enabled_at 2026-12-27T02:55:46.274201Z`, `expires_at 2026-12-27T04:55:46.274201Z`.
  Clé admin lue depuis Bitwarden Secrets Manager, jamais affichée ni journalisée. `active_requests` 2 → 1 → 0 vers
  03:02 UTC (un batch hindsight de 4715 tokens, encore en cours sur slot 0, a fini).
- **Arrêt `llama-swap.service`** (unité utilisateur `bc250-llm`, uid 1002) à
  **03:02:02 UTC** : `stop_rc=0`, `inactive`, MemAvailable 14 142 048 kB,
  `gtt_used=13 185 024 B`, `vram_used=5 423 104 B`, plus aucun `llama-server`.
- **Bac** : `/var/tmp/bench-radv-287/` uniquement (`run_one.sh`, `mon.py`, `logs/`).
  Aucune modification de production, aucun `/etc/drirc`, aucun POST `/admin/wake`,
  aucun cycle d'alimentation. Variable d'environnement passée **par processus** via
  `env "$ENVV" llama-bench ...`. Un seul travail GPU à la fois.
- **Commande de bench** : `llama-bench -m <modèle> -p 512 -n 128 -r 5 -v` (défauts du
  binaire : `n_batch 2048`, `n_ubatch 512`, `n_gpu_layers -1`, `flash_attn auto`,
  `load_mode auto`, 6 threads ; log verbeux pour lire `llama_perf_context_print:
  load time`). Contexte pp : `n_ctx 512` ; contexte tg : `n_ctx 256`.
- **Surveillance** : `mon.py` échantillonne toutes les 0,5 s GTT utilisé, VRAM
  utilisée, `MemAvailable`, températures amdgpu edge (`hwmon2`), k10temp Tctl
  (`hwmon3`), nct6686 (`hwmon1`), RSS/VmHWM des processus `llama-bench`.
  Garde mémoire : kill si `MemAvailable < 400 000 kB`. Garde thermique ajoutée
  après `q3vl_unified` : kill si edge ≥ 87,0 °C ou Tctl ≥ 85,5 °C (absente des
  4 premiers runs mesurés). Refroidissement avant run : attente edge ≤ 50 °C et
  Tctl ≤ 60 °C, plafonnée à 180 s (jamais atteint : plateau de repos ≈ 61 °C edge,
  les runs partent à ~61 °C).
- **Rythme** : runs `q36_base`, `q36_unified`, `q3vl_base`, `q3vl_unified`, puis
  tentative `q3vl_base2`, `q3vl_unified2` (tués par la garde thermique). Un premier
  `q36_base` sans `-v` (avant ajout de `-v`) a été écarté : 781,73 ±14,26 pp512 /
  111,19 ±0,16 tg128 (moniteur conservé `monitor_q36_base_nov.csv`, log écrasé).
- **Restauration** : `llama-swap.service` redémarré à **03:14:42 UTC** (`active`,
  `http://127.0.0.1:8080/health` 200, pack rechargé PID 33340, GTT 5,41 GiB) ;
  maintenance levée (`{"enabled":false}`, HTTP 200) ; gateway `/health` 200
  `{"status":"ok","backend":"ready"}` ; préflight final §7.

## 2. Étape 1 — `vulkaninfo` avec et sans variable

Fichiers : `logs/vulkaninfo_default.txt`, `vulkaninfo_envtrue.txt`,
`vulkaninfo_envfalse.txt` (carte chargée, pack actif) et `vulkaninfo_idle_default.txt`,
`vulkaninfo_idle_envtrue.txt` (carte au repos). Sorties complètes 3469 / 3386 / 3469
lignes ; GPU0 RADV = première section `VkPhysicalDeviceMemoryProperties` (une
seconde section appartient à llvmpipe, ignorée).

| Condition | Heaps | memoryTypes | Heap 0 (octets) | Flags heap 0 | Budget heap 0 | Heap 1 (octets) | Flags heap 1 | Budget heap 1 |
|---|---:|---:|---:|---|---:|---:|---|---:|
| défaut (repos) | 2 | 11 | 5 489 770 496 (5,11 GiB) | `None` | 5 483 560 960 | 10 979 545 088 (10,23 GiB) | `DEVICE_LOCAL` | 10 967 121 920 |
| défaut (pack chargé) | 2 | 11 | 5 489 770 496 | `None` | 3 365 793 792 | 10 979 545 088 | `DEVICE_LOCAL` | 6 731 587 584 |
| `radv_enable_unified_heap_on_apu=true` (repos) | **1** | **6** | **16 469 315 584 (15,34 GiB)** | `DEVICE_LOCAL` | 16 450 682 880 | — | — | — |
| `radv_enable_unified_heap_on_apu=true` (pack chargé) | 1 | 6 | 16 469 315 584 | `DEVICE_LOCAL` | 10 097 381 376 | — | — | — |
| `radv_enable_unified_heap_on_apu=false` | 2 | 11 | identique au défaut | | | | | |

Détail des memoryTypes (défaut → heap : flags) : 0,1 → heap 1 `DEVICE_LOCAL` ;
2 → heap 0 `HOST_VISIBLE|HOST_COHERENT` ; 3,4 → heap 1 `DEVICE_LOCAL|HOST_VISIBLE|HOST_COHERENT`
(3 : utilisable pour images optimales, 4 : non) ; 5,6 → heap 0 `HOST_VISIBLE|HOST_COHERENT|HOST_CACHED` ;
7 → heap 1 `0xc1` (`DEVICE_LOCAL|DEVICE_COHERENT_AMD|DEVICE_UNCACHED_AMD`) ;
8 → heap 0 `0xc6` ; 9 → heap 1 `0xc7` ; 10 → heap 0 `0xce`.
En mode unifié : 0,1 → heap 0 `DEVICE_LOCAL` (0x1) ; 2,3 → `0x7` ; 4 → `0xc1` ; 5 → `0xc7`.

Version Mesa réelle : paquets `mesa-vulkan-drivers 26.2.6-2.fc45` ; `vulkaninfo` :
`deviceName = AMD BC-250 (RADV GFX1013)`, `driverName = radv`, `driverInfo = Mesa 26.2.6`,
`driverVersion = 26.2.6 (109060102)`. `glxinfo` non utilisé (pas de `DISPLAY`).

## 3. Étape 2 — A/B `llama-bench` (par processus)

| Run | Modèle | Env | pp512 (t/s) | tg128 (t/s) | `load time` pp / tg (ms) | GTT pic (B) | VRAM pic (B) | MemAvailable min (kB) | edge max (°C) | Tctl max (°C) | nct max (°C) | VmHWM (kB) | Durée mur | dmesg delta |
|---|---|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `q36_base` | Qwen3.6-35B-A3B-UD-IQ2_XXS.gguf | aucun | **787,93 ±5,92** | **111,63 ±0,38** | 15 870,18 / 20 104,90 | 11 041 738 752 (10,28 GiB) | 465 891 328 | 3 244 664 | 84,0 | 80,8 | 80,0 | 208 196 | 26,3 s | 0 |
| `q36_unified` | Qwen3.6-35B-A3B-UD-IQ2_XXS.gguf | `radv_enable_unified_heap_on_apu=true` | **755,19 ±5,32** | **110,95 ±0,25** | 15 406,86 / 19 775,73 | 11 019 206 656 (10,26 GiB) | 471 031 808 | 3 223 264 | 84,0 | 81,2 | 80,0 | 235 228 | 26,0 s | 0 |
| `q3vl_base` | `/var/tmp/glimmer-lab/Qwen3VL-8B-Instruct-Q4_K_M.gguf` | aucun | **545,40 ±23,30** | **68,49 ±0,28** | 9 074,91 / 14 263,51 | 5 121 941 504 (4,77 GiB) | 525 942 784 | 9 169 424 | **87,0** | 85,2 | 85,0 | 169 648 | 23,9 s | 0 |
| `q3vl_unified` | `/var/tmp/glimmer-lab/Qwen3VL-8B-Instruct-Q4_K_M.gguf` | `radv_enable_unified_heap_on_apu=true` | **539,43 ±30,00** | **68,11 ±0,50** | 3 368,34 / 8 600,01 | 5 121 331 200 (4,77 GiB) | 526 553 088 | 9 175 208 | **89,0** | 85,8 | 85,0 | 164 280 | 18,2 s | 0 |
| `q3vl_base2` | idem | aucun | — (tué par garde thermique, rc=137, 3,8 s) | — | — | 5 121 941 504 | 521 478 144 | 9 167 316 | 88,0 | 72,5 | 65,0 | 164 056 | 3,8 s | 0 |
| `q3vl_unified2` | idem | unified=true | — (tué par garde thermique, rc=137, 3,8 s) | — | — | 5 121 331 200 | 522 088 448 | 9 153 572 | 89,0 | 75,2 | 65,0 | 163 796 | 3,8 s | 0 |

Notes :
- `load time` est la ligne `llama_perf_context_print: load time = … ms` émise par le
  binaire à la destruction de chaque contexte de test (`llama-bench` recharge le
  modèle pour le test pp puis pour le test tg) : première valeur = contexte pp,
  seconde = contexte tg. Les temps tg plus élevés que pp dans les deux conditions
  ne sont pas expliqués par ce relevé ; les écarts entre conditions sur Qwen3VL
  (9,07/14,26 s vs 3,37/8,60 s) sont très probablement un effet d'ordre/cache
  (défaut passé en premier après l'arrêt du pack) et ne constituent pas une preuve.
- GTT pic mesuré par le moniteur (0,5 s) ; GTT de base après arrêt = 13 185 024 B.
  Les pics 35B (≈ 10,28 GiB GTT) laissent `MemAvailable` ≥ 3,22 GB ; les pics 8B
  (≈ 4,77 GiB GTT, VRAM ≈ 526 MB sur 536,9 MB) laissent ≥ 9,15 GB.
- Qwen3VL-8B a tourné **sans** `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1` (guard de prod) :
  aucun OOM-kill ni erreur Vulkan dans les logs, mais `llama-bench` sans `--mmproj`
  ne reproduit pas le chargement du projecteur multimodal (cf. §6).
- `q3vl_base2` / `q3vl_unified2` : `bench_q3vl_base2.log` / `bench_q3vl_unified2.log`
  partiels (pas de tableau), `monitor_*.csv` présents, `rc=137`, `guard_killed=True` ;
  la garde a tué au premier échantillon ≥ 87,0 °C ; le pic échantillonné reste
  88,0 / 89,0 °C (dépassement edge limite < 88 °C, Tctl ≤ 75,2 °C).
- Aucun warning/erreur `ggml_vulkan` ou Vulkan dans les logs mesurés (seul l'entête
  habituel `AMD BC-250 (RADV GFX1013) | uma: 1 | rebar: 1 | fp16: 1 | bf16: 0 …`).

## 4. Interprétation

- **Qwen3.6-35B-A3B** : le heap unifié coûte **−32,74 t/s (−4,2 %)** en pp512
  (787,93 → 755,19 ; écart ~4σ sur les écarts-types des runs ±5,9/±5,3 : 32,74 / √(5,92²+5,32²) ≈ 4,1σ ; ~9,2σ sur les moyennes à n=5) et −0,6 % en tg128
  (111,63 → 110,95 ; à la limite du bruit). Mémoire équivalente (GTT pic −22,5 MB,
  VRAM pic +5,1 MB, MemAvailable min −21,4 MB (3 244 664 → 3 223 264 kB), VmHWM +27,0 MB). Aucun bénéfice.
- **Qwen3VL-8B** : −1,1 % en pp512 (dans les ±23–30 t/s), −0,6 % en tg128, mémoire
  quasi identique (GTT pic −0,6 MB, VRAM pic +0,6 MB, MemAvailable min +5,8 MB,
  VmHWM −5,4 MB). Aucun bénéfice mesurable ; pas de spawn raté avec `llama-bench`
  sans la garde, mais le mmproj n'était pas chargé.
- **Thermique** : le burst 8B depuis 61 °C dépasse edge 88 °C (89,0 °C mesuré) — la
  garde thermique ajoutée après coup a confirmé que le phénomène se reproduit à
  l'identique (88,0 et 89,0 °C, kill à ~3,8 s). Le 35B, plus lent (MoE 3B actifs),
  reste à 84,0 °C edge / 81,2 °C Tctl.
- **Décision** : ne pas activer `radv_enable_unified_heap_on_apu` globalement (ni
  `/etc/drirc`, ni variable d'env dans les unités llama-swap). Le défaut split
  1/3–2/3 est au moins aussi rapide et discret. Aucun changement de rôle ni de
  test n'est justifié par ces mesures.

## 5. Recommandations / suites éventuelles

- **Ne pas écrire `/etc/drirc`** ni ajouter la variable au rôle : preuve chiffrée
  absente, tendance négative sur le prefill 35B.
- Si le sujet est repris : refroidir sous 58–60 °C edge n'est pas possible au repos
  (plateau ≈ 61 °C) ; réduire le burst (p. ex. `-r 2`, voire `-p 256`) ou accepter
  un dépassement documenté ; mesurer d'abord la condition manquante
  `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1` seule et avec heap unifié, puis le test
  réel `llama-server` **avec mmproj** (spawn/OOM annoncé dans le commentaire du
  preset `Qwen3VL-8B-Instruct-Q4_K_M`), et Muse-Glimmer-1.5 (12,44 GB, marge
  mémoire faible : surveiller `MemAvailable`, garde à 400 MB).
- L'anomalie de chemins Qwen3VL-8B (`/var/lib/bc250/models/` vs `/var/tmp/glimmer-lab/`)
  reste à régler côté déploiement.

## 6. Limites et non mesuré

- **Campagne partielle** : Qwen3VL-8B non testé avec
  `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1` (ni seul, ni avec heap unifié) ; pas de
  test `llama-server`/mmproj (spawn/OOM) ; **Muse-Glimmer-1.5 non mesuré** (fichier
  présent dans `/var/lib/bc250/models/`, non lancé faute de temps/marge) ;
  répétitions `q3vl_base2`/`q3vl_unified2` sans résultat (garde thermique) ;
  aucune répétition `q36` ; un seul run par condition mesurée.
- **Thermique** : `q3vl_unified` a atteint **89,0 °C edge** (> 88 °C) et `q3vl_base`
  87,0 °C ; les seuils edge < 88 °C / Tctl < 86 °C n'ont donc pas été tenus sur tous
  les runs 8B (Tctl max 85,8 °C reste < 86 °C). Les runs tués par la garde montrent
  88,0 et 89,0 °C.
- **Temps de chargement** confondus par l'ordre/cache des pages ; non comparables
  entre conditions.
- **`llama-bench` seul** : pas de mmproj, pas de KV quantifié (KV f16, contexte
  512/256), pas les flags de prod (ubatch 512/384, batch 4096, KV q8_0/q4_0,
  `--flash-attn on` forcé vs `auto` ici) ; les chiffres ne sont pas les débits de
  production.
- **`vulkaninfo`** : seconde section mémoire = llvmpipe ignorée ; budgets dépendants
  de l'occupation au moment du relevé ; pas de mesure `glxinfo`.
- **Pas de test de qualité** de sortie (le heap unifié ne change pas les poids, non
  évalué).

## 7. État final carte (vérifié après restauration)

- `llama-swap.service` (bc250-llm) : `active` depuis 03:14:42 UTC ; `http://127.0.0.1:8080/health`
  → HTTP 200 ; pack rechargé (`llama-server` PID 33340, alias
  `NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL`).
- Gateway : `POST /admin/maintenance {"enabled":false}` → HTTP 200
  `{"enabled":false,"reason":"","enabled_at":null,"expires_at":null,"ok":true}` ;
  `/health` → 200 `{"status":"ok","backend":"ready"}` ; `/admin/status` :
  `state:ready`, `maintenance.enabled:false`, `active_requests:2`,
  `queue.running_low:1`.
- Préflight final `--no-wake` : exit 0, `ready:true`, MemAvailable 8,0 GiB,
  GTT 5,41 GiB, VRAM 0,47 GiB, temp max 84,8 °C (nct 84,0 / amdgpu 84,0 / k10 84,8,
  transitoire pendant le rechargement du pack Nemotron), `llama-server` PID 33340.
- `dmesg` : 0 nouvelle ligne amdgpu/ring/timeout/reset/fault/OOM depuis la baseline
  2572 (après retrait des runs tués par la garde).

## 8. Artefacts

- Carte : `/var/tmp/bench-radv-287/` — `run_one.sh`, `mon.py`, `logs/` :
  `bench_{q36_base,q36_unified,q3vl_base,q3vl_unified}.log` (+ `bench_q3vl_base2.log`,
  `bench_q3vl_unified2.log` partiels), `monitor_*.csv`, `monitor_q36_base_nov.csv`,
  `summary_runs.txt`, `summary_runs_nov.txt`, `vulkaninfo_{default,envtrue,envfalse,summary}.txt`,
  `vulkaninfo_idle_{default,envtrue}.txt`, `00_idle_state.txt`,
  `00_dmesg_baseline_lines.txt`, `dmesg_delta_*.txt`, `probe_small_verbose.log`.
- Worktree : `docs/bc250/issue-287-radv-unified-heap.md` (ce fichier) uniquement.
  Aucun changement de rôle, aucun test modifié.
