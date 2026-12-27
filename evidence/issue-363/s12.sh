echo ---DATE---
date -u +%FT%TZ; uptime
echo ---SENSORS---
sensors 2>&1 | sed -n '1,120p'
echo ---HWMON---
for h in /sys/class/hwmon/hwmon*; do n=$(cat $h/name 2>/dev/null); echo "== $h $n"; done
echo ---AMDGPU_HWMON---
for h in /sys/class/hwmon/hwmon*; do n=$(cat $h/name 2>/dev/null); case "$n" in amdgpu|k10temp|nct6686) echo "== $n ($h)"; for f in temp1_input temp2_input in0_input in1_input power1_average power1_input freq1_input fan1_input pwm1; do [ -e $h/$f ] && echo "$f=$(cat $h/$f)"; done;; esac; done
echo ---SCLK---
for c in /sys/class/drm/card*/device/pp_dpm_sclk; do echo "== $c"; cat $c; done
cat /sys/class/drm/card*/device/pp_dpm_mclk 2>&1 | head -n 8
echo ---GOVERNOR_CONF---
cat /etc/cyan-skillfish-governor-smu/config.toml 2>&1 | head -n 80
systemctl status cyan-skillfish-governor-smu.service --no-pager -l 2>&1 | head -n 12
echo ---DBUS_GOV---
busctl list --no-pager 2>&1 | grep -iE 'skill|governor|cyan' | head -n 5
busctl tree --no-pager 2>&1 | grep -iE 'skill|governor|cyan' | head -n 8
echo ---THERMAL_STATE---
cat /run/bc250-thermal.state 2>&1
echo ---NIC_POWER---
for p in /sys/bus/pci/devices/0000:04:00.0/power/wakeup /sys/bus/pci/devices/0000:04:00.0/power/control /sys/bus/pci/devices/0000:04:00.0/power/runtime_status /sys/bus/pci/devices/0000:00:15.1/power/wakeup /sys/class/net/enp4s0/device/power/wakeup /sys/class/net/enp4s0/device/wakeup /sys/class/net/enp4s0/device/wol; do printf '%s=' "$p"; cat $p 2>&1 | head -n1; done
sudo -n ethtool -d enp4s0 2>/dev/null | head -n 1
echo ---R8169_INFO---
sudo -n ethtool -i enp4s0 2>&1 | head -n 8
sudo -n ethtool --show-eee enp4s0 2>&1 | head -n 4
echo ---DMESG_NIC_PM---
journalctl -b 0 -k --no-pager 2>&1 | grep -iE 'r8169|enp4s0|Wake-on|ACPI: PM|S5|PM: ' | head -n 15
echo ---PLUG_LOCAL---
which bc250-plug 2>&1
echo ---CACHE_MTIME_AFTER_BOOT---
sudo -n find /home/bc250-llm/.cache/mesa_shader_cache -newermt '2026-12-27 09:35:00' -type f 2>/dev/null | wc -l
sudo -n find /home/bc250-llm/.cache/radv_builtin_shaders -newermt '2026-12-27 09:35:00' -type f 2>/dev/null | wc -l
echo ---JOURNAL_LOAD_TIMES---
journalctl -o short-iso-precise --no-pager _SYSTEMD_USER_UNIT=llama-swap.service 2>&1 | grep -E 'Boot |Health check passed|listening' | tail -n 30
