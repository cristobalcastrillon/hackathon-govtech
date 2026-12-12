"""Pruebas sin red de cumplimiento.fuentes.inhabilidades."""
from __future__ import annotations

import base64
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from cumplimiento import captcha, navegador
from cumplimiento import veredicto as vd
from cumplimiento.fuentes import FUENTES
from cumplimiento.fuentes import inhabilidades as ih
from cumplimiento.llm import GenerativeModel

NUMERO = "12345678"
FECHA = "05/03/2010"
CAPTURA = b"\x89PNG captura del resultado"
DATOS = {"tipo_documento": "CC", "numero_documento": NUMERO, "fecha_expedicion": FECHA}


@pytest.fixture(autouse=True)
def aislar(monkeypatch, tmp_path):
    monkeypatch.setenv("CUMPLI_DATOS", str(tmp_path))
    monkeypatch.delenv("INHABILIDADES_EMPRESA", raising=False)
    monkeypatch.delenv("INHABILIDADES_NIT", raising=False)
    monkeypatch.setattr(ih, "PAUSA_REINTENTO", 0)


@pytest.fixture
def claves(monkeypatch):
    monkeypatch.setenv("TWOCAPTCHA_API_KEY", "clave-2captcha")
    monkeypatch.setenv("OPENAI_API_KEY", "clave-openai")


@pytest.fixture
def llm(monkeypatch):
    """Sustituye la IA: estado.respuesta (str o excepción) y estado.llamadas."""
    estado = SimpleNamespace(respuesta="VEREDICTO: INDETERMINADO\nsin datos", llamadas=[])

    def generate_content(self, contenido, **kw):
        estado.llamadas.append(contenido)
        if isinstance(estado.respuesta, Exception):
            raise estado.respuesta
        return SimpleNamespace(text=estado.respuesta)

    monkeypatch.setattr(GenerativeModel, "generate_content", generate_content)
    return estado


# ── Tipos de documento ──────────────────────────────────────────────

@pytest.mark.parametrize("tipo, portal", [("CC", "CC"), ("CE", "CX"), ("PA", "PA"), ("ce", "CX")])
def test_tipo_portal(tipo, portal):
    assert ih.tipo_portal(tipo) == portal


def test_tipos_del_registro_tienen_valor_en_el_portal():
    assert FUENTES["inhabilidades"].tipos_documento <= set(ih.TIPOS_PORTAL)


# ── Interpretación de la captura (IA con visión) ────────────────────

def test_captura_se_envia_como_imagen_con_el_documento(llm):
    llm.respuesta = "VEREDICTO: LIMPIO\nNo registra inhabilidades."
    ih.interpretar_captura(CAPTURA, NUMERO)
    partes = llm.llamadas[0][0]["parts"]
    assert NUMERO in partes[0]["text"] and "VEREDICTO" in partes[0]["text"]
    assert partes[1]["inline_data"] == {"mime_type": "image/png",
                                        "data": base64.b64encode(CAPTURA).decode()}


def test_captura_limpia(llm):
    llm.respuesta = "VEREDICTO: LIMPIO\nEl documento 12345678 no registra inhabilidades."
    res = ih.resultado_bot(ih.FUENTE, ih.interpretar_captura(CAPTURA, NUMERO), "/e/i.png")
    assert res["encontrados"] == 0 and "error" not in res and res["evidencia"] == "/e/i.png"


def test_captura_con_hallazgo(llm):
    llm.respuesta = "VEREDICTO: HALLAZGO\nRegistra inhabilidad vigente."
    res = ih.resultado_bot(ih.FUENTE, ih.interpretar_captura(CAPTURA, NUMERO))
    assert res["encontrados"] == 1 and "Registra inhabilidad" in res["detalle"]


def test_captura_de_otro_documento_es_error(llm):
    llm.respuesta = "VEREDICTO: INDETERMINADO\nLa captura muestra el documento 99999999, no el consultado."
    res = ih.resultado_bot(ih.FUENTE, ih.interpretar_captura(CAPTURA, NUMERO))
    assert "error" in res and res["encontrados"] == 0


