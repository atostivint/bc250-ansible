# #454 — Durcissement `card-preflight.py`/`bc250-admin.py` (`restore`) + `AGENTS.md`

## 0. Synthèse

Passe **hors carte uniquement** (code, mocks SSH/HTTP, `--dry-run`/`--help`) issue de l'audit Gemini Neon du 02/01/2027 (findings F5/F6, Patch 2/3, Ticket 2) : les angles morts révélés par #372 (`/var` à 97 % au départ) et #405 (seuil 90 °C touché sans coupure) sont comblés côté orchestrateur — préflight durci, restauration atomique, journal d'audit sans secret, `AGENTS.md` versionné, `local.json` aligné Patch 2. **Aucune commande SSH vers la carte, aucun `/admin/wake`, aucun secret affiché ou journalisé, aucun défaut du rôle ni preset de production modifié.**

## 1. Fichiers touchés

Dans le worktree `bc250-ansible` (commité, branche `vibe/454-preflight-hardening`) :

| Fichier | Changement |
|---|---|
| `AGENTS.md` | **nouveau** — invariants d'exécution GPU (Patch 3 adapté, §2 ci-dessous) |
| `tests/test_orchestrator_scripts.py` | **nouveau** — 27 tests hors-ligne (revue #454 incluse) des scripts `.orchestrator` (§5) |
| `docs/bc250/issue-454-preflight-hardening.md` | **nouveau** — présent rapport |

Hors dépôt, édités à leur emplacement réel `C:\Users\elekt\Projets\BC250\.orchestrator\` (gitignored, **jamais commités**) :

| Fichier | Diff résumé |
|---|---|
| `card-preflight.py` | REMOTE étendu (`DFVAR_AVAIL` via `df -B1 /var`, `BOOTID`, `UPTIME_S`, `THERMAL_STATE`, `SESSION_STOP_PRESENT`, `nvme smart-log` borné) ; `run_ssh()` générique + `collect_ssh(host, remote=)` ; **nouveaux `parse_card_state()` et `evaluate_preflight()` purs** ; options `--min-var-gb` (défaut 25), `--expect-boot-id`, `--session-stop-path` ; résultat JSON enrichi (`var_free_gib`, `boot_id`, `uptime_s`, `thermal_state`, `session_stop`, `nvme`, `pack_only`) ; `--no-wake`, logique pack_only et codes retour 0/1/2 inchangés |
| `bc250-admin.py` | réécrit autour de fonctions testables : **`restore` atomique** (+ `--dry-run` sans clé), **`wait0` distinguant HTTP ≠ 200 de `active_requests > 0`**, **`maint_set()` + `audit_log/_redact()`** vers `maintenance-audit.jsonl`, `preflight_summary()`, `--help` ; `status`/`get` inchangés en sortie, `maint-on`/`maint-off`/`wait0` compatibles |
| `local.json` | **Patch 2 appliqué** : `execution.gpuWorkerReuse: false` ajouté, `workerReuse.maxGpuTicketsPerWorker: 1` ajouté, `updatedAt` rafraîchi ; notes[2] (préflight : `/var` ≥ 25 GiB + absence `SESSION_STOP`) et notes[3] (post-run : conformité `monitor.csv`, `boot_id`, `SESSION_STOP` ⇒ restaurer + ticket `needs-operator` sans accepter ni enchaîner) réécrites, note[4] ajoutée (jamais le même worker sur 2 campagnes GPU, zéro I/O lourde pendant une mesure) ; notes[0..1], `boards`, `delivery`, `enabled` etc. **inchangés** (vérifié par script, snapshot préalable dans le temp de session) |

## 2. `AGENTS.md` (Patch 3 adapté à l'état réel du dépôt)

Périmètre orchestrateur/worker (seul l'orchestrateur gère maintenance, `llama-swap`, `/health`, restauration ; le worker ne touche ni `/admin/wake`, ni `/var/lib/bc250/models`, ni les defaults), un seul essai GPU à la fois, jamais le même worker sur deux campagnes GPU (`maxGpuTicketsPerWorker: 1`), **harnais versionné uniquement** (`scripts/bc250_bench_guard.py` #453 mergé, `scripts/bench_candidat.py` #418, profil `agent-code` #417 — plus aucun script jetable dans `/var/tmp`), seuils #359 §6 en deux étages (étage 1 pause/throttle 88/86 ≥ 2 s ; étage 2 `SESSION_STOP` : 90 °C ×3 s, pic 93 °C, Tctl 88 °C ×2 s, Mem < 300 Mo, THROTTLE ≥ 3/5 min, reset — aucun run après `SESSION_STOP`), appariement des quants, critères GO relatifs à la baseline de la même session, modèles reasoning au sampling recommandé + greedy avec médiane/taux de complétion, `/var` ≥ 25 GiB avant téléchargement et zéro I/O lourde pendant les mesures, gate post-run obligatoire.

## 3. `card-preflight.py` — nouveaux contrôles

Le relevé distant `REMOTE` reste une seule passe SSH ; il ajoute, en fin de script : `df -B1 /var` (octets libres), `/proc/sys/kernel/random/boot_id`, `/proc/uptime`, première ligne de `/run/bc250-thermal.state`, première ligne du verrou `/var/tmp/bc250-opt-audit/SESSION_STOP` si présent (chemin substitué via `--session-stop-path`, quoté), et `nvme smart-log` filtré (`critical_warning|unsafe_shutdowns|media_errors`) sur `/dev/nvme0n1|1n1` si l'outil existe — **jamais bloquant si absent**.

- `parse_card_state()` : extraction pure de ces lignes (testée sur sortie simulée).
- `evaluate_preflight()` : reprend **à l'identique** la logique historique (MemAvailable ≥ seuil sauf `pack_only`, température ≤ seuil +5 °C en pack_only, aucun llama-server non-pack) et ajoute deux **bloquants** : `/var` libre < `--min-var-gb` (défaut 25 GiB ; valeur illisible = bloquante « fail-closed », 0 = désactivé) et **`SESSION_STOP` présent** (bloquant même en pack_only). `--expect-boot-id` rend un `boot_id` différent **ou illisible/absent** bloquant (fail-closed, comparaison post-run) ; sans l'option, `boot_id`, `uptime_s`, `thermal_state` et `nvme` sont **rapportés** dans le JSON sans bloquer.

## 4. `bc250-admin.py` — `restore`, `wait0`, audit

**`restore`** (atomique, séquentiel, arrêt au premier échec, code retour 1) :

1. `start_llama_swap` : SSH `sudo -n -u bc250-llm systemctl --user start llama-swap.service` + `is-active` (comparaison par token : `inactive` ne doit pas passer pour `active`) ;
2. `card_health_8080` : `curl http://127.0.0.1:8080/health` sur la carte jusqu'à HTTP 200 (12 essais × 5 s par défaut) ;
3. `maint_off` : `POST /admin/maintenance {enabled: false}` (uniquement si 1–2 ont réussi : la maintenance reste en place tant que le service local n'est pas prouvé vivant) ;
4. `gateway_verify` : gateway `/health` = 200 **et** `/admin/status` avec `maintenance.enabled=false` ;
5. `preflight_summary` : résumé du préflight en processus (mêmes parseurs que `card-preflight.py`) ; s'il n'est pas `ready`, `restore` rend 1 avec le motif (restauration effectuée, carte déclarée non prête).

`restore --dry-run` (et `--help`) n'appellent **ni la clé, ni SSH, ni la gateway** : ils affichent le plan.

**`wait0`** distingue désormais deux mondes : `st != 200`/réseau/corps inexploitable → erreur gateway retentée avec log (bornée à 6 polls consécutifs par défaut, puis échec `gateway_http_error: HTTP …` explicite) ; `active_requests > 0` → attente jusqu'au délai puis `timeout … active_requests=N`. L'ancien comportement (sortir dès `active_requests == 0` même sur un corps d'erreur parsé) est préservé sur le chemin nominal.

**Audit** : `maint-on`, `maint-off`, chaque étape `restore` et le résultat `wait0` écrivent une ligne JSONL dans `.orchestrator/maintenance-audit.jsonl` (`utc`, `event`, `actor` via `ORCHESTRATOR_ACTOR` ou `getuser()`, `reason`, `ttl_seconds`, `result`). La clé n'a aucun chemin vers le journal : champs explicites uniquement + `_redact()` (motifs `Bearer/token/secret/…` et jetons nus masqués (UUID 36 car., hex ≥ 32, seuil long abaissé à 32), testé avec sentinelles labellisées et nues. `status` reste sans audit (lecture seule).

## 5. Tests

`tests/test_orchestrator_scripts.py` (27 tests, revue #454 incluse) importe les scripts `.orchestrator` **par chemin** — résolution : `$BC250_ORCHESTRATOR_DIR`, sinon git-common-dir du worktree → checkout principal → projet parent, sinon chemin connu de cette machine — et se **skip proprement si les scripts sont absents** (clone nu du dépôt : la suite reste verte, les scripts hors dépôt ne peuvent pas y être testés). Cas du ticket : `var_free < 25 GiB` → ready false ✓, `SESSION_STOP` présent → ready false (même pack_only) ✓, `wait0` HTTP 500 → retry puis échec explicite / reprise ✓, `boot_id` changé ou illisible (`--expect-boot-id` fourni, fail-closed) → bloquant ✓, séquence `restore` mockée complète (start → health 200 → maint-off → verify → preflight, ordre vérifié, payload `maint-off == {"enabled": False}` asserté) et arrêts précoces (start/health KO ⇒ pas de maint-off) ✓, `maintenance-audit.jsonl` sans clé (sentinelle `SENTINEL-SECRET-KEY` absente, rédaction `Bearer …`/`token=…`, sentinelles nues UUID/hex32 masquées) ✓, `--help`/`restore --dry-run` sans récupération de clé (subprocess + `main()` mocké) ✓, pack_only historique préservé ✓, parsing `parse_card_state` (df/boot/uptime/thermal/nvme) ✓.

Deux bugs réels trouvés par ces tests et corrigés avant livraison : référence de groupe invalide dans `_redact` (second motif sans groupe), et `"active" in out` qui acceptait `inactive` (désormais comparaison par tokens).

Revue appariée #454 — 3 findings corrigés : (1) `--expect-boot-id` avec `boot_id` illisible/absent est désormais **fail-closed** (`boot_id illisible … — bloquant`) au lieu d'un `ready=true` ; (2) `_redact()` masque aussi les secrets **nus** (UUID 36 car., hex ≥ 32, seuil long abaissé de 40 à 32) en plus des formes labellisées ; (3) le test `restore` asserte le payload enregistré `{"enabled": False}` de l'appel `maint-off`. Deux tests ajoutés (`test_boot_id_illisible_bloquant_si_attendu`, `test_audit_masque_secrets_nus_uuid_hex`).

Résultats : `python -m pytest -q tests/test_orchestrator_scripts.py` → **27 passed** ; suite complète `python -m pytest -q tests` → **560 passed, 132 subtests passed** (533 existants + 27 nouveaux), aucun échec.

## 6. Limites

- **Non testé sur carte** : aucune exécution réelle de `restore`, du SSH, du curl `:8080` ou du `smart-log` ; seules des doublures ont été exercées. Première restauration réelle à faire en fenêtre opérateur, supervisée.
- `nvme smart-log` : extraction best-effort de 3 champs sur le premier device présent ; format différent ou outil absent ⇒ `nvme` vide ou partiel, jamais bloquant.
- `thermal_state`/`uptime`/`boot_id` informatifs sauf `--expect-boot-id` explicite ; le garde-fou THROTTLE ≥3/5 min reste l'affaire du harnais #453 pendant les runs.
- `restore` échoue (rc 1) si le préflight final n'est pas `ready` — y compris pour une température encore haute juste après le chargement du pack permanent (cas déjà observé, #283) : l'orchestrateur doit alors attendre et relancer le préflight, pas forcer.
- Le bornage HTTP de `wait0` (6 polls consécutifs) privilégie un échec rapide et clair sur un drain indéfini ; le délai `wait0` reste paramétrable pour le busy légitime.
- Les fichiers `.orchestrator` ne sont pas versionnés : leur durcissement ne survivra qu'avec le dossier projet ; les tests du worktree sont skippés sur un clone nu du dépôt.