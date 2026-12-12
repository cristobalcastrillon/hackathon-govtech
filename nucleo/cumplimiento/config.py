"""
Configuración central: rutas de datos y claves de servicios externos.

Todo se lee del entorno (o de un archivo .env en nucleo/ o en la raíz del repo).
Las claves se leen con `clave()` en el momento de usarlas, no al importar, para
que las pruebas puedan cambiarlas con monkeypatch.

Variables de entorno:
    CUMPLI_DATOS          carpeta de datos (por defecto nucleo/datos)
    OPENAI_API_KEY        IA (análisis de certificados, resúmenes, extracción de PDF)
    LLM_MODEL             modelo por defecto (gpt-5-nano)
    TWOCAPTCHA_API_KEY    resolución de captchas (Contraloría, Policía, Registraduría…)
    BM_API_KEY            API del Banco Mundial (opcional, se renueva sola)
    BDME_USUARIO / BDME_PASSWORD   usuario del portal BDME
    FSF_EMAIL / FSF_PASSWORD       usuario de la lista FSF de la UE (opcional)
    COLOMBIA_PROXY        proxy http://ip:puerto con salida en Colombia (BDME, Registraduría)
    INHABILIDADES_EMPRESA / INHABILIDADES_NIT   empresa consultante que pide el portal de
                          Inhabilidades (NIT con formato 123456789-0)
"""
from __future__ import annotations

import os
from pathlib import Path

NUCLEO_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = NUCLEO_DIR.parent


def _cargar_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for f in (NUCLEO_DIR / ".env", REPO_DIR / ".env"):
        if f.exists():
            load_dotenv(f, override=False)


_cargar_env()


def clave(nombre: str, defecto: str = "") -> str:
    """Valor de una variable de entorno (vacío si no está)."""
    return os.environ.get(nombre, defecto).strip()


def datos_dir() -> Path:
    return Path(clave("CUMPLI_DATOS") or NUCLEO_DIR / "datos")


def listas_dir() -> Path:
    return datos_dir() / "listas"


def dir_lista(nombre: str) -> Path:
    """Carpeta de una lista descargada: ofac, onu, bid, fsf, dian, icij."""
    return listas_dir() / nombre


def evidencias_dir() -> Path:
    d = datos_dir() / "evidencias"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    d = datos_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def tmp_dir() -> Path:
    d = datos_dir() / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return d
