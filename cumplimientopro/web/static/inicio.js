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
const COLOR_ACTOR = { FONDO_MILAGRO: "#2fb67c", PUBLICO: "#3b78a8", PRIVADO: "#5b7c8d", ONG: "#7c8698" };
const COLOR_COMP = { actividad: "#2fb67c", experiencia: "#3b78a8", texto: "#5b7c8d", cercania: "#52525b" };
const NOMBRE_COMP = { actividad: "Actividad CIIU", experiencia: "Experiencia", texto: "Objeto social", cercania: "Cercanía" };
const ESTADO_RUBRO = { BLOCKED_CAP: "tope agotado", FROZEN_DEFICIT: "déficit congelado", OK: "vigente" };

/* "$16,3 billones", "$463 mil millones", "$612 millones" */
function cifra(pesos) {
  const x = Number(pesos || 0);
  if (Math.abs(x) >= 1e12) return "$" + NUM(1).format(x / 1e12) + " billones";
  if (Math.abs(x) >= 1e9) return "$" + NUM(0).format(x / 1e9) + " mil millones";
  if (Math.abs(x) >= 1e6) return "$" + NUM(0).format(x / 1e6) + " millones";
  return "$" + NUM(0).format(x);
}
const n0 = (x) => NUM(0).format(Number(x || 0));
const pl = (n, sing, plur) => `${n0(n)} ${Number(n) === 1 ? sing : plur}`;
const plTxt = (n, sing, plur) => (Number(n) === 1 ? sing : plur);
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
    { n: 1, t: "Aportes", q: ["NACION"], pag: { NACION: "cupos" }, est: P.total > 0 ? "listo" : "marcha", dato: `${cifra(P.total)} de ${pl(P.actores, "aportante", "aportantes")}` },
    { n: 2, t: "Necesidades", q: ["GOBIERNO", "NACION"], pag: { GOBIERNO: "cupos", NACION: "cupos" }, est: N.pendientes ? "marcha" : "listo", dato: `${pl(D.rubros.length, "rubro", "rubros")} · ${cifra(P.necesidad)}${N.total ? ` · ${n0(N.pendientes)} por verificar` : ""}` },
    { n: 3, t: "Topes por rubro", q: ["NACION"], pag: { NACION: "cupos" }, est: D.recalculo.sugerido ? "marcha" : "listo", estTxt: D.recalculo.sugerido ? "Recálculo sugerido" : null, dato: `${pl(p1, "rubro", "rubros")} en prioridad P1 · motor de prioridades` },
    { n: 4, t: "Procesos SECOP II", q: ["GOBIERNO", "NACION"], pag: { GOBIERNO: "libro", NACION: "libro" }, est: R.n ? "listo" : "marcha", dato: `${pl(R.n, "proceso", "procesos")} · ${pl(R.abiertos, "abierto", "abiertos")}${sinc ? ` · ${hace(sinc.creado)}` : ""}` },
    { n: 5, t: "Debida diligencia", q: ["PROVEEDOR", "NACION"], pag: { PROVEEDOR: "postulacion", NACION: "macheo" }, est: V.evaluados ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas", dato: `${pl(V.evaluados, "empresa", "empresas")} · ${pl(V.habilitados, "habilitada", "habilitadas")}` },
    { n: 6, t: "Macheo y postulación", q: ["PROVEEDOR", "GOBIERNO"], pag: { PROVEEDOR: "macheo", GOBIERNO: "libro" }, est: V.postulaciones ? "listo" : "marcha", dato: `${pl(D.grupos_proyectos.length, "grupo de proyectos", "grupos de proyectos")} · ${pl(V.postulaciones, "postulación", "postulaciones")}` },
    { n: 7, t: "Reserva de cupo", q: ["NACION"], pag: { NACION: "cupos" }, est: D.reservas.n ? "listo" : "marcha", dato: `${pl(D.reservas.n, "reserva", "reservas")} · ${cifra(D.reservas.monto)}` },
    { n: 8, t: "Facturación, entregas y verificación", q: [], pag: {}, est: "proximo", dato: "Validación de precios, facturación electrónica, entregas en terreno y trazabilidad" },
  ];
}
const EST = { listo: "Listo", marcha: "En marcha", proximo: "Siguiente etapa" };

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
      dato: `${cifra(P.total)} en ${pl(D.rubros.length, "rubro", "rubros")}` },
    { n: 2, t: "Publicar proyectos", d: "Procesos del sismo en SECOP II", q: ["GOBIERNO", "NACION"], href: "/libro",
      est: R.n ? "listo" : "marcha", dato: `${pl(R.n, "proceso", "procesos")} · ${pl(R.abiertos, "abierto", "abiertos")}` },
    { n: 3, t: "Verificar proveedores", d: "Debida diligencia y proyectos que les encajan", q: ["PROVEEDOR", "NACION"], href: "/macheo",
      est: V.evaluados ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas",
      dato: `${pl(V.evaluados, "empresa", "empresas")} · ${pl(V.postulaciones, "postulación", "postulaciones")}` },
    { n: 4, t: "Reservar y pagar", d: "Cupo reservado; factura y entrega verificadas", q: ["NACION"], href: "/cupos",
      est: D.reservas.n ? "listo" : "marcha", dato: `${pl(D.reservas.n, "reserva", "reservas")} · ${cifra(D.reservas.monto)}` },
  ];
}

