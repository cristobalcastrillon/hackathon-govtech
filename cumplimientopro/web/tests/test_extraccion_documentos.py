"""Extracción de documentos: RUT sin IA y errores de la IA con su motivo real."""
import llm_client as L
import extractor as ext

# RUT ficticio con la misma estructura del texto que genera la DIAN (formulario 001)
RUT_JURIDICA = """2. Concepto 0 2 Actualización
4. Número de formulario 141100000000
5. Número de Identificación Tributaria (NIT) 6. DV 12. Dirección seccional 14. Buzón electrónico
9 0 0 1 2 3 4 5 6 7 Impuestos de Bogotá 3 2
IDENTIFICACIÓN
24. Tipo de contribuyente 25. Tipo de documento 26. Número de Identificación
Persona jurídica 1
31. Primer apellido 32. Segundo apellido 33. Primer nombre 34. Otros nombres
35. Razón social
EMPRESA DE PRUEBA SAS
36. Nombre comercial 37. Sigla
UBICACIÓN
38. País 39. Departamento 40. Ciudad/Municipio
COLOMBIA 1 6 9 Antioquia 0 5 Medellín 0 0 1
41. Dirección principal
CR 1 2 3
984. Nombre PEREZ GOMEZ ANA
985. Cargo Representante Legal Principal Certificado
"""


def test_rut_se_reconoce_y_se_lee_sin_ia(monkeypatch):
    def sin_ia(*a, **k):
        raise AssertionError("el RUT no debe usar la IA")
    monkeypatch.setattr(ext, "_extraer_cc_texto", sin_ia)
    monkeypatch.setattr(ext, "_extraer_cc_vision", sin_ia)
    assert ext.es_rut(RUT_JURIDICA)
    d = ext.extraer_rut_texto(RUT_JURIDICA)
    assert (d["nit"], d["nit_dv"]) == ("900123456", "7")
    assert d["razon_social"] == "EMPRESA DE PRUEBA SAS"
    assert d["tipo_doc"] == "NIT" and d["tipo_contribuyente"] == "Persona jurídica"
    assert (d["departamento"], d["ciudad"]) == ("Antioquia", "Medellín")
    assert d["direccion"] == "CR 1 2 3"
    assert d["representantes_legales"] == [
        {"nombre": "PEREZ GOMEZ ANA", "cedula": "", "cargo": "Representante Legal Principal"}]


def test_camara_de_comercio_no_se_confunde_con_rut():
    assert not ext.es_rut("CÁMARA DE COMERCIO DE BOGOTÁ\nCERTIFICADO DE EXISTENCIA Y REPRESENTACIÓN LEGAL\nNIT 900123456")


class _ErrorSDK(Exception):
    status_code = 400
    body = [{"error": {"code": 400, "message": "Please pass a valid API key", "status": "INVALID_ARGUMENT"}}]


def test_error_de_clave_se_explica():
    e = L.describir_error(_ErrorSDK("Error code: 400"))
    assert "clave de la IA no es válida" in str(e) and "Please pass a valid API key" in str(e)
    assert e.status_code == 400


def test_error_generico_trae_motivo():
    class Otro(Exception):
        status_code = 400
        body = {"error": {"message": "Unsupported parameter: reasoning_effort"}}
    assert "Unsupported parameter" in str(L.describir_error(Otro("Error code: 400")))


def test_vertex_prefijo_de_modelo_y_pdf_como_image_url(monkeypatch):
    monkeypatch.setattr(L, "LLM_PROVIDER", "vertex")
    assert L.nombre_modelo("gemini-4-hydrogen") == "google/gemini-4-hydrogen"
    assert L.nombre_modelo("google/gemini-2.5-flash") == "google/gemini-2.5-flash"
    parte = L.GenerativeModel._build_media_part("application/pdf", b"%PDF-1.4")
    assert parte["type"] == "image_url" and parte["image_url"]["url"].startswith("data:application/pdf;base64,")


def test_vertex_envia_la_clave_en_x_goog_api_key_sin_bearer(monkeypatch):
    monkeypatch.setattr(L, "LLM_PROVIDER", "vertex")
    monkeypatch.setattr(L, "VERTEX_PROJECT", "proyecto-prueba")
    monkeypatch.setenv("VERTEX_API_KEY", "AQ.clave-de-prueba")
    c = L.crear_cliente()
    assert c.default_headers.get("x-goog-api-key") == "AQ.clave-de-prueba"
    import httpx2
    req = httpx2.Request("POST", "https://aiplatform.googleapis.com/x", headers={"Authorization": "Bearer AQ.x"})
    for hook in c._client.event_hooks["request"]:
        hook(req)
    assert "Authorization" not in req.headers


# Página de "Representación" de un RUT ficticio, con la forma del texto que genera la DIAN
RUT_CON_REPRESENTACION = RUT_JURIDICA.replace("984. Nombre PEREZ GOMEZ ANA\n985. Cargo Representante Legal Principal Certificado\n", """Representación
98. Representación 99. Fecha inicio ejercicio representación
REPRS LEGAL PRIN 2 0 1 7 0 5 0 1
100. Tipo de documento 101. Número de identificación 102. DV 103. Número de tarjeta profesional
Cédula de Ciudadaní 1 0 0 0 0 0 0 0 0 1
1
104. Primer apellido 105. Segundo apellido 106. Primer nombre 107. Otros nombres
PEREZ GOMEZ ANA MARIA
108. Número de Identificación Tributaria (NIT) 109. DV 110. Razón social representante legal
98. Representación 99. Fecha inicio ejercicio representación
REPRS LEGAL SUPL 2 0 2 0 0 1 1 5
100. Tipo de documento 101. Número de identificación 102. DV 103. Número de tarjeta profesional
Cédula de Extranjerí 5 0 0 0 0 2
1
104. Primer apellido 105. Segundo apellido 106. Primer nombre 107. Otros nombres
FICTICIO RAMIREZ LUIS
108. Número de Identificación Tributaria (NIT) 109. DV 110. Razón social representante legal
98. Representación 99. Fecha inicio ejercicio representación
100. Tipo de documento 101. Número de identificación 102. DV 103. Número de tarjeta profesional
1
104. Primer apellido 105. Segundo apellido 106. Primer nombre 107. Otros nombres
108. Número de Identificación Tributaria (NIT) 109. DV 110. Razón social representante legal
Fecha generación documento PDF: 01-12-2026 10:00:00AM
984. Nombre ENTIDAD QUE FIRMA SAS
985. Cargo
""")


def test_rut_trae_los_representantes_con_su_cedula():
    d = ext.extraer_rut_texto(RUT_CON_REPRESENTACION)
    assert d["representantes_legales"] == [
        {"nombre": "PEREZ GOMEZ ANA MARIA", "cedula": "1000000001", "tipo_documento": "CC",
         "cargo": "Representante legal principal"},
        {"nombre": "FICTICIO RAMIREZ LUIS", "cedula": "500002", "tipo_documento": "CE",
         "cargo": "Representante legal suplente"},
    ]
    # Quien firma (984) no es un representante si la sección de representación trae a alguien
    assert d["representante_legal"] == "PEREZ GOMEZ ANA MARIA"


def test_rut_sin_seccion_de_representacion_usa_quien_firma_y_cargo_vacio_no_se_corre():
    texto = RUT_JURIDICA.replace("985. Cargo Representante Legal Principal Certificado", "985. Cargo\nFecha generación")
    d = ext.extraer_rut_texto(texto)
    assert d["representantes_legales"] == [{"nombre": "PEREZ GOMEZ ANA", "cedula": "", "cargo": "Representante Legal"}]
