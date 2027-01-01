# #453 — Harnais de sécurité GPU versionné `bc250-bench-guard` (logger 1 Hz + throttle/pause + SESSION_STOP)

## 0. Synthèse

`scripts/bc250_bench_guard.py` (stdlib Python uniquement) remplace les scripts jetables `/var/tmp/bc250-opt-audit/{monitor,waitcool,run_cmd}.sh` de la nuit du 01→02/01/2027 (audit Gemini Neon, findings F1/F5) par un garde versionné qui applique *mécaniquement* les seuils #359 §6.3, en deux étages :

- **étage 1 — throttle/pause** (ajout opérateur du 02/01) : `edge ≥ 88 °C` ≥ 2 s ou `Tctl ≥ 86 °C` ≥ 2 s → le run en cours est suspendu (SIGTERM puis SIGKILL du processus de test), la pause est journalisée, et le même run est **relancé automatiquement** après refroidissement (`edge ≤ 72 °C`, `Tctl ≤ 80 °C`). Pas de `SESSION_STOP`.
- **étage 2 — STOP dur de session** : franchissement des seuils durs §6.3 → **écriture atomique de `SESSION_STOP`** (motif + horodatage UTC), SIGTERM puis SIGKILL (+5 s) du groupe de processus de test, et refus de tout run ultérieur (code 99) sans validation opérateur.

Le harnais est entièrement testable hors carte (capteurs simulés, enfant factice `python -c`, horloge injectable). **Aucun accès à la carte, aucun lancement GPU, aucune modification de production n'a eu lieu pour cette passe** : code + tests unitaires uniquement.

## 1. Conception

### 1.1 Logger 1 Hz

Statut capteurs lu depuis des chemins configurables (`--edge-temp`, `--tctl-temp`, `--power`, `--sclk`, `--meminfo`, `--thermal-state`, `--boot-id`). Défauts carte :

