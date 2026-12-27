echo ---BOOT0_PROC_TAGS---
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | grep -E 'llama' | grep -vE 'llama-swap\[' | cut -c1-160 | head -n 20
echo ---BOOT0_CHILD_FIRST---
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | grep -E 'llama-server\[|srv  |llama_model_loader|load_tensors|ggml_vulkan' | grep -v 'llama-swap\[' | cut -c1-200 | head -n 50
echo ---BOOT0_CHILD_COUNT---
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | grep -cE 'llama-server\['
echo ---BOOT-8_MODEL_LOADS---
journalctl -b -8 -o short-monotonic --no-pager 2>&1 | grep -E 'llama-swap\[|llama-server\[' | grep -iE 'Health check passed|model loaded|load_tensors|llama_model_loader: loaded|listening' | cut -c1-170 | head -n 30
echo ---BOOT-10_LOADS_AROUND_QWEN---
journalctl -b -10 -o short-monotonic --no-pager 2>&1 | grep -E 'llama-server\[' | grep -iE 'model loaded|llama_model_loader: loaded|load_tensors|offload' | cut -c1-160 | tail -n 30
echo ---BOOT-10_HEALTH---
journalctl -b -10 -o short-monotonic --no-pager _SYSTEMD_USER_UNIT=llama-swap.service 2>&1 | grep -E 'Health check passed|listening' | cut -c1-150 | head -n 15
echo ---ALLBOOT_BOUNDS---
for b in -10 -8 -6 -4 -2 0; do printf "boot %s: " $b; journalctl -b $b -o short-monotonic --no-pager _SYSTEMD_USER_UNIT=llama-swap.service 2>&1 | grep -E 'listening|Health check passed' | head -n 2 | tr '\n' ' ' | cut -c1-220; echo; done
