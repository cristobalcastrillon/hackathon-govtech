"""PMO de cada contrato: presupuesto, consumo, avance contra lo planeado y alertas.

Todo sale del libro mayor (`cupos_libro`): el valor, el plazo y los hitos de la adjudicación,
el avance que aprobó la auditoría y los pagos registrados. Nada se estima por fuera.

- **Avance físico** = Σ peso del hito × % aprobado del hito. Lo reportado sin auditar no cuenta.
- **Avance planeado** a una fecha: se interpola entre las fechas de los hitos (curva S por tramos).
- **Valor ganado** (EV) = valor del contrato × avance físico; **planeado** (PV) = valor × avance planeado.
- **SPI** = EV / PV (gestión del valor ganado). 1 es ir al día; menos de 1, ir atrasado.
- **Consumo** = lo pagado. Nunca pasa de lo ganado: el libro no deja pagar lo no auditado.
- **Atraso** = días desde que el plan llegó al avance que hoy está aprobado.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from itertools import pairwise

HORA_COLOMBIA = timezone(timedelta(hours=-5))
# Semáforo del contrato según el SPI (umbrales de esta plataforma, a la vista en la pantalla).
SPI_AL_DIA = 0.9
SPI_EN_RIESGO = 0.7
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


def pct_reportado(c: dict) -> float:
    """Avance si se aprobara todo lo que la empresa tiene en revisión."""
    por_hito = {h["hito_id"]: h["pct_aprobado"] for h in c["hitos"]}
    for a in c["avances"].values():
        if a["estado"] == "EN_REVISION":
            por_hito[a["hito_id"]] = max(por_hito[a["hito_id"]], a["pct"])
    return round(sum(h["peso"] * por_hito[h["hito_id"]] for h in c["hitos"]) / 100, 2)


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


def indicadores(c: dict, hoy: date | None = None) -> dict:
    """Presupuesto, consumo, avance, SPI, atraso, semáforo y alertas de un contrato."""
    hoy = hoy or hoy_colombia()
    inicio, fin = _dia(c["fecha_inicio"]), _dia(c["fecha_fin"])
    final = c["estado"] in FINALES
    corte = _dia(c["finalizado"]["creado"]) if final and c.get("finalizado") else hoy
    fisico, planeado = pct_fisico(c), pct_planeado(c, corte)
    ganado = valor_aprobado(c)
    spi = round(fisico / planeado, 2) if planeado > 0 else None
    atraso = max(0, (corte - fecha_plan(c, fisico)).days) if fisico < 100 and not final else 0
    pendientes = sorted(a["avance_id"] for a in c["avances"].values() if a["estado"] == "EN_REVISION")
    saldo = ganado - c["pagado"]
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
        alertas.append(f"Avance aprobado sin pagar: {_pesos(saldo)}.")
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
        "por_ejecutar": c["valor"] - ganado,
        "liberado": (c.get("finalizado") or {}).get("liberado", 0),
        "pct_fisico": fisico,
        "pct_reportado": pct_reportado(c),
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
        "semaforo": semaforo,
        "alertas": alertas,
        "reglas": {"spi_al_dia": SPI_AL_DIA, "spi_en_riesgo": SPI_EN_RIESGO},
    }


def cartera(contratos: list[dict], hoy: date | None = None) -> dict:
    """Totales de un conjunto de contratos (para la PMO de la entidad)."""
    hoy = hoy or hoy_colombia()
    filas = [(c, indicadores(c, hoy)) for c in contratos]
    valor = sum(i["valor"] for _, i in filas)
    ganado = sum(i["ganado"] for _, i in filas)
    pagado = sum(i["pagado"] for _, i in filas)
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
        "saldo_por_pagar": ganado - pagado,
        "liberado": sum(i["liberado"] for _, i in filas),
        "pct_fisico": round(ganado * 100 / valor, 2) if valor else 0,
        "pct_financiero": round(pagado * 100 / valor, 2) if valor else 0,
        "spi": round(ganado_vivos / planeado, 2) if planeado > 0 else None,
        "por_semaforo": por_semaforo,
        "avances_pendientes": sum(len(i["avances_pendientes"]) for _, i in filas),
    }
