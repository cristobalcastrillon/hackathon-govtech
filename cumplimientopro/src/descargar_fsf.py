"""
Descarga el EU Financial Sanctions File (FSF): lista consolidada de personas,
grupos y entidades sujetos a sanciones financieras de la Unión Europea, en
"Bases FSF/".

Fuente principal: enlace público del CSV completo (no requiere iniciar sesión):
    https://webgate.ec.europa.eu/fsd/fsf/public/files/csvFullSanctionsList/content?token=dG9rZW4tMjAxNw
El servidor sugiere un nombre tipo "20260922-FULL-1_0.csv" (fecha de publicación);
se conserva ese nombre para que el lector (que toma el CSV más reciente por nombre)
use siempre el último, y tras reemplazar se eliminan los CSV anteriores de la carpeta.

Respaldo opcional: inicio de sesión en el portal con Playwright usando las
variables de entorno FSF_EMAIL y FSF_PASSWORD (ya NO hay credenciales en el código).

Validación antes de reemplazar: separador ';', columnas Entity_logical_id y
Naal_wholename, ≥ 20.000 filas, ≥ 3.000 entidades y caída ≤ 20 % frente al CSV actual.
Escritura atómica (.tmp + os.replace). Si no valida no se toca nada y sale ≠ 0.

Uso:
    python descargar_fsf.py --once     # una descarga y sale (0 = OK, 1 = falló)
    python descargar_fsf.py            # servicio: ahora y luego a diario 07:00
"""
import argparse
import csv
import glob
import io
import os
import re
import sys
import time
from datetime import datetime

import requests

URL_FSF_CSV = ("https://webgate.ec.europa.eu/fsd/fsf/public/files/csvFullSanctionsList/"
               "content?token=dG9rZW4tMjAxNw")
URL_FSF = "https://webgate.ec.europa.eu/fsd/fsf"

MIN_FILAS = 20_000
MIN_ENTIDADES = 3_000
MAX_CAIDA = 0.20

SRC_DIR  = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SRC_DIR) if os.path.basename(SRC_DIR) == "src" else SRC_DIR
FSF_DIR  = os.path.join(BASE_DIR, "Bases FSF")

_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "text/csv,text/plain,*/*",
    "Referer": "https://webgate.ec.europa.eu/",
}


def _log(msg: str):
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def _escribir_atomico(ruta: str, datos: bytes):
    tmp = ruta + ".tmp"
    with open(tmp, "wb") as f:
        f.write(datos)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


def contar(datos: bytes) -> tuple:
    """(filas, entidades, fecha_archivo) del CSV FSF; ValueError si no tiene el formato."""
    texto = datos.decode("utf-8-sig", errors="replace")
    if texto.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
        raise ValueError("se recibió una página HTML en vez del CSV")
    csv.field_size_limit(10 ** 9)
    lector = csv.reader(io.StringIO(texto), delimiter=";")
    cab = next(lector, [])
    for c in ("Entity_logical_id", "Naal_wholename"):
        if c not in cab:
            raise ValueError(f"falta la columna {c}")
    i_ent = cab.index("Entity_logical_id")
    i_fecha = cab.index("Date_file") if "Date_file" in cab else None
    filas, ents, fecha = 0, set(), ""
    for f in lector:
        if len(f) <= i_ent:
            continue
        filas += 1
        ents.add(f[i_ent])
        if i_fecha is not None and not fecha and len(f) > i_fecha:
            fecha = f[i_fecha]
    return filas, len(ents), fecha


def _csv_actuales() -> list:
    return sorted(glob.glob(os.path.join(FSF_DIR, "*.csv")) + glob.glob(os.path.join(FSF_DIR, "*.CSV")))


def validar(datos: bytes) -> tuple:
    filas, ents, fecha = contar(datos)
    if filas < MIN_FILAS or ents < MIN_ENTIDADES:
        raise ValueError(f"solo {filas} filas / {ents} entidades (mínimo {MIN_FILAS}/{MIN_ENTIDADES})")
    actuales = _csv_actuales()
    if actuales:
        try:
            with open(actuales[-1], "rb") as f:
                pf, pe, _ = contar(f.read())
            if ents < (1 - MAX_CAIDA) * pe:
                raise ValueError(f"{ents} entidades frente a {pe} del archivo actual (caída > {MAX_CAIDA:.0%})")
        except ValueError as e:
            if "caída" in str(e):
                raise
    return filas, ents, fecha


def _nombre_destino(content_disposition: str, fecha_archivo: str) -> str:
    m = re.search(r'filename="?([^";]+)"?', content_disposition or "")
    nombre = os.path.basename(m.group(1)) if m else ""
    if re.fullmatch(r"\d{8}-FULL[\w.\-()]*\.csv", nombre, flags=re.I):
        return nombre
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", fecha_archivo or "")
    pref = f"{m.group(3)}{m.group(2)}{m.group(1)}" if m else datetime.now().strftime("%Y%m%d")
    return f"{pref}-FULL.csv"


