"""Lectura automática de facturas (bloque B4, guía Paso 4.1).

Entrada: los bytes de la factura y su tipo MIME. Salida: los campos que piden la revisión de
precios y la DIAN simulada, con un nivel de confianza por campo:

    {"fuente", "factura": {numero, cufe, fecha, hora, nit_emisor, razon_social_emisor,
     nit_adquiriente, subtotal, iva, inc, ica, total, ambiente,
     items[{descripcion, unidad, cantidad, precio_unitario}]},
     "confianza": {campo: 0..1}, "avisos": [...]}

- **XML UBL 2.1** (la factura electrónica de verdad, o el `AttachedDocument` que la envuelve):
  se lee sin IA, confianza 1.
- **PDF con texto** (la representación gráfica): reglas para CUFE, NIT, número, fecha y total;
  los ítems los propone la IA si hay una configurada.
- **Imagen o PDF escaneado**: solo con IA (visión).

La IA entra como una función `llm(prompt, media) -> str` (media = (mime, bytes) o None): así
este módulo no depende de ningún proveedor y las pruebas usan una falsa. Lo que propone la IA
se muestra para que una persona lo confirme; nunca se escribe en el libro sin esa revisión.
"""

from __future__ import annotations

import io
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

Llm = Callable[[str, "tuple[str, bytes] | None"], str]

XML_UBL = "XML_UBL"
PDF_TEXTO = "PDF_TEXTO"
IA = "IA"
MIME_XML = ("application/xml", "text/xml")
MAX_TEXTO_IA = 20_000

# Unidades UN/ECE (las que usa la factura electrónica) → palabras del módulo de precios.
UNIDADES = {
    "94": "UNIDAD", "EA": "UNIDAD", "NIU": "UNIDAD", "C62": "UNIDAD", "H87": "UNIDAD", "ZZ": "UNIDAD",
    "KT": "KIT", "SET": "SET", "BX": "CAJA", "KGM": "KILOGRAMO", "LBR": "LIBRA", "LTR": "LITRO",
    "GLL": "GALON", "MTR": "METRO", "MTK": "METRO_CUADRADO", "MTQ": "METRO_CUBICO", "PR": "PAR",
}


class FacturaIlegible(ValueError):
    """La factura no se pudo leer (formato, XML inseguro, sin texto ni IA…)."""


