# #368 — Rebase des patches Vulkan v4 sur llama.cpp `a08d6ab7`

Rapport de progression du **27/12/2026** (worktree `vibe/368-rebase-v4`,
base `origin/main` `d236de9` pour la phase 1 ; worktree `vibe/368-pin-v4`,
base `origin/main` `12b6660` pour la phase 2). Ticket Kanzo
at-bc250-ansible#368 (P1).

## 0. Résumé

**Fait hors carte — phase 1 (rebase)** : les quatre patches Vulkan du rôle
sont rebasés proprement sur le commit amont
`a08d6ab729313aececdd998b2c803edce9600b87` (`a08d6ab7`), le workflow
`.github/workflows/build-llama-patched.yml` cible cette ref exacte avec le
défaut `patched-a08d6ab7-v4`, le README des patches et des tests statiques
sont à jour. Les patches rebasés s'appliquent réellement dans l'ordre sur
`a08d6ab7` (`git apply --check` puis application, exit 0, offset 0).

**Fait hors carte — phase 2 (build CI et épinglage)** : le run GitHub Actions
**52114222397** (succès, 27/12/2026, sur `main` `12b6660`) a publié la
release **`patched-a08d6ab7-v4`**. Asset
`llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz`, **15 642 988
octets**, SHA256
`ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2`
(concordant entre l'asset, `SHA256SUMS.txt` et le digest API GitHub). Elle est
**épinglée dans `roles/bc250_node/defaults/main/00_core.yml`** :
`bc250_llama_version: "patched-a08d6ab7-v4"`, `bc250_llama_url` (gabarit
inchangé, qui résout l'URL exacte de l'asset) et `bc250_llama_sha256` ; les
tests d'épinglage sont mis à jour ensemble. L'ancienne release
`patched-ca717f3-v3` reste documentée comme historique.

**Pas fait (différé, carte uniquement)** : aucun déploiement ni apply carte,
aucune mesure sur la carte ; la validation de la release v4 sur la BC-250
(`test-backend-ops`, parité greedy, bench A/B v4 vs v3) reste à faire.

**Carte endormie/injoignable** : préflight `ready=false`, wake désactivé.
Aucune session SSH n'a été ouverte vers la BC-250 par ces passes, aucun
`POST /admin/wake` n'a été envoyé, aucun cycle d'alimentation n'a été fait et
la production n'a pas été modifiée. Aucune mesure n'a été faite sur carte ;
aucun gain n'est annoncé.

## 1. Contexte et ref amont

- Base de la v3 (release précédente, historique) :
  `ca717f3052fc52acb9c0849df901ced6dab34150` (`ca717f3`), release
  `patched-ca717f3-v3` (run 51963427851), qui était épinglée dans
  `00_core.yml` avant la phase 2 ; remplacée par la v4 le 27/12/2026.
- **Base de la v4 : `a08d6ab729313aececdd998b2c803edce9600b87`** (`a08d6ab7`,
  26/12/2026, `vulkan: use one subgroup reduction per token in GATED_DELTA_NET
  (#35618)`). Ref exacte pinnée dans le workflow, pas `master` : au
  27/12/2026 `master` est `3c13a6e30` (8 commits au-delà de `a08d6ab7`, dont
  `a7309679f` « vulkan: implement mmvq for iq2_xxs… » qui touche
  `ggml-vulkan.cpp`).
- Optimisations amont embarquées entre `ca717f3` et `a08d6ab7` :
  `f157f868` (#35036 `GGML_VK_SPIRV_OPT=0`), `a08d6ab7` (#35618 GATED_DELTA_NET),
  `1415ad31` (#27332 density gate `MUL_MAT_VEC_ID` non-coopmat2),
  `20ec61bb` (#35377 KV `f8_e4m3` Vulkan FA), `cbe12fce` (#35255 Inkling
  `OUT_PROD` + épilogue), `869eb962` (#34419 `get_rows` vec4 / lignes
  courtes), `50f577f4` (#35000 workgroups `mul_mat_vec` élargis Q8_0/F16/BF16
  sur RDNA3 seulement), `107750a25` (#35102 `mul_mat` petit K), `eab7ba7ff`
  (#34494 `multi_add` sans RTE fp16), plus `d6b5810cc` (#35244 correctifs
  BF16 matmul, chaînes MoE fusionnées limitées à F32) qui touche
  `ggml_vk_moe_tensors_ok`.

## 2. Rebase des quatre patches

Méthode : clone local de `ggml-org/llama.cpp` dans
`C:\Users\elekt\AppData\Local\Temp\opencode\a368-src` (fetch blobless,
sparse-checkout `ggml/src/ggml-vulkan` + `src`), checkout détaché sur
`a08d6ab7`. Les patches v3 ont d'abord été appliqués dans l'ordre (succès avec
décalages de lignes, aucun conflit), puis chaque étape a été régénérée en
diff sur `a08d6ab7` pour obtenir des en-têtes `index` et des numéros de ligne
`@@` exacts (offset 0). Le corps des hunks est identique à la v3 ; seuls les
en-têtes `index`/`@@` changent, et les trois lignes de contexte vides de
`rms-norm-wg1024.patch` sont normalisées sans espace finale (convention v3).
**Aucun hunk retiré** : vérifié sur `a08d6ab7`, aucun symbole des patches
(`ggml_vk_moe_vec_rows`, `per_weight`, `hadamard_d`, `rms_wide_block_1024`,
branche AMD de `FA_SCALAR`) n'y est déjà intégré.

| Patch (ordre) | Octets | Lignes | SHA256 | Fichiers / hunks | Blob pré → post (ggml-vulkan.cpp) |
|---|---:|---:|---|---|---|
| `bc250-vulkan-opt-v2.patch` | 28 632 | 509 | `17fe39d4d229bc623d913d79b14fbf9361552c4e7ac178f7918126774a9ce06b` | 3 fichiers, 10 hunks (+413/−12) | `3db0005f2` → `b0e690734` |
| `fa-fix.patch` | 755 | 13 | `a198d5a9b381fe6c740d6a096eb458a20602d16ba424443089d97e00ca3b2806` | 1 fichier, 1 hunk (+1/−1) | `b0e690734` → `fdc4ff8a3` |
| `loyal-puli-hadamard.patch` | 7 314 | 148 | `2378b6d10a033ac017e4583896baff18429c1dc7f1f552e1cf0ca8de28f40d05` | 5 fichiers, 11 hunks (+35/−11) | autre fichiers (`src/`) |
| `rms-norm-wg1024.patch` | 3 572 | 44 | `3e0a600964a39e9d546b0c0fe20e3c6013e5a5afbf11a9a59561a64299c5c0da` | 1 fichier, 3 hunks (+13/−5) | `fdc4ff8a3` → `db85eb892` |

Autres blobs : `mul_mat_vec_moe.comp` `8857102e1` → `92af938e4` et
`mul_mat_vec_moe_dot.glsl` `a35391f28` → `605a87655` (inchangés en amont
depuis `ca717f3`) ; `loyal-puli-hadamard.patch` : `llama-graph.cpp`
`89c84075c` → `8d78865d6`, `llama-graph.h` `dd7b20a34` → `81b7edf2d`,
`llama-model.cpp` `126434876` → `52d7ea299`, `llama-model.h`
`ec15ae71f` → `2a6fc5cb3`, `muse-glimmer.cpp` `88311adb0` → `6cadc5451`.

Interactions examinées :

- **v2 vs #27332/#35244** : v2 reste sur le chemin MoE fusionné
  (`ggml_vk_moe_vec_config`, `ggml_vk_moe_dispatch_fits`,
  `ggml_vk_moe_down_sum`, `ggml_vk_moe_gate_up`). #27332 modifie
  `ggml_vk_use_mul_mat_vec_id` / `ggml_vk_mul_mat_id` (aiguillage différent) ;
  #35244 ajoute le contrôle F32 et l'alignement des batch strides en amont de
  `ggml_vk_moe_tensors_ok`, les hunks v2 passent juste en dessous sans conflit.
  Aucun changement de sens : rows=4 pour les types listés, `nsg = 2 * ksplit`
  quand `sum_slots == 0`.
- **fa-fix** : condition toujours présente à `a08d6ab7` (ligne 11541, hunk
  décalé à 11560) ; #35377 (KV FP8) ne la touche pas.
- **rms-norm-wg1024** : boucles `rms_norm` et `rms_norm_mul_rope` toujours
  présentes (décalées à 4562, 4586) et `ggml_vk_can_fuse_rms_norm_mul_rope`
  (décalé à 18647) ; #35102 ajoute des pipelines `mul_mat_small_k` dans la même
  fonction `ggml_vk_load_shaders` sans conflit.
- **loyal-puli-hadamard** : `muse-glimmer.cpp` inchangé en amont depuis
  `ca717f3` ; les quatre fichiers `llama-graph`/`llama-model` ont évolué mais
  les contextes des hunks (`get_hdmd_input`, `set_hdmd_input`,
  `load_hparams_hadamard`, `load_tensors_hadamard`, `llama_hadamard`) sont
  intacts.

Vérification d'application sur `a08d6ab7` (clone local, hors dépôt) :

1. `git apply --check -v` puis `git apply` pour chaque patch dans l'ordre
   `v2` → `fa-fix` → `loyal-puli-hadamard` → `rms-norm-wg1024` : **exit 0
   pour les quatre**, zéro warning/décalage.
2. L'arbre final est identique (même tree hash Git
   `a3b043ce72f9f55d47b54ad2f47c8a36bfc1d48c`) à celui obtenu en appliquant
   les anciens patches v3 avec décalage sur `a08d6ab7` : le rebase ne change
   que les en-têtes, pas le contenu.
3. Statut final : 8 fichiers modifiés, `+462/−29` (identique v3 → v4).

## 3. Workflow, pin, documentation, tests

- `.github/workflows/build-llama-patched.yml` : `ref:
  a08d6ab729313aececdd998b2c803edce9600b87`, défaut
  `patched-a08d6ab7-v4`, commentaires v4, notes de release avec le SHA
  amont exact et les quatre patches (« rebasés v4, ticket #368 »), même ordre
  `git -C llama.cpp apply`. Options CMake inchangées (`GGML_VULKAN=ON`,
  `GGML_NATIVE=OFF`, RPATH `$ORIGIN`, tests ON, UI OFF ; noms vérifiés
  présents à `a08d6ab7`).
- **Phase 1 (historique) — pins v3 encore inchangés** : `00_core.yml`
  gardait alors `bc250_llama_version: "patched-ca717f3-v3"` et son SHA256
  `a2d51e71…4232ff` ; le défaut du workflow (v4) et le pin (v3) différaient
  volontairement en attendant la phase 2.
- `roles/bc250_node/files/patches/README.md` : tableau v4 (tailles, lignes,
  SHA, hunks, blobs), nouvelle base `a08d6ab7`, interactions amont,
  historique v1–v3 conservé ; mis à jour en phase 2 pour l'état « v4
  construite (run 52114222397), épinglée ».
- **Phase 2 — pin v4** : `00_core.yml` porte désormais
  `bc250_llama_version: "patched-a08d6ab7-v4"`, le gabarit `bc250_llama_url`
  inchangé et `bc250_llama_sha256:
  "ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2"` ; le
  défaut du workflow et le pin courant coïncident sur v4.
- Tests : `tests/test_atomic_and_pins.py` (tailles/SHA des 4 patches, hunks
  rms, index, pin/URL/SHA courants v4) et `tests/test_llama_build_workflow.py`
  (ref a08d6ab7, défaut v4 = pin courant, notes de release) adaptés ;
  `tests/test_rebase_v4.py` (octets/lignes/SHA/nb fichiers-hunks/ajouts-
  retraits, en-têtes `@@`, blobs `index`, chaîne v2→fa-fix→rms, ordre
  workflow, cohérence pin v4/URL/SHA, README + présent rapport) ;
  `tests/test_inference_and_presets.py` (assertions de pin courant v4).

## 4. Ce qui reste à faire (différé)

### Phase 2 — build CI v4, hors carte (FAITE le 27/12/2026)

1. Le workflow `.github/workflows/build-llama-patched.yml` a été dispatché
   avec son défaut `patched-a08d6ab7-v4` ; le run **52114222397** est sorti
   en **succès** sur `main` `12b6660` (27/12/2026) et a publié la release
   `patched-a08d6ab7-v4`.
2. Asset publié : `llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz`,
   **15 642 988 octets**, SHA256
   `ce6c009e5c6f74ca23785aa88804a8db32f99f1f86841775320aaf40d857f2d2`
   (concordant entre l'asset téléchargé, `SHA256SUMS.txt` et le digest API
   GitHub). URL :
   `https://github.com/atostivint/bc250-ansible/releases/download/patched-a08d6ab7-v4/llama-patched-a08d6ab7-v4-bin-ubuntu-vulkan-x64.tar.gz`.
3. `roles/bc250_node/defaults/main/00_core.yml` épingle
   `bc250_llama_version: "patched-a08d6ab7-v4"`, `bc250_llama_url` (gabarit
   inchangé, qui résout l'URL exacte ci-dessus) et `bc250_llama_sha256` ;
   les assertions d'épinglage (`test_atomic_and_pins.py`,
   `test_inference_and_presets.py`, `test_llama_build_workflow.py`,
   `test_rebase_v4.py`) sont mises à jour ensemble, avec l'historique v3
   conservé. Rien n'est déployé sur la carte par cette passe.

### Mesures carte (différées — carte endormie/injoignable)

La carte était endormie/injoignable (préflight `ready=false`, wake
désactivé). **Aucune mesure** n'a été faite ; rien n'a été appliqué ni
redémarré. Quand elle sera réveillée par trafic réel (ou par l'opérateur) :

1. déployer la release v4 via le CI/CD de `rouedad-infra` (jamais d'apply
   manuel depuis un agent), vérifier l'apply idempotent et le smoke test
   `llama-swap` ;
2. **tests backend/parité** : `test-backend-ops` (dont `MUL_MAT_ID`,
   `FLASH_ATTN_EXT`, `RMS_NORM`) et **parité greedy** bit-à-bit vs v3 sur les
   modèles MoE concernés (Qwen3.6, LFM2.5, GLM-4.7-Flash, Muse-Glimmer-1.5,
   gemma-4-26B-A4B, etc.) ;
3. **bench A/B** v4 vs v3 (protocole §2/3 du ticket) : `llama-bench` pp/tg
   sur les modèles cibles, avec répétitions et σ_diff ; comparer aussi aux
   mesures v3 existantes ;
4. **micro-tests A/B** :
   - `GGML_VK_SPIRV_OPT=0` : vérifier le gain de compilation des shaders
     annoncé (−75–80 %) et l'absence d'impact runtime ;
   - KV `f8_e4m3` en Flash Attention Vulkan (#35377) : qualité/parité et
     débit prefill/decode ;
   - workgroups élargis `mul_mat_vec` Q8_0/F16/BF16 (#35000) : l'amont ne
     les active que sur **RDNA3** ; mesurer un éventuel A/B sur **RDNA1**
     (gfx1013) avant toute activation ;
   - `GGML_VK_DISABLE_GRAPH_REPLAY` : A/B sur les modèles MoE / le prefill
     pour vérifier si le replay de graphe aide ou nuit sur RDNA1 ;
5. conserver la conversion Loyal-Puli-30B Q2_K Hadamard + benchmark à faire
   (aucun gain annoncé) ;
6. documenter les résultats dans un rapport `docs/bc250/` et n'annoncer un
   gain qu'à partir des mesures réelles.

## 5. Limites de ces passes

- **Aucun build local** : poste Windows sans `glslc` ni SDK Vulkan (seul
  `cmake` est présent) ; la compilation est faite par la CI (run 52114222397)
  et les tests runtime restent à faire sur la carte.
- **Aucune mesure carte, aucun déploiement carte** : carte
  endormie/injoignable ; aucune session SSH, aucun `POST /admin/wake`, aucun
  cycle alimentation. La release v4 est construite et épinglée dans le rôle
  hors carte, mais n'est ni appliquée ni mesurée sur la BC-250.
- **Aucun push, merge ou changement de production** : commits locaux dans les
  worktrees `vibe/368-rebase-v4` (phase 1) puis `vibe/368-pin-v4` (phase 2)
  uniquement ; le pin courant est v4, l'historique v3 est conservé.
- Les validations hors carte sont reproductibles : `git apply --check` +
  application réelle sur `a08d6ab7`, arbre identique aux patches v3, gates
  `python -m unittest discover -s tests`, `ruff check tests` (passe ;
  l'ensemble du dépôt garde 2 erreurs préexistantes hors diff,
  `RUF046 convert_loyal_puli_to_gguf.py:70` et
  `SIM115 selfforge_lora_build.py:204`), YAML safe_load,
  `git diff --check` et EOL LF.
