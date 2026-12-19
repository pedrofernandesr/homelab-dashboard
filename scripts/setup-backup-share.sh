#!/usr/bin/env bash
set -euo pipefail

echo ">>> Instalando Samba e ntfs-3g..."
apt-get update -qq
apt-get install -y samba ntfs-3g

echo ">>> Configurando montagem automatica de /dev/sda2 em /mnt/backup..."
mkdir -p /mnt/backup
umount /dev/sda2 2>/dev/null || true
UUID="$(blkid -s UUID -o value /dev/sda2 || true)"
if [ -n "$UUID" ] && ! grep -q "$UUID" /etc/fstab; then
  echo "UUID=$UUID /mnt/backup ntfs-3g defaults,nofail,uid=pedro,gid=pedro,umask=022 0 0" >> /etc/fstab
fi
mount -a || mount /dev/sda2 /mnt/backup

echo ">>> Configurando compartilhamento Samba HD500-PEDRO..."
if ! grep -q "\[HD500-PEDRO\]" /etc/samba/smb.conf; then
  cat << 'EOF' >> /etc/samba/smb.conf

[HD500-PEDRO]
   path = /mnt/backup
   valid users = pedro
   read only = no
   browsable = yes
   create mask = 0644
   directory mask = 0755
EOF
fi

echo ""
echo ">>> Defina a senha do Samba para acessar \\\\SEU_IP\\HD500-PEDRO pelo Windows:"
smbpasswd -a pedro
systemctl enable --now smbd nmbd

echo ">>> Configurando Tailscale Funnel para os 3 sistemas..."
tailscale set --operator=pedro
tailscale funnel --bg --https=443 3000
tailscale funnel --bg --https=8443 3001
tailscale funnel --bg --https=10000 3002

systemctl restart homelab-dashboard.service
echo ""
echo ">>> URLs publicas ativas:"
tailscale funnel status
echo "Pronto! HD500-PEDRO compartilhado e links publicos configurados."
