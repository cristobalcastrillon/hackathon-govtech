"""Rutas web de precios de referencia (bloque B4), con la base real versionada en data/demo."""

import pytest

from backend.services import price_benchmark as pb
from backend.tests.test_cupos_web import _cliente

pytestmark = pytest.mark.skipif(not pb.RUTA_REFERENCIA.exists(), reason="Falta data/demo/precios_referencia_tvec.json")

CARPA = {"descripcion": "Carpa 3x3 blanca con paredes y estructura", "unidad": "Unidad", "cantidad": 10}


def test_consulta_de_precios(tmp_path):
    c = _cliente(tmp_path)
    assert c.post("/api/precios/consultar", json={"items": [CARPA | {"precio_unitario": 1}]}).status_code == 401
    c.sesion["usuario"] = "alcaldia@ejemplo.gov.co"
    assert b"Precios de referencia" in c.get("/precios").data

    r = c.post("/api/precios/consultar", json={"items": [CARPA | {"precio_unitario": 9_000_000}]})
    assert r.status_code == 200
    d = r.get_json()
    assert d["semaforo"] == "HARD_BLOCK" and d["sobrecosto_estimado"] > 0
    x = d["items"][0]
    assert x["referencia"]["cl"] < x["referencia"]["uwl"] < x["referencia"]["ucl"] < 9_000_000
    assert len(x["puntos"]) == x["referencia"]["n"] and {"precio_vp", "fecha", "orden"} <= x["puntos"][0].keys()

    ok = c.post("/api/precios/consultar", json={"items": [CARPA | {"precio_unitario": 2_500_000}]}).get_json()
    assert ok["semaforo"] == "PASS"

    err = c.post("/api/precios/consultar", json={"items": []})
    assert err.status_code == 422 and err.get_json()["error"]["code"] == "VALIDATION"

    f = c.get("/api/precios/fuente").get_json()
    assert f["items"] > 1000 and len(f["sha256"]) == 64 and "2025" in {str(a) for a in f["ipc"]}


def test_revision_de_factura_por_la_api_exige_contrato(tmp_path):
    c = _cliente(tmp_path)
    c.sesion["usuario"] = "alcaldia@ejemplo.gov.co"
    r = c.post("/api/ejecucion/contrato/C-9999/precios", json={"documento": "0" * 64, "items": [CARPA | {"precio_unitario": 1}]})
    assert r.status_code == 404
    r = c.post("/api/ejecucion/contrato/C-9999/precios/aval", json={"revision_id": "R-0001", "decision": "RECHAZADA"})
    assert r.status_code == 404


def test_factura_de_prueba_se_lee_y_se_revisa(tmp_path, monkeypatch):
    import io

    from backend.tests.test_ejecucion import ALCALDIA, NIT
    from backend.tests.test_macheo import _cliente_macheo

    monkeypatch.setenv("FACTURAS_IA", "0")  # el XML se lee sin IA
    c = _cliente_macheo(tmp_path, monkeypatch)
    s = c.sesion
    s["usuario"] = "constructora@ejemplo.com"
    c.get("/api/macheo/yo/proyectos")
    c.post("/api/macheo/postular", json={"proyecto_id": "PRY1"})
    s.update(usuario="admin@ejemplo.com", admin=True)
    c.post("/api/grupos", json={"email": ALCALDIA, "grupo": "GOBIERNO"})
    s.update(usuario=ALCALDIA, admin=False)
    assert c.post("/api/ejecucion/adjudicar", json={"proyecto_id": "PRY1", "nit": NIT, "fecha_inicio": "2026-12-01"}).status_code == 200

    # La empresa descarga la factura de prueba (DIAN simulada) y la carga como XML
    s["usuario"] = "constructora@ejemplo.com"
    xml = c.get("/api/ejecucion/contrato/C-0001/factura-prueba")
    assert xml.status_code == 200 and xml.mimetype == "application/xml" and b"DIAN SIMULADA" in xml.data
    caro = c.get("/api/ejecucion/contrato/C-0001/factura-prueba?sobrecosto=1").data
    hashes = []
    for datos, nombre in ((xml.data, "factura.xml"), (caro, "factura cara.xml")):
        r = c.post("/api/ejecucion/contrato/C-0001/documentos", data={"archivo": (io.BytesIO(datos), nombre), "tipo_documento": "FACTURA"}, content_type="multipart/form-data")
        assert r.status_code == 200
        hashes.append(next(d["hash"] for d in r.get_json()["documentos"] if d["nombre"] == nombre))
    malo = {"archivo": (io.BytesIO(b"hola"), "factura.xml"), "tipo_documento": "FACTURA"}
    assert c.post("/api/ejecucion/contrato/C-0001/documentos", data=malo, content_type="multipart/form-data").status_code == 422

    # Leerla no escribe en el libro: devuelve los ítems y lo que diría la DIAN
    lectura = c.post("/api/ejecucion/contrato/C-0001/factura/leer", json={"documento": hashes[0]}).get_json()
    assert lectura["fuente"] == "XML_UBL" and lectura["dian"]["estado"] == "VALIDADA_DIAN" and lectura["ia_disponible"] is False
    items = lectura["factura"]["items"]
    assert len(items) == 3 and lectura["factura"]["nit_emisor"] == NIT
    assert c.get("/api/ejecucion/contrato/C-0001").get_json()["revisiones_precio"] == []

    r = c.post("/api/ejecucion/contrato/C-0001/precios", json={"documento": hashes[0], "items": items})
    assert r.status_code == 200, r.get_json()
    rev = r.get_json()["revisiones_precio"][0]
    assert rev["semaforo_precio"] == "PASS" and rev["dian"]["estado"] == "VALIDADA_DIAN" and rev["factura"]["lectura"] == "XML_UBL"
    # Precio normal, pero el contrato aún no reporta avance: cobra por delante de la obra y va al auditor
    assert rev["semaforo"] == "SOFT_ALERT_AUDIT" and {v["regla"]: v["estado"] for v in rev["validacion"]}["AVANCE"] == "ALERTA"

    # La de sobrecosto: los ítems vienen del XML y la carpa queda bloqueada
    items = c.post("/api/ejecucion/contrato/C-0001/factura/leer", json={"documento": hashes[1]}).get_json()["factura"]["items"]
    rev = c.post("/api/ejecucion/contrato/C-0001/precios", json={"documento": hashes[1], "items": items}).get_json()["revisiones_precio"][0]
    assert rev["semaforo"] == "HARD_BLOCK" and rev["dian"]["estado"] == "VALIDADA_DIAN" and rev["sobrecosto_estimado"] > 0
    # Cambiar el precio en el navegador no sirve: los ítems deben sumar lo que dice el XML
    otro = c.get("/api/ejecucion/contrato/C-0001/factura-prueba?sobrecosto=1").data
    r = c.post("/api/ejecucion/contrato/C-0001/documentos", data={"archivo": (io.BytesIO(otro), "otra.xml"), "tipo_documento": "FACTURA"}, content_type="multipart/form-data")
    h = next(d["hash"] for d in r.get_json()["documentos"] if d["nombre"] == "otra.xml")
    barato = [{**x, "precio_unitario": 3_000_000} if "Carpa" in x["descripcion"] else x for x in items]
    r = c.post("/api/ejecucion/contrato/C-0001/precios", json={"documento": h, "items": barato})
    assert r.status_code == 422 and "suman" in r.get_json()["error"]["message"]
