/* Gráfico de control de precios. Lo usan /precios y el detalle del contrato.
   Un eje (precio unitario en pesos de hoy, escala logarítmica) contra la fecha de cada compra.
   Usa $, esc, NUM, plural y fecha de cupos_comun.js. */
"use strict";

const SVGNS = "http://www.w3.org/2000/svg";
const pesosC = (v) => "$ " + NUM(0).format(Math.round(Number(v || 0)));
const VEREDICTO = {
  PASS: ["Precio normal", "s-PASS"],
  SOFT_ALERT_AUDIT: ["Alerta: pide aval", "s-SOFT_ALERT_AUDIT"],
  HARD_BLOCK: ["Sobrecosto: bloqueado", "s-HARD_BLOCK"],
  SIN_REFERENCIA: ["Sin referencia", "s-PENDIENTE"],
};
const chipVeredicto = (v) => {
  const [t, c] = VEREDICTO[v] || [v, ""];
  return `<span class="chip ${c}">${esc(t)}</span>`;
};

function svgNodo(tag, attrs, padre) {
  const n = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
  if (padre) padre.appendChild(n);
  return n;
}

/* Barra compacta: dónde cae el precio frente a la mediana y los límites (para tablas). */
function barraControl(item) {
  const r = item.referencia || {};
  if (!r.cl) return '<span class="muted">—</span>';
  // Escala logarítmica entre la mitad de la mediana y un poco más allá del bloqueo o del precio
  const max = Math.log(Math.max(r.ucl * 1.25, item.precio_unitario * 1.05));
  const min = Math.log(Math.min(r.cl / 2, item.precio_unitario * 0.9));
  const esc01 = (v) => Math.max(0, Math.min(100, ((Math.log(v) - min) / (max - min)) * 100));
  return `<span class="pr-barra" role="img" aria-label="Precio ${esc(pesosC(item.precio_unitario))}; mediana ${esc(pesosC(r.cl))}; alerta ${esc(pesosC(r.uwl))}; bloqueo ${esc(pesosC(r.ucl))}">
    <i class="pr-zona ok" style="left:0;width:${esc01(r.uwl)}%"></i>
    <i class="pr-zona alerta" style="left:${esc01(r.uwl)}%;width:${esc01(r.ucl) - esc01(r.uwl)}%"></i>
    <i class="pr-zona bloqueo" style="left:${esc01(r.ucl)}%;right:0"></i>
    <i class="pr-cl" style="left:${esc01(r.cl)}%"></i>
    <i class="pr-precio v-${esc(item.veredicto)}" style="left:${esc01(item.precio_unitario)}%"></i>
  </span>`;
}

