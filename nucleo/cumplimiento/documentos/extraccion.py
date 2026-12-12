"""
Extracción de datos de documentos con IA (OpenAI vía llm.GenerativeModel):

    extraer_documento(bytes, nombre_archivo, tipo_forzado=None)
        valida el archivo, detecta el tipo y llama al extractor adecuado:
        {"tipo": "cedula|camara_comercio|estados_financieros|otro", "datos": {...},
         "error": "..." (solo si no se pudo extraer)}
    extraer_archivo(ruta, tipo_forzado=None)       lo mismo leyendo un archivo
    detectar_tipo_documento(nombre_archivo, bytes) solo la detección
    extraer_cedula(bytes)                          cédula (imagen o PDF)
    extraer_camara_comercio(bytes)                 certificado de Cámara de Comercio (PDF)
                                                   con todos los representantes legales
    extraer_estados_financieros(bytes)             ver estados_financieros.extraer
    analizar_riesgo_crediticio(eeff, camara, resultados)  ver estados_financieros.analizar

Sin OPENAI_API_KEY todas las extracciones devuelven {"error": "... no configurada ..."}
sin llamar a la IA.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path

from .. import llm
from ..llm import GenerativeModel
from . import estados_financieros as ef

log = logging.getLogger(__name__)

TIPOS = ("cedula", "camara_comercio", "estados_financieros")
MAX_BYTES = 20 * 1024 * 1024
MIN_BYTES = 100
MAX_PAGINAS_CAMARA = 12

SIN_IA = "OPENAI_API_KEY no configurada: la extracción de documentos usa IA"

_MIME = {"pdf": "application/pdf", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
_EXTENSIONES = {".pdf": "pdf", ".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp"}

_CEDULA_VACIA = {"tipo_doc": "", "numero_doc": "", "fecha_expedicion": "", "nombres": "", "apellidos": ""}
_CAMARA_VACIA = {"razon_social": "", "nit": "", "representante_legal": "", "representantes_legales": [],
                 "objeto_social": "", "fecha_constitucion": "", "direccion": "", "ciudad": ""}

_PROMPT_CEDULA = """Analiza esta imagen de una cédula colombiana y extrae los datos.
Responde SOLO el JSON sin markdown, con estos campos exactos:
{
  "tipo_doc": "CC",
  "numero_doc": "solo dígitos, sin puntos ni espacios",
  "fecha_expedicion": "DD/MM/AAAA",
  "nombres": "NOMBRE(S) COMPLETO(S)",
  "apellidos": "APELLIDO(S) COMPLETO(S)",
  "fecha_nacimiento": "DD/MM/AAAA o vacío"
}
Si no puedes leer algún campo con certeza, déjalo vacío."""

_PROMPT_CAMARA_TEXTO = """Extrae los datos de esta cámara de comercio colombiana y responde SOLO JSON sin markdown:
{{
  "razon_social": "...",
  "nit": "...",
  "representante_legal": "nombre del representante legal principal",
  "representantes_legales": [
    {{"nombre": "Nombre Completo", "cedula": "número de cédula", "cargo": "Representante Legal Principal"}},
    {{"nombre": "Nombre Completo", "cedula": "número de cédula", "cargo": "Representante Legal Suplente"}}
  ],
  "objeto_social": "... (máx 200 caracteres)",
  "fecha_constitucion": "DD/MM/AAAA o vacío",
  "direccion": "...",
  "ciudad": "...",
  "estado": "activa/cancelada/otro",
  "tipo_empresa": "SAS/LTDA/SA/etc"
}}

IMPORTANTE: En "representantes_legales", incluye TODAS las personas listadas como representantes legales,
suplentes, miembros de junta directiva, revisores fiscales, etc. con su número de cédula (C.C.).
Busca patrones como "C.C. No. 12345678", "C.C. 12345678", "Cédula 12345678".
Si no encuentras representantes en el texto, deja "representantes_legales" como array vacío [].
Si no encuentras el número de cédula de alguno, deja "cedula" vacío.

