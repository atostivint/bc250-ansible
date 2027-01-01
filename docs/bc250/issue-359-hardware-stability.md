# #359 — Stabilité matérielle BC-250 : resets pendant les benchmarks (26–27/12/2026)

Ticket Kanzo `at-bc250-ansible#359` (P1) — **passe de diagnostic en lecture seule**,
worktree `vibe/359-hardware-stability` (base `origin/main` `e470fa2`).
Aucun reboot, aucun cycle de prise, aucun `POST /admin/wake`, aucun arrêt/redémarrage
de service, aucune modification de tension/fréquence/gouverneur sur la carte, aucun
bench de cette passe. La seule modification de comportement est un correctif
candidat **désactivé par défaut** dans le rôle (rampe du gouverneur paramétrable,
valeurs par défaut inchangées) ; il n'est pas déployé.

## 0. Résumé

1. **Les interruptions brutales sont confirmées** : les boots `337ce12f` (fin
   09:17:06 EST / 14:17:06 UTC) et `20b82659` (fin 09:26:04 EST / 14:26:04 UTC)
   s'arrêtent sans séquence `systemd-shutdown`, avec journal suivant marqué
   « corrupted or uncleanly shut down » et redémarrage sur UMA 8192 M suivi du
   reboot `bc250-uma-converge` vers 512 M. C'est le même mécanisme apparent que
   les autres fins brutales du 26–27/12.
2. **La trace « 0xCF9 parity error » n'est pas discriminante sur cette carte.**
   La valeur `[0x40080400]` est imprimée à l'identique sur **tous** les boots
   échantillonnés (`-25` à `0`), y compris après un reboot logiciel propre
   (`bc250-uma-converge` → `systemctl reboot --force`) et après une coupure/rentrée
   à froid (boot `-11`, RTC revenue au 16/10/2026). Le décodage AMD donne bit 19
   (« software wrote 0x6 to reset control register 0xCF9 ») + bit 30 (« internal
   parity error occurred ») + bit 10 non documenté. Elle ne permet donc pas de
   conclure « reset déclenché par logiciel » ni « erreur de parité matérielle ».
3. **Aucune cause unique n'est prouvée.** Les faits les plus parlants :
   - deux resets certains surviennent **21–28 s après le démarrage d'un
     `llama-bench`** (montée en charge brutale), à températures encore basses
     (edge 58–60 °C au START), ventilateur au plancher PWM 130 (~1 200 tr/min),
     sans throttle thermique préalable du garde-fou ;
   - mais d'autres fins brutales surviennent **à froid / au repos** (boot `-8`
     à 57 °C, 23 s après la fin d'une parité ; boot `-10` en plein
     `test-backend-ops FLASH_ATTN_EXT`), et la carte a tenu depuis 09:35:50 un
     service Nemotron continu de plus de 30 min malgré des pics edge 91–96 °C ;
   - aucune erreur MCE/EDAC, aucun compteur AER non nul, aucun `media_error`
     NVMe, aucune trace `amdgpu` de reset/ring timeout, aucun OOM, aucun watchdog.
