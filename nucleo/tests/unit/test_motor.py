"""Motor: estados, omisiones, caché, tiempos máximos, aislamiento y flujo de empresa."""
import os

import pytest

from cumplimiento import motor, resultado
from cumplimiento.fuentes import FUENTES
from cumplimiento.fuentes.base import Fuente

M = "tests.unit.fuentes_falsas:"


@pytest.fixture
def falsas(monkeypatch, datos_tmp, sin_claves):
    from tests.unit import fuentes_falsas
    fuentes_falsas.LLAMADAS.clear()
    nuevas = {
        "f_limpia": Fuente("f_limpia", "Limpia", "x", M + "limpia", empresa=True),
        "f_coinc": Fuente("f_coinc", "Sanciones", "x", M + "con_coincidencia", empresa=True),
        "f_homo": Fuente("f_homo", "Informativa", "x", M + "con_coincidencia", homonimo=True),
        "f_solo": Fuente("f_solo", "Solo nombre", "x", M + "solo_nombre"),
        "f_falla": Fuente("f_falla", "Caída", "x", M + "falla"),
        "f_lenta": Fuente("f_lenta", "Lenta", "x", M + "lenta", timeout=1),
        "f_invalida": Fuente("f_invalida", "Inválida", "x", M + "invalida"),
        "f_doc": Fuente("f_doc", "Por documento", "x", M + "limpia", requiere=("tipo_documento", "numero_documento"),
                        tipos_documento=frozenset({"CC"}), cache=False),
        "f_sub": Fuente("f_sub", "Subproceso", "x", M + "eco_subproceso", navegador=True, cache=False, timeout=60),
        "f_sub_lenta": Fuente("f_sub_lenta", "Subproceso lento", "x", M + "lenta", navegador=True, timeout=2),
    }
    for k, v in nuevas.items():
        monkeypatch.setitem(FUENTES, k, v)
    return fuentes_falsas


def test_estados(falsas):
    inf = motor.consultar({"nombre": "Juan Perez"}, fuentes=["f_limpia", "f_coinc", "f_homo", "f_solo",
                                                             "f_falla", "f_invalida"])
    est = {r["fuente"]: r["estado"] for r in inf["resultados"]}
    assert est == {"f_limpia": "limpio", "f_coinc": "coincidencia", "f_homo": "coincidencia_nombre",
                   "f_solo": "coincidencia_nombre", "f_falla": "no_consultada", "f_invalida": "no_consultada"}
    falla = next(r for r in inf["resultados"] if r["fuente"] == "f_falla")
    assert "portal caído" in falla["error"]
    assert [r["fuente"] for r in inf["resultados"]] == inf["fuentes"]  # mismo orden pedido
    assert inf["nivel_riesgo"] == "MEDIO"  # coincidencia en fuente sin nivel definido = medio
    assert inf["conteo"]["no_consultada"] == 2


def test_omitida_por_datos_o_tipo(falsas):
    inf = motor.consultar({"nombre": "Juan"}, fuentes=["f_doc"])
    assert inf["resultados"][0]["estado"] == "omitida"
    assert "número de documento" in inf["resultados"][0]["motivo"]
    inf = motor.consultar({"nombre": "Juan", "tipo_documento": "PA", "numero_documento": "AB1234"}, fuentes=["f_doc"])
    assert inf["resultados"][0]["estado"] == "omitida" and "PA" in inf["resultados"][0]["motivo"]
    inf = motor.consultar({"nombre": "Juan", "tipo_documento": "CC", "numero_documento": "1234567"}, fuentes=["f_doc"])
    assert inf["resultados"][0]["estado"] == "limpio"


def test_timeout_en_hilo(falsas):
    r = motor.consultar_fuente("f_lenta", {"nombre": "Juan"})
    assert r["estado"] == "no_consultada" and "a tiempo" in r["error"]


def test_cache(falsas):
    motor.consultar({"nombre": "Ana Ruiz"}, fuentes=["f_limpia"])
    inf = motor.consultar({"nombre": "Ana Ruiz"}, fuentes=["f_limpia"])
    assert inf["resultados"][0].get("en_cache") is True
    assert falsas.LLAMADAS.count(("limpia", "Ana Ruiz")) == 1
    inf = motor.consultar({"nombre": "Ana Ruiz"}, fuentes=["f_limpia"], usar_cache=False)
    assert not inf["resultados"][0].get("en_cache")
    assert motor.limpiar_cache() >= 1


def test_errores_no_se_cachean(falsas):
    motor.consultar({"nombre": "Ana"}, fuentes=["f_falla"])
    assert motor._cache_get("f_falla", {"nombre": "Ana"}) is None


def test_subproceso_aislado(falsas):
    r = motor.consultar_fuente("f_sub", {"nombre": "Juan", "numero_documento": "123"})
    assert r["estado"] == "limpio" and r["pid"] != os.getpid()
    assert r["datos"]["numero_documento"] == "123"


