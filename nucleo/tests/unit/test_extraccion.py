"""Pruebas de extracción de documentos (cédula, Cámara de Comercio, detección de tipo)
con PDFs mínimos generados aquí y la IA simulada."""
import json

import pymupdf
import pytest

from cumplimiento import documentos
from cumplimiento.documentos import estados_financieros as ef
from cumplimiento.documentos import extraccion as ex
from cumplimiento.llm import GenerativeModel

CAMARA = """CAMARA DE COMERCIO DE BOGOTA
CERTIFICADO DE EXISTENCIA Y REPRESENTACION LEGAL
EL SECRETARIO DE LA CAMARA DE COMERCIO CERTIFICA:
NOMBRE: ACME S.A.S.   NIT: 900123456-7
REPRESENTANTE LEGAL: JUAN PEREZ GOMEZ  C.C. 12.345.678
SUPLENTE: ANA RUIZ  C.C. 87.654.321"""

CAMARA_SIN_REPRESENTANTES = """CAMARA DE COMERCIO DE MEDELLIN
EL SECRETARIO CERTIFICA:
RAZON SOCIAL: BETA LTDA   NIT 800999888
OBJETO SOCIAL: comercio al por mayor de productos varios"""

BALANCE = """ESTADO DE SITUACION FINANCIERA
                              2025          2024
Activos corrientes        1.200.000     1.000.000
Activos no corrientes       800.000       700.000
Total activos             2.000.000     1.700.000
Total pasivos             1.000.000       800.000
Total patrimonio          1.000.000       900.000
Ingresos operacionales    3.000.000     2.500.000
Utilidad neta               150.000       120.000"""

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 200
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 200


def pdf(*paginas: str) -> bytes:
    doc = pymupdf.open()
    for texto in paginas:
        page = doc.new_page()
        if texto:
            page.insert_text((40, 60), texto, fontsize=9, fontname="cour")
        else:  # página escaneada: sin texto
            page.draw_rect(pymupdf.Rect(50, 50, 300, 300), color=(0, 0, 0), fill=(0.5, 0.5, 0.5))
    return doc.tobytes()


