"""Tablero del Estado: una sola vista corta de la plata, las prioridades, los proyectos, los
proveedores y los pagos pendientes, para Gobierno territorial y Nación.

Funciones puras sobre lo que ya calcula el libro mayor (`cupos_libro.construir_vista` y el
estado reconstruido) y la PMO (`pmo.indicadores`): no escriben eventos ni tocan la red.

La prioridad de cada rubro es la del motor difuso (`budget_engine.evaluar_prioridad`). Aquí
se presenta como **completitud**: lo comprometido frente a la necesidad de la fase
(completitud = 1 - brecha relativa). Para que se vea cómo decide el motor, cada rubro trae
su curva: el puntaje que tendría con la misma urgencia, severidad y vulnerabilidad si su
completitud fuera 0 %, 5 %, … 100 %. A más completitud, menos prioridad y menos plata nueva.

Los documentos de la postulación (RUT, Cámara de Comercio) y el estado de la consulta de
listas llegan aparte, en `expedientes` (NIT -> resumen sin rutas, contactos ni representantes).
"""

from __future__ import annotations

from datetime import date

from backend.services import budget_engine as be
from backend.services import pmo
from backend.services.cupos_libro import TIPOS_DOCUMENTO

# Cómo se nombran en pantalla los conjuntos de la brecha, dichos como completitud.
COMPLETITUD_DE_BRECHA = {"alta": "le falta mucho", "media": "va a medias", "baja": "casi completo"}
ETIQUETA_0_100 = {
    "urgencia": {"baja": "baja", "media": "media", "alta": "crítica"},
    "severidad": {"baja": "leve", "media": "severa", "alta": "colapso"},
    "vulnerabilidad": {"baja": "baja", "media": "media", "alta": "alta"},
}
PASO_CURVA = 5  # puntos de completitud entre dos puntos de la curva

# Lo que debe tener cada proveedor. Los de contrato solo cuentan si tiene un contrato.
DOCS_POSTULACION = (("rut", "RUT"), ("camara_comercio", "Cámara de Comercio"))
DOCS_CONTRATO = ("POLIZA", "ACTA_INICIO")
ORDEN_SEMAFORO_PMO = {"ATRASADO": 0, "EN_RIESGO": 1, "AL_DIA": 2, "FINALIZADO": 3}
ORDEN_SARLAFT = {"HARD_BLOCK": 0, "SOFT_ALERT_AUDIT": 1, None: 2, "PASS": 3}


def _dia(iso: str | None) -> date | None:
    return date.fromisoformat(iso[:10]) if iso else None


def _coma(x: float) -> str:
    return f"{x:g}".replace(".", ",")


def _pct(parte: float, total: float) -> float:
    return round(100.0 * parte / total, 2) if total else 0.0


# ── Prioridades: el motor difuso contado como completitud ────────────
def _mayor(conjuntos: dict[str, float]) -> str:
    return max(conjuntos, key=lambda k: conjuntos[k])


def curva_prioridad(urgencia: float, severidad: float, vulnerabilidad: float) -> list[list[float]]:
    """[[completitud %, puntaje], …] de 0 a 100 %, con las demás entradas fijas."""
    return [
        [c, be.evaluar_prioridad(1 - c / 100, urgencia, severidad, vulnerabilidad)["puntaje"]]
        for c in range(0, 101, PASO_CURVA)
    ]


def _variables(v: dict) -> dict:
    """Urgencia, severidad y vulnerabilidad con la etiqueta del conjunto donde más pesan."""
    salida = {}
    for var in ("urgencia", "severidad", "vulnerabilidad"):
        x = float(v[var])
        salida[var] = {"valor": x, "nivel": ETIQUETA_0_100[var][_mayor(be.conjuntos(x, be.CORTES_0_100))]}
    return salida


def _motivo(r: dict, completitud: float, prioridad: dict, variables: dict) -> str:
    if prioridad.get("cubierta"):
        return f"Necesidad de la fase cubierta ({_coma(completitud)} %): ya no compite por plata nueva."
    regla = max(prioridad["reglas"], key=lambda x: (x["activacion"], x["salida"]))
    return (
        f"Completitud {_coma(completitud)} % y urgencia {variables['urgencia']['nivel']}: "
        f"pesa más la regla {regla['codigo']} «{regla['texto']}»."
    )


