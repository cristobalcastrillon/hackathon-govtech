/* Mapa plano de Colombia (página de inicio): vista completa, sin filtros ni zoom.
 * Dibuja los límites departamentales (static/mapa/colombia-departamentos.json, generado por
 * scripts/mapa_colombia.py desde geoBoundaries/IGAC) y encima los municipios con procesos de SECOP II
 * del sismo (GET /api/inicio/mapa). Se interactúa con las zonas: al pasar por un departamento o un
 * municipio se ve su resumen; al hacer clic, su ficha. Sin servicios externos: todo es SVG. */
(function () {
  "use strict";
  const svg = document.getElementById("mp-svg");
  if (!svg) return;
  const NS = "http://www.w3.org/2000/svg";
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const n0 = (x) => new Intl.NumberFormat("es-CO").format(Number(x || 0));
  const pl = (n, s, p) => (Number(n) === 1 ? s : p);
  const plata = (x) => (typeof window.corta === "function" ? window.corta(x) : "$" + n0(x));
  const tip = $("mp-tip"), fichaEl = $("mp-ficha");
  let proy = null, ETIQ = {};

  function el(tag, attrs, padre) {
    const n = document.createElementNS(NS, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (padre) padre.appendChild(n);
    return n;
  }
  const xy = (lon, lat) => [(lon - proy.lon0) * proy.k * proy.escala, (proy.lat1 - lat) * proy.escala];

  function verTip(ev, html) {
    if (!tip) return;
    const r = svg.parentElement.getBoundingClientRect();
    tip.innerHTML = html;
    tip.hidden = false;
    tip.style.left = Math.max(8, Math.min(ev.clientX - r.left + 14, r.width - tip.offsetWidth - 8)) + "px";
    tip.style.top = ev.clientY - r.top + 14 + "px";
  }
  const ocultarTip = () => { if (tip) tip.hidden = true; };

  function marcar(nodo) {
    svg.querySelectorAll(".sel").forEach((x) => x.classList.remove("sel"));
    if (nodo) nodo.classList.add("sel");
  }
  function cerrar() { if (fichaEl) fichaEl.hidden = true; marcar(null); }

  function mostrar(html, nodo) {
    if (!fichaEl) return;
    marcar(nodo);
    fichaEl.innerHTML = `<button type="button" class="mp-cerrar" aria-label="Cerrar">×</button>${html}`;
    fichaEl.hidden = false;
    fichaEl.querySelector(".mp-cerrar").onclick = cerrar;
  }

  const rubrosTxt = (rubros) => Object.entries(rubros || {}).sort((a, b) => b[1] - a[1])
    .map(([r, n]) => `${esc(ETIQ[r] || r)} ${n0(n)}`).join(" · ");

  function fichaMunicipio(m, nodo) {
    mostrar(`<h4>${esc(m.nombre)}</h4><p class="mp-sub">${esc(m.departamento)}</p>
      <div class="mp-num"><span><b>${n0(m.procesos)}</b>${pl(m.procesos, "proceso", "procesos")}</span><span><b>${n0(m.abiertos)}</b>${pl(m.abiertos, "abierto", "abiertos")}</span><span><b>${esc(plata(m.monto_cop))}</b>precio base</span></div>
      <p class="mp-sub">${rubrosTxt(m.rubros)}</p>
      <ul>${(m.muestra || []).map((p) => `<li><b>${esc(p.titulo)}</b><br>${esc(p.entidad)} · ${esc(plata(p.precio_base))}</li>`).join("")}</ul>`, nodo);
  }

  function fichaDepto(nombre, d, nodo) {
    if (!d) {
      mostrar(`<h4>${esc(nombre)}</h4><p class="mp-sub">Sin procesos de SECOP II relacionados con el sismo.</p>`, nodo);
      return;
    }
    const top = [...d.municipios].sort((a, b) => b.procesos - a.procesos);
    mostrar(`<h4>${esc(nombre)}</h4><p class="mp-sub">${n0(d.municipios.length)} ${pl(d.municipios.length, "municipio", "municipios")} con procesos del sismo</p>
      <div class="mp-num"><span><b>${n0(d.procesos)}</b>${pl(d.procesos, "proceso", "procesos")}</span><span><b>${n0(d.abiertos)}</b>${pl(d.abiertos, "abierto", "abiertos")}</span><span><b>${esc(plata(d.monto))}</b>precio base</span></div>
      <p class="mp-sub">${rubrosTxt(d.rubros)}</p>
      <ul>${top.slice(0, 6).map((m) => `<li><b>${esc(m.nombre)}</b> · ${n0(m.procesos)} ${pl(m.procesos, "proceso", "procesos")} · ${esc(plata(m.monto_cop))}</li>`).join("")}</ul>`, nodo);
  }

  Promise.all([
    fetch("/static/mapa/colombia-departamentos.json").then((r) => r.json()),
    fetch("/api/inicio/mapa").then((r) => (r.ok ? r.json() : {})).catch(() => ({})),
  ]).then(([geo, datos]) => {
    proy = geo.proyeccion;
    svg.setAttribute("viewBox", geo.viewBox);
    svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
    ETIQ = Object.fromEntries((datos.rubros_totales || []).map((r) => [r.id, r.nombre]));
    const muni = (datos.municipios || []).filter((m) => typeof m.lat === "number" && typeof m.lon === "number");

    const porDepto = new Map();
    muni.forEach((m) => {
      const d = porDepto.get(m.departamento) || { procesos: 0, abiertos: 0, monto: 0, rubros: {}, municipios: [] };
      d.procesos += m.procesos; d.abiertos += m.abiertos || 0; d.monto += m.monto_cop || 0; d.municipios.push(m);
      for (const [r, n] of Object.entries(m.rubros || {})) d.rubros[r] = (d.rubros[r] || 0) + n;
      porDepto.set(m.departamento, d);
    });

    const capaD = el("g", {}, svg), capaE = el("g", { class: "mp-epi" }, svg), capaM = el("g", {}, svg);
    geo.departamentos.forEach((dep) => {
      const d = porDepto.get(dep.nombre);
      const p = el("path", { d: dep.d, class: "mp-depto" + (d ? " con" : ""), tabindex: 0, role: "button",
        "aria-label": `${dep.nombre}: ${d ? `${d.procesos} ${pl(d.procesos, "proceso", "procesos")} del sismo` : "sin procesos del sismo"}` }, capaD);
      p.addEventListener("mousemove", (ev) => verTip(ev, `<b>${esc(dep.nombre)}</b><small>${d ? `${n0(d.procesos)} ${pl(d.procesos, "proceso", "procesos")} del sismo` : "sin procesos del sismo"}</small>`));
      p.addEventListener("mouseleave", ocultarTip);
      p.addEventListener("click", () => fichaDepto(dep.nombre, d, p));
      p.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); fichaDepto(dep.nombre, d, p); } });
    });
    const ri = geo.recuadro_islas;
    if (ri) {
      el("rect", { x: ri.x, y: ri.y, width: ri.ancho, height: ri.alto, rx: 6, class: "mp-isla-caja" }, capaD);
      el("text", { x: ri.x + 6, y: ri.y + ri.alto + 22, class: "mp-isla-txt" }, capaD).textContent = "San Andrés y Providencia";
    }
    const ep = datos.epicentro;
    if (ep) {
      const [x, y] = xy(ep.lon, ep.lat);
      [0, 1, 2].forEach((i) => el("circle", { cx: x, cy: y, r: 10 + i * 9, "stroke-width": 1.6 - i * 0.4, opacity: 1 - i * 0.3 }, capaE));
      el("text", { x: x - 16, y: y + 46, "text-anchor": "end" }, capaE).textContent = `Epicentro · Mw ${ep.magnitud}`;
    }
    [...muni].sort((a, b) => b.procesos - a.procesos).forEach((m) => {
      const [x, y] = xy(m.lon, m.lat);
      const c = el("circle", { cx: x, cy: y, r: 5 + Math.sqrt(m.procesos) * 2.4, class: "mp-mun", tabindex: 0, role: "button",
        "aria-label": `${m.nombre}: ${m.procesos} ${pl(m.procesos, "proceso", "procesos")}` }, capaM);
      c.addEventListener("mousemove", (ev) => verTip(ev, `<b>${esc(m.nombre)}</b><small>${esc(m.departamento)} · ${n0(m.procesos)} ${pl(m.procesos, "proceso", "procesos")}</small>`));
      c.addEventListener("mouseleave", ocultarTip);
      c.addEventListener("click", (ev) => { ev.stopPropagation(); fichaMunicipio(m, c); });
      c.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); fichaMunicipio(m, c); } });
    });
    document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") cerrar(); });
  }).catch(() => {
    svg.insertAdjacentHTML("afterend", '<p class="mp-error">No se pudo cargar el mapa.</p>');
  });
})();
