/* Macheo proveedor → proyecto: debida diligencia, perfil, grupos y recomendaciones. */
let INFORME = null;
let PROPIO = false;
let GRUPO = "";

const NOMBRE_COMP = { actividad: "Actividad (CIIU)", experiencia: "Experiencia SECOP", texto: "Objeto social", cercania: "Cercanía" };
const COLOR_COMP = { actividad: "#0f9d6e", experiencia: "#2563eb", texto: "#b45309", cercania: "#7c3aed" };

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
  const listas = dd.listas ? Object.entries(dd.listas).map(([k, n]) => `${n} ${esc(k.replaceAll("_", " "))}`).join(" · ") : "";
  const hall = p.hallazgos.length
    ? `<ul class="porque">${p.hallazgos.map((h) => `<li>${chipSemaforo(h.nivel)} ${esc(h.mensaje)}</li>`).join("")}</ul>`
    : '<p class="muted">Sin hallazgos.</p>';
  const libro = d.libro
    ? `Registrada en la actividad (evento ${NUM(0).format(d.libro.evaluado.seq)}, ${esc(fecha(d.libro.evaluado.creado))}) <span class="hash">evidencia sha256 ${esc(String(d.libro.evidence_hash || "").slice(0, 12))}…</span>`
    : "Aún no está en la actividad: se registra cuando termina la consulta de listas.";
  $("dd").innerHTML = `
    <div style="margin-bottom:8px">${chipSemaforo(p.semaforo)} ${p.riesgo ? `<span class="chip r-${esc(p.riesgo)}">Riesgo ${esc(p.riesgo.toLowerCase())}</span>` : ""}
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
    ? pf.familias.map((f) => `<li>${esc(f.nombre || "Familia " + f.familia)} <span class="muted">(${esc(f.familia)}) · ${NUM(0).format(f.contratos)} contrato(s)</span></li>`).join("")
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
    <p style="margin-top:6px"><b>SECOP II</b> ${NUM(0).format(exp.contratos)} contratos · el mayor ${plata(exp.mayor_contrato)} · capacidad probada ${plata(pf.capacidad)}${pf.empresa_nueva ? ' <span class="baja">(empresa nueva: tope reducido)</span>' : ""}</p>
    <ul class="porque" style="margin-top:6px">${familias}</ul>
    <p class="muted" style="margin-top:6px;font-size:12px">Datos abiertos consultados ${esc(fecha(d.datos_abiertos.consultado))}${errores.length ? ` · <span class="baja">no respondió: ${esc(errores.join(", "))}</span>` : ""}</p>`;
}

function pintarGrupos(d) {
  $("panel-grupos").hidden = !d.grupos.length;
  $("grupos-m").innerHTML = d.grupos
    .map(
      (g) => `<button type="button" class="grupo${GRUPO === g.grupo_id ? " activo" : ""}" data-g="${esc(g.grupo_id)}">
        <span class="chip b-azul">${esc(g.grupo_id)}</span> <span class="muted">${esc(g.familia_nombre || "")}</span>
        <h3>${esc(g.nombre)}</h3>
        <div class="cifras"><span><b>${g.afinidad}</b>afinidad</span><span><b>${g.recomendados}</b>recomendados</span><span><b>${g.abiertos}</b>abiertos</span></div>
      </button>`,
    )
    .join("");
  document.querySelectorAll("#grupos-m [data-g]").forEach((b) => {
    b.onclick = () => {
      GRUPO = GRUPO === b.dataset.g ? "" : b.dataset.g;
      pintarGrupos(INFORME);
      pintarRecomendados(INFORME);
    };
  });
}

