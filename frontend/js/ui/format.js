/* Safe formatting, escaping, threshold helpers, and numeric transition helper */

export const MISSING = "\u2014";
export const DEG_C = "\u00B0C";

export function escapeHtml(value) {
  if (value == null) return "";
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function isValidNum(val) {
  return typeof val === "number" && Number.isFinite(val);
}

export function missingHtml() {
  return `<span class="val-missing">${MISSING}</span>`;
}

export function fmtNum(val, digits = 1) {
  if (!isValidNum(val)) return null;
  return val.toFixed(digits);
}

export function fmtBytes(bytes) {
  if (!isValidNum(bytes) || bytes < 0) return MISSING;
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  const decimals = idx === 0 ? 0 : 1;
  return `${val.toFixed(decimals)} ${units[idx]}`;
}

export function fmtRate(bps) {
  if (!isValidNum(bps) || bps < 0) return MISSING;
  return `${fmtBytes(bps)}/s`;
}

export function fmtUptime(sec) {
  if (!isValidNum(sec) || sec < 0) return MISSING;
  const days = Math.floor(sec / 86400);
  const hours = Math.floor((sec % 86400) / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h ${mins}m`;
  if (hours > 0) return `${hours}h ${mins}m`;
  return `${mins}m`;
}

export function fmtTimeShort(unixSec) {
  if (!isValidNum(unixSec)) return MISSING;
  return new Date(unixSec * 1000).toLocaleTimeString("pt-BR", {
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function fmtDateTimeShort(unixSec) {
  if (!isValidNum(unixSec)) return MISSING;
  return new Date(unixSec * 1000).toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function thresholdTone(pct, warnAt = 65, dangerAt = 85) {
  if (!isValidNum(pct)) return "neutral";
  if (pct >= dangerAt) return "danger";
  if (pct >= warnAt) return "warn";
  return "accent";
}

export function tempSeverity(tempC) {
  if (!isValidNum(tempC)) {
    return { tone: "neutral", label: "Indisponível", icon: "thermometer" };
  }
  if (tempC >= 85) {
    return { tone: "danger", label: "Crítico", icon: "thermometer-danger" };
  }
  if (tempC >= 70) {
    return { tone: "warn", label: "Atenção", icon: "thermometer-warn" };
  }
  return { tone: "ok", label: "Normal", icon: "thermometer" };
}

export function updateNumericText(el, nextText) {
  if (!el) return;
  const isMissing = nextText === MISSING;
  el.classList.toggle("is-missing", isMissing);
  const unitEl = el.parentElement ? el.parentElement.querySelector(".metric-unit") : null;
  if (unitEl) {
    unitEl.classList.toggle("is-missing", isMissing);
  }
  const prev = el.dataset.prevVal;
  if (prev === nextText) return;
  el.textContent = nextText;
  el.dataset.prevVal = nextText;
  if (prev !== undefined && !isMissing) {
    el.classList.add("changed");
    window.setTimeout(() => el.classList.remove("changed"), 240);
  }
}