4. **Hypothèses classées** (détail §4) :
   - **vDroop / marge tension–fréquence du gouverneur SMU** : plausible, soutenue
     par les resets au démarrage des benches ; non prouvée (resets à froid aussi,
     pas de mesure rapide de `VDDGFX`).
   - **Alimentation 12 V / prise / VRM / pile CMOS** : plausible et non mesurable
     en l'état (`+12V` et `+5V` lus à 0 par le NCT6686 ; `VBat` = 2,03 V ;
     perte de l'UMA à chaque reset) ; logs prise/gateway inaccessibles ici.
   - **GDDR6 / mémoire unifiée** : peu d'éléments à charge ; aucun compteur ECC,
     `MemAvailable` ≥ 2,09 Gio pendant les benches ; `memtester` non exécuté.
   - **Thermique / ventilation** : contributif possible (plancher 51 %, pics edge
     96 °C observés en charge continue aujourd'hui), **non déclencheur direct**
     des resets (resets à 57–85 °C, aucun `BP_THERMTRIP`/thermal limit dans le
     statut de reset, garde-fou non déclenché sur `-6`/`-8`).
   - **PCIe / AER / NVMe** : non soutenue (AER = 0, SMART NVMe sain ; lien NVMe
     dégradé 5 GT/s x2 avec `CorrErr+`/`UnsupReq+` sticky mais sans compteur).
   - **Watchdog / panic / OOM / bug logiciel** : non soutenue.
5. **Aucun changement de configuration carte n'est proposé comme « corrigé »**.
   Le worktree contient uniquement l'exposition des paramètres de rampe
   (`bc250_governor_ramp_normal`, `bc250_governor_ramp_burst`,
   `bc250_governor_burst_samples`) avec les **mêmes défauts** (1 / 50 / 60) et
   deux tests statiques. Le plan d'expérience borné est en §6.

## 1. Méthode et périmètre

- Collecte SSH en lecture seule (`ssh bc250`, `sudo -n` pour lectures root) :
  `journalctl --list-boots`, journaux noyau complets des boots `-9` à `0`,
  journaux utilisateur des boots interrompus, unités et configuration réelle du
  gouverneur/garde-fou/courbe de ventilation, capteurs hwmon/sysfs amdgpu,
  `dmidecode`, `lspci`, AER sysfs, `nvme smart-log`/`error-log`, `lsblk`,
  `/var/tmp/bench-v4-368/logs/monitor.log` et journaux de sortie des benches.
- Aucun processus laissé par cette passe (commandes SSH terminées).
- La carte était déjà sous charge de production au moment de la passe
  (`llama-server` Nemotron-3.5-Bolt-E4B, PID 2442, lancé à 09:36:05 EST par
  `llama-swap.service` de l'utilisateur de service) : **cette charge n'a pas été
  touchée**. Elle fournit une observation utile mais non contrôlée (§3.4).
- `GET https://bc250.blue-avior.ts.net/health` → HTTP 200
  `{"status":"ok","backend":"ready"}` (fin de passe également vérifiée).
  `GET /admin/status` → HTTP 401 `{"error":"unauthorized"}` (pas de jeton
  utilisé) ; `bc250-plug` absent de la carte et pas de logs de la passerelle
  accessibles localement. Les horaires de coupure de prise ne sont donc pas
  recoupés.

## 2. Décodage du motif « 0xCF9 parity » et fiabilité

Le message vient du noyau (`x86/CPU/AMD: Print the reason for the last reset`,
commit amont `ab81310`, Linux 6.16+), qui lit `FCH::PM::S5_RESET_STATUS`
(offset `0xC0`, base PM `0xFED80300`, soit `0xFED803C0`) et imprime chaque bit
connu. Documentation amont (`Documentation/arch/x86/amd-debugging.rst`) :

| Bit | Type | Signification | Présent dans `0x40080400` |
|---:|---|---|---|
| 10 (0x400) | — | non listé dans la table amont | oui |
| 19 (0x80000) | Software | software wrote 0x6 to reset control register 0xCF9 | oui |
| 30 (0x40000000) | Internal | a parity error occurred | oui |

Sources : <https://github.com/torvalds/linux/commit/ab8131028710d009ab93d6bffd2a2749ade909b0>
et <https://raw.githubusercontent.com/torvalds/linux/master/Documentation/arch/x86/amd-debugging.rst>.
Le bit 30 est un événement **interne CPU/FCH**, pas une erreur de parité
GDDR6 ni une erreur ECC DRAM. Le noyau 6.16 ne nettoyait pas ce registre ; un
correctif amont (Linux 6.18-rc2, « Prevent reset reasons from being retained
among boots », écrit la valeur en W1C pour effacer les bits de raison) existe,
et la chaîne BTF du noyau embarqué contient bien `print_s5_reset_status_mmio`,
sans qu'on puisse vérifier par désassemblage que l'écriture W1C est présente.

**Constat empirique (boots `-25` à `0`) : les 26 boots impriment exactement
`[0x40080400]`, deux lignes identiques.** En particulier :

- boot `-1` (`5b73b32c`, 8192 M) : reboot **propre** déclenché par
  `bc250-uma-converge` (`systemd-shutdown`, arrêt des services) → boot `0`
  (`789e3b01`) imprime quand même `0x40080400` ;
- boot `-11` (`64e52cb0`, 8192 M) : après une coupure de prise et une rentrée
  à froid (horloge RTC revenue au 16/10/2026) → imprime `0x40080400` ;
- boot `-5` (`5646c6fe`, 8192 M) : après le reset brutal de `337ce12f` →
  imprime `0x40080400`.

Conclusion : **sur cette carte, ce message est constant et ne permet pas de
distinguer un reset logiciel propre, une coupure d'alimentation et un reset
brutal.** Les rapports antérieurs qui le citaient comme signature d'un « reset
matériel 0xCF9 » doivent être relus avec cette réserve : la preuve d'un arrêt
brutal est l'absence de séquence d'arrêt systemd + journal corrompu + redémarrage
avec perte CMOS, pas la ligne `0xCF9/parity`.

## 3. Chronologie et collecte

### 3.1 Tableau des fins de boot (heures du journal local EST = UTC−5 ; UTC entre parenthèses)

Les heures « UTC » du README pour le 26/12 correspondent en fait aux heures
locales EST du journal : les resets du matin sont à **13:05–13:22 UTC**, pas
08:05–08:23 UTC. Le brief du 27/12 en UTC (14:17:06, 14:26:04) est cohérent
avec EST+5.

| Boot (id court) | Début → dernière ligne (EST / UTC) | Ce que montre la fin | Suite |
|---|---|---|---|
| `56729254` (`-24`) | 26/12 07:59:06 → 08:05:41 (12:59:06 → 13:05:41) | dernière ligne `published 58.0 °C` à 08:05:41.4 ; **0 ligne `systemd-shutdown[1]`** | boot `428db482` 08:06:29 à 8192 M → uma-converge reboot 08:06:38 → `40998abc` 08:06:57 à 512 M |
| `40998abc` (`-22`) | 26/12 08:06:57 → 08:13:17 (13:06:57 → 13:13:17) | `fan: temp=75.5C duty=255 (100%) fan=2086rpm` à 08:13:17.1 ; 0 `systemd-shutdown[1]` | boot `a0071f89` 08:14:51 8192 M → uma 08:15:00 → `952172af` 08:15:18 512 M |
| `952172af` (`-20`) | 26/12 08:15:18 → 08:22:03 (13:15:18 → 13:22:03) | `published 58.0 °C` à 08:22:03.5 ; 0 `systemd-shutdown[1]` | boot `f9a5ecb4` 08:23:02 8192 M ; uma-converge refuse (3 tentatives/30 min) → reste 8192 M jusqu'à arrêt propre 10:26:20 |
| `2eb79e00` (`-14`) | 26/12 … → 19:36:35 (27/12 00:36:35 UTC) | reset déjà documenté dans `docs/bc250/issue-285-vision-vulkan.md` (campagne vision) ; dernière ligne `Starting bc250-temp.service` | boot `0ae88f64` 19:37:35 8192 M → uma 19:37:45 → `5cbe0f76` 19:38:03 512 M |
| `5b7058c6` (`-10`) | 27/12 (RTC fausse 16/10) → 09:01:20 (14:01:20) | dernière ligne fan `temp=62.8C duty=130 fan=1197rpm` à 09:01:20.5 ; `backendops/v4-FLASH_ATTN_EXT.log` écrit jusqu'à **09:01:39** et s'arrête en pleine énumération (3063 lignes, pas de bilan final) ; 0 `systemd-shutdown[1]` | boot `edc6c088` 09:02:32 8192 M → uma **09:02:41** (14:02:41 UTC) → `2a471176` 09:03:00 512 M |
| `2a471176` (`-8`) | 27/12 09:03:00 → 09:09:13 (14:03:00 → 14:09:13) | parités v3 qwen/muse/glm/lfm terminées 09:07:10–09:08:50 ; `published 57.0 °C` à 09:08:55.7 ; dernière ligne `Starting bc250-temp.service` à 09:09:13.5 ; 0 `systemd-shutdown[1]` | boot `a6a941a2` 09:09:57 8192 M → uma **09:10:07** (14:10:07 UTC) → `337ce12f` 09:10:25 512 M |
| `337ce12f` (`-6`) | 27/12 09:10:25 → 09:17:06 (14:10:25 → 14:17:06) | parités v4 09:12:31–09:16:14 ; `monitor.log` : START v3 qwen ab **14:16:38** edge=60 tctl=63 ; `fan: temp=63.4C duty=130 (51%) fan=1208rpm` à 09:16:45 ; `published 60.0 °C` à 09:16:48 ; `Starting bc250-temp` à 09:17:06.57 puis plus rien ; aucun THROTTLE garde-fou dans ce boot | boot `5646c6fe` 09:18:13 8192 M → uma 09:18:22 → `20b82659` 09:18:41 512 M |
| `20b82659` (`-4`) | 27/12 09:18:41 → 09:26:04 (14:18:41 → 14:26:04) | garde-fou 92 °C → 1200 MHz à 09:20:38, restauré 09:20:53 ; puis `monitor.log` : v3 qwen rc=0 (max 86/82), v4 qwen rc=0 (85/81), v3 muse THERMAL_ABORT rc=143 edge=88, v4 muse rc=0 (85/85), v3 muse THERMAL_ABORT rc=143 edge=89, START v3 muse **14:25:43** edge=58 tctl=64 ; `fan: temp=62.1C duty=130 (51%) fan=1201rpm` à 09:26:01 ; `published 85.0 °C` à **09:26:04.40** ; dernière ligne 09:26:04.42 ; aucun THROTTLE garde-fou vers la fin | boot `ccb2752f` 09:27:14 8192 M → uma **09:27:24** (14:27:24 UTC) → `26c37efe` 09:27:41 512 M |
| `26c37efe` (`-2`) | 27/12 09:27:41 → 09:34:01 (14:27:41 → 14:34:01) | `monitor.log` : START v3 muse **14:30:50** edge=58 tctl=63 ; `v3-muse-ab.log` écrit à 09:31:45 avec résultats complets (pp512 151,55 t/s ; pp64 120,08 ; tg128 21,20 ; build `ca717f3`) mais **pas de ligne END** dans `monitor.log` ; dernière ligne `fan: temp=60.8C duty=130 fan=1196rpm` à 09:34:01.5 ; 0 `systemd-shutdown[1]` | boot `5b73b32c` 09:35:22 8192 M → uma 09:35:32 → boot `789e3b01` 09:35:50 512 M |

Le boot `-2` qui s'arrête à 09:34:01 est **ambigu** : arrêt brutal au repos
(2 min 16 s après la fin du bench, 60,8 °C, ventilateur au plancher) ou coupure
de prise décidée par la passerelle. Sans logs de la prise/gateway, il n'est pas
compté comme reset certain. De même, `-8` (09:09:13) et `-10` (vers 09:01:39)
ne figuraient pas dans la liste initiale du brief mais présentent toutes les
caractéristiques d'arrêts brutaux (pas de `systemd-shutdown`, boot suivant à
8192 M puis `uma-converge` aux heures précisément observées 14:02:41 et
14:10:07 UTC). Le reboot `uma-converge` de 14:18:22 UTC (boot `-5`) est un
troisième reboot de convergence non mentionné dans le brief.

### 3.2 Ce que les boots interrompus ont en commun

- Aucune ligne `systemd-shutdown[1]` (vérifié : 0 pour `-24`, `-22`, `-20`,
  `-14`, `-10`, `-8`, `-6`, `-4`, `-2`), contre des séquences complètes sur les
  arrêts propres (`-19`, `-18`, `-12`, `-16`).
- Le boot suivant démarre à **8192 M** (UMA_SIZE perdu) puis
  `bc250-uma-converge` logue « VRAM 8192M -> 512M : redémarrage pour appliquer »
  et rebooter une seconde fois. Chaque reset coûte donc ~75–100 s de
  disponibilité (deux boots + convergence).
- Au boot suivant, journald signale `system.journal corrupted or uncleanly shut
  down` / `user-*.journal corrupted or uncleanly shut down`.

### 3.3 État matériel et logiciel relevé (lecture seule, 27/12 ~15:03–15:08 UTC)

| Élément | Valeur |
|---|---|
| OS / noyau | Bazzite 45.20261105 (Silverblue), `7.2.15-ogc1.1.fc45.x86_64`, build 02/11/2026 |
| Carte / firmware | ASRock AMD BC-250, BIOS AMI `P3.00` du 12/09/2021, plateforme firmware 5.13 |
| CPU | AMD BC-250 famille 17h modèle 47 stepping 0, 6 cœurs / 12 threads, microcode `0x8407007` ; avertissement noyau `Zenbleed: please update your microcode` ; pas de `cpufreq` exposé ; OC CPU `bc250_cpu_oc_enabled: false` |
| Mémoire | `MemTotal` 15 559 028 kB (~15,2 Gio), UMA 512 M, swap zram 7,4 Gio ; paramètres noyau `ttm.pages_limit=4194304 ttm.page_pool_size=4194304` ; `MemAvailable` ~8 Gio au repos |
| NVMe | Fanxiang S690Q 500GB (contrôleur MAXIO MAP1602 DRAM-less), firmware `GTc7740f`, 40 °C, `percentage_used 0 %`, `media_errors 0`, `num_err_log_entries 0`, `critical_warning 0`, 484 cycles d'alimentation, 734 h, **47 unsafe_shutdowns**, 1,19 TB écrits / 44,32 TB lus |
| PCIe GPU | `01:00.0` lien 16 GT/s x16, ASPM désactivé, `DevSta CorrErr- NonFatalErr- FatalErr- UnsupReq-` |
| PCIe NVMe | `03:00.0` déclaré 8 GT/s dispo mais lié à **5 GT/s x2 (downgraded)** ; `DevSta CorrErr+ NonFatalErr- FatalErr- UnsupReq+ AuxPwr+` ; compteurs `aer_dev_correctable` tous à 0 (`TOTAL_ERR_COR 0`), `aer_dev_fatal/nonfatal` vides, aucun `first_error_time` |
| MCE / EDAC / RAS | `rasdaemon` et `ras-mc-ctl` absents, `mcelog` présent mais inactif ; aucun `mc` sous `/sys/devices/system/edac` ; aucun enregistrement MCE dans les journaux noyau (seulement `MCE: In-kernel MCE decoding enabled` au boot) |
| Erreurs noyau | aucun `amdgpu` reset/timeout/ring error, aucun `PCIe Bus Error`, aucun OOM/oom-kill, aucun watchdog expiré, aucun BUG/Oops/panic dans les boots `-9` à `0` ; seuls messages amdgpu de boot récurrents (`dal_irq_service_dummy_*`, `Failed to clear hpd(rx) source=… on init`, `Fence fallback timer expired on ring sdma0`) et `pci 0000:00:00.0: cyan-skillfish-: Unexpected write to kernel-exclusive config offset b8` (outil SMU / CU) |
| Capteurs NCT6686 | `+3.3V` 3,42 V, `AVSB` 3,42 V, **`VBat` 2,03 V** ; `+12V`, `+5V`, CPU Vcore/SoC/VDDP/DRAM/Chipset = **0** (non câblés/illisibles) ; températures : CPU 80–81 °C, System 54,5 °C, VRM MOS 53,5 °C, PCH/Socket/PCIe/M2 à 0 |
| Ventilateur | `nct6686` hwmon1 : `pwm2_enable=1` (manuel, tenu par `bc250-fancurve`), PWM 255, `fan2_input` 2090–2116 tr/min en charge ; 1 196–1 208 tr/min au plancher PWM 130 |
| Gouvernor / garde-fou | services `cyan-skillfish-governor-smu.service`, `bc250-fancurve.service`, `bc250-thermal-guard.service` actifs ; `bc250-uma-converge.service` enabled ; `/etc/cyan-skillfish-governor-smu/config.toml` conforme au rôle ; D-Bus `Range/Current` = 1000..1850 MHz (ou 1000..1200 pendant throttle du garde-fou) |
| Configuration UMA | `/etc/bc250/uma-size` = `512`, pas de `uma-converge.disabled` |

### 3.4 Observation non contrôlée en cours de passe : charge Nemotron continue

Depuis 09:36:05 EST (14:36:05 UTC), `llama-swap.service` (utilisateur de
service) sert `NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL` (port local 18115,
`llama-patched-ca717f3-v3`, `-ctx-size 65536 -parallel 2 -ubatch-size 512
-ctk q8_0 -ctv q4_0 -fa on -ngl 999`). Relevés :

- 6 échantillons à 1 Hz (15:06:38–43 UTC) : edge 76–77 °C, Tctl 80–81 °C,
  `VDDGFX` **831–849 mV**, `VDDNB` 1 099–1 112 mV, SCLK 1 230 MHz,
  `power1_average` 72,6–112,7 W (SoC), PWM 255, 2 094–2 116 tr/min.
- `bc250-fancurve` logue des températures max (edge/Tctl) 78–92 °C, ventilateur
  à 100 % en continu.
- `bc250-thermal-guard` a throttlé à **93 °C** (09:44:17, 09:56:17),
  **96 °C** (09:57:03), **95 °C** (09:58:33), avec restaurations à 09:44:47,
  09:56:33, 09:58:18, 09:58:48. `thermal.state` à 10:03:33 : `temp_c=78
  throttled=0 cap_mhz=1850`.
- Aucun reset pendant cette charge de ~30 min (constat de fin de passe :
  §6/§7), alors que les benches qui ont reseté duraient 21–28 s.

Cette observation montre que (a) le refroidissement sature à ~2 100 tr/min et
que edge atteint 91–96 °C sous charge soutenue malgré le garde-fou, (b) une
charge lourde peut tenir 30 min sans reset : un reset n'est donc pas un simple
seuil de température. Elle n'est pas une expérience contrôlée (modèle, flags,
historique thermique différents).

