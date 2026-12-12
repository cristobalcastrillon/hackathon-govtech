"""Búsqueda en listas locales (OFAC, ONU, BID, UE, DIAN) con archivos de ejemplo."""
import pandas as pd
import pytest

from cumplimiento.fuentes import listas

ONU_XML = """<?xml version="1.0" encoding="UTF-8"?>
<CONSOLIDATED_LIST dateGenerated="2026-01-01">
 <INDIVIDUALS>
  <INDIVIDUAL><FIRST_NAME>FRANK</FIRST_NAME><SECOND_NAME>KAKOLELE</SECOND_NAME><THIRD_NAME>BWAMBALE</THIRD_NAME>
   <UN_LIST_TYPE>DRC</UN_LIST_TYPE><REFERENCE_NUMBER>CDi.005</REFERENCE_NUMBER><LISTED_ON>2005-11-01</LISTED_ON>
   <INDIVIDUAL_ALIAS><ALIAS_NAME>Frank Kakorere</ALIAS_NAME></INDIVIDUAL_ALIAS>
   <INDIVIDUAL_DOCUMENT><NUMBER>P-77.123.456</NUMBER></INDIVIDUAL_DOCUMENT>
  </INDIVIDUAL>
 </INDIVIDUALS>
 <ENTITIES><ENTITY><FIRST_NAME>ADF</FIRST_NAME><UN_LIST_TYPE>DRC</UN_LIST_TYPE>
   <ENTITY_ALIAS><ALIAS_NAME>Allied Democratic Forces</ALIAS_NAME></ENTITY_ALIAS></ENTITY></ENTITIES>
</CONSOLIDATED_LIST>"""


def _fila_sdn(ent, nombre, tipo, prog, remarks=""):
    return ",".join([str(ent), f'"{nombre}"', f'"{tipo}"', f'"{prog}"'] + ['"-0-"'] * 7 + [f'"{remarks}"'])


@pytest.fixture
def listas_ejemplo(datos_tmp):
    base = datos_tmp / "listas"
    (base / "ofac").mkdir(parents=True)
    (base / "ofac" / "SDN.CSV").write_text("\n".join([
        _fila_sdn(36, "MADURO MOROS, Nicolas", "individual", "VENEZUELA", "Cedula No. 5892464 (Venezuela)."),
        _fila_sdn(37, "CABELLO RONDON, Diosdado", "individual", "VENEZUELA"),
        _fila_sdn(38, "PEREZ GOMEZ, Juan", "individual", "SDNTK"),
    ]), encoding="latin-1")
    (base / "ofac" / "ALT.CSV").write_text('36,1,"aka","EL CONDUCTOR",""\n', encoding="latin-1")
    (base / "ofac" / "CONS_PRIM.CSV").write_text(_fila_sdn(900, "BANCO EJEMPLO SA", "-0-", "NS-ISA") + "\n",
                                                encoding="latin-1")
    (base / "onu").mkdir()
    (base / "onu" / "consolidated_onu.xml").write_text(ONU_XML, encoding="utf-8")
    (base / "bid").mkdir()
    pd.DataFrame([{"Title": "Juan Domingo Tablares Aliaga", "Entity": "Individual", "Country": "Peru",
                   "Nationality": "Peru", "From": "2020", "To": "2025", "Prohibited Practice": "Fraud",
                   "Other Name": "J. Tablares; Juan Tablares"}]).to_csv(
        base / "bid" / "sanctioned_firms_individuals_dataset.csv", index=False)
    (base / "fsf").mkdir()
    pd.DataFrame([
        {"Entity_logical_id": "1", "Subject_type": "person", "Naal_programme": "VEN",
         "Naal_wholename": "Diosdado CABELLO RONDÓN", "Naal_firstname": "Diosdado", "Naal_middlename": "",
         "Naal_lastname": "Cabello Rondón", "Iden_number": "V-8.370.825"},
        {"Entity_logical_id": "1", "Subject_type": "person", "Naal_programme": "VEN",
         "Naal_wholename": "Диосдадо Кабельо", "Naal_firstname": "", "Naal_middlename": "",
         "Naal_lastname": "", "Iden_number": ""},
    ]).to_csv(base / "fsf" / "20260101-FULL-1_0.csv", sep=";", index=False)
    (base / "dian").mkdir()
    pd.DataFrame([{"DIRECCION SECCIONAL": "Bogotá", "NIT": "901354864",
                   "NOMBRE O RAZON SOCIAL": "RUBIDOC SAS ZOMAC", "ESTADO": "VIGENTE"}]).to_excel(
        base / "dian" / "DIAN_Proveedores_Ficticios_2026-11-20.xlsx", index=False)
    return base


