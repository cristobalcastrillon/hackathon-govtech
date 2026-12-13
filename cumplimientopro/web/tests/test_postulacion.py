"""Postulación de proveedores: enrutamiento por rol, registro, borrador, envío y administración."""
import io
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


@pytest.fixture(autouse=True)
def documentos_falsos(app_mod, monkeypatch, tmp_path):
    """Los PDF de prueba dicen qué son; la extracción real (texto o IA) no se llama."""
    monkeypatch.setattr(app_mod, "UPLOAD_DIR", tmp_path)

    def extraer(contenido):
        texto = contenido.decode("latin-1")
        nit = texto.split("NIT=")[1].split()[0].replace("_", " ") if "NIT=" in texto else "900123457"
        if "RUT" in texto:
            return {"tipo_documento_fuente": "RUT", "nit": nit, "razon_social": "SUMINISTROS FICTICIOS SAS",
                    "ciudad": "Bogotá", "representantes_legales": [{"nombre": "PEREZ ANA", "cedula": ""}]}
        return {"razon_social": "SUMINISTROS FICTICIOS SAS", "nit": nit, "objeto_social": "Venta",
                "representantes_legales": [{"nombre": "ANA PEREZ", "cedula": "1000000001"}]}

    monkeypatch.setattr(app_mod.ext, "extraer_camara_comercio", extraer)


def _pdf(texto):
    return (io.BytesIO(b"%PDF-1.4\n" + texto.encode() + b"\n" + b"x" * 200), "documento.pdf")


def _subir(c, tipo, texto):
    return c.post("/api/postulacion/documento", data={"tipo": tipo, "file": _pdf(texto)},
                  content_type="multipart/form-data")


def _subir_ambos(c, nit="900123457"):
    assert _subir(c, "rut", f"RUT NIT={nit}").status_code == 200
    assert _subir(c, "camara_comercio", f"CAMARA NIT={nit}").status_code == 200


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
    if app_mod.cupos_web is not None:  # panel de inicio (B2), con el enlace a postularse
        assert r.status_code == 200 and b'href="/postulacion"' in r.data
    else:
        assert r.status_code == 302 and r.headers["Location"].endswith("/postulacion")
    assert c.get("/postulacion").status_code == 200
    for vieja in ("/landing", "/register", "/planes", "/wallet"):
        assert c.get(vieja).status_code == 302


def test_registro_inicia_sesion_y_crea_borrador(app_mod):
    c, r = _registrar(app_mod, nit="901.234.567-7")
    assert r.status_code == 200, r.get_json()
    r = c.get("/")
    assert r.status_code == 200 if app_mod.cupos_web is not None else r.headers["Location"].endswith("/postulacion")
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
    _subir_ambos(c)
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
    assert _subir(c, "rut", "RUT NIT=900123457").status_code == 409
    assert c.post("/api/upload").status_code == 403


def test_proveedor_no_lanza_consultas_directas_ni_ve_admin(app_mod):
    c, _ = _registrar(app_mod)
    r = c.post("/api/analizar", json={"listas": ["ofac"], "datos": {"nombre": "Cualquier Persona"}})
    assert r.status_code == 403
    assert c.get("/api/admin/postulaciones").status_code == 403
    assert c.get("/admin").status_code == 302


def test_superadmin_va_al_listado(app_mod, lanzados):
    nit = _nit()
    c, _ = _registrar(app_mod, nit=nit)
    _subir_ambos(c, nit)
    c.post("/api/postulacion/enviar", json={"datos": {"razon_social": "Suministros Ficticios SAS", "ciudad": "Bogotá"},
                                            "representantes": [REP]})
    db = app_mod.db
    emp = db.crear_empresa("Operador", None)
    uid = db.crear_usuario(emp, "Admin", ADMIN, "Clave-larga-123")
    a = app_mod.app.test_client()
    r = a.post("/login", json={"email": ADMIN, "password": "Clave-larga-123"})
    assert r.get_json()["destino"] == "/admin"
    r = a.get("/")
    assert r.status_code == 200 if app_mod.cupos_web is not None else r.headers["Location"].endswith("/admin")
    assert a.get("/postulacion").status_code == 302
    lista = a.get("/api/admin/postulaciones").get_json()
    p = next(p for p in lista if p["nit"] == nit)
    assert p["estado"] == "enviada" and p["consulta"] and set(p["documentos"]) == {"rut", "camara_comercio"}
    assert a.get(p["documentos"]["rut"]["url"]).status_code == 200
    assert uid


