"""Pruebas del precio de referencia y la alerta de sobrecosto (bloque B4). Sin red."""

import math

import pytest

from backend.services import price_benchmark as pb

IPC = {"2023": 100.0, "2024": 110.0, "2025": 121.0}


def _ref(items, anio_hoy=2025):
    return pb.Referencia({"ipc": IPC, "items": items, "sha256": "x" * 64, "generado": "2026-12-13"}, anio_hoy)


def _item(desc, precio, anio=2025, unidad="UNIDAD", orden="1"):
    return {
        "descripcion": desc,
        "unidad": unidad,
        "cantidad": 1,
        "precio_unitario": precio,
        "fecha": f"{anio}-06-01",
        "anio": anio,
        "departamento": "Antioquia",
        "orden": orden,
    }


CARPAS = [_item("CARPA DESARMABLE 3X3 BLANCA CON PAREDES", p, orden=str(i)) for i, p in enumerate(
    [2_900_000, 3_000_000, 3_100_000, 3_000_000, 2_950_000, 3_050_000, 3_200_000, 2_800_000]
)]  # fmt: skip


def test_lee_items_de_una_orden_tvec():
    fila = {
        "a_o": "2024",
        "fecha": "2024-04-22T00:00:00.000",
        "identificador_de_la_orden": "123",
        "departamento": "Bolívar",
        "items_solicitud_inicial": (
            "2;0 Unidad GSF01- CARPA DESARMABLE DE 3X3 COMPLETA; PAREDE... de PROVEER SAS para 4.411.764;00 COP; "
            "1;0 Peso (COP) Gravámen adicional (gran almacen) de PROVEER SAS para 354.167;00 COP"
        ),
        "items": "GSF01- CARPA DESARMABLE DE 3X3 COMPLETA; PAREDES; ESTRUCTURA Y CARPA SIN LOGOS; Gravámen adicional",
    }
    items = pb.items_tvec(fila)
    assert len(items) == 1  # el gravamen no es un bien
    x = items[0]
    assert x["cantidad"] == 2 and x["precio_unitario"] == 2_205_882
    assert x["descripcion"].startswith("CARPA DESARMABLE DE 3X3 COMPLETA; PAREDES; ESTRUCTURA")
    assert x["anio"] == 2024 and x["orden"] == "123" and x["unidad"] == "UNIDAD"


def test_tokens_con_medidas():
    assert pb.tokens("Carpa Pirámide/kiosco de 4×4.") == ["carpa", "piramide", "kiosco", "4x4"]
    assert "1x1.9" in pb.tokens("BASE CAMA 1;00X1;90")
    assert "1000l" in pb.tokens("Tanque 1000 litros")
    assert "3x2" in pb.tokens("CARPA 3X2 MTS")


def test_producto_y_medidas():
    assert pb.producto(pb.tokens("dts03--312Hamaca")) == "hamaca"
    assert pb.producto(pb.tokens("Kit de aseo")) == "kit"
    assert pb.producto(pb.tokens("TEJAS DE ZINC")) == pb.producto(pb.tokens("teja zinc"))
    assert not pb.medidas_compatibles(pb.medidas(["3x3"]), pb.medidas(["3x2"]))
    assert pb.medidas_compatibles(pb.medidas(["1.9x0.9"]), pb.medidas(["190x90"]))  # metros y centímetros
    assert pb.medidas_compatibles(pb.medidas(["1000l"]), pb.medidas(["carpa"]))  # sin medida no excluye


def test_valor_presente_y_proyeccion():
    assert pb.a_valor_presente(100, 2023, 2025, IPC) == pytest.approx(121)
    indice, estimado = pb.ipc_de(IPC, 2026)
    assert estimado and indice == pytest.approx(133.1)


def test_precio_normal_pasa():
    r = pb.evaluar_item(_ref(CARPAS), {"descripcion": "Carpa 3x3 blanca", "unidad": "Unidad", "cantidad": 10, "precio_unitario": 3_100_000})
    assert r["veredicto"] == pb.PASS and r["sobrecosto_estimado"] == 0  # sobre la mediana, pero normal
    assert r["referencia"]["n"] == len(CARPAS)
    assert r["referencia"]["cl"] == 3_000_000


def test_sobrecosto_se_bloquea_y_estima_el_exceso():
    r = pb.evaluar_item(_ref(CARPAS), {"descripcion": "Carpa 3x3 blanca", "unidad": "Unidad", "cantidad": 10, "precio_unitario": 9_000_000})
    assert r["veredicto"] == pb.HARD and r["puntaje"] >= 70
    assert r["sobrecosto_estimado"] == 60_000_000
    assert r["exceso_sobre_limite"] > 0