def _guardar(datos: bytes, nombre: str, filas: int, ents: int, fecha: str) -> str:
    os.makedirs(FSF_DIR, exist_ok=True)
    ruta = os.path.join(FSF_DIR, nombre)
    _escribir_atomico(ruta, datos)
    for viejo in _csv_actuales():
        if os.path.abspath(viejo) != os.path.abspath(ruta):
            os.remove(viejo)
            _log(f"   Eliminado CSV anterior: {os.path.basename(viejo)}")
    _log(f"✅ FSF: {nombre} — {filas:,} filas, {ents:,} entidades (fecha del archivo {fecha}) "
         f"({len(datos)/1024:,.0f} KB)")
    return ruta


def descargar_publico() -> str:
    """Descarga por el enlace público. Devuelve la ruta guardada; lanza si falla."""
    _log("Descargando EU Financial Sanctions File (enlace público)...")
    resp = requests.get(URL_FSF_CSV, headers=_HEADERS, timeout=(30, 300), allow_redirects=True)
    if resp.status_code != 200:
        raise ValueError(f"HTTP {resp.status_code}")
    filas, ents, fecha = validar(resp.content)
    nombre = _nombre_destino(resp.headers.get("Content-Disposition", ""), fecha)
    return _guardar(resp.content, nombre, filas, ents, fecha)


def descargar_con_login() -> str:
    """Respaldo: inicia sesión en el portal FSF (requiere FSF_EMAIL y FSF_PASSWORD)."""
    email = os.environ.get("FSF_EMAIL", "")
    pwd = os.environ.get("FSF_PASSWORD", "")
    if not email or not pwd:
        raise ValueError("respaldo con inicio de sesión no configurado (FSF_EMAIL / FSF_PASSWORD)")
    import asyncio
    from playwright.sync_api import sync_playwright

    asyncio.set_event_loop(asyncio.new_event_loop())
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(accept_downloads=True, user_agent=_HEADERS["User-Agent"])
        page = ctx.new_page()
        try:
            page.goto(URL_FSF, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("#username, input[type='email'], input[name='username']", timeout=20000)
            page.fill("#username, input[type='email'], input[name='username']", email)
            page.keyboard.press("Enter")
            page.wait_for_selector("input[type='password']:not(#zpassword)", timeout=30000, state="visible")
            try:
                page.click(".verif-method-dd-placeholder", timeout=8000)
                page.evaluate("""() => {
                    for (const opt of document.querySelectorAll('.verif-method-dd-option')) {
                        const t = opt.querySelector('.verif-method-dd-option__title');
                        if (t && t.textContent.trim() === 'Password') { opt.click(); return true; }
                    }
                    return false;
                }""")
            except Exception:
                pass
            page.fill("input[type='password']:not(#zpassword)", pwd)
            try:
                page.click("input[type='submit'], button[type='submit'], button:has-text('Sign in')", timeout=10000)
            except Exception:
                page.keyboard.press("Enter")
            try:
                page.wait_for_url("**/fsd/fsf**", timeout=30000)
            except Exception:
                pass
            page.wait_for_load_state("load", timeout=30000)
            page.evaluate("""() => {
                document.querySelectorAll('.modal').forEach(m => { m.style.display = 'none'; m.classList.remove('in'); });
                document.querySelectorAll('.modal-backdrop').forEach(b => b.remove());
                document.body.classList.remove('modal-open');
            }""")
            enlaces = page.locator("a[href*='csv' i], a:has-text('CSV')").all()
            if not enlaces:
                raise ValueError("no se encontró el enlace CSV en el portal FSF")
            with page.expect_download(timeout=120000) as dl_info:
                enlaces[0].click()
            descarga = dl_info.value
            with open(descarga.path(), "rb") as f:
                datos = f.read()
            filas, ents, fecha = validar(datos)
            nombre = _nombre_destino(f'filename="{descarga.suggested_filename or ""}"', fecha)
            return _guardar(datos, nombre, filas, ents, fecha)
        finally:
            ctx.close()
            browser.close()
    finally:
        pw.stop()


def descargar_fsf() -> bool:
    try:
        descargar_publico()
        return True
    except Exception as e:
        _log(f"⚠️  Descarga pública FSF falló: {e}")
    try:
        descargar_con_login()
        return True
    except Exception as e:
        _log(f"❌ Lista FSF NO actualizada (se conserva la anterior): {e}")
        return False


def tarea_diaria() -> bool:
    print("=" * 60)
    _log("INICIANDO ACTUALIZACIÓN – EU Financial Sanctions File (FSF)")
    ok = descargar_fsf()
    print("=" * 60)
    return ok


def main():
    ap = argparse.ArgumentParser(description="Descarga la lista de sanciones financieras de la UE (FSF)")
    ap.add_argument("--once", action="store_true", help="descargar una vez y salir (código 0/1)")
    args = ap.parse_args()

    if args.once:
        sys.exit(0 if tarea_diaria() else 1)

    import schedule  # solo en modo servicio
    print(f"Destino: {FSF_DIR}\n")
    schedule.every().day.at("07:00").do(tarea_diaria)
    tarea_diaria()
    print("Próxima descarga programada: 07:00 AM (Ctrl+C para detener).")
    while True:
        schedule.run_pending()
        time.sleep(60)


if __name__ == "__main__":
    main()
