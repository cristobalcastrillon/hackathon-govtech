"""Pruebas de estados financieros: números, normalización, indicadores, selección de
páginas y extracción/análisis con la IA simulada."""
import pymupdf
import pytest

from cumplimiento.documentos import estados_financieros as ef

BALANCE = """ESTADO DE SITUACION FINANCIERA
ACME S.A.S.  NIT 900.123.456
Cifras expresadas en miles de pesos
                              2025          2024
Activos corrientes        1.200.000     1.000.000
Activos no corrientes       800.000       700.000
Total activos             2.000.000     1.700.000
Pasivos corrientes          600.000       500.000
Pasivos no corrientes       400.000       300.000
Total pasivos             1.000.000       800.000
Total patrimonio          1.000.000       900.000"""

RESULTADOS = """ESTADO DE RESULTADOS
                              2025          2024
Ingresos operacionales    3.000.000     2.500.000
Costos de ventas          1.800.000     1.500.000
Utilidad bruta            1.200.000     1.000.000
Gastos de administracion    700.000       650.000
Utilidad operacional        500.000       350.000
Utilidad neta del ejercicio 150.000       120.000"""

CAMARA = """CAMARA DE COMERCIO DE BOGOTA
CERTIFICADO DE EXISTENCIA Y REPRESENTACION LEGAL
EL SECRETARIO DE LA CAMARA DE COMERCIO CERTIFICA:
NOMBRE: ACME S.A.S.   NIT: 900123456-7
REPRESENTANTE LEGAL: JUAN PEREZ GOMEZ  C.C. 12.345.678"""


def pdf(*paginas: str) -> bytes:
    doc = pymupdf.open()
    for texto in paginas:
        page = doc.new_page()
        if texto:
            page.insert_text((40, 60), texto, fontsize=9, fontname="cour")
        else:  # página "escaneada": solo un dibujo, sin texto
            page.draw_rect(pymupdf.Rect(50, 50, 300, 300), color=(0, 0, 0), fill=(0.5, 0.5, 0.5))
    return doc.tobytes()


def periodo(anio="2025", **campos):
    base = {"periodo": anio, "fecha_corte": f"{anio}-12-31", "activos_corrientes": 1_200_000,
            "activos_no_corrientes": 800_000, "activos_totales": 2_000_000, "pasivos_corrientes": 600_000,
            "pasivos_no_corrientes": 400_000, "pasivos_totales": 1_000_000, "patrimonio": 1_000_000,
            "ingresos": 3_000_000, "costos": 1_800_000, "utilidad_neta": 150_000}
    base.update(campos)
    return base


@pytest.fixture
def sin_clave(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@pytest.fixture
def con_clave(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-prueba")
    for v in ("LLM_MODEL_FINANZAS", "LLM_MODEL_FINANZAS_RESPALDO"):
        monkeypatch.delenv(v, raising=False)


# ── Números ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("entrada, esperado", [
    ("1.234.567", 1234567.0),
    ("1,234,567", 1234567.0),
    ("(12.345)", -12345.0),
    ("-1,234.50", -1234.5),
    ("1.234,50", 1234.5),
    ("12.345-", -12345.0),
    ("$ 1.234", 1234.0),        # tres decimales tras el separador = miles
    ("1.23", 1.23),
    ("1,5", 1.5),
    ("-", 0.0),
    ("—", 0.0),
    (1234, 1234.0),
    (12.5, 12.5),
    (None, None),
    ("", None),
    ("null", None),
    ("N/A", None),
    ("abc", None),
    (True, None),
])
def test_numero(entrada, esperado):
    assert ef._numero(entrada) == esperado


