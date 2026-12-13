/* Panel de inicio: elegir cómo ver la información (Gobierno, Nación o Proveedores) y ver el flujo completo. */
let D = null;
let VISTA = null;

const CLAVE = { GOBIERNO: "gobierno", NACION: "nacion", PROVEEDOR: "proveedores" };
const DE_CLAVE = { gobierno: "GOBIERNO", nacion: "NACION", proveedores: "PROVEEDOR" };
const ICONO = {
  GOBIERNO: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 21h18"/><path d="M5 21V9.5l7-5 7 5V21"/><path d="M9.5 21v-5h5v5"/><path d="M9 11.5h.01M15 11.5h.01"/></svg>',
  NACION: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 21h18"/><path d="M4 9.5h16"/><path d="M12 3l8.5 4.5h-17L12 3z"/><path d="M6 9.5v8M10 9.5v8M14 9.5v8M18 9.5v8"/><path d="M4 17.5h16"/></svg>',
  PROVEEDOR: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V7"/><path d="M3 12.5h18"/><path d="M11 12.5v2h2v-2"/></svg>',
};
const ICO_ACCION = {
  nota: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14M5 12h14"/></svg>',
  etiqueta: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20.6 13.4l-7.2 7.2a2 2 0 0 1-2.8 0L3 13V3h10l7.6 7.6a2 2 0 0 1 0 2.8z"/><path d="M7.5 7.5h.01"/></svg>',
  gente: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M21.5 20a6.5 6.5 0 0 0-4-6"/></svg>',
  libro: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5v14z"/><path d="M6.5 17A2.5 2.5 0 0 0 4 19.5 2.5 2.5 0 0 0 6.5 22H20v-5"/></svg>',
  balanza: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v18M7 21h10M5 7h14"/><path d="M5 7l-3 7a3 3 0 0 0 6 0L5 7zM19 7l-3 7a3 3 0 0 0 6 0l-3-7z"/></svg>',
  check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>',
  nube: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 17l4 4 4-4M12 12v9"/><path d="M20.9 18.4A5 5 0 0 0 18 9h-1.3A8 8 0 1 0 3 16.3"/></svg>',
  escudo: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l8 3v6c0 5-3.4 9.3-8 11-4.6-1.7-8-6-8-11V5l8-3z"/></svg>',
  estrella: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 5.8 21l1.2-6.8-5-4.9 6.9-1L12 2z"/></svg>',
};
const COLOR_LEDGER = { NEED_UPDATE: "#38bdf8", CAP_CHANGE: "#fbbf24", VENDOR_VET: "#a78bfa", ALLOCATION: "#4ade80", RECEIPT_GEE: "#f472b6", DISBURSEMENT: "#fb923c" };
const NOMBRE_LEDGER = { NEED_UPDATE: "necesidades y proyectos", CAP_CHANGE: "topes", VENDOR_VET: "proveedores", ALLOCATION: "reservas", RECEIPT_GEE: "recibidos", DISBURSEMENT: "giros" };
const NOMBRE_ACTOR = { FONDO_MILAGRO: "Fondo Milagro", PUBLICO: "Público", PRIVADO: "Privado", ONG: "ONG" };
const COLOR_ACTOR = { FONDO_MILAGRO: "#b45309", PUBLICO: "#203b5c", PRIVADO: "#0369a1", ONG: "#15803d" };
const COLOR_COMP = { actividad: "#2d5080", experiencia: "#15803d", texto: "#b45309", cercania: "#7c3aed" };
const NOMBRE_COMP = { actividad: "Actividad CIIU", experiencia: "Experiencia", texto: "Objeto social", cercania: "Cercanía" };

