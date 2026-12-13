"""Tests de regresión para los hallazgos de auditoría en cupos, libro, macheo y UI."""

from __future__ import annotations

import functools
import importlib
import json
import shutil
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from backend.services import macheo as mc
from backend.services import proyectos as pr
from backend.services.cupos_libro import GOBIERNO, NACION, PROVEEDOR, ErrorCupo, Libro, _entero, cargar_proyectos

RAIZ = Path(__file__).resolve().parents[2]
WEB = RAIZ / "cumplimientopro" / "web"
BASE = RAIZ / "data" / "diagnostico_actual_sismo_2026.json"
DEMO = RAIZ / "data" / "demo" / "cupos_escenario_demo.json"
M = 1_000_000
U = "coordinador@ejemplo.gov.co"

if str(WEB) not in sys.path:
    sys.path.insert(0, str(WEB))


def _proyecto(pid, descripcion, precio, **extra):
    p = {
        "proyecto_id": pid,
        "referencia": f"REF-{pid}",
        "entidad": "Alcaldía de prueba",
        "entidad_orden": "Territorial",
        "departamento": "Risaralda",
        "ciudad": "Pereira",
        "municipio_divipola": "66001",
        "descripcion": descripcion,
        "relacion_sismo": pr.DIRECTA,
        "precio_base": precio,
        "modalidad": "Contratación directa",
        "tipo_contrato": "Obra",
        "unspsc": "72141100",
        "fase": "Presentación de oferta",
        "abierto": True,
        "adjudicado": False,
        "url": "https://community.secop.gov.co/Public/Tendering/OpportunityDetail/Index?noticeUID=1",
    }
    p.update(extra)
    return p


def _escribir_proyectos(ruta: Path, proyectos: list[dict], fuente: dict | None = None) -> None:
    datos = {
        "simulado": True,
        "fuente": fuente or {"dataset": "prueba", "url": "https://www.datos.gov.co/resource/p6dx-8zbt.json"},
        "filtro": {"version_reglas": "x"},
        "proyectos": proyectos,
    }
    ruta.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")


def _cliente_web(tmp_path, *, ruta_proyectos=None, admin=True, posts=None, jobs=None, abiertos=None):
    flask = pytest.importorskip("flask")
    import cupos_web

    sesion = {"usuario": None, "admin": admin}
    posts = posts or {}
    jobs = jobs or {}
    abiertos = abiertos or {}

    def login_required(f):
        @functools.wraps(f)
        def envuelta(*a, **k):
            if not sesion["usuario"]:
                return flask.jsonify({"error": "No autenticado"}), 401
            return f(*a, **k)

        return envuelta

    libro = Libro(tmp_path / "cupos.db", BASE, DEMO, ruta_proyectos=ruta_proyectos)
    app = flask.Flask(__name__, template_folder=str(WEB / "templates"))
    app.register_blueprint(
        cupos_web.crear_blueprint(
            login_required,
            lambda: sesion["usuario"],
            puede_reiniciar=lambda: sesion["admin"],
            libro=libro,
            es_admin=lambda: sesion["admin"],
            proveedor_actual=lambda: posts.get(sesion["usuario"]),
            consulta_de=lambda job_id: jobs.get(job_id),
            postulaciones=lambda: list(posts.values()),
            datos_abiertos=(lambda nit: abiertos[nit]) if abiertos else None,
        )
    )
    c = app.test_client()
    c.sesion = sesion
    c.libro = libro
    return c


# ── 1. pct_final / pct_disponible, tipos JSON, HARD_BLOCK en reserva, PROYECTO_ACTUALIZADO, eventos() ──


