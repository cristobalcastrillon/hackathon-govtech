"""
Procuraduría General de la Nación: certificado de antecedentes disciplinarios.

El formulario está en un iframe (apps.procuraduria.gov.co/webcert) dentro de la
página de la Procuraduría. Se elige el tipo de documento, se escribe el número,
se resuelve el captcha y "Generar" lleva a una página con el botón "Descargar"
del certificado en PDF. El veredicto sale de la frase oficial del certificado;
la IA solo interviene si el texto no la trae.

Captcha: hasta 2026 era una pregunta de texto (#lblPregunta) que se resolvía con
IA; en diciembre de 2026 el portal muestra reCAPTCHA Enterprise v2 (se resuelve
con 2Captcha y el token va al campo oculto #foo). Se admiten ambos formatos.

    consultar(datos)                      contrato de fuente (ver fuentes/base.py)
    tipo_portal(tipo_documento)           código de #ddlTipoID
    resolver_pregunta(pregunta, num, nom) respuesta de la pregunta-captcha con IA
    analizar_pdf(contenido, numero)       veredicto a partir del PDF del certificado
    analizar_texto(texto, numero)         veredicto a partir del texto del certificado
"""
from __future__ import annotations

import io
import logging
import random
import re
import time
from datetime import datetime

from .. import captcha, config, navegador
from .. import veredicto as vd
from ..llm import GenerativeModel
from .base import resultado_bot, vacio

log = logging.getLogger(__name__)

URL = "https://www.procuraduria.gov.co/Pages/Generacion-de-antecedentes.aspx"
FUENTE = "la Procuraduría"
MAX_INTENTOS = 3          # intentos completos (navegador nuevo) sin veredicto claro
PAUSA_REINTENTO = 2       # segundos entre intentos
ESPERA_RESULTADO = 20     # segundos para que aparezca "Descargar" o el mensaje de error
ESPERA_DESCARGA_MS = 60000

# Valores de #ddlTipoID (verificados en el portal: CC=1, PEP=0, Nit=2, C. extranjería=5, PPT=10)
TIPOS_PORTAL = {"CC": 1, "PEP": 0, "NIT": 2, "CE": 5, "PPT": 10}
# reCAPTCHA Enterprise del iframe (se lee de la página; este es el respaldo)
SITEKEY = "6LdMSLQtAAAAAAZ3AxMGOXXAuIRIREv_enlem5Do"

FRASE_LIMPIO = "NO REGISTRA SANCIONES NI INHABILIDADES VIGENTES"

_SEL_DESCARGAR = '#btnDescargar, input[name="btnDescargar"]'
_SEL_DESCARGAR_IMG = 'input[src*="descargar" i]'
_SEL_ROJO = 'span[style*="color:Red"], span[style*="color:red"]'


def tipo_portal(tipo_documento: str) -> int:
    """Código del tipo de documento en #ddlTipoID (cédula si no se reconoce)."""
    return TIPOS_PORTAL.get((tipo_documento or "CC").upper(), 1)


def clave_faltante() -> str:
    """Nombre de la primera clave obligatoria que falta ('' si están todas).
    OpenAI no es obligatoria: el veredicto sale primero del texto oficial del certificado y
    la IA solo se usa si no basta (sin IA ese caso queda como no consultada)."""
    for nombre in ("TWOCAPTCHA_API_KEY",):
        if not config.clave(nombre):
            return nombre
    return ""


def consultar(datos: dict) -> dict:
    falta = clave_faltante()
    if falta:
        return vacio(error=f"No se pudo consultar {FUENTE}: {falta} no configurada")

    tipo = tipo_portal(datos.get("tipo_documento", "CC"))
    numero = datos["numero_documento"]
    nombre = datos.get("nombre", "")
    motivo, evidencia = "", ""
    for intento in range(1, MAX_INTENTOS + 1):
        log.info("Procuraduría: intento %s/%s", intento, MAX_INTENTOS)
        try:
            r = _intento(tipo, numero, nombre)
        except Exception as e:
            log.warning("Procuraduría: error en el intento %s: %s", intento, e)
            motivo = f"error en el portal ({e})"
            time.sleep(PAUSA_REINTENTO)
            continue
        evidencia = r.get("evidencia") or evidencia
        if r.get("definitivo"):
            # El portal respondió con un mensaje propio (p. ej. número no registrado): repetir no cambia nada
            return resultado_bot(FUENTE, vd.formatear(vd.INDETERMINADO, r["motivo"]), evidencia)
        analisis = r.get("analisis", "")
        if vd.leer(analisis) in (None, vd.INDETERMINADO):
            motivo = r.get("motivo") or re.sub(r"^\s*VEREDICTO\s*:\s*\w+\s*", "", analisis).strip()
            log.warning("Procuraduría: sin veredicto claro en el intento %s: %s", intento, motivo)
            time.sleep(PAUSA_REINTENTO)
            continue
        res = resultado_bot(FUENTE, analisis, r.get("evidencia", ""))
        if r.get("certificado"):
            res["certificado"] = r["certificado"]
        return res
    return resultado_bot(FUENTE, vd.formatear(
        vd.INDETERMINADO, f"{motivo or 'sin respuesta del portal'} tras {MAX_INTENTOS} intentos."), evidencia)


