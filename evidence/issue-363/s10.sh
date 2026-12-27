echo ---BOOT_ANCHORS---
for b in -11 -10 -9 -8 -7 -6 -5 -4 -3 -2 -1 0; do
  first=$(journalctl -b $b -o short-iso-precise --no-pager 2>/dev/null | head -n 1 | cut -c1-29)
  last=$(journalctl -b $b -o short-iso-precise --no-pager 2>/dev/null | tail -n 1 | cut -c1-29)
  firstm=$(journalctl -b $b -o short-monotonic --no-pager 2>/dev/null | head -n 1 | sed -E 's/^\[ *([0-9.]+)\].*/\1/')
  lastm=$(journalctl -b $b -o short-monotonic --no-pager 2>/dev/null | tail -n 1 | sed -E 's/^\[ *([0-9.]+)\].*/\1/')
  uma=$(journalctl -b $b -o short-monotonic --no-pager _SYSTEMD_UNIT=bc250-uma-converge.service 2>/dev/null | grep -m1 'bc250-uma-converge\[' | sed -E 's/^\[ *([0-9.]+)\].*uma-converge: //' | cut -c1-70)
  printf "boot %s | first=%s firstm=%s | last=%s lastm=%s | uma=%s\n" "$b" "$first" "$firstm" "$last" "$lastm" "$uma"
done
echo ---PLOT_TABLE_KEY_UNITS---
systemd-analyze plot --table --no-pager 2>/dev/null | grep -E '^(NAME|initrd|local-fs|systemd-remount|sysinit|basic|network|NetworkManager|greenboot|multi-user|graphical|user@|user-runtime|llama|bc250|accounts|display-manager|systemd-user-sessions|gdm|tailscaled|sshd|chronyd|firewalld|cups|bluetooth|ModemManager|systemd-udev-settle|plymouth|systemd-timesyncd)' | head -n 70
echo ---NM_TIMELINE---
journalctl -b 0 -o short-monotonic --no-pager -u NetworkManager.service 2>&1 | grep -iE 'state change|connected|dhcp|carrier|device \(enp4s0\)|startup complete|NetworkManager is online|manager: NetworkManager state' | head -n 25
echo ---NM_ONLINE_VERBOSE---
journalctl -b 0 -o short-monotonic --no-pager -u NetworkManager-wait-online.service 2>&1 | head -n 10
echo ---GREENBOOT---
systemctl cat greenboot-healthcheck.service 2>&1 | head -n 45
journalctl -b 0 -o short-monotonic --no-pager -u greenboot-healthcheck.service 2>&1 | head -n 20
echo ---USER1002---
loginctl show-user bc250-llm -p Linger -p State -p Sessions -p Display 2>&1
journalctl -b 0 -o short-monotonic --no-pager -u user@1002.service 2>&1 | head -n 20
systemd-analyze plot --table --no-pager 2>/dev/null | grep -E 'user@1002|user-runtime-dir@1002|llama-swap|multi-user.target|network-online.target|NetworkManager-wait-online|greenboot-healthcheck|local-fs.target|systemd-remount-fs|basic.target|sysinit.target' | head -n 30
echo ---LLAMASWAP_RAW_CUR---
journalctl -b 0 -o short-monotonic --no-pager 2>&1 | grep -E 'llama-swap\[|llama-server\[' | grep -v 'sudo\[' | head -n 40
echo ---LLAMA_CHILD_LOGS---
journalctl -o short-monotonic --no-pager 2>&1 | grep -iE 'ggml_vulkan|load_tensors|llama_model_loader|radv|shader|MESA_SHADER|fossilize|offload' | head -n 30
