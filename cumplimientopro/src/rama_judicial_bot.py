import requests
import os
import json
import time
import urllib3
from llm_client import GenerativeModel
import asyncio
from playwright.sync_api import sync_playwright
from datetime import datetime

urllib3.disable_warnings()

# ─── Configuración ──────────────────────────────────────────────────
model = GenerativeModel()  # OpenAI GPT-5-nano via llm_client

BASE_API     = "https://consultaprocesos.ramajudicial.gov.co:448/api/v2"
DEPTOS_URL   = f"{BASE_API}/Lista/Departamentos"
MUNIC_URL    = f"{BASE_API}/Lista/MunicipiosByDepto"
PROC_URL     = f"{BASE_API}/Procesos/Consulta/NombreRazonSocial"

TIPO_OPCIONES = {"1": ("nat", "Natural"), "2": ("jur", "Jurídica")}

# ─── Helpers ────────────────────────────────────────────────────────
def sep(char="─", n=65): print(char * n)

def obtener_lista_via_browser(url: str) -> list:
    """Usa Playwright para obtener listas de parámetros del API (requiere sesión browser)."""
    resultado = []
    asyncio.set_event_loop(asyncio.new_event_loop())
    pw = sync_playwright().start()
    try:
        b = pw.chromium.launch(headless=True)
        ctx = b.new_context(user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
        ))
        page = ctx.new_page()

        def captura(resp):
            if url in resp.url or resp.url.endswith(url.split("/")[-1]):
                try:
                    resultado.extend(resp.json())
                except: pass

        page.on("response", captura)
        page.goto(
            "https://consultaprocesos.ramajudicial.gov.co/Procesos/NombreRazonSocial",
            wait_until="networkidle", timeout=30000
        )
        time.sleep(2)
        b.close()
    finally:
        pw.stop()
    return resultado

def obtener_departamentos() -> list:
    return obtener_lista_via_browser(DEPTOS_URL)

def obtener_municipios(cod_depto: str) -> list:
    """Llama al API de municipios usando las cookies de Playwright."""
    municipios = []
    asyncio.set_event_loop(asyncio.new_event_loop())
    pw = sync_playwright().start()
    try:
        b = pw.chromium.launch(headless=True)
        ctx = b.new_context(user_agent="Mozilla/5.0")
        page = ctx.new_page()

        def captura(resp):
            if "MunicipiosByDepto" in resp.url or cod_depto.strip() in resp.url:
                try:
                    municipios.extend(resp.json())
                except: pass

        page.on("response", captura)
        # Navegar a la página base para tener cookies válidas
        page.goto(
            "https://consultaprocesos.ramajudicial.gov.co/Procesos/NombreRazonSocial",
            wait_until="networkidle", timeout=30000
        )
        # Hacer la llamada API desde dentro del browser (tiene los cookies válidos)
        res = page.evaluate(f"""async () => {{
            const r = await fetch('{MUNIC_URL}/{cod_depto.strip()}',
                {{headers: {{'Accept':'application/json'}}}});
            return await r.json();
        }}""")
        if res:
            municipios.extend(res)
        b.close()
    finally:
        pw.stop()
    return municipios

class RamaJudicialError(RuntimeError):
    """La consulta a la Rama Judicial NO se completó: el resultado no es 'sin procesos'."""


class DemasiadosResultados(RamaJudicialError):
    """La Rama Judicial rechaza la consulta porque hay más de 1.000 coincidencias."""


MSG_DEMASIADOS = ("Demasiados resultados (más de 1.000) en la Rama Judicial: la consulta "
                  "no se completó; se requiere el nombre completo (nombres y apellidos) "
                  "o un criterio más específico (departamento/ciudad).")

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36")


