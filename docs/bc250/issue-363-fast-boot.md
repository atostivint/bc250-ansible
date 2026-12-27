# #363 - Fast-Boot et Cold-Start BC-250 : audit lecture seule et plan chiffré

Ticket Kanzo `at-bc250-ansible#363` (P1) - **audit en lecture seule, aucune modification
de la carte**, worktree `vibe/363-fast-boot` (base `origin/main` `fee9455`).
Aucun reboot, aucun cycle de prise, aucun `/admin/wake`, aucun arrêt/redémarrage de
service, aucune modification de `/etc/default/grub`, d'unité systemd, de gouverneur,
de fréquence/tension, de BIOS/CMOS, aucun montage ni sysctl persistant, aucun chargement
de modèle lourd. La carte servait la production (Nemotron-3.5-Bolt-E4B, `llama-swap`,
démarré à 09:36:03 EST) pendant toute la passe ; cette charge n'a pas été touchée.
Seule écriture : ce rapport et les relevés bruts sous `evidence/issue-363/`.
Aucun changement de rôle ni de template n'est justifié par les mesures (§7).

## 0. Résumé

1. **Le démarrage « lent » n'est pas dans userspace.** Sur le cycle mesuré
   (reset du 27/12 09:34:01 EST -> Nemotron prêt à 09:36:18.7), le noyau 7.2.15
   démarre en **15,16 s** jusqu'à `llama-swap` qui écoute, et le modèle par défaut
   est prêt **14,98 s** plus tard. Le reste, ce sont **deux POST + deux boots**
   imposés par la perte du CMOS (UMA 8192 M -> `bc250-uma-converge` -> reboot).
2. **Le premier boot après perte du CMOS coûte 43,7 à 80,7 s jusqu'à sa première
   ligne de journal, soit 42,1 à 79,1 s avant même le début du noyau** (le journal
   démarre ~1,6 s après le début du noyau), contre **16,7 à 18,4 s** jusqu'à la
   première ligne, soit **15,1 à 16,8 s avant le noyau**, pour le reboot chaud à
   512 M qui suit `bc250-uma-converge`. Sur 5 cycles complets reset -> modèle prêt :
   **101,1 à 137,2 s, moyenne 124,4 s**.
3. **`systemd-analyze time` annonce 50,233 s de « firmware » pour le boot courant :
   c'est faux** (contredit par les horodatages muraux : le noyau du boot 0 démarre
   à 09:35:48,58, soit 17,6 s après la dernière ligne du boot -1). Ce chiffre est
   probablement un résidu TSC/EFI à travers le reboot ; ne pas le prendre comme
   budget. La décomposition fiable est celle des §2.2–2.5.
4. **`GRUB_TIMEOUT` n'est pas réglable par Ansible ici** : pas de
   `/etc/default/grub` (image ostree Bazzite), GRUB 2.12 alimenté par `bootupd`,
   `grub.cfg` contient déjà `set timeout=1` (style menu). Gain maximal <= 1 s,
   au prix d'éditer un fichier régénéré par les mises à jour : **écarté**.
5. **`NetworkManager-wait-online` (3,371 s) et `greenboot-healthcheck` (3,768 s)
   retardent `multi-user.target`, pas `llama-swap`.** Le gestionnaire utilisateur
   `user@1002` démarre à 14,57 s et `llama-swap` écoute à 15,14 s, sans attendre
   `network-online.target`. Masquer `wait-online` ne gagne donc **0 s sur le
   service**, seulement ~3,4 s sur la complétion `multi-user.target`. Plymouth est
   `static` (intégré à l'initrd), pas un levier matériel.
6. **`bc250-uma-converge` est déjà en early-boot** (`DefaultDependencies=no`,
   `After=local-fs.target systemd-remount-fs.service`, `Before=network-pre.target
   multi-user.target`) et conforme au template. Il démarre à 10,826 s, **120 ms
   après `local-fs.target` (10,816 s)**, et dure **120 ms**. Le gagner plus tôt
   rapporterait <= 1,2 s sur le boot à CMOS perdu ; le coût réel est le **second
   boot complet**, pas ce service.
7. **WoL** : NIC Realtek RTL8168/8111 (`r8169`, `enp4s0`, 04:00.0), `Supports
   Wake-on: pumbg`, **`Wake-on: d` (désactivé)**, `power/wakeup=disabled`, pont
   parent `0000:00:15.1` `wakeup=enabled` (`PE21 S4` dans `/proc/acpi/wakeup`).
   Le NIC sait faire Magic Packet ; le S5 « doux » n'est **pas vérifié** (option
   BIOS, présence du 5VSB, PME depuis S5). Surtout, la carte dort actuellement par
   **coupure de prise** : plus de 5VSB, plus de CMOS/RTC.
8. **Pile CMOS faible confirmée** : `VBat = 2,03 V` relevé à 10:38 EST (nominal
   neuf 3,0 V). Les traces RTC d'un boot à froid (#359 boot -11) montrent
   2021-01-01 puis 16/10/2026. **Remplacer la CR2032 est le prérequis n°1** ;
   sans rétention CMOS/RTC, aucune solution logicielle ne supprime le double boot.
9. **GGUF/Btrfs** : les gros modèles ne sont **pas fragmentés** (Qwen3.6 : 2
   extents ; Nemotron : 7 ; GLM : 17 ; Muse : 32 ; seul Qwen3.5-4B : 138). `/var`
   est à **97 % (16,29 Gio libres)** : pas de défrag/balance à lancer, gain attendu
   ~0. Le cache de shaders RADV de `bc250-llm` est **persistant** : 24 Mio, 3807
   fichiers, **0 fichier modifié après le boot courant** (marqueur
   `radv_builtin_shaders` seul touché) — fait observé, cohérent avec un cache
   déjà alimenté, sans mesurer le temps de compilation. La borne
   `listening -> Health check passed` pour Nemotron (5,06 Go) est de 15,0–17,7 s :
   cet intervalle couvre le lancement de l'enfant et la sonde health, sans log
   enfant exploitable ici, donc seul le temps total est mesuré. Un débit
   équivalent de ~286–337 Mo/s serait cohérent avec ces bornes, mais reste une
   **hypothèse non instrumentée** : la répartition disque / init GPU / lancement
   / sonde n'est pas tranchée.
