"""Tests de regresión para los hallazgos críticos y altos de la auditoría de CumplimientoPRO."""
import io
import os
import re
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("CUMPI_SECRET", "secreto-solo-para-pruebas-123456")

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
WEB = ROOT / "web"


# ── 1. BDME: sin proxies públicos gratuitos y con TLS verificado ─────────

def test_bdme_sin_proxies_publicos_ni_tls_desactivado(monkeypatch):
    import buscar_bdme as bdme
    import buscadores as bus

    src_bdme = (SRC / "buscar_bdme.py").read_text(encoding="utf-8")
    src_bus = (WEB / "buscadores.py").read_text(encoding="utf-8")
    for texto in (src_bdme, src_bus):
        assert "proxyscrape" not in texto.lower()
        assert "geonode" not in texto.lower()
    assert "verify=False" not in src_bdme
    assert "ignore_https_errors=True" not in src_bdme
    assert "--ignore-certificate-errors" not in src_bdme
    assert "/tmp/bdme_" not in src_bdme

    # Sin COLOMBIA_PROXY no debe descargar nada ni devolver proxy anónimo
    monkeypatch.delenv("COLOMBIA_PROXY", raising=False)
    monkeypatch.setattr(bdme, "COLOMBIA_PROXY", "")

    def prohibido(*a, **k):
        raise AssertionError("No debe hacer peticiones a listas de proxies públicos")

    monkeypatch.setattr(bdme.requests, "get", prohibido)
    monkeypatch.setattr(bus.requests, "get", prohibido)
    monkeypatch.setattr(bdme, "_check_portal_reachable", lambda *a, **k: False)
    monkeypatch.setattr(bus, "_bdme_portal_direct", lambda *a, **k: False)

    assert bdme._encontrar_proxy_colombiano() == ""
    assert bdme.consultar_bdme("28979", "10000001", "2") is None
    assert bus._bdme_find_proxy_fast() == ""

    # Con COLOMBIA_PROXY explícito, se respeta
    monkeypatch.setenv("COLOMBIA_PROXY", "http://proxy.corp.local:8080")
    assert bdme._encontrar_proxy_colombiano() == "http://proxy.corp.local:8080"
    assert bus._bdme_find_proxy_fast() == "http://proxy.corp.local:8080"


# ── 2. matcher_nombres: IndiceTokens por variante, FORMAS_SOCIETARIAS y _RE_UNIR ──

def test_indice_tokens_no_mezcla_tokens_entre_alias():
    import matcher_nombres as mn

    idx = mn.IndiceTokens()
    idx.agregar(1, ["JUAN MARTINEZ", "CARLOS PEREZ"])
    idx.agregar(2, ["JUAN PEREZ"])
    idx.construir()

    # No debe cruzar JUAN (nombre) con PEREZ (alias) del registro 1
    assert idx.buscar("JUAN PEREZ") == {2}
    assert idx.buscar("JUAN MARTINEZ") == {1}
    assert idx.buscar("CARLOS PEREZ") == {1}
    # buscar_parcial tampoco debe mezclar tokens entre variantes
    parcial = idx.buscar_parcial("JUAN PEREZ", min_tokens=2, min_fraccion=1.0)
    assert 1 not in parcial and 2 in parcial


def test_formas_societarias_no_borra_apellidos_cortos():
    import matcher_nombres as mn

    for apellido in ("SA", "CO", "EN"):
        assert apellido not in mn.FORMAS_SOCIETARIAS
    assert mn.tokens_consulta("JUAN SA") == ["JUAN", "SA"]
    assert mn.tokens_consulta("LUIS CO") == ["LUIS", "CO"]
    assert mn.tokens_consulta("MARIA EN") == ["MARIA", "EN"]
    # Formas societarias inequívocas y "EN LIQUIDACION" siguen ignorándose
    assert mn.tokens_consulta("CONSTRUCTORA ABC SAS") == ["CONSTRUCTORA", "ABC"]
    assert mn.tokens_consulta("CONSTRUCTORA ABC EN LIQUIDACION") == ["CONSTRUCTORA", "ABC"]
    assert mn.tokens_consulta("CONSTRUCTORA ABC SA", es_empresa=True) == ["CONSTRUCTORA", "ABC"]
    assert mn.detalle("CONSTRUCTORA ABC SAS", "CONSTRUCTORA ABC SAS")["tipo"] == "exacta"


