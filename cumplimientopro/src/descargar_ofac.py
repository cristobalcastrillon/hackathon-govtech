"""
Descarga las listas de OFAC (Tesoro de EE.UU.) en "bases OFAC/".

Archivos (formato CSV "legacy" sin encabezado, codificación latin-1):
    SDN.CSV        lista SDN (12 columnas: ent_num, nombre, tipo, programa, …, remarks)
    ALT.CSV        alias de la SDN (5 columnas: ent_num, alt_num, tipo, alias, remarks)
    ADD.CSV        direcciones de la SDN (6 columnas)
    CONS_PRIM.CSV  lista consolidada no-SDN (12 columnas)
    CONS_ALT.CSV   alias de la consolidada (5 columnas)
    CONS_ADD.CSV   direcciones de la consolidada (6 columnas)

Cada archivo se descarga a memoria, se valida (filas mínimas, número de columnas
y que no caiga más de 20 % frente al archivo actual) y solo entonces se escribe
con escritura atómica (.tmp + os.replace). Si un archivo no valida se conserva
el anterior y el proceso termina con código ≠ 0.

Uso:
    python descargar_ofac.py --once     # una descarga y sale (0 = OK, 1 = falló algo)
    python descargar_ofac.py            # servicio: descarga ahora y luego a diario 07:00
"""
import argparse
import csv
import io
import os
import sys
import time
from datetime import datetime

import requests

URL_BASE = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/"

# archivo -> (columnas esperadas, filas mínimas)
ARCHIVOS = {
    "SDN.CSV":       (12, 15000),
    "ALT.CSV":       (5, 15000),
    "ADD.CSV":       (6, 15000),
    "CONS_PRIM.CSV": (12, 200),
    "CONS_ALT.CSV":  (5, 300),
    "CONS_ADD.CSV":  (6, 200),
}
# Compatibilidad con código que importaba estas constantes
URL_SDN = URL_BASE + "SDN.CSV"
URL_CONS_PRIM = URL_BASE + "CONS_PRIM.CSV"

MAX_CAIDA = 0.20   # rechazar si el archivo nuevo tiene >20 % menos filas que el actual

# Directorio raíz del proyecto (un nivel arriba de src si este script está en src)
SRC_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SRC_DIR) if os.path.basename(SRC_DIR) == 'src' else SRC_DIR
OFAC_DIR = os.path.join(BASE_DIR, "bases OFAC")


def _log(msg: str):
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def _escribir_atomico(ruta: str, datos: bytes):
    tmp = ruta + ".tmp"
    with open(tmp, "wb") as f:
        f.write(datos)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


def _filas_validas(datos: bytes, ncols: int) -> tuple:
    """(filas con el número de columnas esperado y ent_num numérico, filas totales)."""
    texto = datos.decode("latin-1")
    buenas = total = 0
    for fila in csv.reader(io.StringIO(texto)):
        if not fila or (len(fila) == 1 and fila[0].strip() in ("", "\x1a")):
            continue  # línea final con Ctrl-Z
        total += 1
        if len(fila) == ncols and fila[0].strip().isdigit():
            buenas += 1
    return buenas, total


def _validar(nombre: str, datos: bytes) -> int:
    ncols, minimo = ARCHIVOS[nombre]
    if datos[:15].lstrip().lower().startswith((b"<!doctype", b"<html")):
        raise ValueError("se recibió una página HTML en vez del CSV")
    buenas, total = _filas_validas(datos, ncols)
    if buenas < minimo:
        raise ValueError(f"solo {buenas} filas válidas (mínimo {minimo})")
    if buenas < 0.99 * total:
        raise ValueError(f"{total - buenas} de {total} filas sin {ncols} columnas")
    ruta = os.path.join(OFAC_DIR, nombre)
    if os.path.exists(ruta):
        with open(ruta, "rb") as f:
            previas, _ = _filas_validas(f.read(), ncols)
        if previas and buenas < (1 - MAX_CAIDA) * previas:
            raise ValueError(f"{buenas} filas frente a {previas} del archivo actual (caída > {MAX_CAIDA:.0%})")
    return buenas


def descargar_archivo(url, nombre_archivo) -> bool:
    """Descarga, valida y reemplaza un archivo. True si quedó actualizado."""
    os.makedirs(OFAC_DIR, exist_ok=True)
    ruta_completa = os.path.join(OFAC_DIR, nombre_archivo)
    _log(f"Descargando {nombre_archivo}...")
    try:
        response = requests.get(url, timeout=(30, 180))
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        datos = response.content
        filas = _validar(nombre_archivo, datos)
        _escribir_atomico(ruta_completa, datos)
        _log(f"✅ {nombre_archivo}: {filas:,} registros ({len(datos)/1024:,.0f} KB) → {ruta_completa}")
        return True
    except Exception as e:
        _log(f"❌ {nombre_archivo} NO actualizado (se conserva el anterior): {e}")
        return False


def tarea_diaria() -> bool:
    print("\n" + "=" * 50)
    _log("INICIANDO DESCARGA DE LISTAS OFAC")
    print("=" * 50)
    resultados = [descargar_archivo(URL_BASE + n, n) for n in ARCHIVOS]
    ok = all(resultados)
    print("=" * 50)
    _log("Tarea finalizada: " + ("todo actualizado" if ok else f"{resultados.count(False)} archivo(s) con error"))
    return ok


def main():
    ap = argparse.ArgumentParser(description="Descarga listas OFAC")
    ap.add_argument("--once", action="store_true", help="descargar una vez y salir (código 0/1)")
    args = ap.parse_args()

    if args.once:
        sys.exit(0 if tarea_diaria() else 1)

    import schedule  # solo en modo servicio (no está en la imagen por defecto)
    print("==================================================")
    print(" Servicio Programado de Actualización Listas OFAC ")
    print("==================================================")
    print(f"Las bases se descargarán y reemplazarán en:\n{OFAC_DIR}\n")
    schedule.every().day.at("07:00").do(tarea_diaria)
    tarea_diaria()
    print("Siguiente descarga programada todos los días a las 07:00 AM (Ctrl+C para detener).")
    while True:
        schedule.run_pending()
        time.sleep(60)


if __name__ == "__main__":
    main()
