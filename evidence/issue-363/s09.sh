echo ---LLAMASWAP_YAML_HEAD---
head -n 60 /var/lib/bc250/audio/llama-swap.yaml
echo ---LLAMASWAP_LOGS---
ls -la /var/lib/bc250/audio/ | grep -iE 'log|out' | head -n 20
find /var/lib/bc250 -maxdepth 3 -name '*.log' -printf '%TY-%Tm-%Td %TH:%TM %s %p\n' 2>/dev/null | sort | tail -n 20
echo ---USER_STATE_DIR---
sudo -n ls -la /var/lib/bc250/audio/../ 2>&1 | head -n 5
sudo -n sh -c 'ls -la /home/bc250-llm/.cache 2>&1 | head -n 20; ls -la /home/bc250-llm/.local/share 2>&1 | head; ls -la /home/bc250-llm/.config/systemd/user 2>&1 | head -n 20'
echo ---USER_SHOW_ENV---
sudo -n -u bc250-llm env XDG_RUNTIME_DIR=/run/user/1002 systemctl --user show llama-swap.service -p EnvironmentFiles -p LogsDirectory -p StandardOutput -p StandardError -p ExecStart 2>&1
echo ---JOURNAL_SINCE_BOOT0---
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | grep -iE 'llama-swap|llama-server|ggml|radv|vulkan|shader|load_tensors|model loaded|MESA' | grep -v 'pcscd' | grep -v 'Listening' | head -n 50
echo ---BOOT-4-LLAMASWAP---
journalctl -b -4 -o short-monotonic --no-pager _SYSTEMD_USER_UNIT=llama-swap.service 2>&1 | head -n 25
echo ---ALLBOOTS_LLAMA_MODEL_LOGS---
journalctl -o short-monotonic --no-pager 2>&1 | grep -iE 'llama-swap\[' | grep -iE 'starting|started|stopping|stopped|load|model|swap|exit|killed|OOM' | tail -n 40
echo ---RTC_BOOT-1---
journalctl -b -1 -k --no-pager 2>&1 | grep -iE 'rtc_cmos|setting system clock|clocksource' | head -n 8
echo ---RTC_BOOT-11---
journalctl -b -11 -k --no-pager 2>&1 | grep -iE 'rtc_cmos|setting system clock' | head -n 4
echo ---RTC_BOOT-7---
journalctl -b -7 -k --no-pager 2>&1 | grep -iE 'rtc_cmos|setting system clock' | head -n 4
echo ---DETECTED_VRAM---
for b in -11 -10 -9 -8 -7 -6 -5 -4 -3 -2 -1 0; do printf "boot %s: " $b; journalctl -b $b -k --no-pager 2>&1 | grep -m1 -o 'Detected VRAM RAM=[0-9]*M'; done