def test_pct_final_y_pct_disponible_invalidos_no_corrompen_obligado_ni_dan_500(tmp_path):
    c = _cliente_web(tmp_path)
    c.sesion["usuario"] = U

    # pct_disponible inválido -> 422 (ErrorCupo), nunca 500 ni monto negativo
    for malo in (-10, 101, "abc", True, [50], 10.5):
        r = c.post(
            "/api/caps/reservas",
            json={"rubro_id": "SALUD", "pct_disponible": malo, "descripcion": "Compra de prueba"},
        )
        assert r.status_code == 422, f"pct_disponible={malo!r} devolvió {r.status_code}"
        assert r.get_json()["error"]["code"] == "VALIDATION"

    # Reserva válida para probar cierres
    r = c.post("/api/caps/reservas", json={"rubro_id": "SALUD", "monto": 100 * M, "descripcion": "Insumos médicos"})
    assert r.status_code == 200
    aid = r.get_json()["asignaciones"][0]["asignacion_id"]
    obligado_antes = next(x for x in r.get_json()["rubros"] if x["rubro_id"] == "SALUD")["obligado"]

    # pct_final negativo, > 100 o no numérico -> 422, obligado intacto
    for malo in (-100, -1, 101, "abc", False, [80], 12.5):
        r = c.post(f"/api/caps/reservas/{aid}/cerrar", json={"pct_final": malo})
        assert r.status_code == 422, f"pct_final={malo!r} devolvió {r.status_code}"
        assert r.get_json()["error"]["code"] == "VALIDATION"

    obligado_despues = next(x for x in c.get("/api/caps").get_json()["rubros"] if x["rubro_id"] == "SALUD")["obligado"]
    assert obligado_despues == obligado_antes

    # pct_final válido en 0..100 funciona correctamente
    r = c.post(f"/api/caps/reservas/{aid}/cerrar", json={"pct_final": 80})
    assert r.status_code == 200
    assert r.get_json()["asignaciones"][0]["monto_final"] == 80 * M
    assert r.get_json()["asignaciones"][0]["remanente"] == 20 * M

    # pct_final = 0 cancela la reserva devolviendo el 100%
    r2 = c.post("/api/caps/reservas", json={"rubro_id": "SALUD", "monto": 50 * M, "descripcion": "Otra compra"})
    aid2 = r2.get_json()["asignaciones"][0]["asignacion_id"]
    r3 = c.post(f"/api/caps/reservas/{aid2}/cerrar", json={"pct_final": 0})
    assert r3.status_code == 200
    assert r3.get_json()["asignaciones"][0]["estado"] == "CANCELLED"
    assert r3.get_json()["asignaciones"][0]["remanente"] == 50 * M


