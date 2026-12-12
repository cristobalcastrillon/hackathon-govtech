"""Pruebas de las rutas de cupos (blueprint de la app web) con un login de prueba."""

import functools
import sys
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")

RAIZ = Path(__file__).resolve().parents[2]
WEB = RAIZ / "cumplimientopro" / "web"
sys.path.insert(0, str(WEB))

import cupos_web

from backend.services.cupos_libro import Libro

M = 1_000_000


@pytest.fixture
def cliente(tmp_path):
    app = flask.Flask(__name__, template_folder=str(WEB / "templates"))
    sesion = {"usuario": None}

    def login_required(f):
        @functools.wraps(f)
        def envuelta(*a, **k):
            if not sesion["usuario"]:
                return flask.jsonify({"error": "No autenticado"}), 401
            return f(*a, **k)

        return envuelta

    libro = Libro(
        tmp_path / "cupos.db",
        RAIZ / "data" / "diagnostico_actual_sismo_2026.json",
        RAIZ / "data" / "demo" / "cupos_escenario_demo.json",
    )
    app.register_blueprint(cupos_web.crear_blueprint(login_required, lambda: sesion["usuario"], libro=libro))
    c = app.test_client()
    c.sesion = sesion
    return c


def test_exige_sesion(cliente):
    assert cliente.get("/api/caps").status_code == 401
    assert cliente.get("/cupos").status_code == 401


def test_flujo_completo_por_la_api(cliente):
    cliente.sesion["usuario"] = "coordinador@ejemplo.gov.co"
    assert b"Cupos por rubro" in cliente.get("/cupos").data
    v = cliente.get("/api/caps").get_json()
    assert v["totales"]["total"] == 16_300_000 * M

    r = cliente.post(
        "/api/actors/contributions",
        json={
            "actor_nombre": "Donante Prueba",
            "tipo_actor": "PRIVADO",
            "tipo_aporte": "GENERAL",
            "monto": str(1_000 * M),
        },
    )
    assert r.status_code == 200 and r.get_json()["totales"]["total"] == 16_301_000 * M

    r = cliente.post("/api/caps/reservas", json={"rubro_id": "SALUD", "monto": 10**15, "descripcion": "Compra enorme"})
    err = r.get_json()["error"]
    assert r.status_code == 409 and err["code"] == "HARD_BLOCK" and err["details"]["faltante"] > 0

    r = cliente.post(
        "/api/caps/reservas",
        json={
            "rubro_id": "SALUD",
            "monto": 50 * M,
            "descripcion": "Kits de primeros auxilios",
            "proveedor_nit": "900.123.456-7",
        },
    )
    assert r.status_code == 200
    a = r.get_json()["asignaciones"][0]
    assert a["proveedor_nit"] == "900123456" and a["usuario"] == "coordinador@ejemplo.gov.co"

    r = cliente.post(f"/api/caps/reservas/{a['asignacion_id']}/cerrar", json={"monto_final": 45 * M})
    assert r.get_json()["asignaciones"][0]["remanente"] == 5 * M

    r = cliente.post(
        "/api/needs", json={"rubro_id": "AGUA_SANEAMIENTO", "monto": 100 * M, "descripcion": "Acueducto rural"}
    )
    nid = r.get_json()["necesidades"][0]["necesidad_id"]
    r = cliente.patch(f"/api/needs/{nid}/verify")
    assert r.get_json()["necesidades"][0]["estado"] == "VERIFICADA_UNGRD"

    r = cliente.post("/api/caps/parametros", json={"exponente": 2, "motivo": "Dar más peso a la prioridad"})
    assert r.get_json()["parametros"]["exponente"] == 2

    version = r.get_json()["version"]
    r = cliente.post("/api/caps/recalculate", json={"modo": "FUZZY_AUTO", "motivo": "Aprobar", "version": version - 1})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "CONFLICT"
    r = cliente.post(
        "/api/caps/recalculate", json={"modo": "FUZZY_AUTO", "motivo": "Aprobar propuesta", "version": version}
    )
    assert r.status_code == 200 and r.get_json()["tope_vigente"]["modo"] == "FUZZY_AUTO"

    eventos = cliente.get("/api/caps/eventos").get_json()
    assert eventos["verificacion"]["ok"] and eventos["eventos"][0]["tipo"] == "PROPUESTA_APROBADA"


def test_errores_de_validacion_y_formato(cliente):
    cliente.sesion["usuario"] = "coordinador@ejemplo.gov.co"
    r = cliente.post("/api/caps/recalculate", json={"modo": "OTRO"})
    assert r.status_code == 422 and r.get_json()["error"]["code"] == "VALIDATION"
    r = cliente.post("/api/caps/reservas", data="[1,2]", content_type="application/json")
    assert r.status_code == 422
    r = cliente.post("/api/caps/libros", json={"escenario": "demo"})
    assert r.status_code == 200 and r.get_json()["simulado"] is True
