// Postulación de proveedores: cuenta → empresa → representantes → envío → estado.
'use strict';

const $ = (sel, raiz = document) => raiz.querySelector(sel);
const $$ = (sel, raiz = document) => Array.from(raiz.querySelectorAll(sel));
const PASOS = ['cuenta', 'empresa', 'representantes', 'enviar'];
const CAMPOS_EMPRESA = ['razon_social', 'ciudad', 'direccion', 'tipo_empresa', 'fecha_constitucion', 'objeto_social'];
const CAMPOS_REP = ['nombre', 'cargo', 'tipo_documento', 'cedula', 'fecha_expedicion'];
const CAMPOS_REP_CONTENIDO = ['nombre', 'cargo', 'cedula', 'fecha_expedicion'];
const MAX_REPS = 10;
const DOCS_ALFANUM = new Set(['PA', 'CE', 'PPT', 'PEP']);
const ETIQUETAS = {
  razon_social: 'Razón social', ciudad: 'Ciudad', direccion: 'Dirección', tipo_empresa: 'Tipo de sociedad',
  fecha_constitucion: 'Fecha de constitución', objeto_social: 'Objeto social',
  nombre: 'Nombre', cargo: 'Cargo', tipo_documento: 'Tipo de documento', cedula: 'Documento', fecha_expedicion: 'Fecha de expedición',
};

const state = {
  estado: null, nit: '', datos: {}, reps: [], documentos: {}, consulta: null, sondeo: null,
  cromaDisponible: false, cromaAutoIntentado: false, ruesEmpresa: null, repVerificaciones: {},
};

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
      const fs = $$('#lista-reps .rep').filter(f => CAMPOS_REP_CONTENIDO.some(k => {
        const el = $(`[data-r="${k}"]`, f);
        return el && el.value.trim();
      }))[Number(m[1])];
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
  const anterior = state.paso;
  const prevIdx = anterior ? PASOS.indexOf(anterior) : -1;
  const idx = PASOS.indexOf(paso);
  PASOS.forEach(p => {
    const sec = $(`#paso-${p}`);
    if (!sec) return;
    sec.classList.remove('paso-enter-next', 'paso-enter-prev');
    sec.hidden = p !== paso;
  });
  $('#cargando').hidden = true;
  state.paso = paso;
  state.maxPaso = Math.max(state.maxPaso || 0, idx);
  const editable = state.estado === 'borrador';
  const enviada = !!state.estado && !editable;
  $$('#pasos li').forEach((li, i) => {
    li.classList.toggle('actual', i === idx);
    li.classList.toggle('hecho', enviada || i < idx || (i === 0 && !!state.estado));
    const btn = $('button', li);
    // Con la cuenta creada se puede ir a «Cuenta» y a cualquier paso ya alcanzado; enviada, a todos (solo lectura)
    const alcanzable = enviada || (editable && (li.dataset.paso === 'cuenta' || (PASOS_EDITABLES.includes(li.dataset.paso) && i <= state.maxPaso)));
    btn.disabled = !alcanzable || i === idx;
    btn.title = alcanzable ? '' : (state.estado ? 'Complete los pasos anteriores' : 'Primero cree la cuenta');
    if (i === idx) btn.setAttribute('aria-current', 'step'); else btn.removeAttribute('aria-current');
  });
  // El botón «Atrás» del navegador también cambia de paso (#empresa, #representantes, #enviar)
  const conCuenta = !!state.estado;
  $('#cuenta-lista').hidden = !conCuenta;
  if (conCuenta) {
    $('#cuenta-h1').textContent = 'Tu cuenta';
    $('#cuenta-sub').textContent = 'Con esta cuenta completas la postulación y consultas su estado y el reporte de verificación.';
  }
  $('#form-cuenta').hidden = conCuenta;
  if (historial && anterior !== paso && conCuenta) {
    const metodo = anterior && PASOS.includes(anterior) ? 'pushState' : 'replaceState';
    history[metodo]({ paso }, '', `#${paso}`);
  } else if (historial && !conCuenta && location.hash) {
    history.replaceState(null, '', location.pathname);
  }
  if (paso === 'enviar') {
    pintarResumen($('#resumen'));
    const btnEnviar = $('#btn-enviar');
    const acepto = $('#acepto');
    if (btnEnviar && acepto) btnEnviar.disabled = !acepto.checked;
  }
  const secActiva = $(`#paso-${paso}`);
  const reducido = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  if (secActiva && prevIdx >= 0 && idx >= 0 && prevIdx !== idx && !reducido) {
    const animClase = idx > prevIdx ? 'paso-enter-next' : 'paso-enter-prev';
    void secActiva.offsetWidth;
    secActiva.classList.add(animClase);
    secActiva.addEventListener('animationend', () => {
      secActiva.classList.remove('paso-enter-next', 'paso-enter-prev');
    }, { once: true });
  }
  if (secActiva && window.ForsetiMotion && typeof window.ForsetiMotion.observe === 'function') {
    window.ForsetiMotion.observe(secActiva);
  }
  const primero = $(`#paso-${paso} input:not([readonly]), #paso-${paso} button`);
  window.scrollTo({ top: 0, behavior: reducido ? 'auto' : 'smooth' });
  if (primero && editable) primero.focus({ preventScroll: true });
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
    const tieneContenido = CAMPOS_REP_CONTENIDO.some(k => r[k]);
    if (!tieneContenido) return {};
    if (!r.tipo_documento && fs.dataset.tipoDocumento) {
      r.tipo_documento = fs.dataset.tipoDocumento;
    }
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
  const tipoDoc = String(r.tipo_documento || 'CC').trim().toUpperCase() || 'CC';
  fs.dataset.tipoDocumento = tipoDoc;
  $$('[data-r]', fs).forEach(i => {
    i.id = `rep${n}-${i.dataset.r}`;
    i.previousElementSibling.htmlFor = i.id;
    i.value = i.dataset.r === 'tipo_documento' ? tipoDoc : (r[i.dataset.r] || '');
  });
  const selTipo = $('[data-r="tipo_documento"]', fs);
  if (selTipo) {
    selTipo.addEventListener('change', () => { fs.dataset.tipoDocumento = selTipo.value || 'CC'; });
  }
  const cromaBar = $('.rep-croma-bar', fs);
  if (cromaBar) {
    cromaBar.hidden = !state.cromaDisponible;
    const btnVer = $('.btn-verificar-rep', fs);
    if (btnVer) btnVer.addEventListener('click', () => verificarPersonaRep(fs));
    const docLimpio = limpiarDoc(r.cedula || r.numero_documento || '', tipoDoc);
    const claveVer = docLimpio ? `${tipoDoc}:${docLimpio}` : '';
    if (claveVer && state.repVerificaciones[claveVer]) {
      pintarBadgesRep($('.rep-badges', fs), state.repVerificaciones[claveVer]);
    }
  }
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
async function guardarBorrador(opciones = {}) {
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
    if (paso) irA(paso, opciones);
    return false;
  }
  state.datos = data.datos || {};
  state.reps = data.representantes || [];
  return true;
}

