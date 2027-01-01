# Audit critique — Nuit d'orchestration BC-250 (01→02/01/2027)

## Synthèse

Le bilan de la nuit est **opérationnellement propre mais méthodologiquement et disciplinairement insuffisant sur la sécurité**. Côté positif : aucun reset matériel, zéro dérive sur la production (`/var/lib/bc250/models` et defaults intacts, `llama-swap` jamais touché par le worker, carte restaurée à 23:10Z), nettoyage disque quasi complet (~30,6 Gio libérés), revue appariée efficace sur `#372` (7 findings corrigés) et **grande honnêteté factuelle** dans les rapports (déviation 90 °C, contention I/O et faux négatifs du notateur sont tous avoués). Côté négatif : **(1)** le critère d'arrêt matériel `edge ≥ 90 °C` a été touché à `22:59:23Z` dans `#405` sans couper la session, puis le worker a enchaîné `batt-think-high`, et l'orchestrateur a quand même mergé le rapport (`be827be`, `outcome: "accepted"`) ; **(2)** l'escalade Sidetone proposant un « arrêt dur 88/86 » est mal calibrée (la baseline prod elle-même touche 88–89 °C en pics 1 Hz) ; **(3)** la nuit a consommé la fenêtre `#359` sur deux benches candidats avant même d'exécuter les essais de stabilisation `#359` §6.3 ; **(4)** `#405` rate un vrai A/B à quant égal alors que `thinkingless_lora.gguf` (108 ko) était déjà téléchargé, et `#372` a téléchargé 11,9 Go pendant des `llama-bench` incluant un modèle PLE-on-SSD. Le verdict **NO-GO** de `#372` est solide ; celui de `#405` est juste pour la prod en l'état, mais prématuré sur la valeur du WSP.

---

## Findings

### F1 — Violation du seuil d'arrêt matériel §6.3 (`edge ≥ 90 °C`) non bloquée mécaniquement et enchaînement post-seuil
- **Gravité** : Critique (**P0**)
- **Référence** : `bc250-ansible/docs/bc250/issue-405-inkling-thinkingless.md` (§0, §4, §10) ; `bc250-ansible/docs/bc250/issue-359-hardware-stability.md` (§6.3) ; `.orchestrator/workers.json` (entrée `a372`, L955–972)
- **Problème** :
  1. À `22:59:23Z` (`batt-think-normal`, tentative `TL2`), `monitor.sh` (1 Hz) relève `edge = 90 °C` (`68 → 89 → 90 → 87 → 78`, Tctl `79 → 81 → 84 → 85 → 86`). Le critère §6.3 (« stop session si edge ≥ 90 °C ») est atteint.
  2. Le garde-fou de `battery405.py` ne sonde les capteurs qu'entre chunks streamés (trop lent : il n'a coupé qu'à `22:59:25Z` sur `Tctl = 86 °C`), et `monitor.sh` est purement passif (aucun signal vers le runner).
  3. Le worker a tout de même enchaîné `batt-think-high` (`22:59:51 → 23:06:02Z`, nouveaux pics `89 °C`), et `waitcool.sh` dans `#405` a relâché son refroidissement à `edge ≤ 68 °C / Tctl ≤ 80 °C` (vs `60/65 °C` en `#359` §6.3 et `66/80 °C` en `#372`).
  4. L'orchestrateur a **bien fait** de restaurer la carte à `23:10Z` et de bloquer `#371/#374/#375`, mais **mal fait** de merger `#405` en `accepted` sans flag de non-conformité, et **mal calibré** son option d'escalade Sidetone (« arrêt dur 88/86 ») : la baseline prod elle-même produit 21 échantillons ≥ 88 °C et 9 ≥ 89 °C (`issue-405` §10) alors que `bc250-thermal-guard` reste à `0 THROTTLE`. Un arrêt dur 1-échantillon à 88 °C rendra toute campagne impraticable.
- **Solution proposée** :
  1. Coupler `monitor.sh` à un mécanisme de **coupure mécanique** (`SESSION_STOP`) : hystérésis **3 échantillons consécutifs** à `edge ≥ 90 °C` (ou **1 échantillon dur `edge ≥ 93 °C`**), `Tctl ≥ 88 °C` pendant **≥ 2 s**, `MemAvailable < 300 Mo`, ou `THROTTLE ≥ 3 en 5 min` → écriture de `SESSION_STOP` + `SIGTERM`/`SIGKILL` sur le groupe de processus de test.
  2. Faire vérifier l'absence de `SESSION_STOP` par `run_cmd.sh`, `battery405.py` et l'orchestrateur avant tout run ou merge.
  3. Ramener `waitcool.sh` à `edge ≤ 62 °C` et `Tctl ≤ 72 °C` (ou `60/65 °C` pour les tirs froids `#359`).

---

