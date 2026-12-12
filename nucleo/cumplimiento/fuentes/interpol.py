"""
Interpol – notificaciones públicas Rojas, Amarillas y del Consejo de Seguridad de la ONU.

La API pública (ws-public.interpol.int) está detrás de Akamai: responde 403 a
requests/curl, a proxies de centros de datos y a Chromium headless. Desde un
Firefox que primero carga www.interpol.int sí responde, así que todas las
llamadas se hacen con fetch() dentro de esa página.

La API busca por palabra dentro de cada campo (name = apellidos, forename =
nombres) y rechaza con 400 los parámetros vacíos. Como no sabemos qué palabras
del nombre recibido son apellidos, se consulta `name=<palabra>` por cada
palabra y se filtra localmente: una notificación coincide si comparte al menos
un apellido Y un nombre con la persona buscada.

Las coincidencias "parcial" (comparten un nombre y un apellido pero ambos tienen
otras palabras distintas: homónimo casi seguro) no cuentan como hallazgo; solo
se informa cuántas hubo en `homonimos_parciales`.

Si alguna consulta no se completa se lanza InterpolNoDisponible: nunca se
devuelve "0 resultados" sin haber consultado de verdad.
"""
from __future__ import annotations

import json
import logging
import re
import time
import unicodedata

from .. import navegador
from .base import vacio

log = logging.getLogger(__name__)

PAGE_URL = "https://www.interpol.int/How-we-work/Notices/Red-Notices/View-Red-Notices"
API_BASE = "https://ws-public.interpol.int/notices/v1/"

# tipo -> (ruta API, etiqueta, ruta de la ficha pública en www.interpol.int)
TIPOS = {
    "RED":    ("red",        "Roja (buscado internacional)",    "Red-Notices/View-Red-Notices"),
    "YELLOW": ("yellow",     "Amarilla (persona desaparecida)", "Yellow-Notices/View-Yellow-Notices"),
    "UN":     ("un/persons", "ONU (Consejo de Seguridad)",      "UN-Security-Council-Notices/View-UN-Security-Council-Notices"),
}

POR_PAGINA = 160   # máximo que acepta la API
MAX_PAGINAS = 5    # por palabra y tipo; si hay más, se refina con los nombres
MAX_REGISTROS = 20

_PARTICULAS = {"DE", "DEL", "LA", "LAS", "LOS", "Y", "E", "DA", "DAS", "DO", "DOS", "DI", "VAN", "VON"}

_FETCH_JS = """async (urls) => {
  const out = [];
  for (const u of urls) {
    try {
      const r = await fetch(u, {headers: {'Accept': 'application/json'}});
      out.push({url: u, status: r.status, body: await r.text()});
    } catch (e) {
      out.push({url: u, status: 0, body: String(e)});
    }
  }
  return out;
}"""


class InterpolNoDisponible(Exception):
    """No se pudo completar la consulta: el resultado NO es 'limpio'."""


def _normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"[^A-Z0-9]+", " ", texto.upper()).strip()


def _palabras(texto):
    return [p for p in _normalizar(texto).split() if p not in _PARTICULAS and len(p) >= 2]


def _url(tipo, apellido, pagina, nombre=None):
    url = f"{API_BASE}{TIPOS[tipo][0]}?name={apellido}&resultPerPage={POR_PAGINA}&page={pagina}"
    return url + (f"&forename={nombre}" if nombre else "")


def _consultar_api(page, urls):
    """fetch() de cada URL dentro de la página de Interpol, con un reintento."""
    respuestas, ultimo_estado = {}, {}
    pendientes = list(urls)
    for intento in range(2):
        if not pendientes:
            break
        if intento:
            time.sleep(2)
        for r in page.evaluate(_FETCH_JS, pendientes):
            ultimo_estado[r["url"]] = r["status"]
            if r["status"] == 200:
                try:
                    data = json.loads(r["body"])
                except ValueError:
                    continue
                if isinstance(data, dict) and "total" in data:
                    respuestas[r["url"]] = data
        pendientes = [u for u in pendientes if u not in respuestas]
    if pendientes:
        estados = sorted({str(ultimo_estado.get(u)) for u in pendientes})
        raise InterpolNoDisponible(
            f"la API no respondió a {len(pendientes)} de {len(urls)} consultas (HTTP {', '.join(estados)})")
    return respuestas


