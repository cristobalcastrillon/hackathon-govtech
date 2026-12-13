/* Contratos: portal de la empresa (/portal) y PMO de la entidad (/ejecucion).
   Usa los utilitarios de cupos_comun.js ($, esc, plata, NUM, api, aviso, textoError, cargarYo, puede). */
"use strict";

const MODO = document.body.dataset.modo; // "portal" o "ejecucion"
const EMPRESA = MODO === "portal";
let DATOS = null;
let ACTUAL = null;

const pesos = (v) => "$ " + NUM(0).format(Number(v || 0));
const porc = (v) => (v === null || v === undefined ? "—" : NUM(Number(v) % 1 ? 1 : 0).format(Number(v)) + " %");
const kb = (b) => (b >= 1048576 ? NUM(1).format(b / 1048576) + " MB" : NUM(0).format(Math.max(1, b / 1024)) + " KB");
const dia = (iso) => String(iso || "").slice(0, 10);
const abierto = (c) => c.estado === "RESERVED" || c.estado === "PARTIAL";
const MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
const ESTADO_CONTRATO = {
  RESERVED: ["Adjudicado, sin pagos", "e-COMPLETED"],
  PARTIAL: ["En ejecución, con pagos", "e-ACTIVE"],
  CLOSED: ["Finalizado", "e-COMPLETED"],
  CANCELLED: ["Terminado sin pagos", "e-BLOCKED_CAP"],
};
const SEMAFORO_PMO = {
  AL_DIA: ["Al día", "e-ACTIVE"],
  EN_RIESGO: ["En riesgo", "e-BLOCKED_CAP"],
  ATRASADO: ["Atrasado", "e-FROZEN_DEFICIT"],
  FINALIZADO: ["Finalizado", "e-COMPLETED"],
};
const SITUACION = {
  EN_EVALUACION: ["En evaluación de la entidad", "s-PENDIENTE"],
  EN_AVAL: ["En revisión del auditor", "s-SOFT_ALERT_AUDIT"],
  NO_AVALADA: ["No avalada por el auditor", "s-HARD_BLOCK"],
  ADJUDICADA: ["Adjudicada a su empresa", "s-PASS"],
  ADJUDICADA_A_OTRA: ["Adjudicada a otra empresa", "s-HARD_BLOCK"],
};
const AVAL = {
  NO_REQUIERE: ["No requiere aval", "s-PASS"],
  PENDIENTE: ["Aval pendiente", "s-SOFT_ALERT_AUDIT"],
  APROBADA: ["Avalada", "s-PASS"],
  RECHAZADA: ["No avalada", "s-HARD_BLOCK"],
};
// Posible fraccionamiento: la misma entidad, la misma empresa y lo mismo en 30 días pasan un umbral juntos.
const FRAC = {
  PENDIENTE: ["Posible fraccionamiento: aval pendiente", "s-SOFT_ALERT_AUDIT"],
  APROBADA: ["Fraccionamiento revisado y avalado", "s-PASS"],
  RECHAZADA: ["Fraccionamiento no avalado", "s-HARD_BLOCK"],
};
const sinFrac = (y) => !y.fraccionamiento || ["NO_REQUIERE", "APROBADA"].includes(y.fraccionamiento.estado);
const adjudicable = (y) => (y.aval.estado === "NO_REQUIERE" || y.aval.estado === "APROBADA") && sinFrac(y);
const textoFrac = (f) =>
  `Posible fraccionamiento: la entidad ya le dio a esta empresa ${plural(f.contratos.length, "contrato", "contratos")} de lo mismo en ${plural(f.ventana_dias, "día", "días")}; con este suman ${pesos(f.total)} y pasan ${f.umbral_nombre} (${pesos(f.umbral_valor)}), aunque ninguno la pasa solo.`;
const chip = ([texto, clase]) => `<span class="chip ${clase}">${esc(texto)}</span>`;
const tile = (nombre, valor, nota) =>
  `<div class="ej-kpi"><span class="ej-kpi-n">${esc(nombre)}</span><b>${esc(valor)}</b>${nota ? `<span class="muted">${esc(nota)}</span>` : ""}</div>`;

async function enviar(url, datos, boton) {
  if (boton) boton.disabled = true;
  try {
    return await api("POST", url, datos);
  } finally {
    if (boton) boton.disabled = false;
  }
}

/* ── Lista ──────────────────────────────────────────────────────────── */
async function cargar() {
  await cargarYo().catch(() => null);
  try {
    DATOS = await api("GET", EMPRESA ? "/api/ejecucion/yo" : "/api/ejecucion/contratos");
  } catch (e) {
    const caja = $("sin-acceso");
    caja.hidden = false;
    caja.innerHTML = EMPRESA
      ? `<h3>Esta cuenta no tiene una postulación de empresa</h3><p>Los contratos aparecen aquí cuando una entidad le adjudica un proceso al que se postuló. Empiece por <a href="/postulacion">su postulación</a>.</p>`
      : `<h3>Sin acceso</h3><p>${esc(e.message || "")}</p>`;
    return;
  }
  pintarLista();
  const [id, pestana] = decodeURIComponent(location.hash.slice(1)).split("/");
  if (/^C-\d+$/.test(id)) {
    if (PESTANAS.some(([k]) => k === pestana)) PESTANA = pestana;
    abrir(id, false);
  }
}

async function recargarLista() {
  try {
    DATOS = await api("GET", EMPRESA ? "/api/ejecucion/yo" : "/api/ejecucion/contratos");
    pintarLista();
  } catch (e) {
    aviso(textoError(e), "err");
  }
}

function resumen(t) {
  const sem = t.por_semaforo || {};
  const semTexto = {
    ATRASADO: ["atrasado", "atrasados"],
    EN_RIESGO: ["en riesgo", "en riesgo"],
    AL_DIA: ["al día", "al día"],
    FINALIZADO: ["finalizado", "finalizados"],
  };
  const partes = ["ATRASADO", "EN_RIESGO", "AL_DIA", "FINALIZADO"]
    .filter((k) => sem[k])
    .map((k) => plural(sem[k], semTexto[k][0], semTexto[k][1]));
  return `<div class="ej-kpis">
    ${tile("Contratos", NUM(0).format(t.contratos), partes.join(" · "))}
    ${tile("Valor contratado", plata(t.valor), pesos(t.valor))}
    ${tile("Avance aprobado", porc(t.pct_fisico), `${plata(t.ganado)} ganado`)}
    ${tile("Pagado", porc(t.pct_financiero), `${plata(t.pagado)} · ${plata(t.saldo_por_pagar)} aprobado sin pagar`)}
    ${tile("SPI", t.spi === null ? "—" : NUM(2).format(t.spi), "avance aprobado ÷ planeado, contratos vivos")}
    ${tile(EMPRESA ? "Gastado según su empresa" : "Gastado según las empresas", plata(t.gastado), `${porc(t.valor ? Math.round((t.gastado * 1000) / t.valor) / 10 : 0)} del valor, con soporte`)}
    ${tile("Avances por auditar", NUM(0).format(t.avances_pendientes), "")}
  </div>`;
}

function filaContrato(c) {
  const i = c.pmo;
  const quien = EMPRESA ? c.proyecto.entidad || "" : c.razon_social || c.nit;
  return `<tr data-c="${esc(c.contrato_id)}" class="${ACTUAL && ACTUAL.contrato_id === c.contrato_id ? "ej-activo" : ""}">
    <td><b>${esc(c.contrato_id)}</b><br><span class="muted">${esc(c.proyecto.referencia || c.proyecto.proyecto_id)}</span></td>
    <td>${esc(quien)}<br><span class="muted">${esc(corto(c.proyecto.descripcion, 70))}</span></td>
    <td>${chip(ESTADO_CONTRATO[c.estado])}${c.cierre === "SOLICITADO" ? '<br><span class="muted">Cierre pedido</span>' : ""}</td>
    <td>${chip(SEMAFORO_PMO[i.semaforo])}</td>
    <td class="n">${esc(plata(c.valor))}</td>
    <td class="n">${esc(porc(i.pct_fisico))} <span class="muted">/ ${esc(porc(i.pct_planeado))}</span></td>
    <td class="n">${esc(porc(i.pct_financiero))}</td>
    <td><button type="button" class="btn-sec btn-pq" data-ver="${esc(c.contrato_id)}">Abrir</button></td>
  </tr>`;
}

function pintarLista() {
  const d = DATOS;
  $("resumen").hidden = false;
  $("resumen").innerHTML = resumen(d.cartera);
  $("panel-contratos").hidden = false;
  $("th-quien").textContent = EMPRESA ? "Entidad y proceso" : "Empresa y proceso";
  $("t-contratos").innerHTML =
    d.contratos.map(filaContrato).join("") ||
    `<tr><td colspan="8" class="muted">${EMPRESA ? "Aún no tiene contratos. Cuando una entidad le adjudique un proceso al que se postuló, aparece aquí." : "Aún no hay contratos adjudicados."}</td></tr>`;
  $("panel-gantt").hidden = !d.contratos.length;
  $("gantt-cartera").innerHTML = d.contratos.length ? leyendaGantt(true) + htmlGantt("cartera", filasCartera(d.contratos), hoyISO()) : "";
  if (EMPRESA) {
    $("panel-postulaciones").hidden = false;
    $("t-postulaciones").innerHTML =
      d.postulaciones
        .map(
          (p) => `<tr>
        <td><b>${esc(p.proyecto.referencia || p.proyecto.proyecto_id)}</b><br><span class="muted">${esc(corto(p.proyecto.descripcion, 90))}</span></td>
        <td>${esc(p.proyecto.entidad || "")}<br><span class="muted">${esc(p.proyecto.municipio_nombre || "")}</span></td>
        <td class="n">${p.proyecto.precio_base ? esc(plata(p.proyecto.precio_base)) : "—"}</td>
        <td class="n">${p.puntaje ?? "—"}</td>
        <td>${chip(SITUACION[p.situacion])}${p.contrato_id ? ` <button type="button" class="btn-sec btn-pq" data-ver="${esc(p.contrato_id)}">${esc(p.contrato_id)}</button>` : ""}</td>
      </tr>`,
        )
        .join("") || `<tr><td colspan="5" class="muted">Aún no se ha postulado a ningún proceso. Hágalo desde <a href="/postulacion">su postulación</a>.</td></tr>`;
    return;
  }
  $("panel-auditar").hidden = false;
  $("n-auditar").textContent = `· ${plural(d.por_auditar.length, "avance", "avances")}, ${plural(d.cierres.length, "cierre", "cierres")} y ${plural((d.precios_por_avalar || []).length, "factura con alerta", "facturas con alerta")}`;
  $("t-auditar").innerHTML =
    d.por_auditar
      .map(
        (a) => `<tr>
      <td><b>${esc(a.contrato_id)}</b><br><span class="muted">${esc(a.avance_id)}</span></td>
      <td>${esc(a.razon_social || "")}</td><td>${esc(a.hito)}</td>
      <td class="n">${a.pct} %</td><td class="n">${a.aprobado} %</td><td class="n">${a.documentos}</td>
      <td>${esc(fecha(a.creado))}</td>
      <td><button type="button" class="btn btn-pq" data-ver="${esc(a.contrato_id)}" data-ir="hitos">Auditar</button></td>
    </tr>`,
      )
      .join("") || '<tr><td colspan="8" class="muted">Nada por auditar.</td></tr>';
  $("cierres").innerHTML =
    (d.cierres.length
      ? `<h3 style="margin-top:14px">Cierres pedidos</h3><ul>${d.cierres.map((c) => `<li><button type="button" class="btn-sec btn-pq" data-ver="${esc(c.contrato_id)}" data-ir="cierre">${esc(c.contrato_id)}</button> ${esc(c.razon_social || "")} · ${esc(plata(c.valor))}</li>`).join("")}</ul>`
      : "") +
    ((d.precios_por_avalar || []).length
      ? `<h3 style="margin-top:14px">Facturas con alerta (precio, DIAN, RUES, parecidas o avance)</h3><ul>${d.precios_por_avalar.map((x) => `<li><button type="button" class="btn-sec btn-pq" data-ver="${esc(x.contrato_id)}" data-ir="precios">${esc(x.contrato_id)} · ${esc(x.revision_id)}</button> ${esc(x.razon_social || "")} · ${chipVeredicto(x.semaforo)} sobrecosto estimado ${esc(pesos(x.sobrecosto_estimado))}</li>`).join("")}</ul>`
      : "");
  $("panel-avalar").hidden = false;
  const fracs = d.por_avalar_fraccionamiento || [];
  $("n-avalar").textContent = `· ${plural(d.por_avalar.length, "postulación", "postulaciones")} · ${plural(fracs.length, "posible fraccionamiento", "posibles fraccionamientos")}`;
  $("avalar").innerHTML =
    (fracs.length ? `<h3>Posibles fraccionamientos</h3>${fracs.map(htmlAvalarFrac).join("")}<h3>Postulaciones con alertas</h3>` : "") +
    (d.por_avalar.map(htmlAvalar).join("") || '<p class="muted">Ninguna postulación espera aval.</p>');
  aplicarPermisos($("avalar"));
  $("panel-adjudicar").hidden = false;
  $("n-adjudicar").textContent = `· ${plural(d.por_adjudicar.length, "proceso", "procesos")}`;
  $("adjudicar").innerHTML = d.por_adjudicar.map(htmlAdjudicar).join("") || '<p class="muted">Ningún proceso con postulaciones pendientes.</p>';
  aplicarPermisos($("adjudicar"));
  // Sin empresa adjudicable (aval pendiente o negado) no se adjudica, aunque el grupo tenga el permiso.
  $("adjudicar").querySelectorAll("form[data-sin-elegible] button").forEach((b) => (b.disabled = true));
  pintarIntegridad(d.integridad);
  pintarConciliacion(d.conciliacion);
}

