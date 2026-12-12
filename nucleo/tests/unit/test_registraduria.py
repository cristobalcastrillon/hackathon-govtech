"""Pruebas sin red de la fuente Registraduría (vigencia de la cédula)."""
import pymupdf
import pytest

from cumplimiento import captcha, navegador
from cumplimiento import veredicto as vd
from cumplimiento.fuentes import registraduria as reg

DOC = "1020304050"


def _pdf(texto: str) -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), texto, fontsize=10)
    return doc.tobytes()


class _Resp:
    def __init__(self, text):
        self.text = text


@pytest.fixture
def con_claves(monkeypatch, sin_claves, datos_tmp):
    monkeypatch.setenv("TWOCAPTCHA_API_KEY", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(reg.time, "sleep", lambda s: None)


@pytest.fixture
def sin_navegador(monkeypatch):
    def prohibido(*a, **k):
        raise AssertionError("no debía abrir el navegador")
    monkeypatch.setattr(navegador, "abrir_pagina", prohibido)


@pytest.fixture
def llm(monkeypatch):
    """Simula la IA: llm.respuesta es el texto que devuelve; llm.llamadas cuenta las llamadas."""
    class Falso:
        respuesta = "VEREDICTO: INDETERMINADO\nno se lee"
        llamadas = 0
    falso = Falso()

    def generate_content(self, contenido, **kw):
        falso.llamadas += 1
        if isinstance(falso.respuesta, Exception):
            raise falso.respuesta
        return _Resp(falso.respuesta)
    monkeypatch.setattr(reg.GenerativeModel, "generate_content", generate_content)
    return falso


# ── Fechas ──

def test_partes_fecha():
    assert reg.partes_fecha("05/03/2010") == ("05", "03", "2010")
    assert reg.partes_fecha("5/3/2010") == ("05", "03", "2010")
    for mala in ("", "2010-03-05", "05/03/10", "aa/bb/cccc"):
        with pytest.raises(ValueError):
            reg.partes_fecha(mala)


# ── Veredicto determinista con el texto del PDF ──

def test_vigente_en_la_misma_linea():
    texto = f"Cédula de Ciudadanía: {DOC}\nNombre: JUAN PEREZ\nEstado: Vigente\n"
    r = reg.veredicto_por_texto(texto, DOC)
    assert vd.leer(r) == vd.LIMPIO


def test_vigente_en_la_linea_siguiente_y_numero_con_puntos():
    texto = "Cédula de Ciudadanía: 1.020.304.050\nEstado:\nVIGENTE\n"
    assert vd.leer(reg.veredicto_por_texto(texto, DOC)) == vd.LIMPIO


def test_cancelada_por_muerte_es_hallazgo():
    texto = f"Cédula: {DOC}\nEstado: Cancelada por Muerte\n"
    r = reg.veredicto_por_texto(texto, DOC)
    assert vd.leer(r) == vd.HALLAZGO
    assert "CANCELADA POR MUERTE" in r


def test_otro_estado_no_vigente_es_hallazgo():
    texto = f"Cédula: {DOC}\nESTADO : Cancelada por pérdida o suspensión de los derechos políticos\n"
    assert vd.leer(reg.veredicto_por_texto(texto, DOC)) == vd.HALLAZGO


def test_no_decide_si_el_documento_es_otro():
    texto = "Cédula: 99999999\nEstado: Vigente\n"
    assert reg.veredicto_por_texto(texto, DOC) == ""


def test_no_decide_sin_campo_estado_o_texto_vacio():
    assert reg.veredicto_por_texto(f"Cédula {DOC} certificado ilegible", DOC) == ""
    assert reg.veredicto_por_texto("", DOC) == ""
    assert reg.veredicto_por_texto(f"Cédula {DOC}\nEstado:", DOC) == ""


# ── Análisis del PDF ──

def test_analizar_pdf_vigente_sin_ia(llm):
    pdf = _pdf(f"Cedula de Ciudadania: {DOC}\nEstado: Vigente")
    assert vd.leer(reg.analizar_pdf(pdf, DOC)) == vd.LIMPIO
    assert llm.llamadas == 0


def test_analizar_pdf_fallecido_sin_ia(llm):
    pdf = _pdf(f"Cedula de Ciudadania: {DOC}\nEstado: Cancelada por Muerte")
    assert vd.leer(reg.analizar_pdf(pdf, DOC)) == vd.HALLAZGO
    assert llm.llamadas == 0


def test_analizar_pdf_irreconocible_va_a_la_ia(llm):
    llm.respuesta = "VEREDICTO: LIMPIO\nCédula vigente."
    pdf = _pdf("Documento sin los campos esperados")
    assert vd.leer(reg.analizar_pdf(pdf, DOC)) == vd.LIMPIO
    assert llm.llamadas == 1


def test_analizar_pdf_ia_sin_veredicto_o_con_fallo_es_indeterminado(llm):
    llm.respuesta = "No sé qué es esto"
    assert vd.leer(reg.analizar_pdf(b"no es un pdf", DOC)) == vd.INDETERMINADO
    llm.respuesta = RuntimeError("sin red")
    assert vd.leer(reg.analizar_pdf(b"no es un pdf", DOC)) == vd.INDETERMINADO


# ── Captcha de imagen ──

def test_captcha_usa_2captcha_sensible_a_mayusculas(monkeypatch, llm):
    vistos = {}

    def resolver(imagen, **extra):
        vistos.update(extra)
        return " Ab3dE "
    monkeypatch.setattr(captcha, "resolver_imagen", resolver)
    assert reg.resolver_captcha(b"png") == "Ab3dE"
    assert vistos == {"case": 1}
    assert llm.llamadas == 0


def test_captcha_respaldo_con_ia(monkeypatch, llm):
    def falla(imagen, **extra):
        raise captcha.CaptchaError("ERROR_CAPTCHA_UNSOLVABLE")
    monkeypatch.setattr(captcha, "resolver_imagen", falla)
    llm.respuesta = " x7K-p2 "
    assert reg.resolver_captcha(b"png") == "x7Kp2"
    llm.respuesta = "No puedo leer la imagen"   # demasiado largo: no es un código
    assert reg.resolver_captcha(b"png") == ""


# ── consultar() ──

def test_sin_claves_error_sin_navegador(sin_claves, sin_navegador):
    r = reg.consultar({"numero_documento": DOC, "fecha_expedicion": "05/03/2010"})
    assert r["encontrados"] == 0 and "TWOCAPTCHA_API_KEY" in r["error"]


def test_sin_openai_igual_consulta(monkeypatch, sin_claves, datos_tmp):
    monkeypatch.setenv("TWOCAPTCHA_API_KEY", "x")
    monkeypatch.setattr(reg, "_intento", lambda numero, dia, mes, anio: {"analisis": "VEREDICTO: LIMPIO\nok"})
    r = reg.consultar({"numero_documento": DOC, "fecha_expedicion": "05/03/2010"})
    assert r["encontrados"] == 0 and "error" not in r


def test_fecha_invalida_error_sin_navegador(con_claves, sin_navegador):
    r = reg.consultar({"numero_documento": DOC, "fecha_expedicion": ""})
    assert "fecha de expedición" in r["error"]


def test_consultar_limpio(monkeypatch, con_claves):
    def intento(numero, dia, mes, anio):
        assert (numero, dia, mes, anio) == (DOC, "05", "03", "2010")
        return {"analisis": vd.formatear(vd.LIMPIO, "Cédula VIGENTE."), "evidencia": "/e.png",
                "certificado": "/c.pdf"}
    monkeypatch.setattr(reg, "_intento", intento)
    r = reg.consultar({"numero_documento": DOC, "fecha_expedicion": "05/03/2010"})
    assert r["encontrados"] == 0 and "error" not in r
    assert r["evidencia"] == "/e.png" and r["certificado"] == "/c.pdf"


def test_consultar_hallazgo(monkeypatch, con_claves):
    monkeypatch.setattr(reg, "_intento", lambda *a: {
        "analisis": vd.formatear(vd.HALLAZGO, "Cancelada por muerte."), "evidencia": ""})
    r = reg.consultar({"numero_documento": DOC, "fecha_expedicion": "05/03/2010"})
    assert r["encontrados"] == 1 and "error" not in r


def test_consultar_indeterminado_es_error(monkeypatch, con_claves):
    monkeypatch.setattr(reg, "_intento", lambda *a: {
        "analisis": vd.formatear(vd.INDETERMINADO, "No es un certificado."), "evidencia": ""})
    r = reg.consultar({"numero_documento": DOC, "fecha_expedicion": "05/03/2010"})
    assert r["encontrados"] == 0 and "error" in r


def test_captcha_fallido_no_repite_el_intento(monkeypatch, con_claves):
    llamadas = []

    def intento(*a):
        llamadas.append(a)
        return {"captcha_fallido": True, "evidencia": "/x.png"}
    monkeypatch.setattr(reg, "_intento", intento)
    r = reg.consultar({"numero_documento": DOC, "fecha_expedicion": "05/03/2010"})
    assert len(llamadas) == 1
    assert "CAPTCHA" in r["error"] and r["evidencia"] == "/x.png"


def test_excepciones_se_reintentan_y_terminan_en_error(monkeypatch, con_claves):
    llamadas = []

    def intento(*a):
        llamadas.append(a)
        raise RuntimeError("portal caído")
    monkeypatch.setattr(reg, "_intento", intento)
    r = reg.consultar({"numero_documento": DOC, "fecha_expedicion": "05/03/2010"})
    assert len(llamadas) == reg.MAX_INTENTOS
    assert r["encontrados"] == 0 and "portal caído" in r["error"]