def _interpretar_respuesta(status: int, data, texto: str = "") -> dict:
    """Convierte (status HTTP, cuerpo) en el dict de la API o lanza RamaJudicialError."""
    msg = ""
    if isinstance(data, dict):
        msg = str(data.get("Message") or data.get("message") or "")
    low = (msg or texto or "").lower()
    if status == 400 and ("mil registros" in low or "1000" in low or "1.000" in low):
        raise DemasiadosResultados(MSG_DEMASIADOS)
    if status != 200:
        detalle = f": {msg[:150]}" if msg else ""
        raise RamaJudicialError(f"La API de la Rama Judicial respondió {status}{detalle}")
    if not isinstance(data, dict):
        raise RamaJudicialError("La API de la Rama Judicial devolvió una respuesta que no es JSON")
    if not isinstance(data.get("procesos"), list):
        raise RamaJudicialError("La API de la Rama Judicial devolvió una estructura inesperada (sin 'procesos')")
    return data


def _etapa(etapa: str, t0: float):
    """BUG-06: deja en el log en qué etapa va (o se quedó) la consulta y cuánto lleva."""
    print(f"[rama_judicial] {etapa} ({time.time() - t0:.1f}s)", flush=True)


def _consulta_directa(url: str, params: dict, intentos: int = 2, timeout: int = 30) -> dict:
    """Llamada HTTP directa (la API responde sin cookies de navegador; verificado 2026-10).
    Un timeout o corte de conexión transitorio se reintenta con espera creciente (BUG-06)."""
    t0 = time.time()
    for intento in range(1, intentos + 1):
        try:
            _etapa(f"API directa, pagina={params.get('pagina')}, intento {intento}/{intentos}", t0)
            r = requests.get(url, params=params, timeout=timeout,
                             headers={"Accept": "application/json", "User-Agent": _UA,
                                      "Origin": "https://consultaprocesos.ramajudicial.gov.co",
                                      "Referer": "https://consultaprocesos.ramajudicial.gov.co/"})
            break
        except (requests.Timeout, requests.ConnectionError) as e:
            _etapa(f"API directa: {type(e).__name__} en intento {intento}", t0)
            if intento == intentos:
                if isinstance(e, requests.Timeout):
                    raise RamaJudicialError("La API de la Rama Judicial no respondió a tiempo")
                raise RamaJudicialError(f"No se pudo conectar con la API de la Rama Judicial: {type(e).__name__}")
            time.sleep(2 * intento)
        except requests.RequestException as e:
            raise RamaJudicialError(f"No se pudo conectar con la API de la Rama Judicial: {type(e).__name__}")
    _etapa(f"API directa respondió HTTP {r.status_code}", t0)
    try:
        data = r.json()
    except ValueError:
        data = None
    return _interpretar_respuesta(r.status_code, data, r.text[:300])


def _consulta_navegador(api_full: str) -> dict:
    """Respaldo: misma llamada desde un Chromium con la página cargada (cookies/WAF)."""
    res = None
    asyncio.set_event_loop(asyncio.new_event_loop())
    pw = sync_playwright().start()
    try:
        b = pw.chromium.launch(headless=True)
        try:
            ctx = b.new_context(user_agent=_UA)
            page = ctx.new_page()
            page.goto(
                "https://consultaprocesos.ramajudicial.gov.co/Procesos/NombreRazonSocial",
                wait_until="networkidle", timeout=30000
            )
            res = page.evaluate("""async (u) => {
                try {
                    const r = await fetch(u, {headers: {'Accept':'application/json'}});
                    const t = await r.text();
                    let d = null; try { d = JSON.parse(t); } catch(e) {}
                    return {status: r.status, data: d, text: t.slice(0, 300)};
                } catch(e) {
                    return {status: 0, error: e.toString()};
                }
            }""", api_full)
        finally:
            b.close()
    finally:
        pw.stop()
    if not res:
        raise RamaJudicialError("La consulta a la Rama Judicial desde el navegador no devolvió respuesta")
    if res.get("status", 0) == 0:
        raise RamaJudicialError(f"No se pudo conectar con la API de la Rama Judicial: {res.get('error', '')[:150]}")
    return _interpretar_respuesta(res["status"], res.get("data"), res.get("text", ""))


