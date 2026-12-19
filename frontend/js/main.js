/* Frontend bootstrap: SVG sprite, collapsible sidebar, live status ticker, hash router, and view lifecycle */

import { initRouter } from "./router.js";
import {
  getState,
  initStorePolling,
  refreshActiveView,
  setActiveRoute,
  setHistoryHours,
  subscribe,
} from "./store.js";
import { withButtonLoading } from "./ui/button-loading.js";
import { MISSING, fmtUptime } from "./ui/format.js";
import { iconSvg, mountIconSprite } from "./ui/icons.js";
import { configuracoesView } from "./views/configuracoes.js";
import { hardwareView } from "./views/hardware.js";
import { logsView } from "./views/logs.js";
import { sistemasView } from "./views/sistemas.js";

const VIEWS = {
  sistemas: sistemasView,
  hardware: hardwareView,
  logs: logsView,
  configuracoes: configuracoesView,
};

let currentViewName = null;
let currentView = null;

function initSidebarCollapse() {
  const saved = window.localStorage.getItem("homelab.sidebarCollapsed") === "1";
  document.body.classList.toggle("sidebar-collapsed", saved);

  const toggleBtn = document.getElementById("sidebarToggleBtn");
  if (!toggleBtn) return;

  const syncIcon = () => {
    const collapsed = document.body.classList.contains("sidebar-collapsed");
    toggleBtn.innerHTML = iconSvg(collapsed ? "chevron-right" : "chevron-left", 18);
    toggleBtn.setAttribute("title", collapsed ? "Expandir menu" : "Recolher menu");
  };
  syncIcon();

  toggleBtn.addEventListener("click", () => {
    const next = !document.body.classList.contains("sidebar-collapsed");
    document.body.classList.toggle("sidebar-collapsed", next);
    window.localStorage.setItem("homelab.sidebarCollapsed", next ? "1" : "0");
    syncIcon();
  });
}

function renderTopbarSlot(state) {
  const slot = document.getElementById("topbarSlot");
  if (!slot) return;
  if (state.route !== "hardware") {
    slot.innerHTML = "";
    return;
  }
  const h = state.historyHours || 1;
  slot.innerHTML = `
    <div class="segmented" role="group" aria-label="Janela de histórico">
      <button type="button" class="seg-btn ${h === 1 ? "active" : ""}" data-top-hours="1">1h</button>
      <button type="button" class="seg-btn ${h === 24 ? "active" : ""}" data-top-hours="24">24h</button>
    </div>
  `;
}

function updateShellChrome(state) {
  const d = state.stats;
  const host = (d && d.hostname) || "Home Lab";
  const online = Boolean(d) && !state.statsError;

  const sbHost = document.getElementById("sidebarHostname");
  const mobHost = document.getElementById("mobileHostname");
  if (sbHost) {
    sbHost.textContent = host;
    sbHost.title = host;
  }
  if (mobHost) mobHost.textContent = host;

  const dotClass = online ? "dot dot-ok" : state.statsError ? "dot dot-danger" : "dot";
  const sbDot = document.getElementById("sidebarHostDot");
  const mobDot = document.getElementById("mobileHostDot");
  if (sbDot) sbDot.className = dotClass;
  if (mobDot) mobDot.className = dotClass;

  const upStr = d ? fmtUptime(d.uptime_sec) : MISSING;
  const tsIp = (d && d.network && d.network.tailscale_ip) || MISSING;

  const ftUp = document.getElementById("footerUptime");
  const ftTs = document.getElementById("footerTailscale");
  const ftCol = document.getElementById("footerCollapsedInfo");
  if (ftUp) ftUp.textContent = upStr;
  if (ftTs) {
    ftTs.textContent = tsIp;
    ftTs.title = tsIp === MISSING ? "Tailscale indisponível" : `Tailscale: ${tsIp}`;
  }
  if (ftCol) {
    ftCol.title = `${host} / Uptime: ${upStr} / Tailscale: ${tsIp} / v2.0`;
  }

  const sysMeta = document.getElementById("topbarSysMeta");
  if (sysMeta) {
    if (d) {
      const kern = d.kernel ? `Kernel ${d.kernel}` : "Ambiente local";
      sysMeta.textContent = `${kern} - Uptime ${upStr}`;
    } else if (state.statsError) {
      sysMeta.textContent = "Sem conexão com o servidor";
    }
  }

  updateLiveBadge(state);
  renderTopbarSlot(state);
}

function updateLiveBadge(state) {
  const liveDot = document.getElementById("liveDot");
  const liveText = document.getElementById("liveText");
  if (!liveDot || !liveText) return;

  if (state.pausedByVisibility) {
    liveDot.className = "dot dot-warn";
    liveText.textContent = "Pausado";
    return;
  }
  if (state.statsError) {
    liveDot.className = "dot dot-danger";
    liveText.textContent = "Offline";
    return;
  }
  if (!state.lastUpdatedAt) {
    liveDot.className = "dot dot-info";
    liveText.textContent = "Conectando...";
    return;
  }
  const sec = Math.max(0, Math.floor((Date.now() - state.lastUpdatedAt) / 1000));
  liveDot.className = "dot dot-live";
  liveText.textContent = sec <= 1 ? "Ao vivo - agora" : `Ao vivo - há ${sec}s`;
}

function bootstrap() {
  mountIconSprite();
  initSidebarCollapse();

  const refreshBtn = document.getElementById("manualRefreshBtn");
  if (refreshBtn) {
    refreshBtn.innerHTML = iconSvg("refresh", 16);
    refreshBtn.addEventListener("click", () => {
      withButtonLoading(refreshBtn, "", () => refreshActiveView());
    });
  }

  const topSlot = document.getElementById("topbarSlot");
  if (topSlot) {
    topSlot.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-top-hours]");
      if (btn) {
        const h = Number(btn.getAttribute("data-top-hours")) === 24 ? 24 : 1;
        setHistoryHours(h);
      }
    });
  }

  const viewContainer = document.getElementById("view");

  subscribe((state, topic) => {
    updateShellChrome(state);
    if (currentView && typeof currentView.update === "function") {
      currentView.update(viewContainer, state, topic);
    }
  });

  initRouter((route, params) => {
    if (currentView && currentViewName !== route && typeof currentView.unmount === "function") {
      currentView.unmount();
    }
    const routeChanged = currentViewName !== route;
    currentViewName = route;
    currentView = VIEWS[route] || VIEWS.sistemas;

    setActiveRoute(route, params);
    const st = getState();
    if (routeChanged) {
      currentView.mount(viewContainer, st);
      window.scrollTo({ top: 0, behavior: "auto" });
    }
    currentView.update(viewContainer, st, "route");
    updateShellChrome(st);
  });

  initStorePolling();

  // Lightweight 1s relative timestamp label refresh (only updates text node when tab is visible)
  window.setInterval(() => {
    if (!document.hidden) {
      updateLiveBadge(getState());
    }
  }, 1000);
}

bootstrap();
