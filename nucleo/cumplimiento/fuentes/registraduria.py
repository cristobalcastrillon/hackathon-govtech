"""
Registraduría Nacional del Estado Civil: certificado de vigencia de la cédula.

Portal ASP.NET detrás de un WAF (Cloudflare) que bloquea Chromium headless: se
usa Firefox. Se escribe la cédula y la fecha de expedición, se resuelve el
captcha de imagen (2Captcha y, si falla, lectura con IA) y en Respuesta.aspx se
genera el certificado en PDF. El veredicto sale del campo "Estado:" del PDF
(VIGENTE = limpio; cualquier otro estado = hallazgo); la IA solo interviene si
el texto del PDF no lo trae o el portal no entregó PDF.

    consultar(datos)                       contrato de fuente (ver fuentes/base.py)
    partes_fecha(fecha)                    'DD/MM/AAAA' -> (dia, mes, anio) del formulario
    veredicto_por_texto(texto, numero)     veredicto determinista ('' si el texto no decide)
    analizar_pdf(contenido, numero)        veredicto a partir del PDF del certificado
"""
from __future__ import annotations

import base64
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

URL_DATOS = "https://certvigenciacedula.registraduria.gov.co/Datos.aspx"
FUENTE = "la Registraduría"
MAX_INTENTOS = 4            # intentos completos (navegador nuevo) si algo lanza una excepción
MAX_INTENTOS_CAPTCHA = 6    # captchas por intento antes de rendirse
ESPERA_DESCARGA_MS = 15000

_PROMPT = (
    "Certificado de vigencia de cédula de la Registraduría Nacional de Colombia, documento {doc}. "
    "Extrae: nombre, número, fecha de expedición y ESTADO. "
    "Veredicto: LIMPIO solo si el estado es exactamente VIGENTE y el número coincide; "
    "HALLAZGO si el estado es otro (cancelada por muerte, por pérdida de nacionalidad, "
    "anulada, suspendida, en trámite, etc.); INDETERMINADO si no es un certificado o no se lee."
)

_PROMPT_CAPTCHA = (
    "This small image contains ONLY a CAPTCHA code — a short sequence of "
    "distorted alphanumeric characters (typically 4-7 characters). "
    "Read the characters carefully. The code is case-sensitive. "
    "Output ONLY the characters, no explanation, no quotes, nothing else."
)


def clave_faltante() -> str:
    """Nombre de la primera clave obligatoria que falta ('' si están todas).
    OpenAI no es obligatoria: el veredicto sale primero del texto oficial del certificado y
    la IA solo se usa si no basta (sin IA ese caso queda como no consultada)."""
    for nombre in ("TWOCAPTCHA_API_KEY",):
        if not config.clave(nombre):
            return nombre
    return ""


def partes_fecha(fecha: str) -> tuple[str, str, str]:
    """'5/3/2010' -> ('05', '03', '2010'): valores de los desplegables del portal."""
    dia, mes, anio = (fecha or "").strip().split("/")
    if not (dia.isdigit() and mes.isdigit() and anio.isdigit() and len(anio) == 4):
        raise ValueError(fecha)
    return dia.zfill(2), mes.zfill(2), anio


def consultar(datos: dict) -> dict:
    falta = clave_faltante()
    if falta:
        return vacio(error=f"No se pudo consultar {FUENTE}: {falta} no configurada")

    numero = datos["numero_documento"]
    try:
        dia, mes, anio = partes_fecha(datos.get("fecha_expedicion", ""))
    except ValueError:
        return vacio(error=f"No se pudo consultar {FUENTE}: falta la fecha de expedición (DD/MM/AAAA)")

    motivo = ""
    for intento in range(1, MAX_INTENTOS + 1):
        log.info("Registraduría: intento %s/%s", intento, MAX_INTENTOS)
        try:
            r = _intento(numero, dia, mes, anio)
        except Exception as e:
            log.warning("Registraduría: error en el intento %s: %s", intento, e)
            motivo = f"error en el portal ({e})"
            if intento < MAX_INTENTOS:
                time.sleep(3 * intento)
            continue
        if r.get("captcha_fallido"):
            # Como en el original: tras agotar los captchas no se repite el intento completo
            return resultado_bot(FUENTE, vd.formatear(
                vd.INDETERMINADO, "No se pudo superar el CAPTCHA del portal de la Registraduría."),
                r.get("evidencia", ""))
        res = resultado_bot(FUENTE, r.get("analisis", ""), r.get("evidencia", ""))
        if r.get("certificado"):
            res["certificado"] = r["certificado"]
        return res
    return resultado_bot(FUENTE, vd.formatear(
        vd.INDETERMINADO, f"{motivo or 'sin respuesta del portal'} tras {MAX_INTENTOS} intentos."))


