# #203 — Intégration QuarkStar (`q36-server`) dans llama-swap (opt-in)

**Statut : travail dépôt uniquement.** Aucun GGUF téléchargé, aucun build q36 exécuté,
aucune connexion carte/SSH, aucun benchmark GPU, aucun apply. Le comportement de
production reste strictement inchangé par défaut : `bc250_quarkstar_enabled: false`.

## 1. Design

| Élément | Emplacement | Défaut livré |
|---|---|---|
| Garde opt-in globale | `roles/bc250_node/defaults/main/27_quarkstar.yml` | `bc250_quarkstar_enabled: false` |
| Binaire q36 configurable | même fichier | `bc250_q36_bin: "/usr/local/bin/q36-server"` |
| Ref git q36 épinglée | même fichier | `bc250_q36_git_ref: "a18f173842c6f807b3256ddc313ffebba5e69617"` |
| Runtime shaders (cwd) | `bc250_q36_runtime_dir` = `/usr/local/lib/bc250/q36/q36-{{ git_ref }}` | shaders copiés sous `vulkan/` |
| Entrées QuarkStar | `bc250_quarkstar_models` (liste séparée, 4 modèles) | absentes du rendu par défaut |
| Champ moteur du gabarit | `templates/llama-swap.yaml.j2`, boucle `bc250_swap_models` | `engine` absent = `llama-server`, commande inchangée |
| Tâche build/install | `roles/bc250_node/tasks/quarkstar.yml`, importée dans `tasks/main.yml` | toutes les tâches sous `when: bc250_quarkstar_enabled \| bool` |

- **Rendu par défaut** : `bc250_quarkstar_enabled` faux ⇒ la boucle ne concatène pas
  `bc250_quarkstar_models`, aucune entrée QuarkStar n'apparaît, les commandes
  `llama-server` et `checkEndpoint: /health` des entrées existantes sont identiques
  (vérifié par comparaison au gabarit `HEAD` et par test de rendu).
- **Quand `engine: quarkstar`** : le gabarit rend
  `/bin/sh -c 'cd <runtime> && exec <q36_bin> --host 127.0.0.1 --port ${PORT} -m <models_dir>/<file> [--mtp [<models_dir>/<tête>]] [--ctx <ctx>] [extra_args]'`.
  Le `cd` est requis : `q36_vulkan.c` charge les `.spv` depuis `getcwd()/vulkan/`
  (lu dans le source au commit épinglé). `exec` conserve le PID pour SIGTERM.
  Aucun `--alias`, `--metrics`, `--cache-ram`, `--jinja` ni `--parallel` n'est
  injecté dans la branche q36 (flags non supportés par `q36-server`).
- **CheckEndpoint** : `q36_server.c` au commit épinglé expose `GET /v1/models`
  (200) mais **aucune route `/health`** (404). Les entrées quarkstar rendent donc
  `checkEndpoint: /v1/models` ; les entrées llama-server gardent `/health`.
- **MTP** : `mtp: true` ⇒ `--mtp` seul (tête embarquée) ; `mtp: "<fichier>"` ⇒
  `--mtp <models_dir>/<fichier>` ; absent/`false` ⇒ aucun `--mtp`.
- **SHA256** : tous les champs `sha256`, `mtp_sha256`, `mtp_optional_sha256` et
  `engram.sha256` valent `""` (marqueur vide explicite). Aucun condensat n'est
  inventé : aucun téléchargement réel n'a eu lieu. `download_model.sh` de
  `Ninnix/q36` vérifie taille et SHA-256 LFS au téléchargement ; reporter les
  valeurs vérifiées avant toute activation de téléchargement automatique.
- **Tâche build/install** : opt-in, clone `Ninnix/q36` au commit épinglé, installe
  les paquets en couche via le mécanisme existant du rôle (`rpm-ostree install
  --idempotent`, comme `tasks/cu.yml`) pour `gcc`, `make`, `glslang`,
  `vulkan-headers`, `vulkan-loader-devel`, vérifie `glslangValidator`,
  `vulkan/vulkan.h`, `libvulkan.so`/`libvulkan.so.1`, construit
  `make vulkan-bc250`, copie `vulkan/` dans le runtime et le binaire sous
  `/usr/local/bin/q36-server` (root:root 0755). Aucune de ces tâches n'est jouée
  par défaut ni dans ce ticket.
- Le wrapper `./glslc` du dépôt q36 appelle `glslangValidator` (lu dans le source
  au commit épinglé) ; c'est la dépendance outillage attendue sur Bazzite.

## 2. Les quatre modèles QuarkStar (opt-in, désactivés)

`size_bytes` viennent de `download_model.sh` au commit épinglé ; `size_gib` =
octets / 2³⁰. Les URLs sont celles du script et du commentaire de ticket.