def _intento(tipo: int, numero: str, nombre: str) -> dict:
    """Un intento completo: formulario → captcha → Generar → Descargar → análisis.

    Devuelve {"analisis", "evidencia", "certificado"?}, {"motivo", "evidencia"} (reintentar)
    o {"motivo", "definitivo": True} (no reintentar).
    """
    with navegador.abrir_pagina("chromium", viewport={"width": 1280, "height": 800}) as page:
        log.info("Procuraduría: abriendo el portal")
        page.goto(URL, timeout=60000)
        marco = page.frame_locator("iframe.embed-responsive-item")

        time.sleep(random.uniform(1.0, 2.0))
        marco.locator("#ddlTipoID").wait_for(state="visible", timeout=45000)
        marco.locator("#ddlTipoID").select_option(value=str(tipo))
        time.sleep(random.uniform(0.8, 1.5))
        marco.locator("#txtNumID").type(numero, delay=random.randint(30, 80))
        time.sleep(random.uniform(0.8, 1.5))

        if not _resolver_captcha(page, marco, numero, nombre):
            return {"motivo": "no se pudo resolver el CAPTCHA del portal",
                    "evidencia": navegador.captura(page, "procuraduria", numero)}

        time.sleep(random.uniform(1.0, 2.0))
        log.info("Procuraduría: generando el certificado")
        marco.locator("#btnExportar").click(force=True)

        estado, dato = _esperar_resultado(page, marco)
        if estado == "error":
            log.info("Procuraduría: el portal respondió: %s", dato)
            return {"motivo": f"el portal respondió: {dato}", "definitivo": True}
        if estado == "validacion":
            if "CAPTCHA" in vd.normalizar(dato):
                return {"motivo": "el portal no aceptó el CAPTCHA",
                        "evidencia": navegador.captura(page, "procuraduria", numero)}
            return {"motivo": f"el portal rechazó el número: {dato}", "definitivo": True}
        if estado != "descargar":
            return {"motivo": "tiempo de espera agotado: no cargó el botón Descargar",
                    "evidencia": navegador.captura(page, "procuraduria", numero)}

        time.sleep(1.0)
        try:
            pdf = _descargar(page, dato, numero)
        except Exception as e:
            log.warning("Procuraduría: no se descargó el certificado: %s", e)
            return {"motivo": f"error al descargar el certificado: {e}",
                    "evidencia": navegador.captura(page, "procuraduria", numero)}

        log.info("Procuraduría: certificado descargado (%s bytes)", len(pdf))
        evidencia = (navegador.guardar_evidencia("procuraduria", numero, _png_primera_pagina(pdf))
                     or navegador.captura(page, "procuraduria", numero))
        return {"analisis": analizar_pdf(pdf, numero), "evidencia": evidencia,
                "certificado": navegador.guardar_evidencia("procuraduria", numero, pdf, "pdf")}


def _marco_formulario(page):
    """Frame (objeto Frame) del formulario webcert dentro de la página."""
    for frame in page.frames:
        if "webcert" in frame.url:
            return frame
    raise RuntimeError("no se encontró el iframe del formulario")


def _resolver_captcha(page, marco, numero: str, nombre: str) -> bool:
    """Pregunta de texto (formato anterior, con IA) o reCAPTCHA Enterprise (2Captcha)."""
    pregunta = marco.locator("#lblPregunta")
    if pregunta.count() > 0 and pregunta.first.is_visible():
        texto = pregunta.first.inner_text()
        log.info("Procuraduría: pregunta del CAPTCHA: %r", texto)
        respuesta = resolver_pregunta(texto, numero, nombre)
        if not respuesta:
            return False
        time.sleep(random.uniform(0.8, 1.5))
        marco.locator("#txtRespuestaPregunta").type(respuesta, delay=random.randint(30, 80))
        return True

    frame = _marco_formulario(page)
    sitekey = SITEKEY
    try:
        sitekey = frame.locator("#recaptcha-container").get_attribute("data-sitekey", timeout=5000) or SITEKEY
    except Exception:
        pass
    log.info("Procuraduría: resolviendo reCAPTCHA Enterprise con 2Captcha")
    try:
        token = captcha.token_recaptcha(sitekey, frame.url, enterprise=True)
    except captcha.CaptchaError as e:
        log.warning("Procuraduría: reCAPTCHA no resuelto: %s", e)
        return False
    captcha.inyectar_token(frame, token)
    # El callback del widget copia el token a #foo, que es lo que valida el formulario
    frame.evaluate("(t) => { const f = document.getElementById('foo'); if (f) f.value = t; }", token)
    return True


