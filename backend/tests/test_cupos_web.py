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
    return _cliente(tmp_path)


def _cliente(tmp_path, ruta_proyectos=None, admin=True):
    app = flask.Flask(__name__, template_folder=str(WEB / "templates"))
    sesion = {"usuario": None, "admin": admin}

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
            puede_reiniciar=lambda: sesion["admin"],
            libro=libro,
            es_admin=lambda: sesion["admin"],
        )
    )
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


def test_libro_mayor_y_proyectos_por_la_api(tmp_path):
    import json

    ruta = tmp_path / "procesos.json"
    base = {"departamento": "Caldas", "ciudad": "Manizales", "municipio_divipola": "17001", "relacion_sismo": "DIRECTA"}
    proyectos = [
        {**base, "proyecto_id": "CO1.REQ.10", "descripcion": "Reparación del acueducto afectado por el sismo",
         "precio_base": 200 * M, "unspsc": "83101500", "abierto": True},
        {**base, "proyecto_id": "CO1.REQ.11", "descripcion": "Arreglo de cubiertas por el sismo", "precio_base": 0},
    ]  # fmt: skip
    ruta.write_text(json.dumps({"simulado": True, "fuente": {"dataset": "prueba"}, "proyectos": proyectos}))
    c = _cliente(tmp_path, ruta)
    r = c.get("/libro")  # sin sesión, la actividad pública es una sección de la página de inicio
    assert r.status_code == 302 and r.headers["Location"].endswith("/#actividad")
    assert c.get("/api/proyectos").status_code == 401
    c.sesion["usuario"] = "coordinador@ejemplo.gov.co"
    assert b'id="cadena"' in c.get("/libro").data  # la página del libro (hoy titulada «Actividad»)

    d = c.get("/api/proyectos?rubro=AGUA_SANEAMIENTO&abierto=1").get_json()
    assert d["total"] == 1 and d["proyectos"][0]["proyecto_id"] == "CO1.REQ.10"
    assert c.get("/api/proyectos?limite=x").status_code == 422
    det = c.get("/api/proyectos/CO1.REQ.10").get_json()
    assert det["proyecto"]["clasificacion"]["rubro_id"] == "AGUA_SANEAMIENTO" and det["historia"]
    assert c.get("/api/proyectos/NO-EXISTE").get_json()["error"]["code"] == "NOT_FOUND"

    r = c.post("/api/caps/reservas", json={"proyecto_id": "CO1.REQ.10", "monto": str(300 * M)})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "HARD_BLOCK"
    assert c.post("/api/caps/reservas", json={"proyecto_id": "CO1.REQ.10", "monto": str(150 * M)}).status_code == 200

    r = c.post(
        "/api/proyectos/CO1.REQ.11/clasificar",
        json={"rubro_id": "VIAS_INFRAESTRUCTURA", "motivo": "Cubiertas de un puente peatonal"},
    )
    assert r.status_code == 200 and r.get_json()["ultima_operacion"]["por_tipo"] == {"PROYECTO_RECLASIFICADO": 1}
    assert c.post("/api/proyectos/sincronizar").get_json()["ultima_operacion"]["eventos"] == 0

    ev = c.get("/api/caps/eventos?entidad=proyecto:CO1.REQ.10").get_json()
    assert {e["tipo"] for e in ev["eventos"]} == {"PROYECTO_REGISTRADO", "ASIGNACION"}
    ev = c.get(
        "/api/caps/eventos?excluir=PROYECTO_REGISTRADO,PROYECTOS_SINCRONIZADOS&tipo_ledger=NEED_UPDATE"
    ).get_json()
    assert [e["tipo"] for e in ev["eventos"]] == ["PROYECTO_RECLASIFICADO"]
    assert ev["conteo_por_ledger"]["ALLOCATION"] == 1 and ev["verificacion"]["ok"]