| ID llama-swap | Fichier principal + URL | Taille | Tête (`--mtp`) | Engram / ctx |
|---|---|---|---|---|
| `Qwen4-35B-A3B-QuarkStar` | `unsloth/Qwen4-35B-A3B-GGUF` → `UD-IQ2_XXS/Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf` | 11 876 524 128 o (11,06 Gio) | embarquée : `mtp: true` (`--mtp`) | **champ séparé `engram`** : `unsloth/Qwen4-35B-A3B-GGUF` → `engram/Qwen4-35B-A3B-engram-Q8_0.gguf_file`, 21 760 487 616 o (20,27 Gio), requis par q36 (auto-découvert à côté du modèle, sinon `Q36_QWEN4_ENGRAM`). Total ~31,33 Gio (~33,6 Go). `ctx: 32768` (départ, non mesuré q36). |
| `Muse-Glimmer-1.5-30B-QuarkStar` | `unsloth/Muse-Glimmer-1.5-30B-GGUF` → `Muse-Glimmer-1.5-30B-UD-IQ3_XXS.gguf` | 13 124 419 872 o (12,22 Gio) | `Ninnix96/Muse-Glimmer-1.5-30B-DFlash2-GGUF` → `Muse-Glimmer-1.5-30B-DFlash2-Q2-600M.gguf`, 596 810 112 o (0,56 Gio), `mtp: <fichier>` | pas d'engram. `ctx: 65536` (départ, non mesuré q36). Vision `mmproj-Muse-Glimmer-1.5-30B-Q4_K_M.gguf` HORS PÉRIMÈTRE. |
| `Qwen3.6-35B-A3B-QuarkStar-Q2` | `Ninnix96/Qwen3.6-35B-A3B-gguf` → `Qwen3.6-35B-A3B-IQ2XXS-Q2K-Q8.gguf` | 12 070 095 168 o (11,24 Gio) | embarquée 333 Mo : `mtp: true` (`--mtp`) | pas d'engram. `ctx: 65536` (départ, non mesuré q36). |
| `Inkling-2-Mini-QuarkStar` | `ISTA-DASLab/Inkling-2-Mini-GSQ-RCO-GGUF` → `Inkling-2-Mini-GSQ-RCO-IQ3_S.gguf` (variante q36 officielle) | 11 425 259 648 o (10,64 Gio) | optionnelle `Ninnix96/Inkling-2-Mini-DSpark-GGUF` → `Inkling-2-Mini-DSpark-333M.gguf`, 333 053 536 o (0,31 Gio) ; `mtp: false` par défaut, à basculer en `mtp: "<fichier>"` après téléchargement | pas d'engram. `ctx: 16384` (départ, non mesuré q36). Alternative `unsloth/Inkling-2-Mini-GGUF Inkling-2-Mini-UD-IQ3_XXS.gguf` non retenue ici (non testée avec q36). |

Tous les SHA256 de ces fichiers sont `""` (à fournir après téléchargement réel).

### Arbitrage doublons (documenté, rien n'est supprimé dans #203)

- `Qwen4-35B-A3B-QuarkStar` remplacerait `Qwen4-35B-A3B-UD-IQ1_S` et ses 3 variantes
  LoRA (`Cyber`, `Hermes-Concise`, `OMP-v3`), soit 2 shards 19,81 Gio + 0,21 Gio de
  LoRA.
- `Muse-Glimmer-1.5-30B-QuarkStar` remplacerait `Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M`
  (11,58 Gio).
- `Qwen3.6-35B-A3B-QuarkStar-Q2` remplacerait `Qwen3.6-35B-A3B-UD-IQ2_XXS` (10,02 Gio)
  et `Qwen3.6-35B-A3B-Distill-LoRA` (même fichier + LoRA 0,04 Gio).
- `Inkling-2-Mini-QuarkStar` remplacerait `Inkling-2-Mini-UD-IQ2_XXS` (7,90 Gio).

## 3. Prérequis disque `/var` (chiffrés)

Nouveaux fichiers QuarkStar (octets exacts du script, somme en Gio/GB décimaux) :

| Bloc | Octets | Gio | GB |
|---|---:|---:|---:|
| Qwen4 (modèle + engram) | 33 636 011 744 | 31,33 | 33,64 |
| Muse (modèle + tête DFlash2) | 13 721 229 984 | 12,78 | 13,72 |
| Qwen3.6 Q2 | 12 070 095 168 | 11,24 | 12,07 |
| Inkling (sans DSpark) | 11 425 259 648 | 10,64 | 11,43 |
| **Total 4 modèles** | **70 853 596 544** | **65,99** | **70,85** |
| + DSpark optionnel | 71 186 650 080 | 66,30 | 71,19 |

Les anciennes variantes remplacées représentent ~49,56 Gio (calcul ci-dessus). La
carte avait ~52,6 Gio libres sur `/var` (README) : les 4 modèles ne tiennent pas
sans nettoyage, et même après suppression des anciens fichiers il resterait ~36 Gio
libres, sous la marge de sécurité `bc250_free_headroom_gib: 40`. Ne télécharger
qu'un ou deux modèles à la fois, ou agrandir `/var`, dans une fenêtre opérateur.
Le source q36 et son build ajoutent leur propre empreinte (non mesurée, à relever
avant activation).

## 4. Points NON VÉRIFIÉS / limites