def test_subproceso_lento_se_mata(falsas):
    r = motor.consultar_fuente("f_sub_lenta", {"nombre": "Juan"})
    assert r["estado"] == "no_consultada" and "a tiempo" in r["error"]


def test_fuente_desconocida(falsas):
    with pytest.raises(KeyError):
        motor.consultar({"nombre": "Juan"}, fuentes=["no_existe"])


def test_sin_nombre_ni_documento(falsas):
    with pytest.raises(ValueError):
        motor.consultar({"tipo_documento": "CC"}, fuentes=["f_limpia"])


def test_progreso(falsas):
    eventos = []
    motor.consultar({"nombre": "Juan"}, fuentes=["f_limpia", "f_coinc"], on_progreso=eventos.append, hilos=1)
    assert [(e["fuente"], e["evento"]) for e in eventos] == [
        ("f_limpia", "inicio"), ("f_limpia", "fin"), ("f_coinc", "inicio"), ("f_coinc", "fin")]


def test_empresa(falsas):
    inf = motor.consultar_empresa(
        {"nombre": "ACME SAS", "nit": "900.123.456-7"},
        [{"nombre": "Ana Gómez", "cedula": "52.123.456", "cargo": "Gerente"},
         {"nombre": "  ", "cedula": "1"},                       # sin nombre: se ignora
         {"nombre": "Luis Paz", "cedula": "x"}],               # cédula inválida (OCR): se omite el dato
        fuentes=["f_limpia", "f_coinc", "f_solo", "f_doc"])
    assert inf["datos"]["nit"] == "900123456"
    # La empresa solo se consulta en fuentes marcadas empresa=True
    assert [r["fuente"] for r in inf["empresa_resultados"]] == ["f_limpia", "f_coinc"]
    assert all(r["es_empresa"] and r["sujeto"] == "ACME SAS" for r in inf["empresa_resultados"])
    assert [(x["nombre"], x["cedula"], x["cargo"]) for x in inf["representantes"]] == [
        ("Ana Gómez", "52123456", "Gerente"), ("Luis Paz", "", "Representante Legal")]
    luis = {r["fuente"]: r["estado"] for r in inf["representantes"][1]["resultados"]}
    assert luis["f_doc"] == "omitida"
    assert len(inf["resultados"]) == 2 + 4 + 4
    assert "Empresa: ACME SAS" in inf["resumen"]


def test_resumen_sin_alertas_y_con_aviso(falsas):
    inf = motor.consultar({"nombre": "Juan"}, fuentes=["f_limpia"])
    assert inf["resumen"].startswith("✅ Sin alertas")
    inf = motor.consultar({"nombre": "Juan"}, fuentes=["f_limpia", "f_falla"])
    assert "Consulta incompleta" in inf["resumen"] and "Sin alertas" not in inf["resumen"]
    assert inf["nivel_riesgo"] == "NO CONCLUYENTE"


def test_resumen_con_coincidencias_sin_ia(falsas):
    inf = motor.consultar({"nombre": "Juan"}, fuentes=["f_coinc"])
    assert "Coincidencias encontradas" in inf["resumen"] and "Sanciones" in inf["resumen"]


def test_resumen_con_ia(falsas, monkeypatch):
    from cumplimiento import llm

    class Resp:
        text = "RESUMEN EJECUTIVO: riesgo alto"
    monkeypatch.setattr(llm, "disponible", lambda: True)
    monkeypatch.setattr(llm.GenerativeModel, "generate_content", lambda self, p: Resp())
    inf = motor.consultar({"nombre": "Juan"}, fuentes=["f_coinc"])
    assert inf["resumen"] == "RESUMEN EJECUTIVO: riesgo alto"


@pytest.mark.parametrize("estados,esperado", [
    ([("ofac", "coincidencia"), ("onu", "coincidencia")], "MUY ALTO"),
    ([("ofac", "coincidencia")], "ALTO"),
    ([("policia", "coincidencia")], "MEDIO"),
    ([("icij", "coincidencia_nombre")], "BAJO"),
    ([("icij", "limpio"), ("policia", "no_consultada")], "NO CONCLUYENTE"),
])
def test_nivel_global(estados, esperado):
    rs = [{"fuente": f, "estado": e, "fuente_nombre": f, "encontrados": 1} for f, e in estados]
    assert resultado.nivel_global(rs) == esperado


def test_finalizar_oculta_trazas():
    r = resultado.finalizar("ofac", {"error": "Traceback (most recent call last): ..."})
    assert r["estado"] == "no_consultada" and "Traceback" not in r["error"]
    assert resultado.finalizar("ofac", {"error": ""})["estado"] == "no_consultada"
