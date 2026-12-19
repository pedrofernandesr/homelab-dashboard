#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo ">>> Criando servico systemd do Home Lab Dashboard em ${REPO_DIR}..."
cat << EOF > /etc/systemd/system/homelab-dashboard.service
[Unit]
Description=Home Lab Dashboard (pedro-linux)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pedro
WorkingDirectory=${REPO_DIR}
ExecStart=/usr/bin/python3 ${REPO_DIR}/server.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
pkill -f "${REPO_DIR}/server.py" || true
systemctl enable --now homelab-dashboard.service

echo ">>> Instalando Tailscale..."
curl -fsSL https://tailscale.com/install.sh | sh
systemctl enable --now tailscaled

echo ""
echo ">>> Agora faca login no Tailscale abrindo o link abaixo no navegador:"
tailscale up
