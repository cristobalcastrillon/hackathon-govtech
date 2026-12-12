"""
Descarga la lista de firmas e individuos sancionados del BID (Banco Interamericano
de Desarrollo) desde el portal de datos abiertos (ZIP) a "Bases BID/".

El CSV principal es sanctioned_firms_individuals_dataset.csv (columnas Title, Entity,
Nationality, Country, From, To, Prohibited Practice, …, Other Name). Antes se borraba
la carpeta y luego se extraía: si el ZIP venía dañado quedaba vacía. Ahora se valida
el CSV (columnas y filas mínimas, caída ≤ 20 % frente al actual) y cada archivo se
reemplaza con escritura atómica (.tmp + os.replace); si no valida no se toca nada.

Uso:
    python descargar_bid.py --once     # una descarga y sale (0 = OK, 1 = falló)
    python descargar_bid.py            # servicio: ahora y luego a diario 07:00
"""
import argparse
import csv
import io
import os
import sys
import time
import zipfile
from datetime import datetime

import requests

URL_BID = "https://data.iadb.org/dataset/download/3a873ab8-20cb-4e12-9826-9abcdac3f51a/zip"
CSV_PRINCIPAL = "sanctioned_firms_individuals_dataset.csv"
COLUMNAS_REQUERIDAS = ("Title", "Entity", "Country", "From", "To")
MIN_FILAS = 500
MAX_CAIDA = 0.20

# Directorio raíz del proyecto
SRC_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SRC_DIR) if os.path.basename(SRC_DIR) == 'src' else SRC_DIR
BID_DIR = os.path.join(BASE_DIR, "Bases BID")


def _log(msg: str):
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def _escribir_atomico(ruta: str, datos: bytes):
    tmp = ruta + ".tmp"
    with open(tmp, "wb") as f:
        f.write(datos)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


def _contar_filas(datos: bytes) -> int:
    filas = list(csv.reader(io.StringIO(datos.decode("utf-8-sig"))))
    cab = filas[0] if filas else []
    faltan = [c for c in COLUMNAS_REQUERIDAS if c not in cab]
    if faltan:
        raise ValueError(f"faltan columnas {faltan} en {CSV_PRINCIPAL}")
    i = cab.index("Title")
    return sum(1 for f in filas[1:] if len(f) > i and f[i].strip())


def descargar_y_extraer_bid() -> bool:
    os.makedirs(BID_DIR, exist_ok=True)
    _log("Descargando ZIP del BID...")
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/zip, application/octet-stream, */*"
        }
        response = requests.get(URL_BID, headers=headers, timeout=(30, 180), allow_redirects=True)
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        try:
            z = zipfile.ZipFile(io.BytesIO(response.content))
        except zipfile.BadZipFile:
            raise ValueError("el archivo descargado no es un ZIP válido")

        archivos = {}
        for nombre in z.namelist():
            if nombre.endswith("/"):
                continue
            base = os.path.basename(nombre)
            if base and not base.startswith("."):
                archivos[base] = z.read(nombre)
        if CSV_PRINCIPAL not in archivos:
            raise ValueError(f"el ZIP no contiene {CSV_PRINCIPAL} (trae: {list(archivos)})")

        filas = _contar_filas(archivos[CSV_PRINCIPAL])
        if filas < MIN_FILAS:
            raise ValueError(f"solo {filas} registros (mínimo {MIN_FILAS})")
        actual = os.path.join(BID_DIR, CSV_PRINCIPAL)
        if os.path.exists(actual):
            try:
                with open(actual, "rb") as f:
                    previas = _contar_filas(f.read())
                if filas < (1 - MAX_CAIDA) * previas:
                    raise ValueError(f"{filas} registros frente a {previas} del archivo actual (caída > {MAX_CAIDA:.0%})")
            except ValueError as e:
                if "caída" in str(e):
                    raise

        for base, datos in archivos.items():
            _escribir_atomico(os.path.join(BID_DIR, base), datos)
        _log(f"✅ BID: {filas} registros en {CSV_PRINCIPAL} ({len(archivos)} archivos) → {BID_DIR}")
        return True
    except Exception as e:
        _log(f"❌ Lista BID NO actualizada (se conserva la anterior): {e}")
        return False


def tarea_diaria() -> bool:
    print("\n" + "=" * 60)
    _log("INICIANDO ACTUALIZACIÓN BASES BID")
    print("=" * 60)
    ok = descargar_y_extraer_bid()
    print("=" * 60)
    return ok


def main():
    ap = argparse.ArgumentParser(description="Descarga la lista de sancionados del BID")
    ap.add_argument("--once", action="store_true", help="descargar una vez y salir (código 0/1)")
    args = ap.parse_args()

    if args.once:
        sys.exit(0 if tarea_diaria() else 1)

    import schedule  # solo en modo servicio
    print("=========================================================")
    print(" Servicio Programado de Actualización Bases BID          ")
    print("=========================================================")
    print(f"Las bases se descargarán y reemplazarán en:\n{BID_DIR}\n")
    schedule.every().day.at("07:00").do(tarea_diaria)
    tarea_diaria()
    print("La próxima descarga programada será a las 07:00 AM (Ctrl+C para detener).")
    while True:
        schedule.run_pending()
        time.sleep(60)


if __name__ == "__main__":
    main()
