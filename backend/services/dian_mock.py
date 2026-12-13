"""DIAN simulada: validación de la factura electrónica por su CUFE (bloque B4).

**Todo lo que sale de aquí es simulado** (`"simulado": true`). La DIAN real no ofrece a este
proyecto un servicio de consulta, y el CUFE real se calcula con la *clave técnica* de la
resolución de numeración del emisor, que solo conocen el emisor y la DIAN. Por eso:

- El CUFE se calcula con la fórmula del anexo técnico de factura electrónica de venta:
  SHA-384 de NumFac + FecFac + HorFac + ValFac + 01 + ValImp1 + 04 + ValImp2 + 03 + ValImp3
  + ValTot + NitOFE + NumAdq + ClTec + TipoAmbiente.
- La clave técnica es **simulada**: se deriva del NIT del emisor. Una factura real, expedida con
  su clave técnica real, no coincide aquí; solo las facturas de prueba que genera este módulo
  (`emitir_factura_simulada`) pasan la verificación.

Reglas (guía, Paso 4.3): estructura del CUFE, coincidencia de NIT emisor y adquiriente, total
y estado `VALIDADA_DIAN`. Funciones puras, sin red ni base de datos.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

SIMULADO = True
VALIDADA = "VALIDADA_DIAN"
RECHAZADA = "RECHAZADA_DIAN"
NO_VERIFICABLE = "NO_VERIFICABLE"
AMBIENTE_PRODUCCION = "1"

_CUFE = re.compile(r"[0-9a-f]{96}")
# Campos que entran en el CUFE. Sin todos ellos (p. ej. una factura leída de un PDF) no se recalcula.
CAMPOS_CUFE = ("numero", "fecha", "hora", "subtotal", "iva", "inc", "ica", "total", "nit_emisor", "nit_adquiriente", "ambiente")


def solo_digitos(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


def numero_normalizado(v) -> str:
    """Número de factura comparable: sin espacios, guiones ni ceros a la izquierda del consecutivo."""
    t = re.sub(r"[\s\-_./]", "", str(v or "").upper())
    m = re.fullmatch(r"([A-Z]*)0*(\d+)", t)
    return f"{m.group(1)}{m.group(2)}" if m else t


def monto(v) -> str:
    """Valor con dos decimales y punto, como lo pide el cálculo del CUFE."""
    return str(Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def clave_tecnica_simulada(nit_emisor: str) -> str:
    """Clave técnica **simulada** del emisor (la real la asigna la DIAN con la resolución de numeración)."""
    return hashlib.sha256(f"DIAN-SIMULADA|{solo_digitos(nit_emisor)}".encode()).hexdigest()


def calcular_cufe(f: dict, clave_tecnica: str) -> str:
    cadena = "".join(
        (
            str(f["numero"]),
            str(f["fecha"]),
            str(f["hora"]),
            monto(f["subtotal"]),
            "01",
            monto(f.get("iva")),
            "04",
            monto(f.get("inc")),
            "03",
            monto(f.get("ica")),
            monto(f["total"]),
            solo_digitos(f["nit_emisor"]),
            solo_digitos(f["nit_adquiriente"]),
            clave_tecnica,
            str(f.get("ambiente") or AMBIENTE_PRODUCCION),
        )
    )
    return hashlib.sha384(cadena.encode()).hexdigest()


def validar(f: dict, *, nit_emisor: str | None = None, nit_adquiriente: str | None = None) -> dict:
    """Valida una factura ya leída contra la DIAN simulada.

    `nit_emisor` y `nit_adquiriente` son los esperados (empresa y entidad del contrato).
    Devuelve `{estado, simulado, verificaciones[{regla, ok, detalle}], motivo}`; `ok` es None
    cuando la regla no se pudo comprobar.
    """
    v: list[dict] = []

    def regla(nombre: str, ok: bool | None, detalle: str) -> None:
        v.append({"regla": nombre, "ok": ok, "detalle": detalle})

    cufe = str(f.get("cufe") or "").strip().lower()
    if not cufe:
        regla("CUFE", None, "La factura no trae CUFE: sin él no hay factura electrónica que validar")
    elif not _CUFE.fullmatch(cufe):
        regla("CUFE", False, "El CUFE no tiene la forma de la DIAN (96 caracteres hexadecimales, SHA-384)")
    elif all(f.get(k) not in (None, "") for k in CAMPOS_CUFE):
        calculado = calcular_cufe(f, clave_tecnica_simulada(f["nit_emisor"]))
        regla(
            "CUFE",
            calculado == cufe,
            "El CUFE corresponde a número, fecha, valores y NIT de la factura"
            if calculado == cufe
            else "El CUFE no corresponde a los datos de la factura: se alteró o no la expidió ese emisor",
        )
    else:
        regla("CUFE", None, "CUFE leído, pero sin el XML no se puede recalcular: cargue la factura electrónica (XML)")

    esperado, leido = solo_digitos(nit_emisor), solo_digitos(f.get("nit_emisor"))
    if esperado and leido:
        regla("Emisor", esperado == leido, "La expide la empresa del contrato" if esperado == leido else "La expide otro NIT, no la empresa del contrato")
    else:
        regla("Emisor", None, "No se pudo leer el NIT del emisor")

    esperado, leido = solo_digitos(nit_adquiriente), solo_digitos(f.get("nit_adquiriente"))
    if esperado and leido:
        regla(
            "Adquiriente",
            esperado == leido,
            "Va a nombre de la entidad del contrato" if esperado == leido else "Va a nombre de otro NIT, no de la entidad del contrato",
        )
    else:
        regla("Adquiriente", None, "No se pudo comparar el NIT del comprador con el de la entidad")

    if all(f.get(k) not in (None, "") for k in ("subtotal", "iva", "total")):
        impuestos = sum(Decimal(str(f.get(k) or 0)) for k in ("iva", "inc", "ica"))
        cuadra = abs(Decimal(str(f["subtotal"])) + impuestos - Decimal(str(f["total"]))) <= 1
        regla("Total", cuadra, "Subtotal más impuestos da el total" if cuadra else "Subtotal más impuestos no da el total de la factura")
    else:
        regla("Total", None, "No se pudieron leer subtotal, impuestos y total")

    if any(x["ok"] is False for x in v):
        estado = RECHAZADA
    elif all(x["ok"] is True for x in v if x["regla"] in ("CUFE", "Emisor", "Total")):
        # El adquiriente puede quedar sin comparar (proyecto sin NIT de la entidad): el CUFE ya sella el de la factura.
        estado = VALIDADA
    else:
        estado = NO_VERIFICABLE
    malas = [x["detalle"] for x in v if x["ok"] is False] or [x["detalle"] for x in v if x["ok"] is None]
    return {"estado": estado, "simulado": SIMULADO, "verificaciones": v, "motivo": malas[0] if malas else None}


# ── Facturas de prueba (para la demo) ────────────────────────────────

UNIDAD_UBL = {"UNIDAD": "94", "KIT": "KT", "CAJA": "BX", "KILOGRAMO": "KGM", "LITRO": "LTR", "GALON": "GLL", "METRO": "MTR"}


def emitir_factura_simulada(
    *,
    numero: str,
    nit_emisor: str,
    razon_social_emisor: str,
    nit_adquiriente: str,
    nombre_adquiriente: str,
    items: list[dict],
    iva_pct: int = 19,
    momento: datetime | None = None,
) -> tuple[bytes, dict]:
    """XML UBL 2.1 de una factura electrónica **de prueba**, con CUFE de la DIAN simulada.

    `items`: `[{descripcion, unidad, cantidad, precio_unitario}]` en pesos enteros.
    Devuelve (xml, factura) con los mismos campos que lee `doc_extractor`.
    """
    momento = momento or datetime.now()
    fecha, hora = momento.date().isoformat(), momento.strftime("%H:%M:%S") + "-05:00"
    lineas, subtotal = [], Decimal(0)
    for n, x in enumerate(items, 1):
        cantidad = Decimal(str(x["cantidad"]))
        valor = (cantidad * Decimal(int(x["precio_unitario"]))).quantize(Decimal("0.01"))
        subtotal += valor
        codigo = UNIDAD_UBL.get(str(x.get("unidad") or "UNIDAD").upper(), "94")
        lineas.append(
            f"""  <cac:InvoiceLine>
    <cbc:ID>{n}</cbc:ID>
    <cbc:InvoicedQuantity unitCode="{codigo}">{cantidad}</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="COP">{valor}</cbc:LineExtensionAmount>
    <cac:Item><cbc:Description>{escape(str(x["descripcion"]))}</cbc:Description></cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="COP">{monto(x["precio_unitario"])}</cbc:PriceAmount><cbc:BaseQuantity unitCode="{codigo}">1</cbc:BaseQuantity></cac:Price>
  </cac:InvoiceLine>"""
        )
    iva = (subtotal * iva_pct / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    total = subtotal + iva
    f = {
        "numero": numero,
        "fecha": fecha,
        "hora": hora,
        "subtotal": monto(subtotal),
        "iva": monto(iva),
        "inc": "0.00",
        "ica": "0.00",
        "total": monto(total),
        "nit_emisor": solo_digitos(nit_emisor),
        "nit_adquiriente": solo_digitos(nit_adquiriente),
        "ambiente": AMBIENTE_PRODUCCION,
    }
    f["cufe"] = calcular_cufe(f, clave_tecnica_simulada(nit_emisor))

    def parte(rol: str, nit: str, nombre: str) -> str:
        return f"""  <cac:{rol}>
    <cbc:AdditionalAccountID>1</cbc:AdditionalAccountID>
    <cac:Party><cac:PartyTaxScheme>
      <cbc:RegistrationName>{escape(nombre)}</cbc:RegistrationName>
      <cbc:CompanyID schemeAgencyID="195" schemeName="31">{solo_digitos(nit)}</cbc:CompanyID>
      <cac:TaxScheme><cbc:ID>01</cbc:ID><cbc:Name>IVA</cbc:Name></cac:TaxScheme>
    </cac:PartyTaxScheme></cac:Party>
  </cac:{rol}>"""

    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!-- FACTURA DE PRUEBA · DIAN SIMULADA · sin validez fiscal -->
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
  xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
  xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:UBLVersionID>UBL 2.1</cbc:UBLVersionID>
  <cbc:CustomizationID>10</cbc:CustomizationID>
  <cbc:ProfileExecutionID>{AMBIENTE_PRODUCCION}</cbc:ProfileExecutionID>
  <cbc:ID>{escape(numero)}</cbc:ID>
  <cbc:UUID schemeID="{AMBIENTE_PRODUCCION}" schemeName="CUFE-SHA384">{f["cufe"]}</cbc:UUID>
  <cbc:IssueDate>{fecha}</cbc:IssueDate>
  <cbc:IssueTime>{hora}</cbc:IssueTime>
  <cbc:InvoiceTypeCode>01</cbc:InvoiceTypeCode>
  <cbc:Note>Factura de prueba generada por la DIAN simulada de la plataforma: sin validez fiscal</cbc:Note>
  <cbc:DocumentCurrencyCode>COP</cbc:DocumentCurrencyCode>
  <cbc:LineCountNumeric>{len(items)}</cbc:LineCountNumeric>
{parte("AccountingSupplierParty", nit_emisor, razon_social_emisor)}
{parte("AccountingCustomerParty", nit_adquiriente, nombre_adquiriente)}
  <cac:TaxTotal>
    <cbc:TaxAmount currencyID="COP">{iva}</cbc:TaxAmount>
    <cac:TaxSubtotal>
      <cbc:TaxableAmount currencyID="COP">{monto(subtotal)}</cbc:TaxableAmount>
      <cbc:TaxAmount currencyID="COP">{iva}</cbc:TaxAmount>
      <cac:TaxCategory><cbc:Percent>{iva_pct}.00</cbc:Percent><cac:TaxScheme><cbc:ID>01</cbc:ID><cbc:Name>IVA</cbc:Name></cac:TaxScheme></cac:TaxCategory>
    </cac:TaxSubtotal>
  </cac:TaxTotal>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="COP">{monto(subtotal)}</cbc:LineExtensionAmount>
    <cbc:TaxExclusiveAmount currencyID="COP">{monto(subtotal)}</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="COP">{monto(total)}</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="COP">{monto(total)}</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
{chr(10).join(lineas)}
</Invoice>
"""
    return xml.encode(), f

