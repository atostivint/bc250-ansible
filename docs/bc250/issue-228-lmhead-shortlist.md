# #228 - Élagage dynamique du `lm_head` (shortlist top-K + gate + fallback) sur Qwen3.6-35B-A3B

Campagne du **27/12/2026** sur la carte BC-250 (UMA 512, RADV GFX1013), source
`/var/tmp/bench-lmhead-228/llama.cpp` (worktree détaché sur `bc9c073`, soit `ca717f3` +
patchs MoE + revert FA), binaire construit sur place (`/var/tmp/bench-lmhead-228/build`,
Vulkan, Release, `llama-bench`, `llama-completion`, `llama-perplexity`, `llama-tokenize` ;
`llama-app` non construit : `LLAMA_BUILD_SERVER=OFF` le prive de `server-service.h`).
Modèle : `/var/lib/bc250/models/Qwen3.6-35B-A3B-UD-IQ2_XXS.gguf` (10,01 GiB).
**Verdict : NO-GO pour ce prototype** (aucun gain net mesuré, taux de fallback réel
rédhibitoire au seuil de marge sûr, parité greedy non tenue au seuil permissif).
Aucun patch archivé dans `roles/`, aucun changement de rôle.

## 1. Prototype implémenté (bac uniquement)

Cinq fichiers modifiés dans le worktree carte (conservés dans le bac, non commités) :

- `src/llama-model.h` / `src/llama-model.cpp` : `load_output_shortlist()`, appelé en fin de
  `llama_model_base::load_tensors()` après `load_tensors_hadamard()`. Activé par
  `BC250_LMHEAD_SHORTLIST=<fichier d'IDs int32>` et `BC250_LMHEAD_GATE=<marge>` (défaut 1.0).
  Vérifie `output` non nul, type `GGML_TYPE_Q4_K`, buffer backend, `ne[0]==n_embd`,
  `ne[1]==n_vocab`, IDs valides uniques ; lit `output.weight` (286,06 Mo) sur l'hôte,
  copie les K lignes brutes dans un tenseur 2D `output_short` alloué sur le même
  `buft` que `output` (`ggml_backend_alloc_ctx_tensors_from_buft`), libère le buffer
  hôte temporaire ; nettoyage dans `~llama_model()`.
- `src/models/qwen35moe.cpp` : si `model.output_short` existe, sans LoRA
  (`loras->empty()`) ni repli Hadamard, le LM head fait `ggml_mul_mat(ctx0,
  model.output_short, cur)` ; sinon `build_lora_mm(model.output, cur)` inchangé.
  Chemin MTP/d2t non touché.
- `src/llama-context.h` / `src/llama-context.cpp` : dans `decode()`, branche
  `short_active` (shortlist présent, pas de LoRA, pas de Hadamard, samplers backend
  refusés dans `set_sampler`). Sync `ggml_backend_sched_synchronize`, lecture synchrone
  des `K×n_outputs` logits courts, gate hôte top1/top2/marge par ligne :
  - toutes les lignes passent → `fill(-INFINITY)` du buffer logits plein (`n_vocab`)
    puis scatter `out[ids[j]] = row[j]` ;
  - au moins une ligne échoue → fallback : mini-graphe `ggml_mul_mat(gctx,
    model.output, t_h)` où `t_h` est une **copie feuille** de `res->get_embd()`
    (l'état caché est produit par le graphe principal ; le référencer directement
    faisait parcourir tout le graphe transformeur et débordait le graphe de 2048
    nœuds : `GGML_ASSERT(cgraph->n_nodes < cgraph->size)`, premier smoke rc=134),
    allocation `ggml_backend_alloc_ctx_tensors_from_buft`, exécution
    `ggml_backend_graph_compute(backend_res, gf_fb)`, lecture du résultat et `memcpy`
    dans les logits.
  - `~llama_context()` journalise `#228 lm_head shortlist stats: outputs=… pass=…
    fallback=… (%)`.
- Limites de conception connues : sync hôte par token (le baseline est asynchrone),
  tokens hors shortlist inaccessibles (`-INF`) quand le gate passe, pénalités /
  `logit_bias` / grammaire non prises en compte, LoRA/Hadamard désactivent le
  shortlist, chemin `encode()` non couvert.

## 2. Shortlist et couverture réelle

