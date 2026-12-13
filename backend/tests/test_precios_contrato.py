"""Revisión de precios de las facturas de un contrato y su efecto en el pago (bloque B4)."""

from backend.services import pmo
from backend.services import price_benchmark as pb
from backend.tests.test_ejecucion import ALCALDIA, AUDITOR, EMPRESA, NIT, _con_postulaciones, _doc, _error, _h
from backend.tests.test_macheo import M
from backend.tests.test_price_benchmark import CARPAS, _ref

CARPA = {"descripcion": "Carpa 3x3 blanca", "unidad": "Unidad", "cantidad": 2}


def _contrato_con_avance(tmp_path):
    """Contrato C-0001 con el hito 1 aprobado al 100 % (10 M pagables) y la referencia de prueba."""
    libro = _con_postulaciones(tmp_path, "PRY1")
    libro.referencia_precios = _ref(CARPAS)
    libro.adjudicar({"proyecto_id": "PRY1", "nit": NIT, "plazo_dias": 90, "fecha_inicio": "2026-12-01"}, ALCALDIA)
    _doc(libro, 1, hito="H1")
    libro.reportar_avance({"contrato_id": "C-0001", "nit": NIT, "hito_id": "H1", "pct": 100, "documentos": [_h(1)]}, EMPRESA)
    libro.auditar_avance({"contrato_id": "C-0001", "avance_id": "V-0001", "decision": "APROBADO"}, AUDITOR)
    assert pmo.valor_aprobado(libro.estado()["contratos"]["C-0001"]) == 10 * M
    return libro


def _revisar(libro, n, precio, usuario=EMPRESA, nit=NIT):
    _doc(libro, n, tipo="FACTURA", nit=nit)
    datos = {"contrato_id": "C-0001", "nit": nit, "documento": _h(n), "items": [{**CARPA, "precio_unitario": precio}]}
    return libro.revisar_precios(datos, usuario)


def _revision(libro, rid):
    return libro.estado()["contratos"]["C-0001"]["revisiones_precio"][rid]


def test_factura_con_precio_normal_se_paga(tmp_path):
    libro = _contrato_con_avance(tmp_path)
    v = _revisar(libro, 2, 3_000_000)
    assert v["ultima_operacion"]["por_tipo"] == {"PRECIOS_REVISADOS": 1}
    r = _revision(libro, "R-0001")
    assert r["semaforo"] == pb.PASS and r["valor_total"] == 6_000_000 and r["items"][0]["referencia"]["cl"] == 3_000_000
    assert libro.eventos(tipo="PRECIOS_REVISADOS")["eventos"][0]["tipo_ledger"] == "RECEIPT_GEE"
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 6 * M, "documento": _h(2)}, ALCALDIA)
    # Una factura no se revisa dos veces; una que no es factura no se revisa
    otra = {"contrato_id": "C-0001", "nit": NIT, "documento": _h(2), "items": [{**CARPA, "precio_unitario": 1}]}
    assert _error(libro.revisar_precios, otra, EMPRESA).code == "CONFLICT"
    err = _error(libro.revisar_precios, {"contrato_id": "C-0001", "documento": _h(1), "items": []}, ALCALDIA)
    assert err.code == "VALIDATION" and "factura" in err.message


