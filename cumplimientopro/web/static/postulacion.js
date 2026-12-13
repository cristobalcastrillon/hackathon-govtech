// Postulación de proveedores: cuenta → empresa → representantes → envío → estado.
'use strict';

const $ = (sel, raiz = document) => raiz.querySelector(sel);
const $$ = (sel, raiz = document) => Array.from(raiz.querySelectorAll(sel));
const PASOS = ['cuenta', 'empresa', 'representantes', 'enviar', 'estado'];
const CAMPOS_EMPRESA = ['razon_social', 'ciudad', 'direccion', 'tipo_empresa', 'fecha_constitucion', 'objeto_social'];
const CAMPOS_REP = ['nombre', 'cargo', 'cedula', 'fecha_expedicion'];
const ETIQUETAS = {
  razon_social: 'Razón social', ciudad: 'Ciudad', direccion: 'Dirección', tipo_empresa: 'Tipo de sociedad',
  fecha_constitucion: 'Fecha de constitución', objeto_social: 'Objeto social',
  nombre: 'Nombre', cargo: 'Cargo', cedula: 'Cédula', fecha_expedicion: 'Fecha de expedición',
};

const state = { estado: null, nit: '', datos: {}, reps: [], documentos: {}, consulta: null, sondeo: null };

// ── Utilidades ─────────────────────────────────────────────────────
async function api(url, { method = 'GET', json, form } = {}) {
  const opts = { method, headers: {}, credentials: 'same-origin' };
  if (json !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(json); }
  if (form) opts.body = form;
  let res;
  try { res = await fetch(url, opts); }
  catch (e) { return { ok: false, status: 0, data: { error: 'No hay conexión con el servidor. Revisa tu red e intenta de nuevo.' } }; }
  const ct = res.headers.get('content-type') || '';
  const data = ct.includes('application/json') ? await res.json().catch(() => ({})) : {};
  if (!res.ok && !data.error) {
    data.error = res.status === 429 ? 'Demasiadas solicitudes: espera un momento e intenta de nuevo.'
      : res.status >= 500 ? 'Error del servidor. Intenta de nuevo en unos minutos.' : 'No se pudo completar la solicitud.';
  }
  return { ok: res.ok, status: res.status, data };
}

// Nombre legible de cada campo que el servidor puede marcar con error
const ETIQUETAS_CUENTA = { razon_social: 'Razón social', nit: 'NIT', nombre: 'Tu nombre', email: 'Correo electrónico',
  password: 'Contraseña', password2: 'Repetir contraseña' };
function etiquetaCampo(clave) {
  let m;
  if ((m = clave.match(/^rep\.(\d+)\.(\w+)$/))) return `Representante ${Number(m[1]) + 1} · ${ETIQUETAS[m[2]] || m[2]}`;
  if ((m = clave.match(/^documentos\.(\w+)$/))) return m[1] === 'rut' ? 'RUT (PDF)' : 'Cámara de Comercio (PDF)';
  if ((m = clave.match(/^datos\.(\w+)$/))) return ETIQUETAS[m[1]] || m[1];
  if (clave === 'representantes') return 'Representantes legales';
  return ETIQUETAS_CUENTA[clave] || clave;
}

