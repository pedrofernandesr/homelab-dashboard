/* Route #/hardware: CPU per-core htop bars, RAM/Swap stacked bars, RAPL power breakdown, 1h/24h interactive charts, S.M.A.R.T., Disks, Thermals, Wi-Fi */

import { renderGaugeSvg } from "../charts/gauge.js";
import { mountLineChart } from "../charts/line-chart.js";
import { renderSparklineSvg } from "../charts/sparkline.js";
import { fetchHistoryOnce, refreshActiveView, setHistoryHours } from "../store.js";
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

let lastHistoryKey = "";

export const hardwareView = {
  mount(container, state) {
    lastHistoryKey = "";
    const curHours = state.historyHours || 1;
    container.innerHTML = `
      <div class="page-header">
        <div class="page-heading">
          <h1 class="page-title">Hardware e Sensores</h1>
          <p class="page-subtitle">Telemetria física de núcleos, domínios Intel RAPL, zonas térmicas, armazenamento S.M.A.R.T. e rádio Wi-Fi.</p>
        </div>
        <div class="page-actions">
          <div class="segmented" role="group" aria-label="Período do histórico">
            <button type="button" class="seg-btn ${curHours === 1 ? "active" : ""}" data-hw-hours="1">1h</button>
            <button type="button" class="seg-btn ${curHours === 24 ? "active" : ""}" data-hw-hours="24">24h</button>
          </div>
        </div>
      </div>

      <div id="hwBody">
        <div class="bento-grid">
          <div class="card span-5"><div class="skeleton sk-title"></div><div class="skeleton sk-box"></div></div>
          <div class="card span-4"><div class="skeleton sk-title"></div><div class="skeleton sk-box"></div></div>
          <div class="card span-3"><div class="skeleton sk-title"></div><div class="skeleton sk-box"></div></div>
        </div>
      </div>
    `;

    container.addEventListener("click", (ev) => {
      const hBtn = ev.target.closest("[data-hw-hours]");
      if (hBtn) {
        const hours = Number(hBtn.getAttribute("data-hw-hours")) === 24 ? 24 : 1;
        setHistoryHours(hours);
      }
      const retryBtn = ev.target.closest("[data-hw-retry]");
      if (retryBtn) {
        refreshActiveView();
      }
    });
  },

  _ensureShell(bodyEl) {
    if (bodyEl.querySelector("#hwGridMounted")) return;
    bodyEl.innerHTML = `
      <div id="hwGridMounted">
        <div class="bento-grid stagger-grid">
          <!-- CPU + Per-Core Vertical Bars -->
          <section class="card span-5" aria-label="Processador e Núcleos">
            <div class="card-head">
              <div>
                <div class="section-label">Processamento</div>
                <h2 class="card-title">CPU e Frequência por Núcleo</h2>
              </div>
              <span class="card-sub mono" id="hwLoadAvg">Load ${MISSING}</span>
            </div>
            <div class="kpi-card-body">
              <div>
                <div class="metric-hero">
                  <span class="metric-value metric-value-lg" id="hwCpuVal">${MISSING}</span>
                  <span class="metric-unit">%</span>
                </div>
                <div class="card-sub" id="hwKernelInfo" style="margin-top:4px">Kernel ${MISSING}</div>
              </div>
              <div id="hwCpuGauge"></div>
            </div>
            <div id="hwCoresSlot"></div>
          </section>

          <!-- RAM & Swap Stacked Bars -->
          <section class="card span-4" aria-label="Memória RAM e Swap">
            <div class="card-head">
              <div>
                <div class="section-label">Memória</div>
                <h2 class="card-title">RAM e Swap</h2>
              </div>
              <span class="card-sub mono" id="hwRamTotal">${MISSING}</span>
            </div>
            <div class="kpi-card-body">
              <div class="metric-hero">
                <span class="metric-value metric-value-lg" id="hwRamVal">${MISSING}</span>
                <span class="metric-unit">%</span>
              </div>
              <div id="hwRamGauge"></div>
            </div>
            <div id="hwMemBarsSlot"></div>
          </section>

          <!-- Intel RAPL Power -->
          <section class="card span-3" aria-label="Energia Intel RAPL">
            <div class="card-head">
              <div>
                <div class="section-label">Consumo</div>
                <h2 class="card-title">Intel RAPL</h2>
              </div>
              <span class="card-sub mono" id="hwPowerBrl">${MISSING}</span>
            </div>
            <div class="metric-hero" style="margin-bottom:12px">
              <span class="metric-value metric-value-lg" id="hwWattsVal">${MISSING}</span>
              <span class="metric-unit">W</span>
            </div>
            <div id="hwRaplSlot"></div>
          </section>
        </div>

        <!-- Historical Time Series (1h / 24h) -->
        <div class="bento-grid stagger-grid" style="margin-top:16px">
          <section class="card span-6" aria-label="Histórico de CPU">
            <div class="card-head">
              <div>
                <div class="section-label">Série Temporal</div>
                <h2 class="card-title">Utilização de CPU (%)</h2>
              </div>
              <span class="card-sub mono hw-period-lbl">1h</span>
            </div>
            <div id="hwChartCpu"></div>
          </section>

          <section class="card span-6" aria-label="Histórico de Temperatura">
            <div class="card-head">
              <div>
                <div class="section-label">Série Temporal e Limiares</div>
                <h2 class="card-title">Temperatura (${DEG_C})</h2>
              </div>
              <span class="card-sub">Zonas: 70 ${DEG_C} atenção / 85 ${DEG_C} crítico</span>
            </div>
            <div id="hwChartTemp"></div>
          </section>

          <section class="card span-6" aria-label="Histórico de Potência">
            <div class="card-head">
              <div>
                <div class="section-label">Série Temporal</div>
                <h2 class="card-title">Potência do Pacote CPU (W)</h2>
              </div>
              <span class="card-sub mono hw-period-lbl">1h</span>
            </div>
            <div id="hwChartWatts"></div>
          </section>

          <section class="card span-6" aria-label="Histórico de RAM">
            <div class="card-head">
              <div>
                <div class="section-label">Série Temporal</div>
                <h2 class="card-title">Uso de Memória RAM (%)</h2>
              </div>
              <span class="card-sub mono hw-period-lbl">1h</span>
            </div>
            <div id="hwChartRam"></div>
          </section>
        </div>

        <!-- Storage/SMART + Thermals/Wi-Fi -->
        <div class="bento-grid stagger-grid" style="margin-top:16px">
          <section class="card span-7" aria-label="Armazenamento, I/O e S.M.A.R.T.">
            <div class="card-head">
              <div>
                <div class="section-label">Armazenamento</div>
                <h2 class="card-title">Partições, I/O em Tempo Real e S.M.A.R.T.</h2>
              </div>
              <span class="card-sub mono" id="hwDiskIoSummary">${MISSING}</span>
            </div>
            <div id="hwSmartSlot" style="margin-bottom:16px"></div>
            <div id="hwDisksSlot"></div>
          </section>

          <section class="card span-5" aria-label="Sensores Térmicos e Wi-Fi">
            <div class="card-head">
              <div>
                <div class="section-label">Sensores Físicos</div>
                <h2 class="card-title">Zonas Térmicas</h2>
              </div>
            </div>
            <div id="hwThermalsSlot" style="margin-bottom:24px"></div>

            <div class="card-head">
              <div>
                <div class="section-label">Interface Sem Fio</div>
                <h2 class="card-title">Rádio Wi-Fi (wlp3s0)</h2>
              </div>
            </div>
            <div id="hwWifiSlot"></div>
          </section>
        </div>
      </div>
    `;
  },

  update(container, state) {
    const bodyEl = container.querySelector("#hwBody");
    if (!bodyEl) return;

    // Sync period toggle buttons
    container.querySelectorAll("[data-hw-hours]").forEach((btn) => {
      const h = Number(btn.getAttribute("data-hw-hours"));
      btn.classList.toggle("active", h === state.historyHours);
    });
    container.querySelectorAll(".hw-period-lbl").forEach((el) => {
      el.textContent = `Janela ${state.historyHours}h`;
    });

    if (state.statsLoading && !state.stats) return;

    if (state.statsError && !state.stats) {
      bodyEl.innerHTML = `
        <div class="card">
          <div class="empty-state">
            ${iconSvg("alert-circle", 30)}
            <div class="empty-title">Telemetria de hardware indisponível</div>
            <div class="empty-desc">${escapeHtml(state.statsError)}</div>
            <button type="button" class="btn btn-primary" data-hw-retry="1">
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

    // 1. CPU & Per-core htop bars
    updateNumericText(container.querySelector("#hwCpuVal"), fmtNum(d.cpu_percent, 1) ?? MISSING);
    const loadEl = container.querySelector("#hwLoadAvg");
    if (loadEl) {
      loadEl.textContent =
        Array.isArray(d.load_avg) && d.load_avg.length
          ? `Load ${d.load_avg.join(" / ")}`
          : `Load ${MISSING}`;
    }
    const kernEl = container.querySelector("#hwKernelInfo");
    if (kernEl) {
      kernEl.textContent = d.kernel ? `Kernel ${d.kernel}` : `Kernel ${MISSING}`;
    }
    const cpuGauge = container.querySelector("#hwCpuGauge");
    if (cpuGauge) {
      cpuGauge.innerHTML = renderGaugeSvg({
        percent: d.cpu_percent,
        tone: thresholdTone(d.cpu_percent),
      });
    }

    const coresSlot = container.querySelector("#hwCoresSlot");
    if (coresSlot) {
      const freqs = Array.isArray(d.cpu_freqs) ? d.cpu_freqs : [];
      const corePcts = Array.isArray(d.cpu_cores) ? d.cpu_cores : [];
      const count = Math.max(freqs.length, corePcts.length);
      if (count === 0) {
        coresSlot.innerHTML = `
          <div class="empty-state" style="min-height:108px;padding:16px">
            ${iconSvg("cpu", 22)}
            <div class="empty-desc">Frequências por núcleo (/sys/devices/system/cpu) indisponíveis neste ambiente.</div>
          </div>
        `;
      } else {
        const maxFreq = Math.max(...freqs.filter(isValidNum), 3.0);
        coresSlot.innerHTML = `
          <div class="core-bars-grid">
            ${Array.from({ length: count }, (_, idx) => {
              const f = freqs[idx];
              const p = corePcts[idx];
              const barPct = isValidNum(p)
                ? Math.max(4, Math.min(100, p))
                : isValidNum(f)
                ? Math.max(6, Math.min(100, (f / maxFreq) * 100))
                : 0;
              const tone = isValidNum(p)
                ? p >= 85
                  ? "var(--danger)"
                  : p >= 65
                  ? "var(--warn)"
                  : "var(--accent)"
                : "var(--accent)";
              const titleText = `Núcleo ${idx}: ${isValidNum(p) ? `${p.toFixed(1)}%` : ""}${isValidNum(f) ? ` ${f.toFixed(2)} GHz` : ""}`.trim();
              return `
                <div class="core-col" title="${escapeHtml(titleText)}">
                  <span class="core-id">C${idx}${isValidNum(p) ? ` ${Math.round(p)}%` : ""}</span>
                  <div class="core-track">
                    <div class="core-fill" style="height:${barPct.toFixed(1)}%;background:${tone}"></div>
                  </div>
                  <span class="core-freq">${isValidNum(f) ? `${f.toFixed(2)}G` : MISSING}</span>
                </div>
              `;
            }).join("")}
          </div>
        `;
      }
    }

    // 2. RAM & Swap Stacked Bars
    const mem = d.memory || {};
    updateNumericText(container.querySelector("#hwRamVal"), fmtNum(mem.ram_percent, 1) ?? MISSING);
    const ramTotEl = container.querySelector("#hwRamTotal");
    if (ramTotEl) {
      ramTotEl.textContent = isValidNum(mem.ram_total) ? fmtBytes(mem.ram_total) : MISSING;
    }
    const ramGauge = container.querySelector("#hwRamGauge");
    if (ramGauge) {
      ramGauge.innerHTML = renderGaugeSvg({
        percent: mem.ram_percent,
        tone: thresholdTone(mem.ram_percent, 70, 88),
      });
    }

    const memBarsSlot = container.querySelector("#hwMemBarsSlot");
    if (memBarsSlot) {
      if (!isValidNum(mem.ram_total) || mem.ram_total <= 0) {
        memBarsSlot.innerHTML = `
          <div class="empty-state" style="min-height:108px;padding:16px">
            ${iconSvg("layers", 22)}
            <div class="empty-desc">Leitura de /proc/meminfo indisponível neste ambiente.</div>
          </div>
        `;
      } else {
        const used = Math.max(0, mem.ram_used || 0);
        const cached = isValidNum(mem.ram_cached) ? Math.max(0, mem.ram_cached) : 0;
        const free = isValidNum(mem.ram_free)
          ? Math.max(0, mem.ram_free)
          : Math.max(0, mem.ram_total - used - cached);
        const usedPct = (used / mem.ram_total) * 100;
        const cachePct = (cached / mem.ram_total) * 100;
        const freePct = Math.max(0, 100 - usedPct - cachePct);

        const swTotal = mem.swap_total || 0;
        const swUsed = mem.swap_used || 0;
        const swPct = swTotal > 0 ? (swUsed / swTotal) * 100 : 0;

        memBarsSlot.innerHTML = `
          <div style="margin-bottom:16px">
            <div class="stacked-bar" role="img" aria-label="Decomposição da RAM">
              <div class="stacked-seg seg-accent" style="width:${usedPct.toFixed(1)}%"></div>
              <div class="stacked-seg seg-info" style="width:${cachePct.toFixed(1)}%"></div>
              <div class="stacked-seg seg-muted" style="width:${freePct.toFixed(1)}%"></div>
            </div>
            <div class="bar-legend">
              <span class="legend-item"><span class="legend-swatch seg-accent"></span><span>Usada ${fmtBytes(used)}</span></span>
              <span class="legend-item"><span class="legend-swatch seg-info"></span><span>Cache ${isValidNum(mem.ram_cached) ? fmtBytes(cached) : MISSING}</span></span>
              <span class="legend-item"><span class="legend-swatch seg-muted"></span><span>Livre ${fmtBytes(free)}</span></span>
            </div>
          </div>

          <div>
            <div style="display:flex;justify-content:space-between;font-size:var(--fs-12);margin-bottom:6px">
              <span style="color:var(--text-muted)">Swap</span>
              <span class="mono">${swTotal > 0 ? `${fmtBytes(swUsed)} / ${fmtBytes(swTotal)} (${swPct.toFixed(1)}%)` : "Desativado"}</span>
            </div>
            <div class="stacked-bar">
              <div class="stacked-seg ${swPct >= 80 ? "seg-danger" : "seg-warn"}" style="width:${swPct.toFixed(1)}%"></div>
              <div class="stacked-seg seg-muted" style="width:${Math.max(0, 100 - swPct).toFixed(1)}%"></div>
            </div>
          </div>
        `;
      }
    }

    // 3. Intel RAPL Power
    const pw = d.power || {};
    const rapl = pw.rapl || {};
    updateNumericText(container.querySelector("#hwWattsVal"), fmtNum(pw.cpu_watts, 2) ?? MISSING);
    const brlEl = container.querySelector("#hwPowerBrl");
    if (brlEl) {
      brlEl.textContent = isValidNum(pw.est_month_brl)
        ? `R$ ${pw.est_month_brl.toFixed(2)}/mês`
        : MISSING;
    }

    const raplSlot = container.querySelector("#hwRaplSlot");
    if (raplSlot) {
      if (!isValidNum(pw.cpu_watts)) {
        raplSlot.innerHTML = `
          <div class="empty-state" style="min-height:124px;padding:16px">
            ${iconSvg("zap", 22)}
            <div class="empty-desc">Domínios Intel RAPL indisponíveis ou sem permissão de leitura.</div>
          </div>
        `;
      } else {
        const coreW = isValidNum(rapl.core) ? rapl.core : 0;
        const uncoreW = isValidNum(rapl.uncore) ? rapl.uncore : 0;
        const dramW = isValidNum(rapl.dram) ? rapl.dram : 0;
        const sumSub = Math.max(pw.cpu_watts, coreW + uncoreW + dramW, 0.01);
        const restW = Math.max(0, pw.cpu_watts - coreW - uncoreW);

        const plug = d.plug;
        const plugRows = plug
          ? `<div class="kv-row"><span class="kv-key">Tomada Real</span><span class="kv-val">${isValidNum(plug.power_w) ? `${plug.power_w.toFixed(2)} W` : MISSING}${isValidNum(plug.est_month_brl) ? ` (R$ ${plug.est_month_brl.toFixed(2)}/mês)` : ""}</span></div>
             <div class="kv-row"><span class="kv-key">Tensão / Hoje</span><span class="kv-val">${isValidNum(plug.voltage_v) ? `${plug.voltage_v.toFixed(1)} V` : MISSING} / ${isValidNum(plug.day_kwh) ? `${plug.day_kwh.toFixed(2)} kWh` : MISSING}</span></div>`
          : "";

        raplSlot.innerHTML = `
          <div class="stacked-bar" style="margin-bottom:8px" title="Decomposição RAPL">
            <div class="stacked-seg seg-accent" style="width:${((coreW / sumSub) * 100).toFixed(1)}%"></div>
            <div class="stacked-seg seg-info" style="width:${((uncoreW / sumSub) * 100).toFixed(1)}%"></div>
            <div class="stacked-seg seg-ok" style="width:${((dramW / sumSub) * 100).toFixed(1)}%"></div>
            <div class="stacked-seg seg-muted" style="width:${((restW / sumSub) * 100).toFixed(1)}%"></div>
          </div>
          <div class="kv-list">
            <div class="kv-row"><span class="kv-key">Package</span><span class="kv-val">${isValidNum(rapl.package) ? `${rapl.package.toFixed(2)} W` : MISSING}</span></div>
            <div class="kv-row"><span class="kv-key">Core / Uncore</span><span class="kv-val">${isValidNum(rapl.core) ? `${rapl.core.toFixed(2)} W` : MISSING} / ${isValidNum(rapl.uncore) ? `${rapl.uncore.toFixed(2)} W` : MISSING}</span></div>
            <div class="kv-row"><span class="kv-key">DRAM</span><span class="kv-val">${isValidNum(rapl.dram) ? `${rapl.dram.toFixed(2)} W` : MISSING}</span></div>
            <div class="kv-row"><span class="kv-key">Total Estimado</span><span class="kv-val">${isValidNum(pw.est_total_watts) ? `${pw.est_total_watts.toFixed(1)} W` : MISSING}</span></div>
            ${plugRows}
          </div>
        `;
      }
    }

    // 4. Historical Line Charts (re-mount only when points or period change)
    const pts = state.historyPoints || [];
    const histKey = `${state.historyHours}:${pts.length}:${pts.length ? pts[pts.length - 1].ts : 0}`;
    if (histKey !== lastHistoryKey) {
      lastHistoryKey = histKey;
      const retryHist = () => fetchHistoryOnce(state.historyHours);
      mountLineChart(container.querySelector("#hwChartCpu"), {
        seriesName: "CPU",
        unit: "%",
        color: "#3DD6C6",
        points: pts,
        valueKey: "cpu",
        yMin: 0,
        yMaxFloor: 100,
        decimals: 1,
        onRetry: retryHist,
      });
      mountLineChart(container.querySelector("#hwChartTemp"), {
        seriesName: "Temperatura",
        unit: ` ${DEG_C}`,
        color: "#FBBF24",
        points: pts,
        valueKey: "temp",
        thermalZones: true,
        decimals: 1,
        onRetry: retryHist,
      });
      mountLineChart(container.querySelector("#hwChartWatts"), {
        seriesName: "Potência RAPL",
        unit: " W",
        color: "#4ADE80",
        points: pts,
        valueKey: "watts",
        yMin: 0,
        yMaxFloor: 15,
        decimals: 2,
        onRetry: retryHist,
      });
      mountLineChart(container.querySelector("#hwChartRam"), {
        seriesName: "Memória RAM",
        unit: "%",
        color: "#60A5FA",
        points: pts,
        valueKey: "ram",
        yMin: 0,
        yMaxFloor: 100,
        decimals: 1,
        onRetry: retryHist,
      });
    }

    // 5. Storage, Disk I/O, and S.M.A.R.T.
    const dio = d.disk_io || {};
    const dioEl = container.querySelector("#hwDiskIoSummary");
    if (dioEl) {
      dioEl.textContent =
        isValidNum(dio.read_bps) || isValidNum(dio.write_bps)
          ? `R ${fmtRate(dio.read_bps)} / W ${fmtRate(dio.write_bps)}`
          : `I/O ${MISSING}`;
    }

    const smartSlot = container.querySelector("#hwSmartSlot");
    if (smartSlot) {
      const sm = d.smart;
      if (!sm) {
        smartSlot.innerHTML = `
          <div class="switch-row">
            <div style="display:flex;align-items:center;gap:12px">
              <span style="color:var(--text-faint)">${iconSvg("shield-alert", 22)}</span>
              <div>
                <div class="card-title">Diagnóstico S.M.A.R.T. indisponível</div>
                <div class="card-sub">Utilitário smartctl ausente ou sem permissão sudo configurada.</div>
              </div>
            </div>
            <span class="badge badge-neutral"><span class="dot"></span><span>Indisponível</span></span>
          </div>
        `;
      } else {
        const ok = sm.passed === true;
        smartSlot.innerHTML = `
          <div style="background:var(--surface-2);border:1px solid var(--border);border-radius:var(--r-ctrl);padding:12px 16px">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:8px">
              <div style="display:flex;align-items:center;gap:8px">
                <span style="color:${ok ? "var(--ok)" : "var(--danger)"}">${iconSvg(ok ? "shield-check" : "shield-alert", 20)}</span>
                <span class="card-title">Integridade Física S.M.A.R.T. (/dev/sda)</span>
              </div>
              <span class="badge ${ok ? "badge-ok" : "badge-danger"}">
                <span class="dot ${ok ? "dot-ok" : "dot-danger"}"></span>
                <span>${ok ? "Saudável" : "Alerta Crítico"}</span>
              </span>
            </div>
            <div class="kv-list">
              <div class="kv-row"><span class="kv-key">Autoteste Geral</span><span class="kv-val">${ok ? "PASSED" : "FAILED"}</span></div>
              <div class="kv-row"><span class="kv-key">Temperatura Interna</span><span class="kv-val">${isValidNum(sm.temp_c) ? `${sm.temp_c} ${DEG_C}` : MISSING}</span></div>
              <div class="kv-row"><span class="kv-key">Horas em Operação</span><span class="kv-val">${isValidNum(sm.power_on_hours) ? `${sm.power_on_hours} h` : MISSING}</span></div>
            </div>
          </div>
        `;
      }
    }

    const disksSlot = container.querySelector("#hwDisksSlot");
    if (disksSlot) {
      const disks = Array.isArray(d.disks) ? d.disks : [];
      if (disks.length === 0) {
        disksSlot.innerHTML = `
          <div class="empty-state">
            ${iconSvg("hard-drive", 26)}
            <div class="empty-title">Nenhuma partição listada</div>
            <div class="empty-desc">O comando lsblk não está disponível neste ambiente.</div>
            <button type="button" class="btn btn-secondary" data-hw-retry="1">
              ${iconSvg("refresh", 16)}<span>Tentar novamente</span>
            </button>
          </div>
        `;
      } else {
        disksSlot.innerHTML = `
          <div style="display:flex;flex-direction:column;gap:12px">
            ${disks
              .map((dk) => {
                const mounted = Boolean(dk.mountpoint);
                const pct = isValidNum(dk.percent) ? dk.percent : null;
                const tone = thresholdTone(pct, 75, 88);
                const segCls =
                  tone === "danger" ? "seg-danger" : tone === "warn" ? "seg-warn" : "seg-accent";
                const title = dk.label ? `${dk.name} (${dk.label})` : dk.name;
                return `
                  <div style="background:var(--surface-2);border:1px solid var(--border);border-radius:var(--r-ctrl);padding:12px 16px;display:flex;align-items:center;gap:16px">
                    ${
                      pct != null
                        ? renderGaugeSvg({ percent: pct, tone, size: 56 })
                        : `<div style="width:56px;height:56px;display:flex;align-items:center;justify-content:center;color:var(--text-faint)">${iconSvg("hard-drive", 22)}</div>`
                    }
                    <div style="flex:1;min-width:0">
                      <div style="display:flex;justify-content:space-between;gap:8px;margin-bottom:4px">
                        <span class="card-title truncate" title="${escapeHtml(title)}">${escapeHtml(title)}</span>
                        <span class="mono" style="font-size:var(--fs-12);color:var(--text-muted)">${escapeHtml(dk.fstype || "raw")} - ${mounted ? escapeHtml(dk.mountpoint) : "não montado"}</span>
                      </div>
                      ${
                        pct != null
                          ? `<div class="stacked-bar" style="margin:6px 0"><div class="stacked-seg ${segCls}" style="width:${pct}%"></div></div>`
                          : ""
                      }
                      <div class="card-sub mono">
                        ${
                          mounted && isValidNum(dk.used)
                            ? `${fmtBytes(dk.used)} usados / ${fmtBytes(dk.free)} livres (Total ${fmtBytes(dk.size)})`
                            : `Capacidade ${fmtBytes(dk.size)}`
                        }
                      </div>
                    </div>
                  </div>
                `;
              })
              .join("")}
          </div>
        `;
      }
    }

    // 6. Thermals (with distinct SVG icon and background band per zone level)
    const thermSlot = container.querySelector("#hwThermalsSlot");
    if (thermSlot) {
      const thermals = Array.isArray(d.thermals) ? d.thermals : [];
      if (thermals.length === 0) {
        thermSlot.innerHTML = `
          <div class="empty-state" style="min-height:112px">
            ${iconSvg("thermometer", 24)}
            <div class="empty-desc">Sensores /sys/class/thermal indisponíveis neste ambiente.</div>
            <button type="button" class="btn btn-secondary" data-hw-retry="1">
              ${iconSvg("refresh", 16)}<span>Tentar novamente</span>
            </button>
          </div>
        `;
      } else {
        thermSlot.innerHTML = `
          <div style="display:flex;flex-direction:column;gap:8px">
            ${thermals
              .map((t) => {
                const sv = tempSeverity(t.temp_c);
                const bg =
                  sv.tone === "danger"
                    ? "rgba(248, 113, 113, 0.10)"
                    : sv.tone === "warn"
                    ? "rgba(251, 191, 36, 0.08)"
                    : "var(--surface-2)";
                const border =
                  sv.tone === "danger"
                    ? "rgba(248, 113, 113, 0.34)"
                    : sv.tone === "warn"
                    ? "rgba(251, 191, 36, 0.28)"
                    : "var(--border)";
                const iconColor =
                  sv.tone === "danger"
                    ? "var(--danger)"
                    : sv.tone === "warn"
                    ? "var(--warn)"
                    : "var(--ok)";
                const badgeCls =
                  sv.tone === "danger"
                    ? "badge-danger"
                    : sv.tone === "warn"
                    ? "badge-warn"
                    : "badge-ok";
                return `
                  <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 12px;border-radius:var(--r-ctrl);background:${bg};border:1px solid ${border}">
                    <div style="display:flex;align-items:center;gap:10px;min-width:0">
                      <span style="color:${iconColor}">${iconSvg(sv.icon, 18)}</span>
                      <span class="mono truncate" title="${escapeHtml(t.name)}">${escapeHtml(t.name)}</span>
                    </div>
                    <div style="display:flex;align-items:center;gap:10px">
                      <span class="badge ${badgeCls}">${sv.label}</span>
                      <span class="mono" style="font-weight:600">${t.temp_c.toFixed(1)} ${DEG_C}</span>
                    </div>
                  </div>
                `;
              })
              .join("")}
          </div>
        `;
      }
    }

    // 7. Wi-Fi Radio
    const wifiSlot = container.querySelector("#hwWifiSlot");
    if (wifiSlot) {
      const net = d.network || {};
      const wf = net.wifi;
      const nio = net.io || {};
      if (!wf) {
        wifiSlot.innerHTML = `
          <div class="empty-state" style="min-height:124px">
            ${iconSvg("wifi-off", 24)}
            <div class="empty-title">Telemetria Wi-Fi indisponível</div>
            <div class="empty-desc">Interface wlp3s0 não reportada em /proc/net/wireless.</div>
            <button type="button" class="btn btn-secondary" data-hw-retry="1">
              ${iconSvg("refresh", 16)}<span>Tentar novamente</span>
            </button>
          </div>
        `;
      } else {
        const qPct = wf.quality_max ? Math.min(100, Math.round((wf.quality / wf.quality_max) * 100)) : 0;
        const sigTone = wf.signal_dbm <= -78 ? "seg-danger" : wf.signal_dbm <= -67 ? "seg-warn" : "seg-ok";
        wifiSlot.innerHTML = `
          <div style="background:var(--surface-2);border:1px solid var(--border);border-radius:var(--r-ctrl);padding:16px">
            <div style="display:flex;align-items:baseline;justify-content:space-between;margin-bottom:12px">
              <div class="metric-hero">
                <span class="metric-value">${wf.signal_dbm}</span>
                <span class="metric-unit">dBm</span>
              </div>
              <span class="mono card-sub">${escapeHtml(wf.interface)} (${wf.quality}/${wf.quality_max})</span>
            </div>
            <div class="stacked-bar" style="margin-bottom:12px">
              <div class="stacked-seg ${sigTone}" style="width:${qPct}%"></div>
            </div>
            <div class="kv-list">
              <div class="kv-row"><span class="kv-key">Download (RX)</span><span class="kv-val">${fmtRate(nio.rx_bps)}</span></div>
              <div class="kv-row"><span class="kv-key">Upload (TX)</span><span class="kv-val">${fmtRate(nio.tx_bps)}</span></div>
            </div>
            <div class="card-sub" style="margin-top:12px;margin-bottom:4px">Tendência de Download RX</div>
            <div class="sparkline-slot">
              ${renderSparklineSvg(state.spark.netRx, { color: "#3DD6C6", minFloor: 0 })}
            </div>
          </div>
        `;
      }
    }
  },
};
