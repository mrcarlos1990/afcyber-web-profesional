(() => {
  "use strict";
  // Muestra solo las arquitecturas de la plataforma elegida.
  document.querySelectorAll("[data-platform]").forEach((platform) => {
    const architecture = platform.form.querySelector("[data-architecture]");
    const options = [...architecture.options];
    const file = platform.form.querySelector("input[type=file]");
    const refresh = () => {
      architecture.replaceChildren(...options.filter((option) => option.dataset.for === platform.value));
      architecture.selectedIndex = 0;
      if (file) file.accept = platform.value === "android" ? ".apk" : ".exe,.msi";
    };
    platform.addEventListener("change", refresh);
    refresh();
  });

  const form = document.getElementById("release-upload");
  if (!form) return;
  const progress = document.getElementById("release-progress");
  const status = document.getElementById("release-status");
  const pause = document.getElementById("release-pause");
  const button = form.querySelector("[type=submit]");
  let upload = null;
  let paused = false;

  const post = async (url, fields) => {
    const body = new FormData();
    body.append("_csrf_token", form.elements._csrf_token.value);
    Object.entries(fields).forEach(([name, value]) => body.append(name, value));
    const response = await fetch(url, { method: "POST", body, headers: { Accept: "application/json" } });
    let data = {};
    try { data = await response.json(); } catch (_) { data.error = "El servidor no respondió como se esperaba. Vuelve a intentarlo."; }
    return { ok: response.ok, code: response.status, data };
  };
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const stop = (message) => {
    status.textContent = message;
    button.disabled = false;
    button.textContent = upload ? "Reanudar" : "Subir y comprobar";
    pause.hidden = true;
  };

  const run = async (file) => {
    const base = `${form.action}/${upload.token}`;
    let failures = 0;
    while (upload.received < file.size) {
      if (paused) return stop("Carga en pausa. Puedes reanudarla sin volver a empezar.");
      let result;
      try {
        result = await post(`${base}/parte`, { offset: upload.received, part: file.slice(upload.received, upload.received + upload.part) });
      } catch (_) { result = null; }
      if (result && Number.isInteger(result.data.received)) { upload.received = result.data.received; failures = result.ok ? 0 : failures + 1; }
      else if (result && result.code < 500) { upload = null; return stop(result.data.error || "No se pudo continuar la carga."); }
      else failures += 1;
      if (failures > 5) return stop("Se perdió la conexión. Reanuda cuando vuelva; lo enviado se conserva.");
      if (failures) await wait(1000 * 2 ** (failures - 1));
      progress.value = 100 * upload.received / file.size;
      status.textContent = `Enviado ${Math.round(progress.value)} %`;
    }
    pause.hidden = true;
    status.textContent = "Comprobando versión, firma e integridad…";
    try {
      const result = await post(`${base}/finalizar`, {});
      if (result.ok) { location.href = result.data.url; return; }
      upload = null;
      stop(result.data.error);
    } catch (_) { stop("Se perdió la conexión al comprobar. Recarga la página para ver si se creó el borrador."); }
  };

  pause.addEventListener("click", () => { paused = true; });
  form.addEventListener("input", (event) => { if (upload && !button.disabled) { upload = null; button.textContent = "Subir y comprobar"; } });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = form.elements.package.files[0];
    if (!file) return;
    if (file.size > Number(form.dataset.max) * 1048576) return stop(`El archivo supera ${form.dataset.max} MB.`);
    paused = false;
    button.disabled = true;
    progress.hidden = false;
    pause.hidden = false;
    if (!upload) {
      const fields = { filename: file.name, size: file.size };
      ["product_id", "platform", "architecture", "version", "release_notes"].forEach((name) => { fields[name] = form.elements[name].value; });
      try {
        const start = await post(form.action, fields);
        if (!start.ok) return stop(start.data.error);
        upload = start.data;
      } catch (_) { return stop("No hay conexión con el servidor."); }
    }
    run(file);
  });
})();
