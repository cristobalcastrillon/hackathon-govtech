/* Tablero del Estado (/estado): recursos, prioridades difusas por completitud, proyectos,
   proveedores (documentos y SARLAFT) y facturas por pagar. Solo pinta lo que da /api/estado. */
"use strict";

let D = null;
const VISIBLES = 5;
const SEM_PMO = { ATRASADO: ["Atrasado", "mal"], EN_RIESGO: ["En riesgo", "aviso"], AL_DIA: ["Al día", "bien"], FINALIZADO: ["Finalizado", "neutro"] };
const BANDA = { P1: "Prioridad 1 · crítica", P2: "Prioridad 2 · alta", P3: "Prioridad 3 · media", P4: "Prioridad 4 · baja" };
const SEGMENTO = {
  pagado: ["Pagado", "te-c-pagado"],
  comprometido: ["Comprometido sin pagar", "te-c-comp"],
  disponible: ["Disponible", "te-c-disp"],
  reserva: ["Reserva", "te-c-res"],
  otro: ["Otro", "te-c-otro"],
};
const IR = { prioridades: "#prioridades", proyectos: "#proyectos", proveedores: "#proveedores", facturas: "#facturas", ejecucion: "/ejecucion" };
const coma = (x, d = 1) => NUM(d).format(Number(x || 0));
const pesosExactos = (x) => "$" + NUM(0).format(Number(x || 0));
const fechaCorta = (iso) => (iso ? new Date(iso).toLocaleDateString("es-CO", { day: "numeric", month: "short", year: "numeric" }) : "");

function mostrar(id) {
  $(id).hidden = false;
}

async function iniciar() {
  try {
    D = await api("GET", "/api/estado");
  } catch (e) {
    $("cargando").hidden = true;
    const caja = $("sin-acceso");
    caja.hidden = false;
    caja.innerHTML = `<h3>Sin acceso al tablero</h3><p>${esc(e.message || "")}</p><p>El tablero es de Gobierno territorial y Nación. Si usted es de una de esas entidades, pida a un administrador que le asigne su grupo.</p>`;
    return;
  }
  $("cargando").hidden = true;
  pintarAlertas();
  pintarRecursos();
  pintarPrioridades();
  pintarProyectos();
  pintarProveedores();
  pintarFacturas();
  $("pie").textContent =
    `Libro ${D.libro} · versión ${D.version} · huella ${String(D.hash_cabeza || "").slice(0, 16)}… · corte ${fechaCorta(D.hoy)}` +
    (D.simulado ? " · incluye datos simulados del escenario de demostración" : "");
}

/* ── Alertas ─────────────────────────────────────────────────────── */
function pintarAlertas() {
  const caja = $("alertas");
  caja.hidden = false;
  if (!D.alertas.length) {
    caja.innerHTML = `<span class="te-alerta bien">Todo en orden: no hay alertas</span>`;
    return;
  }
  caja.innerHTML = D.alertas
    .map((a) => `<a class="te-alerta ${esc(a.nivel)}" href="${esc(IR[a.ir] || "#")}">${esc(a.texto)}</a>`)
    .join("");
}

/* ── 1 · Recursos ────────────────────────────────────────────────── */
function kpi(nombre, valor, nota, clase = "") {
  return `<div class="te-kpi ${clase}"><span class="te-kpi-n">${esc(nombre)}</span><b>${esc(valor)}</b>${nota ? `<span class="muted">${esc(nota)}</span>` : ""}</div>`;
}

function pintarRecursos() {
  const r = D.recursos;
  mostrar("recursos");
  $("kpis").innerHTML =
    kpi("Presupuesto", plata(r.total), plural(r.aportantes, "aportante", "aportantes")) +
    kpi("Comprometido", plata(r.comprometido), `${pct((100 * r.comprometido) / (r.total || 1))} del presupuesto`) +
    kpi("Pagado", plata(r.pagado), `${pct(r.pct_pagado)} del presupuesto`) +
    kpi("Disponible", plata(r.disponible), r.deficit ? `déficit ${plata(r.deficit)}` : "sin comprometer", "destacado");
  const partes = r.barra.filter((s) => s.monto > 0);
  $("barra").setAttribute("aria-label", partes.map((s) => `${SEGMENTO[s.clave][0]} ${plata(s.monto)}`).join(", "));
  $("barra").innerHTML = partes
    .map((s) => `<span class="${SEGMENTO[s.clave][1]}" style="width:${Math.max(s.pct, 0.6)}%" title="${esc(SEGMENTO[s.clave][0])}: ${esc(plata(s.monto))}"></span>`)
    .join("");
  $("leyenda").innerHTML = r.barra
    .map((s) => `<span><i class="${SEGMENTO[s.clave][1]}"></i>${esc(SEGMENTO[s.clave][0])} <b>${esc(plata(s.monto))}</b></span>`)
    .join("");
  $("nota-recursos").textContent =
    `La necesidad reportada es ${plata(r.necesidad)}: lo comprometido cubre el ${pct(r.completitud_pct)}.` +
    (r.falta_para_necesidad ? ` Aun gastando todo el presupuesto faltarían ${plata(r.falta_para_necesidad)}; por eso se prioriza.` : "");
}

