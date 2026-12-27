echo ---CONTEXT_QWEN_LOAD---
journalctl -o short-iso-precise --no-pager --since '2026-12-27 01:39:45' --until '2026-12-27 01:40:25' 2>&1 | grep -iE 'llama|qwen|ggml|vulkan|slot|model' | head -n 30
echo ---CONTEXT_MUSE_LOAD---
journalctl -o short-iso-precise --no-pager --since '2026-12-27 01:40:25' --until '2026-12-27 01:41:30' 2>&1 | grep -iE 'llama|muse|ggml|vulkan|slot|model' | head -n 30
echo ---BENCH_LOGS_LIST---
ls -la /var/tmp/bench-v4-368/logs 2>&1 | head -n 20
echo ---BENCH_LOGS_GREP---
grep -rhoiE '(load time|llama_model_loader: loaded|took [0-9.]+ (ms|s)|startup|GGUF|shader)' /var/tmp/bench-v4-368/logs 2>/dev/null | head -n 15
echo ---BENCH_ONE_HEAD---
for f in /var/tmp/bench-v4-368/logs/*qwen*.log; do [ -e "$f" ] && { echo "== $f"; head -n 12 "$f" | cut -c1-220; break; }; done
echo ---ANY_LOAD_LOGS---
ls -lat /var/tmp 2>/dev/null | head -n 15
echo ---LLAMASWAP_YAML_LOGGING---
grep -nE 'log|ToStdout|macros|healthCheckTimeout' /var/lib/bc250/audio/llama-swap.yaml | head -n 15
echo ---JOURNAL_CHILD_ALL_BOOTS---
journalctl -o short-monotonic --no-pager 2>&1 | grep -E 'llama-server\[' | head -n 8
echo ---JOURNAL_UNIT_BY_PID---
journalctl -b -10 -o short-monotonic --no-pager _PID=2328 2>&1 | head -n 3
echo ---CURRENT_LOGS_AFTER_SWAP---
journalctl -b 0 -o short-iso-precise --no-pager --since '2026-12-27 09:35:45' 2>&1 | grep -iE 'llama-swap\[' | head -n 20