## 4. Analyse par hypothèse

| # | Hypothèse | Éléments pour | Éléments contre / limites | Verdict |
|---|---|---|---|---|
| 1 | **vDroop SMU / marge tension–fréquence** (1850 MHz @ 930 mV, `burst=50` MHz/ms) | Resets à 14:17:06 (~28 s après START qwen) et 14:26:04 (~21 s après START muse), juste après le front de charge `pp512` ; température encore basse (60–63 °C) et ventilateur à 51 % au START ; edge passe 62 → 85 °C en ~3 s sur le run fatal ; #220 relevait 89–92 °C / 177 W à 1850@930 ; aucun throttle préalable sur `-6`/`-8` | Pas de mesure rapide de `VDDGFX`/courant (hwmon 1 Hz seulement, 831–849 mV observé à 1 230 MHz) ; resets aussi à froid/repos (`-8`, `-10`/`-2` ambigus) et pendant `test-backend-ops` ; plusieurs runs identiques réussissent (v3/v4 qwen, v4 muse, v3 muse à 14:30:50) ; aucun oscilloscope/VRM | **Plausible, priorité d'expérience** ; non prouvé |
| 2 | **Alimentation 12 V / prise / PSU / VRM** | Tous les resets perdent UMA (boot 8192 M) comme une coupure ; `VBat` 2,03 V (pile CMOS faible) ; rails +12V/+5V/DRAM non télémétrés (lus 0) ; resets à froid (`-8`) et au repos (`-2`) possibles ; 47 unsafe_shutdowns NVMe ; carte ex-mining, alim/ventilation simples | Aucune mesure de la prise/PSU ; pas de logs gateway ; VRM MOS 53,5 °C (pas de surchauffe VRM) ; le lien NVMe a peu d'erreurs ; l'arrêt `-2` peut être une coupure volontaire | **Plausible et non mesuré** ; instrumenter prise/12 V en priorité |
| 3 | **GDDR6 / mémoire unifiée** | Carte ex-mining, GDDR6 partagée, pas d'ECC ; aucun test mémoire fait ; `VDDNB` normal ; stabilité mémoire non testée | Aucun MCE/EDAC, `MemAvailable` ≥ 2,09 Gio pendant les benches (jamais sous le seuil d'abort 300 Mo) ; aucun OOM ; pas de motif d'adresse ; `test-backend-ops` passe la plupart des tests | **Peu étayée** ; test `memtester` borné à prévoir |
| 4 | **Thermique / ventilation** | Ventilateur au plancher 51 % au START des benches ; saut 62→85 °C en ~3 s ; en charge continue aujourd'hui edge 91–92 °C (fancurve) et garde-fou à 96/95/93 °C ; #220 : 89–92 °C/177 W ; consigne 65 °C, `EMERGENCY=82` | Resets à edge 57–60 °C (`-8`, `-6`) et 85 °C (`-4`) ; aucun `THROTTLE` garde-fou dans `-8`/`-6` ; aucun bit thermal trip (bit 0/9) dans le statut de reset ; plusieurs runs `THERMAL_ABORT` à 88–89 °C n'ont **pas** reseté (le harnais a tué le bench) ; carte tient 30 min à 96 °C aujourd'hui | **Facteur aggravant possible, pas déclencheur direct suffisant** |
| 5 | **PCIe / AER / NVMe** | Lien NVMe downgradé 5 GT/s x2, `CorrErr+`/`UnsupReq+` sticky ; carte Fanxiang S690Q DRAM-less | Tous compteurs AER = 0 ; `nvme smart-log` : 0 media error, 0 err log, 40 °C ; aucun `PCIe Bus Error`/AER dans tous les boots ; resets sans trace NVMe/amdgpu ; crash pendant charge GPU | **Non soutenue** (surveiller sans prioriser) |
| 6 | **Watchdog / panic noyau / OOM / bug logiciel** | Le bit 19 « software wrote 0x6 to 0xCF9 » pourrait évoquer un reboot logiciel | Aucun panic/BUG/Oops/page fault ; aucun watchdog expiré (timeout 10 min, resets < 30 s après charge) ; aucun oom-kill ; aucun reboot loggé, pas de `systemd-shutdown` ; même valeur de registre après reboot propre → bit 19 non spécifique | **Non soutenue** |
| 7 | **Événement interne CPU/FCH (bit 30 « parity error »)** | Le registre est censé persister le motif du dernier reset ; bit 30 = événement interne | Même valeur exacte sur 26 boots, y compris reboot propre et rentrée à froid ; impossible de savoir si le noyau efface le registre (W1C) ; aucun MCE noyau | **Non concluant** ; ne pas utiliser comme preuve |

