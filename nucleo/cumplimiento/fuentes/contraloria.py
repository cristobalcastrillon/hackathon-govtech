"""
Contraloría General de la República: certificado de antecedentes fiscales de
persona natural (Boletín de Responsables Fiscales).

Portal ASP.NET con reCAPTCHA v2. Se llena el formulario, se resuelve el captcha
con 2Captcha y el portal responde descargando el certificado en PDF. El
veredicto sale de la frase oficial del certificado; la IA solo interviene si el
texto no la trae (o para resumir un hallazgo).

    consultar(datos)                 contrato de fuente (ver fuentes/base.py)
    analizar_pdf(contenido, numero)  veredicto a partir del PDF del certificado
    analizar_texto(texto, numero)    veredicto a partir del texto del certificado
"""
from __future__ import annotations

import io
import logging
import random
import time
from datetime import datetime

from .. import captcha, config, navegador
from .. import veredicto as vd
from ..llm import GenerativeModel
from .base import resultado_bot, vacio

log = logging.getLogger(__name__)

URL = "https://cfiscal.contraloria.gov.co/certificados/certificadopersonanatural.aspx"
FUENTE = "la Contraloría"
MAX_INTENTOS = 3          # intentos completos (navegador nuevo) si el captcha falla
PAUSA_REINTENTO = 2       # segundos entre intentos
ESPERA_DESCARGA_MS = 60000

# Valores de #ddlTipoDocumento (verificados en el portal: coinciden con nuestros códigos)
TIPOS_PORTAL = {"CC": "CC", "CE": "CE", "TI": "TI", "PA": "PA", "PEP": "PEP", "PPT": "PPT"}

FRASE_LIMPIO = "NO SE ENCUENTRA REPORTADO COMO RESPONSABLE FISCAL"
FRASE_HALLAZGO = "SE ENCUENTRA REPORTADO COMO RESPONSABLE FISCAL"


def tipo_portal(tipo_documento: str) -> str:
    """Código del tipo de documento en el formulario del portal."""
    tipo = (tipo_documento or "CC").upper()
    return TIPOS_PORTAL.get(tipo, tipo)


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
        log.info("Contraloría: intento %s/%s", intento, MAX_INTENTOS)
        try:
            r = _intento(tipo, numero)
        except Exception as e:
            log.warning("Contraloría: error en el intento %s: %s", intento, e)
            motivo = f"error en el portal ({e})"
            time.sleep(PAUSA_REINTENTO)
            continue
        if r.get("captcha_fallido"):
            log.warning("Contraloría: CAPTCHA no resuelto en el intento %s", intento)
            motivo = "no se pudo resolver el CAPTCHA del portal"
            evidencia = r.get("evidencia") or evidencia
            time.sleep(PAUSA_REINTENTO)
            continue
        res = resultado_bot(FUENTE, r.get("analisis", ""), r.get("evidencia", ""))
        if r.get("certificado"):
            res["certificado"] = r["certificado"]
        return res
    return resultado_bot(FUENTE, vd.formatear(
        vd.INDETERMINADO, f"{motivo or 'sin respuesta del portal'} tras {MAX_INTENTOS} intentos."), evidencia)


def _intento(tipo: str, numero: str) -> dict:
    """Un intento completo: navegar → llenar → CAPTCHA → descargar y analizar el PDF.

    Devuelve {"captcha_fallido": True, "evidencia"} o
    {"analisis", "evidencia", "certificado"}.
    """
    with navegador.abrir_pagina("chromium") as page:
        log.info("Contraloría: abriendo el portal")
        page.goto(URL, timeout=60000)

        time.sleep(random.uniform(1.0, 2.5))
        page.locator("#ddlTipoDocumento").select_option(value=tipo)
        time.sleep(random.uniform(0.8, 1.5))
        page.locator("#txtNumeroDocumento").fill("")
        page.locator("#txtNumeroDocumento").type(numero, delay=random.randint(50, 130))

        time.sleep(random.uniform(1.0, 1.5))
        if not captcha.resolver_recaptcha(page):
            return {"captcha_fallido": True, "evidencia": navegador.captura(page, "contraloria", numero)}

        time.sleep(3)
        try:
            pdf = _descargar_certificado(page, numero)
        except Exception as e:
            log.warning("Contraloría: no se obtuvo el certificado: %s", e)
            return {"analisis": vd.formatear(vd.INDETERMINADO, f"Error al generar el certificado: {e}"),
                    "evidencia": navegador.captura(page, "contraloria", numero)}

        log.info("Contraloría: certificado descargado (%s bytes)", len(pdf))
        evidencia = (navegador.guardar_evidencia("contraloria", numero, _png_primera_pagina(pdf))
                     or navegador.captura(page, "contraloria", numero))
        return {"analisis": analizar_pdf(pdf, numero), "evidencia": evidencia,
                "certificado": navegador.guardar_evidencia("contraloria", numero, pdf, "pdf")}


