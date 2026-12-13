"""Postulación de proveedores: enrutamiento por rol, registro, borrador, envío y administración."""
import os
import uuid

import pytest

os.environ.setdefault("CUMPI_SECRET", "secreto-solo-para-pruebas-123456")

ADMIN = "admin-pruebas@ejemplo.test"
REP = {"nombre": "Ana Ficticia Pérez", "cedula": "1.000.000.001", "fecha_expedicion": "2010-05-03",
       "cargo": "Representante legal"}


@pytest.fixture(scope="module")
def app_mod():
    import app as app_mod
    app_mod.app.config["RATELIMIT_ENABLED"] = False
    if app_mod.limiter:
        app_mod.limiter.enabled = False
    return app_mod


@pytest.fixture(autouse=True)
def superadmin(app_mod, monkeypatch):
    monkeypatch.setattr(app_mod, "SUPERADMIN_EMAILS", {ADMIN})


@pytest.fixture()
def lanzados(app_mod, monkeypatch):
    """No se consultan fuentes reales: se registra qué se habría lanzado."""
    llamadas = []

    def falso(listas, datos, representantes, consulta_id=None):
        jid = str(uuid.uuid4())
        llamadas.append((listas, datos, representantes))
        app_mod.db.save_job(jid, {"status": "running", "datos": datos, "resultados": [], "progreso": []})
        return jid

    monkeypatch.setattr(app_mod.bus, "lanzar_busquedas_juridica", falso)
    return llamadas


def _nit():
    return str(900000000 + uuid.uuid4().int % 99999999)


def _registrar(app_mod, nit=None, email=None):
    c = app_mod.app.test_client()
    r = c.post("/api/registro", json={
        "razon_social": "Suministros Ficticios SAS", "nit": nit or _nit(), "nombre": "Contacto Prueba",
        "email": email or f"{uuid.uuid4().hex[:8]}@ejemplo.test", "password": "Clave-larga-123"})
    return c, r


def test_sin_sesion_la_raiz_lleva_a_postularse(app_mod):
    c = app_mod.app.test_client()
    r = c.get("/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/postulacion")
    assert c.get("/postulacion").status_code == 200
    for vieja in ("/landing", "/register", "/planes", "/wallet"):
        assert c.get(vieja).status_code == 302


def test_registro_inicia_sesion_y_crea_borrador(app_mod):
    c, r = _registrar(app_mod, nit="901.234.567-8")
    assert r.status_code == 200, r.get_json()
    assert c.get("/").headers["Location"].endswith("/postulacion")
    d = c.get("/api/postulacion").get_json()
    assert d["estado"] == "borrador" and d["nit"] == "901234567"
    assert d["datos"]["razon_social"] == "Suministros Ficticios SAS"


def test_registro_valida_campos(app_mod):
    c = app_mod.app.test_client()
    r = c.post("/api/registro", json={"razon_social": "<b>X</b>", "nit": "abc", "nombre": "",
                                      "email": "no-es-correo", "password": "corta"})
    assert r.status_code == 400
    assert set(r.get_json()["campos"]) == {"razon_social", "nit", "nombre", "email", "password"}


def test_registro_rechaza_nit_o_correo_repetidos(app_mod):
    nit, email = _nit(), f"{uuid.uuid4().hex[:8]}@ejemplo.test"
    assert _registrar(app_mod, nit=nit, email=email)[1].status_code == 200
    r = _registrar(app_mod, nit=nit)[1]
    assert r.status_code == 409 and "nit" in r.get_json()["campos"]
    r = _registrar(app_mod, email=email)[1]
    assert r.status_code == 409 and "email" in r.get_json()["campos"]
    # El NIT rechazado no deja una empresa huérfana
    assert app_mod.db.get_empresa_by_nit(nit)


def test_superadmin_no_puede_registrarse_como_proveedor(app_mod):
    assert _registrar(app_mod, email=ADMIN)[1].status_code == 400