/* Gráfico grande: puntos = compras parecidas; líneas = mediana, alerta y bloqueo; rombo = el precio. */
function dibujarControl(caja, item) {
  caja.textContent = "";
  const r = item.referencia || {};
  const puntos = (item.puntos || []).filter((p) => p.precio_vp > 0 && p.fecha);
  if (!r.cl || !puntos.length) {
    caja.innerHTML = '<p class="muted">Sin compras parecidas suficientes para dibujar el gráfico.</p>';
    return;
  }
  const W = Math.max(320, caja.clientWidth || 680);
  const H = 300;
  const m = { l: 74, r: 150, t: 14, b: 30 };
  const ms = (iso) => Date.parse(iso + "T00:00:00Z");
  const xs = puntos.map((p) => ms(p.fecha));
  const x0 = Math.min(...xs) - 864e5 * 20;
  const x1 = Math.max(...xs, Date.now()) + 864e5 * 20;
  const ys = puntos.map((p) => p.precio_vp).concat([r.ucl, item.precio_unitario, r.cl]);
  const y0 = Math.log(Math.min(...ys) / 1.25);
  const y1 = Math.log(Math.max(...ys) * 1.25);
  const X = (t) => m.l + ((t - x0) / (x1 - x0)) * (W - m.l - m.r);
  const Y = (v) => H - m.b - ((Math.log(v) - y0) / (y1 - y0)) * (H - m.t - m.b);

  const svg = svgNodo("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "pr-svg", role: "img" }, caja);
  svgNodo("title", {}, svg).textContent =
    `Gráfico de control: ${plural(puntos.length, "compra parecida", "compras parecidas")}; mediana ${pesosC(r.cl)}, alerta ${pesosC(r.uwl)}, bloqueo ${pesosC(r.ucl)}; precio consultado ${pesosC(item.precio_unitario)}`;

  // Rejilla y eje Y (pocas marcas, recesivas): potencias de 10 y sus mitades dentro del rango
  const marcas = [];
  for (let e = Math.floor(y0 / Math.LN10); e <= Math.ceil(y1 / Math.LN10); e++) {
    for (const k of [1, 2, 5]) {
      const v = k * 10 ** e;
      if (Math.log(v) > y0 && Math.log(v) < y1) marcas.push(v);
    }
  }
  const pocas = marcas.length > 6 ? marcas.filter((v) => String(v)[0] === "1") : marcas;
  for (const v of pocas) {
    svgNodo("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v), class: "pr-grid" }, svg);
    const t = svgNodo("text", { x: m.l - 8, y: Y(v) + 4, "text-anchor": "end", class: "pr-eje" }, svg);
    t.textContent = v >= 1e6 ? `$${NUM(v >= 1e7 ? 0 : 1).format(v / 1e6)} M` : v >= 1e3 ? `$${NUM(0).format(v / 1e3)} mil` : `$${v}`;
  }
  // Eje X: un rótulo por año
  const a0 = new Date(x0).getUTCFullYear();
  const a1 = new Date(x1).getUTCFullYear();
  for (let a = a0; a <= a1; a++) {
    const t = Date.UTC(a, 0, 1);
    if (t < x0 || t > x1) continue;
    svgNodo("line", { x1: X(t), x2: X(t), y1: H - m.b, y2: H - m.b + 4, class: "pr-grid" }, svg);
    const tx = svgNodo("text", { x: X(t), y: H - 10, "text-anchor": "middle", class: "pr-eje" }, svg);
    tx.textContent = a;
  }

  // Líneas de control con su nombre al final (sin leyenda)
  const lineas = [
    ["cl", r.cl, "Mediana"],
    ["uwl", r.uwl, "Alerta (2σ)"],
    ["ucl", r.ucl, "Bloqueo (3σ)"],
  ];
  const usados = [];
  for (const [k, v, nombre] of lineas) {
    svgNodo("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v), class: `pr-l pr-${k}` }, svg);
    let y = Y(v) + 4;
    while (usados.some((u) => Math.abs(u - y) < 13)) y -= 13;
    usados.push(y);
    const t = svgNodo("text", { x: W - m.r + 8, y, class: "pr-rot" }, svg);
    t.textContent = `${nombre} ${pesosC(v)}`;
  }

  // Compras parecidas (anillo del color de superficie para separar puntos que se tocan)
  const tip = document.createElement("div");
  tip.className = "pr-tip";
  tip.hidden = true;
  caja.style.position = "relative";
  caja.appendChild(tip);
  const mostrar = (ev, html) => {
    tip.innerHTML = html;
    tip.hidden = false;
    const caj = caja.getBoundingClientRect();
    const x = ev.clientX - caj.left;
    tip.style.left = Math.min(x + 12, caj.width - 260) + "px";
    tip.style.top = ev.clientY - caj.top + 12 + "px";
  };
  const ocultar = () => (tip.hidden = true);
  for (const p of puntos) {
    const g = svgNodo("g", { class: "pr-pto", tabindex: "0" }, svg);
    svgNodo("circle", { cx: X(ms(p.fecha)), cy: Y(p.precio_vp), r: 12, class: "pr-hit" }, g);
    svgNodo("circle", { cx: X(ms(p.fecha)), cy: Y(p.precio_vp), r: 4.5, class: "pr-dot" }, g);
    const html = `<b>${esc(pesosC(p.precio_vp))}</b> en pesos de hoy<br><span class="muted">pagado ${esc(pesosC(p.precio_unitario))} el ${esc(p.fecha)} · ${esc(p.departamento || "")}</span><br>${esc(p.descripcion.slice(0, 110))}<br><span class="muted">orden TVEC ${esc(p.orden)} · parecido ${NUM(0).format(p.similitud * 100)} %</span>`;
    g.addEventListener("mousemove", (ev) => mostrar(ev, html));
    g.addEventListener("mouseleave", ocultar);
    g.addEventListener("focus", () => {
      const b = g.getBoundingClientRect();
      mostrar({ clientX: b.right, clientY: b.top }, html);
    });
    g.addEventListener("blur", ocultar);
  }

  // El precio consultado: rombo con su rótulo, a la fecha de hoy
  const hx = X(Math.min(Date.now(), x1 - 864e5 * 10));
  const hy = Y(item.precio_unitario);
  svgNodo("path", { d: `M${hx},${hy - 8}L${hx + 8},${hy}L${hx},${hy + 8}L${hx - 8},${hy}Z`, class: `pr-hoy v-${item.veredicto}` }, svg);
  const lt = svgNodo("text", { x: hx - 12, y: hy - 10, "text-anchor": "end", class: "pr-rot fuerte" }, svg);
  lt.textContent = `Este precio ${pesosC(item.precio_unitario)}`;
}

function tablaComparables(item) {
  const filas = (item.puntos || [])
    .map(
      (p) =>
        `<tr><td>${esc(p.fecha)}</td><td>${esc(corto(p.descripcion, 80))}</td><td>${esc(p.departamento || "")}</td><td class="n">${esc(pesosC(p.precio_unitario))}</td><td class="n">${esc(pesosC(p.precio_vp))}</td><td class="n">${NUM(0).format(p.similitud * 100)} %</td><td>${esc(p.orden)}</td></tr>`,
    )
    .join("");
  return `<div class="tabla-wrap"><table><thead><tr><th>Fecha</th><th>Descripción</th><th>Departamento</th><th class="n">Pagado</th><th class="n">En pesos de hoy</th><th class="n">Parecido</th><th>Orden TVEC</th></tr></thead><tbody>${filas}</tbody></table></div>`;
}
