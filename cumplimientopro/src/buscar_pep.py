import os
import re
import threading
import time
from datetime import datetime

import requests

from matcher_nombres import tokens_consulta, filtrar, IndiceTokens

# ==============================================================
#  API de Personas Políticamente Expuestas (PEP) - datos.gov.co
#
#  El dataset es pequeño (~38 mil filas, ~13 MB, ~4 s), así que se descarga
#  completo, se cachea en memoria y la búsqueda se hace localmente con
#  matcher_nombres: insensible a tildes, Ñ, orden de las palabras, puntuación y
#  espacios dobles ("HERNANDEZ" encuentra "HERNÁNDEZ"; "GOMEZ ALBA ROCIO"
#  encuentra "ALBA ROCIO GÓMEZ HERNÁNDEZ").
#
#  Contrato con web/buscadores.py:
#    consultar_por_nombre(nombre)       -> list[dict]  (registros SIGEP)
#    consultar_por_documento(numero)    -> list[dict]
#  Lista vacía = se consultó la base completa y no hay coincidencias.
#  Si la base no se pudo obtener (HTTP != 200, respuesta vacía o con estructura
#  inesperada, timeout) se LANZA PEPNoDisponible con mensaje en español.
# ==============================================================
API_URL = "https://www.datos.gov.co/resource/3qxn-uc22.json"
HEADERS = {
    "Accept": "application/json",
    "User-Agent": "CumplimientoApp/1.0"
}
LIMITE = 20            # máximo de registros a mostrar por búsqueda (solo consola)
_PAGINA = 50_000       # filas por petición a la API Socrata
_MIN_FILAS = 10_000    # menos que esto = respuesta incompleta (el dataset tiene ~38k)
_TIMEOUT = int(os.environ.get("PEP_TIMEOUT", "60"))
_TTL_S = float(os.environ.get("PEP_CACHE_HORAS", "12")) * 3600
# Si la actualización falla se sigue usando la copia en memoria mientras no supere
# esta antigüedad (es la misma lista oficial, descargada hace pocas horas).
_MAX_STALE_S = float(os.environ.get("PEP_CACHE_MAX_HORAS", "48")) * 3600

_cache = {"ts": 0.0, "registros": [], "indice": None, "por_doc": {}}
_cache_lock = threading.Lock()


class PEPNoDisponible(RuntimeError):
    """La base PEP no se pudo consultar: el resultado NO es 'no aparece'."""


def sep(char="─", n=60):
    print(char * n)


def _solo_digitos(numero) -> str:
    return re.sub(r"\D", "", str(numero or ""))


def _limpiar_registro(r: dict) -> dict:
    """Aplana el enlace a la hoja de vida (la API lo entrega como {"url": ...})."""
    r = dict(r)
    enlace = r.get("enlace_hoja_vida_sigep")
    if isinstance(enlace, dict):
        r["enlace_hoja_vida_sigep"] = enlace.get("url", "")
    return r


def _descargar_base() -> list:
    """Descarga el dataset completo paginando. Lanza PEPNoDisponible si falla."""
    registros = []
    offset = 0
    while True:
        params = {"$limit": _PAGINA, "$offset": offset, "$order": ":id"}
        try:
            resp = requests.get(API_URL, params=params, headers=HEADERS, timeout=_TIMEOUT)
        except requests.Timeout:
            raise PEPNoDisponible("La API de SIGEP (datos.gov.co) no respondió a tiempo")
        except requests.RequestException as e:
            raise PEPNoDisponible(f"No se pudo conectar con la API de SIGEP (datos.gov.co): {type(e).__name__}")
        if resp.status_code != 200:
            raise PEPNoDisponible(f"La API de SIGEP (datos.gov.co) respondió {resp.status_code}")
        try:
            pagina = resp.json()
        except ValueError:
            raise PEPNoDisponible("La API de SIGEP devolvió una respuesta que no es JSON")
        if not isinstance(pagina, list):
            raise PEPNoDisponible("La API de SIGEP devolvió una estructura inesperada")
        registros.extend(pagina)
        if len(pagina) < _PAGINA:
            break
        offset += _PAGINA
        if offset > 2_000_000:
            raise PEPNoDisponible("La API de SIGEP devolvió más filas de las esperadas")

    if len(registros) < _MIN_FILAS:
        raise PEPNoDisponible(
            f"La API de SIGEP devolvió solo {len(registros)} registros (se esperaban más de {_MIN_FILAS:,})")
    if not all(isinstance(r, dict) and "nombre_pep" in r for r in registros[:100]):
        raise PEPNoDisponible("La API de SIGEP cambió de estructura (falta el campo nombre_pep)")
    return [_limpiar_registro(r) for r in registros]


def _base():
    """Devuelve (registros, indice, por_doc) vigentes; descarga si hace falta."""
    ahora = time.time()
    c = _cache
    if c["registros"] and ahora - c["ts"] < _TTL_S:
        return c["registros"], c["indice"], c["por_doc"]
    with _cache_lock:
        c = _cache
        if c["registros"] and time.time() - c["ts"] < _TTL_S:
            return c["registros"], c["indice"], c["por_doc"]
        try:
            registros = _descargar_base()
        except PEPNoDisponible as e:
            if c["registros"] and time.time() - c["ts"] < _MAX_STALE_S:
                edad_h = (time.time() - c["ts"]) / 3600
                print(f"[PEP] ⚠️  {e}. Se usa la copia descargada hace {edad_h:.1f} h.", flush=True)
                return c["registros"], c["indice"], c["por_doc"]
            raise
        idx = IndiceTokens()
        por_doc = {}
        for i, r in enumerate(registros):
            idx.agregar(i, r.get("nombre_pep", ""))
            d = _solo_digitos(r.get("numero_documento")).lstrip("0")
            if d:
                por_doc.setdefault(d, []).append(i)
        idx.construir()
        nuevo = {"ts": time.time(), "registros": registros, "indice": idx, "por_doc": por_doc}
        _cache.update(nuevo)
        print(f"[PEP] Base SIGEP cargada: {len(registros):,} registros", flush=True)
        return registros, idx, por_doc


