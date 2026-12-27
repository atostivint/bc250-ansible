# #286 — Expérimentation Image Gen Vulkan sur la BC-250 (gfx1013) : `sd-server` + Z-Image-Turbo

Campagne du **27/12/2026** (maintenance gateway activée à **01:35:49 UTC**, levée par
l'orchestrateur après la campagne), carte BC-250 en UMA 512 (`MemTotal` 15 559 028 KiB
≈ 14,84 Gio), noyau `7.2.15-ogc1.1.fc45.x86_64`, `mesa-vulkan-drivers` 26.2.6, binaire
`sd-server` de la release épinglée **`master-1173-95bb623`** (commit `95bb623`, archive
`sd-master-95bb623-bin-Linux-Ubuntu-26.04-x86_64-vulkan.zip`, SHA256 épinglée dans
`defaults/main/60_extensions.yml`), `libggml-vulkan.so` fournie par l'archive.

> Unités : GTT/MemAvailable en **Go décimaux (10^9)** pour la lisibilité des pics, avec
> les octets exacts quand ils sont connus ; températures en °C lues sur `hwmon2` (amdgpu
> edge), `hwmon3` (k10temp Tctl) et `hwmon1` (nct6686). Mémoire unifiée : GTT et RSS
> peuvent recouvrir les mêmes pages ; ne pas les additionner. Le RSS du processus
> `sd-server` est resté faible (~0,42 Go) : l'essentiel des tenseurs vit en GTT.

## 0. Synthèse et recommandations

1. **`--vae-tiling` est obligatoire pour Z-Image-Turbo sur UMA 512.** En 1024×1024 sans
   tiling (flags de prod actuels), le décodage VAE fait exploser la mémoire : GTT mesuré
   jusqu'à **13,26 Go** (pic en cours de croissance), `MemAvailable` tombé à **66 Mo**,
   puis **OOM-kill global du noyau** tuant `sd-server` (PID 22776) à **02:38:46–47 UTC**
   (`RemoteDisconnected` côté client). Déjà en 768×768 sans tiling : GTT pic **11,98 Go**,
   `MemAvailable` 2,21 Go, edge **92 °C**, Tctl **86,25 °C**. Avec `--vae-tiling` :
   GTT pic **6,60–6,66 Go** en 1024 (6,61 Go avec le perf logger ; 6,49 Go en 768),
   `MemAvailable` ≥ **7,12 Go** (7,12 Go au run perf logger 1024, 7,19 Go au pire des
   runs sans perf logger), edge 88–89 °C au burst de démarrage puis 83–85 °C en régime,
   Tctl ≤ 85,6 °C.
2. **Coût du tiling** : décodage VAE **10,72–10,95 s** en 1024 (49 tuiles 256×256,
   overlap 0,5) et **5,29 s** en 768, contre 2,30–2,45 s sans tiling en 768 (1024 sans
   tiling ne termine pas). Le total 1024 tiled reste ~**101 s/image** (DiT ~90 s + VAE
   ~10,8 s + encodage texte ~0,1 s), 768 tiled ~**51 s**.
3. **`--diffusion-fa` ON vs OFF** : `--diffusion-fa` (alias déprécié de
   `--flash-attn off,diffusion=on`), l'absence de flag (`auto` → sonde « on ») et
   `--flash-attn on` sont **équivalents** : sampling 89,60–90,04 s (hors 1er run à
   91,98 s), 1024 tiled ~100,7–101,1 s, GTT 6,60–6,66 Go. `--flash-attn off` coûte
   **+7,6 s (+8,5 %) au sampling** (97,38 s, total 108,62 s) et **+4,0 Go de GTT pic**
   (10,64 Go) : le laisser ON (garder `--diffusion-fa` ou passer à `--flash-attn on`,
   sans gain mesurable).