### F2 — `#405` : biais méthodologiques (quants non appariés, adapter LoRA 108 ko ignoré, `temp=0` sur modèle reasoning, agrégat biaisé par R1)
- **Gravité** : Élevée (**P1**)
- **Référence** : `bc250-ansible/docs/bc250/issue-405-inkling-thinkingless.md` (§0, §2, §3, §8.1–8.3, §9, §11, §12)
- **Problème** :
  1. **Quants non appariés** : baseline prod `IQ2_XXS` (7,89 GiB) vs Thinkingless `IQ2_S` (9,54 GiB, +1,65 GiB). Impossible d'isoler l'effet WSP de l'effet quant/taille. Or le worker a téléchargé `adapters/thinkingless_lora.gguf` et `adapters/thinkingless_control.gguf` (**108 ko chacun**) sans les tester sur la baseline `IQ2_XXS` ! C'était le seul vrai A/B contrôlé (0 surcoût mémoire, marge 3,45 GiB à 131k conservée).
  2. **Sampling `--temp 0` sur un modèle reasoning** : le README recommande `--temp 1.0 --top-p 1.0`. Le greedy (`temp=0`) induit des boucles de raisonnement sur les modèles penseurs — exactement ce qui arrive sur `R1` (plafond `2 400` atteint sur 3/4 runs).
  3. **Agrégat `medium` faussé par un unique outlier tronqué** : hors `R1`, Thinkingless en `medium` réduit le raisonnement de **−28,4 %** (`4 651 → 3 329`), au-dessus du seuil GO (−20 %). Le `+1,5 %` global vient uniquement de `R1` (`+1 409` tokens tronqués à 2 400). Conclure « gain inexistant en medium » sur une somme brute non robuste surestime l'échec.
  4. **Parité tool-calling non démontrée sur `n=1`** : la baseline échoue elle-même à `0,25/1` sur `T2` normal et `TL2` normal/high ; l'écart ajusté (`8,25` vs `7,5`) repose sur un unique tir (`base-high` T2).
- **Solution proposée** :
  - Maintenir le **NO-GO prod** sur le GGUF `IQ2_S` (trop lourd, marge 1,50 GiB, déviation 90 °C), mais ouvrir un ticket ciblé testant `thinkingless_lora.gguf` vs `thinkingless_control.gguf` sur `Inkling-2-Mini-UD-IQ2_XXS` (quant égal), avec `temp=1.0/top-p=1.0` (3 seeds) + `temp=0`, budget R1 à `4 096`, et synthèse par **médiane par prompt + taux de complétion** en plus de la somme.

---

### F3 — `#372` : contention disque pendant `llama-bench` (modèle PLE-on-SSD), critère GO inatteignable par la baseline, flags désalignés
- **Gravité** : Élevée (**P1**)
- **Référence** : `bc250-ansible/docs/bc250/issue-372-qwen4-reap-bench.md` (§2, §5, §7, §8, §10) ; `bc250-ansible/roles/bc250_node/defaults/main/25_swap_models.yml` (L286–296)
- **Problème** :
  1. **Contention I/O/CPU pendant `p3a/p3b/p3c`** : téléchargement de `Q4_K_M` (`11,9 Go` à `109 Mo/s`) en parallèle des 3 premiers `llama-bench` sur un NVMe PCIe 2.0 x2 DRAM-less (`Fanxiang S690Q`). Or `Qwen4 IQ1_S` (`p3b`) lit sa table PLE de 20B paramètres sur ce même SSD (`mmap` + `per_layer_token_embd=CPU`). L'impact sur `pp512` (`499,24 t/s`) est qualifié de « supposé faible, non mesuré » alors qu'il touche précisément le goulot d'étranglement du modèle de référence.
  2. **Critère GO `≥ 4,5/5` inatteignable** : la référence prod `IQ1_S` plafonne à `4,25/5` à cause de `T2` (`0,25/1`, 1 seul appel d'outil émis sur 2 — échec récurrent déjà vu sur `#240` et `#405`).
  3. **Flags non homogènes** : `IQ1_S` benché en `q8_0/q4_0` en §5 (vs `q4_0/q4_0` en prod et §6/§7) ; test LoRA §8 exécuté sans `enable_thinking:false` (réponse 100 % absorbée par `reasoning_content`, `content` vide).
- **Solution proposée** :
  - Interdire tout téléchargement/compression/copie disque en parallèle d'une mesure de performance (`bench` ou `server`).
  - Exprimer les critères qualité **en relatif à la baseline mesurée dans la même session** (`score ≥ baseline`) plutôt qu'en seuil absolu rigide sur un notateur imparfait.
  - Conserver le **NO-GO** de `#372` (la perte complète du français sur T3/T4/T5 et la casse LoRA Cyber rendent la conclusion inattaquable malgré ces biais).

---

### F4 — Priorisation inversée : campagnes modèles lancées avant la stabilisation matérielle `#359` §6.3 et sur binaire `v3` alors que `v4` est épinglé
- **Gravité** : Moyenne (**P1**)
- **Référence** : `bc250-ansible/docs/bc250/issue-359-hardware-stability.md` (§6.3, §9) ; `bc250-ansible/roles/bc250_node/defaults/main/00_core.yml` (L51) ; `bc250-ansible/docs/bc250/issue-368-rebase-v4.md` (§1, §6)
- **Problème** :
  1. Le « GO protocole complet encadré §6 » du 31/12 portait sur `#359` (reproduction/isolation des resets `0xCF9`, test `burst=20`, `1850@945`, `1800@920`, `fan_floor=180`). La nuit du 01→02/01 n'a exécuté **aucune** étape de `#359` §6.3 et a enchaîné deux benches candidats sur une carte toujours à `1850@930 / burst=50 / fan_floor=130` avec pile CMOS faible (`VBat = 2,03 V`).
  2. Le dépôt épingle `patched-a08d6ab7-v4` (`00_core.yml` L51), qui embarque `cbe12fce` (**optimisation Inkling `OUT_PROD` + épilogue**), mais la carte reste sur `v3` (`ca717f3`). Les chiffres de vitesse Inkling de `#405` seront obsolètes dès que `v4` sera validée/déployée.
- **Solution proposée** :
  - Bloquer les benches candidats lourds (`#371`, `#374`, `#375`) tant que l'opérateur n'a pas arbitré l'ordre d'exécution : **(a)** `#359` §6.3 (au moins étape 0 + `fan_floor=180` / `burst=20`), **(b)** reprise validation `v4` (`#368`), **(c)** benches candidats.

---

### F5 — Bugs d'instrumentation recopiés, scripts ad hoc au lieu du harnais `#418`, et angles morts de `card-preflight.py` / `bc250-admin.py`
- **Gravité** : Moyenne (**P2**)
- **Référence** : `issue-372` (§3, §12), `issue-405` (§5, §9), `issue-240` (§4.3), `issue-418-bench-candidat.md`, `.orchestrator/card-preflight.py`, `.orchestrator/bc250-admin.py`
- **Problème** :
  1. **Scripts jetables recopiés avec leurs bugs** : `monitor.sh` garde `power_w` en µW brut (`164 546 000`) et `sclk_mhz` concaténé avec l'index DPM (`11850`) dans `#372` ET `#405`.
  2. **Notateur `grade_b.py` défaillant réutilisé** alors que ses défauts sont documentés depuis `#240` (26/12) : faux négatifs FR sur T3 (4 mots-outils distincts), faux positif verrou sur T4, regex R2 cassée par LaTeX `128{,}9`, et T2 multi-appels jamais réussi par la plupart des modèles. En parallèle, `scripts/bench_candidat.py` (`#418`) et le profil `agent-code` (`#417`) viennent d'être livrés dans le dépôt mais n'ont pas été utilisés.
  3. **`card-preflight.py` incomplet** : ne vérifie ni l'espace disque `/var` (qui était à **97 % / 17G libres** au démarrage de `#372`, forçant un nettoyage d'urgence avec un écart `du`/`df` de 6 Go non réconcilié et un `df` final estimé « ~59G à confirmer »), ni `SESSION_STOP`, ni `boot_id`, ni `/run/bc250-thermal.state`, ni `nvme smart-log`.
  4. **`bc250-admin.py` fragile** : pas de commande `restore` atomique (`start llama-swap` + check `:8080/health` + `maint-off` + check gateway `/health` + preflight) ; `wait0` ne distingue pas une erreur HTTP/réseau (`st != 200`) d'un `active_requests > 0` ; aucun log persistant des fenêtres de maintenance.
