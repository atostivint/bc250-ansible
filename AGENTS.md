# AGENTS.md — Règles d'exécution sur la BC-250 (`bc250-ansible`)

Ce fichier fixe les invariants d'exécution GPU pour tout agent (orchestrateur
ou worker) travaillant sur ce dépôt et sur la carte BC-250. Il complète
`docs/bc250/issue-359-hardware-stability.md` §6 (protocole matériel) sans le
remplacer. Créé pour #454 (audit Gemini Neon du 02/01/2027, findings F5/F6,
Patch 3), il est adapté à l'état réel du dépôt : le harnais versionné #453
(`scripts/bc250_bench_guard.py`) est mergé, `scripts/bench_candidat.py` (#418)
et le profil `agent-code` (#417) existent.

## 1. Périmètre et propriété des actions

- **L'orchestrateur seul** ouvre/lève `/admin/maintenance`, attend
  `active_requests=0`, arrête/redémarre `llama-swap.service` (utilisateur
  `bc250-llm`), vérifie `:8080/health` et la gateway `/health` + `/admin/status`,
  et lance le préflight. La restauration de fin de campagne est la commande
  atomique `.orchestrator/bc250-admin.py restore` (voir §5).
- **Un worker ne touche jamais** à la maintenance, ne redémarre jamais
  `llama-swap`, n'appelle jamais `/admin/wake`, ne modifie jamais
  `/var/lib/bc250/models` ni `roles/bc250_node/defaults/main/` ni les presets
  de production lors d'un benchmark ou d'un essai. Travail hors carte :
  code + tests simulés uniquement, sauf fenêtre GPU explicitement ouverte par
  l'orchestrateur.
- **Un seul essai GPU à la fois** (`gpuExperimentsSerialized: true`), et
  **jamais le même worker pour deux campagnes GPU consécutives**
  (`workerReuse.maxGpuTicketsPerWorker: 1`, `execution.gpuWorkerReuse: false`
  dans `.orchestrator/local.json`) : session fraîche + harnais versionné à
  chaque campagne, pour ne pas recopier les scripts — et les défauts — de la
  campagne précédente.

## 2. Harnais versionné uniquement

- Utiliser **uniquement** les outils du dépôt : `scripts/bc250_bench_guard.py`
  (#453, logger 1 Hz + garde thermique 2 étages, modes `logger` et `run`),
  `scripts/bench_candidat.py` (#418, bench candidat sandboxé) avec
  `scripts/bench_catalogue.py` et le profil `agent-code` (#417).
  **Interdiction de bricoler un script ad hoc dans `/var/tmp/`** (anciens
  `monitor.sh`/`waitcool.sh`/`run_cmd.sh`/`battery*.py` : bugs µW et
  `sclk_mhz` concaténé recopiés de #372 à #405).
- Tout run de mesure passe par le garde (ou par `bench_candidat.py`, qui
  vérifie le même verrou `SESSION_STOP`) ; le CSV du garde (`monitor.csv`,
  sync par ligne) est la preuve capteur de la session.

## 3. Sécurité matérielle (protocole #359 §6, harnais #453)

Régulation en deux étages, appliquée mécaniquement par le garde :

- **Étage 1 — throttle/pause** : `edge ≥ 88 °C` pendant ≥ 2 s ou
  `Tctl ≥ 86 °C` pendant ≥ 2 s → pause du run en cours, refroidissement
  (`edge ≤ 72 °C`, `Tctl ≤ 80 °C`), relance automatique bornée. Pas de
  `SESSION_STOP` à cet étage.
- **Étage 2 — STOP dur de session (`SESSION_STOP` atomique + kill du groupe
  de test)** :
  - `edge ≥ 90 °C` pendant **≥ 3 s consécutives**, ou pic dur `edge ≥ 93 °C` (1 s) ;
  - `Tctl ≥ 88 °C` pendant **≥ 2 s consécutives** ;
  - `bc250-thermal-guard` `THROTTLE` ≥ 3 fois en 5 min ;
  - `MemAvailable < 300 Mo` ;
  - tout reset carte (`boot_id` changé).
- **Règle absolue** : dès que `/var/tmp/bc250-opt-audit/SESSION_STOP` existe,
  **aucun run supplémentaire** ne peut être lancé (le garde et
  `bench_candidat.py` refusent d'emblée). Le worker s'arrête, nettoie ses
  fichiers temporaires de campagne, rédige le rapport partiel en signalant
  l'arrêt (motif du verrou, CSV, `boot_id`), et rend la main à l'orchestrateur.
  Lever le verrou est un acte opérateur explicite, jamais automatique.
- Ne jamais dépasser la fréquence/tension déployée pour « compenser » : le
  throttle réduit la charge, il ne l'augmente pas.

## 4. Disque et I/O pendant les mesures

- **`/var` libre ≥ 25 GiB avant tout téléchargement** — vérifié par le
  préflight (`card-preflight.py --min-var-gb 25` par défaut, lecture réelle
  `df -B1 /var`) ; en dessous, `ready=false`, on nettoie d'abord.
- **Zéro téléchargement, décompression ou copie lourde pendant un run de
  mesure** (`llama-bench` ou batterie serveur) : le NVMe PCIe 2.0 x2 DRAM-less
  est partagé avec les tables PLE de certains modèles (#372).
- Après suppression post-NO-GO, confirmer l'espace réel avec `sync && df`
  (jamais une estimation « ~ »).

## 5. Préflight, maintenance et restauration (orchestrateur)

- Avant toute campagne : `card-preflight.py --no-wake` (le gate automatique
  ne réveille jamais la carte). `ready=true` exige notamment MemAvailable,
  températures, aucun llama-server non-pack actif, `/var` ≥ 25 GiB et
  **absence de `SESSION_STOP`** ; `boot_id`, `uptime`,
  `/run/bc250-thermal.state` et `nvme smart-log` sont rapportés.
- Pendant : l'orchestrateur seul gère maintenance/`llama-swap` (voir §1) et
  journalise ses actions dans `.orchestrator/maintenance-audit.jsonl`
  (jamais de clé ni de secret).
- Après campagne (**gate post-run obligatoire**) : arrêter seulement les
  processus de la campagne, vérifier **l'absence de `SESSION_STOP`** et la
  conformité du `monitor.csv` (seuils §6.3, `boot_id` inchangé), puis
  restaurer (`bc250-admin.py restore` : start `llama-swap`, `:8080/health`
  200, `maint-off`, gateway `/health` + `maintenance.enabled=false`,
  préflight) et relancer le préflight.
- **Si `SESSION_STOP` a été déclenché** : restaurer la carte, marquer le
  ticket `needs-operator`/escaladé — **ne pas accepter le rapport et ne pas
  enchaîner d'autre ticket GPU**.

## 6. Méthodologie A/B minimale

- **Appariement** : comparer à quant égal (ou via adapter LoRA sur le GGUF de
  base quand disponible) et aux mêmes flags KV/ubatch que la baseline prod ;
  documenter tout écart avant de tirer une conclusion.
- **Critères GO** : toujours exprimés **relativement à la baseline mesurée
  dans la même session** (jamais un seuil absolu inatteignable par la baseline).
- **Modèles reasoning** : tester au moins un run au sampling recommandé par
  l'auteur (multi-seeds si possible) en plus du greedy `temp=0`, et rapporter
  **médiane par prompt + taux de complétion** à côté de la somme brute.
