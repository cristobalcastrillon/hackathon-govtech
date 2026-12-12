"""Regresiones del reporte de errores: BUG-01 (OFAC), BUG-05 (Interpol), BUG-15 (programas)."""
from pathlib import Path

import pytest

import buscadores as b
import buscar_interpol as ip


# ── BUG-01: motivo y fuerza de cada coincidencia ──────────────────────

def _lista_falsa(tmp_path, registros):
    """registros: [(nombre_principal, [alias...], texto_documentos)]"""
    f = tmp_path / "lista.csv"
    f.write_text("x")

    def construir(_archivos):
        regs = [{"nombre": n, "fuente": "PRUEBA"} for n, _, _ in registros]
        variantes = [[n] + a for n, a, _ in registros]
        docs = [d for _, _, d in registros]
        return regs, variantes, docs

    return [f], construir


def test_alias_mas_largo_es_posible_homonimo(tmp_path):
    archivos, construir = _lista_falsa(tmp_path, [
        ("SEVILLA ARTEAGA, Kenffersso Jhosue", ["MARTINEZ LOPEZ, Jose Daniel"], ""),
    ])
    r = b._buscar_lista("prueba-alias", archivos, construir, "Daniel Lopez")
    assert r["encontrados"] == 1
    assert r["solo_nombre"] is True
    reg = r["registros"][0]
    assert reg["match_on"] == "alias"
    assert reg["valor_coincidente"] == "MARTINEZ LOPEZ, Jose Daniel"
    assert reg["score"] == 0.5
    assert b._finalizar_resultado("ofac", r)["estado"] == "coincidencia_nombre"


def test_nombre_completo_es_coincidencia(tmp_path):
    archivos, construir = _lista_falsa(tmp_path, [("MADURO MOROS, Nicolas", [], "")])
    r = b._buscar_lista("prueba-completo", archivos, construir, "Nicolas Maduro Moros")
    assert "solo_nombre" not in r
    assert r["registros"][0]["match_on"] == "nombre"
    assert r["registros"][0]["score"] == 1.0
    assert b._finalizar_resultado("ofac", r)["estado"] == "coincidencia"


def test_documento_es_coincidencia_fuerte(tmp_path):
    archivos, construir = _lista_falsa(tmp_path, [
        ("PEREZ GOMEZ, Ana Maria Luisa", [], "Cedula No. 52123456 (Colombia)"),
    ])
    r = b._buscar_lista("prueba-doc", archivos, construir, "Ana Perez", "52123456")
    reg = r["registros"][0]
    assert reg["match_on"] == "documento" and reg["score"] == 1.0
    assert "solo_nombre" not in r


def test_ofac_real_daniel_lopez_no_es_coincidencia():
    """Con la lista OFAC descargada: "Daniel Lopez" ya no es coincidencia (sube a MUY ALTO)."""
    if not (b.OFAC_DIR / "SDN.CSV").exists():
        pytest.skip("OFAC no está descargada")
    r = b._finalizar_resultado("ofac", b.buscar_ofac("Daniel Lopez"))
    assert r["estado"] != "coincidencia"
    for reg in r["registros"]:
        assert {"match_on", "valor_coincidente", "score"} <= reg.keys()
    # Con un documento distinto al de la lista, el registro 56311 se descarta
    r = b.buscar_ofac("Daniel Lopez", "1000812324")
    assert all(reg.get("id_ofac") != "56311" for reg in r["registros"])


# ── BUG-15: programas de OFAC ─────────────────────────────────────────

@pytest.mark.parametrize("valor,esperado", [
    ("SDGT] [TCO", ["SDGT", "TCO"]),
    ("[SDGT] [TCO]", ["SDGT", "TCO"]),
    ("SDNTK", ["SDNTK"]),
    ("", []),
])
def test_programas_ofac(valor, esperado):
    assert b._programas_ofac(valor) == esperado


# ── BUG-05: Interpol ──────────────────────────────────────────────────

def test_interpol_nombre_mas_largo_es_parcial():
    buscadas = set(ip._palabras("Daniel Lopez"))
    roja = {"forename": "JORGE DANIEL", "name": "LOPEZ VILLALTA"}
    assert ip._coincidencia(roja, buscadas) == "parcial"
    casi = {"forename": "DANIEL", "name": "LOPEZ RUIZ"}
    assert ip._coincidencia(casi, buscadas) == "alta"
    exacta = {"forename": "DANIEL", "name": "LOPEZ"}
    assert ip._coincidencia(exacta, buscadas) == "exacta"


def test_interpol_amarilla_no_suma_y_roja_parcial_es_homonimo():
    registros = [
        {"nombre": "FERNANDO DANIEL ALVIRZU LOPEZ", "tipo_notificacion": "YELLOW",
         "coincidencia": "parcial"},
        {"nombre": "JORGE DANIEL LOPEZ VILLALTA", "tipo_notificacion": "RED",
         "coincidencia": "parcial"},
    ]
    r = b._finalizar_resultado("interpol", b._clasificar_interpol(registros))
    assert r["estado"] == "coincidencia_nombre"
    assert r["encontrados"] == 1
    assert r["registros"][0]["tipo_notificacion"] == "RED"
    assert len(r["informativos"]) == 1


def test_interpol_roja_fuerte_es_coincidencia():
    registros = [{"nombre": "DANIEL LOPEZ", "tipo_notificacion": "RED", "coincidencia": "exacta"}]
    assert b._finalizar_resultado("interpol", b._clasificar_interpol(registros))["estado"] == "coincidencia"


def test_interpol_solo_amarilla_queda_limpio():
    registros = [{"nombre": "X", "tipo_notificacion": "YELLOW", "coincidencia": "exacta"}]
    r = b._finalizar_resultado("interpol", b._clasificar_interpol(registros))
    assert r["estado"] == "limpio" and r["informativos"]


# ── Reporte del 12/12 (job 43dabc44): el vínculo debe quedar explicado ──
INTERPOL_PDF = [
    {"nombre": "FERNANDO DANIEL ALVIRZU LOPEZ", "notificacion": "Amarilla (persona desaparecida)",
     "tipo_notificacion": "YELLOW", "coincidencia": "parcial", "id_interpol": "2022/66818"},
    {"nombre": "JORGE DANIEL LOPEZ VILLALTA", "notificacion": "Roja (buscado internacional)",
     "tipo_notificacion": "RED", "coincidencia": "parcial", "id_interpol": "2018/38707"},
]


def test_interpol_del_reporte_explica_homonimo():
    import copy
    r = b._finalizar_resultado("interpol", b._clasificar_interpol(copy.deepcopy(INTERPOL_PDF), "Daniel Lopez"))
    assert r["estado"] == "coincidencia_nombre"
    roja = r["registros"][0]
    assert roja["nombre"] == "JORGE DANIEL LOPEZ VILLALTA"
    assert "comparte DANIEL, LOPEZ" in roja["coincide_por"]
    assert "JORGE, VILLALTA" in roja["coincide_por"] and "Posible homónimo" in roja["coincide_por"]
    assert roja["coincidencia"] == "parcial (posible homónimo)"
    assert "Sin coincidencia confirmada" in r["detalle"] and "Amarilla" in r["detalle"]


def test_explicacion_de_coincidencia_por_alias():
    t = b._explicar_coincidencia("Daniel Lopez", "MARTINEZ LOPEZ, Jose Daniel", "alias", False)
    assert t.startswith("Por alias «MARTINEZ LOPEZ, Jose Daniel»: comparte")
    assert "LOPEZ" in t and "DANIEL" in t and "MARTINEZ" in t and "JOSE" in t
    assert "Posible homónimo" in t