def estado_cache() -> dict:
    """Fecha y tamaño de la copia en memoria (diagnóstico / reporte)."""
    if not _cache["registros"]:
        return {"cargada": False}
    return {"cargada": True, "registros": len(_cache["registros"]),
            "descargada": datetime.fromtimestamp(_cache["ts"]).isoformat(timespec="seconds")}


def consultar_por_documento(numero: str) -> list:
    """Registros PEP cuyo numero_documento coincide (se comparan solo los dígitos)."""
    doc = _solo_digitos(numero).lstrip("0")
    if not doc:
        raise ValueError("El número de documento para PEP está vacío o no tiene dígitos")
    registros, _, por_doc = _base()
    return [registros[i] for i in por_doc.get(doc, [])]


def consultar_por_nombre(nombre: str) -> list:
    """Registros PEP cuyo nombre_pep contiene TODAS las palabras significativas del
    nombre buscado, en cualquier orden y sin importar tildes/Ñ/puntuación.
    Mejor coincidencia primero (exacta antes que con palabras adicionales)."""
    if not tokens_consulta(nombre):
        raise ValueError("El nombre a buscar en PEP está vacío o no tiene palabras significativas")
    registros, idx, _ = _base()
    candidatos = [registros[i] for i in sorted(idx.buscar(nombre))]
    return filtrar(nombre, candidatos, ["nombre_pep"])


def imprimir_registro(i: int, r: dict):
    sep()
    print(f"  [{i}] PERSONA POLÍTICAMENTE EXPUESTA – ENCONTRADA EN SIGEP")
    sep()
    print(f"       Nombre completo:   {r.get('nombre_pep', 'N/D')}")
    print(f"       N° Documento:      {r.get('numero_documento', 'N/D')}")
    print(f"       Denominación:      {r.get('denominacion_cargo', 'N/D')}")
    print(f"       Entidad:           {r.get('nombre_entidad', 'N/D')}")

    f_vinc  = r.get("fecha_vinculacion", "")
    f_desv  = r.get("fecha_desvinculacion", "")
    print(f"       Vinculación:       {f_vinc or 'N/D'}")
    print(f"       Desvinculación:    {f_desv if f_desv else '(aún vinculado)'}")
    enlace = r.get("enlace_hoja_vida_sigep", "")
    if enlace:
        print(f"       Hoja de vida:      {enlace}")
    print()


def imprimir_resultado(registros: list, criterio: str):
    sep("═")
    if not registros:
        print(f"\n  ✅ RESULTADO: La persona NO aparece en la base PEP de SIGEP.")
        print(f"     Criterio consultado: {criterio}\n")
    else:
        banner = "⚠️  ALERTA PEP" if len(registros) == 1 else f"⚠️  {len(registros)} REGISTROS PEP"
        print(f"\n  {banner} – Persona(s) encontrada(s) en la base PEP de SIGEP.\n")
        for i, r in enumerate(registros[:LIMITE], 1):
            imprimir_registro(i, r)
        if len(registros) > LIMITE:
            print(f"  (Mostrando {LIMITE} de {len(registros)})")
    sep("═")


def pedir_formulario():
    sep("═")
    print("   👤  CONSULTA PEP – PERSONAS POLÍTICAMENTE EXPUESTAS")
    print("       Fuente: SIGEP / datos.gov.co")
    sep("═")
    print("Ingresa uno o ambos campos (ninguno es obligatorio).")
    print("Si ingresas ambos, la búsqueda se hará solo por cédula.\n")

    doc    = input("📋 Número de documento (exacto):   ").strip()
    nombre = input("🔡 Nombre o apellido (parcial):    ").strip()

    return doc, nombre


def main():
    print("\n" + "═" * 60)
    print("   SISTEMA DE CONSULTA DE PERSONAS POLÍTICAMENTE EXPUESTAS")
    print(f"   {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("═" * 60 + "\n")

    while True:
        doc, nombre = pedir_formulario()

        if not doc and not nombre:
            print("\n⚠️  Ingresa al menos un campo para buscar.")
            if input("¿Intentar de nuevo? (s/n): ").strip().lower() != "s":
                break
            continue

        print("\n⏳ Consultando base de datos PEP...\n")

        if doc:
            try:
                if nombre:
                    print("   ℹ️  Se recibieron cédula y nombre. Buscando solo por cédula...")
                registros = consultar_por_documento(doc)
                imprimir_resultado(registros, f"Documento: {doc}")
            except Exception as e:
                print(f"  ❌ Error consultando por documento: {e}\n")
        else:
            try:
                registros = consultar_por_nombre(nombre)
                imprimir_resultado(registros, f"Nombre: {nombre}")
            except Exception as e:
                print(f"  ❌ Error consultando por nombre: {e}\n")

        if input("¿Realizar otra consulta? (s/n): ").strip().lower() != "s":
            print("\n¡Hasta luego!\n")
            break


if __name__ == "__main__":
    main()
