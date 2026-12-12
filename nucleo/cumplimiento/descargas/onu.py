"""
Lista Consolidada del Consejo de Seguridad de la ONU (XML oficial).

Se guarda el XML completo (consolidated_onu.xml): la búsqueda lee de él nombres,
alias, nombre en escritura original y números de documento.
"""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET

import requests

from .. import config
from . import MAX_CAIDA, escribir_atomico

log = logging.getLogger(__name__)

URL_ONU = "https://scsanctions.un.org/resources/xml/sp/consolidated.xml"
URL_ONU_RESPALDO = "https://scsanctions.un.org/resources/xml/en/consolidated.xml"
ARCHIVO = "consolidated_onu.xml"
MIN_INDIVIDUOS = 500
MIN_ENTIDADES = 100


def ruta_xml():
    return config.dir_lista("onu") / ARCHIVO


def _contar(raiz) -> tuple:
    return len(raiz.findall(".//INDIVIDUAL")), len(raiz.findall(".//ENTITY"))


def validar(datos: bytes):
    """Raíz del XML si es válido; ValueError si no."""
    try:
        raiz = ET.fromstring(datos)
    except ET.ParseError as e:
        raise ValueError(f"XML mal formado: {e}")
    if raiz.tag != "CONSOLIDATED_LIST":
        raise ValueError(f"raíz inesperada <{raiz.tag}>")
    ind, ent = _contar(raiz)
    if ind < MIN_INDIVIDUOS or ent < MIN_ENTIDADES:
        raise ValueError(f"solo {ind} individuos y {ent} entidades (mínimo {MIN_INDIVIDUOS}/{MIN_ENTIDADES})")
    if ruta_xml().exists():
        try:
            pi, pe = _contar(ET.parse(ruta_xml()).getroot())
            if ind + ent < (1 - MAX_CAIDA) * (pi + pe):
                raise ValueError(f"{ind + ent} registros frente a {pi + pe} del archivo actual "
                                 f"(caída > {MAX_CAIDA:.0%})")
        except ET.ParseError:
            pass  # el actual está dañado: se reemplaza
    return raiz


def descargar() -> bool:
    errores = []
    for url in (URL_ONU, URL_ONU_RESPALDO):
        try:
            r = requests.get(url, timeout=(30, 180))
            if r.status_code != 200:
                raise ValueError(f"HTTP {r.status_code}")
            raiz = validar(r.content)
            escribir_atomico(ruta_xml(), r.content)
            ind, ent = _contar(raiz)
            log.info("✅ ONU: %s individuos + %s entidades (generado %s)", ind, ent,
                     raiz.get("dateGenerated", "?"))
            return True
        except Exception as e:
            errores.append(f"{url}: {e}")
    log.error("❌ Lista ONU no actualizada (se conserva la anterior): %s", "; ".join(errores))
    return False
