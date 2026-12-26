# #283 — Expérimentation Voix/Audio Vulkan sur la BC-250

Campagne du **26/12/2026** (vers 15:30–16:00 UTC), carte BC-250 en UMA 512 (`free -m` : total 15 194 Mio ≈ 14,84 Gio, cohérent avec `MemTotal` 15 559 028 KiB), noyau `7.2.15-ogc1.1.fc45.x86_64`.
La carte n'hébergeait que le pack permanent/Hindsight basse priorité : la passerelle a été mise en maintenance (TTL 2 h), `active_requests` attendu à 0, puis **`llama-swap.service` arrêté temporairement** (utilisateur `bc250-llm`). Tous les essais ont utilisé des serveurs **standalone** sur des ports dédiés (18082, 18083, 18099, 18210) et des configs sous `/var/tmp/bench-audio-283` : **aucune configuration de production n'a été modifiée sur la carte**. Un seul travail GPU à la fois, aucun POST `/admin/wake`, aucun cycle d'alimentation.

> Les valeurs ci-dessous sont des mesures réelles de cette campagne. Les unités mémoire sont binaires (Gio/Mio) ; le GTT vient de `/sys/class/drm/card0/device/mem_info_gtt_used`, la RSS de `ps -o rss=`, MemAvailable de `free -m`, les températures de `hwmon2` (amdgpu, edge) et `hwmon3` (k10temp, Tctl). Avec la carte au repos, GTT de base = 13 185 024 B (**0,012 Gio**).
> Mémoire unifiée : GTT et RSS peuvent recouvrir les mêmes pages ; ne pas les additionner comme de la RAM distincte.

## 1. Corpus et méthode

- **5 clips français réels** : `facebook/multilingual_librispeech`, config `french`, split `test`, lignes 0–4 (LibriVox domaine public, même locutrice 1406). Téléchargés via l'API rows du datasets-server HF, convertis en WAV **16 kHz mono s16le** avec ffmpeg. Scripts et fichiers temporaires sur la carte : `/var/tmp/bench-audio-283/clips`.
- Latence STT : requête HTTP `POST /v1/audio/transcriptions` multiforme (`file`, `model`, `language=fr`, `response_format=json`), chronométrée par curl (`time_starttransfer`/`time_total`) et, pour audio.cpp, recoupée avec son `timing.wall_ms` interne. Deux passes par clip ; le premier appel à froid est signalé à part.
- Latence TTS : `POST /v1/audio/speech` JSON. Pour audio.cpp, la réponse est **bufferisée en WAV (`Content-Type: audio/wav`)** même avec `response_format=pcm` : le premier octet n'arrive qu'une fois tout l'audio produit, `time_starttransfer ≈ time_total` (TTFA ≈ temps de synthèse complète). Pour LFM3 (llama-server), `stream_format=audio` + `response_format=pcm` donnent un vrai flux PCM 24 kHz (TTFA = premier octet PCM) ; le WAV non-stream sert à la qualité.
- Qualité FR des TTS : **WER aller-retour** (ASR juge) sur les textes d'entrée, juges `parakeet-tdt-v3` et `qwen3-asr` d'audio.cpp. Ce n'est pas une note de naturalité (pas de MOS).
- WER : normalisation minuscules, accents retirés, ponctuation/tirets/apostrophes en séparateurs, ligatures œ/æ → oe/ae, distance d'édition sur les mots ; WER corpus = éditions / mots de référence (216 mots pour les 5 clips).

