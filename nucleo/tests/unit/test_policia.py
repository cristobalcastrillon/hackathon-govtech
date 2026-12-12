"""Pruebas sin red de cumplimiento.fuentes.policia."""
from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from cumplimiento import captcha, navegador
from cumplimiento import veredicto as vd
from cumplimiento.fuentes import FUENTES
from cumplimiento.fuentes import policia as po
from cumplimiento.llm import GenerativeModel

NUMERO = "12345678"

# Párrafo legal que el portal muestra en todos los resultados (cita la frase de "limpio")
_LEGAL = ('Si usted tiene la anotación "NO TIENE ASUNTOS PENDIENTES CON LAS AUTORIDADES JUDICIALES" '
          "y considera que la información no es correcta, comuníquese con la DIJIN.")
RES_LIMPIO = (
    "Consulta de Antecedentes Judiciales\n"
    "La Policía Nacional de Colombia informa:\n"
    "Que siendo las 10:15:02 horas del 12/12/2026, el ciudadano identificado con "
    "Cédula de Ciudadanía Nº 12.345.678\nApellidos y Nombres: PEREZ GOMEZ JUAN\n"
    "NO TIENE ASUNTOS PENDIENTES CON LAS AUTORIDADES JUDICIALES\n"
    "de conformidad con lo establecido en el artículo 248 de la Constitución Política de Colombia.\n"
    + _LEGAL
)
RES_HALLAZGO = RES_LIMPIO.replace("\nNO TIENE ASUNTOS PENDIENTES", "\nTIENE ASUNTOS PENDIENTES")
RES_SOLO_CITA = (
    "La Policía Nacional de Colombia informa:\nCédula de Ciudadanía Nº 12345678\n"
    "La consulta está en proceso de verificación.\n" + _LEGAL
)
TERMINOS = ("Términos de uso:\nEl uso de esta página obliga a ...\n Acepto\n No acepto\nEnviar")


@pytest.fixture(autouse=True)
def aislar(monkeypatch, tmp_path):
    monkeypatch.setenv("CUMPLI_DATOS", str(tmp_path))
    monkeypatch.setattr(po, "PAUSA_REINTENTO", 0)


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

@pytest.mark.parametrize("tipo, portal", [("CC", "cc"), ("CE", "cx"), ("PA", "pa"), ("ce", "cx")])
def test_tipo_portal(tipo, portal):
    assert po.tipo_portal(tipo) == portal


def test_tipos_del_registro_tienen_valor_en_el_portal():
    assert FUENTES["policia"].tipos_documento <= set(po.TIPOS_PORTAL)


# ── Reglas de veredicto ─────────────────────────────────────────────

def test_resultado_limpio_por_frase_oficial_sin_ia(llm):
    analisis = po.analizar_texto(RES_LIMPIO, NUMERO)
    assert vd.leer(analisis) == vd.LIMPIO
    assert llm.llamadas == []
    res = po.resultado_bot(po.FUENTE, analisis)
    assert res["encontrados"] == 0 and "error" not in res


def test_frase_solo_citada_no_cuenta_como_limpio(llm):
    llm.respuesta = "La página no muestra un resultado claro."
    analisis = po.analizar_texto(RES_SOLO_CITA, NUMERO)
    assert vd.leer(analisis) == vd.INDETERMINADO
    assert len(llm.llamadas) == 1
    assert "error" in po.resultado_bot(po.FUENTE, analisis)


def test_resultado_con_asuntos_pendientes(llm):
    llm.respuesta = "Tiene una orden de captura vigente."
    analisis = po.analizar_texto(RES_HALLAZGO, NUMERO)
    assert vd.leer(analisis) == vd.HALLAZGO
    assert "orden de captura" in analisis
    assert po.resultado_bot(po.FUENTE, analisis)["encontrados"] == 1


def test_hallazgo_se_mantiene_si_la_ia_falla(llm):
    llm.respuesta = RuntimeError("sin red")
    assert vd.leer(po.analizar_texto(RES_HALLAZGO, NUMERO)) == vd.HALLAZGO


def test_documento_distinto_es_indeterminado(llm):
    analisis = po.analizar_texto(RES_LIMPIO.replace("12.345.678", "98.765.432"), NUMERO)
    assert vd.leer(analisis) == vd.INDETERMINADO
    assert llm.llamadas == []


def test_texto_vacio_es_indeterminado(llm):
    assert vd.leer(po.analizar_texto("", NUMERO)) == vd.INDETERMINADO


def test_irreconocible_sin_veredicto_de_la_ia_es_error(llm):
    llm.respuesta = "???"
    res = po.resultado_bot(po.FUENTE, po.analizar_texto(RES_SOLO_CITA, NUMERO))
    assert res["error"].startswith("No se pudo consultar la Policía Nacional")
    assert res["encontrados"] == 0


def test_evaluar_pagina_error_de_validacion(llm):
    analisis = po.evaluar_pagina("Documento no válido", "", NUMERO)
    assert vd.leer(analisis) == vd.INDETERMINADO and "Documento no válido" in analisis


def test_evaluar_pagina_terminos_de_uso_es_captcha_rechazado(llm):
    assert po.evaluar_pagina("", TERMINOS, NUMERO) is None
    assert llm.llamadas == []


def test_evaluar_pagina_resultado(llm):
    assert vd.leer(po.evaluar_pagina("  ", RES_LIMPIO, NUMERO)) == vd.LIMPIO


# ── consultar(): claves, reintentos y resultado ─────────────────────

@pytest.fixture
def sin_navegador(monkeypatch):
    def prohibido(*a, **k):
        raise AssertionError("no debe abrir el navegador")
    monkeypatch.setattr(navegador, "abrir_pagina", prohibido)
    monkeypatch.setattr(navegador, "abrir_navegador", prohibido)
    monkeypatch.setattr(po, "_intento", prohibido)