// ── Autocompletar con RUT o Cámara de Comercio ─────────────────────
function soloDigitos(s) { return String(s || '').split('-')[0].replace(/\D/g, ''); }
function limpiarDoc(s, tipo) {
  const t = String(tipo || 'CC').trim().toUpperCase();
  const raw = String(s || '').trim().toUpperCase();
  return DOCS_ALFANUM.has(t) ? raw.replace(/[^0-9A-Z]/g, '') : soloDigitos(raw);
}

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
    .map(r => {
      const tipoDoc = String(r.tipo_documento || 'CC').trim().toUpperCase() || 'CC';
      return {
        nombre: String(r.nombre).trim(),
        cargo: String(r.cargo || '').trim(),
        tipo_documento: tipoDoc,
        cedula: limpiarDoc(r.cedula || r.numero_documento, tipoDoc),
      };
    });
  const reps = leerReps().filter(r => Object.keys(r).length);
  let nuevos = 0, completados = 0;
  extraidos.forEach(x => {
    const igual = reps.find(r => claveNombre(r.nombre) === claveNombre(x.nombre));
    if (!igual) { reps.push(x); nuevos++; return; }
    let cambio = false;
    ['cedula', 'cargo', 'tipo_documento'].forEach(k => {
      if (x[k] && (!igual[k] || (k === 'tipo_documento' && igual[k] === 'CC' && x[k] !== 'CC'))) {
        igual[k] = x[k];
        cambio = true;
      }
    });
    if (cambio) completados++;
  });
  state.reps = reps;
  pintarReps();

  const partes = [];
  if (llenados) partes.push(`${llenados} ${llenados === 1 ? 'campo de la empresa' : 'campos de la empresa'}`);
  if (nuevos) partes.push(`${nuevos} ${nuevos === 1 ? 'representante legal' : 'representantes legales'}`);
  if (completados) partes.push(`datos de ${completados} ${completados === 1 ? 'representante ya agregado' : 'representantes ya agregados'}`);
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