# ── Normalización y validación ─────────────────────────────────────
def test_normalizar_miles_y_derivados():
    crudo = {"empresa": "ACME S.A.S.", "nit": "900.123.456-7", "unidad": "Miles de pesos",
             "periodos": [
                 {"periodo": "2025", "activos_corrientes": "1.200", "activos_no_corrientes": "800",
                  "pasivos_corrientes": "600", "pasivos_no_corrientes": "400", "patrimonio": "1.000",
                  "ingresos": "3.000", "costos": "(1.800)", "utilidad_neta": "150"},
                 {"periodo": "2024", "activos_totales": "1.700", "pasivos_totales": "800",
                  "ingresos": "2.500", "utilidad_neta": "120"},
             ]}
    r = ef._normalizar(crudo)
    assert r["unidad_original"] == "miles"
    assert r["nit"] == "9001234567"
    assert [p["periodo"] for p in r["periodos"]] == ["2024", "2025"]   # el último es el actual
    act = r["periodos"][-1]
    assert act["activos_totales"] == 2_000_000          # corriente + no corriente
    assert act["pasivos_totales"] == 1_000_000
    assert act["costos"] == 1_800_000                   # costos siempre positivos
    assert act["utilidad_bruta"] == 1_200_000           # ingresos - costos
    ant = r["periodos"][0]
    assert ant["patrimonio"] == 900_000                 # activos - pasivos
    v = r["validacion"]
    assert v["balance_cuadra"] and v["subtotales_cuadran"] and v["confiable"]
    assert v["periodos_completos"] == 2


def test_normalizar_balance_que_no_cuadra_y_unidad_no_indicada():
    crudo = {"periodos": [{"periodo": "2025", "activos_totales": 2_000_000_000, "pasivos_totales": 900_000_000,
                           "patrimonio": 500_000_000, "ingresos": 10, "utilidad_neta": 1,
                           "activos_corrientes": 2_500_000_000}]}
    r = ef._normalizar(crudo)
    v = r["validacion"]
    assert r["unidad_original"] == "no_indicada"
    assert not v["balance_cuadra"] and not v["confiable"]
    assert not v["subtotales_cuadran"]
    texto = " | ".join(v["advertencias"])
    assert "no cuadra" in texto and "no indica la unidad" in texto and "activo corriente" in texto


def test_normalizar_rubros_faltantes_y_periodos_vacios():
    crudo = {"unidad": "millones", "periodos": [{"periodo": "2025", "activos_totales": "3"},
                                                {"periodo": "2024"}, "basura"]}
    r = ef._normalizar(crudo)
    assert len(r["periodos"]) == 1                       # el período sin cifras se descarta
    assert r["periodos"][0]["activos_totales"] == 3_000_000
    assert r["validacion"]["periodos_completos"] == 0 and not r["validacion"]["confiable"]
    assert any("no se encontró" in a for a in r["validacion"]["advertencias"])


# ── Indicadores y variaciones ──────────────────────────────────────
def test_indicadores():
    q = periodo(inventarios=200_000, deuda_financiera=300_000, utilidad_bruta=1_200_000,
                utilidad_operacional=500_000)
    i = ef.indicadores(q)
    assert i["razon_corriente"] == 2.0
    assert i["prueba_acida"] == round(1_000_000 / 600_000, 2)
    assert i["nivel_endeudamiento"] == 50.0
    assert i["endeudamiento_financiero"] == 15.0
    assert i["margen_bruto"] == 40.0
    assert i["margen_operacional"] == round(500_000 / 3_000_000 * 100, 2)
    assert i["margen_neto"] == 5.0
    assert i["roe"] == 15.0
    assert i["roa"] == 7.5
    assert i["capital_trabajo_neto"] == 600_000


def test_indicadores_sin_datos_o_division_por_cero():
    i = ef.indicadores({"activos_corrientes": 100, "pasivos_corrientes": 0, "ingresos": None})
    assert i["razon_corriente"] is None and i["margen_neto"] is None and i["roe"] is None
    assert i["capital_trabajo_neto"] == 100


def test_variaciones():
    ant = periodo("2024", ingresos=1_000_000, utilidad_neta=100_000)
    act = periodo("2025", ingresos=2_000_000, utilidad_neta=-50_000)
    v = ef._variaciones([ant, act])
    textos = [x["descripcion"] for x in v]
    assert any("Ingresos aumentó 100 %" in t for t in textos)
    assert any("Pasó de utilidad a pérdida" in t for t in textos)
    assert all(x["severidad"] in ("alta", "media") for x in v)
    assert ef._variaciones([act]) == []