@pytest.mark.parametrize("respuesta", ["No puedo leer la imagen", RuntimeError("timeout de la IA")])
def test_captura_irreconocible_o_fallo_de_ia_es_error(llm, respuesta):
    llm.respuesta = respuesta
    analisis = ih.interpretar_captura(CAPTURA, NUMERO)
    assert vd.leer(analisis) == vd.INDETERMINADO
    res = ih.resultado_bot(ih.FUENTE, analisis)
    assert res["error"].startswith("No se pudo consultar Inhabilidades") and res["encontrados"] == 0


# ── consultar(): claves, reintentos y resultado ─────────────────────

@pytest.fixture
def sin_navegador(monkeypatch):
    def prohibido(*a, **k):
        raise AssertionError("no debe abrir el navegador")
    monkeypatch.setattr(navegador, "abrir_pagina", prohibido)
    monkeypatch.setattr(navegador, "abrir_navegador", prohibido)
    monkeypatch.setattr(ih, "_intento", prohibido)


@pytest.mark.parametrize("falta", ["TWOCAPTCHA_API_KEY", "OPENAI_API_KEY"])
def test_sin_clave_devuelve_error_sin_abrir_navegador(monkeypatch, claves, sin_navegador, falta):
    monkeypatch.delenv(falta)
    inicio = time.monotonic()
    res = ih.consultar(DATOS)
    assert time.monotonic() - inicio < 1
    assert res["encontrados"] == 0
    assert falta in res["error"] and "no configurada" in res["error"]


def test_consultar_mapea_ce_e_interpreta_la_captura(monkeypatch, claves, llm):
    llamadas = []

    def intento(tipo, numero, fecha):
        llamadas.append((tipo, numero, fecha))
        return {"captura": CAPTURA, "evidencia": "/e/i.png"}

    monkeypatch.setattr(ih, "_intento", intento)
    llm.respuesta = "VEREDICTO: LIMPIO\nNo registra inhabilidades."
    res = ih.consultar({**DATOS, "tipo_documento": "CE", "numero_documento": "E98765"})
    assert llamadas == [("CX", "E98765", FECHA)]
    assert res["encontrados"] == 0 and "error" not in res and res["evidencia"] == "/e/i.png"


def test_consultar_fallos_reintenta_y_da_error(monkeypatch, claves, llm):
    llamadas = []

    def intento(tipo, numero, fecha):
        llamadas.append(1)
        return {"error": "el portal devolvió el formulario sin resultado (CAPTCHA rechazado)",
                "evidencia": "/e/form.png"}

    monkeypatch.setattr(ih, "_intento", intento)
    res = ih.consultar(DATOS)
    assert len(llamadas) == ih.MAX_INTENTOS
    assert "CAPTCHA rechazado" in res["error"] and res["encontrados"] == 0
    assert res["evidencia"] == "/e/form.png"
    assert llm.llamadas == []


def test_consultar_excepcion_y_luego_hallazgo(monkeypatch, claves, llm):
    respuestas = [RuntimeError("net::ERR_CONNECTION_RESET"), {"captura": CAPTURA, "evidencia": ""}]

    def intento(tipo, numero, fecha):
        r = respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(ih, "_intento", intento)
    llm.respuesta = "VEREDICTO: HALLAZGO\nRegistra inhabilidad."
    assert ih.consultar(DATOS)["encontrados"] == 1


# ── Flujo del navegador con una página simulada ─────────────────────

class _Pagina:
    def __init__(self, presentes, sitekey="clave-de-la-pagina"):
        self.presentes = set(presentes)  # selectores que existen tras enviar
        self.sitekey = sitekey
        self.acciones = []

    def goto(self, url, timeout=0):
        self.acciones.append(("goto", url))

    def select_option(self, sel, valor):
        self.acciones.append(("select", sel, valor))

    def fill(self, sel, valor):
        self.acciones.append(("fill", sel, valor))

    def evaluate(self, js, *a):
        self.acciones.append(("evaluate", js))

    def get_attribute(self, sel, nombre, timeout=0):
        if isinstance(self.sitekey, Exception):
            raise self.sitekey
        return self.sitekey

    def wait_for_load_state(self, estado, timeout=0):
        pass

    def screenshot(self, **kw):
        return CAPTURA

    def locator(self, sel):
        return SimpleNamespace(count=lambda: 1 if sel in self.presentes else 0)