/* "$16,3 billones", "$463 mil millones", "$612 millones" */
function cifra(pesos) {
  const x = Number(pesos || 0);
  if (Math.abs(x) >= 1e12) return "$" + NUM(1).format(x / 1e12) + " billones";
  if (Math.abs(x) >= 1e9) return "$" + NUM(0).format(x / 1e9) + " mil millones";
  if (Math.abs(x) >= 1e6) return "$" + NUM(0).format(x / 1e6) + " millones";
  return "$" + NUM(0).format(x);
}
const n0 = (x) => NUM(0).format(Number(x || 0));
/* Para etiquetas de barras: "$1,6 bill.", "$978 mil M", "$612 M" */
function corta(pesos) {
  const x = Number(pesos || 0);
  if (Math.abs(x) >= 1e12) return "$" + NUM(1).format(x / 1e12) + " bill.";
  if (Math.abs(x) >= 1e9) return "$" + NUM(0).format(x / 1e9) + " mil M";
  return "$" + NUM(0).format(x / 1e6) + " M";
}

function hace(iso) {
  if (!iso) return "—";
  const min = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (min < 1) return "hace un momento";
  if (min < 60) return `hace ${min} min`;
  if (min < 48 * 60) return `hace ${Math.round(min / 60)} h`;
  return `hace ${Math.round(min / 1440)} días`;
}

function chipGrupoCorto(g) {
  return `<span class="chip g-${esc(g)}">${esc({ GOBIERNO: "Gobierno", NACION: "Nación", PROVEEDOR: "Proveedores" }[g] || g)}</span>`;
}