def test_tipos_json_malformados_devuelven_error_cupo_sin_500(tmp_path):
    c = _cliente_web(tmp_path)
    c.sesion["usuario"] = U

    casos_http = [
        ("POST", "/api/caps/parametros", {"exponente": "abc", "motivo": "Motivo válido"}),
        ("POST", "/api/caps/parametros", {"exponente": True, "motivo": "Motivo válido"}),
        ("POST", "/api/caps/parametros", {"pisos_pct": [1, 2], "motivo": "Motivo válido"}),
        ("POST", "/api/caps/parametros", {"fase_pct": "malo", "motivo": "Motivo válido"}),
        ("POST", "/api/caps/recalculate", {"modo": "MANUAL_OVERRIDE", "porcentajes": [10, 20], "motivo": "Motivo válido"}),
        ("POST", "/api/caps/recalculate", {"modo": "MANUAL_OVERRIDE", "porcentajes": {"SALUD": True}, "motivo": "Motivo válido"}),
        ("POST", "/api/caps/recalculate", {"modo": "FUZZY_AUTO", "version": "no-numero", "motivo": "Motivo válido"}),
        ("POST", "/api/caps/recalculate", {"modo": "FUZZY_AUTO", "version": True, "motivo": "Motivo válido"}),
        ("POST", "/api/caps/reservas", {"rubro_id": ["SALUD"], "monto": 10 * M, "descripcion": "Compra válida"}),
        ("POST", "/api/caps/reservas", {"rubro_id": "SALUD", "actor_id": ["PGN"], "monto": 10 * M, "descripcion": "Compra válida"}),
        ("POST", "/api/caps/reservas", {"proyecto_id": ["CO1.REQ.1"], "monto": 10 * M, "descripcion": "Compra válida"}),
        ("POST", "/api/actors/withdrawals", {"actor_id": ["PGN"], "monto": 10 * M, "motivo": "Motivo válido"}),
        ("POST", "/api/grupos", {"email": ["a@b.co"], "grupo": "GOBIERNO"}),
        ("POST", "/api/grupos", {"email": "a@b.co", "grupo": ["GOBIERNO"]}),
    ]
    for metodo, url, body in casos_http:
        r = c.open(url, method=metodo, json=body)
        assert 400 <= r.status_code < 500, f"{metodo} {url} {body!r} devolvió {r.status_code}"
        assert "error" in r.get_json()

    # Operaciones de proveedores con tipos malformados -> ErrorCupo, nunca TypeError/ValueError
    libro = c.libro
    base_eval = {
        "nit": "900111222",
        "razon_social": "Prueba SAS",
        "semaforo": "PASS",
        "riesgo": "BAJO",
        "hallazgos": [],
        "ciiu": ["4290"],
        "contratos_secop": 1,
        "capacidad": 200 * M,
        "version_reglas": "v1",
    }
    for parche in (
        {"semaforo": ["PASS"]},
        {"riesgo": ["BAJO"]},
        {"hallazgos": ["invalido"]},
        {"hallazgos": [{"solo": "clave"}]},
        {"ciiu": {"4290": 1}},
        {"contratos_secop": "dos"},
        {"capacidad": True},
    ):
        with pytest.raises(ErrorCupo) as e:
            libro.evaluar_proveedor({**base_eval, **parche}, U)
        assert e.value.code == "VALIDATION"

    libro.evaluar_proveedor(base_eval, U)
    ruta = tmp_path / "proys.json"
    _escribir_proyectos(ruta, [_proyecto("CO1.REQ.1", "Construcción de hospital por el sismo", 50 * M)])
    libro.sincronizar_proyectos(U, ruta=ruta)
    for parche in (
        {"puntaje": "alto"},
        {"puntaje": True},
        {"componentes": [0.5]},
        {"componentes": {"texto": "no-num"}},
        {"componentes": {"texto": True}},
    ):
        with pytest.raises(ErrorCupo) as e:
            libro.postular({"nit": "900111222", "proyecto_id": "CO1.REQ.1", "version_reglas": "v1", **parche}, U)
        assert e.value.code == "VALIDATION"


def test_reservar_bloquea_proveedor_hard_block(tmp_path):
    libro = Libro(tmp_path / "cupos.db", BASE, DEMO)
    libro.vista()
    libro.evaluar_proveedor(
        {
            "nit": "800555444",
            "razon_social": "Bloqueada SAS",
            "semaforo": "HARD_BLOCK",
            "riesgo": "ALTO",
            "hallazgos": [{"codigo": "LISTA_VINCULANTE", "nivel": "HARD_BLOCK"}],
            "ciiu": ["4290"],
            "contratos_secop": 0,
            "capacidad": 200 * M,
            "version_reglas": mc.VERSION_REGLAS,
        },
        U,
    )
    # Con proveedor_nit (incluso con formato puntos y -DV) -> HARD_BLOCK
    with pytest.raises(ErrorCupo) as e1:
        libro.reservar(
            {"rubro_id": "SALUD", "monto": 10 * M, "descripcion": "Compra médica", "proveedor_nit": "800.555.444-3"},
            U,
        )
    assert e1.value.code == "HARD_BLOCK" and e1.value.http_status == 409

    # Con nit_proveedor -> HARD_BLOCK
    with pytest.raises(ErrorCupo) as e2:
        libro.reservar(
            {"rubro_id": "SALUD", "monto": 10 * M, "descripcion": "Compra médica", "nit_proveedor": "800555444"},
            U,
        )
    assert e2.value.code == "HARD_BLOCK"

    # Proveedor habilitado (PASS) sí puede recibir reserva
    libro.evaluar_proveedor(
        {
            "nit": "900777888",
            "razon_social": "Habilitada SAS",
            "semaforo": "PASS",
            "riesgo": "BAJO",
            "hallazgos": [],
            "ciiu": ["4290"],
            "contratos_secop": 2,
            "capacidad": 500 * M,
            "version_reglas": mc.VERSION_REGLAS,
        },
        U,
    )
    v = libro.reservar(
        {"rubro_id": "SALUD", "monto": 10 * M, "descripcion": "Compra habilitada", "proveedor_nit": "900777888"},
        U,
    )
    assert v["asignaciones"][0]["proveedor_nit"] == "900777888"