def buscar_procesos_api(nombre: str, tipo_persona: str, cod_despacho: str = "", pagina: int = 1,
                        max_paginas: int = 1) -> dict:
    """Consulta procesos por nombre/razón social en la API de la Rama Judicial.

    Retorna el dict de la API: {"procesos": [...], "paginacion": {"cantidadRegistros":
    TOTAL, "cantidadPaginas": N, ...}, ...}. "procesos" trae la página pedida (20 por
    página); con max_paginas > 1 se concatenan páginas siguientes. El total real de
    procesos es paginacion["cantidadRegistros"] (no len(procesos)).
    La API no distingue mayúsculas ni orden de las palabras.

    ERRORES (decisión: se LANZA excepción, nunca se devuelve {"error": ...}):
      DemasiadosResultados (subclase de RamaJudicialError) – HTTP 400 "más de mil
        registros": la consulta NO se hizo; mensaje legible en MSG_DEMASIADOS.
      RamaJudicialError – cualquier otro HTTP != 200, timeout, respuesta no JSON
        o sin la lista "procesos".
      ValueError – nombre vacío.
    """
    nombre = " ".join(str(nombre or "").split())
    if not nombre:
        raise ValueError("El nombre para consultar la Rama Judicial está vacío")
    qs_params = {
        "nombre": nombre,
        "tipoPersona": tipo_persona,
        "SoloActivos": "false",
        "pagina": str(pagina)
    }
    if cod_despacho:
        qs_params["codificacionDespacho"] = cod_despacho

    try:
        data = _consulta_directa(PROC_URL, qs_params)
    except DemasiadosResultados:
        raise
    except RamaJudicialError as e_directa:
        # Posible bloqueo (WAF/cookies): reintentar desde un navegador real
        from urllib.parse import urlencode
        api_full = f"{PROC_URL}?{urlencode(qs_params)}"
        t_nav = time.time()
        _etapa("respaldo con navegador", t_nav)
        try:
            data = _consulta_navegador(api_full)
            _etapa("respaldo con navegador terminado", t_nav)
        except DemasiadosResultados:
            raise
        except Exception as e_nav:
            raise RamaJudicialError(f"{e_directa} (reintento con navegador: {e_nav})")

    total_pags = int(((data.get("paginacion") or {}).get("cantidadPaginas")) or 1)
    p = pagina
    while max_paginas > 1 and p < min(total_pags, pagina + max_paginas - 1):
        p += 1
        sig = _consulta_directa(PROC_URL, {**qs_params, "pagina": str(p)})
        data["procesos"].extend(sig.get("procesos", []))
    return data


def analizar_procesos_gemini(procesos: list, nombre_buscado: str) -> str:
    """Usa Gemini para analizar la lista de procesos y entregar un resumen claro."""
    if not procesos:
        return "Sin procesos para analizar."

    # Preparar texto representativo de los procesos
    texto_procesos = []
    for i, p in enumerate(procesos[:30], 1):  # máximo 30 para no exceder contexto
        sujetos = p.get("sujetosProcesales", "")
        radicado = p.get("idProceso", p.get("numeroProceso", "N/D"))
        despacho = p.get("despacho", "N/D")
        fecha    = p.get("fechaProceso", p.get("fechaUltimaActuacion", "N/D"))
        texto_procesos.append(
            f"[{i}] Radicado: {radicado} | Despacho: {despacho} | "
            f"Fecha: {fecha} | Sujetos: {sujetos}"
        )

    prompt = f"""Procesos judiciales de "{nombre_buscado}" en Rama Judicial Colombia:

{chr(10).join(texto_procesos)}

Entrega: 1) Resumen (2 líneas) 2) Roles (demandante/demandado) 3) Tipos de proceso 4) Riesgo: BAJO/MEDIO/ALTO. Resalta penales/ejecutivos. Sé conciso."""

    try:
        resp = model.generate_content(prompt)
        return resp.text
    except Exception as e:
        return f"Error al consultar Gemini: {e}"

