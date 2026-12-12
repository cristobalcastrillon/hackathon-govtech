"""
Utilidades de Playwright y de evidencias (capturas y PDFs de los portales).

    with abrir_pagina() as page:             # Chromium headless, en español, ignora SSL roto
        page.goto(url)
        ruta = guardar_evidencia("policia", "123", page.screenshot(full_page=True))

Los portales del Estado colombiano (Contraloría, BDME) sirven certificados SSL sin
la cadena intermedia: por eso ignore_https_errors=True por defecto.
"""
from __future__ import annotations

import asyncio
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import config

UA_CHROME = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/131.0.0.0 Safari/537.36")
UA_FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
ARGS_CHROMIUM = ["--disable-blink-features=AutomationControlled", "--no-sandbox",
                 "--disable-dev-shm-usage"]


def proxy_playwright(proxy_url: str | None) -> dict | None:
    """'http://user:pass@ip:puerto' -> dict de proxy de Playwright."""
    if not proxy_url:
        return None
    m = re.match(r"^(?P<esq>\w+)://(?:(?P<u>[^:@]+):(?P<p>[^@]+)@)?(?P<host>.+)$", proxy_url)
    if not m:
        return {"server": proxy_url}
    out = {"server": f"{m['esq']}://{m['host']}"}
    if m["u"]:
        out.update(username=m["u"], password=m["p"])
    return out


@contextmanager
def abrir_navegador(motor: str = "chromium", headless: bool = True, proxy: str | None = None,
                    launch_args: list | None = None):
    """Inicia Playwright (sync) en un event loop propio y entrega el Browser."""
    from playwright.sync_api import sync_playwright
    # sync_playwright falla si el hilo ya tiene un loop asyncio corriendo
    asyncio.set_event_loop(asyncio.new_event_loop())
    with sync_playwright() as p:
        kwargs = {"headless": headless}
        if motor == "chromium":
            kwargs["args"] = launch_args if launch_args is not None else ARGS_CHROMIUM
        elif launch_args:
            kwargs["args"] = launch_args
        if proxy:
            kwargs["proxy"] = proxy_playwright(proxy)
        browser = getattr(p, motor).launch(**kwargs)
        try:
            yield browser
        finally:
            try:
                browser.close()
            except Exception:
                pass


def nuevo_contexto(browser, motor: str = "chromium", **kwargs):
    opciones = {
        "viewport": {"width": 1366, "height": 900},
        "user_agent": UA_FIREFOX if motor == "firefox" else UA_CHROME,
        "locale": "es-CO",
        "timezone_id": "America/Bogota",
        "ignore_https_errors": True,
        "accept_downloads": True,
    }
    opciones.update(kwargs)
    ctx = browser.new_context(**opciones)
    if motor == "chromium":
        ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
    return ctx


@contextmanager
def abrir_pagina(motor: str = "chromium", headless: bool = True, proxy: str | None = None,
                 launch_args: list | None = None, **contexto):
    """Browser + contexto + página listos; se cierra todo al salir."""
    with abrir_navegador(motor, headless, proxy, launch_args) as browser:
        ctx = nuevo_contexto(browser, motor, **contexto)
        page = ctx.new_page()
        yield page


def _seguro(texto: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]", "", str(texto or ""))[:40] or "x"


def ruta_evidencia(fuente: str, documento: str, extension: str = "png") -> Path:
    ts = datetime.now().strftime("%Y%m%d%H%M%S%f")
    return config.evidencias_dir() / f"{_seguro(fuente)}_{_seguro(documento)}_{ts}.{extension.lstrip('.')}"


def guardar_evidencia(fuente: str, documento: str, contenido: bytes, extension: str = "png") -> str:
    """Guarda una captura/PDF de la consulta y devuelve su ruta ('' si falla)."""
    if not contenido:
        return ""
    try:
        ruta = ruta_evidencia(fuente, documento, extension)
        ruta.write_bytes(contenido)
        return str(ruta)
    except OSError:
        return ""


def captura(page, fuente: str, documento: str) -> str:
    """Captura de pantalla completa de la página como evidencia ('' si falla)."""
    try:
        return guardar_evidencia(fuente, documento, page.screenshot(full_page=True))
    except Exception:
        return ""
