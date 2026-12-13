"""Conciliación del gasto: contratado, facturado, recibido y pagado cuadran entre sí y con el cupo.

El reto pide un cuadre permanente: lo facturado no pasa lo asignado, ni lo asignado el tope, y cualquier
diferencia salta como alerta (guía §4.3 y el cuadre en vivo de §7.1). El libro ya bloquea lo que no puede
pasar; la conciliación recorre su estado y muestra lo que no cuadra o sigue pendiente:

- **por rubro:** tope, cupo asignado, contratado, facturado, recibido y pagado;
- **por contrato:** el cupo reservado frente al valor, lo pagado frente a lo facturado, lo aprobado y
  lo recibido, y las facturas con alerta (parecidas a otra o con un emisor que no cuadra con RUES);
- **por factura:** su número, valor, DIAN simulada, RUES (consultado por Croma) y si se parece a otra.

Funciones puras sobre el estado del libro (`cupos_libro`).
"""

from __future__ import annotations

from backend.services import integridad as ig
from backend.services import pmo

BLOQUEO, ALERTA, INFO = ig.BLOQUEO, ig.ALERTA, ig.INFO
_ORDEN = {BLOQUEO: 0, ALERTA: 1, INFO: 2}

# Qué se compara y qué significa cuando no cuadra. ALERTA: no debería pasar o pide revisión;
# INFO: pendiente normal del flujo (se cobra antes de recibir, se recibe antes de facturar).
DIFERENCIAS = {
    "ASIGNADO_SOBRE_TOPE": (ALERTA, "Asignado por encima del tope del rubro"),
    "FACTURADO_SOBRE_ASIGNADO": (ALERTA, "Facturado por encima de lo asignado al rubro"),
    "RESERVA_DISTINTA": (ALERTA, "El cupo reservado no es el valor del contrato"),
    "CIERRE_DISTINTO": (ALERTA, "El cierre no liberó lo que no se pagó"),
    "FACTURADO_SOBRE_CONTRATO": (BLOQUEO, "Facturado por encima del contrato"),
    "PAGADO_SIN_FACTURA": (ALERTA, "Pagado por encima de lo facturado"),
    "PAGADO_SIN_RECIBIDO": (ALERTA, "Pagado por encima de lo recibido"),
    "PAGADO_SIN_AVANCE": (ALERTA, "Pagado por encima del avance aprobado"),
    "FACTURA_PARECIDA": (ALERTA, "Factura parecida a otra del libro"),
    "EMISOR_RUES": (ALERTA, "Emisor que no cuadra con RUES"),
    "FACTURA_POR_REVISAR": (INFO, "Facturas que esperan al auditor"),
    "FACTURADO_POR_RECIBIR": (INFO, "Facturado que aún no se recibe"),
    "RECIBIDO_SIN_FACTURA": (INFO, "Recibido que aún no se factura"),
}
LIMITE_FACTURAS = 200


def _dif(codigo: str, texto: str, monto: int | None = None, **donde) -> dict:
    nivel, nombre = DIFERENCIAS[codigo]
    return {"codigo": codigo, "nivel": nivel, "nombre": nombre, "texto": texto, "monto": monto, **donde}


def _p(v: int | None) -> str:
    return ig._pesos(int(v or 0))