def test_re_unir_no_fusiona_iniciales_con_apellido():
    import matcher_nombres as mn

    assert mn.normalizar("J.PEREZ") == "J PEREZ"
    assert mn.tokens_consulta("J.PEREZ") == ["PEREZ"]
    assert mn.normalizar("DR.JUAN") == "DR JUAN"
    assert mn.normalizar("CONSTRUCTORA ABC S.A.S.") == "CONSTRUCTORA ABC SAS"
    assert mn.tokens_consulta("CONSTRUCTORA ABC S.A.S.") == ["CONSTRUCTORA", "ABC"]
    assert mn.normalizar("O'BRIEN") == "OBRIEN"


# ── 3. Validación estricta de PDFs (RUT / Cámara de Comercio) ────────────

@pytest.fixture()
def cliente_postulacion(monkeypatch, tmp_path):
    import app as app_mod
    app_mod.app.config["RATELIMIT_ENABLED"] = False
    if app_mod.limiter:
        app_mod.limiter.enabled = False
    monkeypatch.setattr(app_mod, "UPLOAD_DIR", tmp_path)
    c = app_mod.app.test_client()
    nit = str(900100000 + uuid.uuid4().int % 899999)
    r = c.post("/api/registro", json={
        "razon_social": "Empresa Test SAS", "nit": nit, "nombre": "Contacto",
        "email": f"{uuid.uuid4().hex[:8]}@ejemplo.test", "password": "Clave-larga-123",
    })
    assert r.status_code == 200
    c.nit = nit
    return app_mod, c


def test_pdf_basura_o_vacio_es_rechazado(cliente_postulacion):
    _, c = cliente_postulacion
    r = c.post("/api/postulacion/documento",
               data={"tipo": "rut", "file": (io.BytesIO(b"%PDF-1"), "rut.pdf")},
               content_type="multipart/form-data")
    assert r.status_code == 400
    assert "vacío" in r.get_json()["error"].lower() or "corrupto" in r.get_json()["error"].lower()


@pytest.mark.parametrize("datos_rut", [
    {"error": "No se pudo leer el PDF"},
    {},
    {"tipo_documento_fuente": "RUT", "razon_social": "Empresa Test SAS", "nit": ""},
])
def test_enviar_rechaza_pdf_con_error_no_reconocido_o_sin_nit(cliente_postulacion, monkeypatch, datos_rut):
    app_mod, c = cliente_postulacion

    def extraer_falso(contenido):
        if b"CAMARA_OK" in contenido:
            return {"razon_social": "Empresa Test SAS", "nit": c.nit, "objeto_social": "Servicios"}
        return dict(datos_rut)

    monkeypatch.setattr(app_mod.ext, "extraer_camara_comercio", extraer_falso)
    pdf_rut = (io.BytesIO(b"%PDF-1.4\nRUT_BAD\n" + b"x" * 200), "rut.pdf")
    pdf_cam = (io.BytesIO(b"%PDF-1.4\nCAMARA_OK\n" + b"x" * 200), "camara.pdf")
    assert c.post("/api/postulacion/documento", data={"tipo": "rut", "file": pdf_rut},
                  content_type="multipart/form-data").status_code == 200
    assert c.post("/api/postulacion/documento", data={"tipo": "camara_comercio", "file": pdf_cam},
                  content_type="multipart/form-data").status_code == 200

    rep = {"nombre": "Ana Pérez", "cedula": "1000000001", "fecha_expedicion": "03/05/2010"}
    r = c.post("/api/postulacion/enviar",
               json={"datos": {"razon_social": "Empresa Test SAS", "ciudad": "Bogotá"}, "representantes": [rep]})
    assert r.status_code == 400
    assert "documentos.rut" in r.get_json()["campos"]


