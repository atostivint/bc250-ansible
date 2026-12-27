# #357 — Speech-to-Speech Sub-Second : STT Parakeet-TDT-v3 Vulkan + TTS co-résident

Campagne du **27/12/2026** (05:43–06:00 UTC), carte BC-250 en UMA 512 (`MemTotal` 15 194 Mio), noyau `7.2.15-ogc1.1.fc45.x86_64`, `audiocpp_server` v0.9.7 (`git b913f2e4`) Vulkan.
Objectif : diviser par 4–6× la latence vocale de Conduit Local Live (critère **STT + TTS < 1,0 s à chaud**, 0 OOM, WebSocket `/v1/realtime` intact).

> Toutes les valeurs de cette note sont des mesures de la campagne, sauf mention explicite « réf. #283 » ou « estimé ». Unités mémoire binaires (Gio/Mio) ; GTT lu dans `/sys/class/drm/card0/device/mem_info_gtt_used`, RSS via `ps -o rss=`, MemAvailable via `free -m`, températures `hwmon2` (amdgpu, edge) et `hwmon3` (k10temp, Tctl).

## 1. Découverte clé : le paquet installé sait appeler un STT HTTP

Le paquet `speech-to-speech==1.1.0` installé sur la carte (venv du serveur vocal, `{{ bc250_s2s_venv }}` du rôle) **supporte nativement un backend STT HTTP OpenAI-compatible**, contrairement à l'hypothèse du rapport #283 qui le croyait limité à Faster-Whisper :

