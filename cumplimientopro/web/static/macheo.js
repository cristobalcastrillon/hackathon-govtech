/* Macheo proveedor → proyecto: debida diligencia, perfil, grupos y recomendaciones. */
let INFORME = null;
let PROPIO = false;
let GRUPO = "";

const NOMBRE_COMP = { actividad: "Actividad (CIIU)", experiencia: "Experiencia SECOP", texto: "Objeto social", cercania: "Cercanía" };
const COLOR_COMP = { actividad: "#2fb67c", experiencia: "#60a5fa", texto: "#d97706", cercania: "#a78bfa" };
const NOMBRE_SEMAFORO_M = {
  PASS: "Habilitado",
  SOFT_ALERT_AUDIT: "Requiere aval de auditor",
  HARD_BLOCK: "Bloqueado",
  PENDIENTE: "Pendiente de verificación",
};
const NOMBRE_HALLAZGO_M = {
  DD_PENDIENTE: "Debida diligencia pendiente",
  DD_INCOMPLETA: "Debida diligencia incompleta",
  DD_ERROR: "Error en debida diligencia",
  LISTA_VINCULANTE: "Coincidencia en lista vinculante",
  BLOQUEO_LISTAS: "Bloqueo por listas restrictivas",
  LISTA_NO_VINCULANTE: "Coincidencia en lista no vinculante",
  RUES_NO_DISPONIBLE: "RUES no disponible",
  RUES_NO_ENCONTRADO: "No encontrado en RUES",
  RUES_INACTIVA: "Matrícula RUES inactiva",
  RUES_SIN_RENOVAR: "Matrícula RUES sin renovar",
  EMPRESA_NUEVA: "Empresa recién constituida",
  SANCIONES_SECOP: "Antecedentes en SECOP II",
};
const NOMBRE_ESTADO_POST = { borrador: "Borrador", enviada: "Enviada", enviando: "En envío" };
const NOMBRE_ESTADO_LISTA = {
  limpio: "sin coincidencias",
  coincidencia: "con coincidencia",
  coincidencia_nombre: "posible homónimo",
  no_consultada: "sin consultar",
  omitida: "omitida",
};

