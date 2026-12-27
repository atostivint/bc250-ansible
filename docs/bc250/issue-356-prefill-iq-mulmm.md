# #356 — Expérimentation kernels prefill : déquant groupée IQ2/IQ3 dans `mul_mm.comp` + tuile MEDIUM gfx1013

Campagne du **27/12/2026** (maintenance gateway activée à **04:52 UTC**, levée à
**05:30 UTC** ; arrêt de `llama-swap.service` à **04:57:52 UTC**, redémarrage à
**05:29:50 UTC** environ) sur la carte BC-250 (RADV GFX1013, gfx1013/RDNA1, UMA 512,
`MemTotal` 15 559 028 KiB, noyau `7.2.15-ogc1.1.fc45.x86_64`, wave32, sans matrix
cores, `int dot: 0`). Source d'expérimentation :
`/var/tmp/bc250-opt-audit/llama.cpp`, HEAD `bc9c073` (config Release `-j 8`,
`-march=znver2`, `GGML_VULKAN=ON`, codegen shaderc au runtime), build
`/var/tmp/bc250-opt-audit/build-patched` — le même arbre/build que #225 et #227.
**Verdict : NO-GO.** La variante A (`LOAD_VEC_A = 16` pour `iq2_xxs`/`iq2_s`/`iq3_xxs`/
`iq3_s`, métadonnées partagées entre deux groupes de 8 éléments) est correcte
(`test-backend-ops` ciblé 232/232 + 131/131, parité greedy SHA256 identique sur les
4 modèles) et apporte un gain **faible** : **+1,1 à +4,0 % en `pp512`**, mais
statistiquement étayé pour **Qwen3.6 seul** (+8,59 t/s pour σ_diff ≈ 2,0 t/s) ;
Muse (+5,89 vs σ_diff ≈ 6,35), gemma-4 (+10,0 vs ≈ 12,3) et GLM (+5,5 vs ≈ 3,4,
1,6σ) sont dans le bruit ou à sa marge d'après les ± affichés. `pp2048` : **−1,0 à
+1,8 %** (dans le bruit) ; `tg128` inchangé. Les indices convergents restent le
profil noyau (§4 : `iq3_s` ≈ −3,9 % net, `iq3_xxs` ≈ −2 %) et la cohérence des
4 signes positifs en `pp512`. Très loin de l'objectif **+15 à +40 %**. Aucun patch n'est archivé dans `roles/`, aucun changement
de rôle, de workflow ou de test. Le patch de travail et les logs bruts restent
uniquement dans le bac carte `/var/tmp/bench-prefill-iq/`.

## 0. Synthèse

1. **Base réelle du chemin IQ** : les types IQ ne passent pas par la branche
   `MULMAT_QUANT` de `mul_mm.comp` mais par les branches statiques `DATA_A_IQ2_XXS`,
   `DATA_A_IQ2_S`, `DATA_A_IQ3_XXS`, `DATA_A_IQ3_S` de `load_a_to_shmem`
   (`mul_mm_funcs.glsl`), compilées avec `LOAD_VEC_A = lut_load_vec_a() = 8`
   (`vulkan-shaders-gen.cpp`). Sur gfx1013 non-coopmat, `mul_mat_l[*]` est désactivé
   (`ggml_vk_amd_large_tile_supported` exige `coopmat_support`) : seules les tuiles
   SMALL et MEDIUM sont sélectionnables sur gfx1013 (la tuile LARGE existe dans le
   code mais `mul_mat_l[*] = false`). Pour les types LUT, le dense (`MUL_MAT`, `tc_mmq`) utilise
   `m_warptile_mmq` et le `MUL_MAT_ID` (`tc_mmqid`) utilise `m_warptile_mmqid`, tous
   deux égaux à **{BLOCK_SIZE 128, BM 64, BN 64, BK 32, WM 32, WN 32, WMITER 2, TM 4,
   TN 2, TK 1, WARP 32}**, `wg_denoms` {64, 64, 1}. Avec `LOAD_VEC_A = 8` et BK = 32,
   `loadr_a = lid % 4` : les 4 lanes `4c+0..4c+3` traitent les 4 unités de 8 éléments du
   **même groupe de 32 éléments** d'une ligne et rechargent chacune `d` et le mot de
   métadonnées (`signs`/`scales`/`qh`) — 4× par groupe.