def test_documento_intercambiado_se_detecta_incluso_con_error(cliente_postulacion, monkeypatch):
    app_mod, c = cliente_postulacion

    # Cámara con campo error en casilla RUT -> debe rechazarse como intercambiado
    monkeypatch.setattr(
        app_mod.ext, "extraer_camara_comercio",
        lambda _: {"error": "lectura parcial", "objeto_social": "Comercio", "representantes_legales": [{"nombre": "A"}]},
    )
    pdf = (io.BytesIO(b"%PDF-1.4\n" + b"x" * 200), "camara.pdf")
    r = c.post("/api/postulacion/documento", data={"tipo": "rut", "file": pdf},
               content_type="multipart/form-data")
    assert r.status_code == 400
    assert "Cámara de Comercio" in r.get_json()["error"]

    # RUT con campo error en casilla Cámara -> debe rechazarse como intercambiado
    monkeypatch.setattr(
        app_mod.ext, "extraer_camara_comercio",
        lambda _: {"error": "lectura parcial", "tipo_documento_fuente": "RUT"},
    )
    pdf2 = (io.BytesIO(b"%PDF-1.4\n" + b"x" * 200), "rut.pdf")
    r2 = c.post("/api/postulacion/documento", data={"tipo": "camara_comercio", "file": pdf2},
                content_type="multipart/form-data")
    assert r2.status_code == 400
    assert "RUT" in r2.get_json()["error"]


# ── 4. 2Captcha HTTPS, bots, tempfile y Procuraduría Enterprise ──────────

def test_2captcha_siempre_por_https_en_todos_los_bots():
    archivos = [
        "captcha_utils.py", "contraloria_bot.py", "inhabilidades_policia_bot.py",
        "registraduria_bot.py", "buscar_bdme.py", "policia_bot.py", "procuraduria_bot.py",
    ]
    for nombre in archivos:
        txt = (SRC / nombre).read_text(encoding="utf-8")
        assert "http://2captcha.com" not in txt, f"HTTP sin TLS en {nombre}"


def test_inhabilidades_usa_enterprise_1_sobre_https(monkeypatch):
    import inhabilidades_policia_bot as ipb

    llamadas = []

    class Resp:
        def __init__(self, payload):
            self._p = payload

        def json(self):
            return self._p

    def fake_post(url, data=None, timeout=None):
        llamadas.append(("POST", url, data))
        return Resp({"status": 1, "request": "CID-1"})

    def fake_get(url, params=None, timeout=None):
        llamadas.append(("GET", url, params))
        return Resp({"status": 1, "request": "TOKEN-OK"})

    monkeypatch.setattr(ipb, "TWOCAPTCHA_API_KEY", "k-test")
    monkeypatch.setattr(ipb.requests, "post", fake_post)
    monkeypatch.setattr(ipb.requests, "get", fake_get)
    monkeypatch.setattr(ipb.time, "sleep", lambda _: None)

    token = ipb.resolver_captcha_2captcha("https://inhabilidades.policia.gov.co:8080", "sitekey-x")
    assert token == "TOKEN-OK"
    assert llamadas[0][1] == "https://2captcha.com/in.php"
    assert llamadas[0][2].get("enterprise") == 1
    assert llamadas[0][2].get("version") != "enterprise"
    assert llamadas[1][1] == "https://2captcha.com/res.php"

    src_ipb = (SRC / "inhabilidades_policia_bot.py").read_text(encoding="utf-8")
    assert '"version": "enterprise"' not in src_ipb
    assert '"version":  "enterprise"' not in src_ipb


def test_contraloria_policia_registraduria_sys_sandbox_tempfile():
    import contraloria_bot as cb
    import policia_bot as pb

    assert hasattr(cb, "sys") and hasattr(pb, "sys")
    for nombre in ("contraloria_bot.py", "policia_bot.py"):
        txt = (SRC / nombre).read_text(encoding="utf-8")
        assert "--no-sandbox" in txt
    for nombre in ("contraloria_bot.py", "registraduria_bot.py", "procuraduria_bot.py"):
        txt = (SRC / nombre).read_text(encoding="utf-8")
        assert "tempfile.NamedTemporaryFile" in txt
        assert "finally:" in txt
        assert 'f"/tmp/' not in txt


