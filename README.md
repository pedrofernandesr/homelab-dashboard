# Home Lab Dashboard

Painel de observabilidade e controle para servidor domestico Linux (Lenovo IdeaPad 320 / Linux Mint), construido exclusivamente com Python 3 stdlib, SQLite e frontend modular vanilla (HTML, CSS e ES Modules), sem dependencias externas em runtime, sem etapa de build e sem uso de CDN.

---

## Visao Geral

- **Backend leve (Python 3 stdlib + SQLite):** coleta isolada por sensor (CPU global e por nucleo, frequencias, dominios de energia Intel RAPL, estimativa de consumo mensal, memoria RAM/Cache/Swap, zonas termicas, particoes `lsblk`, I/O de disco, saude S.M.A.R.T., sinal Wi-Fi `wlp3s0`, servicos `systemd`, processos, containers Docker, stacks Docker Compose, estado DPMS da tela e brilho do painel Intel).
- **Frontend modular offline:** roteamento via hash (`#/sistemas`, `#/hardware`, `#/logs`, `#/configuracoes`), fontes locais `.woff2` (`Inter` e `JetBrains Mono`), sprite SVG proprio, graficos interativos com crosshair e zonas termicas, visualizador de logs protegido contra XSS, toasts empilhaveis e modal de confirmacao destrutiva.
- **Polling consciente de recursos:** pausa automaticamente quando a aba fica oculta (`visibilitychange`) e consulta apenas os endpoints necessarios para a rota ativa.
- **Bot do Telegram integrado:** alertas automaticos em texto puro (boot, temperatura acima de 75 C, particao `/` acima de 85% e parada de container) e comandos remotos restritos exclusivamente ao `chat_id` autorizado.

---

## Estrutura de Pastas

```text
homelab-dashboard/
  server.py                   Entrypoint HTTP e inicializacao das threads daemon
  projects.example.json       Modelo ficticio de configuracao de projetos Docker Compose
  telegram.example.json       Modelo ficticio de configuracao do bot do Telegram
  backend/
    __init__.py
    config.py                 Caminhos, variaveis de ambiente e leitura de JSONs locais
    db.py                     Schema SQLite e consultas de series temporais e eventos de tela
    projects.py               Validacao de projetos, controle Docker Compose e leitura de logs
    screen.py                 Estado DPMS via xset, controle de tela e brilho Intel
    telegram_bot.py           Envio de alertas e processamento de comandos autorizados
    workers.py                Threads: metrics_collector, alerts_monitor, poller e screen_watcher
    collectors/
      __init__.py             Agregacao resiliente com isolamento de falhas por coletor
      cpu.py                  Uso global/por nucleo, frequencias, kernel, uptime e load_avg
      ram.py                  Memoria RAM (usada, cache, livre) e Swap
      temp.py                 Zonas termicas (/sys/class/thermal)
      rapl.py                 Dominios Intel RAPL (package, core, uncore, dram) e estimativa
      disk.py                 Particoes lsblk, taxa de I/O e diagnostico S.M.A.R.T.
      network.py              IPs locais, IP Tailscale, sinal Wi-Fi e trafego RX/TX
      services.py             Estado de servicos systemd monitorados
      processes.py            Top processos ordenados por uso de memoria
    http/
      __init__.py
      router.py               Tabela declarativa de rotas e servidor ThreadingHTTPServer
      handlers.py             Handlers JSON das rotas GET e POST
      static.py               Servidor estatico restrito a frontend/ contra path traversal
  frontend/
    index.html                Shell da aplicacao (sidebar, topbar, navegacao mobile)
    favicon.svg               Icone vetorial local
    css/
      tokens.css              Variaveis de cor, tipografia, espacamento e elevacao
      base.css                Reset escuro, scrollbars, selecao e prefers-reduced-motion
      layout.css              Layout responsivo desktop/mobile e grid assimetrico de 12 colunas
      components.css          Cards, botoes, badges, tabelas, switches, sliders, toasts e modal
    js/
      main.js                 Bootstrap da interface e sincronizacao do shell
      router.js               Hash router com redirecionamento seguro para #/sistemas
      api.js                  Cliente fetch com timeout, tratamento de erro e retry leve em GET
      store.js                Estado compartilhado e agendador unico de polling
      ui/                     icons.js, format.js, toast.js, modal.js e button-loading.js
      charts/                 gauge.js, sparkline.js e line-chart.js
      views/                  sistemas.js, hardware.js, logs.js e configuracoes.js
    vendor/
      fonts/                  Arquivos locais InterVariable.woff2 e JetBrainsMono*.woff2
  scripts/                    Scripts auxiliares de provisionamento Linux (nao executados pelo app)
  docs/
    api-contract.md           Especificacao detalhada de rotas, parametros e payloads JSON
```