const GRUPO_NOMBRE = { PROVEEDOR: "Empresa", GOBIERNO: "Gobierno territorial", NACION: "Nación" };
// En el orden del flujo: postulación, contrato, facturas y pagos
const REGLAS_LIBRO = [
  ["PROCESO_DUPLICADO", "Un proceso que SECOP II publicó más de una vez se reserva, se contrata y recibe a cada empresa una sola vez."],
  ["CAPACIDAD_RESIDUAL", "Una empresa no toma más de lo que su capacidad financiera permite: lo que aún le deben pagar de sus contratos abiertos cuenta."],
  ["FRACCIONAMIENTO", "Una compra no se parte para quedar bajo un umbral: si la misma entidad le da a la misma empresa contratos de lo mismo en 30 días y juntos pasan la mínima cuantía, la menor cuantía o el RUP, se adjudica solo con el aval del auditor, y lo adjudica otra persona."],
  ["ARCHIVO_REPETIDO", "Un mismo soporte o factura (su huella SHA-256) no respalda dos contratos."],
  ["RECIBIDO_POR_QUIEN_ASIGNA", "Quien adjudicó un contrato no firma su constancia de recibido: la firma otra persona de la entidad."],
  ["SOPORTE_RECIBIDO_REPETIDO", "Cada constancia de recibido lleva su propia acta o sus propias fotos."],
  ["RECIBIDO_SOBRE_CONTRATO", "Lo recibido en un contrato no pasa su valor."],
  ["FACTURA_REPETIDA", "Una factura, por su CUFE o su número, se presenta una sola vez."],
  ["FACTURA_SOBRE_CONTRATO", "Lo facturado en un contrato no pasa su valor."],
  ["PAGO_SIN_RECIBIDO", "No se paga lo que la entidad no ha recibido: se paga lo menor entre lo aprobado y lo recibido."],
  ["PAGO_SOBRE_FACTURA", "Con una factura no se paga más de lo que ella vale."],
];
function pintarIntegridad(ig) {
  const panel = $("panel-integridad");
  if (!panel || !ig) return;
  panel.hidden = false;
  $("n-integridad").textContent = `· ${plural(ig.duplicados.length, "proceso publicado más de una vez", "procesos publicados más de una vez")} · ${plural(ig.bloqueos_total, "intento bloqueado", "intentos bloqueados")}`;
  const kpis = `<div class="ej-kpis">
    ${tile("Procesos publicados más de una vez", NUM(0).format(ig.duplicados.length), `${plural(ig.procesos_repetidos, "publicación", "publicaciones")} en SECOP II: se contratan una vez`)}
    ${tile("Intentos bloqueados", NUM(0).format(ig.bloqueos_total), "cada uno queda como evento encadenado en el libro")}
  </div>
  <ul class="ej-reglas" aria-label="Reglas del libro">${REGLAS_LIBRO.map(
    ([k, texto]) =>
      `<li><b>${esc(ig.reglas[k] || k)}</b><span class="muted">${esc(texto)}</span><span class="ej-reglas-n${ig.por_regla[k] ? " hay" : ""}">${NUM(0).format(ig.por_regla[k] || 0)} <span class="muted">${(ig.por_regla[k] || 0) === 1 ? "bloqueado" : "bloqueados"}</span></span></li>`,
  ).join("")}</ul>`;
  const dup = ig.duplicados
    .map((g) => {
      const p0 = g.proyectos[0];
      const lista = g.proyectos
        .map(
          (x) =>
            `<li><b>${esc(x.referencia || x.proyecto_id)}</b> <span class="muted">${esc(x.proyecto_id)} · ${esc(x.estado || "")}${x.fecha_publicacion ? ` · ${esc(fechaCorta(x.fecha_publicacion))}` : ""}${x.postulantes ? ` · ${plural(x.postulantes, "postulada", "postuladas")}` : ""}</span>${x.contrato_id ? ` <button type="button" class="btn-sec btn-pq" data-ver="${esc(x.contrato_id)}">${esc(x.contrato_id)}</button>` : ""}</li>`,
        )
        .join("");
      return `<tr><td><ul class="ej-gemelos">${lista}</ul></td><td>${esc(p0.entidad || "")}<br><span class="muted">${esc(corto(p0.descripcion, 110))}</span></td>
        <td class="n">${p0.precio_base ? esc(plata(p0.precio_base)) : "—"}</td><td class="ej-hash">${esc(g.huella.slice(0, 12))}…</td></tr>`;
    })
    .join("");
  const bloqueos = ig.bloqueos
    .map(
      (b) => `<tr><td>${esc(fecha(b.creado))}</td><td>${chip([b.nombre, "s-HARD_BLOCK"])}</td><td>${esc(b.motivo)}</td>
      <td>${b.contrato_id ? `<button type="button" class="btn-sec btn-pq" data-ver="${esc(b.contrato_id)}" data-ir="historial">${esc(b.contrato_id)}</button>` : esc(b.proyecto_id || "—")}</td>
      <td>${b.grupo_actor ? esc(GRUPO_NOMBRE[b.grupo_actor] || b.grupo_actor) : b.nit ? `Empresa<br><span class="muted">${esc(b.empresa || `NIT ${b.nit}`)}</span>` : "—"}</td><td class="n">#${esc(b.seq)}<br><span class="ej-hash">${esc(String(b.hash || "").slice(0, 10))}…</span></td></tr>`,
    )
    .join("");
  $("integridad").innerHTML = `${kpis}
    <details class="ej-mas" ${ig.duplicados.length && ig.duplicados.length <= 5 ? "open" : ""}><summary><b>Procesos publicados más de una vez en SECOP II</b> <span class="muted">· ${ig.duplicados.length}</span></summary>
      <p class="muted">Misma entidad y la misma referencia escrita distinto («CD-2315-2026» y «CD-2315-2026.»), con el mismo objeto o precio. El libro los trata como un solo proceso: el cupo se reserva una vez, se contrata una vez y una empresa se postula una vez. La huella es el SHA-256 de entidad y referencia.</p>
      <div class="tabla-wrap"><table><thead><tr><th>Publicaciones</th><th>Entidad y objeto</th><th class="n">Precio base</th><th>Huella</th></tr></thead>
      <tbody>${dup || '<tr><td colspan="4" class="muted">Ningún proceso repetido.</td></tr>'}</tbody></table></div>
    </details>
    <h3>Intentos bloqueados</h3>
    <p class="muted">Cada intento que una regla bloqueó queda como evento encadenado en el registro, una vez por persona, regla y objeto. No se muestran correos.</p>
    <div class="tabla-wrap"><table><thead><tr><th>Fecha</th><th>Regla</th><th>Qué pasó</th><th>Contrato o proceso</th><th>Quién</th><th class="n">Evento</th></tr></thead>
    <tbody>${bloqueos || '<tr><td colspan="6" class="muted">Ningún intento bloqueado.</td></tr>'}</tbody></table></div>
    <h3>Verificar una factura</h3>
    ${htmlVerificador()}`;
}

/* ── Conciliación: cuadre por rubro, por contrato y por factura ─────── */
const NIVEL_CONC = { BLOQUEO: ["Bloquea", "s-HARD_BLOCK"], ALERTA: ["No cuadra", "s-SOFT_ALERT_AUDIT"], INFO: ["Pendiente", "s-PENDIENTE"] };
const ESTADO_VERIF = { OK: ["Cumple", "s-PASS"], ALERTA: ["Alerta", "s-SOFT_ALERT_AUDIT"], BLOQUEO: ["Bloquea", "s-HARD_BLOCK"], INFO: ["Sin consulta", "s-PENDIENTE"] };
const DIAN_CHIP = { VALIDADA_DIAN: ["Validada", "s-PASS"], RECHAZADA_DIAN: ["Rechazada", "s-HARD_BLOCK"] };
function pintarConciliacion(cn) {
  const panel = $("panel-conciliacion");
  if (!panel || !cn) return;
  panel.hidden = false;
  const R = cn.resumen;
  const T = R.totales;
  $("n-conciliacion").textContent = `· ${NUM(0).format(R.cuadran)} de ${plural(R.contratos, "contrato", "contratos")} ${R.cuadran === 1 ? "cuadra" : "cuadran"} · ${plural(R.alertas, "diferencia", "diferencias")}`;
  const kpis = `<div class="ej-kpis">
    ${tile("Contratos que cuadran", `${NUM(0).format(R.cuadran)} de ${NUM(0).format(R.contratos)}`, "contratado, facturado, recibido y pagado")}
    ${tile("Diferencias", NUM(0).format(R.alertas), "lo que no cuadra o pide revisión")}
    ${tile("Pendientes del flujo", NUM(0).format(R.pendientes), "facturado sin recibir, facturas con el auditor")}
    ${tile("Pagado", plata(T.pagado), `de ${plata(T.facturado)} facturado y ${plata(T.recibido)} recibido`)}
  </div>`;
  const rubros = cn.rubros
    .map(
      (r) => `<tr><td>${esc(r.nombre)}</td><td class="n">${esc(plata(r.tope))}</td><td class="n">${esc(plata(r.asignado))}</td>
      <td class="n">${esc(plata(r.contratado))}</td><td class="n">${esc(plata(r.facturado))}</td><td class="n">${esc(plata(r.recibido))}</td>
      <td class="n">${esc(plata(r.pagado))}</td><td>${r.cuadra ? chip(["Cuadra", "s-PASS"]) : chip(["No cuadra", "s-SOFT_ALERT_AUDIT"])}</td></tr>`,
    )
    .join("");
  const difs = cn.diferencias
    .slice(0, 150)
    .map(
      (x) => `<tr><td>${chip(NIVEL_CONC[x.nivel] || NIVEL_CONC.INFO)}</td><td><b>${esc(x.nombre)}</b><br><span class="muted">${esc(x.texto)}</span></td>
      <td>${x.contrato_id ? `<button type="button" class="btn-sec btn-pq" data-ver="${esc(x.contrato_id)}" data-ir="${x.revision_id ? "precios" : "finanzas"}">${esc(x.contrato_id)}</button>` : esc(x.rubro_id || "—")}</td>
      <td class="n">${x.monto != null ? esc(pesos(x.monto)) : "—"}</td></tr>`,
    )
    .join("");
  const facturas = cn.facturas
    .map((f) => {
      const parecida = f.parecidas.length
        ? `${esc(f.parecidas[0].revision_id)} <span class="muted">(${esc(f.parecidas[0].contrato_id)}) · ${esc(f.parecidas[0].senales.join(" y "))}</span>`
        : '<span class="muted">Ninguna</span>';
      return `<tr><td><b>${esc(f.numero || "sin número")}</b><br><span class="muted">${esc(f.revision_id)}${f.fecha ? ` · ${esc(fechaCorta(f.fecha))}` : ""}</span></td>
        <td><button type="button" class="btn-sec btn-pq" data-ver="${esc(f.contrato_id)}" data-ir="precios">${esc(f.contrato_id)}</button></td>
        <td class="n">${esc(pesos(f.valor))}</td><td>${chip(DIAN_CHIP[f.dian] || ["Sin validar", "s-SOFT_ALERT_AUDIT"])}</td>
        <td>${f.rues ? chip(ESTADO_VERIF[f.rues] || ESTADO_VERIF.INFO) : '<span class="muted">Antes del cruce</span>'}</td><td>${parecida}</td>
        <td>${chipSemaforo(f.semaforo)}${f.aval ? `<br><span class="muted">${f.aval === "APROBADA" ? "avalada" : "rechazada"}</span>` : ""}</td>
        <td class="n">${esc(pesos(f.pagado))}</td></tr>`;
    })
    .join("");
  $("conciliacion").innerHTML = `${kpis}
    <h3>Por rubro</h3>
    <p class="muted">Lo facturado no pasa lo asignado, ni lo asignado el tope del rubro.</p>
    <div class="tabla-wrap"><table><thead><tr><th>Rubro</th><th class="n">Tope</th><th class="n">Asignado</th><th class="n">Contratado</th><th class="n">Facturado</th><th class="n">Recibido</th><th class="n">Pagado</th><th>Cuadre</th></tr></thead>
    <tbody>${rubros || '<tr><td colspan="8" class="muted">Ningún rubro con cupo.</td></tr>'}</tbody></table></div>
    <h3>Diferencias</h3>
    <p class="muted">Por contrato: el cupo reservado y su valor; lo pagado frente a lo facturado, al avance aprobado y a lo recibido; y las facturas parecidas a otra o con un emisor que no cuadra con RUES. «Pendiente» es el flujo normal: se factura antes de recibir.</p>
    <div class="tabla-wrap"><table><thead><tr><th>Nivel</th><th>Qué no cuadra</th><th>Contrato o rubro</th><th class="n">Monto</th></tr></thead>
    <tbody>${difs || '<tr><td colspan="4" class="muted">Todo cuadra.</td></tr>'}</tbody></table></div>
    <details class="ej-mas"${cn.facturas.length && cn.facturas.length <= 8 ? " open" : ""}><summary><b>Facturas cruzadas</b> <span class="muted">· ${cn.facturas.length}</span></summary>
      <p class="muted">Cada factura frente a la DIAN (simulada, por CUFE), a RUES consultado por Croma (matrícula activa y la razón social del emisor) y a las demás facturas del libro (el mismo número con otro prefijo, los mismos ítems en otro contrato, o la misma fecha con casi el mismo valor).</p>
      <div class="tabla-wrap"><table><thead><tr><th>Factura</th><th>Contrato</th><th class="n">Valor</th><th>DIAN</th><th>RUES (Croma)</th><th>Parecida a</th><th>Estado</th><th class="n">Pagado</th></tr></thead>
      <tbody>${facturas || '<tr><td colspan="8" class="muted">Ninguna factura en el libro.</td></tr>'}</tbody></table></div>
    </details>`;
}

function htmlAvalarFrac(x) {
  const p = x.proyecto;
  const f = x.fraccionamiento;
  const lista = f.contratos
    .map(
      (c) =>
        `<li><button type="button" class="btn-sec btn-pq" data-ver="${esc(c.contrato_id)}">${esc(c.contrato_id)}</button> ${esc(c.referencia || "")} · ${esc(plata(c.valor))} · ${esc(corto(c.descripcion || "", 80))}${c.adjudicado ? ` <span class="muted">· ${esc(fechaCorta(c.adjudicado))}</span>` : ""}</li>`,
    )
    .join("");
  return `<form class="ej-form ej-aval" data-accion="aval-fraccionamiento" data-p="${esc(p.proyecto_id)}" data-nit="${esc(x.nit)}">
    <div class="ej-ancho"><b>${esc(x.razon_social)}</b> <span class="muted">NIT ${esc(x.nit)}</span> → <b>${esc(p.referencia || p.proyecto_id)}</b> · ${esc(corto(p.descripcion, 90))}
      <br><span class="muted">${[p.entidad, p.municipio_nombre, p.precio_base ? plata(p.precio_base) : "sin precio"].filter(Boolean).map(esc).join(" · ")}</span>
      <p class="aviso pend">${esc(textoFrac(f))}</p>
      <ul class="ej-gemelos" aria-label="Contratos de lo mismo">${lista}</ul></div>
    <label class="ej-ancho">Observación del auditor: por qué son compras distintas, o por qué no<textarea name="observacion" rows="2" minlength="15" maxlength="500" required></textarea></label>
    <div class="ej-botones ej-ancho">
      <button class="btn btn-pq" name="decision" value="APROBADA" data-permiso="avalar_fraccionamiento">Avalar: son compras distintas</button>
      <button class="btn-sec btn-pq" name="decision" value="RECHAZADA" data-permiso="avalar_fraccionamiento">No avalar</button>
    </div>
  </form>`;
}

function htmlAvalar(x) {
  const p = x.proyecto;
  const hallazgos = x.hallazgos.map((h) => `<span class="chip s-SOFT_ALERT_AUDIT">${esc(nombreHallazgo(h))}</span>`).join(" ");
  return `<form class="ej-form ej-aval" data-accion="aval" data-p="${esc(p.proyecto_id)}" data-nit="${esc(x.nit)}">
    <div class="ej-ancho"><b>${esc(x.razon_social)}</b> <span class="muted">NIT ${esc(x.nit)} · puntaje ${x.puntaje}</span> → <b>${esc(p.referencia || p.proyecto_id)}</b> · ${esc(corto(p.descripcion, 90))}
      <br><span class="muted">${[p.entidad, p.municipio_nombre, p.precio_base ? plata(p.precio_base) : "sin precio"].filter(Boolean).map(esc).join(" · ")}</span>
      <br>Alertas de la debida diligencia: ${hallazgos || '<span class="muted">sin detalle</span>'} <a class="btn-sec btn-pq" href="/macheo?m=nacion&nit=${encodeURIComponent(x.nit)}">Ver debida diligencia</a></div>
    <label class="ej-ancho">Observación del auditor: qué revisó y por qué decide así<textarea name="observacion" rows="2" minlength="15" maxlength="500" required></textarea></label>
    <div class="ej-botones ej-ancho">
      <button class="btn btn-pq" name="decision" value="APROBADA" data-permiso="avalar_postulacion">Avalar</button>
      <button class="btn-sec btn-pq" name="decision" value="RECHAZADA" data-permiso="avalar_postulacion">No avalar</button>
    </div>
  </form>`;
}