/* ── Héroe ─────────────────────────────────────────────────────── */
function pintarHeroe() {
  const s = D.sesion;
  $("nav-entrar").hidden = s.autenticado;
  $("nav-salir").hidden = !s.autenticado;
  if (!s.autenticado) {
    $("hero-sesion").innerHTML = `<a class="btn-hero" href="/login">Ingresar</a><a class="btn-hero sec" href="/postulacion">Postular mi empresa</a>`;
  } else {
    const grupo = s.grupo ? chipGrupoCorto(s.grupo) : s.admin ? '<span class="chip g-ADMIN">Administrador</span>' : '<span class="chip g-NA">Sin grupo: solo consulta</span>';
    $("hero-sesion").innerHTML = `<span class="yo">${esc(s.usuario)} ${grupo}</span>
      ${s.empresa ? `<a class="btn-hero sec" href="/postulacion">Mi postulación · ${esc(s.empresa.estado || "borrador")}</a>` : ""}
      ${s.admin ? '<a class="btn-hero sec" href="/admin">Revisar postulaciones</a>' : ""}`;
  }
  const L = D.libro;
  const tot = Object.values(L.por_ledger).reduce((a, b) => a + b, 0) || 1;
  const tipos = Object.entries(L.por_ledger).sort((a, b) => b[1] - a[1]);
  $("libro-vivo").innerHTML = `
    <div class="lv-cab"><span class="pulso${L.cadena_ok ? "" : " mal"}"></span> Libro mayor en vivo · ${L.cadena_ok ? "cadena íntegra" : "cadena rota"}</div>
    <div class="lv-num">${n0(L.eventos)} <small>eventos encadenados con SHA-256</small></div>
    <div class="lv-hash">cabeza ${esc(L.hash_cabeza)}… · último evento ${esc(hace(L.ultimo_evento))}</div>
    <div class="lv-tipos">${tipos.map(([t, n]) => `<span style="width:${Math.max(1.5, (100 * n) / tot)}%;background:${COLOR_LEDGER[t] || "#94a3b8"}" title="${esc(t)}: ${n0(n)}"></span>`).join("")}</div>
    <div class="lv-ley">${tipos.map(([t, n]) => `<span><i style="background:${COLOR_LEDGER[t] || "#94a3b8"}"></i>${esc(NOMBRE_LEDGER[t] || t)} ${n0(n)}</span>`).join("")}</div>`;
  const P = D.presupuesto;
  $("hero-kpis").innerHTML = [
    [cifra(P.total), `para la emergencia, de ${P.actores} aportantes`],
    [cifra(P.necesidad), `de necesidad; comprometido ${pct(P.cobertura_pct)}`],
    [n0(D.proyectos.n), `procesos de SECOP II del sismo · ${n0(D.proyectos.abiertos)} abiertos`],
    [n0(D.proveedores.evaluados), `empresas con debida diligencia · ${n0(D.proveedores.postulaciones)} postulaciones`],
  ]
    .map(([b, t]) => `<div class="hk"><b>${b}</b><span>${esc(t)}</span></div>`)
    .join("");
}

/* ── Elegir vista ──────────────────────────────────────────────── */
function pintarRoles() {
  const s = D.sesion;
  const G = D.grupos;
  const pg = D.proyectos.por_grupo;
  const cifras = {
    GOBIERNO: [[n0(pg.GOBIERNO.n), "procesos publicados"], [cifra(pg.GOBIERNO.precio_base), "precio base"]],
    NACION: [[cifra(D.presupuesto.total), "en topes por rubro"], [n0(D.rubros.length), "rubros priorizados"]],
    PROVEEDOR: [[n0(D.proyectos.abiertos), "procesos abiertos"], [n0(D.grupos_proyectos.length), "grupos de proyectos"]],
  };
  $("roles").innerHTML = ["GOBIERNO", "NACION", "PROVEEDOR"]
    .map(
      (g) => `<button type="button" role="tab" class="rol v-${g}${VISTA === g ? " activo" : ""}" data-vista="${g}" aria-selected="${VISTA === g}">
        ${s.grupo === g ? '<span class="tuyo">Su grupo</span>' : ""}
        <div class="ico">${ICONO[g]}</div>
        <h3>${esc(G[g].nombre)}</h3>
        <div class="quienes">${esc(G[g].quienes)}</div>
        <p>${esc(G[g].hace)}.</p>
        <div class="cifra">${cifras[g].map(([b, t]) => `<div><b>${b}</b><span>${esc(t)}</span></div>`).join("")}</div>
        <div class="ir">${VISTA === g ? "Viendo esta vista ↓" : "Ver como " + esc(G[g].nombre.toLowerCase()) + " →"}</div>
      </button>`,
    )
    .join("");
  document.querySelectorAll("#roles .rol").forEach((b) => {
    b.onclick = () => elegir(b.dataset.vista, true);
  });
}

function elegir(g, desplazar) {
  VISTA = g;
  try {
    localStorage.setItem("cumpi_vista", g);
  } catch (e) {
    /* sin almacenamiento local: solo vale para esta visita */
  }
  history.replaceState(null, "", "#" + CLAVE[g]);
  pintarRoles();
  pintarFlujo();
  pintarVista();
  if (desplazar) $("vista").scrollIntoView({ behavior: "smooth", block: "start" });
}

/* ── Flujo ─────────────────────────────────────────────────────── */
function etapas() {
  const P = D.presupuesto, R = D.proyectos, V = D.proveedores, N = D.necesidades;
  const p1 = D.rubros.filter((r) => r.banda === "P1").length;
  const sinc = R.ultima_sincronizacion;
  return [
    { n: 1, t: "Aportes", q: ["NACION"], href: "/cupos", est: P.total > 0 ? "listo" : "marcha", dato: `${cifra(P.total)} de ${P.actores} aportantes` },
    { n: 2, t: "Necesidades", q: ["GOBIERNO", "NACION"], href: "/cupos", est: N.pendientes ? "marcha" : "listo", dato: `${D.rubros.length} rubros · ${cifra(P.necesidad)}${N.total ? ` · ${n0(N.pendientes)} por verificar` : ""}` },
    { n: 3, t: "Topes por rubro", q: ["NACION"], href: "/cupos", est: D.recalculo.sugerido ? "marcha" : "listo", estTxt: D.recalculo.sugerido ? "Recálculo sugerido" : null, dato: `${p1} rubros en prioridad P1 · motor difuso` },
    { n: 4, t: "Procesos SECOP II", q: ["GOBIERNO", "NACION"], href: "/libro", est: R.n ? "listo" : "marcha", dato: `${n0(R.n)} procesos · ${n0(R.abiertos)} abiertos${sinc ? ` · sincronizado ${hace(sinc.creado)}` : ""}` },
    { n: 5, t: "Debida diligencia", q: ["PROVEEDOR", "NACION"], href: "/macheo", est: V.evaluados ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas", dato: `${n0(V.evaluados)} empresas · ${n0(V.habilitados)} habilitadas` },
    { n: 6, t: "Macheo y postulación", q: ["PROVEEDOR", "GOBIERNO"], href: "/macheo", est: V.postulaciones ? "listo" : "marcha", dato: `${D.grupos_proyectos.length} grupos de proyectos · ${n0(V.postulaciones)} postulaciones` },
    { n: 7, t: "Reserva de cupo", q: ["NACION"], href: "/cupos", est: D.reservas.n ? "listo" : "marcha", dato: `${n0(D.reservas.n)} reservas · ${cifra(D.reservas.monto)}` },
    { n: 8, t: "Factura, recibido y satélite", q: [], href: null, est: "proximo", dato: "Siguientes bloques: precios, factura DIAN, Dynamic World y blockchain" },
  ];
}

function pintarFlujo() {
  const EST = { listo: "Listo", marcha: "En marcha", proximo: "Próximo bloque" };
  const lista = etapas();
  const f = $("flujo");
  f.className = "flujo" + (VISTA ? ` filtrado v-${VISTA}` : "");
  f.innerHTML = lista
    .map((e) => {
      const dentro = `<div class="nodo">${e.est === "listo" ? "✓" : e.n}</div>
        <div class="txt"><h4>${e.n}. ${esc(e.t)}</h4>
        <div class="quien">${e.q.map(chipGrupoCorto).join("")}</div>
        <div class="dato">${esc(e.dato)}</div>
        <div class="est">${esc(e.estTxt || EST[e.est])}</div></div>`;
      return `<li class="paso-f ${e.est}${VISTA && e.q.includes(VISTA) ? " mio" : ""}">${e.href ? `<a href="${e.href}">${dentro}</a>` : `<div>${dentro}</div>`}</li>`;
    })
    .join("");
  const listos = lista.filter((e) => e.est === "listo").length;
  $("flujo-nota").textContent = `· ${listos} de ${lista.length} etapas andando${VISTA ? " · resaltadas las de " + D.grupos[VISTA].nombre.toLowerCase() : ""}`;
  const L = D.libro;
  $("riel").innerHTML = `${ICO_ACCION.escudo}<span>Cada etapa deja un evento en el <b>libro mayor</b>: ${n0(L.eventos)} eventos, cada uno con el hash del anterior.</span>
    <span>Cadena: <span class="${L.cadena_ok ? "ok" : "mal"}">${L.cadena_ok ? "íntegra ✓" : "rota ✗"}</span></span><span>cabeza <code>${esc(L.hash_cabeza)}…</code></span>
    <a href="/libro" style="color:var(--amarillo);font-weight:700;margin-left:auto">Abrir el libro →</a>`;
}

/* ── Piezas de las vistas ──────────────────────────────────────── */
function kpis(lista) {
  return `<div class="kpis-v">${lista.map(([l, v, n]) => `<div class="kv"><div class="l">${esc(l)}</div><div class="v">${v}</div><div class="n">${n || ""}</div></div>`).join("")}</div>`;
}

function acciones(lista) {
  const s = D.sesion;
  return `<div class="acciones-v">${lista
    .map((a) => {
      const puede = !a.quien || s.admin || a.quien.includes(s.grupo);
      const etiqueta = a.quien && !puede ? `<span class="quien-hace">Lo hace ${a.quien.map(chipGrupoCorto).join(" ")}</span>` : "";
      return `<a class="accion" href="${a.href}"><span class="ai">${ICO_ACCION[a.ico] || ""}</span><span><b>${esc(a.t)}</b><span>${esc(a.d)}</span>${etiqueta}</span><span class="flecha">→</span></a>`;
    })
    .join("")}</div>`;
}

function cabecera(g, nota) {
  const G = D.grupos[g];
  return `<div class="vista-cab"><div class="t"><div class="ico">${ICONO[g]}</div><div><h2>Vista ${esc(G.nombre)}</h2><div class="q">${esc(G.quienes)}</div></div></div>
    <div class="nota">${nota}</div></div>`;
}

function notaGrupo(g) {
  const s = D.sesion;
  if (!s.autenticado) return `Está viendo cifras públicas. <a href="/login">Ingrese</a> para actuar según su grupo.`;
  if (s.admin) return "Usted es administrador: puede hacer todo lo de este grupo.";
  if (s.grupo === g) return "Está en este grupo: puede hacer lo que se muestra abajo.";
  return `Puede consultar esta vista. Actuar aquí le toca al grupo ${esc(D.grupos[g].nombre)} (${esc(D.grupos[g].quienes)}).`;
}

/* ── Vista Gobierno territorial ────────────────────────────────── */
function vistaGobierno() {
  const pg = D.proyectos.por_grupo.GOBIERNO;
  const deptos = D.proyectos.por_departamento.filter((d) => !/^(no definido|sin dato)$/i.test(d.departamento));
  const maxD = Math.max(1, ...deptos.map((d) => d.n));
  const rubros = [...D.rubros].sort((a, b) => b.proyectos.precio_base - a.proyectos.precio_base);
  const maxR = Math.max(1, ...rubros.map((r) => r.proyectos.precio_base));
  return `${cabecera("GOBIERNO", notaGrupo("GOBIERNO"))}<div class="vista-cuerpo">
    ${kpis([
      ["Procesos de alcaldías y gobernaciones", n0(pg.n), `${n0(pg.abiertos)} abiertos en SECOP II`],
      ["Precio base publicado", cifra(pg.precio_base), "suma de sus procesos"],
      ["Departamentos con procesos", n0(deptos.filter((d) => d.GOBIERNO).length), "con al menos un proceso territorial"],
      ["Procesos sin rubro", n0(D.proyectos.sin_clasificar), "proponga el rubro para que cuenten en el tope"],
    ])}
    <div class="dos">
      <div class="caja"><h3>Procesos por departamento</h3><div class="ayuda">Publicados desde el sismo. Azul: alcaldías y gobernaciones; ámbar: entidades nacionales.</div>
        <div class="barras">${deptos
          .slice(0, 8)
          .map((d) => `<div class="fb"><span class="nom" title="${esc(d.departamento)}">${esc(d.departamento)}</span>
            <div class="pista" style="width:${(100 * d.n) / maxD}%"><span style="width:${(100 * d.GOBIERNO) / d.n}%;background:var(--gob)"></span><span style="width:${(100 * d.NACION) / d.n}%;background:#f59e0b"></span></div>
            <span class="val">${n0(d.n)}</span></div>`)
          .join("")}</div></div>
      <div class="caja"><h3>A qué rubro van los procesos</h3><div class="ayuda">Precio base publicado por rubro (todas las entidades).</div>
        <div class="barras">${rubros
          .map((r) => `<div class="fb"><span class="nom" title="${esc(r.nombre)}">${esc(r.nombre)}</span>
            <div class="pista"><span style="width:${(100 * r.proyectos.precio_base) / maxR}%;background:var(--gob)"></span></div>
            <span class="val">${corta(r.proyectos.precio_base)}</span></div>`)
          .join("")}</div>
        <p class="ayuda" style="margin-top:8px">${n0(D.proyectos.sin_clasificar)} procesos aún sin rubro.</p></div>
    </div>
    ${acciones([
      { t: "Reportar una necesidad", d: "Lo que falta en su municipio, por rubro", href: "/cupos", ico: "nota", quien: ["GOBIERNO", "NACION"] },
      { t: "Proponer el rubro de un proceso", d: "Para que cuente en el tope correcto", href: "/libro", ico: "etiqueta", quien: ["GOBIERNO", "NACION"] },
      { t: "Ver proveedores que encajan", d: "En el detalle de cada proceso, con su puntaje", href: "/libro", ico: "gente" },
      { t: "Seguir sus procesos en el libro", d: "Historia y reservas de cada proceso", href: "/libro", ico: "libro" },
    ])}</div>`;
}

/* ── Vista Nación ──────────────────────────────────────────────── */
function vistaNacion() {
  const P = D.presupuesto;
  const alerta = D.rubros.filter((r) => r.estado === "BLOCKED_CAP" || r.estado === "FROZEN_DEFICIT");
  const rubros = [...D.rubros].sort((a, b) => b.puntaje - a.puntaje);
  const maxT = Math.max(1, ...rubros.map((r) => r.tope));
  const actores = Object.entries(P.por_tipo_actor).sort((a, b) => b[1] - a[1]);
  const totA = actores.reduce((s, [, v]) => s + v, 0) || 1;
  const sem = D.proveedores.por_semaforo || {};
  return `${cabecera("NACION", notaGrupo("NACION"))}<div class="vista-cuerpo">
    ${kpis([
      ["Presupuesto de la emergencia", cifra(P.total), `${P.actores} aportantes · ${cifra(P.dirigido)} dirigido`],
      ["Comprometido", cifra(P.obligado), `${pct(P.cobertura_pct)} de la necesidad`],
      ["Disponible en topes", cifra(P.disponible), P.deficit ? `déficit ${cifra(P.deficit)}` : "sin déficit"],
      ["Rubros en alerta", n0(alerta.length), D.recalculo.sugerido ? "hay un recálculo sugerido" : "sin recálculo pendiente"],
    ])}
    <div class="dos">
      <div class="caja"><h3>Tope y comprometido por rubro</h3><div class="ayuda">Ordenados por prioridad difusa (P1 = más urgente). La barra es el tope; lo oscuro, lo ya comprometido.</div>
        <div class="barras">${rubros
          .map((r) => `<div class="fb"><span class="nom" title="${esc(r.nombre)} · puntaje ${r.puntaje}"><span class="banda ${esc(r.banda)}">${esc(r.banda)}</span>${esc(r.nombre)}</span>
            <div class="pista" style="width:${Math.max(4, (100 * r.tope) / maxT)}%;background:#fde68a"><span style="width:${r.tope ? Math.min(100, (100 * r.obligado) / r.tope) : 0}%;background:var(--nac)"></span></div>
            <span class="val">${corta(r.tope)}</span></div>`)
          .join("")}</div>
        ${alerta.length ? `<p class="ayuda" style="margin-top:8px;color:var(--rojo)">En alerta: ${alerta.map((r) => esc(r.nombre) + " (" + esc(r.estado) + ")").join(", ")}</p>` : ""}</div>
      <div class="caja"><h3>De dónde viene la plata</h3><div class="ayuda">Aportes por tipo de actor.</div>
        <div class="apila">${actores.map(([t, v]) => `<span style="width:${(100 * v) / totA}%;background:${COLOR_ACTOR[t] || "#64748b"}" title="${esc(NOMBRE_ACTOR[t] || t)}: ${cifra(v)}">${(100 * v) / totA > 12 ? esc(NOMBRE_ACTOR[t] || t) : ""}</span>`).join("")}</div>
        <div class="ley">${actores.map(([t, v]) => `<span><i style="background:${COLOR_ACTOR[t] || "#64748b"}"></i>${esc(NOMBRE_ACTOR[t] || t)} ${cifra(v)}</span>`).join("")}</div>
        <h3 style="margin-top:18px">Proveedores y reservas</h3>
        <div class="mini">
          <div><b>${n0(D.proveedores.evaluados)}</b>evaluados</div>
          <div><b style="color:var(--verde)">${n0(sem.PASS || 0)}</b>habilitados</div>
          <div><b style="color:var(--ambar)">${n0(sem.SOFT_ALERT_AUDIT || 0)}</b>con aval</div>
          <div><b style="color:var(--rojo)">${n0(sem.HARD_BLOCK || 0)}</b>bloqueados</div>
          <div><b>${n0(D.reservas.n)}</b>reservas · ${cifra(D.reservas.monto)}</div>
        </div>
        ${D.recalculo.sugerido ? `<div class="aviso pend" style="margin:14px 0 0"><h3>Recálculo sugerido</h3><ul>${D.recalculo.motivos.map((m) => `<li>${esc(m)}</li>`).join("")}</ul></div>` : ""}
      </div>
    </div>
    ${acciones([
      { t: "Aprobar topes y recalcular", d: "La propuesta difusa solo cambia con su aprobación", href: "/cupos", ico: "balanza", quien: ["NACION"] },
      { t: "Verificar necesidades", d: "Lo que reportan alcaldías y gobernaciones", href: "/cupos", ico: "check", quien: ["NACION"] },
      { t: "Revisar proveedores", d: "Debida diligencia y re-evaluación", href: "/macheo", ico: "gente", quien: ["NACION"] },
      { t: "Traer procesos de SECOP II", d: "Sincroniza con datos.gov.co", href: "/libro", ico: "nube", quien: ["NACION"] },
    ])}</div>`;
}

/* ── Vista Proveedores ─────────────────────────────────────────── */
function vistaProveedor() {
  const s = D.sesion;
  const M = D.macheo;
  const tiles = [...D.grupos_proyectos].sort((a, b) => b.abiertos - a.abiertos);
  let empresa;
  if (s.empresa) {
    empresa = `<div class="empresa" id="mi-empresa"><h3>${esc(s.empresa.razon_social)}</h3><p class="muted">Consultando su debida diligencia y sus proyectos…</p></div>`;
  } else if (!s.autenticado) {
    empresa = `<div class="empresa"><h3>¿Su empresa quiere trabajar en la reconstrucción?</h3>
      <p class="muted" style="margin-top:4px">Postúlela con su RUT y su Cámara de Comercio. Si pasa la debida diligencia, verá aquí los procesos que le encajan y podrá postularse.</p>
      <div class="botones"><a class="btn-c" href="/postulacion">Postular mi empresa</a><a class="btn-c sec" href="/login">Ya tengo cuenta</a></div></div>`;
  } else {
    empresa = `<div class="empresa"><h3>Las empresas postuladas</h3><p class="muted" style="margin-top:4px">Su usuario no tiene una empresa postulada. Desde «Proyectos para proveedores» la Nación ve cada empresa, su debida diligencia y lo que le encaja.</p>
      <div class="botones"><a class="btn-c" href="/macheo">Ver empresas</a></div></div>`;
  }
  return `${cabecera("PROVEEDOR", notaGrupo("PROVEEDOR"))}<div class="vista-cuerpo">
    ${empresa}
    ${kpis([
      ["Procesos abiertos", n0(D.proyectos.abiertos), `de ${n0(D.proyectos.n)} del sismo en SECOP II`],
      ["Grupos de proyectos", n0(D.grupos_proyectos.length), "por tema, con k-means"],
      ["Empresas habilitadas", n0(D.proveedores.habilitados), `de ${n0(D.proveedores.evaluados)} evaluadas`],
      ["Postulaciones", n0(D.proveedores.postulaciones), "registradas en el libro"],
    ])}
    <div class="dos">
      <div class="caja"><h3>Cómo se le recomiendan proyectos</h3><div class="ayuda">Tres pasos, y cada recomendación dice por qué.</div>
        <div class="pasos3">
          <div class="p3"><b>1 · Debida diligencia</b>Listas vinculantes (ONU, Procuraduría, Contraloría) y matrícula RUES inactiva o sin renovar bloquean. Otras listas o multas piden aval.</div>
          <div class="p3"><b>2 · Reglas</b>Proceso abierto, precio dentro de su capacidad probada (3 veces su mayor contrato, mínimo $200 millones) y RUP en obras desde $1.000 millones.</div>
          <div class="p3"><b>3 · Puntaje 0–100</b>Similitud entre su actividad y el proceso. Se recomienda desde ${M.umbral}.</div>
        </div>
        <div class="pesos">${["actividad", "experiencia", "texto", "cercania"].filter((k) => M.pesos[k]).map((k) => [k, M.pesos[k]]).map(([k, w]) => `<span style="width:${w * 100}%;background:${COLOR_COMP[k]}">${esc(NOMBRE_COMP[k])} ${Math.round(w * 100)} %</span>`).join("")}</div>
        <p class="ayuda">Actividad: qué compran en la práctica a las empresas de su CIIU (aprendido de contratos reales de SECOP II y RUES). Experiencia: sus propios contratos. Objeto social: palabras en común. Cercanía: mismo municipio o departamento.</p>
      </div>
      <div class="caja"><h3>Grupos de proyectos con procesos abiertos</h3><div class="ayuda">Los procesos del sismo agrupados por tema y tipo de bien o servicio.</div>
        <div class="tiles">${tiles.map((g) => `<div class="tile"><b>${n0(g.abiertos)}</b>${esc(g.nombre)}<small>${esc(g.familia_nombre || "")}</small></div>`).join("") || '<p class="muted">Sin procesos cargados.</p>'}</div>
      </div>
    </div>
    ${acciones([
      { t: s.empresa ? "Continuar mi postulación" : "Postular mi empresa", d: "RUT, Cámara de Comercio y representantes", href: "/postulacion", ico: "nota" },
      { t: "Ver mis proyectos recomendados", d: "Con el porqué de cada puntaje", href: "/macheo", ico: "estrella", quien: ["PROVEEDOR"] },
      { t: "Seguir mis postulaciones", d: "Quedan en el libro mayor", href: "/libro", ico: "libro" },
    ])}</div>`;
}

async function cargarEmpresa() {
  const caja = $("mi-empresa");
  if (!caja) return;
  try {
    const d = await api("GET", "/api/macheo/yo");
    const top = d.recomendados.slice(0, 3);
    caja.innerHTML = `<div class="fila" style="justify-content:space-between"><h3>${esc(d.proveedor.razon_social)}</h3><div>${chipSemaforo(d.puerta.semaforo)}${d.puerta.riesgo ? ` <span class="chip r-${esc(d.puerta.riesgo)}">Riesgo ${esc(d.puerta.riesgo.toLowerCase())}</span>` : ""}</div></div>
      <p class="muted" style="margin-top:4px">${d.habilitado ? `${n0(d.total_recomendados)} procesos abiertos le encajan con ${d.parametros.umbral_recomendacion} puntos o más. Los mejores:` : esc((d.puerta.hallazgos[0] || {}).mensaje || "Se recomiendan proyectos cuando pase la debida diligencia.")}</p>
      ${top.length ? `<div class="top">${top.map((r) => `<div class="rec"><div class="pt">${r.puntaje}</div><div><b>${esc(r.referencia || r.proyecto_id)}</b> · ${esc(r.entidad)}<div class="muted">${esc(corto(r.descripcion, 110))} · ${esc(r.municipio_nombre || r.departamento || "")}</div></div></div>`).join("")}</div>` : ""}
      <div class="botones"><a class="btn-c" href="/macheo">Ver todos mis proyectos</a><a class="btn-c sec" href="/postulacion">Mi postulación</a></div>`;
  } catch (e) {
    caja.innerHTML = `<h3>${esc(D.sesion.empresa.razon_social)}</h3><p class="muted">${esc(textoError(e))}</p><div class="botones"><a class="btn-c" href="/postulacion">Mi postulación</a></div>`;
  }
}

function pintarVista() {
  const v = $("vista");
  if (!VISTA) {
    v.hidden = false;
    v.className = "elige";
    v.innerHTML = "Elija arriba cómo quiere ver la información: como Gobierno territorial, como Nación o como Proveedor.";
    return;
  }
  v.hidden = false;
  v.className = `vista v-${VISTA}`;
  v.innerHTML = { GOBIERNO: vistaGobierno, NACION: vistaNacion, PROVEEDOR: vistaProveedor }[VISTA]();
  if (VISTA === "PROVEEDOR") cargarEmpresa();
}

async function iniciar() {
  try {
    D = await api("GET", "/api/inicio");
  } catch (e) {
    $("roles").innerHTML = `<div class="aviso pend"><h3>No se pudieron cargar las cifras</h3><p>${esc(textoError(e))}</p></div>`;
    return;
  }
  let guardada = null;
  try {
    guardada = localStorage.getItem("cumpi_vista");
  } catch (e) {
    /* sin almacenamiento local */
  }
  VISTA = DE_CLAVE[location.hash.slice(1)] || D.sesion.grupo || (D.grupos[guardada] ? guardada : null);
  pintarHeroe();
  pintarRoles();
  pintarFlujo();
  pintarVista();
  $("pie").textContent = `${D.simulado ? "Incluye movimientos simulados del escenario de demostración (marcados en el libro). " : ""}Procesos: SECOP II (datos.gov.co). Cifras públicas y agregadas: sin datos de personas.`;
}

window.addEventListener("hashchange", () => {
  const g = DE_CLAVE[location.hash.slice(1)];
  if (D && g && g !== VISTA) elegir(g, false);
});

iniciar();