// ── Autollenado y verificación con Croma API (RUES + CC/PEP) ───────
function _crearBadge(texto, tipo = 'info') {
  const span = document.createElement('span');
  span.className = `croma-badge croma-badge-${tipo}`;
  span.textContent = texto;
  return span;
}

function _formatoCOP(valor) {
  if (valor === null || valor === undefined || valor === '') return null;
  const num = Number(valor);
  if (!Number.isFinite(num)) return null;
  try {
    return new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 }).format(num);
  } catch (e) {
    return `$${Math.round(num).toLocaleString('es-CO')}`;
  }
}

function _fechaDDMMAAAA(v) {
  const s = String(v || '').trim();
  const iso = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (iso) return `${iso[3]}/${iso[2]}/${iso[1]}`;
  if (/^\d{2}\/\d{2}\/\d{4}$/.test(s)) return s;
  return '';
}

function _setEstadoCroma(clase, msg) {
  ['#croma-rues-status', '#croma-reps-status'].forEach(sel => {
    const el = $(sel);
    if (!el) return;
    el.className = 'croma-status' + (clase ? ` ${clase}` : '');
    el.textContent = msg || '';
  });
}

function pintarTarjetaRues(emp) {
  const card = $('#croma-rues-card');
  if (!card) return;
  card.textContent = '';
  if (!emp || !emp.encontrado) { card.hidden = true; return; }

  const head = document.createElement('div');
  head.className = 'croma-card-head';
  const left = document.createElement('div');
  const title = document.createElement('div');
  title.className = 'croma-card-title';
  title.textContent = emp.razon_social || 'Información RUES (Croma)';
  const sub = document.createElement('div');
  sub.className = 'croma-card-sub';
  const nitTxt = emp.nit ? `NIT ${emp.nit}${emp.dv ? '-' + emp.dv : ''}` : '';
  const siglaTxt = emp.sigla ? ` · Sigla: ${emp.sigla}` : '';
  sub.textContent = `${nitTxt}${siglaTxt} · Fuente: RUES (Croma API)`.replace(/^\s*·\s*/, '');
  left.append(title, sub);

  const estadoMat = String(emp.estado_matricula || '').trim().toUpperCase();
  const esActiva = estadoMat === 'ACTIVA';
  head.append(left, _crearBadge(estadoMat ? (esActiva ? 'Matrícula activa' : `Matrícula ${estadoMat.toLowerCase()}`) : 'Estado no informado', esActiva ? 'ok' : 'danger'));
  card.appendChild(head);

  // Alertas destacadas
  const alertas = [];
  const anoActual = new Date().getFullYear();
  const ultRen = emp.ultimo_ano_renovado ? Number(emp.ultimo_ano_renovado) : null;
  if (emp.extincion_dominio === true) {
    alertas.push({ tipo: 'danger', texto: 'Alerta crítica: la empresa registra anotación de extinción de dominio en RUES.' });
  }
  if (estadoMat && !esActiva) {
    alertas.push({ tipo: 'danger', texto: `Matrícula mercantil no activa (${estadoMat.toLowerCase()}).` });
  }
  if (!ultRen || ultRen < anoActual - 1) {
    alertas.push({ tipo: 'warn', texto: ultRen ? `Matrícula vencida: último año renovado ${ultRen}.` : 'Sin año de renovación registrado en RUES.' });
  }
  if (alertas.length) {
    const wrap = document.createElement('div');
    wrap.className = 'croma-alerts';
    alertas.forEach(a => {
      const div = document.createElement('div');
      div.className = `croma-alert croma-alert-${a.tipo}`;
      div.textContent = a.texto;
      wrap.appendChild(div);
    });
    card.appendChild(wrap);
  }

  // Datos mercantiles
  const ciiusTxt = Array.isArray(emp.ciius) && emp.ciius.length
    ? emp.ciius.join(', ')
    : [emp.ciiu_principal, emp.ciiu_secundario].filter(Boolean).join(', ');
  const pares = [
    ['Cámara de Comercio', emp.camara_comercio],
    ['Matrícula', emp.matricula],
    ['Último año renovado', ultRen ? String(ultRen) : ''],
    ['Organización jurídica', emp.organizacion_juridica],
    ['Fecha de matrícula', emp.fecha_matricula],
    ['CIIU', ciiusTxt],
  ].filter(([, v]) => v);
  if (pares.length) {
    const grid = document.createElement('div');
    grid.className = 'croma-grid';
    pares.forEach(([k, v]) => {
      const box = document.createElement('div');
      box.className = 'croma-kv';
      const dk = document.createElement('div');
      dk.className = 'croma-k';
      dk.textContent = k;
      const dv = document.createElement('div');
      dv.className = 'croma-v';
      dv.textContent = String(v);
      box.append(dk, dv);
      grid.appendChild(box);
    });
    card.appendChild(grid);
  }

  // Resumen financiero si existe
  const fin = emp.financieros;
  if (fin && typeof fin === 'object') {
    const finPares = [
      ['Activos', _formatoCOP(fin.activos)],
      ['Pasivos', _formatoCOP(fin.pasivos)],
      ['Patrimonio', _formatoCOP(fin.patrimonio)],
      ['Ingresos', _formatoCOP(fin.ingresos)],
      ['Utilidad', _formatoCOP(fin.utilidad)],
    ].filter(([, v]) => v);
    if (finPares.length) {
      const finBox = document.createElement('div');
      finBox.className = 'croma-fin';
      const ft = document.createElement('div');
      ft.className = 'croma-fin-title';
      ft.textContent = fin.ano ? `Resumen financiero reportado (${fin.ano})` : 'Resumen financiero reportado';
      const fgrid = document.createElement('div');
      fgrid.className = 'croma-grid';
      finPares.forEach(([k, v]) => {
        const box = document.createElement('div');
        box.className = 'croma-kv';
        const dk = document.createElement('div');
        dk.className = 'croma-k';
        dk.textContent = k;
        const dv = document.createElement('div');
        dv.className = 'croma-v';
        dv.textContent = v;
        box.append(dk, dv);
        fgrid.appendChild(box);
      });
      finBox.append(ft, fgrid);
      card.appendChild(finBox);
    }
  }

  card.hidden = false;
}