def _pesos(v) -> int | None:
    try:
        return int(Decimal(str(v)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _dec(v) -> str | None:
    try:
        return str(Decimal(str(v).strip()).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError, AttributeError):
        return None


def es_xml(datos: bytes, mime: str | None = None) -> bool:
    return mime in MIME_XML or datos.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] == b"<"


# ── XML UBL 2.1 ──────────────────────────────────────────────────────


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _hijo(nodo, *ruta):
    """Primer descendiente por nombres locales (sin depender de los prefijos de namespace)."""
    actual = [nodo]
    for nombre in ruta:
        actual = [h for n in actual for h in n if _local(h.tag) == nombre]
        if not actual:
            return None
    return actual[0]


def _texto(nodo, *ruta) -> str | None:
    n = _hijo(nodo, *ruta)
    return n.text.strip() if n is not None and n.text and n.text.strip() else None


def _parsear_xml(datos: bytes):
    # La librería estándar no resuelve entidades externas, pero sí expande entidades internas
    # ("billion laughs"): una factura no necesita DOCTYPE, así que se rechaza.
    if re.search(rb"<!(DOCTYPE|ENTITY)", datos[:4096], re.IGNORECASE):
        raise FacturaIlegible("El XML trae DOCTYPE o entidades: no se procesa")
    try:
        return ET.fromstring(datos)
    except ET.ParseError as e:
        raise FacturaIlegible(f"El XML no se pudo leer: {e}") from None


def _invoice(raiz):
    """La factura dentro del XML: Invoice directo o envuelta en un AttachedDocument."""
    if _local(raiz.tag) == "Invoice":
        return raiz
    if _local(raiz.tag) == "AttachedDocument":
        for n in raiz.iter():
            if _local(n.tag) == "Description" and n.text and "<Invoice" in n.text:
                return _invoice(_parsear_xml(n.text.strip().encode()))
    raise FacturaIlegible("El XML no es una factura electrónica (Invoice UBL 2.1)")


def _impuesto(inv, codigo: str) -> str:
    total = Decimal(0)
    for tt in (h for h in inv if _local(h.tag) == "TaxTotal"):
        for sub in (h for h in tt if _local(h.tag) == "TaxSubtotal"):
            if _texto(sub, "TaxCategory", "TaxScheme", "ID") == codigo:
                total += Decimal(_texto(sub, "TaxAmount") or 0)
    return str(total.quantize(Decimal("0.01")))


def leer_xml(datos: bytes) -> dict:
    inv = _invoice(_parsear_xml(datos))
    items = []
    for linea in (h for h in inv if _local(h.tag) == "InvoiceLine"):
        cant = _hijo(linea, "InvoicedQuantity")
        precio = Decimal(_texto(linea, "Price", "PriceAmount") or 0)
        base = Decimal(_texto(linea, "Price", "BaseQuantity") or 1) or Decimal(1)
        cantidad = Decimal(cant.text.strip()) if cant is not None and cant.text else Decimal(0)
        if not precio and cantidad:  # sin PriceAmount: valor de la línea entre la cantidad
            precio = Decimal(_texto(linea, "LineExtensionAmount") or 0) / cantidad
        items.append(
            {
                "descripcion": _texto(linea, "Item", "Description") or _texto(linea, "Item", "Name") or "",
                "unidad": UNIDADES.get((cant.get("unitCode") if cant is not None else "") or "", "UNIDAD"),
                "cantidad": float(cantidad),
                "precio_unitario": _pesos(precio / base),
            }
        )
    factura = {
        "numero": _texto(inv, "ID"),
        "cufe": (_texto(inv, "UUID") or "").lower() or None,
        "fecha": _texto(inv, "IssueDate"),
        "hora": _texto(inv, "IssueTime"),
        "nit_emisor": _texto(inv, "AccountingSupplierParty", "Party", "PartyTaxScheme", "CompanyID"),
        "razon_social_emisor": _texto(inv, "AccountingSupplierParty", "Party", "PartyTaxScheme", "RegistrationName"),
        "nit_adquiriente": _texto(inv, "AccountingCustomerParty", "Party", "PartyTaxScheme", "CompanyID"),
        "subtotal": _dec(_texto(inv, "LegalMonetaryTotal", "LineExtensionAmount")),
        "iva": _impuesto(inv, "01"),
        "inc": _impuesto(inv, "04"),
        "ica": _impuesto(inv, "03"),
        "total": _dec(_texto(inv, "LegalMonetaryTotal", "PayableAmount")),
        "ambiente": _texto(inv, "ProfileExecutionID"),
        "items": items,
    }
    return {"fuente": XML_UBL, "factura": factura, "confianza": {k: 1.0 for k in factura}, "avisos": []}


# ── PDF e imagen ─────────────────────────────────────────────────────


def texto_pdf(datos: bytes) -> str:
    try:
        import pdfplumber
    except ImportError:  # pragma: no cover - depende del entorno
        return ""
    try:
        with pdfplumber.open(io.BytesIO(datos)) as pdf:
            return "\n".join((p.extract_text() or "") for p in pdf.pages[:10])
    except Exception:  # PDF dañado o cifrado: se trata como sin texto
        return ""


def _numero_pesos(t: str) -> str | None:
    """'$ 1.234.567,89' o '1,234,567.89' → '1234567.89'."""
    t = re.sub(r"[^\d.,]", "", t)
    if not t:
        return None
    if re.search(r",\d{2}$", t):
        t = t.replace(".", "").replace(",", ".")
    elif re.search(r"\.\d{2}$", t) and t.count(".") == 1:
        t = t.replace(",", "")
    else:
        t = t.replace(".", "").replace(",", "")
    return _dec(t)


def campos_por_reglas(texto: str) -> dict:
    """Lo que se puede leer del texto de la representación gráfica sin IA."""
    f: dict = {}
    m = re.search(r"CUFE[^0-9a-fA-F]{0,20}((?:[0-9a-fA-F]\s*){96})", texto)
    if m:
        f["cufe"] = re.sub(r"\s", "", m.group(1)).lower()
    nits = re.findall(r"NIT\.?\s*(?:No\.?|N[°º])?\s*[:.]?\s*(\d{1,3}(?:[.\s]?\d{3}){2,4})(?:\s*-\s*\d)?", texto, re.IGNORECASE)
    nits = [re.sub(r"\D", "", n) for n in nits]
    if nits:
        f["nit_emisor"] = nits[0]
        otros = [n for n in nits if n != nits[0]]
        if otros:
            f["nit_adquiriente"] = otros[0]
    m = re.search(r"factura[^\n]{0,40}?(?:No\.?|N[°º]|n[uú]mero)\s*[:.]?\s*([A-Z]{0,6}\s?-?\s?\d{1,12})", texto, re.IGNORECASE)
    if m:
        f["numero"] = re.sub(r"\s", "", m.group(1))
    m = re.search(r"(\d{4}-\d{2}-\d{2})", texto) or re.search(r"\b(\d{2})/(\d{2})/(\d{4})\b", texto)
    if m:
        f["fecha"] = m.group(1) if m.lastindex == 1 else f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m = re.search(r"(?<![a-z\-])total\s*(?:a\s*pagar|factura)?\s*[:$]*\s*\$?\s*([\d.,]{4,})", texto, re.IGNORECASE)
    if m:
        f["total"] = _numero_pesos(m.group(1))
    m = re.search(r"sub\s*-?\s*total\s*[:$]*\s*\$?\s*([\d.,]{4,})", texto, re.IGNORECASE)
    if m:
        f["subtotal"] = _numero_pesos(m.group(1))
    return {k: v for k, v in f.items() if v}


PROMPT = """Eres un lector de facturas colombianas. Lee la factura y responde SOLO un objeto JSON:
{"numero": str|null, "cufe": str|null, "fecha": "AAAA-MM-DD"|null, "nit_emisor": str|null,
 "razon_social_emisor": str|null, "nit_adquiriente": str|null, "subtotal": número|null,
 "iva": número|null, "total": número|null,
 "items": [{"descripcion": str, "unidad": str, "cantidad": número, "precio_unitario": número}]}
Reglas: valores en pesos sin puntos de miles; NIT sin dígito de verificación; precio_unitario
antes de IVA; si un dato no aparece, null. No inventes ítems ni valores."""


def _json_de(texto: str) -> dict:
    m = re.search(r"\{.*\}", texto, re.DOTALL)
    try:
        d = json.loads(m.group(0) if m else texto)
    except (json.JSONDecodeError, TypeError):
        raise FacturaIlegible("La IA no devolvió un JSON legible") from None
    if not isinstance(d, dict):
        raise FacturaIlegible("La IA no devolvió un objeto JSON")
    return d


def _limpiar_ia(d: dict) -> dict:
    f = {k: (str(d[k]).strip() if d.get(k) not in (None, "") else None) for k in ("numero", "cufe", "fecha", "nit_emisor", "razon_social_emisor", "nit_adquiriente")}
    if f["cufe"]:
        f["cufe"] = re.sub(r"\s", "", f["cufe"]).lower()
    for k in ("nit_emisor", "nit_adquiriente"):
        if f[k]:
            f[k] = re.sub(r"\D", "", f[k].split("-")[0]) or None
    if f["fecha"] and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", f["fecha"]):
        f["fecha"] = None
    for k in ("subtotal", "iva", "total"):
        f[k] = _dec(d.get(k)) if d.get(k) not in (None, "") else None
    items = []
    for x in d.get("items") or []:
        if not isinstance(x, dict):
            continue
        try:
            cantidad = float(str(x.get("cantidad")).replace(",", "."))
        except (TypeError, ValueError):
            cantidad = None
        items.append(
            {
                "descripcion": re.sub(r"\s+", " ", str(x.get("descripcion") or "")).strip()[:300],
                "unidad": str(x.get("unidad") or "UNIDAD")[:30],
                "cantidad": cantidad,
                "precio_unitario": _pesos(x.get("precio_unitario")),
            }
        )
    f["items"] = items[:100]
    return {k: v for k, v in f.items() if v not in (None, "")}


def extraer_factura(datos: bytes, mime: str | None, *, llm: Llm | None = None) -> dict:
    """Lee una factura. Lanza FacturaIlegible si no hay forma de leerla."""
    if es_xml(datos, mime):
        return leer_xml(datos)
    avisos = ["Esto es la representación gráfica: la factura electrónica es el XML. Con el XML la DIAN simulada puede validar el CUFE."]
    if mime == "application/pdf":
        texto = texto_pdf(datos)
        reglas = campos_por_reglas(texto) if texto.strip() else {}
        if not llm:
            if not reglas:
                raise FacturaIlegible("El PDF no tiene texto y no hay IA configurada para leerlo: escriba los ítems")
            avisos.append("No hay IA configurada: se leyeron los datos generales; escriba los ítems")
            return {"fuente": PDF_TEXTO, "factura": {**reglas, "items": []}, "confianza": {k: 0.6 for k in reglas}, "avisos": avisos}
        media = None if texto.strip() else (mime, datos)
        prompt = PROMPT + ("\n\nTexto de la factura:\n" + texto[:MAX_TEXTO_IA] if texto.strip() else "")
    elif mime in ("image/jpeg", "image/png"):
        if not llm:
            raise FacturaIlegible("Para leer una foto de la factura hace falta la IA, que no está configurada: escriba los ítems")
        reglas, media, prompt = {}, (mime, datos), PROMPT
    else:
        raise FacturaIlegible("Solo se leen facturas en XML, PDF, JPG o PNG")
    ia = _limpiar_ia(_json_de(llm(prompt, media)))
    # Donde las reglas y la IA coinciden hay más confianza; donde difieren, mandan las reglas (texto literal).
    factura = {**ia, **reglas, "items": ia.get("items", [])}
    confianza = {k: (0.9 if k in reglas and ia.get(k) == reglas[k] else 0.6 if k in reglas else 0.5) for k in factura if k != "items"}
    confianza["items"] = 0.5
    avisos.append("Los ítems los propuso la IA: revise descripción, cantidad y precio antes de enviar")
    return {"fuente": IA if not reglas else f"{PDF_TEXTO}+{IA}", "factura": factura, "confianza": confianza, "avisos": avisos}
