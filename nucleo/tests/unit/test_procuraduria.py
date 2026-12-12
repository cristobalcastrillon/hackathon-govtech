"""Pruebas sin red de la fuente Procuraduría (antecedentes disciplinarios)."""
import pymupdf
import pytest

from cumplimiento import navegador
from cumplimiento import veredicto as vd
from cumplimiento.fuentes import procuraduria as proc

DOC = "1020304050"
DATOS = {"tipo_documento": "CC", "numero_documento": DOC, "nombre": "JUAN PEREZ"}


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
    monkeypatch.setattr(proc.time, "sleep", lambda s: None)


@pytest.fixture
def sin_navegador(monkeypatch):
    def prohibido(*a, **k):
        raise AssertionError("no debía abrir el navegador")
    monkeypatch.setattr(navegador, "abrir_pagina", prohibido)


@pytest.fixture
def llm(monkeypatch):
    class Falso:
        respuesta = "VEREDICTO: INDETERMINADO\nno se lee"
        prompts = []
    falso = Falso()

    def generate_content(self, contenido, **kw):
        falso.prompts.append(contenido)
        if isinstance(falso.respuesta, Exception):
            raise falso.respuesta
        return _Resp(falso.respuesta)
    monkeypatch.setattr(proc.GenerativeModel, "generate_content", generate_content)
    return falso


# ── Mapeo de tipos ──

def test_tipo_portal():
    assert proc.tipo_portal("CC") == 1
    assert proc.tipo_portal("pep") == 0
    assert proc.tipo_portal("NIT") == 2
    assert proc.tipo_portal("CE") == 5
    assert proc.tipo_portal("PPT") == 10
    assert proc.tipo_portal("") == 1          # por defecto, cédula


# ── Veredicto del certificado ──

def test_frase_oficial_es_limpio_sin_ia(llm):
    texto = ("La Procuraduría General de la Nación certifica que el señor(a) JUAN PEREZ identificado(a) "
             "con Cédula de ciudadanía número 1.020.304.050:\nNO REGISTRA SANCIONES NI INHABILIDADES VIGENTES")
    assert vd.leer(proc.analizar_texto(texto, DOC)) == vd.LIMPIO
    assert llm.prompts == []


def test_frase_sin_tildes_ni_mayusculas(llm):
    texto = f"cedula {DOC}\nNo registra sanciones ni inhabilidades vigentes"
    assert vd.leer(proc.analizar_texto(texto, DOC)) == vd.LIMPIO


def test_con_sanciones_decide_la_ia(llm):
    llm.respuesta = "VEREDICTO: HALLAZGO\nSuspensión de 6 meses (2024)."
    texto = f"Cédula {DOC}\nSANCIONES\nSuspensión en el ejercicio del cargo 6 meses"
    r = proc.analizar_texto(texto, DOC)
    assert vd.leer(r) == vd.HALLAZGO
    assert len(llm.prompts) == 1 and DOC in llm.prompts[0]


def test_ia_sin_veredicto_es_indeterminado(llm):
    llm.respuesta = "parece limpio"
    assert vd.leer(proc.analizar_texto(f"Cédula {DOC}\ntexto raro", DOC)) == vd.INDETERMINADO


def test_documento_distinto_o_vacio_es_indeterminado(llm):
    texto = "Cédula 99999999\nNO REGISTRA SANCIONES NI INHABILIDADES VIGENTES"
    assert vd.leer(proc.analizar_texto(texto, DOC)) == vd.INDETERMINADO
    assert vd.leer(proc.analizar_texto("   ", DOC)) == vd.INDETERMINADO
    assert llm.prompts == []


def test_analizar_pdf(llm):
    pdf = _pdf(f"Cedula de ciudadania numero {DOC}\nNO REGISTRA SANCIONES NI INHABILIDADES VIGENTES")
    assert vd.leer(proc.analizar_pdf(pdf, DOC)) == vd.LIMPIO
    assert vd.leer(proc.analizar_pdf(b"no es un pdf", DOC)) == vd.INDETERMINADO


# ── Pregunta-captcha (formato anterior del portal) ──