/* ── 2 · Prioridades (motor difuso) ──────────────────────────────── */
function curvaSVG(rubro, ancho, alto, grande = false) {
  const m = grande ? { i: 34, d: 12, a: 10, b: 36 } : { i: 2, d: 2, a: 4, b: 4 };
  const w = ancho - m.i - m.d;
  const h = alto - m.a - m.b;
  const X = (c) => m.i + (c / 100) * w;
  const Y = (p) => m.a + h - (p / 100) * h;
  const linea = rubro.curva.map(([c, p]) => `${X(c).toFixed(1)},${Y(p).toFixed(1)}`).join(" ");
  const cx = X(Math.min(100, rubro.completitud_pct));
  const cy = Y(rubro.puntaje);
  let ejes = "";
  if (grande) {
    ejes = D.prioridades.bandas
      .filter((b) => b.desde > 0)
      .map((b) => `<line x1="${m.i}" x2="${m.i + w}" y1="${Y(b.desde)}" y2="${Y(b.desde)}" class="te-g-banda"/><text x="${m.i - 4}" y="${Y(b.desde) + 4}" text-anchor="end" class="te-g-txt">${b.desde}</text>`)
      .join("");
    ejes += [0, 25, 50, 75, 100].map((c) => `<text x="${X(c)}" y="${alto - 20}" text-anchor="middle" class="te-g-txt">${c} %</text>`).join("");
    ejes += `<text x="${m.i + w / 2}" y="${alto - 2}" text-anchor="middle" class="te-g-txt">completitud del rubro →</text>`;
  }
  const etiqueta = `Prioridad según completitud: hoy ${coma(rubro.completitud_pct)} % de completitud da ${coma(rubro.puntaje)} puntos`;
  return `<svg class="te-curva${grande ? " grande" : ""}" viewBox="0 0 ${ancho} ${alto}" width="${ancho}" height="${alto}" role="img" aria-label="${esc(etiqueta)}">${ejes}<polyline points="${linea}" class="te-g-linea"/><circle cx="${cx}" cy="${cy}" r="${grande ? 5 : 3.5}" class="te-g-punto"/></svg>`;
}

function barraCompletitud(x) {
  return `<span class="te-comp" title="Completitud ${esc(coma(x))} %"><span style="width:${Math.min(100, Math.max(0, x))}%"></span></span>`;
}

