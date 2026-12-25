# Contrato da API HTTP - Home Lab Dashboard

Este documento define o contrato de compatibilidade das rotas HTTP servidas pelo `server.py` na porta configurada por `HOMELAB_PORT` (padrao `8080`). Todas as respostas da API utilizam `Content-Type: application/json; charset=utf-8` e `Cache-Control: no-store`.

Nenhum valor sensivel real (`bot_token`, `chat_id`, IPs internos reais ou caminhos privados) faz parte deste documento.

---

## Resumo de Rotas

| Metodo | Rota | Descricao |
|---|---|---|
| `GET` | `/api/stats` | Snapshot completo de telemetria, hardware, servicos, containers, projetos, tela e status do Telegram |
| `GET` | `/api/history` | Serie temporal de metricas coletadas em SQLite (`hours=1` a `24`) |
| `GET` | `/api/projects/<id>/logs` | Ultimas linhas de log de um projeto Docker Compose gerenciado |
| `POST` | `/api/projects/<id>/start` | Inicia um projeto Docker Compose (`docker compose up -d --no-build`) |
| `POST` | `/api/projects/<id>/stop` | Para um projeto Docker Compose (`docker compose stop`) |
| `POST` | `/api/projects/<id>/wake-config` | Ativa/desativa o modo Wake-on-Demand e o tempo de ociosidade (`idle_minutes`) |
| `GET` | `/api/network` | Dispositivos descobertos na LAN, resumo online/offline e historico de quedas de internet |
| `POST` | `/api/network/scan` | Dispara uma varredura imediata ARP + ping sweep na LAN |
| `POST` | `/api/network/devices/<mac>` | Atualiza apelido (`nickname`) e flag `known` de um dispositivo |
| `GET` | `/api/network/router-logs` | Lista logs syslog UDP recebidos do roteador e o status do receptor (`limit`, `severity`, `q`) |
| `POST` | `/api/network/router-logs/clear` | Limpa todos os registros da tabela `router_logs` |
| `POST` | `/api/monitors/cebraspe/start` | Ativa o servico `systemd --user cebraspe-monitor.service` |
| `POST` | `/api/monitors/cebraspe/stop` | Desativa o servico `systemd --user cebraspe-monitor.service` |
| `POST` | `/api/screen/on` | Liga o display via DPMS (`xset dpms force on`) e registra evento |
| `POST` | `/api/screen/off` | Desliga o display via DPMS (`xset dpms force off`) e registra evento |
| `POST` | `/api/backlight/<pct>` | Ajusta o brilho do backlight Intel entre `0` e `100` |
| `POST` | `/api/alerts/config` | Salva configuracao do bot do Telegram (`telegram.json`) |
| `POST` | `/api/alerts/test` | Dispara mensagem de teste para o chat configurado no Telegram |
| `POST` | `/api/power/reboot` | Solicita reinicializacao do sistema via `sudo -n /sbin/reboot` |
| `POST` | `/api/power/shutdown` | Solicita desligamento do sistema via `sudo -n /sbin/poweroff` |
| `GET` | `/`, `/<arquivo>` | Arquivos estaticos do frontend (HTML, CSS, JS, SVG, fontes locais) |

---

## Detalhamento das Rotas

### 1. `GET /api/stats`

Retorna o estado atual consolidado do servidor. Caso um sensor ou utilitario do sistema operacional nao esteja disponivel (por exemplo, permissao ausente em Intel RAPL, `smartctl` indisponivel ou execucao fora do Linux), a chave correspondente permanece presente com `null`, lista vazia `[]` ou objeto com campos `null`, sem interromper a resposta `200 OK`.

- **Parametros:** nenhum.
- **Codigos HTTP:** `200 OK`.
- **Estrutura JSON de resposta (chaves e tipos do baseline):**

