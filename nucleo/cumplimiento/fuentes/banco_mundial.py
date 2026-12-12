"""
Banco Mundial – firmas e individuos inhabilitados (debarred firms).
Fuente: worldbank.org/en/projects-operations/procurement/debarred-firms

La lista completa (~1.500 registros) se descarga de la API que usa la página, se
guarda en config.cache_dir() (24 h) y la búsqueda se hace localmente por tokens
(orden libre, sin tildes) en el nombre y en los alias (ADD_SUPP_INFO).

La API exige una llave (cabecera "apikey") que la propia página publica. Se usa
BM_API_KEY si está configurada; si falta o la API la rechaza (401/403), se
captura la llave vigente cargando la página en Chromium y se guarda en la caché.

Campos reales de la API (ZPROCSUPP, verificado 2026-10): SUPP_NAME,
ADD_SUPP_INFO (alias: "also known as", "AKA", "f/k/a"), SUPP_TYPE_CODE
(F=firma, I=individuo, U/C=otros), COUNTRY_NAME, SUPP_ADDR, SUPP_CITY,
DEBAR_FROM_DATE, DEBAR_TO_DATE (2999-12-31 = indefinida), DEBAR_REASON,
ELIG_STAT (DEBARRED / X-DEBARRED = inhabilitación cruzada de otro banco
multilateral), INELIGIBLY_STATUS, SUPP_ID.

Si la API no responde 200, cambia de estructura o trae muy pocos registros se
lanza BMNoDisponible: nunca "limpio" sin haber consultado la lista completa.
"""
from __future__ import annotations

import json
import logging
import threading
import time

import requests

from .. import config, navegador
from ..nombres import filtrar, tokens_consulta
from .base import vacio

log = logging.getLogger(__name__)

URL_BM_API = ("https://apigwext.worldbank.org/dvsvc/v1.0/json/"
              "APPLICATION/ADOBE_EXPRNCE_MGR/FIRM/SANCTIONED_FIRM")
URL_PAGINA = "https://www.worldbank.org/en/projects-operations/procurement/debarred-firms"
HEADERS_BM = {
    "Accept": "application/json",
    "Origin": "https://www.worldbank.org",
    "Referer": URL_PAGINA,
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
}
MAX_REGISTROS = 20
ARCHIVO_CACHE = "bm_firmas.json"
ARCHIVO_LLAVE = "bm_api_key.txt"
_MIN_REGISTROS = 500   # la lista tiene ~1.500; menos que esto = respuesta incompleta

_cache = {"ts": 0.0, "firmas": []}
_llave_renovada = {"valor": ""}
_cache_lock = threading.Lock()


class BMNoDisponible(RuntimeError):
    """La lista del Banco Mundial no se pudo consultar: el resultado NO es 'limpio'."""


def _numero(nombre: str, defecto: float) -> float:
    try:
        return float(config.clave(nombre) or defecto)
    except ValueError:
        return defecto


