"""Ejecución de contratos: adjudicación, documentos, avances auditados, pagos, cierre y PMO."""

from datetime import date

import pytest

from backend.services import pmo
from backend.services.cupos_libro import ErrorCupo, topes_vigentes
from backend.tests.test_macheo import EVAL, M, _libro

NIT = "900111222"
FIN = {
    "verificado": True,
    "apto": True,
    "ano": 2026,
    "endeudamiento": 0.3,
    "rentabilidad_patrimonio": 0.1,
    "capacidad": 2_800 * M,
    "segmento": "S4",
    "hash": "b" * 64,
}
EMPRESA, ALCALDIA, AUDITOR = "empresa@ejemplo.com", "alcaldia@ejemplo.com", "auditor@ejemplo.com"


def _h(n: int) -> str:
    return f"{n:064x}"


def _con_postulaciones(tmp_path, *proyectos, evaluacion=None):
    libro = _libro(tmp_path)
    libro.vista()
    libro.evaluar_proveedor(evaluacion or {**EVAL, "financiero": FIN}, "sistema")
    for pid in proyectos:
        libro.postular({"nit": NIT, "proyecto_id": pid, "puntaje": 80, "version_reglas": "x"}, EMPRESA)
    return libro


def _error(fn, *a, **k) -> ErrorCupo:
    with pytest.raises(ErrorCupo) as e:
        fn(*a, **k)
    return e.value


def _doc(libro, n, tipo="INFORME_AVANCE", hito=None, nit=NIT, nombre=None):
    datos = {"contrato_id": "C-0001", "nit": nit, "hash": _h(n), "tipo_documento": tipo}
    datos |= {"mime": "application/pdf", "bytes": 1200, "hito_id": hito}
    return libro.cargar_documento(datos, EMPRESA if nit else ALCALDIA, nombre=nombre)


GPS = {"lat": 4.8143, "lon": -75.6946, "fuente": "MANUAL"}


def _recibir(libro, n, valor, quien=AUDITOR, contrato="C-0001", **extra):
    """La entidad carga el acta de recibo y otra persona (no quien adjudicó) firma la constancia."""
    datos = {"contrato_id": contrato, "hash": _h(n), "tipo_documento": "ACTA_RECIBO"}
    libro.cargar_documento(datos | {"mime": "application/pdf", "bytes": 900}, quien)
    datos = {"contrato_id": contrato, "valor": valor, "documentos": [_h(n)], "gps": GPS}
    datos |= {"descripcion": "Recibido a satisfacción en sitio"}
    return libro.confirmar_recibido(datos | extra, quien)


