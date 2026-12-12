import pytest

from cumplimiento.texto import DatoInvalido, limpiar_datos, norm, normalizar_documento, normalizar_fecha


@pytest.mark.parametrize("entrada,tipo,esperado", [
    ("CC No 21.069.549", "CC", "21069549"),
    ("21 069 549", "CC", "21069549"),
    ("NIT 900.123.456-7", "NIT", "900123456"),
    ("PA Nº ab-123456", "PA", "AB123456"),
    ("C.E. 123456", "CE", "123456"),
])
def test_normalizar_documento(entrada, tipo, esperado):
    assert normalizar_documento(entrada, tipo) == esperado


@pytest.mark.parametrize("malo", ["12", "abc", "1" * 25])
def test_documento_invalido(malo):
    with pytest.raises(DatoInvalido):
        normalizar_documento(malo, "CC")


@pytest.mark.parametrize("entrada,esperado", [
    ("1/2/2005", "01/02/2005"), ("2005-02-01", "01/02/2005"), ("31/12/1999", "31/12/1999"), ("", ""),
])
def test_normalizar_fecha(entrada, esperado):
    assert normalizar_fecha(entrada) == esperado


@pytest.mark.parametrize("mala", ["31/02/2020", "2020/01/01", "hoy"])
def test_fecha_invalida(mala):
    with pytest.raises(DatoInvalido):
        normalizar_fecha(mala)


def test_norm():
    assert norm("  ÁRBOL Ñandú ") == "arbol nandu"
    assert norm(None) == ""


def test_limpiar_datos_persona():
    d = limpiar_datos({"nombre": " Juan Pérez ", "tipo_documento": "cc", "numero_documento": "1.234.567",
                       "fecha_expedicion": "2001-03-15", "otro": "se descarta", "nit": ""})
    assert d == {"nombre": "Juan Pérez", "tipo_documento": "CC", "numero_documento": "1234567",
                 "fecha_expedicion": "15/03/2001"}


def test_limpiar_datos_invalidos_persona_lanza():
    with pytest.raises(DatoInvalido):
        limpiar_datos({"nombre": "X", "numero_documento": "1"})
    with pytest.raises(DatoInvalido):
        limpiar_datos({"nombre": "X", "tipo_documento": "ZZ"})


def test_limpiar_datos_representante_tolera_ocr():
    d = limpiar_datos({"nombre": "Ana", "cedula": "x", "fecha_expedicion": "99/99/9999", "cargo": "Gerente"},
                      representante=True)
    assert d["nombre"] == "Ana" and "numero_documento" not in d and "fecha_expedicion" not in d
    d = limpiar_datos({"nombre": "Ana", "cedula": "52.123.456"}, representante=True)
    assert d["numero_documento"] == "52123456" and d["tipo_documento"] == "CC"
