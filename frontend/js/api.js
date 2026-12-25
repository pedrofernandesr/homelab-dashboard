/* HTTP API client with timeout, structured error handling, and lightweight GET retry */

export class ApiError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function delay(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

async function request(path, options = {}) {
  const method = options.method || "GET";
  const timeoutMs = options.timeoutMs || (method === "GET" ? 8000 : 45000);
  const retries = method === "GET" ? (options.retries ?? 1) : 0;

  let lastErr = null;
  for (let attempt = 0; attempt <= retries; attempt += 1) {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      const headers = { ...(options.headers || {}) };
      let body = undefined;
      if (options.json !== undefined) {
        headers["Content-Type"] = "application/json";
        body = JSON.stringify(options.json);
      }
      const res = await window.fetch(path, {
        method,
        headers,
        body,
        signal: controller.signal,
        cache: "no-store",
      });
      window.clearTimeout(timer);

      let payload = null;
      const ctype = res.headers.get("Content-Type") || "";
      if (ctype.includes("application/json")) {
        payload = await res.json();
      } else {
        const raw = await res.text();
        payload = { ok: res.ok, message: raw };
      }

      if (!res.ok) {
        const msg = (payload && (payload.message || payload.logs)) || `HTTP ${res.status}`;
        if (method === "GET" && res.status >= 500 && attempt < retries) {
          await delay(350);
          continue;
        }
        throw new ApiError(msg, res.status);
      }
      return payload;
    } catch (err) {
      window.clearTimeout(timer);
      if (err instanceof ApiError) {
        throw err;
      }
      const isTimeout = err && err.name === "AbortError";
      lastErr = new ApiError(
        isTimeout ? "Tempo limite de conexão excedido" : "Servidor inacessível na rede",
        0
      );
      if (attempt < retries) {
        await delay(350);
        continue;
      }
    }
  }
  throw lastErr || new ApiError("Falha de comunicação com a API", 0);
}

export const api = {
  getStats: () => request("/api/stats"),
  getHistory: (hours = 1) => request(`/api/history?hours=${encodeURIComponent(hours)}`),
  getNetworkMonitor: () => request("/api/network", { timeoutMs: 8000 }),
  triggerNetworkScan: () =>
    request("/api/network/scan", { method: "POST", timeoutMs: 30000 }),
  triggerSpeedTest: () =>
    request("/api/network/speedtest", { method: "POST", timeoutMs: 45000 }),
  updateNetworkDevice: (mac, payload) =>
    request(`/api/network/devices/${encodeURIComponent(mac)}`, {
      method: "POST",
      json: payload,
      timeoutMs: 10000,
    }),
  getRouterLogs: ({ limit = 100, severity = "", q = "" } = {}) => {
    const params = new URLSearchParams();
    params.set("limit", String(limit));
    if (severity) params.set("severity", severity);
    if (q) params.set("q", q);
    return request(`/api/network/router-logs?${params.toString()}`, {
      timeoutMs: 8000,
      retries: 0,
    });
  },
  clearRouterLogs: () =>
    request("/api/network/router-logs/clear", {
      method: "POST",
      timeoutMs: 10000,
    }),
  getProjectLogs: (id) =>
    request(`/api/projects/${encodeURIComponent(id)}/logs`, { timeoutMs: 12000, retries: 0 }),
  controlProject: (id, action) =>
    request(`/api/projects/${encodeURIComponent(id)}/${encodeURIComponent(action)}`, {
      method: "POST",
      timeoutMs: 120000,
    }),
  updateProjectWakeConfig: (id, payload) =>
    request(`/api/projects/${encodeURIComponent(id)}/wake-config`, {
      method: "POST",
      json: payload,
      timeoutMs: 10000,
    }),
  controlCebraspeMonitor: (action) =>
    request(`/api/monitors/cebraspe/${encodeURIComponent(action)}`, {
      method: "POST",
      timeoutMs: 12000,
    }),
  controlScreen: (action) =>
    request(`/api/screen/${encodeURIComponent(action)}`, { method: "POST", timeoutMs: 8000 }),
  setBacklight: (pct) =>
    request(`/api/backlight/${encodeURIComponent(pct)}`, { method: "POST", timeoutMs: 6000 }),
  saveAlertsConfig: (payload) =>
    request("/api/alerts/config", { method: "POST", json: payload, timeoutMs: 10000 }),
  testAlert: () => request("/api/alerts/test", { method: "POST", timeoutMs: 12000 }),
  controlPower: (action) =>
    request(`/api/power/${encodeURIComponent(action)}`, { method: "POST", timeoutMs: 10000 }),
};
