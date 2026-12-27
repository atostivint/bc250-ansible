# #367 — ACPI C-states/P-states et undervolt CPU BC-250 : audit lecture seule et plan

Ticket Kanzo `at-bc250-ansible#367` (P1) — **passe d'audit en lecture seule**, worktree
`vibe/367-acpi-undervolt-audit` (branche `vibe/367-acpi-undervolt-audit`, base
`origin/main` `8e981dd`).

Aucun reboot, aucun cycle power/plug, aucun `/admin/wake`, aucun arrêt/redémarrage de
service, aucune modification de `/boot`, `/etc/default/grub`, `acpi_override.cpio`,
ligne de commande noyau, tension/fréquence CPU/SMU, registre PCI, ni aucune persistance
sur la carte. La carte servait la production pendant toute la passe (`llama-server`
PID 2442, Nemotron-3.5-Bolt-E4B, ~47 % CPU) : cette charge n'a pas été touchée et
aucune mesure au repos n'est donc disponible. Seules écritures : ce rapport, les
variables/tâches **désactivées par défaut** du rôle et leurs tests, dans le worktree
(local uniquement, non déployés).

## 0. Résumé

1. **La carte n'a ni cpuidle ni cpufreq, et rien n'est déjà injecté.** BIOS AMI
   `P3.00` du 12/09/2021 (stock), 3 tables AML chargées (DSDT + SSDT1 « AMD CPU » +
   SSDT2 « AmdTable »), aucune ligne `Table Upgrade` dans `dmesg`, pas de
   `/boot/acpi_override.cpio`, pas de variable `GRUB_EARLY_INITRD_LINUX_CUSTOM`,
   aucune option ACPI dans `/proc/cmdline`. `cpupower frequency-info` : *no or
   unknown cpufreq driver is active* ; `cpupower idle-info` : *CPUidle driver: none*,
   *No idle states* ; `/sys/devices/system/cpu/cpu0/cpuidle` absent.