2. **Variante A** : `LOAD_VEC_A = 16` pour les 4 types. Chaque thread traite 16
   éléments consécutifs = deux groupes de 8 éléments d'un même groupe de 32 (paires
   `iqs` pair/impair) : `d`, `db`, le mot `signs` (IQ2_XXS, IQ3_XXS), `scale` + `qh`
   + `signs` (IQ3_S), `scale` + `qh` (IQ2_S) sont chargés/calculés **une fois pour 16
   éléments** au lieu de deux fois ; les `qs` et signes adjacents sont lus par paires
   de 16 bits (`data_a_packed16`). Arithmétique flottante inchangée (mêmes expressions
   float/f16 que la branche 8 éléments). Thread layout : `BK/16 = 2` → `row ∈ {0,1}`,
   `loadc_a = lid/2`, `loadstride_a = BLOCK_SIZE*16/BK` = 64 (MEDIUM BM 64), 16 (SMALL
   BM 32), 64 (LARGE BM 128) ; couvre BM sans borne hors tuile.
3. **Gain mesuré (llama-bench, `-r 3` pour pp512/tg128, `-r 2` pour pp2048)** :
   voir §3. `pp512` : Qwen3.6 **+1,09 %** (+8,59 t/s, σ_diff ≈ 2,0 t/s → seul écart
   net), Muse **+4,01 %** (+5,89, σ_diff ≈ 6,35), gemma-4 **+2,26 %** (+10,0,
   σ_diff ≈ 12,3), GLM **+1,28 %** (+5,50, σ_diff ≈ 3,4, soit 1,6σ) — hors Qwen3.6,
   dans le bruit ou à sa marge d'après les ± affichés. `pp2048` : Qwen3.6 −0,95 %
   (−7,0 t/s, σ_diff ≈ 21,9), Muse +1,84 % (+2,37, σ_diff ≈ 9,2), donc dans le
   bruit. Les indices convergents sont le profil noyau (§4) et la cohérence des
   4 signes positifs en `pp512`. `tg128` : aucune régression (écarts ≤ 0,1 t/s,
   sauf Muse +0,49 t/s dans le bruit ±0,7).
   Profil `GGML_VK_PERF_LOGGER=1` Muse : temps GPU prefill −5,42 % brut, mais les
   noyaux **non modifiés** `q4_K`/`q5_K` dérivent de −3,2 à −4,8 % entre les deux
   passes (horloge/thermique) ; corrigé de cette dérive, le gain net par noyau est
   ≈ **−3,9 % sur `iq3_s`**, **−2 % sur `iq3_xxs`**, **≈ 0 sur `iq2_s`**, soit ≈ −2 %
   sur le prefill GPU total.
4. **Variante B (tuile MEDIUM RDNA1)** : `m_warptile_mmq` et `m_warptile_mmqid`
   remplacés pour RDNA1 non-coopmat sans int-dot par **{256, 128, 64, 32, 32, 32, 2, 4,
   2, 1, 32}** (8 warps de 32, BM 128 × BN 64) et `m_mmq_wg_denoms = {128, 64, 1}`,
   appliquée par-dessus A. Mesurée sur Qwen3.6 seul : `pp512` **795,38 ± 16,65 t/s**
   contre 795,68 ± 1,75 pour A seule → **neutre** (la variance a explosé), non retenue.
   Le patch hôte est conservé dans le bac (`variantB-host.patch`), pas dans le rôle.
