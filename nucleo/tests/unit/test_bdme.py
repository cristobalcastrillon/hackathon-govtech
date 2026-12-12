"""Pruebas sin red de la fuente BDME (Boletín de Deudores Morosos del Estado)."""
import time

import pytest

from cumplimiento import config, navegador
from cumplimiento.fuentes import bdme

DOC = "1020304050"
DATOS = {"tipo_documento": "CC", "numero_documento": DOC}
CLAVES = ("BDME_USUARIO", "BDME_PASSWORD", "TWOCAPTCHA_API_KEY", "OPENAI_API_KEY")


class _Resp:
    def __init__(self, text="", status_code=200, json_data=None):
        self.text = text
        self.status_code = status_code
        self._json = json_data

    def json(self):
        return self._json


@pytest.fixture
def con_claves(monkeypatch, sin_claves, datos_tmp):
    for c in CLAVES:
        monkeypatch.setenv(c, "x")
    monkeypatch.setattr(bdme.time, "sleep", lambda s: None)


@pytest.fixture
def sin_navegador(monkeypatch):
    def prohibido(*a, **k):
        raise AssertionError("no debía abrir el navegador")
    monkeypatch.setattr(navegador, "abrir_pagina", prohibido)


@pytest.fixture
def llm(monkeypatch):
    class Falso:
        respuesta = "VEREDICTO: INDETERMINADO\nno se lee"
    falso = Falso()
    monkeypatch.setattr(bdme.GenerativeModel, "generate_content",
                        lambda self, contenido, **kw: _Resp(falso.respuesta))
    return falso


# ── Mapeo de tipos ──

def test_tipo_portal():
    assert bdme.tipo_portal("CC") == "28979"
    assert bdme.tipo_portal("nit") == "28980"
    assert bdme.tipo_portal("TI") == "28981"
    assert bdme.tipo_portal("CE") == "28982"
    assert bdme.tipo_portal("PA") == "28983"
    assert bdme.tipo_portal("PPT") == "263418"
    assert bdme.tipo_portal("PEP") == "28979"   # no admitido por el portal: cédula


# ── Claves ──

def test_sin_claves_error_sin_navegador(sin_claves, sin_navegador, monkeypatch):
    monkeypatch.setattr(bdme, "elegir_proxy", lambda **k: pytest.fail("no debía buscar proxy"))
    r = bdme.consultar(DATOS)
    assert r["encontrados"] == 0 and "BDME_USUARIO" in r["error"]


@pytest.mark.parametrize("falta", CLAVES)
def test_cada_clave_es_obligatoria(falta, monkeypatch, sin_claves, sin_navegador):
    for c in CLAVES:
        if c != falta:
            monkeypatch.setenv(c, "x")
    r = bdme.consultar(DATOS)
    assert falta in r["error"]


# ── Proxies: parseo y caché ──

def test_parsear_lista_proxies():
    texto = "http://1.2.3.4:8080\n\n  5.6.7.8:3128  \nbasura\nsocks4://9.9.9.9:1080\n"
    assert bdme.parsear_lista_proxies(texto) == ["http://1.2.3.4:8080", "5.6.7.8:3128", "socks4://9.9.9.9:1080"]
    assert bdme.parsear_lista_proxies("") == []


def test_parsear_geonode():
    datos = {"data": [{"ip": "1.2.3.4", "port": "80"}, {"ip": "", "port": "1"}, {"ip": "5.6.7.8"}]}
    assert bdme.parsear_geonode(datos) == ["http://1.2.3.4:80"]
    assert bdme.parsear_geonode({}) == []


def test_normalizar_proxies():
    assert bdme.normalizar_proxies(["1.2.3.4:80", "http://1.2.3.4:80", "https://5.6.7.8:443"]) == \
        ["http://1.2.3.4:80", "https://5.6.7.8:443"]


def test_cache_de_proxy_en_cache_dir(datos_tmp):
    assert bdme.leer_cache_proxy() == ("", 0.0)
    bdme.guardar_cache_proxy("http://1.2.3.4:80")
    ruta = config.cache_dir() / "bdme_proxy.txt"
    assert ruta.exists() and str(ruta).startswith(str(datos_tmp))
    proxy, ts = bdme.leer_cache_proxy()
    assert proxy == "http://1.2.3.4:80" and abs(ts - time.time()) < 5
    ruta.write_text("dañado")
    assert bdme.leer_cache_proxy() == ("", 0.0)


# ── Proxies: elección ──

@pytest.fixture
def sin_salida_directa(monkeypatch, sin_claves, datos_tmp):
    monkeypatch.setattr(bdme, "portal_directo", lambda timeout=8.0: False)
    monkeypatch.setattr(bdme, "descubrir_proxy", lambda descartar="", plazo=0: "")


def test_elegir_proxy_directo(monkeypatch, sin_claves, datos_tmp):
    monkeypatch.setattr(bdme, "portal_directo", lambda timeout=8.0: True)
    monkeypatch.setenv("COLOMBIA_PROXY", "http://env:1")
    assert bdme.elegir_proxy() == ""


def test_elegir_proxy_de_entorno(monkeypatch, sin_salida_directa):
    monkeypatch.setenv("COLOMBIA_PROXY", "http://env:1")
    assert bdme.elegir_proxy() == "http://env:1"


def test_elegir_proxy_cache_vigente_y_descartado(sin_salida_directa):
    bdme.guardar_cache_proxy("http://cache:1")
    assert bdme.elegir_proxy() == "http://cache:1"
    assert bdme.elegir_proxy(descartar="http://cache:1") is None


