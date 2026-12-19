/* Route #/sistemas: Overview KPIs, Managed Docker Compose Projects, Systemd Services, Network, Containers, and Sortable Processes */

import { api } from "../api.js";
import { renderGaugeSvg } from "../charts/gauge.js";
import { renderSparklineSvg } from "../charts/sparkline.js";
import { refreshActiveView } from "../store.js";
import { withButtonLoading } from "../ui/button-loading.js";
import {
  DEG_C,
  MISSING,
  escapeHtml,
  fmtBytes,
  fmtNum,
  fmtRate,
  isValidNum,
  tempSeverity,
  thresholdTone,
  updateNumericText,
} from "../ui/format.js";
import { iconSvg } from "../ui/icons.js";
import { showToast } from "../ui/toast.js";

let procSort = { key: "mem", dir: "desc" };
let lastProjectsSig = "";

function renderSkeleton() {
  return `
    <div class="bento-grid mobile-kpi-2col">
      ${Array.from({ length: 4 })
        .map(
          () => `
        <div class="card span-3">
          <div class="skeleton sk-title"></div>
          <div class="skeleton sk-metric"></div>
          <div class="skeleton sk-bar"></div>
        </div>`
        )
        .join("")}
    </div>
    <div class="bento-grid" style="margin-top:16px">
      <div class="card span-8"><div class="skeleton sk-title"></div><div class="skeleton sk-box"></div></div>
      <div class="card span-4"><div class="skeleton sk-title"></div><div class="skeleton sk-box"></div></div>
    </div>
  `;
}

function serviceStatusMeta(status) {
  if (status === "active") return { cls: "badge-ok", dot: "dot-ok", label: "Rodando" };
  if (status === "activating") return { cls: "badge-warn", dot: "dot-warn", label: "Iniciando" };
  if (status === "failed") return { cls: "badge-danger", dot: "dot-danger", label: "Erro" };
  if (status === "inactive") return { cls: "badge-neutral", dot: "dot", label: "Parado" };
  return { cls: "badge-neutral", dot: "dot", label: "Indisponível" };
}

function projectStatusMeta(proj) {
  if (proj.status === "running") {
    return {
      cls: "badge-ok",
      dot: "dot-ok",
      label: `Rodando (${proj.running}/${proj.total})`,
    };
  }
  if (proj.status === "partial") {
    return {
      cls: "badge-warn",
      dot: "dot-warn",
      label: `Parcial (${proj.running}/${proj.total})`,
    };
  }
  return { cls: "badge-neutral", dot: "dot", label: "Parado" };
}

