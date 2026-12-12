"""
Policía Nacional: consulta de antecedentes judiciales.

Portal JSF/PrimeFaces con reCAPTCHA v2. Hay que aceptar los términos de uso,
elegir el tipo de documento, escribir el número, resolver el captcha con
2Captcha y leer el texto que devuelve el formulario. El veredicto sale de la
frase oficial; la IA solo interviene si el texto no la trae (o para resumir un
hallazgo).

    consultar(datos)                      contrato de fuente (ver fuentes/base.py)
    evaluar_pagina(error, texto, numero)  análisis de la página de resultado
    analizar_texto(texto, numero)         veredicto a partir del texto del resultado
"""
from __future__ import annotations

import logging
import random
import re
import time

from .. import captcha, config, navegador
from .. import veredicto as vd
from ..llm import GenerativeModel
from .base import resultado_bot, vacio

log = logging.getLogger(__name__)

URL = "https://antecedentes.policia.gov.co:7005/WebJudicial/antecedentes.xhtml"
FUENTE = "la Policía Nacional"
MAX_INTENTOS = 3          # intentos completos (navegador nuevo) si el captcha falla
PAUSA_REINTENTO = 2       # segundos entre intentos
ESPERA_RESULTADO = 10     # segundos para la respuesta AJAX del portal

# Valores de #cedulaTipo (verificados en el portal: cc, cx, pa, dp)
TIPOS_PORTAL = {"CC": "cc", "CE": "cx", "PA": "pa"}

FRASE_LIMPIO = "NO TIENE ASUNTOS PENDIENTES CON LAS AUTORIDADES JUDICIALES"
# "TIENE ASUNTOS PENDIENTES" que no vaya precedido de "NO "
_HALLAZGO_RE = re.compile(r"(?<!NO )TIENE ASUNTOS PENDIENTES")
# Textos de la página de términos de uso: si vuelven a salir, el portal rechazó el captcha
_TEXTOS_TERMINOS = ("El uso de esta página obliga", "Acepto")


def tipo_portal(tipo_documento: str) -> str:
    """Código del tipo de documento en el formulario del portal (CE → cx)."""
    tipo = (tipo_documento or "CC").upper()
    return TIPOS_PORTAL.get(tipo, tipo.lower())


def clave_faltante() -> str:
    """Nombre de la primera clave obligatoria que falta ('' si están todas).
    OpenAI no es obligatoria: el veredicto sale de la frase oficial del certificado y la
    IA solo se usa si esa frase no aparece (sin IA ese caso queda como no consultada)."""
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
    motivo, evidencia = "", ""
    for intento in range(1, MAX_INTENTOS + 1):
        log.info("Policía: intento %s/%s", intento, MAX_INTENTOS)
        try:
            r = _intento(tipo, numero)
        except Exception as e:
            log.warning("Policía: error en el intento %s: %s", intento, e)
            motivo = f"error en el portal ({e})"
            time.sleep(PAUSA_REINTENTO)
            continue
        if r.get("captcha_fallido"):
            log.warning("Policía: CAPTCHA no resuelto o rechazado en el intento %s", intento)
            motivo = "no se pudo resolver el CAPTCHA del portal"
            evidencia = r.get("evidencia") or evidencia
            time.sleep(PAUSA_REINTENTO)
            continue
        return resultado_bot(FUENTE, r.get("analisis", ""), r.get("evidencia", ""))
    return resultado_bot(FUENTE, vd.formatear(
        vd.INDETERMINADO, f"{motivo or 'sin respuesta del portal'} tras {MAX_INTENTOS} intentos."), evidencia)