def test_proyecto_actualizado_recalcula_grupo(tmp_path):
    ruta = tmp_path / "proys.json"
    _escribir_proyectos(
        ruta,
        [_proyecto("CO1.REQ.90", "Reparación del hospital afectado por el sismo", 100 * M, entidad_orden="Territorial")],
    )
    libro = Libro(tmp_path / "cupos.db", BASE, DEMO, ruta_proyectos=ruta)
    assert libro.proyecto("CO1.REQ.90")["proyecto"]["grupo"] == GOBIERNO
    assert libro.proyectos(grupo=GOBIERNO)["total"] == 1

    # Cambia entidad_orden a Nacional
    _escribir_proyectos(
        ruta,
        [_proyecto("CO1.REQ.90", "Reparación del hospital afectado por el sismo", 100 * M, entidad_orden="Nacional")],
    )
    v = libro.sincronizar_proyectos(U)
    assert v["ultima_operacion"]["por_tipo"]["PROYECTO_ACTUALIZADO"] == 1
    assert libro.proyecto("CO1.REQ.90")["proyecto"]["grupo"] == NACION
    assert libro.proyectos(grupo=NACION)["total"] == 1
    assert libro.proyectos(grupo=GOBIERNO)["total"] == 0


def test_eventos_en_bd_vacia_no_devuelve_libro_none(tmp_path):
    libro = Libro(tmp_path / "vacia.db", BASE, DEMO)
    ev = libro.eventos()
    assert ev["libro"] == 1
    assert ev["verificacion"]["ok"] is True
    assert any(e["tipo"] == "ESTADO_INICIAL" for e in ev["eventos"])


# ── 2. Bypass RBAC con espacios, revocación PROVEEDOR e import como paquete ──


def test_rbac_bypass_espacios_en_grupos_bloqueado(tmp_path):
    c = _cliente_web(tmp_path, admin=False)
    OPERADOR, OTRO = "operador@ungrd.gov.co", "otro@ungrd.gov.co"

    c.sesion.update(usuario="admin@ungrd.gov.co", admin=True)
    assert c.post("/api/grupos", json={"email": OPERADOR, "grupo": NACION}).status_code == 200
    assert c.post("/api/grupos", json={"email": OTRO, "grupo": NACION}).status_code == 200
    assert c.libro.grupo_de(f"  {OTRO.upper()}  ") == NACION

    # NACION no-admin intenta degradar/expulsar a OTRO usando espacios y mayúsculas
    c.sesion.update(usuario=OPERADOR, admin=False)
    for correo_sucio in (f" {OTRO} ", f"  {OTRO.upper()}\t"):
        for destino in (PROVEEDOR, None, GOBIERNO):
            r = c.post("/api/grupos", json={"email": correo_sucio, "grupo": destino})
            assert r.status_code == 403 and r.get_json()["error"]["code"] == "FORBIDDEN"

    assert c.libro.grupo_de(OTRO) == NACION


