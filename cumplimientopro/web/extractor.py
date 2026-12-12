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
        return {"error": str(e), "razon_social": "", "nit": "",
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
    """Detecta si el archivo es cedula, camara de comercio, u otro."""
    fname = filename.lower()
    if fname.endswith(".pdf"):
        return "camara_comercio"
    if any(fname.endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp", ".bmp"]):
        return "cedula"
    return "otro"