4. **Steps 4/6/8/9 (1024 tiled, euler)** : 45,91 s / 67,28 s / 89,82 s / 100,84–103,15 s
   au total (sampling 36,01 / 56,86 / 78,94 / 89,78–91,98 s, soit ~9,0–10,2 s/step ;
   VAE ~9,65–10,81 s). 4 steps divise le temps par ~2,2 mais la qualité à 4/6/8 steps
   n'a **pas** été évaluée : ne pas changer le défaut `--steps 9`.
5. **Samplers (1024 tiled, 9 steps)** : euler, lcm, dpm++2m et res_multistep donnent
   tous ~90,0 s de sampling et ~101,1 s au total (écarts ≤ 1 %, non significatifs).
   Aucun gain de vitesse à changer de sampler ; garder `euler`. Le binaire reconnaît
   21 samplers (`--help` + `/sdcpp/v1/capabilities`).
6. **Profilage** : encodage texte Qwen3-4B négligeable (~0,1 s pour 23 jetons) ;
   DiT dominé par `MUL_MAT` (76,4 % du GPU sampling en 1024) et `FLASH_ATTN_EXT`
   (19,9 %) ; `GGML_VK_PERF_LOGGER=1` n'a **pas** ralenti de façon mesurable
   (102,31 s avec vs 100,67–103,15 s sans).
7. **Changement de rôle appliqué** (preuve chiffrée ci-dessus) : ajout de `--vae-tiling`
   au bloc `Z-Image-Turbo` de `templates/llama-swap.yaml.j2`, test adapté dans
   `tests/test_inference_and_presets.py`. Aucun autre réglage changé.
8. **Non testé** : build CI de `sd-server` patché / sous-module `ggml` (§5.1), TinyVAE
   `taef1`/TAESD (§5.2), qualité visuelle des étapes/samplers, 1024 sans tiling mené
   jusqu'au bout (impossible : OOM), autres tailles de tuile VAE.

## 1. Protocole et incidents

- **Préflight initial** (`card-preflight.py --no-wake --max-temp-c 85`) : `ready:true`
  (exit 0), MemAvailable 7,69 GiB, températures max 81,2 °C (nct 81,0 / amdgpu 77,0 /
  k10 81,2), GTT 5,49 GiB, pack Nemotron/Hindsight actif (`llama-server` PID 6837).
- **Maintenance gateway** : `POST /admin/maintenance {"enabled":true,"reason":"#286
  imagegen","ttl_seconds":7200}` → HTTP 200, `enabled_at 2026-12-27T01:35:49Z`,
  `expires_at 03:35:49Z`. Clé admin jamais affichée.
- **Attente `active_requests=0`** : le compteur est resté bloqué à 1 pendant ~7 min alors
  que `llama-server` (`/slots`) montrait `is_processing:false` et `/metrics`
  `requests_processing 0`, avec seuls des rejets 503 `hindsight` en boucle ; passé à 0 à
  **01:42 UTC**, puis arrêt de `llama-swap.service` (unité utilisateur `bc250-llm`) →
  `inactive`, GTT retombé à 13 185 024 B, MemAvailable 14 098 964 kB.
- **Bac à sable** : `/var/tmp/bench-sd-286/` uniquement (`run_sd.sh`, `bench_gen.py`,
  `bench_sdapi.py`, `guard.sh`, `logs/`, `out/`). Aucune modification de configuration de
  production sur la carte, aucun POST `/admin/wake`, aucun cycle d'alimentation.
- **Serveur** : unité transitoire `bench-sd-286` (`systemd-run --uid=bc250-llm`), port
  18286, `LD_LIBRARY_PATH` vers l'install `sd-master-1173-95bb623`, flags de base
  `--cfg-scale 1 --steps 9 --sampling-method euler` + flags de la condition. Modèles
  `/var/lib/bc250/models/image/{z_image_turbo-Q4_K.gguf, ae.safetensors,
  Qwen3-4B-Instruct-2507-Q4_K_M.gguf}`.
- **Requêtes** : `/sdapi/v1/txt2img` (A1111) pour passer `steps`, `sampler_name`,
  `width`, `height`, `seed`, `cfg_scale` par requête. Limite constatée :
  `/v1/images/generations` (OpenAI) a **ignoré** `steps: 2` demandé au smoke test
  (le log montre `sampling started: method=euler, steps=9`, défaut serveur).
