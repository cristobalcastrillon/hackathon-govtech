"""
DIAN – Listado de Proveedores Ficticios (art. 671 E.T.) → "Bases DIAN/".

1) Localiza el PDF más reciente publicado por la DIAN. La DIAN usa dos patrones:
       https://www.dian.gov.co/Proveedores_Ficticios/Proveedores-Ficticios-DDMMYYYY.pdf
       https://www.dian.gov.co/Proveedores_Ficticios/Proveedores-Ficticios-DD-MM-YYYY.pdf
   Se prueban TODOS los días hacia atrás (hasta ~17 meses, en paralelo) y se toma la
   fecha más reciente que exista. (Antes solo se probaban 9 días por mes y un patrón:
   la copia local estaba en la versión del 10-09-2025 aunque había 11 versiones nuevas.)
   Respaldo: búsqueda en Google con Playwright.
2) Convierte TODAS las páginas del PDF a Excel con esquema fijo (antes solo la
   página 1: 167 de ~1.100 filas). El PDF tiene dos secciones y ambas se conservan:
       "RESOLUCIONES SANCIÓN DECLARATORIA PROVEEDOR FICTICIO"           → ESTADO = VIGENTE
       "CONTRIBUYENTES A QUIENES SE LES HA LEVANTADO LA DECLARATORIA"     → ESTADO = LEVANTADA
3) Valida: ≥ 900 filas (configurable con DIAN_MIN_FILAS), NIT numérico y nombre en
   ≥ 98 % de las filas, y que el número de filas de las tablas coincida (±3 %) con
   las filas con NIT detectadas en el texto del PDF. Si no valida NO se reemplaza
   nada y el proceso sale con código ≠ 0.

Salida (escritura atómica .tmp + os.replace):
    DIAN_Proveedores_Ficticios_<YYYY-MM-DD de la publicación>.pdf
    DIAN_Proveedores_Ficticios_<YYYY-MM-DD de la publicación>.xlsx
      columnas: DIRECCION SECCIONAL | NIT | NOMBRE O RAZON SOCIAL | N º RESOLUCIÓN |
                FECHA RESOLUCIÓN | PUBLICACIÓN ART 671 E.T. | FECHA PUBLICACIÓN |
                OBSERVACION | ESTADO | _pagina
    Tras guardar se eliminan las versiones anteriores DIAN_Proveedores_Ficticios_*.

Uso:
    python descargar_dian_ficticios.py --once           # busca/descarga una vez y sale (0/1)
    python descargar_dian_ficticios.py --once --force   # reprocesa aunque ya esté la versión
    python descargar_dian_ficticios.py                  # servicio: ahora y luego a diario 07:00
"""
import argparse
import concurrent.futures as cf
import io
import os
import re
import sys
import time
from datetime import datetime, date, timedelta
from pathlib import Path
from urllib.parse import quote_plus

import requests

# ── Carpeta destino ───────────────────────────────────────────
CARPETA_BASE = Path(__file__).resolve().parent.parent / "Bases DIAN"
PREFIJO = "DIAN_Proveedores_Ficticios_"

QUERY_GOOGLE = 'site:dian.gov.co "proveedores ficticios" listado'
URL_PATRONES = (
    "https://www.dian.gov.co/Proveedores_Ficticios/Proveedores-Ficticios-{d:%d%m%Y}.pdf",
    "https://www.dian.gov.co/Proveedores_Ficticios/Proveedores-Ficticios-{d:%d-%m-%Y}.pdf",
)
DIAS_ATRAS = 520
MIN_FILAS = int(os.environ.get("DIAN_MIN_FILAS", "900"))

COLUMNAS = ["DIRECCION SECCIONAL", "NIT", "NOMBRE O RAZON SOCIAL", "N º RESOLUCIÓN",
            "FECHA RESOLUCIÓN", "PUBLICACIÓN ART 671 E.T.", "FECHA PUBLICACIÓN",
            "OBSERVACION", "ESTADO", "_pagina"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
    )
}


def sep(char="─", n=65):
    print(char * n)


def _log(msg: str):
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def _escribir_atomico(ruta: Path, datos: bytes):
    tmp = Path(str(ruta) + ".tmp")
    with open(tmp, "wb") as f:
        f.write(datos)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


# ── 1. Localizar el PDF más reciente ──────────────────────────
def _existe(url: str, sesion: requests.Session) -> bool:
    try:
        r = sesion.head(url, headers=HEADERS, timeout=10, allow_redirects=True)
        if r.status_code == 200:
            ct = r.headers.get("Content-Type", "")
            return "pdf" in ct.lower() or "octet-stream" in ct.lower() or not ct
    except requests.RequestException:
        pass
    return False


