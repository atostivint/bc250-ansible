# #285 — Expérimentation Vision/OCR Vulkan sur la BC-250 (gfx1013)

Campagne du **26–27/12/2026** (début maintenance gateway à **00:13:46 UTC** le 27/12, fin vers 01:15 UTC), carte BC-250 en UMA 512 (`MemTotal` 15 559 028 KiB ≈ 14,84 Gio), noyau `7.2.15-ogc1.1.fc45.x86_64`, binaire `llama.cpp` patché **`llama-patched-ca717f3-v3`** (`/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3/llama-server`, build 1.2.0-dev, commit `ca717f3`).
La passerelle a été mise en maintenance (TTL 2 h), `active_requests` attendu à 0, `llama-swap.service` arrêté temporairement en `bc250-llm`, puis tous les essais ont utilisé des serveurs **standalone** (unités transitoires `systemd-run bench-vision-285`, port 18191) et le bac à sable `/var/tmp/bench-vision-285/`. **Aucune configuration de production n'a été modifiée sur la carte** ; aucun POST `/admin/wake`, aucun cycle d'alimentation. Un seul travail GPU à la fois.

> Unités : Gio/Mio binaires pour la mémoire ; Go décimaux pour les tailles de fichiers. GTT = `/sys/class/drm/card0/device/mem_info_gtt_used`, MemAvailable = `/proc/meminfo`, RSS/HWM = `/proc/<pid>/status`, températures = `hwmon2` (amdgpu, edge) et `hwmon3` (k10temp, Tctl). Mémoire unifiée : GTT et RSS peuvent recouvrir les mêmes pages ; ne pas les additionner.

## 0. Synthèse et recommandations