def _intento(numero: str, dia: str, mes: str, anio: str) -> dict:
    """Un intento completo: formulario + captcha, generar certificado y analizarlo.

    Devuelve {"captcha_fallido": True, "evidencia"} o {"analisis", "evidencia", "certificado"?}.
    """
    proxy = config.clave("COLOMBIA_PROXY") or None
    if proxy:
        log.info("Registraduría: usando proxy colombiano")
    # Firefox con su user-agent nativo (user_agent=None): el WAF bloquea Chromium headless
    with navegador.abrir_pagina("firefox", proxy=proxy, user_agent=None,
                                viewport={"width": 1366, "height": 768}) as page:
        page.context.set_default_timeout(45000)
        log.info("Registraduría: abriendo el portal (cookies)")
        page.goto(URL_DATOS, timeout=60000)
        time.sleep(4)

        if not _enviar_formulario(page, numero, dia, mes, anio):
            log.warning("Registraduría: no se superó el CAPTCHA tras %s intentos", MAX_INTENTOS_CAPTCHA)
            return {"captcha_fallido": True, "evidencia": navegador.captura(page, "registraduria", numero)}
        return _generar_y_analizar(page, numero)


def _enviar_formulario(page, numero: str, dia: str, mes: str, anio: str) -> bool:
    """Llena Datos.aspx y resuelve el captcha hasta llegar a Respuesta.aspx."""
    for intento in range(1, MAX_INTENTOS_CAPTCHA + 1):
        log.info("Registraduría: CAPTCHA %s/%s", intento, MAX_INTENTOS_CAPTCHA)
        page.goto(URL_DATOS, timeout=60000)
        try:
            page.wait_for_load_state("networkidle", timeout=20000)
        except Exception:
            pass
        time.sleep(1)

        titulo = (page.title() or "").lower()
        if "bloqueo" in titulo or "waf" in titulo:
            log.warning("Registraduría: bloqueo del WAF ('%s'), reintentando", page.title())
            continue

        campo = page.locator("#ContentPlaceHolder1_TextBox1")
        try:
            campo.wait_for(state="visible", timeout=20000)
        except Exception:
            log.warning("Registraduría: el formulario no apareció (url=%s, título=%s)", page.url, page.title())
            time.sleep(3)
            continue

        campo.fill("")
        campo.type(numero, delay=random.randint(60, 140))
        time.sleep(0.3)
        page.locator("#ContentPlaceHolder1_DropDownList1").select_option(value=dia)
        page.locator("#ContentPlaceHolder1_DropDownList2").select_option(value=mes)
        page.locator("#ContentPlaceHolder1_DropDownList3").select_option(value=anio)
        time.sleep(0.5)

        try:
            img = page.locator("#datos_contentplaceholder1_captcha1_CaptchaImage")
            if img.count() == 0:
                img = page.locator("img[src*='captcha' i]").first
            img.wait_for(state="visible", timeout=10000)
            time.sleep(0.5)
            imagen = img.screenshot()
        except Exception as e:
            log.warning("Registraduría: no se encontró la imagen del CAPTCHA: %s", e)
            continue

        codigo = resolver_captcha(imagen)
        if not codigo:
            log.warning("Registraduría: no se pudo leer el CAPTCHA, se pide uno nuevo")
            continue

        page.locator("#ContentPlaceHolder1_TextBox2").fill(codigo)
        time.sleep(random.uniform(0.5, 1.0))
        page.locator("#ContentPlaceHolder1_Button1").click()
        try:
            page.wait_for_url("**/Respuesta.aspx**", timeout=10000)
            log.info("Registraduría: formulario aceptado (Respuesta.aspx)")
            return True
        except Exception:
            log.warning("Registraduría: sin redirección a Respuesta.aspx (CAPTCHA incorrecto o datos "
                        "inválidos), url=%s", page.url)
    return False


def resolver_captcha(imagen: bytes) -> str:
    """Código del captcha de imagen: 2Captcha (sensible a mayúsculas) y, si falla, IA."""
    try:
        codigo = captcha.resolver_imagen(imagen, case=1).strip()
        if codigo:
            return codigo
    except captcha.CaptchaError as e:
        log.warning("Registraduría: 2Captcha falló (%s), se intenta con IA", e)
    return leer_captcha_con_ia(imagen)


def leer_captcha_con_ia(imagen: bytes) -> str:
    """Respaldo: lectura del captcha con el modelo de visión ('' si no es plausible)."""
    try:
        resp = GenerativeModel().generate_content([{"role": "user", "parts": [
            {"text": _PROMPT_CAPTCHA},
            {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(imagen).decode()}},
        ]}])
        codigo = re.sub(r"[^A-Za-z0-9]", "", (resp.text or "").strip())
    except Exception as e:
        log.warning("Registraduría: la IA no pudo leer el CAPTCHA: %s", e)
        return ""
    return codigo if 3 <= len(codigo) <= 8 else ""


