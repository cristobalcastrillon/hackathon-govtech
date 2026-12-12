"""
Rama Judicial – procesos judiciales por nombre o razón social.

Usa la API pública que llama el portal consultaprocesos.ramajudicial.gov.co. La API
no distingue mayúsculas ni el orden de las palabras y entrega 20 procesos por
página; el total real está en paginacion.cantidadRegistros.

Si hay más de 1.000 coincidencias la API responde 400 ("más de mil registros") y
NO entrega resultados: la consulta queda como no completada (error +
requiere_mas_datos=True), nunca como limpia.
"""
from __future__ import annotations

import logging
import time
from urllib.parse import urlencode

import requests

from .. import navegador
from .base import vacio

log = logging.getLogger(__name__)

PORTAL_URL = "https://consultaprocesos.ramajudicial.gov.co/Procesos/NombreRazonSocial"
PROC_URL = "https://consultaprocesos.ramajudicial.gov.co:448/api/v2/Procesos/Consulta/NombreRazonSocial"
MAX_REGISTROS = 20
_PAUSA_503 = 3   # segundos antes de repetir una consulta que respondió 503

MSG_DEMASIADOS = ("Demasiados resultados (más de 1.000) en la Rama Judicial: la consulta "
                  "no se completó; se requiere el nombre completo (nombres y apellidos) "
                  "o un criterio más específico (departamento/ciudad).")

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36")

_FETCH_JS = """async (u) => {
    try {
        const r = await fetch(u, {headers: {'Accept':'application/json'}});
        const t = await r.text();
        let d = null; try { d = JSON.parse(t); } catch(e) {}
        return {status: r.status, data: d, text: t.slice(0, 300)};
    } catch(e) {
        return {status: 0, error: e.toString()};
    }
}"""


class RamaJudicialError(RuntimeError):
    """La consulta a la Rama Judicial NO se completó: el resultado no es 'sin procesos'."""

    def __init__(self, mensaje: str, status: int | None = None):
        super().__init__(mensaje)
        self.status = status


class DemasiadosResultados(RamaJudicialError):
    """La Rama Judicial rechaza la consulta porque hay más de 1.000 coincidencias."""


def _interpretar_respuesta(status: int, data, texto: str = "") -> dict:
    """Convierte (status HTTP, cuerpo) en el dict de la API o lanza RamaJudicialError."""
    msg = ""
    if isinstance(data, dict):
        msg = str(data.get("Message") or data.get("message") or "")
    low = (msg or texto or "").lower()
    if status == 400 and ("mil registros" in low or "1000" in low or "1.000" in low):
        raise DemasiadosResultados(MSG_DEMASIADOS)
    if status != 200:
        detalle = f": {msg[:150]}" if msg else ""
        raise RamaJudicialError(f"La API de la Rama Judicial respondió {status}{detalle}", status)
    if not isinstance(data, dict):
        raise RamaJudicialError("La API de la Rama Judicial devolvió una respuesta que no es JSON")
    if not isinstance(data.get("procesos"), list):
        raise RamaJudicialError("La API de la Rama Judicial devolvió una estructura inesperada (sin 'procesos')")
    return data


def _consulta_directa(params: dict) -> dict:
    """Llamada HTTP directa (la API responde sin cookies de navegador; verificado 2026-10)."""
    try:
        r = requests.get(PROC_URL, params=params, timeout=45,
                         headers={"Accept": "application/json", "User-Agent": _UA,
                                  "Origin": "https://consultaprocesos.ramajudicial.gov.co",
                                  "Referer": "https://consultaprocesos.ramajudicial.gov.co/"})
    except requests.Timeout:
        raise RamaJudicialError("La API de la Rama Judicial no respondió a tiempo")
    except requests.RequestException as e:
        raise RamaJudicialError(f"No se pudo conectar con la API de la Rama Judicial: {type(e).__name__}")
    try:
        data = r.json()
    except ValueError:
        data = None
    return _interpretar_respuesta(r.status_code, data, r.text[:300])


def _consulta_navegador(api_full: str) -> dict:
    """Respaldo: misma llamada con fetch() desde un Chromium con el portal cargado (cookies/WAF)."""
    with navegador.abrir_pagina(user_agent=_UA) as page:
        page.goto(PORTAL_URL, wait_until="networkidle", timeout=30000)
        res = page.evaluate(_FETCH_JS, api_full)
    if not res:
        raise RamaJudicialError("La consulta a la Rama Judicial desde el navegador no devolvió respuesta")
    if res.get("status", 0) == 0:
        raise RamaJudicialError(
            f"No se pudo conectar con la API de la Rama Judicial: {str(res.get('error', ''))[:150]}")
    return _interpretar_respuesta(res["status"], res.get("data"), res.get("text", ""))


def buscar_procesos_api(nombre: str, tipo_persona: str = "nat", cod_despacho: str = "",
                        pagina: int = 1) -> dict:
    """Procesos por nombre/razón social: {"procesos": [...], "paginacion": {...}, ...}.

    tipo_persona: "nat" (natural) o "jur" (jurídica). Lanza DemasiadosResultados
    (más de 1.000 coincidencias), RamaJudicialError (HTTP != 200, timeout, respuesta
    no JSON o sin "procesos") o ValueError (nombre vacío).
    """
    nombre = " ".join(str(nombre or "").split())
    if not nombre:
        raise ValueError("El nombre para consultar la Rama Judicial está vacío")
    params = {"nombre": nombre, "tipoPersona": tipo_persona, "SoloActivos": "false",
              "pagina": str(pagina)}
    if cod_despacho:
        params["codificacionDespacho"] = cod_despacho

    try:
        try:
            return _consulta_directa(params)
        except RamaJudicialError as e:
            # IIS responde 503 "The service is unavailable." al instante cuando está
            # saturado; un segundo intento suele responder (verificado 2026-12)
            if e.status != 503:
                raise
            log.info("Rama Judicial: servicio no disponible (503); se reintenta")
            time.sleep(_PAUSA_503)
            return _consulta_directa(params)
    except DemasiadosResultados:
        raise
    except RamaJudicialError as e_directa:
        # Posible bloqueo (WAF/cookies): reintentar desde un navegador real
        log.info("Rama Judicial: falló la consulta directa (%s); se reintenta con navegador", e_directa)
        try:
            return _consulta_navegador(f"{PROC_URL}?{urlencode(params)}")
        except DemasiadosResultados:
            raise
        except Exception as e_nav:
            raise RamaJudicialError(f"{e_directa} (reintento con navegador: {e_nav})") from e_nav


def consultar(datos: dict) -> dict:
    """Procesos judiciales a nombre de la persona (o razón social si el documento es NIT)."""
    tipo_persona = "jur" if datos.get("tipo_documento") == "NIT" else "nat"
    try:
        data = buscar_procesos_api(datos.get("nombre", ""), tipo_persona)
    except (RamaJudicialError, ValueError) as e:
        return vacio(error=f"No se pudo consultar la Rama Judicial: {e}",
                     requiere_mas_datos=isinstance(e, DemasiadosResultados))
    procesos = data.get("procesos") or []
    total = int((data.get("paginacion") or {}).get("cantidadRegistros") or len(procesos))
    return {"encontrados": total, "registros": procesos[:MAX_REGISTROS]}
