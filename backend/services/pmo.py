"""PMO de cada contrato: presupuesto, consumo, avance contra lo planeado y alertas.

Todo sale del libro mayor (`cupos_libro`): el valor, el plazo y los hitos de la adjudicación,
el avance que aprobó la auditoría y los pagos registrados. Nada se estima por fuera.

- **Avance físico** = Σ peso del hito × % aprobado del hito. Lo reportado sin auditar no cuenta.
- **Avance planeado** a una fecha: se interpola entre las fechas de los hitos (curva S por tramos).
- **Valor ganado** (EV) = valor del contrato × avance físico; **planeado** (PV) = valor × avance planeado.
- **SPI** = EV / PV (gestión del valor ganado). 1 es ir al día; menos de 1, ir atrasado.
- **Consumo** = lo pagado. Nunca pasa de lo ganado: el libro no deja pagar lo no auditado.
- **Atraso** = días desde que el plan llegó al avance que hoy está aprobado.
- **Gastado** = lo que la empresa reporta que lleva gastado, con soporte. Es su palabra, no un pago:
  se compara con lo aprobado y lo pagado para ver si va financiando la obra o si hay sobrecosto.
- **Cronograma (Gantt)**: los hitos van uno detrás de otro; cada uno empieza cuando vence el anterior.
- **Facturado** = lo que suman las facturas que pasaron el validador (sin las bloqueadas o rechazadas).
- **Recibido** = lo que la entidad confirma recibido con constancia (acta o fotos y ubicación), firmada
  por alguien que no adjudicó el contrato. **Se paga lo menor entre lo aprobado y lo recibido**, menos
  lo pagado (cruce de tres vías de la guía, §4.3).
  Se compara con el avance reportado: facturar por delante de la obra es una alerta.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from itertools import pairwise

from backend.services import integridad as ig

HORA_COLOMBIA = timezone(timedelta(hours=-5))
# Semáforo del contrato según el SPI (umbrales de esta plataforma, a la vista en la pantalla).
SPI_AL_DIA = 0.9
SPI_EN_RIESGO = 0.7
# Días sin reporte de estado de la empresa a partir de los cuales se avisa.
DIAS_SIN_ESTADO = 15
# Puntos de diferencia entre el avance que estima la empresa y el aprobado para avisar.
BRECHA_ESTIMADO = 20
FINALES = ("CLOSED", "CANCELLED")


def hoy_colombia() -> date:
    return datetime.now(HORA_COLOMBIA).date()


def _dia(iso) -> date:
    return date.fromisoformat(str(iso)[:10])


def pct_fisico(c: dict) -> float:
    """Avance físico aprobado del contrato, de 0 a 100."""
    return round(sum(h["peso"] * h["pct_aprobado"] for h in c["hitos"]) / 100, 2)


def valor_aprobado(c: dict) -> int:
    """Lo que vale el avance aprobado, en pesos (redondeado hacia abajo)."""
    return c["valor"] * sum(h["peso"] * h["pct_aprobado"] for h in c["hitos"]) // 10_000


def _pct_reportado_por_hito(c: dict) -> dict[str, int]:
    por_hito = {h["hito_id"]: h["pct_aprobado"] for h in c["hitos"]}
    for a in c["avances"].values():
        if a["estado"] == "EN_REVISION":
            por_hito[a["hito_id"]] = max(por_hito[a["hito_id"]], a["pct"])
    return por_hito


def pct_reportado(c: dict) -> float:
    """Avance si se aprobara todo lo que la empresa tiene en revisión."""
    por_hito = _pct_reportado_por_hito(c)
    return round(sum(h["peso"] * por_hito[h["hito_id"]] for h in c["hitos"]) / 100, 2)


def valor_reportado(c: dict) -> int:
    """Lo que vale el avance si se aprobara todo lo que está en revisión, en pesos (hacia abajo)."""
    por_hito = _pct_reportado_por_hito(c)
    return c["valor"] * sum(h["peso"] * por_hito[h["hito_id"]] for h in c["hitos"]) // 10_000


def plan(c: dict) -> list[tuple[date, float]]:
    """Puntos de la curva planeada: (fecha, % acumulado) desde el inicio hasta el último hito."""
    puntos, acumulado = [(_dia(c["fecha_inicio"]), 0.0)], 0
    for h in c["hitos"]:
        acumulado += h["peso"]
        puntos.append((_dia(h["fecha"]), float(acumulado)))
    return puntos


def pct_planeado(c: dict, dia: date) -> float:
    puntos = plan(c)
    if dia <= puntos[0][0]:
        return 0.0
    for (d0, p0), (d1, p1) in pairwise(puntos):
        if dia <= d1:
            if d1 == d0:
                return p1
            return round(p0 + (p1 - p0) * (dia - d0).days / (d1 - d0).days, 2)
    return 100.0


def fecha_plan(c: dict, pct: float) -> date:
    """Primer día en que el plan llega a `pct`."""
    puntos = plan(c)
    if pct <= 0:
        return puntos[0][0]
    for (d0, p0), (d1, p1) in pairwise(puntos):
        if pct <= p1:
            return d0 + timedelta(days=round((d1 - d0).days * (pct - p0) / (p1 - p0)))
    return puntos[-1][0]


def curva(c: dict) -> dict:
    """Series para la curva S: planeado, físico aprobado y pagado (% del valor), por fecha."""
    planeada = [[d.isoformat(), p] for d, p in plan(c)]
    inicio = c["fecha_inicio"]
    por_hito = {h["hito_id"]: 0 for h in c["hitos"]}
    pesos = {h["hito_id"]: h["peso"] for h in c["hitos"]}
    fisica = [[inicio, 0.0]]
    auditados = sorted(
        (a for a in c["avances"].values() if a["estado"] == "APROBADO"), key=lambda a: a["auditoria"]["seq"]
    )
    for a in auditados:
        por_hito[a["hito_id"]] = max(por_hito[a["hito_id"]], a["auditoria"]["pct_aprobado"])
        total = round(sum(pesos[h] * v for h, v in por_hito.items()) / 100, 2)
        fisica.append([a["auditoria"]["creado"][:10], total])
    financiera, pagado = [[inicio, 0.0]], 0
    for pago in c["pagos"]:
        pagado += pago["monto"]
        financiera.append([pago["creado"][:10], round(pagado * 100 / c["valor"], 2)])
    return {"plan": planeada, "fisico": fisica, "financiero": financiera}


def _pesos(v: int) -> str:
    return f"${v:,}".replace(",", ".")


def _corte(c: dict, hoy: date) -> date:
    final = c["estado"] in FINALES
    return _dia(c["finalizado"]["creado"]) if final and c.get("finalizado") else hoy


def gasto_por_concepto(c: dict) -> dict[str, int]:
    total: dict[str, int] = {}
    for g in c.get("gastos", []):
        total[g["concepto"]] = total.get(g["concepto"], 0) + g["monto"]
    return dict(sorted(total.items(), key=lambda kv: -kv[1]))


def gantt(c: dict, hoy: date | None = None) -> dict:
    """Cronograma del contrato: una barra por hito con lo planeado, lo aprobado y el atraso."""
    corte = _corte(c, hoy or hoy_colombia())
    final = c["estado"] in FINALES
    en_revision = {a["hito_id"]: a["pct"] for a in c["avances"].values() if a["estado"] == "EN_REVISION"}
    completado: dict[str, str] = {}
    aprobados = [a for a in c["avances"].values() if a["estado"] == "APROBADO"]
    for a in sorted(aprobados, key=lambda a: a["auditoria"]["seq"]):
        if a["auditoria"]["pct_aprobado"] >= 100:
            completado.setdefault(a["hito_id"], a["auditoria"]["creado"][:10])
    filas, previa = [], c["fecha_inicio"]
    for h in c["hitos"]:
        inicio, fin = _dia(previa), _dia(h["fecha"])
        cumplido = completado.get(h["hito_id"])
        if h["pct_aprobado"] >= 100:
            situacion = "COMPLETO"
        elif corte > fin:
            situacion = "VENCIDO"
        elif corte >= inicio and not final:
            situacion = "EN_CURSO"
        else:
            situacion = "PENDIENTE"
        filas.append(
            {
                "hito_id": h["hito_id"],
                "nombre": h["nombre"],
                "peso": h["peso"],
                "inicio": inicio.isoformat(),
                "fin": fin.isoformat(),
                "pct_aprobado": h["pct_aprobado"],
                "en_revision": en_revision.get(h["hito_id"]),
                "situacion": situacion,
                "atraso_dias": (corte - fin).days if situacion == "VENCIDO" else 0,
                "cumplido": cumplido,
                "dias_tarde": max(0, (_dia(cumplido) - fin).days) if cumplido else 0,
            }
        )
        previa = h["fecha"]
    return {"inicio": c["fecha_inicio"], "fin": c["fecha_fin"], "corte": corte.isoformat(), "hitos": filas}


def indicadores(c: dict, hoy: date | None = None) -> dict:
    """Presupuesto, consumo, avance, SPI, atraso, semáforo y alertas de un contrato."""
    hoy = hoy or hoy_colombia()
    inicio, fin = _dia(c["fecha_inicio"]), _dia(c["fecha_fin"])
    final = c["estado"] in FINALES
    corte = _corte(c, hoy)
    fisico, planeado = pct_fisico(c), pct_planeado(c, corte)
    ganado = valor_aprobado(c)
    spi = round(fisico / planeado, 2) if planeado > 0 else None
    atraso = max(0, (corte - fecha_plan(c, fisico)).days) if fisico < 100 and not final else 0
    pendientes = sorted(a["avance_id"] for a in c["avances"].values() if a["estado"] == "EN_REVISION")
    recibido = ig.recibido(c)
    saldo = max(0, min(ganado, recibido) - c["pagado"])
    sin_recibido = max(0, ganado - c["pagado"] - saldo)
    vencido = not final and corte > fin and fisico < 100

    if final:
        semaforo = "FINALIZADO"
    elif vencido or (spi is not None and spi < SPI_EN_RIESGO):
        semaforo = "ATRASADO"
    elif spi is not None and spi < SPI_AL_DIA:
        semaforo = "EN_RIESGO"
    else:
        semaforo = "AL_DIA"

    alertas = []
    if vencido:
        alertas.append(f"Venció el plazo el {fin.isoformat()} con {fisico:g} % de avance aprobado.")
    elif not final and planeado - fisico >= 10:
        alertas.append(
            f"El avance aprobado ({fisico:g} %) va {planeado - fisico:.0f} puntos detrás de lo planeado "
            f"({planeado:g} %): unos {atraso} días de atraso."
        )
    if pendientes:
        alertas.append(f"{len(pendientes)} avance(s) esperando la auditoría: {', '.join(pendientes)}.")
    if saldo > 0 and not final:
        alertas.append(f"Aprobado y recibido sin pagar: {_pesos(saldo)}.")
    if sin_recibido > 0 and not final:
        alertas.append(
            f"Avance aprobado sin constancia de recibido: {_pesos(sin_recibido)}. Alguien de la entidad que no "
            "adjudicó el contrato debe confirmar el recibido para pagarlo."
        )
    gastado = c.get("gastado", 0)
    if gastado > c["valor"]:
        alertas.append(
            f"La empresa reporta {_pesos(gastado)} gastados: más que el valor del contrato ({_pesos(c['valor'])})."
        )
    elif gastado > ganado:
        alertas.append(
            f"Lo que la empresa reporta gastado ({_pesos(gastado)}) pasa el avance aprobado ({_pesos(ganado)}): "
            "hay avance sin reportar o auditar, o un sobrecosto."
        )
    elif gastado > c["pagado"]:
        alertas.append(
            f"La empresa va financiando {_pesos(gastado - c['pagado'])}: reporta {_pesos(gastado)} gastados "
            f"y se le han pagado {_pesos(c['pagado'])}."
        )
    estados = c.get("estados", [])
    ultimo = estados[-1] if estados else None
    dias_sin_estado = (corte - _dia(ultimo["corte"] if ultimo else c["fecha_inicio"])).days
    if not final:
        if dias_sin_estado > DIAS_SIN_ESTADO:
            alertas.append(f"La empresa no reporta el estado del proyecto hace {dias_sin_estado} días.")
        if ultimo and ultimo["semaforo"] != "AL_DIA":
            como = "en riesgo" if ultimo["semaforo"] == "EN_RIESGO" else "atrasado"
            problemas = (ultimo.get("problemas") or "")[:160]
            alertas.append(f"La empresa reporta su proyecto {como} ({ultimo['estado_id']}): {problemas}")
        if ultimo and ultimo.get("pct_estimado") is not None and ultimo["pct_estimado"] - fisico >= BRECHA_ESTIMADO:
            alertas.append(
                f"La empresa estima {ultimo['pct_estimado']} % de avance y el aprobado es {fisico:g} %: "
                "hay avance por reportar o por auditar."
            )
    facturado = ig.facturado(c)
    reportado = valor_reportado(c)
    if not final and facturado > reportado:
        alertas.append(
            f"Lo facturado ({_pesos(facturado)}) pasa el avance que reporta la empresa ({_pesos(reportado)}): "
            "cobra por delante de la obra."
        )
    cierre = c.get("cierre") or {}
    if cierre.get("estado") == "SOLICITADO":
        alertas.append("La empresa pidió el cierre: falta la revisión de la entidad.")
    elif cierre.get("estado") == "DEVUELTO":
        alertas.append("El cierre fue devuelto: " + (cierre.get("observacion") or ""))

    return {
        "valor": c["valor"],
        "ganado": ganado,
        "pagado": c["pagado"],
        "saldo_por_pagar": saldo,
        "aprobado_sin_pagar": ganado - c["pagado"],
        "sin_recibido": sin_recibido,
        "recibido": recibido,
        "pct_recibido": round(recibido * 100 / c["valor"], 2),
        "por_ejecutar": c["valor"] - ganado,
        "liberado": (c.get("finalizado") or {}).get("liberado", 0),
        "pct_fisico": fisico,
        "pct_reportado": pct_reportado(c),
        "reportado_valor": reportado,
        "facturado": facturado,
        "pct_facturado": round(facturado * 100 / c["valor"], 2),
        "pct_financiero": round(c["pagado"] * 100 / c["valor"], 2),
        "pct_planeado": planeado,
        "planeado_valor": c["valor"] * planeado / 100,
        "spi": spi,
        "atraso_dias": atraso,
        "dias_plazo": (fin - inicio).days,
        "dias_transcurridos": max(0, min((corte - inicio).days, (fin - inicio).days)),
        "dias_restantes": max(0, (fin - corte).days),
        "pct_plazo": round(
            max(0, min((corte - inicio).days, (fin - inicio).days)) * 100 / max(1, (fin - inicio).days), 1
        ),
        "corte": corte.isoformat(),
        "avances_pendientes": pendientes,
        "gastado": gastado,
        "pct_gastado": round(gastado * 100 / c["valor"], 2),
        "gasto_por_concepto": gasto_por_concepto(c),
        "ultimo_estado": {k: ultimo.get(k) for k in ("estado_id", "corte", "semaforo", "pct_estimado")}
        if ultimo
        else None,
        "dias_sin_estado": dias_sin_estado,
        "semaforo": semaforo,
        "alertas": alertas,
        "reglas": {
            "spi_al_dia": SPI_AL_DIA,
            "spi_en_riesgo": SPI_EN_RIESGO,
            "dias_sin_estado": DIAS_SIN_ESTADO,
            "brecha_estimado": BRECHA_ESTIMADO,
        },
    }


def cartera(contratos: list[dict], hoy: date | None = None) -> dict:
    """Totales de un conjunto de contratos (para la PMO de la entidad)."""
    hoy = hoy or hoy_colombia()
    filas = [(c, indicadores(c, hoy)) for c in contratos]
    valor = sum(i["valor"] for _, i in filas)
    ganado = sum(i["ganado"] for _, i in filas)
    pagado = sum(i["pagado"] for _, i in filas)
    gastado = sum(i["gastado"] for _, i in filas)
    planeado = sum(i["planeado_valor"] for c, i in filas if c["estado"] not in FINALES)
    ganado_vivos = sum(i["ganado"] for c, i in filas if c["estado"] not in FINALES)
    por_semaforo: dict[str, int] = {}
    for _, i in filas:
        por_semaforo[i["semaforo"]] = por_semaforo.get(i["semaforo"], 0) + 1
    return {
        "contratos": len(filas),
        "valor": valor,
        "ganado": ganado,
        "pagado": pagado,
        "gastado": gastado,
        "saldo_por_pagar": sum(i["saldo_por_pagar"] for _, i in filas),
        "sin_recibido": sum(i["sin_recibido"] for _, i in filas),
        "recibido": sum(i["recibido"] for _, i in filas),
        "liberado": sum(i["liberado"] for _, i in filas),
        "pct_fisico": round(ganado * 100 / valor, 2) if valor else 0,
        "pct_financiero": round(pagado * 100 / valor, 2) if valor else 0,
        "spi": round(ganado_vivos / planeado, 2) if planeado > 0 else None,
        "por_semaforo": por_semaforo,
        "avances_pendientes": sum(len(i["avances_pendientes"]) for _, i in filas),
    }
