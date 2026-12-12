"""
DIAN – Listado de Proveedores Ficticios (art. 671 E.T.).

1) Localiza el PDF más reciente. La DIAN publica con dos patrones de URL:
       .../Proveedores_Ficticios/Proveedores-Ficticios-DDMMYYYY.pdf
       .../Proveedores_Ficticios/Proveedores-Ficticios-DD-MM-YYYY.pdf
   Se prueban todos los días hacia atrás (en paralelo) y se toma el más reciente.
   Respaldo: búsqueda en Google con Playwright.
2) Convierte TODAS las páginas a Excel con esquema fijo. El PDF tiene dos secciones:
   declaratorias vigentes (ESTADO = VIGENTE) y levantadas (ESTADO = LEVANTADA).
3) Valida: ≥ DIAN_MIN_FILAS filas (900), NIT y nombre en ≥ 98 % y que las filas de
   las tablas coincidan (±3 %) con las filas con NIT del texto del PDF.
"""
from __future__ import annotations

import concurrent.futures as cf
import io
import logging
import re
from datetime import date, datetime, timedelta
from urllib.parse import quote_plus

import requests

from .. import config
from . import UA, escribir_atomico

log = logging.getLogger(__name__)

PREFIJO = "DIAN_Proveedores_Ficticios_"
QUERY_GOOGLE = 'site:dian.gov.co "proveedores ficticios" listado'
URL_PATRONES = (
    "https://www.dian.gov.co/Proveedores_Ficticios/Proveedores-Ficticios-{d:%d%m%Y}.pdf",
    "https://www.dian.gov.co/Proveedores_Ficticios/Proveedores-Ficticios-{d:%d-%m-%Y}.pdf",
)
DIAS_ATRAS = 520
COLUMNAS = ["DIRECCION SECCIONAL", "NIT", "NOMBRE O RAZON SOCIAL", "N º RESOLUCIÓN",
            "FECHA RESOLUCIÓN", "PUBLICACIÓN ART 671 E.T.", "FECHA PUBLICACIÓN",
            "OBSERVACION", "ESTADO", "_pagina"]
HEADERS = {"User-Agent": UA}
_RE_FILA_TEXTO = re.compile(r"\s(\d{5,12})(?=\S)")


def directorio():
    return config.dir_lista("dian")


def min_filas() -> int:
    return int(config.clave("DIAN_MIN_FILAS", "900") or 900)


def _existe(url: str, sesion: requests.Session) -> bool:
    try:
        r = sesion.head(url, headers=HEADERS, timeout=10, allow_redirects=True)
        if r.status_code == 200:
            ct = r.headers.get("Content-Type", "").lower()
            return "pdf" in ct or "octet-stream" in ct or not ct
    except requests.RequestException:
        pass
    return False


def buscar_pdf_por_patron_url(dias_atras: int = DIAS_ATRAS, hilos: int = 8, hoy: date | None = None):
    """(url, fecha) del PDF más reciente o (None, None)."""
    hoy = hoy or date.today()
    sesion = requests.Session()
    lote = 21
    with cf.ThreadPoolExecutor(max_workers=hilos) as ex:
        for ini in range(0, dias_atras, lote):
            fechas = [hoy - timedelta(days=i) for i in range(ini, min(ini + lote, dias_atras))]
            tareas = {ex.submit(_existe, p.format(d=d), sesion): (d, p.format(d=d))
                      for d in fechas for p in URL_PATRONES}
            hallados = [tareas[f] for f in cf.as_completed(tareas) if f.result()]
            if hallados:
                d, url = max(hallados)
                log.info("PDF DIAN encontrado: %s", url)
                return url, d
    return None, None


def fecha_de_url(url: str):
    m = re.search(r"(\d{2})-?(\d{2})-?(\d{4})\.pdf", url)
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def buscar_pdf_con_google(query: str = QUERY_GOOGLE):
    """Respaldo: primer PDF de proveedores ficticios en dian.gov.co según Google."""
    try:
        from ..navegador import abrir_pagina
        with abrir_pagina() as page:
            page.goto(f"https://www.google.com/search?q={quote_plus(query)}&num=10",
                      wait_until="domcontentloaded", timeout=20_000)
            try:
                page.wait_for_selector("div#search a", timeout=8_000)
            except Exception:
                pass
            links = page.eval_on_selector_all(
                "div#search a[href]", "els => els.map(e => e.href).filter(h => h.includes('dian.gov.co'))")
        for link in links:
            if link.lower().split("?")[0].endswith(".pdf") and "fictici" in link.lower():
                return link, fecha_de_url(link)
    except Exception as e:
        log.warning("Búsqueda en Google no disponible: %s", e)
    return None, None


def descargar_pdf(url: str) -> bytes:
    r = requests.get(url, headers=HEADERS, timeout=(20, 120))
    if r.status_code != 200:
        raise ValueError(f"HTTP {r.status_code} al descargar {url}")
    if not r.content.startswith(b"%PDF"):
        raise ValueError("el archivo descargado no es un PDF")
    if len(r.content) < 50_000:
        raise ValueError(f"PDF demasiado pequeño ({len(r.content)} bytes)")
    return r.content


