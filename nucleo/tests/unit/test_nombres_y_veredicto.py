from cumplimiento import nombres as mn
from cumplimiento import veredicto as vd
from cumplimiento.fuentes.base import resultado_bot


def test_coincide_sin_orden_ni_tildes():
    assert mn.coincide("Hernández Gómez Juan", "JUAN CARLOS HERNANDEZ GOMEZ")
    assert mn.coincide("JUAN PEREZ", "PEREZ, Juan")
    assert not mn.coincide("ANA", "MARIANA LOPEZ")          # token completo
    assert not mn.coincide("", "LO QUE SEA")                # nunca coincide con todo
    assert mn.coincide("Constructora ABC SAS", "CONSTRUCTORA ABC")  # forma societaria ignorada


def test_detalle_tipos():
    assert mn.detalle("juan perez", "PEREZ JUAN")["tipo"] == "exacta"
    assert mn.detalle("juan perez", "JUAN ANDRES PEREZ")["tipo"] == "contenida"
    d = mn.detalle("juan perez gomez", "JUAN PEREZ")
    assert d["tipo"] == "parcial" and not d["coincide"]


def test_indice_tokens():
    idx = mn.IndiceTokens()
    idx.agregar(1, ["MADURO MOROS, Nicolas"])
    idx.agregar(2, ["NICOLAS PEREZ"])
    idx.construir()
    assert idx.buscar("Nicolás Maduro Moros") == {1}
    assert idx.buscar("nicolas") == {1, 2}
    assert idx.buscar("de la") == set()


def test_veredicto_leer_y_asegurar():
    assert vd.leer("VEREDICTO: LIMPIO\nok") == vd.LIMPIO
    assert vd.leer("**VEREDICTO:** hallazgo") == vd.HALLAZGO
    assert vd.leer("todo bien") is None
    assert vd.leer(vd.asegurar("texto sin veredicto")) == vd.INDETERMINADO


def test_documento_presente():
    assert vd.documento_presente("C.C. 1.234.567 sin antecedentes", "1234567")
    assert not vd.documento_presente("C.C. 11234567", "1234567")


def test_sin_citas():
    t = 'Si dice "NO TIENE ASUNTOS PENDIENTES" es limpio. Resultado: TIENE ASUNTOS PENDIENTES'
    assert "NO TIENE" not in vd.normalizar(vd.sin_citas(t))


def test_resultado_bot():
    r = resultado_bot("X", "VEREDICTO: LIMPIO\nSin antecedentes", "/tmp/a.png")
    assert r["encontrados"] == 0 and "error" not in r and r["evidencia"] == "/tmp/a.png"
    r = resultado_bot("X", "VEREDICTO: HALLAZGO\nTiene sanción")
    assert r["encontrados"] == 1 and r["detalle"] == "Tiene sanción"
    r = resultado_bot("la Policía", "VEREDICTO: INDETERMINADO\ncaptcha")
    assert "error" in r and "la Policía" in r["error"]
    assert "error" in resultado_bot("X", "")
    assert "error" in resultado_bot("X", "parece limpio")  # sin veredicto nunca es limpio