def test_revocacion_grupo_proveedor_surte_efecto(tmp_path):
    ruta = tmp_path / "proys.json"
    _escribir_proyectos(ruta, [_proyecto("CO1.REQ.50", "Construcción de vía por el sismo", 50 * M)])
    posts = {
        "empresa@ejemplo.com": {
            "nit": "900111222",
            "razon_social": "Constructora SAS",
            "objeto_social": "Construcción de vías",
            "ciudad": "Pereira",
            "estado": "enviada",
            "job_id": "J1",
        }
    }
    c = _cliente_web(tmp_path, ruta_proyectos=ruta, admin=False, posts=posts)

    # Inicialmente la empresa postulada obtiene PROVEEDOR automáticamente
    c.sesion["usuario"] = "empresa@ejemplo.com"
    yo_antes = c.get("/api/grupos/yo").get_json()
    assert yo_antes["grupo"] == PROVEEDOR and yo_antes["permisos"]["postular"] is True

    # Admin o Nación revoca el grupo (grupo=None)
    c.sesion.update(usuario="admin@ejemplo.gov.co", admin=True)
    r = c.post("/api/grupos", json={"email": "empresa@ejemplo.com", "grupo": None})
    assert r.status_code == 200

    # La revocación persiste y bloquea postular
    c.sesion.update(usuario="empresa@ejemplo.com", admin=False)
    yo_despues = c.get("/api/grupos/yo").get_json()
    assert yo_despues["grupo"] is None and yo_despues["permisos"]["postular"] is False
    r_post = c.post("/api/macheo/postular", json={"proyecto_id": "CO1.REQ.50"})
    assert r_post.status_code == 403 and r_post.get_json()["error"]["code"] == "FORBIDDEN"

    # Re-asignar PROVEEDOR explícitamente vuelve a habilitarlo
    c.sesion.update(usuario="admin@ejemplo.gov.co", admin=True)
    assert c.post("/api/grupos", json={"email": "empresa@ejemplo.com", "grupo": PROVEEDOR}).status_code == 200
    c.sesion.update(usuario="empresa@ejemplo.com", admin=False)
    assert c.get("/api/grupos/yo").get_json()["grupo"] == PROVEEDOR


def test_import_cupos_web_como_paquete():
    mod = importlib.import_module("cumplimientopro.web.cupos_web")
    assert hasattr(mod, "crear_blueprint") and hasattr(mod, "macheo_web")


# ── 3. macheo.py: fail-closed DD, EMPRESA_NUEVA >90 días, ultimo_ano_renovado 0/None ──


def _abiertos_ok(**extra):
    rues = {
        "estado_matricula": "ACTIVA",
        "ultimo_ano_renovado": 2026,
        "fecha_matricula": "2010-03-01",
        "inscrito_proponente": True,
        "ciiu": ["4290"],
    }
    rues.update(extra.pop("rues_extra", {}))
    return {
        "nit": "900111222",
        "consultado": "2026-12-13T01:00:00-05:00",
        "errores": {},
        "rues": rues,
        "contratos": [{"familia": "7214", "unspsc": "72141100", "valor": 500 * M, "departamento": "Risaralda", "objeto": "Obra"}],
        "registro_secop": None,
        "sanciones": [],
        **extra,
    }


def test_debida_diligencia_fail_closed_error_vacio_faltantes_omitida():
    hoy = date(2026, 12, 13)
    ab = _abiertos_ok()

    # 1. Job en status=="error" NO es EN_CURSO; reporta ERROR y compuertas -> PENDIENTE / no habilitado
    dd_err = mc.debida_diligencia({"status": "error", "resultados": []})
    assert dd_err["estado"] == "ERROR"
    p_err = mc.compuertas(dd_err, ab, hoy)
    assert p_err["semaforo"] == "PENDIENTE" and not p_err["habilitado"]
    assert any(h["codigo"] == "DD_ERROR" for h in p_err["hallazgos"])

    # 2. resultados vacío -> NO PASS (fail-closed -> PENDIENTE)
    dd_vacio = mc.debida_diligencia({"status": "done", "resultados": []})
    p_vacio = mc.compuertas(dd_vacio, ab, hoy)
    assert p_vacio["semaforo"] == "PENDIENTE" and not p_vacio["habilitado"]
    assert any(h["codigo"] == "DD_INCOMPLETA" for h in p_vacio["hallazgos"])

    # 3. Falta lista vinculante (solo onu y procuraduria) -> PENDIENTE
    dd_parcial = mc.debida_diligencia(
        {
            "status": "done",
            "resultados": [
                {"lista_id": "onu", "estado": "limpio", "es_empresa": True},
                {"lista_id": "procuraduria", "estado": "limpio"},
            ],
        }
    )
    p_parcial = mc.compuertas(dd_parcial, ab, hoy)
    assert p_parcial["semaforo"] == "PENDIENTE" and not p_parcial["habilitado"]
    assert "contraloria" in dd_parcial["vinculantes_faltantes"]

    # 4. Contraloría solo omitida (nunca consultada para ningún representante) -> PENDIENTE
    dd_omitida = mc.debida_diligencia(
        {
            "status": "done",
            "resultados": [
                {"lista_id": "onu", "estado": "limpio", "es_empresa": True},
                {"lista_id": "procuraduria", "estado": "limpio"},
                {"lista_id": "contraloria", "estado": "omitida", "es_empresa": True},
            ],
        }
    )
    p_omitida = mc.compuertas(dd_omitida, ab, hoy)
    assert p_omitida["semaforo"] == "PENDIENTE" and not p_omitida["habilitado"]

    # 5. Contraloría omitida para NIT pero consultada limpia para el representante -> PASS
    dd_nit_mas_rep = mc.debida_diligencia(
        {
            "status": "done",
            "resultados": [
                {"lista_id": "onu", "estado": "limpio", "es_empresa": True},
                {"lista_id": "procuraduria", "estado": "limpio"},
                {"lista_id": "contraloria", "estado": "omitida", "es_empresa": True},
                {"lista_id": "contraloria", "estado": "limpio", "es_empresa": False},
            ],
        }
    )
    p_ok = mc.compuertas(dd_nit_mas_rep, ab, hoy)
    assert p_ok["semaforo"] == "PASS" and p_ok["habilitado"]