function htmlAdjudicar(x, n) {
  const p = x.proyecto;
  const mejor = x.postulantes[0];
  const gemelos = x.gemelos || [];
  const contratado = gemelos.find((g) => g.contrato_id);
  const elegible = contratado ? -1 : x.postulantes.findIndex(adjudicable);
  const hoy = new Date(Date.now() - 5 * 3600e3).toISOString().slice(0, 10);
  const filas = x.postulantes
    .map((y, i) => {
      const f = y.financiero;
      const fin = !f ? "sin evaluar" : f.apto ? `hasta ${plata(f.capacidad)}` : "no apta";
      const ok = adjudicable(y);
      const fr = y.fraccionamiento || { estado: "NO_REQUIERE" };
      const nota =
        (y.aval.observacion ? `<br><span class="muted">${esc(corto(y.aval.observacion, 80))}</span>` : "") +
        (fr.estado !== "NO_REQUIERE" ? `<br>${chip(FRAC[fr.estado])}` : "");
      return `<tr><td><input type="radio" name="nit" value="${esc(y.nit)}" ${i === elegible ? "checked" : ""} ${ok ? "" : "disabled"} aria-label="Elegir ${esc(y.razon_social)}"></td>
        <td>${esc(y.razon_social)}<br><span class="muted">NIT ${esc(y.nit)}</span></td><td class="n">${y.puntaje}</td>
        <td>${chipSemaforo(y.semaforo || "PENDIENTE")}</td><td>${chip(AVAL[y.aval.estado])}${nota}</td><td>${esc(fin)}</td></tr>`;
    })
    .join("");
  const hitos = DATOS.hitos_por_defecto
    .map((h) => `<input name="hnombre" value="${esc(h.nombre)}" aria-label="Nombre del hito"><input name="hpeso" type="number" min="1" max="100" value="${h.peso}" aria-label="Peso del hito (%)">`)
    .join("");
  return `<details class="ej-adj" data-p="${esc(p.proyecto_id)}">
    <summary><span><b>${esc(p.referencia || p.proyecto_id)}</b> · ${esc(corto(p.descripcion, 110))}<br><span class="muted">${esc(p.entidad || "")} · ${esc(p.municipio_nombre || "")} · rubro ${esc(p.rubro_id || "sin rubro")}</span></span>
      <span class="muted" style="white-space:nowrap">${p.precio_base ? esc(plata(p.precio_base)) : "sin precio"} · ${plural(x.postulantes.length, "postulada", "postuladas")} · mejor ${mejor.puntaje}</span></summary>
    ${!p.rubro_id ? '<p class="aviso pend">Este proceso no tiene rubro: reclasifíquelo en Procesos y actividad antes de adjudicar (el contrato reserva el cupo del rubro).</p>' : ""}
    ${gemelos.length ? `<p class="aviso pend">SECOP II publicó este mismo proceso más de una vez: ${gemelos.map((g) => `«${esc(g.referencia || g.proyecto_id)}»${g.contrato_id ? ` (ya contratado en ${esc(g.contrato_id)})` : ""}`).join(", ")}. ${contratado ? "No se puede contratar dos veces." : "Se contrata una sola vez."}</p>` : ""}
    <form class="ej-form" data-accion="adjudicar" data-p="${esc(p.proyecto_id)}" ${elegible < 0 ? "data-sin-elegible" : ""}>
      <div class="ej-ancho tabla-wrap"><table><thead><tr><th></th><th>Empresa</th><th class="n">Puntaje</th><th>Debida diligencia</th><th>Aval del auditor</th><th>Capacidad financiera</th></tr></thead><tbody>${filas}</tbody></table></div>
      <label>Valor del contrato (pesos)<input name="valor" type="number" min="1" step="1" value="${p.precio_base || ""}" required></label>
      <label>Plazo (días)<input name="plazo" type="number" min="1" max="1095" value="${DATOS.plazo_por_defecto}" required></label>
      <label>Fecha de inicio<input name="inicio" type="date" value="${hoy}" required></label>
      <fieldset class="ej-ancho"><legend>Hitos (nombre y peso en %; deben sumar 100; vencen repartidos en el plazo)</legend><div class="ej-hitos-edit">${hitos}</div></fieldset>
      ${x.postulantes
        .filter((y) => y.fraccionamiento && y.fraccionamiento.estado !== "NO_REQUIERE")
        .map((y) => `<p class="aviso pend ej-ancho">${esc(y.razon_social)}: ${esc(textoFrac(y.fraccionamiento))} ${esc({ PENDIENTE: "Espera el aval del auditor (Nación).", APROBADA: "El auditor lo avaló: lo adjudica otra persona.", RECHAZADA: "El auditor no lo avaló." }[y.fraccionamiento.estado])}</p>`)
        .join("")}
      ${elegible < 0 && !contratado ? '<p class="aviso pend ej-ancho">Ninguna empresa postulada se puede adjudicar todavía: las que tienen alertas o parten una compra esperan el aval del auditor (Nación) o no lo obtuvieron.</p>' : ""}
      <div class="ej-botones ej-ancho"><button class="btn btn-pq" data-permiso="adjudicar">Adjudicar y reservar el cupo</button><span class="muted">Proceso ${n + 1}</span></div>
    </form>
  </details>`;
}

/* ── Detalle de un contrato: un módulo con pestañas ──────────────────── */
const PESTANAS = [
  ["resumen", "Resumen"],
  ["cronograma", "Cronograma"],
  ["estado", "Estado"],
  ["finanzas", "Finanzas"],
  ["recibido", "Recibido"],
  ["facturas", "Facturas"],
  ["documentos", "Documentos"],
  ["historial", "Historial"],
];
const DESTINO = { hitos: "cronograma", cierre: "resumen", precios: "facturas" };
let PESTANA = "resumen";
const hoyISO = () => new Date(Date.now() - 5 * 3600e3).toISOString().slice(0, 10);
const fechaCorta = (iso) => {
  const [a, m, d] = String(iso || "").slice(0, 10).split("-");
  return a ? `${Number(d)} ${MESES[Number(m) - 1]} ${a}` : "";
};

async function abrir(id, desplazar = true, ir = null) {
  try {
    const d = await api("GET", `/api/ejecucion/contrato/${encodeURIComponent(id)}`);
    if (ir) PESTANA = DESTINO[ir] || ir;
    else if (ACTUAL && ACTUAL.contrato_id !== id) PESTANA = "resumen";
    mostrarDetalle(d, desplazar);
  } catch (e) {
    aviso(textoError(e), "err");
  }
}

function mostrarDetalle(d, desplazar = true) {
  ACTUAL = d;
  if (!PESTANAS.some(([k]) => k === PESTANA)) PESTANA = "resumen";
  document.querySelectorAll("tr[data-c]").forEach((tr) => tr.classList.toggle("ej-activo", tr.dataset.c === d.contrato_id));
  const caja = $("detalle");
  caja.hidden = false;
  caja.innerHTML = htmlDetalle(d);
  aplicarPermisos(caja);
  // aplicarPermisos habilita lo que el grupo puede hacer; lo que hoy no aplica (nada por pagar o por recibir) sigue apagado
  caja.querySelectorAll("[data-apagado]").forEach((b) => (b.disabled = true));
  activarPestana(PESTANA);
  if (desplazar) caja.scrollIntoView({ behavior: "smooth", block: "start" });
}

function activarPestana(clave, foco = false) {
  PESTANA = clave;
  const caja = $("detalle");
  caja.querySelectorAll('[role="tab"]').forEach((t) => {
    const si = t.dataset.pestana === clave;
    t.setAttribute("aria-selected", String(si));
    t.tabIndex = si ? 0 : -1;
    if (si && foco) t.focus();
  });
  caja.querySelectorAll('[role="tabpanel"]').forEach((p) => (p.hidden = p.dataset.pestana !== clave));
  if (ACTUAL) history.replaceState(null, "", `#${ACTUAL.contrato_id}/${clave}`);
  if (clave === "resumen" && ACTUAL) dibujarCurva(caja.querySelector(".ej-curva"), ACTUAL);
}

function enlaceDoc(d, hash) {
  const doc = d.documentos.find((x) => x.hash === hash);
  const nombre = doc ? doc.nombre || doc.tipo_nombre : hash.slice(0, 12);
  return `<a href="/api/ejecucion/documento/${esc(hash)}">${esc(nombre)}</a>`;
}

const IR_DOCUMENTOS = '<button type="button" class="btn-sec btn-pq" data-pestana-ir="documentos">Ir a Documentos</button>';

function checksDocs(d, prefer, filtro = () => true, opcional = false) {
  const docs = d.documentos.filter(filtro);
  if (!docs.length)
    return opcional
      ? '<p class="muted">Aún no hay documentos cargados en el contrato (son opcionales aquí).</p>'
      : `<p class="muted">Primero cargue el soporte en la pestaña Documentos. ${IR_DOCUMENTOS}</p>`;
  return docs
    .map(
      (x) => `<label class="ej-check"><input type="checkbox" name="doc" value="${esc(x.hash)}" ${prefer(x) ? "checked" : ""}> ${esc(x.tipo_nombre)} · ${esc(x.nombre || x.hash.slice(0, 12))} <span class="muted">${esc(dia(x.creado))}</span></label>`,
    )
    .join("");
}

function htmlDetalle(d) {
  const p = d.proyecto;
  const i = d.pmo;
  const vivo = abierto(d);
  const lugar = [p.municipio_nombre, p.departamento].filter(Boolean).join(", ");
  const url = urlSegura(p.url);
  const ue = i.ultimo_estado;
  const cuenta = {
    cronograma: d.hitos.filter((h) => h.en_revision).length,
    estado: d.estados.length,
    finanzas: d.gastos.length + d.pagos.length,
    recibido: d.recibidos.length,
    facturas: d.revisiones_precio.length,
    documentos: d.documentos.length,
  };
  const tabs = PESTANAS.map(
    ([k, n]) =>
      `<button type="button" role="tab" id="tab-${k}" data-pestana="${k}" aria-controls="pn-${k}" aria-selected="false" tabindex="-1">${esc(n)}${cuenta[k] ? ` <span class="ej-n">${cuenta[k]}</span>` : ""}</button>`,
  ).join("");
  const panel = (k, html) => `<div role="tabpanel" id="pn-${k}" data-pestana="${k}" aria-labelledby="tab-${k}" hidden>${html}</div>`;
  return `
  <section class="panel ej-cabeza" data-seccion="cabeza">
    <div class="ej-cab">
      <div>
        <h2>Contrato ${esc(d.contrato_id)} · ${esc(d.razon_social || d.nit)}</h2>
        <p class="muted">${esc(p.referencia || p.proyecto_id)} · ${esc(p.entidad || "")}${lugar ? " · " + esc(lugar) : ""}${url ? ` · <a href="${esc(url)}" target="_blank" rel="noopener">Ver en SECOP II</a>` : ""}</p>
        <p class="ej-desc">${esc(p.descripcion || "")}</p>
      </div>
      <div class="ej-chips">
        ${chip(ESTADO_CONTRATO[d.estado])}
        <span class="ej-par"><span>Según lo aprobado</span>${chip(SEMAFORO_PMO[i.semaforo])}</span>
        ${ue ? `<span class="ej-par"><span>Según la empresa</span>${chip(SEMAFORO_PMO[ue.semaforo])}</span>` : ""}
      </div>
    </div>
    <div class="ej-tabs" role="tablist" aria-label="Secciones del contrato ${esc(d.contrato_id)}">${tabs}</div>
  </section>
  ${panel("resumen", htmlResumen(d, vivo))}
  ${panel("cronograma", htmlCronograma(d, vivo))}
  ${panel("estado", htmlEstado(d, vivo))}
  ${panel("finanzas", htmlFinanzas(d, vivo))}
  ${panel("recibido", htmlRecibido(d, vivo))}
  ${panel("facturas", htmlFacturas(d, vivo))}
  ${panel("documentos", htmlDocumentos(d, vivo))}
  ${panel("historial", htmlHistorial(d))}`;
}

