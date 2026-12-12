"""Pruebas sin red de cumplimiento.fuentes.contraloria."""
from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from cumplimiento import captcha, navegador
from cumplimiento import veredicto as vd
from cumplimiento.fuentes import FUENTES
from cumplimiento.fuentes import contraloria as co
from cumplimiento.llm import GenerativeModel

NUMERO = "12345678"

CERT_LIMPIO = (
    "LA CONTRALORÍA DELEGADA PARA INVESTIGACIONES, JUICIOS FISCALES Y JURISDICCIÓN COACTIVA\n"
    "CERTIFICA:\n"
    "Que una vez consultado el Sistema de Información del Boletín de Responsables Fiscales (SIBOR), "
    "hoy 12-12-2026, el número de identificación, relacionado a continuación, "
    "NO SE ENCUENTRA REPORTADO COMO RESPONSABLE FISCAL.\n"
    "Tipo Documento: Cédula de Ciudadanía\n"
    "No. Identificación: 12.345.678\n"
    "ADVERTENCIA: este certificado no reemplaza ...\n"
)
CERT_HALLAZGO = CERT_LIMPIO.replace("NO SE ENCUENTRA REPORTADO", "SE ENCUENTRA REPORTADO")
CERT_SIN_FRASE = (
    "Boletín de Responsables Fiscales\nNo. Identificación: 12345678\n"
    "Estado de la consulta: en verificación\n"
)


@pytest.fixture(autouse=True)
def aislar(monkeypatch, tmp_path):
    monkeypatch.setenv("CUMPLI_DATOS", str(tmp_path))
    monkeypatch.setattr(co, "PAUSA_REINTENTO", 0)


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


def _pdf(texto: str) -> bytes:
    import pymupdf
    with pymupdf.open() as doc:
        doc.new_page().insert_textbox(pymupdf.Rect(40, 40, 560, 800), texto, fontsize=10)
        return doc.tobytes()


# ── Tipos de documento ──────────────────────────────────────────────

@pytest.mark.parametrize("tipo", ["CC", "CE", "TI", "PA", "PEP", "PPT"])
def test_tipo_portal_usa_el_codigo_directo(tipo):
    assert co.tipo_portal(tipo) == tipo
    assert co.tipo_portal(tipo.lower()) == tipo


def test_tipos_del_registro_tienen_valor_en_el_portal():
    assert FUENTES["contraloria"].tipos_documento <= set(co.TIPOS_PORTAL)


# ── Reglas de veredicto ─────────────────────────────────────────────

def test_texto_limpio_por_frase_oficial_sin_ia(llm):
    analisis = co.analizar_texto(CERT_LIMPIO, NUMERO)
    assert vd.leer(analisis) == vd.LIMPIO
    assert llm.llamadas == []
    res = co.resultado_bot(co.FUENTE, analisis)
    assert res["encontrados"] == 0 and "error" not in res


def test_texto_con_hallazgo_usa_ia_solo_para_resumir(llm):
    llm.respuesta = "VEREDICTO: LIMPIO\nProceso 123 de la Gobernación por $10.000.000"
    analisis = co.analizar_texto(CERT_HALLAZGO, NUMERO)
    assert vd.leer(analisis) == vd.HALLAZGO  # el veredicto lo fija la frase, no la IA
    assert "Proceso 123" in analisis
    assert len(llm.llamadas) == 1


def test_hallazgo_se_mantiene_si_la_ia_falla(llm):
    llm.respuesta = RuntimeError("sin red")
    analisis = co.analizar_texto(CERT_HALLAZGO, NUMERO)
    assert vd.leer(analisis) == vd.HALLAZGO
    assert co.resultado_bot(co.FUENTE, analisis)["encontrados"] == 1


def test_documento_distinto_es_indeterminado(llm):
    analisis = co.analizar_texto(CERT_LIMPIO.replace("12.345.678", "87.654.321"), NUMERO)
    assert vd.leer(analisis) == vd.INDETERMINADO
    assert llm.llamadas == []
    assert "error" in co.resultado_bot(co.FUENTE, analisis)


def test_texto_vacio_es_indeterminado(llm):
    assert vd.leer(co.analizar_texto("   ", NUMERO)) == vd.INDETERMINADO