def test_borrador_normaliza_y_valida(app_mod):
    c, _ = _registrar(app_mod)
    r = c.put("/api/postulacion", json={"datos": {"razon_social": "Suministros Ficticios SAS", "ciudad": "Bogotá"},
                                        "representantes": [REP]})
    assert r.status_code == 200
    rep = r.get_json()["representantes"][0]
    assert rep["cedula"] == "1000000001" and rep["fecha_expedicion"] == "03/05/2010"
    r = c.put("/api/postulacion", json={"datos": {}, "representantes": [{"nombre": "X", "cedula": "12ab"}]})
    assert r.status_code == 400 and "rep.0.cedula" in r.get_json()["campos"]


def test_enviar_exige_representante_completo(app_mod, lanzados):
    c, _ = _registrar(app_mod)
    r = c.post("/api/postulacion/enviar", json={"datos": {"razon_social": "S SAS"}, "representantes": []})
    campos = r.get_json()["campos"]
    assert r.status_code == 400 and {"datos.ciudad", "representantes"} <= set(campos)
    r = c.post("/api/postulacion/enviar", json={"datos": {"razon_social": "S SAS", "ciudad": "Cali"},
                                                "representantes": [{"nombre": "Sin Cédula"}]})
    assert r.status_code == 400 and {"rep.0.cedula", "rep.0.fecha_expedicion"} <= set(r.get_json()["campos"])
    assert not lanzados


def test_enviar_lanza_la_consulta_una_sola_vez(app_mod, lanzados):
    c, _ = _registrar(app_mod, nit="900123457")
    cuerpo = {"datos": {"razon_social": "Suministros Ficticios SAS", "ciudad": "Bogotá"}, "representantes": [REP]}
    r = c.post("/api/postulacion/enviar", json=cuerpo)
    assert r.status_code == 200, r.get_json()
    listas, datos, reps = lanzados[0]
    assert datos["tipo_persona"] == "juridica" and datos["numero_documento"] == "900123457"
    assert datos["tipo_documento"] == "NIT" and reps[0]["cedula"] == "1000000001"
    assert set(listas) == set(app_mod.LISTAS_POSTULACION)
    # Ya no se puede volver a enviar ni editar
    assert c.post("/api/postulacion/enviar", json=cuerpo).status_code == 409
    assert c.put("/api/postulacion", json=cuerpo).status_code == 409
    assert len(lanzados) == 1
    d = c.get("/api/postulacion").get_json()
    assert d["estado"] == "enviada" and d["consulta"]["status"] == "running"
    # Su propia consulta sí la ve; los documentos ya no se suben
    assert c.get(f"/api/job/{d['consulta']['job_id']}").status_code == 200
    assert c.post("/api/upload").status_code == 403


def test_proveedor_no_lanza_consultas_directas_ni_ve_admin(app_mod):
    c, _ = _registrar(app_mod)
    r = c.post("/api/analizar", json={"listas": ["ofac"], "datos": {"nombre": "Cualquier Persona"}})
    assert r.status_code == 403
    assert c.get("/api/admin/postulaciones").status_code == 403
    assert c.get("/admin").status_code == 302


def test_superadmin_va_al_listado(app_mod, lanzados):
    c, _ = _registrar(app_mod)
    c.post("/api/postulacion/enviar", json={"datos": {"razon_social": "Suministros Ficticios SAS", "ciudad": "Bogotá"},
                                            "representantes": [REP]})
    db = app_mod.db
    emp = db.crear_empresa("Operador", None)
    uid = db.crear_usuario(emp, "Admin", ADMIN, "Clave-larga-123")
    a = app_mod.app.test_client()
    r = a.post("/login", json={"email": ADMIN, "password": "Clave-larga-123"})
    assert r.get_json()["destino"] == "/admin"
    assert a.get("/").headers["Location"].endswith("/admin")
    assert a.get("/postulacion").status_code == 302
    lista = a.get("/api/admin/postulaciones").get_json()
    assert any(p["estado"] == "enviada" and p["consulta"] for p in lista)
    assert uid
