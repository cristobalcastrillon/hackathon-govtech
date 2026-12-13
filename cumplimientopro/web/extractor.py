"""
Extrae datos de documentos (cédulas e imágenes, cámaras de comercio PDF)
usando un LLM con vision (GPT-5-nano por defecto via llm_client) y pdfplumber.
"""
import base64
import json
import re
import sys
import os
import traceback
from pathlib import Path

# LLM unificado — wrapper drop-in compatible con genai.GenerativeModel.
# Internamente usa OpenAI GPT-5-nano (configurable via LLM_MODEL env var).
from llm_client import GenerativeModel

_modelo = GenerativeModel()  # Default: gpt-5-nano

def _log(msg):
    """Log interno para depuración."""
    print(f"[Extractor] {msg}", flush=True)


def _parse_json_response(text: str) -> dict:
    """Parsea una respuesta JSON de Gemini, manejando markdown y formatos variados."""
    text = text.strip()
    # Remover bloques de código markdown
    if "```" in text:
        # Buscar contenido entre ``` ... ```
        match = re.search(r'```(?:json)?\s*\n?(.*?)\n?\s*```', text, re.DOTALL)
        if match:
            text = match.group(1).strip()
    # Intentar encontrar JSON entre llaves si no empieza con {
    if not text.startswith("{") and not text.startswith("["):
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            text = match.group(0)
    return json.loads(text)

SRC_DIR = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(SRC_DIR))


def extraer_cedula(file_bytes: bytes) -> dict:
    """
    Extrae datos de una cédula colombiana usando Gemini Vision.
    Retorna dict con: tipo_doc, numero_doc, fecha_expedicion, nombres, apellidos, error
    """
    try:
        # Reusar función existente en inhabilidades_policia_bot si está disponible
        import tempfile, os
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name
        try:
            import inhabilidades_policia_bot as ipb
            result = ipb.extraer_datos_cedula(tmp_path)
            if result:
                return result
        except Exception:
            pass
        finally:
            try:
                os.unlink(tmp_path)
            except Exception:
                pass

        # Fallback: llamada directa a Gemini Vision
        img_b64 = base64.b64encode(file_bytes).decode()
        prompt = """Analiza esta imagen de cédula colombiana y extrae los datos en JSON.
Responde SOLO el JSON sin markdown, con estos campos exactos:
{
  "tipo_doc": "CC",
  "numero_doc": "...",
  "fecha_expedicion": "DD/MM/AAAA",
  "nombres": "...",
  "apellidos": "...",
  "fecha_nacimiento": "DD/MM/AAAA o vacío"
}
Si no puedes leer algún campo, déjalo vacío."""

        response = _modelo.generate_content([
            {"mime_type": "image/jpeg", "data": img_b64},
            prompt
        ])
        return _parse_json_response(response.text)

    except Exception as e:
        _log(f"ERROR en extraer_cedula: {e}")
        return {"error": str(e), "tipo_doc": "", "numero_doc": "",
                "fecha_expedicion": "", "nombres": "", "apellidos": ""}


# ── RUT (formulario 001 de la DIAN) ──────────────────────────────────
# Es un formulario fijo con casillas numeradas: se lee del texto sin IA, así funciona
# aunque el proveedor de IA falle. Solo aplica a PDFs con texto (los que genera MUISCA).

def es_rut(texto: str) -> bool:
    t = (texto or "").lower()
    return ("identificación tributaria" in t or "identificacion tributaria" in t) and (
        "35. razón social" in t or "35. razon social" in t or "24. tipo de contribuyente" in t)


def _linea_despues(lineas: list, patron: str) -> str:
    """La línea que sigue a la que contiene el encabezado de casilla `patron`."""
    for i, l in enumerate(lineas):
        if re.search(patron, l, re.I) and i + 1 < len(lineas):
            return lineas[i + 1].strip()
    return ""


def _es_encabezado(linea: str) -> bool:
    """Línea de encabezados de casillas ("36. Nombre comercial 37. Sigla"): la casilla
    anterior venía vacía."""
    return bool(re.match(r"^\s*\d{1,3}\.\s", linea)) or linea.isupper() and len(linea.split()) <= 3