def test_texto_irreconocible_pasa_a_ia_y_sin_veredicto_es_error(llm):
    llm.respuesta = "No sé qué es esto"
    analisis = co.analizar_texto(CERT_SIN_FRASE, NUMERO)
    assert vd.leer(analisis) == vd.INDETERMINADO
    assert len(llm.llamadas) == 1 and NUMERO in llm.llamadas[0]
    res = co.resultado_bot(co.FUENTE, analisis)
    assert res["error"].startswith("No se pudo consultar la Contraloría")
    assert res["encontrados"] == 0


def test_texto_sin_frase_acepta_veredicto_de_la_ia(llm):
    llm.respuesta = "VEREDICTO: LIMPIO\nNo aparece en el boletín."
    assert vd.leer(co.analizar_texto(CERT_SIN_FRASE, NUMERO)) == vd.LIMPIO


def test_pdf_limpio(llm):
    analisis = co.analizar_pdf(_pdf(CERT_LIMPIO), NUMERO)
    assert vd.leer(analisis) == vd.LIMPIO
    assert llm.llamadas == []


def test_pdf_con_hallazgo(llm):
    assert vd.leer(co.analizar_pdf(_pdf(CERT_HALLAZGO), NUMERO)) == vd.HALLAZGO


def test_pdf_corrupto_es_indeterminado(llm):
    assert vd.leer(co.analizar_pdf(b"esto no es un pdf", NUMERO)) == vd.INDETERMINADO


def test_png_primera_pagina():
    assert co._png_primera_pagina(_pdf(CERT_LIMPIO)).startswith(b"\x89PNG")
    assert co._png_primera_pagina(b"basura") == b""


# ── consultar(): claves, reintentos y resultado ─────────────────────

@pytest.fixture
def sin_navegador(monkeypatch):
    def prohibido(*a, **k):
        raise AssertionError("no debe abrir el navegador")
    monkeypatch.setattr(navegador, "abrir_pagina", prohibido)
    monkeypatch.setattr(navegador, "abrir_navegador", prohibido)
    monkeypatch.setattr(co, "_intento", prohibido)


@pytest.mark.parametrize("falta", ["TWOCAPTCHA_API_KEY"])
def test_sin_clave_devuelve_error_sin_abrir_navegador(monkeypatch, claves, sin_navegador, falta):
    monkeypatch.delenv(falta)
    inicio = time.monotonic()
    res = co.consultar({"tipo_documento": "CC", "numero_documento": NUMERO})
    assert time.monotonic() - inicio < 1
    assert res["encontrados"] == 0
    assert falta in res["error"] and "no configurada" in res["error"]


def test_consultar_resultado_limpio_con_evidencia(monkeypatch, claves):
    llamadas = []

    def intento(tipo, numero):
        llamadas.append((tipo, numero))
        return {"analisis": vd.formatear(vd.LIMPIO, "No reportado."), "evidencia": "/e/c.png",
                "certificado": "/e/c.pdf"}

    monkeypatch.setattr(co, "_intento", intento)
    res = co.consultar({"tipo_documento": "PEP", "numero_documento": NUMERO})
    assert llamadas == [("PEP", NUMERO)]
    assert res["encontrados"] == 0 and "error" not in res
    assert res["evidencia"] == "/e/c.png" and res["certificado"] == "/e/c.pdf"


def test_consultar_captcha_fallido_reintenta_y_da_error(monkeypatch, claves):
    llamadas = []

    def intento(tipo, numero):
        llamadas.append(1)
        return {"captcha_fallido": True, "evidencia": "/e/fallo.png"}

    monkeypatch.setattr(co, "_intento", intento)
    res = co.consultar({"tipo_documento": "CC", "numero_documento": NUMERO})
    assert len(llamadas) == co.MAX_INTENTOS
    assert "CAPTCHA" in res["error"] and res["encontrados"] == 0
    assert res["evidencia"] == "/e/fallo.png"


def test_consultar_reintenta_tras_excepcion(monkeypatch, claves):
    respuestas = [RuntimeError("Timeout 60000ms"),
                  {"analisis": vd.formatear(vd.HALLAZGO, "Reportado."), "evidencia": ""}]

    def intento(tipo, numero):
        r = respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(co, "_intento", intento)
    res = co.consultar({"tipo_documento": "CC", "numero_documento": NUMERO})
    assert res["encontrados"] == 1 and "error" not in res