2. **Le firmware reproduit exactement les trois défauts décrits par
   `e-tho/bc250-acpi-fix`** : le SSDT stock `AMD CPU` (OEM `AMD`, révision 1) publie
   `_CST`/`_CSD` pour `\_PR.C000..C00B` (12 processeurs inexistants — le DSDT déclare
   `\_PR.P000..P00F`, 16 processeurs), d'où **12 `ACPI BIOS Error` + 12 `ACPI Error
   AE_NOT_FOUND`** à chaque boot ; aucun `_PSS`/`_PCT` n'est publié (pas de cpufreq) ;
   des méthodes appelées par le firmware manquent (`AE_NOT_FOUND During name
   lookup/catalog`, 12 occurrences).
3. **Les paliers matériels existent** (lus par `cpupower` depuis le CPU, pas via
   ACPI) : P0 3200, P1 2550, P2 2325, P3 1960, P4 1820, P5 1600, P6 1271,
   P7 800 MHz ; `boost state support: Supported: no`. Le MSR `0xC0010073` lu sur
   `cpu0` vaut `0x413` : les registres d'idle sont donc à `0x414`/`0x415`, ce qui
   recoupe le SSDT-CPU amont (C2 sur `0x414`).
4. **Pas de raccourci par ligne de commande** : `amd_pstate` est compilé (`=y`, mode
   par défaut 3) mais logue `the _CPC object is not present in SBIOS or ACPI disabled`
   et les flags CPU n'ont ni `cppc` ni `mwait` (`aperfmperf hw_pstate monitor mwaitx`
   seulement). `acpi-cpufreq` est un module (`=m`) mais n'a ni `_PSS`/`_PCT` à lire.
   `CONFIG_ACPI_TABLE_UPGRADE=y`, `CONFIG_ACPI_CONFIGFS` **non activé** (pas de
   chargement à chaud via configfs). **Le SSDT par initrd est la seule voie logicielle**
   hors BIOS moddé.
5. **Constat de fréquence plus nuancé que l'audit du 21/12** : sous production,
   `turbostat` (lecture seule) montre des cœurs entre ~1,5 et ~3,5 GHz (moyenne
   ~2,2–2,6 GHz) ; le cœur 11 tournait à ~3,49 GHz à ~40 % de busy. Les cœurs ne
   sont donc pas tous « bloqués à 3,5 GHz » en ce moment, mais aucun pilotage OS
   n'existe et la carte n'étant pas au repos, **aucune mesure idle (45–47 W) n'est
   reproductible ici**.
6. **`e-tho/bc250-acpi-fix` est pertinent et compatible** : dépôt MIT, 5 commits,
   tête `8a49762` (05/10/2026), release `v1.1.1` (archive 3584 o, SHA256
   `b2f5cd62…`). Trois tables : `SSDT-CPU` (remplace `AMD CPU` rev 1 par rev 2 :
   POLL/C1 + C2 SystemIO `0x414`, latence 400 µs, un domaine `_CSD` par cœur),
   `SSDT-PST` (`_PSS` 8 paliers 3200→800, `_PCT` sur `0xC0010062`, `_PSD`),
   `SSDT-STUBS` (`\APTS`, `\AWAK`, `\AFN7` no-op). **C3 a été retiré volontairement
   (freezes système, commit `25b4153`)** ; `v1.1.1` est postérieur au revert. BIOS
   1.00/2.00/3.00/5.00 partagent le même DSDT ; le BIOS `P3.00` de la carte est
   stock (aucune table `HACK`/`PSTATES` déjà présente), donc pas de conflit de BIOS
   moddé.
7. **Le déploiement est une surcharge par initrd, pas une écriture firmware.**
   Sur cette image (`/etc/default/grub` absent, `/boot/grub2/grub.cfg` généré par
   bootupd, GRUB 2.12, `ujust` présent), la recette Bazzite amont fonctionne parce
   que `ujust regenerate-grub` = `grub2-mkconfig -o /etc/grub2-efi.cfg` (symlink
   vers `/boot/grub2/grub.cfg`), que `grub2-mkconfig` exporte `GRUB_GRUBENV_UPDATE=yes`
   et que `10_linux` écrit `early_initrd="${GRUB_EARLY_INITRD_LINUX_CUSTOM}"` dans
   `/boot/grub2/grubenv`, relu par `blscfg` (le binaire `grubx64.efi` contient
   `early_initrd` / `adding early initrd`). Effet de bord identifié :
   `update_bls_cmdline()` créera `/etc/kernel/cmdline` (absent aujourd'hui) ; les
   entrées BLS ostree ne sont pas modifiées (`get_sorted_bls` sort si
   `/run/ostree-booted`). Le rollback consiste à restaurer `grub.cfg`/`grubenv` et
   supprimer les fichiers ajoutés — **rien n'est flashé**.
8. **Phase 2 (undervolt CPU prudent) : faisable mais encadrée.** L'outil
   `bc250-collective/bc250_smu_oc` (clone `17294cb`, 21/11/2026) passe par
   `/sys/bus/pci/devices/0000:00:00.0/config` offsets `0xB8`/`0xBC` avec
   `flock`. Le gouverneur `cyan-skillfish-governor-smu` v0.4.15 (Rust, actif,
   `set-method = "smu"`) utilise le même couple : il garde
   `/sys/devices/pci0000:00/0000:00:00.0/config` ouvert (fd 5), son binaire contient
   `flock`, et `dmesg` montre son écriture `Unexpected write to kernel-exclusive
   config offset b8`. **La coordination SMU/PCI (même verrou sur toute la
   transaction) est un prérequis go/no-go.** Limites de l'outil : `freq_min=3500`,
   `freq_max=4500`, `vid_min=950`, `vid_max=1325` ; `-f 3500 -v <palier>` fait donc
   un undervolt pur (stock 3,5 GHz ≈ 1180 mV selon son README), fixe aussi les
   limites CPU/GPU à `-t` (90 °C par défaut) et désactive `extra_cpu_gpu_voltage`.
   Palier nominal : 1120 → 1080 → 1040 → 1000 mV ; jamais > 3500 MHz, jamais
   > 1300 mV, **jamais de persistance** (`--install` / service `bc250-smu-oc`
   interdits avant validation). Prérequis non installé sur la carte : le binaire
   `stress` utilisé par `bc250-detect` est **absent** (seul `stress-ng` existe).
9. **Candidat worktree** : `bc250_acpi_fix_enabled: false`, variables épinglées
   (release `v1.1.1`, SHA256 `b2f5cd…`), tâches `tasks/acpi.yml` toutes
   conditionnées à ce booléen (téléchargement vérifié, sauvegarde
   `grub.cfg`/`grubenv`, ligne `/etc/default/grub`, `ujust regenerate-grub`, aucun
   reboot), import `tags: [acpi]`, tests statiques. **Désactivé, non déployé, non
   validé sur la carte.**

## 1. Méthode et périmètre

- SSH lecture seule : `ssh -o IdentityAgent=none -o BatchMode=yes -o ConnectTimeout=10 bc250`
  (utilisateur `infra`), `sudo -n` uniquement pour des lectures root (`dmesg`,
  `/sys/firmware/acpi/tables`, `grub.cfg`, `grubenv`, `cpupower`, `od` sur
  `/dev/cpu/*/msr`, `turbostat`, `strings`, `systemctl cat`, `journalctl -k`).
- Horodatage des relevés : 27/12/2026 15:50–16:05 UTC (10:50–11:05 EST) ;
  `uptime` 1 h 15 min, boot `0` `789e3b01…` (démarrage 09:35:50 EST), identique au
  boot 0 de `#359`/`#363`.
- Aucun processus laissé, aucune écriture sur la carte (pas même dans `/tmp` : les
  scripts d'audit ont été pipés sur stdin de `bash -s`, sorties rapatriées côté
  Windows dans le dossier de travail temporaire de la session).
- Aucun test intrusif : pas de `modprobe`, pas de chargement de tables, pas de
  `stress`, pas de `llama-bench`, pas de `bc250-detect`, pas de cycle d'alimentation.
- Sources externes consultées : dépôt `e-tho/bc250-acpi-fix` cloné dans
  `%TEMP%\opencode\bc250-acpi-fix` (lecture seule, non appliqué), API GitHub
  (releases, issues), `bc250-collective/bc250_smu_oc` cloné dans
  `%TEMP%\opencode\bc250_smu_oc`, source amont `drivers/acpi/tables.c`.

## 2. État actuel constaté sur la carte (lecture seule)

### 2.1 Système, noyau, BIOS, chargeur

| Élément | Valeur relevée (27/12/2026 ~15:50 UTC) |
|---|---|
| OS / image | Bazzite 45.20261105 (Silverblue), `bazzite-gnome-45.20261105`, ostree `rpm-ostree status` : déploiement courant `9b355efd…`, layered `cyan-skillfish-governor-smu umr`, digest `sha256:f95070f9…stable` |
| Noyau | `7.2.15-ogc1.1.fc45.x86_64` (#1 SMP PREEMPT_DYNAMIC Mon Nov 2 08:33:37 UTC 2026) |
| Carte / BIOS | ASRock AMD BC-250 ; AMI `P3.00`, 12/09/2021 ; plateforme firmware 5.13 ; ROM 16 MiB ; EFI=yes |
| `/proc/cmdline` | `BOOT_IMAGE=(hd0,gpt2)/ostree/default-f4980771…/vmlinuz-… ostree=/ostree/boot.1/default/f4980771…/0 rhgb quiet root=UUID=07251ee7-99e9-400b-82ec-07d2b6248671 vconsole.keymap=fr-azerty rootflags=subvol=root rw bluetooth.disable_ertm=1 ttm.pages_limit=4194304 ttm.page_pool_size=4194304` — **aucun paramètre `acpi*`, `*pstate*`, `*cpufreq*`** |
| Bootloader | GRUB 2.12-83.fc45 (`bootupd-0.3.2`, `grub2-efi-x64`), `/boot` ext4 **rw** (2,0 G, 269 M utilisés, 1,6 G libres), `/boot/efi` vfat 599 M ; `/boot/grub2/grub.cfg` (3882 o, 13/09, « Generated by bootupd / do not edit »), `grubenv` (boot_success=1 seulement), `timeout=1`, `blscfg` |
| Entrées BLS | `/boot/loader` → `loader.1`, `entries/ostree-{1,2}.conf` : `options …`, `linux /ostree/default-f4980771…/vmlinuz-7.2.15-ogc1.1.fc45.x86_64`, `initrd /ostree/default-f4980771…/initramfs-7.2.15-ogc1.1.fc45.x86_64.img` (pas de ligne `initrd` supplémentaire) |
| `/etc/default/grub` | **absent** (pas de `/etc/default/grub.d` non plus) ; `/etc/grub2.cfg` et `/etc/grub2-efi.cfg` → `../boot/grub2/grub.cfg` |
| `ujust` | `/usr/bin/ujust` présent ; recette `regenerate-grub` dans `/usr/share/ublue-os/just/80-bazzite.just` (l. 149) : remonte `/boot` en rw si besoin puis `grub2-mkconfig -o /etc/grub2-efi.cfg` (EFI) |
| ACPI override | `find /boot -iname '*acpi*' -o -iname '*override*'` : **rien** ; `grep acpi_override` dans `/boot`, `/etc/default`, `/etc/kernel` : rien ; `dmesg | grep 'Table Upgrade'` : **0** ; `/sys/firmware/acpi/tables/dynamic` et `data` vides |
| `/etc/kernel` | contient seulement `install.d/` ; **pas de `/etc/kernel/cmdline`** |

### 2.2 Tables ACPI actuelles (`/sys/firmware/acpi/tables`)

Tables présentes : `APIC` (222), `CDIT` (41), `CRAT` (3024), `DSDT` (24208),
`FACP` (276), `FACS` (64), `FIDT` (156), `FPDT` (68), `HPET` (56), `MCFG` (60),
`SSDT1` (1560), `SSDT2` (6466), `UEFI` (66), `VFCT` (55428). En-têtes (hex) :

| Table | Signature | OEM ID | OEM Table ID | Révision | Taille | Remarque |
|---|---|---|---|---|---:|---|
| `DSDT` | DSDT | `ALASKA` | `A M I` | 2 | 24 208 | déclare `\_PR.P000..P00F` (16 processeurs, visible dans `strings`) ; **aucun** `_PSS`/`_PCT`/`_CST`/`_CPC` dans le DSDT |
| `SSDT1` | SSDT | `AMD` | `AMD CPU` | 1 | 1 560 | `strings` : `\_PR.C000..C00B` + `_CST`/`_CSD` uniquement (cible inexistante) |
| `SSDT2` | SSDT | `AMD` | `AmdTable` | 1 | 6 466 | table AGESA (`AmdTable`, INTL 20120913) |

`dmesg` (boot 0) :

```text
ACPI: FACP 0x000000007DE28030 000114 (v06 ALASKA A M I    01072009 AMI  00010013)
ACPI: DSDT 0x000000007DE221A0 005E90 (v02 ALASKA A M I    01072009 INTL 20120913)
ACPI: SSDT 0x000000007DE28350 000618 (v01 AMD    AMD CPU  00000001 AMD  00000001)
ACPI: SSDT 0x000000007DE36E70 001942 (v01 AMD    AmdTable 00000001 INTL 20120913)
ACPI: Core revision 20260408
ACPI BIOS Error (bug): Could not resolve symbol [\_PR.C000], AE_NOT_FOUND (20260408/dswload2-162)
… (C001 à C00B : 12 lignes)
ACPI: 3 ACPI AML tables successfully acquired and loaded
```

Compteurs du boot courant : `ACPI BIOS Error` = **12**, `ACPI Error: AE_NOT_FOUND`
= **12** (« During name lookup/catalog (psobject-220) »), `ACPI BIOS Warning` = 1
(`Optional FADT field Pm2ControlBlock has valid Length but zero Address`),
`ACPI: PM: (supports S0 S4 S5)`. Aucune ligne `Table Upgrade`. La ligne
`ACPI: Early table checksum verification disabled` vient de
`acpi_locate_initial_tables()` quand `acpi_verify_table_checksum` est désactivé
(état normal du noyau ici) : ce n'est pas une trace d'injection.

### 2.3 CPU, cpufreq, cpuidle

| Sonde | Résultat |
|---|---|
| `lscpu` / `cpuinfo` | AMD BC-250, famille 23 modèle 71 stepping 0, 6 cœurs / 12 threads, microcode `0x08407007`, `tsc: Detected 3193.936 MHz`, `aperfmperf` + `hw_pstate` + `monitor` + `mwaitx` (pas de `cppc`, pas de `mwait`) ; `Zenbleed: please update your microcode` |
| `cpupower frequency-info` | `no or unknown cpufreq driver is active on this CPU` ; `available cpufreq governors: Not Available` ; `boost state support: Supported: no / Active: no / Boost States: 0 / Total States: 8` avec **P0 3200, P1 2550, P2 2325, P3 1960, P4 1820, P5 1600, P6 1271, P7 800 MHz** |
| `cpupower idle-info` | `CPUidle driver: none`, `CPUidle governor: menu`, `No idle states` ; `/sys/devices/system/cpu/cpu0/cpuidle` : `No such file` ; `/sys/devices/system/cpu/cpu0/cpufreq` : absent ; `/sys/module/acpi_cpufreq` : absent |
| `amd_pstate` (dmesg) | `amd_pstate: the _CPC object is not present in SBIOS or ACPI disabled` |
| `process: using mwait in idle threads` | présent au boot (pilote `processor`), mais aucun état cpuidle enregistré (pas de `_CST`) |
| Modules / config noyau | `CONFIG_ACPI_TABLE_UPGRADE=y`, `CONFIG_ACPI_PROCESSOR=y`, `CONFIG_ACPI_PROCESSOR_IDLE=y`, `CONFIG_ACPI_CPU_FREQ_PSS=y`, `CONFIG_X86_ACPI_CPUFREQ=m`, `CONFIG_X86_AMD_PSTATE=y` (défaut mode 3), `CONFIG_CPU_FREQ_DEFAULT_GOV_SCHEDUTIL=y`, **`# CONFIG_ACPI_CONFIGFS is not set`** ; `/lib/modules/…/kernel/drivers/cpufreq/acpi-cpufreq.ko` présent (`alias: platform:acpi-cpufreq`, non chargé) |
| MSR (lecture via `/dev/cpu/*/msr`) | `cpu0` : `0xC0010063` (CUR_PSTATE) = `0x0`, `0xC0010064..0xC001006A` (PStateDef P0..P6) = `0x8000000048140880`, `…46540866`, `…45d4085d`, `…44d40a62`, `…44940a5b`, `…44140c60`, `…43140e59`, **`0xC0010073` = `0x413`** ; `cpu11` : CUR_PSTATE = `0x6` à l'instant du relevé |
| Fréquences observées (production) | `turbostat --quiet --show CPU,Busy%,Bzy_MHz` : 1re passe moyenne 2 597 MHz (cœurs 0/1/10/11 ≈ 3 493 MHz à 5–40 % busy, cœurs 2–9 ≈ 1 550 MHz) ; 2e passe : 1 537–3 374 MHz selon cœur, moyenne ~2 182 / 2 259 MHz ; `/proc/cpuinfo` alterne 3 493 MHz, 1 350–1 800 MHz et retombe sur 3 193.936 MHz (valeur de repli quand APERF/MPERF ne bouge pas) |

Interprétation prudente : le matériel a bien 8 paliers P0–P7 (lus par `cpupower`
depuis les MSR), mais **aucun driver ne les expose** ; les fréquences varient
quand même au niveau matériel (SMU), ce qui nuance le constat « bloqués 3,5 GHz »
de l'audit du 21/12 sans le contredire formellement (pas de mesure au repos
disponible, charge de production en cours). La tension cœur CPU n'est **pas**
télémétrée par le NCT6686 (`CPU Vcore`, `CPU Soc`, `CPU VDDP`, `+12V`, `+5V`,
`DRAM` lus `0.00 V`).

### 2.4 Thermique, puissance, gouverneur (état sous production, pas au repos)

Relevés `sensors` + hwmon au 27/12 ~15:51 UTC (`llama-server` Nemotron PID 2442
actif, ~47 % CPU, `uptime` 1 h 15) :

| Capteur | Valeur |
|---|---|
| `amdgpu` edge | 78–79 °C (6 échantillons 1 Hz) |
| `k10temp` Tctl | 81,1–81,6 °C |
| `amdgpu` PPT `power1_average` / `power1_input` | 85,9–101,0 W (avg ~99,6 W) / 73,2–114,0 W |
| `amdgpu` `in0` vddgfx / `in1` vddnb | 831–843 mV / 1 099–1 112 mV |
| `SCLK` `freq1_input` | 1 220 MHz |
| `nct6686` | PWM2 255 (`pwm2_enable=1`), `fan2_input` 2 090 tr/min ; CPU 81 °C, System 54,5 °C, VRM MOS 54 °C ; +3.3V 3,42 V, VBat 2,03 V ; rails 12 V/5 V/Vcore/SoC/DRAM = 0 (non câblés) |
| Gouverneur | `cyan-skillfish-governor-smu.service` actif (v0.4.15, depuis 09:36:02), config `/etc/cyan-skillfish-governor-smu/config.toml` conforme au rôle : `min=1000, max=1850`, `set-method="smu"`, rampe 1/50/60, throttle 85 / reprise 75, safe-points 500@700 … 1850@930, 2000@960 ; D-Bus `com.cyanskillfish.Governor` `Range/Current` existe |
| Garde-fou | `/run/bc250-thermal.state` : `temp_c=78 throttled=0 cap_mhz=1850` |
| `bc250-plug` | absent de la carte et du PATH local de la session (comme #359/#363) : aucune puissance prise ni état de prise disponible ici |
| Erreurs | 0 MCE réel (`MCE: In-kernel MCE decoding enabled` seulement), 0 `PCIe Bus Error`, compteurs `aer_dev_*` de `03:00.0` (NVMe) tous à 0 ; `amdgpu` : 2× `Fence fallback timer expired on ring sdma0` + messages d'init habituels ; `pci 0000:00:00.0: cyan-skillfish-: Unexpected write to kernel-exclusive config offset b8` (gouverneur) |

Conclusion partielle : la consommation idle 45–47 W du ticket **n'est pas
re-mesurée** (carte en production) ; le niveau observé (~90–100 W PPT SoC,
edge 78–79 °C, Tctl 81 °C, ventilateur à 100 %) est celui de la charge Nemotron.

## 3. Étude de `e-tho/bc250-acpi-fix`

### 3.1 Dépôt, historique, licence, release

- `https://github.com/e-tho/bc250-acpi-fix` — MIT (© 2026 e-tho), créé le
  15/08/2026, 4 étoiles, 1 fork, langue ASL, 1 issue ouverte (#1 : « Add Makefile
  target for basic install targets like grub », ouverte le 29/11/2026, sans
  commentaire). Clone local : `%TEMP%\opencode\bc250-acpi-fix`.