def extraer_rut_texto(texto: str) -> dict:
    lineas = [l for l in (texto or "").splitlines() if l.strip()]
    res = {"tipo_documento_fuente": "RUT"}

    # 5. NIT y 6. DV: dígitos separados por espacios ("8 6 0 0 3 7 9 5 0 2 Operativa…")
    fila = _linea_despues(lineas, r"5\.\s*N[úu]mero de Identificaci[óo]n Tributaria")
    m = re.match(r"^((?:\d\s*){6,16})", fila)
    if m:
        digitos = re.sub(r"\D", "", m.group(1))
        res["nit"], res["nit_dv"] = digitos[:-1], digitos[-1]

    tipo = _linea_despues(lineas, r"24\.\s*Tipo de contribuyente")
    juridica = "jur" in tipo.lower()
    res["tipo_contribuyente"] = re.sub(r"\s+\d+\s*$", "", tipo).strip()

    if juridica:
        rs = _linea_despues(lineas, r"35\.\s*Raz[óo]n social")
        if rs and not _es_encabezado(rs):
            res["razon_social"] = rs
        res["tipo_doc"] = "NIT"
    else:
        # Persona natural: 31-34 apellidos y nombres en la línea siguiente al encabezado
        nombres = _linea_despues(lineas, r"31\.\s*Primer apellido")
        if nombres and not _es_encabezado(nombres):
            partes = nombres.split()
            res["apellidos"] = " ".join(partes[:2])
            res["nombres"] = " ".join(partes[2:])
        doc = _linea_despues(lineas, r"26\.\s*N[úu]mero de Identificaci[óo]n")
        m = re.search(r"(\d[\d ]{4,})", doc)
        if m:
            res["tipo_doc"], res["numero_doc"] = "CC", re.sub(r"\D", "", m.group(1))

    # 38-40 País, departamento y ciudad: "COLOMBIA 1 6 9 Bogotá D.C. 1 1 Bogotá, D.C. 0 0 1"
    ubic = _linea_despues(lineas, r"40\.\s*Ciudad/Municipio")
    m = re.match(r"^(\D+?)\s+[\d ]+?\s+(\D+?)\s+[\d ]+?\s+(\D+?)(?:\s+[\d ]+)?$", ubic)
    if m:
        res["pais"], res["departamento"], res["ciudad"] = (x.strip() for x in m.groups())

    direccion = _linea_despues(lineas, r"41\.\s*Direcci[óo]n principal")
    if direccion and not _es_encabezado(direccion):
        res["direccion"] = direccion

    # Sección "Representación" (casillas 98-110): un bloque por representante, con su
    # tipo de representación, documento, apellidos y nombres
    reps = _representantes_rut(lineas)

    # 984/985: quien firma el RUT. No siempre es el representante legal (puede ser un
    # apoderado o la propia entidad), así que solo se usa si la sección de representación
    # no trajo a nadie. Cada casilla se lee en su propia línea: la 985 suele venir vacía.
    m_nom = re.search(r"984\.\s*Nombre[ \t]+(\S.*)", texto or "")
    m_car = re.search(r"985\.\s*Cargo[ \t]+(\S.*?)(?:[ \t]+Certificado)?[ \t]*$", texto or "", re.M)
    if m_nom and not reps:
        cargo = m_car.group(1).strip() if m_car else "Representante Legal"
        reps.append({"nombre": m_nom.group(1).strip(), "cedula": "", "cargo": cargo})
    res["representantes_legales"] = reps
    if reps:
        res["representante_legal"] = reps[0]["nombre"]
    return res


_CARGOS_RUT = {"PRIN": "Representante legal principal", "SUPL": "Representante legal suplente"}
_TIPOS_DOC_RUT = (("cédula de ciudadan", "CC"), ("cedula de ciudadan", "CC"), ("cédula de extranjer", "CE"),
                  ("cedula de extranjer", "CE"), ("pasaporte", "PA"), ("tarjeta de identidad", "TI"),
                  ("documento de identificación extranjero", "CE"), ("nit", "NIT"))


def _es_valor(linea: str) -> bool:
    """Línea con el contenido de una casilla (no un encabezado "104. Primer apellido…")."""
    return bool(linea) and not re.match(r"^\s*\d{1,3}\.\s", linea) and not linea.startswith("Fecha generación")