def _intento(tipo: str, numero: str) -> dict:
    """Un intento completo al portal.

    Devuelve {"captcha_fallido": True, "evidencia"} o {"analisis", "evidencia"}.
    """
    with navegador.abrir_pagina("chromium") as page:
        log.info("Policía: abriendo el portal")
        page.goto(URL, timeout=60000)

        # Términos de uso (el portal redirige a index.xhtml antes del formulario)
        time.sleep(random.uniform(1.0, 2.0))
        try:
            page.locator("label[for='aceptaOption:0']").click()
            time.sleep(random.uniform(0.5, 1.0))
            page.locator("#continuarBtn").click()
        except Exception as e:
            log.info("Policía: no se mostraron los términos de uso (%s)", e)

        time.sleep(random.uniform(1.0, 2.0))
        try:
            page.locator("#cedulaTipo").select_option(value=tipo)
        except Exception:
            time.sleep(5)
            page.locator("#cedulaTipo").select_option(value=tipo)

        time.sleep(random.uniform(0.5, 1.0))
        page.locator("#cedulaInput").fill("")
        page.locator("#cedulaInput").type(numero, delay=random.randint(50, 130))

        time.sleep(random.uniform(1.0, 1.5))
        if not captcha.resolver_recaptcha(page):
            return {"captcha_fallido": True, "evidencia": navegador.captura(page, "policia", numero)}

        # Consultar: habilitar el botón y enviar (con alternativas)
        time.sleep(1.5)
        page.evaluate("""() => {
            document.querySelectorAll('button[type="submit"][disabled], button[disabled]').forEach(b => {
                b.disabled = false; b.removeAttribute('disabled');
            });
        }""")
        time.sleep(0.5)
        try:
            page.locator("form#formAntecedentes button[type='submit']").click(force=True)
        except Exception:
            try:
                page.locator('button[id*="j_idt"]').last.click(force=True)
            except Exception:
                captcha.forzar_submit(page, "form#formAntecedentes")

        log.info("Policía: esperando el resultado del portal")
        time.sleep(ESPERA_RESULTADO)

        texto_error = ""
        errores = page.locator(".ui-messages-error")
        if errores.count() > 0:
            try:
                texto_error = errores.inner_text()
            except Exception:
                pass
        texto = ""
        if not texto_error.strip():
            try:
                form = page.locator("form#formAntecedentes")
                texto = form.inner_text() if form.count() > 0 else page.inner_text("body")
            except Exception as e:
                return {"analisis": vd.formatear(vd.INDETERMINADO, f"Error extrayendo el resultado: {e}"),
                        "evidencia": navegador.captura(page, "policia", numero)}

        analisis = evaluar_pagina(texto_error, texto, numero)
        if analisis is None:
            return {"captcha_fallido": True}
        return {"analisis": analisis, "evidencia": navegador.captura(page, "policia", numero)}


def evaluar_pagina(texto_error: str, texto: str, numero_documento: str) -> str | None:
    """Análisis de la página tras consultar.

    None si el portal volvió a los términos de uso (captcha rechazado: reintentar).
    """
    if (texto_error or "").strip():
        return vd.formatear(vd.INDETERMINADO, f"Error de validación del portal: {texto_error.strip()}")
    if any(t in (texto or "") for t in _TEXTOS_TERMINOS):
        return None
    return analizar_texto(texto, numero_documento)


def analizar_texto(texto: str, numero_documento: str) -> str:
    """Veredicto del texto de resultado: frase oficial primero; la IA solo si no aparece."""
    if not (texto or "").strip():
        return vd.formatear(vd.INDETERMINADO, "No se pudo extraer texto de la página de la Policía.")
    if not vd.documento_presente(texto, numero_documento):
        return vd.formatear(vd.INDETERMINADO, "La página de resultado no muestra el documento consultado.")

    # La frase de "limpio" también aparece CITADA en un párrafo legal de todas las
    # páginas de resultado: se busca solo fuera de comillas.
    t = vd.normalizar(vd.sin_citas(texto))
    if FRASE_LIMPIO in t:
        return vd.formatear(vd.LIMPIO, "La Policía Nacional informa: NO TIENE ASUNTOS PENDIENTES CON "
                                       "LAS AUTORIDADES JUDICIALES.")

    prompt = f"""Analiza el siguiente texto del portal de antecedentes de la POLICÍA NACIONAL de Colombia.
El documento consultado es: {numero_documento}

Indica CLARAMENTE si la persona tiene o no asuntos pendientes con las autoridades judiciales.
Si tiene, detalla brevemente qué tipo de asunto pendiente.
Responde en máximo 3 líneas con el resultado concreto.

TEXTO DE LA PÁGINA:
{texto[:3000]}"""
    if _HALLAZGO_RE.search(t):
        return vd.con_veredicto_fijo(GenerativeModel(), prompt, vd.HALLAZGO,
                                     "La Policía Nacional informa que TIENE ASUNTOS PENDIENTES con las "
                                     "autoridades judiciales.")
    return vd.con_llm(GenerativeModel(), prompt)