## 5. Réglages actuels (rôle et carte, vérifiés identiques)

### 5.1 Gouverneur GPU SMU (`roles/bc250_node/defaults/main/40_cooling_and_power.yml`, `templates/cyan-skillfish-governor-smu.toml.j2`, `/etc/cyan-skillfish-governor-smu/config.toml`)

- `bc250_governor_managed: true`, min **1000 MHz**, max **1850 MHz**
- throttle **85 °C** / reprise **75 °C**
- cible de charge `upper 0.65`, `lower 0.50`
- échantillonnage `sample = 250` ms, `adjust = 100_000` µs, `down-events = 5`,
  seuil d'ajustement `adjust = 10` MHz
- rampe : `normal = 1` MHz/ms, **`burst = 50` MHz/ms**, `burst-samples = 60`
- `set-method = "smu"`, `temp-read = "drm"`, `method = "busy-flag"`,
  `fix-metrics = true`, D-Bus activé
- points sûrs fréquence → tension :
  500@700, 1000@800, 1175@850, 1500@900, 1600@910, 1700@920, **1850@930**, 2000@960 mV

### 5.2 Courbe de ventilation (`bc250-fancurve.py`, actif)

- Cible **65,0 °C**, plancher PWM **130** (~51 %, ~1 200 tr/min), plafond 255,
  intervalle 1,0 s, gain 8,0, bande morte 1,0 °C, `STEP_UP 60`, `STEP_DOWN 30`,
  urgence **82,0 °C** (PWM 255). Sortie → rend `pwm2_enable=2` au firmware.
