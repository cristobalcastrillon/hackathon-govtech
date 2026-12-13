/* Libro mayor: flujo completo en una cadena SHA-256. Usa /api/caps, /api/caps/eventos y /api/proyectos. */
"use strict";

const ETAPAS = [
  ["NEED_UPDATE", "Prioridades y proyectos", "necesidades, proyectos de SECOP II y su rubro"],
  ["CAP_CHANGE", "Topes por rubro", "aportes, propuesta difusa y ajustes"],
  ["VENDOR_VET", "Proveedores", "debida diligencia y postulaciones a proyectos"],
  ["ALLOCATION", "Reservas de cupo", "asignaciones a rubros y proyectos"],
  ["RECEIPT_GEE", "Recibido y satélite", "entregas verificadas en terreno"],
  ["DISBURSEMENT", "Giros", "pagos registrados a contratistas"],
];
const NOMBRE_RUBRO = {};
const NOMBRE_ACCION = {
  aportar: "Registrar aportes",
  retirar: "Registrar retiros",
  aprobar_propuesta: "Aprobar la propuesta difusa de topes",
  fijar_manual: "Ajustar topes a mano",
  fijar_parametros: "Cambiar parámetros del motor",
  registrar_necesidad: "Reportar necesidades",
  verificar_necesidad: "Verificar necesidades",
  reservar: "Reservar cupo",
  cerrar_reserva: "Cerrar reservas",
  sincronizar_proyectos: "Traer proyectos de SECOP II",
  reclasificar_proyecto: "Reclasificar el rubro de un proyecto",
  asignar_grupo: "Poner usuarios en grupos",
  evaluar_proveedor: "Evaluar debida diligencia de proveedores",
  postular: "Postularse a proyectos",
};
const P = { desde: 0, limite: 50, filas: [], total: 0, abierto: null, detalle: {} };

function pctConf(c) {
  return c ? `<span class="chip ${c === "ALTA" ? "e-ACTIVE" : "e-BLOCKED_CAP"}">${esc(c)}</span>` : "";
}

/* ── Resumen del libro ──────────────────────────────────────────── */
async function cargarResumen() {
  const v = await api("GET", "/api/caps");
  pintarNecesidad(v);
  $("b-libro").textContent = `Registro ${v.libro} · versión ${v.version}`;
  $("b-sim").hidden = !v.simulado;
  v.rubros.forEach((r) => (NOMBRE_RUBRO[r.rubro_id] = r.nombre));
  pintarGrupos(v);
  const f = v.proyectos.fuente;
  const fUrl = f ? urlSegura(f.url) : "";
  $("fuente-proyectos").innerHTML = f
    ? `${plural(v.proyectos.n, "proceso", "procesos")} · precio base ${plata(v.proyectos.precio_base)} · ${NUM(0).format(v.proyectos.sin_clasificar)} sin rubro automático. ` +
      `Fuente: ${fUrl ? `<a href="${esc(fUrl)}" target="_blank" rel="noopener noreferrer">${esc(f.dataset)}</a>` : esc(f.dataset)}, descargado ${esc(fecha(f.descargado))}, ` +
      `archivo <span class="hash">sha256 ${esc(String(f.sha256).slice(0, 12))}…</span>, reglas ${esc(f.version_reglas_filtro)}.` +
      (v.proyectos.ultima_sincronizacion ? ` Última sincronización: ${esc(fecha(v.proyectos.ultima_sincronizacion.creado))} por ${esc(v.proyectos.ultima_sincronizacion.usuario)}.` : "")
    : "El registro aún no tiene proyectos cargados. Sincronice desde SECOP II para consultarlos.";
}