def test_resolver_pregunta(llm):
    llm.respuesta = "  jua \n"
    assert proc.resolver_pregunta("¿Primeras 3 letras del nombre?", DOC, "JUAN PEREZ") == "jua"
    assert "JUAN PEREZ" in llm.prompts[-1] and DOC in llm.prompts[-1]


def test_resolver_pregunta_ignorar_o_fallo(llm):
    llm.respuesta = "IGNORAR"
    assert proc.resolver_pregunta("¿Capital de Francia?", DOC) == ""
    llm.respuesta = RuntimeError("sin red")
    assert proc.resolver_pregunta("¿2 + 3?", DOC) == ""


# ── consultar() ──

def test_sin_claves_error_sin_navegador(sin_claves, sin_navegador):
    r = proc.consultar(DATOS)
    assert r["encontrados"] == 0 and "TWOCAPTCHA_API_KEY" in r["error"]


def test_sin_openai_igual_consulta(monkeypatch, sin_claves, datos_tmp):
    monkeypatch.setenv("TWOCAPTCHA_API_KEY", "x")
    monkeypatch.setattr(proc, "_intento", lambda tipo, numero, nombre: {"analisis": "VEREDICTO: LIMPIO\nok"})
    r = proc.consultar(DATOS)
    assert r["encontrados"] == 0 and "error" not in r


def test_consultar_pasa_codigo_del_portal(monkeypatch, con_claves):
    vistos = []

    def intento(tipo, numero, nombre):
        vistos.append((tipo, numero, nombre))
        return {"analisis": vd.formatear(vd.LIMPIO, "No registra."), "evidencia": "/e.png",
                "certificado": "/c.pdf"}
    monkeypatch.setattr(proc, "_intento", intento)
    r = proc.consultar({**DATOS, "tipo_documento": "NIT", "numero_documento": "900123456"})
    assert vistos == [(2, "900123456", "JUAN PEREZ")]
    assert r["encontrados"] == 0 and "error" not in r and r["certificado"] == "/c.pdf"


def test_consultar_hallazgo(monkeypatch, con_claves):
    monkeypatch.setattr(proc, "_intento", lambda *a: {
        "analisis": vd.formatear(vd.HALLAZGO, "Inhabilidad vigente."), "evidencia": ""})
    r = proc.consultar(DATOS)
    assert r["encontrados"] == 1 and "error" not in r


def test_sin_veredicto_reintenta_y_termina_en_error(monkeypatch, con_claves):
    llamadas = []

    def intento(*a):
        llamadas.append(a)
        if len(llamadas) == 1:
            return {"motivo": "no se pudo resolver el CAPTCHA del portal", "evidencia": "/c1.png"}
        if len(llamadas) == 2:
            raise RuntimeError("timeout")
        return {"analisis": vd.formatear(vd.INDETERMINADO, "otro documento"), "evidencia": "/c3.png"}
    monkeypatch.setattr(proc, "_intento", intento)
    r = proc.consultar(DATOS)
    assert len(llamadas) == proc.MAX_INTENTOS
    assert r["encontrados"] == 0 and "otro documento" in r["error"]
    assert r["evidencia"] == "/c3.png"


def test_reintento_que_acaba_bien(monkeypatch, con_claves):
    respuestas = iter([{"motivo": "tiempo de espera agotado"},
                       {"analisis": vd.formatear(vd.LIMPIO, "ok"), "evidencia": ""}])
    monkeypatch.setattr(proc, "_intento", lambda *a: next(respuestas))
    r = proc.consultar(DATOS)
    assert r["encontrados"] == 0 and "error" not in r


def test_mensaje_del_portal_no_se_reintenta(monkeypatch, con_claves):
    llamadas = []

    def intento(*a):
        llamadas.append(a)
        return {"motivo": "el portal respondió: EL NÚMERO DE IDENTIFICACIÓN INGRESADO NO SE ENCUENTRA REGISTRADO",
                "definitivo": True}
    monkeypatch.setattr(proc, "_intento", intento)
    r = proc.consultar(DATOS)
    assert len(llamadas) == 1
    assert r["encontrados"] == 0 and "NO SE ENCUENTRA REGISTRADO" in r["error"]