| Clip | Durée (s) | SHA256 (WAV 16 kHz) | Référence |
|---|---:|---|---|
| clip0 | 16,49 | `242fb93292a620d3ee98918478cd219f2d61e85d77d3b2e3af4de90a932f0ae6` | Pendant le second siècle je fis serment d'ouvrir tous les trésors de la terre à quiconque me mettrait en liberté mais je ne fus pas plus heureux dans le troisième je promis de faire puissant monarque mon libérateur d'être toujours près de lui en esprit |
| clip1 | 19,30 | `9c6069f9efd814068acb4c7e394b9d7b876ceba92f6609859e820f2c2c6b3ae1` | Non ta mort est certaine dit le génie choisis seulement de quelle sorte tu veux que je te fasse mourir le pêcheur le voyant dans la résolution de le tuer en eut une douleur extrême non pas tant pour l'amour de lui qu'à cause de ses trois enfants dont il plaignait la misère où ils allaient être réduits par sa mort |
| clip2 | 12,66 | `4e8edffe809b60ef9d4549b9cb4cf65e0b3906a60e9668d956fd9bc0e63d9bda` | la nuit suivante appela sa sœur quand il en fut temps si vous ne dormez pas ma sœur lui dit-elle je vous prie en attendant le jour qui paraîtra bientôt de continuer le conte du pêcheur |
| clip3 | 10,67 | `33184d4fcd4ced3f6604b1c890ce250fb84ca7479b52064011be6698f723eb0f` | à l'aspect d'un monstre d'une grandeur si démesurée le pêcheur voulut prendre la fuite mais il se trouva si troublé et si effrayé qu'il ne put marcher salomon |
| clip4 | 18,08 | `84b4355050032dea0c3d1fa875bd4bec054f6729b14540e1194c76e7fbc774f4` | le sultan qui n'avait pas moins d'envie que dinarzade d'entendre la fin de ce conte différa encore la mort de la sultane fin de la dixième nuit cet enregistrement fait partie du domaine public |

## 2. STT Vulkan / CPU — whisper-server, Parakeet-TDT, Qwen3-ASR

### 2.1 whisper.cpp Vulkan compilé localement (recette du workflow CI)

- Source `ggml-org/whisper.cpp` tag annoté **v1.9.6**, commit **`96ec4d9823e9d0211944172da35f9f29134af990`**, cloné dans `/var/tmp/bench-audio-283/src/whisper.cpp`.
- Compilé dans un conteneur `podman run --rm ubuntu:24.04` (apt : build-essential, cmake, ninja-build, glslc, spirv-headers, spirv-tools, glslang-tools, libvulkan-dev, pkg-config) avec la recette reportée dans `.github/workflows/build-whisper-vulkan.yml` : `cmake -S . -B build -G Ninja -DGGML_VULKAN=ON -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=OFF -DCMAKE_INSTALL_RPATH='$ORIGIN' -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=ON -DWHISPER_CURL=OFF -DWHISPER_BUILD_EXAMPLES=ON` puis `cmake --build build --target whisper-server whisper-cli -j 4`.
- Binaire exécuté sur l'hôte (Fedora 45, glibc plus récente) avec `LD_LIBRARY_PATH=/var/tmp/bench-audio-283/src/whisper.cpp/build/bin GGML_VK_VISIBLE_DEVICES=0` : log `ggml_vulkan: Found 1 Vulkan devices: AMD BC-250 (RADV GFX1013)`, `whisper_init_with_params_no_state: use gpu = 1`, `flash attn = 1`, `whisper_model_load: Vulkan0 total size = 573.40 MB`.
- Commande serveur Vulkan : `whisper-server --host 127.0.0.1 --port 18083 --model /var/lib/bc250/audio/ggml-large-v3-turbo-q5_0.bin --language fr --threads 6 --flash-attn --inference-path /v1/audio/transcriptions` (utilisateur `bc250-llm`).
- Référence CPU : binaire et bibliothèques du rôle (archive `whisper-bin-ubuntu-x64` b5454, libs 1.9.5), même modèle, `--threads 6 --language fr`, backend CPU seul (`no GPU found`), port 18082.

| Clip | Durée (s) | whisper CPU b5454 (s) | whisper Vulkan 96ec4d9 (s) | Parakeet-TDT-v3 (s) | Qwen3-ASR-1.7B (s) |
|---|---:|---:|---:|---:|---:|
| clip0 | 16,49 | 18,4987 / 18,5141 | 1,1772 † / 0,5875 | 0,1606 / 0,1426 | 1,2296 / 1,2300 |
| clip1 | 19,30 | 18,6744 / 18,7175 | 0,6379 / 0,6334 | 0,1602 / 0,1631 | 1,5723 / 1,5287 |
| clip2 | 12,66 | 18,4837 / 18,8381 | 0,5820 / 0,5834 | 0,1236 / 0,1267 | 1,0390 / 1,0344 |
| clip3 | 10,67 | 18,4468 / 18,4308 | 0,5581 / 0,5539 | 0,1126 / 0,1128 | 0,9502 / 0,9450 |
| clip4 | 18,08 | 18,5268 / 18,5347 | 0,5820 / 0,5859 | 0,1457 / 0,1454 | 1,0724 / 1,0674 |

