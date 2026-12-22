/* Route #/logs: XSS-safe DOM log viewer with debounced search, severity filter, highlight, auto-scroll pause, copy, and download */

import { api } from "../api.js";
import { setSelectedLogProject } from "../store.js";
import { withButtonLoading } from "../ui/button-loading.js";
import { escapeHtml, fmtDateTimeShort } from "../ui/format.js";
import { createIconEl, iconSvg } from "../ui/icons.js";
import { showToast } from "../ui/toast.js";

const MAX_RENDERED_LINES = 400;
const ERROR_RE = /\b(error|erro|exception|traceback|fatal|panic|crit|failed|falha)\b/i;
const WARN_RE = /\b(warn|warning|aviso|deprecated|timeout|retry)\b/i;

function classifyLine(line) {
  if (ERROR_RE.test(line)) return "error";
  if (WARN_RE.test(line)) return "warn";
  return "info";
}

function buildHighlightedNodes(text, query) {
  const frag = document.createDocumentFragment();
  if (!query) {
    frag.appendChild(document.createTextNode(text));
    return frag;
  }
  const lowerText = text.toLowerCase();
  const lowerQ = query.toLowerCase();
  let cursor = 0;
  while (cursor < text.length) {
    const hit = lowerText.indexOf(lowerQ, cursor);
    if (hit === -1) {
      frag.appendChild(document.createTextNode(text.slice(cursor)));
      break;
    }
    if (hit > cursor) {
      frag.appendChild(document.createTextNode(text.slice(cursor, hit)));
    }
    const mark = document.createElement("mark");
    mark.className = "log-mark";
    mark.textContent = text.slice(hit, hit + query.length);
    frag.appendChild(mark);
    cursor = hit + query.length;
  }
  return frag;
}