| Colonne CSV | Source par défaut | Normalisation |
|---|---|---|
| `utc` | horloge système | ISO-8601 UTC suffixée `Z` |
| `edge_c` | `/sys/class/hwmon/hwmon2/temp1_input` | millidegrés / 1000 |
| `tctl_c` | `/sys/class/hwmon/hwmon3/temp1_input` | millidegrés / 1000 |
| `power_w` | `/sys/class/hwmon/hwmon2/power1_average` | µW / 1 000 000 → W (corrige le bug µW brut des `monitor.sh` #372/#405) |
| `sclk_mhz` | `/sys/class/drm/card*/device/pp_dpm_sclk` | nombre devant `MHz`/`Mhz`, index DPM (`0:`) ignoré, ligne marquée `*` préférée (corrige le bug `11850` concaténé) |
| `memavail_kb` | `/proc/meminfo` (`MemAvailable`) | kB entier |
| `thermal_state` | `/run/bc250-thermal.state` | texte brut (vide si illisible) |

Le CSV est ouvert en début de session, et chaque ligne est suivie d'un `flush` + `fsync` (« sync » par ligne) pour survivre à un reset carte. Un capteur illisible donne un champ vide et ne fait pas échouer la boucle ; pour les compteurs d'hystérésis, une valeur absente remet le compteur de ce capteur à zéro (pas de preuve de surchauffe sans mesure).

### 1.2 Étage 1 — throttle/pause (pas de SESSION_STOP)

- Déclenchement : `edge ≥ 88 °C` pendant ≥ 2 échantillons consécutifs, ou `Tctl ≥ 86 °C` pendant ≥ 2 échantillons (1 échantillon = 1 s au rythme nominal 1 Hz).
- Action : SIGTERM du groupe de processus de test, SIGKILL après `kill_grace_s` (défaut 5 s) s'il n'est pas sorti ; la pause est journalisée (`PAUSE <utc> <motif> attempt=… edge=… tctl=… pauses_total=…`) et comptabilisée.
- Reprise : attente `edge ≤ 72 °C` et `Tctl ≤ 80 °C` (configurables, `--waitcool-edge/--waitcool-tctl` ne concernent que le waitcool initial), puis **relance automatique du même run**. Budget : `max_restarts` (défaut **2**) et budget temps total optionnel (`--total-timeout-s`) ; épuisement → run marqué interrompu, code retour 96, *sans* `SESSION_STOP` (sauf escalade §1.4 déjà déclenchée).
- Pendant le refroidissement, seuls les seuils durs sont évalués (§1.3) : un nouveau pic ≥ 93 °C y resterait un arrêt de session.

### 1.3 Étage 2 — STOP dur (`SESSION_STOP`)

Premier franchissement venu (hystérésis en échantillons consécutifs au 1 Hz nominal) :

| Condition | Seuil |
|---|---|
| `edge` soutenu | ≥ 90 °C × **3 s consécutives** |
| `edge` pic dur | ≥ 93 °C (1 échantillon) |
| `Tctl` soutenu | ≥ 88 °C × **2 s consécutives** |
| Mémoire | `MemAvailable < 300 Mo` (307 200 kB, `--mem-min-mib` configurable) |
| THROTTLE garde-fou | ≥ 3 en 5 min (paramétrable, voir §1.4) |
| Reset carte | `boot_id` changé depuis le premier échantillon |

Actions : écriture **atomique** de `SESSION_STOP` (fichier temporaire dans le même répertoire + `fsync` + `os.replace` + fsync du répertoire quand possible ; un premier verrou n'est jamais écrasé) avec motif et horodatage UTC, SIGTERM du groupe de test puis SIGKILL après ~5 s, abort définitif du run (code retour dédié 98 en mode `run`). Défaut de chemin : `/var/tmp/bc250-opt-audit/SESSION_STOP` (`--session-stop`, indispensablement redirigeable vers un bac temporaire pour les tests).

### 1.4 Priorité des bandes et escalade THROTTLE

Les bandes se recouvrent (`edge ≥ 88` inclut `edge ≥ 90`) ; la règle implémentée, nécessaire pour que les deux étages coexistent le long d'une même séquence 90 °C ×3 s, est :

- un échantillon dans la **bande STOP** (`edge ≥ 90` / `Tctl ≥ 88`) alimente le compteur STOP et ne déclenche pas la pause ;
- si le compteur de pause était déjà ≥ 2 et que l'échantillon retombe dans la **bande pause** (edge 88–89 / Tctl 86–87), la pause se déclenche alors ;
- un pic isolé à 90 °C (1 s) puis retombée ne coupe donc rien (test a), 88–89 °C ×2 s met en pause (test b), 90 °C ×3 s coupe la session (test c).

Le compteur THROTTLE (≥ 3 en 5 min → étage 2) est alimenté, dans une même fenêtre glissante paramétrable, par les **épisodes** THROTTLE du garde-fou thermique (fronts montants de `thermal_state`, pas chaque échantillon) et par chaque pause d'étage 1 : trois pauses rapprochées qui ne suffisent pas à réguler escaladent en arrêt de session plutôt qu'en quatrième relance.

### 1.5 Mode `run` : waitcool, timeout, collecte

- **Refus immédiat si `SESSION_STOP` existe** : code retour distinct **99**, aucun enfant lancé, aucun échantillon lu.
- **Waitcool avant le run** : bancs modèles `edge ≤ 62 °C` et `Tctl ≤ 72 °C` (défauts) ; option tirs froids `--cold` : 60/65 °C. Timeout du waitcool → abort code 97 (on ne part jamais « chaud » sur un seuil non atteint ; un capteur illisible vaut « pas encore froid »). `--no-waitcool` pour les smoke-tests.
- **Timeout du run** type `timeout -k 5` : `--run-timeout-s` (défaut 480 s), SIGTERM puis SIGKILL après `kill_grace_s` ; code de sortie 124 (comme `timeout(1)`) quand c'est le timeout, et non un seuil thermique, qui a tué l'enfant.
- **Collecte** : `max_edge_c`, `max_tctl_c`, `min_memavail_kb` sur tous les échantillons lus (waitcool, run, cooldowns inclus), restitués dans le résumé final `RESULT …`.
- **Journal** : lignes `START`/`END` par tentative, `PAUSE`/`RESTART`/`COOLDOWN`/`WAITCOOL`/`SESSION_STOP`/`ABORT`, toutes horodatées UTC, sur stdout (redirigeables vers `monitor.log` par l'appelant) ; le CSV reste le journal capteurs 1 Hz synchronisé.

Codes retour du mode `run` : `99` refus (SESSION_STOP préexistant), `98` abort étage 2, `97` timeout waitcool/cooldown ou budget temps total épuisé, `96` budget de relances après pauses épuisé, `124` timeout du run enfant, sinon code retour de l'enfant terminé de lui-même. Mode `logger` : `99` si verrou préexistant, `98` si arrêt dur pendant l'enregistrement, `0` sinon.

### 1.6 Testabilité hors carte

- `sensor_reader` injectable : fonction retournant un `SensorSample` (séquence scriptée pas-à-pas en test, `read_sensors()` sur fichiers simulés pour tester le parsing).
- `popen_factory` injectable : enfant factice `python -c "…sleep…"` en test.
- Horloge monotone injectable (`GuardEngine(now_fn=…)`, `monotonic_fn=…`) pour la fenêtre THROTTLE ; `poll_s` réduisible pour accélérer.
- Le moteur de seuils (`GuardEngine.feed` / `observe_cooldown`) est une machine à états pure : les tests (a)–(h) ci-dessous la pilotent échantillon par échantillon.

## 2. Interface CLI

```
python3 scripts/bc250_bench_guard.py logger \
    [--csv /var/tmp/bc250-opt-audit/monitor.csv] [--max-samples N] [options capteurs]

python3 scripts/bc250_bench_guard.py run [--cold] [--no-waitcool] \
    [--max-restarts 2] [--total-timeout-s S] [--run-timeout-s 480] \
    [--waitcool-edge 62] [--waitcool-tctl 72] [options capteurs] -- <commande…>
```

Options communes : `--session-stop`, `--csv` (vide = pas de CSV), `--poll-s`, chemins capteurs (`--edge-temp/--tctl-temp/--power/--sclk/--meminfo/--thermal-state/--boot-id`), `--mem-min-mib` (300), `--kill-grace-s` (5). Aucune option ne réveille la carte ni ne touche aux defaults du rôle ; le garde ne fait que lire des fichiers capteurs et piloter son propre enfant.

## 3. Intégration avec `bench_candidat.py` (#418)

`scripts/bench_candidat.py` vérifie le même verrou **avant tout lancement** (avant la sonde disque, le téléchargement et le démarrage du serveur éphémère) :

- constante `DEFAULT_SESSION_STOP_PATH = "/var/tmp/bc250-opt-audit/SESSION_STOP"` (identique au défaut du garde, testée) ;
- helper `verifier_session_stop(chemin)` + exception `SessionStopPresent` ; dans `run_candidate`, refus consigné avec raison `session_stop`, erreur claire reprenant la première ligne du verrou (motif + horodatage) : verdict `rejete`, bac de travail non créé ;
- paramètre `session_stop_path=` de `run_candidate` et option CLI `--session-stop`, pour les tests et les bacs temporaires.

La pause d'étage 1 n'est pas répliquée dans `bench_candidat.py` : là, le verrou d'étage 2 suffit (l'étage 1 appartient au wrapper de run qui pilote l'enfant, i.e. `bc250_bench_guard.py run`, ou à l'orchestrateur qui enchaîne les runs de `bench_candidat`).

## 4. Documentation #359 mise à jour

`docs/bc250/issue-359-hardware-stability.md` §6.1 (points 1–2) et §6.3 (ligne « étape 0 ») sont réécrits selon le **Patch 1** du rapport d'audit du 02/01/2027, adapté à l'ajout throttle : l'arrêt dur documenté y est l'étage 2, l'étage 1 y est décrit comme pause/relance bornée, avec waitcool 62/72 (bancs) et 60/65 (tirs froids), refus de run après `SESSION_STOP` sans validation opérateur, et interdiction de tout téléchargement/I/O lourd pendant une mesure. Les anciennes étiquettes `THERMAL_ABORT`/`MEM_ABORT` du Patch 1 sont absorbées par les deux étages (la mémoire < 300 Mo est un critère d'étage 2, pas un abort de run seul).

## 5. Tests et résultats

Nouveau fichier `tests/test_bc250_bench_guard.py` (22 tests, capteurs/enfant simulés, aucun accès réseau/GPU/sysfs réel) :

| Cas du ticket | Test |
|---|---|
| (a) pic isolé 90 °C 1 s ne coupe pas | `test_a_pic_isole_90c_1s_ne_coupe_pas` (+ moteur seul) |
| (b) 88–89 °C ×2 s → pause puis reprise auto, pas de SESSION_STOP | `test_b_88_89c_2s_pause_sans_stop`, `test_b_pause_puis_reprise_auto_sans_session_stop` (run complet, enfant relancé, rc 0, aucun verrou) |
| (c) 90 °C ×3 s → SESSION_STOP + enfant tué + run suivant rc 99 | `test_c_moteur_90cx3_stop`, `test_c_90cx3_stop_tue_enfant_puis_run_suivant_rc99` |
| (d) 93 °C ×1 s → SESSION_STOP | `test_d_pic_dur_93c_stop_immediat` |
| (e) MemAvailable < 300 Mo → SESSION_STOP | `test_e_memavailable_basse_stop` (seuil 307 200 kB dans le motif) |
| (f) power_w en W, sclk_mhz numériques | `test_f_normalisation_power_sclk_mem_thermal_boot` (+ parsing sclk) |
| (g) bench_candidat refuse si SESSION_STOP présent | `TestBenchCandidatSessionStop` (helper, défauts communs, `run_candidate` refusé avant disque/téléchargement/serveur, bac non créé) |
| (h) boot_id changé → SESSION_STOP | `test_h_boot_id_change_stop` |

Tests complémentaires : pause Tctl 86/87 puis stop Tctl 88×2, épisodes THROTTLE garde-fou ×3, escalade de pauses répétées en stop, `observe_cooldown` (dur seul), écriture atomique du verrou (premier stop gagnant, aucun temporaire résiduel), `terminate_process` sur enfant réel factice, waitcool + seuils froids 60/65, CLI `logger` (CSV 3 échantillons), capteur absent ≠ crash.

Résultats : `python -m pytest -q tests/test_bc250_bench_guard.py` → **22 passed** ; suite complète `python -m pytest -q tests` → **533 passed, 132 subtests passed** (dont les 22 nouveaux), aucun échec.

## 6. Limites

- **Non testé sur carte** : aucun essai réel ; les défauts `hwmon2`/`hwmon3` et le glob `card*/device/pp_dpm_sclk` reprennent Patch 4 de l'audit et restent à confirmer sur Bazzite avant la première campagne encadrée.
- CSV v1 limité aux sept colonnes du ticket : pas de `local`, `vddgfx_mv`/`vddnb_mv`, `pwm1`/`pwm2`/`rpm`, ni plage D-Bus prévus par le Patch 1 de l'audit pour §6.1 (extension ultérieure possible par colonnes additionnelles configurables).
- Hystérésis comptée en **échantillons** : équivaut aux secondes seulement au rythme nominal 1 Hz ; les tests accélérés (`poll_s` faible) raisonnent donc en nombre d'échantillons.
- Sur Windows, pas de `killpg` : la terminaison retombe sur `terminate()`/`kill()` du processus enfant (suffisant pour les tests et un enfant mono-processus ; sur la carte Linux le groupe entier est signalé).
- Le compteur THROTTLE ≥3/5 min compte épisodes du garde-fou + pauses d'étage 1 (§1.4) : sémantique assumée et testée, à confronter à l'usage.
- Aucun mécanisme de « déverrouillage » : lever un `SESSION_STOP` reste un acte opérateur manuel (suppression du fichier après revue du CSV et du motif), conformément à §6.3 mis à jour.
- `bench_candidat.py` ne relaie pas l'étage 1 pause/reprise (§3).

## 7. Fichiers touchés

| Fichier | Changement |
|---|---|
| `scripts/bc250_bench_guard.py` | **nouveau** — logger 1 Hz + garde 2 étages + CLI `logger`/`run` |
| `scripts/bench_candidat.py` | vérification `SESSION_STOP` avant tout lancement (`verifier_session_stop`, `--session-stop`, raison `session_stop`) |
| `tests/test_bc250_bench_guard.py` | **nouveau** — 22 tests simulés (a)–(h) + complémentaires |
| `docs/bc250/issue-359-hardware-stability.md` | §6.1 points 1–2 et §6.3 ligne étape 0 réécrits (Patch 1 adapté throttle) |
| `docs/bc250/issue-453-bench-guard.md` | **nouveau** — présent rapport |

Aucun défaut du rôle, aucun preset de production, aucun script de `/var/tmp` modifié ou créé sur la carte.