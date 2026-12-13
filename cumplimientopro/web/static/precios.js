/* Precios de referencia (/precios). Usa cupos_comun.js y precios_grafico.js. */
"use strict";

const UNIDADES = ["Unidad", "Kit", "Caja", "Paquete", "Kilogramo", "Litro", "Galón", "Metro", "Metro cuadrado", "Rollo", "Bulto", "Par"];
const EJEMPLO = [
  { descripcion: "Carpa 3x3 blanca con paredes y estructura", unidad: "Unidad", cantidad: 40, precio_unitario: 9000000 },
  { descripcion: "Kit de aseo personal", unidad: "Unidad", cantidad: 500, precio_unitario: 95000 },
  { descripcion: "Tanque de agua 1000 litros", unidad: "Unidad", cantidad: 20, precio_unitario: 900000 },
];
let ULTIMO = null;

function filaItem(x = {}) {
  const ops = UNIDADES.map((u) => `<option${u === (x.unidad || "Unidad") ? " selected" : ""}>${esc(u)}</option>`).join("");
  const div = document.createElement("div");
  div.className = "pr-item";
  div.innerHTML = `
    <label class="pr-desc">Descripción<input name="descripcion" required minlength="3" maxlength="300" value="${esc(x.descripcion || "")}" placeholder="Ej.: carpa 3x3 con paredes"></label>
    <label>Unidad<select name="unidad">${ops}</select></label>
    <label>Cantidad<input name="cantidad" type="number" min="0.01" step="any" required value="${esc(x.cantidad ?? "")}"></label>
    <label>Precio unitario (pesos)<input name="precio_unitario" type="number" min="1" step="1" required value="${esc(x.precio_unitario ?? "")}"></label>
    <button type="button" class="btn-sec btn-pq pr-quitar" title="Quitar este ítem" aria-label="Quitar este ítem">✕</button>`;
  return div;
}

function leerItems() {
  return [...document.querySelectorAll("#items .pr-item")].map((f) => ({
    descripcion: f.querySelector('[name="descripcion"]').value,
    unidad: f.querySelector('[name="unidad"]').value,
    cantidad: f.querySelector('[name="cantidad"]').value,
    precio_unitario: f.querySelector('[name="precio_unitario"]').value,
  }));
}

function ponerItems(items) {
  $("items").innerHTML = "";
  items.forEach((x) => $("items").appendChild(filaItem(x)));
}

