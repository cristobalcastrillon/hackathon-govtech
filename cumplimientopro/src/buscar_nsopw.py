import time
import os
import re
import base64
import unicodedata
from datetime import datetime
import asyncio
from playwright.sync_api import sync_playwright
from llm_client import GenerativeModel

# ==============================================================
#  NSOPW – National Sex Offender Public Website
#  Búsqueda por nombre en el registro nacional de EE.UU.
#  Fuente: https://www.nsopw.gov/search-public-sex-offender-registries
# ==============================================================

modelo_gemini = GenerativeModel()  # OpenAI GPT-5-nano via llm_client

URL_NSOPW = "https://www.nsopw.gov/search-public-sex-offender-registries"

#  Contrato con web/buscadores.py:
#    buscar_nsopw(first, last)                         -> bytes (PNG); LANZA
#        NSOPWNoDisponible si no se pudo cargar/llenar/enviar el formulario o no
#        hay captura (nunca devuelve None).
#    analizar_con_gemini_vision(screenshot, first, last) -> str; LANZA
#        NSOPWNoDisponible si el LLM falla o responde vacío.
#    clasificar_resultado(texto) -> True (aparece) / False (no aparece, explícito)
#        / None (indeterminado → tratar como "no consultada", nunca como limpio).
#    consultar_nsopw(first, last) -> dict  (RECOMENDADA: sin IA, lee el JSON de la
#        API del portal: total, registros, jurisdicciones con error, screenshot)
#    candidatos_nombre_apellido(nombre_completo) -> [(first, last), ...]
#        NSOPW busca por First/Last name. En nombres hispanos el apellido paterno
#        es el PENÚLTIMO token cuando hay 4 palabras ("JUAN CARLOS PEREZ GOMEZ"
#        → first=JUAN, last=PEREZ); con 3 palabras es ambiguo (1 nombre + 2
#        apellidos o 2 nombres + 1 apellido) y conviene probar ambos.

# ── Selectores exactos (verificados con inspección del DOM) ────
SEL_BTN_TERMINOS  = "#confirmBtn"           # Botón "Continue" del modal de términos
SEL_FIRSTNAME     = "#firstname"            # Campo First Name
SEL_LASTNAME      = "#lastname"             # Campo Last Name
SEL_BTN_SEARCH    = "#searchbynamezip"      # Botón "Search by Name and/or Zip Code"


def sep(char="─", n=65): print(char * n)


class NSOPWNoDisponible(RuntimeError):
    """La consulta NSOPW no se completó: el resultado NO es 'no aparece'."""


_PARTICULAS = {"DE", "DEL", "LA", "LAS", "LOS", "DA", "DAS", "DO", "DOS", "VAN", "VON", "SAN", "SANTA"}