function detalleRubro(r) {
  const vars = r.variables;
  const est = r.variables_estimadas ? ` <span class="muted">(estimadas a partir del diagnóstico)</span>` : "";
  const conj = r.completitud_conjuntos
    .map(([k, v]) => `<li><span>${esc(k)}</span>${barraCompletitud(100 * v)}<b>${esc(coma(v, 2))}</b></li>`)
    .join("");
  const reglas = r.reglas
    .map((x) => `<li><b>${esc(x.codigo)}</b> ${esc(x.texto)}<span class="te-regla-n">se activa ${esc(coma(100 * x.activacion, 0))} % → vale ${esc(x.salida)}</span></li>`)
    .join("");
  let formula = "";
  if (!r.cubierta && r.reglas.length) {
    const arriba = r.reglas.map((x) => `${coma(x.activacion, 2)}×${x.salida}`).join(" + ");
    const abajo = r.reglas.map((x) => coma(x.activacion, 2)).join(" + ");
    formula = `<p class="te-formula">(${esc(arriba)}) ÷ (${esc(abajo)}) = <b>${esc(coma(r.puntaje, 1))}</b> → ${esc(BANDA[r.banda] || r.banda)}</p>`;
  }
  return `<div class="te-porque">
    <ol class="te-pasos">
      <li><h4>Lo que mide</h4>
        <ul class="te-vars">
          <li><span>Completitud</span><b>${esc(coma(r.completitud_pct))} %</b><span class="muted">${esc(plata(r.comprometido))} de ${esc(plata(r.necesidad_fase))}</span></li>
          <li><span>Urgencia</span><b>${esc(coma(vars.urgencia.valor, 0))}</b><span class="muted">${esc(vars.urgencia.nivel)}</span></li>
          <li><span>Severidad del daño</span><b>${esc(coma(vars.severidad.valor, 0))}</b><span class="muted">${esc(vars.severidad.nivel)}</span></li>
          <li><span>Vulnerabilidad</span><b>${esc(coma(vars.vulnerabilidad.valor, 0))}</b><span class="muted">${esc(vars.vulnerabilidad.nivel)}</span></li>
        </ul>${est}</li>
      <li><h4>Cómo lo lee el motor</h4><p class="muted">La completitud no es "sí o no": pertenece en parte a cada conjunto.</p><ul class="te-conj">${conj}</ul></li>
      <li><h4>Reglas que se activan</h4><ul class="te-reglas">${reglas}</ul></li>
      <li><h4>Resultado</h4>${formula || `<p>${esc(r.motivo)}</p>`}
        <p>Recibiría <b>${esc(pct(r.plata_nueva_pct))}</b> de los recursos nuevos (${esc(plata(r.plata_nueva))}).</p><p class="muted">Tope vigente ${esc(plata(r.tope))} · disponible ${esc(plata(r.disponible))}</p></li>
    </ol>
    <div class="te-curva-grande"><h4>Si este rubro se completara…</h4>${curvaSVG(r, 360, 190, true)}<p class="muted">El punto es hoy. A la derecha, más completo: la prioridad baja y los recursos pasan a los demás.</p></div>
  </div>`;
}

function filaRubro(r, i) {
  return `<details class="te-rubro b-${esc(r.banda)}">
    <summary>
      <span class="te-pos">${i + 1}</span>
      <span class="te-rubro-nom"><b>${esc(r.nombre)}</b><span class="muted">${esc(r.motivo)}</span></span>
      <span class="te-rubro-comp">${barraCompletitud(r.completitud_pct)}<span class="muted">${esc(coma(r.completitud_pct))} % completo · faltan ${esc(plata(r.falta))}</span></span>
      <span class="te-rubro-prio"><b>${esc(coma(r.puntaje, 0))}</b><span class="chip te-${esc(r.banda)}">${esc(r.banda)}</span></span>
      <span class="te-rubro-plata"><b>${esc(pct(r.plata_nueva_pct))}</b><span class="muted">de recursos nuevos</span></span>
      ${curvaSVG(r, 96, 34)}
    </summary>
    ${detalleRubro(r)}
  </details>`;
}

function como() {
  const P = D.prioridades;
  const W = 520, H = 160, i = 30, d = 10, a = 14, b = 38;
  const w = W - i - d, h = H - a - b;
  const X = (c) => i + (c / 100) * w;
  const Y = (v) => a + h - v * h;
  const formas = P.conjuntos_completitud.map(([nombre, q], k) => {
    let pts;
    if (q.length === 3 && q[0] === 0) pts = [[0, 1], [q[1], 1], [q[2], 0]];
    else if (q.length === 3) pts = [[q[0], 0], [q[1], 1], [q[2], 1]];
    else pts = [[q[0], 0], [q[1], 1], [q[2], 1], [q[3], 0]];
    const medio = pts.reduce((s, p) => s + p[0], 0) / pts.length;
    return `<polyline points="${pts.map(([c, v]) => `${X(c)},${Y(v)}`).join(" ")}" class="te-g-conj c${k}"/><text x="${X(medio)}" y="${a - 2}" text-anchor="middle" class="te-g-txt c${k}">${esc(nombre)}</text>`;
  });
  const puntos = P.rubros
    .map((r, n) => `<circle cx="${X(Math.min(100, r.completitud_pct))}" cy="${Y(0) + 6 + (n % 3) * 5}" r="3" class="te-g-rubro"><title>${esc(r.nombre)}: ${esc(coma(r.completitud_pct))} %</title></circle>`)
    .join("");
  const ejes = [0, 25, 50, 75, 100].map((c) => `<text x="${X(c)}" y="${H - 4}" text-anchor="middle" class="te-g-txt">${c} %</text>`).join("");
  return `<div class="te-como-in">
    <ol>
      <li><b>Mide la completitud</b> de cada rubro: lo comprometido frente a su necesidad en la fase actual. Lo que le falta (100 % − completitud) es lo que el motor llama <i>brecha</i>.</li>
      <li><b>La lee en conjuntos difusos</b>: "le falta mucho", "va a medias", "casi completo". Un rubro puede estar en dos a la vez.</li>
      <li><b>Cruza con la urgencia, la severidad del daño y la vulnerabilidad</b> del territorio con 9 reglas (por ejemplo: "urgencia crítica y le falta mucho → 95").</li>
      <li><b>Promedia</b> las reglas según cuánto se activa cada una: da un puntaje de 0 a 100 y una banda (P1 ≥ 80, P2 ≥ 60, P3 ≥ 40, P4).</li>
      <li><b>Reparte el saldo libre</b> (${esc(plata(P.bolsa_libre))}) en proporción a prioridad × lo que le falta, sin pasar la necesidad. Lo propone; los topes cambian solo cuando la Nación lo aprueba.</li>
    </ol>
    <figure><svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Conjuntos difusos de completitud y dónde está cada rubro">${formas.join("")}${puntos}${ejes}</svg>
    <figcaption class="muted">Los puntos son los rubros de hoy.</figcaption></figure>
  </div>`;
}