def test_empresa_nueva_despues_de_90_dias_y_rues_sin_renovar_cero_o_none():
    hoy = date(2026, 12, 13)
    dd_ok = mc.debida_diligencia(
        {
            "status": "done",
            "resultados": [
                {"lista_id": "onu", "estado": "limpio", "es_empresa": True},
                {"lista_id": "procuraduria", "estado": "limpio"},
                {"lista_id": "contraloria", "estado": "limpio"},
            ],
        }
    )

    # Empresa creada 122 días DESPUÉS del sismo (2026-08-10) debe disparar EMPRESA_NUEVA
    ab_post = _abiertos_ok(rues_extra={"fecha_matricula": "2026-12-10"})
    p_post = mc.compuertas(dd_ok, ab_post, hoy)
    assert p_post["semaforo"] == "SOFT_ALERT_AUDIT"
    assert any(h["codigo"] == "EMPRESA_NUEVA" for h in p_post["hallazgos"])
    perf = mc.perfil({"nit": "900111222", "razon_social": "Nueva SAS"}, ab_post, dd_ok, hoy)
    assert perf["empresa_nueva"] is True and perf["capacidad"] == mc.PARAMETROS["capacidad_piso"]

    # Frontera exacta: 90 días antes (2026-05-12) alerta; 91 días antes (2026-05-11) no alerta
    p_90 = mc.compuertas(dd_ok, _abiertos_ok(rues_extra={"fecha_matricula": "2026-05-12"}), hoy)
    assert any(h["codigo"] == "EMPRESA_NUEVA" for h in p_90["hallazgos"])
    p_91 = mc.compuertas(dd_ok, _abiertos_ok(rues_extra={"fecha_matricula": "2026-05-11"}), hoy)
    assert not any(h["codigo"] == "EMPRESA_NUEVA" for h in p_91["hallazgos"])

    # ultimo_ano_renovado en 0 o None dispara RUES_SIN_RENOVAR (HARD_BLOCK)
    for renov in (0, None):
        p_ren = mc.compuertas(dd_ok, _abiertos_ok(rues_extra={"ultimo_ano_renovado": renov}), hoy)
        assert p_ren["semaforo"] == "HARD_BLOCK" and not p_ren["habilitado"]
        assert any(h["codigo"] == "RUES_SIN_RENOVAR" for h in p_ren["hallazgos"])


# ── 4. Stored XSS: URLs javascript:/data: rechazadas ──


