/* Route #/rede: Home LAN devices discovery, nicknames/known marking, and internet outage history */

import { api } from "../api.js";
import { fetchNetworkOnce } from "../store.js";
import { withButtonLoading } from "../ui/button-loading.js";
import { MISSING, escapeHtml } from "../ui/format.js";
import { iconSvg } from "../ui/icons.js";
import { showToast } from "../ui/toast.js";

function fmtDateTime(unixSec) {
  if (!unixSec) return MISSING;
  const d = new Date(Number(unixSec) * 1000);
  if (Number.isNaN(d.getTime())) return MISSING;
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function fmtRelativeSeen(unixSec) {
  if (!unixSec) return MISSING;
  const diff = Math.max(0, Math.floor(Date.now() / 1000) - Number(unixSec));
  if (diff < 60) return "agora";
  if (diff < 3600) return `ha ${Math.floor(diff / 60)}m`;
  if (diff < 86400) return `ha ${Math.floor(diff / 3600)}h`;
  return fmtDateTime(unixSec);
}

function fmtDuration(seconds) {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return "--";
  const total = Math.max(0, Math.floor(Number(seconds)));
  if (total < 60) return `${total}s`;
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  if (mins < 60) return secs ? `${mins}m ${secs}s` : `${mins}m`;
  const hrs = Math.floor(mins / 60);
  const remMins = mins % 60;
  return remMins ? `${hrs}h ${remMins}m` : `${hrs}h`;
}

function initDialogFallback(dialog) {
  if (!dialog || "closedBy" in HTMLDialogElement.prototype) return;
  const isOutside = (e) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  let pressedOutside = false;
  dialog.addEventListener("pointerdown", (e) => {
    pressedOutside = isOutside(e);
  });
  dialog.addEventListener("pointerup", (e) => {
    if (pressedOutside && isOutside(e)) dialog.close();
  });
}

function routerSeverityMeta(sev) {
  const s = String(sev || "info").toLowerCase();
  if (s === "crit") return { cls: "badge-danger", label: "CRIT" };
  if (s === "err") return { cls: "badge-danger", label: "ERR" };
  if (s === "warn") return { cls: "badge-warn", label: "WARN" };
  if (s === "notice") return { cls: "badge-info", label: "NOTICE" };
  if (s === "debug") return { cls: "badge-neutral", label: "DEBUG" };
  return { cls: "badge-neutral", label: "INFO" };
}

export const redeView = {
  _abortCtrl: null,
  _filter: "all",
  _query: "",
  _lastData: null,
  _lastDevicesHtml: "",
  _editingMac: null,
  _logSeverity: "",
  _logQuery: "",
  _logSearchTimer: null,
  _lastRouterLogsHtml: "",
  _routerLogsInFlight: false,

  unmount() {
    if (this._logSearchTimer) {
      window.clearTimeout(this._logSearchTimer);
      this._logSearchTimer = null;
    }
    if (this._abortCtrl) {
      this._abortCtrl.abort();
      this._abortCtrl = null;
    }
    this._editingMac = null;
  },

  mount(container) {
    if (this._abortCtrl) {
      this._abortCtrl.abort();
    }
    this._abortCtrl = new AbortController();
    const { signal } = this._abortCtrl;

    this._filter = "all";
    this._query = "";
    this._lastData = null;
    this._lastDevicesHtml = "";
    this._editingMac = null;
    this._logSeverity = "";
    this._logQuery = "";
    this._lastRouterLogsHtml = "";
    this._routerLogsInFlight = false;

    container.innerHTML = `
      <div class="page-header">
        <div class="page-heading">
          <h1 class="page-title">Rede da Casa</h1>
          <p class="page-subtitle">Dispositivos ativos na LAN via ARP e historico de estabilidade da internet externa.</p>
        </div>
        <div class="page-actions">
          <span class="badge badge-neutral" id="netSubnetBadge">
            <span class="dot"></span>
            <span>LAN ${MISSING}</span>
          </span>
          <button type="button" class="btn btn-secondary" id="netSpeedBtn">
            ${iconSvg("activity", 16)}
            <span>Testar velocidade</span>
          </button>
          <button type="button" class="btn btn-primary" id="netScanBtn">
            ${iconSvg("refresh", 16)}
            <span>Escanear agora</span>
          </button>
        </div>
      </div>

      <div class="bento-grid mobile-kpi-2col stagger-grid">
        <section class="card span-3" aria-label="Status da Internet">
          <div class="card-head">
            <span class="section-label">Internet</span>
            <span id="netInetDot" class="dot"></span>
          </div>
          <div class="metric-hero">
            <span class="metric-value" id="netInetVal">${MISSING}</span>
          </div>
          <div class="kpi-meta-line mono truncate" id="netInetSub">Aguardando teste...</div>
        </section>

        <section class="card span-3" aria-label="Dispositivos Online">
          <div class="card-head">
            <span class="section-label">Online agora</span>
          </div>
          <div class="metric-hero">
            <span class="metric-value metric-value-lg" id="netOnlineVal">0</span>
          </div>
          <div class="kpi-meta-line truncate" id="netOnlineSub">0 conhecidos</div>
        </section>

        <section class="card span-3" aria-label="Desconhecidos Online">
          <div class="card-head">
            <span class="section-label">Desconhecidos</span>
          </div>
          <div class="metric-hero">
            <span class="metric-value metric-value-lg" id="netUnknownVal">0</span>
          </div>
          <div class="kpi-meta-line truncate">Dispositivos sem marcação</div>
        </section>

        <section class="card span-3" aria-label="Total Catalogado">
          <div class="card-head">
            <span class="section-label">Catalogados</span>
          </div>
          <div class="metric-hero">
            <span class="metric-value metric-value-lg" id="netTotalVal">0</span>
          </div>
          <div class="kpi-meta-line mono truncate" id="netLastScanSub">Ultimo scan: ${MISSING}</div>
        </section>
      </div>

      <div class="bento-grid stagger-grid" style="margin-top:16px">
        <section class="card span-8" aria-label="Dispositivos na LAN">
          <div class="card-head">
            <div>
              <div class="section-label">Inventario</div>
              <h2 class="card-title">Dispositivos na LAN</h2>
            </div>
            <span class="card-sub mono" id="netFilteredCount">0 exibidos</span>
          </div>
          <div class="net-toolbar">
            <div class="input-icon-wrap net-search-wrap">
              ${iconSvg("search", 15)}
              <label for="netSearchInput" class="sr-only">Buscar dispositivo</label>
              <input
                id="netSearchInput"
                type="search"
                class="input"
                placeholder="Buscar por apelido, IP, MAC ou fabricante..."
                autocomplete="off"
              />
            </div>
            <div class="segmented" role="group" aria-label="Filtrar dispositivos">
              <button type="button" class="seg-btn active" data-net-filter="all">Todos</button>
              <button type="button" class="seg-btn" data-net-filter="online">Online</button>
              <button type="button" class="seg-btn" data-net-filter="unknown">Desconhecidos</button>
            </div>
          </div>
          <div id="netDevicesSlot">
            <div class="skeleton sk-box"></div>
          </div>
        </section>

        <section class="card span-4" aria-label="Historico de Quedas de Internet">
          <div class="card-head">
            <div>
              <div class="section-label">Estabilidade</div>
              <h2 class="card-title">Quedas de Internet</h2>
            </div>
            <span class="card-sub mono" id="netOutagesCount">0</span>
          </div>
          <div id="netOutagesSlot">
            <div class="skeleton sk-box"></div>
          </div>
        </section>
      </div>

      <div class="bento-grid stagger-grid" style="margin-top:16px">
        <section class="card span-12" aria-label="Parciais de Velocidade da Internet">
          <div class="card-head">
            <div>
              <div class="section-label">Velocidade (1h)</div>
              <h2 class="card-title">Parciais de Internet</h2>
            </div>
            <span class="card-sub mono" id="netSpeedSummary">Aguardando medicoes...</span>
          </div>
          <div id="netSpeedSlot">
            <div class="skeleton sk-box"></div>
          </div>
        </section>
      </div>

      <div class="bento-grid stagger-grid" style="margin-top:16px">
        <section class="card span-12" aria-label="Logs do Roteador">
          <div class="card-head">
            <div>
              <div class="section-label">Syslog UDP</div>
              <h2 class="card-title" id="netRouterLogTitle">Logs do Roteador (Syslog UDP :5140)</h2>
            </div>
            <span class="badge badge-neutral" id="netSyslogBadge">
              <span class="dot"></span>
              <span>Verificando...</span>
            </span>
          </div>
          <div class="net-toolbar">
            <div class="input-icon-wrap net-search-wrap">
              ${iconSvg("search", 15)}
              <label for="netRouterLogSearch" class="sr-only">Buscar nos logs do roteador</label>
              <input
                id="netRouterLogSearch"
                type="search"
                class="input"
                placeholder="Buscar por tag, mensagem ou IP..."
                autocomplete="off"
              />
            </div>
            <div class="segmented" role="group" aria-label="Filtrar severidade dos logs">
              <button type="button" class="seg-btn active" data-log-sev="">Todos</button>
              <button type="button" class="seg-btn" data-log-sev="errors">Erros</button>
              <button type="button" class="seg-btn" data-log-sev="warnings">Avisos</button>
              <button type="button" class="seg-btn" data-log-sev="info_group">Info</button>
            </div>
            <button type="button" class="btn btn-secondary" id="netRouterLogClearBtn">
              <span>Limpar</span>
            </button>
          </div>
          <div id="netRouterLogsSlot">
            <div class="skeleton sk-box"></div>
          </div>
        </section>
      </div>

      <dialog id="netDeviceDialog" class="net-dialog" closedby="any" aria-labelledby="netDeviceDialogTitle">
        <div class="net-dialog-head">
          <h1 id="netDeviceDialogTitle" class="net-dialog-title">Editar dispositivo</h1>
          <form method="dialog">
            <button type="submit" class="btn btn-ghost btn-icon" aria-label="Fechar">
              ${iconSvg("x", 18)}
            </button>
          </form>
        </div>
        <p class="field-hint mono" id="netEditMeta"></p>
        <form id="netDeviceForm" class="net-dialog-form">
          <div class="field">
            <label for="netEditNickname" class="field-label">Apelido ou nome</label>
            <input
              id="netEditNickname"
              name="nickname"
              type="text"
              class="input"
              maxlength="64"
              placeholder="Ex.: TV Sala, Celular Pedro"
              autofocus
            />
          </div>
          <div class="switch-row">
            <label for="netEditKnown" class="field-label" style="cursor:pointer">Marcar como dispositivo conhecido</label>
            <label class="switch">
              <input type="checkbox" id="netEditKnown" name="known" />
              <span class="switch-track"><span class="switch-thumb"></span></span>
            </label>
          </div>
          <div class="net-dialog-actions">
            <button type="button" class="btn btn-secondary" id="netEditCancelBtn">Cancelar</button>
            <button type="submit" class="btn btn-primary" id="netEditSaveBtn">Salvar alterações</button>
          </div>
        </form>
      </dialog>
    `;

    const dialog = container.querySelector("#netDeviceDialog");
    initDialogFallback(dialog);

    const cancelBtn = container.querySelector("#netEditCancelBtn");
    if (cancelBtn && dialog) {
      cancelBtn.addEventListener("click", () => dialog.close(), { signal });
    }

    const scanBtn = container.querySelector("#netScanBtn");
    if (scanBtn) {
      scanBtn.addEventListener(
        "click",
        async () => {
          await withButtonLoading(scanBtn, "Escaneando...", async () => {
            try {
              const data = await api.triggerNetworkScan();
              this._lastData = data;
              this._renderAll(container, data);
              showToast({
                type: "ok",
                title: "Varredura concluida",
                message: `${data.summary ? data.summary.online : 0} dispositivo(s) online na LAN.`,
              });
            } catch (err) {
              showToast({
                type: "danger",
                title: "Falha ao escanear rede",
                message: err.message,
              });
            }
          });
        },
        { signal }
      );
    }

    const speedBtn = container.querySelector("#netSpeedBtn");
    if (speedBtn) {
      speedBtn.addEventListener(
        "click",
        async () => {
          await withButtonLoading(speedBtn, "Medindo...", async () => {
            try {
              const data = await api.triggerSpeedTest();
              this._lastData = data;
              this._renderAll(container, data);
              const latest = Array.isArray(data.speed_tests) && data.speed_tests[0];
              showToast({
                type: latest && latest.error ? "warn" : "ok",
                title: latest && latest.error ? "Teste parcial ou com falha" : "Teste de velocidade concluido",
                message:
                  latest && !latest.error
                    ? `Down ${latest.download_mbps ?? "--"} Mbps / Up ${latest.upload_mbps ?? "--"} Mbps / Ping ${latest.ping_ms ?? "--"} ms`
                    : (latest && latest.error) || "Sem resposta do servidor de teste.",
              });
            } catch (err) {
              showToast({
                type: "danger",
                title: "Falha ao medir velocidade",
                message: err.message,
              });
            }
          });
        },
        { signal }
      );
    }

    const searchInput = container.querySelector("#netSearchInput");
    if (searchInput) {
      searchInput.addEventListener(
        "input",
        () => {
          this._query = searchInput.value;
          if (this._lastData) {
            this._renderDevices(container, this._lastData.devices || []);
          }
        },
        { signal }
      );
    }

    const logSearchInput = container.querySelector("#netRouterLogSearch");
    if (logSearchInput) {
      logSearchInput.addEventListener(
        "input",
        () => {
          this._logQuery = logSearchInput.value;
          if (this._logSearchTimer) window.clearTimeout(this._logSearchTimer);
          this._logSearchTimer = window.setTimeout(() => {
            this._fetchRouterLogs(container);
          }, 200);
        },
        { signal }
      );
    }

    const clearLogsBtn = container.querySelector("#netRouterLogClearBtn");
    if (clearLogsBtn) {
      clearLogsBtn.addEventListener(
        "click",
        async () => {
          await withButtonLoading(clearLogsBtn, "Limpando...", async () => {
            try {
              await api.clearRouterLogs();
              showToast({
                type: "ok",
                title: "Logs limpos",
                message: "Historico de logs do roteador removido.",
              });
              await this._fetchRouterLogs(container);
            } catch (err) {
              showToast({
                type: "danger",
                title: "Falha ao limpar logs",
                message: err.message,
              });
            }
          });
        },
        { signal }
      );
    }

    container.addEventListener(
      "click",
      (ev) => {
        const logSevBtn = ev.target.closest("[data-log-sev]");
        if (logSevBtn) {
          this._logSeverity = logSevBtn.getAttribute("data-log-sev") || "";
          container.querySelectorAll("[data-log-sev]").forEach((btn) => {
            btn.classList.toggle("active", btn === logSevBtn);
          });
          this._fetchRouterLogs(container);
          return;
        }

        const filterBtn = ev.target.closest("[data-net-filter]");
        if (filterBtn) {
          this._filter = filterBtn.getAttribute("data-net-filter") || "all";
          container.querySelectorAll("[data-net-filter]").forEach((btn) => {
            btn.classList.toggle("active", btn === filterBtn);
          });
          if (this._lastData) {
            this._renderDevices(container, this._lastData.devices || []);
          }
          return;
        }

        const editBtn = ev.target.closest("[data-net-edit]");
        if (editBtn && this._lastData && dialog) {
          const mac = editBtn.getAttribute("data-net-edit");
          const dev = (this._lastData.devices || []).find((d) => d.mac === mac);
          if (!dev) return;
          this._editingMac = mac;
          container.querySelector("#netEditMeta").textContent = `${dev.ip} / ${dev.mac}${dev.vendor ? ` / ${dev.vendor}` : ""}`;
          container.querySelector("#netEditNickname").value = dev.nickname || "";
          container.querySelector("#netEditKnown").checked = Boolean(dev.known);
          dialog.showModal();
        }
      },
      { signal }
    );

    const form = container.querySelector("#netDeviceForm");
    if (form && dialog) {
      form.addEventListener(
        "submit",
        async (ev) => {
          ev.preventDefault();
          if (!this._editingMac) return;
          const nickname = container.querySelector("#netEditNickname").value.trim();
          const known = Boolean(container.querySelector("#netEditKnown").checked);
          const saveBtn = container.querySelector("#netEditSaveBtn");
          await withButtonLoading(saveBtn, "Salvando...", async () => {
            try {
              await api.updateNetworkDevice(this._editingMac, { nickname, known });
              dialog.close();
              showToast({
                type: "ok",
                title: "Dispositivo atualizado",
                message: nickname ? `${nickname} salvo.` : `${this._editingMac} atualizado.`,
              });
              await fetchNetworkOnce();
            } catch (err) {
              showToast({
                type: "danger",
                title: "Falha ao salvar dispositivo",
                message: err.message,
              });
            }
          });
        },
        { signal }
      );
    }

    this._fetchRouterLogs(container);
  },

  async _fetchRouterLogs(container) {
    if (this._routerLogsInFlight || !this._abortCtrl) return;
    this._routerLogsInFlight = true;
    try {
      const data = await api.getRouterLogs({
        limit: 100,
        severity: this._logSeverity,
        q: this._logQuery.trim(),
      });
      if (!this._abortCtrl) return;
      this._renderRouterLogs(container, data);
    } catch (err) {
      if (!this._abortCtrl) return;
      const slot = container.querySelector("#netRouterLogsSlot");
      if (slot && !slot.querySelector(".table-scroll")) {
        slot.innerHTML = `
          <div class="empty-state">
            ${iconSvg("alert-circle", 26)}
            <div class="empty-title">Erro ao carregar logs do roteador</div>
            <div class="empty-desc">${escapeHtml(err.message)}</div>
          </div>
        `;
      }
    } finally {
      this._routerLogsInFlight = false;
    }
  },

  _renderRouterLogs(container, data) {
    const badge = container.querySelector("#netSyslogBadge");
    const title = container.querySelector("#netRouterLogTitle");
    const slot = container.querySelector("#netRouterLogsSlot");
    if (!slot) return;

    const recv = data && data.receiver ? data.receiver : {};
    const port = recv.port || 5140;
    const count = Number(recv.received_count || 0);
    if (title) {
      title.textContent = `Logs do Roteador (Syslog UDP :${port})`;
    }
    if (badge) {
      if (recv.listening) {
        badge.className = "badge badge-ok";
        badge.innerHTML = `<span class="dot dot-ok"></span><span class="mono">Escutando :${escapeHtml(port)} (${count})</span>`;
      } else {
        badge.className = "badge badge-warn";
        badge.innerHTML = `<span class="dot dot-warn"></span><span>Inativo</span>`;
      }
    }

    const logs = Array.isArray(data && data.logs) ? data.logs : [];
    const hasFilter = Boolean(this._logSeverity || this._logQuery.trim());

    if (logs.length === 0) {
      const emptyHtml = hasFilter
        ? `
          <div class="empty-state">
            ${iconSvg("search", 26)}
            <div class="empty-title">Nenhum log corresponde ao filtro</div>
            <div class="empty-desc">Ajuste a busca ou o filtro de severidade para visualizar outros registros.</div>
          </div>
        `
        : `
          <div class="empty-state">
            ${iconSvg("terminal", 26)}
            <div class="empty-title">Aguardando logs do roteador</div>
            <div class="empty-desc">Ative em "Admin &gt; Log do sistema" no roteador (Modo Remote/Both -&gt; 192.168.1.107:${escapeHtml(port)}).</div>
          </div>
        `;
      if (this._lastRouterLogsHtml !== emptyHtml) {
        this._lastRouterLogsHtml = emptyHtml;
        slot.innerHTML = emptyHtml;
      }
      return;
    }

    const rowsHtml = logs
      .map((entry) => {
        const sm = routerSeverityMeta(entry.severity);
        return `
          <tr>
            <td class="mono" style="white-space:nowrap">${escapeHtml(fmtDateTime(entry.ts))}</td>
            <td><span class="badge ${sm.cls}">${sm.label}</span></td>
            <td class="mono" title="${escapeHtml(entry.tag)}">${escapeHtml(entry.tag)}</td>
            <td class="mono" style="white-space:normal;max-width:460px;word-break:break-word">${escapeHtml(entry.message)}</td>
            <td class="mono" style="color:var(--text-muted);white-space:nowrap">${escapeHtml(entry.source_ip)}</td>
          </tr>
        `;
      })
      .join("");

    if (this._lastRouterLogsHtml === rowsHtml && slot.querySelector(".table-scroll tbody")) {
      return;
    }

    const existingScroll = slot.querySelector(".table-scroll");
    const existingTbody = existingScroll ? existingScroll.querySelector("tbody") : null;
    if (existingScroll && existingTbody) {
      const prevTop = existingScroll.scrollTop;
      const prevLeft = existingScroll.scrollLeft;
      this._lastRouterLogsHtml = rowsHtml;
      existingTbody.innerHTML = rowsHtml;
      existingScroll.scrollTop = prevTop;
      existingScroll.scrollLeft = prevLeft;
      return;
    }

    this._lastRouterLogsHtml = rowsHtml;
    slot.innerHTML = `
      <div class="table-scroll" style="max-height:320px">
        <table class="data-table">
          <thead>
            <tr>
              <th>Data / Hora</th>
              <th>Nivel</th>
              <th>Tag</th>
              <th>Mensagem</th>
              <th>Origem</th>
            </tr>
          </thead>
          <tbody>
            ${rowsHtml}
          </tbody>
        </table>
      </div>
    `;
  },

  _renderDevices(container, devices) {
    const slot = container.querySelector("#netDevicesSlot");
    const countEl = container.querySelector("#netFilteredCount");
    if (!slot) return;

    const q = this._query.trim().toLowerCase();
    const filtered = devices.filter((d) => {
      if (this._filter === "online" && !d.online) return false;
      if (this._filter === "unknown" && d.known) return false;
      if (!q) return true;
      return (
        String(d.nickname || "").toLowerCase().includes(q) ||
        String(d.ip || "").toLowerCase().includes(q) ||
        String(d.mac || "").toLowerCase().includes(q) ||
        String(d.vendor || "").toLowerCase().includes(q)
      );
    });

    if (countEl) {
      countEl.textContent = `${filtered.length} exibidos`;
    }

    if (filtered.length === 0) {
      const emptyHtml = `
        <div class="empty-state">
          ${iconSvg("wifi", 26)}
          <div class="empty-title">Nenhum dispositivo encontrado</div>
          <div class="empty-desc">Execute uma varredura ou ajuste os filtros para visualizar dispositivos da rede.</div>
        </div>
      `;
      if (this._lastDevicesHtml !== emptyHtml) {
        this._lastDevicesHtml = emptyHtml;
        slot.innerHTML = emptyHtml;
      }
      return;
    }

    const rowsHtml = filtered
      .map((d) => {
        const name = d.nickname || d.vendor || "Sem identificacao";
        const subVendor = d.nickname && d.vendor ? d.vendor : "";
        const statusBadge = d.online
          ? `<span class="badge badge-ok"><span class="dot dot-ok"></span><span>Online</span></span>`
          : `<span class="badge badge-neutral"><span class="dot"></span><span>Offline</span></span>`;
        const trustBadge = d.known
          ? ""
          : `<span class="badge badge-warn" style="margin-left:4px">Desconhecido</span>`;
        return `
                  <tr style="height:56px">
                    <td title="${escapeHtml(name)}">
                      <div class="truncate" style="font-weight:550">${escapeHtml(name)}</div>
                      ${
                        subVendor
                          ? `<div class="truncate" style="font-size:var(--fs-12);color:var(--text-muted)">${escapeHtml(subVendor)}</div>`
                          : ""
                      }
                    </td>
                    <td>
                      <div class="mono" style="font-size:var(--fs-13)">${escapeHtml(d.ip)}</div>
                      <div class="mono" style="font-size:var(--fs-12);color:var(--text-muted)">${escapeHtml(d.mac)}</div>
                    </td>
                    <td>${statusBadge}${trustBadge}</td>
                    <td class="mono" title="${escapeHtml(fmtDateTime(d.last_seen))}">${escapeHtml(fmtRelativeSeen(d.last_seen))}</td>
                    <td style="text-align:right">
                      <button
                        type="button"
                        class="btn btn-secondary"
                        style="height:30px;padding:0 10px;font-size:var(--fs-12)"
                        data-net-edit="${escapeHtml(d.mac)}"
                      >
                        Editar
                      </button>
                    </td>
                  </tr>
                `;
      })
      .join("");

    if (this._lastDevicesHtml === rowsHtml && slot.querySelector(".table-scroll tbody")) {
      return;
    }

    const existingTableScroll = slot.querySelector(".table-scroll");
    const existingTbody = existingTableScroll ? existingTableScroll.querySelector("tbody") : null;
    if (existingTableScroll && existingTbody) {
      const prevTop = existingTableScroll.scrollTop;
      const prevLeft = existingTableScroll.scrollLeft;
      this._lastDevicesHtml = rowsHtml;
      existingTbody.innerHTML = rowsHtml;
      existingTableScroll.scrollTop = prevTop;
      existingTableScroll.scrollLeft = prevLeft;
      return;
    }

    const nextHtml = `
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>Dispositivo</th>
              <th>IP / MAC</th>
              <th>Status</th>
              <th>Visto</th>
              <th style="text-align:right">Acao</th>
            </tr>
          </thead>
          <tbody>
            ${rowsHtml}
          </tbody>
        </table>
      </div>
    `;

    this._lastDevicesHtml = rowsHtml;
    slot.innerHTML = nextHtml;
  },

  _renderOutages(container, outages) {
    const slot = container.querySelector("#netOutagesSlot");
    const countEl = container.querySelector("#netOutagesCount");
    if (!slot) return;
    if (countEl) {
      countEl.textContent = String(outages.length);
    }
    if (!outages.length) {
      slot.innerHTML = `
        <div class="empty-state">
          ${iconSvg("shield-check", 26)}
          <div class="empty-title">Nenhuma queda registrada</div>
          <div class="empty-desc">A conexao externa permaneceu estavel desde o inicio do monitoramento.</div>
        </div>
      `;
      return;
    }

    slot.innerHTML = `
      <div class="net-outage-list">
        ${outages
          .map((o) => {
            const active = o.ended_at === null || o.ended_at === undefined;
            const badge = active
              ? `<span class="badge badge-danger"><span class="dot dot-danger"></span><span>Em andamento</span></span>`
              : `<span class="badge badge-neutral mono">${escapeHtml(fmtDuration(o.duration_sec))}</span>`;
            return `
              <div class="net-outage-item">
                <div class="net-outage-top">
                  <span class="mono" style="font-size:var(--fs-12);font-weight:600">${escapeHtml(fmtDateTime(o.started_at))}</span>
                  ${badge}
                </div>
                <div class="net-outage-detail">${escapeHtml(o.detail || "Sem resposta TCP externa")}</div>
                ${
                  !active
                    ? `<div class="mono" style="font-size:11px;color:var(--text-faint)">Retorno: ${escapeHtml(fmtDateTime(o.ended_at))}</div>`
                    : ""
                }
              </div>
            `;
          })
          .join("")}
      </div>
    `;
  },

  _renderSpeedTests(container, tests) {
    const slot = container.querySelector("#netSpeedSlot");
    const sumEl = container.querySelector("#netSpeedSummary");
    if (!slot) return;

    if (!tests.length) {
      if (sumEl) sumEl.textContent = "Sem medicoes ainda";
      slot.innerHTML = `
        <div class="empty-state">
          ${iconSvg("activity", 26)}
          <div class="empty-title">Nenhuma parcial de velocidade registrada</div>
          <div class="empty-desc">O teste roda automaticamente a cada 1 hora ou clicando em Testar velocidade.</div>
        </div>
      `;
      return;
    }

    const validDl = tests.map((t) => t.download_mbps).filter((v) => typeof v === "number");
    const validUl = tests.map((t) => t.upload_mbps).filter((v) => typeof v === "number");
    const avgDl = validDl.length
      ? (validDl.reduce((a, b) => a + b, 0) / validDl.length).toFixed(1)
      : "--";
    const avgUl = validUl.length
      ? (validUl.reduce((a, b) => a + b, 0) / validUl.length).toFixed(1)
      : "--";
    if (sumEl) {
      sumEl.textContent = `Media: Down ${avgDl} Mbps / Up ${avgUl} Mbps (${tests.length} parciais)`;
    }

    const rowsHtml = tests
      .map((t) => {
        const dl = typeof t.download_mbps === "number" ? `${t.download_mbps.toFixed(2)} Mbps` : "--";
        const ul = typeof t.upload_mbps === "number" ? `${t.upload_mbps.toFixed(2)} Mbps` : "--";
        const ping = typeof t.ping_ms === "number" ? `${t.ping_ms.toFixed(1)} ms` : "--";
        const status = t.error
          ? `<span class="badge badge-danger" title="${escapeHtml(t.error)}">Erro</span>`
          : `<span class="badge badge-ok">OK</span>`;
        return `
          <tr>
            <td class="mono">${escapeHtml(fmtDateTime(t.ts))}</td>
            <td class="mono" style="font-weight:600">${escapeHtml(dl)}</td>
            <td class="mono">${escapeHtml(ul)}</td>
            <td class="mono">${escapeHtml(ping)}</td>
            <td class="mono" style="color:var(--text-muted)">${escapeHtml(t.server || "Cloudflare")}</td>
            <td>${status}</td>
          </tr>
        `;
      })
      .join("");

    const existingScroll = slot.querySelector(".table-scroll");
    const existingTbody = existingScroll ? existingScroll.querySelector("tbody") : null;
    if (existingScroll && existingTbody) {
      const prevTop = existingScroll.scrollTop;
      existingTbody.innerHTML = rowsHtml;
      existingScroll.scrollTop = prevTop;
      return;
    }

    slot.innerHTML = `
      <div class="table-scroll" style="max-height:260px">
        <table class="data-table">
          <thead>
            <tr>
              <th>Data / Hora</th>
              <th>Download</th>
              <th>Upload</th>
              <th>Ping</th>
              <th>Servidor</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            ${rowsHtml}
          </tbody>
        </table>
      </div>
    `;
  },

  _renderAll(container, data) {
    const badge = container.querySelector("#netSubnetBadge");
    if (badge) {
      const label = data.interface ? `${data.subnet} (${data.interface})` : data.subnet || "LAN";
      badge.innerHTML = `<span class="dot dot-ok"></span><span class="mono">${escapeHtml(label)}</span>`;
    }

    const inet = data.internet || {};
    const inetDot = container.querySelector("#netInetDot");
    const inetVal = container.querySelector("#netInetVal");
    const inetSub = container.querySelector("#netInetSub");
    if (inet.online === true) {
      if (inetDot) inetDot.className = "dot dot-ok";
      if (inetVal) inetVal.textContent = "Online";
      if (inetSub) {
        const lat = inet.latency_ms !== null && inet.latency_ms !== undefined ? `${inet.latency_ms} ms` : "--";
        inetSub.textContent = `Latencia ${lat} (${inet.target || "TCP"})`;
      }
    } else if (inet.online === false) {
      if (inetDot) inetDot.className = "dot dot-danger";
      if (inetVal) inetVal.textContent = "Offline";
      if (inetSub) inetSub.textContent = "Sem conectividade externa";
    } else {
      if (inetDot) inetDot.className = "dot";
      if (inetVal) inetVal.textContent = MISSING;
      if (inetSub) inetSub.textContent = "Verificando...";
    }

    const sum = data.summary || { total: 0, online: 0, offline: 0, known_online: 0, unknown_online: 0 };
    const onlineEl = container.querySelector("#netOnlineVal");
    const onlineSub = container.querySelector("#netOnlineSub");
    const unknownEl = container.querySelector("#netUnknownVal");
    const totalEl = container.querySelector("#netTotalVal");
    const scanSub = container.querySelector("#netLastScanSub");
    if (onlineEl) onlineEl.textContent = String(sum.online);
    if (onlineSub) onlineSub.textContent = `${sum.known_online} conhecidos / ${sum.offline} offline`;
    if (unknownEl) unknownEl.textContent = String(sum.unknown_online);
    if (totalEl) totalEl.textContent = String(sum.total);
    if (scanSub) scanSub.textContent = `Ultimo scan: ${fmtDateTime(data.last_scan)}`;

    this._renderDevices(container, Array.isArray(data.devices) ? data.devices : []);
    this._renderOutages(container, Array.isArray(data.outages) ? data.outages : []);
    this._renderSpeedTests(container, Array.isArray(data.speed_tests) ? data.speed_tests : []);
  },

  update(container, state, topic) {
    if (topic === "stats" && this._lastData) {
      return;
    }
    const dialog = container.querySelector("#netDeviceDialog");
    if (dialog && dialog.open) {
      return;
    }
    if (topic === "network") {
      this._fetchRouterLogs(container);
    }
    if (state.networkData) {
      this._lastData = state.networkData;
      this._renderAll(container, state.networkData);
      return;
    }
    if (state.networkError) {
      const slot = container.querySelector("#netDevicesSlot");
      if (slot) {
        slot.innerHTML = `
          <div class="empty-state">
            ${iconSvg("alert-circle", 26)}
            <div class="empty-title">Erro ao carregar rede</div>
            <div class="empty-desc">${escapeHtml(state.networkError)}</div>
          </div>
        `;
      }
    }
  },
};
