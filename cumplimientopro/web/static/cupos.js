/* Pantalla de cupos por rubro (bloque B2). Habla con /api/caps, /api/actors y /api/needs. */
"use strict";

let VISTA = null;
const abiertos = new Set();
const $ = (id) => document.getElementById(id);

const NOMBRE_ESTADO = {
  ACTIVE: "Activo",
  BLOCKED_CAP: "Cupo lleno",
  FROZEN_DEFICIT: "En déficit",
  COMPLETED: "Cubierto",
};
const NOMBRE_EVENTO = {
  ESTADO_INICIAL: "Libro abierto",
  APORTE: "Aporte",
  RETIRO_APORTE: "Retiro de aporte",
  PROPUESTA_APROBADA: "Propuesta difusa aprobada",
  TOPE_MANUAL: "Ajuste manual de topes",
  PARAMETROS: "Parámetros del motor",
  NECESIDAD_REGISTRADA: "Necesidad registrada",
  NECESIDAD_VERIFICADA: "Necesidad verificada",
  ASIGNACION: "Reserva de cupo",
  CIERRE_ASIGNACION: "Cierre de reserva",
};

function esc(texto) {
  return String(texto ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

const NUM = (d) => new Intl.NumberFormat("es-CO", { minimumFractionDigits: d, maximumFractionDigits: d });

function plata(pesos) {
  const x = Number(pesos || 0);
  const abs = Math.abs(x);
  if (abs >= 1e12) return "$" + NUM(2).format(x / 1e12) + " bill.";
  if (abs >= 1e6) return "$" + NUM(0).format(x / 1e6) + " M";
  return "$" + NUM(0).format(x);
}

function pct(x, d = 1) {
  return NUM(d).format(Number(x || 0)) + " %";
}

/* "1.234,5" o "1234.5" millones -> pesos como texto entero (sin errores de coma flotante). */
function millonesAPesos(texto) {
  let t = String(texto || "").trim().replace(/\s/g, "");
  if (t.includes(",")) t = t.replace(/\./g, "").replace(",", ".");
  if (!/^-?\d+(\.\d{1,6})?$/.test(t)) throw { message: "Escriba el monto en millones, por ejemplo 1500 o 2,5" };
  const negativo = t.startsWith("-");
  const [entero, fraccion = ""] = t.replace("-", "").split(".");
  const pesos = (entero + fraccion.padEnd(6, "0")).replace(/^0+(?=\d)/, "");
  return (negativo && pesos !== "0" ? "-" : "") + pesos;
}

function aviso(texto, tipo = "ok") {
  const t = $("toast");
  t.textContent = texto;
  t.className = tipo;
  t.style.display = "block";
  clearTimeout(aviso._t);
  aviso._t = setTimeout(() => (t.style.display = "none"), tipo === "ok" ? 3500 : 9000);
}

async function api(metodo, url, cuerpo) {
  const r = await fetch(url, {
    method: metodo,
    credentials: "same-origin",
    headers: cuerpo ? { "Content-Type": "application/json" } : {},
    body: cuerpo ? JSON.stringify(cuerpo) : undefined,
  });
  if (r.status === 401) {
    location.href = "/landing";
    throw { message: "Sesión vencida" };
  }
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = datos.error;
    throw typeof e === "object" && e ? e : { message: e || "Error " + r.status };
  }
  return datos;
}

function textoError(e) {
  let t = e.message || "Error";
  const d = e.details || {};
  if (e.code === "HARD_BLOCK" && d.disponible !== undefined) {
    t += `\nRubro ${d.rubro_id}: disponible ${plata(d.disponible)}, pedido ${plata(d.pedido)}`;
    if (d.faltante) t += `, faltan ${plata(d.faltante)}`;
  }
  return (e.code ? e.code + ": " : "") + t;
}

async function operar(metodo, url, cuerpo, exito) {
  try {
    VISTA = await api(metodo, url, cuerpo);
    pintar();
    cargarEventos();
    aviso(exito);
    return true;
  } catch (e) {
    aviso(textoError(e), "err");
    return false;
  }
}

/* ── Pintar ─────────────────────────────────────────────────────── */
function pintar() {
  const v = VISTA;
  const t = v.totales;
  $("b-libro").textContent = `Libro ${v.libro} · versión ${v.version}`;
  $("b-sim").hidden = !v.simulado;
  const f = v.fuente || {};
  $("subtitulo").textContent =
    `${f.evento || "Emergencia"} · datos base: ${f.archivo || "—"} (corte ${f.fecha_corte || "—"}). ` +
    `Topes vigentes: ${v.tope_vigente.modo === "FUZZY_AUTO" ? "propuesta difusa aprobada" : "ajuste manual"} — “${v.tope_vigente.motivo}”, ${v.tope_vigente.usuario}, ${String(v.tope_vigente.creado || "").replace("T", " ")}.`;

  $("tarjetas").innerHTML = [
    ["Presupuesto total", plata(t.total), `${plata(t.general)} general · ${plata(t.dirigido)} dirigido`],
    ["Necesidad verificada", plata(t.necesidad), `cobertura ${pct(t.cobertura_pct)}`],
    ["Obligado", plata(t.obligado), "reservado + comprometido + ejecutado"],
    ["Disponible para asignar", plata(t.disponible), "con los topes vigentes"],
    ["Déficit", plata(t.deficit), t.deficit ? "rubros en FROZEN_DEFICIT" : "ningún rubro por encima de su tope"],
    ["Reserva sin destino", plata(t.reserva_vigente), "plata que ningún rubro necesita"],
  ]
    .map(([l, val, n]) => `<div class="card"><div class="lbl">${esc(l)}</div><div class="val">${esc(val)}</div><div class="nota">${esc(n)}</div></div>`)
    .join("");

  const rc = v.recalculo;
  const caja = $("recalculo");
  if (rc.sugerido) {
    caja.className = "aviso pend";
    caja.innerHTML = `<h3>Hay una propuesta nueva del motor difuso esperando aprobación</h3>
      <ul>${rc.motivos.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>
      <p class="muted" style="margin-bottom:8px">Las compras nunca recalculan los topes. Solo cambian cuando usted aprueba (queda registrado con su usuario y el motivo).</p>
      <div class="fila"><input id="ap-prop-motivo" maxlength="500" placeholder="Motivo de la aprobación" style="max-width:420px">
      <button class="btn btn-am" id="btn-aprobar" type="button">Aprobar propuesta</button></div>`;
    $("btn-aprobar").onclick = () => {
      const motivo = $("ap-prop-motivo").value.trim();
      if (motivo.length < 5) return aviso("Escriba el motivo de la aprobación (mínimo 5 caracteres)", "err");
      operar("POST", "/api/caps/recalculate", { modo: "FUZZY_AUTO", motivo, version: VISTA.version }, "Topes actualizados con la propuesta difusa");
    };
  } else {
    caja.className = "aviso ok";
    caja.innerHTML = `<h3>Los topes vigentes coinciden con la propuesta del motor</h3><p class="muted">No hay cambios pendientes por aprobar.</p>`;
  }

  pintarRubros();
  pintarFormularios();
  pintarActores();
  pintarAsignaciones();
  pintarNecesidades();
  $("advertencias").innerHTML = (v.advertencias || []).map((a) => `<li>${esc(a)}</li>`).join("");
}

function pintarRubros() {
  const filas = [];
  for (const r of VISTA.rubros) {
    const vg = r.vigente;
    const pr = r.propuesta;
    const p = r.prioridad;
    const cambio = pr.cambio_pp;
    const flecha = Math.abs(cambio) < 0.05 ? "" : `<div class="${cambio > 0 ? "sube" : "baja"}" style="font-size:11px">${cambio > 0 ? "▲" : "▼"} ${NUM(1).format(Math.abs(cambio))} pp</div>`;
    const cobertura = Math.min(100, r.cobertura_pct);
    filas.push(`<tr class="rubro" data-id="${esc(r.rubro_id)}" tabindex="0" aria-expanded="${abiertos.has(r.rubro_id)}">
      <td><b>${esc(r.nombre)}</b><div class="muted">${esc(r.rubro_id)}${r.es_obra_civil ? " · obra civil" : ""} · política ${pct(r.peso_politica_pct, 0)}</div></td>
      <td><span class="chip ${esc(p.banda)}">${esc(p.banda)} · ${NUM(1).format(p.puntaje)}</span><div class="muted">diagnóstico ${esc(r.banda_diagnostico || "—")}</div></td>
      <td class="n">${plata(r.necesidad)}${r.necesidad_fase !== r.necesidad ? `<div class="muted">fase ${plata(r.necesidad_fase)}</div>` : ""}</td>
      <td class="n">${plata(r.obligado)}<div class="barra" title="${pct(r.cobertura_pct)}"><i style="width:${cobertura}%"></i></div><div class="muted">${pct(r.cobertura_pct)}</div></td>
      <td class="n sep"><b>${plata(vg.tope)}</b>${vg.excedente ? `<div class="baja" style="font-size:11px">${plata(vg.excedente)} sobre la necesidad</div>` : ""}</td>
      <td class="n">${pct(vg.pct_total)}</td>
      <td class="n">${plata(vg.disponible)}${vg.deficit ? `<div class="baja" style="font-size:11px">déficit ${plata(vg.deficit)}</div>` : ""}</td>
      <td><span class="chip e-${esc(vg.estado)}">${esc(NOMBRE_ESTADO[vg.estado] || vg.estado)}</span></td>
      <td class="n sep">${plata(pr.tope)}${pr.piso ? `<div class="muted">piso ${plata(pr.piso)}</div>` : ""}</td>
      <td class="n">${pct(pr.pct_total)}${flecha}</td>
      <td class="n">${pct(pr.pct_plata_libre)}</td>
    </tr>`);
    if (abiertos.has(r.rubro_id)) filas.push(detalleRubro(r));
  }
  $("t-rubros").innerHTML = filas.join("");
  document.querySelectorAll("tr.rubro").forEach((tr) => {
    const alternar = () => {
      const id = tr.dataset.id;
      abiertos.has(id) ? abiertos.delete(id) : abiertos.add(id);
      pintarRubros();
    };
    tr.onclick = alternar;
    tr.onkeydown = (ev) => (ev.key === "Enter" || ev.key === " ") && (ev.preventDefault(), alternar());
  });
}

function detalleRubro(r) {
  const p = r.prioridad;
  const e = p.entradas || {};
  const reglas = (p.reglas || [])
    .map((g) => `<div class="regla"><b>${esc(g.codigo)}</b><span>${esc(g.texto)}</span><div class="barra"><i style="width:${Math.round(g.activacion * 100)}%"></i></div><span class="muted">→ ${g.salida}</span></div>`)
    .join("");
  const pert = Object.entries(p.pertenencias || {})
    .map(([var_, c]) => `<div><b>${esc(var_)}</b>: ${Object.entries(c).filter(([, x]) => x > 0).map(([k, x]) => `${esc(k)} ${NUM(2).format(x)}`).join(" · ")}</div>`)
    .join("");
  return `<tr class="detalle"><td colspan="11"><div class="reglas">
    <div><h2 style="font-size:13px">Reglas que se activaron (puntaje ${NUM(1).format(p.puntaje)} → ${esc(p.banda)})</h2>${reglas}
      <p class="muted" style="margin-top:6px">El puntaje es el promedio de las salidas, ponderado por cuánto se activa cada regla.</p></div>
    <div class="kv"><h2 style="font-size:13px">Entradas</h2>
      <div><b>Brecha relativa</b>: ${NUM(3).format(e.brecha_relativa ?? 0)} (lo que falta frente a la necesidad${r.necesidad_fase !== r.necesidad ? " de la fase" : ""})</div>
      <div><b>Urgencia humanitaria</b>: ${e.urgencia} · <b>Severidad del daño</b>: ${e.severidad} · <b>Vulnerabilidad</b>: ${e.vulnerabilidad}</div>
      ${r.variables.estimadas ? `<div class="muted">Urgencia, severidad y vulnerabilidad son semillas del diagnóstico (estimadas).</div>` : ""}
      <h2 style="font-size:13px;margin-top:8px">Pertenencia a cada conjunto</h2>${pert || '<div class="muted">Necesidad cubierta.</div>'}
      <h2 style="font-size:13px;margin-top:8px">Propuesta</h2>
      <div>Le tocaría ${plata(r.propuesta.agregado)} de la plata libre (${pct(r.propuesta.pct_plata_libre)}), quedando con ${plata(r.propuesta.tope)} (${pct(r.propuesta.pct_total)} del total) y estado ${esc(NOMBRE_ESTADO[r.propuesta.estado])}.</div>
    </div></div></td></tr>`;
}

function opcionesRubro(conTodo) {
  return VISTA.rubros.map((r) => `<option value="${esc(r.rubro_id)}">${esc(r.nombre)}</option>`).join("");
}

function pintarFormularios() {
  document.querySelectorAll(".sel-rubro").forEach((s) => {
    const previo = s.value;
    s.innerHTML = opcionesRubro();
    if (previo) s.value = previo;
  });
  const actor = $("ap-actor");
  const previo = actor.value;
  actor.innerHTML = `<option value="">— Actor nuevo —</option>` + VISTA.actores.map((a) => `<option value="${esc(a.actor_id)}">${esc(a.nombre)}</option>`).join("");
  if (previo && VISTA.actores.some((a) => a.actor_id === previo)) actor.value = previo;
  ajustarFormAporte();

  const prm = VISTA.parametros || {};
  $("pm-exp").value = String(prm.exponente || 1);
  $("t-parametros").innerHTML = VISTA.rubros
    .map((r) => `<tr><td>${esc(r.nombre)}</td>
      <td class="n"><input type="number" min="0" max="100" step="0.1" data-piso="${esc(r.rubro_id)}" value="${(prm.pisos_pct || {})[r.rubro_id] ?? ""}" placeholder="—" style="width:90px"></td>
      <td class="n"><input type="number" min="1" max="100" step="1" data-fase="${esc(r.rubro_id)}" value="${(prm.fase_pct || {})[r.rubro_id] ?? 100}" style="width:80px"></td></tr>`)
    .join("");

  $("manual-pcts").innerHTML = VISTA.rubros
    .map((r) => `<label for="mp-${esc(r.rubro_id)}" style="margin:0">${esc(r.nombre)}</label>
      <input id="mp-${esc(r.rubro_id)}" type="number" min="0" max="100" step="any" data-manual="${esc(r.rubro_id)}" value="${r.vigente.pct_bolsa_general}">`)
    .join("");
  document.querySelectorAll("[data-manual]").forEach((i) => (i.oninput = sumaManual));
  sumaManual();
}

function sumaManual() {
  let s = 0;
  document.querySelectorAll("[data-manual]").forEach((i) => (s += Number(i.value || 0)));
  const el = $("manual-suma");
  el.innerHTML = s > 100.01 ? `<span class="baja">Suman ${NUM(2).format(s)} %: no pueden pasar de 100 %</span>` : `Suman ${NUM(2).format(s)} % · reserva ${NUM(2).format(Math.max(0, 100 - s))} %`;
}

function ajustarFormAporte() {
  const retiro = $("ap-accion").value === "retiro";
  const nuevo = !$("ap-actor").value;
  $("ap-nuevo").hidden = retiro || !nuevo;
  $("ap-motivo-wrap").hidden = !retiro;
  $("ap-rubro").disabled = $("ap-tipo").value !== "DIRIGIDO";
}

function pintarActores() {
  $("t-actores").innerHTML = VISTA.actores
    .map((a) => {
      const dir = Object.entries(a.dirigido || {}).map(([k, x]) => `${plata(x)} a ${esc(k)}`).join("<br>") || "—";
      return `<tr><td>${esc(a.nombre)}<div class="muted">${esc(a.tipo)} · ${esc(a.actor_id)}</div></td><td class="n">${plata(a.general)}</td><td class="n">${dir}</td></tr>`;
    })
    .join("");
}

function pintarAsignaciones() {
  const lista = VISTA.asignaciones || [];
  if (!lista.length) {
    $("t-asignaciones").innerHTML = `<tr><td colspan="7" class="vacio">Todavía no hay reservas en este libro.</td></tr>`;
    return;
  }
  $("t-asignaciones").innerHTML = lista
    .map((a) => {
      const estado = a.estado === "RESERVED" ? "Reservada" : a.estado === "CLOSED" ? `Cerrada en ${plata(a.monto_final)}` : "Cancelada";
      const rem = a.remanente ? `<div class="sube" style="font-size:11px">${plata(a.remanente)} volvieron al cupo</div>` : "";
      const boton = a.estado === "RESERVED" ? `<button class="btn btn-sec btn-pq" data-cerrar="${esc(a.asignacion_id)}" data-monto="${a.monto}">Cerrar</button>` : "";
      return `<tr><td>${esc(a.asignacion_id)}${a.simulado ? ' <span class="chip e-BLOCKED_CAP">simulada</span>' : ""}</td><td>${esc(a.rubro_id)}</td><td class="n">${plata(a.monto)}</td>
        <td>${esc(a.descripcion)}${a.proveedor_nit ? `<div class="muted">NIT ${esc(a.proveedor_nit)}</div>` : ""}</td><td>${esc(a.municipio_divipola || "—")}</td><td>${estado}${rem}</td><td>${boton}</td></tr>`;
    })
    .join("");
  document.querySelectorAll("[data-cerrar]").forEach((b) => {
    b.onclick = () => {
      const id = b.dataset.cerrar;
      const asignado = Number(b.dataset.monto) / 1e6;
      const texto = prompt(`Cerrar ${id}: ¿cuánto se facturó, en millones? (asignado: ${NUM(0).format(asignado)} M; 0 = cancelar)`, String(asignado));
      if (texto === null) return;
      let monto;
      try {
        monto = millonesAPesos(texto);
      } catch (e) {
        return aviso(e.message, "err");
      }
      operar("POST", `/api/caps/reservas/${encodeURIComponent(id)}/cerrar`, { monto_final: monto }, `Reserva ${id} cerrada; el remanente volvió al cupo del rubro`);
    };
  });
}

function pintarNecesidades() {
  const lista = VISTA.necesidades || [];
  if (!lista.length) {
    $("l-necesidades").innerHTML = "";
    return;
  }
  $("l-necesidades").innerHTML = `<div class="lista-nec">${lista
    .map((n) => {
      const estado = n.estado === "PENDIENTE" ? `<button class="btn btn-am btn-pq" data-verificar="${esc(n.necesidad_id)}">Verificar (UNGRD)</button>` : `<span class="chip e-ACTIVE">Verificada</span>`;
      const misma = n.verificacion && n.verificacion.misma_persona ? '<div class="baja" style="font-size:11px">La verificó la misma persona que la registró</div>' : "";
      return `<div class="nec"><div><b>${esc(n.necesidad_id)}</b> · ${esc(n.rubro_id)} · <b>${plata(n.monto)}</b>${n.municipio_divipola ? ` · ${esc(n.municipio_divipola)}` : ""}<div class="muted">${esc(n.descripcion)}</div>${misma}</div><div>${estado}</div></div>`;
    })
    .join("")}</div>`;
  document.querySelectorAll("[data-verificar]").forEach((b) => {
    b.onclick = () => operar("PATCH", `/api/needs/${encodeURIComponent(b.dataset.verificar)}/verify`, {}, `Necesidad ${b.dataset.verificar} verificada: ya cuenta en la propuesta`);
  });
}

async function cargarEventos() {
  try {
    const d = await api("GET", "/api/caps/eventos?limite=100");
    const ver = d.verificacion;
    $("cadena").innerHTML = ver.ok
      ? `<span class="chip e-ACTIVE">Cadena íntegra · ${ver.eventos} eventos</span>`
      : `<span class="chip e-FROZEN_DEFICIT">Cadena alterada en el evento ${esc(ver.falla_en.seq)} del libro ${esc(ver.falla_en.libro)}</span>`;
    $("t-eventos").innerHTML = d.eventos
      .map((e) => `<tr><td class="n">${e.seq}</td><td style="white-space:nowrap">${esc(String(e.creado).replace("T", " ").slice(0, 19))}</td>
        <td>${esc(NOMBRE_EVENTO[e.tipo] || e.tipo)}${e.payload && e.payload.simulado ? ' <span class="chip e-BLOCKED_CAP">simulado</span>' : ""}</td>
        <td><span class="muted">${esc(e.tipo_ledger)}</span></td><td>${esc(e.usuario)}</td><td>${resumenEvento(e)}</td><td class="hash" title="${esc(e.hash)}">${esc(e.hash.slice(0, 12))}…</td></tr>`)
      .join("");
  } catch (e) {
    aviso(textoError(e), "err");
  }
}

function resumenEvento(e) {
  const p = e.payload || {};
  switch (e.tipo) {
    case "ESTADO_INICIAL":
      return `Escenario ${esc(p.escenario)} · ${esc((p.fuente || {}).archivo)} <span class="hash">sha256 ${esc(String((p.fuente || {}).sha256 || "").slice(0, 10))}…</span>`;
    case "APORTE":
    case "RETIRO_APORTE":
      return `${esc(p.actor_nombre)}: ${plata(p.monto)} ${p.tipo_aporte === "DIRIGIDO" ? "dirigido a " + esc(p.rubro_id) : "general"}${p.motivo ? " · " + esc(p.motivo) : ""}`;
    case "PROPUESTA_APROBADA":
    case "TOPE_MANUAL":
      return `${esc(p.motivo)}${p.quedan_en_deficit && p.quedan_en_deficit.length ? ` · <span class="baja">déficit en ${esc(p.quedan_en_deficit.join(", "))}</span>` : ""}`;
    case "PARAMETROS":
      return `${esc(p.motivo)} · exponente ${esc(p.parametros.exponente)}`;
    case "NECESIDAD_REGISTRADA":
      return `${esc(p.necesidad_id)} · ${esc(p.rubro_id)} ${plata(p.monto)} · ${esc(p.descripcion)}`;
    case "NECESIDAD_VERIFICADA":
      return `${esc(p.necesidad_id)}${p.misma_persona ? ' · <span class="baja">misma persona</span>' : ""}`;
    case "ASIGNACION":
      return `${esc(p.asignacion_id)} · ${esc(p.rubro_id)} ${plata(p.monto)} · ${esc(p.descripcion)}`;
    case "CIERRE_ASIGNACION":
      return `${esc(p.asignacion_id)} facturado ${plata(p.monto_final)}${p.remanente ? ` · ${plata(p.remanente)} vuelven al cupo (${esc(p.barrido)})` : ""}`;
    default:
      return "";
  }
}

/* ── Formularios ────────────────────────────────────────────────── */
function enviar(idForm, armar) {
  $(idForm).addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const boton = ev.target.querySelector("button[type=submit]");
    let pedido;
    try {
      pedido = armar();
    } catch (e) {
      return aviso(e.message, "err");
    }
    boton.disabled = true;
    const ok = await operar(...pedido);
    boton.disabled = false;
    if (ok) ev.target.querySelectorAll("input:not([type=number]):not([data-manual])").forEach((i) => (i.value = ""));
  });
}