def test_flujo_completo_del_contrato(tmp_path):
    libro = _con_postulaciones(tmp_path, "PRY1", "PRY2")
    disponible = topes_vigentes(libro.estado())["rubros"]["VIAS_INFRAESTRUCTURA"]["disponible"]

    # Adjudicar: solo a quien se postuló, y dentro de su capacidad financiera
    assert _error(libro.adjudicar, {"proyecto_id": "PRY3", "nit": NIT}, ALCALDIA).code == "VALIDATION"
    v = libro.adjudicar({"proyecto_id": "PRY1", "nit": NIT, "plazo_dias": 90, "fecha_inicio": "2026-12-01"}, ALCALDIA)
    assert v["ultima_operacion"]["por_tipo"] == {"ASIGNACION": 1, "CONTRATO_ADJUDICADO": 1}
    c = libro.estado()["contratos"]["C-0001"]
    assert c["valor"] == 50 * M and c["estado"] == "RESERVED" and c["fecha_fin"] == "2027-03-01"
    assert [h["peso"] for h in c["hitos"]] == [20, 40, 40] and c["hitos"][-1]["fecha"] == "2027-03-01"
    assert topes_vigentes(libro.estado())["rubros"]["VIAS_INFRAESTRUCTURA"]["disponible"] == disponible - 50 * M
    assert _error(libro.adjudicar, {"proyecto_id": "PRY1", "nit": NIT}, ALCALDIA).code == "CONFLICT"
    # La reserva del contrato no se cierra por fuera del contrato
    err = _error(libro.cerrar_reserva, c["asignacion_id"], {"monto_final": 0}, ALCALDIA)
    assert err.code == "VALIDATION" and "C-0001" in err.message

    # Documentos: el libro guarda el hash; el nombre queda aparte
    assert _error(_doc, libro, 1, nit="800999888").code == "FORBIDDEN"
    assert _error(libro.cargar_documento, {"contrato_id": "C-0001", "hash": "x"}, EMPRESA).code == "VALIDATION"
    _doc(libro, 1, hito="H1", nombre="informe hito 1 Ana Ficticia.pdf")
    assert _error(_doc, libro, 1).code == "CONFLICT"
    assert libro.nombres_archivos([_h(1)]) == {_h(1): "informe hito 1 Ana Ficticia.pdf"}
    eventos = libro.eventos(entidad="contrato:C-0001")["eventos"]
    assert "Ana" not in str(eventos) and {e["tipo_ledger"] for e in eventos} == {"ALLOCATION", "RECEIPT_GEE"}

    # Avance: lo reporta la empresa, con documentos ya cargados; uno en revisión por hito
    avance = {"contrato_id": "C-0001", "nit": NIT, "hito_id": "H1", "pct": 100, "documentos": [_h(1)]}
    assert _error(libro.reportar_avance, {**avance, "nit": None}, ALCALDIA).code == "FORBIDDEN"
    assert _error(libro.reportar_avance, {**avance, "documentos": [_h(9)]}, EMPRESA).code == "VALIDATION"
    libro.reportar_avance(avance, EMPRESA)
    assert _error(libro.reportar_avance, avance, EMPRESA).code == "CONFLICT"

    # No se paga lo que no está auditado
    err = _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": 1 * M}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.details["maximo"] == 0

    # Auditoría: nadie audita su propio avance; rechazar o aprobar menos exige explicar
    auditar = {"contrato_id": "C-0001", "avance_id": "V-0001"}
    assert _error(libro.auditar_avance, {**auditar, "decision": "APROBADO"}, EMPRESA).code == "FORBIDDEN"
    assert _error(libro.auditar_avance, {**auditar, "decision": "RECHAZADO"}, AUDITOR).code == "VALIDATION"
    err = _error(libro.auditar_avance, {**auditar, "decision": "APROBADO", "pct_aprobado": 50}, AUDITOR)
    assert err.code == "VALIDATION" and "observación" in err.message
    obs = "Falta el registro fotográfico del frente 2"
    libro.auditar_avance({**auditar, "decision": "APROBADO", "pct_aprobado": 50, "observacion": obs}, AUDITOR)
    c = libro.estado()["contratos"]["C-0001"]
    assert c["hitos"][0]["pct_aprobado"] == 50 and pmo.valor_aprobado(c) == 5 * M and pmo.pct_fisico(c) == 10

    err = _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": 6 * M}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.details["maximo"] == 5 * M
    # Tampoco se paga lo que la entidad no ha recibido (cruce de tres vías)
    err = _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": 5 * M}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.regla == "PAGO_SIN_RECIBIDO" and err.details["maximo"] == 0
    _recibir(libro, 101, 5 * M)
    v = libro.registrar_pago({"contrato_id": "C-0001", "monto": 5 * M}, ALCALDIA)
    assert v["ultima_operacion"]["por_tipo"] == {"PAGO_REGISTRADO": 1}
    assert libro.estado()["contratos"]["C-0001"]["estado"] == "PARTIAL"
    assert libro.eventos(tipo="PAGO_REGISTRADO")["eventos"][0]["tipo_ledger"] == "DISBURSEMENT"

    # Cierre: solo con todos los hitos al 100 %
    cierre = {"contrato_id": "C-0001", "nit": NIT, "documentos": [_h(1)]}
    err = _error(libro.solicitar_cierre, cierre, EMPRESA)
    assert err.code == "VALIDATION" and "Faltan hitos" in err.message
    for i, hito in enumerate(("H1", "H2", "H3"), 2):
        _doc(libro, i, hito=hito)
        libro.reportar_avance({**avance, "hito_id": hito, "documentos": [_h(i)]}, EMPRESA)
        libro.auditar_avance({"contrato_id": "C-0001", "avance_id": f"V-{i:04d}", "decision": "APROBADO"}, AUDITOR)
    c = libro.estado()["contratos"]["C-0001"]
    assert pmo.pct_fisico(c) == 100 and pmo.valor_aprobado(c) == 50 * M

    final = {"contrato_id": "C-0001", "decision": "APROBADO"}
    assert _error(libro.finalizar_contrato, {**final, "decision": "RECHAZADO"}, AUDITOR).code == "VALIDATION"
    _doc(libro, 5, tipo="ACTA_RECIBO")
    libro.solicitar_cierre({**cierre, "documentos": [_h(5)]}, EMPRESA)
    assert _error(libro.reportar_avance, {**avance, "hito_id": "H1"}, EMPRESA).code == "VALIDATION"
    err = _error(libro.finalizar_contrato, final, AUDITOR)
    assert err.code == "VALIDATION" and err.details["falta"] == 45 * M
    assert "falta confirmar el recibido de $45.000.000" in err.message
    libro.finalizar_contrato(
        {**final, "decision": "RECHAZADO", "observacion": "Falta la póliza de estabilidad"}, AUDITOR
    )
    assert libro.estado()["contratos"]["C-0001"]["cierre"]["estado"] == "DEVUELTO"
    _recibir(libro, 102, 45 * M)
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 45 * M}, ALCALDIA)
    libro.solicitar_cierre({**cierre, "documentos": [_h(5)]}, EMPRESA)
    v = libro.finalizar_contrato(final, AUDITOR)
    assert v["ultima_operacion"]["por_tipo"] == {"CIERRE_ASIGNACION": 1, "CONTRATO_FINALIZADO": 1}
    est = libro.estado()
    c = est["contratos"]["C-0001"]
    assert c["estado"] == "CLOSED" and c["finalizado"]["liberado"] == 0 and not c["finalizado"]["anticipado"]
    assert est["asignaciones"][c["asignacion_id"]]["estado"] == "CLOSED"
    assert _error(_doc, libro, 6).code == "VALIDATION"
    assert pmo.indicadores(c, date(2027, 5, 1))["semaforo"] == "FINALIZADO"
    assert libro.verificar_cadena()["ok"]


def test_terminacion_anticipada_libera_cupo(tmp_path):
    libro = _con_postulaciones(tmp_path, "PRY2")
    libro.adjudicar({"proyecto_id": "PRY2", "nit": NIT, "valor": 40 * M, "fecha_inicio": "2026-12-01"}, ALCALDIA)
    disponible = topes_vigentes(libro.estado())["rubros"]["VIAS_INFRAESTRUCTURA"]["disponible"]
    _doc(libro, 1, hito="H1")
    libro.reportar_avance(
        {"contrato_id": "C-0001", "nit": NIT, "hito_id": "H1", "pct": 100, "documentos": [_h(1)]}, EMPRESA
    )
    libro.auditar_avance({"contrato_id": "C-0001", "avance_id": "V-0001", "decision": "APROBADO"}, AUDITOR)
    _recibir(libro, 101, 8 * M)
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 8 * M}, ALCALDIA)
    err = _error(libro.finalizar_contrato, {"contrato_id": "C-0001"}, AUDITOR)
    assert err.code == "VALIDATION" and "anticipada" in err.message
    motivo = "La obra la asumió el municipio con recursos propios"
    libro.finalizar_contrato({"contrato_id": "C-0001", "observacion": motivo}, AUDITOR)
    c = libro.estado()["contratos"]["C-0001"]
    assert c["estado"] == "CLOSED" and c["finalizado"]["anticipado"] and c["finalizado"]["liberado"] == 32 * M
    despues = topes_vigentes(libro.estado())["rubros"]["VIAS_INFRAESTRUCTURA"]["disponible"]
    assert despues == disponible + 32 * M


