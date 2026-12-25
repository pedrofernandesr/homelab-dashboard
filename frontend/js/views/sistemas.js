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

const STORAGE_ORDER_KEY = "homelab.projects.order";
const STORAGE_RECENT_KEY = "homelab.projects.recent";
const STORAGE_OTHERS_OPEN_KEY = "homelab.projects.othersOpen";

function loadProjectOrder() {
  try {
    const raw = window.localStorage.getItem(STORAGE_ORDER_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((id) => typeof id === "string" && id) : [];
  } catch {
    return [];
  }
}

function saveProjectOrder(ids) {
  try {
    const clean = Array.isArray(ids) ? ids.filter((id) => typeof id === "string" && id) : [];
    window.localStorage.setItem(STORAGE_ORDER_KEY, JSON.stringify(clean));
  } catch {
    // Ignore storage quota or access errors
  }
}

function clearProjectOrder() {
  try {
    window.localStorage.removeItem(STORAGE_ORDER_KEY);
  } catch {
    // Ignore storage access errors
  }
}

function loadRecentProjects() {
  try {
    const raw = window.localStorage.getItem(STORAGE_RECENT_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed)
      ? parsed.filter((id) => typeof id === "string" && id).slice(0, 2)
      : [];
  } catch {
    return [];
  }
}

function recordRecentProject(id) {
  if (!id || typeof id !== "string") return;
  try {
    const current = loadRecentProjects().filter((item) => item !== id);
    const next = [id, ...current].slice(0, 2);
    window.localStorage.setItem(STORAGE_RECENT_KEY, JSON.stringify(next));
  } catch {
    // Ignore storage errors
  }
}

function loadOthersOpen() {
  try {
    return window.localStorage.getItem(STORAGE_OTHERS_OPEN_KEY) === "1";
  } catch {
    return false;
  }
}

function saveOthersOpen(isOpen) {
  try {
    window.localStorage.setItem(STORAGE_OTHERS_OPEN_KEY, isOpen ? "1" : "0");
  } catch {
    // Ignore storage errors
  }
}

function applyProjectOrder(projects, savedOrder) {
  if (!Array.isArray(savedOrder) || savedOrder.length === 0) {
    return [...projects];
  }
  const indexMap = new Map();
  savedOrder.forEach((id, idx) => {
    if (!indexMap.has(id)) indexMap.set(id, idx);
  });
  return [...projects].sort((a, b) => {
    const ia = indexMap.has(a.id) ? indexMap.get(a.id) : Number.MAX_SAFE_INTEGER;
    const ib = indexMap.has(b.id) ? indexMap.get(b.id) : Number.MAX_SAFE_INTEGER;
    return ia - ib;
  });
}

function reorderIds(currentIds, dragId, targetId) {
  const fromIdx = currentIds.indexOf(dragId);
  const toIdx = currentIds.indexOf(targetId);
  if (fromIdx === -1 || toIdx === -1 || fromIdx === toIdx) return [...currentIds];
  const next = [...currentIds];
  next.splice(fromIdx, 1);
  next.splice(toIdx, 0, dragId);
  return next;
}

function moveWithinGroup(currentIds, groupIds, pid, dir) {
  const pos = groupIds.indexOf(pid);
  if (pos === -1) return [...currentIds];
  const neighborPos = dir === "prev" ? pos - 1 : pos + 1;
  if (neighborPos < 0 || neighborPos >= groupIds.length) return [...currentIds];
  const neighborId = groupIds[neighborPos];
  const next = currentIds.filter((id) => id !== pid);
  const neighborIdx = next.indexOf(neighborId);
  if (neighborIdx === -1) return [...currentIds];
  const insertAt = dir === "prev" ? neighborIdx : neighborIdx + 1;
  next.splice(insertAt, 0, pid);
  return next;
}

function fmtIdleShort(seconds) {
  if (!isValidNum(seconds)) return "";
  if (seconds < 60) return "Ocioso <1m";
  const mins = Math.floor(seconds / 60);
  if (mins < 60) return `Ocioso ${mins}m`;
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem > 0 ? `Ocioso ${hrs}h${rem}m` : `Ocioso ${hrs}h`;
}

function renderWakeControls(p, idAttr, nameAttr) {
  if (p.protected) {
    return `
      <div class="project-wake-row project-wake-protected">
        <span class="project-wake-static">
          ${iconSvg("shield-check", 14)}
          <span>Sempre ativo</span>
        </span>
      </div>
    `;
  }
  const onDemand = Boolean(p.on_demand);
  const idleMin = isValidNum(p.idle_minutes) ? Math.max(1, Math.round(p.idle_minutes)) : 30;
  const presets = [15, 30, 60, 120];
  if (!presets.includes(idleMin)) {
    presets.push(idleMin);
    presets.sort((a, b) => a - b);
  }
  const optionsHtml = presets
    .map(
      (m) =>
        `<option value="${m}" ${m === idleMin ? "selected" : ""}>${m} min</option>`
    )
    .join("");
  const idleMeta =
    onDemand && p.status !== "stopped" && isValidNum(p.idle_seconds)
      ? `<span class="project-wake-idle mono">${escapeHtml(fmtIdleShort(p.idle_seconds))}</span>`
      : "";
  const toggleId = `wake-toggle-${idAttr}`;
  const selectId = `wake-idle-${idAttr}`;
  return `
    <div class="project-wake-row">
      <div class="project-wake-left">
        <label class="switch switch-compact" for="${toggleId}" title="Ativar Wake-on-Demand e auto-hibernação">
          <input
            type="checkbox"
            id="${toggleId}"
            data-proj-wake-toggle="1"
            data-proj-id="${idAttr}"
            data-proj-name="${nameAttr}"
            data-focus-key="wake-toggle:${idAttr}"
            ${onDemand ? "checked" : ""}
          />
          <span class="switch-track"><span class="switch-thumb"></span></span>
        </label>
        <label class="project-wake-label" for="${toggleId}">Sob demanda</label>
      </div>
      <div class="project-wake-right">
        ${idleMeta}
        <label for="${selectId}" class="sr-only">Tempo de ociosidade para ${nameAttr}</label>
        <select
          id="${selectId}"
          class="project-wake-select"
          data-proj-wake-idle="1"
          data-proj-id="${idAttr}"
          data-proj-name="${nameAttr}"
          data-focus-key="wake-idle:${idAttr}"
          ${onDemand ? "" : "disabled"}
        >
          ${optionsHtml}
        </select>
      </div>
    </div>
  `;
}

function renderProjectCard(p, groupName, idx, groupLen, isRecentStopped, host) {
  const st = projectStatusMeta(p);
  const useProxy = Boolean(p.on_demand && !p.protected && isValidNum(p.proxy_port));
  const openPort = useProxy ? p.proxy_port : p.port;
  const url = openPort ? `http://${host}:${openPort}` : "";
  const idAttr = escapeHtml(p.id);
  const nameAttr = escapeHtml(p.name);
  const prevDisabled = idx === 0 ? "disabled" : "";
  const nextDisabled = idx === groupLen - 1 ? "disabled" : "";
  const portText = useProxy
    ? `Porta ${escapeHtml(p.port)} / Proxy ${escapeHtml(p.proxy_port)}`
    : p.port
    ? `Porta ${escapeHtml(p.port)}`
    : `Porta ${MISSING}`;
  return `
    <article
      class="project-item"
      draggable="true"
      data-proj-card="${idAttr}"
      data-proj-group="${groupName}"
    >
      <div class="project-top">
        <div class="project-title-wrap">
          <span class="project-drag-handle" title="Arrastar para reordenar" aria-hidden="true">
            ${iconSvg("grip", 15)}
          </span>
          <h3 class="project-name truncate" title="${nameAttr}">${nameAttr}</h3>
          ${isRecentStopped ? `<span class="project-recent-tag">Recente</span>` : ""}
        </div>
        <span class="badge ${st.cls}">
          <span class="dot ${st.dot}"></span>
          <span>${escapeHtml(st.label)}</span>
        </span>
      </div>
      <div class="project-meta-row">
        <div class="project-endpoint">
          ${
            url
              ? `<span>${portText}</span><span>/</span><a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" class="truncate" title="${escapeHtml(url)}"><span>Abrir</span>${iconSvg("external-link", 14)}</a>`
              : `<span>${portText}</span>`
          }
        </div>
        <div class="project-order-controls" role="group" aria-label="Reordenar ${nameAttr}">
          <button
            type="button"
            class="project-order-btn"
            data-proj-move="prev"
            data-proj-id="${idAttr}"
            data-proj-group="${groupName}"
            data-focus-key="move-prev:${idAttr}"
            aria-label="Mover ${nameAttr} para posição anterior"
            title="Mover antes"
            ${prevDisabled}
          >
            ${iconSvg("chevron-left", 14)}
          </button>
          <button
            type="button"
            class="project-order-btn"
            data-proj-move="next"
            data-proj-id="${idAttr}"
            data-proj-group="${groupName}"
            data-focus-key="move-next:${idAttr}"
            aria-label="Mover ${nameAttr} para próxima posição"
            title="Mover depois"
            ${nextDisabled}
          >
            ${iconSvg("chevron-right", 14)}
          </button>
        </div>
      </div>
      ${renderWakeControls(p, idAttr, nameAttr)}
      <div class="project-actions">
        <button
          type="button"
          class="btn btn-secondary"
          data-proj-action="start"
          data-proj-id="${idAttr}"
          data-proj-name="${nameAttr}"
          data-focus-key="action-start:${idAttr}"
          ${p.status === "running" ? "disabled" : ""}
        >
          ${iconSvg("play", 15)}
          <span>Iniciar</span>
        </button>
        <button
          type="button"
          class="btn ${p.status === "stopped" ? "btn-secondary" : "btn-danger"}"
          data-proj-action="stop"
          data-proj-id="${idAttr}"
          data-proj-name="${nameAttr}"
          data-focus-key="action-stop:${idAttr}"
          ${p.status === "stopped" ? "disabled" : ""}
        >
          ${iconSvg("square", 15)}
          <span>Parar</span>
        </button>
        <a
          href="#/logs?project=${encodeURIComponent(p.id)}"
          class="btn btn-secondary"
          data-focus-key="action-logs:${idAttr}"
          aria-label="Ver logs de ${nameAttr}"
        >
          ${iconSvg("terminal", 15)}
          <span>Logs</span>
        </a>
      </div>
    </article>
  `;
}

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
  if (proj.waking) {
    return { cls: "badge-warn", dot: "dot-warn", label: "Iniciando..." };
  }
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
  _abortCtrl: null,
  _projectQuery: "",
  _draggingId: null,
  _draggingGroup: null,
  _lastOrderedIds: [],
  _lastGroupIds: { active: [], others: [] },
  _lastProjects: [],

  unmount() {
    if (this._abortCtrl) {
      this._abortCtrl.abort();
      this._abortCtrl = null;
    }
    this._draggingId = null;
    this._draggingGroup = null;
  },

  mount(container) {
    if (this._abortCtrl) {
      this._abortCtrl.abort();
    }
    this._abortCtrl = new AbortController();
    const { signal } = this._abortCtrl;

    lastProjectsSig = "";
    this._projectQuery = "";
    this._draggingId = null;
    this._draggingGroup = null;
    this._lastOrderedIds = [];
    this._lastGroupIds = { active: [], others: [] };
    this._lastProjects = [];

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

    container.addEventListener(
      "change",
      async (ev) => {
        const toggleEl = ev.target.closest("[data-proj-wake-toggle]");
        if (toggleEl) {
          const pid = toggleEl.getAttribute("data-proj-id");
          const pname = toggleEl.getAttribute("data-proj-name") || pid;
          const nextOnDemand = Boolean(toggleEl.checked);
          toggleEl.disabled = true;
          try {
            await api.updateProjectWakeConfig(pid, { on_demand: nextOnDemand });
            showToast({
              type: "ok",
              title: nextOnDemand ? "Wake-on-Demand ativado" : "Wake-on-Demand desativado",
              message: `${pname} atualizado com sucesso.`,
            });
          } catch (err) {
            toggleEl.checked = !nextOnDemand;
            showToast({
              type: "danger",
              title: `Falha ao configurar ${pname}`,
              message: err.message,
            });
          } finally {
            toggleEl.disabled = false;
            await refreshActiveView();
          }
          return;
        }

        const idleEl = ev.target.closest("[data-proj-wake-idle]");
        if (idleEl) {
          const pid = idleEl.getAttribute("data-proj-id");
          const pname = idleEl.getAttribute("data-proj-name") || pid;
          const mins = Number(idleEl.value);
          idleEl.disabled = true;
          try {
            await api.updateProjectWakeConfig(pid, { idle_minutes: mins });
            showToast({
              type: "ok",
              title: "Ociosidade atualizada",
              message: `${pname} hibernara apos ${mins} min sem acesso.`,
            });
          } catch (err) {
            showToast({
              type: "danger",
              title: `Falha ao configurar ${pname}`,
              message: err.message,
            });
          } finally {
            idleEl.disabled = false;
            await refreshActiveView();
          }
        }
      },
      { signal }
    );

    container.addEventListener(
      "input",
      (ev) => {
        const searchInput = ev.target.closest("#sysProjSearchInput");
        if (!searchInput) return;
        this._projectQuery = searchInput.value;
        const clearBtn = container.querySelector("#sysProjSearchClearBtn");
        if (clearBtn) {
          clearBtn.classList.toggle("visible", searchInput.value.length > 0);
        }
        this._renderProjects(container, this._lastProjects, true);
      },
      { signal }
    );

    container.addEventListener(
      "click",
      async (ev) => {
        const clearBtn = ev.target.closest("#sysProjSearchClearBtn");
        if (clearBtn) {
          const searchInput = container.querySelector("#sysProjSearchInput");
          if (searchInput) {
            searchInput.value = "";
            searchInput.focus();
          }
          clearBtn.classList.remove("visible");
          this._projectQuery = "";
          this._renderProjects(container, this._lastProjects, true);
          return;
        }

        const resetBtn = ev.target.closest("#sysProjResetOrderBtn");
        if (resetBtn) {
          clearProjectOrder();
          this._renderProjects(container, this._lastProjects, true);
          showToast({
            type: "info",
            title: "Ordem restaurada",
            message: "Os cards voltaram para a ordem padrão de projects.json.",
          });
          return;
        }

        const moveBtn = ev.target.closest("[data-proj-move]");
        if (moveBtn && !moveBtn.disabled) {
          const pid = moveBtn.getAttribute("data-proj-id");
          const dir = moveBtn.getAttribute("data-proj-move");
          const group = moveBtn.getAttribute("data-proj-group");
          const groupIds = this._lastGroupIds[group] || [];
          const nextOrder = moveWithinGroup(this._lastOrderedIds, groupIds, pid, dir);
          saveProjectOrder(nextOrder);
          this._renderProjects(container, this._lastProjects, true);
          return;
        }

        const projBtn = ev.target.closest("[data-proj-action]");
        if (projBtn) {
          const pid = projBtn.getAttribute("data-proj-id");
          const pname = projBtn.getAttribute("data-proj-name") || pid;
          const action = projBtn.getAttribute("data-proj-action");
          const verb = action === "start" ? "Iniciando..." : "Parando...";
          await withButtonLoading(projBtn, verb, async () => {
            try {
              await api.controlProject(pid, action);
              if (action === "start") {
                recordRecentProject(pid);
              }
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
      },
      { signal }
    );

    container.addEventListener(
      "dragstart",
      (ev) => {
        const card = ev.target.closest("[data-proj-card]");
        if (!card) return;
        if (ev.target.closest("button, a, input")) {
          ev.preventDefault();
          return;
        }
        const pid = card.getAttribute("data-proj-card");
        const group = card.getAttribute("data-proj-group");
        if (!pid || !group) return;
        this._draggingId = pid;
        this._draggingGroup = group;
        if (ev.dataTransfer) {
          ev.dataTransfer.effectAllowed = "move";
          ev.dataTransfer.setData("text/plain", pid);
        }
        card.classList.add("is-dragging");
      },
      { signal }
    );

    container.addEventListener(
      "dragover",
      (ev) => {
        if (!this._draggingId) return;
        const targetCard = ev.target.closest("[data-proj-card]");
        container.querySelectorAll(".project-item.is-drag-over").forEach((el) => {
          if (el !== targetCard) el.classList.remove("is-drag-over");
        });
        if (!targetCard) return;
        const targetId = targetCard.getAttribute("data-proj-card");
        const targetGroup = targetCard.getAttribute("data-proj-group");
        if (targetId && targetId !== this._draggingId && targetGroup === this._draggingGroup) {
          ev.preventDefault();
          if (ev.dataTransfer) {
            ev.dataTransfer.dropEffect = "move";
          }
          targetCard.classList.add("is-drag-over");
        }
      },
      { signal }
    );

    container.addEventListener(
      "dragleave",
      (ev) => {
        const targetCard = ev.target.closest("[data-proj-card]");
        if (targetCard && !targetCard.contains(ev.relatedTarget)) {
          targetCard.classList.remove("is-drag-over");
        }
      },
      { signal }
    );

    container.addEventListener(
      "drop",
      (ev) => {
        if (!this._draggingId) return;
        const targetCard = ev.target.closest("[data-proj-card]");
        if (!targetCard) return;
        const targetId = targetCard.getAttribute("data-proj-card");
        const targetGroup = targetCard.getAttribute("data-proj-group");
        if (!targetId || targetId === this._draggingId || targetGroup !== this._draggingGroup) {
          return;
        }
        ev.preventDefault();
        const nextOrder = reorderIds(this._lastOrderedIds, this._draggingId, targetId);
        saveProjectOrder(nextOrder);
        this._draggingId = null;
        this._draggingGroup = null;
        container.querySelectorAll(".project-item.is-dragging, .project-item.is-drag-over").forEach((el) => {
          el.classList.remove("is-dragging", "is-drag-over");
        });
        this._renderProjects(container, this._lastProjects, true);
      },
      { signal }
    );

    container.addEventListener(
      "dragend",
      () => {
        this._draggingId = null;
        this._draggingGroup = null;
        container.querySelectorAll(".project-item.is-dragging, .project-item.is-drag-over").forEach((el) => {
          el.classList.remove("is-dragging", "is-drag-over");
        });
        this._renderProjects(container, this._lastProjects, false);
      },
      { signal }
    );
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
            <div class="projects-toolbar">
              <div class="input-icon-wrap projects-search-wrap">
                ${iconSvg("search", 15)}
                <label for="sysProjSearchInput" class="sr-only">Filtrar projetos</label>
                <input
                  id="sysProjSearchInput"
                  type="text"
                  class="input"
                  style="padding-right:34px"
                  placeholder="Filtrar projetos por nome ou porta..."
                  autocomplete="off"
                />
                <button type="button" class="input-clear-btn" id="sysProjSearchClearBtn" aria-label="Limpar busca">
                  ${iconSvg("x", 14)}
                </button>
              </div>
              <button type="button" class="btn btn-ghost projects-reset-btn" id="sysProjResetOrderBtn" hidden>
                ${iconSvg("rotate-ccw", 14)}
                <span>Restaurar ordem</span>
              </button>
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

  _renderProjects(container, projects, force = false) {
    const projSlot = container.querySelector("#sysProjectsSlot");
    if (!projSlot) return;
    const hasBusyBtn = projSlot.querySelector('[data-loading="1"]');
    if (!force && (hasBusyBtn || this._draggingId)) return;

    const savedOrder = loadProjectOrder();
    const recentIds = loadRecentProjects();
    const othersOpenSaved = loadOthersOpen();
    const q = this._projectQuery.trim().toLowerCase();

    const resetBtn = container.querySelector("#sysProjResetOrderBtn");
    if (resetBtn) {
      resetBtn.hidden = savedOrder.length === 0;
    }

    const sig = JSON.stringify({ projects, savedOrder, recentIds, q, othersOpenSaved });
    if (!force && sig === lastProjectsSig) return;
    lastProjectsSig = sig;

    const activeEl = document.activeElement;
    const activeFocusKey =
      activeEl && projSlot.contains(activeEl) ? activeEl.getAttribute("data-focus-key") : null;

    if (projects.length === 0) {
      this._lastOrderedIds = [];
      this._lastGroupIds = { active: [], others: [] };
      projSlot.innerHTML = `
        <div class="empty-state">
          ${iconSvg("layers", 28)}
          <div class="empty-title">Nenhum projeto configurado</div>
          <div class="empty-desc">Adicione suas aplicações Docker Compose em projects.json a partir do modelo projects.example.json.</div>
        </div>
      `;
      return;
    }

    const ordered = applyProjectOrder(projects, savedOrder);
    this._lastOrderedIds = ordered.map((p) => p.id);

    const filtered = q
      ? ordered.filter(
          (p) =>
            String(p.name || "").toLowerCase().includes(q) ||
            String(p.id || "").toLowerCase().includes(q) ||
            String(p.port || "").toLowerCase().includes(q)
        )
      : ordered;

    if (filtered.length === 0) {
      this._lastGroupIds = { active: [], others: [] };
      projSlot.innerHTML = `
        <div class="empty-state">
          ${iconSvg("search", 26)}
          <div class="empty-title">Nenhum projeto encontrado</div>
          <div class="empty-desc">Nenhum resultado para "${escapeHtml(this._projectQuery.trim())}".</div>
        </div>
      `;
      return;
    }

    const recentSet = new Set(recentIds);
    const activeGroup = [];
    const othersGroup = [];
    for (const p of filtered) {
      if (p.status === "running" || p.status === "partial" || recentSet.has(p.id)) {
        activeGroup.push(p);
      } else {
        othersGroup.push(p);
      }
    }

    this._lastGroupIds = {
      active: activeGroup.map((p) => p.id),
      others: othersGroup.map((p) => p.id),
    };

    const host = window.location.hostname || "localhost";
    const activeHtml =
      activeGroup.length > 0
        ? `<div class="projects-grid">${activeGroup
            .map((p, idx) =>
              renderProjectCard(
                p,
                "active",
                idx,
                activeGroup.length,
                p.status === "stopped" && recentSet.has(p.id),
                host
              )
            )
            .join("")}</div>`
        : `<div class="projects-empty-inline">Nenhum projeto em execução ou iniciado recentemente.</div>`;

    const shouldOpen = q ? true : othersOpenSaved;
    const othersHtml =
      othersGroup.length > 0
        ? `
          <details class="projects-collapsible" id="sysOtherProjectsDetails" ${shouldOpen ? "open" : ""}>
            <summary class="projects-collapsible-summary" data-focus-key="summary-others">
              <span>Demais projetos (${othersGroup.length})</span>
              ${iconSvg("chevron-right", 16, "projects-collapsible-chevron")}
            </summary>
            <div class="projects-collapsible-body">
              <div class="projects-grid">
                ${othersGroup
                  .map((p, idx) =>
                    renderProjectCard(p, "others", idx, othersGroup.length, false, host)
                  )
                  .join("")}
              </div>
            </div>
          </details>
        `
        : "";

    projSlot.innerHTML = `
      <div class="projects-group">
        <div class="projects-group-head">
          <span class="section-label">Em execução e Recentes</span>
          <span class="card-sub mono">${activeGroup.length}</span>
        </div>
        ${activeHtml}
      </div>
      ${othersHtml}
    `;

    const detailsEl = projSlot.querySelector("#sysOtherProjectsDetails");
    if (detailsEl) {
      detailsEl.addEventListener("toggle", () => {
        if (!this._projectQuery.trim() && detailsEl.open !== loadOthersOpen()) {
          saveOthersOpen(detailsEl.open);
        }
      });
    }

    if (activeFocusKey) {
      const esc =
        window.CSS && typeof window.CSS.escape === "function"
          ? window.CSS.escape(activeFocusKey)
          : activeFocusKey.replace(/"/g, '\\"');
      let targetFocus = projSlot.querySelector(`[data-focus-key="${esc}"]`);
      if (!targetFocus || targetFocus.disabled) {
        if (activeFocusKey.startsWith("move-prev:")) {
          const pid = activeFocusKey.slice("move-prev:".length);
          const altEsc =
            window.CSS && typeof window.CSS.escape === "function"
              ? window.CSS.escape(`move-next:${pid}`)
              : `move-next:${pid}`.replace(/"/g, '\\"');
          targetFocus = projSlot.querySelector(`[data-focus-key="${altEsc}"]`);
        } else if (activeFocusKey.startsWith("move-next:")) {
          const pid = activeFocusKey.slice("move-next:".length);
          const altEsc =
            window.CSS && typeof window.CSS.escape === "function"
              ? window.CSS.escape(`move-prev:${pid}`)
              : `move-prev:${pid}`.replace(/"/g, '\\"');
          targetFocus = projSlot.querySelector(`[data-focus-key="${altEsc}"]`);
        }
      }
      if (targetFocus && !targetFocus.disabled) {
        targetFocus.focus({ preventScroll: true });
      }
    }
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

    // Managed Projects (grouped, collapsible, searchable, reorderable)
    const projects = Array.isArray(d.projects) ? d.projects : [];
    this._lastProjects = projects;
    const runningProjs = projects.filter((p) => p.status === "running").length;
    const projSummary = container.querySelector("#sysProjSummary");
    if (projSummary) {
      const cls = runningProjs > 0 ? "badge-ok" : "badge-neutral";
      const dotCls = runningProjs > 0 ? "dot-ok" : "";
      projSummary.className = `badge ${cls}`;
      projSummary.innerHTML = `<span class="dot ${dotCls}"></span><span>${runningProjs}/${projects.length} rodando</span>`;
    }

    this._renderProjects(container, projects, false);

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