def test_procuraduria_enterprise_foo_fallback_y_veredicto(monkeypatch):
    import procuraduria_bot as proc
    import veredicto as vd

    # 1. Flujo reCAPTCHA Enterprise v2 + campo #foo (sin #lblPregunta)
    class FakeLocator:
        def __init__(self, count=0, visible=False, attr=None):
            self._c = count
            self._v = visible
            self._attr = attr
            self.typed = []

        @property
        def first(self):
            return self

        def count(self):
            return self._c

        def is_visible(self):
            return self._v

        def get_attribute(self, name, timeout=None):
            return self._attr

        def inner_text(self):
            return "¿Primeros 2 dígitos del documento?"

        def type(self, val, delay=None):
            self.typed.append(val)

    class FakeFrame:
        url = "https://apps.procuraduria.gov.co/webcert/inicio.aspx"

        def __init__(self):
            self.evals = []

        def locator(self, sel):
            return FakeLocator(count=1, visible=True, attr="SITEKEY-REAL")

        def evaluate(self, js, arg=None):
            self.evals.append((js, arg))

    class FakePage:
        def __init__(self, frame):
            self.frames = [frame]

    class FakeIframe:
        def __init__(self, tiene_pregunta):
            self.tiene_pregunta = tiene_pregunta
            self.input_resp = FakeLocator()

        def locator(self, sel):
            if sel == "#lblPregunta":
                return FakeLocator(count=1 if self.tiene_pregunta else 0, visible=self.tiene_pregunta)
            if sel == "#txtRespuestaPregunta":
                return self.input_resp
            return FakeLocator()

    frame = FakeFrame()
    page = FakePage(frame)
    llamada_2captcha = {}

    def fake_token(sitekey, pageurl, enterprise=False, api_key=None):
        llamada_2captcha.update(sitekey=sitekey, pageurl=pageurl, enterprise=enterprise)
        return "TOKEN-ENT-123"

    monkeypatch.setattr(proc.cu, "token_recaptcha_2captcha", fake_token)
    assert proc._resolver_captcha(page, FakeIframe(tiene_pregunta=False), "12345678", "Ana") is True
    assert llamada_2captcha["enterprise"] is True
    assert llamada_2captcha["sitekey"] == "SITEKEY-REAL"
    # Debe llenar #foo con el token
    assert any("#foo" in js or "'foo'" in js for js, _ in frame.evals)
    assert any(arg == "TOKEN-ENT-123" for js, arg in frame.evals if "foo" in js)

    # 2. Fallback pregunta #lblPregunta
    iframe_preg = FakeIframe(tiene_pregunta=True)
    monkeypatch.setattr(proc, "resolver_captcha_con_gemini", lambda *a: "12")
    monkeypatch.setattr(proc.time, "sleep", lambda _: None)
    assert proc._resolver_captcha(page, iframe_preg, "12345678", "Ana") is True
    assert iframe_preg.input_resp.typed == ["12"]

    # 3. Error definitivo del portal devuelve VEREDICTO sin reintentar 3 veces
    intentos = []

    def fake_raw(tipo_id, numero, nombre=""):
        intentos.append(1)
        return {
            "analisis": vd.formatear(vd.INDETERMINADO, "Sin antecedentes / respuesta del portal: NO REGISTRADO"),
            "screenshot_url": "",
            "definitivo": True,
        }

    monkeypatch.setattr(proc, "_generar_antecedentes_raw", fake_raw)
    res = proc.generar_antecedentes("CC", "99999999")
    assert len(intentos) == 1
    assert res["analisis"].startswith("VEREDICTO: ")


# ── 5. Privacidad Ley 1581, database, app, veredicto y postulacion.js ────

