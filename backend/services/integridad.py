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
- **Fraccionamiento.** Partir una compra en contratos u órdenes más pequeños para que ninguno pase un
  umbral que la compra entera sí pasa. La misma entidad, la misma empresa y lo mismo (clase UNSPSC) en
  30 días: si cada contrato queda por debajo de un umbral y juntos lo pasan, se adjudica solo con el
  aval del auditor (Nación), y lo firma otra persona.
- **Facturas parecidas.** Más allá del duplicado exacto (CUFE o número): el mismo número con otro
  prefijo o sufijo, los mismos ítems en otro contrato, o la misma fecha con casi el mismo valor (±3 %).
  Piden aval.
- **Emisor frente a RUES** (consultado por Croma): la matrícula del NIT que factura sigue activa y la
  razón social de la factura es la que registra RUES.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import defaultdict
from datetime import date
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
    "FRACCIONAMIENTO": "Posible fraccionamiento sin aval",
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


# ── Fraccionamiento de contratos u órdenes de compra ──────────────────
# Umbrales que una compra partida deja de pasar. La mínima y la menor cuantía son las de una entidad
# con presupuesto menor a 120.000 SMMLV, la mayoría de los municipios (Ley 1150 de 2007, art. 2: 280
# SMMLV, y la mínima es el 10 %); una entidad más grande tiene cuantías mayores, así que aquí avisan
# antes, nunca después. El RUP es el umbral de esta plataforma para obras (macheo.PARAMETROS["rup_desde"]).
SMMLV = 1_750_905  # salario mínimo de 2026 (Decreto 1469 de 2025)
UMBRALES_FRACCIONAMIENTO = (
    ("MINIMA_CUANTIA", "la mínima cuantía (28 SMMLV)", 28 * SMMLV, False),
    ("MENOR_CUANTIA", "la menor cuantía (280 SMMLV)", 280 * SMMLV, False),
    ("RUP", "el valor desde el que una obra exige RUP", 1_000_000_000, True),
)
VENTANA_FRACCIONAMIENTO_DIAS = 30


def _dia(texto) -> date | None:
    try:
        return date.fromisoformat(str(texto or "")[:10])
    except ValueError:
        return None


def _entidad(p: dict) -> str:
    return str(p.get("entidad_nit") or "").strip() or _palabras(p.get("entidad"))


def _clase_unspsc(unspsc) -> str | None:
    d = re.sub(r"\D", "", str(unspsc or ""))
    return d[:6] if len(d) >= 6 else None


def mismo_objeto(a: dict, b: dict) -> bool:
    """Misma clase UNSPSC (6 dígitos); si a alguno le falta, casi las mismas palabras en el objeto."""
    ca, cb = _clase_unspsc(a.get("unspsc")), _clase_unspsc(b.get("unspsc"))
    if ca and cb:
        return ca == cb
    pa, pb = set(_palabras(a.get("descripcion")).split()), set(_palabras(b.get("descripcion")).split())
    return bool(pa and pb) and len(pa & pb) / len(pa | pb) >= 0.6


def fraccionamiento(estado: dict, proyecto: dict, nit: str, valor: int, hoy: date) -> dict | None:
    """¿Este contrato parte una compra? None si no.

    Junta los contratos (no cancelados) que la misma entidad dio a la misma empresa por lo mismo en los
    últimos 30 días. Hay fraccionamiento si ninguno, este incluido, pasa un umbral y juntos sí lo pasan.
    """
    entidad = _entidad(proyecto)
    if not entidad or not nit:
        return None
    otros = []
    for c in estado["contratos"].values():
        if c["estado"] == "CANCELLED" or c["nit"] != nit or c["proyecto_id"] == proyecto.get("proyecto_id"):
            continue
        p = estado["proyectos"].get(c["proyecto_id"]) or {}
        dia = _dia((c.get("adjudicado") or {}).get("creado")) or _dia(c.get("fecha_inicio"))
        if _entidad(p) != entidad or dia is None or abs((hoy - dia).days) > VENTANA_FRACCIONAMIENTO_DIAS:
            continue
        if mismo_objeto(p, proyecto):
            otros.append(c)
    if not otros:
        return None
    piezas = [c["valor"] for c in otros] + [valor]
    total, mayor = sum(piezas), max(piezas)
    obra = str(proyecto.get("tipo_contrato") or "").lower().startswith("obra")
    for codigo, nombre, umbral, solo_obra in UMBRALES_FRACCIONAMIENTO:
        if (obra or not solo_obra) and mayor < umbral <= total:
            return {
                "umbral": codigo,
                "umbral_nombre": nombre,
                "umbral_valor": umbral,
                "valor": valor,
                "total": total,
                "contratos": sorted(c["contrato_id"] for c in otros),
                "ventana_dias": VENTANA_FRACCIONAMIENTO_DIAS,
            }
    return None