function chipEstadoMacheo(s) {
  const txt = NOMBRE_SEMAFORO_M[s] || String(s || "").replaceAll("_", " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());
  return `<span class="chip s-${esc(s)}">${esc(txt)}</span>`;
}

function etiquetaHallazgo(codigo) {
  if (NOMBRE_HALLAZGO_M[codigo]) return NOMBRE_HALLAZGO_M[codigo];
  return String(codigo || "").replaceAll("_", " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());
}

function textoRiesgo(r) {
  return String(r || "").toLowerCase().replaceAll("_", " ");
}

function barraPuntaje(r) {
  const partes = Object.entries(r.componentes)
    .filter(([, c]) => c)
    .map(([k, c]) => `<span title="${esc(NOMBRE_COMP[k])}: ${Math.round(c.s * 100)} / 100 (peso ${Math.round(c.peso * 100)} %)" style="width:${c.s * c.peso * 100}%;background:${COLOR_COMP[k]}"></span>`)
    .join("");
  return `<div class="puntaje"><b>${r.puntaje}</b><div class="barra-p">${partes}</div></div>`;
}

function porQue(r) {
  const filas = Object.entries(r.componentes)
    .map(([k, c]) => (c ? `<li><b style="color:${COLOR_COMP[k]}">${esc(NOMBRE_COMP[k])} ${Math.round(c.s * 100)}</b> · ${esc(c.detalle)}</li>` : `<li class="muted">${esc(NOMBRE_COMP[k])}: sin datos, su peso se reparte entre los demás</li>`))
    .join("");
  return `<ul class="porque">${filas}</ul>`;
}

function pintarDiligencia(d) {
  const p = d.puerta;
  const dd = d.diligencia;
  const listas = dd.listas ? Object.entries(dd.listas).map(([k, n]) => `${NUM(0).format(n)} ${esc(NOMBRE_ESTADO_LISTA[k] || k.replaceAll("_", " "))}`).join(" · ") : "";
  const hall = p.hallazgos.length
    ? `<ul class="porque">${p.hallazgos.map((h) => `<li>${chipEstadoMacheo(h.nivel)} ${esc(h.mensaje || etiquetaHallazgo(h.codigo))}</li>`).join("")}</ul>`
    : '<p class="muted">Sin hallazgos.</p>';
  const libro = d.libro
    ? `Registrada en la actividad (evento ${NUM(0).format(d.libro.evaluado.seq)}, ${esc(fecha(d.libro.evaluado.creado))}) <span class="hash">evidencia sha256 ${esc(String(d.libro.evidence_hash || "").slice(0, 12))}…</span>`
    : "Aún no está en la actividad: se registra cuando termina la consulta de listas.";
  $("dd").innerHTML = `
    <div style="margin-bottom:8px">${chipEstadoMacheo(p.semaforo)} ${p.riesgo ? `<span class="chip r-${esc(p.riesgo)}">Riesgo ${esc(textoRiesgo(p.riesgo))}</span>` : ""}
      ${p.requiere_aval ? '<span class="muted"> · se le recomiendan proyectos, pero cada postulación necesita el aval de un auditor</span>' : ""}</div>
    ${hall}
    ${listas ? `<p class="muted" style="margin-top:8px">Listas consultadas: ${listas}</p>` : ""}
    <p class="muted" style="margin-top:6px;font-size:12px">${libro}</p>`;
}

function textoFinanciero(f) {
  if (!f) return '<span class="muted">sin evaluar</span>';
  if (!f.verificado) return `<span class="baja">sin estados financieros verificables</span> <span class="muted">· ${esc(f.motivo || "")}</span>`;
  const ind = f.indicadores.map((i) => `${i.cumple === true ? "✓" : i.cumple === false ? "✗" : "–"} ${esc(i.nombre.toLowerCase())}`).join(" · ");
  const cifras = `patrimonio ${plata(f.patrimonio)} · endeudamiento ${f.endeudamiento === null ? "—" : Math.round(f.endeudamiento * 100) + " %"}${f.ano ? ` · año ${esc(f.ano)}` : ""}`;
  return f.apto
    ? `procesos de hasta <b>${plata(f.capacidad)}</b> <span class="muted">· ${cifras} · ${ind} · ${esc(f.fuente || "")}</span>`
    : `<span class="baja">no apta: ${esc(f.motivo || "")}</span> <span class="muted">· ${cifras}</span>`;
}

function pintarPerfil(d) {
  const pf = d.perfil;
  const rues = d.datos_abiertos.rues;
  const exp = pf.experiencia;
  const familias = pf.familias.length
    ? pf.familias.map((f) => `<li>${esc(f.nombre || "Familia " + f.familia)} <span class="muted">(${esc(f.familia)}) · ${NUM(0).format(f.contratos)} ${Number(f.contratos) === 1 ? "contrato" : "contratos"}</span></li>`).join("")
    : '<li class="muted">Sin contratos en SECOP II.</li>';
  const errores = Object.keys(d.datos_abiertos.errores || {});
  const ruesTexto = rues
    ? [
        `matrícula ${esc((rues.estado_matricula || "sin estado").toLowerCase())}`,
        rues.ultimo_ano_renovado ? `renovada en ${esc(rues.ultimo_ano_renovado)}` : "sin año de renovación",
        rues.fecha_matricula ? `desde ${esc(rues.fecha_matricula)}` : null,
      ]
        .filter(Boolean)
        .join(", ") + ` · ${rues.inscrito_proponente ? "inscrita como proponente (RUP)" : "sin inscripción como proponente"}`
    : '<span class="muted">sin registro</span>';
  $("perfil").innerHTML = `
    <p><b>CIIU</b> ${pf.ciiu.length ? pf.ciiu.map((c) => `<span class="chip b-azul">${esc(c)}</span>`).join(" ") : '<span class="muted">no encontrado en RUES</span>'}
      ${pf.ciiu_secciones.length ? `<span class="muted"> · ${esc(pf.ciiu_secciones.join(", "))}</span>` : ""}</p>
    <p style="margin-top:6px"><b>RUES</b> ${ruesTexto}</p>
    <p style="margin-top:6px"><b>Capacidad financiera</b> ${textoFinanciero(pf.financiero)}</p>
    <p style="margin-top:6px"><b>SECOP II</b> ${NUM(0).format(exp.contratos)} ${Number(exp.contratos) === 1 ? "contrato" : "contratos"} · el mayor ${plata(exp.mayor_contrato)} · capacidad probada ${plata(pf.capacidad)}${pf.empresa_nueva ? ' <span class="baja">(empresa nueva: tope reducido)</span>' : ""}</p>
    <ul class="porque" style="margin-top:6px">${familias}</ul>
    <p class="muted" style="margin-top:6px;font-size:12px">Datos abiertos consultados ${esc(fecha(d.datos_abiertos.consultado))}${errores.length ? ` · <span class="baja">no respondió: ${esc(errores.join(", "))}</span>` : ""}</p>`;
}

function pintarFuera(d) {
  $("panel-fuera").hidden = !d.fuera_de_alcance.length;
  $("t-fuera").innerHTML = d.fuera_de_alcance
    .map(
      (r) => `<tr><td class="n"><b>${r.puntaje}</b></td><td><b>${esc(r.referencia || r.proyecto_id)}</b><div class="muted">${esc(r.entidad)}</div></td>
      <td>${r.motivos.map((m) => esc(m.mensaje)).join("<br>")}</td><td class="n">${plata(r.precio_base)}</td></tr>`,
    )
    .join("");
}
async function cargarProveedores() {
  $("panel-proveedores").hidden = false;
  const d = await api("GET", "/api/macheo/proveedores");
  $("t-proveedores").innerHTML =
    d.proveedores
      .map(
        (p) => `<tr><td><b>${esc(p.razon_social)}</b><div class="muted">NIT ${esc(p.nit)} · ${esc(p.ciudad || "")}</div></td>
        <td>${esc(NOMBRE_ESTADO_POST[p.estado] || p.estado)}<div class="muted">${esc(fecha(p.enviada))}</div></td>
        <td>${p.semaforo ? chipEstadoMacheo(p.semaforo) : '<span class="muted">sin evaluar</span>'}</td>
        <td>${p.hallazgos.map((h) => esc(etiquetaHallazgo(h.codigo))).join(", ") || "—"}</td>
        <td class="n">${NUM(0).format(p.postulaciones)}</td>
        <td><button class="btn btn-sec btn-pq" type="button" data-ver="${esc(p.nit)}">Ver</button>
            <button class="btn btn-sec btn-pq" type="button" data-reevaluar="${esc(p.nit)}" data-permiso="evaluar_proveedor">Re-evaluar</button></td></tr>`,
      )
      .join("") || '<tr><td colspan="6" class="muted">Ninguna empresa se ha postulado todavía.</td></tr>';
  document.querySelectorAll("[data-ver]").forEach((b) => {
    b.onclick = conAviso(async () => {
      mostrar(await api("GET", `/api/macheo/proveedor/${encodeURIComponent(b.dataset.ver)}`), false);
      $("informe").scrollIntoView({ behavior: "smooth" });
    });
  });
  document.querySelectorAll("[data-reevaluar]").forEach((b) => {
    b.onclick = conAviso(async () => {
      b.disabled = true;
      try {
        mostrar(await api("POST", `/api/macheo/proveedor/${encodeURIComponent(b.dataset.reevaluar)}/evaluar`), false);
        aviso("Datos abiertos consultados de nuevo");
        await cargarProveedores();
      } finally {
        b.disabled = false;
        aplicarPermisos();
      }
    });
  });
  aplicarPermisos();
}

function conAviso(fn) {
  return async (...a) => {
    try {
      await fn(...a);
    } catch (e) {
      aviso(textoError(e), "err");
    }
  };
}

/* ── Dashboard de proyectos con Match: filtros por puntaje, ubicación, grupo y texto ── */
const FILTRO = { q: "", pt: 50, dep: "", mun: "", grupos: new Set(), orden: "pt" };
const SIN_UBICACION = "Sin ubicación";

function normal(t) {
  return String(t || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

function anillo(pt) {
  const c = pt >= 75 ? "var(--o-accent)" : pt >= 60 ? "#7ee0b8" : "var(--o-warn)";
  return `<div class="mx-pt" style="--p:${pt};--c:${c}" title="Puntaje de Match: ${pt} de 100"><b>${pt}</b><small>Match</small></div>`;
}

function pintarCabecera(d) {
  const p = d.puerta;
  $("titulo-empresa").textContent = d.proveedor.razon_social;
  $("mx-dd").innerHTML = `<span class="muted">NIT ${esc(d.proveedor.nit)}</span> · ${chipEstadoMacheo(p.semaforo)}${p.riesgo ? ` <span class="chip r-${esc(p.riesgo)}">Riesgo ${esc(textoRiesgo(p.riesgo))}</span>` : ""}${p.requiere_aval ? '<span class="muted"> · cada postulación necesita el aval de un auditor</span>' : ""}`;
  const recs = d.recomendados;
  const totalRec = Number(d.total_recomendados || 0);
  const mejor = recs.reduce((m, r) => Math.max(m, r.puntaje), 0);
  const conMatch = d.grupos.filter((g) => g.recomendados > 0).length;
  const postulados = recs.filter((r) => r.postulado).length;
  $("mx-kpis").innerHTML = [
    [NUM(0).format(totalRec), totalRec === 1 ? "proyecto con Match" : "proyectos con Match"],
    [mejor || "—", "mejor puntaje"],
    [NUM(0).format(conMatch), conMatch === 1 ? "grupo donde encaja" : "grupos donde encaja"],
    [NUM(0).format(postulados), postulados === 1 ? "postulación" : "postulaciones"],
  ]
    .map(([v, t]) => `<div><b>${v}</b><span>${t}</span></div>`)
    .join("");
}

function opciones(sel, valores, todos, actual) {
  sel.innerHTML = `<option value="">${todos}</option>` + valores.map(([v, n]) => `<option value="${esc(v)}"${v === actual ? " selected" : ""}>${esc(v)} (${n})</option>`).join("");
}

function contar(lista, clave) {
  const m = new Map();
  lista.forEach((r) => m.set(clave(r), (m.get(clave(r)) || 0) + 1));
  return [...m.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "es"));
}

function pintarFiltros(d) {
  const recs = d.recomendados;
  const minimo = d.parametros.umbral_recomendacion;
  const pt = $("f-pt");
  pt.min = minimo;
  if (FILTRO.pt < minimo) FILTRO.pt = minimo;
  pt.value = FILTRO.pt;
  $("f-pt-v").textContent = FILTRO.pt;
  opciones($("f-dep"), contar(recs, (r) => r.departamento || SIN_UBICACION), "Todos los departamentos", FILTRO.dep);
  const enDep = FILTRO.dep ? recs.filter((r) => (r.departamento || SIN_UBICACION) === FILTRO.dep) : recs;
  opciones($("f-mun"), contar(enDep, (r) => r.municipio_nombre || SIN_UBICACION), "Todos los municipios", FILTRO.mun);
  const grupos = d.grupos.filter((g) => g.recomendados > 0);
  $("f-grupos").innerHTML =
    grupos
      .map((g) => `<button type="button" class="mx-chip${FILTRO.grupos.has(g.grupo_id) ? " activo" : ""}" data-g="${esc(g.grupo_id)}" aria-pressed="${FILTRO.grupos.has(g.grupo_id)}" title="${esc(g.familia_nombre || "")} · afinidad ${g.afinidad}">${esc(g.nombre)} <span>${g.recomendados}</span></button>`)
      .join("") || '<p class="muted">Ningún grupo con Match todavía.</p>';
  document.querySelectorAll("#f-grupos [data-g]").forEach((b) => {
    b.onclick = () => {
      const g = b.dataset.g;
      FILTRO.grupos.has(g) ? FILTRO.grupos.delete(g) : FILTRO.grupos.add(g);
      b.classList.toggle("activo");
      b.setAttribute("aria-pressed", FILTRO.grupos.has(g));
      pintarResultados(INFORME);
    };
  });
}

function filtrados(d) {
  const q = normal(FILTRO.q);
  let lista = d.recomendados.filter(
    (r) =>
      r.puntaje >= FILTRO.pt &&
      (!FILTRO.dep || (r.departamento || SIN_UBICACION) === FILTRO.dep) &&
      (!FILTRO.mun || (r.municipio_nombre || SIN_UBICACION) === FILTRO.mun) &&
      (!FILTRO.grupos.size || FILTRO.grupos.has(r.grupo_id)) &&
      (!q || normal([r.referencia, r.entidad, r.descripcion, r.municipio_nombre, r.familia_nombre].join(" ")).includes(q)),
  );
  const precio = (r) => Number(r.precio_base || 0);
  if (FILTRO.orden === "precio") lista = lista.sort((a, b) => precio(b) - precio(a));
  else if (FILTRO.orden === "precio_asc") lista = lista.sort((a, b) => precio(a) - precio(b));
  else lista = lista.sort((a, b) => b.puntaje - a.puntaje || precio(b) - precio(a));
  return lista;
}

function pintarResultados(d) {
  const lista = filtrados(d);
  const nombreGrupo = Object.fromEntries(d.grupos.map((g) => [g.grupo_id, g.nombre]));
  const total = lista.reduce((s, r) => s + Number(r.precio_base || 0), 0);
  $("n-rec").textContent = `${NUM(0).format(lista.length)} ${lista.length === 1 ? "proyecto" : "proyectos"} · ${plata(total)} en precio base`;
  const activos = [FILTRO.q && `«${FILTRO.q}»`, FILTRO.pt > d.parametros.umbral_recomendacion && `puntaje ≥ ${FILTRO.pt}`, FILTRO.dep, FILTRO.mun, ...[...FILTRO.grupos].map((g) => nombreGrupo[g])].filter(Boolean);
  $("mx-nota").textContent =
    (activos.length ? `Filtrado por ${activos.join(" · ")}. ` : "") +
    (d.total_recomendados > d.recomendados.length ? `Se cargan los ${d.recomendados.length} mejores de ${d.total_recomendados} con Match.` : "");
  $("mx-lista").innerHTML =
    lista
      .map(
        (r) => `<article class="mx-card${r.postulado ? " postulado" : ""}">
        ${anillo(r.puntaje)}
        <div class="mx-body">
          <div class="mx-ref"><span>${esc(r.referencia || r.proyecto_id)}</span>${r.grupo_id ? `<span class="mx-tag">${esc(nombreGrupo[r.grupo_id] || r.grupo_id)}</span>` : ""}${r.postulado ? '<span class="mx-tag ok">Postulado</span>' : ""}</div>
          <h4>${esc(r.entidad)}</h4>
          <p>${esc(corto(r.descripcion, 190))}</p>
          <div class="mx-meta">
            <span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-7-6.2-7-12a7 7 0 0 1 14 0c0 5.8-7 12-7 12z"/><circle cx="12" cy="9" r="2.5"/></svg>${esc(r.municipio_nombre || "—")}${r.departamento ? `, ${esc(r.departamento)}` : ""}</span>
            <span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h10"/></svg>${esc(r.familia_nombre || r.familia || "—")}</span>
            <span class="mx-precio">${plata(r.precio_base)}</span>
          </div>
          <div class="mx-acc">
            ${r.postulado ? "" : PROPIO ? `<button class="btn btn-pq" type="button" data-postular="${esc(r.proyecto_id)}" data-permiso="postular">Postularme</button>` : ""}
            <button class="btn btn-sec btn-pq" type="button" data-porque aria-expanded="false">Por qué hace Match</button>
            ${urlSegura(r.url) ? `<a class="mx-link" href="${esc(urlSegura(r.url))}" target="_blank" rel="noopener noreferrer">Ver en SECOP II ↗</a>` : ""}
          </div>
          <div class="mx-porque" hidden>${barraPuntaje(r)}${porQue(r)}</div>
        </div>
      </article>`,
      )
      .join("") ||
    `<div class="mx-vacio">${d.habilitado ? "Ningún proyecto cumple estos filtros. Pruebe bajar el puntaje mínimo o quitar algún filtro." : "Se muestran proyectos cuando la empresa pase la debida diligencia."}</div>`;
  document.querySelectorAll("#mx-lista [data-porque]").forEach((b) => {
    b.onclick = () => {
      const caja = b.closest(".mx-body").querySelector(".mx-porque");
      caja.hidden = !caja.hidden;
      b.setAttribute("aria-expanded", String(!caja.hidden));
    };
  });
  document.querySelectorAll("#mx-lista [data-postular]").forEach((b) => {
    b.onclick = conAviso(async () => {
      if (!confirm("¿Postularse a este proceso? Queda registrado en la actividad con su puntaje.")) return;
      b.disabled = true;
      try {
        const r = await api("POST", "/api/macheo/postular", { proyecto_id: b.dataset.postular });
        aviso(`Postulación registrada en la actividad (puntaje ${r.puntaje})`);
        await cargarPropio();
      } finally {
        b.disabled = false;
        aplicarPermisos();
      }
    });
  });
  aplicarPermisos();
}

function enlazarFiltros() {
  const re = () => pintarResultados(INFORME);
  $("f-q").oninput = (e) => { FILTRO.q = e.target.value.trim(); re(); };
  $("f-pt").oninput = (e) => { FILTRO.pt = Number(e.target.value); $("f-pt-v").textContent = FILTRO.pt; re(); };
  $("f-dep").onchange = (e) => { FILTRO.dep = e.target.value; FILTRO.mun = ""; pintarFiltros(INFORME); re(); };
  $("f-mun").onchange = (e) => { FILTRO.mun = e.target.value; re(); };
  $("f-orden").onchange = (e) => { FILTRO.orden = e.target.value; re(); };
  $("f-limpiar").onclick = () => {
    Object.assign(FILTRO, { q: "", pt: INFORME.parametros.umbral_recomendacion, dep: "", mun: "", orden: "pt" });
    FILTRO.grupos.clear();
    $("f-q").value = "";
    $("f-orden").value = "pt";
    pintarFiltros(INFORME);
    re();
  };
}

function mostrar(d, propio) {
  // Otra empresa (la Nación usa «Ver»): los filtros vuelven a cero
  if (INFORME && INFORME.proveedor.nit !== d.proveedor.nit) {
    Object.assign(FILTRO, { q: "", pt: 0, dep: "", mun: "", orden: "pt" });
    FILTRO.grupos.clear();
    $("f-q").value = "";
    $("f-orden").value = "pt";
  }
  INFORME = d;
  PROPIO = propio;
  GRUPO = ""; // grupo único de la vista anterior; el dashboard filtra con FILTRO.grupos
  $("informe").hidden = false;
  pintarCabecera(d);
  pintarDiligencia(d);
  pintarPerfil(d);
  pintarFiltros(d);
  pintarResultados(d);
  pintarFuera(d);
  $("n-fuera").textContent = d.fuera_de_alcance.length ? `(${d.fuera_de_alcance.length})` : "";
  const p = d.parametros;
  $("explica-puntaje").innerHTML =
    "El puntaje de Match (0–100) suma " +
    Object.entries(p.pesos)
      .map(([k, w]) => `<b style="color:${COLOR_COMP[k]}">${esc(NOMBRE_COMP[k])}</b> ${Math.round(w * 100)} %`)
      .join(" + ") +
    `. Se muestra desde ${p.umbral_recomendacion}.`;
  const af = d.afinidad_fuente || {};
  $("pie").textContent = `Reglas ${p.version_reglas}. Capacidad: hasta ${p.capacidad_factor} veces su mayor contrato (mínimo ${plata(p.capacidad_piso)}); obras desde ${plata(p.rup_desde)} exigen RUP. Actividad aprendida de contratos SECOP II firmados desde ${af.desde || "—"} en ${(af.departamentos || []).join(", ")}, cruzados con el CIIU de RUES.`;
}

async function cargarPropio() {
  const d = await api("GET", "/api/macheo/yo");
  mostrar(d, true);
}

/* ── Estado de la propia postulación, arriba del dashboard ── */
async function pintarPostulacion(conMatch) {
  let p;
  try {
    p = await api("GET", "/api/postulacion");
  } catch (e) {
    return false;
  }
  const caja = $("mx-postulacion");
  caja.hidden = false;
  if (p.estado === "borrador") {
    caja.innerHTML = `<div><b>Su postulación está en borrador</b><span>Envíela para pasar la debida diligencia y ver sus proyectos con Match.</span></div>
      <a class="btn" href="/postulacion">Continuar mi postulación</a>`;
    return true;
  }
  const c = p.consulta || {};
  const lista = c.status === "done";
  const pct = lista ? 100 : c.porcentaje || 0;
  const verif = lista ? "Verificación terminada" : c.status === "error" ? "La verificación tuvo un problema: el equipo de cumplimiento la revisará" : `Verificando en listas: ${c.completadas || 0} de ${c.total || "…"}`;
  caja.innerHTML = `<span class="mx-sello" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg></span>
    <div><b>Postulación enviada${p.enviada_at ? ` el ${esc(new Date(p.enviada_at).toLocaleDateString("es-CO", { day: "numeric", month: "long" }))}` : ""}</b>
      <span>${esc(verif)}</span>
      <div class="barra-progreso" role="progressbar" aria-label="Avance de la verificación" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><div style="width:${pct}%"></div></div></div>
    <div class="mx-estado-acc">${lista && c.reporte_url ? `<a class="btn btn-sec" href="${esc(c.reporte_url)}" target="_blank" rel="noopener">Ver reporte</a>` : ""}<a class="btn btn-sec" href="/postulacion#enviar">Ver mi postulación</a></div>`;
  if (!conMatch) {
    $("sin-acceso").hidden = false;
    $("sin-acceso").innerHTML = "<h3>Sus proyectos con Match aparecen aquí cuando termine la verificación</h3><p class=\"muted\">Puede cerrar esta página y volver después: la verificación sigue sola.</p>";
    if (!lista && c.status !== "error") setTimeout(() => pintarPostulacion(false), 6000);
  }
  return true;
}

async function iniciar() {
  await cargarYo().catch((e) => aviso(textoError(e), "err"));
  const nacion = YO && (YO.admin || YO.grupo === "NACION");
  let propio = false;
  try {
    await cargarPropio();
    propio = true;
  } catch (e) {
    if (!["NOT_FOUND", "CONFLICT", "FORBIDDEN"].includes(e.code)) aviso(textoError(e), "err");
  }
  const tienePostulacion = await pintarPostulacion(propio);
  enlazarFiltros();
  if (nacion && !propio) {
    $("titulo-macheo").textContent = "Proveedores postulados";
    $("sub-macheo").textContent = "Cada empresa pasa primero la debida diligencia (listas restrictivas, Cámara de Comercio y SECOP II). Si la pasa, se compara su actividad, su experiencia, su objeto social y su ubicación con cada proceso abierto del sismo. «Ver» muestra exactamente el dashboard que ve la empresa.";
  } else {
    $("sub-macheo").textContent = "Los procesos abiertos del sismo con los que su empresa hace Match, según su actividad, su experiencia, su objeto social y su ubicación. Filtre por puntaje, lugar o grupo de proyectos.";
  }
  if (nacion) await cargarProveedores().catch((e) => aviso(textoError(e), "err"));
  // ?nit= abre la debida diligencia de esa empresa (enlace desde «Por avalar» en Contratos y PMO).
  const nitPedido = new URLSearchParams(location.search).get("nit");
  const botonVer = nacion && nitPedido && [...document.querySelectorAll("[data-ver]")].find((b) => b.dataset.ver === nitPedido);
  if (botonVer) botonVer.click();
  if (!propio && !nacion && !tienePostulacion) {
    $("sin-acceso").hidden = false;
    $("sin-acceso").innerHTML = "<h3>Esta página es para las empresas que se postularon y para la Nación</h3><p class=\"muted\">Registre su empresa para ver sus proyectos con Match.</p><p><a class=\"btn\" href=\"/postulacion\">Registrar mi empresa</a></p>";
  }
}

iniciar();
