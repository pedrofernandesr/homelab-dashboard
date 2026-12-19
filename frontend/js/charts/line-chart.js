/* Interactive monotone time-series line chart with Y ticks, dashed grid, thermal zones, stat chips, max marker, and mouse/touch crosshair tooltip */

import { MISSING, fmtDateTimeShort, fmtTimeShort, isValidNum } from "../ui/format.js";
import { iconSvg } from "../ui/icons.js";
import { buildMonotonePath } from "./sparkline.js";

const SVG_NS = "http://www.w3.org/2000/svg";
let chartUid = 0;

export function mountLineChart(container, config) {
  if (!container) return;
  const {
    seriesName = "Série",
    unit = "",
    color = "#3DD6C6",
    points = [],
    valueKey = "cpu",
    yMin = 0,
    yMaxFloor = null,
    thermalZones = false,
    decimals = 1,
    onRetry = null,
  } = config;

  const validPoints = (Array.isArray(points) ? points : []).filter(
    (p) => p && isValidNum(p.ts) && isValidNum(p[valueKey])
  );

  if (validPoints.length < 2) {
    container.innerHTML = `
      <div class="empty-state">
        ${iconSvg("activity", 28)}
        <div class="empty-title">Histórico insuficiente para ${seriesName}</div>
        <div class="empty-desc">O coletor grava amostras em SQLite a cada 30 segundos. Assim que houver 2 ou mais leituras válidas, a curva será exibida.</div>
        <button type="button" class="btn btn-secondary chart-retry-btn">
          ${iconSvg("refresh", 16)}
          <span>Tentar novamente</span>
        </button>
      </div>
    `;
    const btn = container.querySelector(".chart-retry-btn");
    if (btn && typeof onRetry === "function") {
      btn.addEventListener("click", onRetry);
    }
    return;
  }

  const vals = validPoints.map((p) => p[valueKey]);
  const minVal = Math.min(...vals);
  const maxVal = Math.max(...vals);
  const avgVal = vals.reduce((acc, v) => acc + v, 0) / vals.length;
  const curVal = vals[vals.length - 1];
  const maxIdx = vals.lastIndexOf(maxVal);

  const fmtV = (v) => (isValidNum(v) ? `${v.toFixed(decimals)}${unit}` : MISSING);

  let domainMin = yMin != null ? Math.min(yMin, minVal) : Math.floor(minVal * 0.9);
  let domainMax = yMaxFloor != null ? Math.max(yMaxFloor, maxVal) : maxVal * 1.12;
  if (thermalZones) {
    domainMin = Math.min(25, Math.floor(minVal - 2));
    domainMax = Math.max(95, Math.ceil(maxVal + 5));
  }
  if (domainMax - domainMin < 1) {
    domainMax = domainMin + 10;
  }
  const domainSpan = domainMax - domainMin;

  chartUid = (chartUid + 1) % 100000;
  const gradId = `lc-grad-${chartUid}`;
  const clipId = `lc-clip-${chartUid}`;

  const W = Math.max(260, Math.round(container.clientWidth || 520));
  const H = 200;
  const padL = 42;
  const padR = 14;
  const padT = 14;
  const padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const yToPx = (val) => padT + plotH - ((val - domainMin) / domainSpan) * plotH;
  const minTs = validPoints[0].ts;
  const maxTs = validPoints[validPoints.length - 1].ts;
  const tsSpan = Math.max(maxTs - minTs, 1);
  const xToPx = (ts, idx) =>
    tsSpan > 1
      ? padL + ((ts - minTs) / tsSpan) * plotW
      : padL + (idx / (validPoints.length - 1)) * plotW;

  const coords = validPoints.map((p, idx) => ({
    x: xToPx(p.ts, idx),
    y: yToPx(p[valueKey]),
    ts: p.ts,
    val: p[valueKey],
  }));

  const curvePath = buildMonotonePath(coords);
  const areaPath = `${curvePath} L ${coords[coords.length - 1].x.toFixed(2)} ${(padT + plotH).toFixed(2)} L ${coords[0].x.toFixed(2)} ${(padT + plotH).toFixed(2)} Z`;

  // 4 horizontal Y ticks
  const yTicks = [0, 1 / 3, 2 / 3, 1].map((t) => domainMin + domainSpan * t);
  const yGridSvg = yTicks
    .map((tv) => {
      const py = yToPx(tv).toFixed(1);
      const label = decimals === 0 || domainSpan >= 20 ? Math.round(tv) : tv.toFixed(1);
      return `
        <line x1="${padL}" y1="${py}" x2="${W - padR}" y2="${py}" stroke="rgba(231, 235, 243, 0.06)" stroke-width="1" stroke-dasharray="3 4" />
        <text x="${padL - 8}" y="${py}" text-anchor="end" dominant-baseline="central" fill="var(--text-muted)" font-family="var(--font-mono)" font-size="12">${label}</text>
      `;
    })
    .join("");

  // 4 X-axis time labels
  const xTickCount = Math.min(4, coords.length);
  const xTicksSvg = Array.from({ length: xTickCount }, (_, i) => {
    const idx = Math.round((i / Math.max(xTickCount - 1, 1)) * (coords.length - 1));
    const pt = coords[idx];
    const anchor = i === 0 ? "start" : i === xTickCount - 1 ? "end" : "middle";
    return `<text x="${pt.x.toFixed(1)}" y="${H - 6}" text-anchor="${anchor}" fill="var(--text-muted)" font-family="var(--font-mono)" font-size="12">${fmtTimeShort(pt.ts)}</text>`;
  }).join("");

  // Thermal background bands (>70 C warn, >85 C danger)
  let zonesSvg = "";
  if (thermalZones) {
    const y70 = Math.max(padT, Math.min(padT + plotH, yToPx(70)));
    const y85 = Math.max(padT, Math.min(padT + plotH, yToPx(85)));
    if (y70 > y85) {
      zonesSvg += `<rect x="${padL}" y="${y85.toFixed(1)}" width="${plotW}" height="${(y70 - y85).toFixed(1)}" fill="rgba(251, 191, 36, 0.07)" />`;
    }
    if (y85 > padT) {
      zonesSvg += `<rect x="${padL}" y="${padT}" width="${plotW}" height="${(y85 - padT).toFixed(1)}" fill="rgba(248, 113, 113, 0.09)" />`;
    }
    zonesSvg += `
      <line x1="${padL}" y1="${y70.toFixed(1)}" x2="${W - padR}" y2="${y70.toFixed(1)}" stroke="rgba(251, 191, 36, 0.28)" stroke-width="1" stroke-dasharray="2 3" />
      <line x1="${padL}" y1="${y85.toFixed(1)}" x2="${W - padR}" y2="${y85.toFixed(1)}" stroke="rgba(248, 113, 113, 0.34)" stroke-width="1" stroke-dasharray="2 3" />
    `;
  }

  const maxPt = coords[maxIdx];

  container.innerHTML = `
    <div class="chart-block">
      <div class="stat-chips" role="group" aria-label="Resumo estatístico de ${seriesName}">
        <div class="stat-chip"><span class="stat-chip-lbl">MÍN</span><span class="stat-chip-val">${fmtV(minVal)}</span></div>
        <div class="stat-chip"><span class="stat-chip-lbl">MÉD</span><span class="stat-chip-val">${fmtV(avgVal)}</span></div>
        <div class="stat-chip"><span class="stat-chip-lbl">MÁX</span><span class="stat-chip-val">${fmtV(maxVal)}</span></div>
        <div class="stat-chip"><span class="stat-chip-lbl">ATUAL</span><span class="stat-chip-val">${fmtV(curVal)}</span></div>
      </div>

      <div class="line-chart-stage">
        <div class="chart-tooltip" role="status" aria-live="off">
          <span class="dot" style="background:${color}"></span>
          <span class="mono tooltip-val"></span>
          <span class="card-sub tooltip-ts"></span>
        </div>
        <svg class="line-chart-svg" viewBox="0 0 ${W} ${H}">
          <defs>
            <linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="${color}" stop-opacity="0.24" />
              <stop offset="100%" stop-color="${color}" stop-opacity="0.0" />
            </linearGradient>
            <clipPath id="${clipId}">
              <rect x="${padL}" y="${padT}" width="${plotW}" height="${plotH}" />
            </clipPath>
          </defs>
          ${zonesSvg}
          ${yGridSvg}
          <g clip-path="url(#${clipId})">
            <path d="${areaPath}" fill="url(#${gradId})" />
            <path d="${curvePath}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke" />
          </g>
          <circle cx="${maxPt.x.toFixed(1)}" cy="${maxPt.y.toFixed(1)}" r="5" fill="${color}" fill-opacity="0.22" />
          <circle cx="${maxPt.x.toFixed(1)}" cy="${maxPt.y.toFixed(1)}" r="2.75" fill="${color}" />
          <line class="crosshair-line" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" stroke="var(--border-strong)" stroke-width="1" stroke-dasharray="3 3" visibility="hidden" />
          <circle class="crosshair-dot" cx="0" cy="0" r="4" fill="${color}" stroke="var(--surface-1)" stroke-width="1.5" visibility="hidden" />
          ${xTicksSvg}
        </svg>
      </div>
    </div>
  `;

  const stage = container.querySelector(".line-chart-stage");
  const tooltip = container.querySelector(".chart-tooltip");
  const tipVal = container.querySelector(".tooltip-val");
  const tipTs = container.querySelector(".tooltip-ts");
  const crossLine = container.querySelector(".crosshair-line");
  const crossDot = container.querySelector(".crosshair-dot");

  function showAtClientX(clientX) {
    const rect = stage.getBoundingClientRect();
    if (!rect.width) return;
    const relX = ((clientX - rect.left) / rect.width) * W;
    let best = coords[0];
    let bestDist = Math.abs(coords[0].x - relX);
    for (let i = 1; i < coords.length; i += 1) {
      const dist = Math.abs(coords[i].x - relX);
      if (dist < bestDist) {
        best = coords[i];
        bestDist = dist;
      }
    }

    crossLine.setAttribute("x1", best.x.toFixed(1));
    crossLine.setAttribute("x2", best.x.toFixed(1));
    crossLine.setAttribute("visibility", "visible");

    crossDot.setAttribute("cx", best.x.toFixed(1));
    crossDot.setAttribute("cy", best.y.toFixed(1));
    crossDot.setAttribute("visibility", "visible");

    tipVal.textContent = fmtV(best.val);
    tipTs.textContent = fmtDateTimeShort(best.ts);
    tooltip.classList.add("visible");

    const pxX = (best.x / W) * rect.width;
    const tipW = tooltip.offsetWidth || 150;
    const clampedLeft = Math.max(8, Math.min(rect.width - tipW - 8, pxX - tipW / 2));
    tooltip.style.left = `${clampedLeft}px`;
  }

  function hideCrosshair() {
    crossLine.setAttribute("visibility", "hidden");
    crossDot.setAttribute("visibility", "hidden");
    tooltip.classList.remove("visible");
  }

  stage.addEventListener("pointermove", (ev) => {
    showAtClientX(ev.clientX);
  });
  stage.addEventListener("pointerdown", (ev) => {
    showAtClientX(ev.clientX);
  });
  stage.addEventListener("pointerleave", hideCrosshair);
  stage.addEventListener(
    "touchmove",
    (ev) => {
      if (ev.touches && ev.touches[0]) {
        showAtClientX(ev.touches[0].clientX);
      }
    },
    { passive: true }
  );
}
