"""
Firmas e individuos sancionados por el BID (portal de datos abiertos, ZIP con CSV).
CSV principal: sanctioned_firms_individuals_dataset.csv
"""
from __future__ import annotations

import csv
import io
import logging
import os
import zipfile

import requests

from .. import config
from . import MAX_CAIDA, UA, escribir_atomico

log = logging.getLogger(__name__)

URL_BID = "https://data.iadb.org/dataset/download/3a873ab8-20cb-4e12-9826-9abcdac3f51a/zip"
CSV_PRINCIPAL = "sanctioned_firms_individuals_dataset.csv"
COLUMNAS_REQUERIDAS = ("Title", "Entity", "Country", "From", "To")
MIN_FILAS = 500


def contar_filas(datos: bytes) -> int:
    filas = list(csv.reader(io.StringIO(datos.decode("utf-8-sig"))))
    cab = filas[0] if filas else []
    faltan = [c for c in COLUMNAS_REQUERIDAS if c not in cab]
    if faltan:
        raise ValueError(f"faltan columnas {faltan} en {CSV_PRINCIPAL}")
    i = cab.index("Title")
    return sum(1 for f in filas[1:] if len(f) > i and f[i].strip())


def descargar() -> bool:
    destino = config.dir_lista("bid")
    try:
        r = requests.get(URL_BID, headers={"User-Agent": UA, "Accept": "application/zip, */*"},
                         timeout=(30, 180), allow_redirects=True)
        if r.status_code != 200:
            raise ValueError(f"HTTP {r.status_code}")
        try:
            z = zipfile.ZipFile(io.BytesIO(r.content))
        except zipfile.BadZipFile:
            raise ValueError("el archivo descargado no es un ZIP válido")
        archivos = {os.path.basename(n): z.read(n) for n in z.namelist()
                    if not n.endswith("/") and os.path.basename(n) and not os.path.basename(n).startswith(".")}
        if CSV_PRINCIPAL not in archivos:
            raise ValueError(f"el ZIP no contiene {CSV_PRINCIPAL} (trae: {list(archivos)})")
        filas = contar_filas(archivos[CSV_PRINCIPAL])
        if filas < MIN_FILAS:
            raise ValueError(f"solo {filas} registros (mínimo {MIN_FILAS})")
        actual = destino / CSV_PRINCIPAL
        if actual.exists():
            try:
                previas = contar_filas(actual.read_bytes())
            except ValueError:
                previas = 0
            if previas and filas < (1 - MAX_CAIDA) * previas:
                raise ValueError(f"{filas} registros frente a {previas} del archivo actual "
                                 f"(caída > {MAX_CAIDA:.0%})")
        for nombre, datos in archivos.items():
            escribir_atomico(destino / nombre, datos)
        log.info("✅ BID: %s registros", filas)
        return True
    except Exception as e:
        log.error("❌ Lista BID no actualizada (se conserva la anterior): %s", e)
        return False