- **Mesures** : échantillonnage toutes les 250 ms de GTT, MemAvailable, températures
  amdgpu/k10/nct, RSS/HWM ; timings de phases lus dans le log `sd-server`
  (`computing condition graph completed`, `sampling completed`, `computing vae decode
  graph completed`) et durées mur côté client. Prompt 1024 : « A lighthouse on a rocky
  coast at sunset, oil painting, warm light » ; prompt 768 : « A red fox sitting in
  snow, photorealistic » ; `seed=42`, `cfg_scale=1`.
- **Échauffement** : après chaque redémarrage, un warmup 256×256 1 step charge les
  poids (Qwen3 3,07 s / DiT 4,68–4,71 s / VAE 0,40 s au 1er appel) ; les runs mesurés
  suivent après refroidissement. L'encodage texte est mis en cache par
  `conditioning_cache` : un prompt déjà vu donne `conditioning cache hit` (~95 ms
  économisés, négligeable) ; un prompt neuf coûte ~89–101 ms une fois le modèle chargé
  (1,7–3,4 s au tout premier appel, chargement/compilation compris).
- **Refroidissement** : attente avant chaque run de edge ≤ 59–62 °C et k10 ≤ 64–70 °C
  (k10 ≤ 68 °C pour les runs 1024). Malgré cela, le burst de démarrage du GPU fait
  monter edge à 88–89 °C en 1–2 s sur les runs tiled, et les runs **sans tiling** ont
  dépassé les seuils (edge 92–93 °C, Tctl 86,25–87,5 °C), voir §6.

### 1.1 Anomalies / incidents relevés