def _representantes_rut(lineas: list) -> list:
    inicios = [i for i, l in enumerate(lineas) if re.search(r"\d+\.\s*Representaci[óo]n\s+\d+\.\s*Fecha inicio", l)]
    reps = []
    for n, ini in enumerate(inicios):
        bloque = lineas[ini:inicios[n + 1] if n + 1 < len(inicios) else ini + 12]

        def valor(patron):
            for i, l in enumerate(bloque[:-1]):
                if re.search(patron, l, re.I):
                    v = bloque[i + 1].strip()
                    return v if _es_valor(v) else ""
            return ""

        nombre = valor(r"Primer apellido.*Primer nombre")
        if not re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{2}", nombre):
            # Representante que es una empresa: casillas 108-110 (NIT y razón social)
            nombre = re.sub(r"^[\d ]+", "", valor(r"Raz[óo]n social representante legal")).strip()
        if not re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{2}", nombre):
            continue
        rep = {"nombre": re.sub(r"\s+", " ", nombre), "cedula": "", "cargo": "Representante legal"}

        # 98. Representación: "REPRS LEGAL PRIN 2 0 1 7 0 5 0 1" (tipo + fecha de inicio)
        tipo_rep = re.sub(r"[\d ]+$", "", valor(r"Representaci[óo]n\s+\d+\.\s*Fecha inicio")).strip()
        for clave, cargo in _CARGOS_RUT.items():
            if clave in tipo_rep.upper():
                rep["cargo"] = cargo

        # 100-101: "Cédula de Ciudadaní 1 2 3 4 5 6 7 8" (el nombre del tipo viene recortado)
        doc = valor(r"Tipo de documento.*N[úu]mero de identificaci[óo]n")
        m = re.match(r"^(\D*?)\s*((?:\d\s*){3,20})$", doc)
        if m:
            tipo_txt = m.group(1).strip().lower()
            tipo = next((t for k, t in _TIPOS_DOC_RUT if tipo_txt.startswith(k[:len(tipo_txt)]) and tipo_txt), "CC")
            rep["tipo_documento"] = tipo
            rep["cedula"] = re.sub(r"\D", "", m.group(2))
        reps.append(rep)
    return reps


def extraer_camara_comercio(file_bytes: bytes) -> dict:
    """
    Extrae datos de una cámara de comercio (PDF) usando pdfplumber + Gemini.
    Si el texto no contiene representantes legales, usa Gemini Vision con el PDF.
    """
    try:
        import pdfplumber
        import io

        _log(f"Extrayendo cámara de comercio, {len(file_bytes)} bytes")

        texto = ""
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            _log(f"PDF tiene {len(pdf.pages)} páginas")
            for page in pdf.pages[:12]:  # leer hasta 12 páginas
                t = page.extract_text()
                if t:
                    texto += t + "\n"

        _log(f"Texto extraído: {len(texto)} caracteres")

        if es_rut(texto):
            res = extraer_rut_texto(texto)
            if res.get("nit") and (res.get("razon_social") or res.get("nombres")):
                _log("RUT reconocido: datos leídos del formulario, sin IA")
                return res
            _log("Parece un RUT pero faltan casillas: se intenta con IA")

        # Si el texto es muy corto o no contiene info de representantes,
        # usar Gemini Vision directamente con el PDF
        tiene_representantes = any(kw in texto.lower() for kw in [
            "representante", "c.c.", "c.c ", "cedula", "cédula",
            "identificación", "identificacion"
        ])

        if len(texto) < 50 or not tiene_representantes:
            _log("Texto insuficiente o sin keywords, usando Gemini Vision")
            result = _extraer_cc_vision(file_bytes)
            if not result.get("representantes_legales") and texto:
                result_texto = _extraer_cc_texto(texto)
                for k, v in result_texto.items():
                    if not result.get(k) and v:
                        result[k] = v
            return _normalizar_representantes(result)

        _log("Usando extracción por texto con Gemini")
        result = _extraer_cc_texto(texto)
        _log(f"Resultado: razon_social={result.get('razon_social')}, nit={result.get('nit')}, reps={len(result.get('representantes_legales', []))}")
        return result

    except Exception as e:
        _log(f"ERROR en extraer_camara_comercio: {e}")
        _log(traceback.format_exc())
        return {"error": f"No se pudieron extraer los datos: {e}", "razon_social": "", "nit": "",
                "representante_legal": "", "objeto_social": "",
                "fecha_constitucion": "", "direccion": "", "ciudad": ""}


