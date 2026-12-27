echo ---USER_UNITS---
ls -la /home 2>&1
getent passwd 1002
ls -la /home/*/.config/systemd/user 2>&1 | head -n 40
echo ---LLAMASWAP_UNIT---
for f in /home/*/.config/systemd/user/llama-swap.service /etc/systemd/user/llama-swap.service /usr/lib/systemd/user/llama-swap.service; do [ -e "$f" ] && { echo "== $f"; cat "$f"; ls -la "$f"; }; done
echo ---JOURNAL_USER_UNIT---
journalctl --no-pager -o short-monotonic -b _SYSTEMD_USER_UNIT=llama-swap.service 2>&1 | head -n 40
echo ---JOURNAL_USER_UNIT_ALL---
journalctl --no-pager -o short-monotonic _SYSTEMD_USER_UNIT=llama-swap.service 2>&1 | tail -n 60
echo ---JOURNAL_LLAMA---
journalctl --no-pager -o short-monotonic -b 2>&1 | grep -iE 'llama|ggml|vulkan|radv|shader|model load|loaded model|listening' | head -n 60
