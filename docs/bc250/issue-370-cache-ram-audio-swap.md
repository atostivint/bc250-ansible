# #370 - Cache RAM du prompt (`--cache-ram`) paramétrable + `audio.swap` paramétrable

Campagne du **27/12/2026** sur la BC-250 en UMA 512 (`MemTotal` 15 194 Mio), noyau `7.2.15-ogc1.1.fc45.x86_64`, binaire de prod `/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3/llama-server`, `llama-swap` v273. Toutes les valeurs de mesures ci-dessous sont des relevés réels de cette session ; aucune n'est extrapolée. Unités mémoire binaires (Gio/Mio).

> **État de la carte** : la passe de mesure a été faite avec la passerelle en maintenance (TTL 7200), `active_requests=0` puis `llama-swap.service` utilisateur (`bc250-llm`) arrêté. La carte a été **restaurée par l'orchestrateur** après le banc : `llama-swap.service` actif (PID 57558, `local_health=200`), maintenance levée (`enabled=false`), préflight `--no-wake` `ready=true` (13,5 Gio disponibles, 70,5 °C). La rédaction de cette note n'a fait aucune mesure GPU ni touché la carte. Aucun POST `/admin/wake`, aucun cycle d'alimentation, aucun reset, aucun 0xCF9, aucun OOM pendant toute la campagne. Fichiers du banc conservés en lecture sous `/var/tmp/bench-cache-370/` (`out/*.json`, `logs/*.log`).

## 1. Objet et changements livrés

Constat du ticket : `llama-swap.yaml.j2` codait `--cache-ram 0` en dur dans la boucle des modèles et dans les forks SenseNova/Olala, et le groupe `audio` portait `swap: true` en dur. Le paramétrage est livré dans ce commit :

| Élément | Emplacement | Défaut livré |
|---|---|---|
| `bc250_swap_cache_ram` | `roles/bc250_node/defaults/main/25_swap_models.yml` | `0` (désactivé) |
| `cache_ram` par entrée de `bc250_swap_models` | même fichier, champ optionnel de chaque modèle | absent = `bc250_swap_cache_ram` |
| Rendu boucle `bc250_swap_models` | `templates/llama-swap.yaml.j2` | `--cache-ram {{ m.cache_ram \| default(bc250_swap_cache_ram) }} --metrics` |
| Forks SenseNova / Olala | `templates/llama-swap.yaml.j2`, défauts documentés dans `60_extensions.yml` | `--cache-ram {{ bc250_sensenova_cache_ram \| default(bc250_swap_cache_ram) }} --metrics` et équivalent `bc250_olala_cache_ram` |
| `bc250_audio_swap` | `roles/bc250_node/defaults/main/30_audio_and_s2s.yml` | `true` (comportement inchangé) |
| Groupe `audio` | `templates/llama-swap.yaml.j2` | `swap: {{ bc250_audio_swap \| bool \| lower }}` |

Aucune entrée du catalogue n'active `cache_ram > 0` dans ce commit : le défaut reste **0**. Aucun littéral `--cache-ram 0` ne subsiste dans le gabarit (les assertions texte et le rendu Jinja le vérifient). Les tests existants qui figeaient `--cache-ram 0 --metrics` et `swap: true` du groupe audio ont été adaptés aux expressions paramétrées, et un module `tests/test_cache_ram_audio_swap_render.py` valide le rendu Jinja + `yaml.safe_load` par défaut et avec surcharges (`cache_ram` par modèle, `bc250_swap_cache_ram` global, `bc250_audio_swap: false`, `bc250_sensenova_cache_ram`) ; il est ignoré (skip) en CI si `jinja2`/`pyyaml` sont absents, conformément à la convention texte du dépôt.

## 2. Protocole du banc `--cache-ram`