- Commentaire du rôle indiquant « FLOOR = 130 (~35 %) » inexact : 130/255 ≈ 51 %
  (sans effet fonctionnel, le code utilise la valeur 130).

### 5.3 Garde-fou thermique (`bc250-thermal-guard`, actif)

- Seuils **90 °C** (throttle) / **80 °C** (restore), plafond de secours
  **1200 MHz**, plafond normal **1850 MHz**, minimum 1000 MHz, intervalle 15 s.
- N'écrit que `SetRange` par D-Bus, jamais de tension ni de fréquence fixe ;
  état dans `/run/bc250-thermal.state`.

### 5.4 Autres

- UMA 512 M, `bc250_uma_converge: true`, convergence CMOS PV `bc250memcfg`.
- OC CPU désactivé (`bc250_cpu_oc_enabled: false`).
- Déblocage CU actif (`bc250_cu_unlock: true`, UMR/CU manager épinglé).

## 6. Plan d'expérimentation sûr et borné (à valider et exécuter plus tard avec l'opérateur — non exécuté ici)

Prérequis : maintenance de la passerelle (`POST /admin/maintenance`, drain
`active_requests=0`, arrêt de `llama-swap` selon la pratique de `#285`) ou
fenêtre hors production ; **aucune** autre charge GPU/bench simultanée ;
accès SSH de secours ; journal persistant déjà actif ; sauvegarde des fichiers
de config carte. Ne jamais dépasser les valeurs actuelles de tension/fréquence
sans validation ; ne pas lancer deux expériences en parallèle.

