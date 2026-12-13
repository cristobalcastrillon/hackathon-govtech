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
