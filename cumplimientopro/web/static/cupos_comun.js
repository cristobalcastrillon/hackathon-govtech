/* Utilitarios compartidos por las pantallas operativas (/estado, /cupos, /libro, /ejecucion y /precios). */
"use strict";

const $ = (id) => document.getElementById(id);

const NOMBRE_ESTADO = {
  ACTIVE: "Activo",
  BLOCKED_CAP: "Cupo lleno",
  FROZEN_DEFICIT: "Déficit congelado",
  COMPLETED: "Cubierto",
};
const NOMBRE_ETAPA = {
  NEED_UPDATE: "Prioridades y proyectos",
  CAP_CHANGE: "Topes por rubro",
  VENDOR_VET: "Proveedores",
  ALLOCATION: "Reservas de cupo",
  RECEIPT_GEE: "Recibido y verificación",
  DISBURSEMENT: "Giros",
};
const NOMBRE_TIPO_ACTOR = {
  PUBLICO: "Entidad pública",
  FONDO_MILAGRO: "Fondo especial",
  ONG: "ONG / cooperación",
  PRIVADO: "Sector privado",
};
const NOMBRE_ESTADO_RESERVA = {
  RESERVED: "Reservada",
  PARTIAL: "En ejecución",
  CLOSED: "Cerrada",
  CANCELLED: "Cancelada",
};
const NOMBRE_CODIGO_ERROR = {
  HARD_BLOCK: "Bloqueado",
  SOFT_ALERT_AUDIT: "Requiere aval de auditor",
  CONFLICT: "Conflicto de versión",
  VALIDATION: "Datos inválidos",
  NOT_FOUND: "No encontrado",
  FORBIDDEN: "Sin permiso",
  UPSTREAM: "Fuente externa no disponible",
};
const NOMBRE_HALLAZGO = {
  OFAC: "Lista OFAC",
  ONU: "Lista ONU",
  INTERPOL: "Lista Interpol",
  RUES_INACTIVA: "Matrícula RUES inactiva",
  RUES_NO_ENCONTRADA: "Sin registro en RUES",
  BOLETIN_CONTRALORIA: "Boletín de responsables fiscales",
  SIRI_PROCURADURIA: "Antecedentes disciplinarios",
  SECOP_MULTAS: "Sanciones o multas en SECOP",
};
const NOMBRE_EVENTO = {
  ESTADO_INICIAL: "Registro abierto",
  APORTE: "Aporte de recursos",
  RETIRO_APORTE: "Retiro de recursos",
  PROPUESTA_APROBADA: "Propuesta difusa aprobada",
  TOPE_MANUAL: "Ajuste manual de topes",
  PARAMETROS: "Parámetros del motor",
  NECESIDAD_REGISTRADA: "Necesidad registrada",
  NECESIDAD_VERIFICADA: "Necesidad verificada",
  ASIGNACION: "Reserva de cupo",
  CIERRE_ASIGNACION: "Cierre de reserva",
  PROYECTO_REGISTRADO: "Proyecto SECOP II registrado",
  PROYECTO_ACTUALIZADO: "Proyecto SECOP II actualizado",
  PROYECTO_RECLASIFICADO: "Proyecto reclasificado",
  PROYECTOS_SINCRONIZADOS: "Sincronización con SECOP II",
  PROVEEDOR_EVALUADO: "Debida diligencia del proveedor",
  PROVEEDOR_POSTULADO: "Postulación a un proyecto",
  POSTULACION_AVALADA: "Aval del auditor",
  FRACCIONAMIENTO_AVALADO: "Aval de posible fraccionamiento",
  CONTRATO_ADJUDICADO: "Contrato adjudicado",
  DOCUMENTO_CARGADO: "Documento cargado",
  AVANCE_REPORTADO: "Avance reportado",
  AVANCE_AUDITADO: "Avance auditado",
  CIERRE_SOLICITADO: "Solicitud de cierre",
  CIERRE_DEVUELTO: "Cierre devuelto",
  PAGO_REGISTRADO: "Pago registrado",
  CONTRATO_FINALIZADO: "Contrato finalizado",
  ESTADO_REPORTADO: "Reporte de estado",
  GASTO_REPORTADO: "Gasto reportado",
  PRECIOS_REVISADOS: "Validación de factura y precios",
  PRECIOS_AVALADOS: "Aval de precios",
  RECIBIDO_CONFIRMADO: "Constancia de recibido",
  BLOQUEO_REGISTRADO: "Intento bloqueado por regla",
};