def aval_cubre(aval: dict | None, frac: dict) -> bool:
    """El aval vale para los contratos que vio el auditor y hasta el total que avaló."""
    return bool(aval) and set(frac["contratos"]) <= set(aval["contratos"]) and frac["total"] <= aval["total"]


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


# ── Facturas parecidas (cuasi-duplicadas) ─────────────────────────────
TOLERANCIA_PARECIDA = 0.03  # ±3 % en el valor (guía, consulta Q1)
SENALES_PARECIDA = {
    "NUMERO": "el mismo número con otro prefijo o sufijo",
    "ITEMS": "los mismos ítems, cantidades y precios en otro contrato",
    "FECHA": "la misma fecha y casi el mismo valor",
    "OTRA_EMPRESA": "otra empresa presentó una factura con el mismo número, fecha y valor",
}


def nucleo_numero(numero) -> str | None:
    """Los dígitos del número, sin ceros a la izquierda: «FE-0009001-A» y «9001» dan «9001».

    Números consecutivos («FE-1001», «FE-1002») no se parecen: cuotas iguales son normales."""
    n = "".join(re.findall(r"\d+", str(numero or ""))).lstrip("0")
    return n or None


def huella_items(items) -> tuple | None:
    filas = []
    for x in items if isinstance(items, list) else []:
        if isinstance(x, dict):
            filas.append((_palabras(x.get("descripcion")), str(x.get("cantidad")), a_pesos(x.get("precio_unitario"))))
    return tuple(sorted(filas)) or None


def facturas_parecidas(estado: dict, c: dict, factura: dict, valor: int, items) -> list[dict]:
    """Facturas del libro que se parecen a esta sin ser la misma (el duplicado exacto ya bloquea)."""
    nucleo, fecha, huella = nucleo_numero(factura.get("numero")), factura.get("fecha"), huella_items(items)
    out = []
    for otro in estado["contratos"].values():
        for r in (otro.get("revisiones_precio") or {}).values():
            previa = r.get("factura") or {}
            v = valor_factura(r)
            cerca = abs(v - valor) <= TOLERANCIA_PARECIDA * max(v, valor)
            mismo_numero = bool(nucleo) and nucleo_numero(previa.get("numero")) == nucleo
            misma_fecha = bool(fecha) and previa.get("fecha") == fecha
            senales = []
            if otro["nit"] == c["nit"]:
                if cerca and mismo_numero:
                    senales.append("NUMERO")
                # En el mismo contrato, entregas iguales son normales: las limitan el avance y el recibido.
                if huella and otro["contrato_id"] != c["contrato_id"] and huella_items(r.get("items")) == huella:
                    senales.append("ITEMS")
                if cerca and misma_fecha:
                    senales.append("FECHA")
            elif cerca and mismo_numero and misma_fecha:
                senales.append("OTRA_EMPRESA")
            if senales:
                out.append(
                    {
                        "contrato_id": otro["contrato_id"],
                        "revision_id": r["revision_id"],
                        "valor": v,
                        "senales": senales,
                    }
                )
    return out


def texto_parecidas(parecidas: list[dict]) -> str:
    """Sin decir en qué contrato de otra empresa está la otra factura (la empresa también lo lee)."""
    propias = [p for p in parecidas if p["senales"] != ["OTRA_EMPRESA"]]
    if not propias:
        return "Otra empresa presentó una factura con el mismo número, fecha y valor"
    p = propias[0]
    senales = " y ".join(SENALES_PARECIDA[s] for s in p["senales"])
    mas = f" (y {len(parecidas) - 1} más)" if len(parecidas) > 1 else ""
    return f"Se parece a la factura {p['revision_id']} del contrato {p['contrato_id']}{mas}: {senales}"


# ── Emisor de la factura frente a RUES (Croma) ────────────────────────
# Letras sueltas («S.A.S.» queda «s a s») y palabras de la forma societaria, que no distinguen empresas.
_PALABRAS_SOCIEDAD = {"s", "a", "e", "u", "c", "y", "sas", "ltda", "limitada", "eu", "cia", "sociedad", "por"}
_PALABRAS_SOCIEDAD |= {"acciones", "simplificada", "en", "comandita", "de", "la", "el", "los", "las", "and"}


def _tokens_empresa(texto) -> list[str]:
    return [t for t in _palabras(texto).split() if t not in _PALABRAS_SOCIEDAD]


