echo ---VERSION---
systemd-analyze --version | head -n 2
systemd-analyze --help 2>&1 | grep -iE 'boot|json|plot' | head -n 20
echo ---PLOT---
systemd-analyze plot --no-pager > /tmp/sdplot-boot0.svg 2>/dev/null; ls -la /tmp/sdplot-boot0.svg; head -c 400 /tmp/sdplot-boot0.svg; echo
echo ---GRUBCFG---
sudo -n cat /boot/grub2/grub.cfg
echo ---BOOT-1-JOURNAL-HEAD---
journalctl -b -1 -o short-monotonic --no-pager 2>&1 | head -n 8
echo ---BOOT-1-JOURNAL-TAIL---
journalctl -b -1 -o short-monotonic --no-pager 2>&1 | tail -n 15
echo ---BOOT0-JOURNAL-HEAD---
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | head -n 8
echo ---BOOT0-TIME-SYNC---
journalctl -b 0 -o short-monotonic --no-pager -u systemd-timesyncd 2>&1 | head -n 12
echo ---BOOT-2-TAIL---
journalctl -b -2 -o short-monotonic --no-pager 2>&1 | tail -n 6
echo ---BOOT-2-HEAD---
journalctl -b -2 -o short-monotonic --no-pager 2>&1 | head -n 3
echo ---BOOT-4-TAIL---
journalctl -b -4 -o short-monotonic --no-pager 2>&1 | tail -n 4
echo ---BOOT-5-HEAD---
journalctl -b -5 -o short-monotonic --no-pager 2>&1 | head -n 3
echo ---BOOT-5-TAIL---
journalctl -b -5 -o short-monotonic --no-pager 2>&1 | tail -n 6
echo ---BOOT-6-HEAD---
journalctl -b -6 -o short-monotonic --no-pager 2>&1 | head -n 3
echo ---TIMESYNCD-GLOBAL---
journalctl -o short-monotonic --no-pager -u systemd-timesyncd 2>&1 | tail -n 25
echo ---UPTIME---
cat /proc/uptime