def test_documentos_obligatorios_y_validados(app_mod, lanzados):
    c, _ = _registrar(app_mod, nit="900765432")
    cuerpo = {"datos": {"razon_social": "S SAS", "ciudad": "Cali"}, "representantes": [REP]}
    r = c.post("/api/postulacion/enviar", json=cuerpo)
    assert r.status_code == 400
    assert {"documentos.rut", "documentos.camara_comercio"} <= set(r.get_json()["campos"])
    # Solo PDF, cada uno en su casilla
    r = c.post("/api/postulacion/documento", data={"tipo": "rut", "file": (io.BytesIO(b"no es pdf" * 30), "rut.pdf")},
               content_type="multipart/form-data")
    assert r.status_code == 400
    assert _subir(c, "camara_comercio", "RUT NIT=900765432").status_code == 400
    assert _subir(c, "rut", "CAMARA NIT=900765432").status_code == 400
    # El NIT de los documentos debe ser el de la cuenta
    r = _subir(c, "rut", "RUT NIT=811111111")
    assert r.status_code == 200 and r.get_json()["datos"]["razon_social"]
    _subir(c, "camara_comercio", "CAMARA NIT=900765432")
    r = c.post("/api/postulacion/enviar", json=cuerpo)
    assert r.status_code == 400 and "811111111" in r.get_json()["campos"]["documentos.rut"]
    _subir(c, "rut", "RUT NIT=900765432")
    assert c.post("/api/postulacion/enviar", json=cuerpo).status_code == 200


def test_solo_la_empresa_y_el_admin_descargan_los_pdf(app_mod):
    c, _ = _registrar(app_mod, nit="900111222")
    _subir_ambos(c, "900111222")
    url = c.get("/api/postulacion").get_json()["documentos"]["camara_comercio"]["url"]
    r = c.get(url)
    assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data.startswith(b"%PDF")
    otro, _ = _registrar(app_mod)
    assert otro.get(url).status_code == 404
    assert app_mod.app.test_client().get(url).status_code == 302


def test_registro_rechaza_dv_que_no_corresponde(app_mod):
    r = _registrar(app_mod, nit="901.234.567-8")[1]
    assert r.status_code == 400 and "dígito de verificación" in r.get_json()["campos"]["nit"]


@pytest.mark.parametrize("forma", ["{n} {dv}", "{n}-{dv}", "{n}{dv}", "NIT:{n}"])
def test_nit_del_documento_con_dv_en_cualquier_forma_coincide(app_mod, lanzados, forma):
    """Caso real: la Cámara de Comercio salió del OCR como "901928149 0" y la cuenta tiene 901928149."""
    from nit import calcular_dv
    n = _nit()
    c, r = _registrar(app_mod, nit=n)
    assert r.status_code == 200
    assert _subir(c, "rut", f"RUT NIT={n}").status_code == 200
    r = _subir(c, "camara_comercio", "CAMARA NIT=" + forma.format(n=n, dv=calcular_dv(n)).replace(" ", "_"))
    assert r.get_json()["documento"]["nit"] == n, r.get_json()
    cuerpo = {"datos": {"razon_social": "S SAS", "ciudad": "Cali"}, "representantes": [REP]}
    assert c.post("/api/postulacion/enviar", json=cuerpo).status_code == 200


def test_nit_de_otra_empresa_sigue_sin_coincidir(app_mod):
    c, _ = _registrar(app_mod, nit="901928149")
    r = _subir(c, "camara_comercio", "CAMARA NIT=901928148_0")
    assert r.get_json()["documento"]["nit"] == "901928148"
    r = c.post("/api/postulacion/enviar", json={"datos": {"razon_social": "S", "ciudad": "Cali"}, "representantes": [REP]})
    assert "901928148" in r.get_json()["campos"]["documentos.camara_comercio"]