def seleccionar_de_lista(lista: list, campo_codigo: str, campo_nombre: str, titulo: str) -> tuple:
    """Muestra una lista numerada y permite seleccionar o buscar."""
    sep()
    print(f"\n{titulo}")
    sep()
    opciones_validas = [x for x in lista if x.get(campo_codigo, "").strip()]
    
    print("  Escribe parte del nombre para buscar, o el número de la opción.")
    termino = input(f"  Buscar {titulo.lower()}: ").strip().upper()

    if not termino:
        return "", "Todos"

    # Filtrar por texto
    filtradas = [o for o in opciones_validas if termino in o.get(campo_nombre, "").upper()]

    if not filtradas:
        print(f"  Sin coincidencias para '{termino}'.")
        return "", "Todos"
    if len(filtradas) == 1:
        sel = filtradas[0]
        print(f"  Seleccionado: {sel.get(campo_nombre)}")
        return sel.get(campo_codigo, "").strip(), sel.get(campo_nombre, "")
    
    # Mostrar opciones filtradas
    for i, o in enumerate(filtradas[:20], 1):
        print(f"  [{i:2d}] {o.get(campo_nombre)}")
    try:
        idx = int(input(f"\n  Elige número [1-{min(len(filtradas),20)}]: ").strip()) - 1
        sel = filtradas[idx]
        return sel.get(campo_codigo, "").strip(), sel.get(campo_nombre, "")
    except:
        return "", "Todos"

def pedir_formulario() -> dict | None:
    sep("═")
    print("   ⚖️  CONSULTA RAMA JUDICIAL – PROCESOS POR NOMBRE/RAZÓN SOCIAL")
    print("       Fuente: consultaprocesos.ramajudicial.gov.co")
    sep("═")

    # Tipo de persona
    print("\n  Tipo de persona:")
    print("  [1] NATURAL")
    print("  [2] JURÍDICA")
    tipo_sel = input("\n  Selecciona [1/2] (Enter para Natural): ").strip() or "1"
    tipo_codigo, tipo_nombre = TIPO_OPCIONES.get(tipo_sel, ("nat", "Natural"))

    # Nombre
    nombre = input(f"\n  {'Nombres y Apellidos' if tipo_codigo == 'nat' else 'Razón Social'}: ").strip()
    if not nombre:
        print("  ⚠️  El nombre es obligatorio.")
        return None

    # Departamento (opcional)
    print("\n  Cargando departamentos (puede tomar ~10 segundos)...")
    deptos = obtener_departamentos()
    cod_depto, nom_depto = "", "Todos"
    if deptos:
        cod_depto, nom_depto = seleccionar_de_lista(deptos, "codigo", "nombre", "Departamento (Enter para omitir)")
    else:
        print("  ⚠️  No se pudo cargar la lista de departamentos.")

    # Ciudad / Municipio (dependiente de departamento)
    cod_ciudad, nom_ciudad = "", "Todos"
    if cod_depto:
        print(f"\n  Cargando municipios de {nom_depto}...")
        municipios = obtener_municipios(cod_depto)
        if municipios:
            cod_ciudad, nom_ciudad = seleccionar_de_lista(municipios, "codDespacho", "nombre", "Ciudad/Municipio (Enter para todos)")

    return {
        "nombre": nombre,
        "tipo_persona": tipo_codigo,
        "tipo_nombre": tipo_nombre,
        "cod_ciudad": cod_ciudad,
        "nom_ciudad": nom_ciudad,
        "nom_depto": nom_depto,
    }

