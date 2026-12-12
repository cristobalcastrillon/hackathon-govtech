"""
EU Financial Sanctions File (FSF): lista consolidada de sanciones financieras de la UE.

Enlace público del CSV completo (separador ';'); respaldo opcional iniciando sesión
en el portal con FSF_EMAIL / FSF_PASSWORD. Se conserva el nombre que sugiere el
servidor ("20260922-FULL-1_0.csv") para que la búsqueda tome siempre el más reciente.
"""
from __future__ import annotations

import csv
import io
import logging
import re
from datetime import datetime

import requests

from .. import config
from . import MAX_CAIDA, UA, escribir_atomico

log = logging.getLogger(__name__)

URL_FSF_CSV = ("https://webgate.ec.europa.eu/fsd/fsf/public/files/csvFullSanctionsList/"
               "content?token=dG9rZW4tMjAxNw")
URL_FSF = "https://webgate.ec.europa.eu/fsd/fsf"
MIN_FILAS = 20_000
MIN_ENTIDADES = 3_000
_HEADERS = {"User-Agent": UA, "Accept": "text/csv,text/plain,*/*", "Referer": "https://webgate.ec.europa.eu/"}


def directorio():
    return config.dir_lista("fsf")


def csv_actuales() -> list:
    d = directorio()
    return sorted(list(d.glob("*.csv")) + list(d.glob("*.CSV"))) if d.exists() else []


def contar(datos: bytes) -> tuple:
    """(filas, entidades, fecha_archivo); ValueError si no tiene el formato."""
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


def validar(datos: bytes) -> tuple:
    filas, ents, fecha = contar(datos)
    if filas < MIN_FILAS or ents < MIN_ENTIDADES:
        raise ValueError(f"solo {filas} filas / {ents} entidades (mínimo {MIN_FILAS}/{MIN_ENTIDADES})")
    actuales = csv_actuales()
    if actuales:
        try:
            _, pe, _ = contar(actuales[-1].read_bytes())
        except ValueError:
            pe = 0
        if pe and ents < (1 - MAX_CAIDA) * pe:
            raise ValueError(f"{ents} entidades frente a {pe} del archivo actual (caída > {MAX_CAIDA:.0%})")
    return filas, ents, fecha


def nombre_destino(content_disposition: str, fecha_archivo: str) -> str:
    m = re.search(r'filename="?([^";]+)"?', content_disposition or "")
    nombre = m.group(1).rsplit("/", 1)[-1] if m else ""
    if re.fullmatch(r"\d{8}-FULL[\w.\-()]*\.csv", nombre, flags=re.I):
        return nombre
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", fecha_archivo or "")
    pref = f"{m.group(3)}{m.group(2)}{m.group(1)}" if m else datetime.now().strftime("%Y%m%d")
    return f"{pref}-FULL.csv"


def _guardar(datos: bytes, nombre: str, filas: int, ents: int, fecha: str) -> None:
    ruta = directorio() / nombre
    escribir_atomico(ruta, datos)
    for viejo in csv_actuales():
        if viejo.resolve() != ruta.resolve():
            viejo.unlink()
    log.info("✅ FSF: %s — %s filas, %s entidades (archivo del %s)", nombre, f"{filas:,}", f"{ents:,}", fecha)


def descargar_publico() -> None:
    r = requests.get(URL_FSF_CSV, headers=_HEADERS, timeout=(30, 300), allow_redirects=True)
    if r.status_code != 200:
        raise ValueError(f"HTTP {r.status_code}")
    filas, ents, fecha = validar(r.content)
    _guardar(r.content, nombre_destino(r.headers.get("Content-Disposition", ""), fecha), filas, ents, fecha)


def descargar_con_login() -> None:
    """Respaldo: inicia sesión en el portal FSF (FSF_EMAIL / FSF_PASSWORD)."""
    email, pwd = config.clave("FSF_EMAIL"), config.clave("FSF_PASSWORD")
    if not email or not pwd:
        raise ValueError("respaldo con inicio de sesión no configurado (FSF_EMAIL / FSF_PASSWORD)")
    from ..navegador import abrir_pagina
    with abrir_pagina(user_agent=UA) as page:
        page.goto(URL_FSF, wait_until="domcontentloaded", timeout=60000)
        campo = "#username, input[type='email'], input[name='username']"
        page.wait_for_selector(campo, timeout=20000)
        page.fill(campo, email)
        page.keyboard.press("Enter")
        clave_sel = "input[type='password']:not(#zpassword)"
        page.wait_for_selector(clave_sel, timeout=30000, state="visible")
        try:
            page.click(".verif-method-dd-placeholder", timeout=8000)
            page.evaluate("""() => {
                for (const o of document.querySelectorAll('.verif-method-dd-option')) {
                    const t = o.querySelector('.verif-method-dd-option__title');
                    if (t && t.textContent.trim() === 'Password') { o.click(); return; }
                }}""")
        except Exception:
            pass
        page.fill(clave_sel, pwd)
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
        with page.expect_download(timeout=120000) as dl:
            enlaces[0].click()
        descarga = dl.value
        with open(descarga.path(), "rb") as f:
            datos = f.read()
    filas, ents, fecha = validar(datos)
    _guardar(datos, nombre_destino(f'filename="{descarga.suggested_filename or ""}"', fecha), filas, ents, fecha)


def descargar() -> bool:
    try:
        descargar_publico()
        return True
    except Exception as e:
        log.warning("Descarga pública FSF falló: %s", e)
    try:
        descargar_con_login()
        return True
    except Exception as e:
        log.error("❌ Lista FSF no actualizada (se conserva la anterior): %s", e)
        return False