- Passerelle mise en maintenance (`POST /admin/maintenance`, raison `#370 cache`, TTL 7200), attente `active_requests=0` (~5 min), puis arrêt de `llama-swap.service` utilisateur (`bc250-llm`). Carte au repos après arrêt : GTT 13 185 024 B (0,012 Gio), `MemAvailable` ~13,7 Gio.
- Un seul `llama-server` standalone à la fois, lancé en tant que `bc250-llm` avec `LD_LIBRARY_PATH=/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3` et `GGML_VK_VISIBLE_DEVICES=0`, sur les ports 18220/18222/18223. La ligne de commande était **lue dans le `llama-swap.yaml` rendu de prod** (`/var/lib/bc250/audio/llama-swap.yaml`), seuls `--port` et la valeur de `--cache-ram` étaient remplacés ; aucun fichier de prod n'a été modifié. Pour Qwen3.6 : `--ctx-size 65536 --parallel 1 --cache-ram N --metrics --ubatch-size 512 --ctx-checkpoints 0 --cache-type-k q8_0 --cache-type-v q4_0 --flash-attn on --n-gpu-layers 999 --jinja --cache-reuse 256 --slot-save-path /var/lib/bc250/slot-cache`.
- Deux conversations distinctes **A** et **B** : préfixes synthétiques déterministes de **8 085 tokens (A)** et **8 080 tokens (B)** (comptés par `/tokenize`), questions finales fixes. Requêtes `POST /v1/chat/completions` en flux SSE, `max_tokens=8`, `temperature=0`, `enable_thinking=false`. TTFT = temps client jusqu'au premier contenu SSE ; `prompt_ms`/`cache_n` = timings renvoyés par llama-server.
- Séquence par réglage : `A_froid`, `B_froid`, puis 6 alternances `A_reprise_1, B_reprise_1, A_reprise_2, B_reprise_2, A_reprise_3, B_reprise_3`. Soit 2 tirs froids + 6 reprises.
- Refroidissement strict entre les tirs : attente `edge <= 58 °C` et `Tctl <= 62 °C` avant chaque requête (seuils opérateur : edge < 88 °C, Tctl < 86 °C). Sonde (thread 0,25 s) de `MemAvailable` (`/proc/meminfo`), GTT (`/sys/class/drm/card0/device/mem_info_gtt_used`), `edge` (`hwmon2`), `Tctl` (`hwmon3`), zram (`/sys/block/zram0/mm_stat`).
- Incident de script sans impact carte : le premier tir `cache_ram=0` a été arrêté après `A_froid` par un faux garde-fou `MemAvailable` dû à une initialisation erronée du minimum (`10**9` octets au lieu de `10**15`). Le bug a été corrigé avant les tirs 512/1024 ; aucune valeur `MemAvailable` de ce premier passage n'est utilisée (elle aurait été 953,7 Mio par construction). Une sonde au repos séparée avec `cache_ram=0` a mesuré après chargement `MemAvailable` 3 099–3 100 Mio, GTT 10,375 Gio, edge 58–59 °C / Tctl 66,5–68,0 °C.

## 3. Résultats `--cache-ram` - Qwen3.6-35B-A3B-UD-IQ2_XXS

Modèle : `Qwen3.6-35B-A3B-UD-IQ2_XXS.gguf`, port 18222, `cache_ram` en MiB.

| `cache_ram` | Tirs froids TTFT (s) | TTFT des 6 reprises A/B (s) | Médiane reprises (s) | p95 reprises (s) | `cache_n` | MemAvailable min | GTT max | edge max / Tctl max | zram max |
|---:|---|---|---:|---:|---|---:|---:|---|---:|
| 0 | **11,736** (`A_froid`, `prompt_ms=11724,178`, `prompt_n=8109`) | non mesurées (script arrêté après le 1er tir par le bug de garde-fou) | — | — | **0** | non exploitable sur ce tir (bug script) ; sonde repos : 3 099 Mio | 10,375 Gio (repos) / 10,423 Gio (tir) | 86,0 / 85,125 °C | — |
| 512 | **11,600** / **11,331** (`prompt_ms=11582,697` / `11200,650`) | 11,247 ; 11,299 ; 11,236 ; 11,334 ; 11,256 ; 11,303 | **11,278** | 11,326 | **0 partout** | **2 593,0 Mio** | **10,547 Gio** | **86,0 / 85,125 °C** | 9,5 Mio |
| 1024 | **11,501** / **11,343** (`prompt_ms=11492,627` / `11200,248`) | 11,250 ; 11,345 ; 11,261 ; 11,344 ; 11,260 ; 11,307 | **11,284** | 11,345 | **0 partout** | **2 623,2 Mio** | **10,547 Gio** | **85,0 / 83,875 °C** | 10,9 Mio |

Tokens des prompts traités : `prompt_n=8109` pour chaque A, `8105` pour chaque B, à l'identique dans les trois réglages (`cache_n=0` dans les timings de toutes les requêtes, y compris les reprises).

### Lecture / logs

- Logs serveur (512 et 1024) : `W srv load_model: cache_reuse is not supported by this context, it will be disabled`, `I srv load_model: initializing, n_slots = 1, n_ctx_slot = 65536, kv_unified = 'false'`, `I srv load_model: prompt sharing between slots is disabled: single slot`. Avec `cache_ram=0`, le log ajoute `W srv init: --cache-idle-slots requires --cache-ram, disabling`. Avec 512/1024, aucun message de sauvegarde ni de restauration d'état de slot dans le cache prompt n'apparaît, et aucune reprise ne réduit le prefill : les TTFT des reprises sont dans la même bande que les tirs froids (11,24–11,35 s), voire très légèrement supérieures.
- **Aucun gain de TTFT n'a été mesuré pour `cache_ram=512` ni `cache_ram=1024` sur Qwen3.6 dans ce build** ; la mémoire hôte supplémentaire n'est pas utilisée pour éviter le re-prefill (MemAvailable min 2,6 Gio, GTT +~170 Mio par rapport au repos). La cause exacte de `cache_n=0` reste à investiguer (contexte hybride/SWA ou `kv_unified='false'`/`--parallel 1` non supporté par le cache prompt de ce fork, ou option manquante). Les températures sont restées sous les seuils opérateur pendant ce modèle (edge max 86,0 °C, Tctl max 85,125 °C, avec refroidissement à 58/62 °C entre chaque tir froid).

## 4. Résultats `--cache-ram` - Qwen3.5-4B-Q6_K