function pintar(r) {
  ULTIMO = r;
  const caja = $("resultado");
  caja.hidden = false;
  const titulo = {
    PASS: "Los precios están dentro de lo que paga el Estado",
    SOFT_ALERT_AUDIT: "Hay precios en zona de alerta: el pago necesitaría el aval de un auditor",
    HARD_BLOCK: "Hay sobrecosto: con estos precios la factura no se pagaría",
    SIN_REFERENCIA: "No hay compras parecidas suficientes para comparar",
  }[r.semaforo];
  caja.innerHTML = `
    <div class="pr-cab"><h2>${esc(titulo)}</h2>${chipVeredicto(r.semaforo)}</div>
    <div class="pr-kpis">
      <div><span class="muted">Valor total</span><b>${esc(pesosC(r.valor_total))}</b></div>
      <div><span class="muted">Sobrecosto estimado frente a la mediana</span><b>${esc(pesosC(r.sobrecosto_estimado))}</b></div>
      <div><span class="muted">Puntaje de riesgo de precio</span><b>${r.puntaje ?? "—"}<small> / 100</small></b></div>
    </div>
    ${r.items
      .map(
        (x, i) => `<article class="pr-res">
      <div class="pr-cab"><h3>${i + 1}. ${esc(x.descripcion)}</h3>${chipVeredicto(x.veredicto)}</div>
      <p>${esc(x.explicacion)}</p>
      ${x.referencia && x.referencia.cl ? `<p class="muted">${NUM(0).format(x.cantidad)} × ${esc(pesosC(x.precio_unitario))} = ${esc(pesosC(x.valor))} · mediana ${esc(pesosC(x.referencia.cl))} · alerta desde ${esc(pesosC(x.referencia.uwl))} · bloqueo desde ${esc(pesosC(x.referencia.ucl))} · ${plural(x.referencia.n, "compra", "compras")} de ${esc(x.referencia.desde.slice(0, 4))} a ${esc(x.referencia.hasta.slice(0, 4))}${x.sobrecosto_estimado ? ` · <b>sobrecosto estimado ${esc(pesosC(x.sobrecosto_estimado))}</b>` : ""}</p>` : ""}
      <div class="pr-grafico" data-i="${i}"></div>
      ${x.puntos && x.puntos.length ? `<details><summary class="muted">${x.puntos.length === 1 ? "Ver la compra parecida" : `Ver las ${NUM(0).format(x.puntos.length)} compras parecidas`}</summary>${tablaComparables(x)}</details>` : ""}
    </article>`,
      )
      .join("")}
    <p class="muted">Base: ${esc(r.fuente.tvec)} · sha256 ${esc(String(r.fuente.referencia_sha256 || "").slice(0, 16))}… · generada ${esc(fecha(r.fuente.referencia_generada))} · valor presente ${r.fuente.anio_valor_presente}</p>`;
  caja.querySelectorAll(".pr-grafico").forEach((g) => dibujarControl(g, r.items[Number(g.dataset.i)]));
  caja.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function metodo() {
  const f = await api("GET", "/api/precios/fuente").catch(() => null);
  if (!f) return;
  const p = f.parametros;
  const anios = Object.keys(f.ipc);
  $("metodo").innerHTML = `
    <ol>
      <li><b>Compras parecidas.</b> De ${NUM(0).format(f.items)} ítems de órdenes de la Tienda Virtual del Estado (datos.gov.co rgxm-mmea) con bienes de emergencia, se toman los de la misma unidad y el mismo producto principal, con medidas compatibles (±15 %) y descripción parecida (similitud TF-IDF ≥ ${p.similitud_minima}); hasta ${p.max_comparables}. Con menos de ${p.min_comparables} no hay referencia.</li>
      <li><b>Pesos de hoy.</b> Cada precio se lleva a ${f.anio_valor_presente} con el IPC anual de Colombia del Banco Mundial (${anios[0]}–${anios[anios.length - 1]}; los años siguientes se proyectan con la última variación).</li>
      <li><b>Gráfico de control.</b> Sobre el logaritmo del precio: mediana (CL) y dispersión robusta σ = 1,4826 × MAD (mínimo ${p.sigma_minima}). Alerta en CL·e^(2σ) y bloqueo en CL·e^(3σ).</li>
      <li><b>Semáforo.</b> Puntaje = 30·z − 20 (z = desviaciones sobre la mediana): menos de 40 pasa; de 40 a 69 pide el aval motivado de un auditor; 70 o más bloquea el pago. Solo cuenta lo que está por encima: pagar menos no es sobrecosto.</li>
    </ol>
    <p class="muted">Base generada ${esc(fecha(f.generado))} · sha256 ${esc(f.sha256)}</p>`;
}

$("items").appendChild(filaItem());
$("mas").addEventListener("click", () => $("items").appendChild(filaItem()));
$("ejemplo").addEventListener("click", () => ponerItems(EJEMPLO));
$("items").addEventListener("click", (ev) => {
  const b = ev.target.closest(".pr-quitar");
  if (b && document.querySelectorAll("#items .pr-item").length > 1) b.closest(".pr-item").remove();
});
$("f-consulta").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const boton = ev.submitter;
  boton.disabled = true;
  try {
    pintar(await api("POST", "/api/precios/consultar", { items: leerItems() }));
  } catch (e) {
    aviso(textoError(e), "err");
  } finally {
    boton.disabled = false;
  }
});
let ancho = window.innerWidth;
window.addEventListener("resize", () => {
  if (ULTIMO && Math.abs(window.innerWidth - ancho) > 40) {
    ancho = window.innerWidth;
    document.querySelectorAll(".pr-grafico").forEach((g) => dibujarControl(g, ULTIMO.items[Number(g.dataset.i)]));
  }
});
metodo();
