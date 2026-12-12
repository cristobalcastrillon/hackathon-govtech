import requests
import os
import json
import threading
import time
import unicodedata
from llm_client import GenerativeModel
from matcher_nombres import tokens_consulta, filtrar, normalizar as _norm_mayus
from datetime import datetime

# ==============================================================
#  Búsqueda en la API del Banco Mundial – Firmas/Individuos Vetados
#  Fuente: worldbank.org/en/projects-operations/procurement/debarred-firms
#
#  Contrato con web/buscadores.py:
#    cargar_todas_las_firmas()          -> list[dict] (lista completa, caché 24 h)
#    buscar_en_firmas(firmas, nombre)   -> list[dict] (por tokens, orden libre)
#    formatear_registro(h)              -> dict
#  Si la API no responde 200, cambia de estructura o trae muy pocos registros
#  se LANZA BMNoDisponible (mensaje en español). Lista vacía en buscar_en_firmas
#  = se consultó la lista completa y no hay coincidencias.
#
#  Campos reales de la API (ZPROCSUPP, verificado 2026-10): SUPP_NAME,
#  ADD_SUPP_INFO (alias: "also known as", "AKA", "f/k/a"), SUPP_TYPE_CODE
#  (F=firma, I=individuo, U/C=otros), COUNTRY_NAME, SUPP_ADDR, SUPP_CITY,
#  DEBAR_FROM_DATE, DEBAR_TO_DATE (2999-12-31 = indefinida), DEBAR_REASON,
#  ELIG_STAT (DEBARRED / X-DEBARRED = inhabilitación cruzada de otro banco
#  multilateral), INELIGIBLY_STATUS, SUPP_ID.
# ==============================================================

# ── Configuración IA ────────────────────────────────────────────
modelo_ia = GenerativeModel()  # OpenAI GPT-5-nano via llm_client

# ── Configuración API del Banco Mundial ─────────────────────────
URL_BM_API = (
    "https://apigwext.worldbank.org/dvsvc/v1.0/json/"
    "APPLICATION/ADOBE_EXPRNCE_MGR/FIRM/SANCTIONED_FIRM"
)
# Nota: Este API key es extraído dinámicamente desde la página pública del BM.
# Si falla (401), el script intenta renovarlo automáticamente via Playwright.
BM_API_KEY = os.environ.get("BM_API_KEY", "")

HEADERS_BM = {
    "Accept": "application/json",
    "apikey": BM_API_KEY,
    "Origin": "https://www.worldbank.org",
    "Referer": "https://www.worldbank.org/en/projects-operations/procurement/debarred-firms",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
}

# Cache en memoria para evitar descargar la lista completa en cada búsqueda.
_cache_firmas: list = []
_cache_ts: float = 0.0
_CACHE_TTL_S = float(os.environ.get("BM_CACHE_HORAS", "24")) * 3600
# Si la renovación falla se sigue usando la copia en memoria hasta esta antigüedad
_CACHE_MAX_STALE_S = float(os.environ.get("BM_CACHE_MAX_HORAS", "48")) * 3600
_cache_lock = threading.Lock()
_MIN_REGISTROS = 500   # la lista tiene ~1.500; menos que esto = respuesta incompleta


class BMNoDisponible(RuntimeError):
    """La lista del Banco Mundial no se pudo consultar: el resultado NO es 'limpio'."""


def renovar_api_key() -> str:
    """Usa Playwright para capturar el API key activo de la página del BM."""
    import time
    try:
        import asyncio
        from playwright.sync_api import sync_playwright
    except ImportError:
        return BM_API_KEY

    key_capturado = {"val": ""}

    def on_resp(resp):
        if "SANCTIONED_FIRM" in resp.url:
            req_h = resp.request.headers
            ak = req_h.get("apikey", "")
            if ak:
                key_capturado["val"] = ak

    asyncio.set_event_loop(asyncio.new_event_loop())
    pw = sync_playwright().start()
    try:
        b = pw.chromium.launch(headless=True)
        ctx = b.new_context(user_agent="Mozilla/5.0 AppleWebKit/537.36")
        page = ctx.new_page()
        page.on("response", on_resp)
        page.goto(
            "https://www.worldbank.org/en/projects-operations/procurement/debarred-firms",
            wait_until="networkidle", timeout=60000
        )
        time.sleep(3)
        b.close()

    finally:
        pw.stop()
    return key_capturado["val"] or BM_API_KEY