function pintarNecesidad(v) {
  const filas = v.rubros.map((r) => {
    const p = r.proyectos;
    const cobertura = r.necesidad ? (100 * p.precio_base) / r.necesidad : 0;
    return `<tr class="rubro" data-rubro="${esc(r.rubro_id)}" tabindex="0">
      <td><b>${esc(r.nombre)}</b><div class="muted">Prioridad ${esc(r.prioridad.banda)}</div></td>
      <td class="n">${plata(r.necesidad)}</td><td class="n">${plata(r.vigente.tope)}</td>
      <td class="n">${NUM(0).format(p.n)} (${NUM(0).format(p.abiertos)})</td><td class="n">${plata(p.precio_base)}</td>
      <td class="n">${pct(cobertura)}<div class="barra" title="${pct(cobertura)}"><i style="width:${Math.min(100, cobertura)}%"></i></div></td>
      <td class="n">${p.reservado ? plata(p.reservado) : "—"}</td></tr>`;
  });
  const sin = v.proyectos.sin_clasificar;
  if (sin) filas.push(`<tr class="rubro" data-rubro="SIN_CLASIFICAR" tabindex="0"><td><b>Sin rubro</b><div class="muted">procesos que las reglas no ubicaron: reclasificar a mano</div></td>
    <td></td><td></td><td class="n">${NUM(0).format(sin)}</td><td></td><td></td><td></td></tr>`);
  $("t-necesidad").innerHTML = filas.join("");
  document.querySelectorAll("#t-necesidad tr.rubro").forEach((tr) => {
    const ir = () => {
      const sel = $("fp-rubro");
      if (![...sel.options].some((o) => o.value === tr.dataset.rubro)) sel.add(new Option(tr.dataset.rubro, tr.dataset.rubro));
      sel.value = tr.dataset.rubro;
      abrirDialogo("dlg-proyectos");
      cargarProyectos().catch((e) => aviso(textoError(e), "err"));
    };
    tr.onclick = ir;
    tr.onkeydown = (ev) => (ev.key === "Enter" || ev.key === " ") && (ev.preventDefault(), ir());
  });
}

let VISTA_GRUPOS = null;

function pintarGrupos(v, conteoEventos) {
  if (v) VISTA_GRUPOS = v.proyectos.por_grupo;
  if (conteoEventos) pintarGrupos.eventos = conteoEventos;
  const pg = VISTA_GRUPOS || {};
  const ev = pintarGrupos.eventos || {};
  const actual = $("fp-grupo").value;
  $("grupos").innerHTML = Object.entries(NOMBRE_GRUPO)
    .map(([g, nombre]) => {
      const def = ((YO && YO.grupos) || {})[g] || {};
      const p = pg[g] || { n: 0, precio_base: 0, reservado: 0 };
      return `<button type="button" class="grupo${actual === g || $("fe-grupo").value === g ? " activo" : ""}" data-grupo="${g}">
        ${chipGrupo(g)}${YO && YO.grupo === g ? ' <span class="muted">· su grupo</span>' : ""}
        <h3>${esc(def.quienes || nombre)}</h3><div class="muted">${esc(DESCRIPCION_GRUPO[g] || def.hace || "")}</div>
        <div class="cifras"><span><b>${NUM(0).format(p.n)}</b>${p.n === 1 ? "proyecto" : "proyectos"}</span><span><b>${plata(p.precio_base)}</b>precio base</span><span><b>${NUM(0).format(ev[g] || 0)}</b>${(ev[g] || 0) === 1 ? "evento" : "eventos"}</span></div>
      </button>`;
    })
    .join("");
  document.querySelectorAll("#grupos [data-grupo]").forEach((b) => {
    b.onclick = conAviso(async () => {
      const g = b.dataset.grupo;
      $("fe-grupo").value = g;
      $("fe-ledger").value = "";
      pintarGrupos();
      abrirDialogo("dlg-eventos");
      await cargarEventos();
    });
  });
}

async function cargarFlujo() {
  const d = await api("GET", "/api/caps/eventos?limite=1");
  $("cadena").innerHTML = chipCadena(d.verificacion);
  pintarGrupos(null, d.conteo_por_grupo);
  const c = d.conteo_por_ledger || {};
  $("flujo").innerHTML = ETAPAS.map(
    ([codigo, nombre, nota]) => `<button type="button" class="paso${c[codigo] ? "" : " vacio"}" data-ledger="${codigo}" title="Ver los eventos de ${esc(nombre.toLowerCase())}"><div class="lbl">${esc(nombre)}</div>
      <div class="val">${NUM(0).format(c[codigo] || 0)}</div><div class="muted">${esc(nota)}</div></button>`
  ).join("");
  document.querySelectorAll("#flujo [data-ledger]").forEach((b) => {
    b.onclick = conAviso(async () => {
      $("fe-ledger").value = b.dataset.ledger;
      $("fe-grupo").value = "";
      pintarGrupos();
      abrirDialogo("dlg-eventos");
      await cargarEventos();
    });
  });
  const sel = $("fe-ledger");
  if (sel.options.length === 1) ETAPAS.forEach(([codigo, nombre]) => sel.add(new Option(nombre, codigo)));
}