def prioridades(vista: dict) -> dict:
    """Rubros de mayor a menor prioridad difusa, con el porqué y la curva de cada uno."""
    filas = []
    for r in vista["rubros"]:
        prioridad = r["prioridad"]
        completitud = round(100 * (1 - prioridad["entradas"]["brecha_relativa"]), 1)
        variables = _variables(r["variables"])
        pert = prioridad.get("pertenencias", {}).get("brecha") or {}
        filas.append(
            {
                "rubro_id": r["rubro_id"],
                "nombre": r["nombre"],
                "completitud_pct": completitud,
                "necesidad": r["necesidad"],
                "necesidad_fase": r["necesidad_fase"],
                "comprometido": r["obligado"],
                "falta": max(0, r["necesidad_fase"] - r["obligado"]),
                "puntaje": prioridad["puntaje"],
                "banda": prioridad["banda"],
                "cubierta": bool(prioridad.get("cubierta")),
                "motivo": _motivo(r, completitud, prioridad, variables),
                "variables": variables,
                "variables_estimadas": r["variables"].get("estimadas"),
                # Pertenencia de la completitud a cada conjunto (la brecha leída al revés), de menos a más completo
                "completitud_conjuntos": [
                    [nombre, pert.get(k, 0.0) if pert else float(k == "baja")]
                    for k, nombre in COMPLETITUD_DE_BRECHA.items()
                ],
                "reglas": sorted(prioridad["reglas"], key=lambda x: -x["activacion"]),
                "curva": curva_prioridad(
                    r["variables"]["urgencia"], r["variables"]["severidad"], r["variables"]["vulnerabilidad"]
                ),
                "tope": r["vigente"]["tope"],
                "disponible": r["vigente"]["disponible"],
                "deficit": r["vigente"]["deficit"],
                "estado": r["vigente"]["estado"],
                "plata_nueva": r["propuesta"]["agregado"],
                "plata_nueva_pct": r["propuesta"]["pct_plata_libre"],
                "proyectos": r["proyectos"]["n"],
            }
        )
    filas.sort(key=lambda x: (-x["puntaje"], x["completitud_pct"], x["rubro_id"]))
    a, b, c, d = be.CORTES_BRECHA
    return {
        "rubros": filas,
        "bolsa_libre": vista["totales"]["bolsa_libre"],
        "bandas": [{"banda": n, "desde": m} for n, m in be.BANDAS],
        # Cortes de la brecha pasados a completitud (%): dónde empieza y termina cada conjunto
        # En lista y en orden: jsonify ordenaría las llaves de un dict
        "conjuntos_completitud": [
            ["le falta mucho", [0, round(100 * (1 - d)), round(100 * (1 - c))]],
            ["va a medias", [round(100 * (1 - d)), round(100 * (1 - c)), round(100 * (1 - b)), round(100 * (1 - a))]],
            ["casi completo", [round(100 * (1 - b)), round(100 * (1 - a)), 100]],
        ],
        "exponente": vista["parametros"].get("exponente", 1),
        "recalculo": vista["recalculo"],
    }


# ── Contratos, pagos y proveedores ───────────────────────────────────
def _proyecto_corto(estado: dict, proyecto_id: str) -> dict:
    p = estado["proyectos"].get(proyecto_id) or {}
    return {
        "proyecto_id": proyecto_id,
        "referencia": p.get("referencia"),
        "entidad": p.get("entidad"),
        "municipio": p.get("municipio_nombre"),
        "departamento": p.get("departamento"),
        "rubro_id": p.get("rubro_id"),
        "descripcion": (p.get("descripcion") or "")[:160],
    }


def _ultima_aprobacion(c: dict) -> str | None:
    fechas = [a["auditoria"]["creado"] for a in c["avances"].values() if a["estado"] == "APROBADO" and a["auditoria"]]
    return max(fechas) if fechas else None