function pintarPrioridades() {
  const P = D.prioridades;
  mostrar("prioridades");
  const btn = $("btn-como");
  btn.onclick = () => {
    const c = $("como");
    if (c.hidden && !c.innerHTML) c.innerHTML = como();
    c.hidden = !c.hidden;
    btn.setAttribute("aria-expanded", String(!c.hidden));
  };
  const filas = P.rubros.map(filaRubro);
  const resto = filas.length - VISIBLES;
  $("rubros").innerHTML =
    filas.slice(0, VISIBLES).join("") +
    (resto > 0 ? `<div id="rubros-resto" hidden>${filas.slice(VISIBLES).join("")}</div><button type="button" class="btn-sec btn-pq te-mas" data-mostrar="rubros-resto">${resto === 1 ? "Ver el rubro restante" : `Ver los ${resto} rubros restantes`}</button>` : "");
  if (P.recalculo.sugerido) {
    $("rubros").insertAdjacentHTML("beforeend", `<p class="aviso pend te-recalculo">${esc(P.recalculo.motivos.join(". "))}. La propuesta se aprueba en <a href="/cupos">Topes por rubro</a>.</p>`);
  }
}

/* ── 3 · Proyectos ───────────────────────────────────────────────── */
function chipPMO(s) {
  const [nombre, clase] = SEM_PMO[s] || [s, "neutro"];
  return `<span class="te-sem ${clase}">${esc(nombre)}</span>`;
}

function avance(c) {
  return `<div class="te-avance" role="img" aria-label="Aprobado ${esc(coma(c.pct_fisico))} %, planeado ${esc(coma(c.pct_planeado))} %, pagado ${esc(coma(c.pct_financiero))} %">
    <span class="te-av-fis" style="width:${Math.min(100, c.pct_fisico)}%"></span>
    <span class="te-av-pag" style="width:${Math.min(100, c.pct_financiero)}%"></span>
    <i class="te-av-plan" style="left:${Math.min(100, c.pct_planeado)}%" title="Planeado a hoy"></i>
  </div>
  <div class="te-av-ley"><span><i class="te-av-fis"></i>Aprobado ${esc(coma(c.pct_fisico))} %</span><span><i class="te-av-pag"></i>Pagado ${esc(coma(c.pct_financiero))} %</span><span><i class="te-av-plan"></i>Planeado ${esc(coma(c.pct_planeado))} %</span></div>`;
}