function htmlResumen(d, vivo) {
  const i = d.pmo;
  return `
  <section class="panel ej-det" data-seccion="resumen">
    ${i.alertas.length ? `<ul class="ej-alertas">${i.alertas.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>` : '<p class="muted">Sin alertas.</p>'}
    ${d.aval ? `<p class="muted">Adjudicado con aval: ${esc(d.aval)}</p>` : ""}
    <div class="ej-kpis">
      ${tile("Valor del contrato", plata(d.valor), pesos(d.valor))}
      ${tile("Avance aprobado", porc(i.pct_fisico), `${plata(i.ganado)} · con lo que está en revisión ${porc(i.pct_reportado)}`)}
      ${tile(`Planeado al ${fechaCorta(i.corte)}`, porc(i.pct_planeado), i.spi === null ? "aún no empieza" : `SPI ${NUM(2).format(i.spi)} (al día desde ${NUM(2).format(i.reglas.spi_al_dia)})`)}
      ${tile("Pagado", porc(i.pct_financiero), `${plata(i.pagado)} · ${plata(i.saldo_por_pagar)} aprobado y recibido sin pagar`)}
      ${tile("Gastado según la empresa", porc(i.pct_gastado), `${plata(i.gastado)} en ${plural(d.gastos.length, "gasto", "gastos")} con soporte`)}
      ${tile("Plazo", `${i.dias_transcurridos} de ${plural(i.dias_plazo, "día", "días")}`, `${fechaCorta(d.fecha_inicio)} a ${fechaCorta(d.fecha_fin)}${i.atraso_dias ? ` · ${plural(i.atraso_dias, "día de atraso", "días de atraso")}` : ""}`)}
    </div>
  </section>
  <section class="panel" data-seccion="curva">
    <h2>Curva S: planeado, aprobado y pagado</h2>
    <p class="muted">Porcentaje del valor del contrato. Lo planeado sale de las fechas y pesos de los hitos; lo aprobado, de la auditoría; lo pagado, de los pagos registrados. Pase el cursor o use las flechas para ver cada fecha.</p>
    <div class="ej-leyenda"><span><i class="l punteada" style="border-color:var(--o-ink-3)"></i>Planeado</span><span><i class="l" style="border-color:var(--serie-1)"></i>Avance aprobado</span><span><i class="l" style="border-color:var(--serie-2)"></i>Pagado</span></div>
    <div class="ej-curva"></div>
    <details><summary class="muted">Ver los datos de la curva</summary>${tablaCurva(d)}</details>
  </section>
  ${htmlCierre(d, vivo)}`;
}

/* ── Gantt (HTML/CSS): una fila por hito o por contrato, un solo eje de tiempo ── */
const TIPS = new Map();
const SITUACION_HITO = {
  COMPLETO: "Completo",
  VENCIDO: "Vencido",
  EN_CURSO: "En curso",
  PENDIENTE: "Pendiente",
  CERRADO: "Finalizado",
};
const diasEntre = (a, b) => Math.round((msDia(b) - msDia(a)) / 864e5);

function filasHitos(d) {
  return d.gantt.hitos.map((h) => ({
    etiqueta: h.nombre,
    sub: h.situacion === "VENCIDO" ? `▲ ${plural(h.atraso_dias, "día de atraso", "días de atraso")} · ${h.peso} %` : `${SITUACION_HITO[h.situacion]} · ${h.peso} % del valor`,
    inicio: h.inicio,
    fin: h.fin,
    pct: h.pct_aprobado,
    revision: h.en_revision,
    situacion: h.situacion,
    corte: d.gantt.corte,
    detalle: [
      `${fechaCorta(h.inicio)} → ${fechaCorta(h.fin)} (${plural(diasEntre(h.inicio, h.fin), "día", "días")})`,
      `Peso ${h.peso} % · ${plata((d.valor * h.peso) / 100)}`,
      `Aprobado ${h.pct_aprobado} %${h.en_revision ? ` · en revisión ${h.en_revision} %` : ""}`,
      h.cumplido ? `Cumplido el ${fechaCorta(h.cumplido)}${h.dias_tarde ? `, ${plural(h.dias_tarde, "día tarde", "días tarde")}` : ", a tiempo"}` : null,
      h.atraso_dias ? `${plural(h.atraso_dias, "día de atraso", "días de atraso")} a hoy` : null,
    ].filter(Boolean),
  }));
}

function filasCartera(lista) {
  return lista.map((c) => {
    const i = c.pmo;
    const vivo = abierto(c);
    const vencido = vivo && i.corte > c.fecha_fin && i.pct_fisico < 100;
    const situacion = !vivo ? "CERRADO" : vencido ? "VENCIDO" : "EN_CURSO";
    return {
      id: c.contrato_id,
      etiqueta: `${c.contrato_id} · ${EMPRESA ? c.proyecto.entidad || c.proyecto.referencia || "" : c.razon_social || c.nit}`,
      sub: `${SEMAFORO_PMO[i.semaforo][0]} · ${porc(i.pct_fisico)} aprobado${vivo ? ` de ${porc(i.pct_planeado)} planeado` : ""}`,
      inicio: c.fecha_inicio,
      fin: c.fecha_fin,
      pct: i.pct_fisico,
      plan: vivo ? i.pct_planeado : null,
      situacion,
      corte: i.corte,
      detalle: [
        c.proyecto.referencia || c.proyecto.proyecto_id,
        `${fechaCorta(c.fecha_inicio)} → ${fechaCorta(c.fecha_fin)}`,
        `Aprobado ${porc(i.pct_fisico)} · planeado ${porc(i.pct_planeado)} · pagado ${porc(i.pct_financiero)}`,
        `${plata(c.valor)} · ${SEMAFORO_PMO[i.semaforo][0]}`,
        vencido ? `Vencido hace ${plural(diasEntre(c.fecha_fin, i.corte), "día", "días")}` : i.atraso_dias ? plural(i.atraso_dias, "día de atraso", "días de atraso") : null,
      ].filter(Boolean),
    };
  });
}

function leyendaGantt(cartera) {
  return `<div class="ej-leyenda">
    <span><i style="background:var(--serie-1)"></i>Avance aprobado</span>
    <span><i style="background:var(--o-line-2)"></i>Por ejecutar</span>
    ${cartera ? '<span><i class="g-l-plan"></i>Planeado a hoy</span>' : '<span><i class="g-l-rev"></i>En revisión</span>'}
    <span><i class="g-l-atraso"></i>Atraso</span>
    <span><i class="l punteada" style="border-color:var(--o-ink-2)"></i>Hoy</span>
  </div>`;
}

function htmlGantt(clave, filas, corte) {
  TIPS.set(clave, filas);
  if (!filas.length) return '<p class="muted">Sin contratos todavía.</p>';
  const t0 = Math.min(...filas.map((f) => msDia(f.inicio)));
  const t1 = Math.max(msDia(corte), ...filas.map((f) => Math.max(msDia(f.fin), f.situacion === "VENCIDO" ? msDia(f.corte) : 0)));
  const span = t1 - t0 || 864e5;
  const x = (iso) => ((msDia(iso) - t0) * 100) / span;
  const marcas = [];
  const m = new Date(t0);
  m.setUTCDate(1);
  m.setUTCMonth(m.getUTCMonth() + 1);
  while (m.getTime() <= t1) {
    marcas.push(m.getTime());
    m.setUTCMonth(m.getUTCMonth() + 1);
  }
  const paso = Math.ceil(marcas.length / 7) || 1;
  const xHoy = x(corte);
  const conHoy = xHoy >= 0 && xHoy <= 100;
  const cabeza =
    marcas
      .filter((_, k) => k % paso === 0)
      .map((t) => {
        const dd = new Date(t);
        const izq = ((t - t0) * 100) / span;
        return `<span style="left:${izq}%">${MESES[dd.getUTCMonth()]} ${dd.getUTCFullYear()}</span>`;
      })
      .join("") + (conHoy ? `<span class="g-hoy-et" style="left:${xHoy}%">Hoy</span>` : "");
  const hoy = conHoy ? `<i class="g-hoy" style="left:${xHoy}%"></i>` : "";
  const filasHtml = filas
    .map((f, k) => {
      const izq = x(f.inicio);
      const ancho = Math.max(0.8, x(f.fin) - izq);
      const revision = f.revision ? `<span class="g-rev" style="left:${f.pct}%;width:${Math.max(0, f.revision - f.pct)}%"></span>` : "";
      const plan = f.plan != null ? `<span class="g-plan" style="left:${Math.min(100, f.plan)}%"></span>` : "";
      const atraso = f.situacion === "VENCIDO" ? `<span class="g-atraso" style="left:${x(f.fin)}%;width:${Math.max(0.5, x(f.corte) - x(f.fin))}%"></span>` : "";
      return `<div class="g-fila${f.id ? " g-clic" : ""}"${f.id ? ` data-ver="${esc(f.id)}" data-ir="cronograma"` : ""}>
        <div class="g-etq"><b title="${esc(f.etiqueta)}">${esc(f.etiqueta)}</b><span class="g-sub${f.situacion === "VENCIDO" ? " g-mal" : ""}">${esc(f.sub)}</span></div>
        <div class="g-pista">${atraso}<span class="g-barra g-${f.situacion}" style="left:${izq}%;width:${ancho}%" tabindex="0" role="img" data-g="${clave}" data-k="${k}" aria-label="${esc(f.etiqueta + ": " + f.detalle.join(". "))}"><span class="g-hecho" style="width:${Math.min(100, f.pct)}%"></span>${revision}${plan}</span>${hoy}</div>
      </div>`;
    })
    .join("");
  return `<div class="g-gantt"><div class="g-fila g-cab"><div class="g-etq"></div><div class="g-pista g-meses">${cabeza}</div></div>${filasHtml}</div>`;
}

function mostrarTip(barra) {
  const f = (TIPS.get(barra.dataset.g) || [])[Number(barra.dataset.k)];
  if (!f) return;
  let tip = $("g-tip");
  if (!tip) {
    tip = document.createElement("div");
    tip.id = "g-tip";
    tip.className = "ej-tip g-tip";
    document.body.appendChild(tip);
  }
  tip.textContent = "";
  const cab = document.createElement("div");
  cab.className = "f";
  cab.textContent = f.etiqueta;
  tip.appendChild(cab);
  for (const linea of f.detalle) {
    const r = document.createElement("div");
    r.className = "g-l";
    r.textContent = linea;
    tip.appendChild(r);
  }
  tip.hidden = false;
  const r = barra.getBoundingClientRect();
  const w = tip.offsetWidth;
  tip.style.left = `${Math.max(8, Math.min(innerWidth - w - 8, r.left + r.width / 2 - w / 2))}px`;
  tip.style.top = `${r.bottom + 8 + tip.offsetHeight > innerHeight ? r.top - tip.offsetHeight - 8 : r.bottom + 8}px`;
}
function ocultarTip() {
  const tip = $("g-tip");
  if (tip) tip.hidden = true;
}

function htmlCronograma(d, vivo) {
  return `
  <section class="panel" data-seccion="gantt">
    <h2>Cronograma</h2>
    <p class="muted">Una barra por hito: empieza cuando vence el anterior y termina en su fecha. El relleno es lo aprobado por la auditoría; lo rayado, lo que la empresa reportó y está en revisión; en rojo, el atraso hasta hoy. Pase el cursor o el foco por una barra para ver el detalle; la tabla de abajo tiene los mismos datos.</p>
    ${leyendaGantt(false)}
    ${htmlGantt("contrato", filasHitos(d), d.gantt.corte)}
  </section>
  ${htmlHitos(d, vivo)}`;
}

function htmlEstado(d, vivo) {
  const i = d.pmo;
  let form = "";
  if (vivo && EMPRESA) {
    const opciones = DATOS.orden_semaforos
      .map((k, j) => `<label><input type="radio" name="semaforo" value="${esc(k)}" ${j === 0 ? "checked" : ""}> ${esc(SEMAFORO_PMO[k][0])}</label>`)
      .join("");
    form = `<form class="ej-form" data-accion="estado">
      <fieldset class="ej-ancho"><legend>¿Cómo va el proyecto?</legend><div class="ej-radio">${opciones}</div></fieldset>
      <label>Avance que usted estima (%)<input name="pct_estimado" type="number" min="0" max="100" placeholder="${esc(String(i.pct_reportado))}"></label>
      <label>Fecha de corte<input name="corte" type="date" value="${hoyISO()}" min="${esc(d.fecha_inicio)}" max="${hoyISO()}" required></label>
      <label class="ej-ancho">Resumen: qué pasó en este periodo<textarea name="resumen" rows="3" maxlength="1000" minlength="20" required></textarea></label>
      <label class="ej-ancho">Logros (opcional)<textarea name="logros" rows="2" maxlength="1000"></textarea></label>
      <label class="ej-ancho">Problemas o riesgos (obligatorio si no va al día)<textarea name="problemas" rows="2" maxlength="1000"></textarea></label>
      <fieldset class="ej-ancho"><legend>Soportes (opcional)</legend>${checksDocs(d, () => false, () => true, true)}</fieldset>
      <p class="muted ej-ancho">El reporte queda en la actividad tal como lo escribe: no ponga correos, teléfonos ni números de documento.</p>
      <div class="ej-botones ej-ancho"><button class="btn btn-pq" data-permiso="reportar_estado">Enviar el reporte de estado</button></div>
    </form>`;
  }
  const ultimo = i.ultimo_estado
    ? `Último reporte con corte al ${fechaCorta(i.ultimo_estado.corte)} (hace ${plural(i.dias_sin_estado, "día", "días")}).`
    : "Aún no hay reportes de estado.";
  const lista = d.estados
    .map(
      (e) => `<article class="ej-reporte">
      <header><b>${esc(e.estado_id)}</b><span class="muted">corte ${esc(fechaCorta(e.corte))}</span>${chip(SEMAFORO_PMO[e.semaforo])}${e.pct_estimado != null ? `<span class="muted">estima ${e.pct_estimado} % de avance</span>` : ""}<span class="muted">enviado ${esc(fecha(e.creado))}</span></header>
      <p>${esc(e.resumen)}</p>
      ${e.logros ? `<p><span class="muted">Logros:</span> ${esc(e.logros)}</p>` : ""}
      ${e.problemas ? `<p><span class="muted">Problemas o riesgos:</span> ${esc(e.problemas)}</p>` : ""}
      ${e.documentos && e.documentos.length ? `<p class="muted">Soportes: ${e.documentos.map((x) => enlaceDoc(d, x)).join(", ")}</p>` : ""}
    </article>`,
    )
    .join("");
  return `<section class="panel" data-seccion="estado">
    <h2>Estado del proyecto</h2>
    <p class="muted">${EMPRESA ? "Cuente cómo va el proyecto: lo que pasó, lo que logró y los problemas o riesgos. La entidad lo ve tal cual, al lado del avance aprobado." : "Lo que reporta la empresa sobre su proyecto, al lado del avance aprobado por la auditoría."} ${esc(ultimo)} Se avisa si pasan más de ${i.reglas.dias_sin_estado} días sin reporte.</p>
    ${form}
    <h3 class="ej-h3">Historial de reportes</h3>
    ${lista || '<p class="muted">Sin reportes de estado.</p>'}
  </section>`;
}

function htmlFinanzas(d, vivo) {
  const i = d.pmo;
  const grafico = barrasPesos([
    ["Valor del contrato", d.valor, "var(--o-line-2)", "100 %"],
    ["Gastado según la empresa", i.gastado, "var(--serie-3)", porc(i.pct_gastado)],
    ["Avance aprobado", i.ganado, "var(--serie-1)", porc(i.pct_fisico)],
    ["Pagado", i.pagado, "var(--serie-2)", porc(i.pct_financiero)],
  ]);
  const total = i.gastado || 1;
  const conceptos = Object.entries(i.gasto_por_concepto)
    .sort((a, b) => b[1] - a[1])
    .map(
      ([k, v]) => `<tr><td>${esc(DATOS.conceptos_gasto[k] || k)}</td><td class="n">${esc(pesos(v))}</td><td class="n">${esc(porc(Math.round((v * 1000) / total) / 10))}</td><td class="f-mini"><span style="width:${(v * 100) / total}%"></span></td></tr>`,
    )
    .join("");
  const usados = new Set(d.gastos.flatMap((g) => g.documentos));
  let form = "";
  if (vivo && EMPRESA) {
    const opciones = DATOS.orden_conceptos
      .map((k) => `<option value="${esc(k)}">${esc(DATOS.conceptos_gasto[k])}</option>`)
      .join("");
    const hitos = d.hitos.map((h) => `<option value="${esc(h.hito_id)}">${esc(h.nombre)}</option>`).join("");
    form = `<form class="ej-form" data-accion="gasto">
      <label>Concepto<select name="concepto">${opciones}</select></label>
      <label>Monto (pesos)<input name="monto" type="number" min="1" max="${d.valor}" step="1" required></label>
      <label>Fecha del gasto<input name="fecha" type="date" value="${hoyISO()}" max="${hoyISO()}" required></label>
      <label>Hito (opcional)<select name="hito_id"><option value="">Todo el contrato</option>${hitos}</select></label>
      <label class="ej-ancho">Qué se compró o pagó<input name="descripcion" maxlength="300" minlength="5" required></label>
      <fieldset class="ej-ancho"><legend>Factura o soporte (obligatorio)</legend>${checksDocs(d, (x) => x.tipo_documento === "FACTURA" && !usados.has(x.hash))}</fieldset>
      <div class="ej-botones ej-ancho"><button class="btn btn-pq" data-permiso="reportar_gasto">Reportar el gasto</button><span class="muted">Es lo que su empresa lleva gastado en la obra: no es un cobro. Se paga por el avance aprobado.</span></div>
    </form>`;
  }
  const gastos = d.gastos
    .map((g) => {
      const hito = g.hito_id ? (d.hitos.find((h) => h.hito_id === g.hito_id) || {}).nombre || g.hito_id : "—";
      return `<tr><td>${esc(g.gasto_id)}</td><td>${esc(fechaCorta(g.fecha))}</td><td>${esc(g.concepto_nombre)}</td><td>${esc(g.descripcion || "")}</td><td>${esc(hito)}</td><td class="n">${esc(pesos(g.monto))}</td><td>${g.documentos.map((x) => enlaceDoc(d, x)).join(", ")}</td></tr>`;
    })
    .join("");
  const filas = [
    ["Precio base del proceso en SECOP II", d.proyecto.precio_base ? pesos(d.proyecto.precio_base) : "No publicado", ""],
    ["Valor del contrato", pesos(d.valor), `cupo reservado en el rubro ${d.proyecto.rubro_id || ""}`],
    ["Gastado según la empresa", pesos(i.gastado), `${porc(i.pct_gastado)} · lo que reporta, con soporte`],
    ["Avance aprobado (valor ganado)", pesos(i.ganado), porc(i.pct_fisico)],
    ["Recibido por la entidad", pesos(i.recibido), `${porc(i.pct_recibido)} · con constancia de recibido (pestaña Recibido)`],
    ["Facturado", pesos(i.facturado), `${porc(i.pct_facturado)} · facturas que pasaron el validador (pestaña Facturas)`],
    ["Pagado", pesos(i.pagado), porc(i.pct_financiero)],
    ["Se puede pagar hoy", pesos(i.saldo_por_pagar), "lo menor entre lo aprobado y lo recibido, menos lo pagado"],
    ["Por ejecutar", pesos(i.por_ejecutar), ""],
  ];
  if (i.sin_recibido) filas.splice(filas.length - 1, 0, ["Aprobado sin constancia de recibido", pesos(i.sin_recibido), "se paga cuando la entidad confirme lo recibido"]);
  if (d.estado === "CLOSED" || d.estado === "CANCELLED") filas.push(["Devuelto al cupo del rubro", pesos(i.liberado), "al finalizar"]);
  return `
  <section class="panel" data-seccion="presupuesto">
    <h2>Presupuesto y consumo</h2>
    <p class="muted">Todo en pesos, sobre el mismo eje. Lo gastado es lo que dice la empresa con sus facturas; lo aprobado, lo que validó la auditoría; lo pagado, lo que giró la entidad. Regla: no se paga lo que no está auditado ni lo que la entidad no ha recibido.</p>
    ${grafico}
    <div class="tabla-wrap"><table><tbody>${filas.map(([a, b, c]) => `<tr><td>${esc(a)}</td><td class="n"><b>${esc(b)}</b></td><td class="muted">${esc(c)}</td></tr>`).join("")}</tbody></table></div>
  </section>
  <section class="panel" data-seccion="gastos">
    <h2>Gasto que reporta la empresa <span class="muted">· ${esc(pesos(i.gastado))}</span></h2>
    ${conceptos ? `<div class="tabla-wrap"><table><thead><tr><th>Concepto</th><th class="n">Gastado</th><th class="n">Parte</th><th></th></tr></thead><tbody>${conceptos}</tbody></table></div>` : ""}
    ${form}
    <div class="tabla-wrap"><table><thead><tr><th>Gasto</th><th>Fecha</th><th>Concepto</th><th>Qué</th><th>Hito</th><th class="n">Monto</th><th>Soporte</th></tr></thead>
    <tbody>${gastos || '<tr><td colspan="7" class="muted">Sin gastos reportados.</td></tr>'}</tbody></table></div>
  </section>
  ${htmlPagos(d, vivo)}`;
}

/* Barras en pesos sobre un solo eje (el mayor valor), con nombre y valor en cada fila. */
function barrasPesos(barras) {
  const maximo = Math.max(...barras.map((b) => b[1])) || 1;
  return `<div class="f-barras" role="img" aria-label="${esc(barras.map(([n, v, , p]) => `${n}: ${pesos(v)} (${p})`).join("; "))}">${barras
    .map(
      ([n, v, color, p]) => `<div class="f-fila"><span class="f-n">${esc(n)}</span><span class="f-pista"><span class="f-barra" style="width:${(v * 100) / maximo}%;background:${color}" title="${esc(n)}: ${esc(pesos(v))}"></span></span><span class="f-v"><b>${esc(plata(v))}</b> <span class="muted">${esc(p)}</span></span></div>`,
    )
    .join("")}</div>`;
}

/* ── Recibido: constancia de la entidad (cruce de tres vías: contrato, recibido y factura) ── */
const SOPORTE_RECIBIDO = ["ACTA_RECIBO", "REGISTRO_FOTOGRAFICO"];
function htmlRecibido(d, vivo) {
  const i = d.pmo;
  const usados = new Set(d.soportes_recibido_usados);
  const libres = (x) => SOPORTE_RECIBIDO.includes(x.tipo_documento) && !usados.has(x.hash);
  const falta = Math.max(0, d.valor - i.recibido);
  const sugerido = Math.max(0, Math.min(i.ganado, d.valor) - i.recibido);
  const kpis = `<div class="ej-kpis">
    ${tile("Valor del contrato", plata(d.valor), pesos(d.valor))}
    ${tile("Recibido por la entidad", porc(i.pct_recibido), `${plata(i.recibido)} en ${plural(d.recibidos.length, "constancia", "constancias")}`)}
    ${tile("Facturado", porc(i.pct_facturado), `${plata(i.facturado)} · facturas validadas`)}
    ${tile("Avance aprobado", porc(i.pct_fisico), plata(i.ganado))}
    ${tile("Pagado", porc(i.pct_financiero), plata(i.pagado))}
    ${tile("Se puede pagar hoy", plata(i.saldo_por_pagar), "lo menor entre aprobado y recibido, menos lo pagado")}
  </div>`;
  let form = "";
  if (EMPRESA) {
    form = `<p class="muted">La constancia la firma la entidad cuando recibe la obra o los bienes, con el acta o las fotos de la entrega y la ubicación. Se le paga lo aprobado que la entidad ya recibió.</p>`;
  } else if (!vivo) {
    form = "";
  } else if (d.adjudico_usted) {
    form = `<p class="aviso pend">Usted adjudicó este contrato: la constancia de recibido la firma otra persona de la entidad o la Nación (segregación de funciones). Si la intenta firmar, el libro la bloquea y deja constancia del intento.</p>`;
  } else {
    const hitos = d.hitos.map((h) => `<option value="${esc(h.hito_id)}">${esc(h.nombre)} (${h.peso} %)</option>`).join("");
    const soportes = d.documentos.filter(libres);
    form = `<h3 class="ej-paso">1 · Cargue el acta o las fotos de la entrega</h3>
    <form class="ej-form" data-accion="recibido-soporte">
      <label>Tipo de soporte<select name="tipo_documento"><option value="ACTA_RECIBO">${esc(DATOS.tipos_documento.ACTA_RECIBO)}</option><option value="REGISTRO_FOTOGRAFICO">${esc(DATOS.tipos_documento.REGISTRO_FOTOGRAFICO)}</option></select></label>
      <label class="ej-ancho">Acta o fotos de la entrega (PDF, JPG o PNG, hasta 15 MB)<input name="archivo" type="file" accept=".pdf,.jpg,.jpeg,.png" required></label>
      <div class="ej-botones"><button class="btn-sec btn-pq" data-permiso="cargar_documento">Cargar el soporte</button></div>
    </form>
    <h3 class="ej-paso">2 · Firme la constancia</h3>
    <form class="ej-form" data-accion="recibido">
      <label>Valor recibido (pesos)<input name="valor" type="number" min="1" max="${falta}" step="1" value="${sugerido || ""}" required></label>
      <label>Fecha de recibo<input name="fecha" type="date" value="${hoyISO()}" min="${esc(d.fecha_inicio)}" max="${hoyISO()}" required></label>
      <label>Hito (opcional)<select name="hito_id"><option value="">Todo el contrato</option>${hitos}</select></label>
      <label class="ej-ancho">Qué se recibió y en qué estado<textarea name="descripcion" rows="2" minlength="10" maxlength="500" required></textarea></label>
      <fieldset class="ej-ancho"><legend>Acta o fotos de la entrega (obligatorio)</legend>${
        soportes.length
          ? soportes
              .map(
                (x) => `<label class="ej-check"><input type="checkbox" name="doc" value="${esc(x.hash)}" checked> ${esc(x.tipo_nombre)} · ${esc(x.nombre || x.hash.slice(0, 12))} <span class="muted">${esc(dia(x.creado))}</span></label>`,
              )
              .join("")
          : '<p class="muted">Cargue arriba el acta o las fotos: cada constancia lleva sus propios soportes.</p>'
      }</fieldset>
      <fieldset class="ej-ancho ej-gps"><legend>Dónde se recibió (obligatorio)</legend>
        <button type="button" class="btn-sec btn-pq" data-gps>Usar mi ubicación</button>
        <label>Latitud<input name="lat" type="number" step="any" min="-4.3" max="13.5" required></label>
        <label>Longitud<input name="lon" type="number" step="any" min="-82" max="-66.8" required></label>
        <span class="muted ej-gps-estado" aria-live="polite">Al libro va la ubicación redondeada a unos 1 km, su distancia al sitio del proceso y la huella SHA-256 del punto exacto.</span>
      </fieldset>
      <div class="ej-botones ej-ancho"><button class="btn btn-pq" data-permiso="confirmar_recibido" ${falta ? "" : "disabled data-apagado"}>Firmar la constancia en el libro</button>
        <span class="muted">Puede recibir hasta ${esc(pesos(falta))}. Quien adjudicó el contrato no la puede firmar.</span></div>
    </form>`;
  }
  const filas = d.recibidos
    .map((x) => {
      const u = x.ubicacion || {};
      const lugar = u.lat !== undefined ? `${NUM(2).format(u.lat)}, ${NUM(2).format(u.lon)}` : "—";
      const dist = u.distancia_km === null || u.distancia_km === undefined ? "" : `<br><span class="muted">a ${NUM(1).format(u.distancia_km)} km del sitio</span>`;
      return `<tr><td>${esc(x.recibido_id)}</td><td>${esc(fechaCorta(x.fecha))}</td><td>${esc(x.quien)}</td><td>${esc(x.hito_nombre || "Todo el contrato")}</td><td>${esc(x.descripcion || "")}</td>
        <td class="n">${esc(pesos(x.valor))}</td><td>${x.documentos.map((h) => enlaceDoc(d, h)).join(", ")}</td>
        <td>${esc(lugar)}${dist}${u.lejos ? ` ${chip(["Lejos del sitio", "s-SOFT_ALERT_AUDIT"])}` : ""}</td>
        <td class="n">#${esc(x.seq)}<br><span class="ej-hash">${esc(String(x.evento_hash || "").slice(0, 10))}…</span></td></tr>`;
    })
    .join("");
  return `<section class="panel" data-seccion="recibido-cruce">
    <h2>Constancia de recibido</h2>
    <p class="muted">Cruce de tres vías: lo que dice el contrato, lo que la entidad recibió y lo que la empresa factura. Se paga lo menor entre el avance aprobado y lo recibido. La constancia la firma alguien de la entidad que no adjudicó el contrato, con el acta o las fotos de la entrega y el lugar.</p>
    ${kpis}
    ${i.sin_recibido ? `<p class="aviso pend">${esc(pesos(i.sin_recibido))} del avance aprobado no tienen constancia de recibido: no se pueden pagar hasta que la entidad la firme.</p>` : ""}
  </section>
  ${form ? `<section class="panel" data-seccion="recibido-firmar"><h2>Firmar una constancia</h2>${form}</section>` : ""}
  <section class="panel" data-seccion="recibidos">
    <h2>Constancias en el libro <span class="muted">· ${esc(pesos(i.recibido))} de ${esc(pesos(d.valor))}</span></h2>
    <div class="tabla-wrap"><table><thead><tr><th>Constancia</th><th>Fecha</th><th>Firmó</th><th>Hito</th><th>Qué se recibió</th><th class="n">Valor</th><th>Soportes</th><th>Lugar</th><th class="n">Evento</th></tr></thead>
    <tbody>${filas || '<tr><td colspan="9" class="muted">Aún no hay constancias de recibido.</td></tr>'}</tbody></table></div>
  </section>`;
}

function usarUbicacion(boton) {
  const form = boton.closest("form");
  const estado = form.querySelector(".ej-gps-estado");
  if (!window.isSecureContext || !navigator.geolocation) {
    estado.textContent = "Este navegador no da la ubicación aquí (hace falta HTTPS): escriba la latitud y la longitud.";
    return;
  }
  boton.disabled = true;
  estado.textContent = "Pidiendo la ubicación…";
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      form.querySelector('[name="lat"]').value = pos.coords.latitude.toFixed(6);
      form.querySelector('[name="lon"]').value = pos.coords.longitude.toFixed(6);
      form.dataset.fuente = "NAVEGADOR";
      estado.textContent = `Ubicación del navegador (precisión de unos ${Math.round(pos.coords.accuracy)} m).`;
      boton.disabled = false;
    },
    (err) => {
      estado.textContent = `No se pudo leer la ubicación (${err.message || "permiso negado"}): escríbala a mano.`;
      boton.disabled = false;
    },
    { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 },
  );
}

