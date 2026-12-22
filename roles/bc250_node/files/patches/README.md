# Correctifs Vulkan `ggml-vulkan` — MoE v2 (ticket #204)

Patches **archivés** dans le rôle, tels quels, et **consommés par le workflow
CI de build** `.github/workflows/build-llama-patched.yml` (hors carte). Ils ne
sont **ni copiés ni appliqués par Ansible** : aucune tâche ne référence ce
dossier. Le binaire du chat est désormais la release `patched-ca717f3-v1`
construite depuis ces deux patches et épinglée dans
`defaults/main/00_core.yml` (voir « État du déploiement » plus bas).

## Fichiers archivés

| Fichier | Taille | SHA256 | Contenu |
|---|---:|---|---|
| `bc250-vulkan-opt-v2.patch` | 28 620 octets (509 lignes) | `883b0c9d5d7b3955074534bd50b5e03a2e10b6ecab7df67faa674ed97e3cdf08` | 3 fichiers : `ggml/src/ggml-vulkan/ggml-vulkan.cpp`, `…/vulkan-shaders/mul_mat_vec_moe.comp`, `…/vulkan-shaders/mul_mat_vec_moe_dot.glsl` |
| `fa-fix.patch` | 751 octets | `12c8818f133dcd690db054bcac826dcbc83264684264552575c2ded3d5429a2a` | 1 fichier : `ggml/src/ggml-vulkan/ggml-vulkan.cpp` (hunk `@@ -11121,7 +11121,7 @@`, `ggml_vk_flash_attn`) |

Ces deux condensats sont ceux des artefacts fournis pour le ticket #204
(bench du 21/12/2026) ; ils sont vérifiés octet pour octet par
`tests/test_atomic_and_pins.py` (classe `PatchVulkanMoEArchive`).

## Origine et commit de base

- **Commit amont de base : `ca717f3`** (llama.cpp), tel qu'annoncé par le
  ticket #204. Les deux patches commencent directement par `diff --git` : ils
  ne portent ni en-tête `From`/`Subject` ni commit complet, donc `ca717f3`
  n'est pas vérifiable depuis ces seuls fichiers (seule référence disponible
  hors ligne : le ticket).
- `ca717f3` n'est pas un tag de release amont de llama.cpp : le binaire
  patché est publié sous le tag propre du dépôt, `patched-ca717f3-v1`, par le
  workflow CI (voir plus bas). Le tarball amont `b12977` reste l'ancien pin
  historique, avant l'introduction des patches.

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

## État du déploiement : binaire publié, validation carte BLOQUÉE (ticket #215)

Le rôle ne construit pas llama.cpp : sur Bazzite, il n'y a ni `cmake` ni
`glslc` (voir `defaults/main/60_extensions.yml`, runtimes SenseNova / Olala /
Loyal : build hors carte dans un conteneur Fedora/podman, recette dans le
dépôt parent `docs/bc250/etat-*.md`). Le build est désormais automatisé par
le workflow CI ci-dessous : le run GitHub Actions **51163015822** (22/12/2026,
`main`) a réussi et publié la release `patched-ca717f3-v1`.

- **Asset réel** : `llama-patched-ca717f3-v1-bin-ubuntu-vulkan-x64.tar.gz`,
  **15 546 311 octets**,
  <https://github.com/atostivint/bc250-ansible/releases/download/patched-ca717f3-v1/llama-patched-ca717f3-v1-bin-ubuntu-vulkan-x64.tar.gz>
- **SHA256 réel** (contrôlé sur `SHA256SUMS.txt`) :
  `50ddd7525e66f2bff479ab3650b9f9448e8cf95f6fe87bc83594ad47359b353c`
- **Consommation par le rôle** : `defaults/main/00_core.yml` épingle
  `bc250_llama_version: "patched-ca717f3-v1"`, `bc250_llama_url` (gabarit
  piloté par `bc250_llama_version`) et `bc250_llama_sha256` ;
  `tasks/inference.yml` télécharge cette URL via `get_url` avec
  `checksum: "sha256:{{ bc250_llama_sha256 }}"`, puis déballe le tarball dans
  `bc250_llama_root` (`creates: bc250_llama_bin_dir/llama-server`). Les deux
  patches restent uniquement archivés ici : aucun n'est copié ou appliqué par
  Ansible, le workflow CI les applique hors carte.

Reste à faire côté carte — `BLOQUÉ`, rien n'a été appliqué ni mesuré ici :

1. apply via le CI/CD de `rouedad-infra` (pas d'apply manuel depuis un agent) ;
2. validation sur la BC-250 : apply idempotent, smoke test `llama-swap`,
   `test-backend-ops` et parité greedy sur les modèles MoE concernés.

Aucun gain de performance n'est annoncé pour `patched-ca717f3-v1` avant ces
mesures. Le nettoyage de `/var/tmp/bc250-opt-audit/` attend ce déploiement :
`BLOQUÉ` carte également.

## Build CI and release (ticket #215)

Un workflow reproductible, `.github/workflows/build-llama-patched.yml`, construit
le binaire patché **hors de la carte** sur un runner GitHub-hosted
`ubuntu-24.04` (Bazzite n'a ni `cmake` ni `glslc`). Il n'utilise aucun secret :
`GH_TOKEN` est alimenté par `github.token` avec `permissions: contents: write`.

- **Déclenchement** : manuel (`workflow_dispatch`), input `version` (string,
  défaut `patched-ca717f3-v1`). Cette valeur sert à la fois de **tag de release**
  et de nom du répertoire de premier niveau de l'archive.
- **Source** : `ggml-org/llama.cpp` épinglé au commit complet
  `ca717f3052fc52acb9c0849df901ced6dab34150` (`ca717f3`), puis application
  séquentielle de `bc250-vulkan-opt-v2.patch` **puis** `fa-fix.patch` via
  `git -C llama.cpp apply` ; le job échoue si l'un des deux échoue.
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

**Phase 2 (faite pour `patched-ca717f3-v1`)** : le SHA256 réel et l'URL de
l'asset ont été relevés puis renseignés dans
`roles/bc250_node/defaults/main/00_core.yml` (`bc250_llama_version`,
`bc250_llama_url`, `bc250_llama_sha256`), et `tasks/inference.yml` consomme
`bc250_llama_url` à la place de l'ancienne URL amont codée en dur. Les tests
d'épinglage (`tests/test_atomic_and_pins.py`) vérifient ces valeurs. Pour une
version ultérieure : relancer le workflow avec un nouveau `version`, relever
le SHA256 du nouvel asset, puis mettre à jour les trois variables ensemble.
La validation sur la carte reste à faire (voir « État du déploiement »).

## Comment les appliquer (recette de build, hors rôle)

Côté build, sur une copie de llama.cpp au commit `ca717f3` :

```sh
git apply roles/bc250_node/files/patches/bc250-vulkan-opt-v2.patch
git apply roles/bc250_node/files/patches/fa-fix.patch
```

puis compiler avec `-DGGML_VULKAN=ON` (les shaders SPIR-V sont générés par
`glslc`). Cette recette est celle appliquée par le workflow CI pour produire
`patched-ca717f3-v1` ; `bc250_llama_version` et `bc250_llama_sha256` ne
doivent être changés qu'à partir d'un artefact réellement publié et vérifié.
