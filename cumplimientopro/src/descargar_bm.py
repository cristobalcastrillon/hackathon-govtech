"""
Guarda una copia local de la lista de firmas e individuos inhabilitados del Banco
Mundial en "Bases Banco Mundial/Lista_Restringida_Banco_Mundial.xlsx".

La búsqueda en línea (buscar_bm.py) consulta la API del Banco Mundial directamente;
este archivo es un respaldo/auditoría con la misma fuente. Antes se raspaba la tabla
HTML con Playwright (frágil: la carpeta estaba vacía); ahora se usa la misma API JSON
que buscar_bm (con renovación automática de la API key si expira).

Validación: ≥ 500 registros y caída ≤ 20 % frente al Excel actual. Escritura atómica
(.tmp + os.replace). Si no valida no se toca el archivo y el proceso sale ≠ 0.

Uso:
    python descargar_bm.py --once     # una descarga y sale (0 = OK, 1 = falló)
    python descargar_bm.py            # servicio: ahora y luego a diario 07:00
"""
import argparse
import io
import os
import sys
import time
from datetime import datetime

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SRC_DIR) if os.path.basename(SRC_DIR) == 'src' else SRC_DIR
BM_DIR = os.path.join(BASE_DIR, "Bases Banco Mundial")
RUTA_EXCEL = os.path.join(BM_DIR, "Lista_Restringida_Banco_Mundial.xlsx")
URL_BM = "https://www.worldbank.org/en/projects-operations/procurement/debarred-firms"

MIN_REGISTROS = 500
MAX_CAIDA = 0.20

sys.path.insert(0, SRC_DIR)


def _log(msg: str):
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def _escribir_atomico(ruta: str, datos: bytes):
    tmp = ruta + ".tmp"
    with open(tmp, "wb") as f:
        f.write(datos)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


def raspar_bm_a_excel() -> bool:
    """(Nombre histórico) Descarga la lista por la API y la guarda en Excel."""
    import pandas as pd
    import buscar_bm

    os.makedirs(BM_DIR, exist_ok=True)
    _log("Descargando lista de inhabilitados del Banco Mundial (API)...")
    try:
        firmas = buscar_bm._descargar_firmas()   # valida estructura y mínimo; lanza si falla
        filas = []
        for f in firmas:
            r = buscar_bm.formatear_registro(f)
            r["elig_stat"] = f.get("ELIG_STAT") or ""
            r["debar_type"] = f.get("DEBAR_TYPE") or ""
            filas.append(r)
        df = pd.DataFrame(filas)
        if len(df) < MIN_REGISTROS:
            raise ValueError(f"solo {len(df)} registros (mínimo {MIN_REGISTROS})")
        if os.path.exists(RUTA_EXCEL):
            try:
                previas = len(pd.read_excel(RUTA_EXCEL, dtype=str))
            except Exception:
                previas = 0
            if previas and len(df) < (1 - MAX_CAIDA) * previas:
                raise ValueError(f"{len(df)} registros frente a {previas} del archivo actual (caída > {MAX_CAIDA:.0%})")
        buf = io.BytesIO()
        df.to_excel(buf, index=False, engine="openpyxl")
        _escribir_atomico(RUTA_EXCEL, buf.getvalue())
        _log(f"✅ Banco Mundial: {len(df)} registros → {RUTA_EXCEL}")
        return True
    except Exception as e:
        _log(f"❌ Lista Banco Mundial NO actualizada (se conserva la anterior): {e}")
        return False


def tarea_diaria() -> bool:
    print("\n" + "=" * 60)
    _log("INICIANDO ACTUALIZACIÓN BANCO MUNDIAL")
    print("=" * 60)
    ok = raspar_bm_a_excel()
    print("=" * 60)
    return ok


def main():
    ap = argparse.ArgumentParser(description="Copia local de la lista de inhabilitados del Banco Mundial")
    ap.add_argument("--once", action="store_true", help="descargar una vez y salir (código 0/1)")
    args = ap.parse_args()

    if args.once:
        sys.exit(0 if tarea_diaria() else 1)

    import schedule  # solo en modo servicio
    print(f"La base se guardará en:\n{BM_DIR}\n")
    schedule.every().day.at("07:00").do(tarea_diaria)
    tarea_diaria()
    print("Siguiente extracción programada todos los días a las 07:00 AM (Ctrl+C para detener).")
    while True:
        schedule.run_pending()
        time.sleep(60)


if __name__ == "__main__":
    main()