function pintarRecomendados(d) {
  const filas = GRUPO ? d.recomendados.filter((r) => r.grupo_id === GRUPO) : d.recomendados.slice(0, d.limite);
  const enGrupo = GRUPO ? (d.grupos.find((g) => g.grupo_id === GRUPO) || {}).recomendados || 0 : d.total_recomendados || 0;
  $("n-rec").textContent = `· ${NUM(0).format(enGrupo)} con puntaje de ${d.parametros.umbral_recomendacion} o más${GRUPO ? " en el grupo " + GRUPO : ""}${enGrupo > filas.length ? `; se muestran los ${filas.length} mejores` : ""}`;
  $("t-recomendados").innerHTML =
    filas
      .map(
        (r) => `<tr class="rubro" data-p="${esc(r.proyecto_id)}">
        <td class="n">${barraPuntaje(r)}</td>
        <td><b>${esc(r.referencia || r.proyecto_id)}</b> ${r.rubro_id ? `<span class="chip R-${esc(r.rubro_id)}">${esc(r.rubro_id)}</span>` : ""}<div class="muted">${esc(r.entidad)}</div><div>${esc(corto(r.descripcion, 160))}</div></td>
        <td>${esc(r.municipio_nombre || "—")}<div class="muted">${esc(r.departamento || "")}</div></td>
        <td>${esc(r.familia_nombre || r.familia || "—")}<div class="muted">${esc(r.unspsc || "")} · ${esc(r.grupo_id || "")}</div></td>
        <td class="n">${plata(r.precio_base)}</td>
        <td>${r.postulado ? '<span class="chip e-ACTIVE">Postulado</span>' : PROPIO ? `<button class="btn btn-pq" type="button" data-postular="${esc(r.proyecto_id)}" data-permiso="postular">Postularme</button>` : ""}
          ${urlSegura(r.url) ? `<div><a class="muted" href="${esc(urlSegura(r.url))}" target="_blank" rel="noopener noreferrer">Ver en SECOP II</a></div>` : ""}</td>
      </tr>
      <tr class="det-fila" hidden><td colspan="6">${porQue(r)}</td></tr>`,
      )
      .join("") || `<tr><td colspan="6" class="muted">${d.habilitado ? "Ningún proceso abierto supera el umbral." : "Se recomiendan proyectos cuando pase la debida diligencia."}</td></tr>`;
  document.querySelectorAll("#t-recomendados tr.rubro").forEach((tr) => {
    tr.onclick = (ev) => {
      if (ev.target.closest("button, a")) return;
      tr.nextElementSibling.hidden = !tr.nextElementSibling.hidden;
    };
  });
  document.querySelectorAll("[data-postular]").forEach((b) => {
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

function pintarFuera(d) {
  $("panel-fuera").hidden = !d.fuera_de_alcance.length;
  $("t-fuera").innerHTML = d.fuera_de_alcance
    .map(
      (r) => `<tr><td class="n"><b>${r.puntaje}</b></td><td><b>${esc(r.referencia || r.proyecto_id)}</b><div class="muted">${esc(r.entidad)}</div></td>
      <td>${r.motivos.map((m) => esc(m.mensaje)).join("<br>")}</td><td class="n">${plata(r.precio_base)}</td></tr>`,
    )
    .join("");
}

function mostrar(d, propio) {
  INFORME = d;
  PROPIO = propio;
  GRUPO = "";
  $("informe").hidden = false;
  $("titulo-empresa").textContent = `${d.proveedor.razon_social} · NIT ${d.proveedor.nit}`;
  pintarDiligencia(d);
  pintarPerfil(d);
  pintarGrupos(d);
  pintarRecomendados(d);
  pintarFuera(d);
  const p = d.parametros;
  $("explica-puntaje").innerHTML =
    "Puntaje 0–100 = " +
    Object.entries(p.pesos)
      .map(([k, w]) => `<b style="color:${COLOR_COMP[k]}">${esc(NOMBRE_COMP[k])}</b> ${Math.round(w * 100)} %`)
      .join(" + ") +
    ". Clic en una fila para ver el porqué.";
  const af = d.afinidad_fuente || {};
  $("pie").textContent = `Reglas ${p.version_reglas}. Capacidad: hasta ${p.capacidad_factor} veces su mayor contrato (mínimo ${plata(p.capacidad_piso)}); obras desde ${plata(p.rup_desde)} exigen RUP. Actividad aprendida de contratos SECOP II firmados desde ${af.desde || "—"} en ${(af.departamentos || []).join(", ")}, cruzados con el CIIU de RUES.`;
}

async function cargarPropio() {
  const d = await api("GET", "/api/macheo/yo");
  mostrar(d, true);
}

async function cargarProveedores() {
  $("panel-proveedores").hidden = false;
  const d = await api("GET", "/api/macheo/proveedores");
  $("t-proveedores").innerHTML =
    d.proveedores
      .map(
        (p) => `<tr><td><b>${esc(p.razon_social)}</b><div class="muted">NIT ${esc(p.nit)} · ${esc(p.ciudad || "")}</div></td>
        <td>${esc(p.estado)}<div class="muted">${esc(fecha(p.enviada))}</div></td>
        <td>${p.semaforo ? chipSemaforo(p.semaforo) : '<span class="muted">sin evaluar</span>'}</td>
        <td>${p.hallazgos.map((h) => esc(h.codigo)).join(", ") || "—"}</td>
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

async function iniciar() {
  await cargarYo().catch((e) => aviso(textoError(e), "err"));
  const nacion = YO && (YO.admin || YO.grupo === "NACION");
  let propio = false;
  try {
    await cargarPropio();
    propio = true;
  } catch (e) {
    if (e.code !== "NOT_FOUND") aviso(textoError(e), "err");
  }
  if (nacion && !propio) {
    $("titulo-macheo").textContent = "Proveedores postulados";
    $("sub-macheo").textContent = "Cada empresa pasa primero la debida diligencia (listas restrictivas, Cámara de Comercio y SECOP II). Si la pasa, se compara su actividad económica, su experiencia, su objeto social y su ubicación con cada proceso abierto del sismo. «Ver» muestra exactamente lo que ve la empresa.";
  }
  if (nacion) await cargarProveedores().catch((e) => aviso(textoError(e), "err"));
  if (!propio && !nacion) {
    $("sin-acceso").hidden = false;
    $("sin-acceso").innerHTML = "<h3>Esta página es para las empresas que se postularon y para la Nación</h3><p class=\"muted\">Postúlese como proveedor para ver los proyectos que le encajan.</p>";
  }
}

iniciar();
