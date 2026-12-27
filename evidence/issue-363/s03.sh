echo ---NETWORK---
ip -br link 2>&1
ip -br addr 2>&1
echo ---NICS---
ls /sys/class/net
for n in /sys/class/net/*; do echo "== $n"; readlink -f $n/device 2>&1; cat $n/address; cat $n/operstate; done
echo ---WOL---
for n in /sys/class/net/*; do if [ -e $n/device ]; then echo "== $(basename $n)"; for f in wol wol_arp wakeup; do [ -e $n/device/$f ] && echo "$f=$(cat $n/device/$f)"; done; fi; done
echo ---LSPCI_NET---
lspci -nnk 2>&1 | grep -iA4 -E 'ethernet|network' | head -n 30
echo ---ETHTTEOL---
for n in $(ls /sys/class/net | grep -v lo); do echo "== $n"; sudo -n ethtool $n 2>&1 | grep -iE 'Supports Wake-on|Wake-on|Speed|Duplex|Link detected'; done
echo ---POWERWAKE---
cat /proc/acpi/wakeup 2>&1 | head -n 40
echo ---S5---
cat /sys/power/state 2>&1
echo ---RTCPOWER---
for f in /sys/class/rtc/rtc0/since_epoch /sys/class/rtc/rtc0/date /sys/class/rtc/rtc0/time /sys/class/rtc/rtc0/power/wakealarm /sys/class/rtc/rtc0/device/power/wakeup; do echo "$f=$(cat $f 2>&1)"; done
echo ---MISC---
timedatectl 2>&1 | head -n 8
hostnamectl 2>&1 | head -n 4
