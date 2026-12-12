"""Pruebas del motor difuso y del reparto con techo (funciones puras)."""

import itertools
import json
from pathlib import Path

import pytest

from backend.services import budget_engine as be

RAIZ = Path(__file__).resolve().parents[2]
DIAGNOSTICO = RAIZ / "data" / "diagnostico_actual_sismo_2026.json"
M = 1_000_000


def _rubros_diagnostico():
    datos = json.loads(DIAGNOSTICO.read_text(encoding="utf-8"))
    rubros = []
    for r in datos["rubros_diagnostico"]:
        v = r["variables_fuzzy_actuales"]
        rubros.append(
            (
                be.RubroEntrada(
                    rubro_id=r["rubro_id"],
                    necesidad=r["necesidad_pae_cop_m"] * M,
                    obligado=r["obligado_actual_cop_m"] * M,
                    dirigido=700_000 * M if r["rubro_id"] == "VIVIENDA_ALBERGUE" else 0,
                    urgencia=v["urgencia_humanitaria_0_100"],
                    severidad=v["severidad_dano_0_100"],
                    vulnerabilidad=v["vulnerabilidad_territorial_0_100"],
                ),
                r["banda_prioridad_actual"],
            )
        )
    return rubros


TOTAL_GENERAL = 15_600_000 * M  # 16,3 billones menos 0,7 dirigidos a vivienda


def test_conjuntos_suman_uno_y_cruzan_donde_dice_el_diagnostico():
    for x in [0, 0.05, 0.25, 0.4, 0.5, 0.7, 0.9, 1]:
        assert sum(be.conjuntos(x, be.CORTES_BRECHA).values()) == pytest.approx(1)
    baja_media = be.conjuntos(0.25, be.CORTES_BRECHA)
    assert baja_media["baja"] == pytest.approx(baja_media["media"]) == pytest.approx(0.5)
    media_alta = be.conjuntos(0.70, be.CORTES_BRECHA)
    assert media_alta["media"] == pytest.approx(media_alta["alta"]) == pytest.approx(0.5)


def test_reproduce_las_bandas_del_diagnostico():
    for rubro, banda_dato in _rubros_diagnostico():
        p = be.prioridad_rubro(rubro, be.Parametros())
        assert p["banda"] == banda_dato, (rubro.rubro_id, p["puntaje"])
        assert p["reglas"], "toda prioridad trae sus reglas para explicarla"


def test_la_prioridad_baja_a_medida_que_se_cubre_la_necesidad():
    puntajes = [be.evaluar_prioridad(1 - c / 100, 98, 85, 86)["puntaje"] for c in range(0, 101, 5)]
    assert all(a >= b for a, b in itertools.pairwise(puntajes))
    assert puntajes[0] >= 80 and puntajes[-1] == 0


def test_hamilton_cuadra_al_peso_y_es_determinista():
    partes = be.repartir_hamilton(100, {"a": 1, "b": 1, "c": 1})
    assert sum(partes.values()) == 100
    assert partes == be.repartir_hamilton(100, {"c": 1, "b": 1, "a": 1})
    assert sorted(partes.values()) == [33, 33, 34]
    assert be.repartir_hamilton(10, {"a": 0, "b": 0}) == {"a": 0, "b": 0}


def test_llenado_con_techo_no_pasa_techos_y_redistribuye():
    agregado, sobrante = be.llenar_con_techo(100, {"a": 10, "b": 500}, {"a": 10, "b": 1})
    assert agregado == {"a": 10, "b": 90} and sobrante == 0
    agregado, sobrante = be.llenar_con_techo(1000, {"a": 10, "b": 20}, {"a": 1, "b": 1})
    assert agregado == {"a": 10, "b": 20} and sobrante == 970


def test_propuesta_con_datos_reales_cuadra_al_peso():
    rubros = [r for r, _ in _rubros_diagnostico()]
    prop = be.proponer_cupos(rubros, TOTAL_GENERAL, be.Parametros())
    assert sum(r["tope"] for r in prop["rubros"]) + prop["reserva"] == 16_300_000 * M
    por = {r["rubro_id"]: r for r in prop["rubros"]}
    # Con la necesidad real, Vivienda gana peso y Reactivación (P3, 92 % cubierta por la política) lo pierde
    assert por["VIVIENDA_ALBERGUE"]["pct_total"] > 35
    assert por["REACTIVACION_PRODUCTIVA"]["pct_total"] < 23
    entradas = {r.rubro_id: r for r in rubros}
    for r in prop["rubros"]:
        e = entradas[r["rubro_id"]]
        assert r["tope"] <= max(r["necesidad_fase"], e.obligado, e.dirigido), "ningún tope pasa la necesidad"


