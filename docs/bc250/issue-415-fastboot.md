# #415 - Implémentation des leviers fast-boot logiciels BC-250 (suite audit #363)

Ticket Kanzo `at-bc250-ansible#415` (P1), branche `vibe/415-fastboot` (base
`origin/main` `593452e`). **Travail 100 % dépôt** : aucun SSH, aucune connexion
à la carte, aucun déploiement Ansible, aucun reboot, aucune mesure carte.
Les défauts livrés laissent le comportement actuel inchangé (leviers opt-in
désactivés) ; les mesures avant/après sont différées après stabilisation #359.

Références : audit lecture seule #363 (`docs/bc250/issue-363-fast-boot.md`,
commit `8e981dd`), qui a décomposé ~73 s de boot OS + 15-33 s de chargement
GGUF et chiffré chaque levier. Les chiffres ci-dessous sont ceux de #363, pas
de nouvelles mesures.

## 0. Résumé

- Le coût dominant du cold start est **matériel** : perte du CMOS/RTC (pile
  CR2032 à 2,03 V) -> POST 8192 M (42,1-79,1 s avant le noyau) + boot 8192 M
  (~12 s) + reboot chaud 512 M (15,1-16,8 s avant le noyau), soit 5 cycles
  complets mesurés à **101,1-137,2 s (moyenne 124,4 s)** jusqu'à Nemotron prêt.
- Côté logiciel, #363 a mesuré que `bc250-uma-converge` est déjà en early-boot
  (`DefaultDependencies=no`, 120 ms après `local-fs.target`, durée 120 ms),
  que `llama-swap` (unité **utilisateur**) n'attend pas réellement
  `network-online.target` (écoute à 15,16 s, avant le carrier NIC à 17,57 s),
  que `NetworkManager-wait-online` coûte 3,371 s sur `multi-user.target` mais
  **0 s** sur le service, que Plymouth est en initrd/static et que les gros
  GGUF sont quasi contigus (2-32 extents) sur un `/var` à 97 %.
- #415 expose donc les leviers demandés **derrière des variables opt-in
  sûres**, en refusant de les activer par défaut quand #363 les a écartés ou
  laissés non démontrés. Seul changement de template par défaut :
  `llama-swap.service.j2` passe de `network-online.target` à
  `network.target` (sans gain mesurable, sans risque identifié).

## 1. Leviers implémentés, variables et défauts

