/* Hash router with active nav state, dynamic <title>, and unknown-route fallback */

const VALID_ROUTES = {
  sistemas: { title: "Sistemas", docTitle: "Sistemas - Home Lab" },
  hardware: { title: "Hardware", docTitle: "Hardware - Home Lab" },
  rede: { title: "Rede", docTitle: "Rede da Casa - Home Lab" },
  logs: { title: "Logs", docTitle: "Logs - Home Lab" },
  configuracoes: { title: "Configurações", docTitle: "Configurações - Home Lab" },
};

export function parseHash(rawHash = window.location.hash) {
  const stripped = (rawHash || "").replace(/^#\/?/, "");
  const [pathPart, queryPart = ""] = stripped.split("?");
  const routeKey = (pathPart || "").split("/")[0].toLowerCase();

  const params = {};
  if (queryPart) {
    const usp = new URLSearchParams(queryPart);
    usp.forEach((v, k) => {
      params[k] = v;
    });
  }

  if (!routeKey) {
    return { route: "sistemas", params, isDefaultEmpty: true, isUnknown: false };
  }
  if (!Object.prototype.hasOwnProperty.call(VALID_ROUTES, routeKey)) {
    return { route: "sistemas", params: {}, isDefaultEmpty: false, isUnknown: true };
  }
  return { route: routeKey, params, isDefaultEmpty: false, isUnknown: false };
}

export function initRouter(onNavigate) {
  function handleHashChange() {
    const parsed = parseHash(window.location.hash);
    if (parsed.isUnknown) {
      window.location.replace("#/sistemas");
      return;
    }
    if (parsed.isDefaultEmpty && window.location.hash !== "#/sistemas") {
      window.history.replaceState(null, "", "#/sistemas");
    }

    const meta = VALID_ROUTES[parsed.route];
    document.title = meta.docTitle;
    const topTitle = document.getElementById("topbarRouteTitle");
    if (topTitle) topTitle.textContent = meta.title;

    document.querySelectorAll("[data-route]").forEach((link) => {
      const active = link.getAttribute("data-route") === parsed.route;
      link.classList.toggle("active", active);
      if (active) {
        link.setAttribute("aria-current", "page");
      } else {
        link.removeAttribute("aria-current");
      }
    });

    onNavigate(parsed.route, parsed.params);
  }

  window.addEventListener("hashchange", handleHashChange);
  handleHashChange();
}