```json
{
  "hostname": "string",
  "kernel": "string | null",
  "uptime_sec": "integer | null",
  "load_avg": ["number", "number", "number"],
  "cpu_percent": "number | null",
  "cpu_cores": ["number (aditivo v2: uso percentual por nucleo)"],
  "cpu_freqs": ["number"],
  "power": {
    "cpu_watts": "number | null",
    "rapl": {
      "package": "number | null",
      "core": "number | null",
      "uncore": "number | null",
      "dram": "number | null"
    },
    "est_total_watts": "number | null",
    "est_month_brl": "number | null"
  },
  "memory": {
    "ram_total": "integer | null",
    "ram_used": "integer | null",
    "ram_cached": "integer | null (aditivo v2: Buffers + Cached + SReclaimable)",
    "ram_free": "integer | null (aditivo v2: parcela livre restante)",
    "ram_percent": "number | null",
    "swap_total": "integer | null",
    "swap_used": "integer | null",
    "swap_percent": "number | null"
  },
  "thermals": [
    {
      "name": "string",
      "temp_c": "number"
    }
  ],
  "disks": [
    {
      "name": "string",
      "label": "string",
      "fstype": "string",
      "size": "integer",
      "mountpoint": "string | null",
      "used": "integer | null",
      "free": "integer | null",
      "percent": "number | null"
    }
  ],
  "disk_io": {
    "read_bps": "integer | null",
    "write_bps": "integer | null"
  },
  "smart": {
    "passed": "boolean | null",
    "temp_c": "number | null",
    "power_on_hours": "integer | null"
  },
  "services": [
    {
      "name": "string",
      "status": "string (active | activating | inactive | failed | not-installed)"
    }
  ],
  "network": {
    "local_ips": ["string"],
    "tailscale_ip": "string | null",
    "wifi": {
      "interface": "string",
      "quality": "integer",
      "quality_max": "integer",
      "signal_dbm": "integer"
    },
    "io": {
      "rx_bps": "integer | null",
      "tx_bps": "integer | null"
    }
  },
  "processes": [
    {
      "pid": "string",
      "name": "string",
      "cpu": "number",
      "mem": "number"
    }
  ],
  "containers": [
    {
      "name": "string",
      "image": "string",
      "state": "string",
      "status": "string"
    }
  ],
  "projects": [
    {
      "id": "string",
      "name": "string",
      "port": "integer",
      "public_url": "string | null",
      "proxy_port": "integer | null",
      "protected": "boolean",
      "on_demand": "boolean",
      "idle_minutes": "integer",
      "waking": "boolean",
      "last_activity": "integer | null",
      "idle_seconds": "integer | null",
      "status": "string (running | partial | stopped)",
      "running": "integer",
      "total": "integer"
    }
  ],
  "monitors": [
    {
      "id": "string (pm_ma_26 | cbm_ma_26 | doema)",
      "name": "string",
      "url": "string",
      "items_count": "integer | null",
      "active": "boolean",
      "status": "string (active | inactive | unavailable)",
      "service": "string"
    }
  ],
  "screen": "string (on | off | unknown)",
  "screen_events": [
    {
      "ts": "integer (unix epoch seconds)",
      "state": "string (on | off)",
      "source": "string (manual_panel | manual_telegram | auto)"
    }
  ],
  "backlight": {
    "percent": "integer | null",
    "raw": "integer | null",
    "max": "integer | null"
  },
  "telegram": {
    "configured": "boolean",
    "enabled": "boolean",
    "chat_id": "string"
  }
}
```

Observacao: os objetos `smart` e `network.wifi` retornam `null` quando o sensor nao esta disponivel.

---

### 2. `GET /api/history`

Retorna os pontos historicos gravados a cada 30 segundos na tabela `metrics` do SQLite.

- **Query params:**
  - `hours` (opcional, inteiro, padrao `1`, limitado ao intervalo `1..24`).
- **Codigos HTTP:**
  - `200 OK`: consulta realizada com sucesso.
  - `400 Bad Request`: parametro `hours` nao numerico.
- **Estrutura JSON de resposta (`200 OK`):**

```json
{
  "hours": "integer",
  "points": [
    {
      "ts": "integer (unix epoch seconds)",
      "cpu": "number | null",
      "ram": "number | null",
      "temp": "number | null",
      "watts": "number | null"
    }
  ]
}
```

---

### 3. `GET /api/projects/<id>/logs`

Le as ultimas 80 linhas de log de um projeto Docker Compose registrado em `projects.json`.

- **Path params:**
  - `<id>`: identificador do projeto (`^[A-Za-z0-9_-]+$`, existente em `projects.json`).
- **Codigos HTTP:**
  - `200 OK`: logs lidos com sucesso.
  - `400 Bad Request`: identificador invalido, projeto inexistente ou falha na execucao do comando.
- **Estrutura JSON de resposta:**

```json
{
  "ok": "boolean",
  "logs": "string"
}
```

---

### 4. `POST /api/projects/<id>/start` e `POST /api/projects/<id>/stop`

Inicia ou interrompe os containers do projeto `<id>` via Docker Compose. Ao iniciar com sucesso, envia notificacao via Telegram caso o bot esteja habilitado.

- **Path params:**
  - `<id>`: identificador do projeto (`^[A-Za-z0-9_-]+$`, existente em `projects.json`).
- **Corpo:** vazio.
- **Codigos HTTP:** `200 OK` ou `400 Bad Request`.
- **Estrutura JSON de resposta:**

```json
{
  "ok": "boolean",
  "message": "string"
}
```

---

### 5. `POST /api/screen/on` e `POST /api/screen/off`

Aciona ou desliga a tela fisica do notebook via `xset dpms force on|off` (`DISPLAY=:0`) e grava evento em `screen_events` com `source = "manual_panel"`.

- **Parametros:** nenhum.
- **Codigos HTTP:** `200 OK` ou `400 Bad Request`.
- **Estrutura JSON de resposta:**

```json
{
  "ok": "boolean",
  "message": "string"
}
```

---

### 6. `POST /api/backlight/<pct>`

Define o percentual de brilho em `/sys/class/backlight/intel_backlight/brightness`.