@pytest.fixture
def pagina_simulada(monkeypatch):
    estado = SimpleNamespace(pagina=None, token="TOKEN", tokens=[], inyectados=[], envios=[])
    monkeypatch.setattr(time, "sleep", lambda s: None)

    def token_recaptcha(sitekey, url, **kw):
        estado.tokens.append((sitekey, url, kw))
        if isinstance(estado.token, Exception):
            raise estado.token
        return estado.token

    monkeypatch.setattr(captcha, "token_recaptcha", token_recaptcha)
    monkeypatch.setattr(captcha, "inyectar_token", lambda page, token, **kw: estado.inyectados.append(token))
    monkeypatch.setattr(captcha, "forzar_submit", lambda page, sel="form": estado.envios.append(sel))

    @contextmanager
    def abrir(*a, **k):
        yield estado.pagina

    monkeypatch.setattr(navegador, "abrir_pagina", abrir)
    return estado


def test_intento_llena_formulario_y_captura_resultado(pagina_simulada):
    pagina_simulada.pagina = _Pagina({"#res"})
    r = ih._intento("CX", NUMERO, FECHA)
    acciones = pagina_simulada.pagina.acciones
    assert ("goto", ih.URL_BASE) in acciones
    assert ("select", "#tipo", "CX") in acciones
    assert ("fill", "#nuip", NUMERO) in acciones
    assert ("fill", "#fechaExpNuip", FECHA) in acciones
    assert ("fill", "#nombreEmpresa", ih.NOMBRE_EMPRESA) in acciones
    assert ("fill", "#nitEmpresa", ih.NIT_EMPRESA) in acciones
    assert pagina_simulada.tokens == [("clave-de-la-pagina", ih.URL_BASE, {})]
    assert pagina_simulada.inyectados == ["TOKEN"] and pagina_simulada.envios == ["form"]
    assert r["captura"] == CAPTURA
    assert Path(r["evidencia"]).read_bytes() == CAPTURA


def test_intento_empresa_configurable_y_sitekey_por_defecto(monkeypatch, pagina_simulada):
    monkeypatch.setenv("INHABILIDADES_EMPRESA", "Otra S.A.S.")
    monkeypatch.setenv("INHABILIDADES_NIT", "900123456-7")
    pagina_simulada.pagina = _Pagina({"#res"}, sitekey=TimeoutError("sin captcha"))
    ih._intento("CC", NUMERO, FECHA)
    acciones = pagina_simulada.pagina.acciones
    assert ("fill", "#nombreEmpresa", "Otra S.A.S.") in acciones
    assert ("fill", "#nitEmpresa", "900123456-7") in acciones
    assert pagina_simulada.tokens[0][0] == ih.SITEKEY


def test_intento_formulario_devuelto_es_captcha_rechazado(pagina_simulada):
    pagina_simulada.pagina = _Pagina({"#cbCondiciones"})
    r = ih._intento("CC", NUMERO, FECHA)
    assert "captura" not in r and "CAPTCHA rechazado" in r["error"] and r["evidencia"]


def test_intento_resultado_con_formulario_en_la_pagina_no_es_rechazo(pagina_simulada):
    pagina_simulada.pagina = _Pagina({"#cbCondiciones", "#res"})
    assert ih._intento("CC", NUMERO, FECHA)["captura"] == CAPTURA


def test_intento_sin_token_no_envia(pagina_simulada):
    pagina_simulada.pagina = _Pagina({"#res"})
    pagina_simulada.token = captcha.CaptchaError("ERROR_ZERO_BALANCE")
    r = ih._intento("CC", NUMERO, FECHA)
    assert "ERROR_ZERO_BALANCE" in r["error"]
    assert pagina_simulada.envios == []
