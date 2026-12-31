(() => {
  "use strict";
  const body = document.body;
  const button = document.querySelector(".enterprise-theme");
  if (button) {
    let preference = null;
    try { preference = localStorage.getItem("afcyber-theme"); } catch (_) { /* Storage may be disabled. */ }
    const apply = (theme) => {
      body.dataset.theme = theme;
      const light = theme === "light";
      button.textContent = light ? "Modo oscuro" : "Modo claro";
      button.setAttribute("aria-label", light ? "Cambiar a modo oscuro" : "Cambiar a modo claro");
      button.setAttribute("aria-pressed", String(!light));
    };
    apply(["light", "dark"].includes(preference) ? preference : "light");
    button.hidden = false;
    button.addEventListener("click", () => {
      const theme = body.dataset.theme === "light" ? "dark" : "light";
      preference = theme;
      apply(theme);
      try { localStorage.setItem("afcyber-theme", theme); } catch (_) { /* Session still works. */ }
    });
  }
  const menus = [...document.querySelectorAll(".enterprise-menu details")];
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    for (const menu of menus) if (menu.open) { menu.open = false; menu.querySelector("summary").focus(); }
  });
  document.addEventListener("click", (event) => {
    for (const menu of menus) if (menu.open && !menu.contains(event.target)) menu.open = false;
  });
})();
