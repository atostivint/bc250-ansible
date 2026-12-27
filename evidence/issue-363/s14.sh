echo ---CUR_CHILD_2442---
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | grep -E 'llama-server\[2442\]' | grep -iE 'ggml_vulkan|load_tensors|llama_model_loader|model loaded|srv|offload|shader|compil|VRAM|graph|init:|warmup' | cut -c1-230 | head -n 70
echo ---CUR_CHILD_2442_FIRSTLAST---
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | grep -E 'llama-server\[2442\]' | head -n 2 | cut -c1-200
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | grep -E 'llama-server\[2442\]' | tail -n 3 | cut -c1-200
echo ---HEAVY_LOAD_LINES_ALL---
journalctl -o short-monotonic --no-pager 2>&1 | grep -E 'llama-server\[[0-9]+\]' | grep -iE 'load_tensors|llama_model_loader: loaded|model loaded|graph nodes|graph splits|offloaded|ggml_vulkan:.*(time|ms|MiB|buffer|device)|shader' | cut -c1-210 | tail -n 40
echo ---BOOT-10-LLAMA-CHILD---
journalctl -b -10 -o short-monotonic --no-pager 2>&1 | grep -E 'llama-server\[' | grep -iE 'load_tensors|llama_model_loader: loaded|model loaded|Health|Qwen|Muse|graph|offload|ggml_vulkan' | cut -c1-210 | head -n 40