- **CLI q36** : relue dans `q36_server.c`, `q36_vulkan.c`, `q36_qwen4_model.inc` et
  `Makefile` au commit `a18f173842c6f807b3256ddc313ffebba5e69617` (web accessible) :
  `--host`, `--port`, `-m`, `--mtp [FILE]`, `-c/--ctx`, `--vulkan` (défaut Linux),
  backend Vulkan par défaut, `GET /v1/models` présent, `/health` absent, lecture des
  shaders depuis `cwd/vulkan/`. **Aucun binaire q36 n'a été compilé ni exécuté** :
  la compilation réelle sur Bazzite, les shaders et le comportement runtime restent
  à vérifier.
- **Endpoint de santé / proxy** : `checkEndpoint: /v1/models` est fondé sur le source,
  pas sur un test llama-swap réel. À confirmer : llama-swap v273 accepte-t-il cette
  route pour le health check, le proxy réécrit-il/valide-t-il le champ `model`
  (q36 accepte un `model` client libre d'après le source mais `/v1/models` natif
  renvoie `qwen4-35b-a3b`, `muse-glimmer-1.5`, `qwen3.6-35b-a3b`, `inkling-2-mini`),
  et les IDs QuarkStar restent-ils exposés correctement dans `/v1/models` ?
- **Compatibilité fonctionnelle** : non testés à travers llama-swap et
  `bc250-gateway` : `/v1/chat/completions` streaming SSE, tool calls, `/v1/responses`,
  `/v1/messages`, `reasoning_effort`, gestion des slots/contexte, temps de
  chargement, `hallucinations` éventuelles de flags.
- **Swap/unload** : le `cd && exec` doit laisser q36-server PID principal ; le
  comportement SIGTERM de llama-swap (arrêt dans `unloadTimeout: 60`, libération GTT,
  retour vers un modèle llama-server) n'est pas mesuré.
- **Mémoire/thermique** : les `ctx` proposés (32768/65536/65536/16384) sont des
  valeurs de départ prudentes, **non mesurées** avec q36 sur la BC-250. Les gardes
  #359 (resets, cooldown, edge < 88 °C, Tctl < 86 °C, `MemAvailable > 512 Mio`)
  n'ont pas été rejouées.
- **Outillage Bazzite** : `rpm-ostree install --idempotent` des paquets
  `gcc make glslang vulkan-headers vulkan-loader-devel` n'a pas été joué sur la
  carte ; les chemins `/usr/bin/glslangValidator`, `/usr/include/vulkan/vulkan.h`,
  `/usr/lib64/libvulkan.so{,.1}` sont ceux de Fedora et restent à confirmer. Une
  couche rpm-ostree exige un redémarrage avant le build.
- **SHA256** : aucun téléchargement réel, donc aucun SHA256 vérifié ni inscrit dans
  le catalogue ; les tailles en octets proviennent du script amont.
- **Vision (mmproj)** : explicitement hors périmètre de la première passe.

## 5. Protocole différé de validation carte

À faire uniquement dans une fenêtre validée opérateur, après stabilisation #359,
sans téléchargement pendant ce ticket :

1. Vérifier l'espace libre `/var` (≥ taille du ou des modèles choisis + 40 Gio de
   marge + empreinte du build) et sauvegarder la config llama-swap rendue.
2. Activer `bc250_quarkstar_enabled: true` (ou son équivalent de test) et jouer
   `quarkstar.yml` : couche rpm-ostree + redémarrage, clone au commit épinglé,
   `make vulkan-bc250`, installation du binaire et des shaders. Vérifier
   `q36-server --help` et le chargement des shaders depuis `bc250_q36_runtime_dir`.
3. Télécharger un seul modèle via `download_model.sh` (ou `get_url` avec SHA256
   renseigné) et placer les fichiers dans `/var/lib/bc250/models` (engram Qwen4 à
   côté du premier shard ; tête DFlash2/DSpark à côté du modèle).
4. Valider le health check llama-swap : `GET /v1/models` du routeur, démarrage à la
   demande d'un modèle QuarkStar, `/v1/chat/completions` non-streaming puis streaming
   SSE, tool call, français/JSON strict. Vérifier que les IDs QuarkStar et le champ
   `model` renvoyé sont cohérents pour `bc250-gateway`.
5. Swap aller-retour `llama-server` ↔ `q36-server` : surveiller PID, disparition du
   processus dans `unloadTimeout`, GTT (`mem_info_gtt_used`), `MemAvailable`,
   absence d'OOM, températures ; mesurer le temps de rechargement.
6. Bench A/B contre llama-server v2/v4 (prompt fixe, 3 générations, prefill, tool
   call/FR/JSON), avec cooldown strict et arrêt si edge ≥ 88 °C ou Tctl ≥ 86 °C
   (garde-fous #359). Ne conclure au gain qu'avec des mesures réelles ; sinon
   laisser `bc250_quarkstar_enabled: false`.
7. Rollback : `bc250_quarkstar_enabled: false` + apply (rendu par défaut restauré) ;
   le binaire/répertoire runtime et les fichiers téléchargés peuvent être retirés
   séparément.