def facturas_por_pagar(estado: dict, indicadores: dict[str, dict], hoy: date) -> dict:
    """Contratos con avance aprobado sin pagar o con una factura cargada después del último pago.

    Se paga lo aprobado **y** recibido (constancia de recibido): lo aprobado que la entidad todavía no
    confirma recibido queda bloqueado con motivo SIN_RECIBIDO.
    """
    filas = []
    for c in estado["contratos"].values():
        if c["estado"] in pmo.FINALES:
            continue
        ind = indicadores[c["contrato_id"]]
        # Orden del libro (seq), no la hora: un pago y una factura pueden caer en el mismo segundo
        ultimo_pago = max((x["seq"] for x in c["pagos"]), default=0)
        nuevas = [d for d in c["documentos"] if d["tipo_documento"] == "FACTURA" and d["seq"] > ultimo_pago]
        saldo = ind["saldo_por_pagar"]
        sin_recibido = ind.get("sin_recibido", 0)
        if saldo <= 0 and not nuevas and not sin_recibido:
            continue
        if saldo > 0 or sin_recibido:
            desde = _ultima_aprobacion(c)
        else:
            desde = max(d["creado"] for d in nuevas)
        filas.append(
            {
                "contrato_id": c["contrato_id"],
                "razon_social": c["razon_social"],
                "proyecto": _proyecto_corto(estado, c["proyecto_id"]),
                "monto": saldo,
                "factura": bool(nuevas),
                "facturas_hash": [d["hash"] for d in nuevas],
                "desde": desde,
                "dias": (hoy - _dia(desde)).days if desde else 0,
                # Factura sin avance aprobado, o avance aprobado sin recibido: todavía no se puede pagar
                "bloqueada": saldo <= 0,
                "motivo": None if saldo > 0 else ("SIN_RECIBIDO" if sin_recibido else "SIN_AVANCE"),
                "sin_recibido": sin_recibido,
            }
        )
    filas.sort(key=lambda x: (x["bloqueada"], -x["dias"], -x["monto"]))
    pagables = [x for x in filas if not x["bloqueada"]]
    return {
        "total": sum(x["monto"] for x in pagables),
        "n": len(pagables),
        "sin_factura": sum(1 for x in pagables if not x["factura"]),
        "bloqueadas": sum(1 for x in filas if x["bloqueada"]),
        "sin_recibido": sum(x["sin_recibido"] for x in filas),
        "lista": filas,
    }


def _fila_contrato(estado: dict, c: dict, ind: dict) -> dict:
    return {
        "contrato_id": c["contrato_id"],
        "razon_social": c["razon_social"],
        "proyecto": _proyecto_corto(estado, c["proyecto_id"]),
        "estado": c["estado"],
        **{
            k: ind[k]
            for k in (
                "valor",
                "pagado",
                "saldo_por_pagar",
                "pct_fisico",
                "pct_planeado",
                "pct_financiero",
                "spi",
                "atraso_dias",
                "dias_restantes",
                "semaforo",
            )
        },
        "alerta": (ind["alertas"] or [None])[0],
        "fecha_fin": c["fecha_fin"],
    }


def _sin_contrato(estado: dict, proyecto: dict) -> bool:
    """El proceso no tiene un contrato vigente (nunca lo tuvo o se canceló)."""
    actual = estado["contratos"].get(proyecto.get("contrato_id") or "")
    return not actual or actual["estado"] == "CANCELLED"


def proyectos(estado: dict, indicadores: dict[str, dict], limite: int) -> dict:
    contratos = list(estado["contratos"].values())
    vivos = [c for c in contratos if c["estado"] not in pmo.FINALES]
    por_adjudicar = sum(1 for p in estado["proyectos"].values() if p.get("postulantes") and _sin_contrato(estado, p))
    con_contrato = {c["proyecto_id"] for c in contratos if c["estado"] != "CANCELLED"}
    abiertos = [p for p in estado["proyectos"].values() if p.get("abierto") and p["proyecto_id"] not in con_contrato]
    atencion = sorted(
        vivos,
        key=lambda c: (
            ORDEN_SEMAFORO_PMO.get(indicadores[c["contrato_id"]]["semaforo"], 9),
            -indicadores[c["contrato_id"]]["atraso_dias"],
            c["fecha_fin"],
        ),
    )
    cartera = pmo.cartera(contratos) if contratos else None
    return {
        "secop": len(estado["proyectos"]),
        "abiertos": len(abiertos),
        "precio_base_abiertos": sum(p.get("precio_base") or 0 for p in abiertos),
        "por_adjudicar": por_adjudicar,
        "en_ejecucion": len(vivos),
        "finalizados": sum(1 for c in contratos if c["estado"] == "CLOSED"),
        "por_semaforo": (cartera or {}).get("por_semaforo", {}),
        "pct_fisico": (cartera or {}).get("pct_fisico", 0),
        "pct_financiero": (cartera or {}).get("pct_financiero", 0),
        "spi": (cartera or {}).get("spi"),
        "atencion": [_fila_contrato(estado, c, indicadores[c["contrato_id"]]) for c in atencion[:limite]],
        "mas": max(0, len(atencion) - limite),
    }