def test_actualizar_desde_secop_baja_y_sincroniza(tmp_path, monkeypatch):
    from backend.services import secop_procesos

    base = {"departamento": "Quindío", "ciudad": "Armenia", "municipio_divipola": "63001", "relacion_sismo": "DIRECTA"}
    llamadas = []

    def descargar_falso(ruta_diagnostico, desde="2026-08-10", carpeta_crudos=None):
        llamadas.append(desde)
        proyectos = [{**base, "proyecto_id": "CO1.REQ.20", "descripcion": "Reparación de aulas por el sismo",
                      "precio_base": 80 * M, "abierto": len(llamadas) == 1}]  # fmt: skip
        return {"simulado": True, "fuente": {"dataset": "prueba"}, "conteo": {"descargados": 3, "proyectos": 1},
                "proyectos": proyectos}  # fmt: skip

    destino = tmp_path / "descarga" / "secop.json"
    monkeypatch.setenv("CUPOS_SECOP_DESCARGA", str(destino))
    monkeypatch.setenv("CUPOS_SECOP_DESDE", "2026-09-01")
    monkeypatch.setattr(secop_procesos, "descargar", descargar_falso)
    c = _cliente(tmp_path)
    assert c.post("/api/proyectos/actualizar-secop").status_code == 401
    c.sesion["usuario"] = "coordinador@ejemplo.gov.co"

    v = c.post("/api/proyectos/actualizar-secop").get_json()
    assert llamadas == ["2026-09-01"] and destino.exists()
    assert v["descarga"]["conteo"]["proyectos"] == 1
    assert v["ultima_operacion"]["por_tipo"] == {"PROYECTO_REGISTRADO": 1, "PROYECTOS_SINCRONIZADOS": 1}
    assert v["proyectos"]["ultima_sincronizacion"]["usuario"] == "coordinador@ejemplo.gov.co"
    assert v["proyectos"]["n"] == 1

    # segunda descarga: el proceso se cerró en SECOP II
    v = c.post("/api/proyectos/actualizar-secop").get_json()
    assert v["ultima_operacion"]["por_tipo"] == {"PROYECTO_ACTUALIZADO": 1, "PROYECTOS_SINCRONIZADOS": 1}
    assert c.get("/api/proyectos/CO1.REQ.20").get_json()["proyecto"]["abierto"] is False

    # sin internet: error claro y el libro no cambia
    def descargar_caido(*a, **k):
        raise secop_procesos.ErrorDescarga("datos.gov.co no respondió: prueba")

    monkeypatch.setattr(secop_procesos, "descargar", descargar_caido)
    r = c.post("/api/proyectos/actualizar-secop")
    assert r.status_code == 502 and r.get_json()["error"]["code"] == "UPSTREAM"
    assert c.get("/api/caps").get_json()["version"] == v["version"]


