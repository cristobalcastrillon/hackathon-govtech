"""Normalización de los datos de entrada de una consulta (documento, fecha, nombre)."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime

TIPOS_DOCUMENTO = {"CC", "CE", "TI", "PA", "PEP", "PPT", "NIT"}
_DOCS_ALFANUMERICOS = {"PA", "CE", "PPT", "PEP"}


class DatoInvalido(ValueError):
    """Un dato de la consulta no tiene un formato válido."""


def norm(texto) -> str:
    """minúsculas, sin tildes y sin espacios a los lados."""
    if not texto or not isinstance(texto, str):
        return ""
    t = unicodedata.normalize("NFD", texto)
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return t.lower().strip()


def solo_digitos(valor) -> str:
    return re.sub(r"\D", "", str(valor or ""))


def normalizar_documento(doc, tipo: str = "CC") -> str:
    """'CC No 21.069.549' -> '21069549'; 'NIT 900123456-7' -> '900123456'.
    Solo letras/dígitos: el número termina en nombres de archivo y URLs."""
    doc = str(doc or "").strip().upper()
    tipo = (tipo or "CC").upper()
    if not doc:
        return ""
    doc = re.sub(r"^\s*(C\.?C\.?|C\.?E\.?|T\.?I\.?|P\.?A\.?|PPT|PEP|NIT)\b[\s.:]*", "", doc)
    doc = re.sub(r"^\s*(NO\.?|N[º°O]\.?|NUM(ERO)?\.?)\s*", "", doc)
    if tipo == "NIT" and "-" in doc:
        doc = doc.split("-")[0]  # sin dígito de verificación
    doc = re.sub(r"[^0-9A-Z]", "", doc) if tipo in _DOCS_ALFANUMERICOS else re.sub(r"\D", "", doc)
    if not re.fullmatch(r"[0-9A-Z]{3,20}", doc):
        raise DatoInvalido("Número de documento inválido")
    return doc


def normalizar_fecha(fecha) -> str:
    """Acepta DD/MM/AAAA o AAAA-MM-DD; devuelve DD/MM/AAAA (lo que piden las fuentes)."""
    fecha = str(fecha or "").strip()
    if not fecha:
        return ""
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", fecha)
    if m:
        fecha = f"{m[3]}/{m[2]}/{m[1]}"
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", fecha)
    try:
        if not m:
            raise ValueError
        datetime(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        raise DatoInvalido("Fecha inválida, usa el formato DD/MM/AAAA")
    return f"{int(m[1]):02d}/{int(m[2]):02d}/{m[3]}"


_CAMPOS_PERSONA = ("nombre", "numero_documento", "tipo_documento", "fecha_expedicion", "nit", "origen")
_CAMPOS_REPRESENTANTE = ("nombre", "cedula", "numero_documento", "cargo", "fecha_expedicion", "tipo_documento")


def limpiar_datos(d: dict, representante: bool = False) -> dict:
    """Deja solo los campos que usan las búsquedas, normalizados.

    Con representante=True (datos que suelen venir de OCR), un documento o fecha
    inválidos se descartan en vez de fallar: las fuentes que los necesiten quedarán
    "omitidas". Para la contraparte principal se lanza DatoInvalido.
    """
    campos = _CAMPOS_REPRESENTANTE if representante else _CAMPOS_PERSONA
    out = {k: str(d[k]).strip()[:300] for k in campos if d.get(k) not in (None, "")}
    if representante and "cedula" in out and "numero_documento" not in out:
        out["numero_documento"] = out.pop("cedula")
    out.pop("cedula", None)
    tipo = out.get("tipo_documento", "CC").upper()
    if tipo not in TIPOS_DOCUMENTO:
        if not representante:
            raise DatoInvalido(f"Tipo de documento desconocido: {tipo}")
        tipo = "CC"
    out["tipo_documento"] = tipo
    try:
        if "numero_documento" in out:
            out["numero_documento"] = normalizar_documento(out["numero_documento"], tipo)
        if "nit" in out:
            out["nit"] = normalizar_documento(out["nit"], "NIT")
        if "fecha_expedicion" in out:
            out["fecha_expedicion"] = normalizar_fecha(out["fecha_expedicion"])
    except DatoInvalido:
        if not representante:
            raise
        out.pop("numero_documento", None)
        out.pop("fecha_expedicion", None)
    return out