def _descargar_certificado(page, numero: str) -> bytes:
    """Envía el formulario y devuelve el PDF descargado (prueba tres formas de envío)."""
    page.evaluate("""() => {
        document.querySelectorAll('input[type="submit"], button').forEach(b => {
            b.disabled = false; b.removeAttribute('disabled');
        });
    }""")
    time.sleep(1)
    estrategias = (
        ("clic en Buscar", lambda: page.locator("#btnBuscar").click(force=True)),
        ("envío del formulario", lambda: captcha.forzar_submit(page)),
        ("__doPostBack", lambda: page.evaluate("__doPostBack('ctl00$MainContent$btnBuscar', '')")),
    )
    ruta = config.tmp_dir() / f"contraloria_{numero}_{datetime.now():%Y%m%d%H%M%S%f}.pdf"
    for nombre, enviar in estrategias:
        try:
            with page.expect_download(timeout=ESPERA_DESCARGA_MS) as descarga:
                enviar()
            descarga.value.save_as(ruta)
            return ruta.read_bytes()
        except Exception as e:
            log.warning("Contraloría: la descarga con %s falló: %s", nombre, e)
        finally:
            ruta.unlink(missing_ok=True)
    raise RuntimeError("no se pudo descargar el PDF con ninguna estrategia")


def _png_primera_pagina(pdf: bytes) -> bytes:
    """Imagen de la primera página del certificado (evidencia); b'' si falla."""
    try:
        import pymupdf
        with pymupdf.open(stream=pdf, filetype="pdf") as doc:
            return doc[0].get_pixmap(matrix=pymupdf.Matrix(2.0, 2.0)).tobytes("png")
    except Exception as e:
        log.warning("Contraloría: no se pudo convertir el PDF en imagen: %s", e)
        return b""


def analizar_pdf(contenido: bytes, numero_documento: str) -> str:
    """Extrae el texto del PDF del certificado y devuelve el análisis con veredicto."""
    try:
        from PyPDF2 import PdfReader
        reader = PdfReader(io.BytesIO(contenido))
        texto = "\n".join(p.extract_text() or "" for p in reader.pages)
    except Exception as e:
        return vd.formatear(vd.INDETERMINADO, f"Error leyendo el PDF de la Contraloría: {e}")
    return analizar_texto(texto, numero_documento)


def analizar_texto(texto: str, numero_documento: str) -> str:
    """Veredicto del certificado: frase oficial primero; la IA solo si no aparece."""
    if not (texto or "").strip():
        return vd.formatear(vd.INDETERMINADO, "El PDF de la Contraloría está vacío o no se pudo leer.")
    if not vd.documento_presente(texto, numero_documento):
        return vd.formatear(vd.INDETERMINADO, "El certificado descargado no muestra el documento consultado.")

    t = vd.normalizar(texto)
    if FRASE_LIMPIO in t:
        return vd.formatear(vd.LIMPIO, "El certificado de la Contraloría indica: NO SE ENCUENTRA "
                                       "REPORTADO COMO RESPONSABLE FISCAL.")

    prompt = f"""Analiza el siguiente texto extraído del certificado de la Contraloría General de la República de Colombia.
El documento consultado es: {numero_documento}

Ignora las secciones de ADVERTENCIA y NOTA que son texto legal estándar.
Indica CLARAMENTE si la persona:
1. NO se encuentra reportada en el Boletín de Responsables Fiscales (resultado limpio)
2. SÍ se encuentra reportada (indicar detalles: entidad, proceso, valor si aparece)

Responde en máximo 3 líneas con el resultado concreto.

TEXTO DEL CERTIFICADO:
{texto[:3000]}"""
    if FRASE_HALLAZGO in t:
        return vd.con_veredicto_fijo(GenerativeModel(), prompt, vd.HALLAZGO,
                                     "El certificado indica que SÍ se encuentra reportado como responsable fiscal.")
    return vd.con_llm(GenerativeModel(), prompt)