- **OOM global au test 1024×1024 sans `--vae-tiling`** (condition B, 02:38:46 UTC) :
  le sampling se termine (89,11 s), puis le décodage VAE non tilé fait grimper GTT à
  **13 262 503 936 B** (13,26 Go, valeur maximale réellement échantillonnée, pic en
  cours de croissance) et tomber `MemAvailable` à **66 184 kB** (66 Mo) ; `edge` 92,0 °C, `k10` 87,5 °C, `nct` 87,0 °C. Le noyau
  déclenche l'OOM killer (`dmesg` : `Out of memory: Killed process 22776 (sd-server)
  total-vm:19439288kB`, PID 22776, `uid=1002`), tue aussi des processus de session
  (`mpris-proxy`, `sd-pam`, instances `systemd` des utilisateurs) ; l'orchestrateur
  rapporte `user@1002.service` (bc250-llm) tué à 02:38:47 UTC. Côté client :
  `RemoteDisconnected` après 100,57 s. La carte n'a pas rebooté ni cyclé
  d'alimentation ; l'orchestrateur a restauré `llama-swap` et levé la maintenance.
  Conclusion : **1024×1024 sans tiling est infaisable sur UMA 512**.
- **Dépassements thermiques** : sur les runs **sans tiling**, le décodage VAE fait
  monter edge à **92–93 °C** et Tctl à 86,25–87,5 °C (768 : edge 93,0 / k10 86,5 ;
  1024 : edge 92,0 / k10 87,5). Sur les runs tiled, edge atteint **88–89 °C** pendant
  1–2 s au burst de démarrage (même en partant de 58–60 °C), puis reste à 83–85 °C
  en régime ; Tctl max observé **85,625 °C** (≤ 86) et nct 85 °C (sauf un run 768 à
  86,0). Les seuils edge < 88 / Tctl < 86 n'ont donc pas été strictement tenus sur
  tous les runs, en particulier ceux sans tiling.
- **Avertissements binaire** : `--diffusion-fa is deprecated; use --flash-attn
  off,diffusion=on instead` ; `conv2d direct auto: Vulkan0 -> off (probe output check
  failed)` ; `conv3d direct auto: Vulkan0 -> off`. En mode `auto`,
  `flash attention auto: Vulkan0 -> on (probe: normal 1.548 ms, flash 1.186 ms)`.
- **Variabilité** : le 1er run 1024 euler tiled (C) donne 103,15 s / sampling 91,98 s,
  son répétable C2 donne 100,84 s / 89,78 s ; les autres runs 1024 tiled sont à
  100,67–101,19 s. Écart run-à-run ~±1–2 s.

## 2. Profilage 3 phases (`GGML_VK_PERF_LOGGER=1`)

Runs avec `GGML_VK_PERF_LOGGER=1` dans l'environnement du serveur. Les blocs
`Vulkan Timings` sont agrégés par phase via `parse_sd_perf.py` (même méthode que #285) :
phase *condition* = blocs avant `sampling started`, phase *sampling* = blocs entre
`sampling started` et `sampling completed`, phase *VAE decode* = blocs après
`sampling completed`.

| Condition | Encodage texte (Qwen3-4B) | Débruitage DiT (9 steps, euler) | Décodage VAE (ae.safetensors) | Total mur | GTT pic | MemAvailable min | Températures max (edge / k10 / nct) |
|---|---:|---:|---:|---:|---:|---:|---|
| **1024×1024**, `--diffusion-fa --vae-tiling` | **117 ms** (98,2 ms GPU ; 23 jetons) | **90,98 s** (88,18 s GPU) | **10,95 s** (10,42 s GPU ; 49 blocs/tuiles) | **102,31 s** | **6 611 951 616 B** (6,61 Go) | 7 120 648 kB | **88,0 / 85,625 / 85,0** |
| **768×768**, `--diffusion-fa` **sans tiling** (flags prod) | 112 ms *cache hit* (non mesuré à vide ; cf. 1024) | **44,34 s** (42,38 s GPU) | **2,30 s** (1,382 s GPU ; 1 bloc) | **46,92 s** | **11 993 182 208 B** (11,99 Go) | 2 074 616 kB | **93,0 / 86,5 / 86,0** |

Répartition GPU des blocs (temps GPU cumulé) :

| Phase | Blocs | Total GPU | Top ops |
|---|---:|---:|---|
| 1024 condition | 1 | 98,2 ms | `MUL_MAT` 94,1 ms (95,8 %), `CONT` 1,1 ms, `ADD` 0,7 ms, `RMS_NORM_MUL` 0,7 ms, `GLU` 0,5 ms |
| 1024 DiT sampling | 1 206 | 88,18 s | `MUL_MAT` **67,36 s (76,4 %)**, `FLASH_ATTN_EXT` **17,57 s (19,9 %)**, `RMS_NORM_MUL` 0,80 s (0,9 %), `MUL` 0,67 s, `SCALE` 0,64 s, `GLU` 0,46 s, `ADD` 0,44 s, `SCALE_CAST_F16` 0,21 s |
| 1024 VAE decode (tiling) | 49 | 10,42 s | `MUL_MAT` 4,54 s (43,6 %), `IM2COL` **3,12 s (30,0 %)**, `ADD` 1,16 s (11,1 %), `GROUP_NORM` 0,62 s (6,0 %), `MUL` 0,47 s, `SILU` 0,27 s, `CONT` 0,14 s, `UPSCALE` 0,07 s |
| 768 DiT sampling (sans tiling) | 1 206 | 42,38 s | `MUL_MAT` **35,44 s (83,6 %)**, `FLASH_ATTN_EXT` **5,22 s (12,3 %)**, `RMS_NORM_MUL` 0,44 s (1,0 %), `SCALE` 0,35 s, `MUL` 0,35 s, `ADD` 0,23 s, `GLU` 0,23 s |
| 768 VAE decode (sans tiling) | 1 | 1,382 s | `MUL_MAT` 567,5 ms (41,1 %), `IM2COL` **454,0 ms (32,9 %)**, `ADD` 138,2 ms, `GROUP_NORM` 92,6 ms, `MUL` 56,5 ms, `SILU` 31,7 ms, `CONT` 25,8 ms, `UPSCALE` 8,7 ms |

**Lecture** : le perf logger ne pénalise pas le débit ici (1024 tiled : 102,31 s avec
perf logger contre 100,84 s sans pour la même condition C2). L'encodage texte Z-Image
(Z-Image utilise Qwen3-4B, 23 jetons de prompt, 35 couches) est négligeable. Le DiT
coûte ~9,8 s/step en 1024 et ~4,7 s/step en 768, dominé par `MUL_MAT` (poids Q4_K) et
`FLASH_ATTN_EXT` (19,9 % en 1024, en hausse avec la résolution). Le décodage VAE tilé
en 1024 exécute 49 tuiles (grille 7×7, tuile 256×256, overlap 0,5) et coûte 10,4 s GPU
dont 30 % d'`IM2COL` ; sans tiling en 768 il ne coûte que 1,4 s GPU mais ~5,5 Go de GTT
supplémentaires et fait flamber les températures.

## 3. A/B flags `sd-server` (sans perf logger)

### 3.1 Flash attention et VAE tiling (1024×1024 sauf mention, euler 9 steps, seed 42)

| Condition (flags serveur) | Sampling (log) | VAE decode (log) | Total mur | GTT pic (octets) | MemAvailable min | Edge max / k10 max / nct max | Commentaire |
|---|---:|---:|---:|---:|---:|---|---|
| `--diffusion-fa --vae-tiling` (run C) | 91,98 s | 10,81 s | 103,15 s | 6 597 779 456 B (6,60 Go) | 7 421 832 kB | 88,0 / 85,625 / 85,0 | 1er run, outlier lent |
| `--diffusion-fa --vae-tiling` (run C2) | 89,78 s | 10,72 s | **100,84 s** | 6 656 323 584 B (6,66 Go) | 7 362 464 kB | 89,0 / 85,5 / 85,0 | répétition du run C |
| **sans flag FA** (`auto` → sonde on) | 89,79 s (D) / 90,04 s (D2) | 10,72 / 10,81 s | 100,86 / 101,10 s | 6 658 539 520 B (6,66 Go) | 7 187 128 kB | 88–89 / 85,5 / 85,0 | défaut binaire |
| `--flash-attn on --vae-tiling` | 89,60 s | 10,72 s | **100,67 s** | 6 598 946 816 B (6,60 Go) | 7 220 840 kB | 89,0 / 85,375 / 85,0 | équivalent à `--diffusion-fa` |
| **`--flash-attn off --vae-tiling`** | **97,38 s (+8,5 %)** | 10,72 s | **108,62 s** | **10 636 972 032 B (10,64 Go, +4,0 Go)** | 3 478 716 kB | 88,0 / 85,625 / 85,0 | FA clairement défavorable |
| `--diffusion-fa` **sans `--vae-tiling`** (prod) | 89,11 s puis **OOM** | interrompu | 100,57 s → `RemoteDisconnected` | **13 262 503 936 B (13,26 Go)** | **66 184 kB** | **92,0 / 87,5 / 87,0** | **OOM-kill global du noyau** |
| 768×768 `--diffusion-fa --vae-tiling` | 45,35 s | 5,29 s | **50,88 s** | 6 486 142 976 B (6,49 Go) | 7 534 292 kB | 89,0 / 85,625 / 85,0 | sûr |
| 768×768 `--diffusion-fa` sans tiling (prod, sans perf) | 42,59 s | 2,45 s | **45,29 s** | **11 976 650 752 B (11,98 Go)** | 2 206 136 kB | **92,0 / 86,25 / 86,0** | plus rapide mais mémoire/thermique hors seuils |

Gain du tiling en 1024 : passage d'un **OOM** (pic 13,26 Go, `MemAvailable` 66 Mo,
edge 92 °C, Tctl 87,5 °C) à un run fiable à **6,60 Go de GTT pic** et edge 88–89 °C,
pour ~10,8 s de décodage VAE. En 768, le tiling coûte +2,84 s de VAE (5,29 vs 2,45 s)
et économise **5,49 Go de GTT pic** (6,49 vs 11,98 Go) et ~3 °C d'edge (89 vs 92 °C).

### 3.2 Steps (1024×1024, `--diffusion-fa --vae-tiling`, euler, seed 42)

| Steps | Sampling | VAE decode | Total mur | s/step (sampling) | GTT pic | Edge / k10 / nct max |
|---:|---:|---:|---:|---:|---:|---|
| 4 | 36,01 s | 9,65 s | **45,91 s** | 9,00 | 6 597 877 760 B (6,60 Go) | 88,0 / 85,625 / 85,0 |
| 6 | 56,86 s | 10,17 s | **67,28 s** | 9,48 | 6 597 877 760 B (6,60 Go) | 88,0 / 85,5 / 85,0 |
| 8 | 78,94 s | 10,63 s | **89,82 s** | 9,87 | 6 597 877 760 B (6,60 Go) | 88,0 / 85,5 / 85,0 |
| 9 | 89,78 s (C2 ; 91,98 s C) | 10,72 s (10,81 s C) | **100,84 s** (103,15 s C) | 9,98 (10,22 C) | 6 656 323 584 B (6,66 Go ; 6,60 C) | 89,0 / 85,5 / 85,0 |

Les poids et le VAE sont chargés une seule fois par session ; tous ces runs partagent le
même serveur C. La qualité d'image à 4/6/8 steps n'a pas été évaluée (les PNG sont dans
`/var/tmp/bench-sd-286/out/c_1024_steps{4,6,8,9}.png`), donc le défaut `--steps 9` n'est
pas modifié.

### 3.3 Samplers (1024×1024, `--diffusion-fa --vae-tiling`, 9 steps, seed 42)

| Sampler | Sampling | VAE decode | Total mur | GTT pic | Edge / k10 / nct max |
|---|---:|---:|---:|---:|---|
| euler (référence C2 / C) | 89,78 s (91,98 s C) | 10,72 s (10,81 s C) | 100,84 s (103,15 s C) | 6,66 Go (6,60 C) | 89,0 / 85,5 / 85,0 |
| lcm | 89,96 s | 10,81 s | **101,02 s** | 6,60 Go | 88,0 / 85,5 / 85,0 |
| dpm++2m | 90,14 s | 10,72 s | **101,13 s** | 6,60 Go | 88,0 / 85,5 / 85,0 |
| res_multistep | 90,09 s | 10,81 s | **101,19 s** | 6,60 Go | 88,0 / 85,5 / 85,0 |

Écarts ≤ 1 % entre samplers (bruit run-à-run du même ordre, cf. C vs C2) : **aucun
bénéfice de vitesse** à changer d'euler. Samplers reconnus par le binaire
(`--help` et `/sdcpp/v1/capabilities`) : `euler, euler_a, heun, dpm2, dpm++2s_a,
dpm++2m, dpm++2mv2, ipndm, ipndm_v, lcm, ddim_trailing, tcd, res_multistep, res_2s,
er_sde, euler_cfg_pp, euler_a_cfg_pp, euler_ge, dpm++2m_sde, dpm++2m_sde_bt, lms`
(21). Seuls euler, lcm, dpm++2m et res_multistep ont été mesurés. Schedulers :
`discrete, normal, karras, exponential, ays, gits, sgm_uniform, simple, smoothstep,
kl_optimal, lcm, bong_tangent, ltx2, logit_normal, flux2, flux, beta, llada_image` ;
aucun scheduler alternatif testé (le défaut `discrete`/`get_sigmas with discrete
scheduler` a été conservé).

## 4. Recommandations pour `llama-swap.yaml.j2`

Bloc `Z-Image-Turbo` actuel + seul ajout recommandé et appliqué :

```
      --diffusion-fa
      --vae-tiling
      --cfg-scale 1 --steps 9 --sampling-method euler