5. **Verdict** : le chemin est plafonné par le débit FMA/utilitaire du shader (les
   noyaux `mul_mm` IQ atteignent déjà 7,3–9,5 TFLOPS sur le profil #227) et non plus
   par les recharges de métadonnées, que A supprime presque entièrement. Le gain
   plafonne à +1,1 à +4,0 % (au mieux ~4 %, Muse `pp512`) : **NO-GO** pour
   l'archivage et tout changement de rôle.

## 1. Protocole

- Passerelle en maintenance (`POST /admin/maintenance`, `enabled=true`, raison
  `#356 prefill iq`, TTL 7200 s) ; `active_requests` attendu à 0 (2 requêtes Hindsight
  en vol, 0 atteint après ~5 min 20 s). Clé admin BWS lue en variable de processus
  uniquement, jamais écrite sur disque.
- `llama-swap.service` (utilisateur `bc250-llm`, uid 1002) arrêté à 04:57:52 UTC ;
  un seul travail GPU à la fois ; aucun `POST /admin/wake`, aucun cycle alimentation.
- **Fenêtre thermique** : un premier essai combiné `-p 512,2048 -n 128 -r 3` a été
  interrompu par le garde thermique à **edge 88 °C** (rc 143) après `pp512` ; cet
  essai utilisait de plus `build-stock` (`build: ca717f3 (1)`, `tg128` 92,76 t/s ≠
  référence `bc9c073` 108,29 t/s), donc écarté. Toutes les mesures retenues sont
  séparées en passes `short` (les 4 modèles) et `long` (Qwen3.6 et Muse seulement),
  précédées d'un retour au calme (`waitcool.sh`, seuils edge ≤ 65–67 °C et
  k10temp ≤ 74–76 °C) :
  - `short` : `llama-bench -m … <flags> -p 512 -n 128 -r 3` ;
  - `long` : `llama-bench -m … <flags> -p 2048 -n 0 -r 2`.
  Garde `run_bench.sh` (poll 1 s) : abandon si edge ≥ 87 °C, k10temp ≥ 86 °C ou
  `MemAvailable` < 300 Mo. Toutes les passes retenues : rc=0, **edge max 84–86 °C**,
  **k10temp max 77–85 °C**, `MemAvailable` min 0,69 GiB (gemma-4 stock), sinon ≥ 1,5 GiB.