/* ── Actividad pública: sección de la landing (antes, la página /libro sin sesión) ── */
const ETAPAS_LIBRO = [
  ["NEED_UPDATE", "Prioridades y proyectos", "necesidades, proyectos de SECOP II y su rubro"],
  ["CAP_CHANGE", "Topes por rubro", "aportes, propuesta difusa y ajustes"],
  ["VENDOR_VET", "Proveedores", "debida diligencia y postulaciones a proyectos"],
  ["ALLOCATION", "Reservas de cupo", "asignaciones a rubros y proyectos"],
  ["RECEIPT_GEE", "Recibido y satélite", "entregas verificadas en terreno"],
  ["DISBURSEMENT", "Giros", "pagos a los contratistas"],
];
const GRUPOS_LIBRO = [
  ["GOBIERNO", "Alcaldías y gobernaciones", "Publican proyectos, reportan necesidades, adjudican sus procesos y auditan el avance de los contratos"],
  ["NACION", "UNGRD, Fondo Milagro y ministerios", "Aportan recursos, aprueban topes, verifican necesidades, reservan cupo y sincronizan SECOP II"],
  ["PROVEEDOR", "Empresas que contratan con el Estado", "Pasan la debida diligencia, se postulan y, si ganan, reportan el avance de sus contratos"],
];

function pintarActividad() {
  if (!$("ap-cifras")) return;
  const L = D.libro, porLedger = L.por_ledger || {}, pg = D.proyectos.por_grupo || {}, eg = L.por_grupo || {};
  $("ap-cadena").innerHTML = L.cadena_ok
    ? `Cadena íntegra: ${pl(L.eventos, "evento", "eventos")}, último hash <code>${esc(L.hash_cabeza)}…</code>.`
    : "La verificación de la cadena encontró una diferencia: revise la actividad.";
  $("ap-cifras").innerHTML = ETAPAS_LIBRO.map(([c, t, nota]) => `<div class="${porLedger[c] ? "" : "vacio"}"><b>${n0(porLedger[c] || 0)}</b>
      <span class="ap-t">${esc(t)}</span><span class="ap-n">${esc(nota)}</span></div>`).join("");
  $("ap-grupos").innerHTML = GRUPOS_LIBRO.map(([g, quienes, hace]) => {
    const p = pg[g] || { n: 0, precio_base: 0 };
    const ev = eg[g] || 0;
    return `<article class="ap-grupo" data-reveal="fade-up">${chipG(g)}<h4>${esc(quienes)}</h4><p>${esc(hace)}</p>
      <div class="ap-g-cifras"><span><b>${n0(p.n)}</b>${plTxt(p.n, "proyecto", "proyectos")}</span><span><b>${esc(corta(p.precio_base))}</b>precio base</span><span><b>${n0(ev)}</b>${plTxt(ev, "evento", "eventos")}</span></div></article>`;
  }).join("");
  const filas = [...D.rubros].sort((a, b) => b.necesidad - a.necesidad).map((r) => {
    const p = r.proyectos || {};
    const cob = r.necesidad ? (100 * (p.precio_base || 0)) / r.necesidad : 0;
    return `<tr><td><b>${esc(r.nombre)}</b><span>prioridad ${esc(r.banda)}</span></td>
      <td class="n">${esc(corta(r.necesidad))}</td><td class="n">${esc(corta(r.tope))}</td>
      <td class="n">${n0(p.n)} (${n0(p.abiertos)})</td><td class="n">${esc(corta(p.precio_base))}</td>
      <td class="n">${NUM(1).format(cob)} %<i class="ap-barra"><i style="width:${Math.min(100, cob)}%"></i></i></td>
      <td class="n">${p.reservado ? esc(corta(p.reservado)) : "—"}</td></tr>`;
  });
  if (D.proyectos.sin_clasificar) filas.push(`<tr><td><b>Sin rubro</b><span>procesos que las reglas no ubicaron</span></td><td></td><td></td><td class="n">${n0(D.proyectos.sin_clasificar)}</td><td></td><td></td><td></td></tr>`);
  $("ap-rubros").innerHTML = filas.join("");
}

function pintarSelector() {
  const P = D.presupuesto;
  const C = {
    proveedores: `${pl(D.proyectos.abiertos, "proceso abierto", "procesos abiertos")} · ${pl(D.grupos_proyectos.length, "grupo de proyectos", "grupos de proyectos")}`,
    gobierno: `${pl(D.proyectos.por_grupo.GOBIERNO.n, "proceso", "procesos")} de alcaldías y gobernaciones`,
    nacion: `${cifra(P.total)} en topes · ${pl(D.rubros.length, "rubro", "rubros")}`,
  };
  document.querySelectorAll("[data-cifra]").forEach((el) => {
    el.textContent = C[el.dataset.cifra] || "";
  });
  $("cifras").innerHTML = [
    [cifra(P.total), "recursos de la emergencia"],
    [cifra(P.necesidad), "de necesidad reportada"],
    [n0(D.proyectos.n), plTxt(D.proyectos.n, "proyecto en SECOP II", "proyectos en SECOP II")],
    [n0(D.proveedores.evaluados), plTxt(D.proveedores.evaluados, "empresa verificada", "empresas verificadas")],
  ].map(([b, t]) => `<div class="l-cifra-card" data-reveal="fade-up" data-spotlight><b data-count>${esc(b)}</b><span>${esc(t)}</span></div>`).join("");
  const lista = etapas4();
  $("flujo").innerHTML = lista
    .map((e) => `<li data-reveal="fade-up" data-spotlight data-paso="${e.n}"><a href="#actividad">
      <span class="l-num">0${e.n}</span><h3>${esc(e.t)}</h3><p>${esc(e.d)}</p>
      <span class="l-dato">${esc(e.dato)}</span>
      <span class="l-quien">${e.q.map(chipG).join("")}</span></a></li>`)
    .join("");
  $("libro-linea").textContent = "Cada paso queda en la actividad pública, encadenado con el anterior.";
  pintarActividad();
  $("pie").textContent = `${D.simulado ? "Incluye movimientos simulados del escenario de demostración (marcados en la actividad). " : ""}Procesos: SECOP II (datos.gov.co). Cifras públicas y agregadas: sin datos de personas.`;
  animarAlVer();
  if (window.ForsetiMotion) window.ForsetiMotion.observe(document);
  initFlujoVivo();
}

