# Home Lab Dashboard

Painel leve em Python (stdlib pura + SQLite) e HTML/JS para monitorar e controlar um servidor doméstico Linux (Docker Compose, sensores Intel RAPL, S.M.A.R.T., Wi-Fi, controle/log de tela e bot interativo no Telegram).

## Recursos
- **Tela 1 — Sistemas & Serviços:** Ligar/Desligar/Logs de projetos Docker Compose, status de containers, serviços systemd, processos, rede/Tailscale e configuração de alertas no Telegram.
- **Tela 2 — Hardware & Sensores:** CPU %, frequência por núcleo (GHz), consumo real em Watts via Intel RAPL (`package`, `core`, `uncore`, `dram`), temperatura, histórico SVG (1h/24h em SQLite), atividade de disco + saúde S.M.A.R.T., sinal Wi-Fi + tráfego, controle de brilho e histórico de tela acesa/apagada.
- **Bot Telegram:** Alertas automáticos (boot, temperatura >= 75 °C, disco >= 85%, queda de container) e comandos remotos restritos ao `chat_id` configurado.

## Configuração
1. Copie `projects.example.json` para `projects.json` e preencha seus projetos Docker Compose.
2. Execute `python3 server.py` (porta padrão `8080`, configurável via `HOMELAB_PORT`).
3. Configure os alertas do Telegram diretamente pela interface web (salvo localmente em `telegram.json`, ignorado no Git).
