"""
CumplimientoPRO — núcleo sin interfaz.

Consultas de debida diligencia (LAFT/SARLAFT) en listas restrictivas y fuentes
oficiales, sin aplicación web. Uso desde Python:

    from cumplimiento import consultar, consultar_empresa
    informe = consultar({"nombre": "Juan Pérez", "tipo_documento": "CC",
                         "numero_documento": "12345678", "fecha_expedicion": "01/02/2005"})

o desde la terminal:  python -m cumplimiento --help
"""
__version__ = "1.0.0"

_DEL_MOTOR = {"consultar", "consultar_empresa", "consultar_fuente"}
_DE_FUENTES = {"FUENTES", "INTERNACIONAL", "NACIONAL", "SIN_CAPTCHA", "TODAS"}


def __getattr__(nombre):
    # Importación perezosa: importar una fuente no carga el motor ni el SDK de OpenAI
    if nombre in _DEL_MOTOR:
        from . import motor
        return getattr(motor, nombre)
    if nombre in _DE_FUENTES:
        from . import fuentes
        return getattr(fuentes, nombre)
    raise AttributeError(f"module 'cumplimiento' has no attribute {nombre!r}")


__all__ = sorted(_DEL_MOTOR | _DE_FUENTES)