def test_nginx_protege_screenshots_con_private_no_store():
    conf = (ROOT / "nginx.conf").read_text(encoding="utf-8")
    idx_shots = conf.index("/static/screenshots/")
    idx_static = conf.index("location /static/")
    assert idx_shots < idx_static
    bloque = conf[idx_shots:idx_static]
    assert 'Cache-Control "private, no-store"' in bloque
    assert "public" not in bloque


def test_captura_tenant_check_sin_match_subcadena_y_cierre_conexiones(monkeypatch):
    import database as db

    db.init_db()
    emp_a = db.crear_empresa(f"Emp A {uuid.uuid4().hex[:6]}", str(900500000 + uuid.uuid4().int % 99999))
    emp_b = db.crear_empresa(f"Emp B {uuid.uuid4().hex[:6]}", str(900600000 + uuid.uuid4().int % 99999))

    fname_a = f"policia_20261213_{uuid.uuid4().hex[:12]}.png"
    fname_rep = f"procuraduria_20261213_{uuid.uuid4().hex[:12]}.png"
    db.save_job(str(uuid.uuid4()), {
        "status": "done",
        "datos": {
            "empresa_id": emp_a,
            "tipo_persona": "juridica",
            "representantes_resultados": [
                {"nombre": "Rep A", "resultados": [{"registros": [{"screenshot_url": f"/static/screenshots/{fname_rep}"}]}]}
            ],
        },
        "resultados": [{"registros": [{"screenshot_url": f"/static/screenshots/{fname_a}"}]}],
        "progreso": [],
    })

    # Coincidencia exacta por tenant
    assert db.captura_es_de_empresa(fname_a, emp_a) is True
    assert db.captura_es_de_empresa(fname_rep, emp_a) is True
    assert db.captura_es_de_empresa(fname_a, emp_b) is False
    assert db.captura_es_de_empresa(fname_rep, emp_b) is False

    # Subcadenas, vacíos y traversal NO deben pasar nunca
    for invalido in (fname_a[4:], fname_a[:-4], ".png", "policia_20261213", "", f"../{fname_a}"):
        assert db.captura_es_de_empresa(invalido, emp_a) is False

    # Verificar que las conexiones SQLite realmente se cierran con contextlib.closing
    abiertas = []
    real_get_db = db.get_db

    class TrackingConn:
        def __init__(self, real):
            self._real = real
            self.closed = False

        def close(self):
            self.closed = True
            return self._real.close()

        def __enter__(self):
            self._real.__enter__()
            return self

        def __exit__(self, *args):
            return self._real.__exit__(*args)

        def __getattr__(self, item):
            return getattr(self._real, item)

    def tracked_get_db():
        c = TrackingConn(real_get_db())
        abiertas.append(c)
        return c

    monkeypatch.setattr(db, "get_db", tracked_get_db)
    db.save_job(str(uuid.uuid4()), {"status": "done", "datos": {"empresa_id": emp_a}, "resultados": [], "progreso": []})
    db.captura_es_de_empresa(fname_a, emp_a)
    db.get_empresa(emp_a)
    assert abiertas and all(c.closed for c in abiertas)


def test_recuperar_postulaciones_atascadas_en_enviando():
    import database as db

    db.init_db()
    nit = str(900700000 + uuid.uuid4().int % 99999)
    uid, err = db.registrar_proveedor("Empresa Env SAS", nit, "Contacto", f"{uuid.uuid4().hex[:8]}@ejemplo.test", "Clave-larga-123")
    assert uid and err is None
    emp_id = db.get_usuario(uid)["empresa_id"]

    assert db.reservar_envio_postulacion(emp_id) is True
    assert db.get_postulacion(emp_id)["estado"] == "enviando"
    assert db.guardar_postulacion(emp_id, {"razon_social": "X"}, []) is False

    recuperadas = db.recuperar_postulaciones_enviando()
    assert recuperadas >= 1
    assert db.get_postulacion(emp_id)["estado"] == "borrador"
    assert db.guardar_postulacion(emp_id, {"razon_social": "Empresa Env SAS"}, []) is True