/* ── Proyectos ──────────────────────────────────────────────────── */
function filtrosProyectos() {
  const q = new URLSearchParams();
  const val = { rubro: $("fp-rubro").value, departamento: $("fp-depto").value, grupo: $("fp-grupo").value, relacion: $("fp-relacion").value, q: $("fp-q").value.trim() };
  Object.entries(val).forEach(([k, x]) => x && q.set(k, x));
  if ($("fp-abiertos").checked) q.set("abierto", "1");
  return q;
}

async function cargarProyectos(mas = false, cuantos = P.limite) {
  P.desde = mas ? P.filas.length : 0;
  const q = filtrosProyectos();
  q.set("limite", cuantos);
  q.set("desde", P.desde);
  const d = await api("GET", "/api/proyectos?" + q);
  P.filas = mas ? P.filas.concat(d.proyectos) : d.proyectos;
  P.total = d.total;
  llenarFacetas(d.facetas);
  $("conteo-proyectos").textContent = `${plural(d.total, "proceso", "procesos")} con estos filtros · mostrando ${NUM(0).format(P.filas.length)}`;
  $("btn-mas").hidden = P.filas.length >= d.total;
  pintarProyectos();
}

function llenarFacetas(f) {
  const llenar = (id, datos, nombre) => {
    const sel = $(id);
    const actual = sel.value;
    sel.length = 1;
    Object.entries(datos)
      .sort((a, b) => b[1] - a[1])
      .forEach(([k, n]) => sel.add(new Option(`${nombre(k)} (${n})`, k)));
    sel.value = actual;
  };
  llenar("fp-rubro", f.rubros, (k) => (k === "SIN_CLASIFICAR" ? "Sin rubro" : NOMBRE_RUBRO[k] || k));
  llenar("fp-depto", f.departamentos, (k) => k);
}

function pintarProyectos() {
  const filas = [];
  for (const p of P.filas) {
    const abierto = P.abierto === p.proyecto_id;
    filas.push(`<tr class="rubro" data-id="${esc(p.proyecto_id)}" tabindex="0" aria-expanded="${abierto}">
      <td><b>${esc(p.referencia || p.proyecto_id)}</b> ${chipGrupo(p.grupo)}<div class="muted">${esc(p.entidad)}</div><div class="muted">${esc(p.descripcion.slice(0, 140))}${p.descripcion.length > 140 ? "…" : ""}</div></td>
      <td>${esc(p.municipio_nombre || p.ciudad || "—")}<div class="muted">${esc(p.departamento || "")}${p.municipio_divipola ? " · " + esc(p.municipio_divipola) : ""}${p.ubicacion_segun === "descripcion" ? " · según la descripción" : ""}</div></td>
      <td class="n">${plata(p.precio_base)}</td>
      <td>${p.rubro_id ? `<span class="chip R-${esc(p.rubro_id)}">${esc(NOMBRE_RUBRO[p.rubro_id] || p.rubro_id)}</span>` : '<span class="chip R-NA">Sin rubro</span>'}
        <div>${p.reclasificado ? '<span class="chip e-COMPLETED">manual</span>' : pctConf(p.confianza)}</div></td>
      <td>${esc(p.fase || p.estado || "—")}<div class="muted">${esc(p.modalidad || "")}${p.relacion_sismo === "PROBABLE" ? " · relación probable" : ""}</div></td>
      <td class="n">${p.reservado ? plata(p.reservado) : "—"}</td>
    </tr>`);
    if (abierto) filas.push(`<tr class="detalle"><td colspan="6">${P.detalle[p.proyecto_id] || (window.Forseti ? Forseti.esqueleto("panel", 3) : "Cargando…")}</td></tr>`);
  }
  $("t-proyectos").innerHTML = filas.join("") || '<tr><td colspan="6" class="muted">Ningún proceso con estos filtros.</td></tr>';
  document.querySelectorAll("#t-proyectos tr.rubro").forEach((tr) => {
    const alternar = () => abrirProyecto(tr.dataset.id);
    tr.onclick = alternar;
    tr.onkeydown = (ev) => (ev.key === "Enter" || ev.key === " ") && (ev.preventDefault(), alternar());
  });
  enlazarDetalle();
}

