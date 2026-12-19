#!/usr/bin/env bash
set -e

echo ">>> Criando servico systemd do Home Lab Dashboard..."
cat << 'EOF' > /etc/systemd/system/homelab-dashboard.service
[Unit]
Description=Home Lab Dashboard (pedro-linux)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pedro
WorkingDirectory=/home/pedro/homelab-dashboard
ExecStart=/usr/bin/python3 /home/pedro/homelab-dashboard/server.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
pkill -f "/home/pedro/homelab-dashboard/server.py" || true
systemctl enable --now homelab-dashboard.service

echo ">>> Instalando Tailscale..."
curl -fsSL https://tailscale.com/install.sh | sh
systemctl enable --now tailscaled

echo ""
echo ">>> Agora faca login no Tailscale abrindo o link abaixo no navegador:"
tailscale up