function iniciar() {
  ["ap-accion", "ap-actor", "ap-tipo"].forEach((id) => $(id).addEventListener("change", ajustarFormAporte));

  enviar("f-aporte", () => {
    const retiro = $("ap-accion").value === "retiro";
    const cuerpo = { tipo_aporte: $("ap-tipo").value, monto: millonesAPesos($("ap-monto").value) };
    if (cuerpo.tipo_aporte === "DIRIGIDO") cuerpo.rubro_id = $("ap-rubro").value;
    if ($("ap-actor").value) cuerpo.actor_id = $("ap-actor").value;
    if (retiro) {
      if (!cuerpo.actor_id) throw { message: "Elija el actor que retira la plata" };
      cuerpo.motivo = $("ap-motivo").value;
      return ["POST", "/api/actors/withdrawals", cuerpo, "Retiro registrado: los topes se ajustaron con los % vigentes"];
    }
    if (!cuerpo.actor_id) {
      cuerpo.actor_nombre = $("ap-nombre").value;
      cuerpo.tipo_actor = $("ap-tipo-actor").value;
    }
    return ["POST", "/api/actors/contributions", cuerpo, "Aporte registrado: revise la propuesta nueva"];
  });

  enviar("f-reserva", () => [
    "POST",
    "/api/caps/reservas",
    {
      rubro_id: $("rs-rubro").value,
      monto: millonesAPesos($("rs-monto").value),
      descripcion: $("rs-desc").value,
      proveedor_nit: $("rs-nit").value || null,
      municipio_divipola: $("rs-mpio").value || null,
    },
    "Cupo reservado",
  ]);

  enviar("f-necesidad", () => [
    "POST",
    "/api/needs",
    {
      rubro_id: $("nd-rubro").value,
      monto: millonesAPesos($("nd-monto").value),
      municipio_divipola: $("nd-mpio").value || null,
      descripcion: $("nd-desc").value,
    },
    "Necesidad registrada como PENDIENTE: falta la verificación de la UNGRD",
  ]);

  enviar("f-parametros", () => {
    const pisos = {};
    const fases = {};
    document.querySelectorAll("[data-piso]").forEach((i) => i.value !== "" && Number(i.value) > 0 && (pisos[i.dataset.piso] = Number(i.value)));
    document.querySelectorAll("[data-fase]").forEach((i) => Number(i.value || 100) !== 100 && (fases[i.dataset.fase] = Number(i.value)));
    return ["POST", "/api/caps/parametros", { exponente: Number($("pm-exp").value), pisos_pct: pisos, fase_pct: fases, motivo: $("pm-motivo").value }, "Parámetros guardados: la propuesta cambió"];
  });

  enviar("f-manual", () => {
    const porcentajes = {};
    document.querySelectorAll("[data-manual]").forEach((i) => (porcentajes[i.dataset.manual] = Number(i.value || 0)));
    return ["POST", "/api/caps/recalculate", { modo: "MANUAL_OVERRIDE", porcentajes, motivo: $("mn-motivo").value, version: VISTA.version }, "Ajuste manual aplicado"];
  });

  document.querySelectorAll("[data-libro]").forEach((b) => {
    b.onclick = () => {
      const esc_ = b.dataset.libro;
      if (!confirm(esc_ === "demo" ? "¿Abrir un libro nuevo con el escenario demo (operaciones simuladas)?" : "¿Abrir un libro nuevo con los datos base?")) return;
      operar("POST", "/api/caps/libros", { escenario: esc_ }, "Libro nuevo abierto; el anterior quedó guardado");
    };
  });

  api("GET", "/api/caps")
    .then((v) => {
      VISTA = v;
      pintar();
      cargarEventos();
    })
    .catch((e) => aviso(textoError(e), "err"));
}

iniciar();