def test_sobrecosto_detiene_el_pago_hasta_que_el_auditor_rechace(tmp_path):
    libro = _contrato_con_avance(tmp_path)
    _revisar(libro, 2, 9_000_000)
    r = _revision(libro, "R-0001")
    assert r["semaforo"] == pb.HARD and r["sobrecosto_estimado"] == 12_000_000

    # Nada se gira mientras la alerta esté sin resolver, ni siquiera sin citar la factura
    err = _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": 1 * M}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.details["revision_id"] == "R-0001"

    # El auditor no puede aprobar un HARD_BLOCK; quien registró la factura no decide
    aval = {"contrato_id": "C-0001", "revision_id": "R-0001", "observacion": "Precio tres veces la mediana de la TVEC"}
    assert _error(libro.avalar_precios, {**aval, "decision": "APROBADA"}, AUDITOR).code == "HARD_BLOCK"
    assert _error(libro.avalar_precios, {**aval, "decision": "RECHAZADA"}, EMPRESA).code == "FORBIDDEN"
    assert _error(libro.avalar_precios, {**aval, "decision": "RECHAZADA", "observacion": "no"}, AUDITOR).code == "VALIDATION"
    libro.avalar_precios({**aval, "decision": "RECHAZADA"}, AUDITOR)
    assert _error(libro.avalar_precios, {**aval, "decision": "RECHAZADA"}, AUDITOR).code == "CONFLICT"

    # Esa factura nunca se paga; otro pago del contrato ya puede salir
    err = _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": 1 * M, "documento": _h(2)}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and "rechazada" in err.message
    _revisar(libro, 3, 3_000_000)
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 6 * M, "documento": _h(3)}, ALCALDIA)


def test_alerta_se_paga_con_aval_del_auditor(tmp_path):
    libro = _contrato_con_avance(tmp_path)
    _revisar(libro, 2, 4_400_000)  # entre UWL (≈4,05 M) y UCL (≈4,7 M)
    assert _revision(libro, "R-0001")["semaforo"] == pb.SOFT
    assert _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": 1 * M}, ALCALDIA).code == "HARD_BLOCK"
    obs = "Transporte a zona rural sin vía, soportado en la cotización"
    libro.avalar_precios({"contrato_id": "C-0001", "revision_id": "R-0001", "decision": "APROBADA", "observacion": obs}, AUDITOR)
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 8_800_000, "documento": _h(2)}, ALCALDIA)
    assert _revision(libro, "R-0001")["aval"]["decision"] == "APROBADA"


def test_validaciones_de_la_revision(tmp_path):
    libro = _contrato_con_avance(tmp_path)
    _doc(libro, 2, tipo="FACTURA")
    base = {"contrato_id": "C-0001", "nit": NIT, "documento": _h(2)}
    assert _error(libro.revisar_precios, {**base, "items": []}, EMPRESA).code == "VALIDATION"
    assert _error(libro.revisar_precios, {**base, "nit": "800999888", "items": [{**CARPA, "precio_unitario": 1}]}, EMPRESA).code == "FORBIDDEN"
    err = _error(libro.revisar_precios, {**base, "items": [{**CARPA, "cantidad": 100, "precio_unitario": 3 * M}]}, EMPRESA)
    assert err.code == "HARD_BLOCK" and "más que el contrato" in err.message
    # La descripción queda en el libro: sin correos ni números de documento (Ley 1581)
    pii = {**base, "items": [{**CARPA, "descripcion": "Carpa entregada a juan@correo.com", "precio_unitario": 1}]}
    assert _error(libro.revisar_precios, pii, EMPRESA).code == "VALIDATION"
    sin = {**base, "items": [{"descripcion": "Linterna recargable", "cantidad": 1, "precio_unitario": 50_000}]}
    libro.revisar_precios(sin, EMPRESA)
    assert _revision(libro, "R-0001")["semaforo"] == pb.SIN_REFERENCIA
    assert _error(libro.avalar_precios, {"contrato_id": "C-0001", "revision_id": "R-0001", "decision": "APROBADA",
                                         "observacion": "x" * 20}, AUDITOR).code == "VALIDATION"  # fmt: skip


def test_la_revision_queda_en_la_cadena_de_hashes(tmp_path):
    libro = _contrato_con_avance(tmp_path)
    _revisar(libro, 2, 9_000_000)
    assert libro.verificar_cadena()["ok"] is True
    ev = libro.eventos(tipo="PRECIOS_REVISADOS")["eventos"][0]
    assert ev["payload"]["fuente"]["referencia_sha256"] == "x" * 64  # qué base de precios se usó
    assert "puntos" not in str(ev["payload"])  # el libro guarda el resultado, no los comparables