/* ── Facturas: subir, validar contra el avance y verificar en el libro ── */
function htmlFacturas(d, vivo) {
  const i = d.pmo;
  // Orden validado para el tema oscuro (pares vecinos con ΔE CVD ≥ 11): lo que dice la empresa, lo que valida y gira la entidad.
  const grafico = barrasPesos([
    ["Valor del contrato", d.valor, "var(--o-line-2)", "100 %"],
    ["Avance que reporta la empresa", i.reportado_valor, "var(--serie-3)", porc(i.pct_reportado)],
    ["Facturado", i.facturado, "var(--serie-4)", porc(i.pct_facturado)],
    ["Avance aprobado", i.ganado, "var(--serie-1)", porc(i.pct_fisico)],
    ["Pagado", i.pagado, "var(--serie-2)", porc(i.pct_financiero)],
  ]);
  const adelante = i.facturado > i.reportado_valor;
  const hitos = d.hitos.map((h) => `<option value="${esc(h.hito_id)}">${esc(h.nombre)}</option>`).join("");
  const subir = vivo
    ? `<section class="panel" data-seccion="factura-subir">
    <h2>Subir una factura</h2>
    <form class="ej-form" data-accion="factura-subir">
      <label class="ej-ancho">Factura electrónica: mejor el XML; también PDF o foto, hasta 15 MB<input name="archivo" type="file" accept=".xml,.pdf,.jpg,.jpeg,.png" required></label>
      <label>Hito que cobra (opcional)<select name="hito_id"><option value="">Todo el contrato</option>${hitos}</select></label>
      <div class="ej-botones"><button class="btn btn-pq" data-permiso="cargar_documento">Subir y leer la factura</button></div>
      <ol class="muted ej-ancho ej-pasos"><li>Se sube y su huella SHA-256 entra al libro. Si esa misma factura ya está en otro contrato, el libro la rechaza y deja constancia del intento.</li>
        <li>Se lee: del XML, sin IA; de un PDF o una foto, la IA propone los ítems.</li>
        <li>Usted revisa los ítems y la valida: DIAN, precio frente a la Tienda Virtual, valor del contrato y avance de la obra.</li></ol>
    </form>
  </section>`
    : "";
  return `<section class="panel" data-seccion="facturas-avance">
    <h2>Facturado frente al avance</h2>
    <p class="muted">Todo en pesos, sobre el mismo eje. El libro no deja facturar más que el valor del contrato. Una factura que cobra por delante del avance que reporta la empresa queda en alerta y espera el aval del auditor. Solo se paga lo aprobado y recibido.</p>
    ${grafico}
    ${adelante ? `<p class="aviso pend">Lo facturado (${esc(pesos(i.facturado))}) pasa el avance que reporta la empresa (${esc(pesos(i.reportado_valor))}): cobra por delante de la obra.</p>` : ""}
  </section>
  ${subir}
  ${htmlPrecios(d, vivo)}
  <section class="panel" data-seccion="verificar">
    <h2>Verificar una factura en el libro</h2>
    ${htmlVerificador()}
  </section>`;
}

const VERIF = { OK: ["Cumple", "bien"], ALERTA: ["Alerta", "alerta"], BLOQUEO: ["Bloquea", "mal"], INFO: ["Nota", ""] };
function htmlValidacion(r) {
  if (!r.validacion) return htmlDian(r.dian); // revisiones de antes del validador
  return `<ul class="ej-validador" aria-label="Validación de la factura ${esc(r.revision_id)}">${r.validacion
    .map((v) => {
      const [marca, clase] = VERIF[v.estado] || VERIF.INFO;
      return `<li class="${clase}"><span class="ej-marca">${marca}</span><span><b>${esc(v.nombre)}</b> · ${esc(v.detalle)}</span></li>`;
    })
    .join("")}</ul>
    ${r.dian ? `<details class="ej-mas"><summary>Detalle de la DIAN (simulada)</summary>${htmlDian(r.dian)}</details>` : ""}`;
}

function htmlPruebaLibro(r) {
  return `<p class="ej-libro-prueba">En el libro: evento #${esc(r.seq)} del ${esc(fecha(r.creado))} · huella del evento <code>${esc(String(r.evento_hash || "").slice(0, 16))}…</code> · huella del archivo <code>${esc(r.documento.slice(0, 16))}…</code></p>`;
}

function htmlVerificador() {
  return `<form class="ej-form ej-verificar" data-accion="verificar">
    <label>Archivo de la factura<input type="file" name="archivo_v" accept=".xml,.pdf,.jpg,.jpeg,.png"></label>
    <label>o su CUFE<input name="cufe" maxlength="96" spellcheck="false" autocomplete="off" placeholder="96 caracteres hexadecimales"></label>
    <div class="ej-botones"><button class="btn-sec btn-pq">Verificar en el libro</button></div>
    <p class="muted ej-ancho">La huella SHA-256 se calcula en este navegador: el archivo no se sube. El libro dice si esa factura ya se presentó, en qué contrato y cuánto se pagó con ella.</p>
    <div class="ej-verif ej-ancho" aria-live="polite"></div>
  </form>`;
}