- **Flags par modèle** (ceux de #227) :
  - Qwen3.6-35B-A3B IQ2_XXS (`10,01 GiB`) : `-ub 512 -b 2048 -ctk q8_0 -ctv q4_0 -fa 1 -ngl 999 -t 6`
  - Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M (`11,57 GiB`) : `-ub 256 -b 4096 -ctk q8_0 -ctv q4_0 -fa 1 -ngl 999 -t 6`
  - gemma-4-26B-A4B-it-UD-Q3_K_XL (`12,01 GiB`) : `-ub 128 -b 2048 -ctk q4_0 -ctv q4_0 -fa 1 -ngl 999 -t 6`
  - GLM-4.7-Flash-UD-IQ3_XXS (`12,01 GiB`) : `-ub 384 -b 4096 -ctk q4_0 -ctv q4_0 -fa 1 -ngl 999 -t 6`
- Chemins modèles vérifiés sur `/var/lib/bc250/models/` (4 fichiers lisibles, tailles
  conformes). Campagne sur le build `build-patched` **bc9c073** : les shaders
  `mul_mm.comp`/`mul_mm_funcs.glsl` sont identiques entre `ca717f3` et `bc9c073`
  (`git diff --stat ca717f3 bc9c073` ne touche que `ggml-vulkan.cpp`, +32/−10, hors
  `mul_mm`) ; le binaire de production `llama-patched-ca717f3-v3` n'a pas été mesuré
  ni modifié. Rebuild incrémental `ninja -C build-patched -j 8 ggml-vulkan` :
  ~1 min 25–45 s par variante (shaderc runtime), `rc=0` à chaque fois.
- Logs bruts, scripts et patchs : `/var/tmp/bench-prefill-iq/` (carte).

## 2. Ce qui a été implémenté (patch de travail, bac uniquement)

`variantA/variantA.patch` (210 lignes, 2 fichiers, +148/−2 dans `mul_mm_funcs.glsl`,
+4/−1 dans `vulkan-shaders-gen.cpp`) :

- `vulkan-shaders-gen.cpp` : `lut_load_vec_a()` retourne `"16"` pour `iq2_xxs`,
  `iq2_s`, `iq3_xxs`, `iq3_s` (inchangé : 8 pour `iq1_s`/`iq1_m`/`iq2_xs`/`iq4_xs`,
  4 sinon). BK vaut 32 ou 64 sur toutes les tuiles qui génèrent des pipelines LUT, et
  aucun pipeline LUT n'utilise BK=16.
- `mul_mm_funcs.glsl` : nouvelle branche `#if LOAD_VEC_A == 16` dans chacun des blocs
  `DATA_A_IQ2_XXS`, `DATA_A_IQ2_S`, `DATA_A_IQ3_XXS`, `DATA_A_IQ3_S` ; l'ancienne
  branche 8 éléments reste sous `#else` / `#elif LOAD_VEC_A == 8` (le `#else` 2
  éléments de IQ3_XXS/IQ3_S est inchangé). Formules strictement identiques à la
  branche 8 éléments (mêmes `FLOAT_TYPE`/`vec4`/`f16vec2`, mêmes `unpack8`,
  `bitfieldExtract`, `bitCount`, `pack32`), seules les recharges sont mutualisées.

`variantB-host.patch` (bac uniquement, non retenu) : +8 lignes dans
`ggml-vulkan.cpp`, bloc de tuning RDNA1 non-coopmat : `m_warptile_mmq` et
`m_warptile_mmqid` = {256, 128, 64, 32, 32, 32, 2, 4, 2, 1, 32},
`m_mmq_wg_denoms` = {128, 64, 1}.

## 3. Résultats `llama-bench` (stock vs variante A, `build-patched` bc9c073)

`pp512` + `tg128` (`-p 512 -n 128 -r 3`) et `pp2048` (`-p 2048 -n 0 -r 2`). Une passe
par point ; aucune valeur n'est extrapolée.

| Modèle | Test | Stock (t/s) | Variante A (t/s) | Δ |
|---|---|---:|---:|---:|
| Qwen3.6-35B-A3B IQ2_XXS | pp512 | 787,09 ± 0,90 | 795,68 ± 1,75 | **+1,09 %** |
| Qwen3.6-35B-A3B IQ2_XXS | pp2048 | 738,51 ± 18,45 | 731,51 ± 11,87 | **−0,95 %** (bruit) |
| Qwen3.6-35B-A3B IQ2_XXS | tg128 | 108,29 ± 0,25 | 108,37 ± 0,53 | +0,07 % |
| Muse-Glimmer-1.5-30B IQ3_S mix | pp512 | 146,77 ± 4,36 | 152,66 ± 4,62 | **+4,01 %** |
| Muse-Glimmer-1.5-30B IQ3_S mix | pp2048 | 128,77 ± 6,51 | 131,14 ± 6,50 | **+1,84 %** (bruit) |
| Muse-Glimmer-1.5-30B IQ3_S mix | tg128 | 20,48 ± 0,77 | 20,97 ± 0,61 | +2,39 % (bruit) |
| gemma-4-26B-A4B Q3_K_XL | pp512 | 443,18 ± 8,91 | 453,18 ± 8,42 | **+2,26 %** |
| gemma-4-26B-A4B Q3_K_XL | pp2048 | non mesuré | non mesuré | — |
| gemma-4-26B-A4B Q3_K_XL | tg128 | 78,32 ± 0,07 | 78,32 ± 0,06 | 0,00 % |
| GLM-4.7-Flash IQ3_XXS | pp512 | 430,52 ± 2,36 | 436,02 ± 2,47 | **+1,28 %** |
| GLM-4.7-Flash IQ3_XXS | pp2048 | non mesuré | non mesuré | — |
| GLM-4.7-Flash IQ3_XXS | tg128 | 80,18 ± 0,18 | 80,23 ± 0,14 | +0,06 % |

Variante A+B (tuile MEDIUM 256 threads BM128×BN64, Qwen3.6 seulement) : `pp512`
795,38 ± 16,65 t/s, `tg128` 108,34 ± 0,34 t/s → pas de gain sur A, abandonnée.
Thermique des passes retenues (edge / k10temp max) : Qwen3.6 short 86/78 (stock) et
83/77 (A), long 86/85 (stock) et 86/85 (A) ; Muse short 86/85 (stock) et 86/85 (A),
long 86/85 (stock) et 86/85 (A) ; gemma-4 short 85/83 (stock) et 85/82 (A) ; GLM
short 84/82 (stock) et 84/81 (A). Max observé 86 °C (edge) et 85 °C (k10temp), sous
les seuils de la garde (edge ≥ 87 °C, k10temp ≥ 86 °C) ; aucun abandon thermique.

## 4. Profil par noyau `GGML_VK_PERF_LOGGER=1` (Muse, `-p 512 -n 1 -r 1`, -ub 256)

4 blocs « Vulkan Timings » de prefill (n=256) agrégés par noyau, temps GPU total en µs :

| Noyau | Stock (µs) | Variante A (µs) | Δ brut | Part stock |
|---|---:|---:|---:|---:|
| `MUL_MAT iq3_s m=19968 n=256 k=6656` | 1 774 905 | 1 639 526 | −7,6 % | 24,36 % |
| `MUL_MAT iq3_s m=6656 n=256 k=19968` | 989 196 | 916 859 | −7,3 % | 13,58 % |
| `MUL_MAT iq2_s m=19968 n=256 k=6656` | 827 798 | 799 543 | −3,4 % | 11,36 % |
| `MUL_MAT q4_K m=256 n=256 k=6656` (témoin) | 530 649 | 505 079 | −4,8 % | 7,28 % |
| `MUL_MAT iq3_xxs m=19968 n=256 k=6656` | 501 412 | 472 900 | −5,7 % | 6,88 % |
| `MUL_MAT q4_K m=4096 n=256 k=6656` (témoin) | 385 448 | 372 711 | −3,3 % | 5,29 % |
| `MUL_MAT iq3_xxs m=6656 n=256 k=19968` | 376 494 | 355 514 | −5,6 % | 5,17 % |
| `MUL_MAT iq3_xxs m=4096 n=256 k=6656` | 336 736 | 318 710 | −5,4 % | 4,62 % |
| `MUL_MAT q4_K m=6656 n=256 k=19968` (témoin) | 292 174 | 280 967 | −3,8 % | 4,01 % |
| `MUL_MAT q4_K m=19968 n=256 k=6656` (témoin) | 266 794 | 256 925 | −3,7 % | 3,66 % |
| `MUL_MAT q4_K m=6656 n=256 k=4096` (témoin) | 202 446 | 195 256 | −3,6 % | 2,78 % |
| `MUL_MAT q5_K m=6656 n=256 k=19968` (témoin) | 147 442 | 142 233 | −3,5 % | 2,02 % |
| `MUL_MAT q5_K m=6656 n=256 k=4096` (témoin) | 91 046 | 88 096 | −3,2 % | 1,25 % |
| `MUL_MAT iq3_s m=6656 n=256 k=4096` | 87 697 | 81 759 | −6,8 % | 1,20 % |
| **Sous-total des 14 lignes détaillées** | **6 810 237** | **6 426 078** | **−5,64 %** | **93,48 %** |
| Autres noyaux (dont `FLASH_ATTN_EXT`, −1,4 %) | 475 315 | 464 834 | −2,2 % | 6,52 % |
| **Total GPU prefill du log (4 blocs)** | **7 285 552** | **6 890 912** | **−5,42 %** | **100,00 %** |

Le tableau détaillé est partiel (14 premières lignes, 93,48 % du temps stock) ; les
« autres noyaux » sont la différence avec le total du log (4 blocs, toutes lignes),
qui reste la référence : −5,42 % brut. Somme des parts exactes : 100,00 % (somme des
arrondis à 2 décimales : 99,98 %, écart d'arrondi). Les noyaux `q4_K`/`q5_K` ne sont
pas modifiés par le patch : leur dérive de −3,2 à −4,8 % mesure la dérive
horloge/thermique entre la passe A (05:21 UTC) et la passe stock (05:26 UTC). Corrigé
de ~−3,7 %, `iq3_s` gagne ≈ −3,9 %, `iq3_xxs` ≈ −2 %, `iq2_s` ≈ 0 ; les témoins `f32`
n'apparaissent pas dans ces blocs Muse. Le noyau `FLASH_ATTN_EXT` (non ciblé) dérive
de −1,4 %.

## 5. Validation

- **`test-backend-ops` (variante A)** :
  - `test -o MUL_MAT -p 'type_a=iq(2_xxs|2_s|3_xxs|3_s)'` → **232/232 tests passed**,
    `Backend Vulkan0: OK`, `2/2 backends passed`, rc=0 (`logs/testA-mulmat-iq.log`).
  - `test -o MUL_MAT_ID -p 'type_a=iq(2_xxs|2_s|3_xxs|3_s)'` → **131/131 tests
    passed**, `Backend Vulkan0: OK`, rc=0 (`logs/testA-mulmatid-iq.log`).
  - **Non exécuté** : les suites complètes `MUL_MAT` et `MUL_MAT_ID` sans filtre
    (tous types), et aucun `test-backend-ops` pour la variante B (non retenue).
- **Parité greedy 32 tokens** (`llama-cli -n 32 --temp 0 -s 42 -st -c 8192`,
  prompt unique « Write a short Python function to check if a number is prime: »,
  flags de cache par modèle du §1), SHA256 du texte généré normalisé (ANSI/CR/BS
  retirés), stock vs variante A :
  - Muse-Glimmer-1.5 : `9d21644c48639a30…` = `9d21644c48639a30…` (**identique**, 73 car.)
  - Qwen3.6-35B-A3B : `18a39ba2f8f35cfa…` = `18a39ba2f8f35cfa…` (**identique**, 148 car.)
  - gemma-4-26B-A4B : `a9214daa33cc5ef4…` = `a9214daa33cc5ef4…` (**identique**, 150 car.)
  - GLM-4.7-Flash : `1369a1d8d6a859c5…` = `1369a1d8d6a859c5…` (**identique**, 182 car.)
  - Un seul prompt par modèle (pas 2 prompts distincts) ; sorties brutes dans
    `/var/tmp/bench-prefill-iq/parity/{stock,A}-<modèle>.out`, parseur `parse_all.py`.

## 6. Non effectué / limites

- **Objectif +15 à +40 % non atteint** : au mieux +4,0 % (Muse `pp512`) ; au niveau
  noyau, −7,6 % brut sur `iq3_s` (≈ −4 % net de dérive).
- `pp2048` non mesuré pour gemma-4 ni GLM-4.7-Flash ; une seule passe par point
  (`-r 3` pour `short`, `-r 2` pour `long`) ; `pp2048` très bruyant (±6,5 à ±18,5 t/s),
  Muse `pp2048` +1,84 % non significatif.
- Variante B (tuile MEDIUM RDNA1 256 threads BM128×BN64) évaluée sur Qwen3.6 `pp512`
  uniquement (neutre, ±16,65 t/s) ; non mesurée sur Muse/gemma/GLM, non validée
  `test-backend-ops`, non retenue. Les tuiles LARGE ne sont pas sélectionnables sur
  gfx1013 non-coopmat (`mul_mat_l[*] = false`) : non testées.
- Piste bonus #225 (`rm_kq=4`/`rm_iq=8` + WG 128 en decode) non traitée.
- Le binaire de production `llama-patched-ca717f3-v3` n'a pas été utilisé pour les
  mesures ; baseline et variante partagent le build `bc9c073` de #225/#227 (shaders IQ
  identiques à `ca717f3`, mais `ggml-vulkan.cpp` diffère de 7 commits hors `mul_mm`).
- Un premier essai `-p 512,2048 -r 3` sur `build-stock` a été coupé à 88 °C (edge) par
  le garde thermique (rc 143, `pp512` 751,42 ± 21,87 partiel) ; `build-stock` écarté
  (`build: ca717f3 (1)`, `tg128` 92,76 t/s).
- Aucun test unitaire Python du dépôt n'a été modifié ; seul un rapport docs est
  ajouté.

## 7. Restauration et état final carte

- `llama-swap.service` (bc250-llm) `active`, `http://127.0.0.1:8080/health` **200**,
  `llama-server` Nemotron (pid 67677, binaire prod v3) rechargé ; aucun processus de
  mesure résiduel.
- Maintenance gateway **levée** (`POST /admin/maintenance {"enabled":false,
  "keep_awake":false}` → `ok:true`, `enabled:false`) ; gateway `/health` =
  `{"status":"ok","backend":"ready"}`, `/admin/status` `state=ready`,
  `maintenance.enabled=false`, `wake_failures=0` (la passerelle a marqué `asleep` à
  l'arrêt de llama-swap puis est repassée `ready` seule par son moniteur, sans
  `POST /admin/wake` ni cycle alimentation).
- Préflight `python .orchestrator/card-preflight.py --no-wake --max-temp-c 85` :
  **exit 0**, `ready:true`, `reasons: []` (amdgpu 58,0 °C, k10temp 63,2 °C, GTT 5,39 Gio
  après rechargement du pack).
- Source `/var/tmp/bc250-opt-audit/llama.cpp` restaurée propre (`git status` vide,
  HEAD `bc9c073`) ; `build-patched` reconstruit depuis l'arbre propre
  (`libggml-vulkan.so.1.3.0` = 15 878 816 octets, taille stock d'avant #227).
- Bac `/var/tmp/bench-prefill-iq/` conservé : `logs/` (llama-bench, builds, monitor,
  test-backend-ops), `parity/`, `perf-stock-muse.log`, `perf-A-muse.log`,
  `variantA/variantA.patch` (SHA256 `c34893ce34114713c6055da85cd445a8e8827f6262a6f4e846aab0b7c3bf1ee2`),
  `variantB-host.patch` (SHA256 `39317850f3ef72e32c7fbd9b1cfc230e44f790c2e0c16ed517d669a77227fe99`),
  `src-orig/`, `results/parse_all.txt`. Aucune clé temporaire locale.

## 8. Recommandation

**NO-GO** pour l'archivage de `variantA`/`variantB` dans `roles/bc250_node/files/patches/`
et pour tout changement de rôle/CI. Le partage des métadonnées IQ par groupe de 32
éléments est correct et libère ~4 % sur le noyau `iq3_s`, mais le prefill IQ de
`mul_mm.comp` est désormais limité par le débit du shader (7,3–9,5 TFLOPS sur les
noyaux concernés). Si la piste est reprise : viser l'occupation/LDS (BK=64, padding
shmem anti-conflits de bancs, tuile qui augmente BN pour amortir le déquant), avec
passes alternées stock/variante et témoins de dérive, puis `test-backend-ops` complet
et parité sur 2 prompts par modèle.