def test_cargar_proyectos_filtra_urls_no_http(tmp_path):
    ruta = tmp_path / "xss.json"
    _escribir_proyectos(
        ruta,
        [
            _proyecto("CO1.REQ.1", "Sismo obra", 10 * M, url="javascript:alert(1)"),
            _proyecto("CO1.REQ.2", "Sismo obra", 10 * M, url="  JAVASCRIPT:alert(document.cookie) "),
            _proyecto("CO1.REQ.3", "Sismo obra", 10 * M, url="data:text/html,<script>alert(1)</script>"),
            _proyecto("CO1.REQ.4", "Sismo obra", 10 * M, url="https://community.secop.gov.co/x"),
        ],
        fuente={"dataset": "prueba", "url": "javascript:alert(99)"},
    )
    datos = cargar_proyectos(ruta)
    assert datos["fuente"]["url"] is None
    urls = {p["proyecto_id"]: p["url"] for p in datos["proyectos"]}
    assert urls["CO1.REQ.1"] is None
    assert urls["CO1.REQ.2"] is None
    assert urls["CO1.REQ.3"] is None
    assert urls["CO1.REQ.4"] == "https://community.secop.gov.co/x"


# ── 5. Montos colombianos: _entero y millonesAPesos ──


def test_entero_no_borra_puntos_ni_comas_decimales():
    assert _entero("1500000000", "monto") == 1_500_000_000
    assert _entero(" 2500000 ", "monto") == 2_500_000
    assert _entero(10.0, "monto") == 10
    for malo in ("10.5", "10,5", "1.500", "1,500", "10.0", "1..2", float("inf"), float("nan")):
        with pytest.raises(ErrorCupo) as e:
            _entero(malo, "monto")
        assert e.value.code == "VALIDATION"


@pytest.mark.skipif(shutil.which("node") is None, reason="node no disponible")
def test_js_millones_a_pesos_y_url_segura():
    js_comun = (WEB / "static" / "cupos_comun.js").read_text(encoding="utf-8")
    script = f"""
{js_comun}
const assert = require("assert");
// Separadores colombianos de miles (.) y decimal (,)
assert.strictEqual(millonesAPesos("1500"), "1500000000");
assert.strictEqual(millonesAPesos("1.500"), "1500000000");
assert.strictEqual(millonesAPesos("1.500.000"), "1500000000000");
assert.strictEqual(millonesAPesos("1.500,5"), "1500500000");
assert.strictEqual(millonesAPesos("1.500.000,25"), "1500000250000");
assert.strictEqual(millonesAPesos("2,5"), "2500000");
assert.strictEqual(millonesAPesos("2.5"), "2500000");
assert.strictEqual(millonesAPesos("0.125"), "125000");
assert.strictEqual(millonesAPesos("-1.500"), "-1500000000");
assert.strictEqual(millonesAPesos("-1.500,25"), "-1500250000");
assert.strictEqual(millonesAPesos("0"), "0");
for (const bad of ["", "abc", "1.5.0", "1,5,0", "1,5.0", "1.500,"]) {{
  let failed = false;
  try {{ millonesAPesos(bad); }} catch {{ failed = true; }}
  assert.strictEqual(failed, true, "debió rechazar: " + bad);
}}
// urlSegura
assert.strictEqual(urlSegura("javascript:alert(1)"), "");
assert.strictEqual(urlSegura("  JaVaScRiPt:alert(1)"), "");
assert.strictEqual(urlSegura("data:text/html,<b>x</b>"), "");
assert.strictEqual(urlSegura("vbscript:msgbox(1)"), "");
assert.strictEqual(urlSegura("https://community.secop.gov.co/test"), "https://community.secop.gov.co/test");
assert.strictEqual(urlSegura("http://example.org/a?b=1"), "http://example.org/a?b=1");
"""
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


# ── 6. SQLite closing, estado() sin BEGIN IMMEDIATE, caché Servicio.modelo() ──