- **Solution proposée** :
  - Versionner le logger 1 Hz et le wrapper de garde dans `bc250-ansible/scripts/` (zéro script bricolé dans `/var/tmp`).
  - Étendre `card-preflight.py` (`--min-var-gb 25`, `SESSION_STOP`, `boot_id`, `thermal.state`) et `bc250-admin.py` (`restore`, gestion d'erreur `wait0`, log local).
  - Corriger `grade_b.py` (détection FR robuste, exécution réelle T4, parser numérique R2) et converger vers `bench_candidat.py` / `bench_catalogue.py`.

---

### F6 — Gouvernance orchestrateur : absence de `AGENTS.md`, réutilisation du worker `a372` sur 2 campagnes GPU, pas de gate post-run
- **Gravité** : Moyenne (**P2**)
- **Référence** : `.orchestrator/local.json`, `.orchestrator/workers.json` (L955–972), absence de `bc250-ansible/AGENTS.md`
- **Problème** :
  1. `bc250-ansible/AGENTS.md` n'existe pas : les invariants de campagne GPU ne vivent que dans `.orchestrator/local.json` (`notes`) et dans `issue-359-hardware-stability.md`, donc chaque prompt worker risque d'omettre une règle.
  2. Le même worker `a372` (`deepseek-v4.1-flash`) a exécuté `#372` puis `#405` à 11 min d'intervalle (`workerReuse.enabled: true`), propageant ses scripts buggés et relâchant sa discipline thermique en fin de 2e run (`22:59Z`).
  3. L'orchestrateur ne possède pas de **gate post-run** vérifiant automatiquement `monitor.csv` (absence de violation §6.3, absence de `SESSION_STOP`, `boot_id` inchangé, `df` réel post-cleanup) avant d'accepter le ticket ou d'enchaîner un second ticket GPU.
- **Solution proposée** :
  - Créer `bc250-ansible/AGENTS.md`.
  - Interdire la réutilisation d'un worker sur deux campagnes GPU consécutives (`maxGpuTicketsPerWorker: 1` : session fraîche + harnais versionné).
  - Imposer un contrôle post-run côté orchestrateur (lecture `monitor.csv` + `SESSION_STOP` + `card-preflight.py`) : toute violation de seuil marque le ticket en `needs-operator` / `partial` au lieu de `accepted`.

---

## Patches d'instructions proposés

### Patch 1 — `bc250-ansible/docs/bc250/issue-359-hardware-stability.md` (§6.1 et §6.3)

**Avant** (lignes 296–326) :
```markdown
### 6.1 Instrumentation à mettre en place avant tout essai

1. **Logger 1 Hz** (script local ou unité transitoire) vers un fichier :
   `edge` (`amdgpu/temp1_input`), `Tctl` (`k10temp`), `VDDGFX` (`in0_input`),
   `VDDNB` (`in1_input`), `SCLK` (`freq1_input`), `power1_average`, `PWM`/`rpm`
   (`nct6686`), `MemAvailable`, `/run/bc250-thermal.state`, plage D-Bus
   `Range/Current` ; horodater en UTC et en heure locale ; vérifier que le
   fichier survit au reset (écriture sur disque, `sync` ou copie après reboot).
2. **Wrapper de run** inspiré de `/var/tmp/bench-v4-368/run_bench.sh` :
   `waitcool` avant chaque run, `timeout -k 5 480`, collecte `max_edge`,
   `max_tctl`, `min_avail`, arrêt `THERMAL_ABORT` à edge ≥ 87 °C ou
   Tctl ≥ 86 °C (seuils du harnais #368, à conserver), ligne START/END dans
   un log unique.
```

**Après** :
```markdown
### 6.1 Instrumentation à mettre en place avant tout essai

1. **Logger 1 Hz actif (chien de garde session)** — script versionné du dépôt
   (ne pas bricoler une copie ad hoc dans `/var/tmp`) écrivant en CSV avec
   `sync` : `utc`, `local`, `edge_c` (°C), `tctl_c` (°C), `vddgfx_mv`,
   `vddnb_mv`, `sclk_mhz` (sans index DPM), `power_w` (converti µW→W),
   `pwm1`, `pwm2`, `rpm`, `memavail_kb`, `thermal_state`, `dbus_range`.
   **Coupure mécanique de session** : le logger écrit le verrou
   `/var/tmp/bc250-opt-audit/SESSION_STOP` (motif + horodatage) et envoie
   `SIGTERM` puis `SIGKILL` (+5 s) au groupe de processus actif dès que l'un
   des seuils §6.3 est franchi.
2. **Wrapper de run** (`run_cmd.sh` / harnais Python) :
   - refuse immédiatement tout lancement si `SESSION_STOP` existe ;
   - attend `waitcool` avant chaque run (`edge ≤ 60 °C` et `Tctl ≤ 65 °C` pour
     les tirs froids §6.3 ; `edge ≤ 62 °C` et `Tctl ≤ 72 °C` pour les bancs
     modèles) ;
   - encadre chaque run avec `timeout -k 5 480`, collecte `max_edge`,
     `max_tctl`, `min_avail`, `THERMAL_ABORT` (abort du run seul) à
     `edge ≥ 88 °C` pendant ≥ 2 s ou `Tctl ≥ 86 °C` pendant ≥ 2 s,
     `MEM_ABORT` si `MemAvailable < 300 Mo`, et journalise `START`/`END` UTC
     dans `monitor.log` ;
   - interdit tout téléchargement ou écriture disque lourde en parallèle d'un
     run de mesure.
```

**Avant** (ligne 329, tableau §6.3 étape 0) :
```markdown
| 0 | **Référence** : 1850@930, burst=50, burst-samples=60, plancher PWM 130 | Reproduire le reset et mesurer le taux de base | 10 démarrages à froid (edge ≤ 60 °C et Tctl ≤ 65 °C avant chaque lancement) ou **2 resets** ; ≤ 30 min de charge cumulée ; stop session si edge ≥ 90 °C ou Tctl ≥ 88 °C ou THROTTLE garde-fou ≥ 3 en 5 min ou `MemAvailable` < 300 Mo |
```

**Après** :
```markdown
| 0 | **Référence** : 1850@930, burst=50, burst-samples=60, plancher PWM 130 | Reproduire le reset et mesurer le taux de base | 10 démarrages à froid (edge ≤ 60 °C et Tctl ≤ 65 °C avant chaque lancement) ou **2 resets** ; ≤ 30 min de charge cumulée ; **STOP SESSION automatique** (`SESSION_STOP`) si `edge ≥ 90 °C` pendant **≥ 3 s consécutives** OU pic dur `edge ≥ 93 °C` (1 s) OU `Tctl ≥ 88 °C` pendant **≥ 2 s consécutives** OU THROTTLE garde-fou ≥ 3 en 5 min OU `MemAvailable < 300 Mo` OU reset carte. Aucun run ne peut démarrer après `SESSION_STOP` sans validation opérateur |
```

---

### Patch 2 — `.orchestrator/local.json` (`execution`, `workerReuse`, `notes`)

**Avant** (lignes 22–44) :
```json
  "execution": {
    "maxConcurrentWorkers": 3,
    "gpuExperimentsSerialized": true
  },
  "workerReuse": {
    "enabled": true,
    "ttlMinutes": 35,
    "maxTicketsPerWorker": 4
  },
  "updatedAt": "2026-12-26T12:29:49.466Z",
  "delivery": {
    "mode": "push-main",
    "baseBranch": "main",
    "remote": "origin"
  },
  "notes": [
    "CONSIGNE OPÉRATEUR 26/12/2026 : le gate automatique NE RÉVEILLE PLUS la carte (preflight appelé avec --no-wake). Ne jamais faire de POST /admin/wake dans un tick automatique : cela a créé une boucle réveil toutes les 20 min + extinction gateway après 15 min (carte qui souffle et prise coupée/remise en boucle). Si la carte est endormie, le préflight retourne non prêt et on attend ; ne réveiller la carte que sur demande explicite de l'opérateur ou pour une campagne explicitement autorisée.",
    "CONSIGNE OPÉRATEUR 26/12/2026 : si la carte n'est occupée que par le pack permanent/Hindsight basse priorité (llama-server Nemotron/bge-m3 uniquement), l'orchestrateur peut activer la maintenance gateway, attendre active_requests=0, arrêter temporairement llama-swap, lancer les travaux GPU, puis redémarrer llama-swap, lever la maintenance et vérifier /health 200 + /running. Si un autre modèle (heavy/interactif) tourne ou température > 85 °C, attendre. Ne jamais forcer pendant une charge interactive.",
    "Le préflight (card-preflight.py) renvoie ready=true pour le mode 'pack_only' (seul le pack Nemotron/bge est chargé, temp ≤ 85 °C) ; sinon il exige MemAvailable ≥ 5.8 GiB, temp ≤ 80 °C, aucun llama-server actif.",
    "Après campagne GPU : arrêter seulement les processus de la campagne, redémarrer llama-swap s'il a été arrêté, vérifier /health prod et relancer le préflight."
  ]
```

**Après** :
```json
  "execution": {
    "maxConcurrentWorkers": 3,
    "gpuExperimentsSerialized": true,
    "gpuWorkerReuse": false
  },
  "workerReuse": {
    "enabled": true,
    "ttlMinutes": 35,
    "maxTicketsPerWorker": 4,
    "maxGpuTicketsPerWorker": 1
  },
  "updatedAt": "2027-01-02T00:00:00.000Z",
  "delivery": {
    "mode": "push-main",
    "baseBranch": "main",
    "remote": "origin"
  },
  "notes": [
    "CONSIGNE OPÉRATEUR 26/12/2026 : le gate automatique NE RÉVEILLE PLUS la carte (preflight appelé avec --no-wake). Ne jamais faire de POST /admin/wake dans un tick automatique : cela a créé une boucle réveil toutes les 20 min + extinction gateway après 15 min (carte qui souffle et prise coupée/remise en boucle). Si la carte est endormie, le préflight retourne non prêt et on attend ; ne réveiller la carte que sur demande explicite de l'opérateur ou pour une campagne explicitement autorisée.",
    "CONSIGNE OPÉRATEUR 26/12/2026 : si la carte n'est occupée que par le pack permanent/Hindsight basse priorité (llama-server Nemotron/bge-m3 uniquement), l'orchestrateur peut activer la maintenance gateway, attendre active_requests=0, arrêter temporairement llama-swap, lancer les travaux GPU, puis redémarrer llama-swap, lever la maintenance et vérifier /health 200 + /running. Si un autre modèle (heavy/interactif) tourne ou température > 85 °C, attendre. Ne jamais forcer pendant une charge interactive.",
    "Le préflight (card-preflight.py) renvoie ready=true pour le mode 'pack_only' (seul le pack Nemotron/bge est chargé, temp ≤ 85 °C) ; sinon il exige MemAvailable ≥ 5.8 GiB, temp ≤ 80 °C, /var libre ≥ 25 GiB, absence de SESSION_STOP, et aucun llama-server actif.",
    "Après campagne GPU : arrêter seulement les processus de la campagne, vérifier l'absence de SESSION_STOP et la conformité de monitor.csv (seuils §6.3, boot_id inchangé), redémarrer llama-swap s'il a été arrêté, lever la maintenance, vérifier /health prod et relancer le préflight. Si SESSION_STOP a été déclenché : restaurer la carte, marquer le ticket 'needs-operator' (ne PAS accepter ni enchaîner d'autre ticket GPU) et escalader.",
    "Ne jamais réutiliser le même worker pour deux campagnes GPU consécutives (maxGpuTicketsPerWorker=1) et interdire tout téléchargement/I/O lourd en parallèle d'un run de mesure."
  ]
```

---

### Patch 3 — `[NEW] bc250-ansible/AGENTS.md` (fichier inexistant à créer)

```markdown
# AGENTS.md — Règles d'exécution sur la BC-250 (`bc250-ansible`)

## 1. Périmètre et propriété des actions
- **L'orchestrateur seul** ouvre/lève `/admin/maintenance`, attend `active_requests=0`, arrête/redémarre `llama-swap.service` et vérifie `/health` prod. Un worker ne touche jamais à la maintenance, ne redémarre jamais `llama-swap`, n'appelle jamais `/admin/wake` et ne modifie jamais `/var/lib/bc250/models` ni `roles/bc250_node/defaults/main/` lors d'un benchmark.
- **Un seul essai GPU à la fois** (`gpuExperimentsSerialized: true`). Zéro téléchargement, décompression ou copie lourde en parallèle d'un `llama-bench` ou d'une batterie serveur (NVMe PCIe 2.0 x2 DRAM-less partagé avec les tables PLE).

## 2. Sécurité matérielle (protocole #359 §6)
- Utiliser **uniquement** le harnais versionné du dépôt (`scripts/bc250_bench_guard.py` / `scripts/bench_candidat.py`), jamais une copie ad hoc dans `/var/tmp/`.
- **Arrêt dur automatique (`SESSION_STOP`)** déclenché par le logger 1 Hz :
  - `edge ≥ 90 °C` pendant **≥ 3 s consécutives**, ou pic dur `edge ≥ 93 °C` (1 s) ;
  - `Tctl ≥ 88 °C` pendant **≥ 2 s consécutives** ;
  - `bc250-thermal-guard` `THROTTLE` ≥ 3 fois en 5 min ;
  - `MemAvailable < 300 Mo` ;
  - tout reset carte (`boot_id` changé).
- **Règle absolue** : dès que `SESSION_STOP` existe, **aucun run supplémentaire** ne peut être lancé. Le worker s'arrête, nettoie ses fichiers temporaires, rédige le rapport partiel en signalant l'arrêt et rend la main à l'orchestrateur.

## 3. Méthodologie A/B minimale
- **Appariement** : comparer à quant égal (ou via adapter LoRA sur le GGUF de base quand disponible) et aux mêmes flags KV/ubatch que la baseline prod ; documenter tout écart avant de tirer une conclusion.
- **Critères GO** : toujours exprimés **relativement à la baseline mesurée dans la même session** (jamais un seuil absolu inatteignable par la baseline).
- **Modèles reasoning** : tester au moins un run au sampling recommandé par l'auteur (multi-seeds si possible) en plus du greedy `temp=0`, et rapporter **médiane par prompt + taux de complétion** à côté de la somme brute.
- **Disque** : exiger `/var` libre ≥ 25 GiB avant téléchargement ; après suppression post-NO-GO, confirmer avec `sync && df -h /var` réel (jamais d'estimation `~`).
```

---

### Patch 4 — Extrait concret de durcissement pour le wrapper `monitor.sh` / `run_cmd.sh`

```bash
# Dans monitor.sh (boucle 1 Hz, valeurs normalisées + coupure mécanique)
STOP_FILE="/var/tmp/bc250-opt-audit/SESSION_STOP"
EDGE_HI_STREAK=0
TCTL_HI_STREAK=0

while true; do
  utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  edge_mc=$(cat /sys/class/hwmon/hwmon2/temp1_input 2>/dev/null || echo 0)
  tctl_mc=$(cat /sys/class/hwmon/hwmon3/temp1_input 2>/dev/null || echo 0)
  edge_c=$((edge_mc / 1000))
  tctl_c=$((tctl_mc / 1000))
  power_uw=$(cat /sys/class/hwmon/hwmon2/power1_average 2>/dev/null || echo 0)
  power_w=$(awk -v p="$power_uw" 'BEGIN{printf "%.1f", p/1000000}')
  sclk_mhz=$(awk '/\*/{gsub(/[^0-9]/,"",$2); print $2}' /sys/class/drm/card*/device/pp_dpm_sclk 2>/dev/null | head -n1)
  mem_kb=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo)

  (( edge_c >= 90 )) && EDGE_HI_STREAK=$((EDGE_HI_STREAK + 1)) || EDGE_HI_STREAK=0
  (( tctl_c >= 88 )) && TCTL_HI_STREAK=$((TCTL_HI_STREAK + 1)) || TCTL_HI_STREAK=0

  reason=""
  if (( edge_c >= 93 )); then reason="edge_spike_${edge_c}C"
  elif (( EDGE_HI_STREAK >= 3 )); then reason="edge_sustained_${edge_c}C_3s"
  elif (( TCTL_HI_STREAK >= 2 )); then reason="tctl_sustained_${tctl_c}C_2s"
  elif (( mem_kb < 307200 )); then reason="mem_avail_${mem_kb}kB"
  fi

  printf '%s,%d,%d,%s,%s,%d\n' "$utc" "$edge_c" "$tctl_c" "$sclk_mhz" "$power_w" "$mem_kb" >> "$CSV"
  sync "$CSV"

  if [ -n "$reason" ] && [ ! -f "$STOP_FILE" ]; then
    printf '%s SESSION_STOP %s\n' "$utc" "$reason" > "$STOP_FILE"
    sync "$STOP_FILE"
    pkill -TERM -f 'llama-bench|llama-server.*1808[1-9]|llama-server.*18090|battery405' 2>/dev/null || true
    sleep 5
    pkill -KILL -f 'llama-bench|llama-server.*1808[1-9]|llama-server.*18090|battery405' 2>/dev/null || true
  fi
  sleep 1
done
```

Et en tête de `run_cmd.sh` (ainsi que dans la boucle par prompt de `battery405.py`) :
```bash
if [ -f "/var/tmp/bc250-opt-audit/SESSION_STOP" ]; then
  echo "ABORT: SESSION_STOP present ($(cat /var/tmp/bc250-opt-audit/SESSION_STOP))" >&2
  exit 99
fi
```

---

## Tickets proposés

### Ticket 1 — `[at-bc250-ansible]` — **P0** — Harnais de sécurité GPU versionné (`bc250-bench-guard`) avec coupure automatique `SESSION_STOP` et hystérésis 1 Hz
- **Objectif** : Remplacer les scripts jetables `/var/tmp/bc250-opt-audit/{monitor,waitcool,run_cmd}.sh` par un outillage versionné dans `bc250-ansible/scripts/` capable d'appliquer mécaniquement les seuils §6.3 (coupure du run ET verrouillage de la session) sans dépendre de la discipline du worker.
- **Prérequis / garde-fous** : Travail hors carte uniquement (code + tests unitaires sur capteurs simulés) ; aucune modification de prod ni lancement GPU.
- **Protocole** :
  1. Créer `scripts/bc250_bench_guard.py` (stdlib uniquement) : logger 1 Hz propre (`power_w` en W, `sclk_mhz` sans index DPM, `edge_c`, `tctl_c`, `memavail_kb`, `thermal_state`), gestion d'hystérésis (`edge ≥ 90 °C ×3 s`, `edge ≥ 93 °C ×1 s`, `Tctl ≥ 88 °C ×2 s`, `MemAvailable < 300 Mo`, `THROTTLE ≥ 3 / 5 min`), création atomique de `SESSION_STOP` + `SIGTERM`/`SIGKILL` sur le groupe de processus enfant.
  2. Exposer un mode `run` (`waitcool` configurable `62/72 °C` ou `60/65 °C`, refus immédiat si `SESSION_STOP` existe, code retour distinct `99`).
  3. Intégrer la vérification `SESSION_STOP` dans `scripts/bench_candidat.py` (`#418`).
  4. Mettre à jour `docs/bc250/issue-359-hardware-stability.md` §6.1/§6.3 selon le Patch 1.
- **Critère de succès** : `python -m unittest discover -s tests` vert, avec tests simulés prouvant : (a) un pic isolé `90 °C` (1 s) ne coupe pas la session, (b) `90 °C` ×3 s ou `93 °C` ×1 s crée `SESSION_STOP`, tue le processus factice et bloque tout run suivant (rc 99).
- **Contraintes** : Stdlib Python uniquement, zéro dépendance externe, compatible Bazzite et Windows (pour les tests).

---

### Ticket 2 — `[at-bc250-ansible]` — **P1** — Durcir `card-preflight.py`, `bc250-admin.py` (`restore` atomique) et créer `bc250-ansible/AGENTS.md`
- **Objectif** : Combler les angles morts opérationnels révélés par `#372` et `#405` (`/var` à 97 %, absence de check `SESSION_STOP`/`boot_id`/SMART, absence de `AGENTS.md` dans le dépôt).
- **Prérequis / garde-fous** : Hors carte (tests unitaires + `--dry-run` / mocks SSH et HTTP) ; aucun appel `/admin/wake` ni modification sur la carte.
- **Protocole** :
  1. Créer `bc250-ansible/AGENTS.md` (Patch 3).
  2. Enrichir `.orchestrator/card-preflight.py` : ajouter `--min-var-gb 25`, lecture `/var` (`df -B1 /var`), présence `SESSION_STOP` (bloquant `ready=false`), `boot_id`, `uptime`, `/run/bc250-thermal.state`, et `unsafe_shutdowns` NVMe (si lisible).
  3. Enrichir `.orchestrator/bc250-admin.py` : ajouter `restore` (démarrage `llama-swap`, check `:8080/health`, `maint-off`, check gateway `/health` + preflight), distinguer les erreurs HTTP/réseau dans `wait0`, journaliser chaque action dans `.orchestrator/maintenance-audit.jsonl`.
  4. Appliquer le Patch 2 dans `.orchestrator/local.json` (`maxGpuTicketsPerWorker: 1`).
- **Critère de succès** : Tests unitaires verts pour tous les cas de blocage (`var_free < 25 GiB`, `SESSION_STOP` présent, `wait0` HTTP 500) ; `card-preflight.py --help` et `bc250-admin.py` documentés.
- **Contraintes** : Ne jamais afficher ni journaliser la clé admin BWS ; conserver `--no-wake` par défaut dans l'orchestrateur.

---

### Ticket 3 — `[at-bc250-ansible]` — **P1** — Fiabiliser la grille qualitative (`grade_b.py` / T2 tool-calling) et converger les bancs candidats vers `#417/#418`
- **Objectif** : Éliminer les faux négatifs/positifs chroniques de `grade_b.py` (T3 mots-outils, T4 regex verrou, R2 LaTeX) et diagnostiquer pourquoi T2 (`0,25/1`, 1 appel sur 2) échoue même sur la baseline prod `Qwen4 IQ1_S` et `Inkling-2-Mini`.
- **Prérequis / garde-fous** : Hors carte uniquement (relecture des sorties JSON existantes de `#240`, `#372`, `#405` + tests unitaires).
- **Protocole** :
  1. Auditer `T2` sur les sorties brutes (`qual-*.json` de `#372`/`#405`) : déterminer si l'échec vient du prompt (ambiguïté séquentiel vs parallèle), du template Jinja `llama.cpp` ou du modèle.
  2. Versionner le notateur corrigé dans `scripts/` (T3 : détection langue fiable ; T4 : exécution AST + test unitaire de concurrence réel au lieu d'une regex `Lock(` ; R2 : normalisation LaTeX `{,}`).
  3. Documenter la convergence vers `scripts/bench_candidat.py` + profil `agent-code` (`#417`) pour tous les futurs bancs (`#371`, `#374`, `#375`), avec critères GO relatifs à la baseline.
- **Critère de succès** : Rejeu hors-ligne du notateur corrigé sur les sorties connues de `#240`/`#372`/`#405` avec 0 faux négatif sur T3/R2 et détection effective du faux verrou `T4 k=1` de Dory2.
- **Contraintes** : Aucun run GPU ; compatibilité avec les schémas JSONL existants de `#418`.

---

### Ticket 4 — `[at-bc250-ansible]` — **P2** — Bench A/B contrôlé `thinkingless_lora.gguf` (108 ko) sur `Inkling-2-Mini-UD-IQ2_XXS` à quant égal
- **Objectif** : Mesurer l'effet **pur** du Weight-Space Programming (WSP) sans le biais de taille/quant (`+1,65 GiB`) de `#405`, en appliquant les adapters déjà présents sur la carte (`/var/tmp/bc250-opt-audit/inkling-thinkingless/adapters/`).
- **Prérequis / garde-fous** : **Bloqué** jusqu'à (a) livraison du Ticket 1 (`bc250-bench-guard`), (b) arbitrage opérateur sur Sidetone et `#359` §6.3, (c) idéalement validation `v4` (`#368`, qui inclut `OUT_PROD` Inkling).
- **Protocole** :
  1. Comparer sur le **même GGUF prod** `Inkling-2-Mini-UD-IQ2_XXS.gguf` (131k, KV `q8_0/q8_0`, `-ub 128`) : (A) nu, (B) `--lora thinkingless_lora.gguf`, (C) `--lora thinkingless_control.gguf` (témoin orthogonal).
  2. Tester `reasoning_effort` `medium` (0.7) et `high` (0.9), avec `max_tokens` R1 relevé à `4 096`, sur 2 régimes de sampling : `temp=0 / seed=42` ET `temp=1.0 / top-p=1.0` (3 seeds sur les prompts tool-calling et R1).
  3. Rapporter médiane par prompt, somme brute, taux de complétion (hors troncatures `length`) et score relatif à la baseline A.
- **Critère de succès** : Réduction médiane ≥ 20 % des tokens de raisonnement en `high` (et non-régression en `medium`), qualité FR/JSON/code/tool-call ≥ baseline A, surcoût mémoire ≈ 0, zéro `SESSION_STOP`.
- **Contraintes** : Fenêtre de maintenance dédiée, zéro I/O parallèle, harnais Ticket 1 obligatoire.

---

### Ticket 5 — `[at-bc250-gateway]` — **P2** — Journal d'audit des maintenances et historique `bc250-plug` exposable en lecture seule
- **Objectif** : Rendre vérifiable la frontière entre reset matériel et coupure de prise (`#359` §3.1/§8) et tracer de façon persistante chaque fenêtre de maintenance / réveil.
- **Prérequis / garde-fous** : Modifications dans `bc250-gateway` uniquement, couvertes par `pytest` ; aucune action sur la prise en prod.
- **Protocole** :
  1. Journaliser en JSONL persistant (avec rotation) chaque événement `maintenance_on`, `maintenance_off`, `wake`, `plug_off`, `plug_on` (horodatage UTC, motif, appelant masqué, TTL).
  2. Exposer `GET /admin/events?limit=100` (protégé par la même clé `high` que `/admin/status`) pour que les diagnostics `#359` et les post-mortems puissent recouper les coupures de prise sans accès manuel au serveur gateway.
- **Critère de succès** : `pytest` vert ; un appel `GET /admin/events` renvoie les derniers événements structurés sans jamais fuiter de secret ni de clé.
- **Contraintes** : Zéro impact sur le chemin critique d'inférence ; authentification `high` obligatoire.

---

## Risques / points à trancher par l'opérateur

1. **Réponse à donner sur Sidetone (`int_zAsBGuw055SZOZRt`)** :
   - **Ne pas valider** l'option « poursuivre avec arrêt dur 88/86 sur 1 échantillon » : elle avorterait les campagnes normales sur des pics 1 Hz normaux de la baseline prod.
   - **Option recommandée** : **suspendre les campagnes GPU (`#371`, `#374`, `#375`)** le temps de livrer hors carte le **Ticket 1** (`bc250-bench-guard` avec hystérésis `90 °C ×3 s` / pic dur `93 °C` + `SESSION_STOP` automatique) et le **Ticket 2** (`card-preflight.py` + `AGENTS.md`), puis reprendre.
2. **Ordre de priorité des prochaines fenêtres GPU** :
   - Faut-il exécuter **en priorité `#359` §6.3** (stabilité matérielle, notamment `fan_floor=180` qui réduirait directement ces pics `88–90 °C` au démarrage, et `burst=20`) puis **reprendre la validation `v4` (`#368`)**, **avant** de reprendre `#371`, `#374`, `#375` ? C'est la séquence techniquement la plus saine (éviter de bencher des candidats sur un binaire `v3` bientôt remplacé et une ventilation qui touche 89–90 °C).
3. **Statut du rapport `#405` (déjà mergé `be827be`)** :
   - Le verdict **NO-GO prod** sur `Inkling-2-Mini-Thinkingless-IQ2_S` est **valide et réutilisable** tel quel (inutile de relancer ce GGUF). En revanche, si le WSP t'intéresse encore, trancher l'ouverture du **Ticket 4** (`thinkingless_lora.gguf` 108 ko sur le GGUF prod `IQ2_XXS`, sans coût mémoire).
4. **Risque matériel physique à ne pas oublier (`#359`)** :
   - La **pile CMOS (`VBat = 2,03 V`)** et la vérification physique de l'alimentation 12 V / prise connectée restent des actions opérateur hors portée logicielle ; tant que la pile n'est pas remplacée, chaque reset entraîne un double boot `uma-converge` (8192M → 512M) et une corruption de journal.
5. **Risque d'usure / espace `/var`** :
   - `/var` était à **97 %** avant `#372` (59G libres après nettoyage, 88 % utilisés). Avant d'enchaîner des téléchargements de 15–25 Go (`#371/#374/#375`), confirmer si les anciens dossiers `/var/tmp/bench-v4-368` et `/var/tmp/bench-loyal-217` doivent être archivés ou purgés, et activer le seuil `--min-var-gb 25` dans `card-preflight.py`.
