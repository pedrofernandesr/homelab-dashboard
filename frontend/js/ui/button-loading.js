/* Async POST button loading guard preventing double clicks */

export async function withButtonLoading(button, loadingLabel, asyncTask) {
  if (!button || button.dataset.loading === "1") return;
  const originalHtml = button.innerHTML;
  const wasDisabled = button.disabled;

  button.dataset.loading = "1";
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  if (loadingLabel) {
    button.innerHTML = `<span class="btn-spinner" aria-hidden="true"></span><span>${loadingLabel}</span>`;
  } else {
    button.innerHTML = `<span class="btn-spinner" aria-hidden="true"></span>`;
  }

  try {
    return await asyncTask();
  } finally {
    button.dataset.loading = "0";
    button.removeAttribute("aria-busy");
    button.disabled = wasDisabled;
    button.innerHTML = originalHtml;
  }
}
