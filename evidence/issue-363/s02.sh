echo ---GRUB---
cat /etc/default/grub
ls -la /etc/default/grub.d 2>&1
echo ---LOADER---
cat /boot/loader/loader.conf 2>&1
ls /boot/loader/entries 2>&1
echo ---WAITONLINE---
systemctl is-enabled NetworkManager-wait-online.service 2>&1
systemctl status NetworkManager-wait-online.service --no-pager -l 2>&1 | head -n 12
echo ---PLYMOUTH---
systemctl is-enabled plymouth-start.service plymouth-quit.service plymouth-quit-wait.service 2>&1
echo ---NM---
systemctl is-enabled NetworkManager.service 2>&1
echo ---UMA---
systemctl cat bc250-uma-converge.service 2>&1
echo ---UMASTAT---
systemctl status bc250-uma-converge.service --no-pager -l 2>&1 | head -n 15
echo ---PROCS---
ps -eo pid,user,etimes,cmd | grep -E 'llama-swap|llama-server' | grep -v grep | head -n 5
echo ---BOOTS---
journalctl --list-boots --no-pager | tail -n 12