### 6.1 Instrumentation à mettre en place avant tout essai

1. **Logger 1 Hz actif (chien de garde de session)** — script versionné du
   dépôt `scripts/bc250_bench_guard.py` (#453 ; ne pas bricoler une copie
   ad hoc dans `/var/tmp`) écrivant en CSV avec `sync` après chaque ligne :
   `utc`, `edge_c` (`hwmon2/temp1_input`), `tctl_c` (`hwmon3/temp1_input`),
   `power_w` (`power1_average` converti µW→W), `sclk_mhz` (`pp_dpm_sclk`,
   sans index DPM), `memavail_kb`, `thermal_state`
   (`/run/bc250-thermal.state`). **Coupure mécanique de session (étage 2)** :
   dès qu'un seuil dur §6.3 est franchi, le garde écrit le verrou
   `/var/tmp/bc250-opt-audit/SESSION_STOP` (motif + horodatage UTC,
   écriture atomique) et envoie `SIGTERM` puis `SIGKILL` (+5 s) au groupe
   de processus de test. Les colonnes `VDDGFX`/`VDDNB`, `PWM`/`rpm` et D-Bus
   envisagées antérieurement ne sont pas dans le CSV v1 du garde (voir
   `docs/bc250/issue-453-bench-guard.md`).
2. **Wrapper de run** (`bc250_bench_guard.py run`, ou `bench_candidat.py`
   qui vérifie le même verrou) :
   - refuse immédiatement tout lancement (code retour 99) si
     `SESSION_STOP` existe ;
   - attend `waitcool` avant chaque run (`edge ≤ 62 °C` et `Tctl ≤ 72 °C`
     pour les bancs modèles ; `edge ≤ 60 °C` et `Tctl ≤ 65 °C` pour les
     tirs froids §6.3) ;
   - encadre chaque run avec `timeout -k 5 480` (forme interne du garde),
     collecte `max_edge`, `max_tctl`, `min_avail` ;
   - **étage 1 throttle/pause** : `edge ≥ 88 °C` pendant ≥ 2 s ou
     `Tctl ≥ 86 °C` pendant ≥ 2 s → pause du run (SIGTERM/SIGKILL du
     processus de test), journal des pauses, refroidissement jusqu'à
     `edge ≤ 72 °C` et `Tctl ≤ 80 °C`, puis relance automatique du même
     run (budget de relances et budget temps total configurables) — sans
     `SESSION_STOP` ;
   - **étage 2 arrêt dur** : seuils §6.3 ci-dessous → `SESSION_STOP` + kill
     du groupe de test + refus de tout run ultérieur sans validation
     opérateur ;
   - journalise `START`/`END` (et `PAUSE`/`RESTART`) horodatés UTC dans un
     log unique ;
   - interdit tout téléchargement ou écriture disque lourde en parallèle
     d'un run de mesure.
3. **Relevé d'avant/après session** : `journalctl --list-boots`, dernier
   `journalctl -k -b -1` après chaque reset, `nvme smart-log` (unsafe_shutdowns,
   media_errors), compteurs AER, températures, `cat /run/bc250-thermal.state`.
4. **Côté passerelle/prise** : exporter l'historique des commandes
   `bc250-plug`/webhook et, si la prise connectée mesure la puissance, la
   courbe de consommation autour des essais ; c'est le seul moyen de distinguer
   un reset d'une coupure de prise.

### 6.2 Commande de référence (celle du bench fatal)

Binaire **v3** `llama-patched-ca717f3-v3` (le bench fatal du 27/12 14:25:43
utilisait `v3`), modèle `Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M.gguf` :

```
llama-bench -m /var/lib/bc250/models/Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M.gguf \
  -ub 256 -b 4096 -ctk q8_0 -ctv q4_0 -fa 1 -ngl 999 -t 6 -p 512,64 -n 128 -r 3
```

### 6.3 Séquence proposée (une variable à la fois, A/B/A si possible)