function pintarProyectos() {
  const P = D.proyectos;
  mostrar("proyectos");
  const spi = P.spi == null ? "" : ` · SPI ${coma(P.spi, 2)}`;
  $("kpis-proyectos").innerHTML =
    kpi("Procesos SECOP II abiertos", NUM(0).format(P.abiertos), `${plata(P.precio_base_abiertos)} de precio base`) +
    kpi("Por adjudicar", NUM(0).format(P.por_adjudicar), "con empresas postuladas") +
    kpi("En ejecución", NUM(0).format(P.en_ejecucion), P.en_ejecucion ? `${pct(P.pct_fisico)} aprobado · ${pct(P.pct_financiero)} pagado${spi}` : "sin contratos todavía") +
    kpi("Finalizados", NUM(0).format(P.finalizados), "");
  if (!P.atencion.length) {
    $("atencion").innerHTML = `<p class="muted">No hay contratos en ejecución todavía. Cuando una entidad adjudique un proceso, su avance aparece aquí.</p>`;
    return;
  }
  $("atencion").innerHTML =
    P.atencion
      .map(
        (c) => `<a class="te-tarjeta" href="/ejecucion#${encodeURIComponent(c.contrato_id)}">
      <div class="te-t-cab">${chipPMO(c.semaforo)}<span class="muted">${esc(c.contrato_id)}</span></div>
      <b>${esc(c.razon_social)}</b>
      <span class="muted te-t-proy">${esc([c.proyecto.municipio, c.proyecto.departamento].filter(Boolean).join(", "))} · ${esc(c.proyecto.descripcion)}</span>
      ${avance(c)}
      <div class="te-t-pie"><span>${esc(pesosExactos(c.valor))}</span><span>${c.dias_restantes ? plural(c.dias_restantes, "día restante", "días restantes") : "plazo vencido"}</span></div>
      ${c.alerta ? `<p class="te-t-alerta">${esc(c.alerta)}</p>` : ""}
    </a>`,
      )
      .join("") + (P.mas ? `<a class="te-tarjeta te-ver-mas" href="/ejecucion">y ${plural(P.mas, "contrato más", "contratos más")} →</a>` : "");
}

/* ── 4 · Proveedores ─────────────────────────────────────────────── */
function chipSarlaft(s) {
  if (s.semaforo) return chipSemaforo(s.semaforo);
  if (s.consulta && s.consulta !== "done" && s.consulta !== "error") return `<span class="chip s-PENDIENTE">Consulta en curso</span>`;
  if (s.consulta === "error") return `<span class="chip s-PENDIENTE">Consulta con error</span>`;
  return `<span class="chip s-PENDIENTE">Sin evaluar</span>`;
}

function tarjetaProveedor(p) {
  const docs = p.documentos.map((d) => `<li class="${d.tiene ? "si" : "no"}">${d.tiene ? "✓" : "✗"} ${esc(d.nombre)}</li>`).join("");
  const tiene = p.documentos.filter((d) => d.tiene).length;
  const s = p.sarlaft;
  const enlace = (clave, texto) =>
    p.enlaces && p.enlaces[clave] ? `<a href="${esc(p.enlaces[clave])}" target="_blank" rel="noopener">${esc(texto)}</a>` : `<span class="muted">${esc(texto)}${D.puede_abrir_postulacion ? "" : " (lo abre un administrador)"}</span>`;
  const postulacion = p.documentos
    .filter((d) => ["rut", "camara_comercio", "sarlaft"].includes(d.clave) && d.tiene)
    .map((d) => `<li>${enlace(d.clave, d.clave === "sarlaft" ? "Reporte de listas (SARLAFT)" : d.nombre)}</li>`)
    .join("");
  const porTipo = {};
  for (const d of p.documentos_contrato) (porTipo[d.tipo_nombre] ||= []).push(d);
  const contrato = Object.entries(porTipo)
    .map(([tipo, lista]) => `<li><b>${esc(tipo)}</b> ${lista.map((d) => `<a href="/api/ejecucion/documento/${encodeURIComponent(d.hash)}">${esc(d.contrato_id)} · ${esc(fechaCorta(d.creado))}</a>`).join(" · ")}</li>`)
    .join("");
  const sarlaft = s.evaluado
    ? `Riesgo ${esc(s.riesgo || "—")} · ${plural(s.hallazgos, "hallazgo", "hallazgos")} · evaluado el ${esc(fechaCorta(s.evaluado))}${s.evidence_hash ? ` · evidencia ${esc(s.evidence_hash.slice(0, 12))}…` : ""}`
    : "Todavía no hay evaluación en el libro.";
  return `<details class="te-tarjeta te-prov">
    <summary>
      <div class="te-t-cab">${chipSarlaft(s)}<span class="muted">NIT ${esc(p.nit)}</span></div>
      <b>${esc(p.razon_social)}</b>
      <div class="te-doc-barra"><span style="width:${p.completitud_documental}%"></span></div>
      <span class="muted">${tiene} de ${p.documentos.length} documentos · ${p.contratos ? `${plural(p.contratos, "contrato", "contratos")}, ${esc(plata(p.valor_contratado))}` : plural(p.postulaciones, "postulación", "postulaciones")}</span>
      <ul class="te-docs">${docs}</ul>
    </summary>
    <div class="te-prov-det">
      <h4>Postulación</h4><ul>${postulacion || `<li class="muted">Sin documentos cargados</li>`}</ul>
      <h4>Listas (SARLAFT)</h4><p>${sarlaft}</p>
      <h4>Soportes de contratos</h4><ul>${contrato || `<li class="muted">Sin soportes de contratos</li>`}</ul>
    </div>
  </details>`;
}