def test_login_y_analizar_sin_http_415(cliente_postulacion):
    app_mod, c = cliente_postulacion
    anon = app_mod.app.test_client()
    r_login = anon.post("/login", data={"email": "nadie@ejemplo.test", "password": "x"},
                        content_type="application/x-www-form-urlencoded")
    assert r_login.status_code != 415

    r_analizar = c.post("/api/analizar", data={"listas": "ofac"},
                        content_type="application/x-www-form-urlencoded")
    assert r_analizar.status_code == 400  # validación de payload, NO 415


def test_representante_extranjero_preserva_tipo_documento(cliente_postulacion, monkeypatch):
    app_mod, c = cliente_postulacion
    lanzados = []

    def falso_juridica(listas, datos, reps, consulta_id=None):
        jid = str(uuid.uuid4())
        lanzados.append((listas, datos, reps))
        app_mod.db.save_job(jid, {"status": "running", "datos": datos, "resultados": [], "progreso": []})
        return jid

    monkeypatch.setattr(app_mod.bus, "lanzar_busquedas_juridica", falso_juridica)
    monkeypatch.setattr(
        app_mod.ext, "extraer_camara_comercio",
        lambda b: {"tipo_documento_fuente": "RUT", "nit": c.nit, "razon_social": "Empresa Test SAS"}
        if b"RUT" in b else {"razon_social": "Empresa Test SAS", "nit": c.nit, "objeto_social": "Venta"},
    )
    assert c.post("/api/postulacion/documento",
                  data={"tipo": "rut", "file": (io.BytesIO(b"%PDF-1.4\nRUT\n" + b"x" * 200), "rut.pdf")},
                  content_type="multipart/form-data").status_code == 200
    assert c.post("/api/postulacion/documento",
                  data={"tipo": "camara_comercio", "file": (io.BytesIO(b"%PDF-1.4\nCAM\n" + b"x" * 200), "cam.pdf")},
                  content_type="multipart/form-data").status_code == 200

    reps_in = [
        {"nombre": "Jean Dupont", "tipo_documento": "PA", "cedula": "FR1234567", "fecha_expedicion": "2020-04-15"},
        {"nombre": "Maria Rossi", "tipo_documento": "CE", "cedula": "CE987654", "fecha_expedicion": "01/02/2019"},
        {"nombre": "Luis Perez", "tipo_documento": "PPT", "cedula": "PPT554433", "fecha_expedicion": "10/10/2022"},
    ]
    r_put = c.put("/api/postulacion", json={"datos": {"razon_social": "Empresa Test SAS", "ciudad": "Bogotá"},
                                            "representantes": reps_in})
    assert r_put.status_code == 200, r_put.get_json()
    reps_guardados = r_put.get_json()["representantes"]
    assert [r["tipo_documento"] for r in reps_guardados] == ["PA", "CE", "PPT"]
    assert reps_guardados[0]["cedula"] == "FR1234567"

    r_env = c.post("/api/postulacion/enviar", json={"datos": {"razon_social": "Empresa Test SAS", "ciudad": "Bogotá"},
                                                    "representantes": reps_in})
    assert r_env.status_code == 200, r_env.get_json()
    _, _, reps_job = lanzados[0]
    assert [r["tipo_documento"] for r in reps_job] == ["PA", "CE", "PPT"]
    assert reps_job[0]["cedula"] == "FR1234567"


