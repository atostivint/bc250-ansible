echo ---ANCHORS---
for b in -1 -2 -5 0; do echo "== boot $b head"; journalctl -b $b -o short-iso-precise --no-pager 2>&1 | head -n 1; echo "== boot $b tail"; journalctl -b $b -o short-iso-precise --no-pager 2>&1 | tail -n 1; done
echo ---BOOT0_BOOT_ID---
cat /proc/sys/kernel/random/boot_id
cat /sys/class/rtc/rtc0/since_epoch
echo ---BOOT0_ANALYZE_JSON---
systemd-analyze time 2>&1
systemd-analyze plot --table --no-pager 2>&1 | head -n 25
echo ---PLOT_FETCH_SIZE---
ls -la /tmp/sdplot-boot0.svg
echo ---CHRONY---
systemctl is-active chronyd systemd-timesyncd 2>&1
chronyc tracking 2>&1 | head -n 12
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | grep -iE 'chrony|timesync|time has been changed|system clock' | head -n 10
echo ---USER_LLAMASWAP_UNIT---
sudo -n -u bc250-llm env XDG_RUNTIME_DIR=/run/user/1002 systemctl --user cat llama-swap.service 2>&1 | head -n 40
sudo -n -u bc250-llm env XDG_RUNTIME_DIR=/run/user/1002 systemctl --user show llama-swap.service -p ActiveEnterTimestamp -p ExecMainStartTimestamp -p FragmentPath -p WorkingDirectory -p Environment 2>&1 | head -n 20
echo ---USER_UNITS_ENABLED---
ls -la /home/bc250-llm/.config/systemd/user/ 2>&1
ls -la /var/lib/bc250/ 2>&1
ls -la /var/lib/bc250/audio/ 2>&1 | head -n 30
echo ---JOURNAL_CUR_LLAMASWAP_ALL---
journalctl -b 0 -o short-monotonic --no-pager _SYSTEMD_USER_UNIT=llama-swap.service 2>&1 | head -n 60
echo ---JOURNAL_CHILD---
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | grep -iE 'ggml|radv|vulkan|llama-server|load_tensors|loading model|llama_model|MESA|shader|fossilize' | head -n 40