export const logsView = {
  _rawLogs: "",
  _lines: [],
  _level: "all",
  _query: "",
  _autoScroll: true,
  _loading: false,
  _error: null,
  _debounceTimer: null,
  _pollTimer: null,
  _currentPid: "",
  _lastEventsKey: "",

  mount(container, state) {
    this._rawLogs = "";
    this._lines = [];
    this._level = "all";
    this._query = "";
    this._autoScroll = true;
    this._error = null;
    this._lastEventsKey = "";
    this._currentPid = state.selectedLogProject || "";

    container.innerHTML = `
      <div class="page-header">
        <div class="page-heading">
          <h1 class="page-title">Logs de Projetos</h1>
          <p class="page-subtitle">Inspeção segura da saída de containers Docker Compose com busca instantânea e filtro de severidade.</p>
        </div>
        <div class="page-actions">
          <button type="button" class="btn btn-secondary" id="logCopyBtn">
            ${iconSvg("copy", 16)}
            <span>Copiar</span>
          </button>
          <button type="button" class="btn btn-secondary" id="logDownloadBtn">
            ${iconSvg("download", 16)}
            <span>Baixar</span>
          </button>
          <button type="button" class="btn btn-secondary" id="logRefreshBtn">
            ${iconSvg("refresh", 16)}
            <span>Atualizar</span>
          </button>
        </div>
      </div>

      <section class="card">
        <div class="log-toolbar">
          <div style="min-width:245px;flex:1">
            <label for="logProjectSelect" class="sr-only">Selecionar projeto</label>
            <select id="logProjectSelect" class="select"></select>
          </div>

          <div class="log-toolbar-grow input-icon-wrap" style="flex:2">
            ${iconSvg("search", 16)}
            <label for="logSearchInput" class="sr-only">Buscar nos logs</label>
            <input
              id="logSearchInput"
              type="text"
              class="input"
              style="padding-right:34px"
              placeholder="Filtrar por termo, rota ou mensagem..."
              autocomplete="off"
            />
            <button type="button" class="input-clear-btn" id="logSearchClearBtn" aria-label="Limpar busca">
              ${iconSvg("x", 14)}
            </button>
          </div>

          <div class="segmented" role="group" aria-label="Filtrar por nível">
            <button type="button" class="seg-btn active" data-log-level="all">Todos</button>
            <button type="button" class="seg-btn" data-log-level="error">Erro</button>
            <button type="button" class="seg-btn" data-log-level="warn">Aviso</button>
            <button type="button" class="seg-btn" data-log-level="info">Info</button>
          </div>

          <button type="button" class="btn btn-secondary" id="logFollowBtn" aria-pressed="true">
            ${iconSvg("pause", 15)}
            <span id="logFollowLabel">Auto-scroll: Ativo</span>
          </button>
        </div>

        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
          <span class="card-sub mono" id="logMetaCount">0 linhas</span>
          <span class="card-sub" id="logTruncNote"></span>
        </div>

        <div class="log-viewport" id="logViewport" tabindex="0" role="log" aria-label="Saída de logs do projeto"></div>
      </section>

      <section class="card" style="margin-top:16px" aria-label="Eventos do Servidor e Containers">
        <div class="card-head">
          <div>
            <div class="section-label">Auditoria de Sistema</div>
            <h2 class="card-title">Eventos do Servidor e Containers</h2>
          </div>
          <span class="card-sub mono" id="sysEventsCount">0 registros</span>
        </div>
        <div id="sysEventsSlot"></div>
      </section>
    `;

    const selectEl = container.querySelector("#logProjectSelect");
    const searchEl = container.querySelector("#logSearchInput");
    const followBtn = container.querySelector("#logFollowBtn");
    const copyBtn = container.querySelector("#logCopyBtn");
    const dlBtn = container.querySelector("#logDownloadBtn");
    const refreshBtn = container.querySelector("#logRefreshBtn");
    const viewport = container.querySelector("#logViewport");

    selectEl.addEventListener("change", () => {
      this._currentPid = selectEl.value;
      setSelectedLogProject(this._currentPid);
      this._fetchLogs(container, true);
    });

    const searchClearBtn = container.querySelector("#logSearchClearBtn");
    searchEl.addEventListener("input", () => {
      if (searchClearBtn) {
        searchClearBtn.classList.toggle("visible", searchEl.value.length > 0);
      }
      window.clearTimeout(this._debounceTimer);
      this._debounceTimer = window.setTimeout(() => {
        this._query = searchEl.value.trim();
        this._renderLines(container);
      }, 180);
    });

    if (searchClearBtn) {
      searchClearBtn.addEventListener("click", () => {
        searchEl.value = "";
        searchClearBtn.classList.remove("visible");
        this._query = "";
        this._renderLines(container);
        searchEl.focus();
      });
    }

    container.querySelectorAll("[data-log-level]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._level = btn.getAttribute("data-log-level") || "all";
        container.querySelectorAll("[data-log-level]").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        this._renderLines(container);
      });
    });

    followBtn.addEventListener("click", () => {
      this._autoScroll = !this._autoScroll;
      this._syncFollowUi(container);
      if (this._autoScroll && viewport) {
        viewport.scrollTop = viewport.scrollHeight;
      }
    });

    viewport.addEventListener("scroll", () => {
      const nearBottom =
        viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight < 28;
      if (!nearBottom && this._autoScroll) {
        this._autoScroll = false;
        this._syncFollowUi(container);
      }
    });

    refreshBtn.addEventListener("click", () => {
      withButtonLoading(refreshBtn, "Lendo...", () => this._fetchLogs(container, true));
    });

    copyBtn.addEventListener("click", async () => {
      const filteredText = this._getFilteredLines()
        .map((item) => item.text)
        .join("\n");
      if (!filteredText) {
        showToast({ type: "warn", title: "Nada para copiar", message: "Nenhuma linha visível no filtro atual." });
        return;
      }
      try {
        await navigator.clipboard.writeText(filteredText);
        showToast({ type: "ok", title: "Logs copiados", message: "Conteúdo enviado para a área de transferência." });
      } catch {
        showToast({ type: "danger", title: "Falha ao copiar", message: "Permissão de área de transferência negada." });
      }
    });

    dlBtn.addEventListener("click", () => {
      const filteredText = this._getFilteredLines()
        .map((item) => item.text)
        .join("\n");
      if (!filteredText) {
        showToast({ type: "warn", title: "Arquivo vazio", message: "Não há linhas de log para baixar." });
        return;
      }
      const blob = new Blob([filteredText], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${this._currentPid || "homelab"}-logs.log`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      showToast({ type: "ok", title: "Download iniciado", message: link.download });
    });

    this._syncProjectOptions(container, state);
    this._renderSystemEvents(container, state);
    if (this._currentPid) {
      this._fetchLogs(container, true);
    } else {
      this._renderLines(container);
    }

    this._stopLogTimer();
    this._pollTimer = window.setInterval(() => {
      if (!document.hidden && this._autoScroll && this._currentPid && !this._loading) {
        this._fetchLogs(container, false);
      }
    }, 5000);
  },

  unmount() {
    this._stopLogTimer();
    window.clearTimeout(this._debounceTimer);
  },

  _stopLogTimer() {
    if (this._pollTimer) {
      window.clearInterval(this._pollTimer);
      this._pollTimer = null;
    }
  },

  _syncFollowUi(container) {
    const btn = container.querySelector("#logFollowBtn");
    if (!btn) return;
    btn.setAttribute("aria-pressed", String(this._autoScroll));
    btn.innerHTML = `
      ${iconSvg(this._autoScroll ? "pause" : "play", 15)}
      <span>Auto-scroll: ${this._autoScroll ? "Ativo" : "Pausado"}</span>
    `;
  },

  _syncProjectOptions(container, state) {
    const selectEl = container.querySelector("#logProjectSelect");
    if (!selectEl) return;
    const projects = (state.stats && Array.isArray(state.stats.projects)) ? state.stats.projects : [];
    if (projects.length === 0) {
      selectEl.innerHTML = `<option value="">Nenhum projeto disponível</option>`;
      selectEl.disabled = true;
      this._currentPid = "";
      return;
    }
    selectEl.disabled = false;
    if (!this._currentPid || !projects.some((p) => p.id === this._currentPid)) {
      this._currentPid = state.selectedLogProject && projects.some((p) => p.id === state.selectedLogProject)
        ? state.selectedLogProject
        : projects[0].id;
    }
    const optsHtml = projects
      .map(
        (p) =>
          `<option value="${escapeHtml(p.id)}" ${p.id === this._currentPid ? "selected" : ""}>${escapeHtml(p.name)} (${escapeHtml(p.status)})</option>`
      )
      .join("");
    if (selectEl.innerHTML !== optsHtml) {
      selectEl.innerHTML = optsHtml;
      selectEl.value = this._currentPid;
    }
  },

  async _fetchLogs(container, showSkeleton = false) {
    if (!this._currentPid || this._loading) return;
    this._loading = true;
    const viewport = container.querySelector("#logViewport");
    if (showSkeleton && viewport && this._lines.length === 0) {
      viewport.innerHTML = `<div style="padding:16px"><div class="skeleton sk-bar"></div><div class="skeleton sk-bar"></div><div class="skeleton sk-bar" style="width:65%"></div></div>`;
    }
    try {
      const res = await api.getProjectLogs(this._currentPid);
      this._rawLogs = typeof res.logs === "string" ? res.logs : "";
      this._error = null;
      const rawArr = this._rawLogs ? this._rawLogs.split(/\r?\n/) : [];
      this._lines = rawArr.map((text, index) => ({
        num: index + 1,
        text,
        level: classifyLine(text),
      }));
    } catch (err) {
      this._error = err.message || "Falha ao ler logs do projeto";
      this._lines = [];
    } finally {
      this._loading = false;
      this._renderLines(container);
    }
  },

  _getFilteredLines() {
    const q = this._query.toLowerCase();
    return this._lines.filter((item) => {
      if (this._level !== "all" && item.level !== this._level) return false;
      if (q && !item.text.toLowerCase().includes(q)) return false;
      return true;
    });
  },

  _renderLines(container) {
    const viewport = container.querySelector("#logViewport");
    const countEl = container.querySelector("#logMetaCount");
    const truncEl = container.querySelector("#logTruncNote");
    if (!viewport) return;

    const counts = { all: this._lines.length, error: 0, warn: 0, info: 0 };
    for (const ln of this._lines) {
      counts[ln.level] = (counts[ln.level] || 0) + 1;
    }
    const baseLabels = { all: "Todos", error: "Erro", warn: "Aviso", info: "Info" };
    container.querySelectorAll("[data-log-level]").forEach((btn) => {
      const lv = btn.getAttribute("data-log-level");
      if (lv && baseLabels[lv]) {
        btn.textContent = counts.all > 0 ? `${baseLabels[lv]} (${counts[lv] || 0})` : baseLabels[lv];
      }
    });

    viewport.replaceChildren();

    if (!this._currentPid) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.style.margin = "16px";
      empty.appendChild(createIconEl("terminal", 28));
      const t = document.createElement("div");
      t.className = "empty-title";
      t.textContent = "Nenhum projeto selecionado";
      const d = document.createElement("div");
      d.className = "empty-desc";
      d.textContent = "Configure projetos Docker Compose em projects.json para consultar logs.";
      empty.append(t, d);
      viewport.appendChild(empty);
      if (countEl) countEl.textContent = "0 linhas";
      if (truncEl) truncEl.textContent = "";
      return;
    }

    if (this._error) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.style.margin = "16px";
      empty.appendChild(createIconEl("alert-circle", 28));
      const t = document.createElement("div");
      t.className = "empty-title";
      t.textContent = "Não foi possível obter os logs";
      const d = document.createElement("div");
      d.className = "empty-desc";
      d.textContent = this._error;
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "btn btn-secondary";
      retry.appendChild(createIconEl("refresh", 16));
      const span = document.createElement("span");
      span.textContent = "Tentar novamente";
      retry.appendChild(span);
      retry.addEventListener("click", () => this._fetchLogs(container, true));
      empty.append(t, d, retry);
      viewport.appendChild(empty);
      if (countEl) countEl.textContent = "0 linhas";
      if (truncEl) truncEl.textContent = "";
      return;
    }

    const filtered = this._getFilteredLines();
    if (countEl) {
      countEl.textContent = `${filtered.length} de ${this._lines.length} linhas`;
    }

    if (filtered.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.style.margin = "16px";
      empty.appendChild(createIconEl("search", 26));
      const t = document.createElement("div");
      t.className = "empty-title";
      t.textContent = "Nenhuma linha correspondente";
      const d = document.createElement("div");
      d.className = "empty-desc";
      d.textContent = "Ajuste o termo pesquisado ou altere o filtro de severidade.";
      empty.append(t, d);
      viewport.appendChild(empty);
      if (truncEl) truncEl.textContent = "";
      return;
    }

    const sliceStart = Math.max(0, filtered.length - MAX_RENDERED_LINES);
    const visibleSlice = filtered.slice(sliceStart);
    if (truncEl) {
      truncEl.textContent =
        sliceStart > 0
          ? `Exibindo as últimas ${MAX_RENDERED_LINES} linhas filtradas`
          : "";
    }

    const frag = document.createDocumentFragment();
    for (const item of visibleSlice) {
      const row = document.createElement("div");
      row.className =
        item.level === "error"
          ? "log-line log-line-error"
          : item.level === "warn"
          ? "log-line log-line-warn"
          : "log-line";

      const num = document.createElement("span");
      num.className = "log-num";
      num.textContent = String(item.num);

      const txt = document.createElement("span");
      txt.className = "log-text";
      if (item.text.startsWith("(") && item.text.endsWith(")")) {
        txt.style.color = "var(--text-muted)";
      }
      txt.appendChild(buildHighlightedNodes(item.text, this._query));

      row.append(num, txt);
      frag.appendChild(row);
    }
    const eof = document.createElement("div");
    eof.className = "log-eof";
    eof.textContent = "-- Fim do buffer recente --";
    frag.appendChild(eof);
    viewport.appendChild(frag);

    if (this._autoScroll) {
      viewport.scrollTop = viewport.scrollHeight;
    }
  },

  _renderSystemEvents(container, state) {
    const slot = container.querySelector("#sysEventsSlot");
    const countEl = container.querySelector("#sysEventsCount");
    if (!slot) return;

    const events = Array.isArray(state.stats?.system_events) ? state.stats.system_events : [];
    const key = `${events.length}:${events[0]?.ts || 0}:${events[0]?.kind || ""}`;
    if (key === this._lastEventsKey) return;
    this._lastEventsKey = key;

    if (countEl) {
      countEl.textContent = `${events.length} ${events.length === 1 ? "registro" : "registros"}`;
    }

    if (events.length === 0) {
      slot.innerHTML = `
        <div class="empty-state" style="min-height:110px;padding:16px">
          ${iconSvg("activity", 22)}
          <div class="empty-desc">Nenhum evento de sistema ou container registrado ainda.</div>
        </div>
      `;
      return;
    }

    const kindLabels = {
      boot: "Boot",
      container_stopped: "Container Parou",
      container_started: "Container Subiu",
      high_temp: "Temperatura Alta",
      high_disk: "Disco Alto",
      project_action: "Projeto",
      monitor_action: "Monitor",
      power: "Energia",
    };

    slot.innerHTML = `
      <div class="table-scroll" style="max-height:280px">
        <table class="data-table">
          <thead>
            <tr>
              <th>Horário</th>
              <th>Evento</th>
              <th>Alvo</th>
              <th>Detalhes</th>
            </tr>
          </thead>
          <tbody>
            ${events
              .map((ev) => {
                const lvl = ["ok", "warn", "danger", "info"].includes(ev.level) ? ev.level : "neutral";
                const label = kindLabels[ev.kind] || ev.kind || "Evento";
                return `
                  <tr>
                    <td class="mono" style="white-space:nowrap;font-size:var(--fs-12);color:var(--text-muted)">${escapeHtml(fmtDateTimeShort(ev.ts))}</td>
                    <td style="white-space:nowrap">
                      <span class="badge badge-${lvl}">
                        <span class="dot dot-${lvl}"></span>
                        <span>${escapeHtml(label)}</span>
                      </span>
                    </td>
                    <td class="mono" style="white-space:nowrap;font-weight:500">${escapeHtml(ev.target || "--")}</td>
                    <td style="color:var(--text-muted)">${escapeHtml(ev.detail || "--")}</td>
                  </tr>
                `;
              })
              .join("")}
          </tbody>
        </table>
      </div>
    `;
  },

  update(container, state) {
    const prevPid = this._currentPid;
    this._syncProjectOptions(container, state);
    this._renderSystemEvents(container, state);
    if (!prevPid && this._currentPid) {
      this._fetchLogs(container, true);
    }
  },
};
