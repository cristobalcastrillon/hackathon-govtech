/* Explorador de la cadena (inicio del módulo Nación, /nacion). Usa cupos_comun.js ($, esc, NUM, plata,
   api, aviso, textoError, cargarYo, puede, chipSemaforo, chipGrupo).
   Vistas por el ancla: #/evento/N · #/proveedor/NIT · #/contrato/C-0001 · #/proceso/ID · (vacío) la cadena. */
"use strict";

const pesos = (v) => (v === null || v === undefined ? "—" : "$ " + NUM(0).format(Number(v)));
const hashCorto = (h, n = 10) => (h ? `${h.slice(0, n)}…${h.slice(-6)}` : "—");
const fechaHora = (iso) =>
  iso ? new Date(iso).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short", timeZone: "America/Bogota" }) : "—";
const esqueleto = (forma, n) => (window.Forseti ? Forseti.esqueleto(forma, n) : `<p class="muted">Cargando…</p>`);

function hace(iso) {
  if (!iso) return "—";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "hace un momento";
  if (s < 3600) return `hace ${Math.floor(s / 60)} min`;
  if (s < 86400) return `hace ${Math.floor(s / 3600)} h`;
  return `hace ${Math.floor(s / 86400)} d`;
}

const LEDGER_CLASE = {
  CAP_CHANGE: "lg-cap",
  NEED_UPDATE: "lg-need",
  VENDOR_VET: "lg-vet",
  ALLOCATION: "lg-alloc",
  RECEIPT_GEE: "lg-gee",
  DISBURSEMENT: "lg-pay",
};
const chipLedger = (t, nombre) => `<span class="chip lg ${LEDGER_CLASE[t] || ""}" title="${esc(t || "")}">${esc(nombre || t || "—")}</span>`;
const chipQuien = (f) => (f.grupo ? chipGrupo(f.grupo) : `<span class="chip g-ADMIN">${esc(f.grupo_nombre || "Sistema")}</span>`);
const linkEvento = (seq, texto) => `<a href="#/evento/${seq}" class="ex-mono">${texto || "#" + seq}</a>`;
const linkHash = (seq, hash) => `<a href="#/evento/${seq}" class="ex-mono" title="${esc(hash)}">${esc(hashCorto(hash))}</a>`;

function refsHtml(refs) {
  const out = [];
  if (refs.nit) out.push(`<a href="#/proveedor/${encodeURIComponent(refs.nit)}">NIT ${esc(refs.nit)}</a>`);
  if (refs.contrato_id) out.push(`<a href="#/contrato/${encodeURIComponent(refs.contrato_id)}">${esc(refs.contrato_id)}</a>`);
  if (refs.proyecto_id) out.push(`<a href="#/proceso/${encodeURIComponent(refs.proyecto_id)}">${esc(refs.proyecto_id)}</a>`);
  return out.join(" · ");
}

/* Tabla de eventos, como la lista de transacciones de un explorador de bloques. */
function tablaEventos(eventos, vacio = "No hay eventos.") {
  if (!eventos.length) return `<p class="muted">${esc(vacio)}</p>`;
  const filas = eventos
    .map(
      (f) => `<tr>
      <td>${linkEvento(f.seq)}<div>${linkHash(f.seq, f.hash)}</div></td>
      <td><b>${esc(f.nombre)}</b><div>${chipLedger(f.tipo_ledger, f.ledger_nombre)}</div></td>
      <td class="ex-que">${esc(f.resumen || "")}${refsHtml(f.refs || {}) ? `<div class="muted">${refsHtml(f.refs)}</div>` : ""}</td>
      <td>${chipQuien(f)}</td>
      <td class="n">${f.monto !== null && f.monto !== undefined ? pesos(f.monto) : "—"}</td>
      <td class="n" title="${esc(fechaHora(f.creado))}">${esc(hace(f.creado))}${
        f.confirmaciones !== undefined ? `<div class="muted">${NUM(0).format(f.confirmaciones)} conf.</div>` : ""
      }</td>
    </tr>`
    )
    .join("");
  return `<div class="tabla-wrap"><table class="ex-tabla"><thead><tr>
    <th>Evento · hash</th><th>Tipo</th><th>Qué pasó</th><th>Quién</th><th class="n">Monto</th><th class="n">Cuándo</th>
  </tr></thead><tbody>${filas}</tbody></table></div>`;
}

