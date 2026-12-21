# Correctifs Vulkan `ggml-vulkan` — MoE v2 (ticket #204)

Patches **archivés** dans le rôle, tels quels, pour le llama.cpp du chat.
Ils ne sont **copiés ni appliqués par Ansible** : aucune tâche ne référence ce
dossier. Le binaire du chat reste, à ce jour, le tarball amont précompilé
`b12977` épinglé dans `defaults/main/00_core.yml` (voir « État du déploiement »
plus bas).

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
- `ca717f3` n'est pas un tag de release : aucun tarball précompilé n'est
  publié pour ce commit, et aucun SHA256 de binaire patché n'existe encore.
  Ne pas inventer de version `b…` ni d'URL de téléchargement.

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

## État du déploiement : build/déploiement BLOQUÉ (ticket #204, lot B)

Le rôle ne construit pas llama.cpp : sur Bazzite, il n'y a ni `cmake` ni
`glslc` (voir `defaults/main/60_extensions.yml`, runtimes SenseNova / Olala /
Loyal : build hors carte dans un conteneur Fedora/podman, recette dans le
dépôt parent `docs/bc250/etat-*.md`). `tasks/inference.yml` télécharge
uniquement l'asset officiel `llama-<tag>-bin-ubuntu-vulkan-x64.tar.gz` épinglé
par SHA256. Il manque, pour automatiser :

1. un binaire `llama-server` + ses `.so` compilés depuis `ca717f3` + v2 +
   `fa-fix.patch` avec `GGML_VULKAN=ON` (cmake, ninja, compilateur C++,
   `glslc`/`shaderc`, en-têtes Vulkan, dans un conteneur Fedora) ;
2. une URL épinglée (ou un tarball déposé dans `bc250_downloads_dir`) et son
   **SHA256 réel**, une taille, et un identifiant de version accepté par les
   tests (`bc250_llama_version: "b[0-9]+"` aujourd'hui) ou un mécanisme de
   runtime dédié comme `bc250_loyal_bin` / `bc250_loyal_runtime_dir` ;
3. la validation sur la carte (apply idempotent, smoke test `llama-swap`,
   parité) — `BLOQUÉ` carte/CI.

Le nettoyage de `/var/tmp/bc250-opt-audit/` attend ce déploiement : `BLOQUÉ`
carte également.

## Comment les appliquer (recette de build, hors rôle)

Côté build, sur une copie de llama.cpp au commit `ca717f3` :

```sh
git apply roles/bc250_node/files/patches/bc250-vulkan-opt-v2.patch
git apply roles/bc250_node/files/patches/fa-fix.patch
```

puis compiler avec `-DGGML_VULKAN=ON` (les shaders SPIR-V sont générés par
`glslc`). Ne pas reporter ces patches dans `bc250_llama_sha256` ni dans
`bc250_llama_version` avant d'avoir un artefact réel.