---

## Como Executar

Requisitos: Python 3.10 ou superior (apenas biblioteca padrao).

1. Crie seus arquivos locais de configuracao a partir dos exemplos:
   ```bash
   cp projects.example.json projects.json
   cp telegram.example.json telegram.json
   ```
2. Inicie o servidor:
   ```bash
   python3 server.py
   ```
3. Acesse no navegador local ou via Tailscale:
   ```text
   http://localhost:8080/#/sistemas
   ```

Variaveis de ambiente opcionais:
- `HOMELAB_PORT`: porta TCP de escuta (padrao `8080`).
- `HOMELAB_HOST`: endereco de bind (padrao `0.0.0.0`).

---

## Exemplo de Unit systemd

O caminho do entrypoint `server.py` na raiz do repositorio permanece inalterado. **Nenhuma alteracao no arquivo de unit `homelab-dashboard.service` existente e necessaria para o deploy desta versao**, bastando reiniciar o servico apos atualizar o codigo.

Exemplo de referencia para `/etc/systemd/system/homelab-dashboard.service`:

```ini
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
```

Comandos usuais de atualizacao em producao:

```bash
git pull
sudo systemctl restart homelab-dashboard.service
sudo systemctl status homelab-dashboard.service
```

---

## Endpoints da API HTTP

A referencia completa de compatibilidade, parametros e esquemas JSON encontra-se em [docs/api-contract.md](docs/api-contract.md).

Resumo das rotas:
- `GET /api/stats`: snapshot consolidado de hardware, energia, rede, servicos, containers, projetos, tela e status do Telegram.
- `GET /api/history?hours=1|24`: historico de metricas armazenado em SQLite.
- `GET /api/projects/<id>/logs`: ultimas linhas de log de um projeto gerenciado.
- `POST /api/projects/<id>/start` e `POST /api/projects/<id>/stop`: inicializacao e parada via Docker Compose.
- `POST /api/screen/on` e `POST /api/screen/off`: acionamento DPMS da tela local.
- `POST /api/backlight/<pct>`: ajuste percentual de brilho (`0` a `100`).
- `POST /api/alerts/config` e `POST /api/alerts/test`: persistencia e teste de alertas no Telegram.
- `POST /api/power/reboot` e `POST /api/power/shutdown`: reinicializacao e desligamento via `sudo -n`.

---

## Arquivos de Configuracao e Seguranca

- `projects.json`: mapeia os projetos Docker Compose gerenciados (baseado em `projects.example.json`).
- `telegram.json`: armazena credencial do bot, `chat_id` autorizado e flag `enabled` (baseado em `telegram.example.json` ou preenchido pela rota `#/configuracoes`).
- `metrics.db`: banco SQLite gerado automaticamente em execucao com janela movel de 24h de metricas e ultimos 200 eventos de tela.

**Aviso importante sobre dados sensiveis:** os arquivos `telegram.json`, `projects.json` e `metrics.db` contem credenciais, topologia local e historico operacional. Eles estao listados no `.gitignore`, nao sao servidos pelo servidor de arquivos estaticos (`backend/http/static.py` serve exclusivamente `frontend/`) e jamais devem ser adicionados a commits, logs ou documentacao publica.

---

## Scripts Auxiliares (`scripts/`)

Os scripts em `scripts/` destinam-se apenas ao provisionamento manual pontual no host Linux Mint (liberacao de leitura sysfs do Intel RAPL, regra udev de backlight, permissao restrita do `smartctl` e `/sbin/reboot`/`/sbin/poweroff` no `sudoers`, autologin LightDM, ignorar fechamento da tampa e compartilhamento Samba). Revise cada script antes de executa-lo manualmente com privilegios administrativos.
