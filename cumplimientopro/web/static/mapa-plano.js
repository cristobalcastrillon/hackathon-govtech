/* Mapa plano de Colombia (página de inicio).
 * Dibuja los límites departamentales (static/mapa/colombia-departamentos.json, generado por
 * scripts/mapa_colombia.py desde geoBoundaries/IGAC) y encima los municipios con procesos de SECOP II
 * del sismo (GET /api/inicio/mapa). Filtros por región y por rubro, acercar/alejar, arrastrar y una
 * ficha del municipio. Sin servicios externos: todo es SVG. */
(function () {
  "use strict";
  const svg = document.getElementById("mp-svg");
  if (!svg) return;
  const NS = "http://www.w3.org/2000/svg";
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const n0 = (x) => new Intl.NumberFormat("es-CO").format(Number(x || 0));
  const plata = (x) => (typeof window.corta === "function" ? window.corta(x) : "$" + n0(x));

  const REGIONES = [
    ["sismo", "Zona del sismo", ["Chocó", "Risaralda", "Caldas", "Quindío", "Valle del Cauca", "Antioquia", "Tolima"]],
    ["andina", "Andina", ["Antioquia", "Boyacá", "Caldas", "Cundinamarca", "Distrito Capital de Bogotá", "Huila", "Norte de Santander", "Quindío", "Risaralda", "Santander", "Tolima"]],
    ["caribe", "Caribe", ["Atlántico", "Bolívar", "Cesar", "Córdoba", "La Guajira", "Magdalena", "Sucre"]],
    ["pacifica", "Pacífica", ["Chocó", "Valle del Cauca", "Cauca", "Nariño"]],
    ["orinoquia", "Orinoquía", ["Arauca", "Casanare", "Meta", "Vichada"]],
    ["amazonia", "Amazonía", ["Amazonas", "Caquetá", "Guainía", "Guaviare", "Putumayo", "Vaupés"]],
  ];

  let base = { x: 0, y: 0, w: 1000, h: 1378 };
  let vista = { ...base };
  let proy = null;
  let muni = [];
  let rubroSel = "";
  let regionSel = "";
  const deptos = new Map(); // nombre -> path
  const capaD = document.createElementNS(NS, "g");
  const capaM = document.createElementNS(NS, "g");
  const capaE = document.createElementNS(NS, "g");
  svg.append(capaD, capaE, capaM);

  function el(tag, attrs, padre) {
    const n = document.createElementNS(NS, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (padre) padre.appendChild(n);
    return n;
  }
  const xy = (lon, lat) => [(lon - proy.lon0) * proy.k * proy.escala, (proy.lat1 - lat) * proy.escala];

  function aplicarVista() {
    svg.setAttribute("viewBox", `${vista.x} ${vista.y} ${vista.w} ${vista.h}`);
    const z = base.w / vista.w;
    capaM.querySelectorAll("circle").forEach((c) => c.setAttribute("r", c.dataset.r / Math.sqrt(z)));
    capaE.querySelectorAll("circle").forEach((c, i) => c.setAttribute("r", (10 + i * 9) / z));
    capaE.querySelectorAll("text").forEach((t) => t.setAttribute("font-size", 26 / z));
  }

  function encuadrar(caja, margen) {
    const m = margen ?? 0.12;
    const r = svg.getBoundingClientRect();
    const aspecto = r.width && r.height ? r.width / r.height : 0.75;
    let w = caja.w * (1 + m * 2), h = caja.h * (1 + m * 2);
    if (w / h > aspecto) h = w / aspecto; else w = h * aspecto;
    vista = { x: caja.x + caja.w / 2 - w / 2, y: caja.y + caja.h / 2 - h / 2, w, h };
    aplicarVista();
  }

  function zoom(f, cx, cy) {
    const px = cx ?? vista.x + vista.w / 2, py = cy ?? vista.y + vista.h / 2;
    const w = Math.min(base.w * 2.2, Math.max(60, vista.w / f));
    const h = (w * vista.h) / vista.w;
    vista = { x: px - ((px - vista.x) * w) / vista.w, y: py - ((py - vista.y) * h) / vista.h, w, h };
    aplicarVista();
  }

  function cajaDe(nombres) {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    nombres.forEach((n) => {
      const p = deptos.get(n);
      if (!p) return;
      const b = p.getBBox();
      x0 = Math.min(x0, b.x); y0 = Math.min(y0, b.y); x1 = Math.max(x1, b.x + b.width); y1 = Math.max(y1, b.y + b.height);
    });
    return isFinite(x0) ? { x: x0, y: y0, w: x1 - x0, h: y1 - y0 } : base;
  }

  /* ── tooltip y ficha ── */
  const tip = $("mp-tip");
  function verTip(ev, html) {
    const r = svg.parentElement.getBoundingClientRect();
    tip.innerHTML = html;
    tip.hidden = false;
    const x = Math.min(ev.clientX - r.left + 14, r.width - tip.offsetWidth - 8);
    tip.style.left = x + "px";
    tip.style.top = ev.clientY - r.top + 14 + "px";
  }
  const ocultarTip = () => { tip.hidden = true; };

  const porDepto = new Map();
  function ficha(m) {
    const f = $("mp-ficha");
    capaM.querySelectorAll(".sel").forEach((c) => c.classList.remove("sel"));
    const c = capaM.querySelector(`[data-id="${CSS.escape(m.id)}"]`);
    if (c) c.classList.add("sel");
    const rubros = Object.entries(m.rubros || {}).sort((a, b) => b[1] - a[1])
      .map(([r, n]) => `${esc(ETIQ[r] || r)} ${n0(n)}`).join(" · ");
    f.innerHTML = `<button type="button" class="mp-cerrar" aria-label="Cerrar">×</button>
      <h4>${esc(m.nombre)}</h4><p class="mp-sub">${esc(m.departamento)}</p>
      <div class="mp-num"><span><b>${n0(m.procesos)}</b>procesos</span><span><b>${n0(m.abiertos)}</b>abiertos</span><span><b>${esc(plata(m.monto_cop))}</b>precio base</span></div>
      <p class="mp-sub">${rubros}</p>
      <ul>${(m.muestra || []).map((p) => `<li><b>${esc(p.titulo)}</b><br>${esc(p.entidad)} · ${esc(plata(p.precio_base))}</li>`).join("")}</ul>`;
    f.hidden = false;
    f.querySelector(".mp-cerrar").onclick = () => { f.hidden = true; if (c) c.classList.remove("sel"); };
  }

  /* ── filtros ── */
  let ETIQ = {};
  function pintarMunicipios() {
    capaM.replaceChildren();
    const z = base.w / vista.w;
    const lista = muni.map((m) => ({ m, n: rubroSel ? (m.rubros || {})[rubroSel] || 0 : m.procesos }))
      .sort((a, b) => b.n - a.n);
    lista.forEach(({ m, n }) => {
      const [x, y] = xy(m.lon, m.lat);
      const r = 5 + Math.sqrt(n) * 2.4;
      const c = el("circle", { cx: x, cy: y, r: r / Math.sqrt(z), class: "mp-mun" + (n ? "" : " fuera"), "data-id": m.id, tabindex: n ? 0 : -1, role: "button", "aria-label": `${m.nombre}: ${n} procesos` }, capaM);
      c.dataset.r = r;
      c.addEventListener("mousemove", (ev) => verTip(ev, `<b>${esc(m.nombre)}</b><small>${esc(m.departamento)} · ${n0(n)} procesos</small>`));
      c.addEventListener("mouseleave", ocultarTip);
      c.addEventListener("click", (ev) => { ev.stopPropagation(); ficha(m); });
      c.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); ficha(m); } });
    });
    const vis = lista.filter((x) => x.n);
    $("mp-cuenta").textContent = `${n0(vis.reduce((s, x) => s + x.n, 0))} procesos en ${n0(vis.length)} municipios`;
  }

  function botones(cont, etiqueta, opciones, alElegir) {
    cont.innerHTML = `<span class="mp-lbl">${esc(etiqueta)}</span>` + opciones
      .map(([id, txt], i) => `<button type="button" data-v="${esc(id)}" aria-pressed="${i === 0}">${esc(txt)}</button>`).join("");
    cont.addEventListener("click", (ev) => {
      const b = ev.target.closest("button");
      if (!b) return;
      cont.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      alElegir(b.dataset.v);
    });
  }

  function elegirRegion(id) {
    regionSel = id;
    const reg = REGIONES.find((r) => r[0] === id);
    deptos.forEach((p, n) => p.classList.toggle("reg", !!reg && reg[2].includes(n)));
    $("mp-ficha").hidden = true;
    encuadrar(reg ? cajaDe(reg[2]) : base, reg ? 0.08 : 0.02);
  }

  /* ── arrastrar ── */
  let arrastre = null;
  svg.addEventListener("pointerdown", (ev) => {
    if (ev.target.closest(".mp-mun")) return;
    arrastre = { x: ev.clientX, y: ev.clientY, v: { ...vista }, movio: false };
    svg.setPointerCapture(ev.pointerId);
  });
  svg.addEventListener("pointermove", (ev) => {
    if (!arrastre) return;
    const r = svg.getBoundingClientRect();
    const s = Math.max(arrastre.v.w / r.width, arrastre.v.h / r.height);
    const dx = (ev.clientX - arrastre.x) * s, dy = (ev.clientY - arrastre.y) * s;
    if (Math.abs(dx) + Math.abs(dy) > 2) { arrastre.movio = true; svg.classList.add("arrastrando"); }
    vista = { ...arrastre.v, x: arrastre.v.x - dx, y: arrastre.v.y - dy };
    aplicarVista();
  });
  const soltar = () => { arrastre = null; svg.classList.remove("arrastrando"); };
  svg.addEventListener("pointerup", soltar);
  svg.addEventListener("pointercancel", soltar);
  document.querySelector(".mp-zoom").addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.dataset.mp === "mas") zoom(1.5);
    else if (b.dataset.mp === "menos") zoom(1 / 1.5);
    else {
      document.querySelectorAll("#mp-regiones button").forEach((x, i) => x.setAttribute("aria-pressed", String(i === 0)));
      elegirRegion("");
    }
  });

  /* ── carga ── */
  Promise.all([
    fetch("/static/mapa/colombia-departamentos.json").then((r) => r.json()),
    fetch("/api/inicio/mapa").then((r) => (r.ok ? r.json() : { municipios: [], rubros_totales: [] })).catch(() => ({ municipios: [], rubros_totales: [] })),
  ]).then(([geo, datos]) => {
    proy = geo.proyeccion;
    const [, , w, h] = geo.viewBox.split(" ").map(Number);
    base = { x: 0, y: 0, w, h };
    muni = (datos.municipios || []).filter((m) => typeof m.lat === "number" && typeof m.lon === "number");
    ETIQ = Object.fromEntries((datos.rubros_totales || []).map((r) => [r.id, r.nombre]));
    muni.forEach((m) => porDepto.set(m.departamento, (porDepto.get(m.departamento) || 0) + m.procesos));

    geo.departamentos.forEach((d) => {
      const p = el("path", { d: d.d, class: "mp-depto" + (porDepto.get(d.nombre) ? " con" : "") }, capaD);
      deptos.set(d.nombre, p);
      p.addEventListener("mousemove", (ev) => verTip(ev, `<b>${esc(d.nombre)}</b><small>${porDepto.get(d.nombre) ? `${n0(porDepto.get(d.nombre))} procesos del sismo` : "sin procesos del sismo"}</small>`));
      p.addEventListener("mouseleave", ocultarTip);
    });
    const ri = geo.recuadro_islas;
    if (ri) {
      el("rect", { x: ri.x, y: ri.y, width: ri.ancho, height: ri.alto, rx: 6, class: "mp-isla-caja" }, capaD);
      el("text", { x: ri.x + 6, y: ri.y + ri.alto + 16, class: "mp-isla-txt" }, capaD).textContent = "San Andrés y Providencia";
    }
    const ep = datos.epicentro;
    if (ep) {
      const [x, y] = xy(ep.lon, ep.lat);
      const g = el("g", { class: "mp-epi" }, capaE);
      [0, 1, 2].forEach((i) => el("circle", { cx: x, cy: y, r: 10 + i * 9, "stroke-width": 1.6 - i * 0.4, opacity: 1 - i * 0.3 }, g));
      el("text", { x: x - 14, y: y + 44, "text-anchor": "end" }, g).textContent = `Epicentro · Mw ${ep.magnitud}`;
    }
    pintarMunicipios();
    botones($("mp-regiones"), "Región", [["", "Colombia"], ...REGIONES.map((r) => [r[0], r[1]])], elegirRegion);
    botones($("mp-rubros"), "Rubro", [["", "Todos"], ...(datos.rubros_totales || []).map((r) => [r.id, r.nombre])], (id) => {
      rubroSel = id;
      $("mp-ficha").hidden = true;
      pintarMunicipios();
    });
    encuadrar(base, 0.02);
    svg.addEventListener("click", (ev) => { if (!ev.target.closest(".mp-mun") && !(arrastre && arrastre.movio)) $("mp-ficha").hidden = true; });
    window.addEventListener("resize", () => elegirRegion(regionSel));
  }).catch(() => {
    $("mp-cuenta").textContent = "No se pudo cargar el mapa";
  });
})();
