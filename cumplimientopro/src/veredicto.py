"""
Veredicto uniforme para los bots que leen certificados o páginas oficiales.

Todo análisis que devuelve un bot empieza con una línea:
    VEREDICTO: LIMPIO | HALLAZGO | INDETERMINADO
seguida de la explicación para el usuario. El orquestador (web/buscadores.py)
solo acepta "limpio" con VEREDICTO: LIMPIO; cualquier otro texto (captcha
fallido, tiempo agotado, error, respuesta rara del LLM) es "no consultada".

Primero se decide con la frase oficial del certificado (determinista, sin
LLM). El LLM solo se usa cuando el texto no trae esa frase, y debe responder
con la misma línea de veredicto.
"""
import re
import unicodedata

LIMPIO = "LIMPIO"
HALLAZGO = "HALLAZGO"
INDETERMINADO = "INDETERMINADO"

_VEREDICTO_RE = re.compile(
    r"^\s*\**\s*VEREDICTO\s*:?\s*\**\s*(LIMPIO|HALLAZGO|INDETERMINADO)\b\**",
    re.I | re.M,
)

INSTRUCCION_VEREDICTO = (
    "La PRIMERA línea de tu respuesta debe ser exactamente una de estas tres:\n"
    "VEREDICTO: LIMPIO\n"
    "VEREDICTO: HALLAZGO\n"
    "VEREDICTO: INDETERMINADO\n"
    "Usa INDETERMINADO si el contenido no es el resultado/certificado esperado, si muestra un "
    "error, un captcha, un formulario, 'los datos no coinciden', otro número de documento, o si "
    "no estás seguro. Usa LIMPIO solo si el documento lo dice explícitamente. "
    "Después, en máximo 3 líneas, explica el resultado concreto."
)


def normalizar(texto):
    """Mayúsculas, sin tildes y con espacios simples (para buscar frases oficiales)."""
    t = unicodedata.normalize("NFKD", texto or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t.upper()).strip()


def sin_citas(texto):
    """Quita lo que está entre comillas: los portales citan la frase de 'limpio'
    en párrafos explicativos que aparecen en TODOS los resultados."""
    return re.sub(r"[\"“”«»][^\"“”«»]{0,300}[\"“”«»]", " ", texto or "")


def documento_presente(texto, numero_documento):
    """El número consultado aparece en el texto (admite puntos, comas o espacios)."""
    digitos = re.sub(r"\D", "", str(numero_documento or ""))
    if len(digitos) < 5:
        return False
    patron = r"[.,\s]?".join(digitos)
    return re.search(rf"(?<!\d){patron}(?!\d)", texto or "") is not None


def formatear(veredicto, explicacion):
    return f"VEREDICTO: {veredicto}\n{explicacion.strip()}"


def leer(analisis):
    """LIMPIO / HALLAZGO / INDETERMINADO, o None si el texto no trae veredicto."""
    m = _VEREDICTO_RE.search(analisis or "")
    return m.group(1).upper() if m else None


def asegurar(texto):
    """Si la respuesta del LLM no trae veredicto, se trata como INDETERMINADO."""
    texto = (texto or "").strip()
    if leer(texto) is None:
        return formatear(INDETERMINADO, texto or "La IA no devolvió respuesta.")
    return texto


ERROR_IA = "No se pudo analizar el resultado con IA"


def _log_error_ia(e, contenido):
    """BUG-03: registra el error completo de la IA (cuerpo incluido) y la forma de la
    petición, sin la imagen ni datos personales."""
    cuerpo = getattr(e, "body", None) or getattr(e, "response", None) or getattr(e, "message", None)
    if isinstance(contenido, str):
        forma = f"texto ({len(contenido)} caracteres)"
    else:
        partes = [k for msg in contenido for p in msg.get("parts", []) for k in p]
        mimes = [p["inline_data"].get("mime_type") for msg in contenido
                 for p in msg.get("parts", []) if "inline_data" in p]
        tam = [len(p["inline_data"].get("data") or "") for msg in contenido
               for p in msg.get("parts", []) if "inline_data" in p]
        forma = f"partes={partes} mime={mimes} base64_len={tam}"
    print(f"[ia] error {type(e).__name__}: {e!r} | cuerpo={cuerpo!r} | peticion: {forma}", flush=True)


def con_llm(model, contenido):
    """Pide el análisis al LLM (texto, o lista de partes con imagen/PDF) y garantiza
    que empiece con la línea de veredicto. No muta `contenido` in-place."""
    if isinstance(contenido, str):
        payload = contenido + "\n\n" + INSTRUCCION_VEREDICTO
    elif isinstance(contenido, list) and contenido:
        payload = list(contenido)
        primero = payload[0]
        if isinstance(primero, str):
            payload[0] = primero + "\n\n" + INSTRUCCION_VEREDICTO
        elif isinstance(primero, dict) and isinstance(primero.get("parts"), list) and primero["parts"]:
            partes = list(primero["parts"])
            p0 = partes[0]
            if isinstance(p0, dict) and "text" in p0:
                partes[0] = {**p0, "text": p0["text"] + "\n\n" + INSTRUCCION_VEREDICTO}
            elif isinstance(p0, str):
                partes[0] = p0 + "\n\n" + INSTRUCCION_VEREDICTO
            payload[0] = {**primero, "parts": partes}
    else:
        payload = contenido
    try:
        return asegurar(model.generate_content(payload).text)
    except Exception as e:
        _log_error_ia(e, payload)
        return formatear(INDETERMINADO, f"{ERROR_IA}: {e}")


def con_veredicto_fijo(model, prompt, veredicto, respaldo):
    """El veredicto ya lo decidió la frase oficial; el LLM solo resume el detalle."""
    try:
        texto = (model.generate_content(prompt).text or "").strip()
    except Exception:
        texto = ""
    texto = _VEREDICTO_RE.sub("", texto).strip()
    return formatear(veredicto, texto or respaldo)
