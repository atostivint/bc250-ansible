# bc250-ansible

Idempotent Ansible role (`bc250_node`) and playbook to turn an **AMD BC-250** (Cyan Skillfish `gfx1013`, 16 GiB shared GDDR6, Bazzite) into a tuned local inference node for LLMs, Vision, OCR, Embeddings, Audio, and 1080p gaming.

Pairs with [`atostivint/bc250-gateway`](https://github.com/atostivint/bc250-gateway) for smart-plug wake-on-demand, priority queuing, and idle sleep.

## Easy Install with an AI Agent

Open [**AGENT_INSTALL.md**](AGENT_INSTALL.md) in Claude Code, Codex, Antigravity,
Cursor, or any agent with shell access, or paste this prompt:

> Read https://raw.githubusercontent.com/atostivint/bc250-ansible/main/AGENT_INSTALL.md and follow it to install bc250-ansible on my AMD BC-250 running Bazzite. Ask me every question in its checklist before running anything. Do not invent IPs, usernames, credentials, or smart-plug details, and stop if a prerequisite is missing.

The agent asks for your board's address, your Bazzite login, whether you want the
full 41-ID model catalog (or a subset), and whether you want the optional
[`bc250-gateway`](https://github.com/atostivint/bc250-gateway) with off-peak
scheduling. It then runs the playbook, reboots, and verifies `/v1/models`,
`/v1/chat/completions`, `/v1/embeddings`, and (with the gateway) `/admin/status`.

## Features

- **Unified Memory & GPU Unlock**:
  - Dynamic UMA split converged to `512 MiB` via `bc250_memcfg` + boot-time `bc250-uma-converge` (survives power-plug cold boots).
  - `ttm.pages_limit` & `ttm.page_pool_size` raised to `16 GiB` (`4194304` pages).
  - Unlocks all **40 CUs** (`0x1f,0x1f,0x1f,0x1f`) via `umr` + `bc250-cu-live-manager`.
- **Thermals & Clocks**:
  - `cyan-skillfish-governor-smu` configured up to **1850 MHz @ 930 mV** with 85 °C throttle / 75 °C recovery.
  - Quiet/tuned NCT6686 PWM2 fan curve (`bc250-fancurve.py`) + independent D-Bus thermal backstop (`bc250-thermal-guard`).
  - Optional opt-in CPU boost (`bc250_cpu_oc_enabled`).
- **Inference Stack (`llama-swap` + `llama.cpp` Vulkan/RADV)**:
  - **41 published model IDs** (pinned by SHA256), backed by **45 catalogued GGUF files** (207.1 GiB): MoEs (`GLM-4.7-Flash`, `Mellum2.1-12B-A2.5B`, `gpt-oss-20b-MXFP4`, `Qwen3.6-35B-A3B`, `LFM2.5-24B-A2B`), code/FR (`Devstral-Small-2-24B`), looped models (`Inkling-2-Mini`, `SenseNova-Loop-9B`, `Nanbeige4.3-3B`), Vision/OCR (`LightOnOCR-3-4B`, `MiniCPM-V-4.7-1B`, `Qwen3VL-8B-Instruct`), Text Embeddings (`Qwen3-Embedding-4B`, `bge-m3`), Multimodal Embeddings (`Qwen3-VL-Embedding-2B`, `EmbeddingGemma 2`, `Mistral-Multimodal-Embed-1B` / Clipstral on CPU), STT/TTS (`whisper-server` + `kokoro` + audio.cpp pack), image (`Z-Image-Turbo`), and the latest `Muse-Glimmer-1.5-30B` DMix IQ3_M.
  - Tuned `--ubatch-size` (`512` on roomy presets, `128` on tight 131k presets), `--cache-reuse 256`, `--spec-type ngram-mod` (Muse-Glimmer 1.5 only, 16/4, written proof #204 — audit #284), `--slot-save-path /var/lib/bc250/slot-cache` (purged after 7 days by systemd-tmpfiles, #284), `--ctx-checkpoints 0`, `--cache-ram` parameterized per model (global default `bc250_swap_cache_ram: 0`, per-entry `cache_ram:` override, optional `bc250_sensenova_cache_ram` / `bc250_olala_cache_ram` for the two forks; still 0 by default after #370 showed no measured gain and `cache_n=0`, see `docs/bc250/issue-370-cache-ram-audio-swap.md`), and audio group `swap` driven by `bc250_audio_swap` (default `true`; `false` candidate not yet measured on the card).
  - **QuarkStar (`q36-server`) opt-in (#203, non déployé, non mesuré)**: le gabarit llama-swap accepte un champ par modèle `engine: quarkstar` (défaut = llama-server inchangé) et une liste séparée `bc250_quarkstar_models` (Qwen4-35B-A3B + engram, Muse-Glimmer-1.5 + tête DFlash2, Qwen3.6-35B-A3B + MTP, Inkling-2-Mini + DSpark optionnel). Garde désactivée par défaut : `bc250_quarkstar_enabled: false` ; binaire `bc250_q36_bin: "/usr/local/bin/q36-server"` ; ref git `bc250_q36_git_ref` épinglée ; tâche `roles/bc250_node/tasks/quarkstar.yml` (paquets en couche rpm-ostree, clone, `make vulkan-bc250`, shaders + binaire) uniquement si activée. SHA256 des GGUF laissés vides (à fournir après téléchargement réel) ; design, tableau des modèles, prérequis disque et protocole de validation différé : `docs/bc250/issue-203-quarkstar-llamaswap.md`.
  - **STT `whisper-server` Vulkan (`stt-fr`, #283)**: built off-board by `.github/workflows/build-whisper-vulkan.yml` from whisper.cpp v1.9.6 (`96ec4d9…`, `-DGGML_VULKAN=ON`) and published as release [`vulkan-96ec4d9`](https://github.com/atostivint/bc250-ansible/releases/tag/vulkan-96ec4d9) of this repository (run 51973266783). The role pins asset `whisper-vulkan-96ec4d9-bin-ubuntu-vulkan-x64.tar.gz` (12 537 455 bytes, SHA256 `9fada88624df923e3fe32fd38a42cbb814135a191b51671c4efed741d6532f61`) and serves it with `--flash-attn`: campaign #283 measured ~0.55–0.64 s/clip vs ~18.5 s CPU with identical WER (~31.5× faster). Release published and pinned in the role; deployment to the board is still to be done (the board still runs the previous CPU build `b5454`).
  - Runs as a lingering user unit (`bc250-llm`) for clean SELinux isolation.
- **Headless Hygiene**:
  - Opt-out `bc250_headless_cleanup` masks, disables and stops only the **system** units present from the audited list (21/12/2026), preserving remote access, firewall, storage, thermal and `llama-swap.service` services. The audit's ~54 MiB PSS saving is an un-remeasured estimate, not a gain guaranteed by the role; `gvfs-daemon` and `mpris-proxy` are systemd user units and remain out of scope of this task (to be handled separately).
- **Fast-Boot Levers (#415, opt-in — not deployed, not measured on the card)**:
  - Software-only levers from the read-only audit #363 (`docs/bc250/issue-363-fast-boot.md`) are exposed in `roles/bc250_node/tasks/fastboot.yml` with safe defaults that leave today's behavior unchanged: `bc250_fastboot_grub_timeout_enabled: false` (with `bc250_fastboot_grub_timeout: 1`), `bc250_fastboot_mask_units: []` (only `NetworkManager-wait-online.service` is accepted; `plymouth.service` does not exist on Fedora/Bazzite and Plymouth is excluded), `bc250_fastboot_mesa_shader_cache_enabled: false` (with `bc250_fastboot_mesa_shader_cache_dir: "{{ bc250_llama_user_home }}/.cache/mesa_shader_cache"`), `bc250_fastboot_btrfs_defrag_enabled: false` (with `bc250_fastboot_btrfs_defrag_min_free_pct: 20`), `bc250_fastboot_io_scheduler_enabled: false` (with `bc250_fastboot_io_scheduler: "none"`), and `bc250_uma_converge_early_boot: false`.
  - `llama-swap.service` (user unit) now orders on `network.target` instead of `network-online.target`; #363 measured 0 s gain on the service (it was already listening at 15.16 s, before the NIC carrier at 17.57 s). The `bc250-uma-converge` early variant (`Before=sysinit.target`) stays opt-in because #363 L7 measured it already at 120 ms after `local-fs.target` (gain ≤ 1.2 s, `/var` risk).
  - #363 concluded that most of these levers are negligible or risky (GRUB, Btrfs defrag, early uma-converge); they are therefore strictly disabled by default. Before/after `systemd-analyze time` and Qwen3.6 load measurements are deferred to an operator-validated window after #359 stabilization; see `docs/bc250/issue-415-fastboot.md`.
- **On-Demand Speech-to-Speech**:
  - `bc250-speech` wrapper + narrow sudoers rule so `bc250-gateway` can start/stop `speech-to-speech.service` on demand.
  - Live pipeline (#357): `speech-to-speech` 1.1.0 with `--stt openai` → llama-swap alias `parakeet-tdt-v3` (audio.cpp Vulkan, 0.11–0.16 s/clip hot, WER 1.85%) and `--tts openai` → `pocket-tts-fr` voice `alba` (`response_format=wav`, WAV buffered 0.11–0.20 s hot). Both models are served by the same `tts-fr` audiocpp process and kept co-resident by `max_loaded_models: 2`; measured STT+TTS in the server was 0.19–0.26 s hot (docs/bc250/issue-357-s2s-subsecond.md). The board's deployed `kokoro-server.json` still reports `max_loaded_models: 1` until the role is applied with Ansible.
- **Security & Integrity**:
  - Every downloaded binary and GGUF weight is pinned by **SHA256**.
  - `tests/` verifies all invariants (SHA256 pinning, SELinux paths, user-bus handlers, zero hardcoded secrets), split by domain: `test_atomic_and_pins.py`, `test_inference_and_presets.py`, `test_audio_and_s2s.py`, `test_telemetry.py`, `test_power_and_cooling.py`, `test_playbook.py`, `test_headless.py`, `test_fastboot.py`.

## Quick Start

1. Copy the example inventory and group variables:
   ```bash
   cp inventory.example.yml inventory.yml
   cp group_vars/bc250.example.yml group_vars/bc250.yml
   ```
2. Edit `inventory.yml` and `group_vars/bc250.yml` with your BC-250 IP and local Bazzite user (`bc250_desktop_user`). Without a gateway, also set `bc250_keep_awake: false`.
3. Run the playbook (use `--skip-tags models` to configure services without downloading the ~207 GiB of catalogued GGUF weights):
   ```bash
   ansible-playbook -i inventory.yml playbooks/bc250-setup.yml
   ```

### Clé admin de la passerelle

Depuis `bc250-gateway` 0.3.0, les endpoints `/admin/*` (réveil, keep-awake,
relâche) répondent **401 Unauthorized** sans clé cliente `high`. Le playbook
échoue lui-même avant tout appel si la clé manque : un garde-fou `always`
signale qu'il faut la définir, plutôt qu'une 401 opaque en cours de run.
La clé se lit depuis `BC250_GATEWAY_ADMIN_KEY` dans l'environnement, ou depuis
`bc250_gateway_admin_key` (inventaire / `-e`) qui prend le pas sur
l'environnement. Ne jamais la committer.

```bash
BC250_GATEWAY_ADMIN_KEY="<clé>" ansible-playbook -i inventory.yml playbooks/bc250-setup.yml
# ou : ansible-playbook -i inventory.yml playbooks/bc250-setup.yml -e bc250_gateway_admin_key="<clé>"
```

Sans passerelle (carte déjà allumée), `-e bc250_keep_awake=false` désactive les
appels admin et la vérification de clé — c'est le mode utilisé en CI : le
playbook ne gère alors pas la passerelle.

## Published models and per-deployment selection

The catalogue is the single public manifest: `roles/bc250_node/defaults/main/10_models_catalog.yml`
pins every downloadable GGUF by URL, SHA256 and size (45 entries, including
SenseNova weights + drafter). `15_model_selection.yml` maps each of the
**41 llama-swap IDs** to its dependent
files (mmproj, LoRA adapters, both Qwen4 shards, SenseNova drafter, external
Clipstral/Z-Image/audio assets).

An empty default means **full catalogue**. To deploy only part of it, set the IDs
in `group_vars/bc250.yml` or `host_vars/<host>.yml`:

```yaml
bc250_models_enabled:
  - Qwen3.5-4B-Q6_K
  - gpt-oss-20b-MXFP4
  - Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M
  - Qwen3VL-8B-Instruct-Q4_K_M
```

Only selected IDs are downloaded; their dependent files come automatically, and
`llama-swap.yaml` exposes only those IDs. The vocal router chat model
(`Qwen3.5-4B-Q6_K`) is always kept active. The preflight disk budget and the
report follow the active selection. Unknown IDs fail in preflight with the list
of valid IDs. Special engines outside the GGUF catalogue keep their dedicated
switches: `bc250_clipstral_enabled`, `bc250_image_gen_enabled`,
`bc250_audio_extra_models_enabled`, `bc250_audio_router_enabled`; their IDs
(`Mistral-Multimodal-Embed-1B-Q8_0`, `Z-Image-Turbo`, `stt-fr`, `tts-fr`) can
also be selected in `bc250_models_enabled`.

To configure services without downloading weights, use `--skip-tags models`
(or set `bc250_download_models: false`). No model weights are redistributed by
this repository; only pinned public URLs, sizes and SHA256 are published.

## Tests

Les tests lisent le dépôt en texte : ni Ansible ni PyYAML ne sont requis.

```bash
python3 -m unittest discover -s tests -v
```

`python3 -m unittest -v tests.test_bc250_setup` reste valable : ce module agrège
tous les modules de domaine.

## Banc d'un nouveau modèle

Tout ajout au catalogue passe par le banc de production avant d'être annoncé :

```bash
python3 scripts/bench_modele.py <id_du_modele> --out /tmp/bench-<id>.json
```

Le script utilise le preset déjà appliqué sur la carte, mesure trois générations
fixes, le prefill, la mémoire consommée, puis le tool call, le français et le JSON
strict. Il pose et rend le `keep-awake` si celui-ci n'était pas déjà actif.
Recopier les chiffres dans le commentaire de `bc250_models` et dans
`docs/bc250/etat-<date>.md` du dépôt parent.

## Banc d'un GGUF candidat (#418)

Pour évaluer un GGUF **hors catalogue de production** sans toucher aux defaults
ni à `/var/lib/bc250/models`, `scripts/bench_candidat.py` garde l'espace disque
et `MemAvailable` (> 512 Mio), télécharge dans `/var/tmp/bc250-bench/` en
`.part` + rename atomique, lance un serveur éphémère isolé (port dédié 18090,
`-c 32768`, KV `q8_0/q4_0` puis un seul repli `q4_0`, `--cache-ram 0`), joue
le banc standard puis le profil `agent-code`, rejette en JSONL sous 15 tok/s,
tool-calling KO, OOM ou qualité insuffisante, et sur succès calcule le SHA256
et des extraits YAML « à valider ».

```bash
python3 scripts/bench_candidat.py --dry-run \
  --url https://exemple.invalid/candidat.gguf --id mon-candidat \
  --expected-size <octets>

python3 scripts/bench_candidat.py \
  https://exemple.invalid/candidat.gguf --id mon-candidat --expected-size <octets> \
  --work-dir /var/tmp/bc250-bench \
  --out-jsonl /var/tmp/bc250-bench/verdicts.jsonl \
  --out-yaml /var/tmp/bc250-bench/extraits-mon-candidat.yaml
```

**Exécution carte différée** à une fenêtre validée opérateur (stabilité #359,
resets #368) : voir le protocole, les seuils et les garde-fous dans
[`docs/bc250/issue-418-bench-candidat.md`](docs/bc250/issue-418-bench-candidat.md).
Aucun résultat réel de candidat n'est encore mesuré.

## Banc Hindsight / Nemotron (ticket #206)

Référence mesurée le 21/12/2026 (artefacts lus sur la carte :
`/var/tmp/bc250-opt-audit/audit-run/bench-b-results.json` et le log serveur du
même dossier) : `-c 4096 -np 1`, KV K=q8_0 / V=q4_0, binaire patché de
l'audit — 5/5 en ingestion Hindsight FR, TTFT 0,704 s sur T1, 67,94 t/s,
GTT max 5 102,9 Mio. Le preset llama-swap déployé reste à 65 536 / 2 slots :
les réglages ci-dessous sont à mesurer avant de le modifier.

**Profilage Vulkan** — occupe le GPU, à lancer seulement avec l'accord de
l'opérateur, hors llama-swap, sur un port libre :

```bash
ssh bc250
env GGML_VK_PERF_LOGGER=1 \
  /usr/local/lib/bc250/llama.cpp/llama-patched-ca717f3-v1/llama-server \
  --model /var/lib/bc250/models/NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf \
  --host 127.0.0.1 --port 18081 --ctx-size 65536 --parallel 2 \
  --cache-type-k q8_0 --cache-type-v q4_0 --ubatch-size 512 \
  --flash-attn on --n-gpu-layers 999 --jinja --cache-ram 0 --metrics \
  2>&1 | tee /var/tmp/vkperf-nemotron-np2.log
```

Dans un second shell, pendant que le serveur tourne, envoyer un prefill puis
une génération pour que les kernels apparaissent dans le log :

```bash
curl -s http://127.0.0.1:18081/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"model":"NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL","messages":[{"role":"user","content":"<chunk FR réel>"}],"max_tokens":256}' \
  > /dev/null
```

Refaire avec `--parallel 4` (fenêtre de 16 384 tokens par slot) puis
`-ub 256`, en ne changeant qu'une variable à la fois et le nom du log.

**Débit agrégé** — fournir un fichier JSON de 50–100 chunks Hindsight FR
**réels** (le script n'invente aucun texte). Le script traite TOUT le fichier :
`--concurrent n` garde `n` requêtes en vol (`ThreadPoolExecutor(max_workers=n)`)
et la vague suivante part dès qu'un slot se libère ; `concurrent.chunks` compte
tous les chunks, pas seulement `n`. Puis, via la passerelle :

```bash
python3 scripts/bench_modele.py NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL \
  --concurrent 2 --chunks-file /var/tmp/chunks-hindsight-fr.json \
  --out /tmp/bench-nemotron-np2.json
```

Refaire avec `--concurrent 4`. Comparer `concurrent.tok_s_total` (jetons
générés / temps mur du lot) et `concurrent.chunks_per_min` — pas le tok/s
d'une requête isolée, qui ne voit pas le continuous batching.

**Cache de préfixe** : le banc utilise un préfixe commun pour exercer
`--cache-reuse 256`, déjà actif sur le preset. Depuis le ticket #284,
`--slot-save-path` est **actif par défaut** sur `/var/lib/bc250/slot-cache`
(`bc250_slot_save_path: "{{ bc250_slot_cache_dir }}"`), répertoire `0750`
possédé par `bc250-llm` créé par `tasks/dirs.yml`, et purgé au-delà de 7 jours
par systemd-tmpfiles (`/etc/tmpfiles.d/bc250-slot-cache.conf`,
`bc250_slot_cache_max_age: "7d"`, via `systemd-tmpfiles-clean.timer`). Le banc
du 21/12/2026 n'a mesuré la sauvegarde/restauration de slot que sur Qwen3.6 et
Muse-Glimmer, pas sur Nemotron : ce changement active le mécanisme pour tous
les modèles qui ne le désactivent pas (`slot_save: false` sur les embeddings et
l'audio temps réel). Pour le désactiver : `bc250_slot_save_path: ""` (et
redémarrage du routeur).

**Non fait / bloqué** : le backup `LFM3-1.7B-Q4_K_M` n'a PAS été évalué sur
50–100 chunks Hindsight FR réels dans cette passe : carte en lecture seule,
aucun benchmark GPU autorisé, aucun jeu de chunks réels disponible. À faire
dans une session de bench dédiée, avec l'accord de l'opérateur.

## Instabilité matérielle observée — resets 0xCF9 (26/12/2026)

Lors de benchmarks le 26/12/2026, la carte a subi 3 resets en ~17 min, avec
`reset control register 0xCF9; a parity error occurred` à ~08:05:41, 08:13:17
et 08:22:57 UTC, une température ≤ 81 °C et aucune trace `amdgpu`, OOM ou
thermique dans les logs. Hypothèses à investiguer sans conclure : alimentation
ou prise, stabilité mémoire/CPU/GPU, ou coïncidence avec la fin d'un run ou d'un
rebuild. Aucune mesure ne permet encore de trancher.

## License

[MIT](LICENSE)