def _cliente_admin(app_mod):
    a = app_mod.app.test_client()
    if a.post("/login", json={"email": ADMIN, "password": "Clave-larga-123"}).status_code != 200:
        app_mod.db.crear_usuario(app_mod.db.crear_empresa("Operador", None), "Admin", ADMIN, "Clave-larga-123")
        assert a.post("/login", json={"email": ADMIN, "password": "Clave-larga-123"}).status_code == 200
    return a


def _enviar(c, nit):
    _subir_ambos(c, nit)
    cuerpo = {"datos": {"razon_social": "S SAS", "ciudad": "Cali"}, "representantes": [REP]}
    r = c.post("/api/postulacion/enviar", json=cuerpo)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["consulta"]["job_id"]


def _terminar(app_mod, jid, status="done", resultados=(), resumen=""):
    job = app_mod.bus.get_job(jid)
    job.update(status=status, resultados=list(resultados), resumen=resumen)
    app_mod.db.save_job(jid, job)


FALLA_FUENTE = {"lista_id": "procuraduria", "lista_nombre": "Procuraduría", "sujeto": "S SAS",
                "estado": "no_consultada", "error": "No se pudo consultar la Procuraduría: no se superó el captcha"}
FALLA_DATOS = {"lista_id": "registraduria", "lista_nombre": "Registraduría", "sujeto": "Ana Ficticia Pérez",
               "estado": "no_consultada",
               "error": "No se pudo consultar la Registraduría: la fecha de expedición no coincide con el documento"}


def test_verificacion_interrumpida_explica_la_causa_y_se_puede_reenviar(app_mod, lanzados):
    n = _nit()
    c, _ = _registrar(app_mod, nit=n)
    jid = _enviar(c, n)
    _terminar(app_mod, jid, "error", resumen="⚠️ **Consulta interrumpida** — el servidor se reinició")
    consulta = c.get("/api/postulacion").get_json()["consulta"]
    assert consulta["causa"] == "interrumpida" and consulta["puede_corregir"]

    assert c.post("/api/postulacion/reabrir").status_code == 200
    post = c.get("/api/postulacion").get_json()
    assert post["estado"] == "borrador" and post["datos"]["razon_social"] == "S SAS"
    assert post["documentos"]["rut"] and post["representantes"]       # nada se pierde
    jid2 = c.post("/api/postulacion/enviar", json={
        "datos": post["datos"], "representantes": post["representantes"]}).get_json()["consulta"]["job_id"]
    assert jid2 != jid and len(lanzados) == 2

    # El equipo de cumplimiento sigue viendo la verificación anterior
    admin = _cliente_admin(app_mod)
    fila = next(p for p in admin.get("/api/admin/postulaciones").get_json() if p["nit"] == n)
    assert fila["intentos_anteriores"] == [{"reporte_url": None, "causa": "interrumpida"}]


def test_fuente_que_rechaza_un_dato_se_marca_como_datos(app_mod, lanzados):
    n = _nit()
    c, _ = _registrar(app_mod, nit=n)
    jid = _enviar(c, n)
    _terminar(app_mod, jid, "done", resultados=[FALLA_FUENTE, FALLA_DATOS])
    consulta = c.get("/api/postulacion").get_json()["consulta"]
    assert consulta["causa"] == "datos" and consulta["puede_corregir"]
    causas = {f["fuente"]: f["causa"] for f in consulta["fallidas"]}
    assert causas == {"Procuraduría": "fuente", "Registraduría": "datos"}
    assert consulta["fallidas"][1]["motivo"].startswith("la fecha de expedición")


def test_no_se_reabre_si_no_hubo_fallas_o_sigue_en_curso(app_mod, lanzados):
    n = _nit()
    c, _ = _registrar(app_mod, nit=n)
    jid = _enviar(c, n)
    assert c.post("/api/postulacion/reabrir").status_code == 409          # en curso
    _terminar(app_mod, jid, "done", resultados=[{"lista_id": "ofac", "estado": "limpio"}])
    consulta = c.get("/api/postulacion").get_json()["consulta"]
    assert consulta["causa"] is None and not consulta["puede_corregir"]
    assert c.post("/api/postulacion/reabrir").status_code == 409          # sin fallas
    assert c.get("/api/postulacion").get_json()["estado"] == "enviada"