def _expediente(nit: str, estado: dict, exp: dict | None, contratos: list[dict]) -> dict:
    reg = estado["proveedores"].get(nit) or {}
    exp = exp or {}
    docs_post = exp.get("documentos") or {}
    tipos_contrato: dict[str, int] = {}
    documentos_contrato = []
    for c in contratos:
        for d in c["documentos"]:
            tipos_contrato[d["tipo_documento"]] = tipos_contrato.get(d["tipo_documento"], 0) + 1
            documentos_contrato.append(
                {
                    "hash": d["hash"],
                    "contrato_id": c["contrato_id"],
                    "tipo": d["tipo_documento"],
                    "tipo_nombre": TIPOS_DOCUMENTO.get(d["tipo_documento"], d["tipo_documento"]),
                    "creado": d["creado"],
                }
            )
    sarlaft_hecho = bool(reg.get("evaluado")) or exp.get("consulta") == "done"
    lista = [{"clave": k, "nombre": n, "tiene": k in docs_post} for k, n in DOCS_POSTULACION]
    lista.append({"clave": "sarlaft", "nombre": "Listas SARLAFT", "tiene": sarlaft_hecho})
    if contratos:
        lista += [
            {"clave": t, "nombre": TIPOS_DOCUMENTO[t], "tiene": tipos_contrato.get(t, 0) > 0} for t in DOCS_CONTRATO
        ]
    vivos = [c for c in contratos if c["estado"] not in pmo.FINALES]
    return {
        "nit": nit,
        "razon_social": exp.get("razon_social")
        or next((c["razon_social"] for c in contratos), None)
        or reg.get("razon_social")
        or nit,
        "postulacion": exp.get("estado"),
        "sarlaft": {
            "semaforo": reg.get("semaforo"),
            "riesgo": reg.get("riesgo"),
            "habilitado": reg.get("habilitado"),
            "hallazgos": len(reg.get("hallazgos") or []),
            "evaluado": (reg.get("evaluado") or {}).get("creado"),
            "consulta": exp.get("consulta"),
            "evidence_hash": reg.get("evidence_hash"),
        },
        "documentos": lista,
        "completitud_documental": _pct(sum(1 for x in lista if x["tiene"]), len(lista)),
        "documentos_contrato": sorted(documentos_contrato, key=lambda d: d["creado"], reverse=True),
        "por_tipo": {TIPOS_DOCUMENTO.get(k, k): v for k, v in sorted(tipos_contrato.items())},
        "postulaciones": len(reg.get("postulaciones") or []),
        "contratos": len(vivos),
        "valor_contratado": sum(c["valor"] for c in vivos),
    }


def proveedores(estado: dict, expedientes: dict[str, dict]) -> dict:
    por_nit: dict[str, list[dict]] = {}
    for c in estado["contratos"].values():
        if c["estado"] != "CANCELLED":
            por_nit.setdefault(c["nit"], []).append(c)
    nits = set(estado["proveedores"]) | set(por_nit) | {n for n in expedientes if n}
    filas = [_expediente(n, estado, expedientes.get(n), por_nit.get(n, [])) for n in nits]
    filas.sort(
        key=lambda x: (
            ORDEN_SARLAFT.get(x["sarlaft"]["semaforo"], 2),
            -x["contratos"],
            x["completitud_documental"],
            -x["valor_contratado"],
            x["razon_social"],
        )
    )
    semaforos: dict[str, int] = {}
    for x in filas:
        clave = x["sarlaft"]["semaforo"] or "PENDIENTE"
        semaforos[clave] = semaforos.get(clave, 0) + 1
    return {
        "n": len(filas),
        "por_semaforo": semaforos,
        "con_contrato": sum(1 for x in filas if x["contratos"]),
        "documentos_completos": sum(1 for x in filas if x["completitud_documental"] >= 100),
        "lista": filas,
    }


# ── Plata y alertas ──────────────────────────────────────────────────
def recursos(vista: dict, contratos: list[dict]) -> dict:
    t = vista["totales"]
    pagado = sum(c["pagado"] for c in contratos)
    vivos = [c for c in contratos if c["estado"] not in pmo.FINALES]
    total = t["total"]
    comprometido_sin_pagar = max(0, t["obligado"] - pagado)
    partes = {
        "pagado": pagado,
        "comprometido": comprometido_sin_pagar,
        "disponible": t["disponible"],
        "reserva": t["reserva_vigente"],
    }
    resto = max(0, total - sum(partes.values()))
    return {
        "total": total,
        "necesidad": t["necesidad"],
        "comprometido": t["obligado"],
        "contratado": sum(c["valor"] for c in vivos),
        "pagado": pagado,
        "disponible": t["disponible"],
        "deficit": t["deficit"],
        "reserva": t["reserva_vigente"],
        "completitud_pct": t["cobertura_pct"],
        "pct_pagado": _pct(pagado, total),
        "falta_para_necesidad": max(0, t["necesidad"] - total),
        # Barra: en qué está cada peso del presupuesto (suma `total` salvo déficit)
        "barra": [{"clave": k, "monto": v, "pct": _pct(v, max(total, 1))} for k, v in partes.items()]
        + ([{"clave": "otro", "monto": resto, "pct": _pct(resto, max(total, 1))}] if resto else []),
        "aportantes": len(vista["actores"]),
    }


