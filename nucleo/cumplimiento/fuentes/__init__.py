"""
Registro de fuentes de consulta.

    from cumplimiento.fuentes import FUENTES, obtener
    FUENTES["ofac"].nombre        -> "OFAC (SDN + Consolidado)"
    obtener("ofac").cargar()(datos) -> resultado crudo

Grupos predefinidos (los mismos que ofrecía la aplicación web):
    NACIONAL, INTERNACIONAL, TODAS
"""
from __future__ import annotations

from .base import Fuente

_F = "cumplimiento.fuentes."

_LISTA = [
    # ── Listas descargadas (archivos locales) ──
    Fuente("ofac", "OFAC (SDN + Consolidado)", "internacional", _F + "listas:consultar_ofac", empresa=True),
    Fuente("onu", "ONU – Lista Consolidada", "internacional", _F + "listas:consultar_onu", empresa=True),
    Fuente("bid", "BID – Banco Interamericano", "internacional", _F + "listas:consultar_bid", empresa=True),
    Fuente("fsf", "FSF – Sanciones Financieras UE", "internacional", _F + "listas:consultar_fsf", empresa=True),
    Fuente("europol", "UE Sanciones (duplicado de FSF)", "internacional", _F + "listas:consultar_europol",
           oculta=True),
    Fuente("dian", "DIAN – Proveedores Ficticios", "colombia", _F + "listas:consultar_dian", empresa=True),
    # ── APIs públicas ──
    Fuente("bm", "Banco Mundial", "internacional", _F + "banco_mundial:consultar", empresa=True),
    Fuente("pep", "PEP Colombia (SIGEP)", "colombia", _F + "pep:consultar"),
    Fuente("cia", "CIA – Líderes Mundiales", "internacional", _F + "cia:consultar",
           cache=False, homonimo=True, timeout=120),
    Fuente("icij", "ICIJ – Panama/Pandora Papers", "offshore", _F + "icij:consultar",
           homonimo=True, empresa=True, timeout=240),
    Fuente("rama_judicial", "Rama Judicial", "colombia", _F + "rama_judicial:consultar",
           cache=False, homonimo=True, timeout=150),
    Fuente("interpol", "Interpol (Noticias Rojas/Amarillas)", "internacional", _F + "interpol:consultar",
           cache=False, navegador=True, timeout=150),
    Fuente("nsopw", "NSOPW – Registro Sexual EE.UU.", "eeuu", _F + "nsopw:consultar",
           cache=False, homonimo=True, navegador=True, timeout=150),
    # ── Portales con CAPTCHA (navegador + 2Captcha + IA) ──
    Fuente("contraloria", "Contraloría", "colombia", _F + "contraloria:consultar",
           requiere=("tipo_documento", "numero_documento"),
           tipos_documento=frozenset({"CC", "CE", "TI", "PA", "PEP", "PPT"}),
           captcha=True, navegador=True, cache=False, timeout=300,
           portal="https://cfiscal.contraloria.gov.co/certificados/certificadopersonanatural.aspx"),
    Fuente("policia", "Policía Nacional", "colombia", _F + "policia:consultar",
           requiere=("tipo_documento", "numero_documento"),
           tipos_documento=frozenset({"CC", "CE", "PA"}),
           captcha=True, navegador=True, cache=False, timeout=300,
           portal="https://antecedentes.policia.gov.co:7005/WebJudicial/antecedentes.xhtml"),
    Fuente("inhabilidades", "Inhabilidades Policía", "colombia", _F + "inhabilidades:consultar",
           requiere=("tipo_documento", "numero_documento", "fecha_expedicion"),
           tipos_documento=frozenset({"CC", "CE", "PA"}),
           captcha=True, navegador=True, cache=False, timeout=300,
           portal="https://inhabilidades.policia.gov.co:8080/"),
    Fuente("registraduria", "Registraduría", "colombia", _F + "registraduria:consultar",
           requiere=("numero_documento", "fecha_expedicion"),
           tipos_documento=frozenset({"CC"}),
           captcha=True, navegador=True, cache=False, timeout=180,
           portal="https://certvigenciacedula.registraduria.gov.co/"),
    Fuente("procuraduria", "Procuraduría", "colombia", _F + "procuraduria:consultar",
           requiere=("tipo_documento", "numero_documento"),
           tipos_documento=frozenset({"CC", "PEP", "NIT", "CE", "PPT"}),
           captcha=True, navegador=True, cache=False, empresa=True, timeout=300,
           portal="https://www.procuraduria.gov.co/Pages/Generacion-de-antecedentes.aspx"),
    Fuente("bdme", "BDME – Deudores Morosos", "colombia", _F + "bdme:consultar",
           requiere=("tipo_documento", "numero_documento"),
           tipos_documento=frozenset({"CC", "NIT", "TI", "CE", "PA", "PPT"}),
           captcha=True, navegador=True, cache=False, empresa=True, timeout=420,
           portal="https://eris.contaduria.gov.co/BDME/"),
]

FUENTES: dict[str, Fuente] = {f.id: f for f in _LISTA}

# Preselecciones (BDME no va por defecto: portal lento, ~5 min)
NACIONAL = ["ofac", "onu", "bm", "bid", "pep", "contraloria", "policia", "inhabilidades",
            "registraduria", "procuraduria", "rama_judicial", "dian", "icij"]
INTERNACIONAL = ["ofac", "onu", "bm", "bid", "fsf", "interpol", "cia", "icij"]
TODAS = [f.id for f in _LISTA if not f.oculta]
SIN_CAPTCHA = [f.id for f in _LISTA if not f.oculta and not f.captcha]


def obtener(fuente_id: str) -> Fuente:
    try:
        return FUENTES[fuente_id]
    except KeyError:
        raise KeyError(f"Fuente desconocida: {fuente_id}. Disponibles: {', '.join(TODAS)}") from None


__all__ = ["Fuente", "FUENTES", "NACIONAL", "INTERNACIONAL", "TODAS", "SIN_CAPTCHA", "obtener"]