Modèle : `Qwen3.5-4B-Q6_K.gguf` (chat vocal, `ctx 131072`, `parallel 1`, `ubatch 1024`, KV q8_0/q8_0), port 18223, `cache_ram=1024` Mio, mêmes préfixes 8 085/8 080 tokens, 2 tirs froids + 6 reprises.

| `cache_ram` | Tirs froids TTFT (s) | TTFT des 6 reprises A/B (s) | Médiane reprises (s) | p95 reprises (s) | `cache_n` | MemAvailable min | GTT max | edge max / Tctl max | zram max |
|---:|---|---|---:|---:|---|---:|---:|---|---:|
| 1024 | **9,235** / **9,371** (`prompt_ms=9225,301` / `9204,419`) | 9,527 ; 9,620 ; 9,710 ; 9,748 ; 9,803 ; 9,800 | 9,729 (9,665 toutes requêtes) | 9,802 | **0 partout** | **6 601,6 Mio** | **6,509 Gio** | **88,0 / 85,25 °C** | 10,9 Mio |

- Les reprises sont **plus lentes** que les tirs froids (9,53–9,80 s contre 9,24–9,37 s), `cache_n=0` partout : aucun apport du cache RAM sur ce modèle non plus.
- **`edge` a atteint 88,0 °C** (limite opérateur edge < 88 °C) et `Tctl` 85,25 °C sur ce modèle, malgré le refroidissement avant chaque requête ; aucun tir supplémentaire n'a été enchaîné sur Qwen3.5-4B et aucun reset/OOM n'est survenu. Toute nouvelle campagne sur ce modèle doit réduire la durée de préfill ou renforcer le refroidissement.

## 5. `audio.swap: false` - non mesuré

- Le paramètre `bc250_audio_swap` est livré avec son défaut **`true`** (comportement inchangé) et le groupe `audio` rend `swap: {{ bc250_audio_swap | bool | lower }}` (testé en rendu : `true` par défaut, `false` en surcharge).
- **Aucune mesure `stt-fr → tts-fr → stt-fr` avec `swap: false` n'a été faite dans cette passe** (budget de la session de banc épuisé après les essais cache RAM). La carte porte encore l'ancien `whisper-server` CPU `whisper-bin-ubuntu-x64` (le pin Vulkan `whisper-vulkan-96ec4d9` du rôle n'est pas déployé sur la carte), ce qui aurait imposé ~18,5 s par clip STT et un échauffement CPU inutile.
- Élément de dimensionnement disponible (non une validation du couple via llama-swap) : #283/#357 ont mesuré `audiocpp_server` v0.9.7 avec `max_loaded_models=2` à **2,949 Gio de GTT au pic** (Parakeet-TDT + Kokoro, t2) et whisper Vulkan à **0,583 Gio de GTT** séparément ; la somme ~3,5 Gio tient dans les ~15,6 Go de GTT UMA 512. La carte déployée a toutefois encore `max_loaded_models: 1` dans `/var/lib/bc250/audio/kokoro-server.json` (dérive connue, rôle à `2`).
- Verdict : laisser `bc250_audio_swap: true` par défaut ; `false` reste un candidat à basculer **après mesure dédiée** (4–6 alternances `stt-fr → tts-fr → stt-fr` via llama-swap avec whisper Vulkan déployé ou audiocpp standalone, vérifier PID stables sans rechargement, pic GTT < 4 Gio, MemAvailable ≥ 1 Gio, edge < 88 °C / Tctl < 86 °C).

## 6. Verdict et recommandation

1. **Paramétrage livré, mais defaults inchangés** : `bc250_swap_cache_ram: 0` et `bc250_audio_swap: true` restent les valeurs par défaut. Aucun modèle ne reçoit `cache_ram > 0` dans `bc250_swap_models`.
2. **Ne pas activer `cache_ram > 0` en production** tant que la raison de `cache_n=0` n'est pas élucidée : sur Qwen3.6 comme sur Qwen3.5-4B, 512 et 1024 Mio n'ont apporté aucun gain, et Qwen3.5-4B a atteint 88,0 °C de edge.
3. Pistes de suite : reproduire avec logs verbeux et `/metrics` du serveur pour voir les événements de cache prompt ; tester `--kv-unified` et/ou un petit modèle transformeur standard (hors hybride/SWA) avec grande marge mémoire ; préfixes plus courts (~2k/4k tokens) pour limiter le temps de préfill et l'échauffement ; cooldown strict avant chaque requête froide ; vérifier si `--cache-idle-slots` ou une option de ce fork conditionne la sauvegarde hors `kv_unified=true`.
4. `audio.swap: false` : à mesurer séparément, de préférence une fois le whisper Vulkan déployé, avant toute bascule du défaut.
5. Limites de cette note : un seul tir froid pour Qwen3.6 `cache_ram=0` (pas de série de reprises pour ce réglage) ; 6 alternances par réglage pour 512/1024 au lieu des 8–10 idéales ; un seul modèle secondaire (Qwen3.5-4B) ; pas de mesure `audio.swap: false` ; pas de test d'autres architectures.
