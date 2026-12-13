/* Validación de la empresa y todos los procesos abiertos del sismo, en «Proyectos con Match».
   Antes vivía debajo de la postulación; ahora se monta en /macheo:
   - #pp-validacion: Cámara de Comercio (RUES), capacidad financiera, SECOP II y listas/actividad.
   - #pp-todos: TODOS los procesos abiertos del libro, del que más le encaja al que menos, con
     segmento financiero, paginador numerado, el porqué y el botón para postularse.
   Si la cuenta no es de una empresa (Nación revisando proveedores), /api/macheo/yo/proyectos
   responde 404/403 y no se muestra nada. Sin dependencias de cupos_comun.js. */
(() => {
  'use strict';
  const POR_PAGINA = 12;
  const NOMBRE = { actividad: 'Actividad (CIIU)', experiencia: 'Experiencia SECOP', texto: 'Objeto social', cercania: 'Cercanía' };
  const valEl = document.getElementById('pp-validacion');
  const todosEl = document.getElementById('pp-todos');
  const todosCaja = document.getElementById('pp-todos-caja');
  if (!valEl || !todosEl) return;
  const sec = { querySelector: (sel) => todosEl.querySelector(sel) || valEl.querySelector(sel) };

  let datos = null;
  let pedido = 0;
  let pagina = 1;
  // Por defecto solo lo que puede tomar: lo demás se ve desmarcando, cada uno con su motivo.
  const filtro = { texto: '', segmento: '', solo: true };

  const esc = (t) => String(t ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const plata = (n) => (n === null || n === undefined || n === '' ? '—' : '$ ' + Math.round(Number(n)).toLocaleString('es-CO'));
  const entero = (n) => Number(n || 0).toLocaleString('es-CO');
  const plural = (n, palabra) => `${entero(n)} ${palabra}${Number(n) === 1 ? '' : 's'}`;
  const norm = (t) => String(t || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const urlSegura = (u) => {
    try {
      const x = new URL(u, location.href);
      return ['http:', 'https:'].includes(x.protocol) ? x.href : '';
    } catch {
      return '';
    }
  };

  async function pedir(metodo, url, cuerpo) {
    const r = await fetch(url, {
      method: metodo,
      credentials: 'same-origin',
      headers: cuerpo ? { 'Content-Type': 'application/json' } : {},
      body: cuerpo ? JSON.stringify(cuerpo) : undefined,
    });
    if (r.status === 401) {
      location.href = '/login';
      throw new Error('La sesión venció.');
    }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      const e = d.error;
      const err = new Error((e && typeof e === 'object' ? e.message : e) || 'No se pudo completar la solicitud.');
      err.status = r.status;
      throw err;
    }
    return d;
  }

  const ocultar = () => {
    valEl.hidden = true;
    if (todosCaja) todosCaja.hidden = true;
  };

  async function cargar() {
    const yo = ++pedido;
    valEl.hidden = false;
    if (!datos) {
      valEl.innerHTML = window.Forseti && window.Forseti.esqueleto
        ? window.Forseti.esqueleto('validacion')
        : '<p class="sub pp-cargando" role="status">Cruzando su empresa con los procesos del sismo…</p>';
    }
    try {
      const d = await pedir('GET', '/api/macheo/yo/proyectos');
      if (yo !== pedido) return;
      datos = d;
      pagina = 1;
      pintar();
    } catch (e) {
      if (yo !== pedido) return;
      if (e.status === 404 || e.status === 403) {
        ocultar();
        return;
      }
      valEl.innerHTML = `<div class="pp-aviso pp-mal" role="alert">No se pudieron cargar los proyectos: ${esc(e.message)}
        <button type="button" class="btn secundario pp-reintentar">Reintentar</button></div>`;
      valEl.querySelector('.pp-reintentar').onclick = cargar;
    }
  }

  const NOMBRE_SEMAFORO = {
    PASS: 'Habilitado',
    SOFT_ALERT_AUDIT: 'Requiere aval de auditor',
    HARD_BLOCK: 'Bloqueado',
    PENDIENTE: 'Pendiente de verificación',
  };
  const NOMBRE_HALLAZGO = {
    DD_PENDIENTE: 'Debida diligencia pendiente',
    DD_INCOMPLETA: 'Debida diligencia incompleta',
    DD_ERROR: 'Error en debida diligencia',
    LISTA_VINCULANTE: 'Coincidencia en lista vinculante',
    BLOQUEO_LISTAS: 'Bloqueo por listas restrictivas',
    LISTA_NO_VINCULANTE: 'Coincidencia en lista no vinculante',
    RUES_NO_DISPONIBLE: 'RUES no disponible',
    RUES_NO_ENCONTRADO: 'No encontrado en RUES',
    RUES_INACTIVA: 'Matrícula RUES inactiva',
    RUES_SIN_RENOVAR: 'Matrícula RUES sin renovar',
    EMPRESA_NUEVA: 'Empresa recién constituida',
    SANCIONES_SECOP: 'Antecedentes en SECOP II',
  };

  function chipSemaforo(s) {
    const t = NOMBRE_SEMAFORO[s] || String(s || '').replaceAll('_', ' ').toLowerCase().replace(/^./, (c) => c.toUpperCase());
    return `<span class="pp-chip pp-s-${esc(s)}">${esc(t)}</span>`;
  }

  function textoHallazgo(h) {
    if (h && h.mensaje) return h.mensaje;
    const cod = h && h.codigo;
    return NOMBRE_HALLAZGO[cod] || String(cod || '').replaceAll('_', ' ').toLowerCase().replace(/^./, (c) => c.toUpperCase());
  }

  function bloqueValidacion(v) {
    const c = v.camara;
    const camara = c
      ? `<p><b>Matrícula ${esc(String(c.estado_matricula || 'sin estado').toLowerCase())}</b>${c.ultimo_ano_renovado ? `, renovada en ${esc(c.ultimo_ano_renovado)}` : ', sin año de renovación'}${c.fecha_matricula ? ` · desde ${esc(String(c.fecha_matricula).slice(0, 10))}` : ''}</p>
         <p>${c.inscrito_proponente ? 'Inscrita como proponente (RUP)' : 'Sin inscripción como proponente (RUP)'}</p>
         <p>CIIU ${c.ciiu.length ? c.ciiu.map((x) => `<span class="pp-chip">${esc(x)}</span>`).join(' ') : '<span class="pp-tenue">no registrado</span>'}</p>
         ${c.ciiu_secciones.length ? `<p class="pp-tenue">${esc(c.ciiu_secciones.join(' · '))}</p>` : ''}`
      : `<p class="pp-tenue">${v.camara_error ? 'RUES no respondió ahora; se usó el certificado que usted subió.' : 'El NIT no aparece en RUES como persona jurídica.'}</p>`;
    const s = v.secop;
    const libro = v.libro
      ? `<p>Evento ${entero(v.libro.seq)} de la actividad</p><p class="pp-tenue pp-hash">evidencia sha256 ${esc(String(v.libro.evidence_hash || '').slice(0, 16))}…</p>`
      : '<p class="pp-tenue">Se registra cuando termina la consulta de listas.</p>';
    const hallazgos = v.hallazgos.length
      ? `<ul class="pp-hallazgos">${v.hallazgos.map((h) => `<li>${chipSemaforo(h.nivel)} ${esc(textoHallazgo(h))}</li>`).join('')}</ul>`
      : '';
    return `<div class="pp-validacion">
        <div><h3>Cámara de Comercio (RUES)</h3>${camara}</div>
        ${bloqueFinanciero(v.financiero)}
        <div><h3>SECOP II</h3><p>${s.contratos ? `${plural(s.contratos, 'contrato')} · el mayor ${plata(s.mayor_contrato)}` : 'Sin contratos en SECOP II'}</p>
          <p>Capacidad probada <b>${plata(s.capacidad)}</b>${s.empresa_nueva ? ' <span class="pp-tenue">(empresa nueva: tope reducido)</span>' : ''}</p></div>
        <div><h3>Listas y actividad</h3><p>${chipSemaforo(v.semaforo)}</p>${libro}</div>
      </div>${hallazgos}`;
  }

  const pct = (x, dec = 0) => (x === null || x === undefined ? '—' : `${(x * 100).toFixed(dec).replace('.', ',')} %`);

  function bloqueFinanciero(f) {
    if (!f) return '';
    const cifras = f.verificado || f.patrimonio !== null
      ? `<p class="pp-tenue">Estados financieros ${f.ano ? `de ${esc(f.ano)}` : '(año no informado)'}</p>
         <p>Activos ${plata(f.activos)} · Pasivos ${plata(f.pasivos)}</p>
         <p>Patrimonio <b>${plata(f.patrimonio)}</b>${f.utilidad !== null && f.utilidad !== undefined ? ` · Utilidad ${plata(f.utilidad)}` : ''}</p>`
      : '';
    const indicadores = (f.indicadores || [])
      .map((i) => `<li class="${i.cumple === false ? 'pp-mal' : i.cumple === null ? 'pp-tenue' : ''}">${i.cumple === true ? '✓' : i.cumple === false ? '✗' : '–'} ${esc(i.nombre)}: ${esc(i.clave === 'patrimonio' ? plata(i.valor) : pct(i.valor, i.clave === 'endeudamiento' ? 0 : 1))} <span class="pp-tenue">(regla: ${esc(i.regla)})</span></li>`)
      .join('');
    const resultado = f.apto
      ? `<p class="pp-cap">Puede tomar procesos de hasta <b>${plata(f.capacidad)}</b>${f.segmento ? ` · segmento ${esc(f.segmento.nombre.toLowerCase())}` : ''}</p>`
      : `<p class="pp-mal"><b>No puede postularse:</b> ${esc(f.motivo || 'no cumple los indicadores financieros.')}</p>`;
    return `<div class="pp-fin"><h3>Capacidad financiera</h3>${cifras}
        ${indicadores ? `<ul class="pp-indicadores">${indicadores}</ul>` : ''}${resultado}
        <p class="pp-tenue pp-hash">${f.fuente ? `Fuente: ${esc(f.fuente)}` : 'Sin fuente'}${f.hash ? ` · cifras sha256 ${esc(f.hash.slice(0, 16))}…` : ''}</p></div>`;
  }

  function pintar() {
    const d = datos;
    const v = d.validacion;
    if (d.estado !== 'VALIDADO') {
      const titulo = d.estado === 'BLOQUEADO' ? 'Su empresa no quedó habilitada para postularse' : 'Falta completar la validación';
      const texto = d.estado === 'BLOQUEADO'
        ? 'Por lo que se encontró abajo, el sistema no le muestra procesos. Si cree que es un error, comuníquese con el equipo de cumplimiento.'
        : 'Cuando la validación quede completa verá aquí todos los procesos del sismo, ordenados por qué tan bien le encajan.';
      valEl.innerHTML = `<h2>${esc(titulo)}</h2><p class="sub">${esc(texto)}</p>${bloqueValidacion(v)}`;
      if (todosCaja) todosCaja.hidden = true;
      return;
    }
    const total = d.proyectos.length;
    const cerradosTxt = d.cerrados ? (d.cerrados === 1 ? ' (1 ya cerró)' : ` (otros ${entero(d.cerrados)} ya cerraron)`) : '';
    valEl.innerHTML = `
      <h2>Validación de su empresa</h2>
      <p class="sub">Su empresa pasó la validación. Abajo, en «Todos los procesos abiertos», ${total === 1 ? 'está el proceso abierto' : `están los ${entero(total)} procesos abiertos`} del sismo en la actividad${cerradosTxt}, ordenados por qué tan bien le encajan.</p>
      ${v.requiere_aval ? '<div class="pp-aviso">Su validación tiene alertas: puede postularse, pero cada postulación necesita el aval de un auditor.</div>' : ''}
      ${v.financiero && !v.financiero.apto ? `<div class="pp-aviso pp-mal">Con los datos financieros de la Cámara de Comercio no puede postularse a ningún proceso por ahora. ${esc(v.financiero.motivo || '')} Cuando renueve la matrícula con sus estados financieros al día, vuelva a enviar la postulación.</div>` : ''}
      ${bloqueValidacion(v)}`;
    const nTodos = document.getElementById('pp-n-todos');
    if (nTodos) nTodos.textContent = plural(total, 'proceso');
    if (todosCaja) todosCaja.hidden = false;
    todosEl.innerHTML = `
      <p class="sub">Estos son <b>todos los procesos abiertos</b> del sismo, ordenados por qué tan bien le encajan. Toque un proceso para ver por qué y postularse.</p>
      <div class="pp-cuerpo-lista">
        <aside class="pp-lado" aria-label="Filtros">
          <input type="search" class="pp-buscar" placeholder="Buscar entidad, municipio o palabra" aria-label="Buscar proceso">
          <label class="pp-solo"><input type="checkbox"> Solo los que puedo tomar</label>
          <h3>Segmento financiero</h3>
          <p class="pp-ayuda">Tamaño del proceso por su precio base. Su patrimonio debe ser al menos el ${Math.round(d.reglas_financieras.patrimonio_min_fraccion * 100)} % del precio base.</p>
          <div class="pp-segmentos" role="group" aria-label="Filtrar por segmento financiero"></div>
        </aside>
        <div class="pp-resultados">
          <p class="pp-cuenta" aria-live="polite"></p>
          <ol class="pp-lista"></ol>
          <nav class="pp-paginador" aria-label="Páginas de resultados"></nav>
        </div>
      </div>
      <p class="pp-pie">Puntaje 0–100 = ${Object.entries(d.pesos).map(([k, w]) => `${esc(NOMBRE[k] || k)} ${Math.round(w * 100)} %`).join(' + ')}. Desde ${d.umbral} se marca como recomendado. Capacidad financiera con los estados reportados a la Cámara de Comercio (indicadores del RUP): patrimonio positivo, endeudamiento de ${Math.round(d.reglas_financieras.endeudamiento_max * 100)} % o menos, sin pérdidas y patrimonio de al menos el ${Math.round(d.reglas_financieras.patrimonio_min_fraccion * 100)} % del precio base. Reglas ${esc(d.version_reglas)}.</p>`;
    const buscar = sec.querySelector('.pp-buscar');
    buscar.value = filtro.texto;
    buscar.oninput = () => {
      filtro.texto = buscar.value;
      pagina = 1;
      pintarLista();
    };
    const solo = sec.querySelector('.pp-solo input');
    solo.checked = filtro.solo;
    solo.onchange = () => {
      filtro.solo = solo.checked;
      pagina = 1;
      pintarLista();
    };
    if (filtro.segmento && !d.segmentos.some((x) => x.id === filtro.segmento)) filtro.segmento = '';
    pintarSegmentos();
    pintarLista();
  }

  function pintarSegmentos() {
    const caja = sec.querySelector('.pp-segmentos');
    caja.innerHTML = datos.segmentos
      .map((x) => `<button type="button" class="pp-segmento${x.alcanza ? ' pp-alcanza' : ''}" data-s="${esc(x.id)}" aria-pressed="${filtro.segmento === x.id}">
          <span class="pp-g-nombre">${esc(x.nombre)}</span>
          <span class="pp-g-cifras">${plural(x.abiertos, 'proceso')} · ${x.aptos ? `<b>${entero(x.aptos)}</b> a su alcance` : 'ninguno a su alcance'}</span>
        </button>`)
      .join('');
    caja.querySelectorAll('[data-s]').forEach((b) => {
      b.onclick = () => {
        filtro.segmento = filtro.segmento === b.dataset.s ? '' : b.dataset.s;
        pagina = 1;
        pintarSegmentos();
        pintarLista();
      };
    });
  }

  function filtrados() {
    const q = norm(filtro.texto).trim();
    return datos.proyectos.filter((p) =>
      (!filtro.segmento || p.segmento === filtro.segmento)
      && (!filtro.solo || (!p.motivos.length && !p.postulado))
      && (!q || norm([p.referencia, p.entidad, p.descripcion, p.municipio_nombre, p.departamento, p.familia_nombre].join(' ')).includes(q)));
  }

  function fila(p) {
    const alto = p.puntaje >= datos.umbral;
    const chips = [
      p.postulado ? '<span class="pp-chip pp-ok">Postulado</span>' : '',
      p.recomendado && !p.postulado ? '<span class="pp-chip pp-rec">Recomendado</span>' : '',
      p.motivos.length ? `<span class="pp-chip pp-no-chip">No disponible: ${esc(p.motivos[0])}</span>` : '',
    ].join('');
    const lugar = [p.municipio_nombre, p.departamento].filter(Boolean).join(', ') || 'Sin lugar';
    return `<li class="pp-item${p.motivos.length ? ' pp-no' : ''}" data-id="${esc(p.proyecto_id)}">
      <button type="button" class="pp-fila" aria-expanded="false">
        <span class="pp-puntaje${alto ? ' pp-alto' : ''}" title="Puntaje ${p.puntaje} de 100"><b>${p.puntaje}</b><span class="pp-barra"><i style="width:${Math.max(0, Math.min(100, p.puntaje))}%"></i></span></span>
        <span class="pp-cuerpo">
          <span class="pp-titulo">${esc(p.entidad || 'Entidad sin nombre')}</span>
          <span class="pp-desc">${esc(p.descripcion)}</span>
          <span class="pp-meta">${esc(p.referencia || p.proyecto_id)} · ${esc(lugar)}${p.familia_nombre ? ` · ${esc(p.familia_nombre)}` : ''} · <b>${plata(p.precio_base)}</b></span>
          ${chips ? `<span class="pp-chips">${chips}</span>` : ''}
        </span>
      </button>
      <div class="pp-det" hidden></div>
    </li>`;
  }

  // Números de página: la primera, la última y dos a cada lado de la actual; «…» en los saltos.
  function numeros(actual, total) {
    const n = new Set([1, total]);
    for (let i = actual - 2; i <= actual + 2; i++) if (i >= 1 && i <= total) n.add(i);
    const orden = [...n].sort((a, b) => a - b);
    const out = [];
    orden.forEach((x, i) => {
      if (i && x - orden[i - 1] > 1) out.push('…');
      out.push(x);
    });
    return out;
  }

  function pintarPaginador(total) {
    const nav = sec.querySelector('.pp-paginador');
    const paginas = Math.max(1, Math.ceil(total / POR_PAGINA));
    if (paginas <= 1) {
      nav.innerHTML = '';
      return;
    }
    const boton = (n, txt, etiqueta, apagado) => {
      const actual = !etiqueta && n === pagina;
      return `<button type="button" class="pp-pag${actual ? ' pp-pag-activa' : ''}${etiqueta ? ' pp-pag-flecha' : ''}" data-p="${n}"${apagado ? ' disabled' : ''}${actual ? ' aria-current="page"' : ''} aria-label="${esc(etiqueta || `Página ${n}`)}">${txt}</button>`;
    };
    nav.innerHTML = boton(pagina - 1, '‹ Anterior', 'Página anterior', pagina === 1)
      + numeros(pagina, paginas).map((x) => (x === '…' ? '<span class="pp-pag-salto" aria-hidden="true">…</span>' : boton(x, entero(x)))).join('')
      + boton(pagina + 1, 'Siguiente ›', 'Página siguiente', pagina === paginas);
    nav.querySelectorAll('[data-p]').forEach((b) => {
      b.onclick = () => {
        pagina = Number(b.dataset.p);
        pintarLista();
        const caja = sec.querySelector('.pp-resultados');
        if (caja.getBoundingClientRect().top < 0) caja.scrollIntoView({ block: 'start', behavior: 'smooth' });
      };
    });
  }

  function pintarLista() {
    const lista = filtrados();
    const paginas = Math.max(1, Math.ceil(lista.length / POR_PAGINA));
    if (pagina > paginas) pagina = paginas;
    const desde = (pagina - 1) * POR_PAGINA;
    const vista = lista.slice(desde, desde + POR_PAGINA);
    const ol = sec.querySelector('.pp-lista');
    ol.innerHTML = vista.map(fila).join('') || `<li class="pp-vacio">${filtro.solo && !datos.proyectos.some((p) => !p.motivos.length && !p.postulado) ? 'Hoy no hay procesos que pueda tomar. Desmarque «Solo los que puedo tomar» para ver todos y el motivo de cada uno.' : 'Ningún proceso coincide con el filtro.'}</li>`;
    const seg = filtro.segmento ? datos.segmentos.find((x) => x.id === filtro.segmento) : null;
    const partes = [seg ? `del segmento «${seg.nombre.toLowerCase()}»` : '', filtro.solo ? 'que puede tomar' : ''].filter(Boolean);
    sec.querySelector('.pp-cuenta').innerHTML = lista.length
      ? `<b>${entero(desde + 1)}–${entero(desde + vista.length)}</b> de ${plural(lista.length, 'proceso')}${partes.length ? ' ' + esc(partes.join(', ')) : ''}${lista.length !== datos.proyectos.length ? ` <span class="pp-tenue">· ${entero(datos.proyectos.length)} en total</span>` : ''}`
      : '';
    pintarPaginador(lista.length);
    ol.querySelectorAll('.pp-fila').forEach((b) => {
      b.onclick = () => abrir(b.closest('.pp-item'));
    });
  }

  async function abrir(li) {
    const det = li.querySelector('.pp-det');
    const boton = li.querySelector('.pp-fila');
    const abierto = !det.hidden;
    det.hidden = abierto;
    li.classList.toggle('pp-abierto', !abierto);
    boton.setAttribute('aria-expanded', String(!abierto));
    if (abierto || det.dataset.listo) return;
    det.innerHTML = '<p class="pp-tenue">Calculando el porqué…</p>';
    const p = datos.proyectos.find((x) => x.proyecto_id === li.dataset.id);
    try {
      const r = await pedir('GET', `/api/macheo/yo/proyecto/${encodeURIComponent(p.proyecto_id)}`);
      det.dataset.listo = '1';
      det.innerHTML = detalle(p, r);
      const postular = det.querySelector('.pp-postular');
      if (postular) postular.onclick = () => postularse(p, postular);
    } catch (e) {
      det.innerHTML = `<p class="pp-mal">${esc(e.message)}</p>`;
    }
  }

  function detalle(p, r) {
    const sims = Object.entries(r.componentes)
      .map(([k, c]) => (c
        ? `<li><b>${esc(NOMBRE[k] || k)} ${Math.round(c.s * 100)}</b> <span class="pp-tenue">(pesa ${Math.round(c.peso * 100)} %)</span> · ${esc(c.detalle)}</li>`
        : `<li class="pp-tenue">${esc(NOMBRE[k] || k)}: sin datos; su peso se reparte entre los demás.</li>`))
      .join('');
    const motivos = r.motivos.length
      ? `<p class="pp-mal"><b>No puede postularse:</b> ${r.motivos.map((m) => esc(m.mensaje)).join(' ')}</p>` : '';
    const url = urlSegura(p.url);
    const accion = p.postulado
      ? '<span class="pp-chip pp-ok">Ya se postuló a este proceso</span>'
      : r.motivos.length ? '' : '<button type="button" class="btn pp-postular">Postularme</button>';
    const cortada = (p.descripcion || '').length >= 220;
    return `<p class="pp-desc-larga">${esc(p.descripcion)}${cortada ? '…' : ''}</p>
      <ul class="pp-sims">${sims}</ul>${motivos}
      <div class="pp-acciones">${accion}${url ? `<a class="btn secundario" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Ver en SECOP II</a>` : ''}</div>`;
  }

  async function postularse(p, boton) {
    if (!confirm(`¿Postularse a «${p.referencia || p.proyecto_id}»? Queda registrado en la actividad con su puntaje.`)) return;
    boton.disabled = true;
    try {
      const r = await pedir('POST', '/api/macheo/postular', { proyecto_id: p.proyecto_id });
      p.postulado = true;
      const li = boton.closest('.pp-item');
      const det = li.querySelector('.pp-det');
      boton.replaceWith(Object.assign(document.createElement('span'), {
        className: 'pp-chip pp-ok',
        textContent: `Postulación registrada en la actividad (puntaje ${r.puntaje})`,
      }));
      const chips = li.querySelector('.pp-chips') || li.querySelector('.pp-cuerpo').appendChild(Object.assign(document.createElement('span'), { className: 'pp-chips' }));
      chips.innerHTML = '<span class="pp-chip pp-ok">Postulado</span>';
      det.dataset.listo = '';
    } catch (e) {
      boton.disabled = false;
      alert(e.message);
    }
  }

  cargar();
})();
