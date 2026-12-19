#!/usr/bin/env bash
set -euo pipefail

cat << 'EOF' > /etc/sudoers.d/pedro-power
pedro ALL=(root) NOPASSWD: /sbin/reboot, /sbin/poweroff
EOF
chmod 0440 /etc/sudoers.d/pedro-power
echo "Botoes Reiniciar e Desligar liberados no painel!"