- **Path params:**
  - `<pct>`: inteiro entre `0` e `100`. Valores fora da faixa ou nao numericos retornam `400 Bad Request`.
- **Codigos HTTP:** `200 OK` ou `400 Bad Request`.
- **Estrutura JSON de resposta:**

```json
{
  "ok": "boolean",
  "message": "string"
}
```

---

### 7. `POST /api/alerts/config`

Atualiza a configuracao local de alertas do Telegram em `telegram.json`. Campos vazios preservam o valor anterior ja salvo quando aplicavel.

- **Corpo JSON:**

```json
{
  "bot_token": "string (opcional se ja configurado)",
  "chat_id": "string (opcional se ja configurado)",
  "enabled": "boolean (padrao: true)"
}
```

- **Codigos HTTP:** `200 OK` ou `400 Bad Request` (JSON invalido).
- **Estrutura JSON de resposta:**

```json
{
  "ok": "boolean",
  "message": "string"
}
```

---

### 8. `POST /api/alerts/test`

Envia uma mensagem de verificacao para o chat configurado em `telegram.json`.

- **Corpo:** vazio.
- **Codigos HTTP:** `200 OK` ou `400 Bad Request` (quando nao configurado ou erro de rede/HTTP na API do Telegram).
- **Estrutura JSON de resposta:**

```json
{
  "ok": "boolean",
  "message": "string"
}
```

---

### 9. `POST /api/power/reboot` e `POST /api/power/shutdown`

Envia alerta opcional no Telegram e executa `sudo -n /sbin/reboot` ou `sudo -n /sbin/poweroff`.

- **Corpo:** vazio.
- **Codigos HTTP:** `200 OK` ou `400 Bad Request` (sem permissao `sudo` ou falha de sistema).
- **Estrutura JSON de resposta:**

```json
{
  "ok": "boolean",
  "message": "string"
}
```

---

### 10. `POST /api/monitors/cebraspe/start` e `POST /api/monitors/cebraspe/stop`

Ativa ou desativa o servico `systemd --user cebraspe-monitor.service` (sem `shell=True`) e registra o evento em `system_events` com `kind = "monitor_action"`.

- **Parametros:** nenhum.
- **Corpo:** vazio.
- **Codigos HTTP:** `200 OK` ou `400 Bad Request` (por exemplo, quando `systemctl` ou a sessao D-Bus do usuario nao estiverem disponiveis).
- **Estrutura JSON de resposta:**

```json
{
  "ok": "boolean",
  "message": "string"
}
```

---

## Workers de Background

O processo principal inicializa sete threads `daemon=True`:

1. `metrics_collector`: coleta CPU, RAM, temperatura principal e Watts do pacote RAPL a cada 30s, grava em `metrics` e remove registros com mais de 24h.
2. `alerts_monitor`: verifica a cada 30s notificacao de boot, temperatura acima de 75 C, uso da particao `/` acima de 85% e parada inesperada de containers Docker em execucao (ignorando paradas intencionais e auto-hibernacoes).
3. `telegram_command_poller`: executa long-polling (`getUpdates`) aceitando comandos (`/start`, `/ajuda`, `/help`, `/status`, `/rede`, `/ligar`, `/desligar`, `/tela_on`, `/tela_off`) exclusivamente do `chat_id` autorizado.
4. `screen_watcher`: monitora `xset q` a cada 5s para registrar transicoes automaticas de estado da tela na tabela `screen_events` (mantendo os ultimos 200 eventos).
5. `idle_hibernator`: reconcilia os micro-proxies HTTP reversos (`proxy_port`, faixa `4000+`) e executa `docker compose stop` em projetos com `on_demand: true` que excedam `idle_minutes` sem acesso (nunca desliga `adguard` ou `filebrowser`).
6. `network_monitor`: verifica a internet externa com retry a cada 30s (registrando quedas em `internet_outages`) e varre dispositivos na LAN via ARP/ping sweep a cada 60s (registrando em `network_devices` e alertando MACs novos via Telegram).
7. `syslog_receiver`: escuta datagramas syslog UDP na porta `SYSLOG_PORT` (padrao `5140`, aceitando apenas `127.0.0.1` e `192.168.1.0/24`), persiste em `router_logs` (retencao de 1000 registros) e dispara alertas com cooldown de 60s por categoria.

---

### 11. `POST /api/projects/<id>/wake-config`

Atualiza os parametros de Wake-on-Demand de um projeto gerenciado em `projects.json` e reconcilia os proxies reversos imediatamente.

- **Corpo JSON:**

```json
{
  "on_demand": "boolean (opcional)",
  "idle_minutes": "integer 1..1440 (opcional)"
}
```

- **Codigos HTTP:** `200 OK` ou `400 Bad Request` (projeto protegido, inexistente ou parametro invalido).
- **Estrutura JSON de resposta (`200 OK`):**

```json
{
  "ok": true,
  "message": "OK",
  "project": { "...": "resumo atualizado do projeto" }
}
```