| Étape | Configuration | But | Arrêt / critères |
|---|---|---|---|
| 0 | **Référence** : 1850@930, burst=50, burst-samples=60, plancher PWM 130 | Reproduire le reset et mesurer le taux de base | 10 démarrages à froid (edge ≤ 60 °C et Tctl ≤ 65 °C avant chaque lancement) ou **2 resets** ; ≤ 30 min de charge cumulée ; **étage 1 throttle/pause** si `edge ≥ 88 °C` ≥ 2 s ou `Tctl ≥ 86 °C` ≥ 2 s (pause du run, refroidissement ≤72/≤80 °C, relance auto bornée) ; **STOP SESSION automatique** (`SESSION_STOP`, étage 2) si `edge ≥ 90 °C` pendant **≥ 3 s consécutives** OU pic dur `edge ≥ 93 °C` (1 s) OU `Tctl ≥ 88 °C` pendant **≥ 2 s consécutives** OU THROTTLE garde-fou ≥ 3 en 5 min OU `MemAvailable < 300 Mo` OU reset carte (`boot_id` changé). Aucun run ne peut démarrer après `SESSION_STOP` sans validation opérateur ; aucun téléchargement/I/O lourd pendant une mesure |
| A | `bc250_governor_ramp_burst: 20` (normal 1, burst-samples 60 inchangés) | Tester la douceur de rampe / vDroop transitoire | Mêmes critères ; 10 démarrages à froid ou 2 resets ou 30 min |
| B | Retour référence ou A, puis `1850@945` dans `bc250_governor_safe_points` (burst inchangé pour isoler la tension) | Marge de tension +15 mV | Mêmes critères ; comparer taux de resets et `VDDGFX` max/min 1 Hz ; ne pas monter au-delà de 945 mV |
| C | `bc250_governor_max_mhz: 1800` avec point sûr `1800@920` ajouté (table : …1700@920, 1800@920, 1850@930, 2000@960) | Fréquence et tension plus basses | Mêmes critères ; vérifier que le gouverneur accepte la table (`allowed frequency range`) |
| D | Plancher ventilation `bc250_fan_floor: 180` (~70 %) avec configuration de référence | Isoler la contribution thermique/ventilateur au démarrage | Mêmes critères ; comparer pics edge/Tctl et resets ; noter la gêne acoustique |
| E | Soak : `timeout 1200 memtester 6G 1` (fenêtre dédiée sans LLM), puis boucle `llama-bench` 20 min à la config retenue | Chercher une instabilité mémoire/thermique longue | Arrêt si edge ≥ 90 °C, Tctl ≥ 88 °C, erreur memtester, reset ; sinon 20 min = seulement un indice (pas une preuve statistique) |

Notes de sécurité :

- Appliquer les variantes par variables de groupe / `-e` lors de l'essai
  (pas en modifiant les défauts du dépôt) ; redéployer le rôle puis redémarrer
  `cyan-skillfish-governor-smu.service` uniquement dans la fenêtre autorisée.
- Un reset = **on s'arrête**, on note l'heure, on relit `journalctl -k -b -1`
  et `monitor.log`, on attend le retour SSH (deux boots + convergence) avant
  de décider de continuer ou d'abandonner la variante.
- 2 resets dans une même variante = variante écartée ; retour à la config
  précédente.
- Ne pas dépasser 2 h de session cumulée ; ne pas enchaîner plusieurs benches
  sans refroidissement ; ne pas supprimer `bc250-uma-converge` (il est la
  conséquence, pas la cause).
- **Pile CMOS** : `VBat = 2,03 V` est faible ; son remplacement par l'opérateur
  est recommandé (hors périmètre de cette passe) pour éviter la perte d'UMA à
  chaque reset et les reboots doubles `uma-converge` qui polluent la chronologie.
- **Alimentation** : vérifier la prise connectée (contacts, serrage), le
  bloc/connecteur 12 V et si possible la tension 12 V sous charge ; aucun
  réglage logiciel ne remplace cette mesure.

### 6.4 Comment conclure

- Si A (burst=20) ou B (1850@945) ou C (1800@920) élimine les resets sur
  ≥ 10 démarrages à froid **et** que le retour à la référence les fait
  réapparaître, on aura un faisceau fort pour vDroop/marge tension–fréquence ;
  publier alors les mesures 1 Hz et adopter la valeur **mesurée** dans le rôle.
- Si les resets persistent à 1800@920 et burst=20, réorienter vers
  l'alimentation/12 V/VRM/pile et la mémoire (memtester), et instrumenter la
  prise ; ne pas continuer à baisser la fréquence sans données.
- Sans mesure carte, **aucune** des variantes A–D ne doit être présentée comme
  validée.

## 7. Correctif candidat dans le worktree (non déployé, défauts inchangés)

Modifications :

- `roles/bc250_node/defaults/main/40_cooling_and_power.yml` : ajout de
  `bc250_governor_ramp_normal: 1`, `bc250_governor_ramp_burst: 50`,
  `bc250_governor_burst_samples: 60` (strictement les valeurs déployées), avec
  commentaire renvoyant au protocole §6.
- `roles/bc250_node/templates/cyan-skillfish-governor-smu.toml.j2` : les trois
  lignes `[timing.ramp-rates]` / `burst-samples` utilisent désormais ces
  variables au lieu de littéraux. Le rendu par défaut du template est
  **identique octet pour octet** au fichier déployé actuel.
- `tests/test_power_and_cooling.py` : classe
  `ParametresDeRampeDuGouverneur` (2 tests) qui verrouille les défauts
  (1 / 50 / 60) et vérifie qu'aucun littéral de rampe ne subsiste dans le
  template.

Aucun changement de tension, de fréquence, de seuils thermiques, de plancher
ventilateur ni de garde-fou. Le patch est un outillage pour mener §6 sans
éditer le template ; il ne prétend pas corriger le reset.

## 8. Limites et éléments non vérifiés

- Aucun test matériel, aucune modification de la carte, aucun reboot/cycle de
  prise : toutes les conclusions d'expérience restent à valider.
- La présente passe n'a pas accès aux journaux de la passerelle/prise
  (`/admin/status` 401, pas de `bc250-plug` sur la carte, pas de logs locaux
  de la passerelle) : l'attribution « reset » vs « coupure de prise » reste
  ambiguë pour `-2` (09:34:01) et, dans une moindre mesure, pour `-8`
  (09:09:13) et `-10` (09:01:39).
- Rails `+12V`, `+5V`, Vcore/DRAM non mesurables via NCT6686 (lus 0) ; pas
  d'oscilloscope ; `VDDGFX` seulement à 1 Hz via hwmon (831–849 mV à
  1 230 MHz sous charge actuelle, pas de relevé à 1850 MHz en transitoire).