# ── Lectura del PDF y selección de páginas ─────────────────────────
def test_textos_y_seleccion_de_paginas():
    datos = pdf("Informe del revisor fiscal\nOpinion sin salvedades.", BALANCE, RESULTADOS,
                "NOTAS A LOS ESTADOS FINANCIEROS\nNota 1. Entidad que reporta.")
    textos = ef.textos_paginas(datos)
    assert len(textos) == 4
    assert "Total activos" in textos[1]
    assert ef._seleccionar_paginas(textos) == [1, 2]
    assert ef.parece_estados_financieros(textos)
    assert not ef.parece_camara_de_comercio(textos)


def test_camara_de_comercio_no_es_estados_financieros():
    textos = ef.textos_paginas(pdf(CAMARA))
    assert ef.parece_camara_de_comercio(textos)
    assert not ef.parece_estados_financieros(textos)


def test_paginas_para_vision_incluye_vecinas_escaneadas():
    textos = ["x" * 600, "", "x" * 600, "x" * 600]
    assert ef._paginas_para_vision(textos, [2]) == [1, 2]


# ── Extracción con IA simulada ─────────────────────────────────────
def _respuesta_ia(confiable=True):
    p = {"periodo": "2025", "fecha_corte": "2025-12-31", "activos_totales": "2.000.000",
         "pasivos_totales": "1.000.000", "patrimonio": "1.000.000" if confiable else "300.000",
         "ingresos": "3.000.000", "utilidad_neta": "150.000"}
    return {"empresa": "ACME S.A.S.", "nit": "900123456", "unidad": "miles", "periodos": [p]}


def test_extraer_sin_clave_no_llama_a_la_ia(sin_clave, monkeypatch):
    monkeypatch.setattr(ef, "_llm_json", lambda *a: pytest.fail("no debe llamar a la IA"))
    r = ef.extraer(pdf(BALANCE))
    assert r["periodos"] == [] and "OPENAI_API_KEY" in r["error"]


def test_cliente_sin_clave_lanza_error_claro(sin_clave):
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        ef._cliente()


def test_extraer_por_texto_se_detiene_en_el_primer_confiable(con_clave, monkeypatch):
    llamadas = []

    def falso(contenido, modelo):
        llamadas.append((modelo, type(contenido).__name__))
        assert "Total activos" in contenido and "--- Página 1 ---" in contenido
        return _respuesta_ia()
    monkeypatch.setattr(ef, "_llm_json", falso)
    r = ef.extraer(pdf(BALANCE, RESULTADOS))
    assert llamadas == [("gpt-5-mini", "str")]
    assert r["modelo"] == "gpt-5-mini" and r["fuente"] == "texto de 2 página(s)"
    assert r["periodos"][0]["activos_totales"] == 2_000_000_000
    assert r["validacion"]["confiable"]


def test_extraer_reintenta_con_imagen_y_modelo_superior(con_clave, monkeypatch):
    monkeypatch.setenv("LLM_MODEL_FINANZAS_RESPALDO", "gpt-5-prueba")
    llamadas = []

    def falso(contenido, modelo):
        tipo = "texto" if isinstance(contenido, str) else "imagen"
        llamadas.append((modelo, tipo))
        if tipo == "imagen":
            assert contenido[1]["type"] == "image_url" and contenido[1]["image_url"]["detail"] == "high"
        return _respuesta_ia(confiable=(modelo == "gpt-5-prueba"))
    monkeypatch.setattr(ef, "_llm_json", falso)
    r = ef.extraer(pdf(BALANCE, RESULTADOS))
    assert llamadas == [("gpt-5-mini", "texto"), ("gpt-5-mini", "imagen"), ("gpt-5-prueba", "texto")]
    assert r["modelo"] == "gpt-5-prueba" and r["validacion"]["confiable"]


def test_extraer_escaneado_usa_imagenes(con_clave, monkeypatch):
    llamadas = []
    monkeypatch.setattr(ef, "_llm_json", lambda c, m: llamadas.append(m) or _respuesta_ia())
    r = ef.extraer(pdf("", ""))
    assert llamadas == ["gpt-5-mini"] and r["fuente"] == "páginas escaneadas"


def test_extraer_errores_de_la_ia(con_clave, monkeypatch):
    def falla(c, m):
        raise ValueError("la IA no devolvió respuesta")
    monkeypatch.setattr(ef, "_llm_json", falla)
    r = ef.extraer(pdf(BALANCE))
    assert r["periodos"] == [] and r["error"].startswith("No se pudieron leer los estados financieros")
    monkeypatch.setattr(ef, "_llm_json", lambda c, m: {"periodos": []})
    r = ef.extraer(pdf(BALANCE))
    assert "No se encontraron cifras" in r["error"]


