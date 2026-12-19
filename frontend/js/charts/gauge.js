/* SVG ring gauge for CPU, RAM, Disk, and Temperature with threshold colors */

import { MISSING, isValidNum } from "../ui/format.js";

const TONE_COLOR = {
  accent: "var(--accent)",
  ok: "var(--ok)",
  warn: "var(--warn)",
  danger: "var(--danger)",
  neutral: "var(--border-strong)",
};

export function renderGaugeSvg({ percent, centerText, tone = "accent", size = 64 }) {
  const strokeWidth = 5.5;
  const radius = (size - strokeWidth * 2) / 2;
  const circumference = 2 * Math.PI * radius;
  const valid = isValidNum(percent);
  const clamped = valid ? Math.max(0, Math.min(100, percent)) : 0;
  const offset = circumference - (clamped / 100) * circumference;
  const strokeColor = valid ? (TONE_COLOR[tone] || TONE_COLOR.accent) : TONE_COLOR.neutral;
  const label = centerText != null ? centerText : (valid ? `${Math.round(clamped)}%` : MISSING);

  return `
    <svg class="gauge-svg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" role="img" aria-label="Medidor ${label}">
      <circle
        class="gauge-track"
        cx="${size / 2}"
        cy="${size / 2}"
        r="${radius}"
        fill="none"
        stroke-width="${strokeWidth}"
      />
      <circle
        class="gauge-fill"
        cx="${size / 2}"
        cy="${size / 2}"
        r="${radius}"
        fill="none"
        stroke="${strokeColor}"
        stroke-width="${strokeWidth}"
        stroke-linecap="round"
        stroke-dasharray="${circumference.toFixed(2)}"
        stroke-dashoffset="${offset.toFixed(2)}"
        transform="rotate(-90 ${size / 2} ${size / 2})"
      />
      <text
        x="50%"
        y="50%"
        dominant-baseline="central"
        text-anchor="middle"
        fill="${valid ? "var(--text)" : "var(--text-faint)"}"
        font-family="var(--font-mono)"
        font-size="12"
        font-weight="600"
      >${label}</text>
    </svg>
  `;
}