/* Rail interactivo de capítulos en la landing: observa secciones y sincroniza el capítulo activo. */
function initChapterRail() {
  const rail = document.querySelector(".chapter-rail");
  if (!rail || rail.dataset.bound === "1") return;
  rail.dataset.bound = "1";
  const items = Array.from(rail.querySelectorAll("[data-chapter]"));
  const pares = items
    .map((el) => ({ el, id: el.dataset.chapter, sec: document.getElementById(el.dataset.chapter) }))
    .filter((p) => p.sec);
  if (!pares.length) return;

  const reducido = () => window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  let activoId = pares[0].id;

  function marcar(id) {
    if (!id || id === activoId && rail.querySelector(".chapter-item.is-active")) return;
    activoId = id;
    pares.forEach(({ el, id: pid }) => {
      const on = pid === id;
      el.classList.toggle("is-active", on);
      if (on) el.setAttribute("aria-current", "true");
      else el.removeAttribute("aria-current");
    });
  }

  pares.forEach(({ el, id, sec }) => {
    el.addEventListener("click", (ev) => {
      ev.preventDefault();
      marcar(id);
      sec.scrollIntoView({ behavior: reducido() ? "auto" : "smooth", block: "start" });
      if (history.replaceState) {
        try { history.replaceState(null, "", `#${id}`); } catch (_) {}
      }
    });
  });

  if ("IntersectionObserver" in window) {
    const visibles = new Map();
    const io = new IntersectionObserver(
      (ents) => {
        ents.forEach((en) => {
          if (en.isIntersecting) visibles.set(en.target.id, en.intersectionRatio);
          else visibles.delete(en.target.id);
        });
        if (visibles.size) {
          const orden = pares.filter((p) => visibles.has(p.id));
          if (orden.length) marcar(orden[0].id);
        }
      },
      { rootMargin: "-26% 0px -54% 0px", threshold: [0, 0.15, 0.4] }
    );
    pares.forEach((p) => io.observe(p.sec));
  }

  let tick = false;
  window.addEventListener(
    "scroll",
    () => {
      if (tick) return;
      tick = true;
      requestAnimationFrame(() => {
        tick = false;
        const y = window.scrollY || 0;
        const vh = window.innerHeight || 800;
        const docH = document.documentElement.scrollHeight || 0;
        if (y < 140) {
          marcar(pares[0].id);
        } else if (docH > 0 && y + vh >= docH - 120) {
          marcar(pares[pares.length - 1].id);
        }
      });
    },
    { passive: true }
  );
}

/* Línea de flujo viva (#flujo): ilumina el conector progresivo y los pasos al entrar en vista. */
function initFlujoVivo() {
  const flujo = $("flujo");
  if (!flujo) return;
  const pasosEl = Array.from(flujo.querySelectorAll("li[data-paso]"));
  if (!pasosEl.length) return;
  const total = pasosEl.length;
  const reducido = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;

  function activarTodos() {
    flujo.style.setProperty("--flujo-progress", "1");
    pasosEl.forEach((li) => li.classList.add("paso-vivo"));
  }

  if (reducido || !("IntersectionObserver" in window)) {
    activarTodos();
    return;
  }

  let iluminados = 0;
  function iluminarHasta(idx) {
    if (idx <= iluminados) return;
    const prev = iluminados;
    iluminados = idx;
    flujo.style.setProperty("--flujo-progress", (iluminados / total).toFixed(3));
    for (let i = prev; i < iluminados; i++) {
      const nodo = pasosEl[i];
      setTimeout(() => nodo.classList.add("paso-vivo"), (i - prev) * 140);
    }
  }

  const io = new IntersectionObserver(
    (ents) => {
      let maxIdx = iluminados;
      ents.forEach((en) => {
        if (!en.isIntersecting) return;
        const idx = pasosEl.indexOf(en.target) + 1;
        if (idx > maxIdx) maxIdx = idx;
        io.unobserve(en.target);
      });
      if (maxIdx > iluminados) iluminarHasta(maxIdx);
    },
    { threshold: 0.2, rootMargin: "0px 0px -8% 0px" }
  );
  pasosEl.forEach((li) => io.observe(li));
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
  return `<div class="kpis-m" data-stagger>${lista.map(([l, v, n]) => `<div class="card elevable" data-reveal="fade-up" data-spotlight><div class="lbl">${esc(l)}</div><div class="val" data-count>${esc(v)}</div><div class="nota">${esc(n || "")}</div></div>`).join("")}</div>`;
}