- Commits (du plus récent au plus ancien) :
  - `8a4976284ef5c689908612b2465b25cc30112afe` 05/10/2026 — *Restore comment
    clarifications lost in the C3 revert*
  - `25b41539f993a9ab7a71519bae0fd7a85ac55702` 05/10/2026 — *Revert « Publish the
    C3 idle state »* : « Publishing C3 causes system freezes. The state appears to
    behave as a deeper state, but it is not viable on this board. The firmware
    reporting it as unsupported was correct ».
  - `5fafc82bda4230acc423a359bc07b86188160942` 21/08/2026 — *Warn about modded
    BIOSes providing their own ACPI tables* (risque de conflit d'objets si le
    BIOS injecte déjà des tables similaires).
  - `3246a3e28311bec9aec0d9e38110064a85081ca3` 18/08/2026 — *Publish the C3 idle
    state* (annulé).
  - `4364b3aca8528dbc9a669c12ef912032b8f60e1c` 16/08/2026 — *Initial commit*.
- Releases : `v1.0.0` (15/08/2026), `v1.1.0` (18/08/2026), `v1.1.1`
  (05/10/2026, assets de l'API GitHub) :

| Asset `v1.1.1` | Taille | SHA256 (digest API) |
|---|---:|---|
| `acpi_override.cpio` | 3 584 o | `b2f5cd6279ef5992f6482a1702e1dd5c0ebeeaf950fde487d7556ef7a291956b` |
| `SSDT-CPU.aml` | 1 019 o | `9cfc1a254ea8814988d5a700e2dba8ebbe4f290a3895435512ea8afa3ba6a46f` |
| `SSDT-PST.aml` | 1 339 o | `cb3c96c622d2d653777020283c434f92c26bf2c83502a27d9a398f98424a771f` |
| `SSDT-STUBS.aml` | 60 o | `c219ce775476725d49739024e149556228436a1c3faf0768a7c3eff9d85f66c2` |

- README : « Works on stock 6-core and unlocked 8-core boards across all stock
  BIOS versions » ; « BIOS 1.00, 2.00, 3.00 and 5.00 share the same DSDT. This
  means updating the firmware does not help » ; installation par **ACPI table
  upgrade via initrd** (`CONFIG_ACPI_TABLE_UPGRADE`) ; Bazzite : `cp
  acpi_override.cpio /boot/`, `GRUB_EARLY_INITRD_LINUX_CUSTOM="../../acpi_override.cpio"`
  dans `/etc/default/grub`, `ujust regenerate-grub` ; vérification par
  `dmesg | grep -iE 'ACPI.*(SSDT|Table Upgrade)'`, `cpupower idle-info` (POLL, C1,
  C2 `0x414`, usage en hausse au repos), `cpupower frequency-info` (8 paliers
  800 MHz→3,2 GHz ; les cœurs idle à 800 MHz et boostent ~3,5 GHz en charge,
  au-dessus du max publié 3,2 GHz).

### 3.2 Contenu exact des tables (ASL lu dans le clone)

- **`SSDT-CPU.dsl`** — `DefinitionBlock ("", "SSDT", 1, "AMD", "AMD CPU", 0x00000002)` :
  mêmes identifiants que le SSDT1 stock (`AMD`/`AMD CPU`) avec révision OEM 2,
  condition nécessaire pour que le noyau remplace la table d'origine (règle
  amont : `drivers/acpi/tables.c`, `acpi_table_initrd_override()` compare
  signature + OEM ID + OEM Table ID et exige `existing->oem_revision <
  table->oem_revision`). Déclare `External (\_PR.P000..P00F, ProcessorObj)` et
  `Method (BCST)` retournant : C1 `Register(FFixedHW, 0x02, 0x02, 0x0)` type 1
  latence 1 µs, C2 `Register(SystemIO, 0x08, 0x00, 0x414, 0x01)` type 2 latence
  400 µs (`0x0190`). Pour chacun des 16 processeurs : `_CST` → `BCST()` et `_CSD`
  (domaine par cœur : P000/P001 → id 0, P002/P003 → 1, …, P00E/P00F → 7 ; 2
  threads par domaine). Commentaire ASL : C2 à `0x414` car le MSR `0xC0010073`
  lit `0x413` ; C3 omis car freezes.
