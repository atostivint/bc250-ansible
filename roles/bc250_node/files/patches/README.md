# Correctifs Vulkan `ggml-vulkan` — MoE v2 rebasés pour la v4 (tickets #204, #368)

Patches **archivés** dans le rôle, tels quels, et **consommés par le workflow
CI de build** `.github/workflows/build-llama-patched.yml` (hors carte). Ils ne
sont **ni copiés ni appliqués par Ansible** : aucune tâche ne référence ce
dossier.

État au 27/12/2026 (ticket #368) : les quatre patches sont **rebasés sur
llama.cpp `a08d6ab7`** et la release **`patched-a08d6ab7-v4`**
(7 optimisations `ggml-vulkan` amont + les 4 correctifs ci-dessous) est
**construite et publiée** par le workflow CI (run **52114222397**, succès, sur
`main` `12b6660`) : asset `llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz`,
**15 642 988 octets**, SHA256
`ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2`. Elle est
**épinglée dans `defaults/main/00_core.yml`** (pin courant ; la release
précédente `patched-ca717f3-v3`, base `ca717f3`, reste documentée comme
historique). Ordre d'application dans le workflow CI :

```
bc250-vulkan-opt-v2.patch → fa-fix.patch → loyal-puli-hadamard.patch → rms-norm-wg1024.patch
```

soit, mis en forme pour les tests :

`bc250-vulkan-opt-v2.patch` → `fa-fix.patch` → `loyal-puli-hadamard.patch` →
`rms-norm-wg1024.patch`

La carte BC-250 était **endormie et injoignable** pendant la passe de rebase
(préflight `ready=false`, wake désactivé) : aucune session SSH, aucun
`POST /admin/wake`, aucun cycle d'alimentation. Tout ce qui suit est **hors
carte** (patchs, validateurs statiques, docs, tests, workflow, release CI) ;
aucune mesure n'a été faite sur la carte et aucun gain n'est annoncé.

## Fichiers archivés (v4, rebasés sur `a08d6ab7`)

| Fichier | Taille | Lignes | SHA256 | Contenu / hunks |
|---|---:|---:|---|---|
| `bc250-vulkan-opt-v2.patch` | 28 632 octets | 509 | `17fe39d4d229bc623d913d79b14fbf9361552c4e7ac178f7918126774a9ce06b` | 3 fichiers, 10 hunks (+413/−12) : `ggml/src/ggml-vulkan/ggml-vulkan.cpp` (7 hunks), `…/vulkan-shaders/mul_mat_vec_moe.comp` (1 hunk), `…/vulkan-shaders/mul_mat_vec_moe_dot.glsl` (2 hunks) |
| `fa-fix.patch` | 755 octets | 13 | `a198d5a9b381fe6c740d6a096eb458a20602d16ba424443089d97e00ca3b2806` | 1 fichier, 1 hunk (+1/−1) : `ggml/src/ggml-vulkan/ggml-vulkan.cpp`, `@@ -11560,7 +11560,7 @@`, `ggml_vk_flash_attn` |
| `loyal-puli-hadamard.patch` | 7 314 octets | 148 | `2378b6d10a033ac017e4583896baff18429c1dc7f1f552e1cf0ca8de28f40d05` | 5 fichiers, 11 hunks (+35/−11) : `src/llama-graph.cpp`, `src/llama-graph.h`, `src/llama-model.cpp`, `src/llama-model.h`, `src/models/muse-glimmer.cpp` (patch Hadamard `per_weight`, ticket #231) |
| `rms-norm-wg1024.patch` | 3 572 octets | 44 | `3e0a600964a39e9d546b0c0fe20e3c6013e5a5afbf11a9a59561a64299c5c0da` | 1 fichier, 3 hunks (+13/−5) : `ggml/src/ggml-vulkan/ggml-vulkan.cpp` ; workgroup `rms_norm` 1024 et pipelines fusionnés `rms_norm_mul_rope` alignés (ticket #226, corrigé en revue #284) |

Les quatre fichiers sont en **LF sans CR**. Les tailles et SHA256 ci-dessus
sont vérifiés octet pour octet par `tests/test_atomic_and_pins.py` (classe
`PatchVulkanMoEArchive`) et `tests/test_rebase_v4.py`.

**Rebase #368** : le corps des hunks (lignes `+`/`-` et contexte) est
identique à celui de la v3 ; seuls les en-têtes `index` (blobs pré/post sur
`a08d6ab7`) et les numéros de ligne `@@` ont changé, plus les trois lignes de
contexte vides du patch `rms-norm-wg1024.patch` normalisées sans espace
finale (même convention qu'en v3). **Aucun hunk n'a été retiré** : vérifié sur
`a08d6ab7`, aucun des symboles apportés par les patches
(`ggml_vk_moe_vec_rows`, `per_weight`, `hadamard_d`,
`rms_wide_block_1024`, branche AMD de `FA_SCALAR`) n'y figure déjà.

Blobs pré/post sur `a08d6ab7` (préfixes des en-têtes `index`) :

- `bc250-vulkan-opt-v2.patch` : `ggml-vulkan.cpp` `3db0005f2` →
  `b0e690734` ; `mul_mat_vec_moe.comp` `8857102e1` → `92af938e4` (inchangé
  depuis `ca717f3`, le blob amont est le même) ; `mul_mat_vec_moe_dot.glsl`
  `a35391f28` → `605a87655` (blob amont inchangé depuis `ca717f3`).
- `fa-fix.patch` : `ggml-vulkan.cpp` `b0e690734` (sortie de v2) →
  `fdc4ff8a3`.
- `loyal-puli-hadamard.patch` : `llama-graph.cpp` `89c84075c` →
  `8d78865d6` ; `llama-graph.h` `dd7b20a34` → `81b7edf2d` ;
  `llama-model.cpp` `126434876` → `52d7ea299` ; `llama-model.h`
  `ec15ae71f` → `2a6fc5cb3` ; `src/models/muse-glimmer.cpp`
  `88311adb0` → `6cadc5451` (fichier inchangé en amont depuis `ca717f3`).
- `rms-norm-wg1024.patch` : `ggml-vulkan.cpp` `fdc4ff8a3` (sortie de v2 +
  fa-fix ; `loyal-puli-hadamard` ne touche pas ce fichier) → `db85eb892`.

## Origine et commits de base

- **Commit amont de base v4 : `a08d6ab729313aececdd998b2c803edce9600b87`**
  (`a08d6ab7`, 26/12/2026, `vulkan: use one subgroup reduction per token in
  GATED_DELTA_NET (#35618)`). C'est la ref épinglée par le workflow CI.
  `master` au 27/12/2026 est `3c13a6e30` (8 commits au-delà de `a08d6ab7`,
  dont `a7309679f` qui touche `ggml-vulkan.cpp`) : ne pas utiliser `master`
  comme ref de build, le pin reste exact.
- **Commit amont de base v3 (historique) : `ca717f3052fc52acb9c0849df901ced6dab34150`**
  (`ca717f3`). Les patches v3 n'étaient plus applicables sans décalage sur
  `a08d6ab7` ; les patches v4 sont leur rebase exact.
- Les patches ne portent ni en-tête `From`/`Subject` ni commit complet : ils
  commencent directement par `diff --git`, comme en v1–v3.

### Nouveautés amont embarquées entre `ca717f3` et `a08d6ab7`

Le rebase vise à embarquer, en plus des 4 correctifs du rôle, les
optimisations `ggml-vulkan` amont suivantes (ticket #368) :

- #35036 `f157f868` : `GGML_VK_SPIRV_OPT=0` (compilation des shaders
  −75–80 %) ;
- #35618 `a08d6ab7` : `GATED_DELTA_NET` 1 réduction subgroup par token ;
- #27332 `1415ad31` : density gate `MUL_MAT_VEC_ID` sur les devices sans
  coopmat2 (`n_tokens * experts_per_token <= 2 * n_experts`, cap 64 tokens,
  32 sur NVIDIA) — remplace le cutoff fixe de 8 tokens par un gate additif ;
- #35377 `20ec61bb` : KV `f8_e4m3` en Flash Attention Vulkan ;
- #35255 `cbe12fce` : Inkling `OUT_PROD` + épilogue ;
- #34419 `869eb962` : `get_rows` vec4 / lignes courtes ;
- #35000 `50f577f4` : workgroups élargis `mul_mat_vec` Q8_0/F16/BF16
  (**RDNA3 seulement**), #35102 `107750a25` : chemin `mul_mat` petit K,
  #34494 `eab7ba7ff` : `multi_add` sans RTE fp16 ;
- ainsi que #35244 `d6b5810cc` (correctifs BF16 matmul : chaînes MoE
  fusionnées limitées aux intermédiaires/sorties F32, alignement des batch
  strides), qui touche la même fonction `ggml_vk_moe_tensors_ok` que v2.

### Interaction des patches avec le nouvel amont

- **v2 vs #27332 / #35244** : v2 reste sur le chemin **MoE fusionné**
  (`ggml_vk_moe_vec_config`, `ggml_vk_moe_dispatch_fits`, `ggml_vk_moe_down_sum`,
  `ggml_vk_moe_gate_up`). #27332 modifie un autre chemin,
  `ggml_vk_use_mul_mat_vec_id` / `ggml_vk_mul_mat_id` (aiguillage
  `MUL_MAT_ID` coopmat/tiled → vecteur) : il élargit le nombre de cas qui
  passent par le vecteur, sans toucher les hunks de v2. #35244 ajoute un
  contrôle `type == F32` sur les nœuds de la chaîne fusionnée dans
  `ggml_vk_moe_tensors_ok` : les hunks v2 (passage du type à
  `ggml_vk_moe_dispatch_fits`) s'appliquent juste en dessous sans conflit.
  Le sens de v2 est conservé tel quel (rows=4 pour les types listés,
  `nsg = 2 * ksplit` quand `sum_slots == 0`).
- **fa-fix** : la condition `qk_ratio > max_gqa && !(is_intel &&
  tuning_params.path == FA_SCALAR)` existe toujours dans `ggml_vk_flash_attn`
  à `a08d6ab7` (ligne 11541 ; hunk décalé à 11560). #35377 (KV FP8) et
  #35044/#35717 (FA) n'y changent rien.
- **rms-norm-wg1024** : les deux boucles de `ggml_vk_load_shaders` et
  `ggml_vk_can_fuse_rms_norm_mul_rope` existent encore telles quelles
  (décalées à 4562, 4586 et 18647). #35102 ajoute des pipelines
  `mul_mat_small_k` dans la même fonction `ggml_vk_load_shaders`, sans
  toucher ces hunks.
- **loyal-puli-hadamard** : `src/models/muse-glimmer.cpp` est inchangé depuis
  `ca717f3`. Les quatre autres fichiers (`llama-graph.cpp/.h`,
  `llama-model.cpp/.h`) ont évolué en amont (165 lignes pour
  `llama-graph.cpp`, 44 pour `llama-model.cpp`) mais les contextes
  `get_hdmd_input` / `set_hdmd_input`, `load_hparams_hadamard`,
  `load_tensors_hadamard` et `llama_hadamard` sont intacts ; les hunks sont
  seulement décalés (mis à jour dans le patch v4).

## Ce que fait `bc250-vulkan-opt-v2.patch`

Patch MoE `MUL_MAT_ID` du backend Vulkan (validé sur la carte le 21/12/2026
en v2, ticket #204 : `test-backend-ops` `MUL_MAT_ID` 1780/1780 PASS, parité
greedy bit-à-bit sur Qwen3.6, LFM2.5, GLM-4.7-Flash, Muse-Glimmer-1.5 et
gemma-4-26B-A4B ; en v4 seuls le rebase et `git apply` ont été vérifiés, pas
de nouvelle mesure carte) :

- `ggml-vulkan.cpp` (blob `3db0005f2..b0e690734`, 7 hunks de la ligne 2385 à
  10835) : `ggml_vk_moe_vec_rows(type)` (4 lignes pour IQ1_S/IQ1_M/IQ2_XXS/
  IQ2_XS/IQ2_S/IQ3_XXS/IQ3_S/IQ4_XS/IQ4_NL/MXFP4/NVFP4/F8_E4M3, 2 sinon),
  `ggml_vk_moe_vec_config(type, sum_slots, ksplit)` (au lieu de
  `(sum_slots)`, et `nsg = 2 * ksplit` quand `sum_slots == 0`), et
  propagation du type dans les appelants (`ggml_vk_moe_dispatch_fits`,
  `ggml_vk_moe_down_sum`, `ggml_vk_moe_gate_up`).
- `mul_mat_vec_moe.comp` (blob `8857102e1..92af938e4`, 1 hunk) : `MAX_ROWS`
  passe de 2 à 4.
- `mul_mat_vec_moe_dot.glsl` (blob `a35391f28..605a87655`, 2 hunks) :
  `rows_dot_generic` exclut les types à layout dédié, et ajoute les layouts
  `Q3_K`, `IQ1_S`, `IQ2_XXS`, `IQ2_S`, `IQ3_XXS`, `IQ3_S`, `IQ4_XS`.

## `fa-fix.patch` : à appliquer EN PLUS, pas inclus dans v2

Le ticket le décrit comme « prêt à fusionner dans `bc250-vulkan-opt-v2.patch` ».
Comparaison faite sur les deux fichiers : **il n'est PAS déjà inclus dans v2**.
Preuves (toujours valables en v4) :

- les hunks `ggml-vulkan.cpp` de v2 s'arrêtent à `@@ -10813,7 +10835,7 @@`
  (dernière ligne touchée ≈ 10841) ; `fa-fix.patch` cible
  `@@ -11560,7 …` dans `ggml_vk_flash_attn`, bien après ;
- `bc250-vulkan-opt-v2.patch` ne contient ni `FA_SCALAR`, ni
  `VK_VENDOR_ID_AMD`, ni `ggml_vk_flash_attn` ; `fa-fix.patch` contient les
  deux symboles ;
- `fa-fix.patch` doit s'appliquer **après** v2 : son blob pré-image
  `b0e690734` est la sortie de v2 sur `a08d6ab7`.

`fa-fix.patch` change, dans `ggml_vk_flash_attn`, la condition qui réduit
`gqa_group` à `max_gqa` :

- avant : `if (qk_ratio > max_gqa && !(is_intel && tuning_params.path == FA_SCALAR))`
- après : `if (qk_ratio > max_gqa && !(tuning_params.path == FA_SCALAR && (is_intel || ctx->device->vendor_id == VK_VENDOR_ID_AMD)))`

Autrement dit, la branche `FA_SCALAR` sans réduction de `gqa_group` est
étendue à AMD (`VK_VENDOR_ID_AMD`), plus seulement à Intel.

## `loyal-puli-hadamard.patch` — Hadamard `per_weight` pour Loyal-Puli-30B (ticket #231)

Ce troisième patch, appliqué **après** `bc250-vulkan-opt-v2.patch` et
`fa-fix.patch`, prépare le runtime de `Loyal-Puli-30B` (poids ternaires
tournés par Hadamard, `.hadamard_d` par poids) tel que produit par
`roles/bc250_node/files/convert_loyal_puli_to_gguf.py` :

- `src/llama-graph.h` / `src/llama-graph.cpp` : le cache `hdmd_inputs` des
  activations transformées passe de la clé `(cur, rot)` à
  `(cur, rot, signs)` (tuple à trois pointeurs), pour ne pas partager à tort
  une activation transformée entre deux vecteurs de signes différents.
- `src/llama-model.cpp` / `src/llama-model.h` : `sign_mode` accepte
  désormais `per_weight` (`llama_hadamard::per_weight_signs`), lit le tenseur
  `<poids>.hadamard_d` de même largeur que le poids (erreur explicite s'il
  manque ou si la largeur diffère), et enregistre `LLM_ARCH_MUSE_GLIMMER`
  dans les architectures Hadamard acceptées. Le `const_cast` sur
  `get_tensor` a été corrigé sur `main` (5760aea) pour la compilation.
- `src/models/muse-glimmer.cpp` : déclare en optionnels
  (`TENSOR_NOT_REQUIRED`) les tenseurs `weight.hadamard_d` des projections
  attention (q, gate, out) et FFN (gate, up, down).

Ce patch `per_weight` n'était pas dans la release v1 et reste présent en v4
(5 fichiers, 11 hunks, blobs ci-dessus). La conversion du GGUF Loyal-Puli et
le benchmark sur carte **n'ont pas été faits** : aucun gain n'est annoncé.

## `rms-norm-wg1024.patch` — workgroup `rms_norm` 1024 sur AMD (ticket #226, archivé #284, rebasé #368)

Quatrième patch, appliqué **après** les trois précédents. Son blob pré-image
`ggml-vulkan.cpp` est `fdc4ff8a3` (arbre `a08d6ab7` après
`bc250-vulkan-opt-v2.patch` puis `fa-fix.patch` ;
`loyal-puli-hadamard.patch` ne touche pas ce fichier). Une seule cible,
`ggml/src/ggml-vulkan/ggml-vulkan.cpp`, trois hunks disjoints (+13/−5,
blob final `db85eb892`) :

- `ggml_vk_load_shaders` (`@@ -4562,9 +4562,14 @@`) : les trois tailles de
  workgroup `rms_norm` ne sont plus `128 << i` (128/256/512) mais
  `rms_block_sizes[i]` = `{128, 256, 1024 ou 512}`. Le troisième cran vaut
  **1024** (`rms_wide_block_1024`) uniquement si le vendeur est AMD
  (`VK_VENDOR_ID_AMD`), le subgroup fait 32 ou 64, **et**
  `maxComputeWorkGroupInvocations >= 1024` ; sinon il reste à 512. Le même
  `suffix` (`_1024` ou `_512`) nomme le pipeline et règle son workgroup.
- `ggml_vk_load_shaders`, seconde boucle `pipeline_rms_norm_mul_rope_*`
  (`@@ -4586,7 +4591,7 @@`) : cette boucle des pipelines **fusionnés**
  utilisait encore `128u << i` (128/256/512) ; elle passe elle aussi à
  `rms_block_sizes[i]`. Sans cela, pour `1025 <= ncols <= 2048`, la fusion
  autorisée par le hunk suivant écrivait jusqu'à 2047 dans
  `rope_data_a[2*512]` du pipeline 512 → débordement de shared mémoire GPU /
  résultats faux. Avec le pipeline 1024, `block_size * 2 = 2048` couvre
  exactement la borne.
- `ggml_vk_can_fuse_rms_norm_mul_rope` (`@@ -18647,8 +18652,11 @@`) : la
  borne de fusion `RMS_NORM_MUL_ROPE` passe de `mul->ne[0] > 1024` (soit
  `2 * 512`) à `mul->ne[0] > 2 * (rms_wide_block_1024 ? 1024 : 512)`, avec la
  même condition AMD/subgroup/limite : les lignes jusqu'à 2048 colonnes
  restent fusibles quand le pipeline 1024 est disponible, la borne historique
  1024 est conservée sinon.

Origine et correction : le fichier brut de la carte
`/var/tmp/bench-kernels-226/rms-norm-wg1024.patch` (2 537 octets, SHA256
`c49d7b65eddf35ce249ebddc618cd2760e6602348bd7245da9886cab820bbf73`,
+12/−4, 2 hunks) ne modifiait que la première boucle et laissait la seconde
en `128u << i`. La revue #284 a régénéré le patch depuis un arbre `ca717f3`
avec les quatre patches appliqués dans l'ordre sur
`ggml/src/ggml-vulkan/ggml-vulkan.cpp` : hunk supplémentaire de la seconde
boucle. Le rebase #368 conserve ces trois hunks sur `a08d6ab7` (3 572
octets, 44 lignes, SHA256
`3e0a600964a39e9d546b0c0fe20e3c6013e5a5afbf11a9a59561a64299c5c0da`, LF sans
CR, lignes de contexte vides sans espace finale). Vérifié par `git apply
--check` et application réelle des 4 patches rebasés dans l'ordre sur
`a08d6ab7` (exit 0, offset 0, arbre final identique à celui des patches v3
appliqués avec décalage). Aucun gain n'est ré-annoncé ici : la validation
carte reste à faire. En v3, le build hors carte a été construit et publié par
le run 51963427851 (voir « État du déploiement » et « Build CI and release »).

## État du déploiement : binaire v4 publié et épinglé ; validation carte à faire

Le rôle ne construit pas llama.cpp : sur Bazzite, il n'y a ni `cmake` ni
`glslc` (voir `defaults/main/60_extensions.yml`, runtimes SenseNova / Olala /
Loyal : build hors carte dans un conteneur Fedora/podman, recette dans le
dépôt parent `docs/bc250/etat-*.md`). Le build est automatisé par le workflow
CI ci-dessous : le run GitHub Actions **51163015822** (22/12/2026, `main`) a
réussi et publié la release `patched-ca717f3-v1` (v2 + fa-fix), puis le run
**51315571395** (23/12/2026, `main` au commit 5760aea, 8 min 44 s) a réussi
et publié la release `patched-ca717f3-v2` (v2 + fa-fix +
loyal-puli-hadamard), le run **51963427851** (26/12/2026, `main`) a
réussi et publié la release `patched-ca717f3-v3` (les quatre patches : v2 +
fa-fix + loyal-puli-hadamard + rms-norm-wg1024), et enfin le run
**52114222397** (27/12/2026, `main` `12b6660`) a réussi et publié la release
`patched-a08d6ab7-v4` (les quatre patches rebasés sur `a08d6ab7`).

- **Asset réel (v4, pin courant)** :
  `llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz`,
  **15 642 988 octets**, publié le 27/12/2026 par le run
  52114222397 ; taille et SHA256 relevés sur l'asset téléchargé, recoupés avec
  `SHA256SUMS.txt` et le digest API GitHub (`sha256:ce6c009e…f2d2`) :
  <https://github.com/atostivint/bc250-ansible/releases/download/patched-a08d6ab7-v4/llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz>
- **SHA256 réel (v4, vérifié)** :
  `ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2`
- **Contenu de la release v4** : les quatre patches dans l'ordre
  `bc250-vulkan-opt-v2.patch` → `fa-fix.patch` → `loyal-puli-hadamard.patch` →
  `rms-norm-wg1024.patch`, rebasés sur le commit amont
  `a08d6ab729313aececdd998b2c803edce9600b87` ; les notes de release nomment
  ces quatre patches (« rebasés v4, ticket #368 »), GGML_VULKAN=ON et
  GGML_NATIVE=OFF (ubuntu-24.04).
- **Consommation par le rôle** : `defaults/main/00_core.yml` épingle
  `bc250_llama_version: "patched-a08d6ab7-v4"`, `bc250_llama_url` (gabarit
  piloté par `bc250_llama_version`, qui résout l'URL de l'asset ci-dessus) et
  `bc250_llama_sha256` ;
  `tasks/inference.yml` télécharge cette URL via `get_url` avec
  `checksum: "sha256:{{ bc250_llama_sha256 }}"`, puis déballe le tarball dans
  `bc250_llama_root` (`creates: bc250_llama_bin_dir/llama-server`). Les
  patches restent uniquement archivés ici : aucun n'est copié ou appliqué par
  Ansible, le workflow CI les applique hors carte.
- **Release précédente (v3, historique)** : asset
  `llama-patched-ca717f3-v3-bin-ubuntu-vulkan-x64.tar.gz`,
  **15 547 999 octets**, publiée le 26/12/2026 par le run 51963427851 ; taille
  et SHA256 recoupés avec `SHA256SUMS.txt` et le digest API
  (`sha256:a2d51e71…4232ff`) :
  <https://github.com/atostivint/bc250-ansible/releases/download/patched-ca717f3-v3/llama-patched-ca717f3-v3-bin-ubuntu-vulkan-x64.tar.gz>
  — SHA256
  `a2d51e71a7e310cfb3d8deda2f79dcbea5c7651585329750a1c8ddf8449232ff`.
- **Release précédente (v2, historique)** : asset
  `llama-patched-ca717f3-v2-bin-ubuntu-vulkan-x64.tar.gz`,
  **15 546 332 octets**, taille et SHA256 relevés sur l'asset téléchargé et
  recoupés avec `SHA256SUMS.txt` :
  <https://github.com/atostivint/bc250-ansible/releases/download/patched-ca717f3-v2/llama-patched-ca717f3-v2-bin-ubuntu-vulkan-x64.tar.gz>
  — SHA256
  `7c48912b8ca86a2804d80fc8d3f525abb34d79522f20c6c47005f0b9e79a05df`.
- **Release précédente (v1, historique)** : asset
  `llama-patched-ca717f3-v1-bin-ubuntu-vulkan-x64.tar.gz`, **15 546 311
  octets**, SHA256
  `50ddd7525e66f2bff479ab3650b9f9448e8cf95f6fe87bc83594ad47359b353c`.

### v4 (`patched-a08d6ab7-v4`, ticket #368) — construite (run 52114222397), épinglée

- Patchs v4 archivés et vérifiés statiquement : `git apply --check` puis
  application réelle des quatre dans l'ordre sur un clone local de
  `ggml-org/llama.cpp` au commit `a08d6ab729313aececdd998b2c803edce9600b87`
  (exit 0, arbre final identique aux patches v3 appliqués avec décalage).
- Workflow `.github/workflows/build-llama-patched.yml` : ref amont exacte
  `a08d6ab7…`, défaut `patched-a08d6ab7-v4`, notes de release v4, même ordre
  des quatre patches.
- **Build CI et publication (phase 2 faite)** : le run **52114222397**
  (succès, 27/12/2026, sur `main` `12b6660`) a construit et publié la release
  `patched-a08d6ab7-v4`. Asset
  `llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz`, **15 642 988
  octets**, SHA256
  `ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2`
  (concordant entre l'asset téléchargé, `SHA256SUMS.txt` et le digest API
  GitHub) :
  <https://github.com/atostivint/bc250-ansible/releases/download/patched-a08d6ab7-v4/llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz>
- **Épinglage** : `defaults/main/00_core.yml` porte
  `bc250_llama_version: "patched-a08d6ab7-v4"`, le gabarit
  `bc250_llama_url` inchangé (qui résout exactement l'URL ci-dessus) et
  `bc250_llama_sha256: "ce6c…f2d2"`. Le défaut du workflow et le pin courant
  coïncident désormais sur v4. Les tests d'épinglage
  (`test_atomic_and_pins.py`, `test_inference_and_presets.py`,
  `test_llama_build_workflow.py`, `test_rebase_v4.py`) ont été mis à jour
  ensemble.
- **Aucune mesure carte, aucun apply carte** : la carte était
  endormie/injoignable (préflight `ready=false`, wake désactivé). Aucune
  session SSH, aucun `POST /admin/wake`, aucun cycle alimentation. Aucun build
  local n'a été fait non plus (Windows sans `glslc` ni SDK Vulkan) : le build
  est celui du run CI ci-dessus, les mesures runtime restent à faire sur carte.
- Mesures carte différées (aucune n'est faite / aucun gain annoncé) :
  `test-backend-ops` et parité greedy des modèles MoE ; bench A/B de la
  release v4 vs v3 ; micro-tests A/B `GGML_VK_SPIRV_OPT=0`, KV
  `f8_e4m3`, workgroups élargis Q8_0/F16/BF16 sur RDNA1 (l'amont #35000 ne
  les active que sur RDNA3), `GGML_VK_DISABLE_GRAPH_REPLAY` ;
  conversion Loyal-Puli-30B Q2_K Hadamard + benchmark.

Reste à faire côté carte — `BLOQUÉ`, rien n'a été appliqué ni mesuré ici :

1. conversion Loyal-Puli-30B en GGUF Q2_K Hadamard et benchmark sur la BC-250
   (non faits : carte occupée/endormie, préflight non vert) ;
2. apply via le CI/CD de `rouedad-infra` (pas d'apply manuel depuis un agent) ;
3. validation sur la BC-250 : apply idempotent, smoke test `llama-swap`,
   `test-backend-ops`, parité greedy sur les modèles MoE concernés et bench
   A/B de la release v4 vs v3.

Aucun gain de performance n'est annoncé pour `patched-a08d6ab7-v4`, ni pour
`patched-ca717f3-v3` (ni pour `patched-ca717f3-v2` et
`patched-ca717f3-v1`) avant ces mesures. Le nettoyage de
`/var/tmp/bc250-opt-audit/` attend ce déploiement : `BLOQUÉ` carte
également. Rapport de progression détaillé : `docs/bc250/issue-368-rebase-v4.md`.

## Build CI and release (ticket #215)

Depuis le ticket #368, ce workflow construit la v4 (`patched-a08d6ab7-v4`) sur
la base amont `a08d6ab7`, en plus des releases v1–v3 déjà publiées. Un workflow
reproductible, `.github/workflows/build-llama-patched.yml`, construit
le binaire patché **hors de la carte** sur un runner GitHub-hosted
`ubuntu-24.04` (Bazzite n'a ni `cmake` ni `glslc`). Il n'utilise aucun secret :
`GH_TOKEN` est alimenté par `github.token` avec `permissions: contents: write`.

- **Déclenchement** : manuel (`workflow_dispatch`), input `version` (string,
  défaut `patched-a08d6ab7-v4` depuis le ticket #368 ; les releases v1
  (run 51163015822), v2 (run 51315571395) et v3 (run 51963427851) avaient été
  produites avec `version: patched-ca717f3-v1`, `patched-ca717f3-v2` puis le
  défaut `patched-ca717f3-v3`). Cette valeur sert à la fois de **tag de
  release** et de nom du répertoire de premier niveau de l'archive. La v4 a
  été dispatchée avec ce défaut et publiée par le run **52114222397** (succès,
  27/12/2026, `main` `12b6660`) ; sa release `patched-a08d6ab7-v4` existe et
  porte l'asset `llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz`.
- **Source** : `ggml-org/llama.cpp` épinglé au commit complet
  `a08d6ab729313aececdd998b2c803edce9600b87` (`a08d6ab7`, v4) ; en v3 c'était
  `ca717f3052fc52acb9c0849df901ced6dab34150`. Application séquentielle de
  `bc250-vulkan-opt-v2.patch`, `fa-fix.patch`,
  `loyal-puli-hadamard.patch` **puis** `rms-norm-wg1024.patch` (ticket #226)
  via `git -C llama.cpp apply` ; le job échoue si l'un des quatre échoue.
  Les quatre patches v4 s'appliquent sans décalage sur `a08d6ab7`.
- **Notes de release** : le step de publication nomme le commit amont
  `a08d6ab729313aececdd998b2c803edce9600b87`, les quatre patches
  (`rebasés v4, ticket #368`), GGML_VULKAN=ON et GGML_NATIVE=OFF
  (ubuntu-24.04).
- **Options critiques** : `-DGGML_VULKAN=ON`, **`-DGGML_NATIVE=OFF`** (sinon le
  runner compilerait pour son propre CPU AVX-512, incompatible avec le BC-250),
  **`-DCMAKE_INSTALL_RPATH='$ORIGIN'`** et **`-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON`**
  (RPATH relatif à l'emplacement du binaire : sans ces deux options, CMake écrit
  un RPATH absolu vers l'arbre du runner et les `.so` livrés ne sont pas trouvés
  sur la carte — `$ORIGIN` doit rester littéral), `-DLLAMA_BUILD_TESTS=ON`, pas
  d'UI ; build `-j 2` pour limiter la mémoire. Cibles : `llama-server`,
  `llama-cli`, `llama-bench`, `test-backend-ops`. `-DLLAMA_CURL=OFF` est
  conservé par courtoisie mais est un no-op déprécié à `a08d6ab7`, pas une
  option critique ; `LLAMA_BUILD_UI` et `LLAMA_USE_PREBUILT_UI` existent
  toujours au commit `a08d6ab7`.
- **Asset attendu** : `llama-<version>-bin-ubuntu-vulkan-x64.tar.gz`, contenant
  un seul répertoire racine `llama-<version>/` avec tout `build/bin/`
  (binaires + `libggml*.so` / `libllama*.so`, permissions conservées par
  `cp -a`). Ce layout est celui que `tasks/inference.yml` déballe avec
  `unarchive dest: bc250_llama_root` et `creates: bc250_llama_bin_dir/llama-server`.
- **Vérifications du job** : validation de `$VERSION` (regex
  `^[A-Za-z0-9][A-Za-z0-9._-]*$`), présence et exécutabilité des quatre binaires
  et des `.so` dans l'archive, `ldd llama-server` (aucune dépendance hors
  système, `libvulkan.so.1` incluse, ou du paquet), puis publication idempotente
  sur la release taguée `$VERSION` : `gh release upload --clobber` si la release
  existe, `gh release create --verify-tag` si seul le tag distant existe
  (vérifié via `gh api`), sinon `gh release create` normal.
- **SHA256** : écrit dans `SHA256SUMS.txt` **et** affiché dans le step summary
  du run GitHub Actions. Le récupérer tel quel après un run réussi ; ne jamais
  inventer de condensat ni d'URL avant ce run.

**Phase 2 (faite pour `patched-ca717f3-v1`, `patched-ca717f3-v2`,
`patched-ca717f3-v3` puis `patched-a08d6ab7-v4`)** : le SHA256 réel et l'URL
de l'asset ont été relevés puis renseignés dans
`roles/bc250_node/defaults/main/00_core.yml` (`bc250_llama_version`,
`bc250_llama_url`, `bc250_llama_sha256` pour v1/v2/v3 puis v4), et
`tasks/inference.yml` consomme `bc250_llama_url` à la place de l'ancienne URL
amont codée en dur. Les tests d'épinglage (`tests/test_atomic_and_pins.py`)
vérifient ces valeurs (le pin courant est v4 ; voir « État du déploiement »).
Pour la v3 (ticket #284), le run 51963427851 du 26/12/2026 a été lu, le
SHA256 réel de l'asset publié relevé (asset 15 547 999 octets, SHA256
`a2d51e71a7e310cfb3d8deda2f79dcbea5c7651585329750a1c8ddf8449232ff`), puis
les trois variables et les tests d'épinglage mis à jour ensemble. Pour la v4
(ticket #368), le run 52114222397 du 27/12/2026 a été lu, le SHA256 réel de
l'asset publié relevé (asset `llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz`,
15 642 988 octets, SHA256
`ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2`), puis
les trois variables et les tests d'épinglage mis à jour ensemble. La
validation sur la carte reste à faire (voir « État du déploiement »).

## Comment les appliquer (recette de build, hors rôle)

Côté build, sur une copie de llama.cpp au commit `a08d6ab7`
(`a08d6ab729313aececdd998b2c803edce9600b87`) :

```sh
git apply roles/bc250_node/files/patches/bc250-vulkan-opt-v2.patch
git apply roles/bc250_node/files/patches/fa-fix.patch
git apply roles/bc250_node/files/patches/loyal-puli-hadamard.patch
git apply roles/bc250_node/files/patches/rms-norm-wg1024.patch
```

puis compiler avec `-DGGML_VULKAN=ON` (les shaders SPIR-V sont générés par
`glslc`) et `-DGGML_NATIVE=OFF`. Cette recette est celle appliquée par le
workflow CI pour produire `patched-ca717f3-v1`, `patched-ca717f3-v2`,
`patched-ca717f3-v3` (historique) puis `patched-a08d6ab7-v4` (pin courant,
run 52114222397) ; `bc250_llama_version` et `bc250_llama_sha256` ne doivent
être changés qu'à partir d'un artefact réellement publié et vérifié. Le rebase v4 a été vérifié le 27/12/2026 sur un
clone local de `ggml-org/llama.cpp` : `git apply --check` puis application
réelle des quatre patches dans l'ordre sur `a08d6ab7`, exit 0, zéro décalage,
arbre final identique à l'application des patches v3 avec décalage. Aucun
build local n'a été tenté (Windows sans `glslc` ni SDK Vulkan) : la
compilation est faite par le run CI 52114222397, et les benchmarks restent à
la carte, qui était endormie et injoignable. La conversion Loyal-Puli
(`convert_loyal_puli_to_gguf.py`) et le benchmark sur carte restent à faire.
