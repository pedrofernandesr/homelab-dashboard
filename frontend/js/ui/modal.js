/* Accessible confirmation modal with focus trap, Esc close, and typed destructive guard */

import { createIconEl } from "./icons.js";

let activeCleanup = null;

export function openDestructiveModal({
  title,
  description,
  confirmWord,
  confirmLabel,
  onConfirm,
}) {
  if (activeCleanup) {
    activeCleanup();
  }

  const root = document.getElementById("modalRoot");
  if (!root) return;

  const prevFocused = document.activeElement;

  const overlay = document.createElement("div");
  overlay.className = "modal-overlay";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-modal", "true");

  const dialog = document.createElement("div");
  dialog.className = "modal-dialog";

  const iconRing = document.createElement("div");
  iconRing.className = "modal-icon-ring";
  iconRing.appendChild(createIconEl("alert-triangle", 22));

  const heading = document.createElement("h2");
  heading.className = "modal-title";
  heading.id = "modalHeading";
  heading.textContent = title;
  overlay.setAttribute("aria-labelledby", "modalHeading");

  const desc = document.createElement("p");
  desc.className = "modal-desc";
  desc.textContent = description;

  const field = document.createElement("div");
  field.className = "field";

  const label = document.createElement("label");
  label.className = "field-label";
  label.setAttribute("for", "modalConfirmInput");
  label.textContent = `Digite ${confirmWord} para habilitar a ação:`;

  const input = document.createElement("input");
  input.type = "text";
  input.id = "modalConfirmInput";
  input.className = "input mono";
  input.autocomplete = "off";
  input.spellcheck = false;
  input.placeholder = confirmWord;

  field.appendChild(label);
  field.appendChild(input);

  const actions = document.createElement("div");
  actions.className = "modal-actions";

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn btn-secondary";
  cancelBtn.textContent = "Cancelar";

  const confirmBtn = document.createElement("button");
  confirmBtn.type = "button";
  confirmBtn.className = "btn btn-danger-solid";
  confirmBtn.disabled = true;
  confirmBtn.textContent = confirmLabel;

  actions.appendChild(cancelBtn);
  actions.appendChild(confirmBtn);

  dialog.appendChild(iconRing);
  dialog.appendChild(heading);
  dialog.appendChild(desc);
  dialog.appendChild(field);
  dialog.appendChild(actions);
  overlay.appendChild(dialog);
  root.appendChild(overlay);

  let busy = false;

  const close = () => {
    if (busy) return;
    overlay.classList.remove("open");
    document.removeEventListener("keydown", onKeyDown);
    activeCleanup = null;
    window.setTimeout(() => {
      overlay.remove();
      if (prevFocused && typeof prevFocused.focus === "function") {
        prevFocused.focus();
      }
    }, 200);
  };

  function onKeyDown(ev) {
    if (ev.key === "Escape") {
      ev.preventDefault();
      close();
      return;
    }
    if (ev.key === "Tab") {
      const focusables = Array.from(
        dialog.querySelectorAll("input, button:not(:disabled)")
      );
      if (focusables.length === 0) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (ev.shiftKey && document.activeElement === first) {
        ev.preventDefault();
        last.focus();
      } else if (!ev.shiftKey && document.activeElement === last) {
        ev.preventDefault();
        first.focus();
      }
    }
  }

  input.addEventListener("input", () => {
    confirmBtn.disabled = input.value.trim().toUpperCase() !== confirmWord.toUpperCase();
  });

  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !confirmBtn.disabled) {
      ev.preventDefault();
      confirmBtn.click();
    }
  });

  cancelBtn.addEventListener("click", close);
  overlay.addEventListener("click", (ev) => {
    if (ev.target === overlay) close();
  });

  confirmBtn.addEventListener("click", async () => {
    if (confirmBtn.disabled || busy) return;
    busy = true;
    confirmBtn.disabled = true;
    cancelBtn.disabled = true;
    input.disabled = true;
    const origText = confirmBtn.textContent;
    confirmBtn.innerHTML = `<span class="btn-spinner" aria-hidden="true"></span><span>Executando...</span>`;
    try {
      await onConfirm();
      busy = false;
      close();
    } catch {
      busy = false;
      cancelBtn.disabled = false;
      input.disabled = false;
      confirmBtn.disabled = false;
      confirmBtn.textContent = origText;
    }
  });

  document.addEventListener("keydown", onKeyDown);
  activeCleanup = close;

  window.requestAnimationFrame(() => {
    overlay.classList.add("open");
    input.focus();
  });
}