10. **Deep-idle 500 MHz @ 700 mV** : le point 500@700 existe dans `safe-points`
    mais la plage est bornée à **min = 1000 MHz**. La carte tournait en production
    pendant la passe (`sensors` PPT 70,76 W, avg 96,89 W ; hwmon `power1_average`
   89,25 W, `power1_input` 86,85 W ; edge 77–78 °C, VDDGFX 837–843 mV,
    SCLK 1170 MHz) : **aucune mesure au repos n'est disponible** et `bc250-plug`
    n'est pas accessible depuis la carte ni le PATH local. Protocole A/B proposé
    en §6, à n'exécuter **qu'après validation de #359** (aucun changement de
    tension/fréquence tant que les resets 0xCF9 ne sont pas expliqués).
11. **Objectifs du ticket** : les mesures ne permettent pas de promettre < 30 s
    par les seuls leviers de boot. Même sans aucun POST, il s'écoule déjà
    **30,14 s du démarrage noyau à Nemotron prêt**. Avec une CR2032 saine et un
    démarrage à chaud/veille (POST estimé 14–18 s, non mesuré en S5), on vise
    **~45–48 s**, pas < 30 s ; pour < 30 s il faudrait aussi réduire le chargement
    du modèle ou définir « prêt » comme l'API qui écoute (15,16 s après noyau).
    Sans rétention CMOS, le plancher mesuré reste **101–137 s** : aucun chemin
    logiciel pur < 50 s n'est démontré (§8).

## 1. Méthode, périmètre, preuves

- SSH lecture seule : `ssh -o IdentityAgent=none -o BatchMode=yes -o ConnectTimeout=10 bc250`,
  `sudo -n` uniquement pour des lectures root (unités, `grub.cfg`, `btrfs`, `filefrag`,
  `du`). Aucune écriture hors de `/tmp/sdplot-boot0.svg` (créé puis supprimé) et
  des fichiers de travail locaux au worktree.
- Tous les horodatages sont en **EST (UTC-5)** comme le journal de la carte ;
  `date -u` au moment des relevés : 2026-12-27T15:38:02Z.
- Relevés bruts et scripts reproduits : `evidence/issue-363/01-systemd-analyze.txt`
  à `15-llama-child.txt`, scripts `s02.sh`–`s15.sh`.
- Format des preuves : `[monotone]` du journal (`short-monotonic`, base = début
  noyau), horodatages ISO (`short-iso-precise`), table `systemd-analyze plot --table`.

## 2. Décomposition chiffrée du démarrage

### 2.1 Pourquoi `systemd-analyze time` est inutilisable ici

Boot 0 (`789e3b01`, 512 M, courant) :

```
Startup finished in 50.233s (firmware) + 4.248s (loader) + 1.386s (kernel)
  + 7.119s (initrd) + 13.100s (userspace) = 1min 16.088s
multi-user.target reached after 13.098s in userspace.
```

Horodatages muraux correspondants (`07-grub-timeline.txt`, `10-boot-detail.txt`) :

| Ancre | Valeur |
|---|---|
| Boot -1 dernière ligne journal | 09:35:32.602402 (`Journal stopped`, monotone 11.992) |
| Boot 0 première ligne journal | 09:35:50.201644 (`Linux version`, monotone 1.617631) |
| Début noyau boot 0 (première ligne - monotonie) | **09:35:48.584** |
| `llama-swap` « listening » | 09:36:03.742 (monotone 15.158) |
| Nemotron « Health check passed » | 09:36:18.726 (monotone 30.142) |

Si le « firmware » avait duré 50,233 s et le loader 4,248 s (54,48 s avant le
noyau), le firmware du boot 0 aurait commencé vers **09:34:54** (09:35:48,584
- 54,48 s), soit **avant même le début du noyau du boot -1** (09:35:20,61) et sa
fin (09:35:32,60) : le boot -1 se serait déroulé pendant le firmware du boot 0.
C'est impossible. Le boot 0 réel depuis son démarrage noyau jusqu'à Nemotron prêt
dure **30,14 s** (15,16 s jusqu'à l'écoute + 14,98 s jusqu'à la sonde health
réussie), pas 76 s.
`systemd-analyze time` est donc écarté pour le budget ; les chiffres ci-dessous
viennent du journal et de la table `plot --table`.

### 2.2 Cinq cycles complets « reset brutal -> modèle prêt »

Départ = dernière ligne du journal avant le reset (arrêt brutal sans
`systemd-shutdown`) ; arrivée = « Health check passed » de Nemotron dans le boot
512 M convergent. Source : `10-boot-detail.txt` + `12-power-sensors.txt`.

| Cycle (boots) | Derniere ligne avant reset | Modele pret | Duree totale |
|---|---|---|---:|
| -10 -> -8 | 09:01:20.522 | 09:03:31.566 | **131,0 s** |
| -8 -> -6 | 09:09:13.517 | 09:10:54.588 | **101,1 s** |
| -6 -> -4 | 09:17:06.568 | 09:19:11.564 | **125,0 s** |
| -4 -> -2 | 09:26:04.425 | 09:28:12.083 | **127,7 s** |
| -2 -> 0 | 09:34:01.542 | 09:36:18.726 | **137,2 s** |