def _coincidencia(notice, buscadas):
    """Nivel de coincidencia de una notificación con las palabras buscadas, o None."""
    apellidos = set(_palabras(notice.get("name")))
    nombres = set(_palabras(notice.get("forename")))
    if not apellidos & buscadas:
        return None
    if not nombres:
        # Sin nombres de pila: exigir que todos sus apellidos estén en lo buscado
        return "parcial" if apellidos <= buscadas else None
    if len(buscadas) == 1:
        return "alta"  # búsqueda de una sola palabra: se reporta todo lo que la contenga
    if not nombres & buscadas:
        return None
    todas = apellidos | nombres
    if todas == buscadas:
        return "exacta"
    if todas <= buscadas or buscadas <= todas:
        return "alta"
    return "parcial"


def _registro(tipo, notice, nivel):
    eid = notice.get("entity_id") or ""
    ficha = f"https://www.interpol.int/How-we-work/Notices/{TIPOS[tipo][2]}#{eid.replace('/', '-')}"
    return {
        "nombre": f"{notice.get('forename') or ''} {notice.get('name') or ''}".strip(),
        "notificacion": TIPOS[tipo][1],
        "coincidencia": nivel,
        "nacionalidad": ", ".join(notice.get("nationalities") or []),
        "fecha_nacimiento": notice.get("date_of_birth") or "",
        "id_interpol": eid,
        "url": ficha if eid else "",
    }


def _buscar_en_pagina(page, buscadas):
    """Recorre las tres categorías por cada palabra buscada y devuelve las coincidencias."""
    hallazgos, vistos = [], set()
    # (tipo, apellido, página, nombre opcional para refinar)
    pendientes = [(t, w, 1, None) for t in TIPOS for w in sorted(buscadas)]
    while pendientes:
        urls = {_url(*k): k for k in pendientes}
        respuestas = _consultar_api(page, list(urls))
        pendientes = []
        for url, (tipo, apellido, pagina, nombre_ref) in urls.items():
            data = respuestas[url]
            for n in (data.get("_embedded") or {}).get("notices", []):
                clave = (tipo, n.get("entity_id"))
                nivel = _coincidencia(n, buscadas)
                if nivel and clave not in vistos:
                    vistos.add(clave)
                    hallazgos.append(_registro(tipo, n, nivel))
            if pagina * POR_PAGINA >= data.get("total", 0):
                continue
            if pagina < MAX_PAGINAS:
                pendientes.append((tipo, apellido, pagina + 1, nombre_ref))
            elif nombre_ref is None and len(buscadas) > 1:
                # Apellido muy común: refinar con cada uno de los otros nombres
                pendientes += [(tipo, apellido, 1, w) for w in sorted(buscadas - {apellido})]
            else:
                raise InterpolNoDisponible(
                    f"demasiados resultados para '{apellido} {nombre_ref}' en {tipo}")
    orden = {"exacta": 0, "alta": 1, "parcial": 2}
    hallazgos.sort(key=lambda r: (orden[r["coincidencia"]], r["notificacion"], r["nombre"]))
    return hallazgos


def buscar_por_nombre(nombre, timeout_ms=45000):
    """Notificaciones que coinciden con `nombre` (incluye las "parcial").
    Lanza InterpolNoDisponible si no se pudo consultar alguna categoría."""
    buscadas = set(_palabras(nombre))
    if not buscadas:
        raise ValueError("nombre vacío")
    with navegador.abrir_navegador("firefox") as browser:
        page = browser.new_context(locale="es-419").new_page()
        try:
            page.goto(PAGE_URL, timeout=timeout_ms, wait_until="domcontentloaded")
        except Exception as e:
            raise InterpolNoDisponible(f"la página de Interpol no cargó ({type(e).__name__})") from e
        return _buscar_en_pagina(page, buscadas)


def consultar(datos: dict) -> dict:
    """Notificaciones de Interpol; las coincidencias "parcial" no cuentan como hallazgo."""
    try:
        registros = buscar_por_nombre(datos.get("nombre", ""))
    except (InterpolNoDisponible, ValueError) as e:
        return vacio(error=f"No se pudo consultar Interpol: {e}")
    fuertes = [r for r in registros if r["coincidencia"] != "parcial"]
    return {"encontrados": len(fuertes), "registros": fuertes[:MAX_REGISTROS],
            "homonimos_parciales": len(registros) - len(fuertes)}