- `STT/openai_compatible_handler.py` (`OpenAICompatibleSTTHandler`) : POST multipart vers `{base_url}/audio/transcriptions` (WAV 16 kHz mono), champs `model`, `language`, `response_format=json|text`, warmup HTTP au démarrage, requêtes annulables.
- Registry (`backend_registry.py`) : backend `--stt openai` (préfixe d'arguments `openai_stt_`), vérifié sur la carte par `speech-to-speech serve --help` (`--stt {…,openai,…}`).
- Arguments (`arguments_classes/openai_stt_arguments.py`) : `--openai_stt_base_url`, `--openai_stt_model` (défaut `nvidia/parakeet-tdt-0.6b-v3`), `--openai_stt_language`, `--openai_stt_response_format`, `--openai_stt_timeout`, `--openai_stt_max_window_s`.

Contrainte TTS identifiée dans `TTS/openai_compatible_handler.py` : avec `--openai_tts_response_format pcm`, le handler exige un `Content-Type` PCM (`audio/pcm`, `audio/l16`, `audio/x-pcm`) et **rejette** `audio/wav` (« speech endpoint returned wav audio for requested pcm format »). `audio.cpp` renvoyant toujours un WAV bufferisé (`audio/wav`, `Content-Length` = taille totale, premier octet = fin de synthèse), le TTS Live doit utiliser **`--openai_tts_response_format wav`** (décodage WAV streaming côté handler, TTFA = durée de synthèse de la phrase).

Contrainte d'architecture llama-swap : le groupe `audio` est `swap: true, exclusive: true` avec `members: [stt-fr, tts-fr, LFM3-Audio-2B-Q4_K_M]`. Appeler `parakeet-tdt-v3` (alias de `tts-fr`, donc audiocpp) puis LFM3 via llama-swap provoque un swap exclusif à chaque tour. La combinaison cohérente est **STT `parakeet-tdt-v3` + TTS `pocket-tts-fr` via le même processus `tts-fr`**, avec `max_loaded_models: 2` pour garder les deux modèles résidents (mesuré en #283 : pic GTT 2,00 Gio pour Parakeet+Pocket ; GTT 2,95 Gio pour Parakeet+Kokoro).

## 2. Protocole

- Passerelle mise en maintenance (`POST /admin/maintenance`, `enabled=true`, raison `#357 s2s`, TTL 7200, activée à **05:52:04 UTC**), attente du drain `active_requests=0` (05:53:32 UTC), puis **`llama-swap.service` arrêté** (utilisateur `bc250-llm`, uid 1002). Aucun POST `/admin/wake`, aucun cycle d'alimentation.
- Carte au repos après arrêt : GTT 13 185 024 B (0,012 Gio), `MemAvailable` 13,7 Gio, edge 67 °C / Tctl 77 °C, refroidie à 64/70,5 °C avant les essais.
- Un seul processus GPU à la fois. Pour les essais principaux : **`audiocpp_server` standalone** sur le port **18099**, config `/var/tmp/bench-s2s-357/kokoro-bench.json` dérivée de `/var/lib/bc250/audio/kokoro-server.json` avec `"port": 18099` et **`"max_loaded_models": 2`** (la config de prod sur la carte porte encore `"max_loaded_models": 1`, dérive vs defaults Ansible `2`). Utilisateur `bc250-llm`, `LD_LIBRARY_PATH=/opt/bc250-audio/audiocpp-v0.9.7`, `GGML_VK_VISIBLE_DEVICES=0`.
- Corpus STT : les 5 clips français `facebook/multilingual_librispeech` config `french`, split `test`, lignes 0–4 (mêmes clips que #283, WAV 16 kHz mono s16le, 216 mots de référence), dans `/var/tmp/bench-s2s-357/clips/clip0..4.wav` + `refs.json`.
- Textes TTS / tours Live (5 phrases réalistes) :
  - p1 : « Bonjour, il fait beau aujourd'hui à Paris. »
  - p2 : « Demain, il pleuvra sur une grande partie du pays. »
  - p3 : « Votre rendez-vous chez le médecin est confirmé pour mardi à quinze heures. »
  - p4 : « N'oubliez pas d'apporter votre carte vitale. »
  - p5 : « Merci de votre appel, souhaitez-vous autre chose ? »
- WER : normalisation minuscules, accents retirés, ponctuation/tirets/apostrophes en séparateurs, ligatures œ/æ → oe/ae, distance d'édition sur les mots ; WER corpus = éditions / mots de référence.
- Instance `speech-to-speech` de test sur le port **18765** (unité de prod non touchée, non démarrée) :
  `--stt openai --openai_stt_base_url http://127.0.0.1:18099/v1 --openai_stt_model parakeet-tdt-v3 --openai_stt_language fr --openai_stt_response_format json --openai_stt_timeout 30 --tts openai --openai_tts_base_url http://127.0.0.1:18099/v1 --openai_tts_model pocket-tts-fr --openai_tts_voice alba --openai_tts_language fr --openai_tts_response_format wav --openai_tts_sample_rate 24000 --host 127.0.0.1 --port 18765 --llm_backend chat-completions --responses_api_base_url http://127.0.0.1:18999/v1 --model_name conduit --stream_batch_sentences 1 --num_pipelines 1`.
  LLM de test : **stub HTTP local** sur 18999 (`/v1/chat/completions` SSE, réponses fixes r1 = p1, r2 = p3 + p4, r3 = p5), qui remplace uniquement Conduit distant pour mesurer STT/TTS/VAD/WebSocket sans dépendre du réseau. Client WebSocket `ws://127.0.0.1:18765/v1/realtime` (lib `websockets` du venv), `session.update` avec `turn_detection: server_vad`, audio d'entrée = WAV PocketTTS rééchantillonnés 16 kHz, envoyés par tranches de 20 ms en temps réel + 1,4 s de silence final.
- Logs bruts conservés : `/var/tmp/bench-s2s-357/logs/` (`whisper_cpu.jsonl`, `stt_parakeet.jsonl`, `stt_parakeet_llamaswap.jsonl`, `tts_pocket.jsonl`, `tts_lfm3.jsonl`, `stt_roundtrip_pocket.jsonl`, `s2s_test.log`, `ws_e2e.log`, `stub_llm_requests.jsonl`) ; scripts dans `/var/tmp/bench-s2s-357/scripts/`.
- Restauration effectuée **avant** rédaction : `llama-swap.service` redémarré, maintenance levée, préflight validé (§7).

## 3. STT — avant / après

### 3.1 Faster-whisper-small CPU (baseline actuelle, venv `speech-to-speech`)

Reproduction du handler réel (`WhisperModel("Systran/faster-whisper-small", device="cpu", compute_type="int8")`, `language="fr"`, `beam_size=1`, `max_new_tokens=128`, `task="transcribe"`, `without_timestamps=True`), chargement du modèle 1,9695 s, une passe d'échauffement non comptée, puis 2 passes sur les 5 clips :

| Clip | Durée (s) | Passe 1 (s) | Passe 2 (s) | WER (mimique handler) |
|---|---:|---:|---:|---:|
| clip0 | 16,49 | 2,8195 | 2,8228 | 19,15 % (9/47) |
| clip1 | 19,30 | 2,8230 | 2,8407 | 39,68 % (25/63) |
| clip2 | 12,66 | 2,8189 | 2,8535 | 16,22 % (6/37) |
| clip3 | 10,67 | 2,6655 | 2,6908 | 12,50 % (4/32) |
| clip4 | 18,08 | 2,7407 | 2,7727 | 21,62 % (8/37) |
| **Moyenne** | — | **2,7735** | **2,7961** | **24,07 % (52/216)** |

Latences dans la fourchette de la référence dépôt (2,35–3,21 s/clip). Le WER élevé vient du plafond réel du handler (`max_new_tokens=128`) qui tronque les transcriptions des clips longs (clip0 et clip1 s'arrêtent avant la fin) ; c'est le comportement de la prod actuelle, pas une régression de mesure. **Aucun modèle faster-whisper n'est chargé par le nouveau pipeline** → ~600 Mio de RSS Python et la charge CPU STT économisés (non re-mesurés séparément).

### 3.2 Parakeet-TDT-v3 (audio.cpp Vulkan) — direct port 18099, m2

| Clip | Passe 1 (s) | Passe 2 (s) | `wall_ms` interne (passe 2) | WER |
|---|---:|---:|---:|---:|
| clip0 | **3,5109** (1er appel, chargement) | 0,1457 | 143,1 | 0,00 % (0/47) |
| clip1 | 0,1621 | 0,1649 | 162,1 | 0,00 % (0/63) |
| clip2 | 0,1254 | 0,1259 | 123,2 | 5,41 % (2/37) |
| clip3 | 0,1137 | 0,1158 | 112,8 | 3,12 % (1/32) |
| clip4 | 0,1483 | 0,1450 | 142,4 | 2,70 % (1/37) |
| **Chaud (passe 2)** | — | **0,1158–0,1649, moyenne 0,1395** | 112,8–162,1 | **1,85 % (4/216)** |

Premier appel à froid = 3,5109 s (dont `wall_ms` 206,5 : ~3,30 s de chargement du modèle). À chaud : **0,114–0,165 s** ; WER identique à #283 (1,85 %). `first_s` ≈ `total_s` (réponse JSON unique).

### 3.3 Parakeet via l'alias llama-swap `parakeet-tdt-v3` (chemin réel du rôle)

Après restauration de `llama-swap.service`, config de prod telle quelle (`max_loaded_models: 1` sur la carte), mesure de LFM3 puis de l'alias `parakeet-tdt-v3` via `http://127.0.0.1:8080/v1` :

| Appel | Latence (s) | Commentaire |
|---|---:|---|
| clip3, 1er appel après LFM3 | **2,4932** | swap exclusif : LFM3 déchargé, audiocpp démarré, Parakeet chargé (`wall_ms` 143,4) |
| clip0, juste après | 0,1670 | à chaud |
| clip3, passe 2 | 0,1177 | à chaud |
| clip0, passe 2 | 0,1521 | à chaud |

WER sous-ensemble (clip3+clip0) : 1/79 = 1,27 %. **L'alias llama-swap fonctionne** et appelle bien Parakeet-TDT-v3 ; le premier appel après swap paie ~2,5 s (à éliminer en gardant `tts-fr` résident avec Pocket, sans LFM3).

## 4. TTS — avant / après

### 4.1 PocketTTS-FR `alba` (co-résident, `response_format=wav`) — port 18099, m2

| Phrase | TTFA = total (s) | Taille (octets) | Durée audio (s) | Content-Type |
|---|---:|---:|---:|---|
| p1 | **0,5280** (1er appel, chargement/voix) | 92 204 | 1,92 | `audio/wav` |
| p2 | 0,1520 | 134 444 | 2,80 | `audio/wav` |
| p3 | 0,1969 | 184 364 | 3,84 | `audio/wav` |
| p4 | 0,1127 | 103 724 | 2,16 | `audio/wav` |
| p5 | 0,1268 | 115 244 | 2,40 | `audio/wav` |
| **Chaud p2–p5** | **moyenne 0,1471 (0,1127–0,1969)** | — | — | WAV bufferisé (`first_s ≈ total_s`, `Content-Length` présent) |

`audio.cpp` ne streame pas : le premier octet arrive à la fin de la synthèse (TTFA = total). Avec `--stream_batch_sentences 1`, Conduit/speech-to-speech découpe la réponse LLM par phrase et lance une synthèse par phrase : le premier son arrive après la synthèse de la **première phrase** (0,10–0,20 s à chaud), les phrases suivantes sont synthétisées pendant la lecture de la précédente.

**Qualité aller-retour (juge Parakeet, transcription des WAV Pocket)** :

| Phrase | WER | Transcription Parakeet |
|---|---:|---|
| p1 | 0,00 % (0/8) | Bonjour, il fait beau aujourd'hui à Paris. |
| p2 | **66,67 % (6/9)** | « The main proveras are in grande partie du pay. » |
| p3 | 15,38 % (2/13) | « … confirmé pour mardi à 15h. » (« quinze heures » → « 15h », nombre correct) |
| p4 | 0,00 % (0/8) | N'oubliez pas d'apporter votre carte vitale. |
| p5 | 0,00 % (0/8) | Merci de votre appel. Souhaitez-vous autre chose ? |
| **Corpus** | **17,39 % (8/46)** | 3/5 phrases propres, 1 prise dégradée (p2), 1 normalisation numérique |

PocketTTS est stochastique (déjà noté en #283 : cosette/marius avaient des prises dégradées, alba propre sur 4/4 ce jour-là). Sur cette campagne, **alba a produit une prise nettement dégradée sur p2** ; une seule prise par phrase n'a pas été rejouée (budget carte). C'est le principal risque qualité du choix PocketTTS.

### 4.2 LFM3-Audio-2B-Q4_K_M (`pcm` streaming, baseline actuelle) — via llama-swap 8080

| Phrase | TTFA 1er octet (s) | Total (s) | Durée PCM (s) | Remarque |
|---|---:|---:|---:|---|
| p1 | **7,3916** | 8,0436 | 2,56 | 1er appel = chargement du modèle dans llama-swap (~7 s) |
| p2 | 0,1559 | 0,6622 | 2,56 | vrai flux PCM |
| p3 | 0,1425 | 0,7455 | 3,04 | vrai flux PCM |
| p4 | 0,1357 | 0,5799 | 2,24 | vrai flux PCM |
| p5 | 0,0769 | 0,5669 | 2,48 | vrai flux PCM |
| **Chaud p2–p5** | **moyenne 0,1278 (0,0769–0,1559)** | **moyenne 0,6386** | — | `audio/pcm;rate=24000;encoding=signed-int;bits=16` |

LFM3 streame réellement (`first_s` ≈ 0,08–0,16 s très inférieur au total 0,57–0,75 s) mais c'est un membre **exclusif** du groupe audio : le charger décharge `tts-fr` (Parakeet + Pocket), et inversement. Le premier tour après un swap ou après le TTL 300 s de llama-swap coûte **7,4 s** (mesuré) avant le premier son. Qualité aller-retour : 0 % réf. #283 (non re-mesurée cette campagne ; WAV `lfm3-p1..p5.wav` conservés dans les logs de sortie si besoin).

## 5. Bout-en-bout Speech-to-Speech (instance de test, WebSocket `/v1/realtime`)

Instance `speech-to-speech` 1.1.0 port 18765, STT `--stt openai` → Parakeet 18099, TTS `--tts openai` → Pocket alba `wav` 18099, stub LLM local 18999, config audiocpp m2. Démarrage : port `/v1/pool` prêt en 7 s ; warmups HTTP du paquet : STT 200 OK en 0,080 s, LLM 200 OK en 0,191 s, TTS 200 OK en 0,088 s (les warmups chargent respectivement Parakeet et Pocket **au démarrage du serveur**, pas au premier tour utilisateur). 3 tours joués, 3/3 `response.done`, aucun événement `error`, `session.updated` OK.

| Tour | Entrée (WAV 16 k) | Transcription STT | `stt` (s) | `llm` stub (s) | `tts_ttfa` (s) | `e2e` serveur (s) | `vad_decision` / `hold` (s) |
|---|---|---|---:|---:|---:|---:|---|
| turn_1 | pocket-p1 (p1) | Bonjour, il fait beau aujourd'hui à Paris. | 0,08 | 2,44 | 0,18 | 2,98 | 0,10 / 0,62 |
| turn_2 | pocket-p2 (prise dégradée) | The main proveras are in Grand Party CDP. | 0,09 | 0,71 | 0,10 | 1,15 | 0,10 / 0,63 |
| turn_3 | pocket-p3 (2 phrases) | Votre rendez-vous chez le médecin est confirmé pour mardi à 15h. | 0,09 | 0,71 | 0,16 (2e phrase : 0,133) | 1,21 | 0,10 / 0,58 |

Logs STT du serveur : requêtes progressives 0,059–0,176 s, requêtes **final** 0,075 s (turn_1), 0,088 s (turn_2), 0,091 s (turn_3). Logs TTS : « time to first audio » 0,179 s / 0,100 s / 0,165 s + 0,133 s (2e phrase). « Last speech detected to first speech out » : 2,976 s / 1,146 s / 1,212 s (inclut le `hold` de fin de tour ~0,58–0,63 s et la décision VAD 0,10 s).

Événements WebSocket observés à chaque tour : `input_audio_buffer.speech_started`, `speech_stopped`, `committed`, `conversation.item.created`, `conversation.item.input_audio_transcription.completed`, `response.created`, `response.output_item.added`, `response.content_part.added`, `response.output_audio.delta` (deltas base64), `response.output_audio.done`, `response.output_audio_transcript.done`, `response.done`. **La compatibilité `/v1/realtime` avec le nouveau pipeline STT/TTS est confirmée** sur l'instance de test (même paquet, même serveur uvloop/WebSocket) ; le chemin Conduit distant n'a pas été appelé (LLM remplacé par le stub).

### Lecture mesuré vs estimé

- **Mesuré (critère)** : `stt + tts_ttfa` rapportés par le serveur = **0,26 s (turn_1), 0,19 s (turn_2), 0,25 s (turn_3)** ; composants directs à chaud = Parakeet 0,11–0,17 s + Pocket 0,11–0,20 s ≈ **0,22–0,37 s**. **Critère STT + TTS < 1,0 s tenu, avec une marge d'environ 3–5×.**
- **Avant (mesuré composants, référence prod)** : faster-whisper-small CPU 2,6655–2,8535 s (moyenne 2,78 s) + LFM3 TTFA chaud 0,077–0,156 s = **≈ 2,9–3,0 s** de STT+TTS ; si LFM3 est froid (après TTL/swap) ajouter jusqu'à 7,4 s. **Gain STT+TTS ≈ 10–15×** (2,9 s → 0,19–0,26 s), au-delà de l'hypothèse 4–6×.
- **Estimé / non mesuré** : le LLM Conduit réel. Dans le harnais, `llm=0,71 s` (turn 2/3) et 2,44 s (turn 1, non expliqué : le stub log montre la requête reçue à 05:56:26.855 et répondue immédiatement ; probablement particularité du premier tour/streaming du harnais) domine le `e2e` 1,15–2,98 s. Le `e2e` de production = `stt + tts_ttfa` mesurés + TTFT Conduit réel + VAD/hold, non mesuré ici. Le serveur applique aussi un `hold` ~0,58–0,63 s et `vad_decision` 0,10 s visibles dans `e2e`, indépendants du choix STT/TTS.

## 6. Empreinte mémoire et thermique

| État | GTT (Gio) | RSS process (Mio) | MemAvailable (Mio) | Temp. edge / Tctl (°C) |
|---|---:|---:|---:|---|
| Carte au repos, llama-swap arrêté | 0,012 | — | ~13 700 | 64,0 / 70,5 (après cooldown) |
| Parakeet seul chargé (audiocpp 18099) | **1,67** (1 792 684 032 B) | **1 374,5** (1 407 460 KiB) | 10 783 | 66,0 / 67,9 |
| Parakeet + Pocket alba co-résidents (m2) | **1,76** (1 885 708 288 B) | **1 392,9** (1 426 364 KiB) | 10 712–10 724 | 61–62 / 66–67 |
| + instance `speech-to-speech` de test (3 tours WS) | 1,69 (1 810 444 288 B) | audiocpp 1 393 + python s2s ~? | **min 8 952** | 58–61 / 63,4–64,5 |
| Parakeet via llama-swap alias (après LFM3, config prod m1) | 1,66 (1 783 246 848 B) | audiocpp 1 377,1 | 10 697 | 68,0 / 68,1 |

- **0 OOM** observé sur toute la campagne ; processus audiocpp et serveur `speech-to-speech` stables du début à la fin ; `MemAvailable` minimum mesuré 8 952 Mio avec le serveur S2S complet.
- Températures maximales pendant les mesures : edge 68 °C / Tctl 68,1 °C (très en dessous des seuils 88/86 °C). Aucune mesure LFM3+GTT simultanée n'a été capturée ; réf. #283 : LFM3 1,69–1,75 Gio de GTT.
- Comparaison mémoire : Pocket ajoute ~0,09 Gio de GTT et ~18 Mio de RSS à Parakeet (m2), contre ~1,7 Gio pour LFM3 ; le serveur S2S n'a plus de faster-whisper CPU (~600 Mio de RSS Python économisés).

## 7. Verdict, changement de rôle et dérive carte

**Verdict : critère atteint.** STT Parakeet-TDT-v3 HTTP + TTS PocketTTS-FR alba co-résident via audiocpp `tts-fr` donne **STT + TTS = 0,19–0,26 s** côté serveur (0,22–0,37 s en composants directs), contre ~2,9–3,0 s pour faster-whisper-small CPU + LFM3 chaud, soit **~10–15×** ; 0 OOM ; WebSocket `/v1/realtime` intact (instance de test, 3/3 tours). Seule réserve : qualité PocketTTS alba stochastique (1 prise sur 5 dégradée, WER aller-retour corpus 17,39 %, 3/5 phrases à 0 %) — si l'opérateur juge la qualité insuffisante, Kokoro `ff_siwis` (réf. #283 : 0 % WER, 0,27–0,62 s, co-résident avec Parakeet sous m2, pic GTT 2,95 Gio) est l'alternative co-résidente à mesurer ; LFM3 reste hors du couple co-résident (swap exclusif, 7,4 s à froid).

Changement de rôle appliqué dans le worktree (justifié par les mesures ci-dessus) :

- `roles/bc250_node/templates/speech-to-speech.service.j2` : `--stt {{ bc250_s2s_stt_backend }} --openai_stt_base_url {{ bc250_s2s_stt_base_url }} --openai_stt_model {{ bc250_s2s_stt_model }} --openai_stt_language {{ bc250_s2s_stt_language }} --openai_stt_response_format {{ bc250_s2s_stt_response_format }} --openai_stt_timeout {{ bc250_s2s_stt_timeout }}` ; TTS inchangé dans sa forme (`--tts openai` + `--openai_tts_model` etc.) mais pointé sur PocketTTS alba WAV ; plus aucun drapeau `--stt faster-whisper`/`--faster_whisper_stt_*`.
- `roles/bc250_node/defaults/main/30_audio_and_s2s.yml` : `bc250_s2s_stt_backend: "openai"`, `bc250_s2s_stt_base_url: "http://127.0.0.1:{{ bc250_llama_port }}/v1"`, `bc250_s2s_stt_model: "parakeet-tdt-v3"`, `bc250_s2s_stt_language: "fr"`, `bc250_s2s_stt_response_format: "json"`, `bc250_s2s_stt_timeout: 30` ; `bc250_s2s_openai_tts_model: "pocket-tts-fr"`, `bc250_s2s_openai_tts_voice: "alba"`, `bc250_s2s_openai_tts_response_format: "wav"` (au lieu de LFM3 / voix vide / pcm). Les pins faster-whisper restent dans le venv (rollback) mais ne sont plus chargés.
- `roles/bc250_node/tasks/speech_to_speech.yml` : condition d'activation `bc250_s2s_enabled | bool and bc250_tts_active | bool and bc250_audio_extra_models_enabled | bool` (plus de dépendance à `LFM3-Audio-2B-Q4_K_M` ; le Live dépend d'`audio.cpp`/`tts-fr` et de ses alias `parakeet-tdt-v3` + `pocket-tts-fr`).
- `tests/test_audio_and_s2s.py` : classe `STTLiveParakeetEtTTSCoResident` (STT openai/parakeet, TTS pocket/alba/wav, absence de faster-whisper et de LFM3 dans l'unité, condition d'activation, alias et `max_loaded_models: 2`).
- `README.md` : bullet pipeline Live #357.

**Dérive carte à corriger par Ansible** : `/var/lib/bc250/audio/kokoro-server.json` sur la carte contient encore `"max_loaded_models": 1` (et l'unité `speech-to-speech.service` de prod encore l'ancien ExecStart faster-whisper/LFM3). Aucune modification de prod n'a été faite sur la carte (interdite) ; un apply Ansible du rôle rendra `max_loaded_models: 2` et la nouvelle unité. Sans ce `2`, Parakeet et Pocket s'évinceraient mutuellement (rechargement ~1,3–2,5 s par bascule) et le gain serait perdu.

## 8. Limites

- 5 clips de lecture LibriVox (même locutrice), pas de parole spontanée/bruitée ; 5 phrases TTS courtes, **une seule prise par phrase** : la variabilité stochastique de PocketTTS n'est pas caractérisée statistiquement ; pas de MOS (qualité jugée par WER aller-retour Parakeet uniquement, biais possible).
- Le WER baseline faster-whisper (24,07 %) reflète le plafond `max_new_tokens=128` du handler réel qui tronque les clips longs ; la latence (2,67–2,85 s) est la métrique de comparaison pertinente.
- Aucune mesure de Kokoro cette campagne (budget priorisé sur Parakeet + Pocket + WS + restauration) ; aucune mesure LFM3 WER aller-retour re-mesurée (réf. #283 0 %).
- Le test `/v1/realtime` a utilisé un **stub LLM local** et `audiocpp` standalone m2 sur 18099, pas le Conduit distant ni l'unité prod via llama-swap ; le `e2e` incluant le LLM réel et le TTFT Conduit n'est pas mesuré. Le premier tour du harnais a un `llm=2,44 s` inexpliqué (probablement artefact du harnais, le stub répondant immédiatement).
- La config audiocpp de prod sur la carte étant m1, le test « Parakeet via llama-swap » a validé l'alias et le swap (~2,5 s à froid) mais pas la co-résidence via llama-swap ; celle-ci a été mesurée sur audiocpp standalone m2 (même binaire, même config de modèles).
- GTT/RSS de LFM3 non relevés pendant son chargement cette campagne (réf. #283) ; RSS du processus Python `speech-to-speech` non isolé (MemAvailable global fourni).

## 9. État final de la carte (vérifié après restauration)

- `llama-swap.service` (utilisateur `bc250-llm`) : **active / enabled**, pid 74545, `http://127.0.0.1:8080/health` **HTTP 200**.
- Maintenance gateway **levée** (`POST /admin/maintenance {"enabled":false}` → `{"enabled":false,…,"ok":true}`) ; `/admin/status` : `maintenance.enabled=false`, `state=ready`, `active_requests=0` à la levée puis trafic Hindsight normal, `wake_failures=0`.
- `/health` passerelle : `{"status":"ok","backend":"ready"}` HTTP 200 (après réconciliation, sans POST `/admin/wake`).
- Préflight `python .orchestrator/card-preflight.py --no-wake --max-temp-c 85` : **`ready: true`**, rc 0, `MemAvailable` 7,94 Gio, GTT 5,44 Gio, Nemotron rechargé (pid 74940), températures edge 81,0 °C / Tctl 84,9 °C (seuils 88/86 respectés), aucun autre `llama-server`.
- Aucun processus de test résiduel (instance s2s 18765, stub 18999, audiocpp bench 18099, scripts arrêtés) ; unité `speech-to-speech` de prod non modifiée et non active ; aucune clé temporaire écrite sur disque (clé admin lue à la demande depuis le gestionnaire de secrets, jamais copiée dans le dépôt ni dans un fichier).
- Logs bruts conservés dans `/var/tmp/bench-s2s-357/` (`logs/`, `scripts/`, `clips/`, `kokoro-bench.json`).
