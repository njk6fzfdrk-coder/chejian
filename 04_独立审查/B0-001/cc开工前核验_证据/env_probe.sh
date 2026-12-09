#!/bin/sh
# 只读：系统版本、硬件虚拟化支持、容器工具是否存在；不读私人文件内容，不读凭据。
echo "time_utc $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "macos $(sw_vers -productVersion) build $(sw_vers -buildVersion)"
echo "arch $(uname -m)"
echo "cpu $(sysctl -n machdep.cpu.brand_string)"
echo "mem_gib $(( $(sysctl -n hw.memsize) / 1073741824 ))"
echo "hv_support $(sysctl -n kern.hv_support)"
df -g / | awk 'NR==2{print "disk_gib total " $2 " free " $4}'
for c in docker podman colima lima limactl nerdctl container orb orbctl finch qemu-system-aarch64 vagrant multipass kubectl; do
  p=$(command -v "$c" 2>/dev/null); echo "cmd $c ${p:-none}"
done
for a in Docker OrbStack "Podman Desktop" "Rancher Desktop" UTM Multipass "VMware Fusion" "Parallels Desktop"; do
  [ -e "/Applications/$a.app" ] && echo "app $a present" || echo "app $a none"
done
for s in /var/run/docker.sock "$HOME/.docker/run/docker.sock" "$HOME/.colima" "$HOME/.lima" "$HOME/.orbstack"; do
  [ -e "$s" ] && echo "path ${s#$HOME/}~ present" || echo "path $(echo "$s" | sed "s#^$HOME#~#") none"
done
for c in brew node npm gh git python3; do
  p=$(command -v "$c" 2>/dev/null)
  if [ -n "$p" ]; then
    case $c in
      brew) v=$(brew --version 2>/dev/null | head -1);;
      gh) v=$(gh --version 2>/dev/null | head -1);;
      *) v=$($c --version 2>/dev/null | head -1);;
    esac
    echo "tool $c $(echo "$p" | sed "s#^$HOME#~#") | $v"
  else
    echo "tool $c none"
  fi
done