def _descargar_firmas() -> list:
    """Descarga y valida la lista completa. Lanza BMNoDisponible si algo falla."""
    global BM_API_KEY
    headers = dict(HEADERS_BM)
    headers["apikey"] = BM_API_KEY

    def _get():
        try:
            return requests.get(URL_BM_API, headers=headers, timeout=60)
        except requests.Timeout:
            raise BMNoDisponible("La API del Banco Mundial no respondió a tiempo")
        except requests.RequestException as e:
            raise BMNoDisponible(f"No se pudo conectar con la API del Banco Mundial: {type(e).__name__}")

    resp = _get()
    # Si el key expiró, renovarlo vía Playwright
    if resp.status_code in (401, 403):
        print("   API key del Banco Mundial rechazado, renovando via browser...", flush=True)
        try:
            nuevo = renovar_api_key()
        except Exception as e:
            raise BMNoDisponible(f"La API del Banco Mundial rechazó la llave y no se pudo renovar: {e}")
        if nuevo:
            BM_API_KEY = nuevo
            headers["apikey"] = BM_API_KEY
        resp = _get()

    if resp.status_code != 200:
        raise BMNoDisponible(f"La API del Banco Mundial respondió {resp.status_code}")
    try:
        datos = resp.json()
    except ValueError:
        raise BMNoDisponible("La API del Banco Mundial devolvió una respuesta que no es JSON")

    resp_inner = datos.get("response", datos) if isinstance(datos, dict) else None
    if not isinstance(resp_inner, dict):
        raise BMNoDisponible("La API del Banco Mundial devolvió una estructura inesperada")
    firmas = None
    for clave in ("ZPROCSUPP", "Z01_SOUP_FIRM_EXP_V"):
        if isinstance(resp_inner.get(clave), list):
            firmas = resp_inner[clave]
            break
    if firmas is None:
        raise BMNoDisponible("La API del Banco Mundial cambió de estructura "
                             f"(claves recibidas: {', '.join(list(resp_inner)[:5]) or 'ninguna'})")
    if len(firmas) < _MIN_REGISTROS:
        raise BMNoDisponible(f"La API del Banco Mundial devolvió solo {len(firmas)} registros "
                             f"(se esperaban más de {_MIN_REGISTROS})")
    if not all(isinstance(f, dict) and (f.get("SUPP_NAME") or f.get("FIRM_NAME")) for f in firmas[:50]):
        raise BMNoDisponible("La API del Banco Mundial cambió de estructura (falta SUPP_NAME)")
    return firmas


def cargar_todas_las_firmas() -> list:
    """Lista completa de firmas/individuos vetados (caché en memoria de 24 h)."""
    global _cache_firmas, _cache_ts

    if _cache_firmas and time.time() - _cache_ts < _CACHE_TTL_S:
        return _cache_firmas

    with _cache_lock:
        if _cache_firmas and time.time() - _cache_ts < _CACHE_TTL_S:
            return _cache_firmas
        print("   Descargando lista completa del Banco Mundial...", flush=True)
        try:
            firmas = _descargar_firmas()
        except BMNoDisponible as e:
            if _cache_firmas and time.time() - _cache_ts < _CACHE_MAX_STALE_S:
                edad_h = (time.time() - _cache_ts) / 3600
                print(f"   ⚠️  {e}. Se usa la copia descargada hace {edad_h:.1f} h.", flush=True)
                return _cache_firmas
            raise
        _cache_firmas = firmas
        _cache_ts = time.time()
        print(f"   ✅ {len(firmas)} registros del Banco Mundial cargados en memoria.", flush=True)
        return firmas