Valeurs = `time_total` curl passe 1 / passe 2 (s). † premier appel whisper Vulkan = échauffement (shaders/pipelines) ; hors †, **0,5539–0,6379 s** (moyenne 0,589 s) contre **18,43–18,84 s** CPU (moyenne 18,57 s), soit **≈ 31–33× plus rapide** (moyenne ~31,5×). whisper Vulkan est **> 0,5 s** sur ces clips ; CPU ~18,5 s est inutilisable en interactif.

| Moteur | Chargement à froid / 1er appel | WER par clip (clip0..4) | WER corpus | GTT après chargement (pic) | RSS | Temp. max amdgpu / k10 |
|---|---|---:|---:|---|---|---|
| whisper CPU b5454 | pas de chargement distinct (~18,5 s dès le 1er clip) | 0 % / 3,17 % / 2,70 % / 0 % / 2,70 % | **1,85 %** (4/216) | 0,012 Gio (aucun GPU) | 617,8 Mio à vide → 763,2 Mio max | 62,0 °C / 81,9 °C |
| whisper Vulkan 96ec4d9 | serveur prêt ~2 s ; 1er clip 1,177 s puis 0,55–0,64 s | 0 % / 3,17 % / 2,70 % / 0 % / 2,70 % (identique CPU) | **1,85 %** (4/216) | 0,546 Gio → **0,583 Gio** | 81,4 Mio → 145,4 Mio | 68,0 °C / 75,8 °C |
| Parakeet-TDT-0.6B-v3 q8_0 (audio.cpp) | 1er appel 3,507 s (`wall_ms` 213,1) ; rechargement 1,3–2,1 s | 0 % / 0 % / 5,41 % / 3,12 % / 2,70 % | **1,85 %** (4/216) | 1,661 → 1,670 Gio | 1 378 Mio (process audio.cpp, mesure m2) | 69,0 °C / 67,9 °C |
| Qwen3-ASR-1.7B q8_0 (audio.cpp) | 1er appel 6,751 s (`wall_ms` 1 842,8) | 4,26 % / 3,17 % / 2,70 % / 0 % / 2,70 % | **2,78 %** (6/216) | 3,200 → 3,270 Gio | non relevé (RSS process non capturée pendant ce run) | 71,0 °C / 73,4 °C |

Détail des erreurs : Parakeet insère « Dinarzad » en clip2 (+ « temps »→« tant »), omet « Salomon » en clip3, écrit « Dinarzad » au lieu de « Dinarzade » en clip4. Qwen3-ASR : « quiconque »→« qui compte » (clip0), « la résolution »→« les résolutions » (clip1), « Dinarzade »→« Dinarzade/Dinarsad » (clip2/4), et ajoute « Salomon » correctement en clip3. Whisper (CPU et Vulkan) : « résolution »→« résolutions » (clip1), « Dinarzade »→« Dénarzade » (clip2), « conte »→« compte » (clip4).

**Verdict STT** : pour le Live (< 0,5 s), **Parakeet-TDT-v3** est le seul à satisfaire largement le critère avec **0,11–0,18 s** à chaud (et 1,85 % de WER) ; Qwen3-ASR (~0,95–1,57 s) et whisper Vulkan (~0,55–0,64 s) ne passent pas sous 0,5 s sur ces clips. whisper.cpp Vulkan reste un excellent candidat pour le STT différé (`stt-fr`) : 30× plus rapide que le CPU pour un WER identique, 0,58 Gio de GTT. Le chargement à froid de Parakeet (2,1 s ; 3,5 s au tout premier appel) et le démarrage de `audiocpp_server` restent à ajouter au premier appel après expiration du TTL audio (300 s) de llama-swap.