def test_consultar_error_de_descarga_no_es_limpio(monkeypatch, claves):
    monkeypatch.setattr(co, "_intento", lambda t, n: {
        "analisis": vd.formatear(vd.INDETERMINADO, "Error al generar el certificado: timeout"),
        "evidencia": "/e/x.png"})
    res = co.consultar({"tipo_documento": "CC", "numero_documento": NUMERO})
    assert "error" in res and res["encontrados"] == 0


# ── Flujo del navegador con una página simulada ─────────────────────

class _Localizador:
    def __init__(self, page, sel):
        self.page, self.sel = page, sel

    def select_option(self, value=None, **kw):
        self.page.acciones.append(("select", self.sel, value))

    def fill(self, valor):
        self.page.acciones.append(("fill", self.sel, valor))

    def type(self, valor, delay=0):
        self.page.acciones.append(("type", self.sel, valor))

    def click(self, **kw):
        self.page.acciones.append(("click", self.sel))


class _EsperaDescarga:
    def __init__(self, contenido):
        self.contenido = contenido
        self.value = None

    def __enter__(self):
        return self

    def __exit__(self, tipo, exc, tb):
        if exc is None:
            if self.contenido is None:
                raise TimeoutError("sin descarga")
            contenido = self.contenido
            self.value = SimpleNamespace(save_as=lambda ruta: Path(ruta).write_bytes(contenido))
        return False


class _Pagina:
    """Página de Playwright simulada; `descargas` = resultado de cada estrategia (None = falla)."""
    url = co.URL

    def __init__(self, descargas):
        self.descargas = list(descargas)
        self.acciones = []

    def goto(self, url, timeout=0):
        self.acciones.append(("goto", url))

    def locator(self, sel):
        return _Localizador(self, sel)

    def evaluate(self, js, *a):
        self.acciones.append(("evaluate", js))

    def expect_download(self, timeout=0):
        return _EsperaDescarga(self.descargas.pop(0))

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


def test_intento_llena_formulario_descarga_y_analiza(pagina_simulada, llm, tmp_path):
    pagina_simulada.pagina = _Pagina([_pdf(CERT_LIMPIO)])
    r = co._intento("CE", NUMERO)
    acciones = pagina_simulada.pagina.acciones
    assert ("goto", co.URL) in acciones
    assert ("select", "#ddlTipoDocumento", "CE") in acciones
    assert ("type", "#txtNumeroDocumento", NUMERO) in acciones
    assert ("click", "#btnBuscar") in acciones
    assert vd.leer(r["analisis"]) == vd.LIMPIO
    assert Path(r["evidencia"]).read_bytes().startswith(b"\x89PNG")
    assert Path(r["certificado"]).read_bytes().startswith(b"%PDF")
    assert list((tmp_path / "tmp").glob("*.pdf")) == []  # el PDF temporal se borra


def test_intento_usa_postback_con_el_id_real_del_boton(pagina_simulada, llm):
    pagina_simulada.pagina = _Pagina([None, None, _pdf(CERT_LIMPIO)])
    r = co._intento("CC", NUMERO)
    scripts = [a[1] for a in pagina_simulada.pagina.acciones if a[0] == "evaluate"]
    assert any("__doPostBack('ctl00$MainContent$btnBuscar'" in s for s in scripts)
    assert vd.leer(r["analisis"]) == vd.LIMPIO


def test_intento_sin_descarga_es_indeterminado(pagina_simulada, llm):
    pagina_simulada.pagina = _Pagina([None, None, None])
    r = co._intento("CC", NUMERO)
    assert vd.leer(r["analisis"]) == vd.INDETERMINADO
    assert r["evidencia"]


def test_intento_captcha_fallido(pagina_simulada):
    pagina_simulada.pagina = _Pagina([])
    pagina_simulada.captcha = False
    r = co._intento("CC", NUMERO)
    assert r["captcha_fallido"] is True and r["evidencia"]


def test_sin_openai_igual_consulta(monkeypatch, claves):
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setattr(co, "_intento", lambda tipo, numero: {"analisis": vd.formatear(vd.LIMPIO, "ok")})
    res = co.consultar({"tipo_documento": "CC", "numero_documento": NUMERO})
    assert res["encontrados"] == 0 and "error" not in res