async function autocompletarConRues({ automatico = false } = {}) {
  if (!state.cromaDisponible || state.estado !== 'borrador') return;
  const botones = [$('#btn-croma-rues'), $('#btn-croma-rues-reps')].filter(Boolean);
  botones.forEach(b => { b.disabled = true; });
  _setEstadoCroma('', 'Consultando RUES en Croma…');

  const { ok, status, data } = await api('/api/croma/autollenar-empresa', {
    method: 'POST',
    json: { guardar_borrador: true },
  });
  botones.forEach(b => { b.disabled = false; });
  if (status === 401) { location.href = '/login'; return; }
  if (!ok || !data.ok || !data.empresa) {
    const msg = data.error || 'No se pudo consultar RUES en Croma.';
    _setEstadoCroma(automatico ? '' : 'error', automatico ? `RUES automático no disponible: ${msg}` : msg);
    return;
  }

  const emp = data.empresa;
  state.ruesEmpresa = emp;
  pintarTarjetaRues(emp);

  // Llenado NO destructivo de datos de la empresa
  const empresa = leerEmpresa();
  let llenadosEmp = 0;
  const mapaEmp = {
    razon_social: String(emp.razon_social || '').trim(),
    tipo_empresa: String(emp.organizacion_juridica || '').trim().slice(0, 50),
    fecha_constitucion: _fechaDDMMAAAA(emp.fecha_matricula),
  };
  Object.entries(mapaEmp).forEach(([k, v]) => {
    if (v && !empresa[k]) { empresa[k] = v; llenadosEmp++; }
  });
  state.datos = empresa;
  pintarEmpresa();

  // Auto-poblar representantes legales evitando duplicados por número de documento o nombre
  const extraidos = (Array.isArray(emp.representantes_legales) ? emp.representantes_legales : [])
    .filter(r => r && (String(r.nombre || '').trim() || String(r.numero_documento || r.cedula || '').trim()))
    .map(r => {
      const tipoDoc = String(r.tipo_documento || 'CC').trim().toUpperCase() || 'CC';
      return {
        nombre: String(r.nombre || '').trim(),
        cargo: String(r.cargo || '').trim(),
        tipo_documento: tipoDoc,
        cedula: limpiarDoc(r.numero_documento || r.cedula, tipoDoc),
      };
    });

  const reps = leerReps().filter(r => Object.keys(r).length);
  let nuevos = 0, completados = 0;
  extraidos.forEach(x => {
    const igual = reps.find(r =>
      (x.cedula && r.cedula && limpiarDoc(r.cedula, r.tipo_documento) === x.cedula)
      || (x.nombre && r.nombre && claveNombre(r.nombre) === claveNombre(x.nombre))
    );
    if (!igual) {
      if (reps.length < MAX_REPS) { reps.push(x); nuevos++; }
      return;
    }
    let cambio = false;
    ['nombre', 'cedula', 'cargo', 'tipo_documento'].forEach(k => {
      if (x[k] && (!igual[k] || (k === 'tipo_documento' && igual[k] === 'CC' && x[k] !== 'CC'))) {
        igual[k] = x[k];
        cambio = true;
      }
    });
    if (cambio) completados++;
  });
  state.reps = reps;
  pintarReps();

  const partes = [];
  if (llenadosEmp) partes.push(`${llenadosEmp} ${llenadosEmp === 1 ? 'campo de la empresa' : 'campos de la empresa'}`);
  if (nuevos) partes.push(`${nuevos} ${nuevos === 1 ? 'representante legal' : 'representantes legales'}`);
  if (completados) partes.push(`datos de ${completados} ${completados === 1 ? 'representante' : 'representantes'}`);
  _setEstadoCroma('ok', partes.length
    ? `RUES cargado: se completaron ${partes.join(', ')}.`
    : 'Información RUES consultada (sin campos vacíos por completar).');
}