def normalizar(texto: str) -> str:
    """Quita tildes y pasa a minúsculas (compatibilidad)."""
    return _norm_mayus(texto or "").lower()


def _variantes_nombre(f: dict) -> list:
    """Nombre principal + alias/información adicional (ADD_SUPP_INFO trae
    'also known as', 'AKA', 'f/k/a', nombre en otro alfabeto, etc.)."""
    out = []
    for k in ("SUPP_NAME", "FIRM_NAME", "firm_name", "name", "ADD_SUPP_INFO"):
        v = f.get(k)
        if v and str(v).strip():
            out.append(str(v))
    return out


def buscar_en_firmas(firmas: list, nombre: str, pais: str = "") -> list:
    """
    Filtra la lista de firmas por nombre (todas las palabras significativas, en
    cualquier orden, sin importar tildes) y opcionalmente por país.
    Busca en SUPP_NAME y en los alias de ADD_SUPP_INFO. Mejor coincidencia primero.
    """
    if not firmas:
        raise BMNoDisponible("La lista del Banco Mundial no está cargada")
    if not tokens_consulta(nombre):
        raise ValueError("El nombre a buscar en Banco Mundial está vacío o no tiene palabras significativas")
    resultados = filtrar(nombre, firmas, _variantes_nombre)
    if pais:
        norm_pais = normalizar(pais)
        resultados = [f for f in resultados
                      if norm_pais in normalizar(f.get("COUNTRY_NAME") or f.get("country_name") or f.get("LAND1") or "")]
    return resultados


_TIPOS = {"I": "Individual", "F": "Empresa"}
_ESTADOS = {
    "DEBARRED": "Inhabilitado por el Banco Mundial",
    "X-DEBARRED": "Inhabilitación cruzada (otro banco multilateral)",
}


def formatear_registro(f: dict) -> dict:
    """Estandariza los campos de un registro para presentación (claves reales de la API)."""
    hasta = f.get("DEBAR_TO_DATE") or f.get("debarment_to") or ""
    if str(hasta).startswith("2999"):
        hasta = "Indefinida"
    tipo_cod = (f.get("SUPP_TYPE_CODE") or "").strip()
    estado = f.get("ELIG_STAT") or ""
    return {
        "nombre":     f.get("SUPP_NAME") or f.get("FIRM_NAME") or f.get("name") or "N/D",
        "alias_info": f.get("ADD_SUPP_INFO") or "",
        "pais":       f.get("COUNTRY_NAME") or f.get("country_name") or "N/D",
        "direccion":  f.get("SUPP_ADDR") or f.get("address") or "N/D",
        "ciudad":     f.get("SUPP_CITY") or f.get("city") or "N/D",
        "desde":      f.get("DEBAR_FROM_DATE") or f.get("debarment_from") or "N/D",
        "hasta":      hasta or "N/D",
        "motivo":     f.get("DEBAR_REASON") or f.get("grounds") or "N/D",
        "estado":     _ESTADOS.get(estado, estado or "N/D"),
        "vigencia":   f.get("INELIGIBLY_STATUS") or "",
        "tipo":       _TIPOS.get(tipo_cod, f"Otro ({tipo_cod})" if tipo_cod else "N/D"),
        "id_bm":      str(f.get("SUPP_ID") or f.get("id") or ""),
    }


