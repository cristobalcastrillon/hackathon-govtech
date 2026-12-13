"""Tablero del Estado: prioridades difusas por completitud, pagos pendientes, proveedores y la ruta /api/estado."""

import functools
import sys
from datetime import date
from pathlib import Path

import pytest

from backend.services import budget_engine as be
from backend.services import tablero_estado as te
from backend.tests.test_ejecucion import (
    ALCALDIA,
    AUDITOR,
    EMPRESA,
    NIT,
    SUAVE,
    _con_postulaciones,
    _doc,
    _h,
    _recibir,
)

M = 1_000_000
HOY = date(2026, 12, 13)
EXPEDIENTE = {
    NIT: {
        "empresa_id": 7,
        "razon_social": "Empresa Prueba SAS",
        "estado": "enviada",
        "documentos": {"rut": {"subido": "2026-12-01"}, "camara_comercio": {"subido": "2026-12-01"}},
        "job_id": "job-1",
        "consulta": "done",
    }
}


def _con_contrato(tmp_path):
    """Un contrato con el hito 1 aprobado y recibido (10 M sin pagar), póliza y una factura cargada."""
    libro = _con_postulaciones(tmp_path, "PRY1", "PRY2")
    libro.adjudicar({"proyecto_id": "PRY1", "nit": NIT, "plazo_dias": 90, "fecha_inicio": "2026-11-01"}, ALCALDIA)
    _doc(libro, 1, hito="H1")
    _doc(libro, 2, tipo="POLIZA")
    libro.reportar_avance(
        {"contrato_id": "C-0001", "nit": NIT, "hito_id": "H1", "pct": 100, "documentos": [_h(1)]}, EMPRESA
    )
    libro.auditar_avance({"contrato_id": "C-0001", "avance_id": "V-0001", "decision": "APROBADO"}, AUDITOR)
    _recibir(libro, 90, 10 * M)
    _doc(libro, 3, tipo="FACTURA")
    return libro


def test_prioridad_baja_al_completarse_el_rubro():
    curva = te.curva_prioridad(95, 80, 80)
    assert curva[0] == [0, be.evaluar_prioridad(1.0, 95, 80, 80)["puntaje"]] and curva[-1] == [100, 0.0]
    puntajes = [p for _, p in curva]
    assert all(a >= b for a, b in zip(puntajes, puntajes[1:]))  # más completo, nunca más prioridad
    assert len(curva) == 100 // te.PASO_CURVA + 1


def test_prioridades_ordenadas_y_explicadas(tmp_path):
    libro = _con_postulaciones(tmp_path)
    prio = te.prioridades(libro.vista())
    rubros = prio["rubros"]
    assert [r["puntaje"] for r in rubros] == sorted((r["puntaje"] for r in rubros), reverse=True)
    for r in rubros:
        # La completitud es la brecha del motor leída al revés, y la curva pasa por el punto de hoy
        assert 0 <= r["completitud_pct"] <= 100 and r["banda"] == be.banda(r["puntaje"])
        assert r["reglas"] and r["motivo"] and sum(g for _, g in r["completitud_conjuntos"]) == pytest.approx(1, abs=0.01)
        assert [n for n, _ in r["completitud_conjuntos"]] == ["le falta mucho", "va a medias", "casi completo"]
    primero = rubros[0]
    assert primero["motivo"].startswith("Completitud") and "regla R" in primero["motivo"]
    assert prio["conjuntos_completitud"] == [
        ["le falta mucho", [0, 15, 45]],
        ["va a medias", [15, 45, 60, 90]],
        ["casi completo", [60, 90, 100]],
    ]
    assert sum(r["plata_nueva"] for r in rubros) <= prio["bolsa_libre"]


def test_tablero_con_un_contrato(tmp_path):
    libro = _con_contrato(tmp_path)
    t = te.tablero(libro.vista(), libro.estado(), EXPEDIENTE, hoy=HOY)

    r = t["recursos"]
    assert r["contratado"] == 50 * M and r["pagado"] == 0 and r["comprometido"] >= 50 * M
    assert sum(s["monto"] for s in r["barra"]) == r["total"]

    p = t["proyectos"]
    assert p["en_ejecucion"] == 1 and p["por_adjudicar"] == 1 and p["atencion"][0]["contrato_id"] == "C-0001"
    assert p["atencion"][0]["semaforo"] == "ATRASADO"  # 20 % aprobado de 47 % planeado

    f = t["facturas"]
    assert f["total"] == 10 * M and f["n"] == 1 and f["lista"][0]["factura"] and not f["lista"][0]["bloqueada"]

    prov = t["proveedores"]["lista"][0]
    assert prov["razon_social"] == "Empresa Prueba SAS" and prov["sarlaft"]["semaforo"] == "PASS"
    tiene = {d["clave"]: d["tiene"] for d in prov["documentos"]}
    assert tiene == {"rut": True, "camara_comercio": True, "sarlaft": True, "POLIZA": True, "ACTA_INICIO": False}
    assert prov["completitud_documental"] == 80.0 and prov["por_tipo"]["Factura"] == 1
    assert "empresa_id" not in prov and "job_id" not in prov  # el tablero no expone ids internos

    textos = [a["texto"] for a in t["alertas"]]
    assert "1 contrato(s) atrasado(s)" in textos and "1 pago(s) pendiente(s)" in textos


