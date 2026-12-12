"""
CIA World Leaders – jefes de Estado y ministros de gobiernos extranjeros.
Fuente: https://www.cia.gov/resources/world-leaders/foreign-governments/

El sitio es Gatsby y publica JSON estáticos:
  - una "static query" con TODOS los países y nombres (~190 KB, 1 petición)
  - page-data/foreign-governments/<slug>/page-data.json (~6 KB por país, con
    nombre, cargo y fecha de actualización)
Con el índice global basta 1 petición (+1 por país con coincidencia para traer el
cargo). Si el índice no está disponible se barre país por país (~199 peticiones,
~5 s con 8 hilos). Todo se cachea 24 h en memoria.

Si un país no se puede consultar (HTTP != 200, estructura inesperada, timeout)
se lanza CIANoDisponible: nunca "sin coincidencias" sin haber consultado.
"""
from __future__ import annotations

import concurrent.futures as _cf
import logging
import re
import threading
import time
import unicodedata

import requests
from bs4 import BeautifulSoup

from ..nombres import filtrar, tokens_consulta
from .base import vacio

log = logging.getLogger(__name__)

BASE_URL = "https://www.cia.gov/resources/world-leaders/foreign-governments/"
_PAGE_DATA = "https://www.cia.gov/resources/world-leaders/page-data/"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
    )
}
MAX_REGISTROS = 20
_TIMEOUT = 20
_CACHE_TTL_S = 24 * 3600
_cache_paises: dict = {}          # slug -> (ts, lideres)
_cache_indice: dict = {"ts": 0.0, "nodos": None}
_cache_lock = threading.Lock()
_session = requests.Session()

# Países publicados (respaldo si el índice global no está disponible)
_SLUGS_RESPALDO = """
    afghanistan albania algeria andorra angola antigua-and-barbuda argentina armenia aruba
    australia austria azerbaijan bahamas-the bahrain bangladesh barbados belarus belgium
    belize benin bermuda bhutan bolivia bosnia-and-herzegovina botswana brazil brunei
    bulgaria burkina-faso burma burundi cabo-verde cambodia cameroon canada
    central-african-republic chad chile china colombia comoros
    congo-democratic-republic-of-the congo-republic-of-the cook-islands costa-rica
    cote-divoire croatia cuba cyprus czechia denmark djibouti dominica dominican-republic
    ecuador egypt el-salvador equatorial-guinea eritrea estonia eswatini ethiopia fiji
    finland france gabon gambia-the georgia germany ghana greece grenada guatemala guinea
    guinea-bissau guyana haiti holy-see-vatican-city honduras hungary iceland india
    indonesia iran iraq ireland israel italy jamaica japan jordan kazakhstan kenya kiribati
    korea-north korea-south kosovo kuwait kyrgyzstan laos latvia lebanon lesotho liberia
    libya liechtenstein lithuania luxembourg madagascar malawi malaysia maldives mali malta
    marshall-islands mauritania mauritius mexico micronesia-federated-states-of moldova
    monaco mongolia montenegro morocco mozambique namibia nauru nepal netherlands
    new-zealand nicaragua niger nigeria niue north-macedonia norway oman pakistan palau
    panama papua-new-guinea paraguay peru philippines poland portugal qatar romania russia
    rwanda saint-kitts-and-nevis saint-lucia saint-vincent-and-the-grenadines samoa
    san-marino sao-tome-and-principe saudi-arabia senegal serbia seychelles sierra-leone
    singapore slovakia slovenia solomon-islands somalia south-africa south-sudan spain
    sri-lanka sudan suriname sweden switzerland syria taiwan tajikistan tanzania thailand
    timor-leste togo tonga trinidad-and-tobago tunisia turkey turkmenistan tuvalu uganda
    ukraine united-arab-emirates united-kingdom uruguay uzbekistan vanuatu venezuela vietnam
    yemen zambia zimbabwe
""".split()


class CIANoDisponible(RuntimeError):
    """No se pudo consultar CIA World Leaders: el resultado NO es 'sin coincidencias'."""


