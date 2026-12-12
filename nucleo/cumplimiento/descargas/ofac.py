"""
Listas de OFAC (Tesoro de EE. UU.), formato CSV "legacy" sin encabezado, latin-1:
    SDN.CSV / ALT.CSV / ADD.CSV                  lista SDN, alias y direcciones
    CONS_PRIM.CSV / CONS_ALT.CSV / CONS_ADD.CSV  lista consolidada no-SDN
"""
from __future__ import annotations

import csv
import io
import logging

import requests

from .. import config
from . import MAX_CAIDA, escribir_atomico

log = logging.getLogger(__name__)

URL_BASE = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/"
# archivo -> (columnas esperadas, filas mínimas)
ARCHIVOS = {
    "SDN.CSV": (12, 15000),
    "ALT.CSV": (5, 15000),
    "ADD.CSV": (6, 15000),
    "CONS_PRIM.CSV": (12, 200),
    "CONS_ALT.CSV": (5, 300),
    "CONS_ADD.CSV": (6, 200),
}


def directorio():
    return config.dir_lista("ofac")


def filas_validas(datos: bytes, ncols: int) -> tuple:
    """(filas con ncols columnas y ent_num numérico, filas totales)."""
    buenas = total = 0
    for fila in csv.reader(io.StringIO(datos.decode("latin-1"))):
        if not fila or (len(fila) == 1 and fila[0].strip() in ("", "\x1a")):
            continue  # línea final con Ctrl-Z
        total += 1
        if len(fila) == ncols and fila[0].strip().isdigit():
            buenas += 1
    return buenas, total


def validar(nombre: str, datos: bytes) -> int:
    ncols, minimo = ARCHIVOS[nombre]
    if datos[:15].lstrip().lower().startswith((b"<!doctype", b"<html")):
        raise ValueError("se recibió una página HTML en vez del CSV")
    buenas, total = filas_validas(datos, ncols)
    if buenas < minimo:
        raise ValueError(f"solo {buenas} filas válidas (mínimo {minimo})")
    if buenas < 0.99 * total:
        raise ValueError(f"{total - buenas} de {total} filas sin {ncols} columnas")
    actual = directorio() / nombre
    if actual.exists():
        previas, _ = filas_validas(actual.read_bytes(), ncols)
        if previas and buenas < (1 - MAX_CAIDA) * previas:
            raise ValueError(f"{buenas} filas frente a {previas} del archivo actual (caída > {MAX_CAIDA:.0%})")
    return buenas


def descargar_archivo(nombre: str) -> bool:
    try:
        r = requests.get(URL_BASE + nombre, timeout=(30, 180))
        if r.status_code != 200:
            raise ValueError(f"HTTP {r.status_code}")
        filas = validar(nombre, r.content)
        escribir_atomico(directorio() / nombre, r.content)
        log.info("✅ OFAC %s: %s registros", nombre, f"{filas:,}")
        return True
    except Exception as e:
        log.error("❌ OFAC %s no actualizado (se conserva el anterior): %s", nombre, e)
        return False


def descargar() -> bool:
    return all([descargar_archivo(n) for n in ARCHIVOS])