def buscar_pdf_por_patron_url(dias_atras: int = DIAS_ATRAS, hilos: int = 8):
    """Devuelve (url, fecha) del PDF más reciente o (None, None)."""
    hoy = date.today()
    sesion = requests.Session()
    lote = 21
    _log(f"Buscando el PDF más reciente de la DIAN (hasta {dias_atras} días atrás)...")
    with cf.ThreadPoolExecutor(max_workers=hilos) as ex:
        for ini in range(0, dias_atras, lote):
            fechas = [hoy - timedelta(days=i) for i in range(ini, min(ini + lote, dias_atras))]
            tareas = {ex.submit(_existe, p.format(d=d), sesion): (d, p.format(d=d))
                      for d in fechas for p in URL_PATRONES}
            hallados = [tareas[f] for f in cf.as_completed(tareas) if f.result()]
            if hallados:
                d, url = max(hallados)
                _log(f"Encontrado: {url}")
                return url, d
    return None, None


def buscar_pdf_con_playwright(query: str):
    """Respaldo: busca en Google el primer PDF de proveedores ficticios en dian.gov.co."""
    _log("Buscando con Playwright en Google...")
    try:
        import asyncio
        from playwright.sync_api import sync_playwright
        asyncio.set_event_loop(asyncio.new_event_loop())
        p = sync_playwright().start()
        try:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_extra_http_headers({"Accept-Language": "es-CO,es;q=0.9"})
            page.goto(f"https://www.google.com/search?q={quote_plus(query)}&num=10",
                      wait_until="domcontentloaded", timeout=20_000)
            try:
                page.wait_for_selector("div#search a", timeout=8_000)
            except Exception:
                pass
            links = page.eval_on_selector_all(
                "div#search a[href]",
                "els => els.map(el => el.href).filter(h => h.includes('dian.gov.co'))")
            browser.close()
        finally:
            p.stop()
        for link in links:
            if link.lower().split("?")[0].endswith(".pdf") and "fictici" in link.lower():
                m = re.search(r"(\d{2})-?(\d{2})-?(\d{4})\.pdf", link)
                d = None
                if m:
                    try:
                        d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                    except ValueError:
                        d = None
                return link, d
    except Exception as e:
        _log(f"Playwright no disponible o error: {e}")
    return None, None


def descargar_archivo(url: str) -> bytes:
    r = requests.get(url, headers=HEADERS, timeout=(20, 120))
    if r.status_code != 200:
        raise ValueError(f"HTTP {r.status_code} al descargar {url}")
    if not r.content.startswith(b"%PDF"):
        raise ValueError("el archivo descargado no es un PDF")
    if len(r.content) < 50_000:
        raise ValueError(f"PDF demasiado pequeño ({len(r.content)} bytes)")
    return r.content


# ── 2. PDF → filas con esquema fijo ───────────────────────────
def _limpiar(c) -> str:
    return " ".join(str(c or "").split())


_RE_FILA_TEXTO = re.compile(r"\s(\d{5,12})(?=\S)")


def pdf_a_filas(pdf_bytes: bytes) -> tuple:
    """Devuelve (filas, filas_en_texto, actualizada_al) de TODAS las páginas."""
    import pdfplumber
    filas = []
    filas_texto = 0
    actualizada = ""
    estado = "VIGENTE"
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for num, pagina in enumerate(pdf.pages, 1):
            texto = pagina.extract_text() or ""
            m = re.search(r"ACTUALIZADA AL ([0-9A-ZÁÉÍÓÚ ]+?\d{4})", texto.upper())
            if m and not actualizada:
                actualizada = m.group(1).title()
            if "LEVANTADO LA DECLARATORIA" in texto.upper():
                estado_pagina_inicio = "LEVANTADA"
            else:
                estado_pagina_inicio = None
            for linea in texto.split("\n"):
                if _RE_FILA_TEXTO.search(" " + linea):
                    filas_texto += 1
            for tabla in pagina.extract_tables():
                for celdas in tabla:
                    celdas = [_limpiar(c) for c in celdas]
                    if not any(celdas):
                        continue
                    if celdas[0].upper().startswith("DIRECCION") or celdas[1:2] == ["NIT"]:
                        # encabezado: 8 columnas (con OBSERVACION) = sección de declaratorias levantadas
                        estado = "LEVANTADA" if (len(celdas) >= 8 or estado_pagina_inicio) else "VIGENTE"
                        continue
                    if len(celdas) < 7:
                        filas.append({"_invalida": True, "_pagina": num, "raw": " | ".join(celdas)})
                        continue
                    est = "LEVANTADA" if len(celdas) >= 8 else estado
                    filas.append({
                        "DIRECCION SECCIONAL": celdas[0],
                        "NIT": re.sub(r"\D", "", celdas[1].split("-")[0]),  # sin dígito de verificación
                        "NOMBRE O RAZON SOCIAL": celdas[2],
                        "N º RESOLUCIÓN": celdas[3],
                        "FECHA RESOLUCIÓN": celdas[4],
                        "PUBLICACIÓN ART 671 E.T.": celdas[5],
                        "FECHA PUBLICACIÓN": celdas[6],
                        "OBSERVACION": celdas[7] if len(celdas) >= 8 else "",
                        "ESTADO": est,
                        "_pagina": num,
                    })
    return filas, filas_texto, actualizada