@pytest.fixture
def sin_clave(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@pytest.fixture
def ia(monkeypatch):
    """IA simulada: `ia.respuestas` (texto o excepción, en orden); `ia.llamadas` guarda lo enviado."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-prueba")

    class Falsa:
        respuestas: list = []
        llamadas: list = []

    def generate_content(self, contenido, **kw):
        Falsa.llamadas.append(contenido)
        r = Falsa.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return type("R", (), {"text": r})()
    Falsa.respuestas, Falsa.llamadas = [], []
    monkeypatch.setattr(GenerativeModel, "generate_content", generate_content)
    return Falsa


# ── Formato, validación y detección ────────────────────────────────
@pytest.mark.parametrize("datos, formato", [
    (b"%PDF-1.7\n...", "pdf"), (JPG, "jpeg"), (PNG, "png"), (WEBP, "webp"), (b"BM\x00\x00", ""), (b"", ""),
])
def test_formato_archivo(datos, formato):
    assert documentos.formato_archivo(datos) == formato


def test_validar_archivo(monkeypatch):
    assert documentos.validar_archivo(PNG, "foto.png") == ""
    assert documentos.validar_archivo(PNG, "sin_extension") == ""
    assert "vacío" in documentos.validar_archivo(b"%PDF-", "a.pdf")
    assert "no coincide" in documentos.validar_archivo(PNG, "cedula.pdf")
    assert "no coincide" in documentos.validar_archivo(JPG, "cedula.png")
    assert "Formato no admitido" in documentos.validar_archivo(b"BM" + b"\x00" * 200, "foto.bmp")
    monkeypatch.setattr(ex, "MAX_BYTES", 150)
    assert "demasiado grande" in documentos.validar_archivo(PNG, "foto.png")


def test_detectar_tipo_documento():
    assert documentos.detectar_tipo_documento("camara.pdf", pdf(CAMARA)) == "camara_comercio"
    assert documentos.detectar_tipo_documento("eeff.pdf", pdf("Dictamen del revisor", BALANCE)) == \
        "estados_financieros"
    assert documentos.detectar_tipo_documento("escaneado.pdf", pdf("")) == "camara_comercio"
    assert documentos.detectar_tipo_documento("cedula.jpg", JPG) == "cedula"
    assert documentos.detectar_tipo_documento("foto", PNG) == "cedula"          # por contenido
    assert documentos.detectar_tipo_documento("doc.pdf", b"no es pdf") == "camara_comercio"  # por extensión
    assert documentos.detectar_tipo_documento("notas.txt", b"hola") == "otro"


# ── JSON de la IA ───────────────────────────────────────────────────
@pytest.mark.parametrize("texto", [
    '{"a": 1}',
    '```json\n{"a": 1}\n```',
    'Aquí está:\n```\n{"a": 1}\n```',
    'Respuesta: {"a": 1} fin',
])
def test_parse_json_response(texto):
    assert ex._parse_json_response(texto) == {"a": 1}


def test_parse_json_response_invalido():
    with pytest.raises(ValueError):
        ex._parse_json_response("sin json")


# ── Cédula ──────────────────────────────────────────────────────────
def test_cedula_sin_clave(sin_clave, monkeypatch):
    monkeypatch.setattr(GenerativeModel, "generate_content", lambda *a, **k: pytest.fail("no debe llamar"))
    r = documentos.extraer_cedula(JPG)
    assert "OPENAI_API_KEY" in r["error"] and r["numero_doc"] == "" and r["nombres"] == ""


def test_cedula_normaliza_respuesta(ia):
    ia.respuestas = ['```json\n{"tipo_doc": "cc", "numero_doc": "1.234.567.890", "fecha_expedicion": '
                     '"01/02/2010", "nombres": " JUAN CARLOS ", "apellidos": "PEREZ", '
                     '"fecha_nacimiento": null}\n```']
    r = documentos.extraer_cedula(PNG)
    assert r == {"tipo_doc": "CC", "numero_doc": "1234567890", "fecha_expedicion": "01/02/2010",
                 "nombres": "JUAN CARLOS", "apellidos": "PEREZ", "fecha_nacimiento": ""}
    imagen, prompt = ia.llamadas[0]
    assert imagen["mime_type"] == "image/png" and "cédula" in prompt


def test_cedula_reintenta_una_vez(ia):
    ia.respuestas = [RuntimeError("timeout"), '{"numero_doc": "123", "fecha_expedicion": ""}']
    r = documentos.extraer_cedula(JPG)
    assert r["numero_doc"] == "123" and r["tipo_doc"] == "CC" and "error" not in r
    assert len(ia.llamadas) == 2


def test_cedula_falla_dos_veces(ia):
    ia.respuestas = ["no es json", RuntimeError("caída")]
    r = documentos.extraer_cedula(JPG)
    assert r["error"].startswith("No se pudo leer la cédula") and "caída" in r["error"]
    assert r["numero_doc"] == ""


# ── Cámara de Comercio ─────────────────────────────────────────────
def test_camara_sin_clave(sin_clave):
    r = documentos.extraer_camara_comercio(pdf(CAMARA))
    assert "OPENAI_API_KEY" in r["error"] and r["representantes_legales"] == []


def test_camara_por_texto(ia):
    ia.respuestas = [json.dumps({
        "razon_social": "ACME S.A.S.", "nit": "900123456",
        "representantes_legales": [
            {"nombre": "JUAN PEREZ GOMEZ", "cedula": "12.345.678", "cargo": "Representante Legal Principal"},
            {"nombre": "ANA RUIZ", "cedula": None, "cargo": None},
            {"nombre": "", "cedula": "1"},
            "basura"]})]
    r = documentos.extraer_camara_comercio(pdf(CAMARA))
    assert len(ia.llamadas) == 1 and isinstance(ia.llamadas[0], str)
    assert "JUAN PEREZ GOMEZ" in ia.llamadas[0]            # el texto del PDF va en el prompt
    assert r["representantes_legales"] == [
        {"nombre": "JUAN PEREZ GOMEZ", "cedula": "12345678", "cargo": "Representante Legal Principal"},
        {"nombre": "ANA RUIZ", "cedula": "", "cargo": "Representante Legal"},
    ]
    assert r["representante_legal"] == "JUAN PEREZ GOMEZ"


def test_camara_escaneada_usa_vision(ia):
    ia.respuestas = ['{"razon_social": "BETA", "representante_legal": "PEDRO DIAZ"}']
    r = documentos.extraer_camara_comercio(pdf(""))
    parte, prompt = ia.llamadas[0]
    assert parte["mime_type"] == "application/pdf" and "REPRESENTANTES LEGALES" in prompt
    assert r["representantes_legales"] == [{"nombre": "PEDRO DIAZ", "cedula": "", "cargo": "Representante Legal"}]


def test_camara_vision_falla_y_el_texto_completa(ia):
    ia.respuestas = [RuntimeError("archivo no admitido"),
                     '{"razon_social": "BETA LTDA", "nit": "800999888", "representantes_legales": []}']
    r = documentos.extraer_camara_comercio(pdf(CAMARA_SIN_REPRESENTANTES))
    assert len(ia.llamadas) == 2
    assert r["razon_social"] == "BETA LTDA" and r["nit"] == "800999888"
    assert "error" not in r


def test_camara_error_de_texto(ia):
    ia.respuestas = ["respuesta sin json"]
    r = documentos.extraer_camara_comercio(pdf(CAMARA))
    assert r["error"].startswith("No se pudo leer la cámara de comercio")
    assert r["representantes_legales"] == [] and r["razon_social"] == ""


# ── Punto de entrada ───────────────────────────────────────────────
def test_extraer_documento_sin_clave(sin_clave):
    r = documentos.extraer_documento(pdf(CAMARA), "camara.pdf")
    assert r["tipo"] == "camara_comercio" and "OPENAI_API_KEY" in r["error"]
    r = documentos.extraer_documento(JPG, "cedula.jpg")
    assert r["tipo"] == "cedula" and "OPENAI_API_KEY" in r["error"]
    r = documentos.extraer_documento(pdf("Dictamen", BALANCE), "eeff.pdf")
    assert r["tipo"] == "estados_financieros" and "OPENAI_API_KEY" in r["error"]


def test_extraer_documento_validaciones():
    assert "vacío" in documentos.extraer_documento(b"", "a.pdf")["error"]
    assert "no coincide" in documentos.extraer_documento(PNG, "a.pdf")["error"]
    r = documentos.extraer_documento(PNG, "a.png", tipo_forzado="pasaporte")
    assert "desconocido" in r["error"] and r["tipo"] == "otro"


def test_extraer_documento_estados_financieros_reutiliza_texto(monkeypatch):
    vistos = {}

    def falso(file_bytes, textos=None):
        vistos["textos"] = textos
        return {"periodos": [{"periodo": "2025"}], "empresa": "ACME"}
    monkeypatch.setattr(ef, "extraer", falso)
    r = documentos.extraer_documento(pdf("Dictamen", BALANCE), "eeff.pdf")
    assert r == {"tipo": "estados_financieros", "datos": {"periodos": [{"periodo": "2025"}], "empresa": "ACME"}}
    assert len(vistos["textos"]) == 2 and "Total activos" in vistos["textos"][1]


def test_extraer_documento_tipo_forzado(monkeypatch):
    monkeypatch.setattr(ef, "extraer", lambda b, textos=None: {"periodos": [], "error": "sin cifras"})
    r = documentos.extraer_documento(pdf(CAMARA), "x.pdf", tipo_forzado="estados_financieros")
    assert r["tipo"] == "estados_financieros" and r["error"] == "sin cifras"


def test_extraer_estados_financieros_captura_excepciones(monkeypatch):
    def explota(*a, **k):
        raise MemoryError("PDF enorme")
    monkeypatch.setattr(ef, "extraer", explota)
    r = documentos.extraer_estados_financieros(b"%PDF-")
    assert r["periodos"] == [] and "PDF enorme" in r["error"]
    monkeypatch.setattr(ef, "analizar", explota)
    assert "PDF enorme" in documentos.analizar_riesgo_crediticio({})["error"]


def test_extraer_archivo(tmp_path, ia):
    ia.respuestas = ['{"numero_doc": "98765432", "nombres": "ANA"}']
    ruta = tmp_path / "cedula.jpg"
    ruta.write_bytes(JPG)
    r = documentos.extraer_archivo(ruta)
    assert r["tipo"] == "cedula" and r["datos"]["numero_doc"] == "98765432"
