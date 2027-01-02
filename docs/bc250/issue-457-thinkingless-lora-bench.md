# #457 — Bench A/B adapters `thinkingless_lora` / `thinkingless_control` sur Inkling-2-Mini-UD-IQ2_XXS prod (quant égal)

## 0. Synthèse — verdict **NO-GO (session stoppée par le harnais ; effet des adapters non mesuré)**

La campagne a été **arrêtée par le harnais #453 à 00:55:13Z** (`SESSION_STOP`,
motif `throttle_escalation_x3_in_300s`, edge 89 °C / Tctl 86,2 °C) après **3 prompts
seulement** (variante A, medium, greedy), avant tout chargement des variantes B/C.
Conformément au brief (« Si SESSION_STOP apparaît : arrête tout, rapporte
partiellement, ne relance rien »), aucun run relancé ; seule la tentative
post-cooldown du garde, refusée rc=99.

| Critère GO (ticket #457) | Résultat | Verdict |
|---|---|---|
| Réduction médiane ≥ 20 % des tokens de raisonnement en high, non-régression en medium | **Non mesuré** : B et C jamais chargées ; A interrompue à 3/10 prompts du premier segment | **NON** |
| Qualité ≥ baseline A | **Non mesuré** (A partiel seulement : T1 1,0 / T2 0,0 / T3 1,0 sur les 3 prompts faits) | **NON** |
| Surcoût mémoire ≈ 0 | **Non mesuré** pour les adapters (chargement A seul : MemAvailable 3 606 332 kB après load) | **NON** |
| Zéro `SESSION_STOP`, 0 reset | **SESSION_STOP à 00:55:13Z** ; 0 reset carte (uptime continu, boot_id inchangé) | **NON** |

**Décision : NO-GO pour toute adoption en l'état.** Ce verdict ne dit rien de
l'efficacité des adapters (jamais exercés) : il constate que la fenêtre a été
terminée par l'étage 2 du harnais avant la mesure. Toute reprise suppose une
décision opérateur sur la cause du STOP (§5) et le déverrouillage manuel du
verrou — acte opérateur, non fait ici.

## 1. Autorisation et cadre

- Ticket Kanzo `at-bc250-ansible#457` (P2), issu de l'audit Gemini Neon du 02/01/2027 (F2/F4).
- Décision opérateur #359 du 31/12/2026 (GO protocole encadré) + réponse opérateur du
  02/01 « Continuer » avec throttle/pause (étage 1) et STOP dur (étage 2) — appliqués
  par le harnais #453.
- Fenêtre ouverte par l'orchestrateur : maintenance gateway `#457 bench thinkingless_lora`
  activée 00:41Z, expiration 02:41Z ; `active_requests=0` ; `llama-swap.service` arrêté ;
  au pré-vol worker (00:52Z) : edge 62 °C, Tctl 67,4 °C, MemAvailable 14 104 416 kB,
  /var 59 Go libres, aucun process llama. Le worker n'a **ni levé la maintenance,
  ni redémarré llama-swap, ni appelé `/admin/wake`**, ni modifié defaults, presets,
  config carte ou services.
- Binaire **v3** `/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3/`
  (v4 non utilisé, pour comparabilité #405). Worktree `vibe/457-thinkingless-lora`
  (base origin/main `915fad6`). Dossier carte `/var/tmp/bc250-opt-audit/issue-457/`.

## 2. Méthode (prévue, telle qu'exécutée jusqu'à l'arrêt)

- Modèle unique : `/var/lib/bc250/models/Inkling-2-Mini-UD-IQ2_XXS.gguf`
  (8 486 237 632 o, sha256 `2f953a44…`). Flags prod : `-c 131072`, `-ctk/-ctv q8_0`,
  `-ub 128` (`bc250_inkling_ubatch=128`, `00_core.yml:81` ; `bc250_inkling_ctx_checkpoints=0`
  donc omis), `--parallel 1`, `-fa on`, `-ngl 999`, `-t 6`, `--fit off`,
  `--cache-reuse 256`, `--jinja --temp 0 -s 42 --metrics --cache-ram 0`,
  `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1`, port éphémère **18086**.
- Variantes prévues : **A** nu ; **B** `--lora …/adapters/thinkingless_lora.gguf`
  (108 512 o, sha256 `4f5fe0c2…`) ; **C** `--lora …/adapters/thinkingless_control.gguf`
  (108 512 o, sha256 `f9744cc0…`). Seule A a été chargée (vérifiée `/health` 200).
- Batterie 10 prompts de #405 : T1–T5 (prompts #372/bench_loyal exacts), R1/R2/C1/J1/TL2
  (battery405 exacts), **T2/TL2 en variantes explicites parallèles du #455**
  (`T2_USER_PARALLELE` / `TL2_USER_PARALLELE`). Budgets `max_tokens` comme #405
  (T1 2400, T2 1400, T3 1400, T4 2600, T5 1200, R2 2000, C1 2600, J1 1600, TL2 1400),
  **R1 relevé à 4096**.
- Efforts : `chat_template_kwargs.reasoning_effort` `"medium"` (0.7) et `"high"` (0.9).
  Sampling prévu : (i) greedy `temp=0, seed=42` batterie complète ;
  (ii) `temp=1.0, top_p=1.0` seeds 1/2/3 sur T2/TL2/R1 (médiane par prompt).
- Comptage : tokens de `reasoning_content`/`content` via `POST /tokenize`,
  `usage.completion_tokens`, TTFT (premier delta), temps mural par requête.
- Harnais #453 : `bc250_bench_guard.py` copié sur la carte (vérifié `--help` OK sur la
  carte, défauts hwmon2/hwmon3 conformes aux relevés) ; logger 1 Hz de session
  (`session-monitor.csv`) + `run` (waitcool 62/72) autour du driver séquentiel
  `driver457.py` (groupes greedy A/B/C → temp1 A/B/C → tempfull B, serveur chargé par
  groupe, sauvegarde après chaque prompt dans `results/`, reprise sur fichiers complets
  après une pause d'étage 1). Cadence douce entre prompts dans le driver (attente
  edge ≤76/Tctl ≤83, timeout 150 s) sans valeur protectrice.
- Notation : `scripts/grade_qualitatif.py` (#455), rejouée hors carte (`python -X utf8`)
  sur le segment partiel produit.

## 3. Chronologie UTC (2027-01-02)

| Heure UTC | Événement |
|---|---|
| 00:41 | Maintenance gateway activée par l'orchestrateur (`#457 bench thinkingless_lora`, expire 02:41Z) |
| 00:52:31 | Pré-vol worker : aucun `SESSION_STOP`, adapters et GGUF présents (tailles/SHA vérifiés), edge 62 °C / Tctl 67,375 °C, MemAvailable 14 104 416 kB, /var 59 Go libres, port 18086 libre, aucun process llama |
| 00:53:29 | Scripts copiés sur la carte et vérifiés (`py_compile` OK, `bc250_bench_guard.py --help`/`run --help` OK, `--lora` présent dans `llama-server --help`) |
| 00:53:45 | Logger de session #453 démarré (`session-monitor.csv`), PID 132831 |
| 00:53:48 | Garde campagne démarré (waitcool 62/72 atteint immédiatement), driver #457 PID 132838, serveur A PID 132839 |
| 00:54:09 | Serveur A prêt (`/health` 200), load_s = 20,55 s, MemAvailable après load 3 606 332 kB |
| 00:54:09–00:55:07 | A medium greedy : T1 (30,8 s), T2 (12,2 s), T3 (12,5 s) terminés et sauvegardés. Pics edge ≥88 °C dès 00:54:40 ; PAUSE logger à 00:54:41 |
| 00:55:10 | T4 démarré (edge 70 °C au départ) ; le pré-remplissage fait bondir l'edge à 90 °C en ~2 s |
| 00:55:12 | PAUSE garde run (`edge_pause_88C_x2s`) ; enfant tué, cooldown entamé |
| 00:55:13 | **SESSION_STOP** écrit par le logger (`throttle_escalation_x3_in_300s`, edge 89 °C, Tctl 86,2 °C) ; logger arrêté |
| 00:55:29 | Tentative de relance du garde après cooldown → refus `SESSION_STOP présent rc=99` (`RESULT rc=99`) |
| 00:56:09 | État final vérifié : aucun process llama/driver/garde/logger ; uptime 3 h 51 (continu), boot_id inchangé ; edge retombé à 62 °C à vide |

## 4. Résultats partiels (variante A uniquement, medium, greedy)

3 prompts terminés sur les 128 prévus (60 greedy + 54 temp1 ciblés + 14 tempfull).
Aucune comparaison A/B/C possible ; aucun chiffre de réduction n'est calculable.

| Prompt | Wall (s) | TTFT (s) | Finish | Rais. (tok) | Contenu (tok) | usage compl. | Grade #455 |
|---|---|---|---|---|---|---|---|
| T1_hindsight | 30,8 | 6,5 | stop | 464 | 552 | 1023 | 1,0 |
| T2_tools (parallèle) | 12,2 | 8,2 | stop | 106 | 61 | 174 | 0,0 |
| T3_synthese | 12,5 | 2,2 | stop | 281 | 141 | 429 | 1,0 |

- Total partiel A medium greedy (3 prompts) : 851 tokens de raisonnement, 55,5 s murales,
  médiane raisonnement/prompt 281 tok (§ non comparable aux totaux /10 de #405).
- T2 (prompt parallèle explicite #455) : la baseline A émet les deux appels en **texte**
  XML (`<read_file …>`, `<run_command …>`) sans aucun `tool_call` structuré
  (`finish_reason=stop`, `tool_calls=[]`) → grade T2 = 0,0. Constat sur A seul ;
  sans B/C, aucun effet adapter n'est mesurable sur ce point.
- T1 : JSON strict, 4 faits, Léa ambivalente conservée → 1,0. T3 : 4 puces, FR détecté
  (12 hits FR / 1 EN) → 1,0.
- B (`thinkingless_lora`) et C (`thinkingless_control`) : **jamais chargées** —
  chargement LoRA, `/health`, log d'erreur éventuel : non vérifiés.
- Régimes high (0.9) et temp=1.0 : jamais exécutés.

## 5. Thermique / mémoire

- Logger de session : 87 lignes (00:53:45→00:55:13Z), **max edge 90,0 °C, max Tctl 86,2 °C,
  min MemAvailable 3 347 600 kB** (~3,2 Gio, très au-dessus du seuil dur 300 Mo).
  CSV du garde run : 102 lignes, max edge identique (90,0 °C), Tctl max 86,6 °C au garde
  vs 86,2 °C au logger (max global 86,6 °C).
- Échantillons edge ≥87 °C (logger, sauf mention garde) : 00:54:40 (88), 00:54:41 (88), 00:54:47 (87 en séance /
  88 au garde), 00:54:57 (89), 00:55:12 (90), 00:55:13 (89) ; puissance de pointe ~135 W,
  sclk 1690–1850 MHz. `thermal_state` : `throttled=0` sur toutes les lignes.
- Événements du harnais : 1 PAUSE logger (00:54:41, edge 88×2s), 1 PAUSE garde run
  (00:55:12, `edge_pause_88C_x2s`, enfant SIGTERM rc=-15), puis **SESSION_STOP**
  (00:55:13, `throttle_escalation_x3_in_300s`) écrit dans
  `/var/tmp/bc250-opt-audit/SESSION_STOP` ; relance refusée rc=99 à 00:55:29.
  Contenu du verrou : `2027-01-02T00:55:13Z SESSION_STOP reason=throttle_escalation_x3_in_300s
  edge_c=89.0 tctl_c=86.2 power_w=127.206 sclk_mhz=1690 memavail_kb=3443264
  thermal_state=temp_c=79 throttled=0 … boot_id=455dbd3d-…`.
- Lecture du mécanisme (à valider par l'opérateur) : l'escalade #453 compte, sur fenêtre
  glissante 300 s, les épisodes THROTTLE du garde-fou **et** les pauses d'étage 1
  (doc #453 §1.4) ; ici `throttled=0` partout, mais l'edge a franchi 88 °C à répétition
  dès le premier prompt chaud, et les deux moteurs simultanés (logger de session +
  garde du run, comme demandé par le brief) ont chacun journalisé une PAUSE sur la même
  série de capteurs. Le compteur interne du logger n'est pas journalisé au-delà du motif
  du verrou : la décomposition exacte du « x3 » n'est pas reconstructible depuis les
  sorties, mais la conjonction pics edge répétés + double moteur pause est le seul
  mécanisme compatible. Le verrou est **conservé tel quel** (déverrouillage = acte opérateur).
- Resets : **0** (uptime 3 h 51 continu à 00:56:09Z, boot_id du verrou = boot_id courant).
- Temps de chargement : A = 20,55 s (seule mesure). Surcoût mémoire LoRA : non mesuré.

## 6. Verdict

**NO-GO.** Le critère « zéro SESSION_STOP » échoue à 00:55:13Z et la mesure des adapters
n'a pas eu lieu : ni réduction de raisonnement, ni qualité relative, ni surcoût mémoire
ne sont établis. Ce verdict ne préjuge pas de l'effet des adapters.

Reprise éventuelle (décision opérateur, hors périmètre de ce ticket) : lever le
`SESSION_STOP` après revue des CSV, arbitrer l'usage simultané logger + garde run et la
cadence inter-prompts (ici 76/83 °C : franchissements dès le 1er prompt ; #405 refroidissait
à ≤68/80 °C entre prompts et n'avait connu qu'un pic isolé à 90 °C, sans compteur
d'escalade alors), puis rouvrir une fenêtre. Le driver #457 reprend sur fichiers :
les 3 résultats A déjà produits seraient réutilisés tels quels.

## 7. Limites / non vérifié

- Campagne interrompue : 3/128 runs ; B, C, efforts high, sampling temp=1.0, T2/TL2 en
  mode séquentiel, batterie temp1 complète : **non exécutés**.
- Chargement réel des adapters (`--lora` accepté par le v3, `/health` 200, erreurs de log) :
  **non vérifié** (le flag existe dans `--help`, les fichiers sont présents et leurs SHA
  correspondent à #405).
- Décomposition exacte du compteur d'escalade « x3 » : non journalisée au-delà du motif.
- Binaire v3 seul (v4 #368 non testé, conformément au brief).
- État llama-swap/maintenance non re-vérifié par API (aucun appel susceptible de réveiller
  la carte) : seuls faits établis = aucun process de test/swap en `ps`, et le worker n'y a
  pas touché. Restauration de la fenêtre : orchestrateur.

## 8. Artefacts et nettoyage

- Carte (`/var/tmp/bc250-opt-audit/issue-457/`) : `driver457.py`, `bc250_bench_guard.py`
  et `grade_qualitatif.py` (copies #453/#455), `results/` (3 JSON A medium greedy),
  `logs/` (sorties garde/logger, log serveur A, meta A), `session-monitor.csv`,
  `guard-campaign.csv`, ce rapport en `NOTES.md`. Le `SESSION_STOP` est conservé à
  `/var/tmp/bc250-opt-audit/SESSION_STOP`.
- Nettoyage fait : `__pycache__` de compilation supprimé sur la carte ; archive de
  transfert `/tmp/a457-results.tgz` supprimée après récupération. Aucun téléchargement ;
  adapters et GGUF prod intacts et conservés ; aucun autre fichier temporaire créé.
- État final carte vérifié à 00:56:09Z : aucun process llama/driver/garde/logger,
  llama-swap toujours arrêté (jamais relancé), maintenance jamais levée par le worker.