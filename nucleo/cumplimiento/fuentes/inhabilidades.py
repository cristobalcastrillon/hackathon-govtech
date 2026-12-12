"""
Policía Nacional: consulta de inhabilidades por delitos sexuales contra menores
de edad (Ley 1918 de 2018).

Formulario con tipo y número de documento, fecha de expedición, empresa
consultante y NIT, y reCAPTCHA v2. Se resuelve el captcha con 2Captcha, se envía
el formulario y la captura del resultado se interpreta con la IA (visión), que
debe responder con la línea de veredicto.

    consultar(datos)                    contrato de fuente (ver fuentes/base.py)
    interpretar_captura(png, numero)    veredicto a partir de la captura del resultado

La empresa consultante se puede cambiar con INHABILIDADES_EMPRESA e
INHABILIDADES_NIT (formato 123456789-0, como lo exige el portal).
"""
from __future__ import annotations

import base64
import logging
import time

from .. import captcha, config, navegador
from .. import veredicto as vd
from ..llm import GenerativeModel
from .base import resultado_bot, vacio

log = logging.getLogger(__name__)

URL_BASE = "https://inhabilidades.policia.gov.co:8080"
FUENTE = "Inhabilidades (Ley 1918 de 2018)"
SITEKEY = "6LflZLwUAAAAAP6-I_SuqVa1YDSTqfMyk43peb_M"  # el de la página tiene prioridad
MAX_INTENTOS = 3
PAUSA_REINTENTO = 2

# Empresa consultante (la exige el portal)
NOMBRE_EMPRESA = "Control & Risk"
NIT_EMPRESA = "901928149-0"

# Valores de #tipo (verificados en el portal: CC, CX, PA)
TIPOS_PORTAL = {"CC": "CC", "CE": "CX", "PA": "PA"}


def tipo_portal(tipo_documento: str) -> str:
    """Código del tipo de documento en el formulario del portal (CE → CX)."""
    tipo = (tipo_documento or "CC").upper()
    return TIPOS_PORTAL.get(tipo, tipo)


def clave_faltante() -> str:
    """Nombre de la primera clave obligatoria que falta ('' si están todas)."""
    for nombre in ("TWOCAPTCHA_API_KEY", "OPENAI_API_KEY"):
        if not config.clave(nombre):
            return nombre
    return ""


def consultar(datos: dict) -> dict:
    falta = clave_faltante()
    if falta:
        return vacio(error=f"No se pudo consultar {FUENTE}: {falta} no configurada")

    tipo = tipo_portal(datos.get("tipo_documento", "CC"))
    numero = datos["numero_documento"]
    fecha = datos["fecha_expedicion"]
    motivo, evidencia = "", ""
    for intento in range(1, MAX_INTENTOS + 1):
        log.info("Inhabilidades: intento %s/%s", intento, MAX_INTENTOS)
        try:
            r = _intento(tipo, numero, fecha)
        except Exception as e:
            log.warning("Inhabilidades: error en el intento %s: %s", intento, e)
            motivo = f"error en el portal ({e})"
            time.sleep(PAUSA_REINTENTO)
            continue
        if r.get("captura"):
            return resultado_bot(FUENTE, interpretar_captura(r["captura"], numero), r.get("evidencia", ""))
        motivo = r.get("error") or "el portal no devolvió resultado"
        evidencia = r.get("evidencia") or evidencia
        log.warning("Inhabilidades: intento %s fallido: %s", intento, motivo)
        time.sleep(PAUSA_REINTENTO)
    return vacio(error=f"No se pudo consultar {FUENTE}: {motivo[:300]} (tras {MAX_INTENTOS} intentos)",
                 **({"evidencia": evidencia} if evidencia else {}))


def _intento(tipo: str, numero: str, fecha: str) -> dict:
    """Un intento completo: llenar el formulario, CAPTCHA, enviar y capturar el resultado.

    Devuelve {"captura": png, "evidencia"} o {"error", "evidencia"?}.
    """
    with navegador.abrir_pagina("chromium", viewport={"width": 1280, "height": 1024}) as page:
        log.info("Inhabilidades: abriendo el portal")
        page.goto(URL_BASE, timeout=30000)
        time.sleep(5)

        page.select_option("#tipo", tipo)
        page.fill("#nuip", numero)
        page.fill("#fechaExpNuip", fecha)
        page.fill("#nombreEmpresa", config.clave("INHABILIDADES_EMPRESA") or NOMBRE_EMPRESA)
        page.fill("#nitEmpresa", config.clave("INHABILIDADES_NIT") or NIT_EMPRESA)
        # Aceptar términos por JS: la <label> intercepta el clic sobre la casilla
        page.evaluate("""() => {
            const cb = document.getElementById('cbCondiciones');
            if (cb && !cb.checked) {
                cb.checked = true;
                cb.dispatchEvent(new Event('change', {bubbles: true}));
                cb.dispatchEvent(new Event('click', {bubbles: true}));
            }
        }""")

        try:
            sitekey = page.get_attribute(".g-recaptcha", "data-sitekey", timeout=5000) or SITEKEY
        except Exception:
            sitekey = SITEKEY
        try:
            token = captcha.token_recaptcha(sitekey, URL_BASE)
        except captcha.CaptchaError as e:
            return {"error": f"no se pudo resolver el CAPTCHA ({e})"}
        captcha.inyectar_token(page, token)

        log.info("Inhabilidades: enviando el formulario")
        captcha.forzar_submit(page, "form")
        try:
            page.wait_for_load_state("networkidle", timeout=40000)
        except Exception:
            pass
        time.sleep(6)  # el JS del portal termina de pintar el resultado
        page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")
        time.sleep(1)

        png = page.screenshot(full_page=True, type="png")
        evidencia = navegador.guardar_evidencia("inhabilidades", numero, png)
        if formulario_devuelto(page):
            return {"error": "el portal devolvió el formulario sin resultado (CAPTCHA rechazado)",
                    "evidencia": evidencia}
        return {"captura": png, "evidencia": evidencia}


def formulario_devuelto(page) -> bool:
    """El portal volvió a mostrar el formulario (casilla de términos) y no hay
    bloque de resultado (#res, el que imprime el botón #btnPrint del portal)."""
    try:
        return page.locator("#res").count() == 0 and page.locator("#cbCondiciones").count() > 0
    except Exception:
        return False


def interpretar_captura(captura: bytes, numero_documento: str) -> str:
    """Lee con visión la captura del resultado y exige la línea de veredicto."""
    prompt = (
        f"Captura del portal de consulta de inhabilidades de la Policía Nacional de Colombia "
        f"(Ley 1918 de 2018), documento {numero_documento}. "
        f"LIMPIO solo si la página muestra el resultado de la consulta para ese documento e indica "
        f"explícitamente que NO registra inhabilidades. HALLAZGO si indica que SÍ registra. "
        f"INDETERMINADO si se ve el formulario, un captcha sin resolver, un mensaje de error o "
        f"'los datos no coinciden'."
    )
    return vd.con_llm(GenerativeModel(), [{
        "role": "user",
        "parts": [
            {"text": prompt},
            {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(captura).decode()}},
        ],
    }])
