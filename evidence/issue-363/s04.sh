echo ---JOURNAL_BOOT_UMA---
journalctl -b -o short-monotonic --no-pager -u bc250-uma-converge.service 2>&1 | head -n 40
echo ---JOURNAL_BOOT_ALL_UMA---
journalctl -o short-monotonic --no-pager _SYSTEMD_UNIT=bc250-uma-converge.service 2>&1 | tail -n 60
echo ---JOURNAL_CUR_UMA_GREP---
journalctl -b -o short-monotonic --no-pager 2>&1 | grep -iE 'uma-converge|VRAM RAM|UMA_SIZE|Detected VRAM' | head -n 20
echo ---BOOT_CMDLINE---
cat /proc/cmdline
echo ---FIRMWARE---
journalctl -b -o short-monotonic --no-pager -k 2>&1 | head -n 25
echo ---INITRD---
journalctl -b -o short-monotonic --no-pager -k 2>&1 | grep -iE 'Run /init|initrd|systemd\[1\]: (Starting|Reached|Switching)' | head -n 15
echo ---SHUTDOWN---
journalctl -o short-monotonic --no-pager -u systemd-shutdown.service 2>&1 | tail -n 30
