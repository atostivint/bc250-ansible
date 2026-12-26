# #225 - Expérimentation MUL_MAT_VEC denses (q4_K, q5_K, q6_K, iq4_XS) sur BC-250 gfx1013

Campagne du **26/12/2026** (16:27-16:42 UTC) sur la carte BC-250 (RADV GFX1013, gfx1013/RDNA1, UMA 512 ~15,19 GiB, noyau `7.2.15-ogc1.1.fc45.x86_64`), source `/var/tmp/bc250-opt-audit/llama.cpp` (HEAD `bc9c073`, build Release `/var/tmp/bc250-opt-audit/build-patched`). **Verdict : NO-GO.** Aucun gain net n'est mesuré ; deux des trois pistes régressent ou restent dans le bruit, la troisième (rm_kq=4/rm_iq=8) n'a pas pu être mesurée. Aucun patch n'est archivé dans `roles/`, aucun changement de rôle.

## Protocole

- Passerelle en maintenance (`POST /admin/maintenance`, `enabled=true`, raison `#225 kernels`, TTL 7200 s) ; `active_requests` attendu à 0 (atteint à 16:34:20 UTC après fin des deux requêtes Hindsight en vol).
- `llama-swap.service` (utilisateur `bc250-llm`) arrêté temporairement ; un seul travail GPU à la fois ; aucun `POST /admin/wake`, aucun cycle d'alimentation.
- Modèle : `/var/lib/bc250/models/Qwen3.6-35B-A3B-UD-IQ2_XXS.gguf` (10,01 GiB). Commande de référence :
  `llama-bench -m … -p 0 -n 128 -r 5 -ngl 999 -fa 1 -ctk q8_0 -ctv q4_0` (tg128).
- Profilage noyau : `GGML_VK_PERF_LOGGER=1 llama-bench … -r 1` (les durées par noyau sont dans `*.err`, un bloc « Vulkan Timings » par pas de décodage ; 129 blocs).
- Rebuild incrémental entre variantes : `ninja -j 8 ggml-vulkan` (~7 s, log `build-*.log`).
- Logs bruts, patches de travail et parseur : `/var/tmp/bench-kernels-225/` (carte). **Aucune valeur n'est extrapolée.**

## Résultats llama-bench (tg128, r=5)