def candidatos_nombre_apellido(nombre_completo: str) -> list:
    """Pares (first, last) a consultar en NSOPW para un nombre hispano, del más
    probable al menos probable. Las partículas se unen al apellido siguiente
    ("MARIA DE LA ROSA PEREZ" → last="DE LA ROSA").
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


_RE_INDET = re.compile(r"\b(NO SE PUDO DETERMINAR|NO ES POSIBLE DETERMINAR|INDETERMINAD[OA]|"
                       r"ERROR AL ANALIZAR|ERROR DE CARGA|FORMULARIO NO ENVIADO|CANNOT DETERMINE|"
                       r"UNABLE TO DETERMINE)\b")
_RE_NO = re.compile(r"\b(NO APARECE|NO FIGURA|NO SE ENCONTR\w*|SIN RESULTADOS|NO HAY RESULTADOS|"
                    r"NO RESULTS|NOT FOUND|DOES NOT APPEAR|NO MATCH\w*|NO OFFENDERS?)\b")
_RE_SI = re.compile(r"\b(APARECE|SI FIGURA|APPEARS|MATCH FOUND|RESULTS FOUND)\b")


def clasificar_resultado(texto) -> bool | None:
    """Interpreta la respuesta del análisis de NSOPW.
    True  = la persona APARECE en el registro.
    False = el texto dice explícitamente que NO aparece.
    None  = indeterminado (vacío, error, respuesta ambigua que trae ambas
            opciones o ninguna). None NUNCA debe tratarse como "limpio".
    'NO APARECE' no cuenta como 'APARECE'."""
    t = _norm(texto)
    if not t:
        return None
    if _RE_INDET.search(t):
        return None
    negativos = len(_RE_NO.findall(t))
    # Quitar las frases negativas antes de buscar positivos ("NO APARECE" ⊃ "APARECE")
    sin_neg = _RE_NO.sub(" ", t)
    positivos = len(_RE_SI.findall(sin_neg))
    if positivos and not negativos:
        return True
    if negativos and not positivos:
        return False
    return None


def _ejecutar_busqueda(nombre: str, apellido: str) -> tuple:
    """Abre el portal, acepta términos, busca y devuelve (screenshot_png, json_api|None).
    json_api es la respuesta de https://nsopw-api.ojp.gov/.../v1.0/search que usa la
    propia página para pintar la tabla (offenders + estado de cada registro estatal)."""
    if not (apellido or "").strip():
        raise ValueError("NSOPW requiere el apellido (Last Name)")
    datos_api = None
    screenshot = None
    asyncio.set_event_loop(asyncio.new_event_loop())
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1280, "height": 900},
            )
            page = context.new_page()

            print(f"   🌐 Abriendo {URL_NSOPW} ...")
            try:
                resp = page.goto(URL_NSOPW, wait_until="networkidle", timeout=30000)
            except Exception as e:
                raise NSOPWNoDisponible(f"El portal NSOPW no cargó: {type(e).__name__}")
            if resp is not None and resp.status >= 400:
                raise NSOPWNoDisponible(f"El portal NSOPW respondió {resp.status}")
            page.wait_for_timeout(2000)

            # ── Aceptar modal de términos (#confirmBtn) ───────────────────
            try:
                btn_terms = page.locator(SEL_BTN_TERMINOS)
                if btn_terms.count() > 0 and btn_terms.is_visible():
                    print("   ✅ Aceptando términos y condiciones...")
                    btn_terms.click()
                    page.wait_for_load_state("networkidle", timeout=15000)
                    page.wait_for_timeout(2000)
            except Exception as e:
                print(f"   ⚠️  Modal de términos no detectado: {e}")

            # ── Llenar campos del formulario ──────────────────────────────
            print(f"   📝 Ingresando: First='{nombre}' | Last='{apellido}'")
            try:
                page.fill(SEL_FIRSTNAME, nombre or "", timeout=8000)
                page.fill(SEL_LASTNAME,  apellido, timeout=8000)
            except Exception as e:
                print(f"   ❌ Error llenando formulario: {e}")
                raise NSOPWNoDisponible("No se pudo llenar el formulario de NSOPW (el portal cambió o no cargó)")

            # ── Click en Search capturando la respuesta de la API ─────────
            clic_ok = False
            try:
                btn_search = page.locator(SEL_BTN_SEARCH)
                btn_search.scroll_into_view_if_needed(timeout=8000)
                with page.expect_response(
                        lambda r: "/v1.0/search" in r.url and r.request.method == "POST",
                        timeout=40000) as info:
                    btn_search.click(timeout=8000)
                    clic_ok = True
                    print("   🚀 Búsqueda enviada. Esperando resultados...")
                r_api = info.value
                datos_api = r_api.json() if r_api.status == 200 else {"statusCode": r_api.status}
            except Exception as e:
                if not clic_ok:
                    print(f"   ❌ Error al hacer click en Search: {e}")
                    raise NSOPWNoDisponible("No se pudo enviar la búsqueda en NSOPW (botón de búsqueda no disponible)")
                print(f"   ⚠️  No se capturó la respuesta de la API de búsqueda: {type(e).__name__}")

            # ── Esperar que carguen los resultados ────────────────────────
            try:
                page.wait_for_load_state("networkidle", timeout=25000)
            except Exception:
                pass
            page.wait_for_timeout(5000 if datos_api is None else 1500)
            page.evaluate("window.scrollTo(0, 400)")
            page.wait_for_timeout(1000)
            screenshot = page.screenshot(full_page=True, type="png")
        finally:
            browser.close()
    finally:
        pw.stop()
    if not screenshot or len(screenshot) < 1000:
        raise NSOPWNoDisponible("No se obtuvo captura del resultado de NSOPW")
    return screenshot, datos_api


def buscar_nsopw(nombre: str, apellido: str) -> bytes:
    """
    Abre el portal NSOPW, acepta términos, llena nombre/apellido y
    devuelve un screenshot del resultado (bytes PNG).
    Lanza NSOPWNoDisponible si la consulta no se completa.
    """
    screenshot, _ = _ejecutar_busqueda(nombre, apellido)
    return screenshot


def _nombre_persona(n: dict) -> str:
    n = n or {}
    return " ".join(x for x in (n.get("givenName"), n.get("middleName"), n.get("surName")) if x)


def consultar_nsopw(nombre: str, apellido: str) -> dict:
    """Consulta DETERMINÍSTICA (sin IA): lee la respuesta JSON de la API que usa el
    portal. Recomendada en lugar de screenshot + visión.
    Retorna {"total": int, "registros": [...], "jurisdicciones_consultadas": int,
             "jurisdicciones_con_error": [ids], "screenshot": bytes}.
    Cada registro: nombre, coincide_por ("nombre"|"alias"), alias, edad, genero,
    fecha_nacimiento, jurisdiccion, ubicacion, url.
    Lanza NSOPWNoDisponible si no hubo respuesta válida, o si hay 0 resultados y
    algún registro estatal no respondió (la búsqueda quedó incompleta)."""
    screenshot, data = _ejecutar_busqueda(nombre, apellido)
    if not isinstance(data, dict):
        raise NSOPWNoDisponible("No se recibió la respuesta de la API de búsqueda de NSOPW")
    if data.get("statusCode") != 200 or not isinstance(data.get("offenders"), list):
        raise NSOPWNoDisponible(f"La API de búsqueda de NSOPW respondió {data.get('statusCode')}")
    estados = data.get("jurisdictionStatus") or []
    fallidas = [j.get("jurisdictionId", "?") for j in estados if j.get("statusCode") != 200]
    ap = _norm(apellido)
    registros = []
    for o in data["offenders"]:
        principal = _nombre_persona(o.get("name"))
        sur = _norm((o.get("name") or {}).get("surName", ""))
        alias = [_nombre_persona(a) for a in (o.get("aliases") or [])]
        loc = (o.get("locations") or [{}])[0] or {}
        registros.append({
            "nombre": principal,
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
            f"NSOPW: {len(fallidas)} registro(s) estatal(es) no respondieron ({', '.join(fallidas[:8])}); "
            "la búsqueda quedó incompleta")
    return {"total": len(registros), "registros": registros,
            "jurisdicciones_consultadas": len(estados), "jurisdicciones_con_error": fallidas,
            "screenshot": screenshot}


def analizar_con_gemini_vision(screenshot_bytes: bytes,
                                nombre: str, apellido: str) -> str:
    """
    Manda el screenshot del resultado NSOPW a Gemini Vision y obtiene
    una respuesta clara sobre si la persona aparece o no.
    """
    b64 = base64.b64encode(screenshot_bytes).decode()
    nombre_completo = f"{nombre} {apellido}".strip()

    opcion_no   = f"✅ '{nombre_completo}' NO aparece en el registro NSOPW de ofensores sexuales de EE.UU."
    opcion_si   = f"⚠️  '{nombre_completo}' APARECE en el registro NSOPW de ofensores sexuales de EE.UU."
    opcion_err  = "⚠️  No se pudo determinar el resultado (error de carga o formulario no enviado)."

    prompt = (
        f"NSOPW sex offender search for '{nombre} {apellido}'. Results or no results? Responde SOLO:\n"
        f"- '{opcion_no}'\n- '{opcion_si}'\n- '{opcion_err}'"
    )

    if not screenshot_bytes:
        raise NSOPWNoDisponible("No hay captura de NSOPW para analizar")
    try:
        resp = modelo_gemini.generate_content([
            {
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/png", "data": b64}},
                ],
            }
        ])
        texto = (resp.text or "").strip()
    except Exception as e:
        raise NSOPWNoDisponible(f"No se pudo analizar la captura de NSOPW con IA: {e}")
    if not texto:
        raise NSOPWNoDisponible("El análisis con IA de NSOPW devolvió una respuesta vacía")
    return texto


def main():
    print("\n" + "═" * 65)
    print("   🇺🇸 NSOPW – REGISTRO NACIONAL DE OFENSORES SEXUALES (EE.UU.)")
    print("       Fuente: nsopw.gov | Dru Sjodin National Website")
    print(f"   {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("═" * 65 + "\n")

    while True:
        sep("═")
        nombre   = input("  👤 Nombre(s) / First Name  (Enter para omitir): ").strip()
        apellido = input("  👤 Apellido(s) / Last Name  (obligatorio):       ").strip()

        if not apellido:
            print("  ⚠️  El apellido es obligatorio (requerido por el portal NSOPW).")
            if input("  ¿Reintentar? (s/n): ").strip().lower() != "s": break
            continue

        print(f"\n  ⏳ Consultando NSOPW para: {nombre} {apellido}")
        print("     (Navegador en segundo plano, ~35 seg...)\n")

        sep("═")
        try:
            screenshot = buscar_nsopw(nombre, apellido)
            print("   🤖 Analizando resultado con IA (visión)...\n")
            resultado = analizar_con_gemini_vision(screenshot, nombre, apellido)
            sep()
            print(f"\n  {resultado}")
            print(f"  Clasificación: {clasificar_resultado(resultado)}\n")
        except Exception as e:
            print(f"  ❌ No se pudo completar la consulta NSOPW: {e}")

        sep("═")
        if input("  ¿Otra consulta? (s/n): ").strip().lower() != "s":
            print("\n  ¡Hasta luego!\n")
            break


if __name__ == "__main__":
    main()