function pintarBadgesRep(contenedor, resultado) {
  if (!contenedor) return;
  contenedor.textContent = '';
  if (!resultado) return;
  if (resultado.error) {
    contenedor.appendChild(_crearBadge(resultado.error, 'danger'));
    return;
  }

  const reg = resultado.registraduria || {};
  const est = String(reg.estado || reg.status || '').toUpperCase();
  if (reg.consultada) {
    if (est === 'ALIVE') contenedor.appendChild(_crearBadge('Cédula vigente', 'ok'));
    else if (est === 'DECEASED') contenedor.appendChild(_crearBadge('Cédula cancelada (fallecido)', 'danger'));
    else if (est === 'NO_ENCONTRADA') contenedor.appendChild(_crearBadge('Cédula no encontrada', 'warn'));
    else if (est) contenedor.appendChild(_crearBadge(`Registraduría: ${est.toLowerCase().replaceAll('_', ' ')}`, 'info'));
  }

  const pep = resultado.pep || {};
  if (pep.consultada) {
    if (pep.exposed_now) contenedor.appendChild(_crearBadge('PEP activo', 'danger'));
    if (pep.related_to_exposed_now) contenedor.appendChild(_crearBadge('Familiar PEP', 'warn'));
    if (!pep.exposed_now && !pep.related_to_exposed_now) {
      contenedor.appendChild(_crearBadge('Sin alerta PEP', 'ok'));
    }
  }
}

async function verificarPersonaRep(fs) {
  const btn = $('.btn-verificar-rep', fs);
  const badges = $('.rep-badges', fs);
  const tipoEl = $('[data-r="tipo_documento"]', fs);
  const docEl = $('[data-r="cedula"]', fs);
  const nomEl = $('[data-r="nombre"]', fs);
  const tipoDoc = String((tipoEl && tipoEl.value) || fs.dataset.tipoDocumento || 'CC').trim().toUpperCase() || 'CC';
  const numDoc = limpiarDoc(docEl ? docEl.value : '', tipoDoc);
  if (!numDoc) {
    pintarBadgesRep(badges, { error: 'Ingresa el número de documento para verificar.' });
    if (docEl) docEl.focus();
    return;
  }

  if (btn) btn.disabled = true;
  if (badges) {
    badges.textContent = '';
    badges.appendChild(_crearBadge('Verificando CC/PEP…', 'info'));
  }

  const { ok, status, data } = await api('/api/croma/autollenar-persona', {
    method: 'POST',
    json: { tipo_documento: tipoDoc, numero_documento: numDoc },
  });
  if (btn) btn.disabled = false;
  if (status === 401) { location.href = '/login'; return; }
  if (!ok || !data.ok) {
    pintarBadgesRep(badges, { error: data.error || 'No se pudo verificar el documento.' });
    return;
  }

  state.repVerificaciones[`${tipoDoc}:${numDoc}`] = data;
  pintarBadgesRep(badges, data);
  if (data.nombre && nomEl && !nomEl.value.trim()) {
    nomEl.value = data.nombre;
  }
}

