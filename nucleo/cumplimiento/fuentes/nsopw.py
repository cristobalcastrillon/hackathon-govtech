"""
NSOPW – National Sex Offender Public Website (registro nacional de EE. UU.).
Fuente: https://www.nsopw.gov/search-public-sex-offender-registries

Se llena el formulario del portal en Chromium y se lee la respuesta JSON de la API
que usa la propia página para pintar la tabla (https://nsopw-api.ojp.gov/.../v1.0/search):
offenders + estado de cada registro estatal. Determinista, sin IA.

NSOPW busca por First/Last name. En nombres hispanos el apellido paterno es el
PENÚLTIMO token cuando hay 4 palabras ("JUAN CARLOS PEREZ GOMEZ" → first=JUAN,
last=PEREZ); con 3 palabras es ambiguo (1 nombre + 2 apellidos o 2 nombres + 1
apellido): se prueban los 2 candidatos más probables.

Cuentan como hallazgo los registros que comparten la mayoría del nombre (exacta,
contenida o puntaje >= 0,6); el resto queda como referencia en `otros_resultados`.
Si algún registro estatal no respondió: advertencia si hay hallazgos; error si no.
"""
from __future__ import annotations

import logging
import re
import unicodedata

from .. import navegador
from ..nombres import detalle
from .base import vacio

log = logging.getLogger(__name__)

URL_NSOPW = "https://www.nsopw.gov/search-public-sex-offender-registries"
MAX_REGISTROS = 20
MAX_CANDIDATOS = 2

# Selectores del portal (verificados con inspección del DOM)
SEL_BTN_TERMINOS = "#confirmBtn"           # "Continue" del modal de términos
SEL_FIRSTNAME = "#firstname"
SEL_LASTNAME = "#lastname"
SEL_BTN_SEARCH = "#searchbynamezip"        # "Search by Name and/or Zip Code"

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
       "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36")

_PARTICULAS = {"DE", "DEL", "LA", "LAS", "LOS", "DA", "DAS", "DO", "DOS", "VAN", "VON", "SAN", "SANTA"}
_RANGO = {"exacta": 0, "contenida": 1, "parcial": 2, "ninguna": 3}


class NSOPWNoDisponible(RuntimeError):
    """La consulta NSOPW no se completó: el resultado NO es 'no aparece'."""


def candidatos_nombre_apellido(nombre_completo: str) -> list:
    """Pares (first, last) a consultar, del más probable al menos probable. Las
    partículas se unen al apellido siguiente ("MARIA DE LA ROSA PEREZ" → last="DE LA ROSA").
      1 palabra : [("", X)]
      2 palabras: [(N, A)]
      3 palabras: [(N1, P2), (N1, P3)]       ambiguo: probar ambos
      4+        : [(N1, penúltimo), (N1, último)]  el penúltimo es el paterno
    """
    partes = str(nombre_completo or "").replace(",", " ").split()
    grupos, buf = [], []
    for p in partes:
        if p.upper() in _PARTICULAS:
            buf.append(p)
            continue
        grupos.append(" ".join(buf + [p]))
        buf = []
    if buf:
        if grupos:
            grupos[-1] = grupos[-1] + " " + " ".join(buf)
        else:
            grupos = [" ".join(buf)]
    n = len(grupos)
    if n == 0:
        return []
    if n == 1:
        return [("", grupos[0])]
    if n == 2:
        return [(grupos[0], grupos[1])]
    if n == 3:
        return [(grupos[0], grupos[1]), (grupos[0], grupos[2])]
    return [(grupos[0], grupos[-2]), (grupos[0], grupos[-1])]