def test_zona_de_alerta_pide_aval():
    # σ queda en el piso (0,15): UWL = CL·e^0,3 y UCL = CL·e^0,45
    precio = round(3_000_000 * math.exp(0.38))
    r = pb.evaluar_item(_ref(CARPAS), {"descripcion": "Carpa 3x3 blanca", "unidad": "Unidad", "cantidad": 1, "precio_unitario": precio})
    assert r["veredicto"] == pb.SOFT and 40 <= r["puntaje"] < 70


def test_otra_medida_u_otro_producto_no_comparan():
    otros = [_item("CARPA 3X2 BLANCA", 20_000_000, orden=f"a{i}") for i in range(6)]
    otros += [_item("ASPIRADORA CON CARPA 3X3", 30_000_000, orden=f"b{i}") for i in range(6)]
    r = pb.evaluar_item(_ref(CARPAS + otros), {"descripcion": "Carpa 3x3", "unidad": "Unidad", "cantidad": 1, "precio_unitario": 3_000_000})
    assert r["referencia"]["n"] == len(CARPAS)


def test_precios_viejos_se_llevan_a_valor_presente():
    viejas = [{**c, "anio": 2023, "fecha": "2023-06-01", "precio_unitario": round(c["precio_unitario"] / 1.21)} for c in CARPAS]
    r = pb.evaluar_item(_ref(viejas), {"descripcion": "Carpa 3x3", "unidad": "Unidad", "cantidad": 1, "precio_unitario": 3_000_000})
    assert r["veredicto"] == pb.PASS
    assert abs(r["referencia"]["cl"] - 3_000_000) < 5_000


def test_pocos_comparables_quedan_sin_referencia():
    r = pb.evaluar_item(_ref(CARPAS[:3]), {"descripcion": "Carpa 3x3", "unidad": "Unidad", "cantidad": 1, "precio_unitario": 99_000_000})
    assert r["veredicto"] == pb.SIN_REFERENCIA and r["puntaje"] is None


def test_otra_unidad_no_compara():
    r = pb.evaluar_item(_ref(CARPAS), {"descripcion": "Carpa 3x3", "unidad": "kg", "cantidad": 1, "precio_unitario": 3_000_000})
    assert r["veredicto"] == pb.SIN_REFERENCIA


def test_factura_manda_el_peor_item():
    ref = _ref(CARPAS)
    f = pb.evaluar_factura(
        ref,
        [
            {"descripcion": "Carpa 3x3", "unidad": "Unidad", "cantidad": 2, "precio_unitario": 3_000_000},
            {"descripcion": "Carpa 3x3", "unidad": "Unidad", "cantidad": 1, "precio_unitario": 12_000_000},
            {"descripcion": "Linterna recargable", "unidad": "Unidad", "cantidad": 5, "precio_unitario": 80_000},
        ],
        con_puntos=False,
    )
    assert f["semaforo"] == pb.HARD
    assert f["sin_referencia"] == 1
    assert f["valor_total"] == 6_000_000 + 12_000_000 + 400_000
    assert all("puntos" not in x for x in f["items"])
    assert f["fuente"]["referencia_sha256"] == "x" * 64


def test_factura_sin_referencias():
    f = pb.evaluar_factura(_ref(CARPAS), [{"descripcion": "Linterna", "unidad": "Unidad", "cantidad": 1, "precio_unitario": 1}])
    assert f["semaforo"] == pb.SIN_REFERENCIA and f["puntaje"] is None


@pytest.mark.parametrize(
    "items",
    [[], "x", [{"descripcion": "ab", "cantidad": 1, "precio_unitario": 1}], [{"descripcion": "Carpa", "cantidad": 0, "precio_unitario": 1}],
     [{"descripcion": "Carpa", "cantidad": 1, "precio_unitario": "mucho"}], [{"descripcion": "Carpa", "cantidad": 1, "precio_unitario": -5}]],
)  # fmt: skip
def test_items_invalidos(items):
    with pytest.raises(ValueError):
        pb.validar_items(items)


def test_con_la_referencia_real_versionada():
    """La base real (data/demo) bloquea una carpa 3x3 a $9 millones y deja pasar una a $2,5 millones."""
    if not pb.RUTA_REFERENCIA.exists():
        pytest.skip("Falta data/demo/precios_referencia_tvec.json")
    ref = pb.Referencia.desde_archivo(anio_hoy=2026)
    item = {"descripcion": "Carpa 3x3 blanca con paredes y estructura", "unidad": "Unidad", "cantidad": 10}
    assert pb.evaluar_item(ref, {**item, "precio_unitario": 9_000_000})["veredicto"] == pb.HARD
    assert pb.evaluar_item(ref, {**item, "precio_unitario": 2_500_000})["veredicto"] == pb.PASS