Texto del documento:
{texto}"""

_PROMPT_CAMARA_VISION = """Analiza este PDF de cámara de comercio colombiana.
Extrae TODOS los datos y responde SOLO JSON sin markdown:
{
  "razon_social": "...",
  "nit": "...",
  "representante_legal": "nombre del representante legal principal",
  "representantes_legales": [
    {"nombre": "Nombre Completo", "cedula": "número de cédula sin puntos", "cargo": "Representante Legal Principal"}
  ],
  "objeto_social": "...",
  "fecha_constitucion": "DD/MM/AAAA o vacío",
  "direccion": "...",
  "ciudad": "...",
  "estado": "activa/cancelada/otro",
  "tipo_empresa": "SAS/LTDA/SA/etc"
}

IMPORTANTE: Busca la sección de REPRESENTANTES LEGALES. Extrae nombre completo, número de C.C. y cargo
de CADA representante legal, suplente, miembro de junta, etc.
Si no hay sección de representantes, deja "representantes_legales" como [].
"""

# Palabras que indican que el texto del PDF trae la sección de representantes
_CLAVES_REPRESENTANTES = ("representante", "c.c.", "c.c ", "cedula", "cédula", "identificación", "identificacion")


# ── Utilidades ─────────────────────────────────────────────────────
def formato_archivo(file_bytes: bytes) -> str:
    """Formato real según los primeros bytes: pdf | jpeg | png | webp | "" (desconocido)."""
    head = (file_bytes or b"")[:16]
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return ""


def _parse_json_response(text: str) -> dict:
    """Parsea la respuesta JSON del modelo, tolerando bloques markdown y texto alrededor."""
    text = (text or "").strip()
    if "```" in text:
        match = re.search(r"```(?:json)?\s*\n?(.*?)\n?\s*```", text, re.DOTALL)
        if match:
            text = match.group(1).strip()
    if not text.startswith("{") and not text.startswith("["):
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            text = match.group(0)
    return json.loads(text)


def _texto(v) -> str:
    return "" if v is None else str(v).strip()


def _b64(file_bytes: bytes) -> str:
    return base64.b64encode(file_bytes).decode()


# ── Cédula ─────────────────────────────────────────────────────────
def _normalizar_cedula(datos: dict) -> dict:
    out = {k: _texto(v) for k, v in datos.items() if not isinstance(v, (dict, list))}
    for k in _CEDULA_VACIA:
        out.setdefault(k, "")
    out["tipo_doc"] = out["tipo_doc"].upper() or "CC"
    out["numero_doc"] = re.sub(r"[^0-9A-Za-z]", "", out["numero_doc"])
    return out


def extraer_cedula(file_bytes: bytes) -> dict:
    """Datos de una cédula colombiana (foto o PDF) con IA de visión.
    {tipo_doc, numero_doc, fecha_expedicion, nombres, apellidos, fecha_nacimiento} o
    los mismos campos vacíos con "error". Se hace un segundo intento si el primero
    falla o no devuelve JSON."""
    if not llm.disponible():
        return {"error": SIN_IA, **_CEDULA_VACIA}
    mime = _MIME.get(formato_archivo(file_bytes), "image/jpeg")
    parte = {"mime_type": mime, "data": _b64(file_bytes)}
    error = None
    for intento in (1, 2):
        try:
            resp = GenerativeModel().generate_content([parte, _PROMPT_CEDULA])
            datos = _parse_json_response(resp.text)
            if isinstance(datos, dict):
                out = _normalizar_cedula(datos)
                log.info("Cédula leída: N° %s", out["numero_doc"] or "(sin número)")
                return out
            error = ValueError("la IA no devolvió un objeto JSON")
        except Exception as e:
            error = e
        log.warning("Cédula: intento %d fallido: %s", intento, error)
    return {"error": f"No se pudo leer la cédula: {error}", **_CEDULA_VACIA}


# ── Cámara de Comercio ─────────────────────────────────────────────
def _normalizar_representantes(result: dict) -> dict:
    """Asegura que representantes_legales sea una lista de {nombre, cedula, cargo}."""
    reps = result.get("representantes_legales")
    if not isinstance(reps, list):
        rep_str = _texto(result.get("representante_legal"))
        result["representantes_legales"] = (
            [{"nombre": rep_str, "cedula": "", "cargo": "Representante Legal"}] if rep_str else [])
    else:
        limpios = []
        for r in reps:
            if isinstance(r, dict) and _texto(r.get("nombre")):
                limpios.append({
                    "nombre": _texto(r.get("nombre")),
                    "cedula": _texto(r.get("cedula")).replace(".", "").replace(",", ""),
                    "cargo": _texto(r.get("cargo")) or "Representante Legal",
                })
        result["representantes_legales"] = limpios
    # representante_legal se conserva como texto (el principal)
    if not result.get("representante_legal") and result["representantes_legales"]:
        result["representante_legal"] = result["representantes_legales"][0]["nombre"]
    return result


def _texto_pdf(file_bytes: bytes, max_paginas: int = MAX_PAGINAS_CAMARA) -> str:
    import io

    import pdfplumber
    texto = ""
    with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
        log.info("Cámara de comercio: PDF de %d página(s)", len(pdf.pages))
        for page in pdf.pages[:max_paginas]:
            t = page.extract_text()
            if t:
                texto += t + "\n"
    return texto


def _extraer_cc_texto(texto: str) -> dict:
    """Cámara de comercio desde el texto del PDF."""
    resp = GenerativeModel().generate_content(_PROMPT_CAMARA_TEXTO.format(texto=texto[:15000]))
    return _normalizar_representantes(_parse_json_response(resp.text))


def _extraer_cc_vision(file_bytes: bytes) -> dict:
    """Cámara de comercio leyendo el documento completo con visión (PDF escaneado)."""
    try:
        mime = _MIME.get(formato_archivo(file_bytes), "application/pdf")
        resp = GenerativeModel().generate_content([{"mime_type": mime, "data": _b64(file_bytes)},
                                                   _PROMPT_CAMARA_VISION])
        return _parse_json_response(resp.text)
    except Exception as e:
        log.warning("Cámara de comercio: la lectura por visión falló: %s", e)
        return {"error": str(e)}


def extraer_camara_comercio(file_bytes: bytes) -> dict:
    """Datos de un certificado de Cámara de Comercio: razón social, NIT, representantes
    legales (nombre, cédula, cargo), objeto social, etc. Si el texto del PDF no trae la
    sección de representantes (o es escaneado), se lee el documento con visión y se
    completa con lo que haya en el texto."""
    if not llm.disponible():
        return {"error": SIN_IA, **_CAMARA_VACIA}
    try:
        texto = _texto_pdf(file_bytes) if formato_archivo(file_bytes) == "pdf" else ""
        log.info("Cámara de comercio: %d caracteres de texto", len(texto))
        tiene_representantes = any(kw in texto.lower() for kw in _CLAVES_REPRESENTANTES)

        if len(texto) < 50 or not tiene_representantes:
            log.info("Cámara de comercio: texto insuficiente, se lee con visión")
            result = _extraer_cc_vision(file_bytes)
            if not result.get("representantes_legales") and texto:
                for k, v in _extraer_cc_texto(texto).items():
                    if not result.get(k) and v:
                        result[k] = v
            result = _normalizar_representantes(result)
            if result.get("error") and (result.get("razon_social") or result["representantes_legales"]):
                result.pop("error")  # el texto suplió lo que la visión no pudo leer
            return result

        result = _extraer_cc_texto(texto)
        log.info("Cámara de comercio: razón social=%s, NIT=%s, %d representante(s)",
                 result.get("razon_social"), result.get("nit"), len(result["representantes_legales"]))
        return result
    except Exception as e:
        log.exception("Cámara de comercio: error en la extracción")
        return {"error": f"No se pudo leer la cámara de comercio: {e}", **_CAMARA_VACIA}


# ── Estados financieros ────────────────────────────────────────────
def extraer_estados_financieros(file_bytes: bytes, textos: list[str] | None = None) -> dict:
    """Balance y estado de resultados del PDF (ver estados_financieros.extraer)."""
    try:
        return ef.extraer(file_bytes, textos=textos)
    except Exception as e:
        log.exception("Estados financieros: error en la extracción")
        return {"error": f"No se pudieron leer los estados financieros: {e}", "periodos": [],
                "empresa": "", "nit": ""}


def analizar_riesgo_crediticio(estados_financieros: dict, datos_camara: dict | None = None,
                               resultados_listas: list | None = None) -> dict:
    """Dictamen de riesgo crediticio: indicadores con fórmulas y lectura de la IA
    (ver estados_financieros.analizar)."""
    try:
        return ef.analizar(estados_financieros or {}, datos_camara, resultados_listas)
    except Exception as e:
        log.exception("Análisis crediticio: error")
        return {"error": f"No se pudo generar el análisis crediticio: {e}"}


# ── Detección y punto de entrada ───────────────────────────────────
def _detectar(nombre_archivo: str, file_bytes: bytes) -> tuple[str, list[str] | None]:
    """(tipo, textos por página del PDF o None)."""
    formato = formato_archivo(file_bytes) or _EXTENSIONES.get(Path(nombre_archivo or "").suffix.lower(), "")
    if formato == "pdf":
        try:
            textos = ef.textos_paginas(file_bytes)
        except Exception:
            textos = []
        if ef.parece_estados_financieros(textos):
            return "estados_financieros", textos
        return "camara_comercio", textos
    if formato in ("jpeg", "png", "webp"):
        return "cedula", None
    return "otro", None


def detectar_tipo_documento(nombre_archivo: str, file_bytes: bytes) -> str:
    """cedula (imagen) | estados_financieros (PDF con balance o estado de resultados) |
    camara_comercio (cualquier otro PDF) | otro. Se guía por el contenido real del
    archivo y, si no se reconoce, por la extensión."""
    return _detectar(nombre_archivo, file_bytes)[0]


def validar_archivo(file_bytes: bytes, nombre_archivo: str = "") -> str:
    """Mensaje de error si el archivo no se puede procesar ("" si es válido)."""
    if not file_bytes or len(file_bytes) < MIN_BYTES:
        return "Archivo vacío o corrupto"
    if len(file_bytes) > MAX_BYTES:
        return f"Archivo demasiado grande (máx {MAX_BYTES // (1024 * 1024)} MB)"
    formato = formato_archivo(file_bytes)
    if not formato:
        return "Formato no admitido: se aceptan PDF, JPG, PNG o WEBP"
    ext = Path(nombre_archivo or "").suffix.lower()
    if ext and ext in _EXTENSIONES and _EXTENSIONES[ext] != formato:
        return f"El contenido del archivo no coincide con la extensión {ext}"
    return ""


def extraer_documento(file_bytes: bytes, nombre_archivo: str = "", tipo_forzado: str | None = None) -> dict:
    """Valida el archivo, detecta su tipo (o usa tipo_forzado: cedula |
    camara_comercio | estados_financieros) y extrae sus datos.
    -> {"tipo": str, "datos": dict} y "error" si no se pudo extraer."""
    error = validar_archivo(file_bytes, nombre_archivo)
    if error:
        return {"tipo": "otro", "datos": {}, "error": error}
    if tipo_forzado and tipo_forzado not in TIPOS:
        return {"tipo": "otro", "datos": {},
                "error": f"Tipo de documento desconocido: {tipo_forzado} (válidos: {', '.join(TIPOS)})"}

    textos = None
    if tipo_forzado:
        tipo = tipo_forzado
    else:
        tipo, textos = _detectar(nombre_archivo, file_bytes)
    log.info("Documento %r: tipo %s", nombre_archivo, tipo)

    if tipo == "cedula":
        datos = extraer_cedula(file_bytes)
    elif tipo == "estados_financieros":
        datos = extraer_estados_financieros(file_bytes, textos=textos)
    elif tipo == "camara_comercio":
        datos = extraer_camara_comercio(file_bytes)
    else:
        return {"tipo": "otro", "datos": {}, "error": "Tipo de documento no reconocido automáticamente"}

    out = {"tipo": tipo, "datos": datos}
    if datos.get("error"):
        out["error"] = datos["error"]
    return out


def extraer_archivo(ruta: str | Path, tipo_forzado: str | None = None) -> dict:
    """extraer_documento() leyendo el archivo del disco."""
    ruta = Path(ruta)
    return extraer_documento(ruta.read_bytes(), ruta.name, tipo_forzado)