def _limpiar(c) -> str:
    return " ".join(str(c or "").split())


def pdf_a_filas(pdf_bytes: bytes) -> tuple:
    """(filas, filas_con_NIT_en_el_texto, 'actualizada al') de todas las páginas."""
    import pdfplumber
    filas, filas_texto, actualizada, estado = [], 0, "", "VIGENTE"
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for num, pagina in enumerate(pdf.pages, 1):
            texto = pagina.extract_text() or ""
            m = re.search(r"ACTUALIZADA AL ([0-9A-ZÁÉÍÓÚ ]+?\d{4})", texto.upper())
            if m and not actualizada:
                actualizada = m.group(1).title()
            levantada_en_pagina = "LEVANTADO LA DECLARATORIA" in texto.upper()
            filas_texto += sum(1 for linea in texto.split("\n") if _RE_FILA_TEXTO.search(" " + linea))
            for tabla in pagina.extract_tables():
                for celdas in tabla:
                    celdas = [_limpiar(c) for c in celdas]
                    if not any(celdas):
                        continue
                    if celdas[0].upper().startswith("DIRECCION") or celdas[1:2] == ["NIT"]:
                        # encabezado con 8 columnas (OBSERVACION) = sección de declaratorias levantadas
                        estado = "LEVANTADA" if (len(celdas) >= 8 or levantada_en_pagina) else "VIGENTE"
                        continue
                    if len(celdas) < 7:
                        filas.append({"_invalida": True, "_pagina": num, "raw": " | ".join(celdas)})
                        continue
                    filas.append({
                        "DIRECCION SECCIONAL": celdas[0],
                        "NIT": re.sub(r"\D", "", celdas[1].split("-")[0]),  # sin dígito de verificación
                        "NOMBRE O RAZON SOCIAL": celdas[2],
                        "N º RESOLUCIÓN": celdas[3],
                        "FECHA RESOLUCIÓN": celdas[4],
                        "PUBLICACIÓN ART 671 E.T.": celdas[5],
                        "FECHA PUBLICACIÓN": celdas[6],
                        "OBSERVACION": celdas[7] if len(celdas) >= 8 else "",
                        "ESTADO": "LEVANTADA" if len(celdas) >= 8 else estado,
                        "_pagina": num,
                    })
    return filas, filas_texto, actualizada


def validar_filas(filas: list, filas_texto: int, minimo: int | None = None) -> list:
    minimo = min_filas() if minimo is None else minimo
    buenas = [f for f in filas if not f.get("_invalida") and f["NIT"] and f["NOMBRE O RAZON SOCIAL"]]
    if len(buenas) < minimo:
        raise ValueError(f"solo {len(buenas)} filas válidas (mínimo {minimo})")
    if len(buenas) < 0.98 * len(filas):
        raise ValueError(f"{len(filas) - len(buenas)} de {len(filas)} filas sin NIT o nombre")
    if filas_texto and abs(len(buenas) - filas_texto) > 0.03 * filas_texto:
        raise ValueError(f"las tablas dieron {len(buenas)} filas pero el texto del PDF tiene {filas_texto}")
    return buenas


def filas_a_excel(filas: list) -> bytes:
    import pandas as pd
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(filas, columns=COLUMNAS).to_excel(writer, sheet_name="Proveedores_Ficticios", index=False)
    return buf.getvalue()


def descargar(forzar: bool = False) -> bool:
    """Busca, descarga, valida y guarda. True = la copia local quedó al día."""
    carpeta = directorio()
    url, fecha = buscar_pdf_por_patron_url()
    if not url:
        url, fecha = buscar_pdf_con_google()
    if not url:
        log.error("❌ No se pudo localizar el PDF de proveedores ficticios de la DIAN")
        return False
    etiqueta = (fecha or datetime.now()).strftime("%Y-%m-%d")
    ruta_pdf = carpeta / f"{PREFIJO}{etiqueta}.pdf"
    ruta_xlsx = carpeta / f"{PREFIJO}{etiqueta}.xlsx"
    if ruta_xlsx.exists() and ruta_pdf.exists() and not forzar:
        log.info("✅ DIAN: ya está la versión más reciente (%s)", ruta_xlsx.name)
        return True
    try:
        contenido = descargar_pdf(url)
        filas, filas_texto, actualizada = pdf_a_filas(contenido)
        buenas = validar_filas(filas, filas_texto)
        escribir_atomico(ruta_pdf, contenido)
        escribir_atomico(ruta_xlsx, filas_a_excel(buenas))
        for viejo in carpeta.glob(f"{PREFIJO}*"):
            if viejo not in (ruta_pdf, ruta_xlsx) and not viejo.name.endswith(".tmp"):
                viejo.unlink()
        vig = sum(1 for f in buenas if f["ESTADO"] == "VIGENTE")
        log.info("✅ DIAN: %s filas (%s vigentes, %s levantadas) – actualizada al %s", len(buenas), vig,
                 len(buenas) - vig, actualizada or "?")
        return True
    except Exception as e:
        log.error("❌ Lista DIAN no actualizada (se conserva la anterior): %s", e)
        return False
