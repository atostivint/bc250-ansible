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
  - Tuned `--ubatch-size` (`512` on roomy presets, `128` on tight 131k presets), `--cache-reuse 256`, `--spec-type ngram-mod`, `--ctx-checkpoints 0`, `--cache-ram 0`.
  - Runs as a lingering user unit (`bc250-llm`) for clean SELinux isolation.
- **Headless Hygiene**:
  - Opt-out `bc250_headless_cleanup` masks, disables and stops only the **system** units present from the audited list (21/12/2026), preserving remote access, firewall, storage, thermal and `llama-swap.service` services. The audit's ~54 MiB PSS saving is an un-remeasured estimate, not a gain guaranteed by the role; `gvfs-daemon` and `mpris-proxy` are systemd user units and remain out of scope of this task (to be handled separately).
- **On-Demand Speech-to-Speech**:
  - `bc250-speech` wrapper + narrow sudoers rule so `bc250-gateway` can start/stop `speech-to-speech.service` on demand.
- **Security & Integrity**:
  - Every downloaded binary and GGUF weight is pinned by **SHA256**.
  - `tests/` verifies all invariants (SHA256 pinning, SELinux paths, user-bus handlers, zero hardcoded secrets), split by domain: `test_atomic_and_pins.py`, `test_inference_and_presets.py`, `test_audio_and_s2s.py`, `test_telemetry.py`, `test_power_and_cooling.py`, `test_playbook.py`, `test_headless.py`.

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

## License

[MIT](LICENSE)
