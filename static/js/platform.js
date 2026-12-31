(() => {
  "use strict";
  const config = window.AFCYBER || {};
  const all = (selector, root = document) => [...root.querySelectorAll(selector)];
  document.documentElement.classList.remove("no-js");

  all(".js-wa").forEach((link) => {
    const text = link.dataset.message || "Hola AFCyber Solutions, quiero información.";
    link.href = `https://wa.me/${config.whatsapp || "18299198058"}?text=${encodeURIComponent(text)}`;
    link.target = "_blank";
    link.rel = "noopener";
  });
  const year = document.getElementById("year");
  if (year) year.textContent = new Date().getFullYear();

  // Menú móvil: se cierra con Escape, al elegir un enlace o al tocar fuera.
  const nav = document.getElementById("mainNav");
  const toggle = nav && nav.querySelector(".nav-toggle");
  if (toggle) {
    const set = (open) => {
      nav.classList.toggle("nav-open", open);
      toggle.setAttribute("aria-expanded", String(open));
      toggle.setAttribute("aria-label", open ? "Cerrar menú" : "Abrir menú");
    };
    toggle.addEventListener("click", () => set(!nav.classList.contains("nav-open")));
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && nav.classList.contains("nav-open") && !nav.querySelector("details[open]")) { set(false); toggle.focus(); }
    });
    document.addEventListener("click", (event) => { if (!nav.contains(event.target) || event.target.closest(".site-menu a")) set(false); });
  }

  const top = document.getElementById("topButton");
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (top) {
    addEventListener("scroll", () => top.classList.toggle("show", scrollY > 900), { passive: true });
    top.addEventListener("click", () => scrollTo({ top: 0, behavior: calm ? "instant" : "smooth" }));
  }
  // Los accesos flotantes se apartan cuando taparían un botón, un enlace de acción o un campo.
  const floats = all(".wa-float, .assistant-toggle, .top-button");
  const targets = all("main a, main .btn, main .copy-button, main .form-control, main .form-select, main summary, main [role=tab], main input[type=checkbox], header .btn, header [role=tab], footer a");
  let queued = false;
  const avoid = () => {
    queued = false;
    const boxes = floats.map((item) => item.getBoundingClientRect());
    const hits = floats.map(() => false);
    targets.forEach((target) => {
      const r = target.getBoundingClientRect();
      if (!r.width || r.bottom < innerHeight - 260 || r.top > innerHeight) return;
      boxes.forEach((b, i) => { if (r.left < b.right + 4 && r.right > b.left - 4 && r.top < b.bottom + 4 && r.bottom > b.top - 4) hits[i] = true; });
    });
    floats.forEach((item, i) => item.classList.toggle("is-away", hits[i] && item !== document.activeElement && item.getAttribute("aria-expanded") !== "true"));
  };
  const plan = () => { if (!queued) { queued = true; requestAnimationFrame(avoid); } };
  addEventListener("scroll", plan, { passive: true });
  addEventListener("resize", plan);
  addEventListener("load", plan);
  plan();

  // Selector de productos con teclado, sin cambios automáticos.
  all("[data-showcase]").forEach((box) => {
    const tabs = all("[role=tab]", box);
    const choose = (tab, focus) => {
      tabs.forEach((item) => {
        const on = item === tab;
        const panel = document.getElementById(item.getAttribute("aria-controls"));
        item.setAttribute("aria-selected", String(on));
        item.tabIndex = on ? 0 : -1;
        panel.classList.toggle("is-on", on);
        if (on) all("img[data-src]", panel).forEach((img) => { img.srcset = img.dataset.srcset || ""; img.src = img.dataset.src; img.removeAttribute("data-src"); });
      });
      if (focus) tab.focus();
    };
    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => choose(tab));
      tab.addEventListener("keydown", (event) => {
        const move = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
        const target = move ? tabs[(index + move + tabs.length) % tabs.length] : { Home: tabs[0], End: tabs[tabs.length - 1] }[event.key];
        if (target) { event.preventDefault(); choose(target, true); }
      });
    });
  });

  const say = (button, text) => {
    const original = button.dataset.label || (button.dataset.label = button.textContent);
    button.textContent = text;
    setTimeout(() => { button.textContent = original; }, 2200);
  };
  all("[data-copy]").forEach((button) => button.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(button.dataset.copy); say(button, "Copiado"); }
    catch (_) { say(button, "Selecciónalo y cópialo"); }
  }));
  all("[data-share]").forEach((button) => button.addEventListener("click", async () => {
    const url = new URL(button.dataset.share, location.href).href;
    if (navigator.share) { try { await navigator.share({ title: document.title, url }); return; } catch (error) { if (error.name === "AbortError") return; } }
    try { await navigator.clipboard.writeText(url); say(button, "Enlace copiado"); } catch (_) { say(button, url); }
  }));
  all(".alert .btn-close").forEach((button) => button.addEventListener("click", () => button.closest(".alert").remove()));

  // Consulta breve: validación nativa, un medio de contacto y un solo envío a la vez.
  const quote = document.getElementById("quoteForm");
  if (quote) {
    const { email, phone } = quote.elements;
    const button = quote.querySelector('button[type="submit"]');
    const status = quote.querySelector(".quote-status");
    const label = button.textContent;
    const reset = () => { email.setCustomValidity(""); phone.setCustomValidity(""); };
    email.addEventListener("input", reset);
    phone.addEventListener("input", reset);
    quote.addEventListener("submit", (event) => {
      reset();
      if (!email.value.trim() && !phone.value.trim()) email.setCustomValidity("Indica un correo o teléfono de contacto.");
      if (!quote.reportValidity() || quote.dataset.sending === "true") { event.preventDefault(); return; }
      quote.dataset.sending = "true";
      button.disabled = true;
      button.textContent = "Guardando consulta…";
      status.textContent = "Espera la confirmación de guardado.";
    });
    addEventListener("pageshow", () => { quote.dataset.sending = "false"; button.disabled = false; button.textContent = label; status.textContent = ""; });
    const errors = quote.querySelector(".quote-errors");
    if (errors) errors.focus();
  }

  // Los iconos decorativos se cargan al final para no retrasar el contenido.
  if (config.icons && document.querySelector(".fa-solid,.fa-brands,.fa-regular")) {
    const sheet = document.createElement("link");
    sheet.rel = "stylesheet";
    sheet.href = config.icons;
    document.head.append(sheet);
  }
})();