- **`SSDT-PST.dsl`** — `DefinitionBlock ("", "SSDT", 2, "HACK", "PSTATES", 0x00000001)` :
  `PPCT` = `Register(FFixedHW, 64, 0, 0xC0010062)` ; `PPSS` = 8 packages
  `{3200,0,1000,1000,0,0}`, `{2550,…,1,1}`, `{2325,…,2,2}`, `{1960,…,3,3}`,
  `{1820,…,4,4}`, `{1600,…,5,5}`, `{1271,…,6,6}`, `{800,…,7,7}` ; pour chaque
  `\_PR.P000..P00F` : `_PCT` → `PPCT`, `_PSS` → `PPSS`, `_PSD` (domaine par cœur,
  ids 0..7 identiques à `_CSD`).
- **`SSDT-STUBS.dsl`** — `DefinitionBlock ("", "SSDT", 2, "HACK", "STUBS", 0x00000001)` :
  `Method (\APTS, 1) {}` (veille), `Method (\AWAK, 1) {}`, `Method (\AFN7, 1) {}`
  (rétroéclairage) — no-ops pour les méthodes appelées par le firmware mais non
  définies (source des `AE_NOT_FOUND`).
- `Makefile` : `iasl -p SSDT-<x> SSDT-<x>.dsl`, puis
  `kernel/firmware/acpi/{SSDT-CPU,SSDT-PST,SSDT-STUBS}.aml` empaquetés par
  `cpio -H newc --create > acpi_override.cpio` ; CI GitHub (`acpica-tools`,
  `cpio`, `make`, release sur tag). Licence MIT, aucune dépendance binaire opaque.

### 3.3 Compatibilité avec la carte et le noyau actuels