Moyenne **124,4 s** (101–137 s). C'est le « cold start » tel que mesuré côté
journal ; le ticket parle de ~110 s, même ordre de grandeur (la définition et
l'instant de départ côté passerelle ne sont pas accessibles depuis la carte).

### 2.3 Le surcoût dominant : le premier POST après perte du CMOS

Écart entre la dernière ligne du boot précédent et la **première ligne du boot
suivant**. La première ligne du journal arrive ~1,6 s **après** le début du noyau
(monotone 1,58–1,63 s) : les écarts ci-dessous sont donc mesurés jusqu'à la
première ligne, pas jusqu'au début du noyau. Équivalents avant le noyau :
**42,1–79,1 s** pour les boots 8192 M, **15,1–16,8 s** pour les boots 512 M
(`07-grub-timeline.txt`, `10-boot-detail.txt`).

| Transition | Type | Écart jusqu'à la 1re ligne |
|---|---|---:|
| -10 -> -9 | après reset, 8192 M (CMOS perdu) | **72,0 s** |
| -9 -> -8 | reboot chaud post-convergence, 512 M | **18,2 s** |
| -8 -> -7 | après reset, 8192 M | **43,7 s** |
| -7 -> -6 | reboot chaud, 512 M | **17,6 s** |
| -6 -> -5 | après reset, 8192 M | **66,7 s** |
| -5 -> -4 | reboot chaud, 512 M | **18,4 s** |
| -4 -> -3 | après reset, 8192 M | **69,8 s** |
| -3 -> -2 | reboot chaud, 512 M | **16,7 s** |
| -2 -> -1 | après reset, 8192 M | **80,7 s** |
| -1 -> 0 | reboot chaud, 512 M | **17,6 s** |

- Boots à **8192 M** (premier boot après perte du CMOS) : **43,7–80,7 s**
  jusqu'à la première ligne du journal, soit **42,1–79,1 s avant le noyau**
  (moyenne ~65,0 s avant le noyau ; ~66,6 s jusqu'à la première ligne). Cet
  écart inclut le POST (mémoire UMA 8 Gio à entraîner ?) + GRUB (timeout 1 s +
  chargement noyau/initrd, mesuré 4,25 s pour le boot 0).
- Boots à **512 M** (reboot chaud déclenché par `uma-converge`) : **16,7–18,4 s**
  jusqu'à la première ligne, soit **15,1–16,8 s avant le noyau**, **y compris**
  la fin du shutdown, le POST et GRUB.
- Le boot à 8192 M est signalé par `Detected VRAM RAM=8192M` (contrôle
  `DETECTED_VRAM`, §`09-llamaswap-rtc.txt`) ; aucun boot 512 M ne dépasse 16,8 s
  avant le noyau (18,4 s jusqu'à la première ligne). La différence est donc bien
  corrélée au split CMOS par défaut, pas à la seule opposition reset/chaud.
- Réserve : aucun horodatage de mise sous tension par la prise n'est disponible
  dans cette passe ; les 5 cycles ci-dessus partent tous d'un **reset** (fin de
  journal), pas d'un `plug on`. Un POST après coupure de prise peut différer
  (probablement plus proche de 42 s que de 79 s avant le noyau) : à mesurer côté
  passerelle.

### 2.4 Boot -1 (`5b73b32c`, 8192 M, boot « perdu ») : 12,0 s jusqu'au reboot

Source : `04-journal-boot.txt`, `07-grub-timeline.txt`, `10-boot-detail.txt`.

| Étape | Temps monotone | Mur |
|---|---:|---|
| Début noyau (déduit) | 0 | 09:35:20,61 |
| `Linux version` (journald) | 1,596 s | 09:35:22,21 |
| `amdgpu` `Detected VRAM RAM=8192M` | ~7,24 s | ~09:35:27,85 |
| `Starting bc250-uma-converge.service` | 11,756 s | ~09:35:32,36 |
| `uma-converge: VRAM 8192M -> 512M : redémarrage pour appliquer` | 11,757 s | ~09:35:32,36 |
| `systemd-shutdown[1]: Syncing filesystems...` | 11,964 s | ~09:35:32,57 |
| `Journal stopped` | 11,992 s | 09:35:32,602 |
| Boot suivant : noyau | — | 09:35:48,584 |

Le service a donc consommé **~1 ms** pour décider puis ~0,2 s de shutdown propre.
La perte du CMOS coûte en moyenne **~65 s avant le noyau à 8192 M** (42,1–79,1 s),
plus ce boot de 12 s, plus **~15–17 s avant le noyau** au boot 512 M, soit
**~92–94 s avant le noyau utilisable**, contre ~15–17 s s'il n'y avait qu'un seul
boot 512 M.

### 2.5 Boot 0 (`789e3b01`, 512 M) : 30,14 s du noyau à Nemotron prêt

Table `systemd-analyze plot --table` (base = début noyau ; `10-boot-detail.txt`)
et journal utilisateur (`06-user-units-logs.txt`, `09-llamaswap-rtc.txt`).

| Étape | Temps | Cumul | Commentaire |
|---|---:|---:|---|
| Début noyau | 0 | 0 | |
| initrd (systemd initrd -> switch-root) | 1,59 -> 7,33 s | | `initrd-switch-root.service` achevé 9,592 s |
| `local-fs.target` | 10,816 s | 10,82 | atteint avant la fin de `systemd-udev-settle` (9,922 -> 11,768 s), qui tourne en parallèle et n'est pas dans la chaîne critique |
| `bc250-uma-converge.service` | 10,826 -> 10,946 s | 10,95 | **120 ms**, « déjà à 512M » |
| `sysinit.target` / `basic.target` | 13,444 / 13,540 s | 13,54 | |
| `NetworkManager.service` | 14,054 -> 14,456 s | 14,46 | `network.target` 14,457 |
| `user-runtime-dir@1002` | 14,166 -> 14,226 s | | `Linger=yes` (bc250-llm) |
| `user@1002.service` | 14,571 -> 14,853 s | 14,85 | |
| `llama-swap.service` démarré (user) | 14,859 s | 14,86 | |
| `llama-swap` « listening on :8080 » | 15,142–15,158 s | **15,16** | 09:36:03,742 |
| lien NIC `carrier: link connected` (NM) | 17,574 s | | |
| `NetworkManager-wait-online` terminé | 17,831 s | | 3,371 s depuis 14,459 |
| `greenboot-healthcheck` | 17,834 -> 21,603 s | | 3,768 s |
| `multi-user.target` | 21,604 s | 21,60 | 09:36:10,2 |
| Nemotron « Health check passed » | 30,142 s | **30,14** | 09:36:18,726 |

Chaîne critique de `multi-user.target` (boot 0) :

```
multi-user.target @21.604s
└─greenboot-healthcheck.service @17.834s +3.768s
  └─network-online.target @17.832s
    └─NetworkManager-wait-online.service @14.459s +3.371s
      └─NetworkManager.service @14.054s +401ms
        └─basic.target @13.540s
          ...
          └─systemd-resolved.service @1.298s +3.639s (initrd)
```

**`llama-swap` n'est pas dans cette chaîne** : c'est une unité utilisateur
(`~/.config/systemd/user/llama-swap.service`), lancée par `user@1002` sur
`Linger=yes` ; son `After=network-online.target` s'applique dans le gestionnaire
utilisateur où cette cible est un no-op. Preuve : `user@1002` actif à 14,853 s,
`llama-swap` à 14,859 s, écoute à 15,16 s — avant le lien NIC (17,574 s) et
`network-online.target` (17,832 s). La clé SSH/`sshd.service` est active à
14,488 s (avant `multi-user.target`), ce qui explique qu'on puisse administrer la
carte avant la complétion « boot » formelle.

### 2.6 Chargement du modèle (après écoute de llama-swap)

Bornes répétées « listening -> Health check passed » pour le modèle par défaut
**Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL** (5 060 482 240 octets) qui est chargé
automatiquement au démarrage par `llama-swap` (`12-power-sensors.txt`,
`15-llama-child.txt`) :

| Boot | listening | Health check passed | Durée |
|---|---:|---:|---:|
| -8 (`2a471176`) | 09:03:13,895 | 09:03:31,566 | **17,67 s** |
| -6 (`337ce12f`) | 09:10:38,584 | 09:10:54,588 | **16,00 s** |
| -4 (`20b82659`) | 09:18:54,689 | 09:19:11,564 | **16,87 s** |
| -2 (`26c37efe`) | 09:27:54,741 | 09:28:12,083 | **17,34 s** |
| 0 (`789e3b01`) | 09:36:03,742 | 09:36:18,726 | **14,98 s** |

Soit **14,98–17,67 s** pour l'intervalle écoute -> sonde health réussie. Ce sont
des **bornes**, pas une mesure du temps de chargement du modèle : l'intervalle
englobe le lancement du processus enfant, son initialisation et la sonde `health`
de `llama-swap`. Aucun log enfant n'est disponible pour ce boot
(`15-llama-child.txt` : `BOOT0_CHILD_COUNT=0` ; `14-llama-server-load.txt`
vide) : la part revenant à la lecture disque, à l'init GPU, au lancement ou à la
sonde n'est pas instrumentée. La conversion ~286–337 Mo/s pour 5,06 Go suppose
que tout l'intervalle soit de la lecture disque ; c'est une **hypothèse non
instrumentée**, pas un débit mesuré. Les gros modèles (Qwen3.6 10,76 Go, Muse
12,44 Go, GLM 12,91 Go) ne sont pas chargés par cette passe ; le ticket retient
**20–33 s** pour leur chargement, non re-mesuré ici. Des écarts plus larges (9 à
45 s) sont visibles sur d'autres invocations dans le journal (ex.
00:30:12->00:30:57 = 44,6 s, 01:49:36->01:49:45 = 9,1 s) : la variabilité est
réelle mais sa cause n'est pas tranchée ici.

## 3. Leviers de démarrage chiffrés

| # | Levier | Gain mesuré / borne | Risque | Effort | Prérequis opérateur | Décision |
|---|---|---|---|---|---|---|
| L1 | **Rétention CMOS/RTC** (CR2032 saine) avec coupure de prise | Supprime le boot 8192 M + `uma-converge` : **-42,1 à -79,1 s avant le noyau** (POST + GRUB ; 43,7–80,7 s jusqu'à la première ligne) + **-12,0 s de boot** + boot 512 M (déjà compté dans le boot suivant). Ramène 101–137 s à **~45–48 s** (POST chaud 14–18 s + 30,14 s). | Faible (matériel) | Achat/pose CR2032 | Oui : remplacer la pile, vérifier `VBat` ~3,0 V, re-mesurer 3 cycles | **Priorité 1** |
| L2 | **S5 doux + WoL Magic Packet** (garde 5VSB, CMOS/RTC) | Même gain que L1 si CMOS conservé ; à la place de la coupure de prise. `Wake-on: g` possible (`pumbg`), mais non testé en S5. | Moyen : dépend BIOS/5VSB/PME S5 ; configuration `ethtool -s ... wol g` à faire | 1 fenêtre opérateur | Oui : autoriser une extinction S5 et une trame Magic Packet sur le LAN ; vérifier l'option BIOS | **Priorité 2** (après pile) |
| L3 | **`GRUB_TIMEOUT=0/1`** | Déjà `timeout=1` / `timeout_style=menu` dans `/boot/grub2/grub.cfg` (généré par bootupd ; pas de `/etc/default/grub`). Gain max **<= 1 s**. | Élevé pour le gain : fichier régénéré à chaque MAJ, accès menu perdu | Élevé/inutile | Aucun, mais hors logique Ansible | **Écarté** |
| L4 | **Masquer `NetworkManager-wait-online.service`** | **-3,371 s** sur `multi-user.target` (14,459 -> 17,831 s) ; **0 s** sur `llama-swap` et Nemotron (15,16/30,14 s). | Moyen : services qui s'appuient sur `network-online.target` (greenboot, etc.) démarreront avant DHCP/carrier | Faible | Décision opérateur ; à tester dans une fenêtre avec `systemd-analyze` | **Non retenu en l'état** (gain service nul) |
| L5 | **Désactiver `plymouth`** | Unités `static` (pas `enabled`) ; `plymouth-start` 31 ms dans l'initrd ; `plymouth-quit-wait` 27 ms à 14,586 s. Gain réel non démontré. | Faible | Faible | Retrait de `rhgb` de la cmdline (gérée par bootupd) | **Écarté** |
| L6 | **Désactiver `greenboot-healthcheck`** | **-3,768 s** sur `multi-user.target` (17,834 -> 21,603 s) ; **0 s** sur le service. | Élevé : plus de compteur de rollback vert | Faible | Non recommandé | **Écarté** |
| L7 | **`bc250-uma-converge` plus tôt** (`After=`) | Déjà `DefaultDependencies=no`, démarre 120 ms après `local-fs.target`, durée 120 ms. Gain max **<= 1,2 s** sur un boot à CMOS perdu ; 0 s sur le boot 512 M. | Moyen : /var pas encore prêt pour `ATTEMPTS` | Faible | Essai unité jetable (le ticket le permet) mais gain négligeable | **Non retenu** |
| L8 | **Défrag GGUF / Btrfs** | Extents : Qwen3.6 **2**, Nemotron **7**, GLM **17**, Muse **32**, Qwen3.5-4B **138**. `/var` 97 % (16,29 Gio libres). Gain attendu **~0**, non mesuré. | Élevé : balance/défrag à 97 % plein (ENOSPC), I/O inutile | Élevé | — | **Écarté** |
| L9 | **Cache shaders RADV** | Persistant et sans écriture post-boot : 24 Mio / 3807 fichiers, **0** fichier écrit après 09:35 ; marqueur seul côté `radv_builtin_shaders`. Fait observé, cohérent avec un cache déjà alimenté ; le temps de compilation shader n'est pas mesuré et le gain restant est **non mesurable ici**. | Faible | Faible | — | **Rien à faire** |
| L10 | **Chargement du modèle** (borne écoute -> health : Nemotron 14,98–17,67 s ; lourds 20–33 s ticket) | Levier restant le plus gros après le double boot, mais hors boot OS : suppose modèle plus petit, chargement paresseux/déféré, ou préchauffage. La borne inclut lancement enfant + sonde health ; répartition non instrumentée. Non chiffré ici. | À évaluer | Élevé | Charger un modèle lourd = fenêtre de maintenance | **Étude ultérieure** |
| L11 | **Deep-idle 500 MHz @ 700 mV** | N'affecte pas le temps de boot ; économie d'énergie au repos **non mesurée**. | Tension/fréquence tant que #359 ouvert | Moyen | Protocole §6 après #359 | **Plus tard** |

Cohérence rôle/carte : `bc250-uma-converge.service` déployée (`systemctl cat`)
est identique au template `roles/bc250_node/templates/bc250-uma-converge.service.j2`
(`DefaultDependencies=no`, `After=local-fs.target systemd-remount-fs.service`,
`Before=network-pre.target multi-user.target`, `WantedBy=multi-user.target`) ;
`/etc/cyan-skillfish-governor-smu/config.toml` est identique aux valeurs de
`defaults/main/40_cooling_and_power.yml` (`min=1000`, `max=1850`, rampe 1/50/60,
safe-points 500@700 … 1850@930, 2000@960). Aucune dérive de rôle à corriger.

## 4. WoL S5, CMOS et pile CR2032

Relevés (`03-net-wol.txt`, `12-power-sensors.txt`) :

```
04:00.0 Ethernet controller: Realtek RTL8111/8168/8211/8411 (rev 15), r8169
enp4s0  UP  192.168.59.240/16  MAC a8:a1:59:b5:37:83
ethtool enp4s0: Speed 1000Mb/s, Supports Wake-on: pumbg, Wake-on: d
/sys/bus/pci/devices/0000:04:00.0/power/wakeup = disabled
/sys/bus/pci/devices/0000:00:15.1/power/wakeup = enabled   (pont PCIe parent)
/proc/acpi/wakeup: PE21 S4 *enabled  pci:0000:00:15.1 ; PE20 S4 *enabled pci:0000:00:15.0
dmesg: ACPI: PM: (supports S0 S4 S5) ; /sys/power/state = freeze mem disk
rtc_cmos: RTC can wake from S4
```

- **Le NIC supporte le Magic Packet** (`g` dans `Supports Wake-on: pumbg`),
  mais il est actuellement **désactivé** (`Wake-on: d`, `power/wakeup=disabled`).
  Le pont PCIe parent (`00:15.1`, `PE21`) est autorisé à réveiller depuis S4.
- **ACPI annonce S0/S4/S5, pas de S3** ; le rôle masque déjà `sleep/suspend/
  hibernate` (`tasks/power.yml`, firmware ne tient pas S3). Un S5 « doux »
  (`systemctl poweroff`, alimentation secteur maintenue) laisse normalement le
  **5VSB** au NIC, condition nécessaire au WoL S5. Deux inconnues à lever par
  l'opérateur : (a) la carte/PSU fournit-elle bien un 5VSB en S5 ? (b) le BIOS
  AMI P3.00 active-t-il « Power On by PCIe/Onboard LAN » depuis S5 ? Le tableau
  `/proc/acpi/wakeup` ne mentionne que S4 pour le pont : le S5 n'est donc
  **pas prouvé**, seulement supporté côté NIC.
- **La coupure de prise actuelle interdit le WoL** (plus de 5VSB) et **efface
  le CMOS** (UMA 8192 M) et la RTC (#359 : boot à froid revenu au 16/10/2026,
  puis remis à 2021-01-01 par le noyau, `09-llamaswap-rtc.txt`). Avec une CR2032
  saine, une coupure de prise peut aussi conserver CMOS/RTC (la pile alimente le
  RTC/CMOS SRAM) : c'est le levier L1, à vérifier après remplacement.
- **Pile** : `VBat = 2,03 V` (NCT6686) le 27/12 à 10:38 EST, comme dans #359
  (2,03 V). Une CR2032 neuve est à ~3,0 V ; 2,03 V est faible, proche du seuil
  de perte. **Remplacer la pile** est recommandé et hors périmètre de cette
  passe. Vérifier ensuite `sensors | grep VBat` (~3 V) et refaire 2–3 cycles
  prise coupée/rebranchée pour confirmer que l'UMA 512 M et l'heure tiennent.

Protocole ultérieur (non exécuté) : (1) poser une CR2032 neuve ; (2) vérifier
`VBat` et 2 cycles froids avec `Detected VRAM RAM=512M` au boot et RTC correct ;
(3) si WoL S5 souhaité : sauvegarder l'état, `ethtool -s enp4s0 wol g`, rendre
`/sys/bus/pci/devices/0000:04:00.0/power/wakeup` = `enabled` (unité udev ou
`systemd-networkd`/NM réglage), vérifier dans le BIOS l'option de réveil PCIe/LAN,
`systemctl poweroff`, envoyer une trame Magic Packet depuis le LAN, vérifier le
réveil et la conservation CMOS/RTC ; sinon revenir à la configuration actuelle.

## 5. Chargement GGUF, Btrfs, cache de shaders

Relevés : `11-storage-shaders.txt`, `12-power-sensors.txt`.

| GGUF (`/var/lib/bc250/models/`) | Taille | Extents `filefrag -v` |
|---|---:|---:|
| Qwen3.6-35B-A3B-UD-IQ2_XXS.gguf | 10 756 586 464 o (10,02 Gio) | **2** |
| Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M.gguf | 12 438 030 432 o (11,58 Gio) | **32** |
| GLM-4.7-Flash-UD-IQ3_XXS.gguf | 12 907 368 800 o (12,02 Gio) | **17** |
| NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf | 5 060 482 240 o (4,71 Gio) | **7** |
| Qwen3.5-4B-Q6_K.gguf | 3 525 956 768 o (3,28 Gio) | 138 |

- Btrfs `/var` (subvol `var`, montage `rw,relatime,seclabel,ssd,discard=async,
  space_cache=v2,subvolid=258`, pas de compression) : device 463,17 Gio,
  **utilisé 444,06 Gio**, **libre estimé 16,29 Gio**, `df -h` **97 %** ;
  data single total 457,16 Gio / utilisé 440,87 Gio ; metadata DUP 3,00 Gio /
  1,59 Gio ; `fstrim.timer` actif, pas de `btrfs-balance.timer`.
- Conclusion fragmentation : les gros GGUF sont en **2 à 32 extents**, donc
  quasi contigus ; le petit Qwen3.5-4B a 138 extents mais pèse 3,5 Go. Le gain
  d'un défrag est **non mesuré et attendu négligeable** ; `btrfs balance` ou
  défrag à 97 % plein est déconseillé (risque ENOSPC, I/O inutile). Ne rien lancer.
- Chargement : la seule borne mesurée est l'intervalle écoute -> sonde health,
  **14,98–17,67 s** pour Nemotron (5,06 Go). Il inclut le lancement de l'enfant,
  son initialisation et la sonde `health` de `llama-swap` ; aucun log enfant
  n'est exploitable pour ce boot (`15-llama-child.txt` : `BOOT0_CHILD_COUNT=0` ;
  `14-llama-server-load.txt` vide). La répartition disque / init GPU / lancement
  / sonde n'est donc **pas instrumentée** et on ne tranche pas entre ces causes.
  L'équivalent **~286–337 Mo/s** (et ~326–538 Mo/s pour les lourds à 20–33 s du
  ticket) suppose que tout l'intervalle soit de la lecture séquentielle : c'est
  une hypothèse cohérente avec un lien NVMe par ailleurs dégradé à 5 GT/s x2
  (#359), pas une mesure de débit. Les 2–32 extents des gros GGUF ne sont qu'un
  indice contre la fragmentation, pas une preuve de cause.
- Cache shaders de `bc250-llm` (uid 1002) : pas de `MESA_SHADER_CACHE_DIR` dans
  `/etc/bc250/llama-server.env` ni dans l'environnement du `llama-server` en
  cours (`LD_LIBRARY_PATH`, `GGML_VK_VISIBLE_DEVICES=0` seulement) -> Mesa utilise
  le défaut `~/.cache/mesa_shader_cache` = `/var/home/bc250-llm/.cache/mesa_shader_cache`
  (sur `/var`, persistant). Contenu : **24 Mio, 3807 fichiers**, `index` daté du
  01:48, `marker` du 09:03 ; `radv_builtin_shaders` : **2,4 Mio, 102 fichiers**,
  mtime Oct 31, `marker` du 09:03. **Aucun fichier** de `mesa_shader_cache`
  modifié après 09:35 (boot courant) ; 1 seul fichier (marqueur) côté
  `radv_builtin_shaders`. C'est le **fait démontré** : le cache persiste et n'a
  pas été réécrit pendant le boot/chargement, ce qui est cohérent avec un cache
  déjà alimenté. Le temps de compilation shader lui-même n'est pas mesuré et
  l'absence d'écriture ne prouve pas à elle seule qu'aucune compilation n'a eu
  lieu. Gain d'un réglage cache : **non démontré** ; pas de benchmark lourd ni de
  compilation provoquée.

## 6. Deep-idle 500 MHz @ 700 mV

Configuration actuelle (`/etc/cyan-skillfish-governor-smu/config.toml`, conforme
au rôle) : plage `[frequency-range] min = 1000, max = 1850` MHz ; cible de charge
0,65/0,50 ; throttle 85 °C / reprise 75 °C ; rampe 1/50/60 ; safe-points :
500@700, 1000@800, 1175@850, 1500@900, 1600@910, 1700@920, 1850@930, 2000@960.
**Le point 500@700 est dans la table mais inatteignable** tant que `min = 1000`.
État observé pendant la production (27/12 10:38 EST, Nemotron actif, **pas au
repos**) : `edge 77–78 °C`, `Tctl 79,1 °C`, `vddgfx 837–843 mV`,
`vddnb 1,09–1,11 V`, `freq1_input 1 170 MHz` (pstate 1) ; `sensors` PPT
**70,76 W** (avg 96,89 W) ; hwmon `power1_average` **89,25 W**, `power1_input`
86,85 W ; PWM 227, canal **Pump Fan** 2097 tr/min (`fan1_input=0`) ; garde-fou
`throttled=0 cap_mhz=1850` ; ACPI/PPT ne mesure que le SoC, pas la prise.
`bc250-plug` est absent de la carte (`which`
échoue) et du PATH local de la session : **aucune puissance secteur ni état de
prise n'est disponible dans cette passe**. Aucune mesure au repos n'a donc été
faite, et aucune fréquence/tension n'a été modifiée.

Estimation d'économie : **non quantifiée**. PPT au repos à 1000 MHz n'est pas
mesuré (la carte était en service) ; on ne peut pas donner de watts crédibles
sans mesure A/B. Le seul intérêt est le repos (desktop/console, sans modèle
chargé), pas le cold start.

Protocole A/B proposé (à faire **après validation de #359**, car toucher la
tension/fréquence avant serait risqué vu les resets 0xCF9) :

1. Prérequis : maintenance passerelle (`POST /admin/maintenance`, drain,
   `active_requests=0`), arrêt de `llama-swap` selon la pratique #285, aucune
   autre charge GPU/bench, accès SSH de secours, sauvegarde de
   `/etc/cyan-skillfish-governor-smu/config.toml`, fenêtre hors production.
2. Instrumentation 1 Hz vers un fichier persistant (survit au reboot) :
   `edge`, `Tctl`, `vddgfx`, `vddnb`, `freq1_input`, `power1_average`/
   `power1_input`, PWM/RPM, `MemAvailable`, `/run/bc250-thermal.state`, plage
   D-Bus `Range/Current` ; plus si possible la puissance de la prise via
   `bc250-plug`/webhook gateway (seule mesure du système complet).
3. A/B/A : (A) référence `min=1000,max=1850` au repos 5 min après 2 min de
   stabilisation ; (B) `min=500,max=1850` (le safe-point 500@700 existant) même
   protocole ; (A) retour. Pour chaque phase : moyenne/médiane/min/max de
   `power1_average`, `vddgfx`, `freq1_input`, températures. Critère d'arrêt :
   reset, throttle, température edge > 85 °C, ou comportement anormal.
4. Ne pas lancer deux variantes en parallèle ; un reset = arrêt et analyse des
   journaux. Ne jamais descendre sous 700 mV sans table validée. Revenir à A
   si B n'apporte pas un gain mesurable et reproductible.

## 7. Changements candidats dans le rôle

**Aucun.** Justification :

- GRUB : `timeout=1` est déjà dans un `grub.cfg` généré par `bootupd` sans
  `/etc/default/grub` ; un paramètre Ansible n'aurait pas de point d'application
  propre et resterait <= 1 s.
- Unité early-boot : `bc250-uma-converge` est déjà en `DefaultDependencies=no`,
  lancée à 10,83 s, dure 120 ms ; aucune variable candidate n'apporte de gain
  significatif et le risque `/var` non monté n'est pas justifié.
- Masquage `NetworkManager-wait-online` : gain nul sur le service prêt ; à ne pas
  glisser dans `bc250_headless_disable_services` sans décision d'exploitation
  (la liste est verrouillée par `tests/test_headless.py` à dessein).
- Deep-idle : paramètre de gouverneur, interdit tant que #359 n'est pas validé.

Templates et défauts existants relus et trouvés cohérents avec l'état déployé :
`40_cooling_and_power.yml` (`bc250_uma_converge`, `bc250_governor_*`),
`bc250-uma-converge.service.j2`, `llama-swap.service.j2` ; aucun correctif de
rôle n'est donc proposé ici.

## 8. Plan d'actions ordonné et objectifs réalistes

1. **P0 - Remplacer la CR2032** (opérateur), vérifier `VBat ~3,0 V`, puis
   2–3 cycles prise coupée/rebranchée avec contrôle `Detected VRAM RAM=512M` et
   RTC correcte. Objectif : supprimer le boot 8192 M + `bc250-uma-converge`.
   Gain mesuré attendu : **-42,1 à -79,1 s avant le noyau (POST + GRUB) +
   -12,0 s de boot ~= -54 à -91 s**, soit un cold start ramené de **101–137 s à
   ~45–48 s** (POST d'un seul boot 512 M : 14–18 s mesuré à chaud + 30,14 s
   noyau->Nemotron prêt).
2. **P0 - Définir la métrique de « prêt »** : côté passerelle, est-ce le port
   HTTP `llama-swap` (15,16 s après noyau) ou le modèle chargé (30,14 s) ?
   Sans cette précision, l'objectif < 30 s n'a pas de sens : le noyau seul ->
   modèle prêt est déjà 30,14 s.
3. **P1 - Tester S5 doux + WoL** (si on ne veut pas dépendre uniquement de la
   pile, ou pour comparer) : `ethtool -s enp4s0 wol g`, `power/wakeup` du NIC,
   option BIOS, `systemctl poweroff`, Magic Packet depuis le LAN. Vérifier
   rétention CMOS/RTC et latence de réveil. Non exécuté ici.
4. **P1 - Instrumenter la prise** (`bc250-plug`) pour mesurer plug-on -> SSH/
   health et la consommation S5/repos. Les logs prise ne sont pas dans le
   périmètre de cette passe.
5. **P2 - Si l'objectif < 30 s est maintenu** : il faut réduire le temps jusqu'à
   la sonde health du modèle (borne écoute -> health : 14,98–17,67 s pour
   Nemotron ; 20–33 s pour les lourds, ticket) et/ou le boot utilisateur
   (15,16 s jusqu'à l'écoute). Pistes à chiffrer plus tard, hors
   audit : modèle par défaut plus petit/lazy, préchargement, éventuelle
   réduction de l'initrd (7,1 s mesurés, gain non chiffré). Réduire
   `systemd-udev-settle` (1,85 s) ne peut pas être présenté comme un gain :
   il tourne en parallèle et n'est pas dans la chaîne critique de
   `multi-user.target` (il n'est donc pas démontré qu'y toucher accélère quoi
   que ce soit). Ne pas masquer `wait-online`
   ou `greenboot` en espérant gagner sur le service : gain mesuré nul.
6. **Ne pas faire** : défrag/balance Btrfs, édition de `grub.cfg`, masquage
   greenboot, changement gouverneur/tension avant #359.

Réalisme chiffré : avec pile saine + un seul boot, **~45–48 s** est atteignable
par L1/L2 (borne : POST 14–18 s + 30,14 s ; non testé en S5). **< 30 s n'est pas
atteignable** par les seuls leviers de boot sur la base des mesures (plancher
noyau->modèle prêt = 30,14 s), sauf à redéfinir « prêt » comme l'API qui écoute
(15,16 s + POST ~14–18 s = ~29–33 s, limite). **Sans rétention CMOS/RTC**
(pile morte + coupure de prise), le plancher mesuré reste **101–137 s** : aucun
chemin logiciel pur < 50 s n'est démontré ; il faudrait que le S5 conserve le
CMOS via 5VSB (à tester) ou modifier le firmware/le bootloader (hors périmètre).

## 9. Limites et éléments non vérifiés

- Aucun reboot, aucun cycle de prise, aucun `/admin/wake`, aucun arrêt/redémarrage
  de service, aucun changement de tension/fréquence/gouverneur/BIOS/CMOS/GRUB ni
  de configuration persistante sur la carte.
- Aucun chargement de modèle lourd (Qwen3.6, Muse, GLM) : les temps 20–33 s sont
  ceux du ticket, non re-mesurés ; seuls les démarrages Nemotron par défaut sont
  mesurés. Aucune mesure de prefill.
- Aucune puissance prise (`bc250-plug` absent/non interrogé) ni mesure au repos
  du gouverneur ; les valeurs `sensors` PPT 70,76 W (avg 96,89 W) et hwmon
  `power1_average` 89,25 W / `power1_input` 86,85 W sont celles du SoC sous
  charge de production, pas une mesure de deep-idle. Aucun gain en watts n'est
  estimé.
- Le POST d'un démarrage par **mise sous tension de la prise** n'a pas été
  horodaté dans cette passe : les écarts 43,7–80,7 s (jusqu'à la première ligne
  du journal, soit 42,1–79,1 s avant le noyau) concernent des redémarrages
  après reset ; le chiffre « 73,3 s » du ticket n'a pas pu être reproduit
  exactement (définition côté passerelle inconnue, logs prise/gateway non
  consultés). Les 5 cycles reset -> modèle prêt (101–137 s) sont, eux, mesurés.
- Le « firmware 50,233 s » de `systemd-analyze` est incohérent avec les
  horodatages muraux ; sa cause exacte (TSC/EFI à travers un reboot) n'est pas
  établie.
- WoL S5 non testé (option BIOS, 5VSB, PME S5 inconnus) ; rétention CMOS avec
  CR2032 neuve non testée.
- Le gain d'un cache shaders « froid » n'a pas été mesuré (on n'a pas vidé le
  cache) ; on constate seulement qu'il est persistant et qu'aucun fichier n'a été
  réécrit après le boot (fait observé, sans mesure du temps de compilation).

## 10. Preuves brutes

- `evidence/issue-363/01-systemd-analyze.txt` - `systemd-analyze time/blame/critical-chain` boot 0.
- `02-grub-units.txt` - `/etc/default/grub` absent, loader entries, unités wait-online/plymouth/uma, processus.
- `03-net-wol.txt` - NIC, `ethtool`, sysfs wakeup, `/proc/acpi/wakeup`, RTC.
- `04-journal-boot.txt` - `uma-converge` tous boots, cmdline, initrd.
- `05-analyze-bootloader.txt` - GRUB/BLS/bootctl/efibootmgr/ostree.
- `06-user-units-logs.txt` - unité utilisateur `llama-swap`, journal utilisateur tous boots.
- `07-grub-timeline.txt` - `grub.cfg`, ancres journal boot -1/0, cohérence RTC.
- `08-anchors-llamaswap.txt` - ancres ISO, chrony, unité `llama-swap`, `plot --table`.
- `09-llamaswap-rtc.txt` - config, RTC par boot, VRAM détectée par boot.
- `10-boot-detail.txt` - 12 boots (ancres, durées, unité UMA), table plot des unités clés, NM, greenboot, user@1002.
- `11-storage-shaders.txt` - modèles, Btrfs, `filefrag`, caches shaders.
- `12-power-sensors.txt` - capteurs, gouverneur, sysfs, timings health check.
- `13-load-logs.txt`, `14-llama-server-load.txt`, `15-llama-child.txt` - compléments journal.
- Scripts de collecte : `evidence/issue-363/s02.sh` … `s15.sh` (lecture seule).