# ── Llave de la API ──────────────────────────────────────────────
def _llave_en_disco() -> str:
    try:
        return (config.cache_dir() / ARCHIVO_LLAVE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _guardar_llave(llave: str) -> None:
    _llave_renovada["valor"] = llave
    try:
        (config.cache_dir() / ARCHIVO_LLAVE).write_text(llave, encoding="utf-8")
    except OSError as e:
        log.warning("Banco Mundial: no se pudo guardar la llave renovada: %s", e)


def _llaves_candidatas() -> list:
    """Llaves a probar, sin repetir: la renovada en esta ejecución, BM_API_KEY y la guardada."""
    out = []
    for k in (_llave_renovada["valor"], config.clave("BM_API_KEY"), _llave_en_disco()):
        if k and k not in out:
            out.append(k)
    return out


def renovar_api_key() -> str:
    """Carga la página pública del BM en Chromium y captura la llave que envía a la API.
    Se espera la petición a la API y no "networkidle": la página nunca queda inactiva
    (analítica) y esa espera agotaba los 60 s."""
    with navegador.abrir_pagina() as page:
        with page.expect_request(
                lambda r: "SANCTIONED_FIRM" in r.url and bool(r.headers.get("apikey")),
                timeout=60000) as info:
            page.goto(URL_PAGINA, wait_until="domcontentloaded", timeout=60000)
        return info.value.headers.get("apikey", "")


# ── Descarga y validación ────────────────────────────────────────
def _get(llave: str):
    try:
        return requests.get(URL_BM_API, headers={**HEADERS_BM, "apikey": llave}, timeout=60)
    except requests.Timeout:
        raise BMNoDisponible("La API del Banco Mundial no respondió a tiempo")
    except requests.RequestException as e:
        raise BMNoDisponible(f"No se pudo conectar con la API del Banco Mundial: {type(e).__name__}")


def _descargar_firmas() -> list:
    """Descarga y valida la lista completa. Lanza BMNoDisponible si algo falla."""
    resp = None
    for llave in _llaves_candidatas():
        resp = _get(llave)
        if resp.status_code not in (401, 403):
            break
    if resp is None or resp.status_code in (401, 403):
        log.info("Banco Mundial: llave de la API ausente o rechazada; se renueva con el navegador")
        try:
            nueva = renovar_api_key()
        except Exception as e:
            raise BMNoDisponible("La API del Banco Mundial rechazó la llave y no se pudo renovar: "
                                 f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}")
        if not nueva:
            raise BMNoDisponible("La API del Banco Mundial rechazó la llave y no se pudo renovar "
                                 "(la página no mostró una llave nueva)")
        resp = _get(nueva)
        if resp.status_code == 200:
            _guardar_llave(nueva)

    if resp.status_code != 200:
        raise BMNoDisponible(f"La API del Banco Mundial respondió {resp.status_code}")
    try:
        datos = resp.json()
    except ValueError:
        raise BMNoDisponible("La API del Banco Mundial devolvió una respuesta que no es JSON")

    resp_inner = datos.get("response", datos) if isinstance(datos, dict) else None
    if not isinstance(resp_inner, dict):
        raise BMNoDisponible("La API del Banco Mundial devolvió una estructura inesperada")
    firmas = None
    for clave in ("ZPROCSUPP", "Z01_SOUP_FIRM_EXP_V"):
        if isinstance(resp_inner.get(clave), list):
            firmas = resp_inner[clave]
            break
    if firmas is None:
        raise BMNoDisponible("La API del Banco Mundial cambió de estructura "
                             f"(claves recibidas: {', '.join(list(resp_inner)[:5]) or 'ninguna'})")
    if len(firmas) < _MIN_REGISTROS:
        raise BMNoDisponible(f"La API del Banco Mundial devolvió solo {len(firmas)} registros "
                             f"(se esperaban más de {_MIN_REGISTROS})")
    if not all(isinstance(f, dict) and (f.get("SUPP_NAME") or f.get("FIRM_NAME")) for f in firmas[:50]):
        raise BMNoDisponible("La API del Banco Mundial cambió de estructura (falta SUPP_NAME)")
    return firmas


# ── Copia en disco (config.cache_dir()) ──────────────────────────
def _ruta_cache():
    return config.cache_dir() / ARCHIVO_CACHE


def _leer_disco() -> tuple[float, list] | None:
    try:
        with _ruta_cache().open(encoding="utf-8") as f:
            contenido = json.load(f)
        ts, firmas = float(contenido["ts"]), contenido["firmas"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(firmas, list) or len(firmas) < _MIN_REGISTROS:
        return None
    return ts, firmas


def _guardar_disco(ts: float, firmas: list) -> None:
    ruta = _ruta_cache()
    tmp = ruta.with_name(ruta.name + ".tmp")
    try:
        tmp.write_text(json.dumps({"ts": ts, "firmas": firmas}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(ruta)
    except OSError as e:
        log.warning("Banco Mundial: no se pudo guardar la copia de la lista en %s: %s", ruta, e)


def _vigente(ttl: float) -> bool:
    return bool(_cache["firmas"]) and time.time() - _cache["ts"] < ttl


def cargar_todas_las_firmas() -> list:
    """Lista completa de firmas/individuos inhabilitados: memoria → disco → API.
    BM_CACHE_HORAS (24) de vigencia; si la descarga falla se usa la copia más
    reciente mientras no supere BM_CACHE_MAX_HORAS (48)."""
    ttl = _numero("BM_CACHE_HORAS", 24) * 3600
    if _vigente(ttl):
        return _cache["firmas"]
    with _cache_lock:
        if _vigente(ttl):
            return _cache["firmas"]
        disco = _leer_disco()
        if disco and time.time() - disco[0] < ttl:
            _cache.update(ts=disco[0], firmas=disco[1])
            return disco[1]
        log.info("Banco Mundial: descargando la lista completa de inhabilitados")
        try:
            firmas = _descargar_firmas()
        except BMNoDisponible as e:
            max_stale = _numero("BM_CACHE_MAX_HORAS", 48) * 3600
            copias = [c for c in ((_cache["ts"], _cache["firmas"]), disco) if c and c[1]]
            if copias:
                ts, firmas = max(copias, key=lambda c: c[0])
                if time.time() - ts < max_stale:
                    log.warning("Banco Mundial: %s. Se usa la copia descargada hace %.1f h.",
                                e, (time.time() - ts) / 3600)
                    _cache.update(ts=ts, firmas=firmas)
                    return firmas
            raise
        ts = time.time()
        _guardar_disco(ts, firmas)
        _cache.update(ts=ts, firmas=firmas)
        log.info("Banco Mundial: %d registros cargados", len(firmas))
        return firmas


# ── Búsqueda y formato ───────────────────────────────────────────
def _variantes_nombre(f: dict) -> list:
    """Nombre principal + alias/información adicional (ADD_SUPP_INFO trae
    'also known as', 'AKA', 'f/k/a', nombre en otro alfabeto, etc.)."""
    out = []
    for k in ("SUPP_NAME", "FIRM_NAME", "firm_name", "name", "ADD_SUPP_INFO"):
        v = f.get(k)
        if v and str(v).strip():
            out.append(str(v))
    return out


def buscar_en_firmas(firmas: list, nombre: str) -> list:
    """Firmas cuyo nombre o alias contiene todas las palabras significativas del
    nombre (orden libre, sin tildes). Mejor coincidencia primero."""
    if not firmas:
        raise BMNoDisponible("La lista del Banco Mundial no está cargada")
    if not tokens_consulta(nombre):
        raise ValueError("El nombre a buscar en Banco Mundial está vacío o no tiene palabras significativas")
    return filtrar(nombre, firmas, _variantes_nombre)


_TIPOS = {"I": "Individual", "F": "Empresa"}
_ESTADOS = {
    "DEBARRED": "Inhabilitado por el Banco Mundial",
    "X-DEBARRED": "Inhabilitación cruzada (otro banco multilateral)",
}


def formatear_registro(f: dict) -> dict:
    """Estandariza los campos de un registro para presentación (claves reales de la API)."""
    hasta = f.get("DEBAR_TO_DATE") or f.get("debarment_to") or ""
    if str(hasta).startswith("2999"):
        hasta = "Indefinida"
    tipo_cod = (f.get("SUPP_TYPE_CODE") or "").strip()
    estado = f.get("ELIG_STAT") or ""
    return {
        "nombre":     f.get("SUPP_NAME") or f.get("FIRM_NAME") or f.get("name") or "N/D",
        "alias_info": f.get("ADD_SUPP_INFO") or "",
        "pais":       f.get("COUNTRY_NAME") or f.get("country_name") or "N/D",
        "direccion":  f.get("SUPP_ADDR") or f.get("address") or "N/D",
        "ciudad":     f.get("SUPP_CITY") or f.get("city") or "N/D",
        "desde":      f.get("DEBAR_FROM_DATE") or f.get("debarment_from") or "N/D",
        "hasta":      hasta or "N/D",
        "motivo":     f.get("DEBAR_REASON") or f.get("grounds") or "N/D",
        "estado":     _ESTADOS.get(estado, estado or "N/D"),
        "vigencia":   f.get("INELIGIBLY_STATUS") or "",
        "tipo":       _TIPOS.get(tipo_cod, f"Otro ({tipo_cod})" if tipo_cod else "N/D"),
        "id_bm":      str(f.get("SUPP_ID") or f.get("id") or ""),
    }


def consultar(datos: dict) -> dict:
    """Firmas/individuos inhabilitados por el Banco Mundial que coinciden con el nombre."""
    try:
        hits = buscar_en_firmas(cargar_todas_las_firmas(), datos.get("nombre", ""))
    except (BMNoDisponible, ValueError) as e:
        return vacio(error=f"No se pudo consultar Banco Mundial: {e}")
    return {"encontrados": len(hits), "registros": [formatear_registro(h) for h in hits[:MAX_REGISTROS]]}
