"""Fuentes de mentira para probar el motor (se importan también desde el subproceso)."""
import time

LLAMADAS = []


def limpia(datos):
    LLAMADAS.append(("limpia", datos.get("nombre")))
    return {"encontrados": 0, "registros": []}


def con_coincidencia(datos):
    return {"encontrados": 2, "registros": [{"nombre": datos.get("nombre", "").upper()}]}


def solo_nombre(datos):
    return {"encontrados": 1, "registros": [{"nombre": "X"}], "solo_nombre": True}


def falla(datos):
    raise ConnectionError("portal caído")


def lenta(datos):
    time.sleep(30)
    return {"encontrados": 0, "registros": []}


def eco_subproceso(datos):
    import os
    return {"encontrados": 0, "registros": [], "pid": os.getpid(), "datos": datos}


def invalida(datos):
    return "no soy un dict"