Fichier defaults : `roles/bc250_node/defaults/main/40_cooling_and_power.yml`
(section « Leviers fast-boot (#415, audit lecture seule #363) »).
Tâches : `roles/bc250_node/tasks/fastboot.yml` (importé dans `main.yml`, tag
`fastboot`) ; handlers dans `roles/bc250_node/handlers/main.yml`.

| Levier #363 | Variable(s) | Défaut | Comportement par défaut | Décision #363 |
|---|---|---|---|---|
| L1/L2 CMOS/WoL | aucune (matériel) | — | hors périmètre #415 | Priorité 1/2 opérateur |
| L3 `GRUB_TIMEOUT` | `bc250_fastboot_grub_timeout_enabled`, `bc250_fastboot_grub_timeout` (0/1) | `false`, `1` | aucune écriture GRUB | **Écarté** : pas de `/etc/default/grub` (ostree), `grub.cfg` régénéré par bootupd avec `timeout=1`, gain ≤ 1 s, menu perdu |
| L4 `NetworkManager-wait-online` | `bc250_fastboot_mask_units` (liste vide ; seul `NetworkManager-wait-online.service` accepté) | `[]` | aucun masquage | **Non retenu en l'état** : -3,371 s sur `multi-user.target`, 0 s sur `llama-swap`/Nemotron, risque moyen (greenboot et autres services `network-online`) |
| L5 `plymouth` | aucune (retiré de la whitelist : `plymouth.service` n'existe pas sur Fedora/Bazzite ; unités réelles `plymouth-start.service`, `plymouth-quit-wait.service`…) | `[]` | aucun masquage | **Écarté** : unités `static`, `plymouth-start` 31 ms dans l'initrd, `plymouth-quit-wait` 27 ms, gain non démontré ; retrait de `rhgb` géré par bootupd ; entrée `plymouth.service` aurait été un no-op silencieux |
| L6 `greenboot` | aucune | — | — | **Écarté** : risque élevé (compteur de rollback vert) |
| L7 `bc250-uma-converge` plus tôt | `bc250_uma_converge_early_boot` | `false` | `Before=network-pre.target multi-user.target` (template actuel) | **Non retenu** : déjà `DefaultDependencies=no`, démarre 120 ms après `local-fs.target`, dure 120 ms ; gain max ≤ 1,2 s ; risque `/var` pas prêt pour `ATTEMPTS` |
| L8 Défrag Btrfs | `bc250_fastboot_btrfs_defrag_enabled`, `bc250_fastboot_btrfs_defrag_min_free_pct` | `false`, `20` | aucune défrag | **Écarté** : gros GGUF 2-32 extents, `/var` 97 % (16,29 Gio libres), gain attendu ~0, risque ENOSPC élevé |
| L8 Scheduler I/O | `bc250_fastboot_io_scheduler_enabled`, `bc250_fastboot_io_scheduler` | `false`, `"none"` | aucune règle udev | Aucun gain mesuré (NVMe jamais saturé) ; opt-in par prudence |
| L9 Cache shaders RADV | `bc250_fastboot_mesa_shader_cache_enabled`, `bc250_fastboot_mesa_shader_cache_dir` | `false`, `{{ bc250_llama_user_home }}/.cache/mesa_shader_cache` | env inchangé | **Rien à faire** : cache déjà persistant (24 Mio, 3807 fichiers, 0 modifié après boot), gain non mesuré |
| Réseau `llama-swap` | aucune (template par défaut) | `After/Wants=network.target` | nouveau comportement | Mesuré 0 s de gain ; unité utilisateur, bind `0.0.0.0:8080` sans attente réseau |

### 1.1 `llama-swap.service.j2`

`After=network-online.target` / `Wants=network-online.target` remplacés par
`After=network.target` / `Wants=network.target`, avec commentaire renvoyant à
#415/#363. #363 a montré que l'unité (utilisateur, `Linger=yes`) démarrait à
14,859 s et écoutait à 15,16 s, avant le lien NIC (17,574 s) et
`network-online.target` (17,832 s) : la cible était un no-op côté gestionnaire
utilisateur. Le bind `0.0.0.0:8080` n'a pas besoin de l'attente DHCP. Gain
mesuré : **0 s**. Rollback : remettre `network-online.target` dans le template.

### 1.2 `bc250-uma-converge.service.j2` (early-boot opt-in)

Sémantique conservée : script `files/bc250-uma-converge` **non modifié**
(détection VRAM 8192→512, reboot unique, idempotence, garde anti-boucle
`MAX_ATTEMPTS`/fenêtre 30 min/testées par `tests/test_uma_converge.py`),
`DefaultDependencies=no`, `After=local-fs.target systemd-remount-fs.service`,
`ConditionPathExists=/etc/bc250/uma-size`, `WantedBy=multi-user.target`.

- `bc250_uma_converge_early_boot: false` (défaut) : rendu identique au service
  déployé sur la carte (`Before=network-pre.target multi-user.target`).
- `true` (opt-in) : ajoute `Before=sysinit.target` tout en gardant
  `After=local-fs.target systemd-remount-fs.service` (nécessaire pour `/var` où
  vit `ATTEMPTS`, et pour que sysfs/amdgpu exposent la VRAM). Le service reste
  appelé par `multi-user.target` ; l'ordonnancement `Before=sysinit.target` le
  place avant `sysinit.target` dans la transaction. #363 L7 chiffre le
  démarrage à 10,826 s (120 ms après `local-fs.target` à 10,816 s) pour une
  durée de 120 ms : gain max **≤ 1,2 s** sur un boot à CMOS perdu, 0 s sur le
  boot 512 M. Risque non couvert : si la transaction ou un montage `/var`
  tardait, `ATTEMPTS` ou les lectures sysfs pourraient échouer. Pour cette
  raison, le mode reste **strictement désactivé par défaut**. Rollback :
  remettre `bc250_uma_converge_early_boot: false` et réappliquer `--tags memory`.

### 1.3 Tâches `tasks/fastboot.yml`

Toutes les tâches sont idempotentes et gardées par les variables ci-dessus,
sauf le retrait `state: absent` de la règle udev (idempotent, sans effet si
absente) :

- **GRUB** (bloc `when: bc250_fastboot_grub_timeout_enabled | bool`) : assert
  0/1, `lineinfile` sur `/etc/default/grub` (`create: true`, mode `0644`),
  notification du handler « Régénérer la configuration GRUB (fast-boot) » qui
  lance `/usr/bin/ujust regenerate-grub` (équivalent Bazzite de `update-grub`,
  déjà utilisé par `tasks/acpi.yml` ; `update-grub` n'existe pas sur l'image
  ostree). Le handler est gardé par la même variable et n'est notifié que si
  la ligne change. #363 L3 a écarté ce levier : à n'activer que dans une
  fenêtre acceptant la perte du menu et la réécriture par bootupd.
- **Masquage** (bloc `when: bc250_fastboot_mask_units | length > 0`) : assert
  limitant la liste à `NetworkManager-wait-online.service` ;
  `plymouth.service` est retiré de la whitelist car il n'existe pas sur
  Fedora/Bazzite (unités réelles `plymouth-start.service`,
  `plymouth-quit-wait.service`, `plymouth-quit.service`,
  `plymouth-switch-root.service`…) : l'y laisser aurait produit un no-op
  silencieux et #363 L5 l'a écarté. Lecture `systemctl list-unit-files
  --type=service`, regex `(?m)^([^ ]+[.]service)` qui capture le suffixe
  `.service` (indispensable pour que l'intersection avec la whitelist
  corresponde réellement), intersection avec les unités présentes (une absente
  est ignorée, pas d'échec), puis `systemd: masked=true, enabled=false,
  state=stopped`. La liste `bc250_headless_disable_services` n'est pas touchée
  (verrouillée par `tests/test_headless.py`).
- **Cache Mesa** (bloc `when: bc250_fastboot_mesa_shader_cache_enabled | bool`) :
  crée `bc250_fastboot_mesa_shader_cache_dir` (`0750`, propriétaire
  `bc250_llama_user`). L'activation écrit aussi
  `MESA_SHADER_CACHE_DIR=...` dans `templates/llama-server.env.j2` (fichier
  partagé par `llama-server.service` et `llama-swap.service` via
  `EnvironmentFile=/etc/bc250/llama-server.env`, donc hérité par les moteurs
  enfants). Ce template est rendu par `tasks/inference.yml` : activer avec
  `--tags inference,fastboot` (ou play complet) pour écrire l'environnement et
  notifier le redémarrage des unités.
- **Défrag Btrfs** (bloc `when: bc250_fastboot_btrfs_defrag_enabled | bool`) :
  lit `df -P -k` sur `bc250_models_dir`, refuse par `assert` si l'occupation
  dépasse `100 - bc250_fastboot_btrfs_defrag_min_free_pct` (défaut 20 % libre ;
  or #363 mesure `/var` à 97 % occupé, soit ~3,5 % libre : le garde-fou
  **refuse** sur la carte actuelle sauf abaissement explicite du seuil),
  énumère les `*.gguf` puis lance `btrfs filesystem defragment -f` sur chacun.
  Jamais lancée par défaut (#363 L8 : gain ~0, risque ENOSPC).
- **Scheduler I/O** (bloc `when: bc250_fastboot_io_scheduler_enabled | bool`) :
  assert sur `none|mq-deadline|kyber|bfq`, template
  `templates/bc250-fastboot-io-scheduler.rules.j2` vers
  `/etc/udev/rules.d/60-bc250-fastboot-io-scheduler.rules` (règle
  `ACTION=="add|change"`, `KERNEL=="nvme[0-9]n[0-9]"`,
  `ATTR{queue/scheduler}="{{ bc250_fastboot_io_scheduler }}"`), notification du
  handler « Recharger les règles udev (fast-boot) » (`udevadm control
  --reload-rules`). Désactivé, le fichier est retiré et le handler rechargé
  s'il a changé. La règle s'applique au prochain boot ou via un
  `udevadm trigger` manuel (non joué par le rôle).

## 2. Procédure d'activation, un levier à la fois

Prérequis communs : **ne rien activer avant stabilisation #359** (resets 0xCF9
non expliqués) et hors production, dans une fenêtre validée par l'opérateur,
avec accès SSH de secours. Chaque étape se fait seule, suivie d'une mesure et
d'un retour arrière si le résultat n'est pas celui attendu. Aucun réveil
automatique, aucun déploiement dans #415.

1. **Appliquer le rôle sans activer aucun levier** (défauts) : vérifier
   `ok`/`changed` limité au template `llama-swap.service` et au service
   `bc250-uma-converge` rendu identique. Le changement `network.target` est le
   seul effet par défaut.
2. **`NetworkManager-wait-online` seul** (le plus mesurable sur
   `multi-user.target`) : `bc250_fastboot_mask_units: [NetworkManager-wait-online.service]`,
   `--tags fastboot`, redémarrer dans la fenêtre, relever `systemd-analyze
   blame` et vérifier que `llama-swap` écoute et que `greenboot`/DHCP ne
   régressent pas. Rollback : remettre `[]`, `--tags fastboot`, `systemctl
   unmask NetworkManager-wait-online.service`.
3. **Plymouth** : non proposé. #363 L5 l'a écarté (gain non démontré, unités
   `static`/initrd, retrait de `rhgb` géré par bootupd) et `plymouth.service`
   n'existe pas sur Fedora/Bazzite (unités réelles `plymouth-start.service`,
   `plymouth-quit-wait.service`, `plymouth-quit.service`,
   `plymouth-switch-root.service`…). L'inscrire dans
   `bc250_fastboot_mask_units` aurait été un no-op silencieux ; il est retiré
   de la whitelist, ne rien activer pour Plymouth.
4. **GRUB timeout 0** (à éviter selon #363 L3) :
   `bc250_fastboot_grub_timeout_enabled: true`, `bc250_fastboot_grub_timeout: 0`
   (`--tags fastboot`). Vérifier `/etc/default/grub`, la régénération et le
   menu ; rollback : remettre `false` (ou `GRUB_TIMEOUT=1`), régénérer, ou
   restaurer la sauvegarde bootupd. Ne jamais éditer `grub.cfg` à la main.
5. **Cache Mesa explicite** : `bc250_fastboot_mesa_shader_cache_enabled: true`,
   `--tags inference,fastboot` ; vérifier le répertoire et l'environnement des
   processus enfants. Rollback : `false`, `--tags inference,fastboot`.
6. **Scheduler I/O** : `bc250_fastboot_io_scheduler_enabled: true`,
   `--tags fastboot`, reboot ou `udevadm trigger` ciblé ; vérifier
   `/sys/block/nvme0n1/queue/scheduler`. Rollback : `false` (retrait du fichier
   udev) puis reboot.
7. **Défrag Btrfs** : laisser `false`. Si un test est réellement voulu, libérer
   d'abord de l'espace (seuil 20 % par défaut), puis activer dans une fenêtre
   de maintenance sans modèle chargé. Rollback : aucun (opération in-place) ;
   ne jamais lancer sur `/var` à 97 %.
8. **Early `bc250-uma-converge`** : laisser `false` (#363 L7). Si testé :
   `bc250_uma_converge_early_boot: true`, `--tags memory`, reboot à CMOS perdu
   simulé uniquement dans une fenêtre dédiée ; vérifier `journalctl -b -u
   bc250-uma-converge`, `ATTEMPTS` et l'absence de boucle. Rollback : `false`,
   `--tags memory`.

## 3. Risques et rollback (synthèse)

- **GRUB** : `grub.cfg` est généré par bootupd, `/etc/default/grub` absent au
  départ ; une mise à jour de l'image peut réécrire le réglage. Perte du menu
  à `GRUB_TIMEOUT=0`. Rollback : variable `false`, régénération, sauvegarde du
  chargeur.
- **Masquage** : `NetworkManager-wait-online` retarde `multi-user.target` de
  3,371 s ; le masquer fait démarrer `greenboot-healthcheck` et les services
  dépendant de `network-online.target` avant DHCP/carrier (risque moyen #363).
  `plymouth` : gain non démontré, initrd non couvert, et `plymouth.service`
  inexistant sur Fedora/Bazzite (retiré de la whitelist). Rollback : liste vide
  et `systemctl unmask`.
- **Mesa** : répertoire possédé par `bc250-llm` en `0750` ; un cache
  inaccessible ferait retomber Mesa sur un cache éphémère (pas de blocage).
  Rollback : variable `false` et redémarrage des unités.
- **Btrfs defrag** : ENOSPC possible à 97 % ; le garde-fou d'espace libre
  refuse tant que le seuil n'est pas abaissé sciemment. Rollback impossible
  après écriture (seulement arrêt de la tâche).
- **Scheduler I/O** : réglage persistant sur le NVMe entier ; aucun gain
  attendu. Rollback : retrait de la règle udev et reboot/trigger.
- **Early uma-converge** : risque `/var`/`ATTEMPTS` ou lecture VRAM avant
  amdgpu ; le script anti-boucle reste la dernière garde. Rollback : template
  par défaut.
- **Aucun secret** dans les nouveaux fichiers ; aucun changement des chemins
  SELinux, des pins SHA256 ni des services vitaux.

## 4. Mesures différées (aucune mesure carte dans #415)

À relever dans une fenêtre validée opérateur **après stabilisation #359**, sur
la carte, avant/après activation de chaque levier :

- **`systemd-analyze time`** : à noter mais **pas** comme budget fiable (le
  « firmware 50,233 s » du boot 0 de #363 est contredit par les horodatages
  muraux). Relever aussi les ancres journal/`systemd-analyze plot --table` :
  début noyau, `local-fs.target`, `bc250-uma-converge`, `llama-swap`
  `listening`, lien NIC, `NetworkManager-wait-online`, `multi-user.target`.
- **Temps de chargement Qwen3.6** (`Qwen3.6-35B-A3B-UD-IQ2_XXS`, 10,76 Go) :
  intervalle `listening` de `llama-swap` -> `Health check passed` pour ce
  modèle, non mesuré dans #363 (seul Nemotron l'a été : 14,98-17,67 s ;
  Qwen3.6 : 20-33 s selon le ticket, non re-mesuré). Relever les bornes, sans
  conclure à un débit disque si la répartition lancement/init GPU/sonde n'est
  pas instrumentée.
- **Références #363** : 5 cycles reset -> modèle prêt = 101,1-137,2 s (moyenne
  124,4 s) ; noyau -> Nemotron prêt = 30,14 s ; `llama-swap` écoute à 15,16 s.
- **Après remplacement CR2032** (P0 opérateur, hors #415) : refaire 2-3 cycles
  prise coupée/rebranchée pour vérifier `Detected VRAM RAM=512M` et la RTC,
  puis comparer au même protocole.

## 5. Tests

`tests/test_fastboot.py` (texte sans dépendance, plus rendu Jinja/YAML
optionnel si `jinja2`/`pyyaml` sont présents) verrouille : défauts opt-in,
rendu des templates dans les deux modes, présence et garde des tâches,
whitelist de masquage (avec calcul réel de l'intersection sur une sortie
`systemctl list-unit-files` réaliste), handler GRUB, absence de changement par
défaut, et documentation. `tests/test_bc250_setup.py` agrège aussi ce module.
Aucune assertion existante n'est affaiblie.
