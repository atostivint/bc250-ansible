# Install bc250-ansible with an AI agent

**This file is a runbook for an AI coding agent** (Claude Code, Codex, Antigravity,
Cursor, or any agent with shell access), not a document to read top to bottom.
Follow the steps in order, ask the questions in [Step 2](#2-ask-the-user-required-checklist),
and stop at every hard checkpoint.

You are installing two things:

1. **[atostivint/bc250-ansible](https://github.com/atostivint/bc250-ansible)** on an
   AMD BC-250 running Bazzite (required).
2. **[atostivint/bc250-gateway](https://github.com/atostivint/bc250-gateway)** on an
   always-on host (optional): smart-plug wake-on-demand, priority queue, and
   off-peak scheduling.

---

## 0. Operating rules

1. **Ask before you act.** Do not run anything that touches the BC-250 until every
   required answer in [Step 2](#2-ask-the-user-required-checklist) is recorded.
2. **Never invent a value.** IP addresses, usernames, paths, plug commands, webhook
   URLs, model choices, and secrets all come from the user or from a read-only probe
   on the target. If a value is missing, ask; do not guess.
3. **Never print secrets.** Passwords, API keys, webhook IDs, and tokens are written
   to local files with mode `0600` and never echoed into the conversation or logs.
   If the user pastes a secret into chat, do not repeat it; write it to the right file.
4. **Stop on a hard blocker.** If SSH key auth, passwordless sudo, the OS check, or
   the disk check fails, stop and hand off. Do not work around a blocker by disabling
   SELinux, firewall, or authentication.
5. **Only edit `inventory.yml`, `group_vars/bc250.yml`, `host_vars/bc250-node.yml`,
   and the gateway's `config.toml`, `compose.yaml`, `.env`.** Do not edit the role,
   the playbook, or anything under `roles/`.
6. **Re-running the playbook is safe and expected.** It is idempotent. The first run
   is long; the second run after the reboot must be short and report no failures.
7. **Do not enable `bc250_api_key_enabled`.** It is off by default and turning it on
   returns `401` to every client that has not been updated. It is a coordinated
   change, not an install step.
8. **Do not run `--tags smoke` unless the full catalog is installed.** It loads an
   11 GiB model and expects at least 40 tok/s.

---

## 1. Prerequisites

Tell the user what is required, then verify it in [Step 3](#3-preflight-read-only).

| Requirement | Detail |
|---|---|
| Board | AMD BC-250 (Cyan Skillfish, `gfx1013`), 16 GiB unified GDDR6, BIOS 3.00 recommended |
| OS | **Bazzite** (atomic / `rpm-ostree`). The preflight refuses anything else. |
| SSH | Key-based, non-interactive access from the control host to the board. The agent cannot type a password. |
| Sudo | `sudo -n true` must succeed for the install account. If it does not, the user runs the playbook themselves (see [Step 4.6](#46-apply)). |
| Control host | Linux, macOS, or WSL with `git`, `curl`, `tar`, Python 3.10+, and network access to the board on TCP 22 and 8080 |
| Disk on `/var` | Full catalog: about **317 GiB of catalogued GGUF** plus ~24 GiB of optional audio/image/Clipstral assets; preflight requires the catalog total **+ 40 GiB** of headroom (about **357 GiB free** for the GGUF alone). `--skip-tags models` or a subset avoids this. |
| Optional gateway | An always-on Linux host with Docker Engine + Compose v2 and internet access for the first image build, plus a smart plug that can be switched over HTTP (Home Assistant webhook or REST, Tasmota, Shelly, ...). Kubernetes is possible; see [Step 6.7](#67-kubernetes-alternative). |
| Optional extras | Home Assistant MQTT for telemetry (off by default here), an off-peak electricity window, and client API keys if the gateway is exposed beyond the LAN |

The board must be able to run Vulkan/RADV. That is the only inference backend on
`gfx1013`; there is no ROCm or vLLM path in this role.

---

## 2. Ask the user (required checklist)

Ask these in **one message**, numbered, and record the answers in a small table
before running anything. Do not proceed with an unanswered item.

### Q1 - BC-250 address

> What is the IPv4 address (or resolvable hostname) of the BC-250 on your network?

- Required. No default.
- It must be reachable from the machine where the agent runs.
- Ask the user to set a **DHCP reservation** for it. A renewed lease silently breaks
  the gateway later.

### Q2 - Bazzite login and sudo

> What is the username you created during Bazzite setup, and does `sudo` ask for a
> password on that account?

- Required. This becomes `ansible_user` and `bc250_desktop_user`.
- Auto-detect the UID later with `id -u`; do not ask for it.
- If sudo requires a password, the agent must **not** run the playbook. The user runs
  it in their own terminal with `--ask-become-pass` ([Step 4.6](#46-apply)).

### Q3 - Model catalog

> Do you want the full model catalog or a subset of it?

Explain the trade-off before they answer:

| Choice | What it does | Disk on `/var` |
|---|---|---|
| **Full catalog** (default) | 60 llama-swap model IDs; 64 catalogued GGUF files (316.7 GiB) including SenseNova weights + drafter, plus audio, image and Clipstral assets (~24 GiB) | about 357 GiB free for the catalogue + 40 GiB headroom; allow ~380 GiB in practice |
| **No weights** | Configures memory, services, router, cooling, CU unlock; no model download (`--skip-tags models`, or `bc250_download_models: false`) | about 40 GiB free |
| **Subset** | Downloads and exposes only the chosen model IDs and their dependent files (mmproj, LoRA, shards, drafter) | subset total + 40 GiB |

The public manifest is `roles/bc250_node/defaults/main/10_models_catalog.yml`
(64 GGUF entries) plus `15_model_selection.yml` (60 IDs and their file bundles).
Set `bc250_models_enabled` to a list of IDs; leave it unset or `[]` for the full
catalog. `bc250_models_enabled` replaces the old `bc250_models` override: do
not override `bc250_models` itself. Unknown IDs fail in preflight.

To list the IDs and their files (run from the repo root after Step 4.1):

```bash
.venv/bin/python - <<'PY'
import pathlib, yaml

main = pathlib.Path("roles/bc250_node/defaults/main")
data = {}
for f in sorted(main.glob("*.yml")):
    data.update(yaml.safe_load(f.read_text(encoding="utf-8")) or {})

sizes = {m["name"]: m["size_gib"] for m in data["bc250_models"]}
for b in data["bc250_model_bundles"]:
    gib = sum(sizes.get(f, 0.0) for f in b["files"])
    print(f"{b['id']:<52} {gib:6.2f} GiB  -> {', '.join(b['files'])}")
PY
```

Ask for **IDs** from that list. Good small picks: `Qwen3.5-4B-Q6_K` (chat,
always kept active, 3.28 GiB), `bge-m3-q8_0` (embeddings, 0.59 GiB),
`Qwen2.5-VL-7B-Instruct-Q4_K_M` (vision + mmproj, 5.62 GiB),
`gpt-oss-20b-MXFP4` (11.28 GiB), `Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M`
(11.58 GiB). `Qwen3.5-4B-Q6_K` is added automatically to any non-empty subset
because the vocal router keeps it resident. Special engines outside the GGUF
catalogue have dedicated switches: `bc250_clipstral_enabled`,
`bc250_image_gen_enabled`, `bc250_audio_extra_models_enabled`; their IDs
(`Mistral-Multimodal-Embed-1B-Q8_0`, `Z-Image-Turbo`, `stt-fr`, `tts-fr`) can
also be selected in `bc250_models_enabled`.

### Q4 - Gateway, smart plug, and off-peak hours

> Do you want the optional bc250-gateway? If yes: where will it run, how is the
> smart plug switched, and do you have off-peak electricity hours?

Ask the sub-questions only if the answer is yes:

- **4a. Where it runs.** Docker Compose on an always-on Linux host (recommended),
  Kubernetes, or bare Python.
- **4b. Plug control.** A Home Assistant webhook URL, a Home Assistant REST token +
  entity, or another command the user already has. Never invent a plug API; ask for
  the exact command or webhook.
- **4c. Off-peak window.** Start and end in the gateway's local time, `HH:MM`, for
  example `22:00` to `06:00`. Outside this window, low-priority work cannot *wake*
  the board; an already-awake board still accepts it while
  `low_allow_when_awake = true`. If the user has no off-peak tariff, leave
  `low_allowed_hours = []` (always open).
- **4d. Idle timeout.** How many minutes of real inactivity before the board powers
  off. Default: 30 minutes.
- **4e. Priority queue.** Whether background work (indexing, batch summaries) should
  be marked low priority. Default: yes, via the `X-BC250-Priority: low` header.

Defaults the agent does **not** need to ask about, but must state:

- API key on the node: **off**.
- Telemetry to Home Assistant: **off** unless the user asks; it needs an MQTT
  credentials file on the board.
- Automatic Bazzite updates: **masked** during install so a reboot cannot land in
  the middle of a 200 GiB download. The user can unmask them later.
- Speech-to-speech and Clipstral: **off** in this guide. The speech task requires a
  Conduit API key file and would stop the install; Clipstral reuses the `uv` binary
  that task installs. Embeddings still work through `bge-m3` and
  `Qwen3-Embedding-4B`.

---

## 3. Preflight (read-only)

Run from the control host, in bash or zsh. Set the answers as variables first. The
address below is in the RFC 5737 documentation range and is **not** a real host:

```bash
BC250_IP="192.0.2.10"     # REPLACE with the answer to Q1
BC250_USER="youruser"     # REPLACE with the answer to Q2
```

Accept the host key once, then prove that key auth and sudo work non-interactively:

```bash
ssh-keyscan -H "$BC250_IP" >> ~/.ssh/known_hosts 2>/dev/null
ssh -o BatchMode=yes -o ConnectTimeout=5 "$BC250_USER@$BC250_IP" 'echo ssh-ok'
ssh -o BatchMode=yes "$BC250_USER@$BC250_IP" 'sudo -n true && echo sudo-ok' || echo "SUDO NEEDS A PASSWORD"
```

Read the facts the preflight will assert:

```bash
ssh -o BatchMode=yes "$BC250_USER@$BC250_IP" '
  . /etc/os-release; echo "OS: $PRETTY_NAME"
  echo "vCPU: $(nproc)"
  echo "UID: $(id -u)"
  df -BG /var | tail -1
  vulkaninfo --summary 2>/dev/null | grep -m1 -i radv || echo "RADV: MISSING"
  test -e /run/ostree-booted && echo "atomic: yes" || echo "atomic: NO"
  command -v git >/dev/null && echo "git: yes" || echo "git: MISSING"
'
```

Hard checkpoints:

- `OS` must be Bazzite and `atomic: yes`.
- `vCPU` must be 12 or 16. Other values are rejected by the role.
- `RADV` must be present. If `vulkaninfo` is missing, layer `vulkan-tools` with
  `sudo rpm-ostree install vulkan-tools`, reboot, and re-check.
- `git` must exist on the board (the CU manager is cloned there). If missing,
  `sudo rpm-ostree install git`, reboot, and re-check.
- Free space on `/var` must be at least the Q3 budget. `df -BG` prints GiB.
- If sudo needs a password, stop here and use the handoff in Step 4.6.

---

## 4. Install bc250-ansible

### 4.1 Clone and create the Ansible environment

```bash
git clone https://github.com/atostivint/bc250-ansible.git
cd bc250-ansible
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip "ansible-core>=2.16"
ansible --version
```

All later commands assume the repository root and the activated virtualenv. If the
shell is new, re-run `. .venv/bin/activate` first.

### 4.2 Write `inventory.yml`

```bash
cat > inventory.yml <<EOF
all:
  children:
    bc250:
      hosts:
        bc250-node:
          ansible_host: $BC250_IP
          ansible_user: $BC250_USER
          ansible_become: true
EOF
```

`inventory.yml` is gitignored. It contains no secret.

### 4.3 Write `group_vars/bc250.yml`

```bash
BC250_UID=$(ssh -o BatchMode=yes "$BC250_USER@$BC250_IP" 'id -u')

cat > group_vars/bc250.yml <<EOF
---
# Generated by AGENT_INSTALL.md. Gitignored; safe to edit.
bc250_desktop_user: "$BC250_USER"
bc250_desktop_uid: $BC250_UID

# Keep a surprise update from rebooting the board during the long download.
bc250_mask_auto_update: true

# No Home Assistant MQTT telemetry unless the user asks for it.
bc250_temp_enabled: false

# The speech task needs a Conduit API key file and would stop a fresh install.
# Clipstral reuses the uv binary installed by that task, so it is off too.
bc250_s2s_enabled: false
bc250_clipstral_enabled: false

# No gateway yet. Must be false: the playbook otherwise calls an undefined
# bc250_gateway_url in its pre_tasks.
bc250_keep_awake: false

# Do not write a sudoers rule for an account that does not exist on this board.
bc250_mode_allowed_users:
  - "{{ bc250_desktop_user }}"
EOF
```

Do not enable the API key here. The verification commands assume it is off.

### 4.4 Choose the model path

**Full catalog** - do nothing; leave `bc250_models_enabled` unset (or `[]`).
Remove any stale override that set `bc250_models` directly:

```bash
rm -f host_vars/bc250-node.yml
```

**No model weights** - keep the full config but skip the `models` tag (and the
model download tasks) during the playbook run (Step 4.6), or set
`bc250_download_models: false` in `group_vars/bc250.yml`. Do not set
`bc250_models_enabled: []`: empty means the full catalogue.

**Subset** - write the selected IDs in `host_vars/bc250-node.yml` (replace the
example list with the IDs the user picked):

```bash
mkdir -p host_vars
cat > host_vars/bc250-node.yml <<'EOF'
bc250_models_enabled:
  - Qwen3.5-4B-Q6_K
  - bge-m3-q8_0
  - Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M
EOF
```

The preflight disk budget, the `get_url` downloads, the llama-swap model list
and the report all follow `bc250_models_enabled`. Dependencies such as `mmproj`,
LoRA adapters, the second Qwen4 shard and the SenseNova drafter are included
automatically. Unselected files that are already on disk are not deleted
(`bc250_models_prune` is false by default). To add models later, extend the list
and run the playbook again; to return to everything, delete the override or set
`bc250_models_enabled: []`.

### 4.5 Validate and simulate

```bash
.venv/bin/ansible-playbook -i inventory.yml playbooks/bc250-setup.yml --syntax-check
```

Optional, read-only simulation. Some tasks are legitimately skipped in check mode;
what matters is that nothing fails before the first write:

```bash
.venv/bin/ansible-playbook -i inventory.yml playbooks/bc250-setup.yml --check --diff
```

### 4.6 Apply

**Full catalog:**

```bash
.venv/bin/ansible-playbook -i inventory.yml playbooks/bc250-setup.yml
```

**No weights:**

```bash
.venv/bin/ansible-playbook -i inventory.yml playbooks/bc250-setup.yml --skip-tags models
```

**Subset:** use the normal command; only the selected files are downloaded.

The full run downloads about 200 GiB and can take hours on a slow link. If the
agent's shell has a timeout, run it under `tmux`, or with `nohup` and a log file,
rather than letting the process die with the session:

```bash
nohup .venv/bin/ansible-playbook -i inventory.yml playbooks/bc250-setup.yml \
  > install.log 2>&1 &
tail -f install.log
```

If `sudo` needs a password, **do not run this yourself**. Ask the user to run the
exact command in their terminal, adding `--ask-become-pass`, and to tell you when
it finishes:

```bash
.venv/bin/ansible-playbook -i inventory.yml playbooks/bc250-setup.yml --ask-become-pass
```

### 4.7 Reboot, then converge again

The first run changes the UMA split in CMOS, the `ttm` kernel parameters, and layers
`umr` and `cyan-skillfish-governor-smu`. None of that applies until a reboot.

```bash
ssh -o BatchMode=yes "$BC250_USER@$BC250_IP" 'sudo systemctl reboot' || true
.venv/bin/ansible -i inventory.yml bc250 -m ansible.builtin.wait_for_connection -a 'timeout=600'
```

Then run the same apply command again. This second pass must finish without failures
and without downloading the catalog again. It is the proof that the node converged.

---

## 5. Verify the inference node

The default stack is `llama-swap` on TCP 8080. It exposes OpenAI-compatible routes
and loads a model on demand, so the **first** request can take tens of seconds.

```bash
NODE="http://$BC250_IP:8080"

curl -fsS --max-time 10 "$NODE/health"
echo
curl -fsS --max-time 30 "$NODE/v1/models" \
  | python3 -c 'import json,sys; print("\n".join(m["id"] for m in json.load(sys.stdin)["data"]))'
```

`/v1/models` must list the catalog. The IDs are llama-swap aliases, **not** file
names: `Qwen3.5-4B-Q6_K`, `gpt-oss-20b-MXFP4`, `bge-m3-q8_0`, and so on.

Pick an **installed** model from that list before the next tests. The commands below
assume the small chat model and the small embedding model are installed.

```bash
curl -fsS --max-time 300 "$NODE/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  -d '{"model":"Qwen3.5-4B-Q6_K","messages":[{"role":"user","content":"Reply with the single word OK."}],"max_tokens":32,"stream":false}' \
  | python3 -m json.tool
```

Expected: `choices[0].message.content` is non-empty. A reasoning model may put its
draft in `reasoning_content` and leave `content` empty when `max_tokens` is too
small; raise it to a few hundred tokens for those.

```bash
curl -fsS --max-time 300 "$NODE/v1/embeddings" \
  -H 'Content-Type: application/json' \
  -d '{"model":"bge-m3-q8_0","input":["hello","bonjour"]}' \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(len(d["data"]), "vectors,", len(d["data"][0]["embedding"]), "dims")'
```

Expected: two vectors with the model's dimension count.

Optional, only with the full catalog: run the role's smoke test, which measures
generation speed and fails below 40 tok/s:

```bash
.venv/bin/ansible-playbook -i inventory.yml playbooks/bc250-setup.yml --tags smoke
```

---

## 6. Optional: bc250-gateway

Skip this whole step if the answer to Q4 was no. The gateway must run on a host
that stays on; it powers the BC-250's socket on and off.

Replace every `REPLACE_*` token with the user's answers. Run these commands from
the **parent** of the `bc250-ansible` checkout.

### 6.1 Clone and create a dedicated SSH key

```bash
cd ..
git clone https://github.com/atostivint/bc250-gateway.git
cd bc250-gateway

mkdir -p state/keys
ssh-keygen -t ed25519 -N '' -C 'bc250-gateway' -f state/keys/id_ed25519
chmod 700 state/keys
chmod 600 state/keys/id_ed25519
ssh-copy-id -i state/keys/id_ed25519.pub "$BC250_USER@$BC250_IP"
ssh -i state/keys/id_ed25519 -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
  "$BC250_USER@$BC250_IP" 'echo key-ok'
# Only now hand the state directory to the container's UID.
sudo chown -R 1000:1000 state
```

If `ssh-copy-id` asks for a password, hand off to the user; the agent must not type
it. The container runs as UID 1000, which is why `state/` must be owned by 1000.

Allow the gateway to power the board off without a password. This is one narrow
command, not general sudo:

```bash
ssh "$BC250_USER@$BC250_IP" 'echo "$(id -un) ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff" | sudo tee /etc/sudoers.d/90-bc250-poweroff >/dev/null && sudo chmod 0440 /etc/sudoers.d/90-bc250-poweroff && sudo visudo -cf /etc/sudoers.d/90-bc250-poweroff'
ssh -i state/keys/id_ed25519 "$BC250_USER@$BC250_IP" \
  'sudo -n -l /usr/bin/systemctl poweroff >/dev/null && echo sudoers-ok'
```

### 6.2 Write `config.toml`

Replace every `REPLACE_*` value and the off-peak window with the user's answers.
This file is not a secret store: the plug credentials live in `.env` below.

```toml
[gateway]
listen = "0.0.0.0"
port = 8100
api_key = ""

[queue]
# One request at a time on a 16 GiB board; the queue is strict high > low.
backend_slots = 1
low_slots = 1
park_timeout = 120.0
low_can_wake = true
low_models = []
# Off-peak window in the GATEWAY's local time. Midnight wrap is allowed.
# REPLACE with the answer to Q4c, or [] for "always open".
low_allowed_hours = ["22:00-06:00"]
# An already-awake board is the cheapest time for background work.
low_allow_when_awake = true

[backend]
base_url = "http://REPLACE_BC250_IP:8080"
health_path = "/health"
health_timeout = 3.0
# Cold start is about 50 s of firmware and userspace, plus model load.
wake_timeout = 180.0
poll_interval = 2.0
models_cache = "/var/lib/bc250-gateway/models.json"
monitor_interval = 15.0

[wake]
# Home Assistant webhook through the bundled bc250-plug (credentials in .env).
# For any other plug, mount a script and point this array at it instead.
command = ["/usr/local/bin/bc250-plug", "on"]
timeout = 60.0
cycle_after_failures = 2

[shutdown]
enabled = true
# REPLACE with the idle timeout in seconds (Q4d; default 30 min = 1800).
idle_timeout = 1800.0
# Shut down sooner when only background work woke the board.
low_idle_timeout = 900.0
night_idle_timeout = 0.0
min_uptime = 300.0
pre_sleep_command = ["ssh", "-i", "/var/lib/bc250-gateway/keys/id_ed25519", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=10", "REPLACE_BAZZITE_USER@REPLACE_BC250_IP", "test ! -e /var/lib/bc250/keep-awake"]
pre_sleep_timeout = 20.0
poweroff_command = ["ssh", "-i", "/var/lib/bc250-gateway/keys/id_ed25519", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=10", "REPLACE_BAZZITE_USER@REPLACE_BC250_IP", "sudo -n systemctl poweroff"]
plug_off_command = ["/usr/local/bin/bc250-plug", "off"]
down_timeout = 120.0
# The OS must be down and flushed before the 12 V is cut.
plug_off_grace = 90.0
cycle_delay = 8.0

[keepawake]
flag_file = "/var/lib/bc250-gateway/keep-awake"
```

Notes the agent must not skip:

- `pre_sleep_command` succeeds when the board is **not** in use. It vetoes sleep while
  `/var/lib/bc250/keep-awake` exists. Append your own check (a game, a desktop
  session) if you need one; it must exit non-zero when the board is in use.
- To prevent the shutdown during a long job, create `state/keep-awake` with the text
  `1` (or `POST /admin/keep-awake`), then remove it or set it back to `0`.
- Every command is an argv array run **without a shell**. Do not use pipes, `&&`, or
  `$VAR` inside these arrays; wrap them in a script if needed.
- `night_hours` + `night_idle_timeout` is a separate, optional shorter-idle window;
  leave it at `0` unless the user asks.

### 6.3 Create `.env` (plug credentials)

For Home Assistant webhooks, create two automations whose webhook triggers turn the
plug on and off, then fill in their IDs. The file must exist even when unused.

```bash
cat > .env <<'EOF'
HA_WEBHOOK_BASE=http://REPLACE_HOME_ASSISTANT_HOST:8123/api/webhook
HA_WEBHOOK_ON=REPLACE_WEBHOOK_ID_ON
HA_WEBHOOK_OFF=REPLACE_WEBHOOK_ID_OFF
EOF
chmod 600 .env
```

For a Home Assistant REST token instead, the bundled `bc250-plug` also accepts
`HA_BASE`, `HA_TOKEN`, and `HA_ENTITY` in `.env`. For any other plug, write a
small `plug.sh` that exits 0 for `on`/`off`, mount it read-only, and point
`[wake] command` and `[shutdown] plug_off_command` at it. Adapt it to the user's
plug; do not invent a vendor API.

Never echo `.env`.

If the plug is not Home Assistant, this is the whole interface it needs:

```bash
#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  on)  curl -fsS -X POST "REPLACE_PLUG_ON_URL" ;;
  off) curl -fsS -X POST "REPLACE_PLUG_OFF_URL" ;;
  *)   exit 2 ;;
esac
```

Save it as `plug.sh`, `chmod 0755 plug.sh`, mount it, and set both command arrays
to `["/usr/local/bin/plug.sh", "on"]` and `["/usr/local/bin/plug.sh", "off"]`.

### 6.4 Write `compose.yaml`

```yaml
services:
  bc250-gateway:
    build: .
    image: bc250-gateway:local
    restart: unless-stopped
    ports:
      - "8100:8100"
    env_file:
      - .env
    environment:
      BC250_GATEWAY_CONFIG: /etc/bc250-gateway/config.toml
      HOME: /var/lib/bc250-gateway
    volumes:
      - ./config.toml:/etc/bc250-gateway/config.toml:ro
      - ./state:/var/lib/bc250-gateway
```

Keep the SSH key, secrets, and local config out of the Docker build context:

```bash
cat > .dockerignore <<'EOF'
state/
.env
config.toml
compose.yaml
plug.sh
.git/
EOF
```

If using a custom plug script, add
`- ./plug.sh:/usr/local/bin/plug.sh:ro` under `volumes` and `chmod 0755 plug.sh`.

### 6.5 Start and verify

```bash
docker compose up -d --build
docker compose logs --tail=50

GW="http://127.0.0.1:8100"
curl -fsS "$GW/health"
echo
curl -fsS "$GW/admin/status" | python3 -m json.tool
```

`/health` returns `{"status":"ok","backend":"ready"|"asleep"}`.
`/admin/status` shows `state`, `wakes`, `sleeps`, `wake_failures`,
`idle_timeout_s`, `effective_idle_timeout_s`, `queue`, and the off-peak decision.

Warm the model cache once, then exercise the OpenAI surface through the gateway:

```bash
curl -fsS -X POST "$GW/admin/wake"
curl -fsS "$GW/v1/models" \
  | python3 -c 'import json,sys; print("\n".join(m["id"] for m in json.load(sys.stdin)["data"]))'

curl -fsS --max-time 300 "$GW/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  -d '{"model":"Qwen3.5-4B-Q6_K","messages":[{"role":"user","content":"Reply with the single word OK."}],"max_tokens":32,"stream":false}' \
  | python3 -m json.tool

curl -fsS --max-time 300 "$GW/v1/embeddings" \
  -H 'Content-Type: application/json' \
  -d '{"model":"bge-m3-q8_0","input":["hello"]}' \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(len(d["data"]), "vector(s)")'
```

Off-peak and priority checks:

```bash
curl -fsS "$GW/admin/status" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("off_peak:", d["off_peak"], d["off_peak_source"], "idle:", d["effective_idle_timeout_s"])'

# Force the decision for a test, then return to the schedule.
curl -fsS -X POST "$GW/admin/off-peak" -H 'Content-Type: application/json' -d '{"active":false}'
curl -fsS -X POST "$GW/admin/off-peak" -H 'Content-Type: application/json' -d '{"active":null}'

# A background client asks for low priority. While the board is awake this is
# accepted (low_allow_when_awake); it is deferred only when it would have to wake
# the board outside the off-peak window.
curl -sS -o /dev/null -w '%{http_code}\n' "$GW/v1/chat/completions" \
  -H 'Content-Type: application/json' -H 'X-BC250-Priority: low' \
  -d '{"model":"Qwen3.5-4B-Q6_K","messages":[{"role":"user","content":"hi"}],"max_tokens":8}'
```

Expected: `200` when the board is awake (the default opportunistic behaviour);
`503` with `Retry-After` when the request would require a wake outside the window.
The 503 is the off-peak gate, not a failure.

Power-cycle test (only with the user's agreement, it really powers the board off):

```bash
curl -fsS -X POST "$GW/admin/sleep"
sleep 10
curl -fsS "$GW/health"
curl -fsS -X POST "$GW/admin/wake"
curl -fsS "$GW/admin/status" | python3 -c 'import json,sys; print(json.load(sys.stdin)["state"])'
```

### 6.6 Wire Ansible to the gateway

Once the gateway works, **replace** the existing `bc250_keep_awake: false` line in
`group_vars/bc250.yml` with these three lines (do not append a second
`bc250_keep_awake` key). All three are required: the playbook reads
`bc250_gateway_url` and `bc250_wake_timeout` without defaults.

```yaml
bc250_keep_awake: true
bc250_gateway_url: "http://REPLACE_GATEWAY_HOST:8100"
bc250_wake_timeout: 240
```

If the gateway runs on the same machine as Ansible, use `http://127.0.0.1:8100`.
Re-run the playbook from Step 4.6: it now wakes the board if needed and holds it awake
for the whole run, then releases it.

**Authentication caveat.** The playbook's `/admin/*` calls do not send an API key. If
the gateway uses `[[gateway.clients]]` keys, those calls return `401`. In that case
leave `bc250_keep_awake: false` and keep the board awake with
`POST /admin/keep-awake` (using the high-priority key) before a long run. The default
Docker setup above has no keys, so this does not apply.

### 6.7 Kubernetes alternative

Use `deploy/kubernetes.yaml` as the starting point. Keep exactly **one replica**
(two gateways would each decide to power the board off), put `config.toml` in the
ConfigMap, and the SSH key + plug credentials in a Secret. Build and push the image,
replace `ghcr.io/YOUR_ORG/bc250-gateway:0.1.2` with your registry reference, then
`kubectl apply -f deploy/kubernetes.yaml`. The ConfigMap in the manifest uses
placeholder addresses; update it to the user's answers.

---

## 7. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `bc250_gateway_url is undefined` | `bc250_keep_awake` defaults to true in the playbook. Set it to `false` without a gateway, or provide both `bc250_gateway_url` and `bc250_wake_timeout`. |
| `bc250_wake_timeout is undefined` | Same: it has no role default. Set `240` when using the gateway. |
| Preflight: "ne ressemble pas ... BC-250 attendue" | Wrong host, not Bazzite, vCPU count outside 12/16, or a forbidden kernel (`6.15.0`-`6.15.6`, `6.17.8`-`6.17.10`). Change the kernel or the host; do not edit the role. |
| Preflight: disk refusal | `/var` has less than catalog total + 40 GiB. Free space, or use a subset (`bc250_models_enabled`) / `--skip-tags models`. |
| `vulkaninfo ... RADV` missing | `sudo rpm-ostree install vulkan-tools`, reboot, re-check. Without RADV there is no inference backend. |
| `git` missing on the board | `sudo rpm-ostree install git`, reboot, re-check. |
| A sudo password prompt hangs the agent | Stop. The user runs the playbook with `--ask-become-pass` in their terminal. |
| `Port 8080 already occupied` | Another server is listening. Find it with `ss -ltnp`, stop it, or change `bc250_llama_port`. |
| Chat returns `401` | `bc250_api_key_enabled` is on. Either send `Authorization: Bearer <key>` (`sudo cat /etc/bc250/llama-api-key`) or set it back to false. |
| Chat returns `500` on every generation | The service must be a **user** unit. Do not convert it to a system unit: SELinux `init_t` breaks the router's internal connections. Re-run the playbook and check `systemctl --user` for the `bc250-llm` account. |
| Empty `content` from a reasoning model | Raise `max_tokens`, or send `chat_template_kwargs.enable_thinking=false` / `reasoning_effort="disabled"`. |
| No model loads, `/v1/models` is empty | With a subset (`bc250_models_enabled`) or `--skip-tags models`, the selected file is not installed. Download it or pick an installed model. |
| Gateway `/v1/models` returns 503 when asleep | The disk cache is empty until the first wake. `POST /admin/wake` once. |
| Gateway wakes nothing | Check `.env` webhook IDs, the plug's own app, and the board's DHCP reservation. `wake_failures` in `/admin/status` counts consecutive failures. |
| Ansible stops at the gateway call | The gateway is not reachable from the Ansible host, or its `/admin/*` routes require a key. Start it first, check the URL, or keep `bc250_keep_awake: false`. |
| Gateway sleeps the board during a job | Create `state/keep-awake` with `1`, or call `POST /admin/keep-awake`. |
| LAN clients cannot reach 8080/8100 | Check the host firewall. On the board: `sudo firewall-cmd --add-port=8080/tcp --permanent && sudo firewall-cmd --reload` only if `firewall-cmd --state` says it is running. On the gateway host, publish/open 8100. |

---

## 8. Definition of done

Report these back to the user, with the values you actually observed:

- Board address, login, and UID.
- Catalog choice and disk consumed.
- `/v1/models` returns the expected model IDs.
- `/v1/chat/completions` returns non-empty text; `/v1/embeddings` returns vectors.
- The second playbook run after the reboot completed with no failures.
- If installed: gateway URL, `/admin/status` state, off-peak window, idle timeout,
  and a successful wake -> sleep -> wake cycle.
- The reminder to reserve the board's DHCP lease.
- How to operate it: `docker compose up -d` / `down` / `logs` for the gateway, and
  `ansible-playbook -i inventory.yml playbooks/bc250-setup.yml` for later changes.

Do not claim success from a command that merely returned 0. Every claim above must
come from a fresh response body or status field.
