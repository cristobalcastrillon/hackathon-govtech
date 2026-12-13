"""Conciliación: contratado, facturado, recibido y pagado cuadran entre sí y con el cupo del rubro."""

import copy

from backend.services import conciliacion as conc
from backend.services import integridad as ig
from backend.services.cupos_libro import topes_vigentes
from backend.tests.test_ejecucion import ALCALDIA, _h
from backend.tests.test_integridad import EMPRESA_RUES, _revisar_con
from backend.tests.test_macheo import M
from backend.tests.test_precios_contrato import _contrato_con_avance, _revisar


def _conciliar(estado, visible=lambda c: True):
    return conc.conciliar(estado, topes_vigentes(estado), visible)


def test_contrato_que_cuadra_y_lo_pendiente(tmp_path):
    libro = _contrato_con_avance(tmp_path)  # 50 M, con 10 M aprobados y recibidos
    _revisar(libro, 2, 3_000_000)  # 7,14 M
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 7_140_000, "documento": _h(2)}, ALCALDIA)
    cn = _conciliar(libro.estado())
    f = cn["contratos"][0]
    assert {k: f[k] for k in ("valor", "reservado", "facturado", "aprobado", "recibido", "pagado", "cuadra")} == {
        "valor": 50 * M, "reservado": 50 * M, "facturado": 7_140_000, "aprobado": 10 * M, "recibido": 10 * M,
        "pagado": 7_140_000, "cuadra": True,
    }  # fmt: skip
    # Se recibió más de lo facturado: pendiente normal, no diferencia
    assert [d["codigo"] for d in f["diferencias"]] == ["RECIBIDO_SIN_FACTURA"]
    assert f["diferencias"][0]["nivel"] == "INFO" and f["diferencias"][0]["monto"] == 2_860_000
    rubro = next(r for r in cn["rubros"] if r["rubro_id"] == f["rubro_id"])
    assert rubro["contratado"] == 50 * M and rubro["pagado"] == 7_140_000 and rubro["cuadra"]
    assert rubro["asignado"] <= rubro["tope"]
    fac = cn["facturas"][0]
    assert fac["dian"] == "VALIDADA_DIAN" and fac["rues"] == "INFO" and fac["pagado"] == 7_140_000
    assert fac["parecidas"] == [] and fac["numero"] == "FE-2" and "usuario" not in fac
    assert cn["resumen"]["cuadran"] == 1 and cn["resumen"]["alertas"] == 0 and cn["resumen"]["pendientes"] == 1
    assert cn["resumen"]["totales"]["pagado"] == 7_140_000 and cn["resumen"]["totales"]["reservado"] == 50 * M


def test_lo_que_no_cuadra_salta(tmp_path):
    libro = _contrato_con_avance(tmp_path)
    _revisar_con(libro, 2, 1_000_000, "FAC-9001")
    _revisar_con(libro, 3, 1_000_000, "FAC-9001-A")  # parecida: espera al auditor
    _revisar_con(libro, 4, 400_000, "FAC-9200", rues={**EMPRESA_RUES, "razon_social": "Otra Razón Social Distinta SAS"})
    estado = copy.deepcopy(libro.estado())
    c = estado["contratos"]["C-0001"]
    fila = conc.contrato(estado, c)
    assert {"FACTURA_PARECIDA", "EMISOR_RUES", "FACTURA_POR_REVISAR"} <= {d["codigo"] for d in fila["diferencias"]}
    parecida = next(d for d in fila["diferencias"] if d["codigo"] == "FACTURA_PARECIDA")
    assert parecida["revision_id"] == "R-0002" and parecida["contrato_id"] == "C-0001"
    assert not fila["cuadra"]

    # Un contrato pagado antes de la constancia de recibido (un libro de antes de esa regla)
    c["pagado"] = 15 * M
    por = {d["codigo"]: d["monto"] for d in conc.contrato(estado, c)["diferencias"]}
    assert por["PAGADO_SIN_RECIBIDO"] == 5 * M and por["PAGADO_SIN_AVANCE"] == 5 * M
    assert por["PAGADO_SIN_FACTURA"] == 15 * M - ig.facturado(c)

    # El rubro: lo asignado pasa el tope (por ejemplo, porque un actor retiró su aporte)
    vig = topes_vigentes(estado)
    rid = fila["rubro_id"]
    estado["rubros"][rid]["obligado"] = vig["rubros"][rid]["tope"] + 1
    cn = conc.conciliar(estado, vig)
    r = next(x for x in cn["rubros"] if x["rubro_id"] == rid)
    assert not r["cuadra"] and r["diferencias"][0]["codigo"] == "ASIGNADO_SOBRE_TOPE"
    assert cn["diferencias"][0]["nivel"] == "ALERTA" and cn["resumen"]["rubros_con_diferencia"] == 1
    assert cn["reglas"]["PAGADO_SIN_RECIBIDO"] == "Pagado por encima de lo recibido"
    # Solo los contratos que quien mira puede ver
    assert conc.conciliar(estado, vig, lambda c: False)["contratos"] == []