function tareas(grupo, lista) {
  const s = D.sesion;
  return `<div class="tareas" data-stagger>${lista
    .map((a) => {
      const puede = !a.quien || s.admin || a.quien.includes(s.grupo);
      const etiqueta = a.quien && !puede ? `<span class="lo-hace">Lo hace ${a.quien.map(chipG).join(" ")}</span>` : "";
      return `<a class="tarea elevable" data-reveal="fade-up" data-spotlight href="${a.href || enlace(grupo, a.pag)}"><span class="ti">${svg(a.ico)}</span><span class="tt"><b>${esc(a.t)}</b><span>${esc(a.d)}</span>${etiqueta}</span><span class="fl" aria-hidden="true">→</span></a>`;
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
      ["Procesos de alcaldías y gobernaciones", n0(pg.n), `${pl(pg.abiertos, "abierto", "abiertos")} en SECOP II`],
      ["Precio base publicado", cifra(pg.precio_base), "suma de sus procesos"],
      ["Departamentos con procesos", n0(deptos.filter((d) => d.GOBIERNO).length), "con al menos un proceso territorial"],
      ["Procesos sin rubro", n0(D.proyectos.sin_clasificar), "proponga el rubro para que cuenten en el tope"],
    ])}
    <div class="dos-m" data-stagger>
      <section class="tarjeta-s" data-reveal="fade-up" data-spotlight><h3>Procesos por departamento</h3><p class="ayuda">Publicados desde el sismo. <i class="ley-c" style="background:var(--o-cta)"></i>Alcaldías y gobernaciones <i class="ley-c" style="background:var(--o-accent)"></i>Entidades nacionales</p>
        <div class="barras">${deptos
          .slice(0, 8)
          .map((d) => `<div class="fb"><span class="nom" title="${esc(d.departamento)}">${esc(d.departamento)}</span>
            <div class="pista" style="width:${(100 * d.n) / maxD}%"><span style="width:${(100 * d.GOBIERNO) / d.n}%;background:var(--o-cta)"></span><span style="width:${(100 * d.NACION) / d.n}%;background:var(--o-accent)"></span></div>
            <span class="val">${n0(d.n)}</span></div>`)
          .join("")}</div></section>
      <section class="tarjeta-s" data-reveal="fade-up" data-spotlight><h3>A qué rubro van los procesos</h3><p class="ayuda">Precio base publicado por rubro (todas las entidades).</p>
        <div class="barras">${rubros
          .map((r) => `<div class="fb"><span class="nom" title="${esc(r.nombre)}">${esc(r.nombre)}</span>
            <div class="pista"><span style="width:${(100 * r.proyectos.precio_base) / maxR}%;background:var(--o-cta)"></span></div>
            <span class="val">${corta(r.proyectos.precio_base)}</span></div>`)
          .join("")}</div>
        <p class="ayuda" style="margin-top:10px">${pl(D.proyectos.sin_clasificar, "proceso", "procesos")} aún sin rubro.</p></section>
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

    <h2 class="sec">Presupuesto en detalle</h2>
    ${kpis([
      ["Presupuesto de la emergencia", cifra(P.total), `${pl(P.actores, "aportante", "aportantes")} · ${cifra(P.dirigido)} dirigido`],
      ["Comprometido", cifra(P.obligado), `${pct(P.cobertura_pct)} de la necesidad`],
      ["Disponible en topes", cifra(P.disponible), P.deficit ? `déficit ${cifra(P.deficit)}` : "sin déficit"],
      ["Rubros en alerta", n0(alerta.length), D.recalculo.sugerido ? "hay un recálculo sugerido" : "sin recálculo pendiente"],
    ])}
    <div class="dos-m" data-stagger>
      <section class="tarjeta-s" data-reveal="fade-up" data-spotlight><h3>Tope y comprometido por rubro</h3><p class="ayuda">Por prioridad (P1 = más urgente). La barra indica el tope; la fracción resaltada, lo comprometido.</p>
        <div class="barras">${rubros
          .map((r) => `<div class="fb"><span class="nom" title="${esc(r.nombre)} · puntaje ${r.puntaje}"><span class="banda ${esc(r.banda)}">${esc(r.banda)}</span>${esc(r.nombre)}</span>
            <div class="pista" style="width:${Math.max(4, (100 * r.tope) / maxT)}%;background:rgba(47,182,124,.16)"><span style="width:${r.tope ? Math.min(100, (100 * r.obligado) / r.tope) : 0}%;background:var(--o-accent)"></span></div>
            <span class="val">${corta(r.tope)}</span></div>`)
          .join("")}</div>
        ${alerta.length ? `<p class="ayuda" style="margin-top:10px;color:var(--o-bad)">En alerta: ${alerta.map((r) => esc(r.nombre) + " (" + esc(ESTADO_RUBRO[r.estado] || r.estado) + ")").join(", ")}</p>` : ""}</section>
      <section class="tarjeta-s" data-reveal="fade-up" data-spotlight><h3>Origen de los recursos</h3><p class="ayuda">Aportes por tipo de actor.</p>
        <div class="apila">${actores.map(([t, v]) => `<span style="width:${(100 * v) / totA}%;background:${COLOR_ACTOR[t] || "#52525b"}" title="${esc(NOMBRE_ACTOR[t] || t)}: ${cifra(v)}">${(100 * v) / totA > 14 ? esc(NOMBRE_ACTOR[t] || t) : ""}</span>`).join("")}</div>
        <div class="ley">${actores.map(([t, v]) => `<span><i style="background:${COLOR_ACTOR[t] || "#52525b"}"></i>${esc(NOMBRE_ACTOR[t] || t)} ${cifra(v)}</span>`).join("")}</div>
        <h3 style="margin-top:20px">Proveedores y reservas</h3>
        <div class="mini">
          <div><b>${n0(D.proveedores.evaluados)}</b>${plTxt(D.proveedores.evaluados, "evaluado", "evaluados")}</div>
          <div><b style="color:var(--o-ok)">${n0(sem.PASS || 0)}</b>${plTxt(sem.PASS || 0, "habilitado", "habilitados")}</div>
          <div><b style="color:var(--o-warn)">${n0(sem.SOFT_ALERT_AUDIT || 0)}</b>con aval</div>
          <div><b style="color:var(--o-bad)">${n0(sem.HARD_BLOCK || 0)}</b>${plTxt(sem.HARD_BLOCK || 0, "bloqueado", "bloqueados")}</div>
          <div><b>${n0(D.reservas.n)}</b>${plTxt(D.reservas.n, "reserva", "reservas")}</div>
        </div></section>
    </div>`;
}

/* ── Relato de cada módulo: cuatro pasos con su estado, su cifra y su acción ── */
function relato(g) {
  const P = D.presupuesto, R = D.proyectos, V = D.proveedores, N = D.necesidades, s = D.sesion;
  const p1 = D.rubros.filter((r) => r.banda === "P1").length;
  if (g === "GOBIERNO") {
    const pg = R.por_grupo.GOBIERNO;
    return [
      { t: "Reporte lo que falta", txt: "Cada alcaldía o gobernación reporta sus necesidades por rubro: agua, vivienda, vías, salud. La Nación las verifica y entran al cálculo de los topes.",
        cifra: cifra(P.necesidad), nota: `de necesidad en ${pl(D.rubros.length, "rubro", "rubros")}${N.pendientes ? ` · ${n0(N.pendientes)} por verificar` : ""}`, est: N.pendientes ? "marcha" : "listo", estTxt: N.pendientes ? "Por verificar" : null,
        cta: "Reportar una necesidad", href: "/cupos?m=gobierno", quien: ["GOBIERNO", "NACION"] },
      { t: "Publique y clasifique sus procesos", txt: "Sus procesos del sismo en SECOP II llegan solos. Usted propone a qué rubro va cada uno, para que cuente en el tope correcto.",
        cifra: n0(pg.n), nota: `${plTxt(pg.n, "proceso", "procesos")} de alcaldías y gobernaciones · ${n0(R.sin_clasificar)} sin rubro`, est: R.n ? "listo" : "marcha",
        cta: "Ver mis procesos", href: "/libro?m=gobierno", quien: ["GOBIERNO", "NACION"] },
      { t: "Vea quién puede hacerlos", txt: "En cada proceso, Forseti le muestra qué empresas encajan, con su puntaje y el resultado de su debida diligencia.",
        cifra: n0(V.habilitados), nota: `${plTxt(V.habilitados, "empresa habilitada", "empresas habilitadas")} de ${pl(V.evaluados, "evaluada", "evaluadas")}`, est: V.evaluados ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas",
        cta: "Ver proveedores por proceso", href: "/libro?m=gobierno" },
      { t: "Siga cada peso", txt: "Las reservas de cupo y los pagos de sus procesos quedan en la actividad pública, encadenados uno tras otro.",
        cifra: n0(D.reservas.n), nota: `${plTxt(D.reservas.n, "reserva", "reservas")} · ${cifra(D.reservas.monto)}`, est: D.reservas.n ? "listo" : "marcha",
        cta: "Ver la actividad", href: "/libro?m=gobierno" },
    ];
  }
  if (g === "NACION") {
    return [
      { t: "Reciba los aportes", txt: "UNGRD, Fondo Milagro, el Presupuesto General y los privados aportan a una misma bolsa. Cada aporte, general o dirigido, queda registrado.",
        cifra: cifra(P.total), nota: `de ${pl(P.actores, "aportante", "aportantes")} · ${cifra(P.dirigido)} dirigido`, est: P.total > 0 ? "listo" : "marcha",
        cta: "Registrar un aporte", href: "/cupos?m=nacion", quien: ["NACION"] },
      { t: "Fije los topes por prioridad", txt: "El motor de prioridades propone cuánto va a cada rubro según su urgencia y lo que falta. Nada cambia sin su aprobación.",
        cifra: n0(p1), nota: `${plTxt(p1, "rubro", "rubros")} en prioridad P1${D.recalculo.sugerido ? " · hay un recálculo sugerido" : ""}`, est: D.recalculo.sugerido ? "marcha" : "listo", estTxt: D.recalculo.sugerido ? "Recálculo sugerido" : null,
        cta: "Revisar los topes", href: "/cupos?m=nacion", quien: ["NACION"] },
      { t: "Verifique necesidades y proveedores", txt: "Confirme lo que reportan los territorios y revise la debida diligencia de cada empresa antes de que pueda contratar.",
        cifra: n0(V.evaluados), nota: `${plTxt(V.evaluados, "empresa evaluada", "empresas evaluadas")}${N.pendientes ? ` · ${pl(N.pendientes, "necesidad", "necesidades")} por verificar` : ""}`, est: V.evaluados && !N.pendientes ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas",
        cta: "Revisar proveedores", href: "/macheo?m=nacion", quien: ["NACION"] },
      { t: "Reserve el cupo antes de contratar", txt: "Cada compra reserva su cupo en el rubro. Si supera lo disponible, se bloquea antes de comprometer los recursos.",
        cifra: cifra(P.disponible), nota: `disponible en topes · ${pl(D.reservas.n, "reserva", "reservas")}`, est: D.reservas.n ? "listo" : "marcha",
        cta: "Reservar cupo", href: "/cupos?m=nacion", quien: ["NACION"] },
    ];
  }
  const e = s.empresa;
  return [
    { t: "Registre su empresa", txt: "Solo personas jurídicas con NIT colombiano. Suba el RUT y el certificado de Cámara de Comercio; los representantes se llenan desde el RUT.",
      cifra: e ? esc(e.estado || "borrador") : "4 pasos", nota: e ? `estado de la postulación de ${esc(e.razon_social)}` : "cuenta, empresa, representantes y envío", est: e && e.estado && e.estado !== "borrador" ? "listo" : "marcha", estTxt: e ? null : "Por hacer",
      cta: e ? "Continuar mi postulación" : "Registrar mi empresa", href: "/postulacion" },
    { t: "Pase la debida diligencia", txt: "Forseti consulta listas restrictivas (ONU, Procuraduría, Contraloría), la matrícula en RUES y su historia en SECOP II. Se hace una vez y queda registrada.",
      cifra: n0(V.habilitados), nota: `${plTxt(V.habilitados, "empresa habilitada", "empresas habilitadas")} de ${pl(V.evaluados, "evaluada", "evaluadas")}`, est: V.evaluados ? "listo" : "marcha", estTxt: V.evaluados ? null : "Esperando empresas",
      cta: "Ver mi postulación", href: "/postulacion" },
    { t: "Vea sus proyectos con Match", txt: `Cada proceso abierto recibe un puntaje de 0 a 100 según su actividad, su experiencia, su objeto social y su cercanía. Se recomienda desde ${D.macheo.umbral}.`,
      cifra: n0(R.abiertos), nota: `${plTxt(R.abiertos, "proceso abierto", "procesos abiertos")} en ${pl(D.grupos_proyectos.length, "grupo de proyectos", "grupos de proyectos")}`, est: R.abiertos ? "listo" : "marcha",
      cta: "Ver mis proyectos", href: "/macheo?m=proveedores", quien: ["PROVEEDOR"] },
    { t: "Postúlese y siga su estado", txt: "Su postulación a un proceso queda en la actividad pública con su puntaje. Así la entidad y la ciudadanía ven por qué usted encaja.",
      cifra: n0(V.postulaciones), nota: plTxt(V.postulaciones, "postulación registrada", "postulaciones registradas"), est: V.postulaciones ? "listo" : "marcha",
      cta: "Ver la actividad", href: "/libro?m=proveedores" },
  ];
}
const EST_R = { listo: "Listo", marcha: "En marcha" };

/* ── Intranet: lo de quien inició sesión (no la presentación pública) ──
   Proveedores ve su empresa: postulación, validación, capacidad, procesos que le encajan, postulaciones
   y contratos. Gobierno y Nación ven su bandeja: qué les toca, con su cifra y su botón. */
const SEMAFORO_I = {
  PASS: ["Habilitada", "ok"], SOFT_ALERT_AUDIT: ["Habilitada con aval", "alerta"],
  HARD_BLOCK: ["Bloqueada", "malo"], PENDIENTE: ["En verificación", "pend"],
};
const SITUACION = {
  EN_EVALUACION: ["En evaluación", "pend"], EN_AVAL: ["Esperando aval", "alerta"], NO_AVALADA: ["No avalada", "malo"],
  ADJUDICADA: ["Adjudicada a usted", "ok"], ADJUDICADA_A_OTRA: ["Adjudicada a otra empresa", "tenue"],
};
const ESTADO_POST = { borrador: "Borrador sin enviar", enviada: "Enviada", en_revision: "En revisión", aprobada: "Aprobada", rechazada: "Rechazada" };

function cabecera({ eyebrow, titulo, sub, estado, cifras }) {
  const est = estado ? `<div class="i-estado i-${estado[1]}"><span>Estado</span><b>${esc(estado[0])}</b></div>` : "";
  $("cabecera").innerHTML = `<div class="i-cab-fila"><div><p class="i-eyebrow">${esc(eyebrow)}</p>
      <h1 class="i-titulo">${esc(titulo)}</h1><p class="i-sub">${sub}</p></div>${est}</div>
    ${cifras ? `<div class="i-cifras" data-stagger>${cifras.map(([v, t, c]) => `<div class="${c || ""}" data-reveal="fade-up"><b data-count>${esc(v)}</b>${esc(t)}</div>`).join("")}</div>` : ""}`;
}

function panel(titulo, cuerpo, extra = "") {
  return `<section class="i-panel elevable" data-reveal="fade-up" data-spotlight><div class="i-panel-cab"><h2>${esc(titulo)}</h2>${extra}</div>${cuerpo}</section>`;
}

function filaProceso(p, derecha) {
  const lugar = [p.municipio_nombre, p.departamento].filter(Boolean).join(", ");
  return `<li class="i-proc"><div class="i-proc-txt"><b>${esc(p.entidad || p.referencia || p.proyecto_id)}</b>
      <span>${esc(corto(p.descripcion || "", 120))}</span>
      <small>${esc(p.referencia || p.proyecto_id)}${lugar ? ` · ${esc(lugar)}` : ""}${p.precio_base ? ` · ${plata(p.precio_base)}` : ""}</small></div>${derecha}</li>`;
}

async function intranetProveedor() {
  const s = D.sesion;
  if (!s.empresa) {
    cabecera({ eyebrow: "Intranet de Proveedores", titulo: "Registre su empresa", sub: `Sesión de ${esc(s.usuario || "")}. Su usuario aún no tiene una empresa postulada.` });
    $("contenido").innerHTML = panel("Empiece por la postulación", `<p class="i-ayuda">Solo personas jurídicas con NIT colombiano. Con el RUT y el certificado de Cámara de Comercio se hace la debida diligencia una sola vez; después verá aquí los procesos que le encajan.</p>
      <div class="i-acciones"><a class="l-btn" href="/postulacion">Postular mi empresa</a></div>`);
    return;
  }
  const e = s.empresa;
  const enviada = e.estado && e.estado !== "borrador";
  const [pr, ej] = await Promise.allSettled([api("GET", "/api/macheo/yo/proyectos"), api("GET", "/api/ejecucion/yo")]);
  const d = pr.status === "fulfilled" ? pr.value : null;
  const x = ej.status === "fulfilled" ? ej.value : { contratos: [], postulaciones: [], cartera: null };
  const v = d && d.validacion;
  const f = v && v.financiero;
  const tomables = d ? d.proyectos.filter((p) => !p.motivos.length && !p.postulado) : [];
  const recomendados = tomables.filter((p) => p.recomendado || p.puntaje >= d.umbral);
  const semaforo = v ? SEMAFORO_I[v.semaforo] || [v.semaforo, "pend"] : enviada ? SEMAFORO_I.PENDIENTE : ["Postulación sin enviar", "alerta"];
  const c = v && v.camara;
  cabecera({
    eyebrow: "Intranet de Proveedores",
    titulo: e.razon_social,
    sub: [x.nit ? `NIT <b>${esc(x.nit)}</b>` : "", c && c.estado_matricula ? `Matrícula ${esc(String(c.estado_matricula).toLowerCase())}${c.ultimo_ano_renovado ? ` (renovada ${esc(c.ultimo_ano_renovado)})` : ""}` : "", `Postulación: ${esc(ESTADO_POST[e.estado] || e.estado || "borrador")}`].filter(Boolean).join(" · "),
    estado: semaforo,
    cifras: [
      [f && f.apto ? cifra(f.capacidad) : "—", f ? (f.apto ? "puede tomar procesos hasta" : "sin capacidad financiera") : "capacidad financiera", f && f.apto ? "ok" : f ? "malo" : ""],
      [n0(recomendados.length), plTxt(recomendados.length, "proceso recomendado", "procesos recomendados"), recomendados.length ? "ok" : ""],
      [n0(tomables.length), plTxt(tomables.length, "proceso que puede tomar", "procesos que puede tomar")],
      [n0(x.postulaciones.length), plTxt(x.postulaciones.length, "postulación", "postulaciones")],
      ...(x.contratos.length ? [[n0(x.contratos.length), plTxt(x.contratos.length, "contrato", "contratos")]] : []), // sin contratos no hay cifra en cero
    ],
  });

  let siguiente;
  if (!enviada) siguiente = ["Termine su postulación", "Le falta enviar la postulación para pasar la debida diligencia.", "/postulacion", "Continuar mi postulación"];
  else if (!d) siguiente = ["Su empresa está en verificación", "Cuando termine la consulta de listas verá aquí los procesos que le encajan.", "/postulacion", "Ver el estado"];
  else if (d.estado === "BLOQUEADO") siguiente = ["Su empresa no quedó habilitada", esc((v.hallazgos[0] || {}).mensaje || "Revise el resultado de la debida diligencia."), "/postulacion", "Ver el resultado"];
  else if (recomendados.length) siguiente = [`Tiene ${pl(recomendados.length, "proceso recomendado", "procesos recomendados")}`, recomendados.length === 1 ? "Está dentro de su capacidad y encaja con su actividad. Postúlese desde la lista." : "Están dentro de su capacidad y encajan con su actividad. Postúlese desde la lista.", "/postulacion", "Ver y postularme"];
  else siguiente = ["Revise los procesos abiertos", "Hoy no hay procesos recomendados para su empresa; puede ver todos con su motivo.", "/postulacion", "Ver procesos"];
  const banda = `<section class="i-siguiente" data-reveal="fade-up" data-spotlight><div><span class="i-eyebrow">Siguiente paso</span><h2>${esc(siguiente[0])}</h2><p>${siguiente[1]}</p></div><a class="l-btn" href="${siguiente[2]}">${esc(siguiente[3])}</a></section>`;

  const top = recomendados.slice(0, 6);
  const listaTop = top.length
    ? `<ol class="i-procs">${top.map((p) => filaProceso(p, `<span class="i-punt">${esc(p.puntaje)}</span>`)).join("")}</ol>`
    : `<p class="i-ayuda">${d ? "Sin procesos recomendados por ahora." : "Se muestran cuando su empresa pase la verificación."}</p>`;
  const posts = x.postulaciones.length
    ? `<ol class="i-procs">${x.postulaciones.slice(0, 6).map((q) => {
        const [t, k] = SITUACION[q.situacion] || [q.situacion, "pend"];
        return filaProceso(q.proyecto, `<span class="i-chip i-${k}">${esc(t)}</span>`);
      }).join("")}</ol>`
    : '<p class="i-ayuda">Aún no se ha postulado a ningún proceso.</p>';
  const contratos = x.contratos.length
    ? `<ol class="i-procs">${x.contratos.slice(0, 4).map((k) => filaProceso({ ...k.proyecto, precio_base: k.valor }, `<span class="i-chip">${n0(k.pmo && k.pmo.pct_fisico)} % avance</span>`)).join("")}</ol>`
    : '<p class="i-ayuda">Cuando gane un proceso, aquí verá el contrato, sus hitos y sus pagos.</p>';

  const validacion = v ? `<div class="i-val" data-stagger>
      <div data-reveal="fade-up" data-spotlight><span>Cámara de Comercio</span><b>${c ? esc(String(c.estado_matricula || "sin estado").toLowerCase()) : "no encontrada"}</b><small>${c ? `${c.inscrito_proponente ? "Con RUP" : "Sin RUP"} · CIIU ${esc((c.ciiu || []).join(", ") || "—")}` : ""}</small></div>
      <div data-reveal="fade-up" data-spotlight><span>Listas restrictivas</span><b>${esc((SEMAFORO_I[v.semaforo] || [v.semaforo])[0])}</b><small>${v.hallazgos.length ? esc(pl(v.hallazgos.length, "hallazgo", "hallazgos")) : "sin hallazgos"}</small></div>
      <div data-reveal="fade-up" data-spotlight><span>Capacidad financiera</span><b>${f ? (f.apto ? cifra(f.capacidad) : "No apta") : "—"}</b><small>${f ? (f.apto ? `patrimonio ${cifra(f.patrimonio)}` : esc(f.motivo || "")) : ""}</small></div>
      <div data-reveal="fade-up" data-spotlight><span>SECOP II</span><b>${v.secop.contratos ? pl(v.secop.contratos, "contrato", "contratos") : "Sin contratos"}</b><small>capacidad probada ${cifra(v.secop.capacidad)}</small></div>
    </div>` : '<p class="i-ayuda">La validación aparece cuando termine la debida diligencia.</p>';

  $("contenido").innerHTML = `${banda}
    <div class="i-dos">
      ${panel("Procesos recomendados para su empresa", listaTop, '<a class="i-ver" href="/postulacion">Ver todos →</a>')}
      ${panel("Mis postulaciones", posts, '<a class="i-ver" href="/macheo?m=proveedores">Proyectos con Match →</a>')}
    </div>
    ${panel("Validación de mi empresa", validacion, '<a class="i-ver" href="/postulacion">Mi postulación →</a>')}
    ${x.contratos.length ? panel("Mis contratos", contratos, '<a class="i-ver" href="/portal">Ir a mis contratos →</a>') : ""}`;
}

function intranetEntidad(g) {
  const s = D.sesion;
  const pasosR = relato(g);
  const mio = s.admin || s.grupo === g;
  cabecera({
    eyebrow: `Intranet de ${D.grupos[g].nombre}`,
    titulo: g === "NACION" ? "Bandeja de la Nación" : "Bandeja de su territorio",
    sub: `Sesión de <b>${esc(s.usuario || "")}</b> · ${notaSesion(g)}`,
    cifras: pasosR.map((p) => [p.cifra, p.t]),
  });
  const tareasH = pasosR
    .map((p, i) => {
      const puede = !p.quien || mio || p.quien.includes(s.grupo);
      return `<li class="i-tarea"><span class="i-n">${i + 1}</span>
        <div><b>${esc(p.t)}</b><span>${p.nota}</span></div>
        <a class="l-btn ${puede ? "" : "sec"} chico" href="${p.href}">${esc(puede ? p.cta : "Ver")}</a></li>`;
    })
    .join("");
  const detalle = { GOBIERNO: moduloGobierno, NACION: moduloNacion }[g]();
  $("contenido").innerHTML = `${panel("Lo que le toca", `<ol class="i-tareas">${tareasH}</ol>`)}<div class="i-detalle">${detalle}</div>`;
}

async function pintarModulo(clave) {
  const g = GRUPO_DE[clave];
  if (!$("cabecera")) { // plantilla anterior (servidor sin reiniciar): la cabecera va sobre el contenido
    document.querySelectorAll(".l-hero-mod").forEach((h) => (h.hidden = true));
    $("contenido").insertAdjacentHTML("beforebegin", '<div class="l-in"><section class="i-cab" id="cabecera"></section></div>');
    $("contenido").classList.add("l-in");
    if (!document.querySelector('link[href^="/static/intranet.css"]')) document.head.insertAdjacentHTML("beforeend", '<link rel="stylesheet" href="/static/intranet.css?v=20261213b">');
    document.body.classList.add("intranet");
  }
  try {
    if (g === "PROVEEDOR") await intranetProveedor();
    else intranetEntidad(g);
  } catch (e) {
    $("contenido").innerHTML = `<div class="aviso pend"><h3>No se pudo cargar su información</h3><p>${esc(textoError(e))}</p></div>`;
  }
  animarAlVer();
  if (window.ForsetiMotion) window.ForsetiMotion.observe(document);
}

async function iniciar() {
  initChapterRail();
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