SUAVE = {**EVAL, "semaforo": "SOFT_ALERT_AUDIT", "hallazgos": [{"codigo": "OFAC", "nivel": "MEDIO"}], "financiero": FIN}
OBS = "Multa de 2019 ya pagada; revisado con la oficina jurídica"


def test_adjudicar_exige_aval_y_capacidad(tmp_path):
    suave = SUAVE
    libro = _con_postulaciones(tmp_path, "PRY1", "PRY2", evaluacion=suave)
    # Después de postularse, sus cifras en la Cámara de Comercio bajan: 40 millones de capacidad
    libro.evaluar_proveedor({**suave, "financiero": {**FIN, "capacidad": 40 * M}}, "sistema")
    err = _error(libro.adjudicar, {"proyecto_id": "PRY1", "nit": NIT, "valor": 30 * M}, ALCALDIA)
    assert err.code == "VALIDATION" and "aval del auditor" in err.message and err.details["aval"] == "PENDIENTE"
    # Un texto de aval al adjudicar ya no sirve: el aval lo da el auditor en la postulación
    err = _error(libro.adjudicar, {"proyecto_id": "PRY1", "nit": NIT, "valor": 30 * M, "aval": OBS}, ALCALDIA)
    assert err.code == "VALIDATION"
    for pid in ("PRY1", "PRY2"):
        libro.avalar_postulacion({"proyecto_id": pid, "nit": NIT, "decision": "APROBADA", "observacion": OBS}, AUDITOR)
    aval = {"proyecto_id": "PRY1", "nit": NIT}
    err = _error(libro.adjudicar, aval, ALCALDIA)  # 50 millones > 40 millones de capacidad financiera
    assert err.code == "HARD_BLOCK" and err.details["capacidad_financiera"] == 40 * M
    libro.adjudicar({**aval, "valor": 30 * M}, ALCALDIA)
    assert libro.estado()["contratos"]["C-0001"]["aval"].startswith("Multa de 2019")
    # Capacidad residual: con 30 millones por cobrar en C-0001, de sus 40 le quedan 10
    err = _error(libro.adjudicar, {**aval, "proyecto_id": "PRY2", "valor": 30 * M}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.regla == "CAPACIDAD_RESIDUAL" and err.details["contratos"] == ["C-0001"]
    assert err.details["comprometido"] == 30 * M and err.details["disponible"] == 10 * M
    hitos = [{"nombre": "Todo", "peso": 90}]
    err = _error(libro.adjudicar, {**aval, "proyecto_id": "PRY2", "valor": 10 * M, "hitos": hitos}, ALCALDIA)
    assert err.code == "VALIDATION" and "suman 90" in err.message


def test_aval_del_auditor(tmp_path):
    suave = SUAVE
    libro = _con_postulaciones(tmp_path, "PRY1", evaluacion=suave)
    base = {"proyecto_id": "PRY1", "nit": NIT}
    # Validaciones: decisión, observación con sustancia y postulación existente
    assert (
        _error(libro.avalar_postulacion, {**base, "decision": "TAL_VEZ", "observacion": OBS}, AUDITOR).code
        == "VALIDATION"
    )
    err = _error(libro.avalar_postulacion, {**base, "decision": "APROBADA", "observacion": "ok"}, AUDITOR)
    assert err.code == "VALIDATION" and "15" in err.message
    err = _error(
        libro.avalar_postulacion, {**base, "nit": "800999888", "decision": "APROBADA", "observacion": OBS}, AUDITOR
    )
    assert err.code == "NOT_FOUND"

    # No avalada: no se puede adjudicar
    libro.avalar_postulacion({**base, "decision": "rechazada", "observacion": "La sanción OFAC sigue vigente"}, AUDITOR)
    x = libro.estado()["proyectos"]["PRY1"]["postulantes"][0]
    assert x["aval"]["decision"] == "RECHAZADA" and x["aval"]["usuario"] == AUDITOR
    err = _error(libro.adjudicar, base, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.details["aval"] == "RECHAZADA"
    # Repetir la misma decisión no escribe; cambiarla sí, y queda en el libro con la anterior
    v = libro.avalar_postulacion(
        {**base, "decision": "RECHAZADA", "observacion": "La sanción OFAC sigue vigente"}, AUDITOR
    )
    assert v["ultima_operacion"]["eventos"] == 0
    libro.avalar_postulacion({**base, "decision": "APROBADA", "observacion": OBS}, AUDITOR)
    ev = libro.eventos(tipo="POSTULACION_AVALADA")["eventos"]
    assert len(ev) == 2 and {e["tipo_ledger"] for e in ev} == {"VENDOR_VET"}
    assert ev[0]["payload"]["anterior"] in ("RECHAZADA", None) and ev[0]["payload"]["hallazgos"][0]["codigo"] == "OFAC"

    # Una debida diligencia nueva invalida el aval: hay que darlo otra vez
    libro.evaluar_proveedor({**suave, "hallazgos": [{"codigo": "PEP", "nivel": "MEDIO"}]}, "sistema")
    assert libro.estado()["proyectos"]["PRY1"]["postulantes"][0]["aval"] is None
    assert _error(libro.adjudicar, base, ALCALDIA).details["aval"] == "PENDIENTE"
    libro.avalar_postulacion({**base, "decision": "APROBADA", "observacion": OBS}, AUDITOR)
    libro.adjudicar(base, ALCALDIA)
    # Con contrato ya no se cambia el aval
    err = _error(libro.avalar_postulacion, {**base, "decision": "RECHAZADA", "observacion": OBS}, AUDITOR)
    assert err.code == "CONFLICT"

    # Sin alertas no hay aval que dar; y el libro se reconstruye igual desde sus eventos
    (tmp_path / "otro").mkdir()
    limpio = _con_postulaciones(tmp_path / "otro", "PRY1")
    err = _error(limpio.avalar_postulacion, {**base, "decision": "APROBADA", "observacion": OBS}, AUDITOR)
    assert err.code == "VALIDATION" and "no necesita aval" in err.message
    assert libro.verificar_cadena()["ok"]


def _contrato(**cambios):
    c = {
        "contrato_id": "C-0001",
        "valor": 100 * M,
        "fecha_inicio": "2026-12-01",
        "fecha_fin": "2027-03-01",
        "estado": "RESERVED",
        "hitos": [
            {"hito_id": "H1", "nombre": "Inicio", "peso": 20, "fecha": "2026-12-19", "pct_aprobado": 100},
            {"hito_id": "H2", "nombre": "Intermedio", "peso": 40, "fecha": "2027-01-24", "pct_aprobado": 0},
            {"hito_id": "H3", "nombre": "Final", "peso": 40, "fecha": "2027-03-01", "pct_aprobado": 0},
        ],
        "avances": {
            "V-0001": {
                "avance_id": "V-0001",
                "hito_id": "H1",
                "pct": 100,
                "estado": "APROBADO",
                "auditoria": {"pct_aprobado": 100, "seq": 20, "creado": "2026-12-20T10:00:00-05:00"},
            },
            "V-0002": {"avance_id": "V-0002", "hito_id": "H2", "pct": 50, "estado": "EN_REVISION", "auditoria": None},
        },
        "pagos": [{"pago_id": "P-0001", "monto": 15 * M, "creado": "2026-12-22T10:00:00-05:00"}],
        "pagado": 15 * M,
        "recibidos": [{"recibido_id": "RC-0001", "valor": 20 * M, "documentos": [_h(7)]}],
        "cierre": None,
        "finalizado": None,
    }
    return c | cambios


def test_pmo_avance_contra_lo_planeado():
    c = _contrato()
    assert pmo.pct_planeado(c, date(2026, 12, 1)) == 0 and pmo.pct_planeado(c, date(2026, 12, 19)) == 20
    assert pmo.pct_planeado(c, date(2027, 1, 6)) == 40  # mitad del tramo H1 → H2
    assert pmo.pct_planeado(c, date(2027, 4, 1)) == 100
    assert pmo.pct_fisico(c) == 20 and pmo.pct_reportado(c) == 40 and pmo.fecha_plan(c, 20) == date(2026, 12, 19)

    i = pmo.indicadores(c, date(2027, 1, 6))
    assert i["pct_planeado"] == 40 and i["spi"] == 0.5 and i["semaforo"] == "ATRASADO" and i["atraso_dias"] == 18
    assert i["ganado"] == 20 * M and i["saldo_por_pagar"] == 5 * M and i["pct_financiero"] == 15
    assert i["recibido"] == 20 * M and i["sin_recibido"] == 0
    # Sin constancia de recibido lo aprobado no se paga: queda como «sin recibido»
    j = pmo.indicadores(_contrato(recibidos=[]), date(2027, 1, 6))
    assert j["saldo_por_pagar"] == 0 and j["sin_recibido"] == 5 * M
    assert any("sin constancia de recibido" in a for a in j["alertas"])
    assert any("20 puntos detrás" in a for a in i["alertas"]) and any("V-0002" in a for a in i["alertas"])
    assert pmo.indicadores(c, date(2026, 12, 19))["semaforo"] == "AL_DIA"
    assert pmo.indicadores(c, date(2026, 12, 25))["semaforo"] == "EN_RIESGO"  # planeado 24 %, aprobado 20 %
    vencido = pmo.indicadores(c, date(2027, 3, 5))
    assert vencido["semaforo"] == "ATRASADO" and vencido["alertas"][0].startswith("Venció el plazo el 2027-03-01")

    curva = pmo.curva(c)
    assert curva["plan"][-1] == ["2027-03-01", 100.0] and curva["fisico"][-1] == ["2026-12-20", 20.0]
    assert curva["financiero"][-1] == ["2026-12-22", 15.0]

    otro = _contrato(contrato_id="C-0002", valor=50 * M, pagado=0, pagos=[], avances={})
    t = pmo.cartera([c, otro], date(2027, 1, 6))
    assert t["contratos"] == 2 and t["valor"] == 150 * M and t["ganado"] == 30 * M and t["pagado"] == 15 * M
    assert t["spi"] == 0.5 and t["por_semaforo"] == {"ATRASADO": 2} and t["avances_pendientes"] == 1


PDF = b"%PDF-1.4\n% prueba\n"


def test_api_portal_y_pmo(tmp_path, monkeypatch):
    import io

    from backend.tests.test_macheo import _cliente_macheo

    c = _cliente_macheo(tmp_path, monkeypatch)
    s = c.sesion
    # La empresa pasa la verificación y se postula
    s["usuario"] = "constructora@ejemplo.com"
    assert c.get("/api/macheo/yo/proyectos").status_code == 200
    assert c.post("/api/macheo/postular", json={"proyecto_id": "PRY1"}).status_code == 200
    yo = c.get("/api/ejecucion/yo").get_json()
    assert yo["contratos"] == [] and yo["postulaciones"][0]["situacion"] == "EN_EVALUACION"
    assert c.get("/api/ejecucion/contratos").status_code == 403
    assert c.post("/api/ejecucion/adjudicar", json={"proyecto_id": "PRY1", "nit": NIT}).status_code == 403
    r = c.get("/portal")  # sin contrato asignado, «Mis contratos» no existe: vuelve a «Mi empresa»
    assert r.status_code == 302 and r.headers["Location"].endswith("/proveedores")

    # Un administrador pone a la alcaldía en Gobierno territorial; ella adjudica
    s.update(usuario="admin@ejemplo.com", admin=True)
    assert c.post("/api/grupos", json={"email": ALCALDIA, "grupo": "GOBIERNO"}).status_code == 200
    s.update(usuario=ALCALDIA, admin=False)
    pmo_ = c.get("/api/ejecucion/contratos").get_json()
    assert [x["proyecto"]["proyecto_id"] for x in pmo_["por_adjudicar"]] == ["PRY1"]
    assert pmo_["por_adjudicar"][0]["postulantes"][0]["financiero"]["apto"]
    r = c.post("/api/ejecucion/adjudicar", json={"proyecto_id": "PRY1", "nit": NIT, "fecha_inicio": "2026-12-01"})
    assert r.status_code == 200 and r.get_json()["contrato_id"] == "C-0001"
    assert r.get_json()["seguimiento"][0]["quien"] == "Gobierno territorial"
    assert c.get("/ejecucion").status_code == 200

    # La empresa ve su contrato, sube un soporte y reporta el avance
    s["usuario"] = "constructora@ejemplo.com"
    yo = c.get("/api/ejecucion/yo").get_json()
    assert yo["contratos"][0]["contrato_id"] == "C-0001" and yo["postulaciones"][0]["situacion"] == "ADJUDICADA"
    malo = {"archivo": (io.BytesIO(b"no es pdf"), "informe.pdf"), "tipo_documento": "INFORME_AVANCE"}
    r = c.post("/api/ejecucion/contrato/C-0001/documentos", data=malo, content_type="multipart/form-data")
    assert r.status_code == 422 and "PDF" in r.get_json()["error"]["message"]
    datos = {"archivo": (io.BytesIO(PDF), "informe H1.pdf"), "tipo_documento": "INFORME_AVANCE", "hito_id": "H1"}
    r = c.post("/api/ejecucion/contrato/C-0001/documentos", data=datos, content_type="multipart/form-data")
    assert r.status_code == 200
    doc = r.get_json()["documentos"][0]
    assert doc["nombre"] == "informe H1.pdf" and doc["autor"] == "PROVEEDOR" and len(doc["hash"]) == 64
    descarga = c.get(f"/api/ejecucion/documento/{doc['hash']}")
    assert descarga.status_code == 200 and descarga.data == PDF
    assert "attachment" in descarga.headers["Content-Disposition"]
    r = c.post("/api/ejecucion/contrato/C-0001/avance", json={"hito_id": "H1", "pct": 100, "documentos": [doc["hash"]]})
    assert r.status_code == 200 and r.get_json()["hitos"][0]["en_revision"] == 100
    assert r.get_json()["pmo"]["pct_reportado"] == 20
    assert c.post("/api/ejecucion/contrato/C-0001/auditar", json={"avance_id": "V-0001"}).status_code == 403
    assert c.post("/api/ejecucion/contrato/C-0001/pago", json={"monto": 1}).status_code == 403

    # Otra empresa no ve el contrato ni sus documentos
    s["usuario"] = "sancionada@ejemplo.com"
    assert c.get("/api/ejecucion/contrato/C-0001").status_code == 404
    assert c.get(f"/api/ejecucion/documento/{doc['hash']}").status_code == 404

    # La alcaldía audita y paga solo lo aprobado; la PMO lo refleja
    s["usuario"] = ALCALDIA
    r = c.post("/api/ejecucion/contrato/C-0001/auditar", json={"avance_id": "V-0001", "decision": "APROBADO"})
    assert r.status_code == 200 and r.get_json()["pmo"]["pct_fisico"] == 20
    r = c.post("/api/ejecucion/contrato/C-0001/pago", json={"monto": 11 * M})
    assert r.status_code == 409 and r.get_json()["error"]["details"]["maximo"] == 10 * M
    r = c.post("/api/ejecucion/contrato/C-0001/pago", json={"monto": 10 * M})
    assert r.status_code == 409 and r.get_json()["error"]["details"]["recibido"] == 0
    # El recibido lo firma otra persona de la entidad: quien adjudicó no puede, ni la empresa
    acta = {"archivo": (io.BytesIO(PDF + b"acta"), "acta de recibo.pdf"), "tipo_documento": "ACTA_RECIBO"}
    r = c.post("/api/ejecucion/contrato/C-0001/documentos", data=acta, content_type="multipart/form-data")
    acta_h = next(x["hash"] for x in r.get_json()["documentos"] if x["tipo_documento"] == "ACTA_RECIBO")
    recibo = {"valor": 10 * M, "documentos": [acta_h], "descripcion": "Muro del hito 1 recibido", "gps": GPS}
    d = c.get("/api/ejecucion/contrato/C-0001").get_json()
    assert d["adjudico_usted"] and d["recibidos"] == [] and d["pmo"]["sin_recibido"] == 10 * M
    r = c.post("/api/ejecucion/contrato/C-0001/recibido", json=recibo)
    assert r.status_code == 409 and "segregación" in r.get_json()["error"]["message"]
    s["usuario"] = "constructora@ejemplo.com"
    assert c.post("/api/ejecucion/contrato/C-0001/recibido", json=recibo).status_code == 403
    s.update(usuario="admin@ejemplo.com", admin=True)
    assert c.post("/api/grupos", json={"email": "interventoria@ejemplo.com", "grupo": "GOBIERNO"}).status_code == 200
    s.update(usuario="interventoria@ejemplo.com", admin=False)
    sin_gps = c.post("/api/ejecucion/contrato/C-0001/recibido", json={**recibo, "gps": None})
    assert sin_gps.status_code == 422 and "ubicación" in sin_gps.get_json()["error"]["message"]
    r = c.post("/api/ejecucion/contrato/C-0001/recibido", json=recibo)
    assert r.status_code == 200
    d = r.get_json()
    rc = d["recibidos"][0]
    assert rc["recibido_id"] == "RC-0001" and rc["quien"] == "Gobierno territorial" and not d["adjudico_usted"]
    assert rc["ubicacion"]["lat"] == 4.81 and len(rc["ubicacion"]["huella"]) == 64 and "usuario" not in rc
    assert d["pmo"]["recibido"] == 10 * M and d["pmo"]["saldo_por_pagar"] == 10 * M
    assert d["seguimiento"][0]["nombre"] == "Recibido confirmado" and "RC-0001" in d["seguimiento"][0]["que"]
    assert "interventoria@" not in r.get_data(as_text=True)
    s["usuario"] = ALCALDIA
    r = c.post("/api/ejecucion/contrato/C-0001/pago", json={"monto": 10 * M})
    d = r.get_json()
    assert d["estado"] == "PARTIAL" and d["pmo"]["pct_financiero"] == 20 and d["curva"]["financiero"][-1][1] == 20
    assert [e["tipo"] for e in d["seguimiento"]][:2] == ["PAGO_REGISTRADO", "RECIBIDO_CONFIRMADO"]
    texto = r.get_data(as_text=True)
    assert "constructora@" not in texto and ALCALDIA not in texto
    pmo_ = c.get("/api/ejecucion/contratos").get_json()
    assert pmo_["cartera"]["pagado"] == 10 * M and pmo_["por_auditar"] == [] and pmo_["por_adjudicar"] == []

    # La empresa reporta estado y gasto; la entidad lo ve en el detalle, con el cronograma
    s["usuario"] = "constructora@ejemplo.com"
    estado = {
        "semaforo": "EN_RIESGO",
        "resumen": "Muro de contención en excavación; ya llegó el acero",
        "problemas": "Lluvias fuertes toda la semana",
        "pct_estimado": 35,
    }
    r = c.post("/api/ejecucion/contrato/C-0001/estado", json={**estado, "resumen": "Coordinar al 3001234567 la obra"})
    assert r.status_code == 422 and "no escriba" in r.get_json()["error"]["message"]
    r = c.post("/api/ejecucion/contrato/C-0001/estado", json=estado)
    assert r.status_code == 200 and r.get_json()["estados"][0]["estado_id"] == "E-0001"
    factura = {"archivo": (io.BytesIO(PDF + b"factura"), "factura acero.pdf"), "tipo_documento": "FACTURA"}
    r = c.post("/api/ejecucion/contrato/C-0001/documentos", data=factura, content_type="multipart/form-data")
    fac = r.get_json()["documentos"][0]["hash"]
    gasto = {
        "concepto": "MATERIALES",
        "monto": 14 * M,
        "descripcion": "Acero y cemento para el muro",
        "documentos": [fac],
    }
    r = c.post("/api/ejecucion/contrato/C-0001/gasto", json=gasto)
    d = r.get_json()
    assert r.status_code == 200 and d["pmo"]["gastado"] == 14 * M and d["pmo"]["pct_gastado"] == 28
    assert d["gastos"][0]["concepto_nombre"] == "Materiales e insumos" and "usuario" not in d["gastos"][0]
    assert any("pasa el avance aprobado" in a for a in d["pmo"]["alertas"])
    assert any("reporta su proyecto en riesgo" in a for a in d["pmo"]["alertas"])
    assert (
        d["gantt"]["hitos"][0]["situacion"] == "COMPLETO" and d["gantt"]["hitos"][1]["inicio"] == d["hitos"][0]["fecha"]
    )
    assert d["seguimiento"][0]["tipo"] == "GASTO_REPORTADO" and d["seguimiento"][0]["quien"] == "Empresa"
    assert "constructora@" not in r.get_data(as_text=True)
    s["usuario"] = ALCALDIA
    assert c.post("/api/ejecucion/contrato/C-0001/gasto", json=gasto).status_code == 403
    pmo_ = c.get("/api/ejecucion/contratos").get_json()
    assert pmo_["cartera"]["gastado"] == 14 * M and pmo_["alcance"] == "Procesos territoriales"
    assert pmo_["conceptos_gasto"]["MANO_DE_OBRA"] == "Mano de obra" and pmo_["semaforos"]["EN_RIESGO"] == "En riesgo"
    assert pmo_["orden_semaforos"] == ["AL_DIA", "EN_RIESGO", "ATRASADO"] and pmo_["orden_conceptos"][0] == "MATERIALES"


def test_estado_y_gasto_que_reporta_la_empresa(tmp_path):
    libro = _con_postulaciones(tmp_path, "PRY1")
    libro.adjudicar({"proyecto_id": "PRY1", "nit": NIT, "fecha_inicio": "2026-12-01"}, ALCALDIA)
    _doc(libro, 1, tipo="FACTURA")
    base = {"contrato_id": "C-0001", "nit": NIT}

    # Estado del proyecto: lo reporta la empresa, con resumen y, si no va al día, sus problemas
    estado = base | {"semaforo": "EN_RIESGO", "resumen": "Se instaló la obra y llegaron los materiales del muro"}
    estado |= {"problemas": "Las lluvias atrasan la excavación", "pct_estimado": 40, "documentos": [_h(1)]}
    assert _error(libro.reportar_estado, estado | {"nit": None}, ALCALDIA).code == "FORBIDDEN"
    assert _error(libro.reportar_estado, estado | {"semaforo": "VERDE"}, EMPRESA).code == "VALIDATION"
    assert _error(libro.reportar_estado, estado | {"resumen": "Bien"}, EMPRESA).code == "VALIDATION"
    assert "problemas" in _error(libro.reportar_estado, estado | {"problemas": ""}, EMPRESA).message
    assert (
        "no escriba" in _error(libro.reportar_estado, estado | {"logros": "Escribir a ana@correo.co"}, EMPRESA).message
    )
    assert _error(libro.reportar_estado, estado | {"pct_estimado": 120}, EMPRESA).code == "VALIDATION"
    assert _error(libro.reportar_estado, estado | {"corte": "2030-01-01"}, EMPRESA).code == "VALIDATION"
    libro.reportar_estado(estado, EMPRESA)
    c = libro.estado()["contratos"]["C-0001"]
    assert c["estados"][0]["estado_id"] == "E-0001" and c["estados"][0]["semaforo"] == "EN_RIESGO"
    assert c["estados"][0]["documentos"] == [_h(1)] and c["estados"][0]["corte"] == pmo.hoy_colombia().isoformat()

    # Gasto: por concepto, con factura o soporte ya cargado; nunca en el futuro ni mayor que el contrato
    gasto = base | {"concepto": "MATERIALES", "monto": 12 * M, "descripcion": "Cemento y acero", "documentos": [_h(1)]}
    assert _error(libro.reportar_gasto, gasto | {"nit": None}, ALCALDIA).code == "FORBIDDEN"
    assert _error(libro.reportar_gasto, gasto | {"concepto": "VIAJES"}, EMPRESA).code == "VALIDATION"
    assert _error(libro.reportar_gasto, gasto | {"documentos": []}, EMPRESA).code == "VALIDATION"
    assert _error(libro.reportar_gasto, gasto | {"monto": 51 * M}, EMPRESA).details == {
        "valor": 50 * M,
        "pedido": 51 * M,
    }
    assert _error(libro.reportar_gasto, gasto | {"fecha": "2030-01-01"}, EMPRESA).code == "VALIDATION"
    assert _error(libro.reportar_gasto, gasto | {"hito_id": "H9"}, EMPRESA).code == "NOT_FOUND"
    libro.reportar_gasto(gasto | {"hito_id": "H1"}, EMPRESA)
    libro.reportar_gasto(
        gasto | {"concepto": "MANO_DE_OBRA", "monto": 8 * M, "descripcion": "Cuadrilla de obra"}, EMPRESA
    )
    c = libro.estado()["contratos"]["C-0001"]
    assert [g["gasto_id"] for g in c["gastos"]] == ["G-0001", "G-0002"] and c["gastado"] == 20 * M
    eventos = libro.eventos(entidad="contrato:C-0001")["eventos"]
    nuevos = [e for e in eventos if e["tipo"] in ("ESTADO_REPORTADO", "GASTO_REPORTADO")]
    assert len(nuevos) == 3 and {e["tipo_ledger"] for e in nuevos} == {"RECEIPT_GEE"}
    assert nuevos[0]["payload"]["gastado_despues"] == 20 * M

    # La PMO lo compara con lo aprobado y lo pagado
    i = pmo.indicadores(c, date(2026, 12, 20))
    assert i["gastado"] == 20 * M and i["pct_gastado"] == 40
    assert i["gasto_por_concepto"] == {"MATERIALES": 12 * M, "MANO_DE_OBRA": 8 * M}
    assert i["ultimo_estado"] == {
        "estado_id": "E-0001",
        "corte": c["estados"][0]["corte"],
        "semaforo": "EN_RIESGO",
        "pct_estimado": 40,
    }
    texto = " ".join(i["alertas"])
    assert "pasa el avance aprobado" in texto and "en riesgo (E-0001)" in texto and "estima 40 %" in texto
    assert pmo.cartera([c], date(2026, 12, 20))["gastado"] == 20 * M

    # Con el contrato finalizado ya no se reporta nada
    libro.finalizar_contrato(
        {"contrato_id": "C-0001", "observacion": "Terminación anticipada por mutuo acuerdo"}, ALCALDIA
    )
    assert "finalizado" in _error(libro.reportar_gasto, gasto, EMPRESA).message


def test_gantt_y_alertas_de_gasto():
    c = _contrato()
    g = pmo.gantt(c, date(2027, 1, 30))
    h1, h2, h3 = g["hitos"]
    assert (h1["inicio"], h1["fin"], h1["situacion"]) == ("2026-12-01", "2026-12-19", "COMPLETO")
    assert h1["cumplido"] == "2026-12-20" and h1["dias_tarde"] == 1
    assert (h2["inicio"], h2["situacion"], h2["atraso_dias"], h2["en_revision"]) == ("2026-12-19", "VENCIDO", 6, 50)
    assert h3["situacion"] == "EN_CURSO" and g["corte"] == "2027-01-30"
    temprano = pmo.gantt(c, date(2026, 12, 10))["hitos"]
    assert [h["situacion"] for h in temprano] == ["COMPLETO", "PENDIENTE", "PENDIENTE"]

    # Gasto reportado frente a lo pagado (15 M), lo aprobado (20 M) y el valor (100 M)
    def alertas(gastado):
        return " ".join(pmo.indicadores(_contrato(gastado=gastado), date(2026, 12, 25))["alertas"])

    assert "va financiando $3.000.000" in alertas(18 * M)
    assert "pasa el avance aprobado ($20.000.000)" in alertas(25 * M)
    assert "más que el valor del contrato" in alertas(120 * M)
    assert "financiando" not in alertas(10 * M)

    # Sin reporte de estado por más de 15 días, se avisa
    estados = [{"estado_id": "E-0001", "corte": "2026-12-20", "semaforo": "AL_DIA", "pct_estimado": None}]
    i = pmo.indicadores(_contrato(estados=estados), date(2027, 1, 10))
    assert i["dias_sin_estado"] == 21 and any("hace 21 días" in a for a in i["alertas"])
    assert not any("hace" in a for a in pmo.indicadores(_contrato(estados=estados), date(2026, 12, 30))["alertas"])


def test_gobierno_no_gestiona_contratos_nacionales(tmp_path):
    import json

    from backend.services.cupos_libro import Libro
    from backend.tests.test_macheo import PROYECTOS, RAIZ

    comun = {"relacion_sismo": "DIRECTA", "entidad_orden": "Territorial", "municipio_divipola": "66001"}
    nacional = {"PRY2": {"entidad_orden": "Nacional"}}
    ruta = tmp_path / "procesos.json"
    proyectos = [{**comun, **p, **nacional.get(p["proyecto_id"], {})} for p in PROYECTOS]
    ruta.write_text(json.dumps({"simulado": True, "fuente": {"dataset": "prueba"}, "proyectos": proyectos}))
    datos = RAIZ / "data"
    libro = Libro(
        tmp_path / "cupos.db",
        datos / "diagnostico_actual_sismo_2026.json",
        datos / "demo" / "cupos_escenario_demo.json",
        ruta_proyectos=ruta,
    )
    libro.vista()
    nacion = "ungrd@ejemplo.com"
    libro.asignar_grupo(ALCALDIA, "GOBIERNO", "admin@ejemplo.com")
    libro.asignar_grupo(nacion, "NACION", "admin@ejemplo.com")
    libro.evaluar_proveedor({**EVAL, "financiero": FIN}, "sistema")
    for pid in ("PRY1", "PRY2"):
        libro.postular({"nit": NIT, "proyecto_id": pid, "puntaje": 80, "version_reglas": "x"}, EMPRESA)

    assert _error(libro.adjudicar, {"proyecto_id": "PRY2", "nit": NIT}, ALCALDIA).code == "FORBIDDEN"
    libro.adjudicar({"proyecto_id": "PRY2", "nit": NIT, "fecha_inicio": "2026-12-01"}, nacion)
    _doc(libro, 1, hito="H1")
    libro.reportar_avance(
        {"contrato_id": "C-0001", "nit": NIT, "hito_id": "H1", "pct": 100, "documentos": [_h(1)]}, EMPRESA
    )
    auditar = {"contrato_id": "C-0001", "avance_id": "V-0001", "decision": "APROBADO"}
    err = _error(libro.auditar_avance, auditar, ALCALDIA)
    assert err.code == "FORBIDDEN" and "Nación" in err.message
    libro.auditar_avance(auditar, nacion)
    assert _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": M}, ALCALDIA).code == "FORBIDDEN"
    assert _error(_recibir, libro, 101, M, quien=ALCALDIA).code == "FORBIDDEN"
    libro.asignar_grupo("interventor@ejemplo.com", "NACION", "admin@ejemplo.com")
    _recibir(libro, 102, M, quien="interventor@ejemplo.com")
    libro.registrar_pago({"contrato_id": "C-0001", "monto": M}, nacion)
    # El proceso territorial sí lo adjudica Gobierno
    libro.adjudicar({"proyecto_id": "PRY1", "nit": NIT, "fecha_inicio": "2026-12-01"}, ALCALDIA)
    assert sorted(libro.estado()["contratos"]) == ["C-0001", "C-0002"]


def test_api_aval_del_auditor(tmp_path, monkeypatch):
    from backend.tests import test_macheo as tm

    ofac = {"lista_id": "ofac", "estado": "coincidencia", "representante": "Ana Ficticia"}
    con_alerta = {**tm.DD_LIMPIA, "resultados": [*tm.DD_LIMPIA["resultados"], ofac]}
    monkeypatch.setattr(tm, "DD_LIMPIA", con_alerta)
    c = tm._cliente_macheo(tmp_path, monkeypatch)
    s = c.sesion
    s["usuario"] = "constructora@ejemplo.com"
    lista = c.get("/api/macheo/yo/proyectos").get_json()
    assert lista["validacion"]["semaforo"] == "SOFT_ALERT_AUDIT"
    assert c.post("/api/macheo/postular", json={"proyecto_id": "PRY1"}).status_code == 200
    assert c.get("/api/ejecucion/yo").get_json()["postulaciones"][0]["situacion"] == "EN_AVAL"
    aval = {"proyecto_id": "PRY1", "nit": NIT, "decision": "APROBADA", "observacion": OBS}
    assert c.post("/api/ejecucion/aval", json=aval).status_code == 403

    s.update(usuario="admin@ejemplo.com", admin=True)
    assert c.post("/api/grupos", json={"email": ALCALDIA, "grupo": "GOBIERNO"}).status_code == 200
    assert c.post("/api/grupos", json={"email": AUDITOR, "grupo": "NACION"}).status_code == 200

    # La alcaldía ve la postulación pendiente, pero no puede avalarla ni adjudicarla
    s.update(usuario=ALCALDIA, admin=False)
    pmo_ = c.get("/api/ejecucion/contratos").get_json()
    assert [(x["nit"], x["proyecto"]["proyecto_id"]) for x in pmo_["por_avalar"]] == [(NIT, "PRY1")]
    assert pmo_["por_adjudicar"][0]["postulantes"][0]["aval"] == {"estado": "PENDIENTE"}
    assert c.post("/api/ejecucion/aval", json=aval).status_code == 403
    r = c.post("/api/ejecucion/adjudicar", json={"proyecto_id": "PRY1", "nit": NIT})
    assert r.status_code == 422 and r.get_json()["error"]["details"]["aval"] == "PENDIENTE"

    # El auditor de la Nación no la avala; la empresa lo ve, sin la observación interna
    s["usuario"] = AUDITOR
    no = {**aval, "decision": "RECHAZADA", "observacion": "Coincidencia OFAC sin aclarar"}
    r = c.post("/api/ejecucion/aval", json=no)
    assert r.status_code == 200 and r.get_json()["aval"]["decision"] == "RECHAZADA"
    s["usuario"] = "constructora@ejemplo.com"
    yo = c.get("/api/ejecucion/yo")
    assert yo.get_json()["postulaciones"][0]["situacion"] == "NO_AVALADA" and "OFAC sin aclarar" not in yo.get_data(
        as_text=True
    )

    # Lo reconsidera y la avala: la alcaldía ya puede adjudicar, y el contrato guarda el aval
    s["usuario"] = AUDITOR
    assert c.post("/api/ejecucion/aval", json=aval).status_code == 200
    s["usuario"] = ALCALDIA
    pmo_ = c.get("/api/ejecucion/contratos").get_json()
    assert pmo_["por_avalar"] == [] and pmo_["por_adjudicar"][0]["postulantes"][0]["aval"]["estado"] == "APROBADA"
    r = c.post("/api/ejecucion/adjudicar", json={"proyecto_id": "PRY1", "nit": NIT, "fecha_inicio": "2026-12-01"})
    assert r.status_code == 200 and r.get_json()["aval"] == OBS
    eventos = c.get("/api/caps/eventos?tipo=POSTULACION_AVALADA").get_json()["eventos"]
    assert [e["payload"]["decision"] for e in eventos][:2] == ["APROBADA", "RECHAZADA"]
