/* Compact metric card sparkline (up to 60 points, 1.5px stroke + gradient area, no axes) */

import { isValidNum } from "../ui/format.js";

let sparkSeq = 0;

export function buildMonotonePath(points) {
  const n = points.length;
  if (n === 0) return "";
  if (n === 1) return `M ${points[0].x.toFixed(2)} ${points[0].y.toFixed(2)}`;
  if (n === 2) {
    return `M ${points[0].x.toFixed(2)} ${points[0].y.toFixed(2)} L ${points[1].x.toFixed(2)} ${points[1].y.toFixed(2)}`;
  }

  const dx = [];
  const dy = [];
  const m = [];
  for (let i = 0; i < n - 1; i += 1) {
    dx.push(points[i + 1].x - points[i].x || 1);
    dy.push(points[i + 1].y - points[i].y);
    m.push(dy[i] / dx[i]);
  }

  const c1 = [m[0]];
  for (let i = 0; i < dx.length - 1; i += 1) {
    if (m[i] * m[i + 1] <= 0) {
      c1.push(0);
    } else {
      const common = dx[i] + dx[i + 1];
      c1.push((3 * common) / ((common + dx[i + 1]) / m[i] + (common + dx[i]) / m[i + 1]));
    }
  }
  c1.push(m[m.length - 1]);

  let d = `M ${points[0].x.toFixed(2)} ${points[0].y.toFixed(2)}`;
  for (let i = 0; i < c1.length - 1; i += 1) {
    const p0 = points[i];
    const p1 = points[i + 1];
    const seg = dx[i] / 3;
    const cp1x = p0.x + seg;
    const cp1y = p0.y + c1[i] * seg;
    const cp2x = p1.x - seg;
    const cp2y = p1.y - c1[i + 1] * seg;
    d += ` C ${cp1x.toFixed(2)} ${cp1y.toFixed(2)}, ${cp2x.toFixed(2)} ${cp2y.toFixed(2)}, ${p1.x.toFixed(2)} ${p1.y.toFixed(2)}`;
  }
  return d;
}

export function renderSparklineSvg(values, { color = "#3DD6C6", minFloor = null, maxCeil = null } = {}) {
  const clean = Array.isArray(values) ? values.filter(isValidNum) : [];
  const w = 220;
  const h = 36;

  if (clean.length < 2) {
    return `
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="100%" preserveAspectRatio="none" aria-hidden="true">
        <line x1="0" y1="${h - 6}" x2="${w}" y2="${h - 6}" stroke="var(--border)" stroke-width="1" stroke-dasharray="3 3" />
      </svg>
    `;
  }

  sparkSeq = (sparkSeq + 1) % 100000;
  const gradId = `spk-grad-${sparkSeq}`;

  const minV = minFloor != null ? Math.min(minFloor, ...clean) : Math.min(...clean);
  const rawMax = Math.max(...clean);
  const maxV = maxCeil != null ? Math.max(maxCeil, rawMax) : Math.max(rawMax, minV + 1);
  const span = Math.max(maxV - minV, 0.1);
  const padTop = 4;
  const padBot = 3;
  const innerH = h - padTop - padBot;

  const pts = clean.map((v, idx) => ({
    x: (idx / (clean.length - 1)) * w,
    y: padTop + innerH - ((v - minV) / span) * innerH,
  }));

  const linePath = buildMonotonePath(pts);
  const areaPath = `${linePath} L ${w} ${h} L 0 ${h} Z`;

  return `
    <svg viewBox="0 0 ${w} ${h}" width="100%" height="100%" preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="${color}" stop-opacity="0.24" />
          <stop offset="100%" stop-color="${color}" stop-opacity="0" />
        </linearGradient>
      </defs>
      <path d="${areaPath}" fill="url(#${gradId})" />
      <path d="${linePath}" fill="none" stroke="${color}" stroke-width="1.5" vector-effect="non-scaling-stroke" />
    </svg>
  `;
}