async function abrirProyecto(id, recargar = false) {
  if (P.abierto === id && !recargar) {
    P.abierto = null;
    return pintarProyectos();
  }
  P.abierto = id;
  if (recargar) delete P.detalle[id];
  pintarProyectos();
  try {
    P.detalle[id] = htmlDetalle(await api("GET", "/api/proyectos/" + encodeURIComponent(id)));
  } catch (e) {
    P.detalle[id] = `<span class="baja">${esc(textoError(e))}</span>`;
  }
  if (P.abierto === id) pintarProyectos();
}

function htmlDetalle(d) {
  const p = d.proyecto;
  const c = p.clasificacion;
  const puntajes = Object.entries(c.puntajes || {})
    .sort((a, b) => b[1] - a[1])
    .map(([k, n]) => `<li><b>${esc(NOMBRE_RUBRO[k] || k)}</b> ${n} pts: ${esc((c.evidencia[k] || []).join(", "))}</li>`)
    .join("");
  const historia = d.historia
    .map((e) => `<div><b>#${e.seq}</b> ${esc(fecha(e.creado))} · ${esc(NOMBRE_EVENTO[e.tipo] || e.tipo)} · ${esc(e.usuario)}<br>${resumenEvento(e)} <span class="hash">${esc(e.hash.slice(0, 12))}…</span></div>`)
    .join("");
  const opciones = d.rubros.map((r) => `<option value="${esc(r.rubro_id)}"${r.rubro_id === p.rubro_id ? " selected" : ""}>${esc(r.nombre)}</option>`).join("");
  const libre = p.precio_base ? Math.max(0, p.precio_base - p.reservado) : null;
  const pUrl = urlSegura(p.url);
  return `<div class="det" data-proyecto="${esc(p.proyecto_id)}">
    <div>
      <p><b>${esc(p.entidad)}</b> (${esc(p.entidad_orden || "")}) · ${esc(p.municipio_nombre || p.ciudad || "")}, ${esc(p.departamento || "")}</p>
      <p style="margin-top:4px">${esc(p.descripcion)}</p>
      <p class="muted" style="margin-top:6px">${esc(p.modalidad || "")} · ${esc(p.tipo_contrato || "")} · UNSPSC ${esc(p.unspsc || "—")} · publicado ${esc(fecha(p.fecha_publicacion))}
        · ${plural(p.respuestas, "respuesta", "respuestas")} · ${p.adjudicado ? "adjudicado por " + plata(p.valor_adjudicado) : "sin adjudicar"}
        ${pUrl ? ` · <a href="${esc(pUrl)}" target="_blank" rel="noopener noreferrer">ver en SECOP II</a>` : ""}</p>
      <h3>Por qué quedó en este rubro</h3>
      ${puntajes ? `<ul style="margin-left:18px">${puntajes}</ul>` : '<p class="muted">Ninguna regla encontró palabras de un rubro.</p>'}
      <p class="muted">Automático: ${esc(NOMBRE_RUBRO[c.rubro_id] || c.rubro_id || "sin rubro")} ${c.confianza ? "(confianza " + esc(c.confianza.toLowerCase()) + ")" : ""} · reglas ${esc(c.version_reglas)}
        ${p.reclasificado ? `<br>Reclasificado a mano: ${esc(NOMBRE_RUBRO[p.reclasificado.antes] || p.reclasificado.antes || "sin rubro")} → ${esc(NOMBRE_RUBRO[p.rubro_id] || p.rubro_id || "sin rubro")} por ${esc(p.reclasificado.usuario)} — “${esc(p.reclasificado.motivo)}”` : ""}</p>
      <h3>Historia en el libro</h3><div class="hist">${historia}</div>
    </div>
    <div>
      <h3>Reservar cupo para este proyecto</h3>
      <form class="f-reservar">
        <p class="muted" style="margin-bottom:6px">Rubro ${esc(NOMBRE_RUBRO[p.rubro_id] || "—")} · ${libre === null ? "el proceso no publica precio base" : "falta reservar " + plata(libre) + " del precio base"}</p>
        <label>Monto (millones de COP)</label><input name="monto" inputmode="decimal" required placeholder="p. ej. 1500" ${p.rubro_id ? "" : "disabled"}>
        <button class="btn" type="submit" style="margin-top:8px" data-permiso="reservar" ${p.rubro_id ? "" : "disabled"}>Reservar</button>
        ${p.rubro_id ? "" : '<p class="muted">Asigne un rubro antes de reservar.</p>'}
      </form>
      <h3>Reclasificar</h3>
      <form class="f-clasificar">
        <label>Rubro</label><select name="rubro_id"><option value="">Sin rubro</option>${opciones}</select>
        <label>Motivo</label><input name="motivo" maxlength="500" required minlength="5" placeholder="Por qué va en ese rubro">
        <button class="btn btn-sec" type="submit" style="margin-top:8px" data-permiso="reclasificar_proyecto">Reclasificar</button>
      </form>
      ${d.asignaciones.length ? `<h3>Reservas</h3><ul style="margin-left:18px">${d.asignaciones.map((a) => `<li>${esc(a.asignacion_id)} · ${plata(a.monto)} · ${esc(NOMBRE_ESTADO_RESERVA[a.estado] || a.estado)}</li>`).join("")}</ul>` : ""}
      <div class="candidatos" hidden></div>
    </div>
  </div>`;
}