def jaro_winkler(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    rango = max(len(a), len(b)) // 2 - 1
    ma, mb = [False] * len(a), [False] * len(b)
    m = 0
    for i, ch in enumerate(a):
        for j in range(max(0, i - rango), min(len(b), i + rango + 1)):
            if not mb[j] and b[j] == ch:
                ma[i] = mb[j] = True
                m += 1
                break
    if not m:
        return 0.0
    sa = [ch for ch, x in zip(a, ma) if x]
    sb = [ch for ch, x in zip(b, mb) if x]
    t = sum(x != y for x, y in zip(sa, sb)) / 2
    jaro = (m / len(a) + m / len(b) + (m - t) / m) / 3
    prefijo = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        prefijo += 1
    return jaro + prefijo * 0.1 * (1 - jaro)


def nombres_coinciden(a, b) -> bool | None:
    """Razón social de la factura frente a la de RUES, sin «S.A.S.», «Ltda.», puntos ni tildes."""
    ta, tb = _tokens_empresa(a), _tokens_empresa(b)
    if not ta or not tb:
        return None
    if ta == tb:
        return True
    comunes = len(set(ta) & set(tb)) / len(set(ta) | set(tb))
    return comunes >= 0.75 or jaro_winkler(" ".join(ta), " ".join(tb)) >= 0.93


def conciliacion_rues(rues: dict | None, razon_social_factura) -> dict:
    """Matrícula y nombre del emisor en RUES. Al libro va el resultado, no los nombres."""
    base = {"fuente": (rues or {}).get("fuente"), "estado_matricula": None, "activa": None, "nombre_coincide": None}
    if not rues:
        return base | {"estado": INFO, "detalle": "Sin consulta a RUES: la consulta por Croma no está configurada"}
    if not rues.get("encontrado"):
        return base | {"estado": ALERTA, "detalle": "El NIT que factura no aparece en RUES"}
    matricula = str(rues.get("estado_matricula") or "").upper()
    if any(x in matricula for x in ("CANCEL", "INACTIV", "LIQUID", "SUSPEN")):
        activa = False
    else:
        activa = True if "ACTIV" in matricula else None
    nombre = nombres_coinciden(razon_social_factura, rues.get("razon_social"))
    base |= {"estado_matricula": matricula[:40] or None, "activa": activa, "nombre_coincide": nombre}
    if activa is False:
        return base | {
            "estado": BLOQUEO,
            "detalle": f"Matrícula {matricula.lower()} en RUES: una empresa sin matrícula activa no le factura al Estado",
        }
    if nombre is False:
        return base | {
            "estado": ALERTA,
            "detalle": "La razón social de la factura no es la que registra RUES para ese NIT",
        }
    if activa is None:
        return base | {
            "estado": ALERTA,
            "detalle": f"RUES no dice si la matrícula está activa ({matricula or 'sin estado'})",
        }
    if nombre is None:
        return base | {
            "estado": INFO,
            "detalle": "Matrícula activa en RUES; la factura no trae la razón social del emisor",
        }
    return base | {"estado": OK, "detalle": "Matrícula activa en RUES y la razón social de la factura es la registrada"}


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
    parecidas: list[dict] | None = None,
    rues: dict | None = None,
) -> list[dict]:
    """Lista de verificación que queda en el libro con la factura. Cada regla: OK, ALERTA, BLOQUEO o INFO."""
    despues = antes + valor

    def pct(v: int) -> str:
        return f"{v * 100 / valor_contrato:.0f} %" if valor_contrato else "—"

    reglas = [
        ("ARCHIVO_UNICO", "Archivo único", OK, "Su huella SHA-256 no está en ningún otro contrato del libro"),
        ("NO_REPETIDA", "No repetida", OK, "Ni su CUFE ni su número (de la misma empresa) se presentaron antes"),
    ]
    if parecidas is not None:
        reglas.append(
            (
                "PARECIDA",
                "Sin facturas parecidas",
                ALERTA if parecidas else OK,
                texto_parecidas(parecidas)
                if parecidas
                else "Ninguna otra tiene su número con otro prefijo, sus mismos ítems o su fecha y valor",
            )
        )
    estado_dian = dian.get("estado")
    reglas.append(
        (
            "DIAN",
            "DIAN (simulada)",
            {"VALIDADA_DIAN": OK, "RECHAZADA_DIAN": BLOQUEO}.get(estado_dian, ALERTA),
            dian.get("motivo") or "CUFE, emisor, comprador y total cuadran",
        )
    )
    if rues is not None:
        reglas.append(("RUES", "Emisor en RUES (Croma)", rues["estado"], rues["detalle"]))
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