function kv(pares) {
  return `<dl class="ex-kv">${pares
    .filter(([, v]) => v !== undefined)
    .map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`)
    .join("")}</dl>`;
}

function copiable(h) {
  return `<span class="ex-mono ex-hash">${esc(h || "—")}</span>${h ? ` <button type="button" class="btn-sec btn-pq ex-copiar" data-copiar="${esc(h)}">Copiar</button>` : ""}`;
}

/* ── La cadena: cifras y últimos eventos ── */
const FILTRO = { ledger: "", sinSecop: true };
let SIGUIENTE = null;

function pintarCifras(r) {
  const tarjeta = (n, cifra, pie, clase = "") =>
    `<div class="ex-cifra ${clase}"><span class="ex-cifra-n">${n}</span><b>${cifra}</b><span class="muted">${pie}</span></div>`;
  $("ex-cifras").innerHTML = [
    tarjeta("Altura de la cadena", NUM(0).format(r.altura), `Libro ${esc(r.libro ?? "—")}`),
    tarjeta(
      "Cadena",
      r.integra ? "Íntegra" : "Alterada",
      r.integra ? `${NUM(0).format(r.eventos_verificados || 0)} hashes recalculados` : `Falla en el evento ${esc(r.falla_en ?? "?")}`,
      r.integra ? "ok" : "mal"
    ),
    tarjeta("Último hash", `<span class="ex-mono">${esc(hashCorto(r.hash_cabeza, 8))}</span>`, "Cabeza de la cadena"),
    tarjeta("Contratos", NUM(0).format(r.contratos), `${plata(r.contratado)} contratado · ${plata(r.pagado)} pagado`),
    tarjeta("Proveedores", NUM(0).format(r.proveedores), `${NUM(0).format(r.consultas)} consultas de expedientes`),
  ].join("");
}

async function vistaCadena() {
  const v = $("ex-vista");
  v.innerHTML = esqueleto("lista", 6);
  const q = new URLSearchParams({ n: 25 });
  if (FILTRO.ledger) q.set("ledger", FILTRO.ledger);
  if (FILTRO.sinSecop) q.set("sin_secop", "1");
  const d = await api("GET", "/api/explorador?" + q);
  if (d.resumen) pintarCifras(d.resumen);
  SIGUIENTE = d.siguiente;
  const chips = [["", "Todos"], ...Object.entries(d.ledgers)]
    .map(([k, n]) => `<button type="button" class="ex-filtro ${FILTRO.ledger === k ? "activo" : ""}" data-ledger="${esc(k)}">${esc(n)}</button>`)
    .join("");
  v.innerHTML = `<div class="ex-cab"><h2>Últimos eventos de la cadena</h2>
      <label class="ex-check"><input type="checkbox" id="ex-sin-secop" ${FILTRO.sinSecop ? "checked" : ""}> Ocultar la carga de procesos de SECOP II</label></div>
    <div class="ex-filtros" role="group" aria-label="Filtrar por libro">${chips}</div>
    <div id="ex-lista">${tablaEventos(d.eventos)}</div>
    <div class="ex-mas"><button type="button" class="btn-sec" id="ex-mas" ${SIGUIENTE ? "" : "hidden"}>Ver eventos anteriores</button></div>`;
  v.querySelectorAll("[data-ledger]").forEach((b) => (b.onclick = () => ((FILTRO.ledger = b.dataset.ledger), vistaCadena().catch(fallo))));
  $("ex-sin-secop").onchange = (e) => ((FILTRO.sinSecop = e.target.checked), vistaCadena().catch(fallo));
  $("ex-mas").onclick = masEventos;
}

async function masEventos() {
  const b = $("ex-mas");
  b.disabled = true;
  try {
    const q = new URLSearchParams({ n: 25, hasta: SIGUIENTE });
    if (FILTRO.ledger) q.set("ledger", FILTRO.ledger);
    if (FILTRO.sinSecop) q.set("sin_secop", "1");
    const d = await api("GET", "/api/explorador?" + q);
    SIGUIENTE = d.siguiente;
    const tbody = $("ex-lista").querySelector("tbody");
    const tmp = document.createElement("div");
    tmp.innerHTML = tablaEventos(d.eventos);
    tmp.querySelectorAll("tbody tr").forEach((tr) => tbody.appendChild(tr));
    b.hidden = !SIGUIENTE;
  } finally {
    b.disabled = false;
  }
}

/* ── Un evento ── */
async function vistaEvento(seq) {
  const v = $("ex-vista");
  v.innerHTML = esqueleto("panel", 8);
  const e = await api("GET", `/api/explorador/evento/${encodeURIComponent(seq)}`);
  const anterior = e.seq > 1 ? linkHash(e.seq - 1, e.prev_hash) : `<span class="ex-mono">${esc(hashCorto(e.prev_hash))}</span> <span class="muted">(génesis)</span>`;
  const siguiente = e.siguiente_hash ? linkHash(e.seq + 1, e.siguiente_hash) : `<span class="muted">Es el último evento</span>`;
  const campos = e.campos
    .map((c) => `<tr><th scope="row">${esc(c.campo)}</th><td class="${c.hash ? "ex-mono" : ""}">${esc(c.valor ?? "—")}</td></tr>`)
    .join("");
  v.innerHTML = `<nav class="ex-migas"><a href="#/">Cadena</a> › Evento #${e.seq}</nav>
    <div class="ex-cab"><h2>${esc(e.nombre)} <span class="muted">#${e.seq}</span></h2>
      <span class="chip ${e.integro ? "s-PASS" : "s-HARD_BLOCK"}">${e.integro ? "✓ Hash íntegro y enlazado" : "✗ El hash no cuadra"}</span></div>
    <p class="ex-resumen">${esc(e.resumen || "")}</p>
    ${kv([
      ["Hash", copiable(e.hash)],
      ["Hash anterior", anterior],
      ["Hash siguiente", siguiente],
      ["Número (altura)", `${NUM(0).format(e.seq)} de ${NUM(0).format(e.altura)}`],
      ["Confirmaciones", `${NUM(0).format(e.confirmaciones)} eventos encadenados después`],
      ["Fecha", esc(fechaHora(e.creado))],
      ["Libro mayor", chipLedger(e.tipo_ledger, e.ledger_nombre)],
      ["Quién", `${chipQuien(e)} <span class="muted">(la persona no se muestra: queda su grupo)</span>`],
      ["Monto", e.monto !== null ? `<b>${pesos(e.monto)}</b>` : undefined],
      ["Objetos", refsHtml(e.refs) || undefined],
    ])}
    <div class="ex-nav">
      ${e.seq > 1 ? `<a class="btn-sec btn-pq" href="#/evento/${e.seq - 1}">← Evento anterior</a>` : ""}
      ${e.siguiente_hash ? `<a class="btn-sec btn-pq" href="#/evento/${e.seq + 1}">Evento siguiente →</a>` : ""}
    </div>
    <h3>Datos del evento</h3>
    ${campos ? `<div class="tabla-wrap"><table class="ex-campos"><tbody>${campos}</tbody></table></div>` : `<p class="muted">Sin datos.</p>`}`;
}

/* ── Un proveedor ── */
const ESTADO_LISTA = { limpio: ["Sin hallazgos", "s-PASS"], coincidencia: ["Coincidencia", "s-HARD_BLOCK"], error: ["No se pudo consultar", "s-SOFT_ALERT_AUDIT"] };
const AVAL = { APROBADA: ["Avalada", "s-PASS"], RECHAZADA: ["No avalada", "s-HARD_BLOCK"] };

function documentoUrl(nit, clave, cid) {
  return `/explorador/proveedor/${encodeURIComponent(nit)}/documento/${clave}${cid ? "/" + encodeURIComponent(cid) : ""}`;
}

function expedienteHtml(p) {
  const x = p.expediente;
  if (!x.postulacion)
    return `<p class="muted">La empresa no tiene postulación en la plataforma: no hay RUT, Cámara de Comercio ni pantallazos cargados. Lo de la cadena y de SECOP II sí está abajo.</p>`;
  const docs = x.documentos
    .map((d) => {
      const abre = d.hay && x.puede_abrir;
      return `<div class="ex-doc ${d.hay ? "" : "falta"}"><b>${esc(d.nombre)}</b>
        ${abre ? `<a class="btn btn-pq" target="_blank" rel="noopener" data-abre href="${documentoUrl(p.nit, d.clave)}">Abrir</a>` : `<span class="muted">${d.hay ? "Sin permiso" : "No disponible"}</span>`}</div>`;
    })
    .join("");
  const filas = x.diligencia
    .map((r) => {
      const [txt, cls] = ESTADO_LISTA[r.estado] || [r.estado || "—", "s-PENDIENTE"];
      const pantallazo = r.captura
        ? x.puede_abrir
          ? `<a target="_blank" rel="noopener" data-abre href="${documentoUrl(p.nit, "captura", r.captura)}">Ver pantallazo</a>`
          : "Hay pantallazo"
        : `<span class="muted">—</span>`;
      return `<tr><td><b>${esc(r.lista)}</b></td><td>${esc(r.sujeto)}${r.cargo ? `<div class="muted">${esc(r.cargo)}</div>` : ""}</td>
        <td><span class="chip ${cls}">${esc(txt)}</span>${r.resultado ? `<div class="muted">${esc(r.resultado)}</div>` : ""}</td>
        <td class="muted">${esc(r.fuente || "—")}</td><td>${pantallazo}</td></tr>`;
    })
    .join("");
  const n = x.diligencia.length;
  const hallazgos = x.diligencia.filter((r) => r.estado === "coincidencia").length;
  return `<div class="ex-docs">${docs}</div>
    <p class="muted ex-rastro">Cada documento o pantallazo que abra queda en la cadena: quién (su grupo), qué documento, su huella SHA-256 y cuándo. El contenido no se guarda en la cadena.</p>
    <h4>Debida diligencia: ${NUM(0).format(n)} consultas a listas, ${NUM(0).format(hallazgos)} con coincidencia
      ${x.consulta && x.consulta !== "done" ? `<span class="chip s-PENDIENTE">consulta ${esc(x.consulta)}</span>` : ""}</h4>
    ${n ? `<div class="tabla-wrap"><table class="ex-tabla"><thead><tr><th>Lista</th><th>Sujeto</th><th>Resultado</th><th>Fuente</th><th>Pantallazo</th></tr></thead><tbody>${filas}</tbody></table></div>`
        : `<p class="muted">Aún no hay resultados de la debida diligencia.</p>`}`;
}

function plataformaHtml(p) {
  const sinAval = p.semaforo === "PASS" ? ["No requiere aval", "s-PASS"] : ["Aval pendiente", "s-SOFT_ALERT_AUDIT"];
  const post = p.postulaciones
    .map((x) => {
      const [txt, cls] = AVAL[x.aval] || sinAval;
      return `<tr><td><a href="#/proceso/${encodeURIComponent(x.proyecto_id)}">${esc(x.referencia || x.proyecto_id)}</a><div class="muted">${esc(x.entidad || "")}</div></td>
        <td class="n">${pesos(x.precio_base)}</td><td class="n">${x.puntaje ?? "—"}</td><td><span class="chip ${cls}">${esc(txt)}</span></td>
        <td>${x.contrato_id ? `<a href="#/contrato/${encodeURIComponent(x.contrato_id)}">${esc(x.contrato_id)}</a>` : "—"}</td></tr>`;
    })
    .join("");
  const cont = p.contratos
    .map(
      (c) => `<tr><td><a href="#/contrato/${encodeURIComponent(c.contrato_id)}">${esc(c.contrato_id)}</a><div class="muted">${esc(c.referencia || c.proyecto_id || "")}</div></td>
      <td class="n">${pesos(c.valor)}</td><td class="n">${pesos(c.facturado)}</td><td class="n">${pesos(c.recibido)}</td><td class="n">${pesos(c.pagado)}</td><td>${esc(c.estado || "")}</td></tr>`
    )
    .join("");
  return `<h4>Postulaciones (${p.postulaciones.length})</h4>
    ${post ? `<div class="tabla-wrap"><table class="ex-tabla"><thead><tr><th>Proceso</th><th class="n">Presupuesto</th><th class="n">Puntaje</th><th>Aval</th><th>Contrato</th></tr></thead><tbody>${post}</tbody></table></div>` : `<p class="muted">No se ha postulado a procesos.</p>`}
    <h4>Contratos en la plataforma (${p.contratos.length})</h4>
    ${cont ? `<div class="tabla-wrap"><table class="ex-tabla"><thead><tr><th>Contrato</th><th class="n">Valor</th><th class="n">Facturado</th><th class="n">Recibido</th><th class="n">Pagado</th><th>Estado</th></tr></thead><tbody>${cont}</tbody></table></div>` : `<p class="muted">No tiene contratos adjudicados aquí.</p>`}`;
}

function consultasHtml(p) {
  if (!p.consultas.length) return `<p class="muted">Nadie ha abierto documentos de este expediente.</p>`;
  return `<ul class="ex-consultas">${p.consultas
    .map(
      (c) => `<li>${linkEvento(c.seq)} <b>${esc(c.documento_nombre)}</b>${c.detalle ? ` <span class="muted">(${esc(c.detalle)})</span>` : ""}
      · ${chipQuien(c)} · <span title="${esc(fechaHora(c.creado))}">${esc(hace(c.creado))}</span></li>`
    )
    .join("")}</ul>`;
}

async function cargarSecop(nit) {
  const caja = $("ex-secop");
  caja.innerHTML = esqueleto("lista", 3);
  try {
    const s = await api("GET", `/api/explorador/proveedor/${encodeURIComponent(nit)}/secop`);
    const r = s.rues;
    const rues = r
      ? kv([
          ["Razón social (RUES)", esc(r.razon_social || "—")],
          ["Matrícula", `${esc(r.estado_matricula || "—")}${r.camara_comercio ? ` · ${esc(r.camara_comercio)}` : ""}`],
          ["Último año renovado", esc(r.ultimo_ano_renovado ?? "—")],
          ["Organización jurídica", esc(r.organizacion_juridica || "—")],
          ["CIIU", esc((r.ciiu || []).join(", ") || "—")],
          ["Inscrito como proponente (RUP)", r.inscrito_proponente ? "Sí" : "No"],
          ["Extinción de dominio", r.extincion_dominio === undefined ? undefined : esc(String(r.extincion_dominio))],
          ["Fuente", esc(r.fuente === "croma_rues" ? "RUES (Croma)" : "RUES (datos.gov.co)")],
        ])
      : `<p class="muted">RUES no respondió o no tiene la matrícula.</p>`;
    const contratos = s.contratos
      .map(
        (c) => `<tr><td>${esc(c.fecha || "—")}</td><td>${esc(c.objeto || "")}<div class="muted">${esc(c.familia || "")}${c.tipo ? " · " + esc(c.tipo) : ""}</div></td>
        <td>${esc([c.ciudad, c.departamento].filter(Boolean).join(", ") || "—")}</td><td class="n">${pesos(c.valor)}</td><td>${esc(c.estado || "")}</td></tr>`
      )
      .join("");
    const sanciones = s.sanciones.length
      ? `<ul>${s.sanciones.map((x) => `<li><b>${esc(x.sancion || x.tipo || "Sanción")}</b> · ${esc(x.estado || "")} · ${esc(x.fecha || "")} ${x.valor ? "· " + pesos(x.valor) : ""}</li>`).join("")}</ul>`
      : `<p class="muted">Sin sanciones registradas en SECOP.</p>`;
    const errores = Object.keys(s.errores || {});
    caja.innerHTML = `<h4>RUES</h4>${rues}
      <h4>Proyectos ejecutados en SECOP II: ${NUM(0).format(s.contratos_total)} contratos · ${plata(s.valor_total)}</h4>
      ${contratos ? `<div class="tabla-wrap ex-alto"><table class="ex-tabla"><thead><tr><th>Firma</th><th>Objeto</th><th>Lugar</th><th class="n">Valor</th><th>Estado</th></tr></thead><tbody>${contratos}</tbody></table></div>` : `<p class="muted">No aparecen contratos en SECOP II con este NIT.</p>`}
      <h4>Sanciones</h4>${sanciones}
      ${errores.length ? `<p class="muted">No respondió: ${esc(errores.join(", "))}.</p>` : ""}
      <p class="muted">Consultado ${esc(fechaHora(s.consultado))} en datos.gov.co (SECOP II) y RUES.</p>`;
  } catch (e) {
    caja.innerHTML = `<p class="muted">No se pudo consultar SECOP II ni RUES: ${esc(textoError(e))}</p>`;
  }
}

async function vistaProveedor(nit) {
  const v = $("ex-vista");
  v.innerHTML = esqueleto("tarjetas", 4) + esqueleto("lista", 4);
  const p = await api("GET", `/api/explorador/proveedor/${encodeURIComponent(nit)}`);
  const t = p.totales;
  const fin = p.financiero;
  v.innerHTML = `<nav class="ex-migas"><a href="#/">Cadena</a> › Proveedor</nav>
    <div class="ex-cab"><div><h2>${esc(p.razon_social || "Proveedor")}</h2><p class="muted ex-mono">NIT ${esc(p.nit)}</p></div>
      <div class="ex-chips">${chipSemaforo(p.semaforo)} <span class="chip">Riesgo ${esc(p.riesgo || "—")}</span>
      ${p.bloqueos ? `<span class="chip s-HARD_BLOCK">${p.bloqueos} intento(s) bloqueado(s)</span>` : ""}</div></div>
    <div class="ex-cifras ex-cifras-p">
      <div class="ex-cifra"><span class="ex-cifra-n">Contratado</span><b>${plata(t.contratado)}</b><span class="muted">${t.contratos} contrato(s)</span></div>
      <div class="ex-cifra"><span class="ex-cifra-n">Facturado</span><b>${plata(t.facturado)}</b><span class="muted">facturas validadas</span></div>
      <div class="ex-cifra"><span class="ex-cifra-n">Recibido</span><b>${plata(t.recibido)}</b><span class="muted">constancias de recibido</span></div>
      <div class="ex-cifra"><span class="ex-cifra-n">Pagado</span><b>${plata(t.pagado)}</b><span class="muted">giros registrados</span></div>
    </div>
    ${kv([
      ["Huella de la debida diligencia", copiable(p.evidence_hash)],
      ["Última evaluación", p.evaluado && p.evaluado.seq ? `${linkEvento(p.evaluado.seq)} · ${esc(fechaHora(p.evaluado.creado))} · ${p.evaluaciones || 1} evaluación(es)` : "—"],
      ["Capacidad financiera", fin ? `${fin.apto ? "Apta" : "No apta"} · ${esc(fin.segmento || "—")} · ${plata(fin.capacidad)}${fin.ano ? ` (estados ${esc(fin.ano)})` : ""}${fin.verificado ? "" : " · sin verificar"}` : "Sin estados financieros"],
      ["Contratos en SECOP II (al evaluar)", esc(p.contratos_secop ?? "—")],
      ["Hallazgos", p.hallazgos.length ? p.hallazgos.map((h) => `<span class="chip">${esc(typeof h === "string" ? h : `${h.codigo} · ${h.nivel}`)}</span>`).join(" ") : "Ninguno"],
    ])}
    <section class="ex-sec"><h3>Expediente: RUT, Cámara de Comercio y debida diligencia</h3>${expedienteHtml(p)}</section>
    <section class="ex-sec"><h3>SECOP II y RUES</h3><div id="ex-secop"></div></section>
    <section class="ex-sec"><h3>En esta plataforma</h3>${plataformaHtml(p)}</section>
    <section class="ex-sec"><h3>Movimientos en la cadena (${p.eventos.length})</h3>${tablaEventos(p.eventos)}</section>
    <section class="ex-sec"><h3>Quién consultó este expediente</h3><div id="ex-consultas">${consultasHtml(p)}</div></section>`;
  v.querySelectorAll("[data-abre]").forEach((a) =>
    a.addEventListener("click", () => setTimeout(() => refrescarConsultas(p.nit), 1500))
  );
  cargarSecop(p.nit);
}

async function refrescarConsultas(nit) {
  try {
    const p = await api("GET", `/api/explorador/proveedor/${encodeURIComponent(nit)}`);
    if ($("ex-consultas")) $("ex-consultas").innerHTML = consultasHtml(p);
  } catch (e) {
    /* la lista se pone al día al volver a abrir la ficha */
  }
}

/* ── Un contrato o un proceso ── */
async function vistaObjeto(clase, id) {
  const v = $("ex-vista");
  v.innerHTML = esqueleto("panel", 6);
  const o = await api("GET", `/api/explorador/objeto/${clase}/${encodeURIComponent(id)}`);
  const NOMBRE_CIFRA = { valor: "Valor", facturado: "Facturado", recibido: "Recibido", pagado: "Pagado", precio_base: "Presupuesto oficial" };
  const cifras = Object.entries(o.cifras)
    .map(([k, x]) => `<div class="ex-cifra"><span class="ex-cifra-n">${esc(NOMBRE_CIFRA[k] || k)}</span><b>${plata(x)}</b></div>`)
    .join("");
  v.innerHTML = `<nav class="ex-migas"><a href="#/">Cadena</a> › ${clase === "contrato" ? "Contrato" : "Proceso"}</nav>
    <div class="ex-cab"><h2>${esc(o.titulo)}</h2>${o.enlace ? `<a class="btn-sec btn-pq" href="${esc(o.enlace)}" ${o.enlace.startsWith("http") ? 'target="_blank" rel="noopener"' : ""}>${clase === "contrato" ? "Abrir en Contratos y PMO" : "Ver en SECOP II"}</a>` : ""}</div>
    ${kv([
      ["Entidad", esc(o.entidad || "—")],
      ["Proveedor", o.nit ? `<a href="#/proveedor/${encodeURIComponent(o.nit)}">${esc(o.razon_social || o.nit)}</a> <span class="muted ex-mono">NIT ${esc(o.nit)}</span>` : undefined],
      ["Proceso", o.proyecto_id && clase === "contrato" ? `<a href="#/proceso/${encodeURIComponent(o.proyecto_id)}">${esc(o.referencia || o.proyecto_id)}</a>` : undefined],
      ["Contrato", o.contrato_id ? `<a href="#/contrato/${encodeURIComponent(o.contrato_id)}">${esc(o.contrato_id)}</a>` : undefined],
      ["Estado", o.estado ? esc(o.estado) : undefined],
      ["Municipio", o.municipio ? esc(o.municipio) : undefined],
      ["Rubro", o.rubro_id ? esc(o.rubro_id) : undefined],
      ["Postulantes", o.postulantes !== undefined ? esc(o.postulantes) : undefined],
      ["Descripción", o.descripcion ? esc(o.descripcion) : undefined],
    ])}
    <div class="ex-cifras ex-cifras-p">${cifras}</div>
    <h3>Movimientos en la cadena (${o.eventos.length})</h3>${tablaEventos(o.eventos)}`;
}

/* ── Decisiones pendientes: lo único que la Nación escribe (sí o no) ── */
function formDecision(id, conNo = true, siBloqueado = false) {
  return `<details class="ex-decidir"><summary>Decidir</summary>
    <form data-decision="${esc(id)}">
      <label>Observación <span class="muted">(mínimo 15 caracteres; queda en la cadena)</span>
        <textarea name="observacion" rows="2" minlength="15" maxlength="500" required></textarea></label>
      <div class="ex-si-no">
        <button class="btn btn-pq" name="decision" value="APROBADA" ${siBloqueado ? 'disabled title="Una factura en rojo no se puede avalar"' : ""}>Sí, avalar</button>
        ${conNo ? `<button class="btn-sec btn-pq" name="decision" value="RECHAZADA">No avalar</button>` : ""}
      </div></form></details>`;
}

async function cargarPendientes() {
  const caja = $("ex-pendientes");
  const [ej, vista] = await Promise.all([
    api("GET", "/api/ejecucion/contratos").catch(() => null),
    api("GET", "/api/caps").catch(() => null),
  ]);
  const acciones = {};
  const bloques = [];
  const item = (id, cuerpo, form) => `<li class="ex-pend">${cuerpo}${form}</li>`;
  if (ej && puede("avalar_postulacion") && ej.por_avalar.length) {
    bloques.push(`<h3>Postulaciones por avalar (${ej.por_avalar.length})</h3><ul>${ej.por_avalar
      .map((x, i) => {
        const id = "post" + i;
        acciones[id] = (d, obs) => api("POST", "/api/ejecucion/aval", { proyecto_id: x.proyecto.proyecto_id, nit: x.nit, decision: d, observacion: obs });
        return item(id, `<div><a href="#/proveedor/${encodeURIComponent(x.nit)}"><b>${esc(x.razon_social)}</b></a> se postuló a
          <a href="#/proceso/${encodeURIComponent(x.proyecto.proyecto_id)}">${esc(x.proyecto.referencia || x.proyecto.proyecto_id)}</a>
          <div class="muted">${esc(x.proyecto.entidad || "")} · puntaje ${esc(x.puntaje)} · ${x.hallazgos.length} hallazgo(s)</div></div>`, formDecision(id));
      })
      .join("")}</ul>`);
  }
  if (ej && puede("avalar_fraccionamiento") && ej.por_avalar_fraccionamiento.length) {
    bloques.push(`<h3>Posibles fraccionamientos (${ej.por_avalar_fraccionamiento.length})</h3><ul>${ej.por_avalar_fraccionamiento
      .map((x, i) => {
        const id = "frac" + i;
        const f = x.fraccionamiento || {};
        acciones[id] = (d, obs) => api("POST", "/api/ejecucion/fraccionamiento/aval", { proyecto_id: x.proyecto.proyecto_id, nit: x.nit, decision: d, observacion: obs });
        return item(id, `<div><a href="#/proveedor/${encodeURIComponent(x.nit)}"><b>${esc(x.razon_social)}</b></a> sumaría
          <b>${plata(f.total)}</b> con la misma entidad (umbral ${plata(f.umbral)}) en ${esc((f.contratos || []).length)} contrato(s)
          <div class="muted">${esc(x.proyecto.referencia || x.proyecto.proyecto_id)} · ${esc(x.proyecto.entidad || "")}</div></div>`, formDecision(id));
      })
      .join("")}</ul>`);
  }
  if (ej && puede("avalar_precios") && ej.precios_por_avalar.length) {
    bloques.push(`<h3>Facturas con alerta (${ej.precios_por_avalar.length})</h3><ul>${ej.precios_por_avalar
      .map((x, i) => {
        const id = "fac" + i;
        acciones[id] = (d, obs) => api("POST", `/api/ejecucion/contrato/${encodeURIComponent(x.contrato_id)}/precios/aval`, { revision_id: x.revision_id, decision: d, observacion: obs });
        return item(id, `<div><a href="#/contrato/${encodeURIComponent(x.contrato_id)}"><b>${esc(x.contrato_id)}</b></a> · ${esc(x.razon_social)}
          ${chipSemaforo(x.semaforo)}<div class="muted">Factura de ${plata(x.valor_total)} · sobrecosto estimado ${plata(x.sobrecosto_estimado)}</div></div>`,
          formDecision(id, true, x.semaforo === "HARD_BLOCK"));
      })
      .join("")}</ul>`);
  }
  if (vista && puede("aprobar_propuesta") && vista.recalculo && vista.recalculo.sugerido) {
    acciones.recalculo = (d, obs) => api("POST", "/api/caps/recalculate", { modo: "FUZZY_AUTO", motivo: obs, version: vista.version });
    bloques.push(`<h3>Recálculo de topes sugerido</h3><ul>${item("recalculo",
      `<div>${esc((vista.recalculo.motivos || []).join(" · "))}<div class="muted">Revise la propuesta en <a href="/cupos">Topes por rubro</a> antes de aprobarla.</div></div>`,
      formDecision("recalculo", false))}</ul>`);
  }
  const necesidades = vista && puede("verificar_necesidad") ? (vista.necesidades || []).filter((n) => n.estado === "PENDIENTE") : [];
  if (necesidades.length) {
    bloques.push(`<h3>Necesidades por verificar (${necesidades.length})</h3><ul>${necesidades
      .map((n) => {
        const id = "nec_" + n.necesidad_id;
        acciones[id] = () => api("PATCH", `/api/needs/${encodeURIComponent(n.necesidad_id)}/verify`, {});
        return `<li class="ex-pend"><div><b>${esc(n.necesidad_id)}</b> · ${esc(n.rubro_id)} · <b>${plata(n.monto)}</b>
          <div class="muted">${esc(n.descripcion || "")}</div></div>
          <button class="btn btn-pq" data-verificar="${esc(id)}">Sí, verificar</button></li>`;
      })
      .join("")}</ul>`);
  }
  if (!bloques.length) {
    caja.innerHTML = `<div class="ex-cab"><h2>Decisiones pendientes</h2><span class="chip s-PASS">Nada por decidir</span></div>
      <p class="muted">Cuando haya postulaciones, facturas o fraccionamientos por avalar, aparecen aquí con su botón de sí o no.</p>`;
  } else {
    caja.innerHTML = `<div class="ex-cab"><h2>Decisiones pendientes</h2><span class="muted">Sí o no, con su observación: cada decisión queda en la cadena.</span></div>${bloques.join("")}`;
  }
  caja.hidden = false;
  caja.querySelectorAll("form[data-decision]").forEach((f) =>
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const decision = ev.submitter ? ev.submitter.value : "APROBADA";
      const obs = f.observacion.value.trim();
      if (obs.length < (f.dataset.decision === "recalculo" ? 5 : 15)) return aviso("Escriba por qué (mínimo 15 caracteres)", "err");
      f.querySelectorAll("button").forEach((b) => (b.disabled = true));
      try {
        await acciones[f.dataset.decision](decision, obs);
        aviso(decision === "APROBADA" ? "Decisión registrada: sí" : "Decisión registrada: no");
        await Promise.all([cargarPendientes(), ruta()]);
      } catch (e) {
        aviso(textoError(e), "err");
        f.querySelectorAll("button").forEach((b) => (b.disabled = false));
      }
    })
  );
  caja.querySelectorAll("[data-verificar]").forEach((b) =>
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        await acciones[b.dataset.verificar]();
        aviso("Necesidad verificada");
        await cargarPendientes();
      } catch (e) {
        aviso(textoError(e), "err");
        b.disabled = false;
      }
    })
  );
}

/* ── Búsqueda y navegación ── */
$("ex-buscar").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const q = $("ex-q").value.trim();
  const msg = $("ex-buscar-msg");
  msg.hidden = true;
  if (!q) return;
  try {
    const r = await api("GET", "/api/explorador/buscar?q=" + encodeURIComponent(q));
    if (r.ir) {
      location.hash = r.ir.slice(1);
      return;
    }
    msg.innerHTML = esc(r.mensaje || "No está en el libro") + (r.eventos ? ": " + r.eventos.map((s) => linkEvento(s)).join(", ") : "");
    msg.hidden = false;
  } catch (e) {
    aviso(textoError(e), "err");
  }
});

document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-copiar]");
  if (!b) return;
  try {
    await navigator.clipboard.writeText(b.dataset.copiar);
    aviso("Hash copiado");
  } catch (e) {
    aviso("No se pudo copiar", "err");
  }
});

function fallo(e) {
  if (e && e.code === "FORBIDDEN") {
    $("ex-vista").hidden = true;
    $("ex-cifras").hidden = true;
    $("ex-buscar").hidden = true;
    $("ex-sin-acceso").hidden = false;
    return;
  }
  $("ex-vista").innerHTML = `<p class="muted">${esc(textoError(e))} · <a href="#/">Volver a la cadena</a></p>`;
}

async function ruta() {
  const partes = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  try {
    if (partes[0] === "evento" && partes[1]) await vistaEvento(partes[1]);
    else if (partes[0] === "proveedor" && partes[1]) await vistaProveedor(partes[1]);
    else if ((partes[0] === "contrato" || partes[0] === "proceso") && partes[1]) await vistaObjeto(partes[0], partes.slice(1).join("/"));
    else await vistaCadena();
    if (partes[0]) $("ex-vista").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (e) {
    fallo(e);
  }
}

window.addEventListener("hashchange", ruta);

(async () => {
  try {
    await cargarYo();
  } catch (e) {
    return fallo(e);
  }
  if (!(YO.admin || YO.grupo === "NACION")) return fallo({ code: "FORBIDDEN" });
  await ruta();
  if (location.hash && location.hash !== "#/") {  // la vista de la cadena ya trajo las cifras; las demás no
    api("GET", "/api/explorador?n=1")
      .then((d) => d.resumen && pintarCifras(d.resumen))
      .catch(() => {});
  }
  cargarPendientes().catch(() => {});
})();