```

- **`--vae-tiling` : OUI, obligatoire** (preuve : OOM 1024 sans tiling ; GTT pic
  6,60 vs 13,26 Go ; 768 6,49 vs 11,98 Go et edge 89 vs 92 °C).
- **`--diffusion-fa`** : conservé. C'est un alias déprécié de `--flash-attn
  off,diffusion=on` ; mesuré équivalent au défaut `auto` et à `--flash-attn on`
  (100,67–101,10 s). Le retirer ne change rien ; `--flash-attn off` est à proscrire
  (+8,5 % sampling, +4,0 Go). Un passage à `--flash-attn on` supprimerait
  l'avertissement de dépréciation sans gain mesurable — non fait ici pour un
  changement minimal.
- **`--steps 9`, `--sampling-method euler`, `--cfg-scale 1`** : inchangés (pas de
  gain sampler ; qualité des petits steps non évaluée).
- **`bc250_sd_ttl_seconds: 300`** : inchangé (TTL non étudié ; une génération 1024
  dure ~101 s, 768 ~51 s).
- **Pas de `--vae-tile-size` alternatif** : la tuile par défaut 256×256 (49 tuiles en
  1024, overlap 0,5) est le seul réglage mesuré ; une tuile plus grande réduirait
  peut-être les 10,8 s de VAE mais n'a pas été testée et augmenterait la mémoire.

## 5. Faisabilité build CI, patchs `ggml-vulkan` et TinyVAE `taef1` (non testé)

### 5.1 Patchs `ggml-vulkan` dans stable-diffusion.cpp

- **Constat** : `sd-server` est installé depuis l'archive binaire précompilée amont
  `master-1173-95bb623` (dépendances `libggml-vulkan.so`, `libggml-cpu-*.so`,
  `libstable-diffusion.so` fournies dans le zip). Nos patchs `ggml-vulkan` archivés
  dans `roles/bc250_node/files/patches/` (`bc250-vulkan-opt-v2.patch`, `fa-fix.patch`,
  `loyal-puli-hadamard.patch`, `rms-norm-wg1024.patch`) ciblent le `ggml` de
  **llama.cpp** au commit `ca717f3` (ex. `fa-fix.patch` vise `ggml_vk_flash_attn` et
  l'ordre d'application est documenté sur `ca717f3`) ; ils sont appliqués par
  `.github/workflows/build-llama-patched.yml` pour produire `llama-patched-ca717f3-v3`.
  Le sous-module `ggml` de stable-diffusion.cpp est un commit distinct : **rien ne
  garantit que ces patchs s'appliquent tels quels** ; aucune compilation ni
  vérification de `git apply --check` n'a été faite pendant cette campagne (pas de
  clone du dépôt amont, pas de build). Un build CI dédié nécessiterait : cloner
  stable-diffusion.cpp au commit `95bb623` + son sous-module `ggml`, vérifier si les
  correctifs amont y sont déjà, rebaser les patchs, compiler Vulkan et comparer.
- **Gain potentiel mesuré (perf logger, 1024 tiled)** : DiT sampling 88,18 s GPU =
  `MUL_MAT` 67,36 s (76,4 %) + `FLASH_ATTN_EXT` 17,57 s (19,9 %) + reste 3,25 s.
  `fa-fix.patch` cible le flash attention → plafond théorique ~17,6 s (≈ 17 % du total
  102 s) ; `rms-norm-wg1024.patch` cible `RMS_NORM_MUL` 0,80 s (0,9 % du sampling,
  marginal) ; le futur gain `mul_mm` #227 ciblerait `MUL_MAT` 67,4 s (76,4 %), le
  levier le plus gros mais **non mesuré ici** (pas de patch ni de build appliqué).
  En VAE tilé, `IM2COL` pèse 3,12 s (30 %) du décodage : un autre levier éventuel,
  hors périmètre des patchs cités.

### 5.2 TinyVAE `taef1` / TAESD

- Le binaire expose bien `--taesd <path>` (`--tae` alias, « Using Tiny AutoEncoder for
  fast decoding (low quality) »), `--taesd-preview-only` et `--model-args` ; aucun
  fichier TAESD/`taef1` n'est présent dans `/var/lib/bc250/models/image/` (seuls
  `ae.safetensors`, `z_image_turbo-Q4_K.gguf`, `Qwen3-4B-Instruct-2507-Q4_K_M.gguf`),
  rien n'a été téléchargé ni testé.
- **Potentiel** : le décodage VAE pèse 10,72–10,95 s en 1024 tilé (≈ 10,6 % du total
  de ~101 s) et 5,29 s en 768 (≈ 10,4 % de ~51 s), 0,40 s en 256. Un décodeur TinyVAE
  compatible FLUX/Z-Image pourrait donc économiser jusqu'à ~10 s en 1024 pour des
  usages aperçu/vignettes (Trilium, BUSY Bar, Tronic), mais la compatibilité `taef1`
  avec Z-Image, la qualité et le gain réel ne sont **pas vérifiés** ; l'option
  `--taesd-preview-only` indique une utilisation prévue pour les aperçus, pas pour
  l'image finale. Toute adoption demanderait un téléchargement épinglé URL+SHA256, un
  A/B mesuré et une validation visuelle.

## 6. Limites et non mesuré

- **1024×1024 sans `--vae-tiling`** : processus tué par l'OOM pendant le décodage VAE ;
  le pic GTT réel est inconnu (13,26 Go mesuré avant mort, pic en cours de croissance), pas de temps VAE ni de
  PNG. En 768 sans tiling, un seul run normal (45,29 s) + un run perf (46,92 s).
- **Thermique** : seuils edge < 88 °C / Tctl < 86 °C dépassés sur les runs sans tiling
  (edge 92–93, Tctl 86,25–87,5) et brièvement sur les runs tiled (edge 88–89 au burst
  de démarrage ; Tctl ≤ 85,625). Cooldowns avant chaque run (edge ≤ 59–62, k10 ≤ 64–70)
  insuffisants pour empêcher le burst à 88–89. Le run 512 smoke initial (avant la
  campagne de mesure) a aussi atteint edge 88,0.
- **Mesures uniques** : la plupart des conditions n'ont qu'un run ; seules euler 1024
  tiled (C/C2) et `auto` (D/D2) ont une répétition. Pas de mesure de qualité d'image
  (steps 4/6/8, samplers), pas de test de `seed` différent, un seul prompt par
  résolution, pas de batch (`n>1`), pas de test `steps`/`sampler` en 768.
- **Non testé** : `--vae-tile-size` / `--vae-relative-tile-size`, schedulers, modes
  `--cache-mode` (easycache/etc.), `--taesd`, `--offload-to-cpu`, `--max-vram`,
  `-t/--threads`, `--conv-direct`, `--type`, `--llm` sur CPU, build patché,
  quantification alternative, image-to-image/édition.
- **API** : `/sdapi/v1/txt2img` (A1111) utilisée pour les paramètres par requête ;
  `/v1/images/generations` n'a pas pris en compte `steps` demandé (9 steps exécutés
  pour 2 demandés) — comportement à connaître si la passerelle expose cette route.
- **État final carte** (vérifié en lecture seule à 02:41 UTC après restauration
  orchestrateur) : `llama-swap.service` `active`, `http://127.0.0.1:8080/health` 200,
  gateway `/health` 200 `backend: ready`, maintenance `enabled:false`,
  `active_requests: 2`, aucun `sd-server` résiduel, préflight `--no-wake` exit 0
  `ready:true` (MemAvailable 7,83 GiB, GTT 5,41 GiB, températures max 88,2 °C —
  nct 88,0 / k10 88,2 / amdgpu 85,0 — pendant le rechargement du pack Nemotron).

## 7. Artefacts

- Carte : `/var/tmp/bench-sd-286/` (`logs/*.log`, `out/*.json`, `out/*.samples.json`,
  `out/*.png`, `scripts run_sd.sh bench_gen.py bench_sdapi.py guard.sh`, `caps.json`).
- Worktree : `docs/bc250/issue-286-imagegen-vulkan.md`,
  `roles/bc250_node/templates/llama-swap.yaml.j2` (`--vae-tiling`),
  `tests/test_inference_and_presets.py` (assertion associée).