async function cargarCandidatos(caja, id) {
  // Proveedores habilitados que encajan con el proyecto: solo para Gobierno, Nación y administradores.
  if (!YO || !(YO.admin || YO.grupo === "NACION" || YO.grupo === "GOBIERNO")) return;
  const div = caja.querySelector(".candidatos");
  try {
    const d = await api("GET", `/api/macheo/proyecto/${encodeURIComponent(id)}`);
    const post = d.postulantes.map((x) => `<li><b>${esc(x.razon_social)}</b> · puntaje ${esc(x.puntaje)} <span class="muted">(evento ${esc(x.seq)})</span></li>`).join("");
    const cand = d.candidatos
      .slice(0, 8)
      .map((x) => `<li>${chipSemaforo(x.requiere_aval ? "SOFT_ALERT_AUDIT" : "PASS")} <b>${esc(x.razon_social)}</b> · ${x.puntaje}${x.puntaje < d.umbral ? ' <span class="muted">(bajo el umbral)</span>' : ""}${x.motivos.length ? ` · <span class="baja">${esc(x.motivos[0].mensaje)}</span>` : ""}</li>`)
      .join("");
    div.innerHTML = `<h3>Postulados</h3>${post ? `<ul style="margin-left:18px">${post}</ul>` : '<p class="muted">Nadie se ha postulado.</p>'}
      <h3>Proveedores que encajan</h3>${cand ? `<ul style="margin-left:18px">${cand}</ul>` : '<p class="muted">Ningún proveedor habilitado todavía.</p>'}
      <p class="muted"><a href="/macheo">Ver proveedores</a></p>`;
    div.hidden = false;
  } catch (e) {
    if (e.code !== "FORBIDDEN") aviso(textoError(e), "err");
  }
}

function enlazarDetalle() {
  const caja = document.querySelector("#t-proyectos .det");
  if (!caja) return;
  cargarCandidatos(caja, caja.dataset.proyecto);
  aplicarPermisos(caja);
  if (!caja.querySelector(".f-reservar input[name=monto]").disabled && !puede("reservar")) caja.querySelector(".f-reservar input[name=monto]").disabled = true;
  const id = caja.dataset.proyecto;
  caja.querySelector(".f-reservar").onsubmit = async (ev) => {
    ev.preventDefault();
    const boton = ev.target.querySelector("button[type=submit]");
    if (boton) boton.disabled = true;
    try {
      const monto = millonesAPesos(ev.target.monto.value);
      await api("POST", "/api/caps/reservas", { proyecto_id: id, monto });
      aviso("Cupo reservado y registrado en el libro");
      await refrescar(id);
    } catch (e) {
      aviso(textoError(e), "err");
    } finally {
      if (boton) boton.disabled = false;
      aplicarPermisos(caja);
    }
  };
  caja.querySelector(".f-clasificar").onsubmit = async (ev) => {
    ev.preventDefault();
    const boton = ev.target.querySelector("button[type=submit]");
    if (boton) boton.disabled = true;
    try {
      await api("POST", `/api/proyectos/${encodeURIComponent(id)}/clasificar`, { rubro_id: ev.target.rubro_id.value || null, motivo: ev.target.motivo.value.trim() });
      aviso("Reclasificación registrada en el libro");
      await refrescar(id);
    } catch (e) {
      aviso(textoError(e), "err");
    } finally {
      if (boton) boton.disabled = false;
      aplicarPermisos(caja);
    }
  };
}