def test_pagar_quita_la_factura_y_una_nueva_sin_avance_queda_bloqueada(tmp_path):
    libro = _con_contrato(tmp_path)
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 10 * M}, ALCALDIA)
    t = te.tablero(libro.vista(), libro.estado(), hoy=HOY)
    assert t["facturas"]["lista"] == [] and t["recursos"]["pagado"] == 10 * M
    _doc(libro, 4, tipo="FACTURA")
    f = te.tablero(libro.vista(), libro.estado(), hoy=HOY)["facturas"]
    assert f["n"] == 0 and f["bloqueadas"] == 1 and f["lista"][0]["bloqueada"] and f["total"] == 0
    assert f["lista"][0]["motivo"] == "SIN_AVANCE"


def test_aprobado_sin_recibido_queda_bloqueado(tmp_path):
    libro = _con_postulaciones(tmp_path, "PRY1")
    libro.adjudicar({"proyecto_id": "PRY1", "nit": NIT, "plazo_dias": 90, "fecha_inicio": "2026-11-01"}, ALCALDIA)
    _doc(libro, 1, hito="H1")
    libro.reportar_avance(
        {"contrato_id": "C-0001", "nit": NIT, "hito_id": "H1", "pct": 100, "documentos": [_h(1)]}, EMPRESA
    )
    libro.auditar_avance({"contrato_id": "C-0001", "avance_id": "V-0001", "decision": "APROBADO"}, AUDITOR)
    f = te.tablero(libro.vista(), libro.estado(), hoy=HOY)["facturas"]
    fila = f["lista"][0]
    assert f["n"] == 0 and f["bloqueadas"] == 1 and f["sin_recibido"] == 10 * M
    assert fila["bloqueada"] and fila["motivo"] == "SIN_RECIBIDO" and fila["monto"] == 0 and fila["desde"]
    # Con una constancia parcial se paga lo recibido; el resto sigue esperando
    _recibir(libro, 2, 4 * M)
    f = te.tablero(libro.vista(), libro.estado(), hoy=HOY)["facturas"]
    fila = f["lista"][0]
    assert f["n"] == 1 and f["total"] == 4 * M and not fila["bloqueada"] and fila["sin_recibido"] == 6 * M


def test_alerta_de_postulaciones_sin_aval(tmp_path):
    libro = _con_postulaciones(tmp_path, "PRY1", "PRY2", evaluacion=SUAVE)
    t = te.tablero(libro.vista(), libro.estado(), hoy=HOY)
    assert "2 postulación(es) esperando el aval del auditor" in [a["texto"] for a in t["alertas"]]
    assert t["proveedores"]["por_semaforo"] == {"SOFT_ALERT_AUDIT": 1}


# ── Ruta /api/estado ─────────────────────────────────────────────────
flask = pytest.importorskip("flask")
WEB = Path(__file__).resolve().parents[2] / "cumplimientopro" / "web"
sys.path.insert(0, str(WEB))


def _cliente(libro, admin=False):
    import cupos_web

    app = flask.Flask(__name__, template_folder=str(WEB / "templates"))
    sesion = {"usuario": None, "admin": admin}

    def login_required(f):
        @functools.wraps(f)
        def envuelta(*a, **k):
            if not sesion["usuario"]:
                return flask.jsonify({"error": "No autenticado"}), 401
            return f(*a, **k)

        return envuelta

    app.register_blueprint(
        cupos_web.crear_blueprint(
            login_required,
            lambda: sesion["usuario"],
            libro=libro,
            es_admin=lambda: sesion["admin"],
            expedientes=lambda: EXPEDIENTE,
        )
    )
    c = app.test_client()
    c.sesion = sesion
    return c


def test_ruta_solo_para_entidades(tmp_path):
    libro = _con_contrato(tmp_path)
    c = _cliente(libro)
    assert c.get("/api/estado").status_code == 401
    c.sesion["usuario"] = "sin-grupo@ejemplo.com"
    r = c.get("/api/estado")
    assert r.status_code == 403 and "Gobierno territorial y Nación" in r.get_json()["error"]["message"]

    libro.asignar_grupo(ALCALDIA, "GOBIERNO", "admin@ejemplo.com")
    c.sesion["usuario"] = ALCALDIA
    d = c.get("/api/estado").get_json()
    assert d["proyectos"]["en_ejecucion"] == 1 and d["facturas"]["total"] == 10 * M
    assert d["proveedores"]["lista"][0]["enlaces"] == {} and d["puede_abrir_postulacion"] is False
    pagina = c.get("/estado")
    assert pagina.status_code == 200 and "Tablero del Estado".encode() in pagina.data


def test_administrador_recibe_enlaces_de_la_postulacion(tmp_path):
    c = _cliente(_con_contrato(tmp_path), admin=True)
    c.sesion["usuario"] = "admin@ejemplo.com"
    d = c.get("/api/estado").get_json()
    assert d["proveedores"]["lista"][0]["enlaces"] == {
        "rut": "/documentos/7/rut",
        "camara_comercio": "/documentos/7/camara_comercio",
        "sarlaft": "/reporte/job-1",
    }
