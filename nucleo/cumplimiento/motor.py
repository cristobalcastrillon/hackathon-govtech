"""
Motor de consultas: ejecuta las fuentes para una persona o una empresa y arma el informe.

    from cumplimiento import motor
    informe = motor.consultar({"nombre": "Juan Pérez", "tipo_documento": "CC",
                               "numero_documento": "12345678"}, fuentes=["ofac", "onu", "policia"])
    informe["resultados"]      # un resultado por fuente, con "estado"
    informe["nivel_riesgo"]    # MUY ALTO | ALTO | MEDIO | BAJO | NO CONCLUYENTE
    informe["resumen"]

    motor.consultar_empresa({"nombre": "ACME SAS", "nit": "900123456"},
                            representantes=[{"nombre": "Ana Gómez", "cedula": "52123456"}])

Reglas (las mismas de la aplicación web):
  · Si faltan datos o el portal no admite el tipo de documento → "omitida" (nunca limpio).
  · Las fuentes con navegador (Playwright) corren en un subproceso aislado con tiempo
    máximo: si se cuelgan se mata el proceso y sus navegadores. Como máximo
    CUMPLI_NAVEGADORES (1) a la vez.
  · Las demás corren en hilos con tiempo máximo.
  · Se cachean 3 días solo los resultados completos de listas y APIs estables.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from . import config, resumen
from .fuentes import FUENTES, TODAS, obtener
from .fuentes.base import omitida, vacio
from .resultado import COINCIDENCIA, HOMONIMO, LIMPIO, NO_CONSULTADA, finalizar, nivel_global
from .texto import limpiar_datos, norm, solo_digitos

log = logging.getLogger(__name__)

CACHE_DIAS = 3
_NOMBRE_CAMPO = {"numero_documento": "número de documento", "fecha_expedicion": "fecha de expedición",
                 "tipo_documento": "tipo de documento", "nombre": "nombre"}
_sem_navegador = threading.Semaphore(int(config.clave("CUMPLI_NAVEGADORES", "1") or 1))


# ── Caché en disco ─────────────────────────────────────────────────
def _version_listas() -> float:
    from .fuentes.listas import version_listas
    return version_listas()


def _clave_cache(fuente_id: str, datos: dict) -> str:
    partes = [fuente_id, str(_version_listas())]
    partes += [norm(str(datos.get(c, ""))) for c in
               ("nombre", "tipo_documento", "numero_documento", "fecha_expedicion", "nit")]
    return hashlib.sha256("|".join(partes).encode()).hexdigest()[:32]


def _ruta_cache(fuente_id: str, datos: dict):
    d = config.cache_dir() / "resultados"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{_clave_cache(fuente_id, datos)}.json"


def _cache_get(fuente_id: str, datos: dict) -> dict | None:
    ruta = _ruta_cache(fuente_id, datos)
    try:
        entrada = json.loads(ruta.read_text(encoding="utf-8"))
        if datetime.now() - datetime.fromisoformat(entrada["ts"]) > timedelta(days=CACHE_DIAS):
            ruta.unlink(missing_ok=True)
            return None
        return entrada["resultado"]
    except (OSError, ValueError, KeyError):
        return None


def _cache_set(fuente_id: str, datos: dict, resultado: dict) -> None:
    try:
        _ruta_cache(fuente_id, datos).write_text(
            json.dumps({"ts": datetime.now().isoformat(), "resultado": resultado}, ensure_ascii=False, default=str),
            encoding="utf-8")
    except OSError as e:
        log.warning("No se pudo guardar en caché: %s", e)


def limpiar_cache() -> int:
    d = config.cache_dir() / "resultados"
    n = 0
    for f in d.glob("*.json") if d.exists() else []:
        f.unlink(missing_ok=True)
        n += 1
    return n


# ── Ejecución con límite de tiempo ─────────────────────────────────
def _en_hilo(fn, datos: dict, timeout: int):
    """fn(datos) en un hilo daemon; TimeoutError si se pasa (el hilo se abandona)."""
    caja = {}

    def trabajo():
        try:
            caja["r"] = fn(datos)
        except BaseException as e:  # noqa: BLE001 - se reporta al llamador
            caja["e"] = e

    t = threading.Thread(target=trabajo, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(f"superó el límite de {timeout}s (portal lento o sin respuesta)")
    if "e" in caja:
        raise caja["e"]
    return caja.get("r")


def _en_subproceso(fuente_id: str, datos: dict, timeout: int) -> dict:
    """Ejecuta la fuente en `python -m cumplimiento.ejecutor` y mata su grupo de
    procesos (bot + navegadores) si se pasa del tiempo."""
    env = dict(os.environ, PYTHONPATH=str(config.NUCLEO_DIR) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    proc = subprocess.Popen([sys.executable, "-m", "cumplimiento.ejecutor"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=None, start_new_session=True,
                            cwd=str(config.NUCLEO_DIR), env=env)
    try:
        req = {"fuente": fuente_id, "funcion": obtener(fuente_id).funcion, "datos": datos}
        salida, _ = proc.communicate(json.dumps(req).encode(), timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)
        except Exception:
            pass
        raise TimeoutError(f"superó el límite de {timeout}s (portal lento o sin respuesta)")
    texto = salida.decode("utf-8", errors="replace").strip()
    if not texto:
        if proc.returncode in (-9, 137):
            raise RuntimeError(f"el proceso de {fuente_id} se quedó sin memoria (rc={proc.returncode})")
        raise RuntimeError(f"el proceso de {fuente_id} terminó sin resultado (rc={proc.returncode})")
    resp = json.loads(texto.splitlines()[-1])
    if not resp.get("ok"):
        traza = str(resp.get("error") or "error desconocido en el subproceso")
        log.debug("[%s] traza del subproceso:\n%s", fuente_id, traza)
        raise RuntimeError([l for l in traza.strip().splitlines() if l.strip()][-1])  # última línea: la excepción
    return resp["resultado"]


def _faltantes(fuente, datos: dict) -> str:
    faltan = [c for c in fuente.requiere if not str(datos.get(c, "") or "").strip()]
    if faltan:
        return "Falta " + ", ".join(_NOMBRE_CAMPO.get(c, c) for c in faltan)
    tipo = str(datos.get("tipo_documento") or "CC").upper()
    if fuente.tipos_documento and tipo not in fuente.tipos_documento:
        return f"El portal no admite el tipo de documento {tipo}"
    return ""


def consultar_fuente(fuente_id: str, datos: dict, usar_cache: bool = True, aislar: bool | None = None) -> dict:
    """Consulta UNA fuente con datos ya normalizados y devuelve el resultado finalizado.

    aislar: None = subproceso solo para fuentes con navegador; True/False lo fuerza."""
    fuente = obtener(fuente_id)
    motivo = _faltantes(fuente, datos)
    if motivo:
        return finalizar(fuente_id, omitida(motivo))

    if usar_cache and fuente.cache:
        guardado = _cache_get(fuente_id, datos)
        if guardado is not None:
            return finalizar(fuente_id, dict(guardado, en_cache=True))

    aislar = fuente.navegador if aislar is None else aislar
    t0 = time.time()
    try:
        if aislar:
            with _sem_navegador:
                t0 = time.time()  # esperar turno no cuenta como tiempo de consulta
                crudo = _en_subproceso(fuente_id, datos, fuente.timeout)
        else:
            crudo = _en_hilo(fuente.cargar(), datos, fuente.timeout)
    except TimeoutError as e:
        crudo = vacio(f"La fuente no respondió a tiempo ({e})")
    except Exception as e:
        log.warning("[%s] error: %s", fuente_id, e)
        log.debug("[%s] traza", fuente_id, exc_info=True)
        crudo = vacio(f"Error al consultar {fuente.nombre}: {e}")
    resultado = finalizar(fuente_id, crudo)
    resultado["duracion_s"] = round(time.time() - t0, 1)
    log.info("[%s] %s en %.1fs", fuente_id, resultado["estado"], resultado["duracion_s"])
    if usar_cache and fuente.cache and resultado["estado"] in (LIMPIO, COINCIDENCIA, HOMONIMO):
        _cache_set(fuente_id, datos, {k: v for k, v in resultado.items() if k != "duracion_s"})
    return resultado


def _orden(ids: list) -> list:
    """Rápidas primero, luego portales con navegador, ICIJ (carga pesada) al final."""
    rapidas = [i for i in ids if not FUENTES[i].navegador and i != "icij"]
    lentas = [i for i in ids if FUENTES[i].navegador]
    return rapidas + lentas + [i for i in ids if i == "icij"]


def _validar_fuentes(fuentes) -> list:
    ids = list(dict.fromkeys(fuentes or TODAS))
    for i in ids:
        obtener(i)  # KeyError con mensaje claro si no existe
    return ids


def _ejecutar(ids: list, datos: dict, usar_cache: bool, hilos: int, on_progreso, sujeto: str = "") -> list:
    """Ejecuta varias fuentes; las que no usan navegador en paralelo (hilos)."""
    resultados = {}
    lock = threading.Lock()

    def una(fid):
        if on_progreso:
            on_progreso({"fuente": fid, "sujeto": sujeto, "evento": "inicio"})
        r = consultar_fuente(fid, datos, usar_cache=usar_cache)
        if sujeto:
            r["sujeto"] = sujeto
        with lock:
            resultados[fid] = r
        if on_progreso:
            on_progreso({"fuente": fid, "sujeto": sujeto, "evento": "fin", "resultado": r})

    orden = _orden(ids)
    paralelas = [i for i in orden if not FUENTES[i].navegador]
    seriales = [i for i in orden if FUENTES[i].navegador]
    if hilos > 1 and len(paralelas) > 1:
        with ThreadPoolExecutor(max_workers=hilos) as ex:
            list(ex.map(una, paralelas))
    else:
        for fid in paralelas:
            una(fid)
    for fid in seriales:
        una(fid)
    return [resultados[i] for i in ids]


def consultar(datos: dict, fuentes: list | None = None, usar_cache: bool = True, hilos: int = 4,
              on_progreso=None, con_resumen: bool = True) -> dict:
    """Consulta una persona (natural o jurídica sin representantes) en las fuentes dadas.

    datos: nombre (obligatorio), tipo_documento, numero_documento, fecha_expedicion, nit.
    Devuelve el informe completo."""
    datos = limpiar_datos(datos)
    if not datos.get("nombre") and not datos.get("numero_documento"):
        raise ValueError("Se necesita al menos el nombre o el número de documento")
    ids = _validar_fuentes(fuentes)
    inicio = datetime.now()
    resultados = _ejecutar(ids, datos, usar_cache, hilos, on_progreso)
    informe = {
        "tipo": "persona",
        "datos": datos,
        "fuentes": ids,
        "resultados": resultados,
        "conteo": _conteo(resultados),
        "nivel_riesgo": nivel_global(resultados),
        "inicio": inicio.isoformat(timespec="seconds"),
        "fin": datetime.now().isoformat(timespec="seconds"),
    }
    if con_resumen:
        informe["resumen"] = resumen.persona(datos.get("nombre") or datos.get("numero_documento", ""), resultados)
    return informe


def consultar_empresa(datos_empresa: dict, representantes: list | None = None, fuentes: list | None = None,
                      usar_cache: bool = True, hilos: int = 4, on_progreso=None, con_resumen: bool = True) -> dict:
    """Consulta la EMPRESA (razón social / NIT, solo en fuentes que aplican a empresas)
    y a cada representante legal (en todas las fuentes pedidas)."""
    ids = _validar_fuentes(fuentes)
    emp = limpiar_datos(dict(datos_empresa, tipo_documento="NIT"))
    nit = solo_digitos(emp.get("nit") or emp.get("numero_documento"))
    nit = nit[:9] if len(nit) == 10 else nit  # sin dígito de verificación
    emp.update(nit=nit, numero_documento=nit, tipo_documento="NIT")
    reps = []  # (datos normalizados, cargo)
    for r in representantes or []:
        if isinstance(r, dict):
            limpio = limpiar_datos(r, representante=True)
            if limpio.get("nombre"):
                reps.append((limpio, str(r.get("cargo") or "Representante Legal")))
    inicio = datetime.now()

    ids_empresa = [i for i in ids if FUENTES[i].empresa]
    empresa_resultados = []
    if emp.get("nombre") and ids_empresa:
        empresa_resultados = _ejecutar(ids_empresa, emp, usar_cache, hilos, on_progreso, sujeto=emp["nombre"])
        for r in empresa_resultados:
            r["es_empresa"] = True

    rep_resultados = []
    for rep, cargo in reps:
        rs = _ejecutar(ids, rep, usar_cache, hilos, on_progreso, sujeto=rep["nombre"])
        rep_resultados.append({"nombre": rep["nombre"], "cedula": rep.get("numero_documento", ""),
                               "cargo": cargo, "resultados": rs})

    planos = empresa_resultados + [r for rep in rep_resultados for r in rep["resultados"]]
    informe = {
        "tipo": "empresa",
        "datos": emp,
        "fuentes": ids,
        "empresa_resultados": empresa_resultados,
        "representantes": rep_resultados,
        "resultados": planos,
        "conteo": _conteo(planos),
        "nivel_riesgo": nivel_global(planos),
        "inicio": inicio.isoformat(timespec="seconds"),
        "fin": datetime.now().isoformat(timespec="seconds"),
    }
    if con_resumen:
        informe["resumen"] = resumen.empresa(emp, empresa_resultados, rep_resultados)
    return informe


def _conteo(resultados: list) -> dict:
    c = {}
    for r in resultados:
        c[r["estado"]] = c.get(r["estado"], 0) + 1
    return c


__all__ = ["consultar", "consultar_empresa", "consultar_fuente", "limpiar_cache", "NO_CONSULTADA"]
