/* Route #/configuracoes: Screen DPMS, Backlight Slider, Telegram Alerts Switch & Config, Destructive Power Controls */

import { api } from "../api.js";
import { refreshActiveView } from "../store.js";
import { withButtonLoading } from "../ui/button-loading.js";
import { MISSING, escapeHtml, fmtDateTimeShort, isValidNum } from "../ui/format.js";
import { iconSvg } from "../ui/icons.js";
import { openDestructiveModal } from "../ui/modal.js";
import { showToast } from "../ui/toast.js";

const SOURCE_LABELS = {
  manual_panel: "Manual (Painel)",
  manual_telegram: "Manual (Telegram)",
  auto: "Automático (DPMS)",
};

const DEFAULT_CEBRASPE_MONITORS = [
  {
    id: "pm_ma_26",
    name: "PM MA 26",
    url: "https://www.cebraspe.org.br/concursos/pm_ma_26",
    items_count: null,
    active: false,
    status: "unavailable",
  },
  {
    id: "cbm_ma_26",
    name: "CBM MA 26",
    url: "https://www.cebraspe.org.br/concursos/cbm_ma_26",
    items_count: null,
    active: false,
    status: "unavailable",
  },
  {
    id: "doema",
    name: "DOEMA (Diário Oficial MA)",
    url: "https://diariooficial.ma.gov.br/index.php?page=busca&termo=Cebraspe",
    items_count: null,
    active: false,
    status: "unavailable",
  },
];

