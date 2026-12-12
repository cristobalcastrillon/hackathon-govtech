"""
Descarga y validación de las listas restrictivas que se consultan en local.

    from cumplimiento.descargas import descargar
    descargar(["ofac", "onu"])      -> {"ofac": True, "onu": True}

Cada descargador baja el archivo a memoria, lo valida (formato, filas mínimas y que
no caiga más de 20 % frente a la copia actual) y solo entonces lo escribe con
escritura atómica. Si algo falla se conserva la copia anterior y devuelve False.
"""
from __future__ import annotations

import importlib
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

MAX_CAIDA = 0.20
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")

# id -> "modulo:funcion" (la función devuelve True si la copia local quedó al día)
DESCARGADORES = {
    "ofac": "cumplimiento.descargas.ofac:descargar",
    "onu": "cumplimiento.descargas.onu:descargar",
    "bid": "cumplimiento.descargas.bid:descargar",
    "fsf": "cumplimiento.descargas.fsf:descargar",
    "dian": "cumplimiento.descargas.dian:descargar",
    "icij": "cumplimiento.fuentes.icij:descargar_icij",   # ~600 MB en disco, ~1 GB de RAM al consultar
}
POR_DEFECTO = ["ofac", "onu", "bid", "fsf", "dian"]


def escribir_atomico(ruta: Path, datos: bytes) -> None:
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(datos)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


def descargar(ids: list | None = None) -> dict:
    """Descarga las listas pedidas (por defecto todas menos ICIJ)."""
    resultados = {}
    for lid in ids or POR_DEFECTO:
        if lid not in DESCARGADORES:
            raise KeyError(f"Lista desconocida: {lid}. Disponibles: {', '.join(DESCARGADORES)}")
        modulo, _, fn = DESCARGADORES[lid].partition(":")
        try:
            ok = getattr(importlib.import_module(modulo), fn)()
            resultados[lid] = ok is not False
        except Exception as e:
            log.error("❌ %s: %s", lid, e)
            resultados[lid] = False
    return resultados
