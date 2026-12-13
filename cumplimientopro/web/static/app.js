/* ── Estado global ──────────────────────────────────────────────── */
const state = {
  tab: 'cliente',
  contrapartes: [],
  historial: [],
  listas: {},
  preseleccion: { nacional: [], internacional: [] },
  selectedListas: new Set(),
  cpActual: null,       // contraparte seleccionada
  consultaId: null,     // consulta activa
  cpEditId: null,       // para modal edición
  cpOrigen: 'nacional', // toggle en modal
  datosExtraidos: {},   // de OCR
  representantesLegales: [],  // representantes extraídos de cámara de comercio
  estadosFinancieros: null,   // datos extraídos de estados financieros
  suscripcion: null,
  esSuperadmin: false,
  modoLibre: false,
  analizando: false,    // hay un análisis (job) en curso: bloquea nuevos envíos
  enviando: false,      // hay un envío/confirmación en curso (evita doble clic / doble Enter)
  job: null,            // contexto del job en curso {jobId, consultaId, cpId, loadDiv, timer, ...}
};

/* ══════════════════════════════════════════════════════════════════
   Utilidades
   ══════════════════════════════════════════════════════════════════ */

/** Escapa texto para insertarlo en HTML (contenido o atributo entre comillas). */
function esc(v) {
  if (v === null || v === undefined) return '';
  return String(v)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/** Solo URLs relativas del propio sitio o http(s); cualquier otra cosa (javascript:, data:) se descarta. */
function safeUrl(u) {
  const s = String(u || '').trim();
  if (!s) return '';
  if (/^\/(?!\/)/.test(s) || /^https?:\/\//i.test(s)) return s;
  return '';
}

class ApiError extends Error {
  constructor(message, status, data) {
    super(message);
    this.status = status || 0;
    this.data = data || null;
  }
}

let _redirigiendoLogin = false;
function _irALogin() {
  if (_redirigiendoLogin) return;
  _redirigiendoLogin = true;
  window.location.href = '/login';
}

function _mensajePorStatus(status) {
  if (status === 429) return 'Demasiadas solicitudes, espera un momento e intenta de nuevo.';
  if (status === 413) return 'Archivo mayor a 20 MB. Reduce su tamaño e intenta de nuevo.';
  if (status === 403) return 'No tienes permiso para realizar esta acción.';
  if (status === 404) return 'No se encontró el recurso solicitado.';
  if (status >= 500) return 'Error del servidor. Intenta de nuevo en unos minutos.';
  return `Error inesperado (HTTP ${status}).`;
}

/**
 * fetch + validaciones comunes:
 *  - error de red → ApiError(status 0) con mensaje legible
 *  - 401 → redirige a /login
 *  - 429 / 413 → mensajes fijos
 *  - valida content-type antes de .json()
 * opts.json: objeto a enviar como JSON (añade cabecera y método POST por defecto).
 */
async function api(url, opts = {}) {
  const init = Object.assign({}, opts);
  if (init.json !== undefined) {
    init.method = init.method || 'POST';
    init.headers = Object.assign({ 'Content-Type': 'application/json' }, init.headers || {});
    init.body = JSON.stringify(init.json);
    delete init.json;
  }
  let res;
  try {
    res = await fetch(url, init);
  } catch (e) {
    throw new ApiError('No hay conexión con el servidor. Revisa tu red e intenta de nuevo.', 0);
  }
  if (res.status === 401) {
    _irALogin();
    throw new ApiError('Tu sesión expiró. Inicia sesión de nuevo.', 401);
  }
  const ct = (res.headers.get('content-type') || '').toLowerCase();
  let data = null;
  if (ct.includes('application/json')) {
    try { data = await res.json(); } catch (e) { data = null; }
  }
  if (!res.ok) {
    let msg;
    if (res.status === 429 || res.status === 413) msg = _mensajePorStatus(res.status);
    else msg = (data && data.error) || _mensajePorStatus(res.status);
    throw new ApiError(msg, res.status, data);
  }
  if (data === null) {
    throw new ApiError('Respuesta inesperada del servidor. Intenta de nuevo.', res.status);
  }
  return data;
}

/** Convierte un error técnico (p.ej. traceback) en una frase corta legible. */
function errorLegible(err) {
  if (!err) return '';
  let s = typeof err === 'string' ? err : (err.message || String(err));
  if (/Traceback \(most recent call last\)/.test(s)) {
    const lineas = s.split('\n').map(l => l.trim()).filter(Boolean);
    s = lineas[lineas.length - 1] || 'Error técnico';
  }
  s = s.replace(/\s+/g, ' ').trim();
  if (s.length > 220) s = s.slice(0, 217) + '…';
  return s;
}

const DOCS_ALFANUMERICOS = new Set(['PA', 'CE', 'PPT', 'PEP']);

/**
 * Normaliza un número de documento.
 *  "CC No 12.345.678" → "12345678"; "NIT 900.123.456-7" → "900123456" (sin DV).
 * Devuelve { valor } o { error }.
 */
function normalizarDocumento(raw, tipo = 'CC') {
  tipo = String(tipo || 'CC').toUpperCase();
  let s = String(raw == null ? '' : raw).trim().toUpperCase();
  if (!s) return { valor: '' };
  // Prefijo del tipo de documento ("CC", "C.C.", "NIT:", ...) seguido de separador
  s = s.replace(/^(C\.\s?C\.?|CC|C\.\s?E\.?|CE|T\.\s?I\.?|TI|NIT|PPT|PEP|PA|C[EÉ]DULA(\s+DE\s+CIUDADAN[IÍ]A)?)(?=[\s.:#°º-])[\s.:#°º-]*/, '');
  // "No", "N°", "Nro", "Número" seguido de separador (o dígito en documentos numéricos)
  const alfa = DOCS_ALFANUMERICOS.has(tipo);
  const reNo = alfa
    ? /^(N[O°º]|NRO|N[UÚ]M(ERO)?)(?=[\s.:#°º-])[\s.:#°º-]*/
    : /^(N[O°º]|NRO|N[UÚ]M(ERO)?)(?=[\s.:#°º-]|\d)[\s.:#°º-]*/;
  s = s.replace(reNo, '').trim();
  if (tipo === 'NIT') {
    const m = s.match(/^([\d.\s]+)-\s*\d$/);   // quitar dígito de verificación
    if (m) s = m[1];
  }
  let valor;
  if (alfa) {
    valor = s.replace(/[^0-9A-Z]/g, '');
  } else {
    if (/[A-Z]/.test(s)) {
      return { error: `El número de ${tipo === 'NIT' ? 'NIT' : 'documento'} debe tener solo dígitos (sin letras).` };
    }
    valor = s.replace(/\D/g, '');
  }
  if (!/^[0-9A-Z]{3,20}$/.test(valor)) {
    return { error: 'Número de documento inválido: debe tener entre 3 y 20 caracteres.' };
  }
  return { valor };
}

/** Acepta DD/MM/AAAA (también con - o .) o AAAA-MM-DD; devuelve { valor: 'DD/MM/AAAA' } o { error }. */
function normalizarFecha(raw) {
  const s = String(raw == null ? '' : raw).trim();
  if (!s) return { valor: '' };
  let d, m, y, mt;
  if ((mt = s.match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$/))) {
    y = +mt[1]; m = +mt[2]; d = +mt[3];
  } else if ((mt = s.match(/^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$/))) {
    d = +mt[1]; m = +mt[2]; y = +mt[3];
  } else {
    return { error: 'Fecha inválida. Usa el formato DD/MM/AAAA (ej. 05/03/1998).' };
  }
  const dt = new Date(y, m - 1, d);
  if (dt.getFullYear() !== y || dt.getMonth() !== m - 1 || dt.getDate() !== d) {
    return { error: 'Esa fecha no existe. Revisa día y mes (formato DD/MM/AAAA).' };
  }
  if (y < 1900 || dt > new Date()) {
    return { error: 'La fecha de expedición no puede ser futura ni anterior a 1900.' };
  }
  const p = n => String(n).padStart(2, '0');
  return { valor: `${p(d)}/${p(m)}/${y}` };
}

/** Fecha corta legible (acepta ISO o el formato RFC que devuelve jsonify). */
function fmtFecha(v) {
  if (!v) return '';
  const s = String(v);
  if (/^\d{4}-\d{2}-\d{2}/.test(s)) return s.substring(0, 10);
  const d = new Date(s);
  if (isNaN(d)) return s.substring(0, 16);
  return d.toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' });
}

const fmtCOP = n => new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 }).format(n || 0);

/* ══════════════════════════════════════════════════════════════════
   Estados de resultado (contrato: limpio | coincidencia | coincidencia_nombre
   | no_consultada | omitida). VERDE solo para "limpio".
   ══════════════════════════════════════════════════════════════════ */
const ESTADOS = {
  limpio:              { icon: '✅', texto: 'Sin coincidencias' },
  coincidencia:        { icon: '🔴', texto: 'Coincidencia' },
  coincidencia_nombre: { icon: '🟠', texto: 'Posible homónimo — revisar' },
  no_consultada:       { icon: '⚠️', texto: 'No se pudo consultar' },
  omitida:             { icon: '⏭️', texto: 'Omitida — no consultada' },
};

/** Estado de un resultado de fuente (job.resultados[]), con fallback a campos viejos. */
function estadoDe(r) {
  if (!r) return 'no_consultada';
  if (r.estado && ESTADOS[r.estado]) return r.estado;
  if (r.error) return 'no_consultada';
  if (r.status === 'error') return 'no_consultada';
  if (r.omitida) return 'omitida';
  if ((r.encontrados || 0) > 0) return 'coincidencia';
  // CIA (formato viejo): encontrados=0 pero hay países con coincidencia por nombre
  if (Array.isArray(r.paises_con_resultado) && r.paises_con_resultado.length > 0) return 'coincidencia_nombre';
  return 'limpio';
}

/** Estado de un ítem de job.progreso[]; null = todavía en curso. */
function estadoProgreso(p) {
  if (!p) return null;
  if (p.estado && ESTADOS[p.estado]) return p.estado;
  switch (p.status) {
    case 'limpio': return 'limpio';
    case 'alerta': return 'coincidencia';
    case 'error': return 'no_consultada';
    case 'omitida': return 'omitida';
    default: return (p.status && ESTADOS[p.status]) ? p.status : null;
  }
}

function textoEstado(estado, n) {
  if (estado === 'coincidencia') return n > 0 ? `${n} coincidencia(s)` : 'Coincidencia';
  return (ESTADOS[estado] || ESTADOS.no_consultada).texto;
}

/** Sujeto consultado (jurídica: empresa o representante). */
function sujetoDe(r) {
  return (r && (r.sujeto || r.representante)) || '';
}

/* Campos de un registro que se muestran, en orden y con etiqueta (BUG-09). */
const CAMPOS_REGISTRO = [
  ['nombre', 'Nombre'], ['notificacion', 'Notificación'], ['alias_coincidente', 'Alias que coincide'],
  ['coincide_por', 'Coincide por'], ['coincidencia', 'Coincidencia'], ['score', 'Puntaje'],
  ['nacionalidad', 'Nacionalidad'], ['fecha_nacimiento', 'Nacimiento'], ['programa', 'Programa'],
  ['tipo', 'Tipo'], ['cargo', 'Cargo'], ['entidad', 'Entidad'], ['fuente', 'Fuente'],
  ['id_interpol', 'ID Interpol'], ['id_ofac', 'ID OFAC'], ['url', 'Ficha'],
];

function _lineaRegistro(reg) {
  const partes = [];
  for (const [k, etiqueta] of CAMPOS_REGISTRO) {
    const v = reg[k];
    if (v === undefined || v === null || v === '' || typeof v === 'object') continue;
    partes.push(`${etiqueta}: ${v}`);
  }
  if (partes.length) return partes.join(' · ');
  // Formato desconocido: primeros campos de texto, también con su nombre
  return Object.entries(reg)
    .filter(([k, v]) => k !== 'screenshot_url' && k !== 'raw' && v && typeof v === 'string' && !v.startsWith('/'))
    .slice(0, 4).map(([k, v]) => `${k}: ${v}`).join(' · ');
}

/** Texto de evidencia de un resultado: `detalle` (contrato) y los registros con sus campos. */
function detalleDe(r) {
  const partes = r.detalle ? [String(r.detalle)] : [];
  const regs = Array.isArray(r.registros) ? r.registros : [];
  for (const reg of regs.slice(0, 3)) {
    if (!reg || typeof reg !== 'object') continue;
    if (reg.analisis) { partes.push(String(reg.analisis)); continue; }
    if (estadoDe(r) === 'limpio') continue;   // en limpio solo mostramos análisis de la fuente
    const linea = _lineaRegistro(reg);
    if (linea) partes.push(linea);
  }
  if (regs.length > 3 && estadoDe(r) !== 'limpio') partes.push(`… y ${regs.length - 3} registro(s) más en el reporte.`);
  return partes.join('\n');
}

/* ── Sidebar toggle (responsive) ────────────────────────────────── */
function toggleSidebar() {
  const sidebar = document.getElementById('sidebar');
  const overlay = document.getElementById('sidebar-overlay');
  const abierto = sidebar.classList.toggle('open');
  overlay.classList.toggle('open', abierto);
  const btn = document.getElementById('btn-hamburger');
  if (btn) btn.setAttribute('aria-expanded', abierto ? 'true' : 'false');
}

/* ── Init ───────────────────────────────────────────────────────── */
window.addEventListener('DOMContentLoaded', async () => {
  _instalarDelegacion();
  try {
    await cargarSesion();
    await cargarListas();
  } catch (e) {
    if (e.status !== 401) agregarMensajeSistema(`No se pudo cargar la sesión: ${e.message}`);
    return;
  }
  await Promise.allSettled([cargarContrapartes(), cargarHistorial(), cargarReportes()]);
  renderLists();
  actualizarControles();
});

/** Delegación de eventos: evita interpolar datos en atributos onclick. */
function _instalarDelegacion() {
  const cpList = document.getElementById('cp-list');
  if (cpList) cpList.addEventListener('click', e => {
    const del = e.target.closest('.btn-delete-cp');
    const item = e.target.closest('.cp-item');
    if (!item) return;
    const id = Number(item.dataset.id);
    if (del) { e.stopPropagation(); eliminarCP(id); return; }
    seleccionarCP(id);
  });
  if (cpList) cpList.addEventListener('keydown', e => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.classList.contains('cp-item')) {
      e.preventDefault();
      seleccionarCP(Number(e.target.dataset.id));
    }
  });
  const hist = document.getElementById('hist-list');
  if (hist) hist.addEventListener('click', e => {
    const item = e.target.closest('.hist-item');
    if (item && item.dataset.id) cargarConsulta(Number(item.dataset.id));
  });
  // BUG-17: el error de un campo se borra en cuanto se corrige, no al siguiente Guardar
  const formCP = document.getElementById('form-cp');
  if (formCP) ['input', 'change'].forEach(ev => formCP.addEventListener(ev, e => {
    const campo = e.target;
    if (!campo || !campo.id || campo.getAttribute('aria-invalid') !== 'true') return;
    campo.removeAttribute('aria-invalid');
    const err = document.getElementById(`err-${campo.id}`);
    if (err) { err.textContent = ''; err.hidden = true; }
  }));
  const mensajes = document.getElementById('messages');
  if (mensajes) mensajes.addEventListener('click', e => {
    const btn = e.target.closest('[data-accion="reintentar-fallidas"]');
    if (btn && btn.dataset.job) reintentarFallidas(btn.dataset.job, btn);
  });
  const lists = document.getElementById('lists-content');
  if (lists) lists.addEventListener('click', e => {
    const chip = e.target.closest('.list-chip');
    if (chip && chip.dataset.id) toggleLista(chip.dataset.id);
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      const modal = document.getElementById('modal-cp');
      if (modal && !modal.classList.contains('hidden')) modal.classList.add('hidden');
      const rec = document.getElementById('modal-recarga');
      if (rec) rec.remove();
    }
  });
}

/* ── Sesión ─────────────────────────────────────────────────────── */
async function cargarSesion() {
  const data = await api('/api/me');
  const u = data.usuario || {}, e = data.empresa, sub = data.suscripcion;
  document.getElementById('user-nombre').textContent = u.nombre || '';
  document.getElementById('user-rol').textContent = u.role === 'admin' ? 'Administrador' : 'Usuario';
  document.getElementById('user-initial').textContent = (u.nombre || '?')[0].toUpperCase();
  document.getElementById('empresa-nombre').textContent = e ? e.nombre : '';
  state.esSuperadmin = !!data.es_superadmin;
  state.modoLibre = !!data.modo_libre;

  // Mostrar boton admin (solo superadmin) o boton comprar plan (todos los demas)
  if (data.es_superadmin) {
    const btnAdmin = document.getElementById('btn-admin');
    if (btnAdmin) btnAdmin.style.display = '';
  } else if (!data.modo_libre) {
    const btnComprar = document.getElementById('btn-comprar');
    if (btnComprar) btnComprar.style.display = '';
  }

  // Barra de suscripción
  const bar = document.getElementById('sub-bar');
  if (bar) {
    bar.style.display = '';
    const label = document.getElementById('sub-plan-label');
    const consultas = document.getElementById('sub-consultas-label');
    const fill = document.getElementById('sub-bar-fill');
    if (data.modo_libre) {
      label.textContent = 'Acceso libre';
      label.style.color = '';
      consultas.textContent = 'Consultas sin límite';
      fill.style.width = '0%';
    } else if (sub && sub.tiene_plan) {
      label.textContent = sub.plan_nombre || 'Plan';
      label.style.color = '';
      const costoAdicional = sub.costo_consulta_adicional || 0;
      let html = `${esc(sub.usadas)}/${esc(sub.total)} consultas (${esc(sub.disponibles)} disponibles)`;
      if (sub.disponibles <= 0 && costoAdicional > 0) {
        html += ` · <a href="#" data-accion="recarga" style="color:var(--o-accent);text-decoration:underline;font-weight:600">Recargar</a>`;
      } else if (sub.disponibles <= 3 && sub.disponibles > 0 && costoAdicional > 0) {
        html += ` · <a href="#" data-accion="recarga" style="color:#fcd34d;text-decoration:underline;font-size:11px">Recargar</a>`;
      }
      consultas.innerHTML = html;
      const a = consultas.querySelector('[data-accion="recarga"]');
      if (a) a.addEventListener('click', ev => { ev.preventDefault(); mostrarModalRecarga(); });
      const pct = sub.total > 0 ? Math.round(sub.usadas / sub.total * 100) : 0;
      fill.style.width = Math.min(100, pct) + '%';
      fill.style.background = pct > 80 ? '#dc2626' : pct > 60 ? '#f59e0b' : '#00e599';
    } else {
      label.textContent = 'Sin plan activo';
      label.style.color = '#fcd34d';
      consultas.innerHTML = '<a href="/planes" style="color:var(--o-accent);text-decoration:underline;font-weight:600">Adquirir un plan</a>';
      fill.style.width = '0%';
    }
  }
  state.suscripcion = sub;
}

function logout() {
  // /logout solo cierra sesión por POST (GET muestra una confirmación)
  const f = document.createElement('form');
  f.method = 'POST';
  f.action = '/logout';
  document.body.appendChild(f);
  f.submit();
}

/* ── Recarga de Consultas ────────────────────────────────────────── */
function mostrarModalRecarga() {
  const sub = state.suscripcion;
  if (!sub || !sub.tiene_plan) {
    window.location.href = '/planes';
    return;
  }
  const costo = sub.costo_consulta_adicional || 0;
  if (costo <= 0) {
    alert('Tu plan no permite recargas de consultas adicionales.');
    return;
  }

  const prev = document.getElementById('modal-recarga');
  if (prev) prev.remove();

  const modal = document.createElement('div');
  modal.id = 'modal-recarga';
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-modal', 'true');
  modal.setAttribute('aria-labelledby', 'recarga-titulo');
  modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:9999;display:flex;align-items:center;justify-content:center;padding:12px';
  modal.innerHTML = `
    <div style="background:var(--o-surface);border-radius:16px;padding:28px;max-width:440px;width:100%;box-shadow:0 20px 60px rgba(0,0,0,.3)">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:20px">
        <h3 id="recarga-titulo" style="margin:0;font-size:18px;color:var(--o-ink)">Recargar consultas</h3>
        <button type="button" data-accion="cerrar" aria-label="Cerrar" style="background:none;border:none;font-size:22px;cursor:pointer;color:var(--o-ink-2)">&times;</button>
      </div>
      <div style="background:var(--o-surface-2);border-radius:10px;padding:14px;margin-bottom:18px;font-size:13px;color:var(--o-info)">
        <strong>Plan ${esc(sub.plan_nombre)}</strong> ·
        ${esc(sub.usadas)}/${esc(sub.total)} consultas usadas ·
        Precio por consulta: <strong>${esc(fmtCOP(costo))}</strong>
      </div>
      <div style="margin-bottom:18px">
        <label for="recarga-cantidad" style="font-size:13px;font-weight:600;color:var(--o-ink);display:block;margin-bottom:6px">¿Cuántas consultas deseas recargar?</label>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px" id="recarga-presets">
          ${[10, 25, 50, 100].map(n => `<button type="button" class="recarga-preset" data-n="${n}" style="padding:8px 16px;border:2px solid var(--o-line);border-radius:8px;background:var(--o-surface);cursor:pointer;font-weight:600;font-size:13px">${n}</button>`).join('')}
        </div>
        <div style="display:flex;align-items:center;gap:10px">
          <input type="number" id="recarga-cantidad" value="10" min="1" max="5000"
            style="width:80px;padding:8px 12px;border:2px solid var(--o-line);border-radius:8px;font-size:14px;text-align:center" />
          <span style="font-size:13px;color:var(--o-ink-2)">consultas</span>
          <span style="margin-left:auto;font-size:16px;font-weight:700;color:var(--o-ink)" id="recarga-total">${esc(fmtCOP(costo * 10))}</span>
        </div>
      </div>
      <button type="button" id="btn-recarga-pagar"
        style="width:100%;padding:14px;background:var(--o-panel);color:#fff;border:none;border-radius:10px;font-size:15px;font-weight:700;cursor:pointer">
        Pagar recarga
      </button>
      <p style="text-align:center;margin:10px 0 0;font-size:11px;color:var(--o-ink-2)">
        Se cobrará al precio de consulta adicional de tu plan vigente
      </p>
    </div>
  `;
  document.body.appendChild(modal);
  modal.addEventListener('click', e => {
    if (e.target === modal || e.target.closest('[data-accion="cerrar"]')) { modal.remove(); return; }
    const preset = e.target.closest('.recarga-preset');
    if (preset) setRecargaCantidad(Number(preset.dataset.n));
  });
  document.getElementById('recarga-cantidad').addEventListener('input', actualizarTotalRecarga);
  document.getElementById('btn-recarga-pagar').addEventListener('click', procesarRecarga);
  setRecargaCantidad(10);
}

function setRecargaCantidad(n) {
  document.getElementById('recarga-cantidad').value = n;
  document.querySelectorAll('.recarga-preset').forEach(btn => {
    const activo = Number(btn.dataset.n) === n;
    btn.style.borderColor = activo ? '#0a2540' : '#e3e8ee';
    btn.style.background = activo ? '#f0f4f8' : '#fff';
  });
  actualizarTotalRecarga();
}

function actualizarTotalRecarga() {
  const sub = state.suscripcion;
  const cantidad = parseInt(document.getElementById('recarga-cantidad').value) || 0;
  const costo = sub ? (sub.costo_consulta_adicional || 0) : 0;
  document.getElementById('recarga-total').textContent = fmtCOP(costo * cantidad);
}

async function procesarRecarga() {
  const cantidad = parseInt(document.getElementById('recarga-cantidad').value) || 0;
  if (cantidad < 1) {
    alert('Ingresa una cantidad válida');
    return;
  }
  const btn = document.getElementById('btn-recarga-pagar');
  if (btn.disabled) return;
  btn.disabled = true;
  btn.textContent = 'Procesando...';

  try {
    const data = await api('/api/recarga', { json: { cantidad } });
    if (data.mode === 'redirect' && data.payment_url) {
      window.location.href = data.payment_url;
    } else {
      const redirectUrl = encodeURIComponent(data.redirect_url);
      const wompiUrl = 'https://checkout.wompi.co/p/'
        + '?public-key=' + encodeURIComponent(data.public_key)
        + '&currency=' + encodeURIComponent(data.currency)
        + '&amount-in-cents=' + encodeURIComponent(data.amount_in_cents)
        + '&reference=' + encodeURIComponent(data.reference)
        + '&signature%3Aintegrity=' + encodeURIComponent(data.signature_integrity)
        + '&redirect-url=' + redirectUrl;
      window.location.href = wompiUrl;
    }
  } catch (e) {
    if (e.status === 401) return;
    alert(e.message || 'Error al crear la recarga');
    btn.disabled = false;
    btn.textContent = 'Pagar recarga';
  }
}

/* ── Listas ─────────────────────────────────────────────────────── */
async function cargarListas() {
  const data = await api('/api/listas');
  state.listas = data.listas || {};
  state.preseleccion = data.preseleccion || { nacional: [], internacional: [] };
}

const CAT_LABELS = {
  internacional: { label: '🌎 Internacional' },
  offshore:      { label: '🏝 Offshore' },
  colombia:      { label: '🇨🇴 Colombia' },
  eeuu:          { label: '🇺🇸 EE.UU.' },
};

function renderLists() {
  const container = document.getElementById('lists-content');
  if (!container) return;
  const bycat = {};
  for (const [id, meta] of Object.entries(state.listas)) {
    const cat = meta.cat || 'otro';
    if (!bycat[cat]) bycat[cat] = [];
    bycat[cat].push({ id, ...meta });
  }
  let html = '';
  const catOrder = ['internacional', 'offshore', 'colombia', 'eeuu', 'otro'];
  for (const cat of catOrder) {
    const items = bycat[cat];
    if (!items) continue;
    const info = CAT_LABELS[cat] || { label: cat };
    html += `<div class="lists-cat-title">${esc(info.label)}</div><div class="lists-grid">`;
    for (const item of items) {
      const sel = state.selectedListas.has(item.id);
      const cap = item.captcha ? '<span class="cap-badge">CAPTCHA</span>' : '';
      const req = Array.isArray(item.req) ? item.req : [];
      const reqTxt = req.includes('fecha_expedicion') ? 'Requiere documento y fecha de expedición'
        : req.includes('numero_documento') ? 'Requiere número de documento' : 'Búsqueda por nombre';
      html += `<button type="button" class="list-chip ${sel ? 'selected' : ''} ${item.captcha ? 'captcha' : ''}"
                    data-id="${esc(item.id)}" aria-pressed="${sel ? 'true' : 'false'}" title="${esc(reqTxt)}">
                  ${esc(item.nombre)} ${cap}
               </button>`;
    }
    html += '</div>';
  }
  container.innerHTML = html;
}

function toggleLista(id) {
  if (state.selectedListas.has(id)) {
    state.selectedListas.delete(id);
  } else {
    state.selectedListas.add(id);
  }
  renderLists();
}

/**
 * Listas seleccionadas que requieren datos que la contraparte no tiene.
 * Devuelve [{ lid, nombre, falta: ['número de documento', ...] }].
 */
function listasSinDatos(datos) {
  const out = [];
  for (const lid of state.selectedListas) {
    const meta = state.listas[lid] || {};
    const req = Array.isArray(meta.req) ? meta.req : [];
    const falta = [];
    if (req.includes('numero_documento') && !datos.numero_documento) falta.push('número de documento');
    if (req.includes('fecha_expedicion') && !datos.fecha_expedicion) falta.push('fecha de expedición');
    if (falta.length) out.push({ lid, nombre: meta.nombre || lid, falta });
  }
  return out;
}

/** Quita de la selección las listas sin datos suficientes; devuelve las quitadas. */
function depurarListasSinDatos(datos) {
  const quitadas = listasSinDatos(datos);
  for (const q of quitadas) state.selectedListas.delete(q.lid);
  if (quitadas.length) renderLists();
  return quitadas;
}

function _describirQuitadas(quitadas) {
  return quitadas.map(q => `${q.nombre} (falta ${q.falta.join(' y ')})`).join(', ');
}

function preseleccionarListas(origen) {
  const ids = state.preseleccion[origen] || state.preseleccion.nacional || [];
  state.selectedListas = new Set(ids);
  renderLists();
}

function toggleLists(forzarAbrir) {
  const panel = document.getElementById('lists-panel');
  const btn = document.getElementById('btn-toggle-lists');
  const abrir = forzarAbrir === true ? true : panel.classList.contains('hidden');
  panel.classList.toggle('hidden', !abrir);
  btn.classList.toggle('active', abrir);
  btn.setAttribute('aria-expanded', abrir ? 'true' : 'false');
}

/* ── Contrapartes ───────────────────────────────────────────────── */
async function cargarContrapartes() {
  try {
    const data = await api(`/api/contrapartes?tipo=${encodeURIComponent(state.tab)}`);
    state.contrapartes = Array.isArray(data) ? data : [];
  } catch (e) {
    if (e.status === 401) return;
    state.contrapartes = [];
    const list = document.getElementById('cp-list');
    if (list) list.innerHTML = `<div class="sidebar-empty">No se pudieron cargar: ${esc(e.message)}</div>`;
    return;
  }
  renderContrapartes();
}

function renderContrapartes() {
  const list = document.getElementById('cp-list');
  if (!state.contrapartes.length) {
    list.innerHTML = `<div class="sidebar-empty">Sin ${state.tab === 'cliente' ? 'clientes' : 'proveedores'} aún</div>`;
    return;
  }
  list.innerHTML = state.contrapartes.map(cp => {
    const nombre = cp.nombre || '';
    const initial = (nombre[0] || '?').toUpperCase();
    const meta = cp.tipo_persona === 'juridica' ? 'Empresa' : 'Natural';
    const origenLabel = cp.origen === 'internacional' ? '· Internacional' : '';
    const isActive = state.cpActual && state.cpActual.id === cp.id ? 'active' : '';
    return `<div class="cp-item ${isActive}" data-id="${Number(cp.id)}" role="button" tabindex="0" aria-label="Seleccionar ${esc(nombre)}">
      <div class="cp-avatar" aria-hidden="true">${esc(initial)}</div>
      <div class="cp-info">
        <div class="cp-nombre">${esc(nombre)}</div>
        <div class="cp-meta">${meta} ${origenLabel}</div>
      </div>
      <button type="button" class="btn-delete-cp" title="Eliminar contraparte" aria-label="Eliminar ${esc(nombre)}">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          <path d="M3 6h18M19 6v14a2 2 0 01-2 2H7a2 2 0 01-2-2V6m3 0V4a2 2 0 012-2h4a2 2 0 012 2v2"/>
        </svg>
      </button>
    </div>`;
  }).join('');
}

async function eliminarCP(id) {
  const cp = state.contrapartes.find(c => c.id === id);
  const nombre = cp ? cp.nombre : '';
  if (state.job && state.job.cpId === id) {
    alert('Hay un análisis en curso para esta contraparte. Espera a que termine antes de eliminarla.');
    return;
  }
  if (!confirm(`¿Eliminar "${nombre}"?\nEsta acción no se puede deshacer.`)) return;
  try {
    await api(`/api/contrapartes/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (state.cpActual && state.cpActual.id === id) {
      state.cpActual = null;
      state.consultaId = null;
      document.getElementById('chat-title').textContent = 'Selecciona una contraparte';
      document.getElementById('chat-subtitle').textContent = 'para iniciar un análisis de cumplimiento';
      document.getElementById('origen-badge').style.display = 'none';
      document.getElementById('btn-editar-cp').style.display = 'none';
      document.getElementById('messages').innerHTML = '';
      const w = _welcomeEl();
      if (w) w.style.display = '';
    }
    await cargarContrapartes();
  } catch (e) {
    if (e.status === 401) return;
    alert('No se pudo eliminar la contraparte: ' + e.message);
  }
}

function _welcomeEl() {
  let w = document.getElementById('welcome');
  if (!w) {
    w = document.createElement('div');
    w.className = 'welcome-state';
    w.id = 'welcome';
    w.innerHTML = `<div class="welcome-icon"><svg viewBox="0 0 24 24"><path d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4"/></svg></div>
      <h3>Due Diligence Inteligente</h3>
      <p>Selecciona un cliente o proveedor para iniciar un análisis de listas restrictivas con IA</p>`;
    document.getElementById('messages').appendChild(w);
  }
  return w;
}

function setTab(tab) {
  state.tab = tab;
  document.querySelectorAll('.tab-btn').forEach((b, i) => {
    const activo = (i === 0 && tab === 'cliente') || (i === 1 && tab === 'proveedor');
    b.classList.toggle('active', activo);
    b.setAttribute('aria-selected', activo ? 'true' : 'false');
  });
  cargarContrapartes();
}

function _esJuridica(cp) {
  return !!cp && (cp.tipo_persona === 'juridica' || cp.tipo_persona === 'Jurídica' || cp.tipo_persona === 'juridico');
}

function _mensajeInicioCP(cp, prefijo, quitadas) {
  let txt = `${prefijo} **${cp.nombre}**\n` +
    `Tipo: ${_esJuridica(cp) ? 'Persona Jurídica' : 'Persona Natural'} · ${cp.origen === 'internacional' ? 'Internacional' : 'Nacional'}\n` +
    `${cp.numero_documento ? 'Doc: ' + (cp.tipo_documento || '') + ' ' + cp.numero_documento : 'Sin documento registrado'}` +
    `${cp.fecha_expedicion ? ' · Expedición: ' + cp.fecha_expedicion : ''}\n\n` +
    `Para analizar: revisa las listas con el botón 📋 y presiona Enviar (➤) con la caja vacía o escribe «analizar». Antes de iniciar verás el costo y deberás confirmar.`;
  if (quitadas && quitadas.length) {
    txt += `\n\n⚠️ Se deseleccionaron ${quitadas.length} lista(s) porque faltan datos: ${_describirQuitadas(quitadas)}. Edita la contraparte (✏️) para agregarlos.`;
  }
  return txt;
}

/** Si hay un análisis en curso para esta contraparte, vuelve a mostrar su panel de progreso. */
function _reanexarProgresoSiAplica() {
  const ctx = state.job;
  if (ctx && !ctx.finalizado && state.cpActual && state.cpActual.id === ctx.cpId && ctx.loadDiv) {
    document.getElementById('messages').appendChild(ctx.loadDiv);
    scrollForce();
  }
}

async function seleccionarCP(id) {
  const cp = state.contrapartes.find(c => c.id === id);
  if (!cp) return;
  state.cpActual = cp;
  try {
    const sidebar = document.getElementById('sidebar');
    const overlay = document.getElementById('sidebar-overlay');
    if (sidebar) sidebar.classList.remove('open');
    if (overlay) overlay.classList.remove('open');
  } catch (e) { console.warn('[seleccionarCP] sidebar:', e); }

  try { renderContrapartes(); } catch (e) { console.warn('[seleccionarCP] renderContrapartes:', e); }
  try { actualizarHeader(cp); } catch (e) { console.warn('[seleccionarCP] header:', e); }
  let quitadas = [];
  try {
    preseleccionarListas(cp.origen);
    if (!_esJuridica(cp)) quitadas = depurarListasSinDatos(cp);
  } catch (e) { console.warn('[seleccionarCP] listas:', e); }

  state.representantesLegales = [];
  state.estadosFinancieros = null;
  state._repsConfirmados = false;
  state.consultaId = null;
  try {
    const welcome = document.getElementById('welcome');
    if (welcome) welcome.style.display = 'none';
    const msgs = document.getElementById('messages');
    if (msgs) msgs.innerHTML = '';
  } catch (e) { console.warn('[seleccionarCP] reset UI:', e); }

  try {
    agregarMensajeSistema(_mensajeInicioCP(cp, 'Nueva consulta iniciada para', quitadas));
  } catch (e) { console.warn('[seleccionarCP] mensaje sistema:', e); }

  if (_esJuridica(cp)) {
    try { _mostrarSugerenciaCamara(); } catch (e) { console.warn('[seleccionarCP] sug. cámara:', e); }
    try { _mostrarSugerenciaEstadosFinancieros(); } catch (e) { console.warn('[seleccionarCP] sug. EEFF:', e); }
  }
  _reanexarProgresoSiAplica();

  // La consulta se crea al primer mensaje o análisis (enviarMensaje), no al hacer clic:
  // antes cada clic creaba una consulta vacía e inflaba el historial (BUG-08).
  state.consultaId = null;

  try { await cargarHistorial(); } catch (e) { console.warn('[seleccionarCP] historial:', e); }
  const btn = document.getElementById('btn-editar-cp');
  if (btn) btn.style.display = '';
  actualizarControles();
}

function actualizarHeader(cp) {
  document.getElementById('chat-title').textContent = cp.nombre;
  document.getElementById('chat-subtitle').textContent =
    `${_esJuridica(cp) ? 'Empresa' : 'Persona natural'} · ${cp.tipo_documento || ''} ${cp.numero_documento || ''} · ${cp.origen || ''}`;
  const badge = document.getElementById('origen-badge');
  badge.textContent = cp.origen === 'internacional' ? '🌎 Internacional' : '🇨🇴 Nacional';
  badge.className = `header-badge ${cp.origen === 'internacional' ? 'internacional' : 'nacional'}`;
  badge.style.display = '';
}

/* ── Historial ──────────────────────────────────────────────────── */
async function cargarHistorial() {
  try {
    const data = await api('/api/consultas');
    state.historial = Array.isArray(data) ? data : [];
  } catch (e) {
    if (e.status !== 401) console.warn('[historial]', e);
    return;
  }
  renderHistorial();
}

function renderHistorial() {
  const list = document.getElementById('hist-list');
  if (!state.historial.length) {
    list.innerHTML = '<div class="sidebar-empty">Ninguna aún</div>';
    return;
  }
  list.innerHTML = state.historial.slice(0, 15).map(c => {
    const titulo = c.titulo || c.contraparte_nombre || 'Consulta';
    const fecha = fmtFecha(c.updated_at);
    const isActive = state.consultaId === c.id ? 'active' : '';
    return `<button type="button" class="hist-item ${isActive}" data-id="${Number(c.id)}">
      <div class="hist-title">${esc(titulo)}</div>
      <div class="hist-date">${esc(fecha)}</div>
    </button>`;
  }).join('');
}

async function cargarConsulta(id) {
  let data;
  try {
    data = await api(`/api/consultas/${encodeURIComponent(id)}`);
  } catch (e) {
    if (e.status !== 401) agregarMensajeSistema(`No se pudo abrir la consulta: ${e.message}`);
    return;
  }

  state.consultaId = id;
  state.cpActual = data.contraparte;
  state.representantesLegales = [];
  state.estadosFinancieros = null;
  state._repsConfirmados = false;

  if (data.contraparte) {
    try { actualizarHeader(data.contraparte); } catch (e) {}
    try {
      preseleccionarListas(data.contraparte.origen);
      if (!_esJuridica(data.contraparte)) depurarListasSinDatos(data.contraparte);
    } catch (e) {}
    const btn = document.getElementById('btn-editar-cp');
    if (btn) btn.style.display = '';
  }

  const welcome = document.getElementById('welcome');
  if (welcome) welcome.style.display = 'none';
  const msgs = document.getElementById('messages');
  if (msgs) msgs.innerHTML = '';

  const mensajes = Array.isArray(data.mensajes) ? data.mensajes : [];
  if (mensajes.length === 0 && data.contraparte) {
    const cp = data.contraparte;
    try { agregarMensajeSistema(_mensajeInicioCP(cp, 'Consulta para')); } catch (e) {}
    if (_esJuridica(cp)) {
      try { _mostrarSugerenciaCamara(); } catch (e) {}
      try { _mostrarSugerenciaEstadosFinancieros(); } catch (e) {}
    }
  } else {
    let listasPedidas = null;   // del último "Análisis solicitado…" (metadata.listas)
    for (const m of mensajes) {
      try {
        let meta = m.metadata;
        if (typeof meta === 'string') { try { meta = JSON.parse(meta); } catch (e) { meta = null; } }
        if (m.rol === 'user' && meta && Array.isArray(meta.listas)) listasPedidas = meta.listas;
        if (m.rol === 'assistant' && meta && Array.isArray(meta.resultados) && meta.resultados.length) {
          _renderResultados({ resultados: meta.resultados, resumen: m.contenido, job_id: meta.job_id,
                              status: meta.status || 'done', listas: meta.listas || listasPedidas },
                            { guardado: true, fecha: m.created_at });
        } else {
          _renderMsg(m.rol, m.contenido || '', m.created_at);
        }
      } catch (e) { console.warn('[cargarConsulta] msg:', e); }
    }
  }
  _reanexarProgresoSiAplica();
  scrollForce();
  renderHistorial();
  renderContrapartes();
  actualizarControles();
}

/* ── Chat mensajes ──────────────────────────────────────────────── */
function agregarMensajeSistema(texto) {
  _renderMsg('system', texto);
  scrollBottom();
}

function _renderMsg(rol, contenido, fecha) {
  const msgs = document.getElementById('messages');
  const div = document.createElement('div');
  const rolSeguro = ['user', 'assistant', 'system'].includes(rol) ? rol : 'system';
  div.className = `msg ${rolSeguro}`;
  div.innerHTML = `<div class="msg-bubble">${_formatearTexto(contenido)}</div><div class="msg-time">${_hora(fecha)}</div>`;
  msgs.appendChild(div);
  return div;
}

/** Escapa y aplica un markdown mínimo (**negrita**, *cursiva*, `código`, saltos de línea). */
function _formatearTexto(texto) {
  return esc(texto == null ? '' : String(texto))
    .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>')
    .replace(/`([^`\n]*)`/g, '<code>$1</code>')
    .replace(/\n/g, '<br>');
}

/** Hora de un mensaje: la de creación si se conoce (BUG-07); si no, la actual. */
function _hora(fecha) {
  const d = fecha ? new Date(fecha) : new Date();
  return (isNaN(d) ? new Date() : d).toLocaleTimeString('es-CO', { hour: '2-digit', minute: '2-digit' });
}

function scrollBottom() {
  const el = document.getElementById('messages');
  const nearBottom = (el.scrollHeight - el.scrollTop - el.clientHeight) < 150;
  if (nearBottom) el.scrollTop = el.scrollHeight;
}
function scrollForce() {
  const el = document.getElementById('messages');
  el.scrollTop = el.scrollHeight;
}

/** Habilita/deshabilita botón Enviar y caja de texto según el estado. */
function actualizarControles() {
  const btn = document.getElementById('btn-send');
  const input = document.getElementById('chat-input');
  const ocupado = state.analizando || state.enviando;
  if (btn) {
    btn.disabled = ocupado;
    btn.title = state.analizando ? 'Hay un análisis en curso' : 'Enviar (Enter)';
    btn.setAttribute('aria-busy', ocupado ? 'true' : 'false');
  }
  if (input) {
    const angosto = window.matchMedia && window.matchMedia('(max-width: 480px)').matches;
    input.placeholder = state.analizando
      ? (angosto ? 'Análisis en curso…' : 'Análisis en curso… espera a que termine')
      : (angosto ? 'Escribe «analizar» o pulsa ➤' : 'Escribe «analizar» o presiona Enviar para consultar las listas seleccionadas');
  }
}

function _avisoAnalisisEnCurso() {
  const ctx = state.job;
  const quien = ctx && ctx.cpNombre ? ` para «${ctx.cpNombre}»` : '';
  agregarMensajeSistema(`Ya hay un análisis en curso${quien}. Espera a que termine antes de iniciar otro (evita cobros dobles).`);
}

/* ── Enviar mensaje ─────────────────────────────────────────────── */
const RE_COMANDO_ANALISIS = /^\s*(analiz|analis|busca|buscar|consulta|consultar|verifica|verificar)/i;

async function enviarMensaje() {
  if (state.analizando) { _avisoAnalisisEnCurso(); return; }
  if (state.enviando) return;
  const input = document.getElementById('chat-input');
  const texto = input.value.trim();

  if (!state.cpActual) {
    if (!texto) { abrirModalCP(); return; }
    agregarMensajeSistema('Primero selecciona una contraparte en la barra lateral o crea una con «Agregar contraparte».');
    return;
  }

  state.enviando = true;
  actualizarControles();
  try {
    const esAnalizar = !texto || RE_COMANDO_ANALISIS.test(texto);

    if (texto) {
      _renderMsg('user', texto);
      input.value = '';
      autoResize(input);
      scrollBottom();
    }

    if (!state.consultaId) {
      try {
        const d = await api('/api/consultas', {
          json: { contraparte_id: state.cpActual.id, titulo: _tituloConsulta(state.cpActual),
                  listas: Array.from(state.selectedListas) }
        });
        state.consultaId = d.id;
      } catch (e) {
        if (e.status === 401) return;
        console.warn('[enviarMensaje] crear consulta:', e);
      }
    }

    if (esAnalizar) {
      await iniciarAnalisis();
      return;
    }

    // Mensaje libre: se guarda en la consulta, pero el chat no responde preguntas.
    if (state.consultaId) {
      try {
        await api(`/api/consultas/${encodeURIComponent(state.consultaId)}/mensajes`, {
          json: { rol: 'user', contenido: texto }
        });
      } catch (e) {
        if (e.status === 401) return;
        console.warn('[enviarMensaje] guardar mensaje:', e);
      }
    }
    agregarMensajeSistema(
      'Este panel no responde preguntas en texto libre; tu nota quedó guardada en la consulta.\n\n' +
      '**Para lanzar un análisis:**\n' +
      '1. Revisa las listas con el botón 📋 (las seleccionadas aparecen en azul).\n' +
      '2. Presiona Enviar (➤) con la caja vacía, o escribe «analizar».\n' +
      '3. Confirma el costo en consultas que te mostraremos antes de iniciar.'
    );
  } finally {
    state.enviando = false;
    actualizarControles();
  }
}

/** Datos de la contraparte que se envían al análisis (normalizados). */
function _datosAnalisis(cp) {
  const tipo = cp.tipo_documento || 'CC';
  const doc = normalizarDocumento(cp.numero_documento || '', tipo);
  const fecha = normalizarFecha(cp.fecha_expedicion || '');
  const nit = normalizarDocumento(cp.nit || '', 'NIT');
  const errores = [doc.error, fecha.error, nit.error && `NIT: ${nit.error}`].filter(Boolean);
  return {
    errores,
    datos: {
      nombre: cp.nombre,
      numero_documento: doc.valor || '',
      tipo_documento: tipo,
      fecha_expedicion: fecha.valor || '',
      nit: nit.valor || '',
      origen: cp.origen || 'nacional',
      tipo_persona: cp.tipo_persona || 'natural',
    },
  };
}

async function iniciarAnalisis() {
  if (state.analizando) { _avisoAnalisisEnCurso(); return; }
  const cp = state.cpActual;
  if (!cp) { agregarMensajeSistema('Selecciona una contraparte primero.'); return; }

  const { datos, errores } = _datosAnalisis(cp);
  if (errores.length) {
    agregarMensajeSistema(`Los datos registrados de la contraparte no son válidos: ${errores.join(' ')} Corrígelos con ✏️ (editar) antes de analizar.`);
    return;
  }

  // Representantes: si el usuario no presionó "Confirmar", usar la selección actual del DOM.
  if (state.representantesLegales && state.representantesLegales.length > 0 && !state._repsConfirmados) {
    state.representantesLegales.forEach((rep, idx) => {
      const inp = document.getElementById(`rep-fechaexp-${idx}`);
      if (inp && inp.value.trim()) {
        const f = normalizarFecha(inp.value);
        if (f.valor) rep.fecha_expedicion = f.valor;
      }
    });
    const selAuto = state.representantesLegales.filter((_, idx) => {
      const chk = document.getElementById(`rep-check-${idx}`);
      return chk ? chk.checked : true;
    });
    if (selAuto.length > 0) state.representantesLegales = selAuto;
    state._repsConfirmados = true;
  }
  const reps = (state.representantesLegales || []).filter(r => r && r.nombre);
  const conReps = reps.length > 0;

  // Listas que requieren documento/fecha que la contraparte no tiene → avisar y deseleccionar
  let quitadas = [];
  if (!conReps) {
    quitadas = depurarListasSinDatos(datos);
    if (quitadas.length) {
      agregarMensajeSistema(`⚠️ Se deseleccionaron ${quitadas.length} lista(s) porque faltan datos de la contraparte: ${_describirQuitadas(quitadas)}. Edita la contraparte (✏️) para incluirlas.`);
    }
  }
  if (state.selectedListas.size === 0) {
    agregarMensajeSistema('Selecciona al menos una lista con el botón 📋 para analizar.');
    toggleLists(true);
    return;
  }

  // Cupo actualizado antes de confirmar
  try { await cargarSesion(); } catch (e) { if (e.status === 401) return; }
  const sub = state.suscripcion || {};
  const costo = conReps ? reps.length : 1;
  if (!state.esSuperadmin && !state.modoLibre) {
    if (!sub.tiene_plan) {
      agregarMensajeSistema('Necesitas un plan activo para realizar consultas. Puedes adquirirlo en la sección **Planes**.');
      return;
    }
    if ((sub.disponibles || 0) < costo) {
      agregarMensajeSistema(`No tienes suficientes consultas: este análisis requiere ${costo} y tienes ${sub.disponibles || 0} disponible(s).`);
      if ((sub.costo_consulta_adicional || 0) > 0) _mostrarSugerenciaRecarga();
      return;
    }
  }

  const nListas = state.selectedListas.size;
  const lineas = [
    `Vas a analizar a «${cp.nombre}» en ${nListas} lista(s)` +
      (conReps ? ` — ${reps.length} representante(s) legal(es): ${reps.map(r => r.nombre).join(', ')}.` : '.'),
    '',
    state.esSuperadmin || state.modoLibre
      ? (state.modoLibre ? 'Acceso libre: este análisis no descuenta consultas.'
                         : 'Cuenta administradora: este análisis no descuenta consultas.')
      : `Costo: ${costo} consulta(s) de tu plan (disponibles: ${sub.disponibles}).`,
  ];
  if (quitadas.length) lineas.push('', `No se consultarán por falta de datos: ${_describirQuitadas(quitadas)}.`);
  // BUG-18: modal propio con el desglose de listas (antes window.confirm).
  // El aviso de cancelación es solo de interfaz y no se guarda en la consulta (no es parte del análisis).
  const nombresListas = Array.from(state.selectedListas).map(l => (state.listas[l] || {}).nombre || l);
  const ok = await confirmarModal({
    titulo: 'Confirmar análisis',
    lineas: lineas.filter(Boolean),
    detalle: nombresListas,
    aceptar: 'Iniciar análisis',
  });
  if (!ok) {
    agregarMensajeSistema('Análisis cancelado. No se descontó ninguna consulta.');
    return;
  }
  if (state.analizando) { _avisoAnalisisEnCurso(); return; }

  // ── A partir de aquí: un solo job, bloqueado contra doble envío ──
  state.analizando = true;
  actualizarControles();

  const ctx = {
    jobId: null,
    consultaId: state.consultaId,
    cpId: cp.id,
    cpNombre: cp.nombre,
    listas: Array.from(state.selectedListas),
    nReps: reps.length,
    fails: 0,
    timer: null,
    finalizado: false,
    loadDiv: null,
  };

  const loadingMsg = conReps
    ? `Analizando ${reps.length} representante(s) en ${nListas} lista(s)...`
    : `Consultando ${nListas} lista(s) para ${cp.nombre}...`;
  // Persona natural: un ítem por lista. Jurídica: los ítems llegan del servidor (por representante).
  ctx.loadDiv = _crearBloqueCarga(loadingMsg, conReps ? [] : ctx.listas);
  scrollForce();

  const payload = { listas: ctx.listas, datos, consulta_id: ctx.consultaId };
  if (conReps) payload.representantes_legales = reps;
  if (state.estadosFinancieros) payload.estados_financieros = state.estadosFinancieros;

  let data;
  try {
    data = await api('/api/analizar', { json: payload });
  } catch (e) {
    ctx.loadDiv.remove();
    state.analizando = false;
    actualizarControles();
    if (e.status === 401) return;
    agregarMensajeSistema(e.message || 'Error al iniciar el análisis. Intenta de nuevo.');
    if (e.status === 403 && state.suscripcion && state.suscripcion.costo_consulta_adicional > 0) {
      _mostrarSugerenciaRecarga();
    }
    return;
  }
  if (!data.job_id) {
    ctx.loadDiv.remove();
    state.analizando = false;
    actualizarControles();
    agregarMensajeSistema('El servidor no devolvió un identificador de análisis. Intenta de nuevo.');
    return;
  }

  ctx.jobId = data.job_id;
  state.job = ctx;
  cargarSesion().catch(() => {});   // refresca contador de consultas
  _programarPoll(ctx, 1500);
}

/** Modal de confirmación accesible (reemplaza window.confirm). Resuelve true/false. */
function confirmarModal({ titulo, lineas = [], detalle = [], aceptar = 'Aceptar', cancelar = 'Cancelar' }) {
  return new Promise(resolve => {
    const previo = document.activeElement;
    const ov = document.createElement('div');
    ov.className = 'modal-overlay';
    ov.innerHTML = `<div class="modal modal-confirmar" role="dialog" aria-modal="true" aria-labelledby="conf-titulo">
      <div class="modal-header"><h2 class="modal-title" id="conf-titulo">${esc(titulo)}</h2></div>
      <div class="modal-body">
        ${lineas.map(l => `<p class="conf-linea">${esc(l)}</p>`).join('')}
        ${detalle.length ? `<details class="conf-detalle"><summary>Listas a consultar (${detalle.length})</summary>
          <ul>${detalle.map(d => `<li>${esc(d)}</li>`).join('')}</ul></details>` : ''}
        <div class="conf-acciones">
          <button type="button" class="btn-secundario" data-r="0">${esc(cancelar)}</button>
          <button type="button" class="btn-primario" data-r="1">${esc(aceptar)}</button>
        </div>
      </div>
    </div>`;
    const cerrar = r => {
      document.removeEventListener('keydown', onKey, true);
      ov.remove();
      if (previo && previo.focus) previo.focus();
      resolve(r);
    };
    const onKey = e => { if (e.key === 'Escape') { e.stopPropagation(); cerrar(false); } };
    ov.addEventListener('click', e => {
      if (e.target === ov) return cerrar(false);
      const b = e.target.closest('[data-r]');
      if (b) cerrar(b.dataset.r === '1');
    });
    document.addEventListener('keydown', onKey, true);
    document.body.appendChild(ov);
    ov.querySelector('[data-r="1"]').focus();
  });
}

/** Burbuja de progreso de un análisis; listas = ítems iniciales "En espera…". */
function _crearBloqueCarga(titulo, listas) {
  const msgs = document.getElementById('messages');
  const loadDiv = document.createElement('div');
  loadDiv.className = 'msg assistant msg-loading';
  loadDiv.setAttribute('aria-live', 'polite');
  loadDiv.innerHTML = `<div class="msg-bubble">
    <div class="loading-titulo">${esc(titulo)}</div>
    <div class="overall-progress">
      <div class="overall-bar-wrap" role="progressbar" aria-label="Progreso del análisis" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
        <div class="overall-bar-fill" data-rol="bar" style="width:0%"></div>
      </div>
      <span class="overall-pct" data-rol="pct">0%</span>
    </div>
    <div class="poll-nota" data-rol="nota" hidden></div>
    <div class="progress-list" data-rol="lista"></div>
  </div>`;
  msgs.appendChild(loadDiv);
  const progList = loadDiv.querySelector('[data-rol="lista"]');
  for (const lid of listas) {
    const meta = state.listas[lid] || {};
    progList.appendChild(_crearItemProgreso(lid, meta.nombre || lid, false, 'En espera...'));
  }
  return loadDiv;
}

/** BUG-04: vuelve a consultar solo las fuentes no consultadas de un análisis terminado. */
async function reintentarFallidas(jobId, btn) {
  if (state.analizando) { _avisoAnalisisEnCurso(); return; }
  if (!state.cpActual) return;
  if (btn) btn.disabled = true;
  state.analizando = true;
  actualizarControles();
  let data;
  try {
    data = await api(`/api/job/${encodeURIComponent(jobId)}/reintentar`, { method: 'POST' });
  } catch (e) {
    state.analizando = false;
    actualizarControles();
    if (btn) btn.disabled = false;
    if (e.status !== 401) agregarMensajeSistema(e.message || 'No se pudo reintentar.');
    return;
  }
  const cp = state.cpActual;
  const ctx = {
    jobId: data.job_id, consultaId: state.consultaId, cpId: cp.id, cpNombre: cp.nombre,
    listas: [], nReps: 0, fails: 0, timer: null, finalizado: false, loadDiv: null,
  };
  ctx.loadDiv = _crearBloqueCarga(`Reintentando las fuentes fallidas de ${cp.nombre}...`, []);
  scrollForce();
  state.job = ctx;
  _programarPoll(ctx, 1500);
}

/** Título de una consulta, con fecha y hora para distinguirla en el historial (BUG-08). */
function _tituloConsulta(cp) {
  const ahora = new Date().toLocaleString('es-CO', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
  return `Análisis: ${cp.nombre} · ${ahora}`;
}

/* ── Polling (un solo temporizador por job, encadenado, sin solapes) ── */
function _programarPoll(ctx, ms) {
  clearTimeout(ctx.timer);
  ctx.timer = setTimeout(async () => {
    ctx.timer = null;
    if (ctx.finalizado) return;
    let seguir;
    try {
      seguir = await pollJob(ctx);
    } catch (e) {
      console.error('Poll error:', e);
      seguir = !ctx.finalizado;
    }
    if (seguir && !ctx.finalizado) _programarPoll(ctx, 3000);
  }, ms);
}

function _finalizarJob(ctx) {
  ctx.finalizado = true;
  clearTimeout(ctx.timer);
  ctx.timer = null;
  if (state.job === ctx) state.job = null;
  state.analizando = false;
  actualizarControles();
}

function _setNotaPoll(ctx, texto) {
  const nota = ctx.loadDiv && ctx.loadDiv.querySelector('[data-rol="nota"]');
  if (!nota) return;
  nota.textContent = texto || '';
  nota.hidden = !texto;
}

/** Devuelve true si hay que seguir consultando. */
async function pollJob(ctx) {
  let job;
  try {
    job = await api(`/api/job/${encodeURIComponent(ctx.jobId)}`);
  } catch (e) {
    if (e.status === 401) { _finalizarJob(ctx); return false; }   // api() ya redirige a /login
    if (e.status === 404 || e.status === 403) {
      _finalizarJob(ctx);
      if (ctx.loadDiv) ctx.loadDiv.remove();
      agregarMensajeSistema('No se encontró el análisis en el servidor. Revisa «Reportes generados» o vuelve a lanzarlo.');
      return false;
    }
    ctx.fails += 1;
    console.warn(`Poll falló (${e.status || 'red'}), intento ${ctx.fails}`);
    if (ctx.fails >= 40) {
      _finalizarJob(ctx);
      if (ctx.loadDiv) ctx.loadDiv.remove();
      agregarMensajeSistema('No pudimos obtener el estado del análisis (conexión o servidor no disponibles). ' +
        'Puede seguir procesándose: revisa «Reportes generados» en unos minutos antes de lanzarlo de nuevo.');
      return false;
    }
    _setNotaPoll(ctx, e.status === 429 ? 'Servidor ocupado, reintentando…' : 'Conexión inestable, reintentando…');
    return true;
  }
  ctx.fails = 0;
  _setNotaPoll(ctx, '');
  _actualizarProgreso(ctx, job);

  if (job.status === 'done' || job.status === 'error') {
    _finalizarJob(ctx);
    await _terminarAnalisis(ctx, job);
    return false;
  }
  return true;
}

function _crearItemProgreso(clave, nombre, esSeparador, logInicial) {
  const item = document.createElement('div');
  item.className = esSeparador ? 'progress-item progress-separator' : 'progress-item';
  item.dataset.prog = clave;
  item.innerHTML = `<div class="progress-dot buscando" data-rol="dot" aria-hidden="true"></div>
    <div class="progress-info">
      <span class="progress-nombre">${esc(nombre)}</span>
      <div class="source-bar-wrap"><div class="source-bar-fill buscando" data-rol="sfill"></div></div>
      <span class="progress-log" data-rol="log">${esc(logInicial || '')}</span>
    </div>`;
  return item;
}

function _calcularAvance(ctx, job) {
  if (job.status === 'done' || job.status === 'error') return { pct: 100, hechas: null, total: null };
  const progreso = Array.isArray(job.progreso) ? job.progreso : [];
  const total = Number(job.total_listas) || 0;
  if (total > 0) {
    const hechas = Number(job.completadas) || progreso.filter(p => !p.es_separador && estadoProgreso(p)).length;
    const pct = Number.isFinite(job.porcentaje) && job.porcentaje > 0 ? job.porcentaje : Math.round(hechas / total * 100);
    return { pct: Math.min(99, pct), hechas, total };
  }
  // Jurídica sin total_listas (servidor viejo) → contar por sujeto (_emp, _rep0, _rep1…)
  const nListas = ctx.listas.length || 1;
  if (ctx.nReps > 0) {
    const seps = progreso.filter(p => p.es_separador);
    const nSujetos = Math.max(ctx.nReps + (seps.some(p => p.lista === '_emp') ? 1 : 0), seps.length);
    const totalEst = nSujetos * nListas;
    let hechas = 0;
    for (const sep of seps) {
      const clave = String(sep.lista || '');
      if (estadoProgreso(sep)) { hechas += nListas; continue; }
      let pref = null, m;
      if (clave === '_emp') pref = 'emp_';
      else if ((m = clave.match(/^_rep_?(\d+)$/))) pref = `rep${m[1]}_`;
      hechas += progreso.filter(p => !p.es_separador && pref && String(p.lista).startsWith(pref) && estadoProgreso(p)).length;
    }
    hechas = Math.min(hechas, totalEst);
    return { pct: Math.min(99, Math.round(hechas / totalEst * 100)), hechas, total: totalEst };
  }
  const items = progreso.filter(p => !p.es_separador);
  const hechas = items.filter(p => estadoProgreso(p)).length;
  const tot = Math.max(items.length, nListas);
  return { pct: Math.min(99, Math.round(hechas / tot * 100)), hechas, total: tot };
}

function _textoFinalSeparador(estado) {
  switch (estado) {
    case 'limpio': return 'Sin hallazgos';
    case 'coincidencia': return 'Con coincidencias — revisar';
    case 'coincidencia_nombre': return 'Posibles homónimos — revisar';
    case 'no_consultada': return 'Incompleto: hay fuentes que no se pudieron consultar';
    case 'omitida': return 'Omitido';
    default: return '';
  }
}

function _actualizarProgreso(ctx, job) {
  const root = ctx.loadDiv;
  if (!root) return;
  const av = _calcularAvance(ctx, job);
  const bar = root.querySelector('[data-rol="bar"]');
  const pctLabel = root.querySelector('[data-rol="pct"]');
  const wrap = root.querySelector('.overall-bar-wrap');
  if (bar) bar.style.width = av.pct + '%';
  if (wrap) wrap.setAttribute('aria-valuenow', String(av.pct));
  if (pctLabel) pctLabel.textContent = av.total ? `${av.pct}% — ${av.hechas}/${av.total}` : `${av.pct}%`;

  const progList = root.querySelector('[data-rol="lista"]');
  const progreso = Array.isArray(job.progreso) ? job.progreso : [];
  const resultados = Array.isArray(job.resultados) ? job.resultados : [];

  for (const p of progreso) {
    const clave = String(p.lista || '');
    let item = progList ? progList.querySelector(`[data-prog="${CSS.escape(clave)}"]`) : null;
    if (!item && progList) {
      item = _crearItemProgreso(clave, p.nombre || clave, !!p.es_separador, '');
      progList.appendChild(item);
    }
    if (!item) continue;

    const estado = estadoProgreso(p);
    const terminado = !!estado;
    const isCached = typeof p.log === 'string' && /cache/i.test(p.log);

    const enCola = !terminado && p.status === 'en_cola';
    const dot = item.querySelector('[data-rol="dot"]');
    if (dot) dot.className = `progress-dot ${terminado ? estado : (enCola ? 'en_cola' : 'buscando')}`;

    const sFill = item.querySelector('[data-rol="sfill"]');
    if (sFill) {
      if (terminado) {
        sFill.style.width = '100%';
        sFill.className = `source-bar-fill ${estado}`;
      } else {
        sFill.style.width = '60%';
        sFill.className = 'source-bar-fill buscando';
      }
    }

    const logEl = item.querySelector('[data-rol="log"]');
    if (logEl) {
      let txt;
      if (terminado) {
        // Al terminar se muestra el estado final, no la última línea del log
        if (p.es_separador) {
          txt = _textoFinalSeparador(estado);
        } else {
          txt = textoEstado(estado, p.encontrados || 0);
          if (estado === 'no_consultada' && p.error) txt += `: ${errorLegible(p.error)}`;
          if (isCached && estado !== 'no_consultada') txt += ' · ⚡ caché (< 3 días)';
        }
        logEl.className = `progress-log est-txt-${estado}`;
      } else {
        // Las líneas de telemetría interna ("[policia] fin en 55s (RAM=…)") no se muestran
        const logUtil = p.log && !/^\s*\[[\w-]+\]\s+(inicio|fin|ERROR)\b/.test(p.log) && !/RAM=\d/.test(p.log);
        txt = enCola ? 'En cola' : (logUtil ? errorLegible(p.log) : 'Consultando...');
        logEl.className = 'progress-log';
      }
      logEl.textContent = txt;
      logEl.title = txt;
    }

    // Miniatura de la captura al terminar (persona natural: la clave es el id de la lista)
    if (terminado && !p.es_separador && !item.querySelector('.prog-screenshot')) {
      const r = resultados.find(x => x.lista_id === clave);
      const regs = r && Array.isArray(r.registros) ? r.registros : [];
      const surl = safeUrl(regs[0] && regs[0].screenshot_url);
      if (surl) {
        const img = document.createElement('img');
        img.className = 'prog-screenshot';
        img.src = surl;
        img.alt = `Captura de ${p.nombre || clave}`;
        img.title = 'Click para ampliar';
        img.addEventListener('click', () => img.classList.toggle('expanded'));
        item.appendChild(img);
      }
    }
  }
  if (state.cpActual && state.cpActual.id === ctx.cpId) scrollBottom();
}

async function _terminarAnalisis(ctx, job) {
  if (ctx.loadDiv) ctx.loadDiv.remove();
  const enPantalla = !!(state.cpActual && state.cpActual.id === ctx.cpId);
  const jobId = job.job_id || ctx.jobId;
  if (!job.job_id) job.job_id = jobId;

  if (enPantalla) {
    _renderResultados(job);
  } else {
    // El usuario cambió de contraparte: NO pintar resultados aquí; solo avisar.
    const msgs = document.getElementById('messages');
    const div = document.createElement('div');
    div.className = 'msg system';
    div.innerHTML = `<div class="msg-bubble aviso-otro-job">
      Terminó el análisis de <strong>${esc(ctx.cpNombre)}</strong>. Sus resultados quedaron guardados en su consulta.
      <a href="/reporte/${encodeURIComponent(jobId)}" target="_blank" rel="noopener">Ver reporte</a>
    </div>`;
    msgs.appendChild(div);
    scrollBottom();
  }

  // Guardar en la consulta con la que se lanzó (no en la que esté abierta ahora)
  if (ctx.consultaId && (job.resumen || (job.resultados || []).length)) {
    try {
      await api(`/api/consultas/${encodeURIComponent(ctx.consultaId)}/mensajes`, {
        json: {
          rol: 'assistant',
          contenido: job.resumen || 'Análisis finalizado.',
          metadata: { resultados: job.resultados || [], job_id: jobId, status: job.status, listas: job.listas || ctx.listas }
        }
      });
    } catch (e) {
      if (e.status !== 401) console.warn('[terminarAnalisis] guardar:', e);
    }
  }
  await Promise.allSettled([cargarHistorial(), cargarReportes(), cargarSesion()]);
}

/** Persona natural: las listas pedidas sin resultado (consulta interrumpida) se muestran
 *  como "No se pudo consultar" (BUG-02). Jurídica: se deja como viene. */
function _completarInterrumpidas(job) {
  const resultados = Array.isArray(job.resultados) ? job.resultados.slice() : [];
  const pedidas = Array.isArray(job.listas) ? job.listas : [];
  if (!pedidas.length || resultados.some(r => r && (r.representante || r.es_empresa))) return resultados;
  const hechas = new Set(resultados.map(r => r && r.lista_id));
  for (const lid of pedidas) {
    if (hechas.has(lid)) continue;
    resultados.push({
      lista_id: lid, lista_nombre: (state.listas[lid] || {}).nombre || lid,
      estado: 'no_consultada', encontrados: 0, registros: [], interrumpida: true,
      error: 'La consulta se interrumpió antes de terminar esta fuente',
    });
  }
  return resultados;
}

function _avisoIncompleto(job) {
  const resultados = Array.isArray(job.resultados) ? job.resultados : [];
  const considerados = resultados.filter(r => estadoDe(r) !== 'omitida');
  const noConsultadas = considerados.filter(r => estadoDe(r) === 'no_consultada');
  let N = considerados.length;
  let X = noConsultadas.length;
  const esError = job.status === 'error';
  if (esError) {
    const total = Number(job.total_listas) || 0;
    if (total > N) { X += total - N; N = total; }
  }
  if (!esError && X === 0) return '';
  const nombres = noConsultadas.map(r => {
    const s = sujetoDe(r);
    return esc(r.lista_nombre || r.lista_id || '') + (s ? ` (${esc(s)})` : '');
  });
  const jobId = job.job_id || job._job_id;
  const esJuridica = resultados.some(r => r && (r.representante || r.es_empresa));
  const puedeReintentar = jobId && !esJuridica && noConsultadas.length > 0;
  return `<div class="aviso-incompleto" role="alert">
    <strong>Consulta incompleta: ${X} de ${N} fuente(s) no pudieron consultarse.</strong>
    ${esError ? '<div>El análisis se interrumpió por un error técnico.</div>' : ''}
    ${nombres.length ? `<div>${nombres.join(', ')}</div>` : ''}
    <div>Su resultado es desconocido: no equivale a «sin antecedentes».
      ${puedeReintentar ? 'Puedes reintentar solo esas fuentes: las demás se conservan y no se descuenta otra consulta.' : 'Repite la consulta para completarla.'}</div>
    ${puedeReintentar ? `<button type="button" class="btn-reintentar" data-accion="reintentar-fallidas" data-job="${esc(jobId)}">Reintentar fuentes fallidas</button>` : ''}
  </div>`;
}

function _htmlTarjetaResultado(r) {
  const n = r.encontrados || 0;
  const estado = estadoDe(r);
  const info = ESTADOS[estado] || ESTADOS.no_consultada;
  const sujeto = sujetoDe(r);

  let cuerpo = '';
  let motivo = '';
  if (estado === 'no_consultada') {
    // BUG-16: sin "No se pudo consultar X: No se pudo consultar…" ni el motivo repetido abajo
    motivo = errorLegible(r.error).replace(/^(no se pudo consultar[^:]*:\s*)+/i, '')
      || 'la fuente no respondió o la respuesta no se pudo interpretar';
    cuerpo += r.revision_manual
      ? `<div class="result-motivo">Revisión manual requerida: ${esc(motivo)}</div>`
      : `<div class="result-motivo">No se pudo consultar: ${esc(motivo)}</div>`;
  }
  if (estado === 'coincidencia_nombre') {
    cuerpo += `<div class="result-nota">Búsqueda solo por nombre: puede tratarse de otra persona con el mismo nombre. Verifica documento y datos antes de tomarlo como hallazgo.</div>`;
  }
  const detalle = detalleDe(r);
  if (detalle && !(motivo && errorLegible(detalle).includes(motivo))) {
    cuerpo += `<div class="result-detalle">${esc(detalle.length > 1200 ? detalle.slice(0, 1197) + '…' : detalle)}</div>`;
  }

  // Bloque de países (CIA / PEP internacional)
  if (r.paises_buscados) {
    const conRes = Array.isArray(r.paises_con_resultado) ? r.paises_con_resultado : [];
    const sinRes = Array.isArray(r.paises_sin_resultado) ? r.paises_sin_resultado : [];
    const claseCon = estado === 'coincidencia' ? 'est-txt-coincidencia' : 'est-txt-coincidencia_nombre';
    cuerpo += `<div class="result-paises">
      <span class="result-paises-total">${esc(r.paises_buscados)} países consultados</span>
      ${conRes.length ? `<br><span class="${claseCon}">Coincidencia por nombre en: ${esc(conRes.join(', '))}</span>` : ''}
      ${sinRes.length ? `<br><span>Sin coincidencia en: ${esc(sinRes.join(', '))}</span>` : ''}
    </div>`;
  }

  const regs = Array.isArray(r.registros) ? r.registros : [];
  const screenshotUrl = safeUrl(regs[0] && regs[0].screenshot_url);
  const nombreLista = r.lista_nombre || r.lista_id || 'Fuente';

  return `<div class="msg-bubble result-card-wrap est-${estado}">
    <div class="result-card-body">
      <div class="result-card-title">
        <span aria-hidden="true">${info.icon}</span>
        <strong>${esc(nombreLista)}</strong>
        <span class="est-badge est-badge-${estado}">${esc(textoEstado(estado, n))}</span>
        ${r.paises_buscados ? `<span class="result-sub">· ${esc(r.paises_buscados)} países</span>` : ''}
      </div>
      ${sujeto ? `<div class="result-sujeto">Consultado: <strong>${esc(sujeto)}</strong></div>` : ''}
      ${cuerpo}
    </div>
    ${screenshotUrl ? `<div class="result-screenshot">
      <img src="${esc(screenshotUrl)}" alt="Captura del portal: ${esc(nombreLista)}" loading="lazy" title="Click para ampliar" />
    </div>` : ''}
  </div>`;
}

function _renderResultados(job, opciones = {}) {
  const msgs = document.getElementById('messages');
  job = Object.assign({}, job, { resultados: _completarInterrumpidas(job) });
  const resultados = job.resultados;

  // Aviso de consulta incompleta (antes de las tarjetas)
  const aviso = _avisoIncompleto(job);
  if (aviso) {
    const div = document.createElement('div');
    div.className = 'msg system msg-wide';
    div.innerHTML = `<div class="msg-bubble">${aviso}</div>`;
    msgs.appendChild(div);
  }

  // Tarjetas por fuente, agrupadas por sujeto consultado (jurídica)
  let sujetoActual = null;
  for (const r of resultados) {
    const s = sujetoDe(r);
    if (s && s !== sujetoActual) {
      sujetoActual = s;
      const h = document.createElement('div');
      h.className = 'msg system msg-wide';
      if (r.es_empresa) {
        h.innerHTML = `<div class="msg-bubble result-grupo">🏢 Empresa consultada: ${esc(s)}</div>`;
      } else {
        const cargo = r.representante_cargo ? ` (${esc(r.representante_cargo)})` : '';
        h.innerHTML = `<div class="msg-bubble result-grupo">👤 ${esc(s)}${cargo}</div>`;
      }
      msgs.appendChild(h);
    }
    const div = document.createElement('div');
    div.className = 'msg system msg-wide';
    div.innerHTML = _htmlTarjetaResultado(r);
    const img = div.querySelector('.result-screenshot img');
    if (img) img.addEventListener('click', () => img.classList.toggle('expanded'));
    msgs.appendChild(div);
  }

  // Resumen IA
  if (job.resumen) {
    const div = document.createElement('div');
    div.className = 'msg assistant';
    div.innerHTML = `<div class="msg-bubble">${_formatearTexto(job.resumen)}</div><div class="msg-time">${_hora(opciones.fecha)}</div>`;
    msgs.appendChild(div);
  }

  // Botón "Ver Reporte"
  const jobId = job.job_id || job._job_id;
  if (resultados.length > 0 && jobId) {
    const btnDiv = document.createElement('div');
    btnDiv.className = 'msg system';
    btnDiv.innerHTML = `<div class="msg-bubble reporte-cta">
      <svg viewBox="0 0 24 24" aria-hidden="true" style="width:22px;height:22px;flex-shrink:0;fill:none;stroke:var(--o-ink);stroke-width:2">
        <path d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4"/>
      </svg>
      <div style="flex:1;min-width:0">
        <div style="font-weight:700;font-size:14px;color:var(--o-ink)">Reporte de Due Diligence</div>
        <div style="font-size:12px;color:var(--o-ink-2)">Reporte detallado con todos los hallazgos${opciones.guardado ? ' (consulta guardada)' : ''}</div>
      </div>
      <a class="btn-ver-reporte" href="/reporte/${encodeURIComponent(jobId)}" target="_blank" rel="noopener">Ver Reporte</a>
    </div>`;
    msgs.appendChild(btnDiv);
  }

  scrollBottom();
}

/* ── Teclas ─────────────────────────────────────────────────────── */
function handleKey(e) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    if (state.analizando || state.enviando) return;   // Enter ignorado durante un job
    enviarMensaje();
  }
}

function autoResize(el) {
  el.style.height = 'auto';
  el.style.height = Math.min(el.scrollHeight, 120) + 'px';
}

/* ── Modal contraparte ──────────────────────────────────────────── */
function _limpiarErroresCP() {
  document.querySelectorAll('#modal-cp .field-error').forEach(el => { el.textContent = ''; el.hidden = true; });
  document.querySelectorAll('#modal-cp [aria-invalid]').forEach(el => el.removeAttribute('aria-invalid'));
}

function _errorCampo(inputId, msg) {
  const input = document.getElementById(inputId);
  const err = document.getElementById(`err-${inputId}`);
  if (input) input.setAttribute('aria-invalid', 'true');
  if (err) { err.textContent = msg; err.hidden = false; }
}

function actualizarAyudaDocumento() {
  const tipo = (document.getElementById('cp-tipdoc') || {}).value || 'CC';
  const ayuda = document.getElementById('ayuda-cp-numdoc');
  if (!ayuda) return;
  ayuda.textContent = DOCS_ALFANUMERICOS.has(tipo)
    ? 'Letras y números, sin espacios ni guiones.'
    : tipo === 'NIT' ? 'Solo dígitos, sin puntos ni dígito de verificación.' : 'Solo dígitos, sin puntos ni guiones.';
  const input = document.getElementById('cp-numdoc');
  if (input) input.setAttribute('inputmode', DOCS_ALFANUMERICOS.has(tipo) ? 'text' : 'numeric');
}

function abrirModalCP(editar = false) {
  const modal = document.getElementById('modal-cp');
  modal.classList.remove('hidden');
  document.getElementById('modal-cp-title').textContent = editar ? 'Editar contraparte' : 'Nueva contraparte';
  state.cpEditId = editar && state.cpActual ? state.cpActual.id : null;
  document.getElementById('extracted-card').classList.add('hidden');
  _limpiarErroresCP();

  if (editar && state.cpActual) {
    const cp = state.cpActual;
    document.getElementById('cp-nombre').value = cp.nombre || '';
    document.getElementById('cp-tipo').value = cp.tipo_contraparte || 'cliente';
    document.getElementById('cp-persona').value = cp.tipo_persona || 'natural';
    document.getElementById('cp-tipdoc').value = cp.tipo_documento || 'CC';
    document.getElementById('cp-numdoc').value = cp.numero_documento || '';
    document.getElementById('cp-fechaexp').value = cp.fecha_expedicion || '';
    document.getElementById('cp-nit').value = cp.nit || '';
    setOrigen(cp.origen || 'nacional');
  } else {
    document.getElementById('cp-nombre').value = '';
    document.getElementById('cp-numdoc').value = '';
    document.getElementById('cp-fechaexp').value = '';
    document.getElementById('cp-nit').value = '';
    document.getElementById('cp-tipo').value = state.tab === 'proveedor' ? 'proveedor' : 'cliente';
    setOrigen('nacional');
  }
  actualizarAyudaDocumento();
  setTimeout(() => { const n = document.getElementById('cp-nombre'); if (n) n.focus(); }, 30);
}

function closeModalCP(e) {
  if (e && e.target !== document.getElementById('modal-cp')) return;
  document.getElementById('modal-cp').classList.add('hidden');
}

function setOrigen(origen) {
  state.cpOrigen = origen;
  const nac = document.getElementById('tog-nac');
  const int = document.getElementById('tog-int');
  nac.classList.toggle('active', origen === 'nacional');
  int.classList.toggle('active', origen === 'internacional');
  nac.setAttribute('aria-pressed', origen === 'nacional' ? 'true' : 'false');
  int.setAttribute('aria-pressed', origen === 'internacional' ? 'true' : 'false');
}

let _guardandoCP = false;
async function guardarCP() {
  if (_guardandoCP) return;
  _limpiarErroresCP();
  const nombre = document.getElementById('cp-nombre').value.trim();
  const tipoDoc = document.getElementById('cp-tipdoc').value;
  const docRaw = document.getElementById('cp-numdoc').value;
  const fechaRaw = document.getElementById('cp-fechaexp').value;
  const nitRaw = document.getElementById('cp-nit').value;

  let ok = true;
  if (!nombre) { _errorCampo('cp-nombre', 'El nombre es obligatorio.'); ok = false; }
  else if (/[<>`\\]/.test(nombre)) { _errorCampo('cp-nombre', 'El nombre no puede contener < > ` \\'); ok = false; }
  const doc = normalizarDocumento(docRaw, tipoDoc);
  if (doc.error) { _errorCampo('cp-numdoc', doc.error); ok = false; }
  const fecha = normalizarFecha(fechaRaw);
  if (fecha.error) { _errorCampo('cp-fechaexp', fecha.error); ok = false; }
  const nit = normalizarDocumento(nitRaw, 'NIT');
  if (nit.error) { _errorCampo('cp-nit', nit.error); ok = false; }
  if (!ok) {
    const primero = document.querySelector('#modal-cp [aria-invalid="true"]');
    if (primero) primero.focus();
    return;
  }
  // Mostrar el valor normalizado
  document.getElementById('cp-numdoc').value = doc.valor;
  document.getElementById('cp-fechaexp').value = fecha.valor;
  document.getElementById('cp-nit').value = nit.valor;

  const payload = {
    nombre,
    tipo_contraparte: document.getElementById('cp-tipo').value,
    tipo_persona:     document.getElementById('cp-persona').value,
    origen:           state.cpOrigen,
    tipo_documento:   tipoDoc,
    numero_documento: doc.valor || null,
    fecha_expedicion: fecha.valor || null,
    nit:              nit.valor || null,
  };

  _guardandoCP = true;
  const btnGuardar = document.getElementById('btn-guardar-cp');
  if (btnGuardar) btnGuardar.disabled = true;
  try {
    let d;
    if (state.cpEditId) {
      d = await api(`/api/contrapartes/${encodeURIComponent(state.cpEditId)}`, { method: 'PUT', json: payload });
    } else {
      d = await api('/api/contrapartes', { json: payload });
    }
    document.getElementById('modal-cp').classList.add('hidden');
    if (payload.tipo_contraparte !== state.tab) setTab(payload.tipo_contraparte);
    await cargarContrapartes();
    if (!state.cpEditId) {
      await seleccionarCP(d.id);
    } else {
      const updated = state.contrapartes.find(c => c.id === state.cpEditId);
      if (updated) {
        state.cpActual = updated;
        actualizarHeader(updated);
        renderContrapartes();
        const faltan = _esJuridica(updated) ? [] : listasSinDatos(updated);
        if (faltan.length) {
          agregarMensajeSistema(`Contraparte actualizada. Aún faltan datos para: ${_describirQuitadas(faltan)}; esas listas se deseleccionarán al analizar.`);
        } else {
          agregarMensajeSistema('Contraparte actualizada.');
        }
      }
    }
  } catch (e) {
    if (e.status === 401) return;
    alert(e.message || 'Error al guardar');
  } finally {
    _guardandoCP = false;
    if (btnGuardar) btnGuardar.disabled = false;
  }
}

/* ── Subir documentos ───────────────────────────────────────────── */
const MAX_UPLOAD = 20 * 1024 * 1024;

function _validarArchivo(file, soloPdf) {
  if (!file) return 'No se seleccionó ningún archivo.';
  if (file.size > MAX_UPLOAD) return 'Archivo mayor a 20 MB. Reduce su tamaño e intenta de nuevo.';
  if (soloPdf && !file.name.toLowerCase().endsWith('.pdf')) return 'El archivo debe ser un PDF.';
  return '';
}

async function subirDocumento(input) {
  if (!input.files[0]) return;
  const file = input.files[0];
  const dropZone = document.getElementById('drop-zone-texto') || document.getElementById('drop-zone');
  const errArchivo = _validarArchivo(file, false);
  if (errArchivo) { dropZone.textContent = errArchivo; input.value = ''; return; }

  const form = new FormData();
  form.append('file', file);
  if (state.consultaId) form.append('consulta_id', state.consultaId);

  dropZone.textContent = 'Procesando con IA...';

  let data;
  try {
    data = await api('/api/upload', { method: 'POST', body: form });
  } catch (e) {
    if (e.status !== 401) dropZone.textContent = `Error: ${e.message}`;
    input.value = '';
    return;
  }

  state.datosExtraidos = data.datos || {};
  const errExtraccion = state.datosExtraidos.error;
  dropZone.textContent = errExtraccion ? `⚠️ ${file.name} — no se pudieron extraer los datos`
                                       : `✅ ${file.name} — datos extraídos`;

  const card = document.getElementById('extracted-card');
  const grid = document.getElementById('extracted-grid');
  card.classList.remove('hidden');

  const LABELS = {
    nombres: 'Nombres', apellidos: 'Apellidos', numero_doc: 'N° Documento',
    tipo_doc: 'Tipo doc', fecha_expedicion: 'Fecha exp.',
    razon_social: 'Razón social', nit: 'NIT', representante_legal: 'Representante',
    fecha_constitucion: 'Constituida', ciudad: 'Ciudad', estado: 'Estado',
    tipo_empresa: 'Tipo empresa', nit_dv: 'DV', direccion: 'Dirección', departamento: 'Departamento',
    pais: 'País', tipo_contribuyente: 'Contribuyente', tipo_documento_fuente: 'Documento',
  };

  let gridHtml = '';
  for (const [k, v] of Object.entries(state.datosExtraidos)) {
    if (!v || k === 'error' || typeof v === 'object') continue;
    gridHtml += `<span class="extracted-key">${esc(LABELS[k] || k)}:</span>
                 <span class="extracted-val">${esc(v)}</span>`;
  }
  // Si falla, se dice por qué (antes solo "No se pudieron extraer datos")
  const motivo = errExtraccion ? esc(errorLegible(errExtraccion)) : 'El documento no trae datos reconocibles.';
  grid.innerHTML = gridHtml || `<span style="grid-column:span 2;color:var(--o-ink-2)">No se pudieron extraer datos. ${motivo}</span>`;
  input.value = '';
}

function handleDrop(e) {
  e.preventDefault();
  const zone = document.getElementById('drop-zone');
  if (zone) zone.classList.remove('dragover');
  const file = e.dataTransfer.files[0];
  if (file) {
    const input = document.getElementById('file-input-modal');
    const dt = new DataTransfer();
    dt.items.add(file);
    input.files = dt.files;
    subirDocumento(input);
  }
}

function usarDatosExtraidos() {
  const d = Object.assign({}, state.datosExtraidos || {});   // copia: no se altera lo extraído
  if (d.nombres || d.apellidos) {
    document.getElementById('cp-nombre').value = [d.nombres, d.apellidos].filter(Boolean).join(' ');
  }
  if (d.razon_social) document.getElementById('cp-nombre').value = d.razon_social;
  // Empresa (RUT o cámara de comercio): el documento principal es el NIT. Antes el NIT solo
  // iba a "NIT empresa" y "Número documento / NIT" quedaba vacío.
  const esEmpresa = !!(d.razon_social || d.tipo_empresa || /jur[ií]dica/i.test(d.tipo_contribuyente || ''));
  if (esEmpresa && d.nit && !d.numero_doc) {
    d.tipo_doc = 'NIT';
    d.numero_doc = d.nit;
  }
  if (d.tipo_doc) {
    const sel = document.getElementById('cp-tipdoc');
    const t = String(d.tipo_doc).toUpperCase().replace(/[^A-Z]/g, '');
    if ([...sel.options].some(o => o.value === t)) sel.value = t;
  }
  const tipo = document.getElementById('cp-tipdoc').value;
  if (d.numero_doc) {
    const n = normalizarDocumento(d.numero_doc, tipo);
    document.getElementById('cp-numdoc').value = n.valor || String(d.numero_doc);
  }
  if (d.fecha_expedicion) {
    const f = normalizarFecha(d.fecha_expedicion);
    document.getElementById('cp-fechaexp').value = f.valor || String(d.fecha_expedicion);
  }
  if (d.nit) {
    const n = normalizarDocumento(d.nit, 'NIT');
    document.getElementById('cp-nit').value = n.valor || String(d.nit);
  }
  if (d.tipo_empresa || d.razon_social) {
    document.getElementById('cp-persona').value = 'juridica';
  }
  actualizarAyudaDocumento();
}

async function subirDocumentoChat(input) {
  if (!input.files[0]) return;
  if (!state.cpActual) { agregarMensajeSistema('Selecciona una contraparte primero.'); input.value = ''; return; }
  if (!state.consultaId) { agregarMensajeSistema('La consulta aún no está lista. Intenta de nuevo en un momento.'); input.value = ''; return; }
  const file = input.files[0];
  const errArchivo = _validarArchivo(file, false);
  if (errArchivo) { agregarMensajeSistema(errArchivo); input.value = ''; return; }

  const cp = state.cpActual;
  const form = new FormData();
  form.append('file', file);
  form.append('consulta_id', state.consultaId);
  form.append('contraparte_id', cp.id);

  agregarMensajeSistema(`Procesando ${file.name} con IA...`);

  let data;
  try {
    data = await api('/api/upload', { method: 'POST', body: form });
  } catch (e) {
    if (e.status !== 401) agregarMensajeSistema(`Error al procesar documento: ${e.message}`);
    input.value = '';
    return;
  }

  const d = data.datos || {};
  let resumen = `📄 **Documento procesado**: ${file.name}\n`;
  if (data.tipo === 'cedula') {
    const tipo = String(d.tipo_doc || cp.tipo_documento || 'CC').toUpperCase().replace(/[^A-Z]/g, '') || 'CC';
    const doc = normalizarDocumento(d.numero_doc || '', tipo);
    const fecha = normalizarFecha(d.fecha_expedicion || '');
    resumen += `Cédula: ${d.nombres || ''} ${d.apellidos || ''}\n`;
    resumen += `N° Documento: ${doc.valor || d.numero_doc || 'N/D'} · Expedida: ${fecha.valor || d.fecha_expedicion || 'N/D'}`;
    if (doc.valor) {
      const cambios = { numero_documento: doc.valor, tipo_documento: tipo };
      if (fecha.valor) cambios.fecha_expedicion = fecha.valor;
      try {
        await api(`/api/contrapartes/${encodeURIComponent(cp.id)}`, { method: 'PUT', json: cambios });
        Object.assign(cp, cambios);
        if (state.cpActual && state.cpActual.id === cp.id) actualizarHeader(cp);
        resumen += '\n✅ Datos guardados en la contraparte';
        if (d.fecha_expedicion && !fecha.valor) resumen += '\n⚠️ La fecha de expedición leída no es válida; revísala en ✏️.';
      } catch (e) {
        if (e.status === 401) return;
        resumen += `\n⚠️ No se pudieron guardar los datos: ${e.message}`;
      }
    } else if (d.numero_doc) {
      resumen += `\n⚠️ El número leído no es válido (${doc.error}). Corrígelo en ✏️.`;
    }
  } else if (data.tipo === 'camara_comercio') {
    resumen += `Razón social: ${d.razon_social || 'N/D'}\n`;
    resumen += `NIT: ${d.nit || 'N/D'} · Rep. legal: ${d.representante_legal || 'N/D'}\n`;
    resumen += `Ciudad: ${d.ciudad || 'N/D'} · Estado: ${d.estado || 'N/D'}`;
  }

  agregarMensajeSistema(resumen);
  input.value = '';
}

/* ── Sugerencia Recarga de consultas ──────────────────────────── */
function _mostrarSugerenciaRecarga() {
  const sub = state.suscripcion;
  if (!sub) return;
  const prev = document.getElementById('sugerencia-recarga');
  if (prev) prev.remove();
  const costo = sub.costo_consulta_adicional || 0;
  const msgs = document.getElementById('messages');
  const div = document.createElement('div');
  div.className = 'msg system';
  div.id = 'sugerencia-recarga';
  div.innerHTML = `<div class="msg-bubble sugerencia sugerencia-roja">
    <svg viewBox="0 0 24 24" aria-hidden="true" style="width:28px;height:28px;flex-shrink:0;fill:none;stroke:#dc2626;stroke-width:2">
      <circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>
    </svg>
    <div style="flex:1;min-width:0">
      <div style="font-weight:700;font-size:14px;color:var(--o-bad)">Consultas insuficientes</div>
      <div style="font-size:12px;color:var(--o-ink-2);margin-top:2px">
        Tu plan <strong>${esc(sub.plan_nombre)}</strong> no tiene consultas suficientes.
        Recarga consultas a <strong>${esc(fmtCOP(costo))}</strong> c/u para continuar analizando.
      </div>
    </div>
    <button type="button" data-accion="recarga"
      style="padding:10px 20px;background:#dc2626;color:#fff;border:none;border-radius:8px;font-size:13px;font-weight:700;cursor:pointer;white-space:nowrap">
      Recargar
    </button>
  </div>`;
  div.querySelector('[data-accion="recarga"]').addEventListener('click', () => { mostrarModalRecarga(); div.remove(); });
  msgs.appendChild(div);
  scrollBottom();
}

/* ── Sugerencia Cámara de Comercio (jurídica) ──────────────────── */
function _mostrarSugerenciaCamara() {
  const msgs = document.getElementById('messages');
  const div = document.createElement('div');
  div.className = 'msg system';
  div.id = 'sugerencia-camara';
  div.innerHTML = `<div class="msg-bubble" style="padding:14px 18px;border:1px dashed #d4c000;background:rgba(0,229,153,.05)">
    <div style="display:flex;align-items:flex-start;gap:12px;margin-bottom:12px">
      <svg viewBox="0 0 24 24" aria-hidden="true" style="width:28px;height:28px;flex-shrink:0;fill:none;stroke:var(--o-ink);stroke-width:2">
        <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><path d="M14 2v6h6M12 18v-6M9 15h6"/>
      </svg>
      <div style="flex:1">
        <div style="font-weight:700;font-size:14px;color:var(--o-ink)">Persona Jurídica detectada</div>
        <div style="font-size:12px;color:var(--o-ink-2);margin-top:2px">
          Sube la <strong>Cámara de Comercio</strong> (PDF) para extraer automáticamente los representantes legales,
          o <strong>agrégalos manualmente</strong> si no cuentas con el documento.
        </div>
      </div>
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <label style="flex:1;min-width:140px;padding:9px 16px;background:var(--o-cta);color:var(--o-on-cta);border:none;border-radius:8px;font-size:13px;font-weight:700;cursor:pointer;text-align:center;white-space:nowrap">
        📄 Subir PDF de Cámara
        <input type="file" accept=".pdf" style="display:none" data-accion="camara" />
      </label>
      <button type="button" data-accion="manual"
              style="flex:1;min-width:140px;padding:9px 16px;background:transparent;color:var(--o-ink);border:1.5px solid var(--o-line-2);border-radius:8px;font-size:13px;font-weight:700;cursor:pointer;white-space:nowrap">
        ✍️ Agregar manualmente
      </button>
    </div>
  </div>`;
  div.querySelector('[data-accion="camara"]').addEventListener('change', ev => subirCamaraComercio(ev.target));
  div.querySelector('[data-accion="manual"]').addEventListener('click', _agregarRepsManualDesdeSugerencia);
  msgs.appendChild(div);
  scrollBottom();
}

function _agregarRepsManualDesdeSugerencia() {
  const sug = document.getElementById('sugerencia-camara');
  if (sug) sug.remove();
  agregarMensajeSistema('Ingresa manualmente los representantes legales para continuar con el análisis.');
  state.representantesLegales = state.representantesLegales || [];
  _mostrarRepresentantes(state.representantesLegales);
}

async function subirCamaraComercio(input) {
  if (!input.files[0]) return;
  const file = input.files[0];
  const errArchivo = _validarArchivo(file, true);
  if (errArchivo) {
    agregarMensajeSistema(errArchivo === 'El archivo debe ser un PDF.' ? 'Por favor sube un archivo PDF de Cámara de Comercio.' : errArchivo);
    input.value = '';
    return;
  }
  const cp = state.cpActual;

  const sug = document.getElementById('sugerencia-camara');
  if (sug) sug.remove();

  agregarMensajeSistema(`Procesando **${file.name}** con IA...`);

  const form = new FormData();
  form.append('file', file);
  if (state.consultaId) form.append('consulta_id', state.consultaId);
  if (cp) form.append('contraparte_id', cp.id);

  let data;
  try {
    data = await api('/api/upload', { method: 'POST', body: form });
  } catch (e) {
    if (e.status !== 401) {
      agregarMensajeSistema(`Error al procesar documento: ${e.message}`);
      _mostrarSugerenciaCamara();
    }
    return;
  }
  // Si el usuario cambió de contraparte mientras se procesaba, no mezclar datos
  if (cp && (!state.cpActual || state.cpActual.id !== cp.id)) return;

  const d = data.datos || {};
  let resumen = `**Cámara de Comercio procesada**\n`;
  resumen += `Razón social: ${d.razon_social || 'N/D'}\n`;
  resumen += `NIT: ${d.nit || 'N/D'} · Estado: ${d.estado || 'N/D'}\n`;
  resumen += `Ciudad: ${d.ciudad || 'N/D'} · Tipo: ${d.tipo_empresa || 'N/D'}`;
  agregarMensajeSistema(resumen);

  const reps = (Array.isArray(d.representantes_legales) ? d.representantes_legales : [])
    .filter(r => r && typeof r === 'object')
    .map(r => {
      const tipo = String(r.tipo_documento || 'CC').toUpperCase().replace(/[^A-Z]/g, '') || 'CC';
      const doc = normalizarDocumento(r.cedula || '', tipo);
      const fecha = normalizarFecha(r.fecha_expedicion || '');
      return {
        nombre: String(r.nombre || '').trim(),
        cargo: String(r.cargo || 'Representante Legal').trim(),
        cedula: doc.valor || '',
        tipo_documento: tipo,
        fecha_expedicion: fecha.valor || '',
      };
    })
    .filter(r => r.nombre);

  if (reps.length > 0) {
    state.representantesLegales = reps;
    state._repsConfirmados = false;
    _mostrarRepresentantes(reps);

    if (cp) {
      const nitN = normalizarDocumento(d.nit || '', 'NIT');
      try {
        await api(`/api/contrapartes/${encodeURIComponent(cp.id)}`, {
          method: 'PUT',
          json: {
            nit: nitN.valor || cp.nit,
            datos_extra: JSON.stringify({ razon_social: d.razon_social, representantes_legales: reps })
          }
        });
      } catch (e) {
        if (e.status !== 401) console.warn('[camara] guardar contraparte:', e);
      }
    }
  } else {
    agregarMensajeSistema('No se pudieron extraer representantes legales del documento automáticamente. Puedes agregarlos manualmente con el formulario de abajo.');
    state.representantesLegales = [];
    _mostrarRepresentantes([]);
  }
  input.value = '';
}

function _mostrarRepresentantes(reps) {
  const prev = document.getElementById('reps-panel');
  if (prev) prev.remove();

  const msgs = document.getElementById('messages');
  const div = document.createElement('div');
  div.className = 'msg system msg-wide';
  div.id = 'reps-panel';
  const vacio = reps.length === 0;
  let html = `<div class="msg-bubble" style="padding:14px 18px">
    <div style="font-weight:700;font-size:14px;color:var(--o-ink);margin-bottom:4px">
      ${vacio ? 'Agregar representantes legales manualmente' : `Representantes legales extraídos (${reps.length})`}
    </div>
    <div style="font-size:12px;color:var(--o-ink-2);margin-bottom:12px">
      ${vacio
        ? 'No se pudieron detectar automáticamente. Ingresa los datos de cada representante para poder ejecutar el análisis.'
        : 'Ingresa la <strong>fecha de expedición</strong> de la cédula de cada representante (requerida para Inhabilidades y Registraduría). Cada representante descuenta 1 consulta.'}
    </div>
    <div style="display:flex;flex-direction:column;gap:10px" id="reps-form">`;

  reps.forEach((rep, idx) => {
    const docLabel = rep.tipo_documento || 'CC';
    const cedula = rep.cedula ? `${docLabel} ${rep.cedula}` : 'Sin documento';
    const manualBadge = rep._manual
      ? '<span style="margin-left:6px;padding:1px 6px;background:var(--o-cta);color:var(--o-on-cta);border-radius:4px;font-size:10px;font-weight:700">MANUAL</span>'
      : '';
    const nombre = rep.nombre || '';
    html += `<div id="rep-card-${idx}" class="rep-card" style="display:flex;align-items:center;gap:10px;padding:10px 12px;background:rgba(255,255,255,.05);border-radius:8px;border:1px solid rgba(255,255,255,.1);flex-wrap:wrap">
      <input type="checkbox" id="rep-check-${idx}" checked data-idx="${idx}" data-accion="check"
             aria-label="Incluir a ${esc(nombre)} en el análisis"
             style="width:17px;height:17px;accent-color:#0a2540;cursor:pointer;flex-shrink:0" />
      <div aria-hidden="true" style="width:32px;height:32px;border-radius:50%;background:var(--o-panel);color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:13px;flex-shrink:0">
        ${esc(nombre ? nombre[0].toUpperCase() : '?')}
      </div>
      <div style="flex:1;min-width:150px">
        <div style="font-weight:600;font-size:13px;color:var(--o-ink)">${esc(nombre)}${manualBadge}</div>
        <div style="font-size:11px;color:var(--o-ink-2)">${esc(rep.cargo || 'Representante Legal')} · ${esc(cedula)}</div>
      </div>
      <div style="display:flex;align-items:center;gap:6px;flex-shrink:0">
        <label for="rep-fechaexp-${idx}" style="font-size:11px;color:var(--o-ink-2);white-space:nowrap">Fecha exp.:</label>
        <input type="text" id="rep-fechaexp-${idx}" placeholder="DD/MM/AAAA" inputmode="numeric"
               style="width:110px;padding:5px 8px;border:1px solid var(--o-line);border-radius:6px;font-size:12px;color:var(--o-ink)"
               value="${esc(rep.fecha_expedicion || '')}" />
      </div>
      <button type="button" data-idx="${idx}" data-accion="eliminar" title="Eliminar" aria-label="Eliminar a ${esc(nombre)}" class="btn-eliminar-rep">
        <svg viewBox="0 0 24 24" aria-hidden="true" style="width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:2"><path d="M3 6h18M8 6V4a2 2 0 012-2h4a2 2 0 012 2v2m3 0v14a2 2 0 01-2 2H7a2 2 0 01-2-2V6h14z"/></svg>
      </button>
    </div>`;
  });

  html += `</div>
    <button type="button" data-accion="toggle-form" id="btn-add-rep-manual"
            style="margin-top:12px;padding:9px 14px;background:transparent;color:var(--o-ink);border:1.5px dashed rgba(255,255,255,.35);border-radius:8px;font-size:12px;font-weight:600;cursor:pointer;width:100%;display:${vacio ? 'none' : 'flex'};align-items:center;justify-content:center;gap:6px">
      <svg viewBox="0 0 24 24" aria-hidden="true" style="width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:2.5"><path d="M12 4v16m8-8H4"/></svg>
      Agregar representante manualmente
    </button>

    <div id="form-rep-manual" style="display:${vacio ? 'block' : 'none'};margin-top:10px;padding:14px;background:rgba(0,229,153,.06);border:1px solid rgba(212,192,0,.5);border-radius:8px">
      <div style="font-weight:700;font-size:13px;color:var(--o-ink);margin-bottom:10px">Nuevo representante legal</div>
      <div class="rep-form-grid">
        <div style="grid-column:1/-1">
          <label for="rep-m-nombre" class="rep-label">Nombre completo *</label>
          <input type="text" id="rep-m-nombre" placeholder="Ej: Juan García López" class="rep-input" />
        </div>
        <div>
          <label for="rep-m-cargo" class="rep-label">Cargo</label>
          <input type="text" id="rep-m-cargo" placeholder="Representante Legal" value="Representante Legal" class="rep-input" />
        </div>
        <div>
          <label for="rep-m-tipodoc" class="rep-label">Tipo documento</label>
          <select id="rep-m-tipodoc" class="rep-input">
            <option value="CC">CC – Cédula</option>
            <option value="CE">CE – Cédula extranjería</option>
            <option value="PA">PA – Pasaporte</option>
            <option value="TI">TI – Tarjeta identidad</option>
            <option value="PPT">PPT</option>
          </select>
        </div>
        <div>
          <label for="rep-m-numdoc" class="rep-label">Número documento *</label>
          <input type="text" id="rep-m-numdoc" placeholder="Sin puntos ni guiones" class="rep-input" />
        </div>
        <div>
          <label for="rep-m-fechaexp" class="rep-label">Fecha expedición</label>
          <input type="text" id="rep-m-fechaexp" placeholder="DD/MM/AAAA" inputmode="numeric" class="rep-input" />
        </div>
      </div>
      <div id="rep-m-error" class="field-error" role="alert" hidden></div>
      <div style="display:flex;gap:8px;margin-top:12px">
        <button type="button" data-accion="guardar-rep"
                style="flex:1;padding:8px;background:var(--o-panel);color:#fff;border:none;border-radius:6px;font-size:12px;font-weight:700;cursor:pointer">
          Guardar representante
        </button>
        <button type="button" data-accion="toggle-form"
                style="padding:8px 14px;background:transparent;color:var(--o-ink-2);border:1px solid var(--o-line);border-radius:6px;font-size:12px;cursor:pointer">
          Cancelar
        </button>
      </div>
    </div>

    <button type="button" data-accion="confirmar"
            style="margin-top:12px;padding:8px 20px;background:var(--o-cta);color:var(--o-on-cta);border:none;border-radius:8px;font-size:13px;font-weight:700;cursor:pointer;width:100%;${vacio ? 'display:none' : ''}">
      Confirmar datos y continuar
    </button>
  </div>`;
  div.innerHTML = html;
  div.addEventListener('click', e => {
    const b = e.target.closest('[data-accion]');
    if (!b) return;
    const acc = b.dataset.accion;
    if (acc === 'eliminar') _eliminarRepresentante(Number(b.dataset.idx));
    else if (acc === 'toggle-form') _toggleFormRepManual();
    else if (acc === 'guardar-rep') _guardarRepresentanteManual();
    else if (acc === 'confirmar') _confirmarRepresentantes();
  });
  div.addEventListener('change', e => {
    const c = e.target.closest('[data-accion="check"]');
    if (c) _toggleRepCard(Number(c.dataset.idx));
  });
  msgs.appendChild(div);
  scrollBottom();
}

function _toggleFormRepManual() {
  const form = document.getElementById('form-rep-manual');
  const btn = document.getElementById('btn-add-rep-manual');
  if (!form) return;
  const open = form.style.display === 'none';
  form.style.display = open ? 'block' : 'none';
  if (btn) btn.style.display = open ? 'none' : 'flex';
  if (open) {
    setTimeout(() => { const n = document.getElementById('rep-m-nombre'); if (n) n.focus(); }, 50);
  }
}

function _persistirFechasReps() {
  (state.representantesLegales || []).forEach((r, i) => {
    const input = document.getElementById(`rep-fechaexp-${i}`);
    if (input && input.value.trim()) {
      const f = normalizarFecha(input.value);
      r.fecha_expedicion = f.valor || input.value.trim();
    }
  });
}

function _guardarRepresentanteManual() {
  const errEl = document.getElementById('rep-m-error');
  const mostrarError = msg => { if (errEl) { errEl.textContent = msg; errEl.hidden = false; } else alert(msg); };
  if (errEl) { errEl.textContent = ''; errEl.hidden = true; }

  const nombre = (document.getElementById('rep-m-nombre').value || '').trim();
  const cargo = (document.getElementById('rep-m-cargo').value || '').trim() || 'Representante Legal';
  const tipoDoc = document.getElementById('rep-m-tipodoc').value;
  const doc = normalizarDocumento(document.getElementById('rep-m-numdoc').value, tipoDoc);
  const fecha = normalizarFecha(document.getElementById('rep-m-fechaexp').value);

  if (!nombre) { mostrarError('El nombre completo es obligatorio.'); return; }
  if (/[<>`\\]/.test(nombre)) { mostrarError('El nombre no puede contener < > ` \\'); return; }
  if (!doc.valor) { mostrarError(doc.error || 'El número de documento es obligatorio.'); return; }
  if (fecha.error) { mostrarError(fecha.error); return; }

  if ((state.representantesLegales || []).some(r => r.cedula === doc.valor)) {
    mostrarError('Ya existe un representante con ese número de documento.');
    return;
  }

  _persistirFechasReps();
  if (!state.representantesLegales) state.representantesLegales = [];
  state.representantesLegales.push({
    nombre,
    cargo,
    cedula: doc.valor,
    tipo_documento: tipoDoc,
    fecha_expedicion: fecha.valor,
    _manual: true
  });
  state._repsConfirmados = false;
  _mostrarRepresentantes(state.representantesLegales);
}

function _eliminarRepresentante(idx) {
  if (!state.representantesLegales || !state.representantesLegales[idx]) return;
  const rep = state.representantesLegales[idx];
  if (!confirm(`¿Eliminar a ${rep.nombre} de la lista?`)) return;
  _persistirFechasReps();
  state.representantesLegales.splice(idx, 1);
  state._repsConfirmados = false;
  _mostrarRepresentantes(state.representantesLegales);
}

function _toggleRepCard(idx) {
  const chk = document.getElementById(`rep-check-${idx}`);
  const card = document.getElementById(`rep-card-${idx}`);
  if (!chk || !card) return;
  const checked = chk.checked;
  card.style.opacity = checked ? '1' : '0.5';
  card.style.background = checked ? 'rgba(255,255,255,.05)' : 'rgba(0,0,0,.03)';
  const fechaInput = document.getElementById(`rep-fechaexp-${idx}`);
  if (fechaInput) fechaInput.disabled = !checked;
}

function _confirmarRepresentantes() {
  // Validar y guardar fechas de expedición
  const invalidas = [];
  state.representantesLegales.forEach((rep, idx) => {
    const input = document.getElementById(`rep-fechaexp-${idx}`);
    const chk = document.getElementById(`rep-check-${idx}`);
    if (!input || (chk && !chk.checked)) return;
    const f = normalizarFecha(input.value);
    if (f.error) invalidas.push(`${rep.nombre}: ${f.error}`);
    else { rep.fecha_expedicion = f.valor; input.value = f.valor; }
  });
  if (invalidas.length) {
    alert('Revisa las fechas de expedición:\n' + invalidas.join('\n'));
    return;
  }

  const seleccionados = state.representantesLegales.filter((_, idx) => {
    const chk = document.getElementById(`rep-check-${idx}`);
    return chk ? chk.checked : true;
  });

  if (seleccionados.length === 0) {
    alert('Debes seleccionar al menos un representante para continuar.');
    return;
  }

  const sinFecha = seleccionados.filter(r => r.cedula && !r.fecha_expedicion);
  if (sinFecha.length > 0) {
    const nombres = sinFecha.map(r => r.nombre).join(', ');
    if (!confirm(`${nombres} no tiene(n) fecha de expedición.\nInhabilidades y Registraduría se omitirán para ellos (no se consultarán).\n\n¿Continuar de todos modos?`)) {
      return;
    }
  }

  state.representantesLegales = seleccionados;
  state._repsConfirmados = true;
  _mostrarRepresentantes(state.representantesLegales);

  agregarMensajeSistema(
    `Datos confirmados para ${state.representantesLegales.length} representante(s) (costo: ${state.representantesLegales.length} consulta(s)).\n` +
    `Presiona Enviar (➤) con la caja vacía o escribe «analizar» para iniciar; te pediremos confirmación.`
  );
}

/* ── Sugerencia Estados Financieros (juridica) ──────────────────── */
function _mostrarSugerenciaEstadosFinancieros() {
  const msgs = document.getElementById('messages');
  const div = document.createElement('div');
  div.className = 'msg system';
  div.id = 'sugerencia-eeff';
  div.innerHTML = `<div class="msg-bubble sugerencia" style="border:1px dashed #15803d;background:rgba(34,197,94,.04)">
    <svg viewBox="0 0 24 24" aria-hidden="true" style="width:28px;height:28px;flex-shrink:0;fill:none;stroke:#15803d;stroke-width:2">
      <path d="M12 20V10M6 20V4M18 20v-6"/>
    </svg>
    <div style="flex:1;min-width:0">
      <div style="font-weight:700;font-size:14px;color:var(--o-ink)">Análisis financiero (opcional)</div>
      <div style="font-size:12px;color:var(--o-ink-2);margin-top:2px">
        Sube los <strong>Estados Financieros</strong> (PDF) para que la IA analice variaciones sospechosas,
        indicadores de liquidez y sugiera un <strong>monto máximo de crédito</strong>.
      </div>
    </div>
    <div style="display:flex;gap:8px;align-items:center;flex-shrink:0">
      <label style="padding:8px 16px;background:#15803d;color:#fff;border:none;border-radius:8px;font-size:13px;font-weight:700;cursor:pointer;white-space:nowrap">
        Subir PDF
        <input type="file" accept=".pdf" style="display:none" data-accion="eeff" />
      </label>
      <button type="button" data-accion="omitir" style="padding:8px 12px;background:transparent;color:var(--o-ink-2);border:1px solid var(--o-line);border-radius:8px;font-size:12px;cursor:pointer">
        Omitir
      </button>
    </div>
  </div>`;
  div.querySelector('[data-accion="eeff"]').addEventListener('change', ev => subirEstadosFinancieros(ev.target));
  div.querySelector('[data-accion="omitir"]').addEventListener('click', () => div.remove());
  msgs.appendChild(div);
  scrollBottom();
}

async function subirEstadosFinancieros(input) {
  if (!input.files[0]) return;
  const file = input.files[0];
  const errArchivo = _validarArchivo(file, true);
  if (errArchivo) {
    agregarMensajeSistema(errArchivo === 'El archivo debe ser un PDF.' ? 'Por favor sube un archivo PDF de Estados Financieros.' : errArchivo);
    input.value = '';
    return;
  }
  const cp = state.cpActual;

  const sug = document.getElementById('sugerencia-eeff');
  if (sug) sug.remove();

  agregarMensajeSistema(`Procesando estados financieros **${file.name}** con IA...`);

  const form = new FormData();
  form.append('file', file);
  form.append('tipo_forzado', 'estados_financieros');
  if (state.consultaId) form.append('consulta_id', state.consultaId);
  if (cp) form.append('contraparte_id', cp.id);

  try {
    const data = await api('/api/upload', { method: 'POST', body: form });
    if (cp && (!state.cpActual || state.cpActual.id !== cp.id)) return;
    const d = data.datos || {};
    if (d.error || !Array.isArray(d.periodos) || d.periodos.length === 0) {
      // Sin cifras no se adjunta nada al análisis (antes se analizaban ceros)
      state.estadosFinancieros = null;
      agregarMensajeSistema(`No se pudieron leer cifras de los estados financieros${d.error ? ': ' + d.error : ''}. Verifica que el PDF incluya el balance y el estado de resultados.`);
      input.value = '';
      return;
    }
    state.estadosFinancieros = d;
    _mostrarResumenFinanciero(d);
  } catch (e) {
    if (e.status !== 401) agregarMensajeSistema(`Error al procesar estados financieros: ${e.message}`);
  }
  input.value = '';
}

// Resultado de las validaciones contables de la extracción (estados_financieros.py)
function _validacionFinanciera(d) {
  const v = d.validacion;
  if (!v) return '';
  const unidad = d.unidad_original === 'miles' || d.unidad_original === 'millones'
    ? ` Cifras convertidas a pesos (el documento venía en ${esc(d.unidad_original)}).` : '';
  if (v.confiable) {
    return `<div style="margin-top:8px;font-size:12px;color:var(--o-ok)">✔ Balance verificado: activos = pasivos + patrimonio${v.periodos_completos > 1 ? ` en ${v.periodos_completos} períodos` : ''}.${unidad}</div>`;
  }
  const items = (v.advertencias || []).map(a => `<li>${esc(a)}</li>`).join('');
  return `<div role="status" style="margin-top:8px;padding:8px 10px;border-radius:6px;background:var(--o-warn-bg);color:var(--o-warn);font-size:12px">
    <strong>Revisa estas cifras antes de usarlas:</strong>${items ? `<ul style="margin:4px 0 0 16px;padding:0">${items}</ul>` : ''}${unidad}
  </div>`;
}

function _mostrarResumenFinanciero(d) {
  const msgs = document.getElementById('messages');
  const div = document.createElement('div');
  div.className = 'msg system';

  const fmt = (v) => {
    if (!v && v !== 0) return 'N/D';
    const n = parseFloat(v);
    if (isNaN(n)) return String(v);
    return fmtCOP(n);
  };

  const periodos = Array.isArray(d.periodos) ? d.periodos : [];
  let tablaHtml = '';
  if (periodos.length > 0) {
    const p = periodos[periodos.length - 1] || {};
    const celda = (lab, val, color) => `<div style="padding:8px 12px;background:rgba(255,255,255,.05);border-radius:6px">
          <div style="font-size:10px;color:var(--o-ink-2);text-transform:uppercase">${lab}</div>
          <div style="font-size:14px;font-weight:700;color:${color || '#0a2540'}">${esc(val)}</div>
        </div>`;
    const negativa = parseFloat(p.utilidad_neta) < 0;
    tablaHtml = `
      <div class="eeff-grid">
        ${celda('Activos totales', fmt(p.activos_totales))}
        ${celda('Pasivos totales', fmt(p.pasivos_totales))}
        ${celda('Patrimonio', fmt(p.patrimonio))}
        ${celda('Ingresos', fmt(p.ingresos))}
        ${celda('Utilidad neta', fmt(p.utilidad_neta), negativa ? '#b91c1c' : '#15803d')}
        ${celda('Periodo', p.periodo || 'N/D')}
      </div>`;
  }

  div.innerHTML = `<div class="msg-bubble" style="padding:14px 18px">
    <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
      <svg viewBox="0 0 24 24" aria-hidden="true" style="width:20px;height:20px;fill:none;stroke:#15803d;stroke-width:2"><path d="M12 20V10M6 20V4M18 20v-6"/></svg>
      <div style="font-weight:700;font-size:14px;color:var(--o-ink)">Estados Financieros extraídos</div>
    </div>
    <div style="font-size:12px;color:var(--o-ink-2)">Empresa: <strong>${esc(d.empresa || 'N/D')}</strong> · NIT: ${esc(d.nit || 'N/D')} · Periodos: ${periodos.length}</div>
    ${tablaHtml}
    ${_validacionFinanciera(d)}
    <div style="margin-top:10px;font-size:11px;color:${d.validacion && !d.validacion.confiable ? '#9a3412' : '#15803d'};font-weight:600">
      ${d.validacion && !d.validacion.confiable
        ? 'Se incluirán en el reporte marcados para revisión.'
        : 'Los estados financieros se incluirán en el reporte con análisis de riesgo crediticio.'}
    </div>
  </div>`;
  msgs.appendChild(div);
  scrollBottom();
}

/* ── Historial de reportes ─────────────────────────────────────── */
async function cargarReportes() {
  try {
    const reportes = await api('/api/reportes');
    renderReportes(Array.isArray(reportes) ? reportes : []);
  } catch (e) {
    if (e.status !== 401) console.error('Error cargando reportes:', e);
  }
}

function renderReportes(reportes) {
  const list = document.getElementById('reportes-list');
  if (!list) return;
  if (!reportes || !reportes.length) {
    list.innerHTML = '<div class="sidebar-empty">Ninguno aún</div>';
    return;
  }
  list.innerHTML = reportes.map(r => {
    const nombre = r.nombre || 'Sin nombre';
    const doc = r.numero_documento ? `${r.tipo_documento || ''} ${r.numero_documento}` : '';
    const fecha = fmtFecha(r.finished_at || r.created_at);
    // BUG-12: check solo si terminó bien; un job con error o interrumpido se ve incompleto
    const ok = r.status === 'done';
    const icono = ok
      ? '<path d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z"/>'
      : '<path d="M12 9v4m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"/>';
    const color = ok ? '#00e599' : '#fb923c';
    const fondo = ok ? 'rgba(0,229,153,.2)' : 'rgba(251,146,60,.2)';
    const estadoTxt = ok ? '' : ' (incompleto)';
    return `<a class="hist-item" href="/reporte/${encodeURIComponent(r.job_id)}" target="_blank" rel="noopener" title="Ver reporte de ${esc(nombre)}${estadoTxt}">
      <div style="display:flex;align-items:center;gap:8px">
        <div role="img" aria-label="${ok ? 'Completo' : 'Incompleto'}" style="width:22px;height:22px;border-radius:4px;background:${fondo};display:flex;align-items:center;justify-content:center;flex-shrink:0">
          <svg viewBox="0 0 24 24" aria-hidden="true" style="width:12px;height:12px;fill:none;stroke:${color};stroke-width:2">${icono}</svg>
        </div>
        <div style="min-width:0;flex:1">
          <div class="hist-title" style="font-size:11px">${esc(nombre)}</div>
          <div class="hist-date">${esc(doc)}${doc && fecha ? ' · ' : ''}${esc(fecha)}</div>
        </div>
      </div>
    </a>`;
  }).join('');
}

/* Recargar reportes cuando termina un análisis */
function _recargarReportesDespuesDeAnalisis() {
  setTimeout(() => cargarReportes(), 1000);
}
