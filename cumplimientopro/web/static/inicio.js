/* Entrada (elegir el módulo y ver cómo va el flujo) y página de inicio de cada módulo:
   Proveedores, Gobierno territorial y Nación. Las cifras vienen de /api/inicio (públicas y agregadas). */
let D = null;

const MOD = { GOBIERNO: "gobierno", NACION: "nacion", PROVEEDOR: "proveedores" };
const GRUPO_DE = { gobierno: "GOBIERNO", nacion: "NACION", proveedores: "PROVEEDOR" };
const CORTO = { GOBIERNO: "Gobierno", NACION: "Nación", PROVEEDOR: "Proveedores" };
const COMPARTIDAS = ["cupos", "libro", "macheo"];
const ICO = {
  nota: '<path d="M12 5v14M5 12h14"/>',
  etiqueta: '<path d="M20.6 13.4l-7.2 7.2a2 2 0 0 1-2.8 0L3 13V3h10l7.6 7.6a2 2 0 0 1 0 2.8z"/><path d="M7.5 7.5h.01"/>',
  gente: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M21.5 20a6.5 6.5 0 0 0-4-6"/>',
  libro: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5v14z"/><path d="M6.5 17A2.5 2.5 0 0 0 4 19.5 2.5 2.5 0 0 0 6.5 22H20v-5"/>',
  balanza: '<path d="M12 3v18M7 21h10M5 7h14"/><path d="M5 7l-3 7a3 3 0 0 0 6 0L5 7zM19 7l-3 7a3 3 0 0 0 6 0l-3-7z"/>',
  check: '<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
  nube: '<path d="M8 17l4 4 4-4M12 12v9"/><path d="M20.9 18.4A5 5 0 0 0 18 9h-1.3A8 8 0 1 0 3 16.3"/>',
  estrella: '<path d="M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 5.8 21l1.2-6.8-5-4.9 6.9-1L12 2z"/>',
  doc: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>',
};
const svg = (k) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICO[k] || ""}</svg>`;
const NOMBRE_ACTOR = { FONDO_MILAGRO: "Fondo Milagro", PUBLICO: "Público", PRIVADO: "Privado", ONG: "ONG" };
const COLOR_ACTOR = { FONDO_MILAGRO: "#0f9d6e", PUBLICO: "#2563eb", PRIVADO: "#0e7490", ONG: "#7c3aed" };
const COLOR_COMP = { actividad: "#0f9d6e", experiencia: "#2563eb", texto: "#0e7490", cercania: "#52525b" };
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
const chipG = (g) => `<span class="chip g-${esc(g)}">${esc(CORTO[g] || g)}</span>`;

/* Enlace a una pantalla (cupos, libro, macheo, postulacion o inicio) dentro del módulo de un grupo. */
function enlace(grupo, pag) {
  const m = MOD[grupo];
  if (pag === "postulacion") return "/postulacion";
  if (COMPARTIDAS.includes(pag)) return `/${pag}?m=${m}`;
  return "/" + m;
}

/* ── Flujo: ocho etapas; cada una dice qué grupo la hace y en qué pantalla ── */
function etapas() {
  const P = D.presupuesto, R = D.proyectos, V = D.proveedores, N = D.necesidades;
  const p1 = D.rubros.filter((r) => r.banda === "P1").length;
  const sinc = R.ultima_sincronizacion;
  return [
    { n: 1, t: "Aportes", q: ["NACION"], pag: { NACION: "cupos" }, est: P.total > 0 ? "listo" : "marcha", dato: `${cifra(P.total)} de ${P.actores} aportantes` },
    { n: 2, t: "Necesidades", q: ["GOBIERNO", "NACION"], pag: { GOBIERNO: "cupos", NACION: "cupos" }, est: N.pendientes ? "marcha" : "listo", dato: `${D.rubros.length} rubros · ${cifra(P.necesidad)}${N.total ? ` · ${n0(N.pendientes)} por verificar` : ""}` },
    { n: 3, t: "Topes por rubro", q: ["NACION"], pag: { NACION: "cupos" }, est: D.recalculo.sugerido ? "marcha" : "listo", estTxt: D.recalculo.sugerido ? "Recálculo sugerido" : null, dato: `${p1} rubros en prioridad P1 · motor difuso` },
    { n: 4, t: "Procesos SECOP II", q: ["GOBIERNO", "NACION"], pag: { GOBIERNO: "libro", NACION: "libro" }, est: R.n ? "listo" : "marcha", dato: `${n0(R.n)} procesos · ${n0(R.abiertos)} abiertos${sinc ? ` · ${hace(sinc.creado)}` : ""}` },
    { n: 5, t: "Debida diligencia", q: ["PROVEEDOR", "NACION"], pag: { PROVEEDOR: "postulacion", NACION: "macheo" }, est: V.evaluados ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas", dato: `${n0(V.evaluados)} empresas · ${n0(V.habilitados)} habilitadas` },
    { n: 6, t: "Macheo y postulación", q: ["PROVEEDOR", "GOBIERNO"], pag: { PROVEEDOR: "macheo", GOBIERNO: "libro" }, est: V.postulaciones ? "listo" : "marcha", dato: `${D.grupos_proyectos.length} grupos de proyectos · ${n0(V.postulaciones)} postulaciones` },
    { n: 7, t: "Reserva de cupo", q: ["NACION"], pag: { NACION: "cupos" }, est: D.reservas.n ? "listo" : "marcha", dato: `${n0(D.reservas.n)} reservas · ${cifra(D.reservas.monto)}` },
    { n: 8, t: "Factura, recibido y satélite", q: [], pag: {}, est: "proximo", dato: "Próximos bloques: precios, factura DIAN, Dynamic World y blockchain" },
  ];
}
const EST = { listo: "Listo", marcha: "En marcha", proximo: "Próximo bloque" };

function pasos(lista, grupo) {
  return lista
    .map((e) => {
      const g = grupo && e.q.includes(grupo) ? grupo : e.q[0];
      const href = g ? enlace(g, e.pag[g]) : null;
      const dentro = `<span class="num">${e.est === "listo" ? "✓" : e.n}</span>
        <b>${esc(e.t)}</b>
        <span class="quien">${e.q.map(chipG).join("") || '<span class="chip g-NA">Siguiente</span>'}</span>
        <span class="dato">${esc(e.dato)}</span>
        <span class="est">${esc(e.estTxt || EST[e.est])}</span>`;
      return `<li class="${e.est}">${href ? `<a href="${href}">${dentro}</a>` : `<div>${dentro}</div>`}</li>`;
    })
    .join("");
}

/* ── Entrada (landing): cuatro pasos que agrupan las ocho etapas ── */
function etapas4() {
  const P = D.presupuesto, R = D.proyectos, V = D.proveedores;
  return [
    { n: 1, t: "Priorizar", d: "Aportes, necesidades y topes por rubro", q: ["NACION", "GOBIERNO"], href: "/cupos",
      est: P.total > 0 && !D.recalculo.sugerido ? "listo" : "marcha", estTxt: D.recalculo.sugerido ? "Recálculo sugerido" : null,
      dato: `${cifra(P.total)} en ${D.rubros.length} rubros` },
    { n: 2, t: "Publicar proyectos", d: "Procesos del sismo en SECOP II", q: ["GOBIERNO", "NACION"], href: "/libro",
      est: R.n ? "listo" : "marcha", dato: `${n0(R.n)} procesos · ${n0(R.abiertos)} abiertos` },
    { n: 3, t: "Verificar proveedores", d: "Debida diligencia y proyectos que les encajan", q: ["PROVEEDOR", "NACION"], href: "/macheo",
      est: V.evaluados ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas",
      dato: `${n0(V.evaluados)} empresas · ${n0(V.postulaciones)} postulaciones` },
    { n: 4, t: "Reservar y pagar", d: "Cupo reservado; factura y entrega verificadas", q: ["NACION"], href: "/cupos",
      est: D.reservas.n ? "listo" : "marcha", dato: `${n0(D.reservas.n)} reservas · ${cifra(D.reservas.monto)}` },
  ];
}

function pintarSelector() {
  const P = D.presupuesto, L = D.libro;
  const C = {
    proveedores: `${n0(D.proyectos.abiertos)} procesos abiertos · ${n0(D.grupos_proyectos.length)} grupos de proyectos`,
    gobierno: `${n0(D.proyectos.por_grupo.GOBIERNO.n)} procesos de alcaldías y gobernaciones`,
    nacion: `${cifra(P.total)} en topes · ${n0(D.rubros.length)} rubros`,
  };
  document.querySelectorAll("[data-cifra]").forEach((el) => {
    el.textContent = C[el.dataset.cifra] || "";
  });
  $("cifras").innerHTML = [
    [cifra(P.total), "recursos de la emergencia"],
    [cifra(P.necesidad), "de necesidad reportada"],
    [n0(D.proyectos.n), "proyectos en SECOP II"],
    [n0(D.proveedores.evaluados), "empresas verificadas"],
  ].map(([b, t]) => `<div class="aparece"><b>${b}</b><span>${esc(t)}</span></div>`).join("");
  const lista = etapas4();
  $("flujo").innerHTML = lista
    .map((e) => `<li class="${e.est} aparece"><a href="${e.href}">
      <span class="l-num">0${e.n}</span><h3>${esc(e.t)}</h3><p>${esc(e.d)}</p>
      <span class="l-dato">${esc(e.dato)}</span>
      <span class="l-quien">${e.q.map(chipG).join("")}</span>
      <span class="l-est"><i></i>${esc(e.estTxt || EST[e.est])}</span></a></li>`)
    .join("");
  const listos = lista.filter((e) => e.est === "listo").length;
  $("libro-linea").innerHTML = `<span class="pulso${L.cadena_ok ? "" : " mal"}"></span>${listos} de ${lista.length} pasos andando · cada uno queda en la actividad pública`;
  $("pie").textContent = `${D.simulado ? "Incluye movimientos simulados del escenario de demostración (marcados en la actividad). " : ""}Procesos: SECOP II (datos.gov.co). Cifras públicas y agregadas: sin datos de personas.`;
  animarAlVer();
}

/* Aparición suave al hacer scroll (se omite si el sistema pide menos movimiento). */
function animarAlVer() {
  const els = document.querySelectorAll(".aparece:not(.visto)");
  if (!("IntersectionObserver" in window) || matchMedia("(prefers-reduced-motion: reduce)").matches) {
    els.forEach((e) => e.classList.add("visto"));
    return;
  }
  document.body.classList.add("anima");
  const io = new IntersectionObserver((ents) => ents.forEach((en) => {
    if (en.isIntersecting) { en.target.classList.add("visto"); io.unobserve(en.target); }
  }), { rootMargin: "0px 0px -8% 0px" });
  els.forEach((e, i) => { e.style.transitionDelay = `${(i % 4) * 70}ms`; io.observe(e); });
}

/* ── Piezas de las páginas de módulo ────────────────────────────── */
function kpis(lista) {
  return `<div class="kpis-m">${lista.map(([l, v, n]) => `<div class="card"><div class="lbl">${esc(l)}</div><div class="val">${v}</div><div class="nota">${n || ""}</div></div>`).join("")}</div>`;
}

function tareas(grupo, lista) {
  const s = D.sesion;
  return `<div class="tareas">${lista
    .map((a) => {
      const puede = !a.quien || s.admin || a.quien.includes(s.grupo);
      const etiqueta = a.quien && !puede ? `<span class="lo-hace">Lo hace ${a.quien.map(chipG).join(" ")}</span>` : "";
      return `<a class="tarea" href="${a.href || enlace(grupo, a.pag)}"><span class="ti">${svg(a.ico)}</span><span class="tt"><b>${esc(a.t)}</b><span>${esc(a.d)}</span>${etiqueta}</span><span class="fl" aria-hidden="true">→</span></a>`;
    })
    .join("")}</div>`;
}

function suParte(grupo) {
  const lista = etapas().filter((e) => e.q.includes(grupo));
  return `<section class="tarjeta-s"><div class="cab-flujo"><h2>Su parte del flujo</h2><a class="ver-todo" href="/">Ver el flujo completo →</a></div>
    <ol class="pasos-f corto">${pasos(lista, grupo)}</ol></section>`;
}

function notaSesion(grupo) {
  const s = D.sesion;
  if (!s.autenticado) return `Está viendo cifras públicas. <a href="/login">Ingrese</a> para actuar en este módulo.`;
  if (s.admin) return "Usted es administrador: puede hacer todo lo de este módulo.";
  if (s.grupo === grupo) return `Usted está en este grupo ${chipG(grupo)}`;
  if (!s.grupo) return "Su usuario aún no tiene grupo: puede consultar. Un administrador lo asigna en Actividad → Grupos y permisos.";
  return `Usted está en ${chipG(s.grupo)}: aquí puede consultar; actuar le toca a ${esc(D.grupos[grupo].nombre)}. <a href="/${MOD[s.grupo]}">Ir a su módulo</a>`;
}

/* ── Módulo Gobierno territorial ────────────────────────────────── */
function moduloGobierno() {
  const pg = D.proyectos.por_grupo.GOBIERNO;
  const deptos = D.proyectos.por_departamento.filter((d) => !/^(no definido|sin dato)$/i.test(d.departamento));
  const maxD = Math.max(1, ...deptos.map((d) => d.n));
  const rubros = [...D.rubros].sort((a, b) => b.proyectos.precio_base - a.proyectos.precio_base);
  const maxR = Math.max(1, ...rubros.map((r) => r.proyectos.precio_base));
  return `

    <h2 class="sec">Sus procesos en detalle</h2>
    ${kpis([
      ["Procesos de alcaldías y gobernaciones", n0(pg.n), `${n0(pg.abiertos)} abiertos en SECOP II`],
      ["Precio base publicado", cifra(pg.precio_base), "suma de sus procesos"],
      ["Departamentos con procesos", n0(deptos.filter((d) => d.GOBIERNO).length), "con al menos un proceso territorial"],
      ["Procesos sin rubro", n0(D.proyectos.sin_clasificar), "proponga el rubro para que cuenten en el tope"],
    ])}
    <div class="dos-m">
      <section class="tarjeta-s"><h3>Procesos por departamento</h3><p class="ayuda">Publicados desde el sismo. <i class="ley-c" style="background:var(--o-cta)"></i>Alcaldías y gobernaciones <i class="ley-c" style="background:var(--o-accent)"></i>Entidades nacionales</p>
        <div class="barras">${deptos
          .slice(0, 8)
          .map((d) => `<div class="fb"><span class="nom" title="${esc(d.departamento)}">${esc(d.departamento)}</span>
            <div class="pista" style="width:${(100 * d.n) / maxD}%"><span style="width:${(100 * d.GOBIERNO) / d.n}%;background:var(--o-cta)"></span><span style="width:${(100 * d.NACION) / d.n}%;background:var(--o-accent)"></span></div>
            <span class="val">${n0(d.n)}</span></div>`)
          .join("")}</div></section>
      <section class="tarjeta-s"><h3>A qué rubro van los procesos</h3><p class="ayuda">Precio base publicado por rubro (todas las entidades).</p>
        <div class="barras">${rubros
          .map((r) => `<div class="fb"><span class="nom" title="${esc(r.nombre)}">${esc(r.nombre)}</span>
            <div class="pista"><span style="width:${(100 * r.proyectos.precio_base) / maxR}%;background:var(--o-cta)"></span></div>
            <span class="val">${corta(r.proyectos.precio_base)}</span></div>`)
          .join("")}</div>
        <p class="ayuda" style="margin-top:10px">${n0(D.proyectos.sin_clasificar)} procesos aún sin rubro.</p></section>
    </div>`;
}

/* ── Módulo Nación ──────────────────────────────────────────────── */
function moduloNacion() {
  const P = D.presupuesto;
  const alerta = D.rubros.filter((r) => r.estado === "BLOCKED_CAP" || r.estado === "FROZEN_DEFICIT");
  const rubros = [...D.rubros].sort((a, b) => b.puntaje - a.puntaje);
  const maxT = Math.max(1, ...rubros.map((r) => r.tope));
  const actores = Object.entries(P.por_tipo_actor).sort((a, b) => b[1] - a[1]);
  const totA = actores.reduce((s, [, v]) => s + v, 0) || 1;
  const sem = D.proveedores.por_semaforo || {};
  return `
    ${D.recalculo.sugerido ? `<div class="aviso pend"><h3>Hay un recálculo de topes sugerido</h3><ul>${D.recalculo.motivos.map((m) => `<li>${esc(m)}</li>`).join("")}</ul><a class="btn-l" href="/cupos?m=nacion">Revisar los topes →</a></div>` : ""}

    <h2 class="sec">La plata en detalle</h2>
    ${kpis([
      ["Presupuesto de la emergencia", cifra(P.total), `${P.actores} aportantes · ${cifra(P.dirigido)} dirigido`],
      ["Comprometido", cifra(P.obligado), `${pct(P.cobertura_pct)} de la necesidad`],
      ["Disponible en topes", cifra(P.disponible), P.deficit ? `déficit ${cifra(P.deficit)}` : "sin déficit"],
      ["Rubros en alerta", n0(alerta.length), D.recalculo.sugerido ? "hay un recálculo sugerido" : "sin recálculo pendiente"],
    ])}
    <div class="dos-m">
      <section class="tarjeta-s"><h3>Tope y comprometido por rubro</h3><p class="ayuda">Por prioridad difusa (P1 = más urgente). La barra es el tope; lo oscuro, lo ya comprometido.</p>
        <div class="barras">${rubros
          .map((r) => `<div class="fb"><span class="nom" title="${esc(r.nombre)} · puntaje ${r.puntaje}"><span class="banda ${esc(r.banda)}">${esc(r.banda)}</span>${esc(r.nombre)}</span>
            <div class="pista" style="width:${Math.max(4, (100 * r.tope) / maxT)}%;background:rgba(0,229,153,.16)"><span style="width:${r.tope ? Math.min(100, (100 * r.obligado) / r.tope) : 0}%;background:var(--o-accent)"></span></div>
            <span class="val">${corta(r.tope)}</span></div>`)
          .join("")}</div>
        ${alerta.length ? `<p class="ayuda" style="margin-top:10px;color:var(--o-bad)">En alerta: ${alerta.map((r) => esc(r.nombre) + " (" + esc(r.estado) + ")").join(", ")}</p>` : ""}</section>
      <section class="tarjeta-s"><h3>De dónde viene la plata</h3><p class="ayuda">Aportes por tipo de actor.</p>
        <div class="apila">${actores.map(([t, v]) => `<span style="width:${(100 * v) / totA}%;background:${COLOR_ACTOR[t] || "#52525b"}" title="${esc(NOMBRE_ACTOR[t] || t)}: ${cifra(v)}">${(100 * v) / totA > 14 ? esc(NOMBRE_ACTOR[t] || t) : ""}</span>`).join("")}</div>
        <div class="ley">${actores.map(([t, v]) => `<span><i style="background:${COLOR_ACTOR[t] || "#52525b"}"></i>${esc(NOMBRE_ACTOR[t] || t)} ${cifra(v)}</span>`).join("")}</div>
        <h3 style="margin-top:20px">Proveedores y reservas</h3>
        <div class="mini">
          <div><b>${n0(D.proveedores.evaluados)}</b>evaluados</div>
          <div><b style="color:var(--o-ok)">${n0(sem.PASS || 0)}</b>habilitados</div>
          <div><b style="color:var(--o-warn)">${n0(sem.SOFT_ALERT_AUDIT || 0)}</b>con aval</div>
          <div><b style="color:var(--o-bad)">${n0(sem.HARD_BLOCK || 0)}</b>bloqueados</div>
          <div><b>${n0(D.reservas.n)}</b>reservas</div>
        </div></section>
    </div>`;
}

/* ── Módulo Proveedores ─────────────────────────────────────────── */
function tarjetaEmpresa() {
  const s = D.sesion;
  let empresa;
  if (s.empresa) {
    empresa = `<section class="tarjeta-s empresa" id="mi-empresa"><h2>${esc(s.empresa.razon_social)}</h2><p class="ayuda">Consultando su debida diligencia y sus proyectos…</p></section>`;
  } else if (!s.autenticado) {
    empresa = `<section class="tarjeta-s empresa"><h2>¿Su empresa quiere trabajar en la reconstrucción?</h2>
      <p class="ayuda">Postúlela con su RUT y su Cámara de Comercio. Si pasa la debida diligencia, verá aquí los procesos que le encajan y podrá postularse.</p>
      <div class="botones"><a class="btn-l" href="/postulacion">Postular mi empresa</a><a class="btn-l sec" href="/login">Ya tengo cuenta</a></div></section>`;
  } else {
    empresa = `<section class="tarjeta-s empresa"><h2>Su usuario no tiene una empresa postulada</h2>
      <p class="ayuda">Postule su empresa para ver los procesos que le encajan.${s.grupo === "NACION" || s.admin ? " La Nación revisa las empresas desde su módulo." : ""}</p>
      <div class="botones"><a class="btn-l" href="/postulacion">Postular una empresa</a>${s.grupo === "NACION" || s.admin ? '<a class="btn-l sec" href="/macheo?m=nacion">Proveedores postulados</a>' : ""}</div></section>`;
  }
  return empresa;
}

function moduloProveedores() {
  const M = D.macheo;
  const tiles = [...D.grupos_proyectos].sort((a, b) => b.abiertos - a.abiertos);
  return `
    <h2 class="sec">Cómo se recomiendan los proyectos</h2>

    <div class="dos-m">
      <section class="tarjeta-s"><h3>Cómo se le recomiendan proyectos</h3><p class="ayuda">Tres pasos, y cada recomendación dice por qué.</p>
        <ol class="tres">
          <li><b>Debida diligencia.</b> Listas vinculantes (ONU, Procuraduría, Contraloría) y matrícula RUES inactiva o sin renovar bloquean. Otras listas o multas piden aval.</li>
          <li><b>Reglas.</b> Proceso abierto, precio dentro de su capacidad probada (3 veces su mayor contrato, mínimo $200 millones) y RUP en obras desde $1.000 millones.</li>
          <li><b>Puntaje de 0 a 100.</b> Similitud entre su actividad y el proceso. Se recomienda desde ${M.umbral}.</li>
        </ol>
        <div class="pesos">${["actividad", "experiencia", "texto", "cercania"].filter((k) => M.pesos[k]).map((k) => `<span style="width:${M.pesos[k] * 100}%;background:${COLOR_COMP[k]}">${esc(NOMBRE_COMP[k])} ${Math.round(M.pesos[k] * 100)} %</span>`).join("")}</div>
        <p class="ayuda">Actividad: qué compran en la práctica a las empresas de su CIIU (aprendido de contratos reales de SECOP II y RUES). Experiencia: sus propios contratos. Objeto social: palabras en común. Cercanía: mismo municipio o departamento.</p></section>
      <section class="tarjeta-s"><h3>Grupos de proyectos con procesos abiertos</h3><p class="ayuda">${n0(D.proyectos.abiertos)} procesos abiertos del sismo, agrupados por tema y tipo de bien o servicio.</p>
        <div class="tiles">${tiles.slice(0, 9).map((g) => `<div class="tile"><b>${n0(g.abiertos)}</b>${esc(g.nombre)}<small>${esc(g.familia_nombre || "")}</small></div>`).join("") || '<p class="ayuda">Sin procesos cargados.</p>'}</div>
        ${tiles.length > 9 ? `<p class="ayuda" style="margin:10px 0 0">Y ${tiles.length - 9} grupos más en «Proyectos que le encajan».</p>` : ""}</section>
    </div>`;
}

async function cargarEmpresa() {
  const caja = $("mi-empresa");
  if (!caja) return;
  try {
    const d = await api("GET", "/api/macheo/yo");
    const top = d.recomendados.slice(0, 3);
    caja.innerHTML = `<div class="fila" style="justify-content:space-between"><h2>${esc(d.proveedor.razon_social)}</h2><div>${chipSemaforo(d.puerta.semaforo)}${d.puerta.riesgo ? ` <span class="chip r-${esc(d.puerta.riesgo)}">Riesgo ${esc(d.puerta.riesgo.toLowerCase())}</span>` : ""}</div></div>
      <p class="ayuda">Postulación: ${esc(D.sesion.empresa.estado || "borrador")}. ${d.habilitado ? `${n0(d.total_recomendados)} procesos abiertos le encajan con ${d.parametros.umbral_recomendacion} puntos o más. Los mejores:` : esc((d.puerta.hallazgos[0] || {}).mensaje || "Se recomiendan proyectos cuando pase la debida diligencia.")}</p>
      ${top.length ? `<div class="top">${top.map((r) => `<div class="rec"><div class="pt">${r.puntaje}</div><div><b>${esc(r.referencia || r.proyecto_id)}</b> · ${esc(r.entidad)}<div class="ayuda">${esc(corto(r.descripcion, 110))} · ${esc(r.municipio_nombre || r.departamento || "")}</div></div></div>`).join("")}</div>` : ""}
      <div class="botones"><a class="btn-l" href="/macheo?m=proveedores">Ver todos mis proyectos</a><a class="btn-l sec" href="/postulacion">Mi postulación</a></div>`;
  } catch (e) {
    caja.innerHTML = `<h2>${esc(D.sesion.empresa.razon_social)}</h2><p class="ayuda">Postulación: ${esc(D.sesion.empresa.estado || "borrador")}. ${e.code === "NOT_FOUND" ? "Cuando la envíe y pase la debida diligencia, aquí verá los procesos que le encajan." : esc(textoError(e))}</p><div class="botones"><a class="btn-l" href="/postulacion">Mi postulación</a></div>`;
  }
}

/* ── Relato de cada módulo: cuatro pasos con su estado, su cifra y su acción ── */
function relato(g) {
  const P = D.presupuesto, R = D.proyectos, V = D.proveedores, N = D.necesidades, s = D.sesion;
  const p1 = D.rubros.filter((r) => r.banda === "P1").length;
  if (g === "GOBIERNO") {
    const pg = R.por_grupo.GOBIERNO;
    return [
      { t: "Reporte lo que falta", txt: "Cada alcaldía o gobernación reporta sus necesidades por rubro: agua, vivienda, vías, salud. La Nación las verifica y entran al cálculo de los topes.",
        cifra: cifra(P.necesidad), nota: `de necesidad en ${D.rubros.length} rubros${N.pendientes ? ` · ${n0(N.pendientes)} por verificar` : ""}`, est: N.pendientes ? "marcha" : "listo", estTxt: N.pendientes ? "Por verificar" : null,
        cta: "Reportar una necesidad", href: "/cupos?m=gobierno", quien: ["GOBIERNO", "NACION"] },
      { t: "Publique y clasifique sus procesos", txt: "Sus procesos del sismo en SECOP II llegan solos. Usted propone a qué rubro va cada uno, para que cuente en el tope correcto.",
        cifra: n0(pg.n), nota: `procesos de alcaldías y gobernaciones · ${n0(R.sin_clasificar)} sin rubro`, est: R.n ? "listo" : "marcha",
        cta: "Ver mis procesos", href: "/libro?m=gobierno", quien: ["GOBIERNO", "NACION"] },
      { t: "Vea quién puede hacerlos", txt: "En cada proceso, Forseti le muestra qué empresas encajan, con su puntaje y el resultado de su debida diligencia.",
        cifra: n0(V.habilitados), nota: `empresas habilitadas de ${n0(V.evaluados)} evaluadas`, est: V.evaluados ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas",
        cta: "Ver proveedores por proceso", href: "/libro?m=gobierno" },
      { t: "Siga cada peso", txt: "Las reservas de cupo y los pagos de sus procesos quedan en la actividad pública, encadenados uno tras otro.",
        cifra: n0(D.reservas.n), nota: `reservas · ${cifra(D.reservas.monto)}`, est: D.reservas.n ? "listo" : "marcha",
        cta: "Ver la actividad", href: "/libro?m=gobierno" },
    ];
  }
  if (g === "NACION") {
    return [
      { t: "Reciba los aportes", txt: "UNGRD, Fondo Milagro, el Presupuesto General y los privados aportan a una misma bolsa. Cada aporte, general o dirigido, queda registrado.",
        cifra: cifra(P.total), nota: `de ${P.actores} aportantes · ${cifra(P.dirigido)} dirigido`, est: P.total > 0 ? "listo" : "marcha",
        cta: "Registrar un aporte", href: "/cupos?m=nacion", quien: ["NACION"] },
      { t: "Fije los topes por prioridad", txt: "El motor difuso propone cuánto va a cada rubro según su urgencia y lo que falta. Nada cambia sin su aprobación.",
        cifra: n0(p1), nota: `rubros en prioridad P1${D.recalculo.sugerido ? " · hay un recálculo sugerido" : ""}`, est: D.recalculo.sugerido ? "marcha" : "listo", estTxt: D.recalculo.sugerido ? "Recálculo sugerido" : null,
        cta: "Revisar los topes", href: "/cupos?m=nacion", quien: ["NACION"] },
      { t: "Verifique necesidades y proveedores", txt: "Confirme lo que reportan los territorios y revise la debida diligencia de cada empresa antes de que pueda contratar.",
        cifra: n0(V.evaluados), nota: `empresas evaluadas${N.pendientes ? ` · ${n0(N.pendientes)} necesidades por verificar` : ""}`, est: V.evaluados && !N.pendientes ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas",
        cta: "Revisar proveedores", href: "/macheo?m=nacion", quien: ["NACION"] },
      { t: "Reserve el cupo antes de contratar", txt: "Cada compra reserva su cupo en el rubro. Si supera lo disponible, se bloquea antes de comprometer la plata.",
        cifra: cifra(P.disponible), nota: `disponible en topes · ${n0(D.reservas.n)} reservas`, est: D.reservas.n ? "listo" : "marcha",
        cta: "Reservar cupo", href: "/cupos?m=nacion", quien: ["NACION"] },
    ];
  }
  const e = s.empresa;
  return [
    { t: "Registre su empresa", txt: "Solo personas jurídicas con NIT colombiano. Suba el RUT y el certificado de Cámara de Comercio; los representantes se llenan desde el RUT.",
      cifra: e ? esc(e.estado || "borrador") : "4 pasos", nota: e ? `estado de la postulación de ${esc(e.razon_social)}` : "cuenta, empresa, representantes y envío", est: e && e.estado && e.estado !== "borrador" ? "listo" : "marcha", estTxt: e ? null : "Por hacer",
      cta: e ? "Continuar mi postulación" : "Registrar mi empresa", href: "/postulacion" },
    { t: "Pase la debida diligencia", txt: "Forseti consulta listas restrictivas (ONU, Procuraduría, Contraloría), la matrícula en RUES y su historia en SECOP II. Se hace una vez y queda registrada.",
      cifra: n0(V.habilitados), nota: `empresas habilitadas de ${n0(V.evaluados)} evaluadas`, est: V.evaluados ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas",
      cta: "Ver mi postulación", href: "/postulacion" },
    { t: "Vea los proyectos que le encajan", txt: `Cada proceso abierto recibe un puntaje de 0 a 100 según su actividad, su experiencia, su objeto social y su cercanía. Se recomienda desde ${D.macheo.umbral}.`,
      cifra: n0(R.abiertos), nota: `procesos abiertos en ${n0(D.grupos_proyectos.length)} grupos de proyectos`, est: R.abiertos ? "listo" : "marcha",
      cta: "Ver mis proyectos", href: "/macheo?m=proveedores", quien: ["PROVEEDOR"] },
    { t: "Postúlese y siga su estado", txt: "Su postulación a un proceso queda en la actividad pública con su puntaje. Así la entidad y la ciudadanía ven por qué usted encaja.",
      cifra: n0(V.postulaciones), nota: "postulaciones registradas", est: V.postulaciones ? "listo" : "marcha",
      cta: "Ver la actividad", href: "/libro?m=proveedores" },
  ];
}
const EST_R = { listo: "Listo", marcha: "En marcha" };

function pintarRelato(g) {
  const pasosR = relato(g);
  const s = D.sesion;
  const stepper = `<ol class="l-stepper" aria-label="Recorrido del módulo">${pasosR
    .map((p, i) => `<li class="${p.est}"><a href="#paso-${i + 1}"><span class="l-nodo">${p.est === "listo" ? "✓" : i + 1}</span><span class="l-st-t">${esc(p.t)}</span><span class="l-st-e">${esc(p.estTxt || EST_R[p.est])}</span></a></li>`)
    .join("")}</ol>`;
  const bloques = pasosR
    .map((p, i) => {
      const puede = !p.quien || s.admin || p.quien.includes(s.grupo);
      const accion = puede
        ? `<a class="l-btn" href="${p.href}">${esc(p.cta)}</a>`
        : `<a class="l-btn sec" href="${p.href}">Ver</a><span class="l-lo-hace">Lo hace ${p.quien.map(chipG).join(" ")}</span>`;
      return `<article class="l-relato aparece ${p.est}" id="paso-${i + 1}">
        <div class="l-relato-txt"><span class="l-num">Paso 0${i + 1} · <span class="l-st-e">${esc(p.estTxt || EST_R[p.est])}</span></span>
          <h3>${esc(p.t)}</h3><p>${esc(p.txt)}</p><div class="l-relato-acc">${accion}</div></div>
        <div class="l-relato-dato"><b>${p.cifra}</b><span>${p.nota}</span></div>
      </article>`;
    })
    .join("");
  const empresa = g === "PROVEEDOR" && s.autenticado ? `<div class="l-empresa">${tarjetaEmpresa()}</div>` : "";
  const detalle = { GOBIERNO: moduloGobierno, NACION: moduloNacion, PROVEEDOR: moduloProveedores }[g]();
  return `<section class="l-sec l-sec-mod" id="recorrido"><div class="l-in">
      <p class="l-tag">Su recorrido</p><h2 class="l-h2">Cuatro pasos, en orden.</h2>
      ${stepper}${empresa}<div class="l-relatos">${bloques}</div></div></section>
    <section class="l-sec l-detalle"><div class="l-in">
      <p class="l-tag">En detalle</p>${detalle}</div></section>`;
}

function ctasModulo(g) {
  const s = D.sesion;
  if (g === "PROVEEDOR") {
    if (!s.autenticado) return `<a class="l-btn" href="/postulacion">Registrar mi empresa</a><a class="l-btn sec" href="/login">Ya tengo cuenta</a>`;
    return `<a class="l-btn" href="/postulacion">${s.empresa ? "Mi postulación" : "Registrar mi empresa"}</a><a class="l-btn sec" href="/macheo?m=proveedores">Proyectos que me encajan</a>`;
  }
  const primero = relato(g)[0];
  if (!s.autenticado) return `<a class="l-btn" href="/login">Ingresar</a><a class="l-btn sec" href="#recorrido">Ver cómo funciona</a>`;
  return `<a class="l-btn" href="${primero.href}">${esc(primero.cta)}</a><a class="l-btn sec" href="#recorrido">Ver el recorrido</a>`;
}

function pintarModulo(clave) {
  const g = GRUPO_DE[clave];
  $("nota-mod").innerHTML = notaSesion(g);
  if ($("ctas-mod")) $("ctas-mod").innerHTML = ctasModulo(g);
  $("contenido").innerHTML = pintarRelato(g);
  if (g === "PROVEEDOR") cargarEmpresa();
  animarAlVer();
}

async function iniciar() {
  const vieja = { "#gobierno": "/gobierno", "#nacion": "/nacion", "#proveedores": "/proveedores" }[location.hash];
  if (vieja && $("modulos")) {
    location.replace(vieja); // enlaces del panel anterior
    return;
  }
  try {
    D = await api("GET", "/api/inicio");
  } catch (e) {
    const caja = $("contenido") || $("flujo");
    animarAlVer();
    caja.innerHTML = `<div class="aviso pend"><h3>No se pudieron cargar las cifras</h3><p>${esc(textoError(e))}</p></div>`;
    return;
  }
  const clave = document.body.dataset.modulo;
  if (clave) pintarModulo(clave);
  else pintarSelector();
}

iniciar();