const NOMBRE_SEMAFORO = { PASS: "Habilitado", SOFT_ALERT_AUDIT: "Requiere aval de auditor", HARD_BLOCK: "Bloqueado", PENDIENTE: "Pendiente" };

function nombreHallazgo(h) {
  if (typeof h === "string") return NOMBRE_HALLAZGO[h] || h.replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());
  const cod = String((h && h.codigo) || "");
  return (h && (h.titulo || h.nombre)) || NOMBRE_HALLAZGO[cod] || cod.replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());
}

function plural(n, singular, pluralForma) {
  const num = Number(n || 0);
  return `${NUM(0).format(num)} ${num === 1 ? singular : pluralForma}`;
}

function chipSemaforo(s) {
  return `<span class="chip s-${esc(s)}">${esc(NOMBRE_SEMAFORO[s] || s)}</span>`;
}

function esc(texto) {
  return String(texto ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function urlSegura(url) {
  if (typeof url !== "string") return "";
  const limpia = url.trim();
  if (!limpia) return "";
  try {
    const u = new URL(limpia);
    return u.protocol === "http:" || u.protocol === "https:" ? u.href : "";
  } catch {
    return "";
  }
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

/* "1.500", "1.500,5", "2,5" o "2.5" millones -> pesos como texto entero (sin errores de coma flotante). */
function millonesAPesos(texto) {
  const err = { message: "Escriba el monto en millones, por ejemplo 1500, 1.500 o 2,5" };
  let t = String(texto ?? "").trim().replace(/\s/g, "");
  if (!t) throw err;
  if (t.includes(",")) {
    const partes = t.split(",");
    if (partes.length !== 2) throw err;
    let [ent, frac] = partes;
    if (!/^\d{1,6}$/.test(frac)) throw err;
    if (ent.includes(".")) {
      if (!/^-?\d{1,3}(\.\d{3})+$/.test(ent)) throw err;
      ent = ent.replace(/\./g, "");
    } else if (!/^-?\d+$/.test(ent)) {
      throw err;
    }
    t = `${ent}.${frac}`;
  } else if (/^-?[1-9]\d{0,2}(\.\d{3})+$/.test(t)) {
    t = t.replace(/\./g, "");
  }
  if (!/^-?\d+(\.\d{1,6})?$/.test(t)) throw err;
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
    location.href = "/login";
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
  if (e.code === "HARD_BLOCK" && d.precio_base !== undefined) {
    t += `\nPrecio base ${plata(d.precio_base)}, ya reservado ${plata(d.ya_reservado)}, pedido ${plata(d.pedido)}: se pasa en ${plata(d.exceso)}`;
  }
  const etiqueta = e.code ? (NOMBRE_CODIGO_ERROR[e.code] || "Error") + ": " : "";
  return etiqueta + t;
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
      return `${esc(p.asignacion_id)} · ${esc(p.rubro_id)} ${plata(p.monto)}${p.proyecto_id ? " · proyecto " + esc(p.proyecto_id) : ""} · ${esc(corto(p.descripcion))}`;
    case "PROYECTO_REGISTRADO":
      return `${esc(p.proyecto_id)} · ${esc(p.proyecto.entidad)} · ${plata(p.proyecto.precio_base)} → ${esc(p.clasificacion.rubro_id || "sin rubro")}`;
    case "PROYECTO_ACTUALIZADO":
      return `${esc(p.proyecto_id)} · cambió ${esc(Object.keys(p.cambios).join(", ") || "la clasificación")}${p.clasificacion ? " → " + esc(p.clasificacion.rubro_id || "sin rubro") : ""}`;
    case "PROYECTOS_SINCRONIZADOS":
      return `${esc((p.fuente || {}).dataset || "archivo")} descargado ${esc(fecha((p.fuente || {}).descargado))} · ${plural(p.en_archivo, "proceso", "procesos")}: ${plural(p.registrados, "nuevo", "nuevos")}, ${plural(p.actualizados, "con cambio", "con cambios")}${p.ausentes ? `, ${NUM(0).format(p.ausentes)} ya no aparecen` : ""} <span class="hash">sha256 ${esc(String((p.fuente || {}).sha256_crudo || (p.fuente || {}).sha256 || "").slice(0, 10))}…</span>`;
    case "PROYECTO_RECLASIFICADO":
      return `${esc(p.proyecto_id)} · ${esc(p.antes || "sin rubro")} → ${esc(p.rubro_id || "sin rubro")} · ${esc(p.motivo)}`;
    case "PROVEEDOR_EVALUADO":
      return `${esc(p.razon_social)} (NIT ${esc(p.nit)}) · ${chipSemaforo(p.semaforo)}${p.riesgo ? " riesgo " + esc(p.riesgo.toLowerCase()) : ""}${p.hallazgos && p.hallazgos.length ? " · " + esc(p.hallazgos.map(nombreHallazgo).join(", ")) : ""} <span class="hash">evidencia ${esc(String(p.evidence_hash || "").slice(0, 10))}…</span>`;
    case "PROVEEDOR_POSTULADO":
      return `${esc(p.razon_social)} → ${esc(p.proyecto_id)} · puntaje ${esc(p.puntaje)}${p.requiere_aval ? ' · <span class="baja">requiere aval</span>' : ""}`;
    case "POSTULACION_AVALADA":
      return `${esc(p.razon_social || p.nit)} → ${esc(p.proyecto_id)} · <span class="${p.decision === "APROBADA" ? "" : "baja"}">${p.decision === "APROBADA" ? "avalada" : "no avalada"}</span> · ${esc(corto(p.observacion, 90))}`;
    case "CIERRE_ASIGNACION":
      return `${esc(p.asignacion_id)} facturado ${plata(p.monto_final)}${p.remanente ? ` · ${plata(p.remanente)} vuelven al cupo (${esc(p.barrido)})` : ""}`;
    default:
      return "";
  }
}

function corto(texto, n = 120) {
  const t = String(texto ?? "");
  return t.length > n ? t.slice(0, n) + "…" : t;
}

function fecha(iso) {
  return String(iso || "").replace("T", " ").slice(0, 16);
}

function chipCadena(ver) {
  return ver.ok
    ? `<span class="chip e-ACTIVE">Cadena íntegra · ${plural(ver.eventos, "evento", "eventos")}</span>`
    : `<span class="chip e-FROZEN_DEFICIT">Cadena alterada en el evento ${esc(ver.falla_en.seq)} del registro ${esc(ver.falla_en.libro)}</span>`;
}

/* ── Grupos: Gobierno territorial, Nación y Proveedores ────────────── */
const NOMBRE_GRUPO = { GOBIERNO: "Gobierno territorial", NACION: "Nación", PROVEEDOR: "Proveedores" };
const DESCRIPCION_GRUPO = {
  GOBIERNO: "Publica proyectos, reporta necesidades, adjudica sus procesos y audita el avance de los contratos",
  NACION: "Aporta recursos, aprueba topes, verifica necesidades, reserva cupo y sincroniza SECOP II",
  PROVEEDOR: "Completa la debida diligencia, se postula y, al ser adjudicado, reporta avance, estado y gasto",
};
let YO = null;

function chipGrupo(g) {
  return g ? `<span class="chip g-${esc(g)}">${esc(NOMBRE_GRUPO[g] || g)}</span>` : "";
}

/* Mientras no se sepa el grupo, no se bloquea nada: el servidor decide igual. */
function puede(operacion) {
  return !YO || !!YO.permisos[operacion];
}

function aplicarPermisos(raiz = document) {
  raiz.querySelectorAll("[data-permiso]").forEach((el) => {
    const ok = puede(el.dataset.permiso);
    el.disabled = !ok;
    el.classList.toggle("sin-permiso", !ok);
    if (!ok) el.title = `Su grupo (${YO.grupo ? NOMBRE_GRUPO[YO.grupo] : "ninguno"}) no puede hacer esto`;
  });
}

async function cargarYo() {
  YO = await api("GET", "/api/grupos/yo");
  const b = $("b-grupo");
  if (b) {
    b.textContent = YO.grupo ? NOMBRE_GRUPO[YO.grupo] : YO.admin ? "Administrador" : "Sin grupo: solo consulta";
    b.className = "badge g-" + (YO.grupo || (YO.admin ? "ADMIN" : "NA"));
    b.title = YO.grupo ? DESCRIPCION_GRUPO[YO.grupo] || (YO.grupos[YO.grupo] || {}).hace || "" : "Pida a un administrador o a la Nación que lo ponga en un grupo";
    b.hidden = false;
  }
  aplicarPermisos();
  return YO;
}
