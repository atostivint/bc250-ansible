echo ---MODELS_LIST---
ls -la /var/lib/bc250/models/ | grep -iE '\.gguf$' | awk '{print $5, $9}' | sort -n | tail -n 25
echo ---TARGETS---
for pat in Qwen3.6-35B-A3B-UD-IQ2_XXS Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M GLM Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL Qwen3.5-4B-Q6_K; do ls -la /var/lib/bc250/models/ | grep -i "$pat" | grep -i '\.gguf$' | head -n 3; done
echo ---MOUNTS---
findmnt -no SOURCE,FSTYPE,OPTIONS,USED,AVAIL,TARGET /var /var/lib/bc250 /var/lib/bc250/models 2>&1
df -h / /var /var/lib/bc250 /var/lib/bc250/models 2>&1
echo ---BTRFS_USAGE---
sudo -n btrfs filesystem usage -T /var 2>&1 | head -n 30
sudo -n btrfs filesystem df /var 2>&1 | head -n 15
lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINTS 2>&1 | head -n 20
echo ---BTRFS_SUBVOL---
sudo -n btrfs subvolume list /var 2>&1 | head -n 20
echo ---SHRINK---
systemctl is-active btrfs-balance.timer btrfsmaintenance-refresh.service fstrim.timer discard 2>&1
echo ---FRAG_FILEFRAG---
for f in /var/lib/bc250/models/Qwen3.6-35B-A3B-UD-IQ2_XXS.gguf /var/lib/bc250/models/Muse-Glimmer-1.5-30B-12.4G-DMix-IQ3_M.gguf /var/lib/bc250/models/NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf /var/lib/bc250/models/Qwen3.5-4B-Q6_K.gguf; do echo "== $f"; ls -la "$f" 2>&1 | awk '{print $5, $6, $7, $8}'; sudo -n filefrag -v "$f" 2>&1 | awk 'NR<=4 || /extents found|extent:/{print} END{}' | head -n 8; sudo -n filefrag -v "$f" 2>&1 | tail -n 1; done
echo ---GLM_FILES---
ls -la /var/lib/bc250/models/ | grep -iE 'glm' | head -n 10
echo ---FILEFRAG_GLM---
for f in /var/lib/bc250/models/*GLM*.gguf /var/lib/bc250/models/*glm*.gguf; do [ -e "$f" ] || continue; echo "== $f"; ls -la "$f" | awk '{print $5, $6, $7, $8}'; sudo -n filefrag -v "$f" 2>&1 | tail -n 1; done
echo ---COMPRESS_PROP---
sudo -n btrfs property get -ts /var 2>&1; mount | grep -E ' /var | / ' | head -n 4
echo ---SHADER_CACHE---
sudo -n du -sh /home/bc250-llm/.cache/mesa_shader_cache /home/bc250-llm/.cache/radv_builtin_shaders 2>&1
sudo -n sh -c 'find /home/bc250-llm/.cache/mesa_shader_cache -type f | wc -l; find /home/bc250-llm/.cache/radv_builtin_shaders -type f | wc -l; ls -lat /home/bc250-llm/.cache/mesa_shader_cache | head -n 8; ls -lat /home/bc250-llm/.cache/radv_builtin_shaders | head -n 5'
echo ---ENV_FILE---
sudo -n sh -c 'sed -E "s/=.*/=<redacted>/" /etc/bc250/llama-server.env 2>&1 | head -n 30; echo ---; grep -E "MESA|RADV|VK_|MALLOC|SHADER" /etc/bc250/llama-server.env /etc/environment /etc/profile.d/* 2>/dev/null | head -n 20'
echo ---PROC_ENV---
sudo -n sh -c 'tr "\0" "\n" < /proc/2442/environ' 2>&1 | grep -iE 'MESA|RADV|VK_|SHADER|LD_LIBRARY|GGML' | head -n 15
echo ---SHADER_IN_JOURNAL---
journalctl -o short-monotonic --no-pager 2>&1 | grep -iE 'shader|fossilize|MESA_SHADER_CACHE' | grep -viE 'cardwired|steam\[|vulkan-shaders-gen|Generate vulkan|Building CXX|Linking' | tail -n 20