// Mensaje general y, debajo, la lista de lo que falta o está mal. Así se ve qué corregir
// aunque el campo esté en otro paso o la página no tenga dónde marcarlo.
function errorGeneral(msg, campos) {
  const el = $('#error-general');
  el.textContent = msg || '';
  const lista = Object.entries(campos || {});
  if (msg && lista.length) {
    const ul = document.createElement('ul');
    lista.forEach(([clave, texto]) => {
      const li = document.createElement('li');
      const b = document.createElement('strong');
      b.textContent = `${etiquetaCampo(clave)}: `;
      li.append(b, texto);
      ul.appendChild(li);
    });
    el.appendChild(ul);
  }
  el.hidden = !msg;
  if (msg) el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

function limpiarErrores(raiz = document) {
  $$('.err', raiz).forEach(e => { e.textContent = ''; });
  $$('[aria-invalid]', raiz).forEach(e => e.removeAttribute('aria-invalid'));
  errorGeneral('');
}

function marcarError(contenedor, input, msg) {
  if (contenedor) contenedor.textContent = msg;
  if (input) input.setAttribute('aria-invalid', 'true');
}

// Pinta los errores { "datos.ciudad": "...", "rep.0.cedula": "..." } y devuelve el paso del primero.
function mostrarErroresCampos(campos) {
  let paso = null;
  for (const [clave, msg] of Object.entries(campos || {})) {
    const m = clave.match(/^rep\.(\d+)\.(\w+)$/);
    if (m) {
      // El servidor numera solo los representantes con datos (los bloques vacíos no se envían)
      const fs = $$('#lista-reps .rep').filter(f => $$('[data-r]', f).some(i => i.value.trim()))[Number(m[1])];
      if (fs) marcarError($(`[data-err-r="${m[2]}"]`, fs), $(`[data-r="${m[2]}"]`, fs), msg);
      paso = paso || 'representantes';
    } else if (clave === 'representantes') {
      marcarError($('[data-err="representantes"]'), null, msg);
      paso = paso || 'representantes';
    } else if (clave.startsWith('documentos.')) {
      marcarError($(`[data-err="${clave}"]`), null, msg);
      paso = 'empresa';
    } else if (clave.startsWith('datos.')) {
      marcarError($(`[data-err="${clave}"]`), $(`[data-k="${clave.slice(6)}"]`), msg);
      paso = 'empresa';
    } else {
      marcarError($(`[data-err="${clave}"]`), $(`#form-cuenta [name="${clave}"]`), msg);
      paso = paso || 'cuenta';
    }
  }
  return paso;
}

// Pasos a los que se puede ir mientras la postulación es un borrador (la cuenta ya está creada)
const PASOS_EDITABLES = ['empresa', 'representantes', 'enviar'];

function irA(paso, { historial = true } = {}) {
  PASOS.forEach(p => { $(`#paso-${p}`).hidden = p !== paso; });
  $('#cargando').hidden = true;
  const idx = PASOS.indexOf(paso);
  const anterior = state.paso;
  state.paso = paso;
  state.maxPaso = Math.max(state.maxPaso || 0, idx);
  const editable = state.estado === 'borrador';
  $$('#pasos li').forEach((li, i) => {
    li.classList.toggle('actual', i === idx);
    li.classList.toggle('hecho', i < idx || paso === 'estado');
    const btn = $('button', li);
    // Se puede volver a cualquier paso ya visitado y avanzar hasta el más lejano alcanzado
    btn.disabled = !(editable && PASOS_EDITABLES.includes(li.dataset.paso) && i <= state.maxPaso && i !== idx);
    if (i === idx) btn.setAttribute('aria-current', 'step'); else btn.removeAttribute('aria-current');
  });
  // El botón «Atrás» del navegador también cambia de paso (#empresa, #representantes, #enviar)
  if (historial && anterior !== paso && PASOS_EDITABLES.includes(paso) && editable) {
    const metodo = anterior && PASOS_EDITABLES.includes(anterior) ? 'pushState' : 'replaceState';
    history[metodo]({ paso }, '', `#${paso}`);
  } else if (historial && !PASOS_EDITABLES.includes(paso) && location.hash) {
    history.replaceState(null, '', location.pathname);
  }
  if (paso === 'enviar') pintarResumen($('#resumen'));
  const primero = $(`#paso-${paso} input:not([readonly]), #paso-${paso} button`);
  window.scrollTo({ top: 0 });
  if (primero && paso !== 'estado') primero.focus({ preventScroll: true });
}

// ── Lectura y escritura de los formularios ─────────────────────────
function leerEmpresa() {
  const d = {};
  $$('#form-empresa [data-k]').forEach(i => { const v = i.value.trim(); if (v) d[i.dataset.k] = v; });
  return d;
}

function leerReps() {
  return $$('#lista-reps .rep').map(fs => {
    const r = {};
    $$('[data-r]', fs).forEach(i => { const v = i.value.trim(); if (v) r[i.dataset.r] = v; });
    return r;
  });
}

function pintarEmpresa() {
  $('#e-nit').value = state.nit || '';
  $$('#form-empresa [data-k]').forEach(i => { i.value = state.datos[i.dataset.k] || ''; });
}

let _contadorRep = 0;
function agregarRep(r = {}) {
  const fs = $('#tpl-rep').content.firstElementChild.cloneNode(true);
  const n = ++_contadorRep;
  $$('[data-r]', fs).forEach(i => {
    i.id = `rep${n}-${i.dataset.r}`;
    i.previousElementSibling.htmlFor = i.id;
    i.value = r[i.dataset.r] || '';
  });
  $('.quitar', fs).addEventListener('click', () => { fs.remove(); numerarReps(); });
  $('#lista-reps').appendChild(fs);
  numerarReps();
  return fs;
}

function numerarReps() {
  const reps = $$('#lista-reps .rep');
  reps.forEach((fs, i) => {
    $('.rep-num', fs).textContent = i + 1;
    $('.quitar', fs).hidden = reps.length === 1;
  });
}

function pintarReps() {
  $('#lista-reps').innerHTML = '';
  (state.reps.length ? state.reps : [{}]).forEach(r => agregarRep(r));
}

function tablaResumen(filas) {
  const t = document.createElement('table');
  t.className = 'resumen';
  filas.forEach(([k, v]) => {
    const tr = t.insertRow();
    const th = document.createElement('th');
    th.textContent = k;
    tr.appendChild(th);
    tr.insertCell().textContent = v || '—';
  });
  return t;
}

function pintarResumen(raiz) {
  raiz.innerHTML = '';
  const d = state.datos;
  raiz.appendChild(tablaResumen([['NIT', state.nit], ...CAMPOS_EMPRESA.map(k => [ETIQUETAS[k], d[k]])]));
  const docs = state.documentos || {};
  const tablaDocs = tablaResumen([['RUT', ''], ['Cámara de Comercio', '']]);
  ['rut', 'camara_comercio'].forEach((t, i) => {
    const td = tablaDocs.rows[i].cells[1];
    td.textContent = docs[t] ? '' : 'Falta';
    if (docs[t]) td.appendChild(enlaceDocumento(docs[t]));
  });
  const hd = document.createElement('div');
  hd.className = 'resumen-sub';
  hd.textContent = 'Documentos';
  raiz.appendChild(hd);
  raiz.appendChild(tablaDocs);
  state.reps.forEach((r, i) => {
    const h = document.createElement('div');
    h.className = 'resumen-sub';
    h.textContent = `Representante legal ${i + 1}`;
    raiz.appendChild(h);
    raiz.appendChild(tablaResumen(CAMPOS_REP.map(k => [ETIQUETAS[k], r[k]])));
  });
}

// ── Guardado del borrador ──────────────────────────────────────────
async function guardarBorrador() {
  limpiarErrores();
  state.datos = leerEmpresa();
  state.reps = leerReps().filter(r => Object.keys(r).length);
  const { ok, status, data } = await api('/api/postulacion', {
    method: 'PUT', json: { datos: state.datos, representantes: state.reps } });
  if (status === 401) { location.href = '/login'; return false; }
  if (!ok) {
    const paso = mostrarErroresCampos(data.campos);
    errorGeneral(data.error, data.campos);
    if (status === 409) return cargar();
    if (paso) irA(paso);
    return false;
  }
  state.datos = data.datos || {};
  state.reps = data.representantes || [];
  return true;
}

// ── Autocompletar con RUT o Cámara de Comercio ─────────────────────
function soloDigitos(s) { return String(s || '').split('-')[0].replace(/\D/g, ''); }

const NOMBRE_DOC = { rut: 'RUT', camara_comercio: 'certificado de Cámara de Comercio' };

// Mismo nombre aunque cambie el orden ("PEREZ GOMEZ ANA" en el RUT, "ANA PEREZ GOMEZ" en la Cámara)
function claveNombre(n) {
  return String(n || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toUpperCase()
    .split(/\s+/).filter(Boolean).sort().join(' ');
}

function enlaceDocumento(d) {
  const a = document.createElement('a');
  a.href = d.url; a.target = '_blank'; a.rel = 'noopener'; a.className = 'doc-enlace';
  a.textContent = d.archivo || 'documento.pdf';
  return a;
}

function pintarDocumentos() {
  const docs = state.documentos || {};
  $$('[data-doc]').forEach(caja => {
    const d = docs[caja.dataset.doc];
    const estado = $('.doc-estado', caja);
    caja.classList.toggle('listo', !!d);
    $('.zona-carga strong', caja).textContent = d ? 'Reemplazar PDF'
      : `Subir ${caja.dataset.doc === 'rut' ? 'RUT' : 'certificado'} (PDF)`;
    estado.className = 'doc-estado' + (d ? ' ok' : ' falta');
    estado.textContent = d ? '✓ Subido: ' : 'Falta';
    if (d) {
      estado.appendChild(enlaceDocumento(d));
      if (d.subido) estado.append(` · ${new Date(d.subido).toLocaleString('es-CO')}`);
    }
  });
}

async function subirDocumento(tipo, archivo) {
  const caja = $(`[data-doc="${tipo}"]`);
  const aviso = $('.aviso', caja);
  const input = $('input[type=file]', caja);
  if (!archivo) return;
  limpiarErrores(caja);
  const mostrar = (clase, msg) => {
    aviso.className = 'aviso' + (clase ? ' ' + clase : '');
    aviso.textContent = msg;
    aviso.hidden = false;
  };
  if (!/\.pdf$/i.test(archivo.name)) { mostrar('error', 'El documento debe ser un PDF.'); input.value = ''; return; }
  if (archivo.size > 20 * 1024 * 1024) { mostrar('error', 'El archivo supera 20 MB.'); input.value = ''; return; }
  mostrar('', `Leyendo ${archivo.name}… puede tardar hasta un minuto.`);
  const form = new FormData();
  form.append('tipo', tipo);
  form.append('file', archivo);
  const { ok, status, data } = await api('/api/postulacion/documento', { method: 'POST', form });
  input.value = '';
  if (status === 409) { await cargar(); return; }
  if (!ok) { mostrar('error', data.error); return; }
  state.documentos = Object.assign({}, state.documentos, { [tipo]: data.documento });
  pintarDocumentos();
  const d = data.datos || {};
  if (d.error) {
    const motivo = d.error.replace(/^No se pudieron extraer los datos: /, '');
    mostrar('error', `El ${NOMBRE_DOC[tipo]} quedó guardado, pero no se pudieron leer sus datos (${motivo}). Escríbelos a mano.`);
    return;
  }

  // Empresa: solo se llenan los campos vacíos; lo que el proveedor escribió no se pisa
  let llenados = 0;
  const empresa = leerEmpresa();
  CAMPOS_EMPRESA.forEach(k => {
    const v = String(d[k] || '').trim();
    if (v && !empresa[k]) { empresa[k] = v; llenados++; }
  });
  state.datos = empresa;
  pintarEmpresa();

  // Representantes: el mismo nombre se completa (p. ej. la cédula de la Cámara); los demás se agregan
  const extraidos = (Array.isArray(d.representantes_legales) ? d.representantes_legales : [])
    .filter(r => r && String(r.nombre || '').trim())
    .map(r => ({ nombre: String(r.nombre).trim(), cargo: String(r.cargo || '').trim(),
                 cedula: soloDigitos(r.cedula || r.numero_documento) }));
  const reps = leerReps().filter(r => Object.keys(r).length);
  let nuevos = 0, completados = 0;
  extraidos.forEach(x => {
    const igual = reps.find(r => claveNombre(r.nombre) === claveNombre(x.nombre));
    if (!igual) { reps.push(x); nuevos++; return; }
    let cambio = false;
    ['cedula', 'cargo'].forEach(k => { if (x[k] && !igual[k]) { igual[k] = x[k]; cambio = true; } });
    if (cambio) completados++;
  });
  state.reps = reps;
  pintarReps();

  const partes = [];
  if (llenados) partes.push(`${llenados} campo(s) de la empresa`);
  if (nuevos) partes.push(`${nuevos} representante(s) legal(es)`);
  if (completados) partes.push(`datos de ${completados} representante(s) ya agregado(s)`);
  const msg = partes.length ? `Se llenaron ${partes.join(', ')}. Revísalos antes de seguir.`
    : 'Documento guardado. No había campos vacíos por llenar.';
  // El servidor ya separó el dígito de verificación ("901928149 0" → "901928149")
  const nitDoc = (data.documento && data.documento.nit) || soloDigitos(d.nit);
  if (nitDoc && state.nit && nitDoc !== state.nit) {
    mostrar('error', `El NIT del documento (${nitDoc}) no coincide con el de tu cuenta (${state.nit}): con este ${NOMBRE_DOC[tipo]} no podrás enviar la postulación.`);
  } else if (data.documento && data.documento.reconocido === false) {
    mostrar('error', `${msg} No se reconoció como ${NOMBRE_DOC[tipo]}: revisa que sea el documento correcto.`);
  } else {
    mostrar('ok', msg);
  }
}

// ── Estado después del envío ───────────────────────────────────────
function pintarEstado() {
  const c = state.consulta;
  $('#estado-fecha').textContent = state.enviada_at
    ? `Enviada el ${new Date(state.enviada_at).toLocaleString('es-CO')}.` : '';
  pintarResumen($('#resumen-enviado'));
  const relleno = $('#progreso-relleno');
  const detalle = $('#estado-detalle');
  const btn = $('#btn-reporte');
  if (!c) {
    detalle.textContent = 'La verificación está por iniciar.';
    return;
  }
  state.consultaAnterior = c;
  pintarFallas(c);
  relleno.style.width = `${c.porcentaje || 0}%`;
  $('#progreso').setAttribute('aria-valuenow', c.porcentaje || 0);
  if (c.status === 'done') {
    $('#estado-titulo').textContent = 'Verificación terminada';
    detalle.textContent = c.fallidas && c.fallidas.length
      ? `Ya puedes ver el reporte. ${TEXTO_CAUSA[c.causa] || ''}`
      : 'Ya puedes ver el reporte con el resultado de cada lista consultada.';
    relleno.style.width = '100%';
    btn.href = c.reporte_url; btn.hidden = false;
  } else if (c.status === 'error') {
    $('#estado-titulo').textContent = 'La verificación tuvo un problema';
    detalle.textContent = TEXTO_CAUSA[c.causa] || TEXTO_CAUSA.fuente;
  } else {
    detalle.textContent = `Consultando fuentes: ${c.completadas || 0} de ${c.total || '…'}. Puede tardar varios minutos; puedes cerrar esta página y volver después.`;
  }
}

// Qué pasó, en palabras del proveedor, según la causa que calcula el servidor
const TEXTO_CAUSA = {
  interrumpida: 'La verificación se interrumpió porque el servidor se reinició mientras consultaba. '
    + 'No fue por tus datos: vuelve a enviar la postulación para repetirla.',
  datos: 'Una fuente rechazó un dato de la postulación (abajo verás cuál). Revisa el número de documento '
    + 'o la fecha de expedición, corrígelo y vuelve a enviar.',
  fuente: 'Algunas fuentes oficiales no respondieron (portal caído, captcha o tiempo agotado). No es un problema '
    + 'de tus datos: el equipo de cumplimiento revisará esas fuentes. Si quieres, puedes volver a enviar para repetirlas.',
};

function pintarFallas(c) {
  const lista = $('#estado-fallas');
  const acciones = $('#acciones-falla');
  lista.replaceChildren();
  const fallidas = (c && c.fallidas) || [];
  fallidas.forEach(f => {
    const li = document.createElement('li');
    if (f.causa === 'datos') li.className = 'causa-datos';
    li.textContent = `${f.fuente}${f.sujeto ? ` (${f.sujeto})` : ''}: ${f.motivo || 'no respondió'}`;
    lista.appendChild(li);
  });
  lista.hidden = !fallidas.length;
  acciones.hidden = !(c && c.puede_corregir);
  // Si un dato fue rechazado, corregir es lo principal; si no, repetir el envío
  $('#btn-corregir').className = c && c.causa === 'datos' ? 'btn' : 'btn secundario';
  $('#btn-reintentar').className = c && c.causa === 'datos' ? 'btn secundario' : 'btn';
}

async function reabrir() {
  const { ok, data } = await api('/api/postulacion/reabrir', { method: 'POST' });
  if (!ok) { errorGeneral(data.error); return false; }
  clearTimeout(state.sondeo);
  state.estado = 'borrador';
  state.consulta = null;
  state.maxPaso = PASOS.indexOf('enviar');
  return true;
}

$('#btn-corregir').addEventListener('click', async () => {
  if (!(await reabrir())) return;
  pintarEmpresa();
  pintarDocumentos();
  pintarReps();
  const c = state.consultaAnterior;
  // Si el dato rechazado es de un representante (cédula, fecha), se abre ese paso
  const empresa = String(state.datos.razon_social || '').trim().toUpperCase();
  const deRep = c && (c.fallidas || []).some(f => f.causa === 'datos' && f.sujeto
    && f.sujeto.trim().toUpperCase() !== empresa);
  irA(deRep ? 'representantes' : 'empresa');
});

$('#btn-reintentar').addEventListener('click', async () => {
  const btn = $('#btn-reintentar');
  btn.disabled = true;
  const listo = await reabrir();
  btn.disabled = false;
  if (!listo) return;
  pintarEmpresa();
  pintarDocumentos();
  pintarReps();
  irA('enviar');
});

function sondear() {
  clearTimeout(state.sondeo);
  const c = state.consulta;
  if (c && ['done', 'error'].includes(c.status)) return;
  state.sondeo = setTimeout(async () => {
    const { ok, data } = await api('/api/postulacion');
    if (ok) { state.consulta = data.consulta; pintarEstado(); }
    sondear();
  }, 5000);
}

// ── Carga inicial ──────────────────────────────────────────────────
async function cargar() {
  const { ok, status, data } = await api('/api/postulacion');
  if (status === 401) { irA('cuenta'); return; }
  if (!ok) {
    $('#cargando').hidden = true;
    errorGeneral(status === 404
      ? 'Esta cuenta no tiene una postulación de proveedor. Cierra sesión y crea una cuenta nueva para postularte.'
      : data.error);
    $('#sesion').hidden = false;
    return;
  }
  Object.assign(state, {
    estado: data.estado, nit: data.nit || '', datos: data.datos || {},
    reps: data.representantes || [], documentos: data.documentos || {}, consulta: data.consulta,
    enviada_at: data.enviada_at,
  });
  $('#sesion').hidden = false;
  $('#sesion-nombre').textContent = (data.contacto && data.contacto.nombre) || '';
  if (state.estado === 'borrador') {
    pintarEmpresa();
    pintarDocumentos();
    pintarReps();
    // Al recargar se vuelve al paso de la URL; con representantes guardados se puede llegar a la revisión
    const enUrl = location.hash.slice(1);
    state.maxPaso = Math.max(state.maxPaso || 0, PASOS.indexOf(state.reps.length ? 'enviar' : 'empresa'));
    const destino = PASOS_EDITABLES.includes(enUrl) && PASOS.indexOf(enUrl) <= state.maxPaso ? enUrl : 'empresa';
    state.paso = null;
    irA(destino);
  } else {
    irA('estado');
    pintarEstado();
    sondear();
  }
}

// ── Eventos ────────────────────────────────────────────────────────
$('#form-cuenta').addEventListener('submit', async e => {
  e.preventDefault();
  const f = e.target;
  limpiarErrores(f);
  const val = n => f.elements[n].value;
  if (val('password') !== val('password2')) {
    marcarError($('[data-err="password2"]'), f.elements.password2, 'Las contraseñas no coinciden.');
    return;
  }
  const btn = $('button[type=submit]', f);
  btn.disabled = true;
  const { ok, data } = await api('/api/registro', { method: 'POST', json: {
    razon_social: val('razon_social').trim(), nit: val('nit').trim(), nombre: val('nombre').trim(),
    email: val('email').trim(), password: val('password') } });
  btn.disabled = false;
  if (!ok) { mostrarErroresCampos(data.campos); errorGeneral(data.error, data.campos); return; }
  await cargar();
});

$('#form-empresa').addEventListener('submit', async e => {
  e.preventDefault();
  if (await guardarBorrador()) {
    pintarReps();
    irA('representantes');
  }
});

$('#btn-agregar-rep').addEventListener('click', () => {
  const fs = agregarRep();
  $('[data-r="nombre"]', fs).focus();
});

$('#btn-reps-continuar').addEventListener('click', async () => {
  if (await guardarBorrador()) {
    pintarReps();
    irA('enviar');
  }
});

// Guarda lo escrito sin mostrar errores: al volver atrás no se pierde nada y nada lo impide
async function guardarEnSilencio() {
  const datos = leerEmpresa();
  const reps = leerReps().filter(r => Object.keys(r).length);
  const { ok, data } = await api('/api/postulacion', { method: 'PUT', json: { datos, representantes: reps } });
  if (ok) { state.datos = data.datos || {}; state.reps = data.representantes || []; }
  else { state.datos = datos; state.reps = reps; }
}

// Cambio de paso desde los pasos de arriba, «← Volver» o el botón «Atrás» del navegador.
// Hacia atrás siempre se puede; hacia adelante se guarda y valida como con «Guardar y continuar».
async function navegar(destino, opciones = {}) {
  if (state.estado !== 'borrador' || !PASOS_EDITABLES.includes(destino) || destino === state.paso) return;
  const desde = PASOS.indexOf(state.paso);
  const hasta = PASOS.indexOf(destino);
  limpiarErrores();
  if (hasta < desde) {
    if (state.paso !== 'enviar') await guardarEnSilencio();
  } else if (!(await guardarBorrador())) {
    // guardarBorrador ya llevó al paso con el error: se corrige la URL para que coincida
    if (opciones.historial === false) history.replaceState({ paso: state.paso }, '', `#${state.paso}`);
    return;
  }
  if (destino === 'representantes') pintarReps();
  irA(destino, opciones);
}

$$('[data-ir]').forEach(b => b.addEventListener('click', () => navegar(b.dataset.ir)));
$$('#pasos li').forEach(li => $('button', li).addEventListener('click', () => navegar(li.dataset.paso)));
window.addEventListener('popstate', e => {
  const paso = (e.state && e.state.paso) || location.hash.slice(1);
  if (PASOS_EDITABLES.includes(paso)) navegar(paso, { historial: false });
});

$('#acepto').addEventListener('change', e => { $('#btn-enviar').disabled = !e.target.checked; });

$('#btn-enviar').addEventListener('click', async () => {
  const btn = $('#btn-enviar');
  btn.disabled = true;
  limpiarErrores();
  const { ok, status, data } = await api('/api/postulacion/enviar', { method: 'POST',
    json: { datos: state.datos, representantes: state.reps } });
  if (!ok) {
    btn.disabled = !$('#acepto').checked;
    if (status === 409) { await cargar(); return; }
    pintarEmpresa();
    pintarReps();
    const paso = mostrarErroresCampos(data.campos);
    if (paso) irA(paso);
    errorGeneral(data.error, data.campos);
    return;
  }
  state.estado = 'enviada';
  state.consulta = data.consulta;
  state.enviada_at = new Date().toISOString();
  irA('estado');
  pintarEstado();
  sondear();
});

$$('[data-doc]').forEach(caja => {
  const tipo = caja.dataset.doc;
  const zona = $('.zona-carga', caja);
  $('input[type=file]', caja).addEventListener('change', e => subirDocumento(tipo, e.target.files[0]));
  ['dragenter', 'dragover'].forEach(ev => zona.addEventListener(ev, e => { e.preventDefault(); zona.classList.add('sobre'); }));
  ['dragleave', 'drop'].forEach(ev => zona.addEventListener(ev, e => { e.preventDefault(); zona.classList.remove('sobre'); }));
  zona.addEventListener('drop', e => subirDocumento(tipo, e.dataTransfer.files[0]));
});

cargar();
