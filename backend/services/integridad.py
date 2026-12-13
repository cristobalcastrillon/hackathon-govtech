"""Integridad del libro: lo que no se puede repetir ni pasar de su tope.

Funciones puras sobre el estado del libro (`cupos_libro`); el libro las usa para bloquear y para
dejar constancia de cada intento bloqueado.

- **Proceso duplicado.** SECOP II publica a veces el mismo proceso dos o más veces: misma entidad y
  la misma referencia escrita distinto («SMH-CI-187-2026» y «SMH-CI-0187-2026», «CD-2315-2026.»,
  «SAMC-017-2026 (Presentación de oferta)»). Si además coincide el objeto o el precio base, es el
  mismo proceso: se contrata una sola vez y una empresa se postula a él una sola vez.
- **Capacidad residual.** Lo que una empresa todavía puede comprometer es su capacidad financiera
  menos lo que le falta por cobrar de sus contratos abiertos (la «capacidad residual» del Decreto
  1082 de 2015). Así nadie toma más contratos de los que puede sostener.
- **Factura.** Su valor, lo facturado en el contrato y la lista de verificación que se guarda en
  el libro con cada factura: archivo único, no repetida, DIAN, precio, valor del contrato, avance y
  recibido.
- **Constancia de recibido** (guía §4.3, cruce de tres vías: contrato, recibido y factura). La firma
  alguien de la entidad que no adjudicó el contrato, con acta o fotos y la ubicación. Se paga lo
  menor entre lo aprobado y lo recibido; un soporte respalda una sola constancia.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ABIERTOS = ("RESERVED", "PARTIAL")
OK, ALERTA, BLOQUEO, INFO = "OK", "ALERTA", "BLOQUEO", "INFO"

# Reglas cuyo intento bloqueado queda en el libro (evento BLOQUEO_REGISTRADO).
REGLAS = {
    "FACTURA_REPETIDA": "Factura ya presentada",
    "ARCHIVO_REPETIDO": "Archivo ya usado en otro contrato",
    "FACTURA_SOBRE_CONTRATO": "Facturado por encima del valor del contrato",
    "PAGO_SOBRE_FACTURA": "Pago por encima de la factura",
    "PROCESO_DUPLICADO": "Proceso duplicado",
    "CAPACIDAD_RESIDUAL": "Sin capacidad residual",
    "RECIBIDO_POR_QUIEN_ASIGNA": "Recibido firmado por quien adjudicó",
    "SOPORTE_RECIBIDO_REPETIDO": "Soporte de recibido ya usado",
    "RECIBIDO_SOBRE_CONTRATO": "Recibido por encima del valor del contrato",
    "PAGO_SIN_RECIBIDO": "Pago sin constancia de recibido",
}
# Tipos de soporte que respaldan una constancia de recibido (acta o fotos de la entrega).
SOPORTES_RECIBIDO = ("ACTA_RECIBO", "REGISTRO_FOTOGRAFICO")
# Una ubicación más lejos que esto del sitio del proyecto queda en alerta (no bloquea: los sitios
# rurales quedan lejos del centro del municipio, que es lo que trae SECOP II).
DISTANCIA_ALERTA_KM = 25
FUENTES_GPS = ("NAVEGADOR", "MANUAL")


# ── Procesos duplicados ───────────────────────────────────────────────
def _ascii(texto) -> str:
    return unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()


def _palabras(texto) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", _ascii(texto)))


def referencia_normalizada(referencia) -> str | None:
    """«SMH-CI-0187-2026.» → «smh ci 187 2026». Sin paréntesis, puntos ni ceros a la izquierda."""
    texto = _ascii(referencia)
    while True:
        sin = re.sub(r"\([^()]*\)", " ", texto)
        if sin == texto:
            break
        texto = sin
    partes = [str(int(t)) if t.isdigit() else t for t in re.findall(r"[a-z]+|\d+", texto)]
    return " ".join(partes) if any(t.isdigit() for t in partes) else None


def clave_proceso(p: dict) -> str | None:
    """Entidad y referencia normalizada; None si el proceso no trae una referencia con número."""
    ref = referencia_normalizada(p.get("referencia"))
    entidad = str(p.get("entidad_nit") or "").strip() or _palabras(p.get("entidad"))
    return f"{entidad}|{ref}" if ref and entidad else None


def huella_proceso(p: dict) -> str | None:
    """SHA-256 de la clave del proceso: la misma para todas sus publicaciones en SECOP II."""
    clave = clave_proceso(p)
    return hashlib.sha256(clave.encode()).hexdigest() if clave else None


def _raiz(padre: dict[str, str], x: str) -> str:
    while padre[x] != x:
        padre[x] = padre[padre[x]]
        x = padre[x]
    return x


def procesos_duplicados(proyectos: dict) -> dict[str, list[str]]:
    """{proyecto_id: los otros proyecto_id que son el mismo proceso}, solo de los que tienen gemelos."""
    por_clave: dict[str, list[dict]] = defaultdict(list)
    for p in proyectos.values():
        clave = clave_proceso(p)
        if clave:
            por_clave[clave].append(p)
    gemelos: dict[str, list[str]] = {}
    for grupo in por_clave.values():
        if len(grupo) < 2:
            continue
        padre = {p["proyecto_id"]: p["proyecto_id"] for p in grupo}
        for i, a in enumerate(grupo):
            for b in grupo[i + 1 :]:
                mismo_objeto = _palabras(a.get("descripcion")) == _palabras(b.get("descripcion"))
                mismo_precio = bool(a.get("precio_base")) and a.get("precio_base") == b.get("precio_base")
                if mismo_objeto or mismo_precio:
                    padre[_raiz(padre, a["proyecto_id"])] = _raiz(padre, b["proyecto_id"])
        conjuntos: dict[str, list[str]] = defaultdict(list)
        for p in grupo:
            conjuntos[_raiz(padre, p["proyecto_id"])].append(p["proyecto_id"])
        for ids in conjuntos.values():
            for pid in ids if len(ids) > 1 else ():
                gemelos[pid] = sorted(x for x in ids if x != pid)
    return gemelos


def grupos_duplicados(gemelos: dict[str, list[str]]) -> list[list[str]]:
    """Cada grupo una vez, ordenado."""
    return sorted({tuple(sorted([pid, *otros])) for pid, otros in gemelos.items()})


# ── Capacidad residual ────────────────────────────────────────────────
def comprometido(contratos: dict, nit: str) -> tuple[int, list[str]]:
    """Lo que le falta por cobrar a la empresa en sus contratos abiertos, y cuáles son."""
    abiertos = sorted(
        (c for c in contratos.values() if c["nit"] == nit and c["estado"] in ABIERTOS), key=lambda c: c["contrato_id"]
    )
    return sum(c["valor"] - c["pagado"] for c in abiertos), [c["contrato_id"] for c in abiertos]


# ── Facturas ──────────────────────────────────────────────────────────
def a_pesos(valor) -> int | None:
    try:
        return (
            int(Decimal(str(valor)).quantize(Decimal(1), rounding=ROUND_HALF_UP)) if valor not in (None, "") else None
        )
    except InvalidOperation:
        return None


def valor_factura(r: dict) -> int:
    """El total de la factura (con impuestos) si se leyó; si no, la suma de sus ítems."""
    total = a_pesos((r.get("factura") or {}).get("total"))
    return total if total is not None else int(r["valor_total"])


def cuenta(r: dict) -> bool:
    """Una factura bloqueada o rechazada por el auditor no cuenta como facturada ni se paga."""
    return r["semaforo"] != "HARD_BLOCK" and (r.get("aval") or {}).get("decision") != "RECHAZADA"


def facturado(c: dict) -> int:
    return sum(valor_factura(r) for r in (c.get("revisiones_precio") or {}).values() if cuenta(r))


def pagado_con(c: dict, documento: str) -> int:
    return sum(p["monto"] for p in c["pagos"] if p.get("documento") == documento)


def _pesos(v: int) -> str:
    return f"${v:,}".replace(",", ".")


def recibido(c: dict) -> int:
    """Lo que la entidad confirmó recibido en el contrato (suma de sus constancias)."""
    return sum(x["valor"] for x in c.get("recibidos") or [])


def soportes_usados(c: dict) -> dict[str, str]:
    """Hash del soporte → constancia que ya lo usó."""
    return {h: x["recibido_id"] for x in c.get("recibidos") or [] for h in x["documentos"]}


def distancia_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia sobre la Tierra (haversine), en kilómetros."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


def ubicacion_recibido(lat, lon, fuente, proyecto: dict) -> dict:
    """Ubicación de la constancia sin dar el punto exacto (una obra puede ser la casa de alguien).

    Al libro van las coordenadas con 2 decimales (~1 km), la huella SHA-256 del punto exacto (sirve de
    prueba si después se presenta el punto) y la distancia al sitio del proyecto que publica SECOP II.
    """
    lat, lon = float(lat), float(lon)
    exacto = f"{lat:.6f},{lon:.6f}"
    out = {
        "lat": round(lat, 2),
        "lon": round(lon, 2),
        "fuente": fuente,
        "huella": hashlib.sha256(exacto.encode()).hexdigest(),
        "distancia_km": None,
        "lejos": False,
    }
    try:
        plat, plon = float(proyecto.get("lat")), float(proyecto.get("lon"))
    except (TypeError, ValueError):
        return out
    d = distancia_km(lat, lon, plat, plon)
    out |= {"distancia_km": round(d, 1), "lejos": d > DISTANCIA_ALERTA_KM}
    return out


def verificacion_factura(
    *,
    valor: int,
    antes: int,
    valor_contrato: int,
    aprobado: int,
    reportado: int,
    dian: dict,
    semaforo_precio: str,
    recibido: int | None = None,
) -> list[dict]:
    """Lista de verificación que queda en el libro con la factura. Cada regla: OK, ALERTA, BLOQUEO o INFO."""
    despues = antes + valor

    def pct(v: int) -> str:
        return f"{v * 100 / valor_contrato:.0f} %" if valor_contrato else "—"

    reglas = [
        ("ARCHIVO_UNICO", "Archivo único", OK, "Su huella SHA-256 no está en ningún otro contrato del libro"),
        ("NO_REPETIDA", "No repetida", OK, "Ni su CUFE ni su número (de la misma empresa) se presentaron antes"),
    ]
    estado_dian = dian.get("estado")
    reglas.append(
        (
            "DIAN",
            "DIAN (simulada)",
            {"VALIDADA_DIAN": OK, "RECHAZADA_DIAN": BLOQUEO}.get(estado_dian, ALERTA),
            dian.get("motivo") or "CUFE, emisor, comprador y total cuadran",
        )
    )
    reglas.append(
        (
            "PRECIO",
            "Precio frente a la Tienda Virtual",
            {"PASS": OK, "SOFT_ALERT_AUDIT": ALERTA, "HARD_BLOCK": BLOQUEO}.get(semaforo_precio, INFO),
            {
                "PASS": "Precios unitarios dentro de lo que pagó el Estado por lo mismo",
                "SOFT_ALERT_AUDIT": "Algún precio pasa el límite de alerta: pide aval",
                "HARD_BLOCK": "Algún precio pasa el límite de control: no se paga",
            }.get(semaforo_precio, "Sin compras comparables en la Tienda Virtual"),
        )
    )
    reglas.append(
        (
            "VALOR_CONTRATO",
            "Cabe en el contrato",
            OK,
            f"Facturado con esta: {_pesos(despues)} de {_pesos(valor_contrato)} ({pct(despues)})",
        )
    )
    if despues <= reportado:
        avance = (
            OK,
            f"Lo facturado ({_pesos(despues)}) no pasa el avance reportado ({_pesos(reportado)}, {pct(reportado)})",
        )
    else:
        avance = (
            ALERTA,
            f"Cobra por delante de la obra: facturado {_pesos(despues)} y avance reportado {_pesos(reportado)} ({pct(reportado)})",
        )
    reglas.append(("AVANCE", "Respaldada por el avance", *avance))
    if despues <= aprobado:
        pago = (OK, f"El avance aprobado ({_pesos(aprobado)}, {pct(aprobado)}) ya la respalda: se puede pagar")
    else:
        pago = (INFO, f"Se paga a medida que se apruebe el avance: aprobado {_pesos(aprobado)} ({pct(aprobado)})")
    reglas.append(("AVANCE_APROBADO", "Avance aprobado", *pago))
    if recibido is not None:
        if despues <= recibido:
            rec = (OK, f"La entidad confirmó recibido {_pesos(recibido)} ({pct(recibido)}): cubre lo facturado")
        else:
            rec = (
                INFO,
                f"Se paga a medida que la entidad confirme el recibido: recibido {_pesos(recibido)} ({pct(recibido)})",
            )
        reglas.append(("RECIBIDO", "Constancia de recibido", *rec))
    return [{"regla": r, "nombre": n, "estado": e, "detalle": d} for r, n, e, d in reglas]