async function verificarEstadoCroma() {
  const { ok, data } = await api('/api/croma/estado');
  state.cromaDisponible = !!(ok && data && data.disponible);
  const barEmp = $('#croma-rues-bar');
  const barReps = $('#croma-reps-bar');
  if (barEmp) barEmp.hidden = !state.cromaDisponible;
  if (barReps) barReps.hidden = !state.cromaDisponible;
  $$('#lista-reps .rep-croma-bar').forEach(el => { el.hidden = !state.cromaDisponible; });
  if (state.cromaDisponible && state.estado === 'borrador' && state.reps.length === 0 && !state.cromaAutoIntentado) {
    state.cromaAutoIntentado = true;
    await autocompletarConRues({ automatico: true });
  }
}

// ── Estado después del envío ───────────────────────────────────────
function pintarEstado() {
  const c = state.consulta;
  $('#estado-fecha').textContent = state.enviada_at
    ? `Enviada el ${new Date(state.enviada_at).toLocaleString('es-CO', { dateStyle: 'long', timeStyle: 'short' })}` : '';
  $('#enviada').hidden = false;
  $('#paso-estado').hidden = false;
  const relleno = $('#progreso-relleno');
  const detalle = $('#estado-detalle');
  const btn = $('#btn-reporte');
  if (!c) {
    $('#estado-titulo').textContent = 'Verificación en listas restrictivas';
    detalle.textContent = 'La verificación está por iniciar.';
    btn.hidden = true;
    pintarFallas(null);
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
    btn.hidden = true;
  } else {
    $('#estado-titulo').textContent = 'Verificación en listas restrictivas';
    detalle.textContent = `Consultando fuentes: ${c.completadas || 0} de ${c.total || '…'}. Puede tardar varios minutos; puedes cerrar esta página y volver después.`;
    btn.hidden = true;
  }
}

// Qué pasó, en palabras del proveedor, según la causa que calcula el servidor
const TEXTO_CAUSA = {
  interrumpida: 'La verificación se interrumpió porque el servidor se reinició mientras consultaba. '
    + 'No fue por tus datos: vuelve a enviar la postulación para repetirla.',
  datos: 'Una fuente rechazó un dato de la postulación (abajo verás cuál). Revisa el número de documento '
    + 'o la fecha de expedición, corrígelo y vuelve a enviar.',
  fuente: 'Algunas fuentes oficiales no respondieron (portal caído, captcha o tiempo agotado). No es un problema '
    + 'de tus datos: el equipo de cumplimiento revisará esas fuentes. Si quieres, puedes reintentar solo las fallidas.',
};