/* SHA-256 en JavaScript para cuando la página no es segura (http) y no hay crypto.subtle. */
function sha256Js(buffer) {
  const K = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ]);
  const H = new Uint32Array([0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]);
  const datos = new Uint8Array(buffer);
  const largo = datos.length;
  const n = Math.ceil((largo + 9) / 64) * 64;
  const m = new Uint8Array(n);
  m.set(datos);
  m[largo] = 0x80;
  const dv = new DataView(m.buffer);
  dv.setUint32(n - 8, Math.floor((largo * 8) / 4294967296));
  dv.setUint32(n - 4, (largo * 8) >>> 0);
  const w = new Uint32Array(64);
  const rot = (x, k) => (x >>> k) | (x << (32 - k));
  for (let i = 0; i < n; i += 64) {
    for (let t = 0; t < 16; t++) w[t] = dv.getUint32(i + t * 4);
    for (let t = 16; t < 64; t++) {
      const s0 = rot(w[t - 15], 7) ^ rot(w[t - 15], 18) ^ (w[t - 15] >>> 3);
      const s1 = rot(w[t - 2], 17) ^ rot(w[t - 2], 19) ^ (w[t - 2] >>> 10);
      w[t] = w[t - 16] + s0 + w[t - 7] + s1;
    }
    let [a, b, c, d, e, f, g, h] = H;
    for (let t = 0; t < 64; t++) {
      const t1 = (h + (rot(e, 6) ^ rot(e, 11) ^ rot(e, 25)) + ((e & f) ^ (~e & g)) + K[t] + w[t]) | 0;
      const t2 = ((rot(a, 2) ^ rot(a, 13) ^ rot(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
      h = g;
      g = f;
      f = e;
      e = (d + t1) | 0;
      d = c;
      c = b;
      b = a;
      a = (t1 + t2) | 0;
    }
    H[0] += a;
    H[1] += b;
    H[2] += c;
    H[3] += d;
    H[4] += e;
    H[5] += f;
    H[6] += g;
    H[7] += h;
  }
  return [...H].map((x) => x.toString(16).padStart(8, "0")).join("");
}

async function huellaArchivo(archivo) {
  const buffer = await archivo.arrayBuffer();
  if (window.crypto && crypto.subtle) {
    const h = await crypto.subtle.digest("SHA-256", buffer);
    return [...new Uint8Array(h)].map((b) => b.toString(16).padStart(2, "0")).join("");
  }
  return sha256Js(buffer);
}

async function verificar(form, boton) {
  const caja = form.querySelector(".ej-verif");
  const archivo = form.querySelector('[name="archivo_v"]').files[0];
  const cufe = form.querySelector('[name="cufe"]').value.trim().toLowerCase();
  if (!archivo && !/^[0-9a-f]{96}$/.test(cufe)) return aviso("Elija el archivo de la factura o pegue su CUFE (96 caracteres)", "err");
  boton.disabled = true;
  caja.innerHTML = '<p class="muted">Calculando la huella y consultando el libro…</p>';
  try {
    const q = archivo ? `hash=${await huellaArchivo(archivo)}` : `cufe=${cufe}`;
    caja.innerHTML = htmlVerificacion(await api("GET", `/api/ejecucion/verificar?${q}`));
    aplicarPermisos(caja);
  } catch (e) {
    caja.innerHTML = "";
    aviso(textoError(e), "err");
  } finally {
    boton.disabled = false;
  }
}

function htmlVerificacion(r) {
  const cadena = r.cadena.ok
    ? `Cadena del libro íntegra: ${plural(r.cadena.eventos, "evento verificado", "eventos verificados")} con SHA-256.`
    : "La cadena del libro NO verifica: avise al administrador.";
  const clave = r.hash ? `huella <code>${esc(r.hash.slice(0, 16))}…</code>` : `CUFE <code>${esc(r.cufe.slice(0, 16))}…</code>`;
  if (!r.registrada)
    return `<div class="ej-verif-r nuevo"><p><b>No está en el libro.</b> Ningún contrato tiene esa factura (${clave}).</p><p class="muted">${esc(cadena)}</p></div>`;
  const filas = r.apariciones
    .map((a) => {
      const que = a.que === "FACTURA" ? `Factura validada <b>${esc(a.revision_id)}</b>` : `Soporte «${esc(a.tipo_nombre)}»`;
      const plata_ = a.es_suyo && a.que === "FACTURA" ? ` · ${a.numero ? `n.º ${esc(a.numero)} · ` : ""}${esc(pesos(a.valor_factura))}, pagado con ella ${esc(pesos(a.pagado_con))}` : "";
      const abierto = decodeURIComponent(location.hash.slice(1)).split("/")[0] === a.contrato_id;
      const abrir_ = a.es_suyo && !abierto ? ` <button type="button" class="btn-sec btn-pq" data-ver="${esc(a.contrato_id)}" data-ir="facturas">Abrir ${esc(a.contrato_id)}</button>` : "";
      return `<li>${que} en el contrato <b>${esc(a.contrato_id)}</b> · ${esc(fecha(a.creado))} · evento #${esc(a.seq)} <code>${esc(String(a.evento_hash || "").slice(0, 12))}…</code>${plata_}${abrir_}</li>`;
    })
    .join("");
  return `<div class="ej-verif-r ya"><p><b>Ya está en el libro</b> (${clave}). Otra presentación de la misma factura se bloquea.</p><ul>${filas}</ul><p class="muted">${esc(cadena)}</p></div>`;
}

function htmlHistorial(d) {
  return `<section class="panel" data-seccion="seguimiento">
    <h2>Historial en la actividad</h2>
    <p class="muted">Cada paso del contrato es un evento encadenado con SHA-256. No se muestran correos: cada evento dice si lo hizo la empresa o la entidad.</p>
    <ol class="ej-linea">${d.seguimiento
      .map(
        (e) => `<li><time>${esc(fecha(e.creado))}</time><b>${esc(e.nombre)}</b> · ${esc(e.quien)}<br>${esc(e.que)}<br><span class="ej-hash">evento ${e.seq} · ${esc(NOMBRE_ETAPA[e.tipo_ledger] || e.tipo_ledger)} · sha256 ${esc(e.hash.slice(0, 16))}…</span></li>`,
      )
      .join("")}</ol>
  </section>`;
}

function htmlHitos(d, vivo) {
  const i = d.pmo;
  const enCierre = d.cierre === "SOLICITADO";
  const filas = d.hitos
    .map((h) => {
      let estado = "Pendiente";
      if (h.en_revision) estado = `En revisión: ${h.en_revision} % (${h.avance_pendiente})`;
      else if (h.pct_aprobado >= 100) estado = "Completo";
      else if (h.fecha < i.corte) estado = "Vencido";
      let accion = "";
      let form = "";
      if (vivo && EMPRESA && !enCierre && h.pct_aprobado < 100 && !h.en_revision) {
        accion = `<button type="button" class="btn btn-pq" data-abre="f-${esc(h.hito_id)}" data-permiso="reportar_avance">Reportar avance</button>`;
        form = `<form class="ej-form" data-accion="avance" data-hito="${esc(h.hito_id)}">
          <label>Avance acumulado del hito (%)<input name="pct" type="number" min="${h.pct_aprobado + 1}" max="100" value="100" required></label>
          <fieldset class="ej-ancho"><legend>Soportes</legend>${checksDocs(d, (x) => x.hito_id === h.hito_id)}</fieldset>
          <label class="ej-ancho">Nota para quien audita (opcional, sin datos personales)<textarea name="nota" rows="2" maxlength="500"></textarea></label>
          <div class="ej-botones ej-ancho"><button class="btn btn-pq">Enviar a auditoría</button></div></form>`;
      }
      if (vivo && !EMPRESA && h.en_revision) {
        const av = d.avances.find((a) => a.avance_id === h.avance_pendiente);
        accion = `<button type="button" class="btn btn-pq" data-abre="f-${esc(h.hito_id)}" data-permiso="auditar_avance">Auditar</button>`;
        form = `<form class="ej-form" data-accion="auditar" data-avance="${esc(av.avance_id)}">
          <p class="ej-ancho">La empresa reporta <b>${av.pct} %</b> del hito (aprobado hasta hoy: ${h.pct_aprobado} %) con: ${av.documentos.map((x) => enlaceDoc(d, x)).join(", ")}.${av.nota ? `<br><span class="muted">Nota: ${esc(av.nota)}</span>` : ""}</p>
          <div class="ej-radio ej-ancho"><label><input type="radio" name="decision" value="APROBADO" checked> Aprobar</label><label><input type="radio" name="decision" value="RECHAZADO"> Rechazar</label></div>
          <label>Porcentaje del hito que aprueba<input name="pct_aprobado" type="number" min="${h.pct_aprobado + 1}" max="${av.pct}" value="${av.pct}"></label>
          <label class="ej-ancho">Observación (obligatoria si rechaza o aprueba menos de lo reportado)<textarea name="observacion" rows="2" maxlength="500"></textarea></label>
          <div class="ej-botones ej-ancho"><button class="btn btn-pq">Registrar la auditoría</button><span class="muted">Al aprobar, el avance queda pagable.</span></div></form>`;
      }
      return `<tr><td><b>${esc(h.nombre)}</b><br><span class="muted">${esc(h.hito_id)}</span></td><td class="n">${h.peso} %</td><td>${esc(h.fecha)}</td>
        <td class="n">${h.pct_aprobado} %</td><td class="n">${esc(plata((d.valor * h.peso) / 100))}</td><td>${esc(estado)}</td><td>${accion}</td></tr>
        ${form ? `<tr class="ej-form-fila" id="f-${esc(h.hito_id)}" hidden><td colspan="7">${form}</td></tr>` : ""}`;
    })
    .join("");
  const historia = d.avances
    .map((a) => {
      const res = a.estado === "EN_REVISION" ? "en revisión" : a.estado === "APROBADO" ? `aprobado ${a.auditoria.pct_aprobado} %` : "rechazado";
      return `<li>${esc(a.avance_id)} · ${esc(a.hito_nombre)}: reporta ${a.pct} % el ${esc(dia(a.creado))} → <b>${esc(res)}</b>${a.auditoria && a.auditoria.observacion ? ` · «${esc(a.auditoria.observacion)}»` : ""}</li>`;
    })
    .join("");
  return `<section class="panel" data-seccion="hitos">
    <h2>Hitos y auditoría del avance</h2>
    <p class="muted">${EMPRESA ? "Reporte el avance acumulado de cada hito con sus soportes. La entidad lo audita; solo lo aprobado cuenta como avance y se puede pagar." : "Audite lo que reporta la empresa con sus soportes. Quien reporta no puede auditar su propio avance."}</p>
    <div class="tabla-wrap"><table><thead><tr><th>Hito</th><th class="n">Peso</th><th>Vence</th><th class="n">Aprobado</th><th class="n">Valor</th><th>Estado</th><th></th></tr></thead><tbody>${filas}</tbody></table></div>
    ${historia ? `<h3 style="margin-top:12px">Avances reportados</h3><ul class="muted">${historia}</ul>` : ""}
  </section>`;
}

function htmlDocumentos(d, vivo) {
  const tipos = Object.entries(DATOS.tipos_documento)
    .map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`)
    .join("");
  const hitos = d.hitos.map((h) => `<option value="${esc(h.hito_id)}">${esc(h.nombre)}</option>`).join("");
  const form = vivo
    ? `<form class="ej-form" data-accion="documento">
      <label>Tipo<select name="tipo_documento">${tipos}</select></label>
      <label>Hito (opcional)<select name="hito_id"><option value="">Todo el contrato</option>${hitos}</select></label>
      <label>Archivo (PDF, JPG, PNG, XLSX, DOCX o XML de factura electrónica, hasta 15 MB)<input name="archivo" type="file" accept=".pdf,.jpg,.jpeg,.png,.xlsx,.docx,.xml" required></label>
      <div class="ej-botones"><button class="btn btn-pq" data-permiso="cargar_documento">Cargar</button></div>
      <p class="muted ej-ancho">A la actividad va solo la huella SHA-256 del archivo. El archivo queda en el servidor y lo ven la empresa y las entidades. No suba datos personales que no hagan falta.</p>
    </form>`
    : "";
  const filas = d.documentos
    .map((x) => {
      const hito = x.hito_id ? (d.hitos.find((h) => h.hito_id === x.hito_id) || {}).nombre || x.hito_id : "Todo el contrato";
      return `<tr><td>${esc(x.tipo_nombre)}</td><td><a href="/api/ejecucion/documento/${esc(x.hash)}">${esc(x.nombre || "Descargar")}</a></td><td>${esc(hito)}</td>
        <td class="n">${esc(kb(x.bytes))}</td><td>${x.autor === "PROVEEDOR" ? "Empresa" : "Entidad"}</td><td>${esc(fecha(x.creado))}</td><td class="ej-hash">${esc(x.hash.slice(0, 16))}…</td></tr>`;
    })
    .join("");
  return `<section class="panel" data-seccion="documentos">
    <h2>Documentos <span class="muted">· ${d.documentos.length}</span></h2>
    ${form}
    <div class="tabla-wrap"><table><thead><tr><th>Tipo</th><th>Archivo</th><th>Hito</th><th class="n">Tamaño</th><th>Cargó</th><th>Fecha</th><th>Huella SHA-256</th></tr></thead>
    <tbody>${filas || '<tr><td colspan="7" class="muted">Sin documentos.</td></tr>'}</tbody></table></div>
  </section>`;
}

/* ── Precios de las facturas ───────────────────────────────────────── */
const pendientePrecio = (r) => ["SOFT_ALERT_AUDIT", "HARD_BLOCK"].includes(r.semaforo) && !r.aval;

const UNIDADES_FACTURA = ["Unidad", "Kit", "Caja", "Paquete", "Kilogramo", "Litro", "Galón", "Metro", "Metro cuadrado"];
const claveUnidad = (u) => String(u || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase().replace(/[ _]+/g, "_");
function filaItemFactura(x = {}) {
  const u = claveUnidad(x.unidad || "Unidad");
  const unidades = UNIDADES_FACTURA.map((n) => `<option${claveUnidad(n) === u ? " selected" : ""}>${esc(n)}</option>`).join("");
  const val = (v) => (v === null || v === undefined ? "" : ` value="${esc(v)}"`);
  return `<div class="ej-item-f">
    <label>Descripción<input name="i_desc" required minlength="3" maxlength="300" placeholder="Ej.: carpa 3x3 con paredes"${val(x.descripcion)}></label>
    <label>Unidad<select name="i_unidad">${unidades}</select></label>
    <label>Cantidad<input name="i_cant" type="number" min="0.01" step="any" required${val(x.cantidad)}></label>
    <label>Precio unitario<input name="i_precio" type="number" min="1" step="1" required${val(x.precio_unitario)}></label>
  </div>`;
}

/* ── Lectura automática de la factura y DIAN simulada ──────────────── */
const DIAN = {
  VALIDADA_DIAN: ["Validada DIAN (simulada)", "s-PASS"],
  RECHAZADA_DIAN: ["✕ Rechazada DIAN (simulada)", "s-HARD_BLOCK"],
  NO_VERIFICABLE: ["Sin validar en DIAN", "s-SOFT_ALERT_AUDIT"],
};
const FUENTE_LECTURA = { XML_UBL: "XML de la factura electrónica", PDF_TEXTO: "texto del PDF", IA: "IA", "PDF_TEXTO+IA": "texto del PDF e IA" };
const marcaRegla = (ok) => (ok === true ? "✓" : ok === false ? "✕" : "–");

function htmlDian(dian) {
  if (!dian) return "";
  return `<div class="ej-dian">${chip(DIAN[dian.estado] || [dian.estado, ""])}
    <ul>${dian.verificaciones.map((v) => `<li class="${v.ok === false ? "mal" : v.ok ? "bien" : ""}"><span aria-hidden="true">${marcaRegla(v.ok)}</span> <b>${esc(v.regla)}:</b> ${esc(v.detalle)}</li>`).join("")}</ul></div>`;
}

function htmlLectura(l) {
  const f = l.factura;
  const conf = (k) => (l.confianza[k] !== undefined && l.confianza[k] < 0.9 ? ` <span class="muted">(revise)</span>` : "");
  const datos = [
    ["Número", f.numero, "numero"],
    ["Fecha", f.fecha, "fecha"],
    ["Emisor", [f.razon_social_emisor, f.nit_emisor && `NIT ${f.nit_emisor}`].filter(Boolean).join(" · "), "nit_emisor"],
    ["Comprador", f.nit_adquiriente && `NIT ${f.nit_adquiriente}`, "nit_adquiriente"],
    ["Subtotal", f.subtotal && pesos(Math.round(f.subtotal)), "subtotal"],
    ["Total", f.total && pesos(Math.round(f.total)), "total"],
    ["CUFE", f.cufe && `${f.cufe.slice(0, 16)}…${f.cufe.slice(-8)}`, "cufe"],
  ].filter(([, v]) => v);
  return `<div class="ej-lectura-caja">
    <p><b>Leída del ${esc(FUENTE_LECTURA[l.fuente] || l.fuente)}</b>${l.fuente === "XML_UBL" ? "" : ' <span class="muted">· verifique lo que propone la lectura antes de enviar</span>'}</p>
    <dl>${datos.map(([n, v, k]) => `<dt>${esc(n)}</dt><dd>${esc(v)}${conf(k)}</dd>`).join("")}</dl>
    ${l.avisos.map((a) => `<p class="muted">${esc(a)}</p>`).join("")}
    ${htmlDian(l.dian)}
  </div>`;
}

async function leerFactura(boton) {
  const form = boton.closest("form");
  const caja = form.querySelector(".ej-lectura");
  const documento = form.querySelector('[name="documento"]').value;
  boton.disabled = true;
  caja.innerHTML = '<p class="muted">Leyendo la factura…</p>';
  try {
    const l = await api("POST", `/api/ejecucion/contrato/${encodeURIComponent(ACTUAL.contrato_id)}/factura/leer`, { documento });
    caja.innerHTML = htmlLectura(l);
    if (l.factura.items && l.factura.items.length) {
      form.querySelector(".ej-items-f").innerHTML = l.factura.items.map(filaItemFactura).join("");
      aviso(`Se ${l.factura.items.length === 1 ? "leyó 1 ítem" : `leyeron ${NUM(0).format(l.factura.items.length)} ítems`}: revíselos antes de enviar`);
    } else aviso("No se leyeron ítems: escríbalos", "err");
  } catch (e) {
    caja.innerHTML = "";
    aviso(textoError(e), "err");
  } finally {
    boton.disabled = false;
  }
}

function htmlPrecios(d, vivo) {
  const revisadas = new Set(d.revisiones_precio.map((r) => r.documento));
  const sinRevisar = d.documentos.filter((x) => x.tipo_documento === "FACTURA" && !revisadas.has(x.hash));
  const form =
    vivo && sinRevisar.length
      ? `<form class="ej-form" data-accion="precios">
      <label class="ej-ancho">Factura<select name="documento">${sinRevisar.map((x) => `<option value="${esc(x.hash)}">${esc(x.nombre || x.hash.slice(0, 12))} · ${esc(dia(x.creado))}</option>`).join("")}</select></label>
      <div class="ej-botones ej-ancho"><button type="button" class="btn-sec btn-pq" data-leer-factura>Leer la factura</button>
        <span class="muted">Del XML de la factura electrónica se leen todos los datos; de un PDF o una foto, la IA propone los ítems.</span></div>
      <div class="ej-lectura ej-ancho" aria-live="polite"></div>
      <fieldset class="ej-ancho"><legend>Ítems de la factura</legend><div class="ej-items-f">${filaItemFactura()}</div>
        <button type="button" class="btn-sec btn-pq" data-mas-item>+ Otro ítem</button></fieldset>
      <div class="ej-botones ej-ancho"><button class="btn btn-pq" data-permiso="revisar_precios">Validar y registrar en el libro</button>
        <span class="muted">Se valida con la DIAN (simulada), cada precio unitario se compara con compras parecidas de la Tienda Virtual del Estado (en pesos de hoy) y lo facturado se mide contra el valor del contrato y el avance. La validación queda en el libro y decide si la factura se puede pagar.</span></div>
    </form>`
      : vivo
        ? '<p class="muted">Suba la factura arriba (mejor el XML de la factura electrónica): se lee y se valida antes del pago.</p>'
        : "";
  const base = `/api/ejecucion/contrato/${encodeURIComponent(d.contrato_id)}/factura-prueba`;
  const prueba = vivo
    ? `<p class="muted ej-prueba">Para la demo: descargue una factura electrónica de prueba de la DIAN simulada y súbala arriba. <a href="${base}" download>Factura de prueba</a> · <a href="${base}?sobrecosto=1" download>Factura de prueba con sobrecosto</a></p>`
    : "";
  const revisiones = d.revisiones_precio
    .map((r) => {
      const aval = r.aval
        ? `<p class="muted">Auditor: <b>${r.aval.decision === "APROBADA" ? "avaló" : "rechazó"}</b> el ${esc(fecha(r.aval.creado))}. ${esc(r.aval.observacion)}</p>`
        : "";
      const decidir =
        !EMPRESA && vivo && pendientePrecio(r)
          ? `<form class="ej-form" data-accion="aval-precio" data-r="${esc(r.revision_id)}">
        <label class="ej-ancho">Observación del auditor (al menos 15 caracteres)<textarea name="observacion" rows="2" maxlength="500" required></textarea></label>
        <div class="ej-botones ej-ancho">
          ${r.semaforo === "SOFT_ALERT_AUDIT" ? '<button class="btn btn-pq" name="decision" value="APROBADA" data-permiso="avalar_precios">Avalar la factura</button>' : '<span class="muted">Una factura bloqueada (precio sobre el límite o rechazada por la DIAN) no se puede avalar.</span>'}
          <button class="btn-sec btn-pq" name="decision" value="RECHAZADA" data-permiso="avalar_precios">Rechazar la factura</button>
        </div></form>`
          : pendientePrecio(r)
            ? '<p class="aviso pend">Esperando la decisión del auditor (Nación). Mientras tanto no se registran pagos en este contrato.</p>'
            : "";
      const pagada = r.cuenta ? ` · pagado con ella ${esc(pesos(r.pagado_con))} de ${esc(pesos(r.valor_factura))}` : "";
      const items = r.items
        .map(
          (x) => `<tr><td>${esc(x.descripcion)}<br><span class="muted">${esc(x.explicacion)}</span></td><td class="n">${NUM(0).format(x.cantidad)}</td><td class="n">${esc(pesos(x.precio_unitario))}</td>
          <td class="n">${x.referencia && x.referencia.cl ? esc(pesos(x.referencia.cl)) : "—"}</td><td>${barraControl(x)}</td><td>${chipVeredicto(x.veredicto)}</td><td class="n">${x.sobrecosto_estimado ? esc(pesos(x.sobrecosto_estimado)) : "—"}</td></tr>`,
        )
        .join("");
      return `<article class="ej-revision">
        <div class="ej-cab"><div><b>${esc(r.revision_id)}</b> · ${enlaceDoc(d, r.documento)} · ${esc(fecha(r.creado))}<br><span class="muted">Valor ${esc(pesos(r.valor_factura))}${r.valor_factura !== r.valor_total ? ` (ítems ${esc(pesos(r.valor_total))} antes de impuestos)` : ""}${r.sobrecosto_estimado ? ` · sobrecosto estimado <b>${esc(pesos(r.sobrecosto_estimado))}</b>` : ""}${r.puntaje !== null && r.puntaje !== undefined ? ` · puntaje ${r.puntaje}/100` : ""}${pagada}</span></div>${chipVeredicto(r.aval ? (r.aval.decision === "APROBADA" ? "PASS" : "HARD_BLOCK") : r.semaforo)}</div>
        ${r.factura && r.factura.numero ? `<p class="muted">Factura <b>${esc(r.factura.numero)}</b>${r.factura.fecha ? ` del ${esc(r.factura.fecha)}` : ""}${r.factura.total ? ` · total ${esc(pesos(Math.round(r.factura.total)))}` : ""} · leída del ${esc(FUENTE_LECTURA[r.factura.lectura] || "formulario")}</p>` : ""}
        ${(r.motivos || []).length ? `<ul class="ej-motivos">${r.motivos.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>` : ""}
        ${htmlValidacion(r)}
        ${htmlPruebaLibro(r)}
        <div class="tabla-wrap"><table><thead><tr><th>Ítem</th><th class="n">Cantidad</th><th class="n">Precio</th><th class="n">Mediana</th><th>Gráfico de control</th><th>Semáforo</th><th class="n">Sobrecosto</th></tr></thead><tbody>${items}</tbody></table></div>
        ${aval}${decidir}
      </article>`;
    })
    .join("");
  return `<section class="panel" data-seccion="precios">
    <h2>Facturas validadas <span class="muted">· ${d.revisiones_precio.length} · ${esc(pesos(d.pmo.facturado))} facturado</span></h2>
    ${form}${prueba}
    ${revisiones || '<p class="muted">Ninguna factura validada todavía.</p>'}
    <p class="muted">En el gráfico: verde hasta el límite de alerta, ámbar hasta el de bloqueo y rojo después; la raya es la mediana y el punto es el precio facturado. Detalle y gráfico completo en <a href="/precios">Precios de referencia</a>.</p>
  </section>`;
}

function htmlPagos(d, vivo) {
  const i = d.pmo;
  const facturas = d.revisiones_precio
    .filter((r) => r.cuenta && r.pagado_con < r.valor_factura)
    .map(
      (r) =>
        `<option value="${esc(r.documento)}">${esc(r.revision_id)}${r.factura && r.factura.numero ? ` · n.º ${esc(r.factura.numero)}` : ""} · saldo ${esc(pesos(r.valor_factura - r.pagado_con))}</option>`,
    )
    .join("");
  const form =
    vivo && !EMPRESA
      ? `<form class="ej-form" data-accion="pago">
      <label>Monto (pesos)<input name="monto" type="number" min="1" max="${i.saldo_por_pagar}" step="1" value="${i.saldo_por_pagar || ""}" required></label>
      <label>Factura validada (opcional)<select name="documento"><option value="">Ninguna</option>${facturas}</select></label>
      <label>Nota (opcional)<input name="nota" maxlength="500"></label>
      <div class="ej-botones"><button class="btn btn-pq" data-permiso="registrar_pago" ${i.saldo_por_pagar ? "" : "disabled data-apagado"}>Registrar el pago</button></div>
      <p class="muted ej-ancho">Puede pagar hasta ${esc(pesos(i.saldo_por_pagar))}: lo menor entre lo aprobado (${esc(pesos(i.ganado))}) y lo recibido (${esc(pesos(i.recibido))}), menos lo pagado (${esc(pesos(i.pagado))}). Contra una factura, nunca más de lo que ella vale.</p>
      ${i.sin_recibido ? `<p class="aviso pend ej-ancho">${esc(pesos(i.sin_recibido))} aprobados esperan la constancia de recibido. <button type="button" class="btn-sec btn-pq" data-pestana-ir="recibido">Ir a Recibido</button></p>` : ""}
      ${d.revisiones_precio.some(pendientePrecio) ? '<p class="aviso pend ej-ancho">Hay una factura con alerta (precio o DIAN) sin resolver: no se gira hasta que el auditor la avale o la rechace.</p>' : ""}
    </form>`
      : "";
  const filas = d.pagos
    .map(
      (x) => `<tr><td>${esc(x.pago_id)}</td><td>${esc(fecha(x.creado))}</td><td class="n">${esc(pesos(x.monto))}</td><td>${x.documento ? enlaceDoc(d, x.documento) : "—"}</td><td>${esc(x.nota || "")}</td></tr>`,
    )
    .join("");
  return `<section class="panel" data-seccion="pagos">
    <h2>Pagos <span class="muted">· ${esc(pesos(i.pagado))} de ${esc(pesos(d.valor))}</span></h2>
    ${form}
    <div class="tabla-wrap"><table><thead><tr><th>Pago</th><th>Fecha</th><th class="n">Monto</th><th>Factura</th><th>Nota</th></tr></thead>
    <tbody>${filas || '<tr><td colspan="5" class="muted">Sin pagos.</td></tr>'}</tbody></table></div>
  </section>`;
}

function htmlCierre(d, vivo) {
  const i = d.pmo;
  const c = d.cierre_detalle;
  let cuerpo = "";
  if (d.finalizado) {
    const f = d.finalizado;
    cuerpo = `<p>${chip(ESTADO_CONTRATO[d.estado])} el ${esc(fecha(f.creado))}${f.anticipado ? " · <b>terminación anticipada</b>" : ""}. Pagado ${esc(pesos(f.pagado))}, avance aprobado ${esc(porc(f.pct_fisico))}; ${esc(pesos(f.liberado))} vuelven al cupo del rubro.</p>${f.observacion ? `<p class="muted">${esc(f.observacion)}</p>` : ""}`;
  } else if (EMPRESA) {
    const completos = d.hitos.every((h) => h.pct_aprobado >= 100);
    if (c && c.estado === "SOLICITADO") cuerpo = `<p>Pidió el cierre el ${esc(fecha(c.creado))}: la entidad lo está revisando.</p>`;
    else if (!completos) cuerpo = '<p class="muted">Podrá pedir el cierre cuando todos los hitos estén aprobados al 100 %.</p>';
    else
      cuerpo = `${c && c.estado === "DEVUELTO" ? `<p class="aviso pend">La entidad devolvió el cierre: ${esc(c.observacion || "")}</p>` : ""}
      <form class="ej-form" data-accion="cierre">
        <fieldset class="ej-ancho"><legend>Soportes del cierre (acta de recibo, informe final)</legend>${checksDocs(d, (x) => ["ACTA_RECIBO", "INFORME_FINAL"].includes(x.tipo_documento))}</fieldset>
        <label class="ej-ancho">Nota (opcional)<textarea name="nota" rows="2" maxlength="500"></textarea></label>
        <div class="ej-botones ej-ancho"><button class="btn btn-pq" data-permiso="solicitar_cierre">Pedir el cierre</button></div>
      </form>`;
  } else if (vivo) {
    const pedido = c && c.estado === "SOLICITADO";
    cuerpo = pedido
      ? `<p>La empresa pidió el cierre el ${esc(fecha(c.creado))} con: ${c.documentos.map((x) => enlaceDoc(d, x)).join(", ")}.${c.nota ? `<br><span class="muted">${esc(c.nota)}</span>` : ""}</p>`
      : `<p class="muted">Sin solicitud de cierre de la empresa, finalizar es una <b>terminación anticipada</b>: escriba el motivo.${c && c.estado === "DEVUELTO" ? ` Último cierre devuelto: ${esc(c.observacion || "")}` : ""}</p>`;
    cuerpo += `<form class="ej-form" data-accion="finalizar">
        <label class="ej-ancho">${pedido ? "Observación (obligatoria si lo devuelve)" : "Motivo de la terminación anticipada (al menos 15 caracteres)"}<textarea name="observacion" rows="2" maxlength="500"></textarea></label>
        <div class="ej-botones ej-ancho">
          <button class="btn btn-pq" name="decision" value="APROBADO" data-permiso="finalizar_contrato">${pedido ? "Aprobar y liquidar" : "Terminar y liquidar"}</button>
          ${pedido ? '<button class="btn-sec btn-pq" name="decision" value="RECHAZADO" data-permiso="finalizar_contrato">Devolver a la empresa</button>' : ""}
          <span class="muted">Liquidar cierra la reserva por lo pagado (${esc(pesos(i.pagado))}) y devuelve ${esc(pesos(d.valor - i.pagado))} al cupo del rubro. Antes hay que pagar todo lo aprobado.</span>
        </div>
      </form>`;
  }
  return `<section class="panel" data-seccion="cierre"><h2>Cierre</h2>${cuerpo || '<p class="muted">—</p>'}</section>`;
}

/* ── Acciones ───────────────────────────────────────────────────────── */
async function subirArchivo(base, f, boton) {
  boton.disabled = true;
  try {
    const resp = await fetch(`${base}/documentos`, { method: "POST", credentials: "same-origin", body: f });
    if (resp.status === 401) {
      location.href = "/login";
      return null;
    }
    const datos = await resp.json().catch(() => ({}));
    if (!resp.ok) throw typeof datos.error === "object" && datos.error ? datos.error : { message: datos.error || "Error " + resp.status };
    return datos;
  } finally {
    boton.disabled = false;
  }
}

async function accion(form, boton) {
  const d = ACTUAL;
  const base = `/api/ejecucion/contrato/${encodeURIComponent(d ? d.contrato_id : "")}`;
  const f = new FormData(form);
  const docs = [...form.querySelectorAll('input[name="doc"]:checked')].map((x) => x.value);
  let r;
  switch (form.dataset.accion) {
    case "adjudicar": {
      const nombres = [...form.querySelectorAll('[name="hnombre"]')].map((x) => x.value);
      const pesosH = [...form.querySelectorAll('[name="hpeso"]')].map((x) => Number(x.value));
      const suma = pesosH.reduce((a, b) => a + b, 0);
      if (suma !== 100) return aviso(`Los pesos de los hitos suman ${suma}: deben sumar 100`, "err");
      const elegido = form.querySelector('input[name="nit"]:checked');
      if (!elegido) return aviso("Elija una empresa que se pueda adjudicar (sin alertas o con el aval del auditor)", "err");
      if (!confirm(`¿Adjudicar el proceso por ${pesos(f.get("valor"))} a la empresa elegida? Se reserva ese cupo en el rubro del proceso.`)) return;
      r = await enviar(
        "/api/ejecucion/adjudicar",
        {
          proyecto_id: form.dataset.p,
          nit: elegido && elegido.value,
          valor: f.get("valor"),
          plazo_dias: Number(f.get("plazo")),
          fecha_inicio: f.get("inicio"),
          hitos: nombres.map((n, i) => ({ nombre: n, peso: pesosH[i] })),
        },
        boton,
      );
      aviso(`Contrato ${r.contrato_id} adjudicado y cupo reservado`);
      PESTANA = "resumen";
      break;
    }
    case "documento": {
      r = await subirArchivo(base, f, boton);
      if (!r) return;
      aviso("Documento cargado; su huella quedó en la actividad");
      break;
    }
    case "factura-subir": {
      f.set("tipo_documento", "FACTURA");
      r = await subirArchivo(base, f, boton);
      if (!r) return;
      const validadas = new Set(r.revisiones_precio.map((x) => x.documento));
      const nueva = r.documentos.find((x) => x.tipo_documento === "FACTURA" && !validadas.has(x.hash));
      PESTANA = "facturas";
      mostrarDetalle(r, false);
      recargarLista();
      const validar = $("detalle").querySelector('form[data-accion="precios"]');
      if (nueva && validar) {
        validar.querySelector('[name="documento"]').value = nueva.hash;
        validar.scrollIntoView({ behavior: "smooth", block: "start" });
        aviso("Factura subida: su huella entró al libro. Leyéndola…");
        await leerFactura(validar.querySelector("[data-leer-factura]"));
      }
      return;
    }
    case "verificar":
      return verificar(form, boton);
    case "recibido-soporte": {
      r = await subirArchivo(base, f, boton);
      if (!r) return;
      aviso("Soporte cargado: su huella entró al libro. Márquelo en la constancia.");
      PESTANA = "recibido";
      mostrarDetalle(r, false);
      const caja = $("detalle").querySelector('form[data-accion="recibido"]');
      if (caja) caja.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    case "recibido": {
      if (!docs.length) return aviso("Marque al menos un acta o registro fotográfico de la entrega", "err");
      const valor = Number(f.get("valor"));
      if (!confirm(`¿Firmar en el libro que la entidad recibió ${pesos(valor)}? Queda encadenado y no se puede borrar.`)) return;
      r = await enviar(
        `${base}/recibido`,
        {
          valor,
          fecha: f.get("fecha"),
          hito_id: f.get("hito_id") || undefined,
          descripcion: f.get("descripcion"),
          documentos: docs,
          gps: { lat: f.get("lat"), lon: f.get("lon"), fuente: form.dataset.fuente || "MANUAL" },
        },
        boton,
      );
      aviso("Constancia de recibido firmada en el libro");
      PESTANA = "recibido";
      break;
    }
    case "aval": {
      const decision = boton.value;
      if (decision === "RECHAZADA" && !confirm("¿No avalar esta postulación? La empresa no se podrá adjudicar en este proceso.")) return;
      await enviar("/api/ejecucion/aval", { proyecto_id: form.dataset.p, nit: form.dataset.nit, decision, observacion: f.get("observacion") }, boton);
      aviso(decision === "APROBADA" ? "Postulación avalada: ya se puede adjudicar" : "Postulación no avalada");
      return recargarLista();
    }
    case "aval-fraccionamiento": {
      const decision = boton.value;
      if (decision === "RECHAZADA" && !confirm("¿No avalar? Esta empresa no se podrá adjudicar en este proceso mientras parta la compra.")) return;
      await enviar("/api/ejecucion/fraccionamiento/aval", { proyecto_id: form.dataset.p, nit: form.dataset.nit, decision, observacion: f.get("observacion") }, boton);
      aviso(decision === "APROBADA" ? "Aval en el libro: otra persona puede adjudicar" : "No avalado: queda en el libro");
      return recargarLista();
    }
    case "avance":
      r = await enviar(`${base}/avance`, { hito_id: form.dataset.hito, pct: Number(f.get("pct")), documentos: docs, nota: f.get("nota") }, boton);
      aviso("Avance enviado a auditoría");
      break;
    case "auditar":
      r = await enviar(
        `${base}/auditar`,
        { avance_id: form.dataset.avance, decision: f.get("decision"), pct_aprobado: Number(f.get("pct_aprobado")) || undefined, observacion: f.get("observacion") },
        boton,
      );
      aviso("Auditoría registrada");
      break;
    case "pago":
      if (!confirm(`¿Registrar un pago de ${pesos(f.get("monto"))}?`)) return;
      // Mientras se registra el giro: el spinner con el isotipo cubre la pantalla (carga.js).
      // Se ve al menos 700 ms para que no parpadee cuando el servidor responde rápido.
      if (window.Forseti && Forseti.pagando) Forseti.pagando(true, `Pago de ${pesos(f.get("monto"))}: se valida contra lo aprobado y lo recibido y queda encadenado en el libro mayor.`);
      try {
        const minimo = new Promise((ok) => setTimeout(ok, 700));
        r = await enviar(`${base}/pago`, { monto: f.get("monto"), documento: f.get("documento") || undefined, nota: f.get("nota") }, boton);
        await minimo;
      } finally {
        if (window.Forseti && Forseti.pagando) Forseti.pagando(false);
      }
      aviso("Pago registrado");
      break;
    case "estado": {
      const pct = f.get("pct_estimado");
      r = await enviar(
        `${base}/estado`,
        {
          semaforo: f.get("semaforo"),
          pct_estimado: pct === "" || pct === null ? undefined : Number(pct),
          corte: f.get("corte"),
          resumen: f.get("resumen"),
          logros: f.get("logros"),
          problemas: f.get("problemas"),
          documentos: docs,
        },
        boton,
      );
      aviso("Reporte de estado enviado: la entidad ya lo ve");
      break;
    }
    case "gasto":
      r = await enviar(
        `${base}/gasto`,
        {
          concepto: f.get("concepto"),
          monto: f.get("monto"),
          fecha: f.get("fecha"),
          hito_id: f.get("hito_id") || undefined,
          descripcion: f.get("descripcion"),
          documentos: docs,
        },
        boton,
      );
      aviso("Gasto reportado con su soporte");
      break;
    case "precios": {
      const items = [...form.querySelectorAll(".ej-item-f")].map((x) => ({
        descripcion: x.querySelector('[name="i_desc"]').value,
        unidad: x.querySelector('[name="i_unidad"]').value,
        cantidad: x.querySelector('[name="i_cant"]').value,
        precio_unitario: x.querySelector('[name="i_precio"]').value,
      }));
      r = await enviar(`${base}/precios`, { documento: f.get("documento"), items }, boton);
      const rev = r.revisiones_precio[0];
      aviso(
        rev.semaforo === "HARD_BLOCK" ? `Factura bloqueada para pago: ${(rev.motivos || [])[0] || "sobrecosto"}` : rev.semaforo === "SOFT_ALERT_AUDIT" ? "Factura en alerta: necesita el aval del auditor" : "Factura validada y registrada en el libro",
        rev.semaforo === "HARD_BLOCK" ? "err" : "ok",
      );
      PESTANA = "facturas";
      mostrarDetalle(r, false);
      return recargarLista();
    }
    case "aval-precio": {
      const decision = boton.value;
      if (decision === "RECHAZADA" && !confirm("¿Rechazar esta factura? No se podrá pagar.")) return;
      r = await enviar(`${base}/precios/aval`, { revision_id: form.dataset.r, decision, observacion: f.get("observacion") }, boton);
      aviso(decision === "APROBADA" ? "Precio avalado: la factura se puede pagar" : "Factura rechazada por sobrecosto");
      break;
    }
    case "cierre":
      r = await enviar(`${base}/cierre`, { documentos: docs, nota: f.get("nota") }, boton);
      aviso("Cierre pedido: la entidad lo revisará");
      break;
    case "finalizar": {
      const decision = boton.value;
      if (decision === "APROBADO" && !confirm("¿Liquidar el contrato? Esto cierra la reserva y no se puede deshacer.")) return;
      r = await enviar(`${base}/finalizar`, { decision, observacion: f.get("observacion") }, boton);
      aviso(decision === "APROBADO" ? "Contrato finalizado" : "Cierre devuelto a la empresa");
      break;
    }
    default:
      return;
  }
  mostrarDetalle(r, form.dataset.accion === "adjudicar");
  recargarLista();
}

document.addEventListener("submit", (ev) => {
  const form = ev.target.closest("form[data-accion]");
  if (!form) return;
  ev.preventDefault();
  accion(form, ev.submitter || form.querySelector("button")).catch((e) => aviso(textoError(e), "err"));
});

document.addEventListener("click", (ev) => {
  const gps = ev.target.closest("[data-gps]");
  if (gps) return usarUbicacion(gps);
  const tab = ev.target.closest('[role="tab"][data-pestana]');
  if (tab) return activarPestana(tab.dataset.pestana);
  const ir = ev.target.closest("[data-pestana-ir]");
  if (ir) {
    activarPestana(ir.dataset.pestanaIr, true);
    return $("detalle").scrollIntoView({ behavior: "smooth", block: "start" });
  }
  const ver = ev.target.closest("[data-ver]");
  if (ver) return abrir(ver.dataset.ver, true, ver.dataset.ir || null);
  const fila = ev.target.closest("tr[data-c]");
  if (fila && !ev.target.closest("a,button,input")) return abrir(fila.dataset.c);
  const leer = ev.target.closest("[data-leer-factura]");
  if (leer) return leerFactura(leer);
  const mas = ev.target.closest("[data-mas-item]");
  if (mas) return mas.previousElementSibling.insertAdjacentHTML("beforeend", filaItemFactura());
  const abre = ev.target.closest("[data-abre]");
  if (abre) {
    const f = $(abre.dataset.abre);
    if (f) f.hidden = !f.hidden;
  }
});

document.addEventListener("keydown", (ev) => {
  const tab = ev.target.closest && ev.target.closest('[role="tab"][data-pestana]');
  if (tab && ["ArrowRight", "ArrowLeft", "Home", "End"].includes(ev.key)) {
    ev.preventDefault();
    const claves = PESTANAS.map(([k]) => k);
    const k = claves.indexOf(tab.dataset.pestana);
    const n = claves.length;
    const destino = ev.key === "Home" ? 0 : ev.key === "End" ? n - 1 : (k + (ev.key === "ArrowRight" ? 1 : -1) + n) % n;
    return activarPestana(claves[destino], true);
  }
  const barra = ev.target.closest && ev.target.closest(".g-clic .g-barra");
  if (barra && (ev.key === "Enter" || ev.key === " ")) {
    ev.preventDefault();
    barra.closest("[data-ver]").click();
  }
});
document.addEventListener("pointerover", (ev) => {
  const barra = ev.target.closest && ev.target.closest(".g-barra");
  if (barra) mostrarTip(barra);
});
document.addEventListener("pointerout", (ev) => {
  const barra = ev.target.closest && ev.target.closest(".g-barra");
  if (barra && !(ev.relatedTarget && barra.contains(ev.relatedTarget))) ocultarTip();
});
document.addEventListener("focusin", (ev) => {
  const barra = ev.target.closest && ev.target.closest(".g-barra");
  if (barra) mostrarTip(barra);
  else ocultarTip();
});
window.addEventListener("scroll", ocultarTip, { passive: true });

/* ── Curva S (SVG, un solo eje: % del valor del contrato) ───────────── */
const SVG = "http://www.w3.org/2000/svg";
function nodo(tag, attrs, padre) {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (padre) padre.appendChild(n);
  return n;
}
const msDia = (iso) => Date.parse(iso + "T12:00:00Z");
const isoDe = (ms) => new Date(ms).toISOString().slice(0, 10);
const fechaLarga = (iso) => {
  const [a, m, d] = iso.split("-");
  return `${Number(d)} ${MESES[Number(m) - 1]} ${a}`;
};

function valorEn(serie, ms, escalon) {
  let v = 0;
  for (let k = 0; k < serie.length; k++) {
    const t = msDia(serie[k][0]);
    if (t <= ms) v = serie[k][1];
    else {
      if (!escalon && k > 0) {
        const t0 = msDia(serie[k - 1][0]);
        return serie[k - 1][1] + ((serie[k][1] - serie[k - 1][1]) * (ms - t0)) / (t - t0);
      }
      break;
    }
  }
  return v;
}

function seriesCurva(d) {
  const corte = d.pmo.corte;
  const hasta = (s) => (s.length && s[s.length - 1][0] < corte ? [...s, [corte, s[s.length - 1][1]]] : s);
  return [
    { nombre: "Planeado", clase: "plan", color: "var(--o-ink-3)", datos: d.curva.plan, escalon: false },
    { nombre: "Avance aprobado", clase: "s1", punto: "p1", color: "var(--serie-1)", datos: hasta(d.curva.fisico), escalon: true, eventos: d.curva.fisico },
    { nombre: "Pagado", clase: "s2", punto: "p2", color: "var(--serie-2)", datos: hasta(d.curva.financiero), escalon: true, eventos: d.curva.financiero },
  ];
}

function tablaCurva(d) {
  const series = seriesCurva(d);
  const fechas = [...new Set(series.flatMap((s) => s.datos.map((p) => p[0])))].sort();
  return `<div class="tabla-wrap"><table><thead><tr><th>Fecha</th>${series.map((s) => `<th class="n">${esc(s.nombre)}</th>`).join("")}</tr></thead><tbody>${fechas
    .map((f) => `<tr><td>${esc(f)}</td>${series.map((s) => `<td class="n">${esc(porc(Math.round(valorEn(s.datos, msDia(f), s.escalon) * 10) / 10))}</td>`).join("")}</tr>`)
    .join("")}</tbody></table></div>`;
}

function dibujarCurva(caja, d) {
  if (!caja) return;
  caja.textContent = "";
  const series = seriesCurva(d);
  const W = Math.max(320, caja.clientWidth || 640);
  const H = 260;
  const m = { l: 44, r: 128, t: 12, b: 30 };
  const x0 = msDia(d.fecha_inicio);
  const x1 = Math.max(msDia(d.fecha_fin), msDia(d.pmo.corte));
  const X = (ms) => m.l + ((ms - x0) / (x1 - x0 || 1)) * (W - m.l - m.r);
  const Y = (v) => m.t + (1 - v / 100) * (H - m.t - m.b);
  const svg = nodo("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0", "aria-label": `Curva S del contrato ${d.contrato_id}: planeado ${porc(d.pmo.pct_planeado)}, aprobado ${porc(d.pmo.pct_fisico)}, pagado ${porc(d.pmo.pct_financiero)} al ${d.pmo.corte}` }, caja);
  for (const v of [0, 25, 50, 75, 100]) {
    nodo("line", { class: "rejilla", x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v) }, svg);
    nodo("text", { class: "eje", x: m.l - 8, y: Y(v) + 4, "text-anchor": "end" }, svg).textContent = `${v} %`;
  }
  // Marcas del eje X: primer día de cada mes (como máximo 6 rótulos)
  const meses = [];
  const f = new Date(x0);
  f.setUTCDate(1);
  f.setUTCMonth(f.getUTCMonth() + 1);
  while (f.getTime() <= x1) {
    meses.push(f.getTime());
    f.setUTCMonth(f.getUTCMonth() + 1);
  }
  const paso = Math.ceil(meses.length / 6) || 1;
  meses.forEach((t, k) => {
    if (k % paso) return;
    const dd = new Date(t);
    nodo("text", { class: "eje", x: X(t), y: H - 10, "text-anchor": "middle" }, svg).textContent = `${MESES[dd.getUTCMonth()]} ${dd.getUTCFullYear()}`;
  });
  // Hoy (o el día del cierre)
  const tHoy = msDia(d.pmo.corte);
  if (tHoy >= x0 && tHoy <= x1) {
    nodo("line", { class: "hoy", x1: X(tHoy), x2: X(tHoy), y1: m.t, y2: H - m.b }, svg);
    nodo("text", { class: "rotulo-2", x: X(tHoy) + 4, y: m.t + 10 }, svg).textContent = abierto(d) ? "Hoy" : "Cierre";
  }
  // Líneas
  for (const s of series) {
    let ruta = "";
    s.datos.forEach(([iso, v], k) => {
      const px = X(msDia(iso));
      const py = Y(v);
      if (k === 0) ruta = `M${px},${py}`;
      else ruta += s.escalon ? `H${px}V${py}` : `L${px},${py}`;
    });
    nodo("path", { class: s.clase, d: ruta }, svg);
    if (s.eventos) s.eventos.slice(1).forEach(([iso, v]) => nodo("circle", { class: s.punto, cx: X(msDia(iso)), cy: Y(v), r: 4.5 }, svg));
  }
  // Rótulos al final de cada línea, en la columna derecha, con guía si hubo que moverlos
  const finales = series
    .map((s) => {
      const [iso, v] = s.datos[s.datos.length - 1];
      return { s, v, x: X(msDia(iso)), y: Y(v) };
    })
    .sort((a, b) => a.y - b.y);
  let previo = -Infinity;
  for (const e of finales) {
    const ly = Math.max(e.y, previo + 15);
    previo = ly;
    const lx = W - m.r + 10;
    if (Math.abs(ly - e.y) > 1 || lx - e.x > 12) nodo("line", { class: "guia", x1: e.x + 3, y1: e.y, x2: lx - 3, y2: ly - 4 }, svg);
    const t = nodo("text", { class: "rotulo", x: lx, y: ly }, svg);
    t.textContent = `${e.s.nombre} ${porc(Math.round(e.v * 10) / 10)}`;
  }
  // Capa de lectura: la mira busca la fecha más cercana con datos
  const fechas = [...new Set(series.flatMap((s) => s.datos.map((p) => msDia(p[0]))))].sort((a, b) => a - b);
  const mira = nodo("line", { class: "mira", y1: m.t, y2: H - m.b, visibility: "hidden" }, svg);
  const zona = nodo("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" }, svg);
  const tip = document.createElement("div");
  tip.className = "ej-tip";
  tip.hidden = true;
  caja.appendChild(tip);
  let actual = fechas.length - 1;
  const mostrar = (k) => {
    actual = Math.max(0, Math.min(fechas.length - 1, k));
    const t = fechas[actual];
    const px = X(t);
    mira.setAttribute("x1", px);
    mira.setAttribute("x2", px);
    mira.setAttribute("visibility", "visible");
    tip.textContent = "";
    const cab = document.createElement("div");
    cab.className = "f";
    cab.textContent = fechaLarga(isoDe(t));
    tip.appendChild(cab);
    for (const s of series) {
      const fila = document.createElement("div");
      fila.className = "r";
      const linea = document.createElement("i");
      linea.style.borderColor = s.color;
      if (!s.escalon) linea.style.borderTopStyle = "dashed";
      const valor = document.createElement("b");
      valor.textContent = porc(Math.round(valorEn(s.datos, t, s.escalon) * 10) / 10);
      const nombre = document.createElement("span");
      nombre.textContent = s.nombre;
      fila.append(linea, valor, nombre);
      tip.appendChild(fila);
    }
    tip.hidden = false;
    const escala = caja.clientWidth / W;
    const izq = px * escala + 12;
    tip.style.left = `${izq + 170 > caja.clientWidth ? px * escala - 182 : izq}px`;
    tip.style.top = `${m.t * escala}px`;
  };
  const ocultar = () => {
    mira.setAttribute("visibility", "hidden");
    tip.hidden = true;
  };
  zona.addEventListener("pointermove", (ev) => {
    const r = svg.getBoundingClientRect();
    const ms = x0 + ((((ev.clientX - r.left) * W) / r.width - m.l) / (W - m.l - m.r)) * (x1 - x0);
    let k = 0;
    fechas.forEach((t, j) => {
      if (Math.abs(t - ms) < Math.abs(fechas[k] - ms)) k = j;
    });
    mostrar(k);
  });
  zona.addEventListener("pointerleave", ocultar);
  svg.addEventListener("focus", () => mostrar(actual));
  svg.addEventListener("blur", ocultar);
  svg.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
      ev.preventDefault();
      mostrar(actual + (ev.key === "ArrowRight" ? 1 : -1));
    }
  });
}

let temporizador = null;
window.addEventListener("resize", () => {
  clearTimeout(temporizador);
  temporizador = setTimeout(() => ACTUAL && PESTANA === "resumen" && dibujarCurva(document.querySelector("#detalle .ej-curva"), ACTUAL), 150);
});

cargar();

// Si se corrige a mano la ubicación que dio el navegador, la fuente pasa a ser MANUAL.
document.addEventListener("input", (ev) => {
  const t = ev.target;
  if (t.form && t.form.dataset.accion === "recibido" && (t.name === "lat" || t.name === "lon")) delete t.form.dataset.fuente;
});
