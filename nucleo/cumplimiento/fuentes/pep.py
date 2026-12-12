"""
PEP Colombia – Personas Políticamente Expuestas (SIGEP, datos.gov.co).

El dataset es pequeño (~38 mil filas, ~13 MB, ~4 s), así que se descarga completo,
se guarda en config.cache_dir() y la búsqueda se hace localmente con
cumplimiento.nombres: insensible a tildes, Ñ, orden de las palabras, puntuación y
espacios ("HERNANDEZ" encuentra "HERNÁNDEZ"; "GOMEZ ALBA ROCIO" encuentra
"ALBA ROCIO GÓMEZ HERNÁNDEZ").

Si la base no se pudo obtener (HTTP != 200, respuesta vacía o con estructura
inesperada, timeout) se lanza PEPNoDisponible: nunca "no aparece" sin consultar.

Variables opcionales: PEP_TIMEOUT (s, 60), PEP_CACHE_HORAS (12) y
PEP_CACHE_MAX_HORAS (48: antigüedad máxima de la copia que se usa si la
actualización falla).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

import requests

from .. import config
from ..nombres import IndiceTokens, filtrar, tokens_consulta
from .base import vacio

log = logging.getLogger(__name__)

API_URL = "https://www.datos.gov.co/resource/3qxn-uc22.json"
HEADERS = {"Accept": "application/json", "User-Agent": "CumplimientoApp/1.0"}
MAX_REGISTROS = 20
ARCHIVO_CACHE = "pep_sigep.json"
_PAGINA = 50_000       # filas por petición a la API Socrata
_MIN_FILAS = 10_000    # menos que esto = respuesta incompleta (el dataset tiene ~38k)

_cache = {"ts": 0.0, "registros": [], "indice": None, "por_doc": {}}
_cache_lock = threading.Lock()


class PEPNoDisponible(RuntimeError):
    """La base PEP no se pudo consultar: el resultado NO es 'no aparece'."""


def _numero(nombre: str, defecto: float) -> float:
    try:
        return float(config.clave(nombre) or defecto)
    except ValueError:
        return defecto


def _solo_digitos(numero) -> str:
    return re.sub(r"\D", "", str(numero or ""))


def _doc_clave(numero) -> str:
    """Documento comparable: solo dígitos y sin ceros a la izquierda."""
    return _solo_digitos(numero).lstrip("0")


def _limpiar_registro(r: dict) -> dict:
    """Aplana el enlace a la hoja de vida (la API lo entrega como {"url": ...})."""
    r = dict(r)
    enlace = r.get("enlace_hoja_vida_sigep")
    if isinstance(enlace, dict):
        r["enlace_hoja_vida_sigep"] = enlace.get("url", "")
    return r


def _descargar_base() -> list:
    """Descarga el dataset completo paginando. Lanza PEPNoDisponible si falla."""
    timeout = _numero("PEP_TIMEOUT", 60)
    registros = []
    offset = 0
    while True:
        params = {"$limit": _PAGINA, "$offset": offset, "$order": ":id"}
        try:
            resp = requests.get(API_URL, params=params, headers=HEADERS, timeout=timeout)
        except requests.Timeout:
            raise PEPNoDisponible("La API de SIGEP (datos.gov.co) no respondió a tiempo")
        except requests.RequestException as e:
            raise PEPNoDisponible(f"No se pudo conectar con la API de SIGEP (datos.gov.co): {type(e).__name__}")
        if resp.status_code != 200:
            raise PEPNoDisponible(f"La API de SIGEP (datos.gov.co) respondió {resp.status_code}")
        try:
            pagina = resp.json()
        except ValueError:
            raise PEPNoDisponible("La API de SIGEP devolvió una respuesta que no es JSON")
        if not isinstance(pagina, list):
            raise PEPNoDisponible("La API de SIGEP devolvió una estructura inesperada")
        registros.extend(pagina)
        if len(pagina) < _PAGINA:
            break
        offset += _PAGINA
        if offset > 2_000_000:
            raise PEPNoDisponible("La API de SIGEP devolvió más filas de las esperadas")

    if len(registros) < _MIN_FILAS:
        raise PEPNoDisponible(
            f"La API de SIGEP devolvió solo {len(registros)} registros (se esperaban más de {_MIN_FILAS:,})")
    if not all(isinstance(r, dict) and "nombre_pep" in r for r in registros[:100]):
        raise PEPNoDisponible("La API de SIGEP cambió de estructura (falta el campo nombre_pep)")
    return [_limpiar_registro(r) for r in registros]


# ── Copia en disco (config.cache_dir()) ──────────────────────────
def _ruta_cache():
    return config.cache_dir() / ARCHIVO_CACHE


def _leer_disco() -> tuple[float, list] | None:
    """(fecha de descarga, registros) de la copia en disco, o None si no hay una válida."""
    try:
        with _ruta_cache().open(encoding="utf-8") as f:
            contenido = json.load(f)
        ts, registros = float(contenido["ts"]), contenido["registros"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(registros, list) or len(registros) < _MIN_FILAS:
        return None
    return ts, registros


def _guardar_disco(ts: float, registros: list) -> None:
    ruta = _ruta_cache()
    tmp = ruta.with_name(ruta.name + ".tmp")
    try:
        tmp.write_text(json.dumps({"ts": ts, "registros": registros}, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(ruta)
    except OSError as e:
        log.warning("PEP: no se pudo guardar la copia de la base SIGEP en %s: %s", ruta, e)


def _indexar(ts: float, registros: list) -> None:
    idx = IndiceTokens()
    por_doc: dict = {}
    for i, r in enumerate(registros):
        idx.agregar(i, r.get("nombre_pep", ""))
        d = _doc_clave(r.get("numero_documento"))
        if d:
            por_doc.setdefault(d, []).append(i)
    idx.construir()
    _cache.update(ts=ts, registros=registros, indice=idx, por_doc=por_doc)


def _vigente(ttl: float) -> bool:
    return bool(_cache["registros"]) and time.time() - _cache["ts"] < ttl


def _base():
    """(registros, índice, por_doc) vigentes: memoria → disco → descarga."""
    ttl = _numero("PEP_CACHE_HORAS", 12) * 3600
    if not _vigente(ttl):
        with _cache_lock:
            if not _vigente(ttl):
                _actualizar(ttl)
    return _cache["registros"], _cache["indice"], _cache["por_doc"]


def _actualizar(ttl: float) -> None:
    disco = _leer_disco()
    if disco and time.time() - disco[0] < ttl:
        _indexar(*disco)
        log.info("PEP: base SIGEP cargada de la copia en disco (%s registros)", f"{len(disco[1]):,}")
        return
    try:
        registros = _descargar_base()
    except PEPNoDisponible as e:
        # Si la actualización falla se usa la copia más reciente (memoria o disco)
        # mientras no supere la antigüedad máxima: es la misma lista oficial.
        max_stale = _numero("PEP_CACHE_MAX_HORAS", 48) * 3600
        copias = [c for c in ((_cache["ts"], _cache["registros"]), disco) if c and c[1]]
        if copias:
            ts, regs = max(copias, key=lambda c: c[0])
            if time.time() - ts < max_stale:
                log.warning("PEP: %s. Se usa la copia descargada hace %.1f h.", e, (time.time() - ts) / 3600)
                if regs is not _cache["registros"]:
                    _indexar(ts, regs)
                return
        raise
    ts = time.time()
    _guardar_disco(ts, registros)
    _indexar(ts, registros)
    log.info("PEP: base SIGEP descargada (%s registros)", f"{len(registros):,}")


# ── Búsquedas ────────────────────────────────────────────────────
def consultar_por_documento(numero: str) -> list:
    """Registros PEP cuyo numero_documento coincide (solo dígitos, sin ceros a la izquierda)."""
    doc = _doc_clave(numero)
    if not doc:
        raise ValueError("El número de documento para PEP está vacío o no tiene dígitos")
    registros, _, por_doc = _base()
    return [registros[i] for i in por_doc.get(doc, [])]


def consultar_por_nombre(nombre: str) -> list:
    """Registros PEP cuyo nombre_pep contiene TODAS las palabras significativas del
    nombre buscado (orden libre, sin tildes). Mejor coincidencia primero."""
    if not tokens_consulta(nombre):
        raise ValueError("El nombre a buscar en PEP está vacío o no tiene palabras significativas")
    registros, idx, _ = _base()
    candidatos = [registros[i] for i in sorted(idx.buscar(nombre))]
    return filtrar(nombre, candidatos, ["nombre_pep"])


def consultar(datos: dict) -> dict:
    """PEP por nombre; con documento, un homónimo con OTRO documento se descarta."""
    try:
        por_nombre = consultar_por_nombre(datos.get("nombre", ""))
        doc = _doc_clave(datos.get("numero_documento"))
        if not doc:
            return {"encontrados": len(por_nombre), "registros": por_nombre[:MAX_REGISTROS],
                    "solo_nombre": True}
        confirmados = consultar_por_documento(doc)
    except (PEPNoDisponible, ValueError) as e:
        return vacio(error=f"No se pudo consultar SIGEP (PEP): {e}")

    vistos = {_doc_clave(r.get("numero_documento")) for r in confirmados}
    if doc not in vistos:
        confirmados += [r for r in por_nombre if _doc_clave(r.get("numero_documento")) == doc]
    sin_doc = [r for r in por_nombre if not _doc_clave(r.get("numero_documento"))]
    descartados = sum(1 for r in por_nombre
                      if _doc_clave(r.get("numero_documento")) not in ("", doc))
    if confirmados:
        return {"encontrados": len(confirmados), "registros": confirmados[:MAX_REGISTROS],
                "homonimos_descartados": descartados}
    if sin_doc:
        return {"encontrados": len(sin_doc), "registros": sin_doc[:MAX_REGISTROS], "solo_nombre": True,
                "homonimos_descartados": descartados}
    return {"encontrados": 0, "registros": [], "homonimos_descartados": descartados}
