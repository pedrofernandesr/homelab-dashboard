/* Shared telemetry store with single visibility-aware polling loop */

import { api } from "./api.js";
import { isValidNum } from "./ui/format.js";

const STATS_INTERVAL_MS = 3000;
const HISTORY_INTERVAL_MS = 30000;
const NETWORK_INTERVAL_MS = 15000;
const MAX_SPARK_POINTS = 60;

const state = {
  route: "sistemas",
  routeParams: {},
  stats: null,
  statsLoading: true,
  statsError: null,
  lastUpdatedAt: 0,
  historyHours: 1,
  historyPoints: [],
  historyLoading: false,
  historyError: null,
  lastHistoryAt: 0,
  networkData: null,
  networkLoading: false,
  networkError: null,
  selectedLogProject: "",
  pausedByVisibility: document.hidden,
  spark: {
    cpu: [],
    ram: [],
    watts: [],
    temp: [],
    netRx: [],
    diskRead: [],
  },
};

const listeners = new Set();
let statsTimer = null;
let historyTimer = null;
let networkTimer = null;
let statsInFlight = false;
let historyInFlight = false;
let networkInFlight = false;
let sparkSeeded = false;

function pushRing(arr, val) {
  if (!isValidNum(val)) return;
  arr.push(val);
  if (arr.length > MAX_SPARK_POINTS) {
    arr.splice(0, arr.length - MAX_SPARK_POINTS);
  }
}

function emit(topic = "all") {
  listeners.forEach((fn) => {
    try {
      fn(state, topic);
    } catch (err) {
      console.error(err);
    }
  });
}

export function getState() {
  return state;
}

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export async function fetchStatsOnce() {
  if (statsInFlight) return;
  statsInFlight = true;
  try {
    const data = await api.getStats();
    state.stats = data;
    state.statsError = null;
    state.statsLoading = false;
    state.lastUpdatedAt = Date.now();

    pushRing(state.spark.cpu, data.cpu_percent);
    pushRing(state.spark.ram, data.memory ? data.memory.ram_percent : null);
    pushRing(state.spark.watts, data.power ? data.power.cpu_watts : null);
    const firstTemp = data.thermals && data.thermals.length ? data.thermals[0].temp_c : null;
    pushRing(state.spark.temp, firstTemp);
    pushRing(state.spark.netRx, data.network && data.network.io ? data.network.io.rx_bps : null);
    pushRing(state.spark.diskRead, data.disk_io ? data.disk_io.read_bps : null);

    if (!state.selectedLogProject && Array.isArray(data.projects) && data.projects.length > 0) {
      state.selectedLogProject = data.projects[0].id;
    }

    emit("stats");
  } catch (err) {
    state.statsError = err.message || "Falha ao obter telemetria";
    state.statsLoading = false;
    emit("stats");
  } finally {
    statsInFlight = false;
  }
}

export async function fetchHistoryOnce(hours = state.historyHours) {
  if (historyInFlight) return;
  historyInFlight = true;
  state.historyLoading = true;
  emit("history");
  try {
    const data = await api.getHistory(hours);
    state.historyHours = data.hours || hours;
    state.historyPoints = Array.isArray(data.points) ? data.points : [];
    state.historyError = null;
    state.lastHistoryAt = Date.now();

    if (!sparkSeeded && state.historyPoints.length > 0) {
      sparkSeeded = true;
      const recent = state.historyPoints.slice(-MAX_SPARK_POINTS);
      state.spark.cpu = recent.map((p) => p.cpu).filter(isValidNum);
      state.spark.ram = recent.map((p) => p.ram).filter(isValidNum);
      state.spark.watts = recent.map((p) => p.watts).filter(isValidNum);
      state.spark.temp = recent.map((p) => p.temp).filter(isValidNum);
    }
  } catch (err) {
    state.historyError = err.message || "Falha ao carregar série histórica";
  } finally {
    state.historyLoading = false;
    historyInFlight = false;
    emit("history");
  }
}

export async function fetchNetworkOnce() {
  if (networkInFlight) return;
  networkInFlight = true;
  state.networkLoading = true;
  try {
    const data = await api.getNetworkMonitor();
    state.networkData = data;
    state.networkError = null;
  } catch (err) {
    state.networkError = err.message || "Falha ao consultar monitor de rede";
  } finally {
    state.networkLoading = false;
    networkInFlight = false;
    emit("network");
  }
}

function stopTimers() {
  if (statsTimer) {
    window.clearInterval(statsTimer);
    statsTimer = null;
  }
  if (historyTimer) {
    window.clearInterval(historyTimer);
    historyTimer = null;
  }
  if (networkTimer) {
    window.clearInterval(networkTimer);
    networkTimer = null;
  }
}

function syncPollingSchedule() {
  stopTimers();
  if (document.hidden) {
    state.pausedByVisibility = true;
    emit("visibility");
    return;
  }
  state.pausedByVisibility = false;

  const needsLiveStats = state.route !== "logs";
  if (needsLiveStats) {
    fetchStatsOnce();
    statsTimer = window.setInterval(fetchStatsOnce, STATS_INTERVAL_MS);
  } else if (!state.stats) {
    fetchStatsOnce();
  }

  if (state.route === "hardware") {
    fetchHistoryOnce(state.historyHours);
    historyTimer = window.setInterval(
      () => fetchHistoryOnce(state.historyHours),
      HISTORY_INTERVAL_MS
    );
  } else if (!sparkSeeded) {
    fetchHistoryOnce(1);
  }

  if (state.route === "rede") {
    fetchNetworkOnce();
    networkTimer = window.setInterval(fetchNetworkOnce, NETWORK_INTERVAL_MS);
  }
}

export function setActiveRoute(route, params = {}) {
  const prevRoute = state.route;
  state.route = route;
  state.routeParams = params;
  if (params.project) {
    state.selectedLogProject = params.project;
  }
  if (prevRoute !== route || !statsTimer) {
    syncPollingSchedule();
  }
  emit("route");
}

export function setHistoryHours(hours) {
  const clean = hours === 24 ? 24 : 1;
  if (state.historyHours === clean && state.historyPoints.length > 0) return;
  state.historyHours = clean;
  fetchHistoryOnce(clean);
}

export function setSelectedLogProject(projectId) {
  state.selectedLogProject = projectId;
  emit("logProject");
}

export async function refreshActiveView() {
  const tasks = [fetchStatsOnce()];
  if (state.route === "hardware") {
    tasks.push(fetchHistoryOnce(state.historyHours));
  }
  if (state.route === "rede") {
    tasks.push(fetchNetworkOnce());
  }
  await Promise.all(tasks);
}

export function initStorePolling() {
  document.addEventListener("visibilitychange", () => {
    syncPollingSchedule();
  });
  syncPollingSchedule();
}