export const configuracoesView = {
  _sliderDragging: false,
  _formSeeded: false,
  _lastCheckTs: null,
  _cebraspeStatus: "unavailable",
  _tickTimer: null,

  mount(container) {
    this._sliderDragging = false;
    this._formSeeded = false;
    this._lastCheckTs = null;
    this._cebraspeStatus = "unavailable";
    if (this._tickTimer) {
      window.clearInterval(this._tickTimer);
      this._tickTimer = null;
    }

    container.innerHTML = `
      <div class="page-header">
        <div class="page-heading">
          <h1 class="page-title">Configurações e Controle</h1>
          <p class="page-subtitle">Controle físico de tela e brilho, notificações via Telegram, monitor Cebraspe e ações críticas de energia.</p>
        </div>
      </div>

      <div class="bento-grid stagger-grid">
        <!-- Display & Backlight -->
        <section class="card span-6" aria-label="Tela e Brilho">
          <div class="card-head">
            <div>
              <div class="section-label">Hardware Local</div>
              <h2 class="card-title">Display Físico e Backlight</h2>
            </div>
            <span class="badge badge-neutral" id="cfgScreenBadge">
              <span class="dot"></span>
              <span>${MISSING}</span>
            </span>
          </div>

          <div style="display:flex;gap:8px;margin-bottom:20px;flex-wrap:wrap">
            <button type="button" class="btn btn-secondary" id="cfgScreenOnBtn" style="flex:1">
              ${iconSvg("monitor", 16)}
              <span>Acender Tela</span>
            </button>
            <button type="button" class="btn btn-secondary" id="cfgScreenOffBtn" style="flex:1">
              ${iconSvg("monitor-off", 16)}
              <span>Apagar Tela</span>
            </button>
          </div>

          <div class="slider-wrap" style="margin-bottom:24px">
            <div style="display:flex;justify-content:space-between;align-items:center">
              <label for="cfgBrightSlider" class="field-label" style="display:inline-flex;align-items:center;gap:8px">
                ${iconSvg("sun", 16)}
                <span>Brilho do Painel Intel</span>
              </label>
              <span class="mono" id="cfgBrightVal" style="font-weight:600">${MISSING}</span>
            </div>
            <input
              id="cfgBrightSlider"
              type="range"
              class="range-slider"
              min="0"
              max="100"
              value="70"
              style="--pct:70%"
            />
            <span class="field-hint" id="cfgBrightHint">Ajuste em tempo real entre 0% e 100%.</span>
          </div>

          <div class="section-label" style="margin-bottom:8px">Eventos Recentes da Tela</div>
          <div id="cfgScreenEventsSlot" class="cfg-screen-events-slot"></div>
        </section>

        <div class="span-6 cfg-right-stack">
          <!-- Telegram Alerts -->
          <section class="card" aria-label="Alertas Telegram">
          <div class="card-head">
            <div>
              <div class="section-label">Monitoramento Remoto</div>
              <h2 class="card-title">Bot e Alertas no Telegram</h2>
            </div>
            <span class="badge badge-neutral" id="cfgTgBadge">
              <span class="dot"></span>
              <span>Não configurado</span>
            </span>
          </div>

          <form id="cfgTgForm" style="display:flex;flex-direction:column;gap:16px" autocomplete="off">
            <div class="switch-row">
              <div>
                <div class="field-label">Alertas automáticos e comandos</div>
                <div class="field-hint">Notifica boot, CPU acima de 75 °C, disco acima de 85% e queda de containers.</div>
              </div>
              <label class="switch" aria-label="Ativar alertas do Telegram">
                <input type="checkbox" id="cfgTgEnabled" checked />
                <span class="switch-track"><span class="switch-thumb"></span></span>
              </label>
            </div>

            <div class="field">
              <label class="field-label" for="cfgTgSecret">Credencial do Bot (@BotFather)</label>
              <input
                id="cfgTgSecret"
                type="password"
                class="input mono"
                placeholder="Deixe em branco para manter a credencial salva"
              />
            </div>

            <div class="field">
              <label class="field-label" for="cfgTgChatId">Chat ID Autorizado (@userinfobot)</label>
              <input
                id="cfgTgChatId"
                type="text"
                class="input mono"
                placeholder="Ex.: 123456789"
              />
              <span class="field-hint">Apenas mensagens vindas deste Chat ID podem executar comandos no servidor.</span>
            </div>

            <div class="tg-form-actions">
              <button type="submit" class="btn btn-primary" id="cfgTgSaveBtn" style="padding:0 20px">
                <span>Salvar Configuração</span>
              </button>
              <button type="button" class="btn btn-secondary" id="cfgTgTestBtn">
                ${iconSvg("send", 15)}
                <span>Testar Alerta</span>
              </button>
            </div>
          </form>
        </section>

          <!-- Cebraspe Monitors -->
          <section class="card" aria-label="Monitores Cebraspe">
            <div class="card-head">
              <div>
                <div class="section-label">Editais e Concursos</div>
                <h2 class="card-title">Monitores Cebraspe e DOEMA</h2>
              </div>
              <span class="badge badge-neutral" id="cfgCebraspeBadge">
                <span class="dot"></span>
                <span>Indisponível</span>
              </span>
            </div>

            <div class="monitor-list" id="cfgCebraspeList"></div>

            <div class="monitor-footer">
              <span class="field-hint mono" id="cfgCebraspeServiceHint">cebraspe-monitor.service</span>
              <button
                type="button"
                class="btn btn-primary"
                id="cfgCebraspeToggleBtn"
                data-monitor-action="start"
              >
                ${iconSvg("play", 15)}
                <span>Ativar</span>
              </button>
            </div>
          </section>
        </div>
      </div>

      <!-- Critical Power Zone -->
      <div class="bento-grid stagger-grid" style="margin-top:16px">
        <section class="card span-12" style="border-color:rgba(248, 113, 113, 0.28)" aria-label="Energia do Servidor">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:24px;flex-wrap:wrap">
            <div style="max-width:680px">
              <div class="section-label" style="color:var(--danger)">Zona Crítica</div>
              <h2 class="card-title" style="font-size:var(--fs-16);margin-top:4px">Energia e Ciclo de Vida do Servidor</h2>
              <p class="card-sub" style="margin-top:4px;font-size:var(--fs-13)">
                Reiniciar encerra conexões ativas e recarrega o sistema operacional e o serviço systemd automaticamente.
                Desligar corta a alimentação do Lenovo IdeaPad 320, exigindo acionamento físico do botão Power para religar.
              </p>
            </div>

            <div class="power-actions">
              <button type="button" class="btn btn-danger" id="cfgRebootBtn">
                ${iconSvg("rotate-ccw", 16)}
                <span>Reiniciar Servidor</span>
              </button>
              <button type="button" class="btn btn-danger" id="cfgShutdownBtn">
                ${iconSvg("power", 16)}
                <span>Desligar Servidor</span>
              </button>
            </div>
          </div>
        </section>
      </div>
    `;

    this._bindEvents(container);
    this._tickTimer = window.setInterval(() => {
      if (!document.hidden) {
        this._renderCebraspeBadge(container);
      }
    }, 1000);
  },

  unmount() {
    if (this._tickTimer) {
      window.clearInterval(this._tickTimer);
      this._tickTimer = null;
    }
  },

  _renderCebraspeBadge(container) {
    const cebraspeBadge = container.querySelector("#cfgCebraspeBadge");
    if (!cebraspeBadge) return;
    if (this._cebraspeStatus === "active") {
      let label = "Ativo";
      if (isValidNum(this._lastCheckTs) && this._lastCheckTs > 0) {
        const age = Math.max(0, Math.floor(Date.now() / 1000 - this._lastCheckTs));
        label = age < 5 ? "Ativo - agora" : `Ativo - há ${age}s`;
      }
      cebraspeBadge.className = "badge badge-ok";
      cebraspeBadge.innerHTML = `<span class="dot dot-ok"></span><span class="mono">${escapeHtml(label)}</span>`;
    } else if (this._cebraspeStatus === "inactive") {
      cebraspeBadge.className = "badge badge-neutral";
      cebraspeBadge.innerHTML = `<span class="dot"></span><span>Parado</span>`;
    } else {
      cebraspeBadge.className = "badge badge-warn";
      cebraspeBadge.innerHTML = `<span class="dot dot-warn"></span><span>Indisponível</span>`;
    }
  },

  _bindEvents(container) {
    const onBtn = container.querySelector("#cfgScreenOnBtn");
    const offBtn = container.querySelector("#cfgScreenOffBtn");
    const slider = container.querySelector("#cfgBrightSlider");
    const brightVal = container.querySelector("#cfgBrightVal");
    const tgForm = container.querySelector("#cfgTgForm");
    const tgSaveBtn = container.querySelector("#cfgTgSaveBtn");
    const tgTestBtn = container.querySelector("#cfgTgTestBtn");
    const cebraspeToggleBtn = container.querySelector("#cfgCebraspeToggleBtn");
    const rebootBtn = container.querySelector("#cfgRebootBtn");
    const shutdownBtn = container.querySelector("#cfgShutdownBtn");

    onBtn.addEventListener("click", () => {
      withButtonLoading(onBtn, "Acendendo...", async () => {
        try {
          await api.controlScreen("on");
          showToast({ type: "ok", title: "Tela acesa", message: "Sinal DPMS ativado no display local." });
        } catch (err) {
          showToast({ type: "danger", title: "Não foi possível acender a tela", message: err.message });
        } finally {
          await refreshActiveView();
        }
      });
    });

    offBtn.addEventListener("click", () => {
      withButtonLoading(offBtn, "Apagando...", async () => {
        try {
          await api.controlScreen("off");
          showToast({ type: "ok", title: "Tela apagada", message: "Economia DPMS ativada no display local." });
        } catch (err) {
          showToast({ type: "danger", title: "Não foi possível apagar a tela", message: err.message });
        } finally {
          await refreshActiveView();
        }
      });
    });

    slider.addEventListener("pointerdown", () => {
      this._sliderDragging = true;
    });
    slider.addEventListener("input", () => {
      this._sliderDragging = true;
      const val = Number(slider.value);
      slider.style.setProperty("--pct", `${val}%`);
      brightVal.textContent = `${val}%`;
    });
    slider.addEventListener("change", async () => {
      const val = Number(slider.value);
      this._sliderDragging = false;
      try {
        await api.setBacklight(val);
        showToast({ type: "ok", title: "Brilho atualizado", message: `Backlight ajustado para ${val}%.` });
      } catch (err) {
        showToast({ type: "danger", title: "Falha ao ajustar brilho", message: err.message });
      } finally {
        await refreshActiveView();
      }
    });

    tgForm.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const secretInput = container.querySelector("#cfgTgSecret");
      const chatInput = container.querySelector("#cfgTgChatId");
      const enabledInput = container.querySelector("#cfgTgEnabled");

      withButtonLoading(tgSaveBtn, "Salvando...", async () => {
        try {
          await api.saveAlertsConfig({
            bot_token: secretInput.value.trim(),
            chat_id: chatInput.value.trim(),
            enabled: enabledInput.checked,
          });
          secretInput.value = "";
          showToast({
            type: "ok",
            title: "Configuração salva",
            message: "Parâmetros do bot Telegram atualizados localmente.",
          });
        } catch (err) {
          showToast({ type: "danger", title: "Erro ao salvar", message: err.message });
        } finally {
          await refreshActiveView();
        }
      });
    });

    tgTestBtn.addEventListener("click", () => {
      withButtonLoading(tgTestBtn, "Enviando...", async () => {
        try {
          const res = await api.testAlert();
          showToast({
            type: "ok",
            title: "Alerta de teste enviado",
            message: res.message || "Verifique a mensagem recebida no Telegram.",
          });
        } catch (err) {
          showToast({ type: "danger", title: "Falha no teste do Telegram", message: err.message });
        }
      });
    });

    if (cebraspeToggleBtn) {
      cebraspeToggleBtn.addEventListener("click", () => {
        const action = cebraspeToggleBtn.getAttribute("data-monitor-action") || "start";
        const loadingLabel = action === "start" ? "Ativando..." : "Desativando...";
        withButtonLoading(cebraspeToggleBtn, loadingLabel, async () => {
          try {
            const res = await api.controlCebraspeMonitor(action);
            showToast({
              type: "ok",
              title: action === "start" ? "Monitor Cebraspe ativado" : "Monitor Cebraspe desativado",
              message: res.message || "Estado do serviço atualizado.",
            });
          } catch (err) {
            showToast({
              type: "danger",
              title: "Falha ao controlar Monitor Cebraspe",
              message: err.message,
            });
          } finally {
            await refreshActiveView();
          }
        });
      });
    }

    rebootBtn.addEventListener("click", () => {
      openDestructiveModal({
        title: "Reiniciar servidor agora?",
        description:
          "Todos os containers Docker, túneis Tailscale e sessões SSH ficarão indisponíveis por cerca de 45 a 90 segundos até a conclusão do boot.",
        confirmWord: "REINICIAR",
        confirmLabel: "Confirmar Reinicialização",
        onConfirm: async () => {
          try {
            await api.controlPower("reboot");
            showToast({
              type: "warn",
              title: "Reinicialização solicitada",
              message: "O servidor está reiniciando. O painel reconectará automaticamente.",
            });
          } catch (err) {
            showToast({ type: "danger", title: "Falha ao reiniciar", message: err.message });
            throw err;
          }
        },
      });
    });

    shutdownBtn.addEventListener("click", () => {
      openDestructiveModal({
        title: "Desligar servidor permanentemente?",
        description:
          "O sistema operacional encerrará todos os serviços e desligará o hardware. Não será possível religá-lo remotamente pela rede.",
        confirmWord: "DESLIGAR",
        confirmLabel: "Confirmar Desligamento",
        onConfirm: async () => {
          try {
            await api.controlPower("shutdown");
            showToast({
              type: "danger",
              title: "Desligamento em andamento",
              message: "Comando poweroff aceito pelo servidor.",
            });
          } catch (err) {
            showToast({ type: "danger", title: "Falha ao desligar", message: err.message });
            throw err;
          }
        },
      });
    });
  },

  update(container, state) {
    const d = state.stats;
    if (!d) return;

    // Screen state badge and button active state
    const scrBadge = container.querySelector("#cfgScreenBadge");
    const onBtn = container.querySelector("#cfgScreenOnBtn");
    const offBtn = container.querySelector("#cfgScreenOffBtn");
    if (onBtn && onBtn.dataset.loading !== "1") {
      onBtn.disabled = d.screen === "on";
    }
    if (offBtn && offBtn.dataset.loading !== "1") {
      offBtn.disabled = d.screen === "off";
    }
    if (scrBadge) {
      if (d.screen === "on") {
        scrBadge.className = "badge badge-ok";
        scrBadge.innerHTML = `<span class="dot dot-ok"></span><span>Tela Acesa</span>`;
      } else if (d.screen === "off") {
        scrBadge.className = "badge badge-warn";
        scrBadge.innerHTML = `<span class="dot dot-warn"></span><span>Tela Apagada</span>`;
      } else {
        scrBadge.className = "badge badge-neutral";
        scrBadge.innerHTML = `<span class="dot"></span><span>Estado Indisponível</span>`;
      }
    }

    // Backlight slider
    const bl = d.backlight || {};
    const slider = container.querySelector("#cfgBrightSlider");
    const brightVal = container.querySelector("#cfgBrightVal");
    const brightHint = container.querySelector("#cfgBrightHint");
    if (slider && brightVal && !this._sliderDragging) {
      if (isValidNum(bl.percent)) {
        slider.disabled = false;
        slider.value = String(bl.percent);
        slider.style.setProperty("--pct", `${bl.percent}%`);
        brightVal.textContent = `${bl.percent}%`;
        if (brightHint) {
          brightHint.textContent = `Hardware: ${bl.raw} / ${bl.max} níveis.`;
        }
      } else {
        slider.disabled = true;
        slider.value = "0";
        slider.style.setProperty("--pct", "0%");
        brightVal.innerHTML = `<span class="val-missing">${MISSING}</span>`;
        if (brightHint) {
          brightHint.textContent = "Controlador /sys/class/backlight/intel_backlight indisponível neste ambiente.";
        }
      }
    }

    // Screen events list
    const evSlot = container.querySelector("#cfgScreenEventsSlot");
    if (evSlot) {
      const events = Array.isArray(d.screen_events) ? d.screen_events : [];
      if (events.length === 0) {
        evSlot.innerHTML = `
          <div class="empty-state" style="min-height:110px;padding:16px">
            ${iconSvg("monitor", 22)}
            <div class="empty-desc">Nenhuma transição de tela registrada no banco local ainda.</div>
          </div>
        `;
      } else {
        const rowsHtml = events
          .map((ev) => {
            const isOn = ev.state === "on";
            let srcText = SOURCE_LABELS[ev.source] || ev.source;
            if (typeof ev.source === "string" && ev.source.startsWith("manual_panel:")) {
              const ip = ev.source.slice("manual_panel:".length);
              srcText = ip ? `Manual (Painel - ${ip})` : "Manual (Painel)";
            }
            return `
              <tr style="height:48px">
                <td>
                  <div style="font-weight:500">${escapeHtml(srcText)}</div>
                  <div class="mono" style="font-size:var(--fs-12);color:var(--text-muted)">${escapeHtml(fmtDateTimeShort(ev.ts))}</div>
                </td>
                <td style="text-align:right;width:104px">
                  <span class="badge ${isOn ? "badge-ok" : "badge-warn"}">
                    <span class="dot ${isOn ? "dot-ok" : "dot-warn"}"></span>
                    <span>${isOn ? "Acesa" : "Apagada"}</span>
                  </span>
                </td>
              </tr>
            `;
          })
          .join("");

        const existingScroll = evSlot.querySelector(".table-scroll");
        const existingTbody = existingScroll ? existingScroll.querySelector("tbody") : null;
        if (existingScroll && existingTbody) {
          const prevTop = existingScroll.scrollTop;
          existingTbody.innerHTML = rowsHtml;
          existingScroll.scrollTop = prevTop;
        } else {
          evSlot.innerHTML = `
            <div class="table-scroll">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>Origem e Horário</th>
                    <th style="text-align:right">Estado</th>
                  </tr>
                </thead>
                <tbody>
                  ${rowsHtml}
                </tbody>
              </table>
            </div>
          `;
        }
      }
    }

    // Telegram status
    const tg = d.telegram || {};
    const tgBadge = container.querySelector("#cfgTgBadge");
    if (tgBadge) {
      if (tg.configured && tg.enabled) {
        tgBadge.className = "badge badge-ok";
        tgBadge.innerHTML = `<span class="dot dot-ok"></span><span>Ativo</span>`;
      } else if (tg.configured && !tg.enabled) {
        tgBadge.className = "badge badge-warn";
        tgBadge.innerHTML = `<span class="dot dot-warn"></span><span>Pausado</span>`;
      } else {
        tgBadge.className = "badge badge-neutral";
        tgBadge.innerHTML = `<span class="dot"></span><span>Não configurado</span>`;
      }
    }

    if (!this._formSeeded) {
      this._formSeeded = true;
      const chatInput = container.querySelector("#cfgTgChatId");
      const enabledInput = container.querySelector("#cfgTgEnabled");
      if (chatInput && tg.chat_id) chatInput.value = tg.chat_id;
      if (enabledInput && tg.configured) enabledInput.checked = Boolean(tg.enabled);
    }

    // Cebraspe monitors status and list
    const monitors =
      Array.isArray(d.monitors) && d.monitors.length > 0
        ? d.monitors
        : DEFAULT_CEBRASPE_MONITORS;
    const serviceStatus =
      Array.isArray(d.monitors) && d.monitors.length > 0
        ? d.monitors[0].status || (d.monitors.some((m) => m.active) ? "active" : "inactive")
        : "unavailable";
    const isActive = serviceStatus === "active";
    this._cebraspeStatus = serviceStatus;
    const latestTs = monitors.reduce((acc, m) => {
      return isValidNum(m.last_check_ts) && m.last_check_ts > acc ? m.last_check_ts : acc;
    }, 0);
    this._lastCheckTs = latestTs > 0 ? latestTs : null;
    this._renderCebraspeBadge(container);

    const cebraspeList = container.querySelector("#cfgCebraspeList");
    if (cebraspeList) {
      cebraspeList.innerHTML = monitors
        .map((m) => {
          const countText = isValidNum(m.items_count)
            ? `${m.items_count} ${m.items_count === 1 ? "item monitorado" : "itens monitorados"}`
            : "Sem dados locais";
          const safeUrl =
            typeof m.url === "string" && (m.url.startsWith("https://") || m.url.startsWith("http://"))
              ? m.url
              : "";
          return `
            <div class="monitor-row">
              <div class="monitor-info">
                <div class="monitor-name">
                  <span class="dot ${m.active ? "dot-ok" : ""}"></span>
                  <span>${escapeHtml(m.name || m.id)}</span>
                </div>
                <div class="monitor-meta">${escapeHtml(countText)}</div>
              </div>
              ${
                safeUrl
                  ? `<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener noreferrer" class="monitor-link"><span>Abrir edital</span>${iconSvg("external-link", 14)}</a>`
                  : `<span class="field-hint">${MISSING}</span>`
              }
            </div>
          `;
        })
        .join("");
    }

    const cebraspeToggleBtn = container.querySelector("#cfgCebraspeToggleBtn");
    if (cebraspeToggleBtn && cebraspeToggleBtn.dataset.loading !== "1") {
      if (isActive) {
        cebraspeToggleBtn.className = "btn btn-danger";
        cebraspeToggleBtn.setAttribute("data-monitor-action", "stop");
        cebraspeToggleBtn.innerHTML = `${iconSvg("square", 15)}<span>Desativar</span>`;
      } else {
        cebraspeToggleBtn.className = "btn btn-primary";
        cebraspeToggleBtn.setAttribute("data-monitor-action", "start");
        cebraspeToggleBtn.innerHTML = `${iconSvg("play", 15)}<span>Ativar</span>`;
      }
    }
  },
};
