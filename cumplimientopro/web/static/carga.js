/* Estados de carga de Forseti (ver carga.css).
 * - Forseti.esqueleto(forma, n): HTML de un esqueleto ('tarjetas', 'lista', 'filas', 'panel', 'validacion', 'pasos').
 * - Forseti.spinner(tamano): HTML del spinner con el isotipo.
 * - Forseti.pagando(true|false, texto): capa con el spinner mientras se registra un pago.
 * - [data-esq-hasta="#a, #b"]: el esqueleto se quita solo cuando alguno de esos elementos se ve.
 * Los esqueletos iniciales los pinta el servidor (templates/_esqueleto.html); este archivo los retira. */
(function () {
  "use strict";
  const F = (window.Forseti = window.Forseti || {});
  const L = (c) => `<span class="esq esq-linea ${c || ""}"></span>`;
  const ISO = '<svg class="iso-f" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M2 22V9A7 7 0 0 1 9 2V22Z"/><path d="M11 2H22V9H11Z"/><path d="M11 11H18A7 7 0 0 1 11 18Z"/></svg>';

  const FORMAS = {
    tarjetas: (n) => `<div class="esq-rejilla" style="--esq-cols:${n}">${Array.from({ length: n }, () => `<div class="esq-tarjeta"><span class="esq esq-cifra"></span>${L("media")}</div>`).join("")}</div>`,
    lista: (n) => `<div class="esq-tarjeta">${Array.from({ length: n }, () => `<div class="esq-fila"><span class="esq esq-circulo"></span><div>${L("media")}${L("larga")}${L("corta")}</div></div>`).join("")}</div>`,
    panel: (n) => `<div class="esq-tarjeta"><span class="esq esq-titulo"></span>${Array.from({ length: n }, (_, i) => L(["larga", "media", "larga", "corta"][i % 4])).join("")}</div>`,
    validacion: () => `<div class="esq-tarjeta"><span class="esq esq-titulo"></span>${L("larga")}<div class="esq-rejilla" style="--esq-cols:4;margin-top:14px">${Array.from({ length: 4 }, () => `<div class="esq-tarjeta">${L("corta")}${L("larga")}${L("media")}${L("larga")}</div>`).join("")}</div></div>`,
    pasos: (n) => Array.from({ length: n }, () => `<li class="esq-paso"><span class="esq esq-linea corta"></span><span class="esq esq-titulo"></span>${L("larga")}${L("media")}</li>`).join(""),
  };

  F.esqueleto = (forma, n) => {
    const f = FORMAS[forma] || FORMAS.panel;
    return `<div class="esq-bloque" role="status" aria-label="Cargando">${f(n || { tarjetas: 4, lista: 5, panel: 4, pasos: 4 }[forma] || 4)}</div>`;
  };
  F.filas = (columnas, n) =>
    Array.from({ length: n || 6 }, () => `<tr class="esq-tr">${Array.from({ length: columnas }, (_, i) => `<td>${L(i ? "media" : "larga")}</td>`).join("")}</tr>`).join("");
  F.spinner = (tam) => `<span class="iso-spin" style="--iso-tam:${tam || 56}px" role="status" aria-label="Procesando">${ISO}</span>`;

  let capa = null;
  F.pagando = (activo, texto) => {
    if (!capa) {
      capa = document.createElement("div");
      capa.className = "iso-capa";
      capa.hidden = true;
      capa.setAttribute("aria-live", "assertive");
      document.body.appendChild(capa);
    }
    if (activo) {
      capa.innerHTML = `<div class="iso-capa-caja">${F.spinner(64)}<b>Registrando el pago</b><span>${texto || "Se valida contra lo aprobado y lo recibido, y queda encadenado en el libro mayor."}</span></div>`;
      capa.hidden = false;
    } else {
      capa.hidden = true;
    }
  };

  function preparar() {
    document.querySelectorAll("[data-esq-hasta]").forEach((esq) => {
      const objetivos = esq.dataset.esqHasta.split(",").map((s) => document.querySelector(s.trim())).filter(Boolean);
      const revisar = () => {
        if (objetivos.some((o) => !o.hidden && o.offsetParent !== null)) {
          esq.remove();
          obs.disconnect();
        }
      };
      const obs = new MutationObserver(revisar);
      objetivos.forEach((o) => obs.observe(o, { attributes: true, attributeFilter: ["hidden", "style", "class"] }));
      revisar();
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", preparar);
  else preparar();
})();