/* Tras reservar o reclasificar: recarga la lista visible; si el proyecto salió del filtro, se cierra. */
async function refrescar(id) {
  await cargarProyectos(false, Math.max(P.filas.length, P.limite));
  const sigue = P.filas.some((p) => p.proyecto_id === id);
  await Promise.all([sigue ? abrirProyecto(id, true) : Promise.resolve((P.abierto = null), pintarProyectos()), cargarFlujo(), cargarEventos(), cargarResumen()]);
}

/* ── Grupos y permisos (administrador o Nación) ─────────────────── */
async function cargarMiembros() {
  if (!puede("asignar_grupo") || !YO) return;
  $("panel-miembros").hidden = false;
  if ($("btn-miembros")) $("btn-miembros").hidden = false;
  const d = await api("GET", "/api/grupos");
  pintarMiembros(d.miembros);
  $("t-permisos").innerHTML = Object.entries(d.permisos)
    .map(([op, grupos]) => `<tr><td>${esc(NOMBRE_ACCION[op] || op)}</td><td>${grupos.map(chipGrupo).join(" ")}</td></tr>`)
    .join("");
}

function pintarMiembros(miembros) {
  $("t-miembros").innerHTML =
    miembros
      .map((m) => `<tr><td>${esc(m.email)}</td><td>${chipGrupo(m.grupo)}</td><td class="muted">${esc(m.asignado_por)}<div>${esc(fecha(m.creado))}</div></td>
        <td><button class="btn btn-sec btn-pq" type="button" data-quitar="${esc(m.email)}">Quitar</button></td></tr>`)
      .join("") || '<tr><td colspan="4" class="muted">Nadie tiene grupo todavía: todos solo consultan.</td></tr>';
  document.querySelectorAll("[data-quitar]").forEach((b) => {
    b.onclick = conAviso(async () => {
      if (!confirm(`¿Quitar a ${b.dataset.quitar} de su grupo? Quedará solo para consulta.`)) return;
      const d = await api("POST", "/api/grupos", { email: b.dataset.quitar, grupo: null });
      pintarMiembros(d.miembros);
      aviso(`${b.dataset.quitar} quedó sin grupo`);
    });
  });
}

/* ── Eventos ────────────────────────────────────────────────────── */
async function cargarEventos() {
  const q = new URLSearchParams({ limite: 100 });
  if ($("fe-ledger").value) q.set("tipo_ledger", $("fe-ledger").value);
  if ($("fe-grupo").value) q.set("grupo", $("fe-grupo").value);
  if ($("fe-entidad").value.trim()) q.set("entidad", $("fe-entidad").value.trim());
  const d = await api("GET", "/api/caps/eventos?" + q);
  $("conteo-eventos").textContent = `${plural(d.total_filtrado, "evento", "eventos")} con este filtro · mostrando ${d.eventos.length === 1 ? "el más reciente" : `los ${NUM(0).format(d.eventos.length)} más recientes`}`;
  $("t-eventos").innerHTML = d.eventos
    .map((e) => `<tr><td class="n">${e.seq}</td><td style="white-space:nowrap">${esc(fecha(e.creado))}</td>
      <td>${esc(NOMBRE_EVENTO[e.tipo] || e.tipo)}${e.payload && e.payload.simulado ? ' <span class="chip e-BLOCKED_CAP">simulado</span>' : ""}</td>
      <td><span class="muted">${esc(NOMBRE_ETAPA[e.tipo_ledger] || e.tipo_ledger)}</span></td><td>${esc(e.usuario)}${e.payload && e.payload.grupo_actor ? "<div>" + chipGrupo(e.payload.grupo_actor) + "</div>" : ""}</td><td>${resumenEvento(e)}</td>
      <td class="hash" title="${esc(e.hash)}">${esc(e.hash.slice(0, 12))}…</td></tr>`)
    .join("");
}

/* ── Ventanas: procesos, cadena de eventos y permisos se abren encima de las métricas ── */
function abrirDialogo(id) {
  const d = $(id);
  if (!d) { // plantilla anterior (sin ventanas): lleva a la sección
    const ancla = { "dlg-proyectos": "f-proyectos", "dlg-eventos": "f-eventos" }[id];
    if (ancla && $(ancla)) $(ancla).scrollIntoView({ behavior: "smooth" });
    return;
  }
  if (!d.open) d.showModal();
}

