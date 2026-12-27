echo ---ANALYZE_PER_BOOT---
for b in 0 -1 -2 -3 -4 -5 -6 -7 -8 -9 -10 -11; do echo "== boot $b"; systemd-analyze --boot=$b time 2>&1 | head -n 2; done
echo ---ANALYZE_BLAME_BOOT-1---
systemd-analyze --boot=-1 blame --no-pager 2>&1 | head -n 30
echo ---ANALYZE_CRIT_BOOT-1---
systemd-analyze --boot=-1 critical-chain --no-pager 2>&1 | head -n 30
echo ---ANALYZE_BLAME_BOOT-9---
systemd-analyze --boot=-9 blame --no-pager 2>&1 | head -n 15
echo ---ANALYZE_BLAME_BOOT-7---
systemd-analyze --boot=-7 blame --no-pager 2>&1 | head -n 15
echo ---ENTRIES---
for f in /boot/loader/entries/*.conf; do echo "== $f"; cat "$f"; done
echo ---LOADER_CONF---
sudo -n sh -c 'for f in /boot/loader/loader.conf /boot/efi/loader/loader.conf /boot/grub2/grubenv; do echo "== $f"; ls -la "$f" 2>&1; head -n 20 "$f" 2>&1; done'
echo ---GRUB_CFG_HEAD---
sudo -n sh -c 'ls -la /boot/grub2/ 2>&1; echo ---; grep -nE "set timeout|set default|timeout_style|load_env|menu_auto_hide|GRUB_TIMEOUT|Searching for" /boot/grub2/grub.cfg /boot/efi/EFI/fedora/grub.cfg 2>&1 | head -n 40'
echo ---GRUB_DEFAULT_ETC---
sudo -n sh -c 'ls -la /etc/default/grub /etc/grub.d 2>&1; ls -la /etc/default/ 2>&1 | head -n 30; cat /etc/kernel/cmdline 2>&1; cat /etc/sysconfig/grub 2>&1'
echo ---BOOTCTL---
sudo -n bootctl status 2>&1 | head -n 45
echo ---EFI_LS---
sudo -n ls -la /boot/efi/EFI/ /boot/efi/EFI/fedora/ 2>&1 | head -n 40