def main():
    print("\n" + "═" * 65)
    print("   SISTEMA DE CONSULTA DE PROCESOS – RAMA JUDICIAL COLOMBIA")
    print(f"   {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("═" * 65 + "\n")

    while True:
        params = pedir_formulario()
        if not params:
            if input("\n¿Intentar de nuevo? (s/n): ").strip().lower() != "s": break
            continue

        print(f"\n⏳ Consultando procesos para: {params['tipo_nombre']} «{params['nombre']}»")
        print(f"   Departamento: {params['nom_depto']} | Ciudad: {params['nom_ciudad']}")
        print("   (Esto puede tardar 15-30 segundos mientras se abre el navegador en segundo plano)...\n")

        try:
            resultado = buscar_procesos_api(
                nombre=params["nombre"],
                tipo_persona=params["tipo_persona"],
                cod_despacho=params.get("cod_ciudad", ""),
            )
        except DemasiadosResultados:
            sep("═")
            print("\n  🚫 BÚSQUEDA BLOQUEADA – Demasiados resultados (más de 1.000)")
            sep()
            print("  La Rama Judicial no entrega resultados cuando hay más de 1.000")
            print("  coincidencias para los criterios ingresados.\n")
            print("  Para desbloquear la búsqueda debes ser más específico:")
            faltan = []
            if not params.get("cod_ciudad"):
                if not params.get("nom_depto") or params["nom_depto"] == "Todos":
                    faltan.append("  ➤ Agrega un DEPARTAMENTO")
                faltan.append("  ➤ Agrega una CIUDAD / MUNICIPIO")
            if len(params["nombre"].split()) < 2:
                faltan.append("  ➤ Escribe el NOMBRE COMPLETO (nombre + apellido)")
            if faltan:
                print("\n".join(faltan))
            else:
                print("  ➤ Intenta escribir el nombre y apellido completos")
            sep("═")
            if input("\n¿Reintentar con criterios más específicos? (s/n): ").strip().lower() != "s":
                break
            continue
        except Exception as e:
            sep("═")
            print(f"\n  ❌ Error del API de Rama Judicial:\n  {e}")
            sep("═")
            if input("\n¿Otra consulta? (s/n): ").strip().lower() != "s": break
            continue

        # Extraer procesos de la respuesta
        procesos = resultado.get("procesos", [])
        total = (resultado.get("paginacion") or {}).get("cantidadRegistros", len(procesos))

        sep("═")
        if not procesos:
            print(f"\n  ✅ RESULTADO: No se encontraron procesos judiciales para «{params['nombre']}».\n")
        else:
            print(f"\n  ⚠️  Se encontraron {total} proceso(s) judicial(es) para «{params['nombre']}».\n")

            # Mostrar tabla resumida
            sep()
            print(f"  {'RADICADO':<26} {'DESPACHO':<35} {'SUJETOS PROCESALES'}")
            sep()
            for p in procesos[:15]:
                radicado = str(p.get("idProceso", p.get("numeroProceso", "N/D")))[:25]
                despacho = str(p.get("despacho", ""))[:34]
                sujetos  = str(p.get("sujetosProcesales", ""))[:80]
                print(f"  {radicado:<26} {despacho:<35}")
                if sujetos:
                    print(f"  {'':26} {sujetos}")
                print()

            if len(procesos) < total:
                print(f"  (Mostrando primeros {len(procesos)} de {total} procesos)\n")

            # Análisis con Gemini
            print("─" * 65)
            print(f"  🤖 ANÁLISIS DE RIESGO JURÍDICO (Gemini AI):")
            sep()
            analisis = analizar_procesos_gemini(procesos, params["nombre"])
            for linea in analisis.split("\n"):
                print(f"  {linea}")
            print()

        sep("═")
        if input("¿Realizar otra consulta? (s/n): ").strip().lower() != "s":
            print("\n¡Hasta luego!\n")
            break

if __name__ == "__main__":
    main()