def _slugify(pais: str) -> str:
    """'Congo, Democratic Republic of the' -> 'congo-democratic-republic-of-the'."""
    t = unicodedata.normalize("NFKD", pais or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[\'’()]", "", t)
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def _get_json(url: str, que: str) -> dict:
    try:
        resp = _session.get(url, headers=HEADERS, timeout=_TIMEOUT)
    except requests.Timeout:
        raise CIANoDisponible(f"CIA World Leaders no respondió a tiempo ({que})")
    except requests.RequestException as e:
        raise CIANoDisponible(f"No se pudo conectar con CIA World Leaders ({que}): {type(e).__name__}")
    if resp.status_code != 200:
        raise CIANoDisponible(f"CIA World Leaders respondió {resp.status_code} ({que})")
    try:
        return resp.json()
    except ValueError:
        raise CIANoDisponible(f"CIA World Leaders devolvió una respuesta que no es JSON ({que})")


def _indice_global() -> list:
    """Static query de Gatsby con todos los países y sus líderes (solo nombres)."""
    c = _cache_indice
    if c["nodos"] and time.time() - c["ts"] < _CACHE_TTL_S:
        return c["nodos"]
    with _cache_lock:
        if c["nodos"] and time.time() - c["ts"] < _CACHE_TTL_S:
            return c["nodos"]
        pagina = _get_json(_PAGE_DATA + "foreign-governments/page-data.json", "índice de países")
        for h in pagina.get("staticQueryHashes") or []:
            try:
                sq = _get_json(_PAGE_DATA + f"sq/d/{h}.json", "índice de países")
            except CIANoDisponible:
                continue
            nodos = (((sq or {}).get("data") or {}).get("leaders") or {}).get("nodes")
            if isinstance(nodos, list) and len(nodos) >= 150:
                c["nodos"] = nodos
                c["ts"] = time.time()
                return nodos
        raise CIANoDisponible("CIA World Leaders cambió de estructura: no se encontró el índice de países")


def _lideres_desde_json(slug: str) -> list:
    data = _get_json(_PAGE_DATA + f"foreign-governments/{slug}/page-data.json", slug)
    page = (((data or {}).get("result") or {}).get("data") or {}).get("page")
    if not isinstance(page, dict) or not isinstance(page.get("leaders"), list):
        raise CIANoDisponible(f"CIA World Leaders cambió de estructura ({slug})")
    fecha = page.get("date_updated") or ""
    pais = page.get("country") or slug
    lideres = []
    for lider in page["leaders"]:
        nombre = (lider.get("name") or "").strip()
        if not nombre or nombre.upper() in ("VACANT", "--"):
            continue
        cargo = (lider.get("title") or "").strip() or "N/D"
        hon = (lider.get("honorific") or "").strip()
        lideres.append({
            "cargo": cargo,
            "nombre": f"{hon} {nombre}".strip() if hon else nombre,
            "fecha": f"Last updated: {fecha}" if fecha else "",
            "raw": f"{cargo} {nombre}",
            "pais": pais,
        })
    return lideres


def _lideres_desde_html(slug: str) -> list:
    """Respaldo: página HTML del país; divs class='leader-info' con cargo+nombre concatenados."""
    url = f"{BASE_URL}{slug}/"
    try:
        resp = _session.get(url, headers=HEADERS, timeout=_TIMEOUT)
    except requests.RequestException as e:
        raise CIANoDisponible(f"No se pudo conectar con CIA World Leaders ({slug}): {type(e).__name__}")
    if resp.status_code != 200:
        raise CIANoDisponible(f"CIA World Leaders respondió {resp.status_code} ({slug})")

    soup = BeautifulSoup(resp.text, "html.parser")
    fecha_actualizacion = ""
    for tag in soup.find_all(True):
        txt = tag.get_text(strip=True)
        if "last updated" in txt.lower() and len(txt) < 60:
            fecha_actualizacion = txt
            break

    lideres = []
    for bloque in soup.find_all("div", class_="leader-info"):
        texto = bloque.get_text(strip=True)
        if not texto or texto.upper() == "VACANT" or texto == "--":
            continue
        partes = re.split(r'(?<=[a-z\.\)])([A-Z][a-záéíóú]+\s+[A-Z]+)', texto, maxsplit=1)
        if len(partes) >= 2:
            cargo = partes[0].strip()
            nombre = (partes[1] + (partes[2] if len(partes) > 2 else "")).strip()
        else:
            m = re.match(r'^([A-Z][a-z]+\.?\s*(?:of\s+\S+(?:\s+\S+)?\s*)*)\s*(.+)$', texto)
            if m:
                cargo, nombre = m.group(1).strip(), m.group(2).strip()
            else:
                cargo, nombre = "N/D", texto
        lideres.append({"cargo": cargo, "nombre": nombre, "fecha": fecha_actualizacion,
                        "raw": texto, "pais": slug})
    if not lideres:
        raise CIANoDisponible(f"CIA World Leaders: página de '{slug}' sin líderes reconocibles")
    return lideres


def obtener_lideres_pais(slug: str) -> list:
    """Líderes de un país (cargo, nombre, fecha, raw, pais). JSON de Gatsby con
    respaldo HTML; caché de 24 h por país. Lanza CIANoDisponible si no se pudo."""
    slug = (slug or "").strip().strip("/")
    if not slug:
        raise ValueError("País vacío para CIA World Leaders")
    ent = _cache_paises.get(slug)
    if ent and time.time() - ent[0] < _CACHE_TTL_S:
        return ent[1]
    try:
        lideres = _lideres_desde_json(slug)
    except CIANoDisponible as e_json:
        try:
            lideres = _lideres_desde_html(slug)
        except CIANoDisponible:
            raise e_json
    if not lideres:
        raise CIANoDisponible(f"CIA World Leaders no devolvió líderes para '{slug}'")
    _cache_paises[slug] = (time.time(), lideres)
    return lideres


def buscar_nombre_en_lideres(nombre_buscar: str, lideres: list) -> list:
    """Líderes cuyo nombre contiene TODAS las palabras significativas del nombre
    buscado (orden libre, sin tildes)."""
    if not tokens_consulta(nombre_buscar):
        raise ValueError("El nombre a buscar en CIA está vacío o no tiene palabras significativas")
    return filtrar(nombre_buscar, lideres or [], ["nombre"])


def buscar_en_todos_los_paises(nombre: str, max_hilos: int = 8) -> dict:
    """Busca el nombre en TODOS los países de CIA World Leaders.

    Retorna {"registros": [...], "paises_consultados": int,
             "paises_con_resultado": [...], "paises_no_consultados": [...]}.
    Lanza CIANoDisponible si algún país no se pudo consultar y no hay coincidencias.
    """
    if not tokens_consulta(nombre):
        raise ValueError("El nombre a buscar en CIA está vacío o no tiene palabras significativas")
    try:
        nodos = _indice_global()
        paises = [(n.get("country", ""), _slugify(n.get("country", "")),
                   [{"nombre": (l or {}).get("name", "")} for l in (n.get("leaders") or [])])
                  for n in nodos if n.get("country")]
        candidatos = [(p, s) for p, s, lid in paises if buscar_nombre_en_lideres(nombre, lid)]
        total = len(paises)
    except CIANoDisponible as e:
        log.warning("CIA: índice global no disponible (%s); se consulta país por país", e)
        candidatos = [(s, s) for s in _SLUGS_RESPALDO]
        total = len(candidatos)

    def _uno(pais_slug):
        return buscar_nombre_en_lideres(nombre, obtener_lideres_pais(pais_slug[1]))

    registros, con_res, fallidos = [], [], []
    with _cf.ThreadPoolExecutor(max_workers=max_hilos) as ex:
        futs = {ex.submit(_uno, c): c for c in candidatos}
        for f in _cf.as_completed(futs):
            pais, _ = futs[f]
            try:
                hits = f.result()
            except Exception as e:
                fallidos.append(f"{pais}: {e}")
                continue
            if hits:
                con_res.append(pais)
                registros.extend(dict(h, pais=pais) for h in hits)

    if fallidos and not registros:
        raise CIANoDisponible("No se pudo consultar CIA World Leaders para: " + "; ".join(fallidos[:5]))
    return {"registros": registros, "paises_consultados": total,
            "paises_con_resultado": sorted(con_res), "paises_no_consultados": fallidos}


def consultar(datos: dict) -> dict:
    """Líderes mundiales (CIA) en los ~199 países publicados, por nombre completo."""
    try:
        r = buscar_en_todos_los_paises(datos.get("nombre", ""))
    except (CIANoDisponible, ValueError) as e:
        return vacio(error=f"No se pudo consultar CIA – Líderes Mundiales: {e}")
    info = {"paises_buscados": r["paises_consultados"],
            "paises_con_resultado": r["paises_con_resultado"],
            "paises_fallidos": r["paises_no_consultados"]}
    regs = r["registros"]
    if regs:
        return {"encontrados": len(regs), "registros": regs[:MAX_REGISTROS], **info,
                "nota": f"{len(regs)} coincidencia(s) por nombre — posibles homónimos"}
    if r["paises_no_consultados"]:
        return vacio(error=f"No se pudo consultar CIA en {len(r['paises_no_consultados'])} país(es): "
                           f"{', '.join(r['paises_no_consultados'][:6])}", **info)
    return {"encontrados": 0, "registros": [], **info}