def validar_filas(filas: list, filas_texto: int) -> list:
    buenas = [f for f in filas if not f.get("_invalida") and f["NIT"] and f["NOMBRE O RAZON SOCIAL"]]
    if len(buenas) < MIN_FILAS:
        raise ValueError(f"solo {len(buenas)} filas válidas (mínimo {MIN_FILAS})")
    if len(buenas) < 0.98 * len(filas):
        raise ValueError(f"{len(filas) - len(buenas)} de {len(filas)} filas sin NIT o nombre")
    if filas_texto and abs(len(buenas) - filas_texto) > 0.03 * filas_texto:
        raise ValueError(f"las tablas dieron {len(buenas)} filas pero el texto del PDF tiene {filas_texto}")
    return buenas


def pdf_a_excel(pdf_bytes: bytes, ruta_excel: Path) -> bool:
    """Compatibilidad: convierte y guarda (lanza si no valida)."""
    import pandas as pd
    filas, filas_texto, _ = pdf_a_filas(pdf_bytes)
    buenas = validar_filas(filas, filas_texto)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(buenas, columns=COLUMNAS).to_excel(writer, sheet_name="Proveedores_Ficticios", index=False)
    _escribir_atomico(ruta_excel, buf.getvalue())
    return True


def _versiones_locales() -> list:
    return sorted(CARPETA_BASE.glob(f"{PREFIJO}*"))


def ejecutar_descarga(force: bool = False) -> bool:
    """Busca, descarga, valida y guarda. True = la copia local quedó al día."""
    sep("═")
    _log("DIAN – PROVEEDORES FICTICIOS")
    sep("═")
    CARPETA_BASE.mkdir(exist_ok=True)

    url, fecha = buscar_pdf_por_patron_url()
    if not url:
        url, fecha = buscar_pdf_con_playwright(QUERY_GOOGLE)
    if not url:
        _log("❌ No se pudo localizar el PDF de proveedores ficticios.")
        return False
    etiqueta = fecha.strftime("%Y-%m-%d") if fecha else datetime.now().strftime("%Y-%m-%d")
    ruta_pdf = CARPETA_BASE / f"{PREFIJO}{etiqueta}.pdf"
    ruta_xlsx = CARPETA_BASE / f"{PREFIJO}{etiqueta}.xlsx"
    if ruta_xlsx.exists() and ruta_pdf.exists() and not force:
        _log(f"✅ Ya está la versión más reciente ({ruta_xlsx.name}); no se descarga de nuevo.")
        return True

    try:
        import pandas as pd
        contenido = descargar_archivo(url)
        _log(f"PDF descargado: {len(contenido):,} bytes. Convirtiendo TODAS las páginas...")
        filas, filas_texto, actualizada = pdf_a_filas(contenido)
        buenas = validar_filas(filas, filas_texto)
        vig = sum(1 for f in buenas if f["ESTADO"] == "VIGENTE")
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            pd.DataFrame(buenas, columns=COLUMNAS).to_excel(writer, sheet_name="Proveedores_Ficticios", index=False)
        _escribir_atomico(ruta_pdf, contenido)
        _escribir_atomico(ruta_xlsx, buf.getvalue())
        for viejo in _versiones_locales():
            if viejo not in (ruta_pdf, ruta_xlsx) and not viejo.name.endswith(".tmp"):
                viejo.unlink()
                _log(f"   Eliminada versión anterior: {viejo.name}")
        _log(f"✅ DIAN: {len(buenas)} filas ({vig} vigentes, {len(buenas) - vig} levantadas; "
             f"texto PDF: {filas_texto}) – actualizada al {actualizada or '?'} → {ruta_xlsx.name}")
        return True
    except Exception as e:
        _log(f"❌ Lista DIAN NO actualizada (se conserva la anterior): {e}")
        return False


def main():
    ap = argparse.ArgumentParser(description="Descarga el listado DIAN de proveedores ficticios")
    ap.add_argument("--once", action="store_true", help="ejecutar una vez y salir (código 0/1)")
    ap.add_argument("--force", action="store_true", help="reprocesar aunque ya exista la versión")
    args = ap.parse_args()

    if args.once:
        sys.exit(0 if ejecutar_descarga(force=args.force) else 1)

    import schedule  # solo en modo servicio
    print(f"   Carpeta destino: {CARPETA_BASE}")
    ejecutar_descarga(force=args.force)
    schedule.every().day.at("07:00").do(ejecutar_descarga)
    print("   Programado: revisión diaria a las 07:00 (Ctrl+C para detener)\n")
    try:
        while True:
            schedule.run_pending()
            time.sleep(60)
    except KeyboardInterrupt:
        print("\n   Scheduler detenido.\n")


if __name__ == "__main__":
    main()