def test_rubro_cubierto_recibe_cero_de_la_plata_libre():
    rubros = [r for r, _ in _rubros_diagnostico()]
    salud = next(r for r in rubros if r.rubro_id == "SALUD")
    salud.obligado = salud.necesidad
    prop = be.proponer_cupos(rubros, TOTAL_GENERAL, be.Parametros())
    p = next(r for r in prop["rubros"] if r["rubro_id"] == "SALUD")
    assert p["agregado"] == 0 and p["pct_plata_libre"] == 0 and p["estado"] == be.COMPLETED
    assert p["prioridad"]["puntaje"] == 0


def test_al_cubrirse_baja_su_parte_de_la_plata_libre():
    rubros = [r for r, _ in _rubros_diagnostico()]
    antes = {r["rubro_id"]: r for r in be.proponer_cupos(rubros, TOTAL_GENERAL, be.Parametros())["rubros"]}
    for r in rubros:
        if r.rubro_id in ("SALUD", "AGUA_SANEAMIENTO"):
            r.obligado = r.necesidad * 80 // 100
    despues = {r["rubro_id"]: r for r in be.proponer_cupos(rubros, TOTAL_GENERAL, be.Parametros())["rubros"]}
    for k in ("SALUD", "AGUA_SANEAMIENTO"):
        assert despues[k]["pct_plata_libre"] < antes[k]["pct_plata_libre"] / 3
        assert despues[k]["pct_total"] > antes[k]["pct_total"]  # el % del total sube: ya ejecutó
    assert despues["VIVIENDA_ALBERGUE"]["pct_plata_libre"] > antes["VIVIENDA_ALBERGUE"]["pct_plata_libre"]


def test_piso_garantiza_minimo_y_exponente_favorece_prioridad():
    rubros = [r for r, _ in _rubros_diagnostico()]
    con_piso = be.proponer_cupos(rubros, TOTAL_GENERAL, be.Parametros(pisos_pct={"SALUD": 12}))
    salud = next(r for r in con_piso["rubros"] if r["rubro_id"] == "SALUD")
    assert salud["pct_total"] >= 12 and salud["piso"] > 0
    k1 = be.proponer_cupos(rubros, TOTAL_GENERAL, be.Parametros(exponente=1))
    k3 = be.proponer_cupos(rubros, TOTAL_GENERAL, be.Parametros(exponente=3))
    reac = lambda p: next(r for r in p["rubros"] if r["rubro_id"] == "REACTIVACION_PRODUCTIVA")
    assert reac(k3)["tope"] < reac(k1)["tope"]


def test_fase_limita_el_techo_y_lo_que_sobra_queda_en_reserva():
    rubros = [
        be.RubroEntrada("A", necesidad=1_000, obligado=0, urgencia=95, severidad=95, vulnerabilidad=95),
        be.RubroEntrada("B", necesidad=1_000, obligado=0, urgencia=95, severidad=95, vulnerabilidad=95),
    ]
    prop = be.proponer_cupos(rubros, 3_000, be.Parametros(fase_pct={"A": 50}))
    por = {r["rubro_id"]: r for r in prop["rubros"]}
    assert por["A"]["tope"] == 500 and por["B"]["tope"] == 1_000 and prop["reserva"] == 1_500


def test_si_la_plata_general_no_alcanza_queda_en_deficit_y_cuadra():
    rubros = [
        be.RubroEntrada("A", necesidad=1_000, obligado=600, urgencia=95),
        be.RubroEntrada("B", necesidad=1_000, obligado=200, urgencia=50),
    ]
    prop = be.proponer_cupos(rubros, 400, be.Parametros())
    assert prop["deficit_global"] == 400 and prop["bolsa_libre"] == 0
    assert sum(r["tope"] for r in prop["rubros"]) == 400
    assert all(r["estado"] == be.FROZEN_DEFICIT for r in prop["rubros"])


def test_dirigido_se_respeta_en_su_rubro():
    rubros = [
        be.RubroEntrada("A", necesidad=1_000, obligado=0, dirigido=300, urgencia=50),
        be.RubroEntrada("B", necesidad=1_000, obligado=0, urgencia=95),
    ]
    prop = be.proponer_cupos(rubros, 500, be.Parametros())
    por = {r["rubro_id"]: r for r in prop["rubros"]}
    assert por["A"]["tope"] >= 300 and prop["total"] == 800
    assert sum(r["tope"] for r in prop["rubros"]) + prop["reserva"] == 800


def test_parametros_invalidos():
    with pytest.raises(ValueError):
        be.Parametros(exponente=9).validar(["A"])
    with pytest.raises(ValueError):
        be.Parametros(pisos_pct={"X": 10}).validar(["A"])
    with pytest.raises(ValueError):
        be.porcentajes_a_pesos({"A": 60, "B": 50})
    assert be.porcentajes_a_pesos({"A": 60, "B": 30})[be.RESERVA] == 100_000


def test_porcentajes_redondeados_de_pantalla_se_aceptan():
    pesos = be.porcentajes_a_pesos({"A": 33.3334, "B": 33.3334, "C": 33.3334})
    assert sum(pesos.values()) == be.ESCALA_PESO and pesos[be.RESERVA] == 0