def _extraer_cc_texto(texto: str) -> dict:
    """Extrae datos de cámara de comercio desde texto con Gemini."""
    prompt = f"""Extrae los datos de esta cámara de comercio colombiana y responde SOLO JSON sin markdown:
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
{texto[:15000]}"""

    try:
        _log("Llamando a Gemini para extraer CC texto...")
        response = _modelo.generate_content(prompt)
        raw = response.text.strip()
        _log(f"Gemini respondió {len(raw)} caracteres")
        _log(f"Primeros 200 chars: {raw[:200]}")
        result = _parse_json_response(raw)
        return _normalizar_representantes(result)
    except Exception as e:
        _log(f"ERROR en _extraer_cc_texto: {e}")
        _log(traceback.format_exc())
        raise


def _extraer_cc_vision(file_bytes: bytes) -> dict:
    """Fallback: extrae cámara de comercio desde PDF usando Gemini Vision."""
    try:
        _log("Usando Gemini Vision para extraer CC...")
        img_b64 = base64.b64encode(file_bytes).decode()
        prompt = """Analiza este PDF de cámara de comercio colombiana.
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
        response = _modelo.generate_content([
            {"mime_type": "application/pdf", "data": img_b64},
            prompt
        ])
        raw = response.text.strip()
        _log(f"Gemini Vision respondió {len(raw)} caracteres")
        return _parse_json_response(raw)
    except Exception as e:
        _log(f"ERROR en _extraer_cc_vision: {e}")
        _log(traceback.format_exc())
        return {"error": str(e)}


def _normalizar_representantes(result: dict) -> dict:
    """Asegura que representantes_legales sea un array consistente."""
    reps = result.get("representantes_legales")
    if not isinstance(reps, list):
        # Crear array desde representante_legal string si existe
        rep_str = result.get("representante_legal", "")
        if rep_str:
            result["representantes_legales"] = [{"nombre": rep_str, "cedula": "", "cargo": "Representante Legal"}]
        else:
            result["representantes_legales"] = []
    else:
        # Limpiar: asegurar que cada entry tenga los campos necesarios
        clean = []
        for r in reps:
            if isinstance(r, dict) and r.get("nombre"):
                clean.append({
                    "nombre": r.get("nombre", "").strip(),
                    "cedula": str(r.get("cedula", "")).strip().replace(".", "").replace(",", ""),
                    "cargo": r.get("cargo", "Representante Legal"),
                })
        result["representantes_legales"] = clean
    # Mantener representante_legal como string para compatibilidad
    if not result.get("representante_legal") and result["representantes_legales"]:
        result["representante_legal"] = result["representantes_legales"][0]["nombre"]
    return result


def extraer_estados_financieros(file_bytes: bytes) -> dict:
    """Balance y estado de resultados del PDF (ver estados_financieros.py)."""
    import estados_financieros as ef
    try:
        return ef.extraer(file_bytes)
    except Exception as e:
        _log(f"Error extrayendo estados financieros: {e}")
        return {"error": "No se pudieron leer los estados financieros.", "periodos": [], "empresa": "", "nit": ""}


def analizar_riesgo_crediticio(estados_financieros: dict, datos_camara: dict = None,
                               resultados_listas: list = None) -> dict:
    """Dictamen de riesgo crediticio: indicadores con fórmulas y lectura de la IA
    (ver estados_financieros.py)."""
    import estados_financieros as ef
    try:
        return ef.analizar(estados_financieros or {}, datos_camara, resultados_listas)
    except Exception as e:
        _log(f"Error en análisis crediticio: {e}")
        return {"error": "No se pudo generar el análisis crediticio."}


def detectar_tipo_documento(filename: str, file_bytes: bytes) -> str:
    """Detecta si el archivo es cedula, camara de comercio (o RUT, que se reconoce por su
    texto dentro de extraer_camara_comercio), u otro."""
    fname = filename.lower()
    if fname.endswith(".pdf"):
        return "camara_comercio"
    if any(fname.endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp", ".bmp"]):
        return "cedula"
    return "otro"
