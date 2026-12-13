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

const state = { estado: null, nit: '', datos: {}, reps: [], consulta: null, sondeo: null };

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

function errorGeneral(msg) {
  const el = $('#error-general');
  el.textContent = msg || '';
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

function irA(paso) {
  PASOS.forEach(p => { $(`#paso-${p}`).hidden = p !== paso; });
  $('#cargando').hidden = true;
  const idx = PASOS.indexOf(paso);
  $$('#pasos li').forEach((li, i) => {
    li.classList.toggle('actual', i === idx);
    li.classList.toggle('hecho', i < idx || paso === 'estado');
    if (i === idx) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current');
  });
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
    errorGeneral(data.error);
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

async function subirDocumento(archivo) {
  const aviso = $('#estado-carga');
  if (!archivo) return;
  if (archivo.size > 20 * 1024 * 1024) {
    aviso.className = 'aviso error'; aviso.textContent = 'El archivo supera 20 MB.'; aviso.hidden = false; return;
  }
  aviso.className = 'aviso'; aviso.textContent = `Leyendo ${archivo.name}…`; aviso.hidden = false;
  const form = new FormData();
  form.append('file', archivo);
  const { ok, data } = await api('/api/upload', { method: 'POST', form });
  $('#archivo').value = '';
  const d = (ok && data.datos) || {};
  if (!ok || d.error) {
    aviso.className = 'aviso error';
    aviso.textContent = (d.error || data.error || 'No se pudo leer el documento.') + ' Puedes escribir los datos a mano.';
    return;
  }
  if (!['rut', 'camara_comercio'].includes(data.tipo)) {
    aviso.className = 'aviso error';
    aviso.textContent = 'El documento no parece un RUT ni un certificado de Cámara de Comercio. Escribe los datos a mano.';
    return;
  }
  let llenados = 0;
  const empresa = leerEmpresa();
  CAMPOS_EMPRESA.forEach(k => {
    const v = String(d[k] || '').trim();
    if (v) { empresa[k] = v; llenados++; }
  });
  state.datos = empresa;
  pintarEmpresa();

  // Representantes: se agregan los que no estén ya (mismo nombre)
  const extraidos = (Array.isArray(d.representantes_legales) ? d.representantes_legales : [])
    .filter(r => r && String(r.nombre || '').trim())
    .map(r => ({ nombre: String(r.nombre).trim(), cargo: String(r.cargo || '').trim(),
                 cedula: soloDigitos(r.cedula || r.numero_documento) }));
  const actuales = leerReps().filter(r => Object.keys(r).length);
  const nombres = new Set(actuales.map(r => (r.nombre || '').toUpperCase()));
  const nuevos = extraidos.filter(r => !nombres.has(r.nombre.toUpperCase()));
  state.reps = actuales.concat(nuevos);
  pintarReps();

  const partes = [`Se llenaron ${llenados} campo(s) de la empresa`];
  if (nuevos.length) partes.push(`${nuevos.length} representante(s) legal(es)`);
  let msg = partes.join(' y ') + '. Revísalos antes de seguir.';
  const nitDoc = soloDigitos(d.nit);
  if (nitDoc && state.nit && nitDoc !== state.nit) {
    msg += ` Atención: el NIT del documento (${nitDoc}) no coincide con el de tu cuenta (${state.nit}).`;
    aviso.className = 'aviso error';
  } else {
    aviso.className = 'aviso ok';
  }
  aviso.textContent = msg;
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
  relleno.style.width = `${c.porcentaje || 0}%`;
  $('#progreso').setAttribute('aria-valuenow', c.porcentaje || 0);
  if (c.status === 'done') {
    $('#estado-titulo').textContent = 'Verificación terminada';
    detalle.textContent = 'Ya puedes ver el reporte con el resultado de cada lista consultada.';
    relleno.style.width = '100%';
    btn.href = c.reporte_url; btn.hidden = false;
  } else if (c.status === 'error') {
    $('#estado-titulo').textContent = 'La verificación tuvo un problema';
    detalle.textContent = 'Algunas fuentes no respondieron. El equipo de cumplimiento revisará tu postulación.';
  } else {
    detalle.textContent = `Consultando fuentes: ${c.completadas || 0} de ${c.total || '…'}. Puede tardar varios minutos; puedes cerrar esta página y volver después.`;
  }
}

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
    reps: data.representantes || [], consulta: data.consulta, enviada_at: data.enviada_at,
  });
  $('#sesion').hidden = false;
  $('#sesion-nombre').textContent = (data.contacto && data.contacto.nombre) || '';
  if (state.estado === 'borrador') {
    pintarEmpresa();
    pintarReps();
    irA('empresa');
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
  if (!ok) { mostrarErroresCampos(data.campos); errorGeneral(data.error); return; }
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

$$('[data-ir]').forEach(b => b.addEventListener('click', () => irA(b.dataset.ir)));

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
    errorGeneral(data.error);
    return;
  }
  state.estado = 'enviada';
  state.consulta = data.consulta;
  state.enviada_at = new Date().toISOString();
  irA('estado');
  pintarEstado();
  sondear();
});

const zona = $('#zona-carga');
$('#archivo').addEventListener('change', e => subirDocumento(e.target.files[0]));
['dragenter', 'dragover'].forEach(ev => zona.addEventListener(ev, e => { e.preventDefault(); zona.classList.add('sobre'); }));
['dragleave', 'drop'].forEach(ev => zona.addEventListener(ev, e => { e.preventDefault(); zona.classList.remove('sobre'); }));
zona.addEventListener('drop', e => subirDocumento(e.dataTransfer.files[0]));

cargar();
