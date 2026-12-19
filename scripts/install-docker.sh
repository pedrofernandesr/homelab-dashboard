#!/usr/bin/env bash
set -euo pipefail

echo ">>> Instalando Docker e Docker Compose v2..."
apt-get update
apt-get install -y docker.io docker-compose-v2

echo ">>> Ativando servico Docker..."
systemctl enable --now docker

echo ">>> Adicionando usuario pedro ao grupo docker..."
usermod -aG docker pedro

echo ">>> Reiniciando painel Home Lab..."
systemctl restart homelab-dashboard.service

echo ""
docker --version
docker compose version
echo ">>> Pronto! Docker instalado e ativo."
