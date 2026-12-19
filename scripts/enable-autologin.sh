#!/usr/bin/env bash
set -euo pipefail

groupadd -r autologin 2>/dev/null || true
usermod -aG autologin pedro
mkdir -p /etc/lightdm/lightdm.conf.d
cat << 'EOF' > /etc/lightdm/lightdm.conf.d/50-autologin.conf
[Seat:*]
autologin-user=pedro
autologin-user-timeout=0
EOF
echo "Autologin ativado para pedro!"