1. **Aucun changement de rôle n'est justifié par les mesures.** Le rôle (`25_swap_models.yml`) a déjà `spec_ngram: false` sur `Qwen3VL-8B-Instruct-Q4_K_M` et `MiniCPM-V-4.7-1B-Q8_0`, et aucune clé `spec_ngram` sur `LightOnOCR-3-4B-Q4_K_M` ; le `llama-swap.yaml` déployé sur la carte n'a `--spec-type` sur aucun des trois. Les A/B n-gram ci-dessous le confirment : gain non fiable et coût mémoire (+38,6 Mio depuis le GTT stabilisé, soit +177,1 Mio depuis le postchargement pour Qwen3VL ; +78,7 Mio pour MiniCPM).
2. **LightOnOCR-3-4B : mmproj Q8_0 est le candidat ops suivant.** Une copie Q8_0 quantifiée localement depuis le BF16 (`llama-quantize`, sha256 dans §2) fait gagner **−294,4 Mio (−308 674 560 B) de GTT au chargement et −359,1 Mio (−376 504 320 B) au pic**, **+250,5 Mio (+256 524 kB) de MemAvailable** et −11,7 % de temps de prompt, avec **0 perte OCR** : sorties **identiques octet pour octet** au BF16 sur les 3 documents. Cette copie n'est pas un artefact officiel épinglé : pour l'adopter dans `10_models_catalog.yml`/`15_model_selection.yml`, il faut soit un fichier HF officiel pinné par URL+SHA256, soit publier/pinner la copie locale après validation.
3. **Qwen3VL-8B-Instruct : plafonner les tokens image.** `--image-max-tokens 1024` (prompt_n 2067 → 1035) fait passer le total chaud de **13,94 s à 6,79 s** (−51 %), `--image-max-tokens 512` (prompt_n 507) à **4,79 s** (−66 %), avec un WER doc1 de **0,96 % / CER 0,18 %** (contre 1,92 % / 0,37 % sans plafond) et un GTT au chargement réduit de **0,413 Gio (443 072 512 B)**. Le pré-redimensionnement à 1280×720 / 960×540 donne presque les mêmes gains (6,30 s / 4,99 s). `MiniCPM-V-4.7-1B` en revanche **ignore `--image-max-tokens 512`** (mesuré : prompt_n reste 2363, identique à la base ; la valeur 1024 n'a pas pu être tracée, voir §1.1) : seul le pré-redimensionnement agit (3,55 s → 1,78 s à 960×540). Ce sont des recommandations ops (flags par requête / amont), pas un changement de rôle en l'état : le rôle ne sait pas encore exposer `--image-max-tokens` par modèle.
4. **Cibles kernels Vulkan** : `CONV_2D` et `IM2COL` ne sont **pas** les points chauds (IM2COL ≤ 0,28 ms ; `CONV_2D` absent des noms du perf logger, convolution abaissée en IM2COL+MUL_MAT). La cible n°1 est **`FLASH_ATTN_EXT` non-causal dans le ViT** pour Qwen3VL-8B (4 770 ms, 82,4 % du temps ViT, 4,77 s sous perf logger), LightOnOCR (849 ms, 40,5 % du ViT) et Qwen3-VL-Embedding-2B (865 ms, 52,6 %) ; la cible n°2 est **`MUL_MAT` / `MUL_MAT_VEC`** (dominant sur MiniCPM : 75,2 % du ViT ; EmbeddingGemma : 51,4 %). Le patch `fa-fix`/workgroup ou une passe FA ViT dédiée gfx1013 serait le levier principal pour Qwen3VL-8B.
5. **Embeddings multimodaux** : Qwen3-VL-Embedding-2B est le meilleur en qualité retrieval/classement (18/30 et 18/30 sur les mèmes) mais coûte ~1,8 s/image (médiane) ; EmbeddingGemma-2 est ~6,7× plus rapide (0,27 s moyenne) avec une qualité moindre (10/30 en anglais, 17/30 en français). **Clipstral 1B CPU n'a pas été mesuré** (limite de temps/campagne, voir §4) ; aucun test ONNX ni tuning de threads n'a été exécuté.

## 1. Protocole et corpus

- **Maintenance** : `POST /admin/maintenance {"enabled":true,"reason":"#285 vision","ttl_seconds":7200}` → HTTP 200 ; `active_requests=0` atteint à 00:16:33 UTC ; arrêt `llama-swap.service` → `inactive`, GTT retombé à 13 185 024 B (0,012 Gio).
- **Profiling** : `GGML_VK_PERF_LOGGER=1` dans l'environnement du serveur, log par condition, parsing des blocs `Vulkan Timings` (`parse_perf.py`) ; les blocs contenant `IM2COL`/`CONV_2D` sont les blocs ViT (1 bloc pour Qwen3VL, LightOnOCR, Qwen3-VL-Embedding et EmbeddingGemma ; 9 blocs pour MiniCPM) ; les autres blocs sont le préfill/décodage LM. Le perf logger **ralentit fortement les débits** : les latences de référence sont celles des runs sans perf logger ; le perf logger sert aux parts relatives et au temps ViT GPU.
- **Images de test** (synthétiques, générées par `make_images.py` avec PIL + polices Liberation) :
  - `doc1_1080p.png` : 1920×1080, rapport en 3 sections + tableau 3×3 (104 mots de référence) ;
  - `doc2_facture_a4.png` : 1654×2339 (A4 200 dpi), facture avec en-tête deux colonnes, tableau 5 lignes, totaux, mentions IBAN (169 mots) ;
  - `doc3_lettre_a4.png` : 1654×2339, lettre française accentuée (188 mots) ;
  - `doc1_1080p_1280.png` (1280×720) et `doc1_1080p_960.png` (960×540) : pré-redimensionnements Lanczos de doc1 ;
  - `wiki_Eiffel_Tower.png` : vignette Wikipedia 330×423 pour la description qualitative, `wiki_Cat.png` etc. ;
  - 30 mèmes réels annotés de `/var/tmp/meme-bench` (mêmes images, même gold que le bench du 17/12/2026) pour la qualité retrieval/classement des embeddings.
- **Métriques OCR** : WER/CER normalisés (minuscules, accents retirés, ponctuation en séparateurs, balises HTML/Markdown retirées) par `ocr_metrics.py`.
- **Prompts** : OCR générique « Transcris tout le texte de ce document, ligne par ligne, sans commentaire. » (Qwen3VL, MiniCPM) ; LightOnOCR « Extract all text from this image as markdown. » avec image avant texte et `chat_template_kwargs {"enable_thinking": false}` (sans ce paramètre, la sortie part dans `reasoning_content` et `content` est vide) ; description « Décris cette image en français en une seule phrase. ». `temperature=0`, `seed=42`, `cache_prompt=false` (sans quoi le cache de slot réutilise le préfixe et **saute l'encodage image**).
- **Archivage** : logs bruts, sorties JSON/TXT et profils dans `/var/tmp/bench-vision-285/` (`logs/`, `out/`, `perf/`, `images/`, `models/`, `conds/`).

### 1.1 Anomalies relevées

- **Fichiers Qwen3VL-8B absents du répertoire de production** : `/var/lib/bc250/models/Qwen3VL-8B-Instruct-Q4_K_M.gguf` et `/var/lib/bc250/models/mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf` n'existent pas sur la carte, alors que le `llama-swap.yaml` déployé pointe sur ces chemins. Les deux fichiers ont été trouvés dans `/var/tmp/glimmer-lab/` (5 027 784 800 B et 752 289 728 B) et utilisés de là pour la campagne. À régler côté déploiement (le modèle échouerait au chargement en l'état).
- **`spec_ngram` déjà désactivé** : Qwen3VL-8B et MiniCPM-V portent `spec_ngram: false` dans le rôle (audit #284), LightOnOCR n'a pas de n-gram ; le déployé n'a aucun `--spec-type` sur ces modèles. Les A/B §3 confirment cette absence de preuve de gain.
- **Reset matériel 0xCF9** : reset spontané à **00:36:35 UTC** (journal noyau au boot suivant : `Previous system reset reason [0x40080400]: software wrote 0x6 to reset control register 0xCF9` + `a parity error occurred`), identique à l'instabilité déjà documentée dans le README (26/12/2026). Il est survenu **après l'arrêt de la condition `MiniCPM --spec-type ngram-mod`** (journal de boot : arrêt de `bench-vision-285.service` à 00:36:30 UTC) et **avant tout démarrage de la condition `--image-max-tokens 1024`** : aucune trace de cette dernière n'est archivée (ni log serveur, ni sortie `out/`), elle n'est donc pas exploitée dans ce rapport. La carte a redémarré seule (boot court de 10 s avec `bc250-uma-converge` rebooting, puis boot normal à 00:38:03). Aucun cycle d'alimentation manuel. Conséquences : les fichiers de sortie des deux derniers appels `MiniCPM ngram-mod` (`doc2`, `desc`) ont été tronqués à 0 octet par l'arrêt non propre ; seuls les résumés stdout du harnais (latences/timings) restent pour ces deux appels.

## 2. Profilage `GGML_VK_PERF_LOGGER=1` des mmproj (doc1 1080p)

| Modèle (mmproj) | wall perf | prompt_n / prompt_ms | décodage perf | Temps ViT GPU | Total blocs Vulkan | Part ViT |
|---|---:|---:|---:|---:|---:|---:|
| MiniCPM-V-4.7-1B (`f16-4x`) | 4,214 s (2e appel) | 2363 / 2776,2 ms | 190 jet. / 1329,5 ms (142,2 t/s) | **2123,5 ms** (9 blocs) | 3307,0 ms | 64,2 % |
| Qwen3VL-8B-Instruct (`Q8_0`) | 15,072 s | 2067 / 10480,3 ms | 196 jet. / 4502,3 ms (43,3 t/s) | **5789,0 ms** (1 bloc) | 13933,5 ms | 41,5 % |
| LightOnOCR-3-4B (`BF16`) | 9,948 s | 2063 / 4403,8 ms | 356 jet. / 5455,6 ms (65,1 t/s) | **2097,6 ms** (1 bloc) | 8205,9 ms | 25,6 % |
| Qwen3-VL-Embedding-2B (`f16`, embedding) | 2,759 s (1er 3,954 s) | 2043 jetons / — | vecteur 2048 dim | **1645,7 ms** (1 bloc) | 2422,9 ms | 67,9 % |
| EmbeddingGemma-2 (`Q8_0`, embedding) | 0,256 s (1er 1,153 s) | 268 jetons / — | vecteur 768 dim | **154,7 ms** (1 bloc) | 179,4 ms | 86,2 % |

Détail des blocs LM (hors ViT) : Qwen3VL préfill LM 4 209,5 ms + décodage 3 935,0 ms (GPU) ; MiniCPM préfill LM 422,7 ms (blocs 0 + 10–14) + décodage 760,8 ms (blocs 15–204), soit 1 183,5 ms = `other_us` ; LightOnOCR préfill LM ~2 076 ms (blocs 2–5) + décodage blocs 6–361 (356 jetons) ~4 005 ms (GPU), soit ~6,08 s (`other_us` = 6 108,3 ms, blocs mineurs inclus) ; Qwen3-VL-Embedding préfill LM 767,5 ms.

### 2.1 Top kernels du ViT (temps GPU cumulé dans les blocs ViT)

| Modèle | 1er kernel | 2e kernel | Autres > 10 ms | CONV_2D / IM2COL |
|---|---|---|---|---|
| **Qwen3VL-8B-Instruct** | `FLASH_ATTN_EXT` **4770,2 ms (82,4 %)** | `MUL_MAT` 817,1 ms (14,1 %) | ADD+GELU 50,1 ; ADD+[CPY;x] 41,2 ; MUL+ADD 27,6 ; ADD+ADD 25,1 ; NORM 18,1 ; ROPE+CPY 15,9 ; ROPE 15,7 (ADD+[CONT] 1,65 ms, hors seuil) | `IM2COL` 0,244 ms (0,004 %) ; `CONV_2D` absent |
| **LightOnOCR-3-4B** | `MUL_MAT` **1068,3 ms (50,9 %)** | `FLASH_ATTN_EXT` **848,9 ms (40,5 %)** | ADD+GELU 41,7 ; ADD+[CPY;x] 31,4 ; MUL+ADD 20,6 ; ADD+ADD 20,1 ; NORM 14,5 ; ROPE+CPY 14,1 ; ROPE 13,8 ; ADD+[CONT] 13,5 ; UPSCALE 8,1 | `IM2COL` 0,277 ms |
| **Qwen3-VL-Embedding-2B** | `FLASH_ATTN_EXT` **865,3 ms (52,6 %)** | `MUL_MAT` **595,3 ms (36,2 %)** | ADD+GELU 44,0 ; ADD+[CPY;x] 32,1 ; MUL+ADD 22,3 ; ADD+ADD 20,5 ; NORM 15,3 ; ROPE+CPY 14,4 ; ROPE 14,1 ; ADD+[CONT] 13,1 ; UPSCALE 5,5 | `IM2COL` ~0 |
| **MiniCPM-V-4.7-1B** | `MUL_MAT` **1597,6 ms (75,2 %)** | `FLASH_ATTN_EXT` 334,1 ms (15,7 %) | ADD+GELU 55,9 ; MUL+ADD 32,7 ; ADD+ADD 31,2 ; ADD+RESHAPE+CPY 30,3 ; NORM 21,6 ; ADD 16,3 | `IM2COL` 0,13 ms ; `CONV_2D` absent |
| **EmbeddingGemma-2** | `MUL_MAT` 79,6 ms (51,4 %) | `FLASH_ATTN_EXT` 42,9 ms (27,7 %) | CLAMP 15,9 ; GLU 3,7 ; RMS_NORM+MUL+ROPE 2,3 ; ROPE+CPY 2,1 ; ROPE 2,1 | `IM2COL` ~0 |

**Lecture** : les convolutions ne dominent nulle part ; `CONV_2D`/`IM2COL` ne sont pas les bonnes cibles d'optimisation. Le coût majeur est l'attention ViT non-causal (`FLASH_ATTN_EXT`) sur Qwen3VL-8B (82 % du ViT, un seul graphe de 5,79 s) et secondairement sur LightOnOCR et Qwen3-VL-Embedding ; le matmul (`MUL_MAT`/`MUL_MAT_VEC`) domine MiniCPM et EmbeddingGemma. Sur Qwen3VL-8B, même une accélération parfaite de MUL_MAT ne rendrait que ~14 % du ViT ; la priorité est `FLASH_ATTN_EXT` ViT (grande séquence, non-causal, RADV gfx1013 sans matrix cores).

## 3. LightOnOCR-3-4B : mmproj BF16 vs F16 vs Q8_0

Copies quantifiées dans le bac (`llama-quantize` de `llama-b13385`, 6 threads, ~1 s) depuis `/var/lib/bc250/models/LightOnOCR-3-4B.mmproj-bf16.gguf` :

| Fichier | Taille (B) | SHA256 |
|---|---:|---|
| `LightOnOCR-3-4B.mmproj-bf16.gguf` (original) | 675 569 216 | `4c4f14c8bda8cd67cf4822f99c7c57b6353fd4907cba38d5535987d0db06dd8e` |
| `LightOnOCR-3-4B.mmproj-f16.gguf` (bac) | 675 575 552 | `e223c0685c9e153bdbfa47ea869d04de9b5a89968bbfd12b1453d7bc2988f3eb` |
| `LightOnOCR-3-4B.mmproj-q8_0.gguf` (bac) | 366 900 992 | `9837c64366ba5d53c292c9fc38e0cfa6ea2941fc39bc1223236a6c08d8e42abf` |

Serveur identique pour les trois (flags prod LightOnOCR : ctx 32768, parallel 1, KV q8_0/q8_0, ubatch 512, flash-attn on, jinja, cache-reuse 256, slot-save sandbox) ; **sans** perf logger ; un redémarrage par variante ; 1er appel = échauffement, 2e appel doc1 = chaud ; cooldowns thermiques entre appels.

| Variante | doc1 1er appel (s) | doc1 2e appel (s) : prompt / décodage | doc2 (s) | doc3 (s) | GTT postchargement (B) | GTT pic (B) | MemAvailable avant 1er appel (kB) |
|---|---:|---|---:|---:|---:|---:|---:|
| BF16 (prod) | 9,952 | **8,677** : 4225,9 / 4360,6 ms (81,4 t/s) | 15,275 | 8,863 | 4 541 612 032 | 4 716 470 272 | 9 479 856 |
| F16 | 9,484 | **8,294** : 3801,8 / 4398,2 ms (80,7 t/s) | 14,554 | 7,925 | 4 541 612 032 | 4 648 640 512 | 9 446 860 |
| Q8_0 | 9,399 | **8,139** : 3732,3 / 4317,5 ms (82,2 t/s) | 14,344 | 7,833 | 4 232 937 472 | 4 339 965 952 | 9 736 380 |

| Variante | WER / CER doc1 | WER / CER doc2 | WER / CER doc3 | Identité des sorties |
|---|---|---|---|---|
| BF16 | 0,0 % / 0,0 % | 0,0 % / 0,0 % | 0,0 % / 0,0 % | référence |
| F16 | 0,0 % / 0,0 % | 0,0 % / 0,0 % | 0,0 % / 0,0 % | **md5 identique au BF16** sur les 3 docs |
| Q8_0 | 0,0 % / 0,0 % | 0,0 % / 0,0 % | 0,0 % / 0,0 % | **md5 identique au BF16** sur les 3 docs |

Gains Q8_0 vs BF16 : **−308 674 560 B (−294,4 Mio) de GTT au chargement**, **−376 504 320 B (−359,1 Mio) au pic**, **+256 524 kB (+250,5 Mio) de MemAvailable**, prompt −11,7 % (4 226 → 3 732 ms), total 2e appel −6,2 % (8,68 → 8,14 s), décodage inchangé dans le bruit (81–82 t/s). F16 : ~−4,4 % de temps total, **−67 829 760 B (−64,7 Mio) au pic**, pas de gain mémoire notable. **0 perte OCR** (sorties identiques) sur les 3 documents synthétiques. Les nombres de tokens générés sont identiques (356 / 849 / 315). `doc2` est le plus long (849 jetons, 10,3–10,6 s de décodage) et chauffe le plus.

## 4. Sweep résolution et A/B `spec_ngram`

Latences **sans** perf logger, température/seed fixes, `cache_prompt=false`, cooldowns thermiques entre appels. Seuils de cooldown : k10 < 70–74 °C / edge < 67–70 °C selon les runs.

### 4.1 MiniCPM-V-4.7-1B-Q8_0 (mmproj f16-4x, flags prod, ctx 65536, KV q8_0)

| Condition | prompt_n | prompt_ms | décodage (jetons, t/s) | wall (s) | WER / CER doc1 |
|---|---:|---:|---|---:|---|
| base 1920×1080 (chaud) | 2363 | 2623,1 | 190, 230,5 t/s | **3,553** | 20,19 % / 13,76 % |
| base 1920×1080 (1er appel) | 2363 | 3000,7 | 190, 169,4 t/s | 4,227 | 20,19 % / 13,76 % |
| pré-redim 1280×720 | 1823 | 2148,7 | 192, 229,4 t/s | **3,063** | 19,23 % / 13,58 % |
| pré-redim 960×540 | 814 | 938,9 | 189, 235,7 t/s | **1,776** | 3,85 % / 1,47 % |
| `--image-max-tokens 512` (2e appel) | 2363 | 2602,4 | 190, 231,4 t/s | **3,528** | 20,19 % / 13,76 % (md5 identique à la base) |
| `--spec-type ngram-mod` doc1 (chaud) | 2363 | 2625,3 | 190, 247,9 t/s ; draft_n 179, acceptés 112 (62,6 %) | **3,499** | 20,19 % / 13,76 % (md5 différent, mêmes éditions) |
| `--spec-type ngram-mod` doc2 | 2854 | 3386,7 | 448, 223,0 t/s ; aucun draft accepté rapporté | 5,547 | sortie perdue (fichier 0 octet) |
| `--spec-type ngram-mod` desc photo | 281 | 366,2 | 26, 225,6 t/s | 0,500 | sortie perdue (fichier 0 octet) |

Autres mesures MiniCPM (base) : doc2 facture 5,524 s (prompt_n 2854, prompt 3404,5 ms, décodage 1966,9 ms, 448 jetons, 227,3 t/s), **WER 4,73 % / CER 4,52 %** ; description photo 0,478 s (26 jetons), sortie : « Un logo en gold sur noir showing l'Écrin de Paris, avec le texte "LA TOUR EIFFEL". » (mélange français/anglais, « l'Écrin de Paris » erroné). Mémoire base : GTT postchargement 2 174 472 192 B → pic 2 232 963 072 B ; MemAvailable avant 1er appel 11 751 780 kB. Avec `ngram-mod` : GTT jusqu'à 2 315 517 952 B (**+78,7 Mio vs pic de la base**) ; GTT monte après doc1.

**Lecture MiniCPM** : avec `--image-max-tokens 512`, prompt_n reste 2363, identique à la base (seuls les tokens image comptent dans prompt_n, 2363 = image + texte ; la valeur 1024 n'a pas été tracée, cf. §1.1) : ce flag est sans effet mesurable sur MiniCPM — seul le pré-redimensionnement réduit le coût (prompt 2623 → 939 ms, wall 3,55 → 1,78 s à 960×540). La qualité OCR est **non monotone** sur ce document synthétique : le 960×540 obtient paradoxalement moins d'erreurs (3,85 %) que le 1280 (19,23 %) ou le 1920 (20,19 %, principaux écarts : « ACTIVATE » au lieu d'ACTIVITE, « Tcl », « decoding », « Recommendation ») — un seul échantillon, ne pas en tirer une règle qualité. `ngram-mod` : −1,5 % wall sur doc1 (draft accepté), +0,4 % sur doc2, +4,6 % sur desc, +78,7 Mio de GTT vs pic de la base → **pas de gain fiable**, cohérent avec `spec_ngram: false`.

### 4.2 Qwen3VL-8B-Instruct-Q4_K_M (mmproj Q8_0, flags prod : ctx 65536, ubatch 384, batch 4096, KV K=q8_0/V=q4_0, cache-reuse 256, `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1`)

| Condition | prompt_n | prompt_ms | décodage (jetons, t/s) | wall (s) | WER / CER doc1 |
|---|---:|---:|---|---:|---|
| base 1920×1080 (chaud) | 2067 | 10 132,4 | 196, 52,4 t/s | **13,941** | 1,92 % / 0,37 % |
| base 1920×1080 (1er appel) | 2067 | 11 011,4 | 196, 53,5 t/s | 14,742 | 1,92 % / 0,37 % |
| pré-redim 1280×720 | 907 | 2 864,2 | 202, 59,5 t/s | **6,296** | 0,96 % / 0,18 % |
| pré-redim 960×540 | 537 | 1 709,8 | 203, 62,2 t/s | **4,993** | 0,96 % / 0,18 % |
| `--image-max-tokens 1024` (2e appel) | 1035 | 3 308,7 | 202, 59,0 t/s | **6,794** | 0,96 % / 0,18 % |
| `--image-max-tokens 512` (2e appel) | 507 | 1 492,3 | 203, 62,2 t/s | **4,792** | 0,96 % / 0,18 % |
| `--spec-type ngram-mod` doc1 (chaud) | 2067 | 10 124,7 | 195, 107,8 t/s ; draft_n 186, acceptés 146 (78,5 %) | **12,007** | 0,96 % / 0,18 % |
| `--spec-type ngram-mod` doc2 | 2079 | 10 517,3 | 471, 52,2 t/s ; aucun draft accepté rapporté | 19,668 | 10,65 % / 10,08 % |
| `--spec-type ngram-mod` desc photo | 152 | 599,9 | 31, 63,8 t/s | 1,090 | — |
| `--spec-type ngram-mod,ngram-simple` doc1 | 2067 | 10 117,9 | 195, 108,4 t/s ; draft_n 186, acceptés 146 | 11,990 | 0,96 % / 0,18 % |
| `--spec-type ngram-mod,ngram-simple` doc2 | 2079 | 10 528,6 | 471, 52,2 t/s | 19,673 | 10,65 % / 10,08 % |
| `--spec-type ngram-mod,ngram-simple` desc | 152 | 625,1 | 31, 63,8 t/s | 1,115 | — |

Autres mesures Qwen3VL : base doc2 facture **19,535 s** (prompt_n 2079, prompt 10 467,1 ms, décodage 8 936,0 ms, 471 jetons, 52,6 t/s), **WER 10,65 % / CER 10,08 %** (18 mots/169, 87 car./863 : principalement l'ordre de lecture de l'en-tête deux colonnes « Client » / « Date d'émission » entremêlé, texte complet par ailleurs) ; description photo base **1,086 s** (31 jetons) : « Logo de la Tour Eiffel en or sur fond noir, avec le nom « LA TOUR EIFFEL » écrit en lettres capitales. » (identique avec `ngram-mod` et `ngram-mod,ngram-simple`).

Mémoire Qwen3VL : base GTT postchargement 10 225 594 368 B → pic 10 375 311 360 B ; MemAvailable minimum `monitor.csv` sur la condition base = **3 092 416 kB à 00:47:09 UTC** (snapshot après doc2 : 3 329 800 kB) ; `--image-max-tokens 1024` : 9 877 463 040 → 10 005 848 064 B ; `512` : 9 782 521 856 → 9 825 873 920 B ; `ngram-mod` : 10 225 594 368 B au postchargement → GTT stabilisé ~10 370 887 680 B → pic **10 411 356 160 B**, soit **+38,6 Mio depuis le GTT stabilisé (+177,1 Mio depuis le postchargement)**. `spec-type ngram-mod` : le décodage passe de 52 à 108 t/s sur doc1 (draft accepté) mais reste à 52,2 t/s sur doc2 (aucun draft accepté) et le wall ne baisse que sur doc1 (−14 %), pas sur doc2 (+0,7 %) ni desc ; `ngram-simple` n'apporte rien de plus. Gain **dépendant du contenu**, non généralisable → `spec_ngram: false` confirmé. Le vrai levier mesuré est `--image-max-tokens` / pré-redimensionnement : ViT et préfill image dominent (prompt 10,1 s sur 13,9 s).

**Note de qualité** : doc2 (facture) est le point faible OCR de Qwen3VL-8B (10,65 % WER) alors que LightOnOCR est à 0 % ; pour une OCR document dense, LightOnOCR reste la référence. Qwen3VL reste bon sur doc1 (WER ≤ 1,92 %).

## 5. Embeddings multimodaux

Mêmes 30 mèmes réels annotés que le bench du 17/12/2026 (`/var/tmp/meme-bench`), mêmes 3 jeux de prompts (11 classes). Latences par image mesurées par requête HTTP séquentielle avec cooldowns thermiques ; vecteurs normalisés L2.

| Modèle (moteur) | Latence image 30 mèmes : moyenne / p50 / p90 / max | Latence texte 25 mèmes : moyenne / p50 | Accuracy `descriptive_en` | `descriptive_fr` | `meme_template_en` | GTT postchargement |
|---|---:|---:|---:|---:|---:|---:|
| **Qwen3-VL-Embedding-2B-Q4_K_M** (Vulkan, mmproj f16) | 1,796 s / 1,849 s / 3,023 s / 3,355 s (min 0,156 s) | 0,184 s / 0,060 s | **0,600 (18/30)** | **0,600 (18/30)** | **0,533 (16/30)** | 4 887 662 592 B |
| **EmbeddingGemma-2-Q8_0** (Vulkan, mmproj Q8_0) | 0,268 s / 0,248 s / 0,316 s / 0,793 s (min 0,077 s) | 0,083 s / 0,038 s | 0,333 (10/30) | 0,567 (17/30) | 0,400 (12/30) | 954 298 368 B |
| **Clipstral 1B / Mistral-Multimodal-Embed-1B-Q8_0** (CPU PyTorch) | **non mesuré** | **non mesuré** | **non mesuré** | **non mesuré** | **non mesuré** | — |

- Latence doc1 1080p plein format : Qwen3-VL-Embedding **2,777 s / 2,759 s** (2 appels ; 1er à froid 3,954 s) ; EmbeddingGemma **0,304 s / 0,223 s / 0,227 s** (1er à froid puis chaud). Profil perf logger doc1 : ViT 1 645,7 ms (Qwen) et 154,7 ms (Gemma), voir §2.
- **Clipstral non mesuré** : la campagne a été bornée par le temps et le reset ; le serveur Clipstral CPU n'a pas été lancé. Le venv `/opt/bc250-clipstral/.venv` a seulement été inspecté (torch 2.9.1+cpu, transformers 5.17.0, threads 6 dans `clipstral_server.py`). Les configs de test `conds/clipstral_6.json` / `clipstral_12.json` existent dans le bac (threads 6 vs 12) pour une campagne ultérieure. Aucun export ONNX ni tuning threads n'a été évalué. Référence historique uniquement (fichier `/var/tmp/bench_gateway_emb.py`, ancien bench Clipstral Q4_0 : meilleure accuracy 0,567) — **non rejouée ici**.
- Conclusion embeddings : EmbeddingGemma-2 est ~6,7× plus rapide que Qwen3-VL-Embedding-2B (0,268 s vs 1,796 s de moyenne) pour une qualité nettement inférieure en anglais (10/30 vs 18/30) mais proche en français (17/30 vs 18/30). Qwen3-VL-Embedding-2B est le choix qualité ; pour une latence < 1 s sur image 1080p, EmbeddingGemma-2 reste le seul des deux mesurés à passer. Le profil ViT montre que Qwen3-VL-Embedding-2B est limité à 52,6 % par `FLASH_ATTN_EXT` non-causal.

## 6. Thermique et protocole — écarts

- **Dépassements des limites dures opérateur** (edge < 88 °C / Tctl < 86 °C) : elles **n'ont pas été respectées** ; `logs/monitor.csv` (échantillonnage 2 s) relève **32 échantillons** avec edge ≥ 88 °C ou k10 ≥ 86 °C :
  - **Profil Qwen3VL-8B `GGML_VK_PERF_LOGGER=1`** : 00:23:11–00:23:51 UTC — pic edge **91,0 °C** à 00:23:41 (k10 89,0 °C), pic k10 **89,4 °C** à 00:23:43 ; k10 ≥ 86 °C de 00:23:41 à 00:23:51 ; edge 88,0 °C à 00:23:11 et 89,0 °C à 00:23:39 (8 échantillons). Les snapshots après requête sous-estimaient le pic (80 °C edge / 87,875 °C k10 à la fin de l'appel).
  - **Qwen3-VL-Embedding-2B (profil `GGML_VK_PERF_LOGGER=1`, doc1)** : edge **90,0 °C** à 00:25:53 ; k10 86,1 °C à 00:25:57.
  - **EmbeddingGemma-2 (profil `GGML_VK_PERF_LOGGER=1`, doc1)** : max monitor edge **64,0 °C** / k10 **72,9 °C** (00:26:22–00:26:47 UTC) — sous les limites.
  - **LightOnOCR BF16** : edge jusqu'à 88,0 °C (00:27:18) et k10 jusqu'à **88,2 °C** (00:27:34) entre 00:27:10 et 00:27:40 (11 échantillons ≥ seuil).
  - **LightOnOCR F16** : edge **90,0 °C** à 00:28:17 (88,0 °C à 00:28:15) ; k10 **85,8 °C** à 00:28:19.
  - **LightOnOCR Q8_0** : edge **89,0 °C** à 00:30:39.
  - **Qwen3VL-8B base** : k10 **85,8 °C** à 00:44:03 ; edge **88,0 °C** à 00:44:59.
  - **Qwen3VL-8B `ngram-mod`** : edge **88,0 °C** à 00:50:40.
  - **Qwen3VL-8B `ngram-mod,ngram-simple`** : edge **88,0 °C** à 00:53:52, 00:54:51 et 00:55:44.
  - **Qwen3-VL-Embedding-2B (30 mèmes)** : edge **88,0 °C** à 00:58:02 et 01:01:40 ; k10 **86,4 °C** à 01:02:15 (après arrêt du serveur, pendant la mesure de latence doc1).
  - Des cooldowns explicites (attente k10 < 68–74 °C et edge < 64–70 °C avant chaque appel, seuils plus stricts pour Qwen3VL) ont été ajoutés en cours de campagne, mais **ils n'ont pas suffi à tenir les limites** : des dépassements subsistent avant et après le reset. Aucun arrêt thermique système observé ; le reset 0xCF9 n'est **pas** attribué à la température (relevés ~80 °C edge / 75,8 °C k10 juste avant ; cause matérielle/parité, cf. §1.1).
- **Reset 0xCF9** : un seul reset spontané (00:36:35 UTC) puis reboot automatique ; campagne poursuivie après retour SSH. Aucun POST `/admin/wake`, aucun cycle manuel.
- **Restauration finale** (faite par l'orchestrateur après la campagne, non rejouée par le worker) : `llama-swap.service` actif, `/health` 200, maintenance gateway levée (`enabled=false`), préflight `--no-wake` `ready:true` (13,45 GiB disponibles, 61,5 °C). Le monitor de campagne a été arrêté.

## 7. Limites et éléments non vérifiés

- **Images de test synthétiques** (PIL, 3 documents dont 1 facture deux colonnes) : pas de scans réels, pas de photos naturelles ; 30 mèmes réels uniquement pour les embeddings. La qualité décrite n'est pas un benchmark OCR exhaustif ; un seul échantillon par condition, température 0/seed 42.
- **Perf logger** : ralentit fortement les débits (débits perf logger non représentatifs) ; parsing par blocs `Vulkan Timings` ; pour Qwen3VL le préfixe LM avant image est compté hors ViT (block 0), pour MiniCPM les 9 blocs ViT sont identifiés par IM2COL. Aucun profil perf logger pour LightOnOCR F16/Q8_0 (temps ViT F16/Q8 non mesuré séparément ; seul le total prompt est mesuré).
- **Fichiers perdus/tronqués après reset** : sorties `out/minicpm_ngram_doc2_r1.*`, `out/minicpm_ngram_desc_r1.*` (0 octet) ; la condition `MiniCPM --image-max-tokens 1024` n'a jamais été tracée ni archivée (arrêt de la condition ngram à 00:36:30 UTC, reset à 00:36:35 : ni log serveur, ni sortie `out/`) ; pour les deux appels ngram doc2/desc seules les métriques stdout du harnais (wall, prompt_ms, predicted_ms, jetons) sont exploitées, la qualité OCR/description n'est pas calculable.
- **MiniCPM** : qualité non monotone avec la résolution sur ce document ; `--image-max-tokens` mesuré uniquement pour la valeur 512 (la 1024 n'a pas été tracée) ; `--spec-type ngram-mod` non testé en combinaison `ngram-mod,ngram-simple` (testé seulement avec `ngram-mod`, la spec `ngram-simple` ayant été testée sur Qwen3VL sans effet).
- **Clipstral 1B CPU** : latence, mémoire, qualité et tuning threads/ONNX **non mesurés** (voir §5).
- **Qwen3VL-8B** : mesuré depuis `/var/tmp/glimmer-lab/` (fichiers absents de `/var/lib/bc250/models/`) ; le déploiement de prod du modèle est donc à corriger indépendamment de ce rapport.
- **Thermique** : pas de soak long ; dépassements répétés des limites dures documentés §6 ; les mesures de latence sont mono-exécution (hors doc1 chaud répété) et sensibles à la température/charge.
- **Aucun changement de rôle** dans ce commit : pas de nouveau flag `spec_ngram`, pas d'ajout de mmproj Q8_0 (artefact local non épinglé), pas de nouveau paramètre `--image-max-tokens` dans le gabarit.

## 8. Recommandations concrètes

| Sujet | Décision / recommandation | Preuve |
|---|---|---|
| `spec_ngram` Qwen3VL-8B & MiniCPM-V | **Rester à `false`** (déjà le cas dans le rôle et le déployé) | Qwen3VL : gain doc1 −14 % wall mais +0,7 % doc2, +38,6 Mio depuis le GTT stabilisé (+177,1 Mio depuis le postchargement) ; MiniCPM : −1,5 % doc1, +0,4 % doc2, +4,6 % desc, +78,7 Mio GTT vs pic de la base ; `ngram-simple` sans effet |
| LightOnOCR-3-4B mmproj | **Recommandé : Q8_0** (ops) — à pinner officiellement avant usage prod | GTT −294,4 Mio / −359,1 Mio au pic, prompt −11,7 %, sorties identiques BF16 sur 3 docs (WER/CER 0 %) |
| Qwen3VL-8B tokens image | **Recommandé : `--image-max-tokens 512` (ou 1024, ou pré-redim 960/1280)** pour les tâches OCR/latence | 13,94 s → 4,79 s (512) / 6,79 s (1024), WER doc1 0,96 % ; GTT chargement −0,413 Gio (443 072 512 B) |
| MiniCPM-V-4.7-1B | `--image-max-tokens 512` sans effet mesuré (prompt_n 2363 identique ; 1024 non tracé) ; pré-redimensionner l'image côté client si besoin de latence | 3,55 s → 1,78 s à 960×540, prompt 2623 → 939 ms |
| Embeddings | Qwen3-VL-Embedding-2B pour la qualité ; EmbeddingGemma-2 pour la latence | 18/30 vs 10/30 (en), 17/30 (fr) ; 1,796 s vs 0,268 s moyenne/mème |
| Clipstral CPU | À mesurer dans un ticket dédié (threads 6 vs 12, ONNX) avant toute décision | non mesuré ici |
| Kernels Vulkan (patch/binaire) | Cible n°1 **`FLASH_ATTN_EXT` ViT non-causal** (Qwen3VL 82,4 % du ViT ; LightOnOCR 40,5 % ; Qwen3-VL-Embedding 52,6 %) ; cible n°2 **`MUL_MAT`/`MUL_MAT_VEC`** (MiniCPM 75,2 % ; EmbeddingGemma 51,4 %) ; **ne pas prioriser `CONV_2D`/`IM2COL`** (≤ 0,28 ms) | Profils perf logger §2.1 |

## 9. Annexe — commandes clés et artefacts

- Logs et mesures : `/var/tmp/bench-vision-285/` — `logs/` (serveurs, `monitor.csv`), `perf/` (`*.perf.err`, `*.json`, `*.blocks.json`), `out/` (JSON réponses, TXT sorties, embeddings), `models/` (mmproj F16/Q8_0), `images/`, `conds/`, harnais Python (`bench_call.py`, `bench_emb.py`, `emb_one.py`, `parse_perf.py`, `ocr_metrics.py`, `run_cond.py`, `run_lighton.sh`, `make_images.py`, `monitor.py`).
- Profilage : `GGML_VK_PERF_LOGGER=1` (et `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1` pour Qwen3VL), serveur standalone port 18191, `parse_perf.py <perf.err> --out ... --blocks-out ...`.
- Quantification : `llama-b13385/llama-quantize <bf16> <out> F16|Q8_0 6` (logs `logs/quantize-f16.log`, `logs/quantize-q8.log`, rc=0, ~1 s).
- LightOnOCR : `run_lighton.sh bf16|f16|q8_0 <mmproj>` ; Qwen3VL/MiniCPM : `run_cond.py conds/<condition>.json` ; embeddings : `run_cond.py conds/<modele>_emb.json --keep` puis `bench_emb.py --port 18191 --alias ... --kind llama --out out/emb_<modele>_30memes.json --cool-k ... --cool-edge ...`.
- Journal noyau du reset : `journalctl -k --no-pager | grep -iE '0xCF9|parity error'` → `Previous system reset reason [0x40080400]: software wrote 0x6 to reset control register 0xCF9` / `a parity error occurred` (boot de 19:38:03 EST = 00:38:03 UTC).