function pintarFallas(c) {
  const lista = $('#estado-fallas');
  const acciones = $('#acciones-falla');
  const btnFallidas = $('#btn-reintentar-fallidas');
  const btnCorregir = $('#btn-corregir');
  const btnReintentar = $('#btn-reintentar');
  if (!lista || !acciones) return;
  lista.replaceChildren();
  const fallidas = (c && c.fallidas) || [];
  fallidas.forEach(f => {
    const li = document.createElement('li');
    if (f.causa === 'datos') li.className = 'causa-datos';
    li.textContent = `${f.fuente}${f.sujeto ? ` (${f.sujeto})` : ''}: ${f.motivo || 'no respondió'}`;
    lista.appendChild(li);
  });
  lista.hidden = !fallidas.length;
  const esInterrumpidaSinResultados = !!(c && (c.causa === 'interrumpida' || (c.status === 'error' && !(c.completadas > 0))));
  const puedeReintentarFallidas = !!(
    c
    && c.job_id
    && c.causa !== 'datos'
    && !esInterrumpidaSinResultados
    && fallidas.length > 0
  );
  const puedeCorregir = !!(c && c.puede_corregir);
  if (btnFallidas) {
    btnFallidas.hidden = !puedeReintentarFallidas;
    btnFallidas.disabled = false;
    btnFallidas.textContent = 'Reintentar solo las fallidas';
  }
  if (btnCorregir) btnCorregir.hidden = !puedeCorregir;
  if (btnReintentar) btnReintentar.hidden = !puedeCorregir;
  acciones.hidden = !(puedeCorregir || puedeReintentarFallidas);
  if (puedeReintentarFallidas && c.causa === 'fuente') {
    if (btnFallidas) btnFallidas.className = 'btn';
    if (btnCorregir) btnCorregir.className = 'btn secundario';
    if (btnReintentar) btnReintentar.className = 'btn secundario';
  } else if (c && c.causa === 'datos') {
    if (btnFallidas) btnFallidas.className = 'btn secundario';
    if (btnCorregir) btnCorregir.className = 'btn';
    if (btnReintentar) btnReintentar.className = 'btn secundario';
  } else {
    if (btnFallidas) btnFallidas.className = 'btn secundario';
    if (btnCorregir) btnCorregir.className = 'btn secundario';
    if (btnReintentar) btnReintentar.className = 'btn';
  }
}

async function reabrir() {
  const { ok, status, data } = await api('/api/postulacion/reabrir', { method: 'POST' });
  if (status === 401) { location.href = '/login'; return false; }
  if (!ok) { errorGeneral(data.error); return false; }
  clearTimeout(state.sondeo);
  state.sondeo = null;
  state.estado = 'borrador';
  state.consulta = null;
  state.maxPaso = PASOS.indexOf('enviar');
  // Sale del modo lectura: se puede corregir y volver a enviar
  document.body.classList.remove('solo-lectura');
  $$('main input, main select, main textarea').forEach(i => { i.disabled = false; });
  $('#enviada').hidden = true;
  $('#paso-estado').hidden = true;
  $('#enviar-h1').textContent = 'Revisa y envía tu postulación';
  $('#enviar-sub').textContent = 'Al enviarla se consulta a la empresa y a sus representantes en las listas restrictivas. Después de enviarla ya no se puede modificar.';
  $('#acepto').checked = false;
  $('#btn-enviar').disabled = true;
  const btnEnviar = $('#btn-enviar');
  const acepto = $('#acepto');
  if (btnEnviar && acepto) btnEnviar.disabled = !acepto.checked;
  return true;
}

if ($('#btn-reintentar-fallidas')) {
  $('#btn-reintentar-fallidas').addEventListener('click', async () => {
    const btn = $('#btn-reintentar-fallidas');
    const c = state.consulta;
    if (!c || !c.job_id) return;
    errorGeneral('');
    btn.disabled = true;
    btn.textContent = 'Reintentando…';
    const { ok, status, data } = await api(`/api/job/${encodeURIComponent(c.job_id)}/reintentar`, { method: 'POST' });
    if (status === 401) { location.href = '/login'; return; }
    if (!ok || data.ok === false) {
      errorGeneral(data.error || 'No se pudieron reintentar las fuentes fallidas.');
      btn.disabled = false;
      btn.textContent = 'Reintentar solo las fallidas';
      return;
    }
    const nueva = (data.consulta && typeof data.consulta === 'object')
      ? Object.assign({}, data.consulta)
      : { job_id: data.job_id, status: 'pending', completadas: 0, total: c.total, porcentaje: 0 };
    if (!['done', 'error'].includes(nueva.status)) {
      nueva.fallidas = [];
      nueva.puede_corregir = false;
    }
    state.consulta = nueva;
    btn.disabled = false;
    btn.textContent = 'Reintentar solo las fallidas';
    pintarEstado();
    sondear();
  });
}

if ($('#btn-corregir')) {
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
}

if ($('#btn-reintentar')) {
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
}

