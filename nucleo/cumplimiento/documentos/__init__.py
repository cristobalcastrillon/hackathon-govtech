"""
Extracción de datos de documentos (cédula, Cámara de Comercio, estados financieros)
y análisis de riesgo crediticio.

    from cumplimiento import documentos
    r = documentos.extraer_archivo("camara.pdf")
    r["tipo"], r["datos"]["representantes_legales"]
"""
from .extraccion import (
    TIPOS,
    analizar_riesgo_crediticio,
    detectar_tipo_documento,
    extraer_archivo,
    extraer_camara_comercio,
    extraer_cedula,
    extraer_documento,
    extraer_estados_financieros,
    formato_archivo,
    validar_archivo,
)

__all__ = [
    "TIPOS", "analizar_riesgo_crediticio", "detectar_tipo_documento", "extraer_archivo",
    "extraer_camara_comercio", "extraer_cedula", "extraer_documento", "extraer_estados_financieros",
    "formato_archivo", "validar_archivo",
]
