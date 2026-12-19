/* Accessible stackable toast notifications with auto-dismiss progress bar */

import { createIconEl } from "./icons.js";

const TYPE_META = {
  ok: { icon: "check-circle", cls: "toast-ok" },
  warn: { icon: "alert-triangle", cls: "toast-warn" },
  danger: { icon: "alert-circle", cls: "toast-danger" },
  info: { icon: "info", cls: "toast-info" },
};

export function showToast({ title, message = "", type = "info", durationMs = 4200 }) {
  const stack = document.getElementById("toastStack");
  if (!stack) return;

  const meta = TYPE_META[type] || TYPE_META.info;
  const item = document.createElement("div");
  item.className = `toast ${meta.cls}`;
  item.setAttribute("role", type === "danger" ? "alert" : "status");

  const iconWrap = document.createElement("span");
  iconWrap.className = "toast-icon";
  iconWrap.appendChild(createIconEl(meta.icon, 18));

  const body = document.createElement("div");
  body.className = "toast-body";

  const titleEl = document.createElement("div");
  titleEl.className = "toast-title";
  titleEl.textContent = title || "Notificação";
  body.appendChild(titleEl);

  if (message) {
    const msgEl = document.createElement("div");
    msgEl.className = "toast-msg";
    msgEl.textContent = message;
    body.appendChild(msgEl);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close";
  closeBtn.setAttribute("aria-label", "Fechar notificação");
  closeBtn.appendChild(createIconEl("x", 16));

  const progress = document.createElement("div");
  progress.className = "toast-progress";

  item.appendChild(iconWrap);
  item.appendChild(body);
  item.appendChild(closeBtn);
  item.appendChild(progress);
  stack.appendChild(item);

  let dismissed = false;
  const removeToast = () => {
    if (dismissed) return;
    dismissed = true;
    item.style.opacity = "0";
    item.style.transform = "translateY(6px)";
    item.style.transition = "opacity 160ms ease, transform 160ms ease";
    window.setTimeout(() => item.remove(), 170);
  };

  closeBtn.addEventListener("click", removeToast);

  if (durationMs > 0) {
    progress.style.transitionDuration = `${durationMs}ms`;
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => {
        progress.style.transform = "scaleX(0)";
      });
    });
    window.setTimeout(removeToast, durationMs);
  }
}
