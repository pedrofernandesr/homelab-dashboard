#!/usr/bin/env bash
set -euo pipefail

echo ">>> Liberando leitura de todos os sensores Intel RAPL..."
cat << 'EOF' > /etc/tmpfiles.d/rapl-read.conf
z /sys/class/powercap/intel-rapl:0/energy_uj 0444 root root -
z /sys/class/powercap/intel-rapl:0:0/energy_uj 0444 root root -
z /sys/class/powercap/intel-rapl:0:1/energy_uj 0444 root root -
z /sys/class/powercap/intel-rapl:0:2/energy_uj 0444 root root -
EOF
systemd-tmpfiles --create /etc/tmpfiles.d/rapl-read.conf
chmod a+r /sys/class/powercap/intel-rapl:0/energy_uj /sys/class/powercap/intel-rapl:0:*/energy_uj 2>/dev/null || true

echo ">>> Liberando controle de brilho da tela para o usuario pedro..."
usermod -aG video pedro
cat << 'EOF' > /etc/udev/rules.d/90-backlight.rules
ACTION=="add", SUBSYSTEM=="backlight", RUN+="/bin/chgrp video /sys/class/backlight/%k/brightness", RUN+="/bin/chmod g+w /sys/class/backlight/%k/brightness"
EOF
chgrp video /sys/class/backlight/intel_backlight/brightness 2>/dev/null || true
chmod g+w /sys/class/backlight/intel_backlight/brightness 2>/dev/null || true

echo ">>> Instalando smartmontools para saude S.M.A.R.T. do HD..."
apt-get update -qq
apt-get install -y smartmontools

echo ">>> Configurando sudo sem senha apenas para smartctl..."
cat << 'EOF' > /etc/sudoers.d/pedro-smartctl
pedro ALL=(root) NOPASSWD: /usr/sbin/smartctl
EOF
chmod 0440 /etc/sudoers.d/pedro-smartctl

echo ">>> Reiniciando painel Home Lab..."
systemctl restart homelab-dashboard.service
echo "Pronto! Todos os sensores liberados."