def contrato(estado: dict, c: dict) -> dict:
    """Cuadre de un contrato: sus montos y lo que no cuadra."""
    a = estado["asignaciones"].get(c.get("asignacion_id") or "") or {}
    valor, pagado = c["valor"], c["pagado"]
    facturado, recibido, aprobado = ig.facturado(c), ig.recibido(c), pmo.valor_aprobado(c)
    revisiones = sorted((c.get("revisiones_precio") or {}).values(), key=lambda r: r["revision_id"])
    cid = c["contrato_id"]
    difs = []
    if c["estado"] in ig.ABIERTOS and a and a.get("monto") != valor:
        difs.append(
            _dif(
                "RESERVA_DISTINTA",
                f"Cupo reservado {_p(a.get('monto'))} y contrato de {_p(valor)}",
                abs((a.get("monto") or 0) - valor),
            )
        )
    if c["estado"] == "CLOSED" and a and a.get("monto_final") not in (None, pagado):
        difs.append(
            _dif(
                "CIERRE_DISTINTO",
                f"Cerrado con {_p(a.get('monto_final'))} en el cupo y {_p(pagado)} pagado",
                abs(a["monto_final"] - pagado),
            )
        )
    if facturado > valor:
        difs.append(
            _dif(
                "FACTURADO_SOBRE_CONTRATO",
                f"Facturado {_p(facturado)} en un contrato de {_p(valor)}",
                facturado - valor,
            )
        )
    if pagado > facturado:
        difs.append(_dif("PAGADO_SIN_FACTURA", f"Pagado {_p(pagado)} y facturado {_p(facturado)}", pagado - facturado))
    if pagado > recibido:
        difs.append(
            _dif(
                "PAGADO_SIN_RECIBIDO",
                f"Pagado {_p(pagado)} y recibido {_p(recibido)}: lo pagado antes de la constancia de recibido "
                "o sin ella",
                pagado - recibido,
            )
        )
    if pagado > aprobado:
        difs.append(
            _dif("PAGADO_SIN_AVANCE", f"Pagado {_p(pagado)} y avance aprobado {_p(aprobado)}", pagado - aprobado)
        )
    for r in revisiones:
        if not ig.cuenta(r):
            continue  # bloqueada o rechazada: no cuenta ni se paga
        if r.get("parecidas"):
            difs.append(
                _dif(
                    "FACTURA_PARECIDA",
                    f"{r['revision_id']}: {ig.texto_parecidas(r['parecidas'])}",
                    ig.valor_factura(r),
                    revision_id=r["revision_id"],
                )
            )
        rues = r.get("rues") or {}
        if rues.get("estado") == ALERTA:
            difs.append(
                _dif(
                    "EMISOR_RUES",
                    f"{r['revision_id']}: "
                    + (
                        "la razón social de la factura no es la que registra RUES"
                        if rues.get("nombre_coincide") is False
                        else "RUES no confirma que la matrícula del emisor esté activa"
                    ),
                    ig.valor_factura(r),
                    revision_id=r["revision_id"],
                )
            )
    por_revisar = [r for r in revisiones if r["semaforo"] in ("SOFT_ALERT_AUDIT", "HARD_BLOCK") and not r.get("aval")]
    if por_revisar:
        difs.append(
            _dif(
                "FACTURA_POR_REVISAR",
                f"{len(por_revisar)} factura(s) con alerta esperan la decisión del auditor: "
                + ", ".join(r["revision_id"] for r in por_revisar),
                sum(ig.valor_factura(r) for r in por_revisar),
            )
        )
    if facturado > recibido:
        difs.append(
            _dif(
                "FACTURADO_POR_RECIBIR",
                f"Facturado {_p(facturado)} y recibido {_p(recibido)}: se paga a medida que se reciba",
                facturado - recibido,
            )
        )
    if recibido > facturado:
        difs.append(
            _dif("RECIBIDO_SIN_FACTURA", f"Recibido {_p(recibido)} y facturado {_p(facturado)}", recibido - facturado)
        )
    for d in difs:
        d["contrato_id"] = cid
    difs.sort(key=lambda d: (_ORDEN[d["nivel"]], -(d["monto"] or 0)))
    return {
        "contrato_id": cid,
        "proyecto_id": c["proyecto_id"],
        "razon_social": c.get("razon_social"),
        "rubro_id": a.get("rubro_id"),
        "estado": c["estado"],
        "valor": valor,
        "reservado": a.get("monto") if c["estado"] in ig.ABIERTOS else a.get("monto_final"),
        "facturado": facturado,
        "aprobado": aprobado,
        "recibido": recibido,
        "pagado": pagado,
        "cuadra": not any(d["nivel"] in (BLOQUEO, ALERTA) for d in difs),
        "diferencias": difs,
    }