def test_extraer_rechaza_camara_de_comercio(con_clave, monkeypatch):
    monkeypatch.setattr(ef, "_llm_json", lambda *a: pytest.fail("no debe llamar a la IA"))
    r = ef.extraer(pdf(CAMARA))
    assert "Cámara de Comercio" in r["error"]


# ── Análisis crediticio ─────────────────────────────────────────────
def _eeff(*periodos, advertencias=()):
    return {"empresa": "ACME", "periodos": list(periodos),
            "validacion": {"confiable": not advertencias, "advertencias": list(advertencias)}}


def test_analizar_sin_cifras_suficientes(con_clave):
    r = ef.analizar(_eeff({"periodo": "2025", "activos_totales": 1}))
    assert "No hay cifras suficientes" in r["error"]


def test_analizar_sin_clave_devuelve_indicadores(sin_clave):
    r = ef.analizar(_eeff(periodo()))
    assert "OPENAI_API_KEY" in r["error"]
    assert r["indicadores"]["razon_corriente"] == 2.0 and r["periodo_analizado"] == "2025"


def test_analizar_limita_el_cupo(con_clave, monkeypatch):
    vistos = {}

    def falso(prompt, modelo):
        vistos["prompt"] = prompt
        return {"fortalezas": ["liquidez"], "debilidades": [], "nivel_riesgo_crediticio": "bajo",
                "score_crediticio": 150, "monto_maximo_credito_sugerido": "900.000.000",
                "recomendacion": "otorgar_credito", "justificacion_monto": "Buena liquidez."}
    monkeypatch.setattr(ef, "_llm_json", falso)
    listas = [{"lista_nombre": "OFAC", "encontrados": 1}, {"lista_id": "policia", "error": "captcha"},
              {"lista_nombre": "ONU", "encontrados": 0}]
    r = ef.analizar(_eeff(periodo("2024"), periodo()), {"razon_social": "ACME", "nit": ""}, listas)
    # tope = min(60 % de 1.200.000 ; 50 % de 1.000.000) = 500.000
    assert r["monto_maximo_credito_sugerido"] == 500_000
    assert "se limitó a $500,000" in r["justificacion_monto"]
    assert r["score_crediticio"] == 100 and r["nivel_riesgo_crediticio"] == "bajo"
    assert r["recomendacion"] == "otorgar_credito" and r["cifras_coherentes"]
    assert "- OFAC: coincidencia" in vistos["prompt"] and "- policia: no consultada" in vistos["prompt"]
    assert "ONU" not in vistos["prompt"] and "- razon_social: ACME" in vistos["prompt"]


def test_analizar_patrimonio_negativo_niega_credito(con_clave, monkeypatch):
    monkeypatch.setattr(ef, "_llm_json", lambda p, m: {
        "monto_maximo_credito_sugerido": 1000, "recomendacion": "rara", "nivel_riesgo_crediticio": "x",
        "score_crediticio": "no"})
    r = ef.analizar(_eeff(periodo(patrimonio=-10), advertencias=["2025: el balance no cuadra"]))
    assert r["monto_maximo_credito_sugerido"] == 0
    assert r["recomendacion"] == "no_otorgar_credito"
    assert r["nivel_riesgo_crediticio"] == "medio" and r["score_crediticio"] == 0
    assert not r["cifras_coherentes"] and r["nota_cifras"].startswith("Revisa las cifras")


def test_analizar_error_de_la_ia(con_clave, monkeypatch):
    def falla(p, m):
        raise TimeoutError("tiempo agotado")
    monkeypatch.setattr(ef, "_llm_json", falla)
    r = ef.analizar(_eeff(periodo()))
    assert r["error"].startswith("No se pudo generar el análisis crediticio") and "indicadores" in r


def test_modelos_configurables(monkeypatch):
    monkeypatch.setenv("LLM_MODEL_FINANZAS", "gpt-x")
    assert ef._modelo() == "gpt-x"
    monkeypatch.delenv("LLM_MODEL_FINANZAS")
    assert ef._modelo() == "gpt-5-mini" and ef._modelo_respaldo() == "gpt-5"