def test_grupos_separan_quien_puede_hacer_que(tmp_path):
    import json

    ruta = tmp_path / "procesos.json"
    comun = {"relacion_sismo": "DIRECTA", "abierto": True, "precio_base": 100 * M}
    proyectos = [
        {**comun, "proyecto_id": "CO1.REQ.30", "entidad_orden": "Territorial", "municipio_divipola": "66001",
         "descripcion": "Reparación de aulas de la sede educativa afectada por el sismo"},
        {**comun, "proyecto_id": "CO1.REQ.31", "entidad_orden": "Nacional", "municipio_divipola": "11001",
         "descripcion": "Reparación del hospital nacional afectado por el sismo"},
    ]  # fmt: skip
    ruta.write_text(json.dumps({"simulado": True, "fuente": {"dataset": "prueba"}, "proyectos": proyectos}))
    c = _cliente(tmp_path, ruta, admin=False)
    ALC, UNGRD, PROV = "alcaldia@ejemplo.gov.co", "ungrd@ejemplo.gov.co", "proveedor@ejemplo.com"

    # sin grupo: solo consulta
    c.sesion["usuario"] = ALC
    yo = c.get("/api/grupos/yo").get_json()
    assert yo["grupo"] is None and not any(v for v in yo["permisos"].values())
    assert c.get("/api/proyectos").status_code == 200
    r = c.post("/api/needs", json={"rubro_id": "AGUA_SANEAMIENTO", "monto": str(M), "descripcion": "Acueducto"})
    assert r.status_code == 403 and r.get_json()["error"]["code"] == "FORBIDDEN"
    assert c.post("/api/grupos", json={"email": ALC, "grupo": "NACION"}).status_code == 403

    # un administrador arma los grupos
    c.sesion.update(usuario="admin@ejemplo.gov.co", admin=True)
    assert c.post("/api/grupos", json={"email": UNGRD, "grupo": "NACION"}).status_code == 200
    assert c.post("/api/grupos", json={"email": "no-es-correo", "grupo": "NACION"}).status_code == 422
    assert c.post("/api/grupos", json={"email": ALC, "grupo": "OTRO"}).status_code == 422
    assert c.post("/api/grupos", json={"email": ALC, "grupo": "GOBIERNO"}).status_code == 200
    assert c.post("/api/grupos", json={"email": PROV, "grupo": "PROVEEDOR"}).status_code == 200
    c.sesion["admin"] = False

    # la Nación consulta y decide sí o no: ya no arma los grupos
    c.sesion["usuario"] = UNGRD
    r = c.post("/api/grupos", json={"email": PROV, "grupo": "GOBIERNO"})
    assert r.status_code == 403 and "administrador" in r.get_json()["error"]["message"]
    assert c.get("/api/grupos").status_code == 403  # la lista de miembros (con correos) es del administrador
    c.sesion.update(usuario="admin@ejemplo.gov.co", admin=True)
    miembros = {m["email"]: m["grupo"] for m in c.get("/api/grupos").get_json()["miembros"]}
    assert miembros == {UNGRD: "NACION", ALC: "GOBIERNO", PROV: "PROVEEDOR"}
    c.sesion.update(usuario=UNGRD, admin=False)

    # gobierno registra necesidades y reclasifica; no aprueba topes ni reserva
    c.sesion["usuario"] = ALC
    r = c.post("/api/needs", json={"rubro_id": "AGUA_SANEAMIENTO", "monto": str(M), "descripcion": "Acueducto veredal"})
    assert r.status_code == 200
    assert c.post("/api/caps/recalculate", json={"modo": "FUZZY_AUTO", "motivo": "Probar"}).status_code == 403
    r = c.post("/api/caps/reservas", json={"proyecto_id": "CO1.REQ.30", "monto": str(M)})
    assert r.status_code == 403 and "administrador" in r.get_json()["error"]["message"]
    assert c.post("/api/needs/N-0001/verify").status_code == 403

    # proveedor: solo consulta
    c.sesion["usuario"] = PROV
    assert c.get("/api/proyectos?grupo=GOBIERNO").get_json()["total"] == 1
    assert (
        c.post("/api/proyectos/CO1.REQ.30/clasificar", json={"rubro_id": "SALUD", "motivo": "x" * 6}).status_code == 403
    )

    # la Nación verifica (sí o no); reservar el cupo ya no le toca: lo hace un administrador
    c.sesion["usuario"] = UNGRD
    assert c.post("/api/needs/N-0001/verify").status_code == 200
    assert c.post("/api/caps/reservas", json={"proyecto_id": "CO1.REQ.31", "monto": str(M)}).status_code == 403
    assert (
        c.post("/api/needs", json={"rubro_id": "SALUD", "monto": str(M), "descripcion": "Hospital"}).status_code == 403
    )
    c.sesion.update(usuario="admin@ejemplo.gov.co", admin=True)
    assert c.post("/api/caps/reservas", json={"proyecto_id": "CO1.REQ.31", "monto": str(M)}).status_code == 200
    c.sesion["admin"] = False

    # el libro separa por grupo: quién lo hizo y de quién es el proyecto
    gob = c.get("/api/caps/eventos?entidad=grupo:GOBIERNO").get_json()
    assert {e["tipo"] for e in gob["eventos"]} == {"PROYECTO_REGISTRADO", "NECESIDAD_REGISTRADA"}
    nac = c.get("/api/caps/eventos?entidad=grupo:NACION").get_json()
    assert {"NECESIDAD_VERIFICADA", "ASIGNACION", "PROYECTO_REGISTRADO"} <= {e["tipo"] for e in nac["eventos"]}
    assert nac["conteo_por_grupo"]["PROVEEDOR"] == 0
    v = c.get("/api/caps").get_json()
    assert v["proyectos"]["por_grupo"]["GOBIERNO"]["n"] == 1 and v["proyectos"]["por_grupo"]["NACION"]["reservado"] == M

    # quitar a alguien del grupo lo deja en solo consulta
    c.sesion.update(usuario="admin@ejemplo.gov.co", admin=True)
    assert c.post("/api/grupos", json={"email": ALC, "grupo": None}).status_code == 200
    c.sesion["admin"] = False
    c.sesion["usuario"] = ALC
    assert c.get("/api/grupos/yo").get_json()["grupo"] is None