def _factura(c: dict, r: dict) -> dict:
    f = r.get("factura") or {}
    rues = r.get("rues") or {}
    return {
        "contrato_id": c["contrato_id"],
        "revision_id": r["revision_id"],
        "numero": f.get("numero"),
        "fecha": f.get("fecha"),
        "valor": ig.valor_factura(r),
        "semaforo": r["semaforo"],
        "dian": (r.get("dian") or {}).get("estado"),
        "rues": rues.get("estado"),
        "rues_fuente": rues.get("fuente"),
        "parecidas": [
            {
                **{k: p[k] for k in ("contrato_id", "revision_id")},
                "senales": [ig.SENALES_PARECIDA[s] for s in p["senales"]],
            }
            for p in r.get("parecidas") or []
        ],
        "aval": (r.get("aval") or {}).get("decision"),
        "cuenta": ig.cuenta(r),
        "pagado": ig.pagado_con(c, r["documento"]),
        "seq": r.get("seq"),
    }


def conciliar(estado: dict, vigentes: dict, visible=lambda c: True) -> dict:
    """Conciliación de todo el libro (o de los contratos que `visible` deja ver)."""
    contratos = [c for c in estado["contratos"].values() if visible(c)]
    filas = sorted((contrato(estado, c) for c in contratos), key=lambda f: f["contrato_id"])
    sumas: dict[str, dict] = {}
    for f in filas:
        s = sumas.setdefault(f["rubro_id"], dict.fromkeys(("contratado", "facturado", "recibido", "pagado"), 0))
        if f["estado"] != "CANCELLED":
            s["contratado"] += f["valor"]
        for k in ("facturado", "recibido", "pagado"):
            s[k] += f[k]
    rubros, difs_rubro = [], []
    for k in estado["orden"]:
        r, v = estado["rubros"][k], vigentes["rubros"][k]
        s = sumas.get(k) or dict.fromkeys(("contratado", "facturado", "recibido", "pagado"), 0)
        tope, asignado = v["tope"], r["obligado"]
        difs = []
        if asignado > tope:
            difs.append(
                _dif(
                    "ASIGNADO_SOBRE_TOPE", f"{r['nombre']}: asignado {_p(asignado)} y tope {_p(tope)}", asignado - tope
                )
            )
        if s["facturado"] > asignado:
            difs.append(
                _dif(
                    "FACTURADO_SOBRE_ASIGNADO",
                    f"{r['nombre']}: facturado {_p(s['facturado'])} y asignado {_p(asignado)}",
                    s["facturado"] - asignado,
                )
            )
        for d in difs:
            d["rubro_id"] = k
        difs_rubro += difs
        if not (asignado or s["contratado"] or s["facturado"] or s["pagado"] or tope):
            continue
        rubros.append(
            {
                "rubro_id": k,
                "nombre": r["nombre"],
                "tope": tope,
                "asignado": asignado,
                **s,
                "cuadra": not difs,
                "diferencias": difs,
            }
        )
    diferencias = difs_rubro + [d for f in filas for d in f["diferencias"]]
    diferencias.sort(key=lambda d: (_ORDEN[d["nivel"]], -(d["monto"] or 0)))
    facturas = sorted(
        (_factura(c, r) for c in contratos for r in (c.get("revisiones_precio") or {}).values()),
        key=lambda x: -(x["seq"] or 0),
    )[:LIMITE_FACTURAS]
    totales = {k: sum(f[k] or 0 for f in filas) for k in ("valor", "facturado", "aprobado", "recibido", "pagado")}
    totales["reservado"] = sum(f["reservado"] or 0 for f in filas)
    return {
        "resumen": {
            "contratos": len(filas),
            "cuadran": sum(f["cuadra"] for f in filas),
            "alertas": sum(d["nivel"] in (BLOQUEO, ALERTA) for d in diferencias),
            "pendientes": sum(d["nivel"] == INFO for d in diferencias),
            "rubros_con_diferencia": sum(not r["cuadra"] for r in rubros),
            "totales": totales,
        },
        "rubros": rubros,
        "contratos": filas,
        "diferencias": diferencias,
        "facturas": facturas,
        "reglas": {k: n for k, (_, n) in DIFERENCIAS.items()},
    }