def analizar_con_gemini(registros: list, nombre_buscado: str) -> str:
    """Usa Gemini para resumir y calificar el riesgo de los registros encontrados."""
    if not registros:
        return "Sin registros para analizar."

    detalle = []
    for i, r in enumerate(registros[:10], 1):
        f = formatear_registro(r)
        detalle.append(
            f"[{i}] Nombre: {f['nombre']} | País: {f['pais']} | "
            f"Tipo: {f['tipo']} | Desde: {f['desde']} | Hasta: {f['hasta']} | "
            f"Motivo: {f['motivo']}"
        )

    prompt = f"""Eres el motor de análisis de riesgo de cumplimiento corporativo.
Analiza los siguientes registros del Banco Mundial para la búsqueda de «{nombre_buscado}»:

{chr(10).join(detalle)}

Entrega en español:
1. **RESUMEN**: ¿Qué tipo de sanción(es) tiene esta entidad/persona? (máx 2 líneas)
2. **MOTIVO SANCIÓN** (traducido a lenguaje corporativo, máx 15 palabras por registro)
3. **VIGENCIA**: ¿La sanción está actualmente activa o ya expiró?
4. **NIVEL DE RIESGO**: BAJO / MEDIO / ALTO – con justificación breve.

Sé conciso y directo."""

    try:
        resp = modelo_ia.generate_content(prompt)
        return resp.text
    except Exception as e:
        return f"Error al consultar Gemini: {e}"


def sep(char="─", n=65): print(char * n)


def main():
    print("\n" + "═" * 65)
    print("   🏦 BÚSQUEDA BANCO MUNDIAL – FIRMAS/INDIVIDUOS VETADOS")
    print("       Fuente: worldbank.org/procurement/debarred-firms")
    print(f"   {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("═" * 65 + "\n")

    # Cargar la lista completa una sola vez al iniciar
    try:
        firmas = cargar_todas_las_firmas()
    except Exception as e:
        print(f"❌ No se pudo cargar la lista del BM: {e}")
        return

    while True:
        sep("═")
        nombre = input("  👤 Nombre a buscar (firma o individuo): ").strip()
        pais   = input("  🌎 País (opcional, Enter para omitir):  ").strip()

        if not nombre:
            print("  ⚠️  El nombre es obligatorio.")
            if input("  ¿Reintentar? (s/n): ").strip().lower() != "s": break
            continue

        print(f"\n  🔍 Buscando «{nombre}»"
              + (f" en {pais.upper()}" if pais else " en todos los países") + "...")

        resultados = buscar_en_firmas(firmas, nombre, pais)

        sep("═")
        if not resultados:
            print(f"\n  ✅ RESULTADO: «{nombre}» NO aparece en la lista de")
            print("     firmas/individuos vetados del Banco Mundial.\n")
        else:
            banner = "⚠️  ALERTA" if len(resultados) == 1 else f"⚠️  {len(resultados)} COINCIDENCIAS"
            print(f"\n  {banner} – Encontrado(s) en la lista de vetados del BM.\n")
            sep()

            for i, reg in enumerate(resultados[:15], 1):
                f = formatear_registro(reg)
                print(f"  [{i}] {'─'*55}")
                print(f"       Nombre:     {f['nombre']}")
                print(f"       Tipo:       {f['tipo']}")
                print(f"       País:       {f['pais']}")
                if f['ciudad'] != "N/D":
                    print(f"       Ciudad:     {f['ciudad']}")
                print(f"       Sancionado: {f['desde']} → {f['hasta']}")
                print(f"       Motivo:     {f['motivo']}")
                if f['id_bm']:
                    print(f"       ID BM:      {f['id_bm']}")
                print()

            if len(resultados) > 15:
                print(f"  (Mostrando 15 de {len(resultados)} coincidencias)\n")

            # Análisis con Gemini AI
            sep()
            print("  🤖 ANÁLISIS DE RIESGO (Gemini AI):")
            sep()
            analisis = analizar_con_gemini(resultados, nombre)
            for linea in analisis.split("\n"):
                print(f"  {linea}")
            print()

        sep("═")
        if input("  ¿Realizar otra consulta? (s/n): ").strip().lower() != "s":
            print("\n  ¡Hasta luego!\n")
            break


if __name__ == "__main__":
    main()