| Point de contrôle | Carte (#367) | Verdict |
|---|---|---|
| Noyau `CONFIG_ACPI_TABLE_UPGRADE=y` | oui (config `/lib/modules/7.2.15-ogc1.1.fc45.x86_64/config`) | compatible |
| BIOS stock dans la plage testée (1.00/2.00/3.00/5.00 même DSDT) | `P3.00` stock, aucune table `HACK`/`PSTATES` | compatible |
| SSDT1 stock = `AMD`/`AMD CPU`/rev 1 | oui (en-tête hex + dmesg) | l'override rev 2 s'applique |
| DSDT déclare `\_PR.P000..P00F` | oui (`strings` DSDT) | les 16 `Scope (\_PR.Pxxx)` résolvent |
| Erreurs ACPI de départ | 12 `\_PR.C000..C00B` + 12 `AE_NOT_FOUND` | SSDT-CPU/STUBS devraient les supprimer (non vérifié sur carte) |
| `acpi-cpufreq` disponible | `CONFIG_X86_ACPI_CPUFREQ=m`, `.ko` présent, auto-chargé via `platform:acpi-cpufreq` (à confirmer après reboot) | attendu 8 paliers + schedutil |
| `/boot` et GRUB | `/boot` ext4 rw, GRUB 2.12 + `bootupd`, `ujust`/`grub2-mkconfig` présents, `10_linux` + `grubx64.efi` gèrent `early_initrd` | recette Bazzite applicable, avec précautions §3.4 |
| `CONFIG_ACPI_CONFIGFS` | **non activé** | pas de test à chaud sans reboot ; le reboot est obligatoire |

### 3.4 Mode d'emploi réel sur cette image (chaîne GRUB vérifiée)

1. `/usr/sbin/grub2-mkconfig` source `/etc/default/grub` s'il existe (l. 172-173)
   et exporte `GRUB_GRUBENV_UPDATE="yes"` (l. 53 ; `--no-grubenv-update` le met à
   `no`).
2. Sans `GRUB_ENABLE_BLSCFG` explicite et sans `grubby`, `/etc/grub.d/10_linux`
   force `GRUB_ENABLE_BLSCFG="true"` (l. 208-213) et prend la branche BLS : il
   écrit dans `grubenv` `early_initrd="${GRUB_EARLY_INITRD_LINUX_CUSTOM}"`
   (l. 297-298, seulement si la variable est non vide) puis émet `insmod blscfg`
   / `blscfg` (l. 280-283).
3. `blscfg` (dans `grubx64.efi`) lit `early_initrd` (chaînes `early_initrd`,
   `adding early initrd %s`) et l'ajoute **avant** l'initrd de l'entrée BLS.
4. `ujust regenerate-grub` remonte `/boot` en rw si nécessaire
   (`/usr/libexec/bazzite-boot-remount`) puis exécute
   `sudo grub2-mkconfig -o /etc/grub2-efi.cfg` (symlink → `/boot/grub2/grub.cfg`).
5. `GRUB_EARLY_INITRD_LINUX_CUSTOM="../../acpi_override.cpio"` est relatif à
   `/boot/grub2` (`config_directory`) → `/boot/acpi_override.cpio`.
6. **Effet de bord `update_bls_cmdline()`** (l. 158-185) : comme `/etc/default/grub`
   sera créé, plus récent que `/etc/kernel/cmdline` absent, `10_linux` écrira
   `/etc/kernel/cmdline` = `root=UUID=07251ee7-99e9-400b-82ec-07d2b6248671 ro`
   (variables `GRUB_CMDLINE_LINUX*` vides). Les entrées BLS ne sont pas touchées
   (`get_sorted_bls` retourne vide si `/run/ostree-booted` ou `/ostree/repo`).
   Ce fichier n'existait pas avant : à supprimer au rollback.
7. `/boot/grub2/grub.cfg` actuel est le fichier bootupd/coreos-assembler
   (3882 o, entête « Generated by bootupd / do not edit ») : il sera remplacé par
   la sortie de `grub2-mkconfig` (Fedora/Bazzite standard, `timeout=1`, `blscfg`).
   **Sauvegarde obligatoire avant.**

### 3.5 Risques, rollback

| Risque | Évaluation | Mitigation / rollback |
|---|---|---|
| « Brick » ACPI / firmware | **Nul sur la flash** : tables chargées depuis l'initrd par le noyau, aucune écriture BIOS/CMOS/SPI | retirer le cpio + la variable GRUB et redémarrer |
| Reboot impossible (tables invalides ou `early_initrd` introuvable) | Faible mais réel ; la carte est distante, `timeout=1` ; greenboot ne restaure pas `grubenv`/`grub.cfg` | sauvegardes `/var/backups/bc250-acpi/` ; accès clavier/console ou montage du NVMe (`/boot` = nvme0n1p2 ext4) depuis une autre machine, restauration des 2 fichiers par `cp -a` (propriétaire/mode d'origine préservés) ; à défaut `acpi=off` ajouté à la main dans l'éditeur GRUB (`e`) pour démarrer sans ACPI |
| `grub.cfg` régénéré moins bon que celui de bootupd | Moyen : remplace un fichier bootupd par la sortie `grub2-mkconfig` ; recette officielle Bazzite, mais non testée ici | sauvegarde + comparaison `diff` avant reboot ; rollback = `cp -a` du `.orig` (attributs d'origine préservés) |
| `/etc/kernel/cmdline` créé sans `ostree=`/options | Faible sur ostree (non lu par les entrées BLS) mais inattendu | documenté ; supprimé au rollback |
| Conflit avec un BIOS moddé | Non applicable (`P3.00` stock, pas de table `HACK`/`PSTATES`) | vérifier `dmesg` (`Table Upgrade` unique) |
| C3 | **Omis** dans `v1.1.1` (revert amont) ; ne jamais publier/utiliser `v1.1.0` qui contenait C3 | épingler `v1.1.1` uniquement |
| Stubs `\APTS`/`\AWAK`/`\AFN7` | Remplacent des méthodes absentes par des no-ops ; la veille S3 ne fonctionne déjà pas sur cette carte (`tasks/power.yml`) ; rétroéclairage non utilisé en headless | surveiller clavier/luminosité si console physique ; rollback immédiat si régression |
| Perte de l'override après mise à jour | `/boot/acpi_override.cpio` et `/etc/default/grub` persistent (ext4 + /etc ostree) ; une régénération par bootupd peut réécrire `grub.cfg`/`grubenv` | après chaque mise à jour : `grub2-editenv /boot/grub2/grubenv list` doit contenir `early_initrd=…` ; relancer `ujust regenerate-grub` sinon |

Rollback exact (à exécuter dans la fenêtre, suivi d'un reboot). Les sauvegardes
sont faites avec `cp -a` (ou par le rôle avec les attributs d'origine relevés
par `stat`) : `cp -a` restaure donc propriétaire, groupe et mode exacts, sans
mode codé en dur (relevé d'audit sur cette carte : `grub.cfg` et `grubenv` sont
`0600 root:root`, mais le rollback ne le suppose pas) :

```sh
sudo cp -a /var/backups/bc250-acpi/grub.cfg.orig /boot/grub2/grub.cfg
sudo cp -a /var/backups/bc250-acpi/grubenv.orig /boot/grub2/grubenv
sudo rm -f /boot/acpi_override.cpio /etc/default/grub /etc/kernel/cmdline
sudo reboot   # déclenché par l'opérateur, jamais par un agent
```

## 4. Pourquoi le SSDT est la seule voie (alternatives écartées)

- **`amd_pstate=active` (ou `guided`/`passive`)** : inutile. `amd_pstate` est
  déjà compilé et actif par défaut (`CONFIG_X86_AMD_PSTATE_DEFAULT_MODE=3`), et
  refuse faute de `_CPC` : `amd_pstate: the _CPC object is not present in SBIOS
  or ACPI disabled`. Le CPU n'expose pas `cppc` dans `/proc/cpuinfo`. Aucune
  option de cmdline ne crée un objet `_CPC`.
- **Charger `acpi-cpufreq` à la main** : sans effet sans `_PSS`/`_PCT` dans les
  objets `\_PR` ; le driver est un module présent (`platform:acpi-cpufreq`) mais
  aucun processeur déclaré n'expose `_PSS` (le DSDT ne contient que
  `P000..P00F`, le SSDT stock cible `C000..C00B`). De plus, charger un module
  serait un changement d'état, non fait ici.
- **`cpuidle` / `_CST`** : `CPUidle driver: none`, aucun état dans
  `/sys/devices/system/cpu/cpu0/cpuidle`. `idle=halt`/`processor.max_cstate=…` ne
  crée pas C2 ; `processor.nocst` ferait l'inverse. Le C1 par `mwait`/`hlt` est
  déjà géré par le firmware/défaut noyau, mais **C2 (`0x414`) est inatteignable
  sans `_CST`**.
- **ACPI configfs (`/sys/kernel/config/acpi/table`)** : absent
  (`CONFIG_ACPI_CONFIGFS is not set`) → pas de chargement à chaud sans reboot.
- **Mise à jour BIOS** : les BIOS 1.00/2.00/3.00/5.00 partagent le même DSDT
  (README amont) → aucun gain attendu, risque élevé.
- Conclusion : **surcharge par initrd (`acpi_override.cpio`)** = seule voie
  logicielle, réversible, sans écriture firmware.

## 5. Plan Phase 1 — ACPI C-states + P-states (à exécuter plus tard, fenêtre de maintenance)

### 5.1 Prérequis go/no-go (à cocher avant de toucher à la carte)

1. Fenêtre de maintenance acceptée par l'opérateur : passerelle drainée
   (`POST /admin/maintenance` → `active_requests=0`), `llama-swap`/`llama-server`
   arrêtés proprement selon la pratique #285, aucune autre charge GPU/bench.
2. Accès de secours disponible : clavier/écran sur la carte **ou** possibilité de
   monter le NVMe (`/boot` ext4) sur une autre machine / clé USB de secours ; noter
   que la carte peut redémarrer deux fois si le CMOS a été perdu (UMA 8192 →
   `bc250-uma-converge` → 512, cf. #363) — attendre ~2 min avant de conclure à un
   échec.
3. Sauvegardes faites : `/boot/grub2/grub.cfg` et `/boot/grub2/grubenv` copiés
   avec `cp -a` dans `/var/backups/bc250-acpi/`, modes/propriétaire d'origine
   relevés dans `modes-avant.txt` ; constat que `/etc/default/grub` et
   `/etc/kernel/cmdline` sont absents (état 27/12).
4. Aucun changement Phase 2 (tension/fréquence/SMU) dans la même fenêtre : une
   seule variable à la fois.
5. Optionnel mais recommandé (cf. #359/#363) : pile CR2032 remplacée (`VBat`
   2,03 V aujourd'hui) pour éviter les doubles boots et la perte de repères.

### 5.2 Déploiement

```sh
# 0) Sauvegardes (root)
sudo install -d -m 0755 /var/backups/bc250-acpi
sudo cp -a /boot/grub2/grub.cfg /var/backups/bc250-acpi/grub.cfg.orig
sudo cp -a /boot/grub2/grubenv /var/backups/bc250-acpi/grubenv.orig
stat -c '%a %U:%G %n' /boot/grub2/grub.cfg /boot/grub2/grubenv | sudo tee /var/backups/bc250-acpi/modes-avant.txt
sha256sum /boot/grub2/grub.cfg /boot/grub2/grubenv | sudo tee /var/backups/bc250-acpi/avant.sha256

# 1) Archive épinglée v1.1.1 + contrôle SHA256 (avant de la placer dans /boot)
curl -fL -o /var/tmp/acpi_override.cpio \
  https://github.com/e-tho/bc250-acpi-fix/releases/download/v1.1.1/acpi_override.cpio
echo "b2f5cd6279ef5992f6482a1702e1dd5c0ebeeaf950fde487d7556ef7a291956b  /var/tmp/acpi_override.cpio" | sha256sum -c -
sudo install -m 0644 -o root -g root /var/tmp/acpi_override.cpio /boot/acpi_override.cpio
# vérification du contenu : 3 AML sous kernel/firmware/acpi/
cpio -itv < /boot/acpi_override.cpio

# 2) Variable GRUB (créer /etc/default/grub — absent sur cette image)
printf '%s\n' 'GRUB_EARLY_INITRD_LINUX_CUSTOM="../../acpi_override.cpio"' | sudo tee /etc/default/grub
sudo chmod 0644 /etc/default/grub && sudo chown root:root /etc/default/grub

# 3) Régénération (équivalent exact de `ujust regenerate-grub`)
sudo ujust regenerate-grub

# 4) Contrôles AVANT reboot
sudo grub2-editenv /boot/grub2/grubenv list          # doit contenir early_initrd=../../acpi_override.cpio
grep -nE 'blscfg|early_initrd|timeout|configfile' /boot/grub2/grub.cfg
sudo grub2-script-check /boot/grub2/grub.cfg && echo "grub.cfg syntaxe OK"
ls -la /boot/acpi_override.cpio /etc/default/grub /etc/kernel/cmdline
```

Variante outillée (candidat désactivé du dépôt, non déployé ni validé) :
`ansible-playbook -i inventory.yml playbooks/bc250-setup.yml --tags acpi -e bc250_acpi_fix_enabled=true`
(équivaut aux étapes 0–4 dans une fenêtre ; le rôle ne redémarre jamais).

### 5.3 Redémarrage et vérifications post-boot

Redémarrage déclenché **par l'opérateur** dans la fenêtre (jamais par un agent),
puis :

```sh
# 1) Tables chargées
sudo dmesg | grep -iE 'Table Upgrade|ACPI: (SSDT|DSDT|FACP)|ACPI BIOS Error|ACPI Error'
#    attendu : 1 ligne « Table Upgrade: override [SSDT-AMD-AMD CPU] » (ou équivalent),
#    les tables HACK/PSTATES et HACK/STUBS chargées, 0 ACPI BIOS Error / 0 AE_NOT_FOUND
sudo ls /sys/firmware/acpi/tables/dynamic 2>/dev/null   # les tables initrd apparaissent comme dynamiques
cat /proc/cmdline

# 2) Idle states (C1/C2)
cpupower idle-info
#    attendu : CPUidle driver acpi_idle ; états POLL, C1, C2 (addr 0x414, latence 400 us)
for d in /sys/devices/system/cpu/cpu0/cpuidle/state*; do echo "$(cat $d/name) usage=$(cat $d/usage) time=$(cat $d/time)"; done
#    vérifier que usage/time de C2 augmentent quand la carte est au repos (2 relevés espacés)

# 3) P-states
cpupower frequency-info
#    attendu : driver acpi-cpufreq ; 8 paliers 800..3200 MHz ; governor schedutil ; boost ~3,5 GHz en charge
cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_driver /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor \
    /sys/devices/system/cpu/cpu0/cpufreq/scaling_available_frequencies
lsmod | grep -E 'acpi_cpufreq|amd_pstate'   # acpi-cpufreq chargé (ou amd_pstate si activé un jour)

# 4) Non-régression santé
sudo dmesg | grep -ciE 'Machine check|mce:|PCIe Bus Error'   # 0 réel (hors « MCE: In-kernel… »)
uptime ; systemctl is-active cyan-skillfish-governor-smu.service bc250-fancurve.service bc250-thermal-guard.service
cat /run/bc250-thermal.state ; curl -fsS https://bc250.blue-avior.ts.net/health   # depuis le LAN/passerelle
```

### 5.4 Mesures A/B à faire (dans des fenêtres dédiées, hors production)

Protocole général : une variable à la fois ; A = sans tables ACPI (état actuel,
mesuré avant reboot ou via rollback), B = tables ACPI actives (après reboot) ;
même instrumentation 1 Hz vers fichier persistant (edge, Tctl, `power1_average`,
`power1_input`, SCLK, `vddgfx`, `vddnb`, PWM, `fan2_input`, usage C-states,
`/proc/cpuinfo` MHz, `MemAvailable`, `/run/bc250-thermal.state`, plage D-Bus) +
relevé prise `bc250-plug`/logs passerelle côté opérateur ; noter UTC et heure
locale ; sauvegarder les journaux hors de la carte.

1. **Idle (repos réel, aucun `llama-server`)** : 2 min de stabilisation puis 5 min
   d'échantillonnage à 1 Hz. Relever moyenne/médiane/min/max de PPT
   (`power1_average`, `power1_input`), tension prise si disponible, Tctl, edge,
   fréquence cœur (`/proc/cpuinfo` + `turbostat`), usage C1/C2. Comparer A vs B.
   Le gain en watts n'est pas chiffrable ici (aucune mesure au repos dans cette
   passe) ; le ticket cite 45–47 W idle côté CPU — à confirmer.
   - Option « GPU 500 vs 1000 MHz » : elle nécessite de changer
     `bc250_governor_min_mhz` (1000 → 500, safe-point 500@700 déjà dans la table)
     et donc touche au gouverneur SMU ; **à ne faire qu'après validation #359**
     (resets 0xCF9) et dans un protocole séparé (A/B/A, arrêt si reset/throttle).
     Non exécuté, non planifié dans la même fenêtre que les tables ACPI.
2. **Charge soutenue** : Muse-Glimmer-1.5-30B-12G-DMix-IQ3_M **3 runs** +
   Qwen3.6-35B-A3B-UD-IQ2_XXS **1 run** (même binaire `v4` `patched-a08d6ab7-v4`
   et mêmes flags que le bench de référence ; harnais avec `waitcool`, timeout,
   `THERMAL_ABORT` edge ≥ 87 °C / Tctl ≥ 86 °C comme #359/#368). Pour chaque run :
   Tctl max, edge max, PPT moyenne/max (`power1_average`, `power1_input`),
   nombre de throttles gouverneur (85 °C) et garde-fou (`THROTTLE` dans journal),
   `pp512` et `tg128`. Critères : pas de régression > 2 % sur `pp512`/`tg128` vs
   A ; pas de pic Tctl/edge supérieur à A ; 0 erreur ACPI/MCE/AER ; 0 reset.
   Arrêt immédiat si reset, freeze, edge ≥ 90 °C, Tctl ≥ 88 °C, 3 throttles
   garde-fou en 5 min ou `MemAvailable` < 300 Mo.
3. **Interprétation** : si B réduit la conso idle et/ou les températures sans
   régression de débit, adopter (garder `bc250_acpi_fix_enabled: true` dans le
   rôle) ; sinon rollback §3.5 et documenter les chiffres.

### 5.5 Critères d'échec → rollback immédiat

- Absence de `Table Upgrade` ou nouvelle erreur ACPI au-delà des 12+12
  disparues ; `acpi-cpufreq`/cpuidle non exposés après reboot.
- Reset, freeze, clavier/écran/veille cassés, régression > 2 %, crash
  `test-backend-ops` non lié à un modèle.
- Rollback §3.5, puis vérifier au boot suivant : 3 tables d'origine (SSDT1 rev 1),
  `Table Upgrade` absent, `cpupower` de nouveau sans driver.

## 6. Plan Phase 2 — undervolt CPU prudent (`bc250-collective/bc250_smu_oc`)

### 6.1 Ce que fait l'outil (clone `17294cb`, 21/11/2026, MIT)

- `bc250_smu` : transporte les messages SMU par **lecture/écriture de
  `/sys/bus/pci/devices/0000:00:00.0/config`** (offsets `0xB8` = index registre,
  `0xBC` = donnée), avec `fcntl.flock(LOCK_EX)` sur le descripteur du fichier
  config pour toute la transaction (commit `17294cb` : « fix: #8 locks at the
  wrong granularity »). Files d'attente SMU : q0..q4 (adresses `0x03B1xxxx`).
- `bc250-detect` : balaye un `scale` de courbe VID (`q3_0x50_scale_f_vid_curve`,
  signé -50..0) et la fréquence cible (`q3_0x8f_set_max_cpu_boost_clk`) en
  lançant `stress --cpu N` entre chaque essai ; lit la tension CPU courante via
  SMU (`q3_0x36_get_current_cpu_voltage`) ; fixe au passage les limites de
  température CPU et GPU (`q3_0x8b`/`q3_0x8c`, `-t`, défaut 90 °C) et désactive
  `extra_cpu_gpu_voltage` (`q3_0x9a`). Sans `--keep`, `atexit` restaure les
  défauts (`q3_0x8f(3500)`, `q3_0x50(0)`, extra voltage off, températures 100 °C).
  Avec `--keep`, le réglage reste jusqu'au reboot (les réglages SMU ne survivent
  pas au reboot tant qu'aucun service n'est installé). Écrit `overclock.conf`
  dans le répertoire courant.
- `bc250-apply --apply <conf>` applique un fichier ; `--install` écrit
  `/etc/bc250-smu-oc.conf` + `/etc/systemd/system/bc250-smu-oc.service`
  (**persistance — interdite avant validation**).
- `bc250_limits.py` : `freq_min=3500`, `freq_max=4500`, `vid_min=950`,
  `vid_max=1325`, `temp_min=0`, `temp_max=100`, `scale_min=-50`, `scale_max=0`.
  `int_vid` refuse `< 950` et `> 1325` ; `int_freq` refuse `< 3500` et `> 4500`.
- README amont : « The stock core voltage at 3.5 GHz is around 1180 mV » ;
  recommande `bc250-detect --frequency 3500 --vid 1000 --keep` pour un undervolt
  sans OC ; « Avoid running these tools alongside an SMU governor that locks
  individual PCI config accesses. Concurrent tools must hold the same PCI config
  file lock for the full mailbox transaction. » ; avertissement : ne pas dépasser
  ~1,325 V (« Always make sure that CPU core voltage ("Vid") does not exceed
  1.325 V »), l'OC fréquence sans undervolt peut détruire le matériel (une
  carte brickée selon l'auteur).

### 6.2 Risques SMU/PCI et coordination avec `cyan-skillfish-governor-smu`

- Le gouverneur GPU actif (`cyan-skillfish-governor-smu` v0.4.15, Rust) utilise
  **le même couple PCI** : `/sys/devices/pci0000:00/0000:00:00.0/config` (fd 5
  ouvert en permanence), chaînes `flock`, `Failed to remove flock`,
  `src/smu/mailbox.rs`, et `dmesg` : `pci 0000:00:00.0: cyan-skillfish-:
  Unexpected write to kernel-exclusive config offset b8`. Il est configuré
  `[gpu] set-method = "smu"`.
- Les deux programmes partagent donc le même chemin registre (`0xB8/0xBC`) et le
  même mécanisme `flock` sur le fichier config. **Go/no-go** : avant tout essai,
  établir que (a) le gouverneur prend bien le même `flock` exclusif pour chaque
  transaction complète (relire la source amont du gouverneur ou tracer
  `flock`/`strace` en fenêtre dédiée — non fait ici), ou (b) plus sûr : arrêter
  `cyan-skillfish-governor-smu.service` pendant la fenêtre d'essai (le GPU reste
  alors sans asservissement de fréquence ; à décider par l'opérateur) et le
  relancer ensuite. **Ne jamais lancer `bc250-detect`/`bc250-apply` avec le
  gouverneur actif sans cette vérification** : une réponse de mailbox SMU lue par
  le mauvais consommateur (gouverneur vs outil) peut produire une fréquence ou
  une tension incohérente.
- Autres risques : l'outil écrit des registres SMU « avec un contrôle de validité
  minimal » (README) ; une tension trop basse provoque du *clock stretching* ou
  un reset ; une fréquence > 3500 ou une tension > 1300 approche la zone
  d'endommagement ; les resets 0xCF9 récents (#359) ne sont pas expliqués — un
  undervolt pourrait masquer ou aggraver une marge déjà faible, d'où l'exigence
  d'un protocole pas-à-pas et d'un arrêt au premier incident.

### 6.3 Garde-fous absolus

1. **Jamais d'OC fréquence** : `-f 3500` uniquement (rester ≤ 3500 MHz stock) ;
   ne jamais passer `--frequency` > 3500 ni `q3_0x8f` > 3500.
2. **`Vid ≤ 1300 mV` plafond absolu** (plus strict que `vid_max=1325` de
   l'outil) : vérifier la tension mesurée rapportée par `q3_0x36` à chaque
   palier ; si > 1300 mV, arrêt et retour au palier précédent.
3. **Coordination SMU/PCI** : §6.2 tranchée (même verrou vérifié ou gouverneur
   arrêté dans la fenêtre) avant le premier message SMU.
4. **Jamais de persistance au boot** : pas de `bc250-apply --install`, pas de
   `systemctl enable bc250-smu-oc`, pas de fichier dans `/etc/systemd/system` ;
   `--keep` seulement pour la durée du test (réinitialisé par reboot ou par
   `bc250-detect` sans `--keep`/`revert_defaults`). Ne rien laisser dans
   `/etc/bc250-smu-oc.conf`.
5. **Paliers uniquement** : 1120 → 1080 → 1040 → 1000 mV, un palier à la fois,
   avec validation complète avant de descendre. Ne pas aller sous 1000 mV sans
   décision explicite ultérieure (l'outil autorise 950, pas notre plan).
6. **Prérequis outil non installé aujourd'hui** : `stress` (binaire appelé par
   `stress_helper.py` de `bc250-detect`) est **absent** de la carte (seuls
   `/usr/bin/stress-ng`, `/usr/bin/python3` 3.15, `/usr/bin/pip` présents ; pas
   de `pipx`). Prévoir son installation (paquet en couche `rpm-ostree install
   stress` + reboot, ou copie d'un binaire vérifié dans la fenêtre) ou exécuter
   un stress équivalent en parallèle — à décider et documenter avant la fenêtre ;
   ne pas modifier l'outil pour contourner ses limites. Cloner l'outil à commit
   épinglé (`17294cb`) dans `/var/tmp` et l'exécuter depuis un venv ou en
   `python3` depuis le clone (ne pas toucher `/usr`).
7. **Fenêtre** : maintenance passerelle drainée, `llama-swap` arrêté, aucune
   autre charge ; secours physique/clavier disponible ; pile CMOS saine
   recommandée.

### 6.4 Protocole par palier (à exécuter plus tard, jamais dans cette passe)

Pour chaque `V` ∈ {1120, 1080, 1040, 1000} mV :

1. **État propre** : redémarrage ou `revert_defaults` (vérifier absence de
   service `bc250-smu-oc`, `bc250_apply --apply` non utilisé).
2. **Baseline** : relever tensions/fréquences (SMU `q3_0x36`, `gdd` hwmon
   vddgfx/vddnb, SCLK, `/proc/cpuinfo` MHz), températures, PPT, `dmesg`.
3. **Application** : `sudo bc250-detect -f 3500 -v "$V" -t 90 --keep -c
   /var/tmp/overclock-$V.conf` (ou réutiliser le `scale` du fichier via
   `bc250-apply --apply`, sans `--install`). Noter le `scale` trouvé et la
   tension mesurée par l'outil (doit être ≤ `V` ≤ 1300 mV).
4. **Stress CPU** : `stress-ng --cpu 12 --timeout 120s --metrics` (12 threads,
   120 s) avec logger 1 Hz (edge, Tctl, PPT, SCLK, vddgfx, RPM, `/proc/cpuinfo`
   MHz, état gouverneur/garde-fou). Critères : pas de reset/freeze, pas de
   dépassement Tctl/edge au-delà de la baseline ACPI, pas de clock stretching
   anormal (Bzy_MHz sous charge ne s'effondre pas), pas de nouvelle erreur.
5. **Validation GPU/LLM** : `test-backend-ops` (binaire llama.cpp courant),
   puis `llama-bench` Muse-Glimmer-1.5-30B **et** Qwen3.6-35B-A3B (mêmes flags
   que le bench de référence, `pp512`/`tg128`), 3 runs Muse ; comparer à la
   baseline (même binaire, même modèle, sans undervolt) : régression ≤ 2 %,
   températures/PPT ≤ baseline. Si non : revenir au palier précédent (ou
   `revert_defaults`) et s'arrêter.
6. **Journal noyau** : `dmesg | grep -ciE 'Machine check|mce:'` = 0 (hors ligne
   d'init), compteurs AER inchangés (`aer_dev_*`), **aucun nouveau boot/reset**
   (vérifier `uptime`/`journalctl --list-boots` : la ligne `Previous system reset
   reason [0x40080400]` est constante au boot sur cette carte, cf. #359 §2 — le
   critère « 0 0xCF9 » signifie « aucun reset », pas « chaîne absente de
   dmesg »).
7. **Fin de palier** : si tous les critères passent, consigner les mesures,
   passer au palier suivant (ou s'arrêter au premier échec) ; après la session,
   `revert_defaults`/reboot et vérifier que rien n'est persisté (`ls
   /etc/bc250-smu-oc.conf /etc/systemd/system/bc250-smu-oc.service` absents,
   `systemctl is-enabled bc250-smu-oc` inconnu).
8. **Adoption** : seulement après validation multi-paliers et accord opérateur
   pourra-t-on envisager un service persistant — hors périmètre de cette passe
   et interdit sans validation.

### 6.5 Critères go/no-go Phase 2

| Critère | Go si… | No-go si… |
|---|---|---|
| Phase 1 | tables ACPI validées en charge (pas de régression, 0 erreur) | Phase 1 non validée ou instable |
| Stabilité carte | pas de reset récent non expliqué ; protocole #359 suivi ; fenêtre propre | resets 0xCF9 actifs / carte en production |
| SMU/PCI | verrou `flock` mutuel prouvé **ou** gouverneur arrêté dans la fenêtre | doute sur le verrou / gouverneur actif non coordonné |
| Outillage | `stress` disponible, outil cloné au commit `17294cb`, baseline enregistrée | outil non prêt, pas de logger, pas de sauvegarde |
| Limites | `-f 3500`, paliers ≥ 1000 mV, mesure ≤ 1300 mV | toute valeur > 3500 MHz, > 1300 mV, ou persistance |
| Rollback | reboot/`revert_defaults` testé, secours physique OK | pas de secours, carte distante sans issue |

## 7. Changements candidats dans le worktree

- `roles/bc250_node/defaults/main/40_cooling_and_power.yml` : ajout de
  `bc250_acpi_fix_enabled: false`, `bc250_acpi_fix_version: "v1.1.1"`,
  `bc250_acpi_fix_cpio_sha256: "b2f5cd…956b"`, `bc250_acpi_fix_cpio_url`
  (URL épinglée), `bc250_acpi_fix_cpio_path: /boot/acpi_override.cpio`,
  `bc250_acpi_fix_grub_value: "../../acpi_override.cpio"`.
- `roles/bc250_node/tasks/acpi.yml` (nouveau) : toutes les tâches sont
  conditionnées à `bc250_acpi_fix_enabled | bool` — répertoire
  `/var/backups/bc250-acpi`, relevé `stat` du propriétaire/groupe/mode d'origine
  puis sauvegarde `force: false` de `grub.cfg` et `grubenv` avec ces attributs
  (aucun mode codé en dur ; restauration exacte par `cp -a`), `get_url` avec `checksum: "sha256:{{ … }}"` vers
  `/boot/acpi_override.cpio`, `lineinfile` créant `/etc/default/grub` avec
  `GRUB_EARLY_INITRD_LINUX_CUSTOM`, lecture `grub2-editenv … list`,
  `/usr/bin/ujust regenerate-grub` seulement si le cpio/la variable a changé ou
  si `early_initrd=` manque dans `grubenv`, message « redémarrage requis » —
  **aucun reboot, aucun `systemctl`, aucun `bc250_smu_oc`**.
- `roles/bc250_node/tasks/main.yml` : import de `acpi.yml` avec `tags: [acpi]`
  (après `power.yml`).
- `tests/test_power_and_cooling.py` : classe `CorrectifAcpiCstatesPstates`
  (tests statiques : désactivation par défaut, épinglage release/SHA256,
  conditionnement de chaque tâche, absence de reboot, sauvegarde/rollback,
  présence du rapport et de ses garde-fous).

Le candidat n'est ni appliqué, ni testé sur la carte ; les défauts déployés
restent inchangés tant que `bc250_acpi_fix_enabled` vaut `false`.

## 8. Limites et éléments non vérifiés

- **Aucun test matériel** : pas de reboot, pas de chargement des tables, pas de
  vérification `Table Upgrade`/`cpupower` après application, pas de mesure A/B.
  Tout ce qui suit est un constat de lecture ou une attente à confirmer.
- **Carte en production** (`llama-server` Nemotron, ~47 % CPU) : aucune mesure
  au repos, donc ni la conso idle 45–47 W ni le constat « 3,5 GHz au repos » ne
  sont re-mesurés ; `turbostat` ne montre qu'un instantané sous charge.
- **Pas d'accès aux logs prise/passerelle** (`bc250-plug` absent de la carte et
  du PATH local ; `/admin/status` non interrogé avec jeton) : impossible de
  croiser puissance secteur ou état de prise.
- **Tension cœur CPU non télémétrée** : NCT6686 Vcore/SoC/VDDP/DRAM = 0 ;
  `vddgfx`/`vddnb` sont les rails GPU/SoC, pas le Vcore CPU. Le décodage du champ
  VID des MSR PStateDef lus n'est pas fait ici (seuls les bruts sont reportés).
- **Recette GRUB non exécutée** : la chaîne `grub2-mkconfig` → `10_linux` →
  `grubenv early_initrd` → `blscfg` est établie par lecture des scripts et des
  chaînes de `grubx64.efi`, pas par un boot réel ; le comportement de
  `ujust regenerate-grub` sur cette image et la création de `/etc/kernel/cmdline`
  restent à confirmer en fenêtre. Non vérifié aussi : le temps de chargement
  supplémentaire de l'initrd early (négligeable a priori, non mesuré).
- **`SSDT` compatibles mais non testés sur cette carte précise** : les tables
  viennent d'un projet tiers (testé par son auteur sur BIOS 1.00–5.00 et cartes
  6/8 cœurs) ; le comportement des stubs `\APTS`/`\AWAK`/`\AFN7` et des `_CSD`/
  `_PSD` sur cette carte n'est pas vérifié ici.
- **ansible-lint non exécuté localement** (le paquet installé sur Windows échoue
  sur `No module named 'grp'`) : le YAML ajouté est valide structurellement
  (lu par PyYAML) et les tests unitaires passent, mais le job CI `ansible-lint`
  reste à confirmer.
- **Phase 2 non outillée** : `bc250_smu_oc` n'est pas installé sur la carte,
  `stress` est absent, aucun message SMU n'a été émis, le verrou `flock` du
  gouverneur n'a pas été tracé (seules les chaînes du binaire et le fd ouvert
  l'attestent).
- **Version de l'outil/des tables** : étude arrêtée au 27/12/2026 (release
  `v1.1.1`, tête `8a49762`) ; toute nouvelle release devra être ré-évaluée et
  ré-épinglée (ne jamais utiliser `latest`).

## 9. Recommandation

1. **Ne pas modifier la carte maintenant** (production en cours, resets 0xCF9
   récents non expliqués) : le travail de cette passe reste documentaire et
   candidat désactivé.
2. **Prochaine fenêtre (Phase 1)** : appliquer `v1.1.1` selon §5.2 après avoir
   coché §5.1 ; vérifier §5.3 ; mesurer A/B §5.4 ; conserver `bc250_acpi_fix_enabled:
   true` seulement si les critères sont tenus, sinon rollback §3.5.
3. **Phase 2 seulement après** validation Phase 1 + stabilité + coordination
   SMU/PCI établie ; suivre §6.3–6.5 sans jamais persister ni dépasser
   `3500 MHz`/`1300 mV`, paliers 1120 → 1000 mV, arrêt au premier incident.
4. **Avant tout** : remplacer la pile CR2032 (`VBat` 2,03 V) et conserver les
   sauvegardes `grub.cfg`/`grubenv` ; rappel : la ligne `0xCF9/parity` constante
   au boot n'est pas un critère (cf. #359).

## Annexe — extraits bruts représentatifs

```text
# cpupower frequency-info (27/12/2026 ~15:51 UTC)
analyzing CPU 7:
  no or unknown cpufreq driver is active on this CPU
  available cpufreq governors: Not Available
  boost state support:
    Supported: no
    Active: no
    Boost States: 0
    Total States: 8
    Pstate-P0:  3200MHz
    Pstate-P1:  2550MHz
    Pstate-P2:  2325MHz
    Pstate-P3:  1960MHz
    Pstate-P4:  1820MHz
    Pstate-P5:  1600MHz
    Pstate-P6:  1271MHz
    Pstate-P7:  800MHz

# cpupower idle-info
CPUidle driver: none
CPUidle governor: menu
analyzing CPU 7:
CPU 7: No idle states

# dmesg (extraits)
[    0.005576] ACPI: SSDT 0x000000007DE28350 000618 (v01 AMD    AMD CPU  00000001 AMD  00000001)
[    0.005590] ACPI: SSDT 0x000000007DE36E70 001942 (v01 AMD    AmdTable 00000001 INTL 20120913)
[    0.314712] ACPI BIOS Error (bug): Could not resolve symbol [\_PR.C000], AE_NOT_FOUND (20260408/dswload2-162)
… (x12 de C000 à C00B)
[    0.315506] ACPI: 3 ACPI AML tables successfully acquired and loaded
[    0.916642] amd_pstate: the _CPC object is not present in SBIOS or ACPI disabled
[    0.920320] x86/amd: Previous system reset reason [0x40080400]: software wrote 0x6 to reset control register 0xCF9
[    0.920325] x86/amd: Previous system reset reason [0x40080400]: a parity error occurred
[   13.581536] pci 0000:00:00.0: cyan-skillfish-: Unexpected write to kernel-exclusive config offset b8

# MSR cpu0 lus (od -tx8 /dev/cpu/0/msr), 27/12/2026
0xC0010063 = 0000000000000000   (cpu11 : 0000000000000006)
0xC0010064 = 8000000048140880
0xC0010065 = 8000000046540866
0xC0010066 = 8000000045d4085d
0xC0010067 = 8000000044d40a62
0xC0010068 = 8000000044940a5b
0xC0010069 = 8000000044140c60
0xC001006a = 8000000043140e59
0xC0010073 = 0000000000000413

# hwmon / sensors sous production (~15:51 UTC, 6 échantillons 1 Hz)
edge=78–79 °C ; Tctl=81,1–81,6 °C ; power1_average=85,9–101,0 W ; power1_input=73,2–114,0 W
sclk=1220 MHz ; vddgfx=831–843 mV ; vddnb=1099–1112 mV ; pwm2=255 ; fan2=2090 tr/min
/run/bc250-thermal.state : temp_c=78 throttled=0 cap_mhz=1850

# /boot/grub2/grubenv (extrait)
boot_success=1

# e-tho/bc250-acpi-fix — release v1.1.1 (API GitHub)
acpi_override.cpio  3584  sha256:b2f5cd6279ef5992f6482a1702e1dd5c0ebeeaf950fde487d7556ef7a291956b
SSDT-CPU.aml        1019  sha256:9cfc1a254ea8814988d5a700e2dba8ebbe4f290a3895435512ea8afa3ba6a46f
SSDT-PST.aml        1339  sha256:cb3c96c622d2d653777020283c434f92c26bf2c83502a27d9a398f98424a771f
SSDT-STUBS.aml        60  sha256:c219ce775476725d49739024e149556228436a1c3faf0768a7c3eff9d85f66c2
```