- Impossible de confirmer par source/désassemblage que le noyau
  `7.2.15-ogc1.1.fc45` applique le W1C du correctif 6.18 ; le constat
  empirique (valeur identique sur 26 boots, reboot propre et rentrée à froid
  compris) suffit à considérer le message comme non spécifique.
- `rasdaemon`/`ras-mc-ctl` absents ; `mcelog` inactif ; aucune trace MCE à
  exploiter. Aucun test `memtester`, aucune mesure de charge/puissance de la
  prise, aucun log de `llama-bench` pour le run interrompu à 14:17:06 (sortie
  non écrite).
- Les heures « UTC » du README (§ instabilité 26/12) sont en réalité des
  heures locales EST ; le rapport donne les deux. Les heures de reset du
  26/12 matin restent approximatives à quelques dizaines de secondes près
  (dernière ligne du journal avant arrêt, pas d'horodatage de reset).
- La charge Nemotron en cours n'est pas la nôtre et n'a pas été perturbée ;
  elle rend toute mesure thermique instantanée dépendante de cette charge.

## 9. Recommandation

1. **Ne pas modifier la carte maintenant** : pas de changement de tension, de
   fréquence ou de ventilateur à chaud ; laisser le service en cours terminer.
2. **Instrumenter avant de tirer** : logs prise/12 V + logger 1 Hz + lecture
   de `journalctl -k -b -1` après chaque reset ; remplacer la pile CMOS
   (`VBat` 2,03 V) avec l'opérateur pour éviter les doubles boots.
3. **Tester dans l'ordre** : référence → burst=20 → 1850@945 → 1800@920 →
   plancher PWM 180 → soak mémoire/boucle 20 min, avec les critères d'arrêt
   §6.3 ; adopter seulement ce qui est mesuré.
4. **Relire les anciens rapports** (`README`, `#285`) : la ligne
   `0xCF9/parity` n'est pas une preuve de cause ; conserver la preuve d'arrêt
   brutal (absence de shutdown + journal corrompu + perte UMA + reboot
   `uma-converge`).
5. **Surveiller séparément le thermique de production** : la charge Nemotron
   continue atteint 91–96 °C edge avec ventilateur à 100 %, déclenchant le
   garde-fou à répétition ; c'est un sujet de marge thermique distinct des
   resets, à traiter avec des mesures (preset, durée de charge, plancher PWM).

## Annexe — extraits bruts représentatifs

```text
# journalctl -k -b 0 (extrait, identique sur tous les boots échantillonnés)
x86/amd: Previous system reset reason [0x40080400]: software wrote 0x6 to reset control register 0xCF9
x86/amd: Previous system reset reason [0x40080400]: a parity error occurred
```

```text
# fin du boot 20b82659 (-4), journal complet
2026-12-27T09:26:01.133951-05:00 bc250-fancurve.py[2650]: fan: temp=62.1C duty=130 (51%) fan=1201rpm
2026-12-27T09:26:04.242303-05:00 systemd[2113]: Starting bc250-temp.service ...
2026-12-27T09:26:04.395795-05:00 python3[5296]: published 85.0 °C
2026-12-27T09:26:04.424898-05:00 systemd[2113]: Finished bc250-temp.service ...
(plus rien ; pas de systemd-shutdown)
```

```text
# /var/tmp/bench-v4-368/logs/monitor.log (heures UTC)
[14:16:38] START v3 qwen ab edge=60 tctl=63 avail=14267348
[14:21:41] START v3 qwen ab edge=65 tctl=78 avail=14183700
[14:22:10] END v3 qwen ab rc=0 max_edge=86 max_tctl=82 min_avail=3261640kB
[14:22:15] START v4 qwen ab edge=64 tctl=79 avail=14226596
[14:22:42] END v4 qwen ab rc=0 max_edge=85 max_tctl=81 min_avail=3221644kB
[14:22:50] START v3 muse ab edge=63 tctl=76 avail=14212952
[14:23:13] END v3 muse ab rc=143 max_edge=88 max_tctl=76 min_avail=2087284kB THERMAL_ABORT edge=88000 tctl=74875
[14:23:18] START v4 muse ab edge=60 tctl=76 avail=14189140
[14:24:13] END v4 muse ab rc=0 max_edge=85 max_tctl=85 min_avail=2138952kB
[14:24:32] START v3 muse ab edge=64 tctl=77 avail=14274488
[14:24:53] END v3 muse ab rc=143 max_edge=89 max_tctl=77 min_avail=2168140kB THERMAL_ABORT edge=89000 tctl=76625
[14:25:43] START v3 muse ab edge=58 tctl=64 avail=14255196
[14:30:50] START v3 muse ab edge=58 tctl=63 avail=14182664
```

```text
# /run/bc250-thermal.state et D-Bus au 27/12 ~10:08 EST
temp_c=84 throttled=0 cap_mhz=1850 updated=2026-12-27T10:08:18-05:00
Range/Current Max = 1850 ; Min = 1000 (pendant throttle : 1000..1200)
# journal garde-fou (boot 0) : THROTTLE 93 °C à 09:44:17, 96 °C à 09:57:03,
# 95 °C à 09:58:33 ; RESTORE 1850 MHz à 09:44:47, 09:56:33, 09:58:18, 09:58:48.
```

```text
# capteurs (échantillon 15:06:38–43 UTC, charge Nemotron en cours)
edge 76–77 °C ; Tctl 80–81 °C ; VDDGFX 831–849 mV ; VDDNB 1099–1112 mV ;
SCLK 1230 MHz ; power1_average 72.6–112.7 W ; PWM 255 ; 2094–2116 tr/min
NCT6686 : +3.3V 3.42 V ; VBat 2.03 V ; +12V/+5V/Vcore/DRAM = 0 (non câblés)
```