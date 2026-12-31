(() => {
  "use strict";
  const input = document.getElementById("gallery-files");
  const preview = document.getElementById("gallery-preview");
  let previews = [];
  if (input && preview) input.addEventListener("change", () => {
    previews.forEach(URL.revokeObjectURL); previews = []; preview.replaceChildren();
    for (const file of [...input.files].slice(0, 8)) {
      if (!["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 8 * 1024 * 1024) continue;
      const url = URL.createObjectURL(file); previews.push(url);
      const image = document.createElement("img"); image.src = url; image.alt = "Previsualización: " + file.name;
      image.style.cssText = "width:160px;height:120px;object-fit:contain;margin:8px"; preview.append(image);
    }
  });
  window.addEventListener("pagehide", () => previews.forEach(URL.revokeObjectURL));
  const links = [...document.querySelectorAll("[data-gallery-open]")];
  const dialog = document.getElementById("enterprise-image-dialog");
  if (!dialog || typeof dialog.showModal !== "function") return;
  let index = 0; let source = null;
  const display = () => {
    const link = links[index]; const original = link.querySelector("img");
    const image = dialog.querySelector("img"); image.src = link.href; image.alt = original.alt;
    dialog.querySelector("p").textContent = link.dataset.title + " · " + (index + 1) + " / " + links.length;
  };
  links.forEach((link, i) => link.addEventListener("click", (event) => {
    event.preventDefault(); index = i; source = link; display(); dialog.showModal();
  }));
  const move = (delta) => { index = (index + delta + links.length) % links.length; display(); };
  dialog.querySelector("[data-gallery-close]").addEventListener("click", () => dialog.close());
  dialog.querySelector("[data-gallery-prev]").addEventListener("click", () => move(-1));
  dialog.querySelector("[data-gallery-next]").addEventListener("click", () => move(1));
  dialog.addEventListener("keydown", (event) => { if (event.key === "ArrowLeft") move(-1); if (event.key === "ArrowRight") move(1); });
  dialog.addEventListener("close", () => { dialog.querySelector("img").removeAttribute("src"); if (source) source.focus(); });
})();