export const sistemasView = {
  mount(container) {
    lastProjectsSig = "";
    container.innerHTML = `
      <div class="page-header">
        <div class="page-heading">
          <h1 class="page-title">Sistemas e Serviços</h1>
          <p class="page-subtitle">Orquestração de stacks Docker Compose, serviços systemd, containers e processos ativos.</p>
        </div>
        <div class="page-actions">
          <span class="badge badge-neutral" id="sysScreenBadge">
            <span class="dot"></span>
            <span>Tela: ${MISSING}</span>
          </span>
          <a href="#/logs" class="btn btn-secondary">
            ${iconSvg("terminal", 16)}
            <span>Inspecionar Logs</span>
          </a>
        </div>
      </div>

      <div id="sysBody">${renderSkeleton()}</div>
    `;

    container.addEventListener("click", async (ev) => {
      const projBtn = ev.target.closest("[data-proj-action]");
      if (projBtn) {
        const pid = projBtn.getAttribute("data-proj-id");
        const pname = projBtn.getAttribute("data-proj-name") || pid;
        const action = projBtn.getAttribute("data-proj-action");
        const verb = action === "start" ? "Iniciando..." : "Parando...";
        await withButtonLoading(projBtn, verb, async () => {
          try {
            await api.controlProject(pid, action);
            showToast({
              type: "ok",
              title: action === "start" ? "Projeto iniciado" : "Projeto interrompido",
              message: `${pname} atualizado com sucesso.`,
            });
          } catch (err) {
            showToast({
              type: "danger",
              title: `Falha ao controlar ${pname}`,
              message: err.message,
            });
          } finally {
            await refreshActiveView();
          }
        });
        return;
      }

      const sortBtn = ev.target.closest("[data-proc-sort]");
      if (sortBtn) {
        const key = sortBtn.getAttribute("data-proc-sort");
        if (procSort.key === key) {
          procSort.dir = procSort.dir === "desc" ? "asc" : "desc";
        } else {
          procSort.key = key;
          procSort.dir = key === "name" ? "asc" : "desc";
        }
        if (this._lastState) {
          this._renderProcesses(container, this._lastState.stats);
        }
        return;
      }

      const retryBtn = ev.target.closest("[data-sys-retry]");
      if (retryBtn) {
        await withButtonLoading(retryBtn, "Atualizando...", () => refreshActiveView());
      }
    });
  },

  _ensureShell(bodyEl) {
    if (bodyEl.querySelector("#sysGridMounted")) return;
    bodyEl.innerHTML = `
      <div id="sysGridMounted">
        <div class="bento-grid mobile-kpi-2col stagger-grid">
          <section class="card card-interactive span-3" aria-label="Resumo de CPU">
            <div class="card-head">
              <span class="section-label">Processador</span>
            </div>
            <div class="kpi-card-body">
              <div class="metric-hero">
                <span class="metric-value metric-value-lg" id="sysCpuVal">${MISSING}</span>
                <span class="metric-unit">%</span>
              </div>
              <div id="sysCpuGauge"></div>
            </div>
            <div class="kpi-meta-line mono truncate" id="sysLoadSub">Load ${MISSING}</div>
            <div class="sparkline-slot" id="sysCpuSpark"></div>
          </section>

          <section class="card card-interactive span-3" aria-label="Resumo de Memória RAM">
            <div class="card-head">
              <span class="section-label">Memória RAM</span>
            </div>
            <div class="kpi-card-body">
              <div class="metric-hero">
                <span class="metric-value metric-value-lg" id="sysRamVal">${MISSING}</span>
                <span class="metric-unit">%</span>
              </div>
              <div id="sysRamGauge"></div>
            </div>
            <div class="kpi-meta-line mono truncate" id="sysRamSub">${MISSING}</div>
            <div class="sparkline-slot" id="sysRamSpark"></div>
          </section>

          <section class="card card-interactive span-3" aria-label="Resumo Térmico">
            <div class="card-head">
              <span class="section-label">Temperatura</span>
              <span id="sysTempDot" class="dot" title="Estado térmico"></span>
            </div>
            <div class="kpi-card-body">
              <div class="metric-hero">
                <span class="metric-value metric-value-lg" id="sysTempVal">${MISSING}</span>
                <span class="metric-unit">${DEG_C}</span>
              </div>
              <div id="sysTempGauge"></div>
            </div>
            <div class="kpi-meta-line truncate" id="sysTempSub">${MISSING}</div>
            <div class="sparkline-slot" id="sysTempSpark"></div>
          </section>

          <section class="card card-interactive span-3" aria-label="Resumo de Energia">
            <div class="card-head">
              <span class="section-label">Energia</span>
            </div>
            <div class="kpi-card-body">
              <div class="metric-hero">
                <span class="metric-value metric-value-lg" id="sysPowerVal">${MISSING}</span>
                <span class="metric-unit">W</span>
              </div>
              <div id="sysPowerGauge"></div>
            </div>
            <div class="kpi-meta-line mono truncate" id="sysPowerSource">RAPL</div>
            <div class="sparkline-slot" id="sysPowerSpark"></div>
          </section>
        </div>

        <div class="bento-grid stagger-grid" style="margin-top:16px">
          <section class="card span-8" aria-label="Projetos Docker Compose">
            <div class="card-head">
              <div>
                <div class="section-label">Aplicações</div>
                <h2 class="card-title">Projetos Gerenciados</h2>
              </div>
              <span class="badge badge-neutral" id="sysProjSummary"><span class="dot"></span><span>0 ativos</span></span>
            </div>
            <div id="sysProjectsSlot"></div>
          </section>

          <section class="card span-4" aria-label="Serviços e Rede">
            <div class="card-head">
              <div>
                <div class="section-label">Infraestrutura</div>
                <h2 class="card-title">Serviços e Conectividade</h2>
              </div>
            </div>
            <div class="kv-list" id="sysServicesSlot"></div>
            <div class="section-label" style="margin-top:16px;margin-bottom:8px">Endereços e Rede</div>
            <div class="kv-list" id="sysNetSlot"></div>
          </section>
        </div>

        <div class="bento-grid stagger-grid" style="margin-top:16px">
          <section class="card span-5" aria-label="Containers Docker">
            <div class="card-head">
              <div>
                <div class="section-label">Runtime</div>
                <h2 class="card-title">Containers Docker</h2>
              </div>
              <span class="card-sub mono" id="sysContainersCount">0</span>
            </div>
            <div id="sysContainersSlot"></div>
          </section>

          <section class="card span-7" aria-label="Top Processos">
            <div class="card-head">
              <div>
                <div class="section-label">Sistema Operacional</div>
                <h2 class="card-title">Processos por Uso de Memória</h2>
              </div>
              <span class="card-sub">Ordenação clicável</span>
            </div>
            <div id="sysProcessesSlot"></div>
          </section>
        </div>
      </div>
    `;
  },

  _renderProcesses(container, d) {
    const slot = container.querySelector("#sysProcessesSlot");
    if (!slot) return;
    const procs = Array.isArray(d.processes) ? [...d.processes] : [];
    if (procs.length === 0) {
      slot.innerHTML = `
        <div class="empty-state">
          ${iconSvg("cpu", 26)}
          <div class="empty-title">Lista de processos indisponível</div>
          <div class="empty-desc">O utilitário ps não retornou processos neste sistema operacional.</div>
          <button type="button" class="btn btn-secondary" data-sys-retry="1">
            ${iconSvg("refresh", 16)}<span>Tentar novamente</span>
          </button>
        </div>
      `;
      return;
    }

    procs.sort((a, b) => {
      let cmp = 0;
      if (procSort.key === "name") {
        cmp = String(a.name || "").localeCompare(String(b.name || ""));
      } else if (procSort.key === "pid") {
        cmp = Number(a.pid || 0) - Number(b.pid || 0);
      } else if (procSort.key === "cpu") {
        cmp = Number(a.cpu || 0) - Number(b.cpu || 0);
      } else {
        cmp = Number(a.mem || 0) - Number(b.mem || 0);
      }
      return procSort.dir === "asc" ? cmp : -cmp;
    });

    const sortIcon = (col) => {
      if (procSort.key !== col) return iconSvg("arrow-up-down", 14);
      return procSort.dir === "asc" ? iconSvg("arrow-up", 14) : iconSvg("arrow-down", 14);
    };

    const thBtn = (col, label) => `
      <button type="button" class="th-sort-btn ${procSort.key === col ? "sorted" : ""}" data-proc-sort="${col}">
        <span>${label}</span>
        ${sortIcon(col)}
      </button>
    `;

    slot.innerHTML = `
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>${thBtn("name", "Processo")}</th>
              <th class="num">${thBtn("pid", "PID")}</th>
              <th class="num">${thBtn("cpu", "CPU %")}</th>
              <th class="num">${thBtn("mem", "RAM %")}</th>
            </tr>
          </thead>
          <tbody>
            ${procs
              .map(
                (p) => `
              <tr>
                <td title="${escapeHtml(p.name)}">${escapeHtml(p.name)}</td>
                <td class="num">${escapeHtml(p.pid)}</td>
                <td class="num">${isValidNum(p.cpu) ? p.cpu.toFixed(1) : MISSING}</td>
                <td class="num">${isValidNum(p.mem) ? p.mem.toFixed(1) : MISSING}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `;
  },

  update(container, state) {
    this._lastState = state;
    const bodyEl = container.querySelector("#sysBody");
    if (!bodyEl) return;

    if (state.statsLoading && !state.stats) {
      return;
    }

    if (state.statsError && !state.stats) {
      bodyEl.innerHTML = `
        <div class="card">
          <div class="empty-state">
            ${iconSvg("alert-circle", 30)}
            <div class="empty-title">Não foi possível carregar a telemetria</div>
            <div class="empty-desc">${escapeHtml(state.statsError)}</div>
            <button type="button" class="btn btn-primary" data-sys-retry="1">
              ${iconSvg("refresh", 16)}<span>Tentar novamente</span>
            </button>
          </div>
        </div>
      `;
      return;
    }

    const d = state.stats;
    if (!d) return;

    this._ensureShell(bodyEl);

    // Screen badge in page header
    const scrBadge = container.querySelector("#sysScreenBadge");
    if (scrBadge) {
      if (d.screen === "on") {
        scrBadge.className = "badge badge-ok";
        scrBadge.innerHTML = `<span class="dot dot-ok"></span><span>Tela: Acesa</span>`;
      } else if (d.screen === "off") {
        scrBadge.className = "badge badge-warn";
        scrBadge.innerHTML = `<span class="dot dot-warn"></span><span>Tela: Apagada</span>`;
      } else {
        scrBadge.className = "badge badge-neutral";
        scrBadge.innerHTML = `<span class="dot"></span><span>Tela: ${MISSING}</span>`;
      }
    }

    // KPI 1: CPU
    const cpuTxt = fmtNum(d.cpu_percent, 1) ?? MISSING;
    updateNumericText(container.querySelector("#sysCpuVal"), cpuTxt);
    const loadEl = container.querySelector("#sysLoadSub");
    if (loadEl) {
      loadEl.textContent =
        Array.isArray(d.load_avg) && d.load_avg.length
          ? `Load ${d.load_avg.join(" / ")}`
          : `Load ${MISSING}`;
    }
    const cpuGaugeEl = container.querySelector("#sysCpuGauge");
    if (cpuGaugeEl) {
      cpuGaugeEl.innerHTML = renderGaugeSvg({
        percent: d.cpu_percent,
        tone: thresholdTone(d.cpu_percent),
      });
    }
    const cpuSparkEl = container.querySelector("#sysCpuSpark");
    if (cpuSparkEl) {
      cpuSparkEl.innerHTML = renderSparklineSvg(state.spark.cpu, {
        color: "#3DD6C6",
        minFloor: 0,
        maxCeil: 100,
      });
    }

    // KPI 2: RAM
    const mem = d.memory || {};
    const ramTxt = fmtNum(mem.ram_percent, 1) ?? MISSING;
    updateNumericText(container.querySelector("#sysRamVal"), ramTxt);
    const ramSub = container.querySelector("#sysRamSub");
    if (ramSub) {
      ramSub.textContent =
        isValidNum(mem.ram_used) && isValidNum(mem.ram_total)
          ? `${fmtBytes(mem.ram_used)} / ${fmtBytes(mem.ram_total)}`
          : MISSING;
    }
    const ramGaugeEl = container.querySelector("#sysRamGauge");
    if (ramGaugeEl) {
      ramGaugeEl.innerHTML = renderGaugeSvg({
        percent: mem.ram_percent,
        tone: thresholdTone(mem.ram_percent, 70, 88),
      });
    }
    const ramSparkEl = container.querySelector("#sysRamSpark");
    if (ramSparkEl) {
      ramSparkEl.innerHTML = renderSparklineSvg(state.spark.ram, {
        color: "#60A5FA",
        minFloor: 0,
        maxCeil: 100,
      });
    }

    // KPI 3: Temperature
    const firstThermal = Array.isArray(d.thermals) && d.thermals.length ? d.thermals[0] : null;
    const mainTemp = firstThermal ? firstThermal.temp_c : null;
    updateNumericText(container.querySelector("#sysTempVal"), fmtNum(mainTemp, 1) ?? MISSING);
    const sev = tempSeverity(mainTemp);
    const tempDot = container.querySelector("#sysTempDot");
    if (tempDot) {
      const dCls =
        sev.tone === "ok"
          ? "dot dot-ok"
          : sev.tone === "warn"
          ? "dot dot-warn"
          : sev.tone === "danger"
          ? "dot dot-danger"
          : "dot";
      tempDot.className = dCls;
    }
    const tempSub = container.querySelector("#sysTempSub");
    if (tempSub) {
      tempSub.textContent = firstThermal
        ? `${sev.label} (${firstThermal.name})`
        : `Zona térmica: ${sev.label}`;
    }
    const tempGauge = container.querySelector("#sysTempGauge");
    if (tempGauge) {
      const pct = isValidNum(mainTemp) ? Math.min(100, Math.max(0, ((mainTemp - 20) / 80) * 100)) : null;
      tempGauge.innerHTML = renderGaugeSvg({
        percent: pct,
        centerText: isValidNum(mainTemp) ? `${Math.round(mainTemp)}${DEG_C}` : MISSING,
        tone: sev.tone === "ok" ? "ok" : sev.tone,
      });
    }
    const tempSparkEl = container.querySelector("#sysTempSpark");
    if (tempSparkEl) {
      tempSparkEl.innerHTML = renderSparklineSvg(state.spark.temp, {
        color: sev.tone === "danger" ? "#F87171" : sev.tone === "warn" ? "#FBBF24" : "#3DD6C6",
        minFloor: 25,
        maxCeil: 90,
      });
    }

    // KPI 4: Power
    const pw = d.power || {};
    const wattsShown = isValidNum(pw.est_total_watts) ? pw.est_total_watts : pw.cpu_watts;
    updateNumericText(container.querySelector("#sysPowerVal"), fmtNum(wattsShown, 1) ?? MISSING);
    const pwSource = container.querySelector("#sysPowerSource");
    if (pwSource) {
      if (isValidNum(pw.cpu_watts) && isValidNum(pw.est_month_brl)) {
        pwSource.textContent = `CPU ${pw.cpu_watts.toFixed(1)}W - R$ ${pw.est_month_brl.toFixed(2)}/mês`;
      } else if (isValidNum(pw.cpu_watts)) {
        pwSource.textContent = `Pacote CPU ${pw.cpu_watts.toFixed(2)} W`;
      } else {
        pwSource.textContent = "Sensor RAPL ausente";
      }
    }
    const pwGauge = container.querySelector("#sysPowerGauge");
    if (pwGauge) {
      const pct = isValidNum(wattsShown) ? Math.min(100, (wattsShown / 35) * 100) : null;
      pwGauge.innerHTML = renderGaugeSvg({
        percent: pct,
        centerText: isValidNum(wattsShown) ? `${Math.round(wattsShown)}W` : MISSING,
        tone: "ok",
      });
    }
    const pwSparkEl = container.querySelector("#sysPowerSpark");
    if (pwSparkEl) {
      pwSparkEl.innerHTML = renderSparklineSvg(state.spark.watts, {
        color: "#4ADE80",
        minFloor: 0,
      });
    }

    // Managed Projects (only re-render when project states change and no button is loading)
    const projects = Array.isArray(d.projects) ? d.projects : [];
    const runningProjs = projects.filter((p) => p.status === "running").length;
    const projSummary = container.querySelector("#sysProjSummary");
    if (projSummary) {
      const cls = runningProjs > 0 ? "badge-ok" : "badge-neutral";
      const dotCls = runningProjs > 0 ? "dot-ok" : "";
      projSummary.className = `badge ${cls}`;
      projSummary.innerHTML = `<span class="dot ${dotCls}"></span><span>${runningProjs}/${projects.length} rodando</span>`;
    }

    const projSlot = container.querySelector("#sysProjectsSlot");
    const hasBusyBtn = projSlot && projSlot.querySelector('[data-loading="1"]');
    const sig = JSON.stringify(projects);
    if (projSlot && !hasBusyBtn && sig !== lastProjectsSig) {
      lastProjectsSig = sig;
      if (projects.length === 0) {
        projSlot.innerHTML = `
          <div class="empty-state">
            ${iconSvg("layers", 28)}
            <div class="empty-title">Nenhum projeto configurado</div>
            <div class="empty-desc">Adicione suas aplicações Docker Compose em projects.json a partir do modelo projects.example.json.</div>
          </div>
        `;
      } else {
        const host = window.location.hostname || "localhost";
        projSlot.innerHTML = `
          <div class="projects-grid">
            ${projects
              .map((p) => {
                const st = projectStatusMeta(p);
                const url = p.port ? `http://${host}:${p.port}` : "";
                return `
                  <article class="project-item">
                    <div class="project-top">
                      <h3 class="project-name truncate" title="${escapeHtml(p.name)}">${escapeHtml(p.name)}</h3>
                      <span class="badge ${st.cls}">
                        <span class="dot ${st.dot}"></span>
                        <span>${escapeHtml(st.label)}</span>
                      </span>
                    </div>
                    <div class="project-endpoint">
                      ${
                        url
                          ? `<span>Porta ${escapeHtml(p.port)}</span><span>/</span><a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" class="truncate" title="${escapeHtml(url)}"><span>Abrir</span>${iconSvg("external-link", 14)}</a>`
                          : `<span>Porta ${MISSING}</span>`
                      }
                    </div>
                    <div class="project-actions">
                      <button
                        type="button"
                        class="btn btn-secondary"
                        data-proj-action="start"
                        data-proj-id="${escapeHtml(p.id)}"
                        data-proj-name="${escapeHtml(p.name)}"
                        ${p.status === "running" ? "disabled" : ""}
                      >
                        ${iconSvg("play", 15)}
                        <span>Iniciar</span>
                      </button>
                      <button
                        type="button"
                        class="btn ${p.status === "stopped" ? "btn-secondary" : "btn-danger"}"
                        data-proj-action="stop"
                        data-proj-id="${escapeHtml(p.id)}"
                        data-proj-name="${escapeHtml(p.name)}"
                        ${p.status === "stopped" ? "disabled" : ""}
                      >
                        ${iconSvg("square", 15)}
                        <span>Parar</span>
                      </button>
                      <a
                        href="#/logs?project=${encodeURIComponent(p.id)}"
                        class="btn btn-secondary"
                        aria-label="Ver logs de ${escapeHtml(p.name)}"
                      >
                        ${iconSvg("terminal", 15)}
                        <span>Logs</span>
                      </a>
                    </div>
                  </article>
                `;
              })
              .join("")}
          </div>
        `;
      }
    }

    // Systemd services
    const svcSlot = container.querySelector("#sysServicesSlot");
    if (svcSlot) {
      const svcs = Array.isArray(d.services) ? d.services : [];
      svcSlot.innerHTML = svcs
        .map((s) => {
          const m = serviceStatusMeta(s.status);
          return `
            <div class="kv-row">
              <span class="kv-key mono">${escapeHtml(s.name)}</span>
              <span class="badge ${m.cls}"><span class="dot ${m.dot}"></span><span>${m.label}</span></span>
            </div>
          `;
        })
        .join("");
    }

    // Network & Tailscale
    const netSlot = container.querySelector("#sysNetSlot");
    if (netSlot) {
      const net = d.network || {};
      const ips = Array.isArray(net.local_ips) && net.local_ips.length ? net.local_ips.join(", ") : MISSING;
      const tsIp = net.tailscale_ip;
      const nio = net.io || {};
      const rxTx =
        isValidNum(nio.rx_bps) || isValidNum(nio.tx_bps)
          ? `${fmtRate(nio.rx_bps)} / ${fmtRate(nio.tx_bps)}`
          : MISSING;
      netSlot.innerHTML = `
        <div class="kv-row">
          <span class="kv-key">IPv4 Local</span>
          <span class="kv-val truncate" title="${escapeHtml(ips)}">${ips === MISSING ? `<span class="val-missing">${MISSING}</span>` : escapeHtml(ips)}</span>
        </div>
        <div class="kv-row">
          <span class="kv-key">Tailscale VPN</span>
          ${
            tsIp
              ? `<span class="badge badge-ok mono"><span class="dot dot-ok"></span><span>${escapeHtml(tsIp)}</span></span>`
              : `<span class="badge badge-neutral"><span class="dot"></span><span>Desconectado</span></span>`
          }
        </div>
        <div class="kv-row">
          <span class="kv-key">Tráfego RX / TX</span>
          <span class="kv-val">${rxTx === MISSING ? `<span class="val-missing">${MISSING}</span>` : escapeHtml(rxTx)}</span>
        </div>
      `;
    }

    // Docker Containers
    const contSlot = container.querySelector("#sysContainersSlot");
    const contCount = container.querySelector("#sysContainersCount");
    const containers = Array.isArray(d.containers) ? d.containers : [];
    if (contCount) {
      contCount.textContent = `${containers.length} total`;
    }
    if (contSlot) {
      if (containers.length === 0) {
        contSlot.innerHTML = `
          <div class="empty-state">
            ${iconSvg("box", 26)}
            <div class="empty-title">Nenhum container ativo</div>
            <div class="empty-desc">O daemon Docker não reportou containers em execução ou instalados neste host.</div>
            <button type="button" class="btn btn-secondary" data-sys-retry="1">
              ${iconSvg("refresh", 16)}<span>Tentar novamente</span>
            </button>
          </div>
        `;
      } else {
        contSlot.innerHTML = `
          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Container / Imagem</th>
                  <th style="text-align:right">Estado</th>
                </tr>
              </thead>
              <tbody>
                ${containers
                  .map((c) => {
                    const running = c.state === "running";
                    const cls = running ? "badge-ok" : "badge-neutral";
                    const dot = running ? "dot-ok" : "";
                    const lbl = running ? "Rodando" : "Parado";
                    return `
                      <tr style="height:52px">
                        <td title="${escapeHtml(c.name)} (${escapeHtml(c.image)})">
                          <div class="mono truncate" style="font-weight:500">${escapeHtml(c.name)}</div>
                          <div class="mono truncate" style="font-size:var(--fs-12);color:var(--text-muted)">${escapeHtml(c.image)}</div>
                        </td>
                        <td style="text-align:right;width:110px">
                          <span class="badge ${cls}" title="${escapeHtml(c.status)}">
                            <span class="dot ${dot}"></span>
                            <span>${lbl}</span>
                          </span>
                        </td>
                      </tr>
                    `;
                  })
                  .join("")}
              </tbody>
            </table>
          </div>
        `;
      }
    }

    // Top Processes
    this._renderProcesses(container, d);
  },
};