Corpus local hétérogène FR/EN/code (docs, tests, rôles Ansible, skills, bc250-gateway ;
240 fichiers, 2,18 Mo, secrets exclus), tokenisé avec `llama-tokenize --ids --no-bos`
du modèle. Held-out : `docs/bc250/issue-285/286/287` (hors corpus d'entraînement).

| Mesure | Valeur |
|---|---:|
| Tokens d'entraînement | 683 245 |
| Tokens distincts (unique) | **20 329** |
| Tokens held-out | 31 763 |
| K demandé | 32 768 / 49 152 / 65 536 |
| **K réel** (`shortlist_65536.bin`) | **20 329** (22,33 Mo Q4_K ; fichier `shortlist_65536.bin` = 81 316 o = 20 329 IDs int32, sans en-tête) |
| Couverture held-out (tokens) | **98,366 %** |
| Couverture held-out (distincts) | 90,797 % |

Le corpus n'est pas assez riche pour atteindre 48k–64k tokens distincts : la shortlist
testée est K=20 329, pas le K=48k–64k visé par la recherche. La couverture held-out
réelle (98,37 %) est en dessous des 99,35–99,54 % de la recherche à 32k.

## 3. Mesures GPU (llama-bench, tg128, r=3, un seul processus)

Commande : `llama-bench -m <gguf> -p 0 -n 128 -r 3 -ngl 999 -fa 1 -ctk q8_0 -ctv q4_0`.
Environnement maintenu drainé (`active_requests=0`), `llama-swap` arrêté pour la charge,
GTT retombé à 13 185 024 B, `MemAvailable` ~13,9 Gio, edge 61–71 °C / Tctl 64–75 °C.

| Config | tg128 (t/s) | Δ vs baseline | Stats gate (outputs / pass / fallback) |
|---|---:|---:|---|
| Baseline (sans env) | **107,85 ± 0,64** | — | — |
| Shortlist K=20 329, marge ≥ 1,5 | **91,55 ± 3,90** | **-15,1 %** | 385 / 15 / 370 → **96,10 % fallback** |
| Shortlist K=20 329, marge ≥ 0,05 | **108,14 ± 5,86** | **+0,27 %** (dans le bruit) | 385 / 365 / 20 → **5,19 % fallback** |

Lecture : au seuil de marge sûr (1,5), le fallback se déclenche presque toujours et le
surcoût (sync + gate + recopie hôte + graphe complet) fait perdre 15 %. Au seuil
permissif (0,05), le fallback retombe à 5,19 % mais le gain net est nul (+0,27 %, très
inférieur au seuil de +4 %) : le coût hôte par token et la perte d'asynchronisme
absorbent l'économie du `lm_head` (22,33 Mo au lieu de 286,06 Mo par token).

**Parité greedy 32 tokens** (prompt « Explique en trois phrases pourquoi le ciel est
bleu. », `--temp 0 -no-cnv -n 32`, gate 0,05) : sorties **non identiques** — préfixe
commun de 54 caractères, soit le prompt (52 caractères) suivi des deux premiers
caractères générés `\n\n` ; divergence au premier token de contenu (après `\n\n`
commun) (baseline : `<think>...`, shortlist : « Le rayonnement du jour… »),
longueurs 192 vs 176 caractères. La parité ≥99,5 % n'est donc pas tenue au seuil
permissif. (Parité au seuil 1,5 non mesurée : 96 % de fallback la rendrait proche du
baseline, mais avec le débit -15 % ci-dessus.)

**Smoke** : premier essai shortlist rc=134 (`GGML_ASSERT(cgraph->n_nodes <
cgraph->size)`, cf. §1) ; après correction par copie feuille de `t_embd`, smoke
`llama-completion -n 8 --temp 0` rc=0, sortie identique au baseline sur les premiers
tokens observés.

**PPL/KL** : non mesurés. En évaluation teacher-forced (`llama-perplexity`), un token
cible hors shortlist reçoit un logit `-INF` quand le gate passe → probabilité nulle,
PPL infinie ; il faudrait un harnais dédié (KL sur positions où le gate passe, ou
forçage fallback). Les critères de gain et de fallback étant déjà échoués, cet effort
n'a pas été engagé.

## 4. Verdict

**NO-GO pour ce prototype.**

| Critère | Seuil | Mesuré | Statut |
|---|---|---:|---|
| Gain net tg128 | ≥ +4 % | -15,1 % (marge 1,5) ; +0,27 % (marge 0,05) | **Échec** |
| Taux de fallback réel | ≤ 21,6–28,2 % (selon K) | 96,10 % (marge 1,5) ; 5,19 % (marge 0,05) | **Échec** au seuil sûr |
| Parité greedy | ≥ 99,5 % | divergence au premier token de contenu, après `\n\n` commun (marge 0,05) | **Échec** |

Le gain maximal théorique du `lm_head` (~7,4 % du décodage d'après la recherche) ne se
matérialise pas : la synchronisation hôte imposée par le gate, le scatter plein
vocabulaire et la perte du pipeline asynchrone coûtent autant ou plus que l'économie.
S'ajoute un corpus insuffisant pour K=48k–64k (K réel 20 329, couverture 98,37 %).
Piste non explorée : gate in-graph sans sync (par ex. `ggml_set_rows` déjà utilisé par
le chemin MTP d2t) avec shortlist entraînée sur un corpus large ; à rouvrir seulement
avec une shortlist ≥48k couvrant ≥99,5 % et un design sans aller-retour hôte par token.

## 5. Restauration carte

`llama-swap.service` redémarré (`start_rc=0`), `llama-server` Nemotron actif,
`http://127.0.0.1:8080/health` 200 ; `POST /admin/maintenance {"enabled":false}` 200 ;
`/admin/status` : `state=ready`, `maintenance.enabled=false`, `keep_awake=false` ;
gateway `/health` 200 `{"status":"ok","backend":"ready"}` ; préflight
`card-preflight.py --no-wake --max-temp-c 85` exit 0, `reasons: []` (après rechargement
du pack : temp 84,4 °C, GTT 5,41 GiB) ; clé admin temporaire supprimée. Aucun POST
`/admin/wake`, aucun cycle d'alimentation. Logs bruts et patch de travail :
`/var/tmp/bench-lmhead-228/` sur la carte.
