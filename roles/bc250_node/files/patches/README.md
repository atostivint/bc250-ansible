# Correctifs Vulkan `ggml-vulkan` — MoE v2 (ticket #204)

Patches **archivés** dans le rôle, tels quels, et **consommés par le workflow
CI de build** `.github/workflows/build-llama-patched.yml` (hors carte). Ils ne
sont **ni copiés ni appliqués par Ansible** : aucune tâche ne référence ce
dossier. Le binaire du chat est la release `patched-ca717f3-v3`
construite depuis les quatre patches (v2 + fa-fix + loyal-puli-hadamard +
rms-norm-wg1024) et épinglée dans `defaults/main/00_core.yml` (voir « État
du déploiement » plus bas). Le quatrième patch, `rms-norm-wg1024.patch`
(ticket #226, archivé par le ticket #284), est appliqué par le workflow CI
**après** les trois autres ; le run 51963427851 a construit et publié la
release v3, vérifiée puis épinglée (phase 2 faite, ticket #284).

## Fichiers archivés

| Fichier | Taille | SHA256 | Contenu |
|---|---:|---|---|
| `bc250-vulkan-opt-v2.patch` | 28 620 octets (509 lignes) | `883b0c9d5d7b3955074534bd50b5e03a2e10b6ecab7df67faa674ed97e3cdf08` | 3 fichiers : `ggml/src/ggml-vulkan/ggml-vulkan.cpp`, `…/vulkan-shaders/mul_mat_vec_moe.comp`, `…/vulkan-shaders/mul_mat_vec_moe_dot.glsl` |
| `fa-fix.patch` | 751 octets | `12c8818f133dcd690db054bcac826dcbc83264684264552575c2ded3d5429a2a` | 1 fichier : `ggml/src/ggml-vulkan/ggml-vulkan.cpp` (hunk `@@ -11121,7 +11121,7 @@`, `ggml_vk_flash_attn`) |
| `loyal-puli-hadamard.patch` | 7 294 octets (148 lignes) | `15337db6b043f87925231c4b539d940f4a4f47f518d44eebad07daf8226afd58` | 5 fichiers : `src/llama-graph.cpp`, `src/llama-graph.h`, `src/llama-model.cpp`, `src/llama-model.h`, `src/models/muse-glimmer.cpp` (patch Hadamard `per_weight`, ticket #231) |
| `rms-norm-wg1024.patch` | 3 568 octets (44 lignes) | `935b9a006292c58a368b411497a3597b5e8cb1f0ca5b28cbcb719097436c7ba8` | 1 fichier : `ggml/src/ggml-vulkan/ggml-vulkan.cpp` (+13/−5, 3 hunks ; workgroup `rms_norm` 1024 et pipelines fusionnés `rms_norm_mul_rope` alignés, ticket #226, corrigé en revue #284) |

Les deux premiers condensats sont ceux des artefacts fournis pour le ticket
#204 (bench du 21/12/2026) ; ils sont vérifiés octet pour octet par
`tests/test_atomic_and_pins.py` (classe `PatchVulkanMoEArchive`), comme le
troisième `loyal-puli-hadamard.patch` (ticket #231) et le quatrième
`rms-norm-wg1024.patch` (ticket #226), récupéré sur la carte
(`/var/tmp/bench-kernels-226/rms-norm-wg1024.patch`), puis corrigé en revue
#284 (seconde boucle `rms_norm_mul_rope`) et archivé sans CR. Ordre
d'application dans le workflow CI :
`bc250-vulkan-opt-v2.patch` → `fa-fix.patch` → `loyal-puli-hadamard.patch` →
`rms-norm-wg1024.patch`.

## Origine et commit de base

- **Commit amont de base : `ca717f3`** (llama.cpp), tel qu'annoncé par le
  ticket #204. Les deux patches commencent directement par `diff --git` : ils
  ne portent ni en-tête `From`/`Subject` ni commit complet, donc `ca717f3`
  n'est pas vérifiable depuis ces seuls fichiers (seule référence disponible
  hors ligne : le ticket).
- `ca717f3` n'est pas un tag de release amont de llama.cpp : le binaire
  patché est publié sous les tags propres du dépôt `patched-ca717f3-v1`,
  `patched-ca717f3-v2` puis `patched-ca717f3-v3`, par le workflow CI (voir
  plus bas). Le tarball amont
  `b12977` reste l'ancien pin historique, avant l'introduction des patches.

## Ce que fait `bc250-vulkan-opt-v2.patch`

Patch MoE `MUL_MAT_ID` du backend Vulkan (validé sur la carte le 21/12/2026,
ticket #204 : `test-backend-ops` `MUL_MAT_ID` 1780/1780 PASS, parité greedy
bit-à-bit sur Qwen3.6, LFM2.5, GLM-4.7-Flash, Muse-Glimmer-1.5 et
gemma-4-26B-A4B) :

- `ggml-vulkan.cpp` (blob `dee7b34..0f226e2`, 7 hunks de la ligne 2332 à
  10544) : `ggml_vk_moe_vec_rows(type)` (4 lignes pour IQ1_S/IQ1_M/IQ2_XXS/
  IQ2_XS/IQ2_S/IQ3_XXS/IQ3_S/IQ4_XS/IQ4_NL/MXFP4/NVFP4/F8_E4M3, 2 sinon),
  `ggml_vk_moe_vec_config(type, sum_slots, ksplit)` (au lieu de
  `(sum_slots)`), et propagation du type dans les appelants
  (`ggml_vk_moe_dispatch_fits`, `ggml_vk_moe_down_sum`, `ggml_vk_moe_gate_up`).
- `mul_mat_vec_moe.comp` (blob `8857102..92af938`) : `MAX_ROWS` passe de 2
  à 4.
- `mul_mat_vec_moe_dot.glsl` (blob `a35391f..605a876`) : `rows_dot_generic`
  exclut les types à layout dédié, et ajoute les layouts `Q3_K`, `IQ1_S`,
  `IQ2_XXS`, `IQ2_S`, `IQ3_XXS`, `IQ3_S`, `IQ4_XS`.

## `fa-fix.patch` : à appliquer EN PLUS, pas inclus dans v2

Le ticket le décrit comme « prêt à fusionner dans `bc250-vulkan-opt-v2.patch` ».
Comparaison faite sur les deux fichiers : **il n'est PAS déjà inclus dans v2**.
Preuves :

- les hunks `ggml-vulkan.cpp` de v2 s'arrêtent à `@@ -10544,7 +10566,7 @@`
  (dernière ligne touchée ≈ 10572) ; `fa-fix.patch` cible `@@ -11121,7 …`
  dans `ggml_vk_flash_attn`, bien après ;
- `bc250-vulkan-opt-v2.patch` ne contient ni `FA_SCALAR`, ni
  `VK_VENDOR_ID_AMD`, ni `ggml_vk_flash_attn` ; `fa-fix.patch` contient les
  deux symboles ;
- les deux patches partagent le même blob pré-image de `ggml-vulkan.cpp`
  (`index dee7b34..`) : ils s'appliquent sur le même `ca717f3`, v2 d'abord,
  puis `fa-fix.patch` (hunks disjoints ; `git apply` ajuste le décalage de
  ligne). Cette application séquentielle n'a pas pu être rejouée ici : le
  dépôt llama.cpp n'est pas présent dans le worktree (pas de réseau).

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

Ce patch `per_weight` n'était pas dans la release v1. La conversion du GGUF
Loyal-Puli et le benchmark sur carte **n'ont pas été faits** (préflight non
vert, carte occupée) : aucun gain n'est annoncé.

## `rms-norm-wg1024.patch` — workgroup `rms_norm` 1024 sur AMD (ticket #226, archivé #284)

Quatrième patch, appliqué **après** les trois précédents. Son blob pré-image
`ggml-vulkan.cpp` est `ebccf5d` (arbre `ca717f3` après
`bc250-vulkan-opt-v2.patch` puis `fa-fix.patch` ; `loyal-puli-hadamard.patch`
ne touche pas ce fichier). Une seule cible,
`ggml/src/ggml-vulkan/ggml-vulkan.cpp`, trois hunks disjoints (+13/−5) :

- `ggml_vk_load_shaders` (`@@ -4402,9 +4402,14 @@`) : les trois tailles de
  workgroup `rms_norm` ne sont plus `128 << i` (128/256/512) mais
  `rms_block_sizes[i]` = `{128, 256, 1024 ou 512}`. Le troisième cran vaut
  **1024** (`rms_wide_block_1024`) uniquement si le vendeur est AMD
  (`VK_VENDOR_ID_AMD`), le subgroup fait 32 ou 64, **et**
  `maxComputeWorkGroupInvocations >= 1024` ; sinon il reste à 512. Le même
  `suffix` (`_1024` ou `_512`) nomme le pipeline et règle son workgroup.
- `ggml_vk_load_shaders`, seconde boucle `pipeline_rms_norm_mul_rope_*`
  (`@@ -4426,7 +4431,7 @@`) : cette boucle des pipelines **fusionnés**
  utilisait encore `128u << i` (128/256/512) ; elle passe elle aussi à
  `rms_block_sizes[i]`. Sans cela, pour `1025 <= ncols <= 2048`, la fusion
  autorisée par le hunk suivant écrivait jusqu'à 2047 dans `rope_data_a[2*512]`
  du pipeline 512 → débordement de shared mémoire GPU / résultats faux.
  Avec le pipeline 1024, `block_size * 2 = 2048` couvre exactement la borne.
- `ggml_vk_can_fuse_rms_norm_mul_rope` (`@@ -18170,8 +18175,11 @@`) : la borne
  de fusion `RMS_NORM_MUL_ROPE` passe de `mul->ne[0] > 1024` (soit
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
boucle, soit 3 568 octets, 44 lignes, SHA256
`935b9a006292c58a368b411497a3597b5e8cb1f0ca5b28cbcb719097436c7ba8`, LF sans
CR (lignes de contexte vides sans espace finale), blob final `340af37`.
Vérifié par application réelle des 4 patches dans l'ordre sur `ca717f3`
(exit 0). Aucun gain n'est ré-annoncé ici : la validation carte reste à faire.
Le build v3, hors de la phase d'archivage, a depuis été construit et publié
par le run 51963427851 (voir « État du déploiement » et « Build CI and
release »).

## État du déploiement : binaire v3 publié et épinglé, validation carte BLOQUÉE (tickets #215, #231, #284)

Le rôle ne construit pas llama.cpp : sur Bazzite, il n'y a ni `cmake` ni
`glslc` (voir `defaults/main/60_extensions.yml`, runtimes SenseNova / Olala /
Loyal : build hors carte dans un conteneur Fedora/podman, recette dans le
dépôt parent `docs/bc250/etat-*.md`). Le build est désormais automatisé par
le workflow CI ci-dessous : le run GitHub Actions **51163015822** (22/12/2026,
`main`) a réussi et publié la release `patched-ca717f3-v1` (v2 + fa-fix),
puis le run **51315571395** (23/12/2026, `main` au commit 5760aea, 8 min 44 s)
a réussi et publié la release `patched-ca717f3-v2` (v2 + fa-fix +
loyal-puli-hadamard), et enfin le run **51963427851** (26/12/2026, `main`) a
réussi et publié la release `patched-ca717f3-v3` (les quatre patches : v2 +
fa-fix + loyal-puli-hadamard + rms-norm-wg1024).
- **Asset réel (v3, pin courant)** :
  `llama-patched-ca717f3-v3-bin-ubuntu-vulkan-x64.tar.gz`,
  **15 547 999 octets**, publié le 26/12/2026 par le run
  51963427851 ; taille et SHA256 relevés sur l'asset téléchargé, recoupés avec
  `SHA256SUMS.txt` et le digest API (`sha256:a2d51e71…4232ff`) :
  <https://github.com/atostivint/bc250-ansible/releases/download/patched-ca717f3-v3/llama-patched-ca717f3-v3-bin-ubuntu-vulkan-x64.tar.gz>
- **SHA256 réel (v3, vérifié)** :
  `a2d51e71a7e310cfb3d8deda2f79dcbea5c7651585329750a1c8ddf8449232ff`
- **Contenu de la release v3** : les quatre patches dans l'ordre
  `bc250-vulkan-opt-v2.patch` → `fa-fix.patch` → `loyal-puli-hadamard.patch` →
  `rms-norm-wg1024.patch` ; les notes de release nomment ces quatre patches,
  GGML_VULKAN=ON et GGML_NATIVE=OFF (ubuntu-24.04).
- **Consommation par le rôle** : `defaults/main/00_core.yml` épingle
  `bc250_llama_version: "patched-ca717f3-v3"`, `bc250_llama_url` (gabarit
  piloté par `bc250_llama_version`) et `bc250_llama_sha256` ;
  `tasks/inference.yml` télécharge cette URL via `get_url` avec
  `checksum: "sha256:{{ bc250_llama_sha256 }}"`, puis déballe le tarball dans
  `bc250_llama_root` (`creates: bc250_llama_bin_dir/llama-server`). Les
  patches restent uniquement archivés ici : aucun n'est copié ou appliqué par
  Ansible, le workflow CI les applique hors carte.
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

Reste à faire côté carte — `BLOQUÉ`, rien n'a été appliqué ni mesuré ici :

1. conversion Loyal-Puli-30B en GGUF Q2_K Hadamard et benchmark sur la BC-250
   (non faits : carte occupée, préflight non vert) ;
2. apply via le CI/CD de `rouedad-infra` (pas d'apply manuel depuis un agent) ;
3. validation sur la BC-250 : apply idempotent, smoke test `llama-swap`,
   `test-backend-ops` et parité greedy sur les modèles MoE concernés.

Aucun gain de performance n'est annoncé pour `patched-ca717f3-v3` (ni pour
`patched-ca717f3-v2` et `patched-ca717f3-v1`) avant ces mesures. Le nettoyage de
`/var/tmp/bc250-opt-audit/` attend ce déploiement : `BLOQUÉ` carte également.

## Build CI and release (ticket #215)

Un workflow reproductible, `.github/workflows/build-llama-patched.yml`, construit
le binaire patché **hors de la carte** sur un runner GitHub-hosted
`ubuntu-24.04` (Bazzite n'a ni `cmake` ni `glslc`). Il n'utilise aucun secret :
`GH_TOKEN` est alimenté par `github.token` avec `permissions: contents: write`.

- **Déclenchement** : manuel (`workflow_dispatch`), input `version` (string,
  défaut `patched-ca717f3-v3` depuis le ticket #284 ; les releases v1
  (run 51163015822) et v2 (run 51315571395) avaient été produites avec
  `version: patched-ca717f3-v1` puis `patched-ca717f3-v2`). Cette valeur sert
  à la fois de **tag de release** et de nom du répertoire de premier niveau
  de l'archive. La v3 a été dispatchée le 26/12/2026 (run 51963427851) et sa
  release est publiée (voir « État du déploiement »).
- **Source** : `ggml-org/llama.cpp` épinglé au commit complet
  `ca717f3052fc52acb9c0849df901ced6dab34150` (`ca717f3`), puis application
  séquentielle de `bc250-vulkan-opt-v2.patch`, `fa-fix.patch`,
  `loyal-puli-hadamard.patch` **puis** `rms-norm-wg1024.patch` (ticket #226)
  via `git -C llama.cpp apply` ; le job échoue si l'un des quatre échoue.
- **Options critiques** : `-DGGML_VULKAN=ON`, **`-DGGML_NATIVE=OFF`** (sinon le
  runner compilerait pour son propre CPU AVX-512, incompatible avec le BC-250),
  **`-DCMAKE_INSTALL_RPATH='$ORIGIN'`** et **`-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON`**
  (RPATH relatif à l'emplacement du binaire : sans ces deux options, CMake écrit
  un RPATH absolu vers l'arbre du runner et les `.so` livrés ne sont pas trouvés
  sur la carte — `$ORIGIN` doit rester littéral), `-DLLAMA_BUILD_TESTS=ON`, pas
  d'UI ; build `-j 2` pour limiter la mémoire. Cibles : `llama-server`,
  `llama-cli`, `llama-bench`, `test-backend-ops`. `-DLLAMA_CURL=OFF` est
  conservé par courtoisie mais est un no-op déprécié à `ca717f3`, pas une
  option critique.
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

**Phase 2 (faite pour `patched-ca717f3-v1`, `patched-ca717f3-v2` puis
`patched-ca717f3-v3`)** : le SHA256 réel et l'URL de l'asset ont été relevés
puis renseignés dans `roles/bc250_node/defaults/main/00_core.yml`
(`bc250_llama_version`, `bc250_llama_url`, `bc250_llama_sha256`), et
`tasks/inference.yml` consomme `bc250_llama_url` à la place de l'ancienne URL
amont codée en dur. Les tests d'épinglage (`tests/test_atomic_and_pins.py`)
vérifient ces valeurs (le pin courant est v3 ; voir « État du déploiement »).
Pour la v3 (ticket #284), le run 51963427851 du 26/12/2026 a été lu, le
SHA256 réel de l'asset publié relevé (asset 15 547 999 octets, SHA256
`a2d51e71a7e310cfb3d8deda2f79dcbea5c7651585329750a1c8ddf8449232ff`), puis
les trois variables et les tests d'épinglage mis à jour ensemble. La
validation sur la carte reste à faire (voir « État du déploiement »).

## Comment les appliquer (recette de build, hors rôle)

Côté build, sur une copie de llama.cpp au commit `ca717f3` :

```sh
git apply roles/bc250_node/files/patches/bc250-vulkan-opt-v2.patch
git apply roles/bc250_node/files/patches/fa-fix.patch
git apply roles/bc250_node/files/patches/loyal-puli-hadamard.patch
git apply roles/bc250_node/files/patches/rms-norm-wg1024.patch
```

puis compiler avec `-DGGML_VULKAN=ON` (les shaders SPIR-V sont générés par
`glslc`). Cette recette est celle appliquée par le workflow CI pour produire
`patched-ca717f3-v2` (trois premiers patches) puis `patched-ca717f3-v3`
(quatre patches, pin courant) ; `bc250_llama_version` et `bc250_llama_sha256` ne
doivent être changés qu'à partir d'un artefact réellement publié et vérifié.
La conversion Loyal-Puli (`convert_loyal_puli_to_gguf.py`) et le benchmark
sur carte restent à faire.