def test_elegir_proxy_descubre_y_guarda(monkeypatch, sin_salida_directa):
    monkeypatch.setattr(bdme, "descubrir_proxy", lambda descartar="", plazo=0: "http://nuevo:1")
    assert bdme.elegir_proxy() == "http://nuevo:1"
    assert bdme.leer_cache_proxy()[0] == "http://nuevo:1"


def test_elegir_proxy_cache_vencida_como_ultimo_recurso(sin_salida_directa):
    (config.cache_dir() / "bdme_proxy.txt").write_text(f"http://viejo:1|{time.time() - 3600}")
    assert bdme.elegir_proxy() == "http://viejo:1"


def test_elegir_proxy_sin_salida(sin_salida_directa):
    assert bdme.elegir_proxy() is None


def test_descubrir_proxy(monkeypatch):
    def falso_get(url, proxies=None, timeout=None, verify=True):
        if "proxyscrape.com/v4" in url:
            return _Resp("http://1.1.1.1:80\nhttp://2.2.2.2:80\n")
        if "proxyscrape.com/v2" in url:
            return _Resp("2.2.2.2:80\n")
        if "geonode" in url:
            return _Resp(json_data={"data": [{"ip": "3.3.3.3", "port": "8080"}]})
        # Prueba contra el portal: solo 2.2.2.2 lo alcanza
        assert url == bdme.URL and verify is False
        if proxies["https"] == "http://2.2.2.2:80":
            return _Resp("<html>" + "x" * 600)
        return _Resp("bloqueado", status_code=403)
    monkeypatch.setattr(bdme.requests, "get", falso_get)
    assert bdme.descubrir_proxy(plazo=10) == "http://2.2.2.2:80"
    assert bdme.descubrir_proxy(descartar="http://2.2.2.2:80", plazo=10) == ""


def test_descubrir_proxy_sin_listas(monkeypatch):
    def falla(*a, **k):
        raise OSError("sin red")
    monkeypatch.setattr(bdme.requests, "get", falla)
    assert bdme.descubrir_proxy(plazo=5) == ""


# ── consultar() ──

def test_sin_ruta_al_portal_error_sin_navegador(monkeypatch, con_claves, sin_navegador):
    monkeypatch.setattr(bdme, "elegir_proxy", lambda descartar="": None)
    r = bdme.consultar(DATOS)
    assert r["encontrados"] == 0 and "proxy" in r["error"]


@pytest.mark.parametrize("respuesta, encontrados, con_error", [
    ("VEREDICTO: LIMPIO\nNo registra deudas.", 0, False),
    ("VEREDICTO: HALLAZGO\nRegistra 2 obligaciones.", 1, False),
    ("VEREDICTO: INDETERMINADO\nSe ve el formulario.", 0, True),
    ("La página muestra algo", 0, True),
])
def test_consultar_veredicto_de_la_captura(monkeypatch, con_claves, llm, respuesta, encontrados, con_error):
    monkeypatch.setattr(bdme, "elegir_proxy", lambda descartar="": "")
    vistos = []

    def intento(tipo, numero, proxy):
        vistos.append((tipo, numero, proxy))
        return {"captura": b"\x89PNG..."}
    monkeypatch.setattr(bdme, "_intento", intento)
    llm.respuesta = respuesta
    r = bdme.consultar({"tipo_documento": "NIT", "numero_documento": "900123456"})
    assert vistos == [("28980", "900123456", "")]
    assert r["encontrados"] == encontrados and ("error" in r) == con_error
    assert r["evidencia"] and r["evidencia"].endswith(".png")


def test_credenciales_invalidas_no_se_reintenta(monkeypatch, con_claves):
    monkeypatch.setattr(bdme, "elegir_proxy", lambda descartar="": "")
    llamadas = []

    def intento(*a):
        llamadas.append(a)
        return {"fallo": "el portal rechazó el usuario o la contraseña del BDME", "definitivo": True}
    monkeypatch.setattr(bdme, "_intento", intento)
    r = bdme.consultar(DATOS)
    assert len(llamadas) == 1 and "contraseña" in r["error"]


def test_fallo_con_proxy_busca_otro(monkeypatch, con_claves, llm):
    pedidos = []

    def elegir(descartar=""):
        pedidos.append(descartar)
        return "http://p1:1" if not descartar else "http://p2:2"
    monkeypatch.setattr(bdme, "elegir_proxy", elegir)
    usados = []

    def intento(tipo, numero, proxy):
        usados.append(proxy)
        if proxy == "http://p1:1":
            raise RuntimeError("proxy caído")
        return {"captura": b"png"}
    monkeypatch.setattr(bdme, "_intento", intento)
    llm.respuesta = "VEREDICTO: LIMPIO\nNo registra."
    r = bdme.consultar(DATOS)
    assert usados == ["http://p1:1", "http://p2:2"] and pedidos == ["", "http://p1:1"]
    assert r["encontrados"] == 0 and "error" not in r


def test_todos_los_intentos_fallan(monkeypatch, con_claves):
    monkeypatch.setattr(bdme, "elegir_proxy", lambda descartar="": "")
    llamadas = []

    def intento(*a):
        llamadas.append(a)
        return {"fallo": "no se pudo resolver el CAPTCHA del portal", "evidencia": "/f.png"}
    monkeypatch.setattr(bdme, "_intento", intento)
    r = bdme.consultar(DATOS)
    assert len(llamadas) == bdme.MAX_INTENTOS
    assert r["encontrados"] == 0 and "CAPTCHA" in r["error"] and r["evidencia"] == "/f.png"
