"""
Contrato común de las fuentes de consulta.

Cada fuente es un módulo de cumplimiento/fuentes/ con una función

    consultar(datos: dict) -> dict

`datos` ya viene normalizado por el motor (texto.limpiar_datos):
    nombre             str  nombre o razón social
    tipo_documento     str  CC | CE | TI | PA | PEP | PPT | NIT
    numero_documento   str  solo dígitos (o alfanumérico para PA/CE/PPT/PEP)
    fecha_expedicion   str  DD/MM/AAAA
    nit                str  sin dígito de verificación

y devuelve un dict "crudo":
    encontrados  int         número de coincidencias (0 = sin coincidencias)
    registros    list[dict]  detalle de las coincidencias (máx. ~20)
    error        str         SOLO si la consulta no se completó → "no consultada"
    omitida      bool        la fuente no aplica (+ "motivo")
    detalle      str         explicación corta (bots de certificados)
    solo_nombre  bool        coincidencia solo por nombre (posible homónimo)
    evidencia    str         ruta de la captura/PDF guardado
    (otros campos informativos se conservan tal cual)

Regla de oro: nunca devolver encontrados=0 sin error si la consulta NO se hizo de
verdad (captcha fallido, portal caído, respuesta irreconocible). Ante la duda,
"error". Las excepciones que lance consultar() las convierte el motor en error.
"""
from __future__ import annotations

import importlib
import re
from dataclasses import dataclass

from .. import veredicto as vd


@dataclass(frozen=True)
class Fuente:
    id: str
    nombre: str
    categoria: str                       # internacional | colombia | offshore | eeuu
    funcion: str                         # "cumplimiento.fuentes.modulo:consultar"
    requiere: tuple = ("nombre",)        # campos obligatorios de `datos`
    tipos_documento: frozenset | None = None  # tipos que admite el portal (None = no aplica)
    captcha: bool = False                # necesita 2Captcha
    navegador: bool = False              # usa Playwright: se ejecuta aislado en subproceso
    cache: bool = True                   # resultado cacheable (listas y APIs estables)
    homonimo: bool = False               # coincidencias solo por nombre = posible homónimo
    empresa: bool = False                # aplica a personas jurídicas (razón social / NIT)
    timeout: int = 90                    # segundos máximos de la consulta
    portal: str = ""
    oculta: bool = False                 # no se ofrece (se conserva por compatibilidad)

    def cargar(self):
        """Importa y devuelve la función consultar(datos) de la fuente."""
        modulo, _, fn = self.funcion.partition(":")
        return getattr(importlib.import_module(modulo), fn or "consultar")


def vacio(error: str = "", **extra) -> dict:
    r = {"encontrados": 0, "registros": []}
    if error:
        r["error"] = error
    r.update(extra)
    return r


def omitida(motivo: str) -> dict:
    return {"omitida": True, "motivo": motivo, "encontrados": 0, "registros": []}


def resultado_bot(fuente: str, analisis: str, evidencia: str = "") -> dict:
    """Convierte el análisis de un bot ("VEREDICTO: LIMPIO|HALLAZGO|INDETERMINADO\\n…")
    en resultado crudo. Solo VEREDICTO: LIMPIO cuenta como limpio; sin veredicto o
    INDETERMINADO la fuente queda como no consultada."""
    analisis = (analisis or "").strip()
    v = vd.leer(analisis)
    explicacion = re.sub(r"^\s*\**VEREDICTO\s*:?\s*\**\s*\w+\**\s*", "", analisis).strip()
    reg = {"analisis": explicacion}
    if evidencia:
        reg["evidencia"] = evidencia
    base = {"detalle": explicacion}
    if evidencia:
        base["evidencia"] = evidencia
    if v == vd.LIMPIO:
        return {"encontrados": 0, "registros": [reg], **base}
    if v == vd.HALLAZGO:
        return {"encontrados": 1, "registros": [reg], **base}
    motivo = explicacion or "la fuente no devolvió un resultado reconocible"
    return {"error": f"No se pudo consultar {fuente}: {motivo[:300]}", "encontrados": 0,
            "registros": [dict(reg, analisis=motivo)] if evidencia else [], **base}