function pintarProveedores() {
  const P = D.proveedores;
  mostrar("proveedores");
  const sem = P.por_semaforo;
  $("resumen-proveedores").textContent = P.n
    ? `${plural(P.n, "empresa", "empresas")} · ${plural(sem.PASS || 0, "habilitada", "habilitadas")} · ${plural(sem.SOFT_ALERT_AUDIT || 0, "con aval", "con aval")} · ${plural(sem.HARD_BLOCK || 0, "bloqueada", "bloqueadas")} · ${P.documentos_completos} con documentos completos`
    : "";
  if (!P.n) {
    $("lista-proveedores").innerHTML = `<p class="muted">Todavía no hay empresas postuladas.</p>`;
    return;
  }
  const tarjetas = P.lista.map(tarjetaProveedor);
  const resto = tarjetas.length - VISIBLES - 1;
  $("lista-proveedores").innerHTML =
    tarjetas.slice(0, VISIBLES + 1).join("") +
    (resto > 0 ? `<div id="prov-resto" class="te-contenido" hidden>${tarjetas.slice(VISIBLES + 1).join("")}</div><button type="button" class="btn-sec btn-pq te-mas" data-mostrar="prov-resto">${resto === 1 ? "Ver la empresa restante" : `Ver las ${resto} empresas restantes`}</button>` : "");
}

/* ── 5 · Facturas por pagar ──────────────────────────────────────── */
function pintarFacturas() {
  const F = D.facturas;
  mostrar("facturas");
  $("total-facturas").innerHTML = F.n ? `<b>${esc(pesosExactos(F.total))}</b> en ${plural(F.n, "contrato", "contratos")}${F.sin_factura ? ` · ${F.sin_factura} sin factura cargada` : ""}` : "";
  if (!F.lista.length) {
    $("lista-facturas").innerHTML = `<p class="muted">No hay pagos pendientes: todo lo aprobado está pagado.</p>`;
    return;
  }
  const tarjetas = F.lista.map(
    (f) => `<a class="te-tarjeta te-fact${f.bloqueada ? " bloqueada" : ""}" href="/ejecucion#${encodeURIComponent(f.contrato_id)}">
      <div class="te-t-cab">${f.factura ? `<span class="te-sem bien">Factura cargada</span>` : `<span class="te-sem aviso">Sin factura</span>`}<span class="muted">${esc(f.contrato_id)}</span></div>
      <b>${esc(f.razon_social)}</b>
      <span class="muted te-t-proy">${esc([f.proyecto.municipio, f.proyecto.departamento].filter(Boolean).join(", "))} · ${esc(f.proyecto.descripcion)}</span>
      ${f.bloqueada
        ? f.motivo === "SIN_RECIBIDO"
          ? `<p class="te-t-alerta">Avance aprobado sin constancia de recibido (${esc(pesosExactos(f.sin_recibido))}): la entidad confirma lo recibido y después se paga.</p>`
          : `<p class="te-t-alerta">Factura sin avance aprobado: primero se audita el avance, después se paga.</p>`
        : `<div class="te-monto">${esc(pesosExactos(f.monto))}</div><span class="muted">${f.dias ? `esperando hace ${plural(f.dias, "día", "días")}` : "aprobado hoy"}${f.sin_recibido ? ` · ${esc(pesosExactos(f.sin_recibido))} más esperan el recibido` : ""}</span>`}
    </a>`,
  );
  const resto = tarjetas.length - VISIBLES;
  $("lista-facturas").innerHTML =
    tarjetas.slice(0, VISIBLES).join("") +
    (resto > 0 ? `<div id="fact-resto" class="te-contenido" hidden>${tarjetas.slice(VISIBLES).join("")}</div><button type="button" class="btn-sec btn-pq te-mas" data-mostrar="fact-resto">${resto === 1 ? "Ver el pago restante" : `Ver los ${resto} pagos restantes`}</button>` : "");
}

document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-mostrar]");
  if (!b) return;
  $(b.dataset.mostrar).hidden = false;
  b.remove();
});

iniciar();