def test_juridica_marca_fuentes_interrumpidas_en_db_y_reporte(cliente_postulacion):
    app_mod, c = cliente_postulacion
    emp_id = app_mod.db.get_empresa_by_nit(c.nit)["id"]
    jid = str(uuid.uuid4())
    job = {
        "status": "running",
        "datos": {
            "nombre": "Empresa Test SAS",
            "tipo_persona": "juridica",
            "nit": c.nit,
            "empresa_id": emp_id,
            "representantes_legales": [{"nombre": "Ana Pérez", "cedula": "1000000001"}],
        },
        "progreso": [
            {"lista": "_emp", "nombre": "Empresa Test SAS", "status": "buscando", "es_separador": True},
            {"lista": "emp_ofac", "nombre": "  ↳ OFAC", "status": "limpio", "estado": "limpio"},
            {"lista": "emp_procuraduria", "nombre": "  ↳ Procuraduría", "status": "buscando"},
            {"lista": "_rep0", "nombre": "Ana Pérez", "status": "buscando", "es_separador": True},
            {"lista": "rep0_policia", "nombre": "  ↳ Policía", "status": "buscando"},
        ],
        "resultados": [
            app_mod.bus._finalizar_resultado("ofac", {"encontrados": 0, "registros": [], "es_empresa": True, "sujeto": "Empresa Test SAS"})
        ],
        "resumen": "Consulta interrumpida",
    }
    cerrado = app_mod.db.cerrar_fuentes_interrumpidas(job)
    interrumpidas = [r for r in cerrado["resultados"] if r.get("interrumpida")]
    assert {(r["lista_id"], bool(r.get("es_empresa"))) for r in interrumpidas} == {
        ("procuraduria", True),
        ("policia", False),
    }

    # También desde _generar_reporte aunque resultados aún no incluyera las interrumpidas
    job_sin_cerrar = {
        "status": "error",
        "datos": job["datos"],
        "progreso": [
            {"lista": "emp_ofac", "nombre": "  ↳ OFAC", "status": "limpio", "estado": "limpio"},
            {"lista": "emp_procuraduria", "nombre": "  ↳ Procuraduría", "status": "buscando"},
        ],
        "resultados": [
            app_mod.bus._finalizar_resultado("ofac", {"encontrados": 0, "registros": [], "es_empresa": True, "sujeto": "Empresa Test SAS"})
        ],
        "resumen": "Consulta interrumpida",
    }
    app_mod.db.save_job(jid, job_sin_cerrar)
    r = c.get(f"/reporte/{jid}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Procuradur" in html
    assert "No consultada" in html or "no se pudo consultar" in html.lower() or "incompleto" in html.lower()


def test_veredicto_anclado_y_con_llm_sin_mutacion():
    import veredicto as vd

    # No debe aceptar VEREDICTO: embebido en medio de una oración
    assert vd.leer("El documento no indica VEREDICTO: LIMPIO, registra sanción") is None
    assert vd.leer("VEREDICTO: HALLAZGO\nNo indica VEREDICTO: LIMPIO") == vd.HALLAZGO
    assert vd.leer("**VEREDICTO: LIMPIO**\nSin novedades.") == vd.LIMPIO

    # con_llm no debe mutar el diccionario de entrada in-place
    class ModeloFalso:
        def __init__(self):
            self.vistos = []

        def generate_content(self, payload):
            self.vistos.append(payload[0]["parts"][0]["text"])
            return type("R", (), {"text": "VEREDICTO: LIMPIO\nOK"})()

    modelo = ModeloFalso()
    contenido = [{"role": "user", "parts": [{"text": "Prompt base"}, {"inline_data": {"mime_type": "image/png", "data": "AAA"}}]}]
    assert vd.con_llm(modelo, contenido).startswith("VEREDICTO: LIMPIO")
    assert contenido[0]["parts"][0]["text"] == "Prompt base"
    assert vd.con_llm(modelo, contenido).startswith("VEREDICTO: LIMPIO")
    assert contenido[0]["parts"][0]["text"] == "Prompt base"
    assert modelo.vistos[0] == modelo.vistos[1]


def test_postulacion_js_detiene_sondeo_en_401_y_consulta_null():
    js = (WEB / "static" / "postulacion.js").read_text(encoding="utf-8")
    m = re.search(r"function sondear\(\)\s*\{[\s\S]*?\n\}", js)
    assert m is not None
    cuerpo = m.group(0)
    assert "status === 401" in cuerpo
    assert "!c ||" in cuerpo or "!state.consulta" in cuerpo
    assert "tipo_documento" in js