@pytest.mark.parametrize("falta", ["TWOCAPTCHA_API_KEY"])
def test_sin_clave_devuelve_error_sin_abrir_navegador(monkeypatch, claves, sin_navegador, falta):
    monkeypatch.delenv(falta)
    inicio = time.monotonic()
    res = po.consultar({"tipo_documento": "CC", "numero_documento": NUMERO})
    assert time.monotonic() - inicio < 1
    assert res["encontrados"] == 0
    assert falta in res["error"] and "no configurada" in res["error"]


def test_consultar_mapea_ce_y_devuelve_limpio(monkeypatch, claves):
    llamadas = []

    def intento(tipo, numero):
        llamadas.append((tipo, numero))
        return {"analisis": vd.formatear(vd.LIMPIO, "Sin asuntos."), "evidencia": "/e/p.png"}

    monkeypatch.setattr(po, "_intento", intento)
    res = po.consultar({"tipo_documento": "CE", "numero_documento": "E12345"})
    assert llamadas == [("cx", "E12345")]
    assert res["encontrados"] == 0 and res["evidencia"] == "/e/p.png" and "error" not in res


def test_consultar_captcha_fallido_reintenta_y_da_error(monkeypatch, claves):
    llamadas = []
    monkeypatch.setattr(po, "_intento", lambda t, n: llamadas.append(1) or {"captcha_fallido": True})
    res = po.consultar({"tipo_documento": "CC", "numero_documento": NUMERO})
    assert len(llamadas) == po.MAX_INTENTOS
    assert "CAPTCHA" in res["error"] and res["encontrados"] == 0


def test_consultar_excepciones_dan_error_con_motivo(monkeypatch, claves):
    def intento(t, n):
        raise TimeoutError("Timeout 60000ms exceeded")

    monkeypatch.setattr(po, "_intento", intento)
    res = po.consultar({"tipo_documento": "CC", "numero_documento": NUMERO})
    assert "Timeout 60000ms" in res["error"] and res["encontrados"] == 0


# ── Flujo del navegador con una página simulada ─────────────────────

class _Localizador:
    def __init__(self, page, sel):
        self.page, self.sel = page, sel

    @property
    def last(self):
        return self

    def count(self):
        return 1 if self.sel in self.page.textos else 0

    def inner_text(self):
        return self.page.textos[self.sel]

    def select_option(self, value=None, **kw):
        self.page.acciones.append(("select", self.sel, value))

    def fill(self, valor):
        self.page.acciones.append(("fill", self.sel, valor))

    def type(self, valor, delay=0):
        self.page.acciones.append(("type", self.sel, valor))

    def click(self, **kw):
        self.page.acciones.append(("click", self.sel))


class _Pagina:
    url = po.URL

    def __init__(self, textos):
        self.textos = textos  # selector -> texto visible tras consultar
        self.acciones = []

    def goto(self, url, timeout=0):
        self.acciones.append(("goto", url))

    def locator(self, sel):
        return _Localizador(self, sel)

    def evaluate(self, js, *a):
        self.acciones.append(("evaluate", js))

    def inner_text(self, sel):
        return self.textos.get(sel, "")

    def screenshot(self, **kw):
        return b"\x89PNG captura"


@pytest.fixture
def pagina_simulada(monkeypatch):
    estado = SimpleNamespace(pagina=None, captcha=True)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(captcha, "resolver_recaptcha", lambda page, **kw: estado.captcha)

    @contextmanager
    def abrir(*a, **k):
        yield estado.pagina

    monkeypatch.setattr(navegador, "abrir_pagina", abrir)
    return estado


def test_intento_completo_resultado_limpio(pagina_simulada, llm):
    pagina_simulada.pagina = _Pagina({"form#formAntecedentes": RES_LIMPIO})
    r = po._intento("cx", NUMERO)
    acciones = pagina_simulada.pagina.acciones
    assert ("click", "label[for='aceptaOption:0']") in acciones
    assert ("click", "#continuarBtn") in acciones
    assert ("select", "#cedulaTipo", "cx") in acciones
    assert ("type", "#cedulaInput", NUMERO) in acciones
    assert ("click", "form#formAntecedentes button[type='submit']") in acciones
    assert vd.leer(r["analisis"]) == vd.LIMPIO
    assert Path(r["evidencia"]).exists()


def test_intento_vuelve_a_terminos_es_captcha_fallido(pagina_simulada, llm):
    pagina_simulada.pagina = _Pagina({"form#formAntecedentes": TERMINOS})
    assert po._intento("cc", NUMERO) == {"captcha_fallido": True}


def test_intento_mensaje_de_error_del_portal(pagina_simulada, llm):
    pagina_simulada.pagina = _Pagina({".ui-messages-error": "El documento no es válido"})
    r = po._intento("cc", NUMERO)
    assert vd.leer(r["analisis"]) == vd.INDETERMINADO and "no es válido" in r["analisis"]


def test_intento_captcha_no_resuelto(pagina_simulada):
    pagina_simulada.pagina = _Pagina({})
    pagina_simulada.captcha = False
    r = po._intento("cc", NUMERO)
    assert r["captcha_fallido"] is True and r["evidencia"]


def test_sin_openai_igual_consulta(monkeypatch, claves):
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setattr(po, "_intento", lambda tipo, numero: {"analisis": vd.formatear(vd.LIMPIO, "ok")})
    res = po.consultar({"tipo_documento": "CC", "numero_documento": NUMERO})
    assert res["encontrados"] == 0 and "error" not in res