def resolver_pregunta(pregunta: str, numero_documento: str, nombre: str = "") -> str:
    """Respuesta de la pregunta-captcha con IA ('' si no la sabe o falla)."""
    prompt = f"""Resuelve este captcha de la Procuraduría de Colombia.

Datos de la persona consultada:
- Documento: {numero_documento}
- Nombre completo: {nombre or "(no disponible)"}

Pregunta del captcha: "{pregunta}"

Reglas:
- Si pide letras del nombre o apellido, extrae exactamente las letras pedidas del nombre completo arriba.
- Si pide dígitos del documento, usa el número arriba.
- Si NO tienes el dato específico, responde IGNORAR.
- Responde SOLO la respuesta exacta (letras en minúsculas o números), sin espacios ni explicación."""
    try:
        respuesta = (GenerativeModel().generate_content(prompt).text or "").strip()
    except Exception as e:
        log.warning("Procuraduría: la IA no resolvió la pregunta del CAPTCHA: %s", e)
        return ""
    # IGNORAR = la IA no tiene el dato: mejor pedir otra pregunta que escribir basura
    return "" if respuesta.upper() == "IGNORAR" else respuesta


def _boton_descarga(page, marco):
    """Locator visible del botón Descargar (en la página o en el iframe), o None."""
    for loc in (page.locator(_SEL_DESCARGAR).first, marco.locator(_SEL_DESCARGAR).first,
                page.locator(_SEL_DESCARGAR_IMG).first, marco.locator(_SEL_DESCARGAR_IMG).first):
        try:
            if loc.is_visible():
                return loc
        except Exception:
            pass
    return None


def _esperar_resultado(page, marco) -> tuple[str, object]:
    """Espera el botón Descargar o un mensaje del portal.

    Devuelve ("descargar", locator), ("error", texto), ("validacion", texto) o ("", None).
    """
    errores = marco.locator(_SEL_ROJO).filter(has_text=re.compile("IDENTIFICACI", re.I))
    validacion = marco.locator("#ValidationSummary1")
    fin = time.monotonic() + ESPERA_RESULTADO
    while True:
        boton = _boton_descarga(page, marco)
        if boton is not None:
            return "descargar", boton
        try:
            if errores.count() and errores.first.is_visible():
                return "error", errores.first.inner_text().strip()
        except Exception:
            pass
        if time.monotonic() >= fin:
            break
        time.sleep(1)
    # Validación del lado del cliente (el clic en Generar no envió nada)
    try:
        if validacion.is_visible():
            texto = validacion.inner_text().strip()
            if texto:
                return "validacion", texto
    except Exception:
        pass
    return "", None


def _descargar(page, boton, numero: str) -> bytes:
    """Clic en Descargar y devuelve el PDF."""
    ruta = config.tmp_dir() / f"procuraduria_{numero}_{datetime.now():%Y%m%d%H%M%S%f}.pdf"
    try:
        with page.expect_download(timeout=ESPERA_DESCARGA_MS) as descarga:
            boton.click()
        descarga.value.save_as(ruta)
        return ruta.read_bytes()
    finally:
        ruta.unlink(missing_ok=True)


def _png_primera_pagina(pdf: bytes) -> bytes:
    """Imagen de la primera página del certificado (evidencia); b'' si falla."""
    try:
        import pymupdf
        with pymupdf.open(stream=pdf, filetype="pdf") as doc:
            return doc[0].get_pixmap(matrix=pymupdf.Matrix(2.0, 2.0)).tobytes("png")
    except Exception as e:
        log.warning("Procuraduría: no se pudo convertir el PDF en imagen: %s", e)
        return b""


def analizar_pdf(contenido: bytes, numero_documento: str) -> str:
    """Extrae el texto del PDF del certificado y devuelve el análisis con veredicto."""
    try:
        from PyPDF2 import PdfReader
        reader = PdfReader(io.BytesIO(contenido))
        texto = "\n".join(p.extract_text() or "" for p in reader.pages)
    except Exception as e:
        return vd.formatear(vd.INDETERMINADO, f"Error leyendo el PDF de la Procuraduría: {e}")
    return analizar_texto(texto, numero_documento)


def analizar_texto(texto: str, numero_documento: str) -> str:
    """Veredicto del certificado: frase oficial primero; la IA solo si no aparece."""
    if not (texto or "").strip():
        return vd.formatear(vd.INDETERMINADO, "El PDF de la Procuraduría está vacío o no se pudo leer.")
    if not vd.documento_presente(texto, numero_documento):
        return vd.formatear(vd.INDETERMINADO, "El certificado descargado no muestra el documento consultado.")

    if FRASE_LIMPIO in vd.normalizar(texto):
        return vd.formatear(vd.LIMPIO, "El certificado de la Procuraduría indica: NO REGISTRA SANCIONES "
                                       "NI INHABILIDADES VIGENTES.")

    prompt = f"""Analiza el siguiente texto extraído del certificado de la Procuraduría General de la Nación de Colombia.
El documento consultado es: {numero_documento}

Ignora las secciones de ADVERTENCIA y NOTA que son texto legal estándar.
Indica CLARAMENTE si la persona:
1. NO registra sanciones ni inhabilidades vigentes (resultado limpio)
2. SÍ registra sanciones o inhabilidades (indicar detalles)

Responde en máximo 3 líneas con el resultado concreto.

TEXTO DEL CERTIFICADO:
{texto[:3000]}"""
    return vd.con_llm(GenerativeModel(), prompt)
