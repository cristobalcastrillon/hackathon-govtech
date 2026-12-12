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