def alertas(prio: dict, proy: dict, facturas: dict, prov: dict, estado: dict) -> list[dict]:
    salida = []
    sem = proy["por_semaforo"]
    if sem.get("ATRASADO"):
        salida.append({"nivel": "mal", "texto": f"{sem['ATRASADO']} contrato(s) atrasado(s)", "ir": "proyectos"})
    por_auditar = sum(
        1 for c in estado["contratos"].values() for a in c["avances"].values() if a["estado"] == "EN_REVISION"
    )
    if por_auditar:
        salida.append({"nivel": "aviso", "texto": f"{por_auditar} avance(s) esperando auditoría", "ir": "ejecucion"})
    cierres = sum(1 for c in estado["contratos"].values() if (c.get("cierre") or {}).get("estado") == "SOLICITADO")
    if cierres:
        salida.append({"nivel": "aviso", "texto": f"{cierres} cierre(s) por revisar", "ir": "ejecucion"})
    if facturas["n"]:
        salida.append({"nivel": "aviso", "texto": f"{facturas['n']} pago(s) pendiente(s)", "ir": "facturas"})
    bloqueados = prov["por_semaforo"].get("HARD_BLOCK", 0)
    if bloqueados:
        salida.append({"nivel": "mal", "texto": f"{bloqueados} proveedor(es) bloqueado(s) en listas", "ir": "proveedores"})
    for r in prio["rubros"]:
        if r["estado"] == be.FROZEN_DEFICIT:
            salida.append({"nivel": "mal", "texto": f"{r['nombre']}: en déficit", "ir": "prioridades"})
        elif r["estado"] == be.BLOCKED_CAP and not r["cubierta"]:
            salida.append({"nivel": "aviso", "texto": f"{r['nombre']}: cupo lleno", "ir": "prioridades"})
    if prio["recalculo"]["sugerido"]:
        salida.append({"nivel": "info", "texto": "El motor sugiere revisar los topes", "ir": "prioridades"})
    por_avalar = sum(
        1
        for p in estado["proyectos"].values()
        if _sin_contrato(estado, p)
        for x in p.get("postulantes") or []
        if (estado["proveedores"].get(x["nit"]) or {}).get("semaforo") == "SOFT_ALERT_AUDIT" and not x.get("aval")
    )
    if por_avalar:
        salida.append({"nivel": "aviso", "texto": f"{por_avalar} postulación(es) esperando el aval del auditor", "ir": "ejecucion"})
    if proy["por_adjudicar"]:
        salida.append({"nivel": "info", "texto": f"{proy['por_adjudicar']} proceso(s) con postulantes por adjudicar", "ir": "ejecucion"})
    return salida


def tablero(vista: dict, estado: dict, expedientes: dict[str, dict] | None = None, hoy: date | None = None, limite: int = 5) -> dict:
    """Todo el tablero. `vista` = `construir_vista(estado)`; `expedientes` = NIT -> postulación resumida."""
    hoy = hoy or pmo.hoy_colombia()
    contratos = list(estado["contratos"].values())
    indicadores = {c["contrato_id"]: pmo.indicadores(c, hoy) for c in contratos}
    prio = prioridades(vista)
    proy = proyectos(estado, indicadores, limite)
    fact = facturas_por_pagar(estado, indicadores, hoy)
    prov = proveedores(estado, expedientes or {})
    return {
        "libro": vista["libro"],
        "version": vista["version"],
        "hash_cabeza": vista["hash_cabeza"],
        "simulado": vista["simulado"],
        "hoy": hoy.isoformat(),
        "recursos": recursos(vista, contratos),
        "prioridades": prio,
        "proyectos": proy,
        "proveedores": prov,
        "facturas": fact,
        "alertas": alertas(prio, proy, fact, prov, estado),
    }