function sondear() {
  clearTimeout(state.sondeo);
  state.sondeo = null;
  const c = state.consulta;
  if (!c || ['done', 'error'].includes(c.status)) return;
  state.sondeo = setTimeout(async () => {
    const { ok, status, data } = await api('/api/postulacion');
    if (status === 401) {
      clearTimeout(state.sondeo);
      state.sondeo = null;
      location.href = '/login';
      return;
    }
    if (ok) {
      state.consulta = data.consulta || null;
      pintarEstado();
      if (!state.consulta || ['done', 'error'].includes(state.consulta.status)) return;
    }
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
  $('#cl-empresa').textContent = state.datos.razon_social || '—';
  $('#cl-nit').textContent = state.nit || '—';
  $('#cl-nombre').textContent = (data.contacto && data.contacto.nombre) || '—';
  $('#cl-email').textContent = (data.contacto && data.contacto.email) || '—';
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
    verificarEstadoCroma();
  } else {
    // Enviada: se puede recorrer cada paso en modo lectura
    document.body.classList.add('solo-lectura');
    $('#enviar-h1').textContent = 'Lo que enviaste';
    $('#enviar-sub').textContent = 'Estos son los datos con los que se verificó a tu empresa y a sus representantes. Ya no se pueden modificar.';
    pintarEmpresa();
    pintarDocumentos();
    pintarReps();
    $$('main input, main select, main textarea').forEach(i => { i.disabled = true; });
    const enUrl = location.hash.slice(1);
    state.paso = null;
    irA(PASOS.includes(enUrl) ? enUrl : 'enviar');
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

if ($('#btn-croma-rues')) {
  $('#btn-croma-rues').addEventListener('click', () => autocompletarConRues({ automatico: false }));
}
if ($('#btn-croma-rues-reps')) {
  $('#btn-croma-rues-reps').addEventListener('click', () => autocompletarConRues({ automatico: false }));
}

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
  const { ok, status, data } = await api('/api/postulacion', { method: 'PUT', json: { datos, representantes: reps } });
  if (status === 401) { location.href = '/login'; return false; }
  if (ok) { state.datos = data.datos || {}; state.reps = data.representantes || []; }
  else { state.datos = datos; state.reps = reps; }
  return true;
}

// Cambio de paso desde los pasos de arriba, «← Volver» o el botón «Atrás» del navegador.
// Hacia atrás siempre se puede; hacia adelante se guarda y valida como con «Guardar y continuar».
async function navegar(destino, opciones = {}) {
  if (!state.estado || destino === state.paso || !PASOS.includes(destino)) return;
  if (state.estado !== 'borrador' || destino === 'cuenta') {
    // Solo lectura (enviada) o la ficha de la cuenta: se cambia de paso sin validar
    if (state.estado === 'borrador' && state.paso !== 'enviar') await guardarEnSilencio();
    irA(destino, opciones);
    return;
  }
  if (state.navegando) {
    state.destinoPendiente = { destino, opciones };
    return;
  }
  state.navegando = true;
  try {
    const desde = PASOS.indexOf(state.paso);
    const hasta = PASOS.indexOf(destino);
    limpiarErrores();
    if (hasta < desde) {
      if (state.paso !== 'enviar') {
        const sigo = await guardarEnSilencio();
        if (!sigo) return;
      }
    } else if (!(await guardarBorrador(opciones))) {
      // guardarBorrador ya llevó al paso con el error: se corrige la URL para que coincida
      if (opciones.historial === false) history.replaceState({ paso: state.paso }, '', `#${state.paso}`);
      return;
    }
    if (destino === 'empresa') pintarEmpresa();
    if (destino === 'representantes') pintarReps();
    irA(destino, opciones);
  } finally {
    state.navegando = false;
    const pend = state.destinoPendiente;
    state.destinoPendiente = null;
    if (pend && pend.destino !== state.paso) {
      navegar(pend.destino, pend.opciones);
    }
  }
}

$$('[data-ir]').forEach(b => b.addEventListener('click', () => navegar(b.dataset.ir)));
$$('#pasos li').forEach(li => $('button', li).addEventListener('click', () => navegar(li.dataset.paso)));
window.addEventListener('popstate', e => {
  const paso = (e.state && e.state.paso) || location.hash.slice(1);
  if (PASOS.includes(paso)) navegar(paso, { historial: false });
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
  mostrarModalEnvio();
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

// ── Modal de envío: confirma con una animación y lleva al dashboard de proyectos con Match ──
function mostrarModalEnvio() {
  const m = $('#modal-envio');
  m.hidden = false;
  requestAnimationFrame(() => m.classList.add('visible'));
  $('#me-ir').focus();
  const reducido = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  setTimeout(() => { location.href = $('#me-ir').href; }, reducido ? 5000 : 4200);
}