def _generar_y_analizar(page, numero: str) -> dict:
    """En Respuesta.aspx: 'Generar Certificado' y análisis del PDF (o de la pantalla)."""
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(random.uniform(1.0, 1.5))

    pdf = {"bytes": b""}
    emergente = {"page": None}

    def al_responder(response):
        ct = response.headers.get("content-type", "").lower()
        if "application/pdf" in ct or "octet-stream" in ct:
            try:
                cuerpo = response.body()
                if cuerpo and len(cuerpo) > 500:
                    pdf["bytes"] = cuerpo
                    log.info("Registraduría: PDF capturado de la respuesta (%s bytes)", len(cuerpo))
            except Exception:
                pass

    def al_abrir_pestana(popup):
        emergente["page"] = popup
        log.info("Registraduría: nueva pestaña %s", popup.url)

    page.on("response", al_responder)
    page.context.on("page", al_abrir_pestana)

    log.info("Registraduría: generando el certificado")
    ruta = config.tmp_dir() / f"registraduria_{numero}_{datetime.now():%Y%m%d%H%M%S%f}.pdf"
    try:
        with page.expect_download(timeout=ESPERA_DESCARGA_MS) as descarga:
            page.locator("#ContentPlaceHolder1_Button1").click()
        descarga.value.save_as(ruta)
        pdf["bytes"] = ruta.read_bytes()
        log.info("Registraduría: PDF descargado (%s)", descarga.value.suggested_filename)
    except Exception:
        # Sin descarga: el PDF puede llegar como respuesta o abrirse en otra pestaña
        for _ in range(15):
            if pdf["bytes"] or emergente["page"]:
                break
            time.sleep(1)
    finally:
        ruta.unlink(missing_ok=True)
        page.remove_listener("response", al_responder)

    if pdf["bytes"]:
        contenido = pdf["bytes"]
        evidencia = (navegador.guardar_evidencia("registraduria", numero, _png_primera_pagina(contenido))
                     or navegador.captura(page, "registraduria", numero))
        return {"analisis": analizar_pdf(contenido, numero), "evidencia": evidencia,
                "certificado": navegador.guardar_evidencia("registraduria", numero, contenido, "pdf")}

    destino = emergente["page"] or page
    try:
        destino.wait_for_load_state("networkidle", timeout=15000 if emergente["page"] else 8000)
    except Exception:
        pass
    time.sleep(2 if emergente["page"] else 3)
    log.info("Registraduría: no llegó PDF; se analiza la captura de %s",
             "la nueva pestaña" if emergente["page"] else "la página")
    imagen = destino.screenshot(full_page=True)
    return {"analisis": analizar_imagen(imagen, numero),
            "evidencia": navegador.guardar_evidencia("registraduria", numero, imagen)}


def _png_primera_pagina(pdf: bytes) -> bytes:
    """Imagen de la primera página del certificado (evidencia); b'' si falla."""
    try:
        import pymupdf
        with pymupdf.open(stream=pdf, filetype="pdf") as doc:
            return doc[0].get_pixmap(matrix=pymupdf.Matrix(2.0, 2.0)).tobytes("png")
    except Exception as e:
        log.warning("Registraduría: no se pudo convertir el PDF en imagen: %s", e)
        return b""


def veredicto_por_texto(texto: str, numero_documento: str) -> str:
    """Decide con el texto del PDF (sin IA) leyendo el campo 'Estado:'.
    El valor puede venir en la misma línea o en la siguiente (columnas del PDF).
    Devuelve '' si el texto no permite decidir."""
    if not (texto or "").strip() or not vd.documento_presente(texto, numero_documento):
        return ""
    lineas = [l for l in (vd.normalizar(l) for l in texto.splitlines()) if l]
    for i, linea in enumerate(lineas):
        m = re.match(r"ESTADO\s*:\s*(.*)$", linea)
        if not m:
            continue
        estado = m.group(1).strip() or (lineas[i + 1] if i + 1 < len(lineas) else "")
        if not estado:
            return ""
        if estado == "VIGENTE":
            return vd.formatear(vd.LIMPIO, "La Registraduría certifica que la cédula está VIGENTE.")
        return vd.formatear(vd.HALLAZGO, f"La Registraduría reporta la cédula con estado: {estado}.")
    return ""


def analizar_pdf(contenido: bytes, numero_documento: str) -> str:
    """Estado del certificado: primero con el texto del PDF; si no decide, el PDF va a la IA."""
    try:
        import pymupdf
        with pymupdf.open(stream=contenido, filetype="pdf") as doc:
            texto = "\n".join(p.get_text() for p in doc)
        decidido = veredicto_por_texto(texto, numero_documento)
        if decidido:
            return decidido
    except Exception as e:
        log.warning("Registraduría: no se pudo leer el texto del PDF: %s", e)
    return vd.con_llm(GenerativeModel(), [{"role": "user", "parts": [
        {"text": _PROMPT.format(doc=numero_documento)},
        {"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(contenido).decode()}},
    ]}])


def analizar_imagen(imagen: bytes, numero_documento: str) -> str:
    """Análisis con visión de una captura del certificado (exige veredicto)."""
    return vd.con_llm(GenerativeModel(), [{"role": "user", "parts": [
        {"text": _PROMPT.format(doc=numero_documento)},
        {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(imagen).decode()}},
    ]}])