def _norm(texto: str) -> str:
    t = unicodedata.normalize("NFKD", str(texto or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).upper()
    t = re.sub(r"[^A-Z0-9]+", " ", t)
    return " ".join(t.split())


def _ejecutar_busqueda(browser, nombre: str, apellido: str) -> tuple:
    """Abre el portal, acepta términos, busca y devuelve (captura_png, json_api | None)."""
    if not (apellido or "").strip():
        raise ValueError("NSOPW requiere el apellido (Last Name)")
    datos_api = None
    ctx = navegador.nuevo_contexto(browser, "chromium", user_agent=_UA,
                                   viewport={"width": 1280, "height": 900})
    try:
        page = ctx.new_page()
        log.info("NSOPW: abriendo %s", URL_NSOPW)
        try:
            resp = page.goto(URL_NSOPW, wait_until="networkidle", timeout=30000)
        except Exception as e:
            raise NSOPWNoDisponible(f"El portal NSOPW no cargó: {type(e).__name__}")
        if resp is not None and resp.status >= 400:
            raise NSOPWNoDisponible(f"El portal NSOPW respondió {resp.status}")
        page.wait_for_timeout(2000)

        # Modal de términos y condiciones
        try:
            btn_terms = page.locator(SEL_BTN_TERMINOS)
            if btn_terms.count() > 0 and btn_terms.is_visible():
                btn_terms.click()
                page.wait_for_load_state("networkidle", timeout=15000)
                page.wait_for_timeout(2000)
        except Exception as e:
            log.info("NSOPW: modal de términos no detectado (%s)", type(e).__name__)

        log.info("NSOPW: buscando First='%s' Last='%s'", nombre, apellido)
        try:
            page.fill(SEL_FIRSTNAME, nombre or "", timeout=8000)
            page.fill(SEL_LASTNAME, apellido, timeout=8000)
        except Exception:
            raise NSOPWNoDisponible("No se pudo llenar el formulario de NSOPW (el portal cambió o no cargó)")

        # Clic en Search capturando la respuesta de la API
        clic_ok = False
        try:
            btn_search = page.locator(SEL_BTN_SEARCH)
            btn_search.scroll_into_view_if_needed(timeout=8000)
            with page.expect_response(
                    lambda r: "/v1.0/search" in r.url and r.request.method == "POST",
                    timeout=40000) as info:
                btn_search.click(timeout=8000)
                clic_ok = True
            r_api = info.value
            datos_api = r_api.json() if r_api.status == 200 else {"statusCode": r_api.status}
        except Exception as e:
            if not clic_ok:
                raise NSOPWNoDisponible("No se pudo enviar la búsqueda en NSOPW (botón de búsqueda no disponible)")
            log.warning("NSOPW: no se capturó la respuesta de la API de búsqueda (%s)", type(e).__name__)

        try:
            page.wait_for_load_state("networkidle", timeout=25000)
        except Exception:
            pass
        page.wait_for_timeout(5000 if datos_api is None else 1500)
        page.evaluate("window.scrollTo(0, 400)")
        page.wait_for_timeout(1000)
        screenshot = page.screenshot(full_page=True, type="png")
    finally:
        ctx.close()
    if not screenshot or len(screenshot) < 1000:
        raise NSOPWNoDisponible("No se obtuvo captura del resultado de NSOPW")
    return screenshot, datos_api


def _nombre_persona(n: dict) -> str:
    n = n or {}
    return " ".join(x for x in (n.get("givenName"), n.get("middleName"), n.get("surName")) if x)


def interpretar_respuesta(data, apellido: str) -> dict:
    """JSON de la API de búsqueda → {"total", "registros", "jurisdicciones_consultadas",
    "jurisdicciones_con_error"}. Lanza NSOPWNoDisponible si no hubo respuesta válida,
    o si hay 0 resultados y algún registro estatal no respondió (búsqueda incompleta)."""
    if not isinstance(data, dict):
        raise NSOPWNoDisponible("No se recibió la respuesta de la API de búsqueda de NSOPW")
    if data.get("statusCode") != 200 or not isinstance(data.get("offenders"), list):
        raise NSOPWNoDisponible(f"La API de búsqueda de NSOPW respondió {data.get('statusCode')}")
    estados = data.get("jurisdictionStatus") or []
    fallidas = [j.get("jurisdictionId", "?") for j in estados if j.get("statusCode") != 200]
    ap = _norm(apellido)
    registros = []
    for o in data["offenders"]:
        sur = _norm((o.get("name") or {}).get("surName", ""))
        alias = [_nombre_persona(a) for a in (o.get("aliases") or [])]
        loc = (o.get("locations") or [{}])[0] or {}
        registros.append({
            "nombre": _nombre_persona(o.get("name")),
            "coincide_por": "nombre" if ap and ap in sur else "alias",
            "alias": " | ".join(a for a in alias if a)[:500],
            "edad": o.get("age"),
            "genero": o.get("gender", ""),
            "fecha_nacimiento": (o.get("dob") or "")[:10],
            "jurisdiccion": o.get("jurisdictionId", ""),
            "ubicacion": ", ".join(x for x in (loc.get("city"), loc.get("state")) if x),
            "url": o.get("offenderUri", ""),
        })
    if fallidas and not registros:
        raise NSOPWNoDisponible(
            f"{len(fallidas)} registro(s) estatal(es) no respondieron ({', '.join(map(str, fallidas[:8]))}); "
            "la búsqueda quedó incompleta")
    return {"total": len(registros), "registros": registros,
            "jurisdicciones_consultadas": len(estados), "jurisdicciones_con_error": fallidas}


def consultar_nsopw(browser, nombre: str, apellido: str) -> dict:
    """Una búsqueda First/Last en NSOPW: interpretar_respuesta(...) + "screenshot" (PNG)."""
    screenshot, data = _ejecutar_busqueda(browser, nombre, apellido)
    return {**interpretar_respuesta(data, apellido), "screenshot": screenshot}


def consultar(datos: dict) -> dict:
    """Registro de ofensores sexuales de EE. UU. con los 2 pares nombre/apellido más probables."""
    nombre = datos.get("nombre", "")
    candidatos = candidatos_nombre_apellido(nombre)[:MAX_CANDIDATOS]
    if not candidatos:
        return vacio(error="No se pudo consultar NSOPW: nombre vacío")
    doc_evidencia = datos.get("numero_documento") or nombre
    registros, vistos, juris_err, busquedas, evidencias, orden = [], set(), set(), [], [], {}
    try:
        with navegador.abrir_navegador("chromium") as browser:
            for first, last in candidatos:
                r = consultar_nsopw(browser, first, last)  # lanza si la consulta no se completa
                busquedas.append(f"Nombre={first} Apellido={last}")
                ruta = navegador.guardar_evidencia("nsopw", doc_evidencia, r["screenshot"])
                if ruta:
                    evidencias.append(ruta)
                juris_err.update(r.get("jurisdicciones_con_error") or [])
                for x in r["registros"]:
                    clave = x.get("url") or x.get("nombre")
                    if clave in vistos:
                        continue
                    vistos.add(clave)
                    d = detalle(nombre, [x.get("nombre", "")] + str(x.get("alias", "")).split(" | "))
                    x = dict(x, coincidencia=d["tipo"], puntaje=round(d["puntaje"], 2), busqueda=busquedas[-1])
                    # Orden: puntaje; a igual puntaje, primero quien coincide por su nombre
                    # principal (no solo por un alias) y con menos palabras sobrantes
                    principal = detalle(nombre, x.get("nombre", ""))
                    orden[id(x)] = (-x["puntaje"], -principal["puntaje"], _RANGO[principal["tipo"]],
                                    _RANGO[x["coincidencia"]])
                    registros.append(x)
    except (NSOPWNoDisponible, ValueError) as e:
        return vacio(error=f"No se pudo consultar NSOPW: {e}")

    # Cuentan los que comparten la mayoría del nombre; el resto queda como referencia
    fuertes = [x for x in registros if x["coincidencia"] in ("exacta", "contenida") or x["puntaje"] >= 0.6]
    fuertes.sort(key=lambda x: orden[id(x)])
    if juris_err and not fuertes:
        return vacio(error=f"No se pudo consultar NSOPW: {len(juris_err)} registro(s) estatal(es) no "
                           f"respondieron ({', '.join(sorted(map(str, juris_err))[:8])})")
    res = {"encontrados": len(fuertes), "registros": fuertes[:MAX_REGISTROS], "busquedas": busquedas,
           "otros_resultados": len(registros) - len(fuertes)}
    if evidencias:
        res["evidencia"] = evidencias[0]
        res["evidencias"] = evidencias
    if juris_err:
        res["advertencia"] = f"{len(juris_err)} registro(s) estatal(es) no respondieron"
    return res
