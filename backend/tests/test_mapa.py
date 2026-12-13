"""Pruebas del endpoint territorial público `GET /api/inicio/mapa` (mapa plano de la página de inicio)."""

from __future__ import annotations

import functools
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")

RAIZ = Path(__file__).resolve().parents[2]
WEB = RAIZ / "cumplimientopro" / "web"
SRC = RAIZ / "cumplimientopro" / "src"
for ruta in (str(WEB), str(SRC)):
    if ruta not in sys.path:
        sys.path.insert(0, ruta)

# Aislamiento preventivo antes de importar `app` en ejecuciones directas de este archivo.
_TMP_DIR = Path(tempfile.mkdtemp(prefix="forseti_mapa3d_test_"))
os.environ.setdefault("CUMPI_DB_PATH", str(_TMP_DIR / "pruebas.db"))
os.environ.setdefault("CUPOS_DB_PATH", str(_TMP_DIR / "cupos.db"))
os.environ.setdefault("CUMPI_SECRET", "secreto-pruebas-mapa-3d-0123456789")

import cupos_web  # noqa: E402
from backend.services.cupos_libro import Libro  # noqa: E402


def _cliente_blueprint(tmp_path: Path, ruta_proyectos: Path | None = None):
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
        ruta_proyectos=ruta_proyectos,
    )
    app.register_blueprint(
        cupos_web.crear_blueprint(
            login_required,
            lambda: sesion["usuario"],
            libro=libro,
        )
    )
    return app.test_client()


def test_api_inicio_mapa_publico_y_estructura(tmp_path, monkeypatch):

    # Libro sin proyectos cargados -> debe respaldarse en data/demo/secop_procesos_sismo.json
    c = _cliente_blueprint(tmp_path, ruta_proyectos=None)
    r = c.get("/api/inicio/mapa")
    assert r.status_code == 200
    d = r.get_json()

    # Epicentro oficial del sismo
    assert d["epicentro"] == {
        "nombre": "San José del Palmar",
        "departamento": "Chocó",
        "lat": 4.9708,
        "lon": -76.2286,
        "magnitud": 7.4,
        "fecha": "2026-08-10",
    }

    # Totales coherentes con municipios y rubros
    totales = d["totales"]
    assert totales["municipios"] > 0
    assert totales["departamentos"] > 0
    assert totales["procesos"] > 0
    assert 0 <= totales["abiertos"] <= totales["procesos"]
    assert totales["monto_cop"] > 0

    municipios = d["municipios"]
    assert len(municipios) == totales["municipios"]
    assert sum(m["procesos"] for m in municipios) == totales["procesos"]
    assert sum(m["abiertos"] for m in municipios) == totales["abiertos"]
    assert sum(m["monto_cop"] for m in municipios) == totales["monto_cop"]
    # Ordenados por procesos descendente
    conteos = [m["procesos"] for m in municipios]
    assert conteos == sorted(conteos, reverse=True)

    # Validar esquema de cada municipio y ausencia de PII
    ids = set()
    for m in municipios:
        assert m["id"] and m["id"] not in ids
        ids.add(m["id"])
        assert m["nombre"] and m["departamento"]
        assert isinstance(m["lat"], float) and m["lat"] > 0
        assert isinstance(m["lon"], float) and m["lon"] < 0
        assert m["rubro_principal"] in m["rubros"]
        assert sum(m["rubros"].values()) == m["procesos"]
        assert 1 <= len(m["muestra"]) <= 4
        for item in m["muestra"]:
            assert set(item.keys()) == {"id", "titulo", "entidad", "precio_base", "rubro", "estado"}
            assert len(item["titulo"]) <= 110
            assert "@" not in item["titulo"] and "@" not in item["entidad"]
            assert isinstance(item["precio_base"], int) and item["precio_base"] >= 0

    # Rubros totales ordenados y coherentes
    rubros = d["rubros_totales"]
    assert len(rubros) >= 4
    assert sum(x["procesos"] for x in rubros) == totales["procesos"]
    assert sum(x["monto_cop"] for x in rubros) == totales["monto_cop"]
    for rb in rubros:
        assert rb["id"] and rb["nombre"]
        assert rb["procesos"] > 0

    assert "google_maps" not in d  # el mapa plano no usa servicios externos


def test_api_inicio_mapa_sin_pii_y_desde_cache(tmp_path, monkeypatch):
    ruta = tmp_path / "procesos_pii.json"
    titulo_largo = (
        "RECONSTRUCCION DE VIVIENDAS AFECTADAS POR EL SISMO DEL 10 DE AGOSTO EN PEREIRA "
        "CONTACTO ciudadano@ejemplo.test TELEFONO 3109876543 CEDULA 1088123456 CON DETALLES ADICIONALES MUY EXTENSOS"
    )
    proyectos = [
        {
            "proyecto_id": f"CO1.REQ.900{i}",
            "descripcion": titulo_largo,
            "entidad": "ALCALDIA DE PEREIRA contacto@entidad.gov.co",
            "entidad_nit": "891480030",
            "ciudad": "Pereira",
            "municipio_nombre": "Pereira",
            "municipio_divipola": "66001",
            "departamento": "Risaralda",
            "lat": 4.781574,
            "lon": -75.712658,
            "precio_base": 500_000_000 * (i + 1),
            "abierto": i % 2 == 0,
            "estado": "Publicado",
            "relacion_sismo": "DIRECTA",
        }
        for i in range(6)
    ] + [
        # Sin coordenadas válidas: debe excluirse del mapa
        {
            "proyecto_id": "CO1.REQ.9999",
            "descripcion": "Proceso sin coordenadas del sismo",
            "entidad": "MINISTERIO NACIONAL",
            "ciudad": "Bogotá",
            "departamento": "Distrito Capital de Bogotá",
            "lat": None,
            "lon": None,
            "precio_base": 999_000_000,
            "abierto": True,
            "estado": "Publicado",
            "relacion_sismo": "DIRECTA",
        }
    ]
    ruta.write_text(json.dumps({"simulado": True, "fuente": {"dataset": "test"}, "proyectos": proyectos}), encoding="utf-8")

    c = _cliente_blueprint(tmp_path, ruta_proyectos=ruta)

    # Primera llamada (puebla caché) sin key
    r1 = c.get("/api/inicio/mapa")
    assert r1.status_code == 200
    d1 = r1.get_json()
    assert d1["totales"]["municipios"] == 1
    assert d1["totales"]["procesos"] == 6
    assert d1["totales"]["abiertos"] == 3

    m = d1["municipios"][0]
    assert m["id"] == "pereira"
    assert m["nombre"] == "Pereira"
    assert m["departamento"] == "Risaralda"
    assert len(m["muestra"]) == 4  # máximo 4 muestras por municipio
    cuerpo_texto = r1.get_data(as_text=True)
    for pii in ("ciudadano@ejemplo.test", "contacto@entidad.gov.co", "3109876543", "1088123456", "891480030"):
        assert pii not in cuerpo_texto
    for item in m["muestra"]:
        assert len(item["titulo"]) <= 110
        assert not re.search(r"\d{7,}", item["titulo"])

    # Segunda llamada (desde caché): mismos totales
    r2 = c.get("/api/inicio/mapa")
    assert r2.status_code == 200
    d2 = r2.get_json()
    assert d2["totales"] == d1["totales"]
