# bc250-ansible

Idempotent Ansible role (`bc250_node`) and playbook to turn an **AMD BC-250** (Cyan Skillfish `gfx1013`, 16 GiB shared GDDR6, Bazzite) into a tuned local inference node for LLMs, Vision, OCR, Embeddings, Audio, and 1080p gaming.

Pairs with [`atostivint/bc250-gateway`](https://github.com/atostivint/bc250-gateway) for smart-plug wake-on-demand, priority queuing, and idle sleep.

## Features

- **Unified Memory & GPU Unlock**:
  - Dynamic UMA split converged to `512 MiB` via `bc250_memcfg` + boot-time `bc250-uma-converge` (survives power-plug cold boots).
  - `ttm.pages_limit` & `ttm.page_pool_size` raised to `16 GiB` (`4194304` pages).
  - Unlocks all **40 CUs** (`0x1f,0x1f,0x1f,0x1f`) via `umr` + `bc250-cu-live-manager`.
- **Thermals & Clocks**:
  - `cyan-skillfish-governor-smu` configured up to **2000 MHz @ 960 mV** with 85 °C throttle / 75 °C recovery.
  - Quiet/tuned NCT6686 PWM2 fan curve (`bc250-fancurve.py`) + independent D-Bus thermal backstop (`bc250-thermal-guard`).
  - Optional opt-in CPU boost (`bc250_cpu_oc_enabled`).
- **Inference Stack (`llama-swap` + `llama.cpp` Vulkan/RADV)**:
  - **33 curated presets** (pinned by SHA256): MoEs (`Mellum2-12B-A2.5B`, `gpt-oss-20b-MXFP4`, `Qwen3.6-35B-A3B`, `Ornith-1.5-35B-A3B`, `LFM2.5-24B-A2B`), looped models (`Inkling-2-Mini`, `SenseNova-Loop-9B`, `Nanbeige4.2-3B`), Vision/OCR (`DaisyRose-27B`, `LightOnOCR-3-4B`, `MiniCPM-V-4.7-1B`, `Qwen2.5-VL-7B`), Text Embeddings (`Qwen3-Embedding-4B`, `bge-m3`), Multimodal Embeddings (`Mistral-Multimodal-Embed-1B` / Clipstral on CPU), and STT/TTS (`whisper-server` + `kokoro`).
  - Tuned `--ubatch-size` (`512` on roomy presets, `128` on tight 131k presets), `--cache-reuse 256`, `--spec-type ngram-mod`, `--ctx-checkpoints 0`, `--cache-ram 0`.
  - Runs as a lingering user unit (`bc250-llm`) for clean SELinux isolation.
- **On-Demand Speech-to-Speech**:
  - `bc250-speech` wrapper + narrow sudoers rule so `bc250-gateway` can start/stop `speech-to-speech.service` on demand.
- **Security & Integrity**:
  - Every downloaded binary and GGUF weight is pinned by **SHA256**.
  - `tests/test_bc250_setup.py` verifies all invariants (SHA256 pinning, SELinux paths, user-bus handlers, zero hardcoded secrets).

## Quick Start

1. Copy the example inventory and group variables:
   ```bash
   cp inventory.example.yml inventory.yml
   cp group_vars/bc250.example.yml group_vars/bc250.yml
   ```
2. Edit `inventory.yml` and `group_vars/bc250.yml` with your BC-250 IP and local Bazzite user (`bc250_desktop_user`).
3. Run the playbook (use `--skip-tags models` to configure services without downloading ~95 GiB of GGUF weights):
   ```bash
   ansible-playbook -i inventory.yml playbooks/bc250-setup.yml
   ```

## Tests

```bash
python3 -m unittest -v tests.test_bc250_setup
```

## License

[MIT](LICENSE)