/* ── Inicio ─────────────────────────────────────────────────────── */
function conAviso(fn) {
  return (...args) => fn(...args).catch((e) => aviso(textoError(e), "err"));
}

async function iniciar() {
  /* Los controles se enlazan antes de cargar datos: así responden aunque la carga tarde. */
  let espera;
  document.querySelectorAll("[data-abrir]").forEach((b) => (b.onclick = () => abrirDialogo(b.dataset.abrir)));
  document.querySelectorAll("dialog.lb-dlg").forEach((d) =>
    d.addEventListener("click", (ev) => ev.target === d && d.close()) // clic fuera de la ventana
  );
  if ($("dlg-eventos")) $("dlg-eventos").addEventListener("close", () => {
    $("fe-grupo").value = "";
    $("fe-ledger").value = "";
    pintarGrupos();
  });
  $("f-proyectos").addEventListener("submit", (ev) => ev.preventDefault());
  ["fp-rubro", "fp-depto", "fp-relacion", "fp-abiertos"].forEach((id) => $(id).addEventListener("change", conAviso(() => cargarProyectos())));
  $("fp-q").addEventListener("input", () => {
    clearTimeout(espera);
    espera = setTimeout(conAviso(() => cargarProyectos()), 300);
  });
  $("btn-mas").onclick = conAviso(() => cargarProyectos(true));
  $("f-eventos").addEventListener("submit", (ev) => (ev.preventDefault(), conAviso(cargarEventos)()));
  $("fe-ledger").addEventListener("change", conAviso(cargarEventos));
  $("fe-grupo").addEventListener("change", conAviso(async () => (pintarGrupos(), await cargarEventos())));
  $("fp-grupo").addEventListener("change", conAviso(async () => (pintarGrupos(), await cargarProyectos())));
  $("f-miembro").addEventListener("submit", (ev) => {
    ev.preventDefault();
    conAviso(async () => {
      const email = $("mb-email").value.trim();
      const d = await api("POST", "/api/grupos", { email, grupo: $("mb-grupo").value });
      pintarMiembros(d.miembros);
      $("mb-email").value = "";
      aviso(`${email} quedó en ${NOMBRE_GRUPO[$("mb-grupo").value]}`);
    })();
  });
  $("fe-entidad").addEventListener("change", conAviso(cargarEventos));
  const sincronizar = (url, boton, texto) =>
    conAviso(async () => {
      const b = $(boton);
      const antes = b.textContent;
      b.disabled = true;
      b.textContent = texto;
      try {
        const v = await api("POST", url);
        const u = v.ultima_operacion;
        const bajados = v.descarga ? `SECOP II: ${NUM(0).format(v.descarga.conteo.descargados)} procesos revisados, ${NUM(0).format(v.descarga.conteo.proyectos)} del sismo. ` : "";
        const cambios = Object.entries(u.por_tipo).map(([t, n]) => `${NUM(0).format(n)} ${NOMBRE_EVENTO[t] || t}`).join(", ");
        await Promise.all([cargarResumen(), cargarFlujo(), cargarProyectos(), cargarEventos()]);
        aviso(bajados + (u.eventos ? `Actividad: ${cambios}` : "Sin cambios en la actividad: ya tenía la última versión"));
      } finally {
        b.disabled = false;
        b.textContent = antes;
      }
    });
  $("btn-secop").onclick = sincronizar("/api/proyectos/actualizar-secop", "btn-secop", "Bajando de SECOP II…");
  $("btn-sincronizar").onclick = sincronizar("/api/proyectos/sincronizar", "btn-sincronizar", "Leyendo…");

  const rubro = new URLSearchParams(location.search).get("rubro");
  await cargarYo().catch((e) => aviso(textoError(e), "err"));
  cargarMiembros().catch((e) => aviso(textoError(e), "err"));
  await cargarResumen();
  if (rubro) {
    $("fp-rubro").add(new Option(NOMBRE_RUBRO[rubro] || rubro, rubro));
    $("fp-rubro").value = rubro;
    abrirDialogo("dlg-proyectos");
  }
  await Promise.all([cargarFlujo(), cargarProyectos(), cargarEventos()]);
}

iniciar().catch((e) => aviso(textoError(e), "err"));