| Variante | Contenu | t/s | Δ vs v0 | Log |
|---|---|---:|---:|---|
| **v0** | baseline `bc9c073`, arbre propre | **106,95 ± 0,47** | — | `v0-base-tg128-plain.log` |
| **v1** | hoist du vecteur B hors boucle lignes dans `mul_mat_vec_q4_k/q5_k/q6_k/iq4_xs.comp` | 106,00 ± 4,54 | -0,9 % (dans le bruit) | `v1-hoist-tg128-plain.log` |
| **v2** | `mul_mat_vec_q6_k.comp` : suppression de `sccache` shared + barrières, lecture directe des 4 scales (sur arbre propre) | 106,72 ± 1,96 | -0,2 % (bruit) | `v2q6-tg128-plain.log` |
| **v3** | hôte `ggml-vulkan.cpp` : `rm_kq=4` (donc `rm_iq=8`) pour AMD RDNA1/RDNA2 | **non mesurée** | — | patch `v3-host-rmkq4.patch` ; build interrompu (`build-v3.log` s'arrête à `[8/14]`), redémarrage orchestrateur |

Pour mémoire, la baseline historique du 25/12 (`base-qwen-tg128-plain.log`, build `9f977e0`, avant revert FA) valait 105,98 ± 2,82 t/s ; la mesure contemporaine v0 ci-dessus (même source de base `bc9c073`, même répertoire de build ; `ggml-vulkan` reconstruit incrémentalement entre les variantes) est la référence utilisée.

## Profilage par noyau (GGML_VK_PERF_LOGGER=1, -r 1)

Sous logger en `-r 1`, débit global : v0 **71,58** t/s, v1 **72,38** t/s, v2 **71,79** t/s ; `Total time` par pas : v0 9801,72 µs, v1 9824,64 µs, v2q6 9895,12 µs. Ce sont deux métriques distinctes (débit bout-en-bout vs somme des durées noyau GPU) et elles divergent de signe pour v1 (débit +1,1 % mais `Total time` +0,2 %) : aucune conclusion n'en est tirée, le juge est le tableau par noyau ci-dessous.

Durée moyenne par pas de décodage (µs, 129 blocs), comparaison v0 → variante :

| Noyau / ligne du profil | v0 | v1 (hoist B) | Δ v1 | v2 (q6 direct) | Δ v2 |
|---|---:|---:|---:|---:|---:|
| `MUL_MAT_VEC q4_K m=248320 n=1 k=2048` (lm_head) | 897,6 | 863,9 | -3,7 % | 886,1 | -1,3 % |
| `MUL_MAT_VEC q5_K m=512 n=1 k=2048` | 121,2 | 121,0 | -0,1 % | 120,0 | -1,0 % |
| `MOE_GATE_UP MUL_MAT_VEC q5_K m=512 n=1 k=2048` | 380,3 | 372,4 | -2,1 % | 374,9 | -1,4 % |
| `MUL_MAT+ADD MUL_MAT_VEC q5_K m=2048 n=1 k=4096` | 228,0 | 227,2 | -0,3 % | 224,5 | -1,5 % |
| `MUL_MAT+RESHAPE+[CONCAT] MUL_MAT_VEC q5_K m=8192 n=1 k=2048` | 1168,9 | 1148,4 | -1,8 % | 1160,8 | -0,7 % |
| `MUL_MAT+VIEW+SILU MUL_MAT_VEC q5_K m=4096 n=1 k=2048` | 753,2 | 743,1 | -1,3 % | 749,0 | -0,6 % |
| `MUL_MAT+[SIGMOID;x] MUL_MAT_VEC q5_K m=8192 n=1 k=2048` | 384,2 | 379,4 | -1,3 % | 380,3 | -1,0 % |
| `MUL_MAT_VEC q6_K m=2048 n=1 k=512` | 243,0 | 253,0 | **+4,1 %** | 245,6 | **+1,1 %** |
| `MUL_MAT+ADD MUL_MAT_VEC q6_K m=2048 n=1 k=4096` | 720,4 | 721,9 | +0,2 % | 771,2 | **+7,1 %** |
| Témoins f32 (hors cible : `MUL_MAT+RESHAPE+SIGMOID f32 m=32`, `MUL_MAT_VEC f32 m=64 n=8`) | — | — | -1,2 à -1,9 % | — | -1,2 % |

Lecture (la dérive de fréquence/thermique entre runs se lit sur les témoins f32 : -1,2 à -1,9 % de durée pour v1, -1,2 % pour v2 ; elle est comptée **une seule fois** en ajoutant ~1,2 à 1,9 pt aux deltas bruts) : pour **v1**, les six lignes q5_K (brut -0,1 à -2,1 %, moyenne -1,15 %) donnent un corrigé de **-0,6 à +1,4 % (moyenne +0,3 %)** → neutre à légèrement plus lent, pas de gain ; seule la ligne q4_K lm_head garde **≈ -2,2 %** (brut -3,7 %) ; q6_K est **dégradé** de **≈ +5,6 %** sur k=512 (brut +4,1 %) et **≈ +1,7 %** sur k=4096 (brut +0,2 %) → soit +1,7 à +5,6 % corrigé, dégradation nette malgré le débit global dans le bruit. **v2 dégrade nettement q6_K** (≈ +2,3 % corrigé sur k=512, ≈ +8,3 % sur k=4096 ; reste neutre sur q4_K/q5_K) malgré la suppression d'une barrière : les quatre lectures directes de scales par thread coûtent plus que le cache partagé. La cible `iq4_xs` n'apparaît pas dans le profil Qwen3.6 (aucune ligne `iq4_xs` dans les logs) et n'a donc pas été évaluée sur GLM/Muse.

Patches de travail (conservés sur la carte uniquement, **non archivés** dans le rôle) :

| Patch | Lignes | SHA256 |
|---|---:|---|
| `v1-hoist.patch` | 224 | `5f4079f163853576165c9d5ebe0fae010663adbdc3ab07041d5c59df90a30ed2` |
| `v2q6-direct-scales.patch` | 74 | `eee7d47c11ecc84e9d5b084b72acc6975bddd41a6a8fb8496e3144d5b6042c38` |
| `v3-host-rmkq4.patch` | 15 | `a5b31e1dd2c8e80c8182b1a6a5e6ad7000d87e3ccc3facf822960919c259cb0f` |

## Non effectué / limites

- **`test-backend-ops test -o MUL_MAT` non exécuté** pour aucune variante : aucune variante ne montrant de gain net, la porte de validation n'a pas été franchie et la carte a été rendue au service.
- **Parité greedy 32 tokens non rejouée** pour v1/v2/v3. Les seuls artefacts de parité présents sont ceux du 25/12 (`parity-base-*`), avec baseline GLM-4.7-Flash en échec (`model does not support different K (q8_0) and V (q4_0) cache types`, flags à corriger) : aucune comparaison bit-à-bit exploitable n'est revendiquée.
- **v3 (rm_kq=4 / rm_iq=8) non compilée jusqu'au bout ni mesurée** : le build a été interrompu par le redémarrage de session ; l'orchestrateur a ensuite relancé `llama-swap` et demandé l'arrêt des mesures GPU. Aucune conclusion sur cette piste.
- Une seule passe `-r 5` par variante (variance jusqu'à ±4,5 t/s sur v1, dérive inter-runs ~1-2 % sur les témoins), un seul modèle (Qwen3.6-35B-A3B IQ2_XXS) ; Muse-Glimmer-1.5 et GLM-4.7-Flash non benchmarkés.
- **Thermique** : 86 °C à l'ouverture de session (Hindsight/Nemotron actifs avant maintenance), puis **59-71 °C** pendant les essais (max 71 °C après le run perf v1 ; 59 °C après v1 plain), très en dessous des seuils 85/88 °C ; après relance du service et retour de Hindsight, le garde thermique `/run/bc250-thermal.state` indiquait `temp_c=83 throttled=0` à 16:41:21 UTC (relevé hwmon isolé 79 °C) — hors période de mesure.
- Arrêt/redémarrage de la carte : `llama-swap.service` a été arrêté par le worker (16:34 UTC) puis redémarré par l'orchestrateur ; maintenance levée par le worker vers 16:41 UTC (`enabled=false`, `keep_awake=false`). État final vérifié : passerelle `/health` 200 `{"status":"ok","backend":"ready"}`, `/admin/status` `state=ready`, `maintenance.enabled=false`, `llama-swap.service` `active`, `llama-server` Nemotron en service, `http://127.0.0.1:8080/health` 200. Source `/var/tmp/bc250-opt-audit/llama.cpp` restaurée propre (`git status` vide) et build scratch reconstruit sur l'arbre propre.

## Recommandation

**NO-GO** pour l'archivage d'un patch kernels denses à ce stade. Ne pas poursuivre le hoist B ni les scales directes q6_K en l'état. Si la piste est reprise : mesurer d'abord `rm_kq=4`/`rm_iq=8` et un workgroup 128 sur un profil GLM/Muse (pour couvrir `iq4_xs`), avec répétitions alternées v0/variante et témoins de fréquence, puis seulement passer `test-backend-ops` et la parité greedy.
