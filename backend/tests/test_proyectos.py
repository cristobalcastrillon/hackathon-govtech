"""Pruebas de las reglas que clasifican procesos de SECOP II por rubro."""

from backend.services import proyectos as pr

AFECTADOS = {"Chocó", "Valle del Cauca", "Risaralda", "Caldas", "Quindío"}


def test_normalizar_quita_tildes_y_signos():
    assert pr.normalizar("Reparación de vías, Quindío!") == "REPARACION DE VIAS QUINDIO"
    assert pr.normalizar(None) == ""


def test_relacion_con_el_sismo():
    assert pr.relacion_sismo("Atención del sismo del 10 de agosto", "Antioquia", AFECTADOS) == pr.DIRECTA
    assert pr.relacion_sismo("Obras por el evento sísmico", "Caldas", AFECTADOS) == pr.DIRECTA
    # "sismorresistente" no es el sismo
    assert pr.relacion_sismo("Diseño sismorresistente de aulas", "Caldas", AFECTADOS) is None
    # calamidad pública solo cuenta en los departamentos afectados
    assert pr.relacion_sismo("Calamidad pública: suministro de agua", "Chocó", AFECTADOS) == pr.PROBABLE
    assert pr.relacion_sismo("Calamidad pública: suministro de agua", "Nariño", AFECTADOS) is None


def test_contratos_de_personas_naturales_se_excluyen():
    assert pr.es_contrato_personal("Prestar servicios profesionales como ingeniero", "Prestación de servicios")
    assert pr.es_contrato_personal("Apoyo a la gestión en la atención del sismo", "Otro")
    assert not pr.es_contrato_personal("Suministro de carrotanques de agua potable", "Suministro")


def test_limpiar_descripcion_oculta_numeros_largos():
    texto = "Inmueble con matrícula 370-69123\n  ubicado en la carrera 7 No. 9-61"
    limpio = pr.limpiar_descripcion(texto)
    assert "69123" not in limpio and "[número omitido]" in limpio
    assert "carrera 7 No. 9-61" in limpio
    assert len(pr.limpiar_descripcion("x" * 900)) == 500


def test_municipios_mencionados():
    candidatos = pr.municipios_mencionados("Obras en el municipio de San José del Palmar, Chocó")
    assert candidatos[0] == "SAN JOSE DEL PALMAR"
    assert candidatos[-1] == "SAN"
    assert pr.municipios_mencionados("Suministro de agua") == []


def test_clasificar_por_palabras_y_unspsc():
    v = pr.clasificar("Mejoramiento de vivienda de familias damnificadas por el sismo", None)
    assert v["rubro_id"] == "VIVIENDA_ALBERGUE" and v["confianza"] == "ALTA"
    assert v["version_reglas"] == pr.VERSION_REGLAS
    s = pr.clasificar("Suministro de medicamentos e insumos", "V1.51101500")
    assert s["rubro_id"] == "SALUD" and s["puntajes"]["SALUD"] == 4
    assert pr.clasificar("Reparación de aulas de la sede educativa", None)["rubro_id"] == "EDUCACION"


def test_empate_o_poca_evidencia_queda_sin_rubro():
    empate = pr.clasificar("Reparación de vivienda y acueducto", None)
    assert empate["rubro_id"] is None and set(empate["puntajes"]) == {"VIVIENDA_ALBERGUE", "AGUA_SANEAMIENTO"}
    assert pr.clasificar("Arreglo de cubiertas y goteras", None)["rubro_id"] is None
