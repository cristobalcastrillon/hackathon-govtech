"""Lectura automática de facturas y DIAN simulada (bloque B4)."""

import pytest

from backend.services import dian_mock as dm
from backend.services import doc_extractor as de

ITEMS = [
    {"descripcion": "Carpa 3x3 blanca con paredes", "unidad": "UNIDAD", "cantidad": 4, "precio_unitario": 3_200_000},
    {"descripcion": "Kit de aseo personal & familiar", "unidad": "KIT", "cantidad": 100, "precio_unitario": 30_000},
]


def _emitir(**k):
    datos = dict(numero="FE-0012", nit_emisor="900123456", razon_social_emisor="Carpas de Prueba SAS",
                 nit_adquiriente="890980040", nombre_adquiriente="Alcaldía de prueba", items=ITEMS) | k  # fmt: skip
    return dm.emitir_factura_simulada(**datos)


def test_lee_el_xml_ubl_sin_ia():
    xml, emitida = _emitir()
    r = de.extraer_factura(xml, "application/xml")
    f = r["factura"]
    assert r["fuente"] == de.XML_UBL and set(r["confianza"].values()) == {1.0}
    assert (f["numero"], f["cufe"], f["nit_emisor"], f["nit_adquiriente"]) == ("FE-0012", emitida["cufe"], "900123456", "890980040")
    assert (f["subtotal"], f["iva"], f["total"]) == ("15800000.00", "3002000.00", "18802000.00")
    assert f["items"][1] == {"descripcion": "Kit de aseo personal & familiar", "unidad": "KIT", "cantidad": 100.0, "precio_unitario": 30_000}


def test_lee_la_factura_dentro_del_attached_document():
    xml, emitida = _emitir()
    sobre = (
        '<?xml version="1.0" encoding="UTF-8"?><AttachedDocument xmlns="urn:oasis:names:specification:ubl:schema:xsd:AttachedDocument-2" '
        'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
        'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"><cac:Attachment><cac:ExternalReference>'
        "<cbc:Description><![CDATA[" + xml.decode().split("?>", 1)[1] + "]]></cbc:Description>"
        "</cac:ExternalReference></cac:Attachment></AttachedDocument>"
    )
    assert de.extraer_factura(sobre.encode(), "application/xml")["factura"]["cufe"] == emitida["cufe"]


def test_rechaza_xml_con_entidades_o_que_no_es_factura():
    with pytest.raises(de.FacturaIlegible, match="DOCTYPE"):
        de.extraer_factura(b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><Invoice/>', "application/xml")
    with pytest.raises(de.FacturaIlegible, match="no es una factura"):
        de.extraer_factura(b"<CreditNote/>", "application/xml")


def test_dian_simulada_valida_y_rechaza():
    xml, _ = _emitir()
    f = de.extraer_factura(xml, "application/xml")["factura"]
    ok = dm.validar(f, nit_emisor="900123456", nit_adquiriente="890980040")
    assert ok["estado"] == dm.VALIDADA and ok["simulado"] is True and ok["motivo"] is None
    # Cambiar cualquier dato que entra en el CUFE lo invalida
    for campo, valor in (("total", "18802001.00"), ("numero", "FE-0013"), ("fecha", "2026-01-01")):
        assert dm.validar({**f, campo: valor}, nit_emisor="900123456")["estado"] == dm.RECHAZADA
    assert "otro NIT" in dm.validar(f, nit_emisor="900123456", nit_adquiriente="800000001")["motivo"]
    assert dm.validar({**f, "cufe": "abc"}, nit_emisor="900123456")["verificaciones"][0]["ok"] is False
    # Sin el NIT de la entidad el comprador queda sin comparar, pero la factura se valida
    assert dm.validar(f, nit_emisor="900123456")["estado"] == dm.VALIDADA
    # Sin los campos del CUFE (PDF) no se puede validar
    assert dm.validar({"cufe": f["cufe"], "nit_emisor": "900123456"}, nit_emisor="900123456")["estado"] == dm.NO_VERIFICABLE


def test_numero_normalizado():
    assert dm.numero_normalizado("FE-0012") == dm.numero_normalizado("fe 12") == "FE12"


def _pdf(texto: str) -> bytes:
    pymupdf = pytest.importorskip("pymupdf")
    pytest.importorskip("pdfplumber")
    doc = pymupdf.open()
    doc.new_page().insert_text((40, 60), texto, fontsize=9)
    return doc.tobytes()


def test_pdf_con_texto_lee_el_encabezado_y_la_ia_los_items():
    _, f = _emitir()
    pdf = _pdf(
        f"FACTURA ELECTRÓNICA DE VENTA No. FE-0012\nCarpas de Prueba SAS NIT 900.123.456-7\nCliente NIT: 890.980.040-8\n"
        f"Fecha: 13/12/2026\nCUFE: {f['cufe'][:50]}\n{f['cufe'][50:]}\nSubtotal $ 15.800.000,00\nTotal a pagar $ 18.802.000,00"
    )
    r = de.extraer_factura(pdf, "application/pdf")
    assert r["fuente"] == de.PDF_TEXTO and r["factura"]["items"] == []
    g = r["factura"]
    assert (g["numero"], g["cufe"], g["nit_emisor"], g["nit_adquiriente"]) == ("FE-0012", f["cufe"], "900123456", "890980040")
    assert (g["fecha"], g["subtotal"], g["total"]) == ("2026-12-13", "15800000.00", "18802000.00")

    vistos = []

    def llm(prompt, media):
        vistos.append(media)
        return '```json\n{"numero": "FE-0012", "total": 18802000, "items": [{"descripcion": "Carpa 3x3", "unidad": "Unidad", "cantidad": "4", "precio_unitario": "3200000"}]}\n```'

    r = de.extraer_factura(pdf, "application/pdf", llm=llm)
    assert vistos == [None]  # con texto, a la IA va el texto y no el archivo
    assert r["fuente"] == "PDF_TEXTO+IA" and r["confianza"]["numero"] == 0.9 and r["confianza"]["items"] == 0.5
    assert r["factura"]["items"] == [{"descripcion": "Carpa 3x3", "unidad": "Unidad", "cantidad": 4.0, "precio_unitario": 3_200_000}]


def test_foto_solo_con_ia():
    foto = b"\xff\xd8\xff\xe0 foto"
    with pytest.raises(de.FacturaIlegible, match="IA"):
        de.extraer_factura(foto, "image/jpeg")
    r = de.extraer_factura(foto, "image/jpeg", llm=lambda p, m: '{"items": [], "nit_emisor": "900.123.456-7"}')
    assert r["fuente"] == de.IA and r["factura"]["nit_emisor"] == "900123456"
    with pytest.raises(de.FacturaIlegible, match="JSON"):
        de.extraer_factura(foto, "image/jpeg", llm=lambda p, m: "no sé")
