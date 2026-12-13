"""NIT: dígito de verificación de la DIAN y separación del DV en las formas que trae el OCR."""
import pytest

from nit import calcular_dv, separar_nit


@pytest.mark.parametrize("nit,dv", [("901928149", "0"), ("860037950", "2"), ("900123456", "8"), ("800197268", "4")])
def test_calcular_dv(nit, dv):
    assert calcular_dv(nit) == dv


@pytest.mark.parametrize("valor,esperado", [
    ("901928149 0", ("901928149", "0")),
    ("901.928.149-0", ("901928149", "0")),
    ("901928149 - 0", ("901928149", "0")),
    ("9019281490", ("901928149", "0")),          # DV pegado y correcto
    ("NIT: 901.928.149", ("901928149", "")),
    ("901928149", ("901928149", "")),
    ("9019281491", ("9019281491", "")),          # el último dígito no es el DV: no se toca
])
def test_separar_nit(valor, esperado):
    assert separar_nit(valor) == esperado


def test_separar_nit_con_referencia():
    assert separar_nit("9019281490", "901928149") == ("901928149", "0")
    assert separar_nit("901928149", "901928149") == ("901928149", "")