def test_ofac_nombre_en_otro_orden(listas_ejemplo):
    r = listas.consultar_ofac({"nombre": "Nicolás Maduro Moros"})
    assert r["encontrados"] == 1 and r["registros"][0]["nombre"] == "MADURO MOROS, Nicolas"
    assert r["registros"][0]["fuente"] == "OFAC SDN"


def test_ofac_alias(listas_ejemplo):
    assert listas.consultar_ofac({"nombre": "El Conductor"})["encontrados"] == 1


def test_ofac_consolidada(listas_ejemplo):
    r = listas.consultar_ofac({"nombre": "Banco Ejemplo"})
    assert r["encontrados"] == 1 and r["registros"][0]["fuente"] == "OFAC Consolidada"


def test_ofac_por_documento(listas_ejemplo):
    r = listas.consultar_ofac({"nombre": "Otra Persona Distinta", "numero_documento": "5892464"})
    assert r["encontrados"] == 1 and r["registros"][0]["coincide_por"] == "número de documento"


def test_ofac_registro_con_menos_nombres(listas_ejemplo):
    r = listas.consultar_ofac({"nombre": "Juan Carlos Perez Gomez"})
    assert r["encontrados"] == 1 and "verificar" in r["registros"][0]["coincide_por"]


def test_ofac_sin_coincidencia(listas_ejemplo):
    r = listas.consultar_ofac({"nombre": "Persona Totalmente Inventada"})
    assert r == {"encontrados": 0, "registros": []}


def test_nombre_vacio_es_error(listas_ejemplo):
    assert "error" in listas.consultar_ofac({"nombre": "de la"})


def test_onu(listas_ejemplo):
    assert listas.consultar_onu({"nombre": "Bwambale Frank Kakolele"})["encontrados"] == 1
    assert listas.consultar_onu({"nombre": "Frank Kakorere"})["encontrados"] == 1         # alias
    assert listas.consultar_onu({"nombre": "Allied Democratic Forces"})["encontrados"] == 1
    r = listas.consultar_onu({"nombre": "Nadie", "numero_documento": "77123456"})
    assert r["encontrados"] == 1                                                         # documento
    assert listas.consultar_onu({"nombre": "Nadie Inventado"})["encontrados"] == 0


def test_bid(listas_ejemplo):
    assert listas.consultar_bid({"nombre": "Tablares Aliaga Juan Domingo"})["encontrados"] == 1
    assert listas.consultar_bid({"nombre": "Juan Tablares"})["encontrados"] == 1


def test_fsf_agrupa_por_entidad_y_muestra_latino(listas_ejemplo):
    r = listas.consultar_fsf({"nombre": "Diosdado Cabello Rondon"})
    assert r["encontrados"] == 1 and r["registros"][0]["nombre"] == "Diosdado CABELLO RONDÓN"


def test_dian_por_nombre_y_nit(listas_ejemplo):
    assert listas.consultar_dian({"nombre": "Rubidoc SAS"})["encontrados"] == 1
    r = listas.consultar_dian({"nombre": "Otra Empresa", "nit": "901354864"})
    assert r["encontrados"] == 1 and r["registros"][0]["coincide_por"] == "número de documento"


def test_europol_omitida():
    assert listas.consultar_europol({"nombre": "x"})["omitida"] is True


@pytest.mark.parametrize("fn", [listas.consultar_ofac, listas.consultar_onu, listas.consultar_bid,
                                listas.consultar_fsf, listas.consultar_dian])
def test_lista_no_descargada_es_error(datos_tmp, fn):
    r = fn({"nombre": "Juan Perez"})
    assert "error" in r and "descargada" in r["error"]


def test_indice_se_reconstruye_si_cambia_archivo(listas_ejemplo):
    import os
    import time
    assert listas.consultar_ofac({"nombre": "Nueva Persona Sancionada"})["encontrados"] == 0
    sdn = listas_ejemplo / "ofac" / "SDN.CSV"
    sdn.write_text(sdn.read_text(encoding="latin-1") + "\n" + _fila_sdn(99, "SANCIONADA, Nueva Persona",
                                                                         "individual", "X"), encoding="latin-1")
    os.utime(sdn, (time.time() + 5, time.time() + 5))
    assert listas.consultar_ofac({"nombre": "Nueva Persona Sancionada"})["encontrados"] == 1