def test_estado_solo_lectura_sin_begin_immediate_y_cierra_conexiones(tmp_path):
    libro = Libro(tmp_path / "cupos.db", BASE, DEMO)
    libro.vista()  # abre libro inicial

    sentencias: list[str] = []
    cerradas: list[bool] = []
    orig_conectar = libro._conectar

    class ConnEspia:
        def __init__(self, real: sqlite3.Connection):
            self._real = real

        def execute(self, sql, *args, **kwargs):
            sentencias.append(sql.strip().upper())
            return self._real.execute(sql, *args, **kwargs)

        def close(self):
            cerradas.append(True)
            return self._real.close()

        def __getattr__(self, name):
            return getattr(self._real, name)

    libro._conectar = lambda: ConnEspia(orig_conectar())

    est = libro.estado()
    assert est["libro"] == 1
    assert not any("BEGIN IMMEDIATE" in s for s in sentencias), f"estado() usó BEGIN IMMEDIATE: {sentencias}"
    assert cerradas == [True], "estado() no cerró la conexión SQLite"


def test_servicio_modelo_invalida_cache_cuando_cambia_descripcion_o_precio(tmp_path):
    import macheo_web

    ruta = tmp_path / "proys.json"
    _escribir_proyectos(
        ruta,
        [
            _proyecto("CO1.REQ.1", "Construcción de puente vehicular en zona afectada", 100 * M),
            _proyecto("CO1.REQ.2", "Suministro de alimentos para albergues", 80 * M, unspsc="90101600"),
        ],
    )
    libro = Libro(tmp_path / "cupos.db", BASE, DEMO, ruta_proyectos=ruta)
    libro.vista()
    srv = macheo_web.Servicio(lambda: libro, ruta_afinidad=tmp_path / "inexistente.json")

    m1 = srv.modelo()
    assert srv.modelo() is m1  # misma firma -> reutiliza caché
    assert m1.proyectos[m1.indice["CO1.REQ.1"]]["precio_base"] == 100 * M

    # Cambia precio_base y descripcion (sin cambiar proyecto_id/rubro_id/abierto/unspsc)
    _escribir_proyectos(
        ruta,
        [
            _proyecto("CO1.REQ.1", "Rehabilitación de vía terciaria y muro de contención", 950 * M),
            _proyecto("CO1.REQ.2", "Suministro de alimentos para albergues", 80 * M, unspsc="90101600"),
        ],
    )
    libro.sincronizar_proyectos(U)

    m2 = srv.modelo()
    assert m2 is not m1
    p_act = m2.proyectos[m2.indice["CO1.REQ.1"]]
    assert p_act["precio_base"] == 950 * M
    assert "muro de contención" in p_act["descripcion"]


# ── 7. Regresiones UI / JS / HTML ──


def test_ui_static_fixes_y_sintaxis_js():
    static = WEB / "static"
    templates = WEB / "templates"

    if shutil.which("node"):
        for nombre in ("cupos_comun.js", "cupos.js", "libro.js", "macheo.js"):
            res = subprocess.run(["node", "--check", str(static / nombre)], capture_output=True, text=True, check=False)
            assert res.returncode == 0, f"Error de sintaxis en {nombre}: {res.stderr}"

    libro_js = (static / "libro.js").read_text(encoding="utf-8")
    linea_fp_grupo = libro_js.split('$("fp-grupo").addEventListener("change"')[1].splitlines()[0]
    assert "cargarProyectos()" in linea_fp_grupo and "pintarGrupos()" in linea_fp_grupo
    assert "evaluar_proveedor:" in libro_js and "postular:" in libro_js
    assert "urlSegura(f.url)" in libro_js and "urlSegura(p.url)" in libro_js

    macheo_js = (static / "macheo.js").read_text(encoding="utf-8")
    assert 'replaceAll("_", " ")' in macheo_js
    assert "sin año de renovación" in macheo_js
    assert "urlSegura(r.url)" in macheo_js
    mostrar_fn = macheo_js.split("function mostrar(")[1].split("function cargarPropio")[0]
    assert 'GRUPO = ""' in mostrar_fn

    cupos_html = (templates / "cupos.html").read_text(encoding="utf-8")
    cupos_js = (static / "cupos.js").read_text(encoding="utf-8")
    assert 'id="btn-aporte"' in cupos_html
    assert 'btn.dataset.permiso = retiro ? "retirar" : "aportar"' in cupos_js