**Statut après campagne — release publiée et pin dans le rôle (déploiement carte restant à faire)** : le workflow `.github/workflows/build-whisper-vulkan.yml` a été déclenché (run **51973266783**) et a publié la release [`vulkan-96ec4d9`](https://github.com/atostivint/bc250-ansible/releases/tag/vulkan-96ec4d9) du dépôt `atostivint/bc250-ansible`. Asset : `whisper-vulkan-96ec4d9-bin-ubuntu-vulkan-x64.tar.gz`, **12 537 455 octets**, SHA256 **`9fada88624df923e3fe32fd38a42cbb814135a191b51671c4efed741d6532f61`** (concordant entre l'asset, `SHA256SUMS.txt` et le digest API GitHub), top-level `whisper-vulkan-96ec4d9/`. URL : `https://github.com/atostivint/bc250-ansible/releases/download/vulkan-96ec4d9/whisper-vulkan-96ec4d9-bin-ubuntu-vulkan-x64.tar.gz`. Il est épinglé dans `roles/bc250_node/defaults/main/30_audio_and_s2s.yml` (`bc250_whisper_bin_version: "vulkan-96ec4d9"`, `bc250_whisper_bin_sha256`), téléchargé et déballé sous `{{ bc250_audio_root }}/whisper/whisper-vulkan-96ec4d9/` par `tasks/audio.yml` ; `llama-swap.yaml.j2` pointe `stt-fr` vers `{{ bc250_audio_root }}/whisper/whisper-{{ bc250_whisper_bin_version }}/whisper-server`, avec le `LD_LIBRARY_PATH` du même répertoire et `--flash-attn` (drapeau de la commande mesurée ci-dessus, sans argument). Les mesures de la campagne restent celles du build local (la release n'a pas été rejouée sur la carte). **Le déploiement sur la carte reste à faire** : elle porte encore l'ancien binaire CPU b5454 sous `/opt/bc250-audio/whisper/whisper-bin-ubuntu-x64/`, que le rôle ne supprime pas (le nouveau s'installe à côté, dans le répertoire versionné).

## 3. TTS — Kokoro, PocketTTS-FR, LFM3-Audio

Textes testés :
- **t1** (17 mots) : « Bonjour, je suis votre assistant vocal. Pouvez-vous me dire quel temps il fera demain à Paris ? »
- **t2** (33 mots) : « La nuit suivante, la sœur du sultan lui raconta une nouvelle histoire jusqu'au lever du jour. Le pêcheur, émerveillé par ce récit, oublia peu à peu ses malheurs et retrouva l'espoir. »

### 3.1 audio.cpp v0.9.7 Vulkan — Kokoro-82M et PocketTTS-FR

Réponse WAV 24 kHz mono 16 bits bufferisée (TTFB = fin de synthèse). Durées produites : Kokoro t1 5,75 s / t2 11,15 s ; Pocket alba t1 4,32–5,20 s / t2 10,56–11,12 s ; cosette t1 4,72–5,12 s / t2 10,96–12,00 s ; marius t1 3,76–4,16 s / t2 9,28–9,52 s.

| TTS (voix) | Mode | TTFA/TTFB chaud (s) | Total chaud (s) | WER aller-retour Parakeet | WER aller-retour Qwen3 | GTT observé (Gio) | RSS process (Mio) | Temp. max amdgpu / k10 |
|---|---|---:|---:|---:|---:|---|---:|---|
| Kokoro-82M q8_0 (`ff_siwis`) | m1 seul | 0,266 / 0,482–0,625 | idem (WAV bufferisé) | 0 % (4/4 fichiers) | 0 % (4/4) | 0,594 (t1) → 1,177 (t2) | 285 → 292 | 67,0 °C / 64,6 °C |
| PocketTTS-FR (alba) | m1, après Kokoro | 0,478–0,560 (1er : 0,647 avec bascule) | idem | 0 % (4/4) | 0 % (4/4) | 0,214 → 0,219 (après déchargement Kokoro) | 327 | ≤ 64,0 °C / 63,5 °C |
| PocketTTS-FR (cosette) | m1 | 0,271–0,274 (t1) ; 0,518–0,528 (t2) | idem | 0 % (3/4) ; 1 échant. t1-r1 29,4 % | 0 % (4/4) | 0,199 → 0,219 | 327 | ≤ 64,0 °C / 63,5 °C |
| PocketTTS-FR (marius) | m1 | 0,185–0,227 (t1) ; 0,414–0,448 (t2) | idem | 0 % (2/4) ; t1-r1 17,6 %, t2-r2 3,0 % | 0 % (3/4) ; t1-r1 5,9 % | 0,156 → 0,199 | 327 | ≤ 64,0 °C / 63,5 °C |

Notes : Kokoro est déterministe (mêmes tailles WAV aux deux répétitions) et aucun juge ne relève d'erreur. PocketTTS est stochastique (tailles et durées variables) : alba est propre sur les 4 fichiers ; cosette et marius ont des prises dégradées (cosette t1-r1 : Parakeet entend « quelle taille Fredomain à Paris » alors que Qwen3 lit la phrase correcte ; marius t1-r1 : « Pourriez-vous » au lieu de « Pouvez-vous » et « à peine » au lieu de « à Paris »). Le process audio.cpp a été lancé en **m1** puis **m2**/**m3** avec les mêmes modèles ; GTT Kokoro augmente avec la longueur générée (0,594 → 1,177 Gio).

### 3.2 LFM3-Audio-2B-Q4_K_M (llama-server patché ca717f3-v3)

Serveur standalone port 18210, `--ctx-size 16384 --parallel 1 --cache-ram 0 --metrics --n-gpu-layers 999 --jinja --tts-lang fr --repeat-penalty 1.1 --repeat-last-n 2048`, `LD_LIBRARY_PATH=/usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v3 GGML_VK_VISIBLE_DEVICES=0`. Requêtes sans voix → log `no voice given, speaking with "female"`.

| Variante | Chargement serveur | TTFA flux PCM chaud (s) | Total flux PCM chaud (s) | Total WAV non-stream (s) | WER aller-retour Parakeet / Qwen3 | GTT chargé → pic (Gio) | RSS (Mio) | Temp. max amdgpu / k10 |
|---|---:|---:|---:|---:|---:|---|---:|---|
| Production actuelle (rien de plus : auto) | 5,08 s | **0,100–0,105** (1er appel 2,182) | t1 1,354 ; t2 2,364 | t1 1,183 ; t2 2,201 | 0 % / 0 % (t1 t2, 4 fichiers) | 1,692 → **1,747** | 201 → 225 | 68,0 °C / 68,0 °C |
| `--flash-attn on --cache-type-k q8_0 --cache-type-v q4_0` (flashkv) | 3,05 s | **0,100–0,105** (1er appel 1,595) | t1 1,254 ; t2 2,235 | t1 1,261 ; t2 2,129 | 0 % / 0 % (t1 t2, 4 fichiers) | 1,625 → **1,680** | 204 → 216 | 67,0 °C / 67,9 °C |

Lecture : à chaud, TTFA streaming ~0,10 s dans les deux cas (une trame audio de 80 ms + premier chunk). Le premier appel après lancement paie l'échauffement (TTFA 2,18 s en base, 1,60 s en flashkv). Les totaux chauds varient de −7,4 % (t1 flux) à +6,6 % (t1 WAV) : **pas de gain de latence net attribuable à flash_attn/KV** sur 2 répétitions ; le pic GTT baisse d'environ **0,067 Gio** (~69 Mio) et la qualité aller-retour est inchangée (0 %). Ces mesures ne justifient pas de modifier seules les défauts de prod de LFM3-Audio ; l'option flash_attn + KV q8_0/q4_0 est un gain mémoire modeste, à confirmer sur plus de répétitions avant adoption.

## 4. Co-résidence STT+TTS dans audio.cpp Vulkan (`max_loaded_models`)

Configs de test dérivées de `/var/lib/bc250/audio/kokoro-server.json` (port 18099, `max_loaded_models` 1/2/3). Le gabarit de prod est modifié par Ansible dans ce commit ; rien n'a été édité sur la carte.

### 4.1 max_loaded_models = 1 (configuration de prod avant #283)

| Séquence | Latence totale curl | Modèle rechargé |
|---|---:|---|
| Kokoro t1 après Pocket résident | **13,924 s** (dont synthèse ~0,15–0,27 s) | Kokoro rechargé à froid (~13,9 s) |
| Kokoro t1 à chaud (juste après) | 0,148 s (mini-texte) / 0,266 s (t1) | aucun |
| Parakeet clip3 après Kokoro résident | **1,938 s** (`wall_ms` 124,6) | Parakeet rechargé (~1,8 s) |
| Parakeet clip3 à chaud | 0,109 s (`wall_ms` 106,9) | aucun |
| Kokoro t1 après Parakeet résident | **13,875 s** | Kokoro rechargé (~13,9 s) |

Conclusion m1 : chaque bascule STT↔TTS paie le rechargement complet du modèle évincé, **~14 s pour Kokoro** et **~1,3–1,9 s pour Parakeet**.

### 4.2 max_loaded_models = 2

| Étape | Modèles résidents après | GTT (Gio) | RSS (Mio) | MemAvailable (Mio) | Latence (s) | Temp. amdgpu / k10 |
|---|---|---:|---:|---:|---:|---|
| démarrage | aucun | 0,012 | 11 | 12 958 | — | — °C |
| 1 Parakeet clip0 (chargement à froid) | parakeet | 1,661 | 1 378 | 9 876 | 2,124 (`wall_ms` 173,1) | 64,0 / 62,9 |
| 2 Kokoro t1 (chargement à froid, Parakeet conservé) | tts-fr + parakeet | 2,243 | 1 399 | 9 334 | 14,203 | 65,0 / 63,6 |
| 3 Parakeet clip3 (chaud, Kokoro conservé) | tts-fr + parakeet | 2,334 | 1 399 | 9 228 | **0,1237** (`wall_ms` 122,0) | 66,0 / 64,0 |
| 4 Kokoro t1 (chaud) | tts-fr + parakeet | 2,334 | 1 399 | 9 224 | **0,2665** | 68,0 / 64,9 |
| 5 Parakeet clip1 (chaud) | tts-fr + parakeet | 2,408 | 1 399 | 9 148 | **0,1809** (`wall_ms` 178,7) | 67,0 / 65,5 |
| 6 Kokoro t2 (chaud, long) | tts-fr + parakeet | **2,949** | 1 406 | 8 594 | **0,6234** | 70,0 / 67,0 |
| 7 Pocket alba t1 (3e modèle → éviction LRU de Parakeet) | tts-fr + pocket | 1,594 | 1 413 | 9 972 | 0,564 | 67,0 / 67,1 |
| 8 Kokoro t1 après Pocket | tts-fr + pocket | 1,050 | 1 405 | 10 499 | 0,3447 | 69,0 / 67,8 |
| 9 Parakeet clip0 après éviction | tts-fr + parakeet | 2,396 | 1 401 | 9 011 | **1,268** (`wall_ms` 168,9 = rechargement) | 66,0 / 67,9 |
| 10 Pocket cosette t2 | parakeet + pocket | **2,001** | 1 388 | 9 402 | 0,6268 | 68,0 / 67,9 |

Avec **2** : Parakeet + Kokoro cohabitent (GTT 2,243 → **2,949 Gio** au pic après t2, RSS max 1 406 Mio, MemAvailable min 8 594 Mio) et les bascules 3→4→5→6 se font **sans aucun rechargement** (Parakeet 0,124–0,181 s, Kokoro 0,267–0,623 s : mêmes ordres que les latences à chaud en m1). Parakeet + Pocket cohabitent aussi (GTT 2,001 Gio après t2, étape 10). En revanche un **3e modèle** évince Parakeet (étape 7) : le STT suivant paie **1,268 s** de rechargement.

### 4.3 max_loaded_models = 3

| Étape | Modèles résidents après | GTT (Gio) | RSS (Mio) | MemAvailable (Mio) | Latence (s) | Temp. amdgpu / k10 |
|---|---|---:|---:|---:|---:|---|
| démarrage | aucun | 0,012 | 11,5 | 12 958 | — | — |
| 1 Parakeet clip0 (froid) | parakeet | 1,661 | 1 378 | 9 943 | 2,129 (`wall_ms` 171,9) | 63,0 / 65,3 |
| 2 Kokoro t1 (froid) | parakeet + tts-fr | 2,243 | 1 399 | 9 363 | 14,018 | 64,0 / 64,0 |
| 3 Pocket alba t1 (froid, les deux restent) | parakeet + tts-fr + pocket | 2,673 | 1 405 | 8 917 | 0,367 | 64,0 / 64,1 |
| 4 Parakeet clip3 | 3 résidents | 2,764 | 1 405 | 8 824 | **0,1237** (`wall_ms` 122,3) | 64,0 / 64,3 |
| 5 Kokoro t2 | 3 résidents | 3,305 | 1 412 | 8 321 | **0,6285** | 68,0 / 65,5 |
| 6 Pocket marius t2 | 3 résidents | 3,303 | 1 412 | 8 316 | **0,4406** | 65,0 / 65,6 |
| 7 Parakeet clip1 | 3 résidents | **3,377** | 1 412 | 8 240 | **0,1843** (`wall_ms` 182,0) | 65,0 / 65,9 |
| 8 Kokoro t1 | 3 résidents | 2,833 | 1 405 | 8 809 | 0,3443 | 66,0 / 66,4 |
| 9 Pocket cosette t1 | 3 résidents | 2,862 | 1 405 | 8 775 | 0,2669 | 65,0 / 66,4 |
| 10 Parakeet clip4 | 3 résidents | 2,862 | 1 405 | 8 773 | **0,1394** (`wall_ms` 137,6) | 66,0 / 66,6 |

Avec **3**, Parakeet + Kokoro + Pocket restent tous résidents : aucune éviction, bascules STT↔TTS et entre voix sans rechargement ; pic GTT **3,377 Gio**, RSS max 1 412 Mio, MemAvailable min **8 240 Mio**. Coût mémoire supplémentaire par rapport à m2 : ~0,43 Gio de GTT au pic.

### 4.4 Décision appliquée

`defaults/main/30_audio_and_s2s.yml` : nouvelle variable **`bc250_audio_max_loaded_models: 2`** (au lieu de 1 en dur dans `templates/kokoro-server.json.j2`, qui l'utilise désormais). Preuve : m1 impose 13,9–14,2 s de rechargement Kokoro et 1,3–1,9 s de rechargement Parakeet à chaque bascule ; m2 les élimine pour le couple STT+TTS (Parakeet + Kokoro ou Parakeet + Pocket), avec un pic GTT mesuré de **2,949 Gio** (m2) et un RSS process max de **1 406 Mio**, MemAvailable ≥ 8 594 Mio. m3 est documenté (pic GTT **3,377 Gio**, RSS max 1 412 Mio, MemAvailable ≥ 8 240 Mio) et disponible en surcharge de variable pour qui veut garder trois modèles légers, mais 2 borne mieux la mémoire si les gros modèles du pack audio (Qwen3-ASR, Voxtral) sont appelés. `tasks/audio.yml` n'avait pas à changer : il pose déjà le gabarit et redémarre llama-swap sur modification.

## 5. Speech-to-speech et pack permanent #219

- **STT Live** : le backend actuel du serveur `speech-to-speech` est Faster-Whisper `small` CPU (référence dépôt : 2,35–3,21 s/clip, non re-mesuré cette campagne). Le gagnant mesuré est **Parakeet-TDT-v3 via audio.cpp Vulkan** : 0,11–0,18 s à chaud, 1,85 % de WER, 1,66 Gio de GTT. Il satisfait le critère < 0,5 s **à chaud** ; prévoir le coût du premier appel à froid (~2,1 s après démarrage du moteur, 3,5 s au tout premier chargement) et le TTL audio 300 s de llama-swap. **Aucun basculement de `bc250_s2s_stt_model` n'est appliqué** : le paquet `speech-to-speech` installé utilise Faster-Whisper en interne ; aucun backend STT HTTP externe n'a été configuré/testé ici. Recommandation : intégrer un backend OpenAI STT vers `http://127.0.0.1:8080/v1/audio/transcriptions` modèle `parakeet-tdt-v3` lors d'un ticket dédié, puis mesurer bout en bout (WebSocket inclus).
- **TTS de speech-to-speech** : reste sur **LFM3-Audio-2B-Q4_K_M** (déjà dans le groupe audio llama-swap) : TTFA streaming ~0,10 s à chaud, 0 % de WER aller-retour sur t1/t2 avec les deux juges, 1,75 Gio de GTT, ~225 Mio RSS, ≤ 68 °C. Les alternatives audio.cpp (Kokoro/Pocket) sont plus rapides en synthèse totale (0,15–0,63 s) mais bufferisées WAV et passeraient par le même `audiocpp_server` que le STT ; LFM3 reste cohérent avec l'architecture S2S existante. Option flash_attn+KV q8_0/q4_0 : gain GTT ~0,067 Gio, qualité inchangée, latence non concluante → non appliquée.
- **Pack permanent #219** : **ne pas ajouter parakeet-tdt-v3 au pack permanent en l'état**. (1) Il est servi par `audiocpp_server` (processus unique, `lazy_load`), pas par un `llama-server` autonome : le groupe `audio` de llama-swap est déjà `swap: true, exclusive: true` et exclut le pack (commentaire de `15_model_selection.yml` : stt-fr reste hors du pack). (2) Une résidence permanente coûterait mesurablement ~1,66 Gio de GTT + 1 378 Mio (≈ 1,35 Gio) de RSS process (mesuré après chargement Parakeet) en continu, au détriment de la marge du pack Nemotron+bge-m3. (3) Le besoin interactif est couvert par `max_loaded_models: 2` dans le groupe audio (bascule sans rechargement tant que le moteur audio est chaud). À reconsidérer seulement si un serveur dédié parakeet est créé et que le budget mémoire du pack est réévalué.

## 6. Livrables et limites

- Workflow CI ajouté : `.github/workflows/build-whisper-vulkan.yml` (workflow_dispatch, pin `96ec4d9…`, build Ubuntu 24.04 Vulkan, archive `whisper-<version>-bin-ubuntu-vulkan-x64.tar.gz`, release via GH_TOKEN, défaut `vulkan-96ec4d9`), verrouillé par `tests/test_whisper_build_workflow.py`. Lors de la campagne il n'avait pas été déclenché ; **depuis, le run 51973266783 a publié la release `vulkan-96ec4d9`** (asset `whisper-vulkan-96ec4d9-bin-ubuntu-vulkan-x64.tar.gz`, 12 537 455 octets, SHA256 `9fada88624df923e3fe32fd38a42cbb814135a191b51671c4efed741d6532f61`). Le pin de rôle est ajouté (`bc250_whisper_bin_version: "vulkan-96ec4d9"` / `bc250_whisper_bin_sha256` dans `defaults/main/30_audio_and_s2s.yml`, URL de release et `creates` versionné dans `tasks/audio.yml`, chemin + `LD_LIBRARY_PATH` + `--flash-attn` pour `stt-fr` dans `templates/llama-swap.yaml.j2`), verrouillé par `tests/test_whisper_build_workflow.py`. **Le déploiement sur la carte reste à faire** (elle porte encore le binaire CPU b5454 sous `/opt/bc250-audio/whisper/whisper-bin-ubuntu-x64/`).
- Modification de rôle : `bc250_audio_max_loaded_models: 2` + gabarit `kokoro-server.json.j2` ; tests ajoutés dans `tests/test_audio_and_s2s.py`.
- Limites : 5 clips de lecture (même locutrice, LibriVox), pas de parole spontanée/bruitée ; 2 répétitions par condition (pas de test statistique ni de soak thermique long) ; températures relevées ponctuellement avec `llama-swap` arrêté, pic mémoire non mesuré avec Nemotron résident en parallèle ; WER sensible à la normalisation ; qualité TTS jugée par deux ASR (biais possible, pas de MOS) ; la RSS process Qwen3-ASR n'a pas été relevée ; audio.cpp renvoie un WAV bufferisé malgré `response_format=pcm`, donc son « TTFA » est le temps de synthèse complète ; pour LFM3 le premier appel après lancement inclut l'échauffement ; pendant la campagne, whisper Vulkan a été compilé localement (podman Ubuntu 24.04) et non via GitHub Actions — la release `vulkan-96ec4d9` publiée depuis n'a pas été rejouée sur la carte (déploiement restant à faire).
- État final carte (vérifié après restauration par l'orchestrateur) : `llama-swap.service` active/enabled, `http://127.0.0.1:8080/health` 200, Nemotron chargé, maintenance gateway **levée** (`enabled: false`), préflight `card-preflight.py --no-wake` : `ready: true` (exit 0), après un premier relevé transitoire à 88,4 °C (température de chargement Nemotron) qui a échoué puis est redescendu. Aucun processus de test restant ; répertoire temporaire `/var/tmp/bench-audio-283` supprimé après collecte.
