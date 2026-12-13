"""
Orquestador de búsquedas en listas restrictivas.
Importa los módulos de src/ y coordina la ejecución de cada búsqueda.
"""
import asyncio
import re
import hashlib
import time
import traceback
import os
import sys
import json
import unicodedata
import threading
import uuid
from pathlib import Path
from datetime import datetime, timedelta

import socket
import requests
import pandas as pd

from database import save_job, load_job
from llm_client import GenerativeModel

# ── Paths ─────────────────────────────────────────────────────────
ROOT_DIR  = Path(__file__).parent.parent
SRC_DIR   = ROOT_DIR / "src"
OFAC_DIR  = ROOT_DIR / "bases OFAC"
ONU_DIR   = ROOT_DIR / "Bases ONU"
BID_DIR   = ROOT_DIR / "Bases BID"
EUR_DIR   = ROOT_DIR / "Bases Europol"
FSF_DIR   = ROOT_DIR / "Bases FSF"
BM_DIR    = ROOT_DIR / "Bases Banco Mundial"
DIAN_DIR  = ROOT_DIR / "Bases DIAN"

sys.path.insert(0, str(SRC_DIR))

_gemini = GenerativeModel()  # Usa OPENAI_API_KEY + LLM_MODEL del env (default gpt-5-nano)

# ── Caché de archivos locales ──────────────────────────────────────
_cache: dict = {}

# ── Job queue async ────────────────────────────────────────────────
_jobs: dict = {}
_jobs_lock = threading.Lock()

# ── Semáforo global: máx Chromium simultáneos (host 2 cores / 1.9 GB RAM) ──
# Con ICIJ cargado en memoria (~700 MB) + Flask (~700 MB), solo cabe 1 Chromium (~200 MB)
# sin caer en OOM. Subir a 2 mata subprocess silenciosamente cuando ICIJ está activo.
_MAX_PLAYWRIGHT_CONCURRENT = 1
_playwright_semaphore = threading.Semaphore(_MAX_PLAYWRIGHT_CONCURRENT)

# ── Caché de resultados de consultas (3 días TTL) ──────────────────
_CACHE_TTL_DAYS = 3
_results_cache: dict = {}   # {cache_key: {"ts": datetime, "result": dict}}
_results_cache_lock = threading.Lock()


def _cache_key(lista_id: str, datos: dict) -> str:
    """Genera clave única para cache basada en lista + datos de entrada."""
    # Todos los campos que pueden usar las búsquedas (p.ej. PEP también busca por
    # documento aunque solo "requiera" nombre) + versión de las listas locales.
    partes = [lista_id, str(_version_listas())]
    for campo in ("nombre", "tipo_documento", "numero_documento", "fecha_expedicion", "nit"):
        partes.append(_norm(str(datos.get(campo, ""))))
    raw = "|".join(partes)
    return hashlib.md5(raw.encode()).hexdigest()


def _version_listas() -> float:
    """Fecha de modificación más reciente de las listas descargadas: si se
    actualiza una lista, las entradas de caché anteriores dejan de usarse."""
    mt = 0.0
    for d in (OFAC_DIR, ONU_DIR, BID_DIR, FSF_DIR, DIAN_DIR):
        try:
            for f in d.iterdir():
                mt = max(mt, f.stat().st_mtime)
        except OSError:
            pass
    return mt


def _cache_get(lista_id: str, datos: dict) -> dict | None:
    """Retorna resultado cacheado si existe y no ha expirado."""
    key = _cache_key(lista_id, datos)
    with _results_cache_lock:
        entry = _results_cache.get(key)
    if not entry:
        return None
    if datetime.now() - entry["ts"] > timedelta(days=_CACHE_TTL_DAYS):
        with _results_cache_lock:
            _results_cache.pop(key, None)
        return None
    return entry["result"]


_RESULTS_CACHE_MAX = 100  # máximo de entradas para evitar crecimiento ilimitado

def _cache_set(lista_id: str, datos: dict, result: dict):
    """Guarda resultado en cache. Evicta la entrada más antigua si supera el máximo."""
    key = _cache_key(lista_id, datos)
    with _results_cache_lock:
        _results_cache[key] = {"ts": datetime.now(), "result": result}
        # Evictar entradas más antiguas si supera el límite
        if len(_results_cache) > _RESULTS_CACHE_MAX:
            oldest_key = min(_results_cache, key=lambda k: _results_cache[k]["ts"])
            _results_cache.pop(oldest_key, None)


# Fuentes que NO se cachean: portales con captcha y consultas en vivo (scraping).
# Solo se cachean búsquedas en listas descargadas y APIs estables.
_NO_CACHE = {"contraloria", "policia", "inhabilidades", "registraduria", "bdme", "procuraduria",
             "rama_judicial", "nsopw", "interpol", "cia"}

# Coincidencias solo por nombre en fuentes informativas: posible homónimo (ámbar),
# no hallazgo confirmado. Las listas de sanciones (OFAC, ONU, UE...) son "coincidencia".
_LISTAS_HOMONIMO = {"rama_judicial", "icij", "cia", "nsopw"}

# Tipos de documento que admite cada portal (si no, la fuente queda "omitida")
_TIPOS_SOPORTADOS = {
    "contraloria":   {"CC", "CE", "TI", "PA", "PEP", "PPT"},
    "policia":       {"CC", "CE", "PA"},
    "inhabilidades": {"CC", "CE", "PA"},
    "registraduria": {"CC"},
    "bdme":          {"CC", "NIT", "TI", "CE", "PA", "PPT"},
    "procuraduria":  {"CC", "PEP", "NIT", "CE", "PPT"},
}
_TIPOS_SOPORTADOS_CROMA = {
    "contraloria":           {"CC", "CE", "TI", "PA", "PEP", "PPT"},
    "policia":               {"CC", "CE", "PA", "DPO"},
    "inhabilidades":         {"CC", "CE", "PA"},
    "registraduria":         {"CC"},
    "bdme":                  {"CC", "NIT", "TI", "CE", "PA", "RC", "PPT"},
    "procuraduria":          {"CC", "PEP", "NIT", "CE", "PPT"},
    "rama_judicial":         {"CC", "NIT", "CE", "TI", "PA", "RC", "PEP", "PPT"},
    "pep_funcion_publica":   {"CC", "CE", "TI", "PA", "PEP", "PPT", "RC"},
    "rues_croma":            {"NIT"},
    "supersociedades_croma": {"NIT"},
}
_PROC_TIPO = {"CC": 1, "PEP": 0, "NIT": 2, "CE": 5, "PPT": 10}
_PROC_TIPO_INV = {v: k for k, v in _PROC_TIPO.items()}
_NOMBRE_CAMPO = {"numero_documento": "número de documento", "fecha_expedicion": "fecha de expedición",
                 "tipo_documento": "tipo de documento", "nombre": "nombre"}

# Fuentes reemplazadas y añadidas cuando Croma API está configurada
_FUENTES_CROMA_REEMPLAZO = {
    "procuraduria", "registraduria", "contraloria", "policia", "bdme", "rama_judicial",
}
_FUENTES_CROMA_NUEVAS = {
    "pep_funcion_publica", "rues_croma", "supersociedades_croma",
}


def _croma_disponible() -> bool:
    try:
        import croma_client as cc
        return bool(cc.croma_disponible())
    except Exception:
        return False


def _supersociedades_habilitada() -> bool:
    raw = (os.environ.get("CROMA_ENABLE_SUPERSOCIEDADES", "1") or "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _usa_croma(lista_id: str, datos: dict | None = None) -> bool:
    if not _croma_disponible():
        return False
    if lista_id in _FUENTES_CROMA_NUEVAS:
        return True
    if lista_id == "rama_judicial":
        if datos is None:
            return True
        return bool(str(datos.get("numero_documento") or datos.get("nit") or "").strip())
    return lista_id in _FUENTES_CROMA_REEMPLAZO


def nuevo_job(datos: dict = None) -> str:
    job_id = str(uuid.uuid4())
    job = {
        "status": "pending",
        "progreso": [],
        "resultados": [],
        "resumen": "",
        "datos": datos or {},
        "created_at": datetime.now().isoformat()
    }
    with _jobs_lock:
        _jobs[job_id] = job
    save_job(job_id, job)
    return job_id


def get_job(job_id: str) -> dict:
    # Primero memoria; si no está (otro worker o reinicio), recuperar de DB
    with _jobs_lock:
        job = _jobs.get(job_id)
    if job is None:
        job = load_job(job_id)
        if job:
            with _jobs_lock:
                _jobs[job_id] = job  # re-cachear
    return job


# ── Definición de listas ────────────────────────────────────────────
LISTAS = {
    "ofac":          {"nombre": "OFAC (SDN + Consolidado)",         "cat": "internacional", "req": ["nombre"], "captcha": False},
    "onu":           {"nombre": "ONU – Lista Consolidada",          "cat": "internacional", "req": ["nombre"], "captcha": False},
    "bm":            {"nombre": "Banco Mundial",                    "cat": "internacional", "req": ["nombre"], "captcha": False},
    "bid":           {"nombre": "BID – Banco Interamericano",       "cat": "internacional", "req": ["nombre"], "captcha": False},
    "europol":       {"nombre": "UE Sanciones (duplicado de FSF)",           "cat": "internacional", "req": ["nombre"], "captcha": False},
    "fsf":           {"nombre": "FSF – Sanciones Financieras UE",   "cat": "internacional", "req": ["nombre"], "captcha": False},
    "interpol":      {"nombre": "Interpol (Noticias Rojas/Amarillas)","cat": "internacional","req": ["nombre"], "captcha": False},
    "cia":           {"nombre": "CIA – Líderes Mundiales",          "cat": "internacional", "req": ["nombre"], "captcha": False},
    "icij":          {"nombre": "ICIJ – Panama/Pandora Papers",     "cat": "offshore",      "req": ["nombre"], "captcha": False},
    "pep":           {"nombre": "PEP Colombia (SIGEP)",             "cat": "colombia",      "req": ["nombre"], "captcha": False},
    "rama_judicial": {"nombre": "Rama Judicial",                    "cat": "colombia",      "req": ["nombre"], "captcha": False},
    "contraloria":   {"nombre": "Contraloría",                      "cat": "colombia",      "req": ["tipo_documento","numero_documento"], "captcha": True,
                      "portal": "https://cfiscal.contraloria.gov.co/certificados/certificadopersonanatural.aspx"},
    "policia":       {"nombre": "Policía Nacional",                  "cat": "colombia",      "req": ["tipo_documento","numero_documento"], "captcha": True,
                      "portal": "https://antecedentes.policia.gov.co:7005/WebJudicial/antecedentes.xhtml"},
    "inhabilidades": {"nombre": "Inhabilidades Policía",            "cat": "colombia",      "req": ["tipo_documento","numero_documento","fecha_expedicion"], "captcha": True,
                      "portal": "https://inhabilidades.policia.gov.co:8080/"},
    "registraduria": {"nombre": "Registraduría",                    "cat": "colombia",      "req": ["numero_documento","fecha_expedicion"], "captcha": True,
                      "portal": "https://certvigenciacedula.registraduria.gov.co/"},
    "bdme":          {"nombre": "BDME – Deudores Morosos",          "cat": "colombia",      "req": ["tipo_documento","numero_documento"], "captcha": True,
                      "portal": "https://eris.contaduria.gov.co/BDME/"},
    "procuraduria":  {"nombre": "Procuraduría",                     "cat": "colombia",      "req": ["tipo_documento","numero_documento"], "captcha": True,
                      "portal": "https://www.procuraduria.gov.co/Pages/Generacion-de-antecedentes.aspx"},
    "nsopw":         {"nombre": "NSOPW – Registro Sexual EE.UU.",   "cat": "eeuu",          "req": ["nombre"], "captcha": False},
    "dian":          {"nombre": "DIAN – Proveedores Ficticios",     "cat": "colombia",      "req": ["nombre"], "captcha": False},
    "pep_funcion_publica": {
        "nombre": "PEP Función Pública (Decreto 830)",
        "cat": "pep",
        "req": ["numero_documento"],
        "captcha": False,
        "solo_croma": True,
    },
    "rues_croma": {
        "nombre": "RUES – Registro Mercantil",
        "cat": "colombia",
        "req": ["numero_documento"],
        "captcha": False,
        "solo_croma": True,
    },
    "supersociedades_croma": {
        "nombre": "Supersociedades – Accionistas",
        "cat": "colombia",
        "req": ["numero_documento"],
        "captcha": False,
        "solo_croma": True,
    },
}

# Nota: "bdme" NO va en la preselección por defecto (portal lento, ~5 min).
# Sigue disponible en LISTAS para que el usuario lo marque manualmente si lo necesita.
LISTAS_NACIONAL      = ["ofac","onu","bm","bid","pep","contraloria","policia",
                         "inhabilidades","registraduria","procuraduria","rama_judicial","dian","icij"]
LISTAS_INTERNACIONAL = ["ofac","onu","bm","bid","fsf","interpol","cia","icij"]
# "europol" se conserva en LISTAS solo para mostrar consultas antiguas: era una copia de FSF.
LISTAS_OCULTAS = {"europol"}


def listas_activas(origen: str = "nacional", tipo_persona: str = "natural") -> list:
    """Devuelve las listas recomendadas, enriquecidas con fuentes Croma si está activo."""
    base = list(LISTAS_NACIONAL if origen == "nacional" else LISTAS_INTERNACIONAL)
    if not _croma_disponible() or origen != "nacional":
        return base
    if tipo_persona == "juridica":
        extras = ["bdme", "rues_croma"]
        if _supersociedades_habilitada():
            extras.append("supersociedades_croma")
        extras.append("pep_funcion_publica")
    else:
        extras = ["bdme", "pep_funcion_publica"]
    for lid in extras:
        if lid not in base:
            base.append(lid)
    return base


# ── Normalización ──────────────────────────────────────────────────
def _norm(texto: str) -> str:
    if not texto or not isinstance(texto, str):
        return ""
    t = unicodedata.normalize("NFD", texto)
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return t.lower().strip()


# ── Listas descargadas (OFAC, ONU, BID, UE, DIAN) ──────────────────
# Coincidencia por palabras completas, sin importar orden, tildes ni puntuación
# (src/matcher_nombres.py), con índice invertido construido una vez por versión
# del archivo. Antes se buscaba el nombre completo como subcadena: "Nicolas Maduro
# Moros" no encontraba "MADURO MOROS, Nicolas" en OFAC.
_INDICES: dict = {}
_INDICES_LOCK = threading.Lock()


def _indice_lista(clave: str, archivos: list, construir):
    """construir(archivos) -> (registros, variantes_por_registro, texto_documentos)."""
    import matcher_nombres as mn
    firma = tuple((str(f), f.stat().st_mtime) for f in archivos)
    with _INDICES_LOCK:
        hit = _INDICES.get(clave)
        if hit and hit["firma"] == firma:
            return hit
        t0 = time.time()
        regs, variantes, docs = construir(archivos)
        idx = mn.IndiceTokens()
        for i, v in enumerate(variantes):
            idx.agregar(i, v)
        idx.construir()
        hit = {"firma": firma, "regs": regs, "idx": idx, "docs": docs, "vars": variantes}
        _INDICES[clave] = hit
        print(f"[{clave}] índice: {len(regs)} registros en {time.time()-t0:.1f}s", flush=True)
        return hit


# Números de identificación que trae un registro (cédula, pasaporte, NIT, ID nacional...):
# secuencias de 6 a 15 dígitos, con puntos o guiones internos, que no sean teléfonos/fax.
_RE_NUM_ID = re.compile(r"(?<![\d])\d[\d.\-]{4,}\d(?![\d])")


def _numeros_documento(texto: str) -> set:
    nums = set()
    texto = texto or ""
    for m in _RE_NUM_ID.finditer(texto):
        antes = texto[max(0, m.start() - 25):m.start()].lower()
        if any(k in antes for k in ("phone", "telephone", "fax", "tel.", "tel:", "teléfono", "telefono")):
            continue
        d = re.sub(r"\D", "", m.group())
        if 6 <= len(d) <= 15:
            nums.add(d.lstrip("0"))
    return nums


def _alias_coincidente(variantes: list, q: set, nombre_principal: str) -> str:
    """Nombre o alias del registro que contiene las palabras buscadas (si no es el principal)."""
    import matcher_nombres as mn
    for v in variantes:
        if q and q <= set(mn.tokens(v)):
            return "" if v == nombre_principal else v
    return ""


def _motivo_coincidencia(variantes: list, q: set, por_doc: bool, doc: str) -> dict:
    """match_on (documento | nombre | alias), valor_coincidente y score (0–1) de un registro.

    score = palabras en común / palabras del más largo entre la consulta y el nombre."""
    import matcher_nombres as mn
    if por_doc:
        return {"match_on": "documento", "valor_coincidente": doc, "score": 1.0, "fuerte": True}
    mejor = None
    for pos, v in enumerate(variantes):
        t = set(mn.tokens(v))
        comunes = len(q & t)
        if not t or not comunes:
            continue
        score = round(comunes / max(len(q), len(t)), 2)
        if mejor is None or score > mejor[0]:
            mejor = (score, pos, v, t)
    if mejor is None:
        return {"match_on": "nombre", "valor_coincidente": "", "score": 0.0, "fuerte": False}
    score, pos, v, t = mejor
    # Fuerte: todas las palabras de uno están en el otro, comparten al menos 2 (o todas, si
    # la consulta tiene una sola) y al registro le falta a lo sumo un nombre de la consulta.
    fuerte = ((q <= t or t <= q) and len(q & t) >= min(2, len(q)) and len(t - q) <= 1)
    return {"match_on": "nombre" if pos == 0 else "alias", "valor_coincidente": v,
            "score": score, "fuerte": fuerte}


def _explicar_coincidencia(nombre_consultado: str, valor: str, match_on: str, fuerte: bool) -> str:
    """Por qué un registro coincide con el nombre consultado, en una frase legible:
    qué nombre o alias, qué palabras comparte y cuáles tiene de más o de menos."""
    import matcher_nombres as mn
    q = mn.tokens(nombre_consultado)
    t = mn.tokens(valor)
    comunes = [x.upper() for x in t if x in q]
    sobran = [x.upper() for x in t if x not in q]
    faltan = [x.upper() for x in q if x not in t]
    campo = "alias" if match_on == "alias" else "nombre"
    texto = f"Por {campo} «{valor}»: comparte {', '.join(comunes) or 'ninguna palabra'}"
    if sobran:
        texto += f"; el registro además tiene {', '.join(sobran)}, que no se buscaron"
    if faltan:
        texto += f"; no tiene {', '.join(faltan)}"
    if fuerte:
        return texto + "."
    return (texto + ". Posible homónimo: no es la misma persona solo por compartir esas palabras; "
            "verifica documento y fecha de nacimiento antes de tomarlo como hallazgo.")


def _buscar_lista(clave: str, archivos: list, construir, nombre: str, documento: str = "",
                  max_res: int = 20) -> dict:
    import matcher_nombres as mn
    archivos = [f for f in archivos if f.exists()]
    if not archivos:
        return {"error": "La lista no está descargada en el servidor", "encontrados": 0, "registros": []}
    tiene_nombre = bool(mn.tokens_consulta(nombre))
    doc = re.sub(r"\D", "", str(documento or ""))
    if not tiene_nombre and len(doc) < 6:
        return {"error": "Nombre vacío o sin palabras significativas", "encontrados": 0, "registros": []}
    ind = _indice_lista(clave, archivos, construir)
    ids = set(ind["idx"].buscar(nombre)) if tiene_nombre else set()
    # Segunda pasada: el registro tiene MENOS nombres que el cliente (cliente "JUAN CARLOS
    # PEREZ GOMEZ" vs lista "PEREZ GOMEZ, Juan"): coincide si TODAS las palabras del
    # registro (mínimo 2) están en el nombre consultado.
    incompletos = set()
    q = set(mn.tokens_consulta(nombre)) if tiene_nombre else set()
    if len(q) >= 3:
        for i in ind["idx"].buscar_parcial(nombre):
            if i in ids:
                continue
            for v in ind["vars"][i]:
                t = set(mn.tokens(v))
                if len(t) >= 2 and t <= q:
                    incompletos.add(i)
                    break
    ids |= incompletos
    por_doc = set()
    if len(doc) >= 6:
        patron = re.compile(r"(?<!\d)" + r"[.,\s-]?".join(doc) + r"(?!\d)")
        por_doc = {i for i, d in enumerate(ind["docs"]) if d and patron.search(d)}
    # Con documento: un registro que coincide solo por nombre pero que en la lista tiene
    # OTRO número de identificación es un homónimo, no la persona consultada (misma regla
    # que PEP). Se informa aparte y no cuenta como coincidencia. Si el registro no trae
    # ningún número, no se puede descartar y queda como coincidencia por nombre.
    descartados = []
    if len(doc) >= 6:
        doc_n = doc.lstrip("0")
        for i in sorted(ids - por_doc):
            nums = _numeros_documento(ind["docs"][i])
            if nums and doc_n not in nums:
                descartados.append((i, sorted(nums)))
        ids -= {i for i, _ in descartados}
        incompletos -= {i for i, _ in descartados}
    # Motivo de cada coincidencia (BUG-01): campo, valor y puntaje. Fuerte = por documento
    # o nombre que cubre el registro (le falta a lo sumo un nombre). Débil = la consulta
    # está contenida en un nombre/alias más largo ("Daniel Lopez" en "MARTINEZ LOPEZ, Jose
    # Daniel"): se informa como posible homónimo y no sube el riesgo.
    motivos = {i: _motivo_coincidencia(ind["vars"][i], q, i in por_doc, doc)
               for i in por_doc | ids}
    fuertes = {i for i, m in motivos.items() if m["fuerte"]}
    orden = (sorted(por_doc) + sorted((ids - por_doc) & fuertes)
             + sorted(ids - por_doc - fuertes, key=lambda i: -motivos[i]["score"]))
    registros = []
    for i in orden[:max_res]:
        r = dict(ind["regs"][i])
        m = motivos[i]
        if i in por_doc:
            r["coincide_por"] = "Número de documento"
        else:
            # Siempre se explica el vínculo: sin esto el reporte solo muestra el nombre
            # principal del registro, que puede no parecerse al consultado (alias).
            r["coincide_por"] = _explicar_coincidencia(nombre, m["valor_coincidente"] or r.get("nombre", ""),
                                                       m["match_on"], m["fuerte"] and i not in incompletos)
        if m["match_on"] == "alias":
            r["alias_coincidente"] = m["valor_coincidente"]
        r["match_on"] = m["match_on"]
        r["valor_coincidente"] = m["valor_coincidente"]
        r["score"] = m["score"]
        registros.append(r)
    res = {"encontrados": len(orden), "registros": registros}
    if orden and not fuertes:
        res["solo_nombre"] = True
        res["detalle"] = (f"Sin coincidencia confirmada. {len(orden)} registro(s) comparten solo parte del "
                          f"nombre (posible homónimo). {registros[0]['coincide_por']}")
    if descartados:
        homonimos = []
        for i, nums in descartados[:10]:
            reg = ind["regs"][i]
            homonimos.append({"nombre": reg.get("nombre", ""),
                              "alias_coincidente": _alias_coincidente(ind["vars"][i], q, reg.get("nombre", "")),
                              "documentos_en_lista": nums[:5],
                              "fuente": reg.get("fuente", "")})
        res["homonimos_descartados"] = len(descartados)
        res["homonimos"] = homonimos
        if not orden:
            ejemplos = "; ".join(
                f"{h['alias_coincidente'] or h['nombre']}"
                + (f" (alias de {h['nombre']})" if h["alias_coincidente"] else "")
                + f", documento en la lista: {', '.join(h['documentos_en_lista'][:2])}"
                for h in homonimos[:3])
            res["detalle"] = (f"Sin coincidencias con el documento consultado. Se descartaron "
                              f"{len(descartados)} homónimo(s) que en la lista tienen otro documento: "
                              f"{ejemplos}.")
    return res


def _txt(v) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return ""
    v = str(v).strip()
    return "" if v in ("-0-", "nan", "NaN") else v


def _programas_ofac(valor: str) -> list:
    """OFAC guarda varios programas como "SDGT] [TCO" (sin los corchetes de los
    extremos): se devuelven como lista ["SDGT", "TCO"]."""
    return [p.strip() for p in re.split(r"\]\s*\[", valor.strip().strip("[]")) if p.strip()]


def _construir_ofac(archivos):
    regs, variantes, docs = [], [], []
    alias = {}
    for alt in ("ALT.CSV", "CONS_ALT.CSV"):
        f = OFAC_DIR / alt
        if f.exists():
            for row in pd.read_csv(f, header=None, dtype=str, encoding="latin-1",
                                   on_bad_lines="skip").itertuples(index=False):
                if len(row) > 3 and _txt(row[3]):
                    alias.setdefault((alt.startswith("CONS"), _txt(row[0])), []).append(_txt(row[3]))
    for f in archivos:
        es_cons = f.name.upper().startswith("CONS")
        df = pd.read_csv(f, header=None, dtype=str, encoding="latin-1", on_bad_lines="skip")
        for row in df.itertuples(index=False):
            nombre = _txt(row[1])
            if not nombre:
                continue
            ent = _txt(row[0])
            programas = _programas_ofac(_txt(row[3]) if len(row) > 3 else "")
            regs.append({"nombre": nombre, "tipo": _txt(row[2]) if len(row) > 2 else "",
                         "programa": ", ".join(programas),
                         "programas": programas,
                         # Completas: la UI recorta con "ver más" (BUG-15)
                         "observaciones": _txt(row[11]) if len(row) > 11 else "",
                         "fuente": "OFAC " + ("Consolidada" if es_cons else "SDN"),
                         "id_ofac": ent})
            variantes.append([nombre] + alias.get((es_cons, ent), []))
            docs.append(_txt(row[11]) if len(row) > 11 else "")
    return regs, variantes, docs


def buscar_ofac(nombre: str, documento: str = "") -> dict:
    try:
        return _buscar_lista("ofac", [OFAC_DIR / "SDN.CSV", OFAC_DIR / "CONS_PRIM.CSV"],
                             _construir_ofac, nombre, documento)
    except Exception as e:
        return {"error": f"No se pudo consultar OFAC: {e}", "encontrados": 0, "registros": []}


def _construir_onu(archivos):
    import xml.etree.ElementTree as ET
    regs, variantes, docs = [], [], []
    xml = ONU_DIR / "consolidated_onu.xml"
    if xml.exists():
        raiz = ET.parse(xml).getroot()
        for tipo, tag_alias, tag_doc in (("INDIVIDUAL", "INDIVIDUAL_ALIAS", "INDIVIDUAL_DOCUMENT"),
                                         ("ENTITY", "ENTITY_ALIAS", None)):
            for n in raiz.iter(tipo):
                nombre = " ".join(_txt(n.findtext(t)) for t in
                                  ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME")).strip()
                nombre = re.sub(r"\s+", " ", nombre)
                if not nombre:
                    continue
                alias = [_txt(a.findtext("ALIAS_NAME")) for a in n.findall(tag_alias)]
                alias += [_txt(n.findtext("NAME_ORIGINAL_SCRIPT"))]
                nums = [_txt(d.findtext("NUMBER")) for d in n.findall(tag_doc)] if tag_doc else []
                regs.append({"nombre": nombre, "tipo": "Persona" if tipo == "INDIVIDUAL" else "Entidad",
                             "referencia": _txt(n.findtext("REFERENCE_NUMBER")),
                             "lista": _txt(n.findtext("UN_LIST_TYPE")),
                             "fecha_inclusion": _txt(n.findtext("LISTED_ON")),
                             "fuente": "ONU – Lista Consolidada"})
                variantes.append([nombre] + [a for a in alias if a])
                docs.append(" ".join(nums) + " " + _txt(n.findtext("COMMENTS1")))
        return regs, variantes, docs
    df = pd.read_excel(ONU_DIR / "Lista_Restringida_ONU.xlsx", dtype=str)
    for row in df.to_dict("records"):
        nombre = " ".join(_txt(row.get(c)) for c in ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME")).strip()
        if nombre:
            regs.append({"nombre": re.sub(r"\s+", " ", nombre), "referencia": _txt(row.get("REFERENCE_NUMBER")),
                         "lista": _txt(row.get("UN_LIST_TYPE")), "fuente": "ONU – Lista Consolidada"})
            variantes.append([nombre])
            docs.append(_txt(row.get("COMMENTS1")))
    return regs, variantes, docs


def buscar_onu(nombre: str, documento: str = "") -> dict:
    try:
        return _buscar_lista("onu", [ONU_DIR / "consolidated_onu.xml", ONU_DIR / "Lista_Restringida_ONU.xlsx"],
                             _construir_onu, nombre, documento)
    except Exception as e:
        return {"error": f"No se pudo consultar la lista ONU: {e}", "encontrados": 0, "registros": []}


def _construir_bid(archivos):
    df = pd.read_csv(BID_DIR / "sanctioned_firms_individuals_dataset.csv", dtype=str,
                     encoding="utf-8-sig", on_bad_lines="skip")
    if "Title" not in df.columns:
        raise ValueError("el archivo del BID no tiene la columna 'Title'")
    regs, variantes = [], []
    for row in df.to_dict("records"):
        nombre = _txt(row.get("Title"))
        if not nombre:
            continue
        otros = [x.strip() for x in re.split(r"[;|]", _txt(row.get("Other Name"))) if x.strip()]
        regs.append({"nombre": nombre, "tipo": _txt(row.get("Entity")), "pais": _txt(row.get("Country")),
                     "nacionalidad": _txt(row.get("Nationality")), "desde": _txt(row.get("From")),
                     "hasta": _txt(row.get("To")), "practica": _txt(row.get("Prohibited Practice")),
                     "fuente": "BID – Empresas e individuos sancionados"})
        variantes.append([nombre] + otros)
    return regs, variantes, [""] * len(regs)


def buscar_bid(nombre: str) -> dict:
    try:
        return _buscar_lista("bid", [BID_DIR / "sanctioned_firms_individuals_dataset.csv"], _construir_bid, nombre)
    except Exception as e:
        return {"error": f"No se pudo consultar la lista del BID: {e}", "encontrados": 0, "registros": []}


def _construir_ue(archivos):
    f = sorted(archivos)[-1]
    df = pd.read_csv(f, sep=";", dtype=str, encoding="utf-8-sig", on_bad_lines="skip")
    if "Naal_wholename" not in df.columns:
        raise ValueError("el archivo de sanciones UE no tiene la columna 'Naal_wholename'")
    col_doc = next((c for c in df.columns if c.lower() == "iden_number"), None)
    cols = ["Entity_logical_id", "Subject_type", "Naal_programme", "Naal_wholename",
            "Naal_firstname", "Naal_middlename", "Naal_lastname"] + ([col_doc] if col_doc else [])
    por_ent: dict = {}
    for row in df[cols].itertuples(index=False, name=None):
        ent = row[0]
        e = por_ent.get(ent)
        if e is None:
            e = por_ent[ent] = {"nombres": [], "docs": set(), "tipo": _txt(row[1]), "programa": _txt(row[2])}
        for v in (_txt(row[3]), " ".join(x for x in (_txt(row[4]), _txt(row[5]), _txt(row[6])) if x)):
            if v and v not in e["nombres"]:
                e["nombres"].append(v)
        if col_doc and _txt(row[7]):
            e["docs"].add(_txt(row[7]))
    regs, variantes, docs = [], [], []
    for ent, e in por_ent.items():
        if not e["nombres"]:
            continue
        # Mostrar preferiblemente un nombre en alfabeto latino
        visible = max(e["nombres"], key=lambda n: sum(c.isascii() and c.isalpha() for c in n))
        regs.append({"nombre": visible, "tipo": e["tipo"], "programa": e["programa"],
                     "id_ue": _txt(ent), "fuente": "UE – Sanciones financieras (FSF)"})
        variantes.append(e["nombres"])
        docs.append(" ".join(e["docs"]))
    return regs, variantes, docs


def precargar_listas():
    """Construye los índices de las listas descargadas al arrancar (la primera
    consulta no paga el costo de leer y preparar los archivos)."""
    for fn in (lambda: buscar_ofac("PRECARGA"), lambda: buscar_onu("PRECARGA"),
               lambda: buscar_bid("PRECARGA"), lambda: buscar_fsf("PRECARGA"),
               lambda: buscar_dian("PRECARGA")):
        try:
            fn()
        except Exception as e:
            print(f"[precarga] {e}", flush=True)


def buscar_fsf(nombre: str) -> dict:
    try:
        archivos = sorted(list(FSF_DIR.glob("*.csv")) + list(FSF_DIR.glob("*.CSV")))[-1:]
        return _buscar_lista("fsf", archivos, _construir_ue, nombre)
    except Exception as e:
        return {"error": f"No se pudo consultar la lista de sanciones UE: {e}", "encontrados": 0, "registros": []}


def buscar_europol(nombre: str) -> dict:
    # El archivo de "Europol" es la misma lista de sanciones financieras de la UE
    # que FSF (mismo contenido): no se consulta dos veces ni se presenta como Europol.
    return {"omitida": True, "encontrados": 0, "registros": [],
            "motivo": "Es la misma lista de sanciones de la UE que «FSF – Sanciones Financieras UE»"}


def _construir_dian(archivos):
    df = pd.read_excel(sorted(archivos)[-1], dtype=str)
    col_nombre = next((c for c in df.columns if "NOMBRE" in c.upper() or "RAZON" in c.upper()), None)
    col_nit = next((c for c in df.columns if c.strip().upper() == "NIT"), None)
    if not col_nombre:
        raise ValueError("el archivo de la DIAN no tiene columna de nombre o razón social")
    regs, variantes, docs = [], [], []
    for row in df.to_dict("records"):
        nombre = _txt(row.get(col_nombre))
        if not nombre:
            continue
        regs.append({"nombre": nombre, "nit": _txt(row.get(col_nit)) if col_nit else "",
                     **{k: _txt(v) for k, v in row.items()
                        if k not in (col_nombre, col_nit, "_pagina") and _txt(v)},
                     "fuente": "DIAN – Proveedores ficticios"})
        variantes.append([nombre])
        docs.append(_txt(row.get(col_nit)) if col_nit else "")
    return regs, variantes, docs


def buscar_dian(nombre: str, documento: str = "") -> dict:
    try:
        archivos = sorted(DIAN_DIR.glob("*.xlsx"))[-1:]
        return _buscar_lista("dian", archivos, _construir_dian, nombre, documento)
    except Exception as e:
        return {"error": f"No se pudo consultar la lista de la DIAN: {e}", "encontrados": 0, "registros": []}



# ── Banco Mundial ──────────────────────────────────────────────────
def buscar_bm(nombre: str) -> dict:
    try:
        import buscar_bm as bm_mod
        firmas = bm_mod.cargar_todas_las_firmas()
        hits = bm_mod.buscar_en_firmas(firmas, nombre)
        registros = [bm_mod.formatear_registro(h) for h in hits[:20]]
        return {"encontrados": len(hits), "registros": registros}
    except Exception as e:
        return {"error": str(e), "encontrados": 0, "registros": []}


# ── PEP Colombia ───────────────────────────────────────────────────
def buscar_pep(nombre: str, numero_doc: str = "") -> dict:
    try:
        import buscar_pep as pep_mod
        doc = re.sub(r"\D", "", numero_doc or "")
        por_nombre = pep_mod.consultar_por_nombre(nombre)
        if not doc:
            return {"encontrados": len(por_nombre), "registros": por_nombre[:20], "solo_nombre": True}
        # Con documento: un PEP homónimo con OTRO documento no es la persona consultada
        _doc = lambda r: re.sub(r"\D", "", str(r.get("numero_documento", "")))
        confirmados = list(pep_mod.consultar_por_documento(doc))
        vistos = {_doc(r) for r in confirmados}
        confirmados += [r for r in por_nombre if _doc(r) == doc and doc not in vistos]
        sin_doc = [r for r in por_nombre if not _doc(r)]
        descartados = sum(1 for r in por_nombre if _doc(r) and _doc(r) != doc)
        if confirmados:
            return {"encontrados": len(confirmados), "registros": confirmados[:20],
                    "homonimos_descartados": descartados}
        if sin_doc:
            return {"encontrados": len(sin_doc), "registros": sin_doc[:20], "solo_nombre": True,
                    "homonimos_descartados": descartados}
        return {"encontrados": 0, "registros": [], "homonimos_descartados": descartados}
    except Exception as e:
        return {"error": f"No se pudo consultar SIGEP (PEP): {e}", "encontrados": 0, "registros": []}


# ── Interpol ───────────────────────────────────────────────────────
def _clasificar_interpol(registros: list, nombre: str = "") -> dict:
    """BUG-05. Las Noticias Amarillas (personas desaparecidas) no indican riesgo de la
    contraparte: van en "informativos" y no cuentan. De las Rojas/ONU, las "parcial"
    (el registro tiene otras palabras que no se buscaron) son posible homónimo: si no hay
    ninguna fuerte, la fuente queda como coincidencia solo por nombre (no sube el riesgo)."""
    for r in registros:
        if nombre and r.get("nombre"):
            r["coincide_por"] = _explicar_coincidencia(nombre, r["nombre"], "nombre",
                                                       r.get("coincidencia") != "parcial")
        if r.get("coincidencia") == "parcial":
            r["coincidencia"] = "parcial (posible homónimo)"
    amarillas = [r for r in registros if r.get("tipo_notificacion") == "YELLOW"]
    riesgo = [r for r in registros if r.get("tipo_notificacion") != "YELLOW"]
    fuertes = [r for r in riesgo if not r["coincidencia"].startswith("parcial")]
    parciales = [r for r in riesgo if r["coincidencia"].startswith("parcial")]
    res = {"homonimos_parciales": len(parciales)}
    if fuertes:
        res.update(encontrados=len(fuertes), registros=fuertes)
    else:
        res.update(encontrados=len(parciales), registros=parciales)
        if parciales:
            res["solo_nombre"] = True
    notas = []
    if parciales and not fuertes:
        notas.append(f"Sin coincidencia confirmada. {len(parciales)} notificación(es) con nombre solo "
                     f"parecido (posible homónimo).")
    if amarillas:
        res["informativos"] = amarillas
        notas.append(f"{len(amarillas)} Noticia(s) Amarilla(s) (persona desaparecida) con nombre "
                     "parecido: informativas, no suman al riesgo.")
    if notas:
        res["detalle"] = " ".join(notas)
    return res


def buscar_interpol(nombre: str) -> dict:
    # Si la consulta no se completa devuelve "error" (nunca "limpio" sin consultar)
    try:
        import buscar_interpol as ip_mod
        registros = ip_mod.buscar_por_nombre(nombre)
        return _clasificar_interpol(registros, nombre)
    except Exception as e:
        return {"error": f"No se pudo consultar Interpol: {e}", "encontrados": 0, "registros": []}


# ── CIA Líderes ────────────────────────────────────────────────────
def buscar_cia(nombre: str) -> dict:
    """Líderes mundiales (CIA) en los ~199 países publicados, por nombre completo."""
    try:
        import buscar_cia_leaders as cia_mod
        r = cia_mod.buscar_en_todos_los_paises(nombre)  # lanza si no se pudo y no hay coincidencias
        info = {"paises_buscados": r["paises_consultados"],
                "paises_con_resultado": r["paises_con_resultado"],
                "paises_fallidos": r["paises_no_consultados"]}
        regs = r["registros"]
        if regs:
            return {"encontrados": len(regs), "registros": regs[:20], **info,
                    "nota": f"{len(regs)} coincidencia(s) por nombre — posibles homónimos"}
        if r["paises_no_consultados"]:
            return {"error": f"No se pudo consultar CIA en {len(r['paises_no_consultados'])} país(es): "
                             f"{', '.join(r['paises_no_consultados'][:6])}", "encontrados": 0,
                    "registros": [], **info}
        return {"encontrados": 0, "registros": [], **info}
    except Exception as e:
        return {"error": f"No se pudo consultar CIA – Líderes Mundiales: {e}", "encontrados": 0, "registros": []}


# ── ICIJ ───────────────────────────────────────────────────────────
def buscar_icij(nombre: str) -> dict:
    try:
        import buscar_icij as icij_mod
        icij_mod.cargar_datos()
        officers = icij_mod.buscar_officers(nombre)
        todos = []
        for off in officers[:10]:
            todos.extend(icij_mod.construir_resultados(off))
        return {"encontrados": len(todos), "registros": todos[:20]}
    except Exception as e:
        return {"error": str(e), "encontrados": 0, "registros": []}


# ── Helpers Croma API ──────────────────────────────────────────────
def _error_croma(fuente: str, err: Exception) -> dict:
    """Respuesta fail-closed uniforme ante cualquier error de Croma API (nunca 'limpio')."""
    try:
        import croma_client as cc
        es_auth = isinstance(err, cc.CromaAuthError)
        es_cred = isinstance(err, cc.CromaCreditsError)
    except Exception:
        es_auth = es_cred = False
    if es_auth:
        msg = f"Autenticación rechazada por Croma API al consultar {fuente}. Verifica CROMA_API_KEY."
    elif es_cred:
        msg = f"Sin créditos disponibles en Croma API al consultar {fuente}."
    else:
        msg = f"No se pudo consultar {fuente} vía Croma API: {err}"
    return {
        "error": msg,
        "estado": "no_consultada",
        "encontrados": 0,
        "registros": [],
        "resumen": msg,
        "detalle": msg,
        "veredicto": "INDETERMINADO",
        "fuente_api": "croma",
        "origen_fuente": "Croma API",
    }


def _resultado_croma(
    estado: str,
    encontrados: int,
    registros: list,
    resumen: str,
    veredicto: str,
    **extra,
) -> dict:
    res = {
        "estado": estado,
        "encontrados": int(encontrados),
        "registros": registros,
        "resumen": resumen,
        "detalle": resumen,
        "veredicto": veredicto,
        "fuente_api": "croma",
        "origen_fuente": "Croma API",
    }
    res.update(extra)
    return res


def _extraer_lista(data: dict, *claves: str) -> list:
    for k in claves:
        v = data.get(k)
        if isinstance(v, list):
            return v
    return []


def _formatear_cop(valor) -> str:
    if valor is None:
        return "N/D"
    try:
        return f"${float(valor):,.0f}".replace(",", ".")
    except (TypeError, ValueError):
        return str(valor)


# ── Rama Judicial ──────────────────────────────────────────────────
def _buscar_rama_judicial_croma(tipo_doc: str, numero_doc: str) -> dict:
    try:
        import croma_client as cc
        tipo = (tipo_doc or "CC").strip().upper()
        data = cc.consultar_rama_judicial_por_documento(numero_doc, tipo)
        if not isinstance(data, dict):
            return _error_croma("la Rama Judicial", RuntimeError("Respuesta inválida"))
        casos = _extraer_lista(data, "cases", "processes", "procesos", "records")
        pag = data.get("pagination") if isinstance(data.get("pagination"), dict) else {}
        total = int(pag.get("total") or data.get("total") or len(casos))
        if total > 0 or casos:
            encontrados = max(total, len(casos))
            registros = []
            for c in casos[:20]:
                if not isinstance(c, dict):
                    continue
                radicado = str(c.get("registration_number") or c.get("radicado") or c.get("id") or "").strip()
                despacho = str(c.get("court") or c.get("despacho") or "").strip()
                depto = str(c.get("department") or c.get("departamento") or "").strip()
                inicio = str(c.get("start_date") or c.get("fecha_inicio") or "").strip()
                ultima = str(c.get("last_action_date") or c.get("ultima_actuacion") or "").strip()
                partes = str(c.get("parties_text") or c.get("sujetos") or "").strip()
                resumen_caso = " · ".join(
                    x for x in (
                        f"Radicado {radicado}" if radicado else "",
                        despacho,
                        depto,
                        f"Última actuación: {ultima}" if ultima else "",
                    ) if x
                )
                registros.append({
                    "radicado": radicado,
                    "despacho": despacho,
                    "departamento": depto,
                    "fecha_inicio": inicio,
                    "ultima_actuacion": ultima,
                    "sujetos": partes,
                    "privado": bool(c.get("is_private", False)),
                    "analisis": resumen_caso or "Proceso judicial registrado",
                })
            resumen = (
                f"Rama Judicial (documento {tipo} {numero_doc}): "
                f"{encontrados} proceso(s) judicial(es) asociado(s)."
            )
            return _resultado_croma(
                "coincidencia", encontrados, registros, resumen, "HALLAZGO", por_documento=True
            )
        resumen = (
            f"Rama Judicial (documento {tipo} {numero_doc}): "
            f"no registra procesos judiciales asociados."
        )
        return _resultado_croma(
            "limpio", 0, [{"analisis": resumen, "documento": numero_doc, "tipo_documento": tipo}],
            resumen, "LIMPIO", por_documento=True,
        )
    except Exception as e:
        return _error_croma("la Rama Judicial", e)


def buscar_rama_judicial(nombre: str = "", tipo_doc: str = "", numero_doc: str = "") -> dict:
    """Procesos judiciales: vía Croma por documento exacto si está activo, o API pública por nombre."""
    doc_limpio = str(numero_doc or "").strip()
    if _croma_disponible() and doc_limpio:
        return _buscar_rama_judicial_croma(tipo_doc or "CC", doc_limpio)
    try:
        import rama_judicial_bot as rj
        data = rj.buscar_procesos_api(nombre, "nat")  # lanza RamaJudicialError / DemasiadosResultados
        procesos = data.get("procesos") or []
        total = int((data.get("paginacion") or {}).get("cantidadRegistros") or len(procesos))
        return {"encontrados": total, "registros": procesos[:20]}
    except Exception as e:
        return {"error": f"No se pudo consultar la Rama Judicial: {e}", "encontrados": 0, "registros": [],
                "requiere_mas_datos": type(e).__name__ == "DemasiadosResultados"}


# ── NSOPW ──────────────────────────────────────────────────────────
def buscar_nsopw(nombre: str) -> dict:
    """Registro de ofensores sexuales de EE. UU. (NSOPW) leyendo los datos que usa el
    propio portal (sin IA). Se prueban los apellidos probables del nombre hispano."""
    try:
        import buscar_nsopw as nsopw_mod
        from matcher_nombres import detalle
        candidatos = nsopw_mod.candidatos_nombre_apellido(nombre)[:2]
        if not candidatos:
            return {"error": "No se pudo consultar NSOPW: nombre vacío", "encontrados": 0, "registros": []}
        registros, vistos, juris_err, busquedas = [], set(), set(), []
        for first, last in candidatos:
            r = nsopw_mod.consultar_nsopw(first, last)  # lanza si la consulta no se completa
            busquedas.append(f"Nombre={first} Apellido={last}")
            juris_err.update(r.get("jurisdicciones_con_error") or [])
            for x in r["registros"]:
                clave = x.get("url") or x.get("nombre")
                if clave in vistos:
                    continue
                vistos.add(clave)
                d = detalle(nombre, [x.get("nombre", "")] + str(x.get("alias", "")).split(" | "))
                x = {k: v for k, v in x.items() if not isinstance(v, (bytes, bytearray))}
                x.update(coincidencia=d["tipo"], puntaje=round(d["puntaje"], 2), busqueda=busquedas[-1])
                registros.append(x)
        # Cuentan los que comparten la mayoría del nombre; el resto queda como referencia
        fuertes = [x for x in registros if x["coincidencia"] in ("exacta", "contenida") or x["puntaje"] >= 0.6]
        fuertes.sort(key=lambda x: -x["puntaje"])
        res = {"encontrados": len(fuertes), "registros": fuertes[:20], "busquedas": busquedas,
               "otros_resultados": len(registros) - len(fuertes)}
        if juris_err:
            if not fuertes:
                return {"error": f"No se pudo consultar NSOPW: {len(juris_err)} registro(s) estatal(es) no "
                                 f"respondieron ({', '.join(sorted(map(str, juris_err))[:8])})",
                        "encontrados": 0, "registros": []}
            res["advertencia"] = f"{len(juris_err)} registro(s) estatal(es) no respondieron"
        return res
    except Exception as e:
        return {"error": f"No se pudo consultar NSOPW: {e}", "encontrados": 0, "registros": []}


# ── Bots con CAPTCHA ───────────────────────────────────────────────
# Los bots devuelven un análisis que empieza con "VEREDICTO: LIMPIO|HALLAZGO|
# INDETERMINADO" (src/veredicto.py). Solo VEREDICTO: LIMPIO cuenta como limpio;
# sin veredicto (captcha fallido, tiempo agotado, error) la fuente queda
# "no consultada". Antes se buscaban palabras sueltas en el texto libre del LLM
# y cualquier respuesta no reconocida se daba por limpia.

def _reg(analisis: str, screenshot_url: str = "") -> dict:
    r = {"analisis": analisis}
    if screenshot_url:
        r["screenshot_url"] = screenshot_url
    return r


def _resultado_bot(fuente: str, analisis: str, surl: str = "") -> dict:
    import veredicto as vd
    analisis = (analisis or "").strip()
    v = vd.leer(analisis)
    explicacion = re.sub(r"^\s*\**VEREDICTO\s*:?\s*\**\s*\w+\**\s*", "", analisis).strip()
    if v == vd.LIMPIO:
        return {"encontrados": 0, "registros": [_reg(explicacion, surl)], "detalle": explicacion}
    if v == vd.HALLAZGO:
        return {"encontrados": 1, "registros": [_reg(explicacion, surl)], "detalle": explicacion}
    motivo = explicacion or "la fuente no devolvió un resultado reconocible"
    if surl and motivo.startswith(vd.ERROR_IA):
        # El portal sí respondió: lo que falló fue la lectura automática (BUG-03)
        return {"error": f"{fuente} respondió, pero el resultado no se pudo interpretar "
                         f"automáticamente. Revisa la captura del certificado.",
                "revision_manual": True, "encontrados": 0,
                "registros": [_reg("Revisión manual: abre la captura del certificado.", surl)]}
    # Un solo mensaje: el motivo va en "error"; la tarjeta ya antepone "No se pudo consultar"
    return {"error": motivo[:300], "encontrados": 0,
            "registros": [_reg(motivo, surl)] if surl else []}


def _analisis_y_url(res):
    if isinstance(res, dict):
        return res.get("analisis", "") or "", res.get("screenshot_url", "") or ""
    return (res or ""), ""


def _buscar_contraloria_croma(tipo_doc: str, numero_doc: str) -> dict:
    try:
        import croma_client as cc
        tipo = (tipo_doc or "CC").strip().upper()
        data = cc.consultar_contraloria(numero_doc, tipo)
        if not isinstance(data, dict):
            return _error_croma("la Contraloría", RuntimeError("Respuesta inválida"))
        records = _extraer_lista(data, "records", "entries", "findings", "fallos")
        liable = data.get("is_fiscally_liable")
        if liable is None:
            liable = data.get("has_records")
        if liable is None:
            liable = data.get("has_fiscal_records")
        if liable is None:
            liable = data.get("reported")
        full_name = str(data.get("full_name") or data.get("name") or "").strip()

        if records or liable is True:
            encontrados = max(len(records), 1)
            registros = []
            for rec in records[:20]:
                if isinstance(rec, dict):
                    item = dict(rec)
                    item.setdefault(
                        "analisis",
                        str(rec.get("summary") or rec.get("description") or rec.get("entity") or "Registro fiscal vigente"),
                    )
                    registros.append(item)
                else:
                    registros.append({"analisis": str(rec)})
            if not registros:
                registros = [{"analisis": f"Reportado con responsabilidad fiscal vigente ({tipo} {numero_doc})."}]
            resumen = (
                f"Contraloría (SIBOR): registra {encontrados} fallo(s) con responsabilidad fiscal vigente "
                f"({full_name or numero_doc})."
            )
            return _resultado_croma("coincidencia", encontrados, registros, resumen, "HALLAZGO")

        if liable is False or (data.get("found") is True and not records):
            resumen = (
                f"Contraloría (SIBOR): no aparece reportado como responsable fiscal "
                f"({full_name or f'{tipo} {numero_doc}'})."
            )
            return _resultado_croma(
                "limpio", 0, [{"analisis": resumen, "documento": numero_doc, "tipo_documento": tipo}],
                resumen, "LIMPIO",
            )

        return _error_croma("la Contraloría", RuntimeError("Respuesta no concluyente de Croma"))
    except Exception as e:
        return _error_croma("la Contraloría", e)


def buscar_contraloria(tipo_doc: str, numero_doc: str) -> dict:
    if _croma_disponible():
        return _buscar_contraloria_croma(tipo_doc, numero_doc)
    try:
        import contraloria_bot as cb
        return _resultado_bot("la Contraloría", *_analisis_y_url(
            cb.generar_antecedentes_contraloria(tipo_doc, numero_doc)))
    except Exception as e:
        return {"error": f"No se pudo consultar la Contraloría: {e}", "encontrados": 0, "registros": []}


def _buscar_policia_croma(tipo_doc: str, numero_doc: str) -> dict:
    try:
        import croma_client as cc
        tipo = (tipo_doc or "CC").strip().upper()
        data = cc.consultar_policia(numero_doc, tipo)
        if not isinstance(data, dict):
            return _error_croma("la Policía Nacional", RuntimeError("Respuesta inválida"))
        records = _extraer_lista(data, "records", "entries", "warrants")
        has_rec = data.get("has_criminal_record")
        if has_rec is None:
            has_rec = data.get("has_records")
        if has_rec is None:
            has_rec = data.get("has_warrants")
        status_txt = str(data.get("status") or data.get("message") or "").strip()
        status_up = status_txt.upper()
        full_name = str(data.get("full_name") or data.get("name") or "").strip()

        es_limpio_txt = ("NO TIENE" in status_up or "NO REGISTRA" in status_up or "SIN ANTECEDENTES" in status_up)
        es_hallazgo_txt = (
            not es_limpio_txt
            and any(k in status_up for k in ("TIENE ASUNTOS", "REGISTRA ANTECEDENTES", "REQUERIDO", "PENDIENTE"))
        )

        if records or has_rec is True or es_hallazgo_txt:
            encontrados = max(len(records), 1)
            registros = []
            for rec in records[:20]:
                if isinstance(rec, dict):
                    item = dict(rec)
                    item.setdefault("analisis", str(rec.get("description") or rec.get("status") or "Asunto judicial pendiente"))
                    registros.append(item)
                else:
                    registros.append({"analisis": str(rec)})
            if not registros:
                registros = [{"analisis": status_txt or f"Registra antecedentes judiciales ({tipo} {numero_doc})."}]
            resumen = (
                f"Policía Nacional: registra asuntos pendientes con autoridades judiciales "
                f"({status_txt or full_name or numero_doc})."
            )
            return _resultado_croma("coincidencia", encontrados, registros, resumen, "HALLAZGO")

        if has_rec is False or es_limpio_txt:
            resumen = (
                f"Policía Nacional: no tiene asuntos pendientes con las autoridades judiciales "
                f"({full_name or f'{tipo} {numero_doc}'})."
            )
            return _resultado_croma(
                "limpio", 0, [{"analisis": resumen, "documento": numero_doc, "tipo_documento": tipo, "estado_policia": status_txt}],
                resumen, "LIMPIO",
            )

        return _error_croma("la Policía Nacional", RuntimeError("Respuesta no concluyente de Croma"))
    except Exception as e:
        return _error_croma("la Policía Nacional", e)


def buscar_policia(tipo_doc: str, numero_doc: str) -> dict:
    if _croma_disponible():
        return _buscar_policia_croma(tipo_doc, numero_doc)
    try:
        import policia_bot as pb
        return _resultado_bot("la Policía Nacional", *_analisis_y_url(
            pb.consultar_policia(tipo_doc, numero_doc)))
    except Exception as e:
        return {"error": f"No se pudo consultar la Policía Nacional: {e}", "encontrados": 0, "registros": []}


def buscar_inhabilidades(tipo_doc: str, numero_doc: str, fecha_exp: str) -> dict:
    try:
        import inhabilidades_policia_bot as ipb
        # El portal usa CX para cédula de extranjería
        tipo_doc = {"CE": "CX"}.get(tipo_doc.upper(), tipo_doc.upper())
        retorno = ipb.consultar_inhabilidades(tipo_doc, numero_doc, fecha_exp)
        partes = list(retorno) if isinstance(retorno, tuple) else [retorno]
        screenshot, surl, texto = (partes + ["", ""])[:3]
        if isinstance(screenshot, bytes):
            # BUG-03: primero la frase oficial del certificado; la IA solo como respaldo
            analisis = (ipb.veredicto_por_texto(texto, numero_doc)
                        or ipb.interpretar_resultado_gemini(screenshot, numero_doc))
            return _resultado_bot("Inhabilidades (Ley 1918 de 2018)", analisis, surl)
        motivo = screenshot if isinstance(screenshot, str) and screenshot else "el portal no devolvió resultado"
        return {"error": f"No se pudo consultar Inhabilidades: {motivo[:300]}", "encontrados": 0, "registros": []}
    except Exception as e:
        return {"error": f"No se pudo consultar Inhabilidades: {e}", "encontrados": 0, "registros": []}


def _buscar_registraduria_croma(numero_doc: str) -> dict:
    try:
        import croma_client as cc
        data = cc.consultar_registraduria(numero_doc)
        if not isinstance(data, dict):
            return _error_croma("la Registraduría", RuntimeError("Respuesta inválida"))
        status_raw = str(
            data.get("status") or data.get("vital_status") or data.get("estado") or ""
        ).strip()
        status_up = status_raw.upper()
        alive = data.get("alive") if "alive" in data else data.get("is_alive")
        deceased = data.get("deceased") if "deceased" in data else data.get("is_deceased")
        found = data.get("found")
        full_name = str(data.get("full_name") or data.get("name") or "").strip()
        fecha_exp = str(data.get("expedition_date") or data.get("issue_date") or "").strip()
        lugar_exp = str(data.get("expedition_place") or data.get("issue_place") or "").strip()

        base_reg = {
            "documento": numero_doc,
            "estado_vital": status_raw or ("ALIVE" if alive is True else ("DECEASED" if deceased is True else "")),
        }
        if full_name:
            base_reg["nombre"] = full_name
        if fecha_exp:
            base_reg["fecha_expedicion"] = fecha_exp
        if lugar_exp:
            base_reg["lugar_expedicion"] = lugar_exp

        if (
            status_up in {"DECEASED", "FALLECIDO", "CANCELADA", "CANCELADA POR MUERTE", "CANCELLED", "DEAD"}
            or "MUERTE" in status_up
            or "FALLEC" in status_up
            or deceased is True
            or alive is False
        ):
            resumen = (
                f"ALERTA Registraduría: cédula {numero_doc} cancelada por fallecimiento "
                f"({status_raw or 'DECEASED'})."
            )
            return _resultado_croma(
                "coincidencia", 1, [{**base_reg, "analisis": resumen}], resumen, "HALLAZGO",
                estado_vital="DECEASED",
            )

        if (
            status_up in {"ALIVE", "VIGENTE", "VIVO", "ACTIVE", "ACTIVA"}
            or "VIGENTE" in status_up
            or alive is True
        ):
            extra_info = f" ({full_name})" if full_name else ""
            resumen = f"Registraduría: cédula {numero_doc} vigente (ALIVE){extra_info}."
            return _resultado_croma(
                "limpio", 0, [{**base_reg, "analisis": resumen}], resumen, "LIMPIO",
                estado_vital="ALIVE",
            )

        if found is False or status_up in {"NOT_FOUND", "NO_ENCONTRADA", "INEXISTENTE"}:
            resumen = f"ALERTA Registraduría: la cédula {numero_doc} no figura registrada ({status_raw or 'NO_ENCONTRADA'})."
            return _resultado_croma(
                "coincidencia", 1, [{**base_reg, "analisis": resumen}], resumen, "HALLAZGO",
                estado_vital="NO_ENCONTRADA",
            )

        return _error_croma("la Registraduría", RuntimeError(f"Estado vital no reconocido: {status_raw or 'vacío'}"))
    except Exception as e:
        return _error_croma("la Registraduría", e)


def buscar_registraduria(numero_doc: str, fecha_exp: str = "") -> dict:
    if _croma_disponible():
        return _buscar_registraduria_croma(numero_doc)
    try:
        import registraduria_bot as rb
        return _resultado_bot("la Registraduría", *_analisis_y_url(
            rb.consultar_registraduria(numero_doc, fecha_exp)))
    except Exception as e:
        return {"error": f"No se pudo consultar la Registraduría: {e}", "encontrados": 0, "registros": []}


def _buscar_procuraduria_croma(tipo_doc, numero_doc: str, nombre: str = "") -> dict:
    try:
        import croma_client as cc
        if isinstance(tipo_doc, int):
            tipo = _PROC_TIPO_INV.get(tipo_doc, "CC")
        else:
            tipo = str(tipo_doc or "CC").strip().upper()
            if tipo.isdigit():
                tipo = _PROC_TIPO_INV.get(int(tipo), "CC")
        data = cc.consultar_procuraduria(numero_doc, tipo)
        if not isinstance(data, dict):
            return _error_croma("la Procuraduría", RuntimeError("Respuesta inválida"))
        entries = _extraer_lista(data, "entries", "records", "sanctions", "sanciones", "inhabilidades")
        has_rec = data.get("has_records")
        if has_rec is None:
            has_rec = data.get("has_sanctions")
        if has_rec is None:
            has_rec = data.get("tiene_antecedentes")
        full_name = str(data.get("full_name") or data.get("name") or nombre or "").strip()

        if entries or has_rec is True:
            encontrados = max(len(entries), 1)
            registros = []
            for ent in entries[:20]:
                if isinstance(ent, dict):
                    item = dict(ent)
                    item.setdefault(
                        "analisis",
                        str(
                            ent.get("description")
                            or ent.get("sanction")
                            or ent.get("type")
                            or ent.get("summary")
                            or "Antecedente disciplinario/inhabilidad registrado"
                        ),
                    )
                    registros.append(item)
                else:
                    registros.append({"analisis": str(ent)})
            if not registros:
                registros = [{"analisis": f"Registra antecedentes en Procuraduría ({tipo} {numero_doc})."}]
            resumen = (
                f"Procuraduría (SIRI): registra {encontrados} antecedente(s) disciplinario(s) o "
                f"inhabilidad(es) para {tipo} {numero_doc}"
                + (f" ({full_name})" if full_name else "")
                + "."
            )
            return _resultado_croma("coincidencia", encontrados, registros, resumen, "HALLAZGO")

        if has_rec is False or (data.get("found") is True and not entries):
            resumen = (
                f"Procuraduría (SIRI): no registra sanciones ni inhabilidades vigentes "
                f"para {tipo} {numero_doc}"
                + (f" ({full_name})" if full_name else "")
                + "."
            )
            return _resultado_croma(
                "limpio", 0,
                [{"analisis": resumen, "documento": numero_doc, "tipo_documento": tipo, "nombre": full_name}],
                resumen, "LIMPIO",
            )

        return _error_croma("la Procuraduría", RuntimeError("Respuesta no concluyente de Croma"))
    except Exception as e:
        return _error_croma("la Procuraduría", e)


def buscar_procuraduria(tipo_doc, numero_doc: str, nombre: str = "") -> dict:
    if _croma_disponible():
        return _buscar_procuraduria_croma(tipo_doc, numero_doc, nombre)
    try:
        import procuraduria_bot as proc
        return _resultado_bot("la Procuraduría", *_analisis_y_url(
            proc.generar_antecedentes(tipo_doc, numero_doc, nombre)))
    except Exception as e:
        return {"error": f"No se pudo consultar la Procuraduría: {e}", "encontrados": 0, "registros": []}


def _buscar_bdme_croma(tipo_doc: str, numero_doc: str) -> dict:
    try:
        import croma_client as cc
        tipo = (tipo_doc or "CC").strip().upper()
        data = cc.consultar_bdme(numero_doc, tipo)
        if not isinstance(data, dict):
            return _error_croma("el BDME", RuntimeError("Respuesta inválida"))
        records = _extraer_lista(data, "debtor_records", "records", "obligations", "entries")
        deudor_moroso = data.get("deudor_moroso") if isinstance(data.get("deudor_moroso"), dict) else {}
        incumplimiento = (
            data.get("incumplimiento_acuerdos")
            if isinstance(data.get("incumplimiento_acuerdos"), dict)
            else {}
        )
        is_debtor = data.get("reported")
        if is_debtor is None:
            is_debtor = data.get("is_debtor")
        if is_debtor is None:
            is_debtor = data.get("is_delinquent")
        if is_debtor is None:
            is_debtor = data.get("has_records")
        if is_debtor is None and (
            deudor_moroso.get("reported") is not None
            or incumplimiento.get("reported") is not None
        ):
            is_debtor = bool(deudor_moroso.get("reported")) or bool(incumplimiento.get("reported"))
        periodo = str(data.get("bulletin_period") or data.get("period") or "").strip()
        msg_moroso = str(deudor_moroso.get("message") or "").strip()
        msg_acuerdos = str(incumplimiento.get("message") or "").strip()

        if records or is_debtor is True:
            encontrados = max(len(records), 1)
            registros = []
            for rec in records[:20]:
                if isinstance(rec, dict):
                    item = dict(rec)
                    entidad = str(rec.get("creditor_entity") or rec.get("entity") or rec.get("entidad") or "").strip()
                    estado_d = str(rec.get("status") or rec.get("obligation_type") or "").strip()
                    item.setdefault(
                        "analisis",
                        " · ".join(x for x in (entidad, estado_d) if x) or "Deuda morosa reportada al Estado",
                    )
                    registros.append(item)
                else:
                    registros.append({"analisis": str(rec)})
            if not registros:
                detalles_dm = [m for m in (msg_moroso, msg_acuerdos) if m]
                registros = [{"analisis": " · ".join(detalles_dm) or f"Reportado en el BDME ({tipo} {numero_doc})."}]
            resumen = (
                f"BDME (Contaduría): reportado como deudor moroso del Estado "
                f"({encontrados} obligación(es))"
                + (f" · Corte {periodo}" if periodo else "")
                + "."
            )
            return _resultado_croma("coincidencia", encontrados, registros, resumen, "HALLAZGO")

        if is_debtor is False or (data.get("found") is True and not records):
            detalle_limpio = " · ".join(m for m in (msg_moroso, msg_acuerdos) if m)
            resumen = (
                f"BDME (Contaduría): no aparece reportado en el Boletín de Deudores Morosos del Estado "
                f"({tipo} {numero_doc})"
                + (f" · Corte {periodo}" if periodo else "")
                + "."
            )
            return _resultado_croma(
                "limpio",
                0,
                [{"analisis": detalle_limpio or resumen, "documento": numero_doc, "tipo_documento": tipo}],
                resumen,
                "LIMPIO",
            )

        return _error_croma("el BDME", RuntimeError("Respuesta no concluyente de Croma"))
    except Exception as e:
        return _error_croma("el BDME", e)


def buscar_bdme(tipo_doc: str, numero_doc: str, proxy_url: str = "") -> dict:
    if _croma_disponible():
        return _buscar_bdme_croma(tipo_doc, numero_doc)
    # Mapeo de tipo_documento estándar → ID GWT del portal BDME
    _BDME_TIPO = {
        "CC": "28979", "NIT": "28980", "TI": "28981",
        "CE": "28982", "PA": "28983", "PPT": "263418",
    }
    tipo_val = _BDME_TIPO.get(tipo_doc.upper(), "28979")
    try:
        import buscar_bdme as bdme_mod
        # Pass proxy found by main process — skip expensive in-subprocess discovery
        screenshot = bdme_mod.consultar_bdme(tipo_val, numero_doc, "2", proxy_url=proxy_url)
        if not isinstance(screenshot, bytes):
            return {"error": "Portal BDME no disponible (puede requerir IP colombiana o estar en mantenimiento).", "encontrados": 0,
                    "registros": [{"analisis": "⚠️ El portal BDME (eris.contaduria.gov.co) no respondió. Puede estar en mantenimiento o requerir conexión desde Colombia."}]}
        analisis = bdme_mod.analizar_bdme_gemini(screenshot, numero_doc)
        # Guardar screenshot
        surl = ""
        try:
            screenshots_dir = Path(__file__).parent / "static" / "screenshots"
            screenshots_dir.mkdir(parents=True, exist_ok=True)
            fname = f"bdme_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:12]}.png"  # sin documento (BUG-22)
            (screenshots_dir / fname).write_bytes(screenshot)
            surl = f"/static/screenshots/{fname}"
        except Exception as e:
            print(f"Error guardando screenshot BDME: {e}")
        return _resultado_bot("el BDME", analisis, surl)
    except Exception as e:
        return {"error": f"No se pudo consultar el BDME: {e}", "encontrados": 0, "registros": []}


# ── Nuevas fuentes enriquecidas vía Croma API ──────────────────────

def buscar_pep_funcion_publica(numero_doc: str, nombre: str = "") -> dict:
    """Consulta PEP oficial (Función Pública, Decreto 830/2021) vía Croma."""
    if not _croma_disponible():
        return {"omitida": True, "motivo": "Requiere Croma API configurada (CROMA_API_KEY)",
                "encontrados": 0, "registros": []}
    try:
        import croma_client as cc
        data = cc.consultar_pep(numero_doc)
        if not isinstance(data, dict):
            return _error_croma("PEP Función Pública", RuntimeError("Respuesta inválida"))
        exposed_now = bool(data.get("exposed_now"))
        related_now = bool(data.get("related_to_exposed_now"))
        exposed_until = str(data.get("exposed_until") or "").strip()
        pep_name = str(data.get("name") or data.get("full_name") or nombre or "").strip()
        positions = _extraer_lista(data, "positions", "cargos")
        related_to = _extraer_lista(data, "related_to", "relatives", "vinculos")
        declarations = _extraer_lista(data, "declarations")

        if exposed_now or related_now:
            registros = []
            etiquetas = []
            if exposed_now:
                etiquetas.append("PEP activo (Decreto 830/2021)")
                for pos in positions[:10]:
                    if isinstance(pos, dict):
                        cargo = str(pos.get("position") or pos.get("cargo") or "").strip()
                        entidad = str(pos.get("entity") or pos.get("entidad") or "").strip()
                        desde = str(pos.get("start_date") or "").strip()
                        hasta = str(pos.get("end_date") or "").strip()
                        registros.append({
                            "tipo": "PEP activo",
                            "nombre": pep_name,
                            "cargo": cargo,
                            "entidad": entidad,
                            "desde": desde,
                            "hasta": hasta or exposed_until,
                            "analisis": " · ".join(x for x in ("PEP activo", cargo, entidad) if x),
                        })
                if not registros:
                    registros.append({
                        "tipo": "PEP activo",
                        "nombre": pep_name,
                        "expuesto_hasta": exposed_until,
                        "analisis": f"PEP activo según Función Pública (Decreto 830/2021)"
                                    + (f" hasta {exposed_until}" if exposed_until else ""),
                    })
            if related_now:
                etiquetas.append("Familiar/cónyuge de PEP activo (Decreto 830/2021)")
                added_rel = False
                for rel in related_to[:10]:
                    if isinstance(rel, dict):
                        rnom = str(rel.get("name") or rel.get("pep_name") or "").strip()
                        vinculo = str(rel.get("relationship") or rel.get("relation") or rel.get("kinship") or "Familiar/cónyuge").strip()
                        rent = str(rel.get("entity") or rel.get("position") or "").strip()
                        registros.append({
                            "tipo": "Familiar/Cónyuge PEP",
                            "vinculo": vinculo,
                            "pep_relacionado": rnom,
                            "entidad": rent,
                            "analisis": " · ".join(x for x in (f"Vinculado a PEP ({vinculo})", rnom, rent) if x),
                        })
                        added_rel = True
                if not added_rel:
                    registros.append({
                        "tipo": "Familiar/Cónyuge PEP",
                        "nombre": pep_name,
                        "analisis": "Reportado como cónyuge o familiar de una Persona Expuesta Políticamente activa (Decreto 830/2021).",
                    })
            resumen = (
                f"PEP Función Pública: {' y '.join(etiquetas)} — {pep_name or numero_doc}"
                + (f" (exposición hasta {exposed_until})" if exposed_until else "")
                + "."
            )
            return _resultado_croma(
                "coincidencia", max(len(registros), 1), registros, resumen, "HALLAZGO",
                exposed_now=exposed_now, related_to_exposed_now=related_now,
                exposed_until=exposed_until, nombre_pep=pep_name,
                declaraciones=len(declarations),
            )

        if data.get("found") is True and positions:
            resumen = (
                f"PEP Función Pública: {pep_name or numero_doc} registra historial previo sin exposición "
                f"vigente (exposed_now=False, Decreto 830/2021)."
            )
        else:
            resumen = (
                f"PEP Función Pública (Decreto 830/2021): documento {numero_doc} no figura "
                f"como PEP activo ni familiar de PEP."
            )
        return _resultado_croma(
            "limpio", 0, [{"analisis": resumen, "documento": numero_doc, "nombre": pep_name}],
            resumen, "LIMPIO",
            exposed_now=False, related_to_exposed_now=False,
            exposed_until=exposed_until, nombre_pep=pep_name,
        )
    except Exception as e:
        return _error_croma("PEP Función Pública", e)


def buscar_rues_croma(nit: str) -> dict:
    """Valida registro mercantil en RUES vía Croma: estado, renovación, extinción de dominio,
    financieros y representantes legales."""
    if not _croma_disponible():
        return {"omitida": True, "motivo": "Requiere Croma API configurada (CROMA_API_KEY)",
                "encontrados": 0, "registros": []}
    try:
        import croma_client as cc
        data = cc.consultar_rues_por_nit(nit)
        norm = cc.normalizar_rues_empresa(data)

        if not norm["encontrado"]:
            resumen = f"RUES (Croma): no se encontró matrícula mercantil para el NIT {nit}."
            return _resultado_croma(
                "coincidencia", 1, [{"analisis": resumen, "nit": nit}], resumen, "HALLAZGO",
                rues=norm,
            )

        estado_mat = (norm["estado_matricula"] or "").strip()
        estado_up = estado_mat.upper()
        ext_dom = norm["extincion_dominio"]
        alertas = []
        alerta_critica = False

        if ext_dom is True:
            alerta_critica = True
            alertas.append({
                "tipo": "EXTINCIÓN DE DOMINIO",
                "severidad": "CRÍTICA",
                "analisis": "ALERTA CRÍTICA: La sociedad registra medida de EXTINCIÓN DE DOMINIO en RUES.",
            })

        if any(k in estado_up for k in ("CANCELAD", "LIQUIDAD", "INACTIV")):
            alertas.append({
                "tipo": "ESTADO MATRÍCULA",
                "severidad": "ALTA",
                "analisis": f"ALERTA: Matrícula mercantil en estado {estado_mat}.",
            })

        nit_txt = f"{norm['nit']}-{norm['dv']}" if norm["dv"] else norm["nit"]
        partes_info = [
            norm["razon_social"] or f"NIT {nit_txt}",
            f"Estado: {estado_mat or 'N/D'}",
            f"Último año renovado: {norm['ultimo_ano_renovado'] or 'N/D'}",
        ]
        if norm["camara_comercio"]:
            partes_info.append(f"Cámara: {norm['camara_comercio']}")
        if norm["ciiu_principal"]:
            partes_info.append(f"CIIU: {norm['ciiu_principal']}")
        if ext_dom is not None:
            partes_info.append(f"Extinción de dominio: {'SÍ (ALERTA CRÍTICA)' if ext_dom else 'No'}")

        fin = norm["financieros"]
        if isinstance(fin, dict):
            fin_partes = []
            if fin.get("ano"):
                fin_partes.append(f"Año {fin['ano']}")
            if fin.get("activos") is not None:
                fin_partes.append(f"Activos {_formatear_cop(fin['activos'])}")
            if fin.get("patrimonio") is not None:
                fin_partes.append(f"Patrimonio {_formatear_cop(fin['patrimonio'])}")
            if fin.get("ingresos") is not None:
                fin_partes.append(f"Ingresos {_formatear_cop(fin['ingresos'])}")
            if fin_partes:
                partes_info.append("Financieros: " + ", ".join(fin_partes))

        reps = norm["representantes_legales"]
        if reps:
            nombres_reps = ", ".join(r["nombre"] for r in reps[:4] if r.get("nombre"))
            partes_info.append(f"Representantes legales ({len(reps)}): {nombres_reps}")

        resumen_base = "RUES (Croma): " + " · ".join(partes_info) + "."
        if alerta_critica:
            resumen = "⚠️ ALERTA CRÍTICA EXTINCIÓN DE DOMINIO — " + resumen_base
        elif alertas:
            resumen = f"⚠️ ALERTA MERCANTIL ({estado_mat}) — " + resumen_base
        else:
            resumen = resumen_base

        registros = list(alertas)
        registros.append({
            "analisis": resumen_base,
            "razon_social": norm["razon_social"],
            "nit": nit_txt,
            "camara_comercio": norm["camara_comercio"],
            "matricula": norm["matricula"],
            "estado_matricula": estado_mat,
            "ultimo_ano_renovado": norm["ultimo_ano_renovado"],
            "ciiu_principal": norm["ciiu_principal"],
            "extincion_dominio": ext_dom,
            "financieros": fin,
            "representantes_legales": reps,
        })

        if alertas:
            return _resultado_croma(
                "coincidencia", len(alertas), registros, resumen, "HALLAZGO",
                alerta_critica=alerta_critica, rues=norm,
            )
        return _resultado_croma(
            "limpio", 0, registros, resumen, "LIMPIO",
            alerta_critica=False, rues=norm,
        )
    except Exception as e:
        return _error_croma("RUES (Croma)", e)


def buscar_supersociedades_croma(nit: str) -> dict:
    """Consulta accionistas/beneficiarios reales, filiales y revisores fiscales en Supersociedades vía Croma."""
    if not _croma_disponible():
        return {"omitida": True, "motivo": "Requiere Croma API configurada (CROMA_API_KEY)",
                "encontrados": 0, "registros": []}
    if not _supersociedades_habilitada():
        return {"omitida": True, "motivo": "Supersociedades deshabilitada por CROMA_ENABLE_SUPERSOCIEDADES=0",
                "encontrados": 0, "registros": []}
    try:
        import croma_client as cc
        data = cc.consultar_supersociedades_accionistas(nit)
        if not isinstance(data, dict):
            return _error_croma("Supersociedades", RuntimeError("Respuesta inválida"))

        if data.get("found") is False:
            resumen = f"Supersociedades (Croma): NIT {nit} no registra reporte de composición accionaria publicado."
            return _resultado_croma(
                "limpio", 0, [{"analisis": resumen, "nit": nit}], resumen, "LIMPIO",
                accionistas=[], filiales=[], revisores_fiscales=[],
            )

        filing = data.get("filing") if isinstance(data.get("filing"), dict) else {}
        ano = filing.get("year") or data.get("year") or ""
        shareholders = _extraer_lista(data, "shareholders", "accionistas", "partners")
        subsidiaries = _extraer_lista(data, "subsidiaries", "subordinates", "filiales", "associates")
        auditors = _extraer_lista(data, "statutory_auditors", "auditors", "revisores_fiscales")

        registros = []
        for sh in shareholders[:20]:
            if not isinstance(sh, dict):
                continue
            snom = str(sh.get("name") or sh.get("nombre") or "").strip()
            sdoc_tipo = str(sh.get("document_type") or sh.get("tipo_documento") or "").strip()
            sdoc_num = str(sh.get("document_number") or sh.get("numero_documento") or "").strip()
            pct = sh.get("ownership_percentage") if sh.get("ownership_percentage") is not None else sh.get("percentage")
            pct_txt = f"{pct}%" if pct is not None else ""
            registros.append({
                "tipo": "Accionista",
                "nombre": snom,
                "documento": f"{sdoc_tipo} {sdoc_num}".strip(),
                "participacion": pct_txt,
                "analisis": " · ".join(x for x in ("Accionista", snom, pct_txt) if x),
            })
        for sub in subsidiaries[:10]:
            if isinstance(sub, dict):
                sub_nom = str(sub.get("name") or sub.get("nombre") or "").strip()
                sub_pct = sub.get("ownership_percentage") if sub.get("ownership_percentage") is not None else sub.get("percentage")
                registros.append({
                    "tipo": "Filial / Subordinada",
                    "nombre": sub_nom,
                    "participacion": f"{sub_pct}%" if sub_pct is not None else "",
                    "analisis": f"Filial: {sub_nom}" + (f" ({sub_pct}%)" if sub_pct is not None else ""),
                })
        for aud in auditors[:10]:
            if isinstance(aud, dict):
                anom = str(aud.get("name") or aud.get("firm") or aud.get("nombre") or "").strip()
                arol = str(aud.get("role") or "Revisor Fiscal").strip()
                registros.append({
                    "tipo": arol,
                    "nombre": anom,
                    "analisis": f"{arol}: {anom}",
                })

        principales = ", ".join(
            f"{r['nombre']} ({r['participacion']})" if r.get("participacion") else r["nombre"]
            for r in registros if r.get("tipo") == "Accionista" and r.get("nombre")
        )[:180]
        ano_txt = f" (año {ano})" if ano else ""
        resumen = (
            f"Supersociedades{ano_txt}: {len(shareholders)} accionista(s), "
            f"{len(subsidiaries)} filial(es), {len(auditors)} revisor(es) fiscal(es)"
            + (f". Principales: {principales}" if principales else "")
            + "."
        )
        if not registros:
            registros = [{"analisis": resumen, "nit": nit}]

        return _resultado_croma(
            "limpio", 0, registros, resumen, "LIMPIO",
            accionistas=shareholders, filiales=subsidiaries,
            revisores_fiscales=auditors, reporte_financiero=filing,
        )
    except Exception as e:
        return _error_croma("Supersociedades", e)


# ── Despacho central ───────────────────────────────────────────────
_DESPACHADORES = {
    "ofac":          lambda d: buscar_ofac(d.get("nombre", ""), d.get("numero_documento", "") or d.get("nit", "")),
    "onu":           lambda d: buscar_onu(d.get("nombre", ""), d.get("numero_documento", "") or d.get("nit", "")),
    "bm":            lambda d: buscar_bm(d.get("nombre", "")),
    "bid":           lambda d: buscar_bid(d.get("nombre", "")),
    "europol":       lambda d: buscar_europol(d.get("nombre", "")),
    "fsf":           lambda d: buscar_fsf(d.get("nombre", "")),
    "interpol":      lambda d: buscar_interpol(d.get("nombre", "")),
    "cia":           lambda d: buscar_cia(d.get("nombre", "")),
    "icij":          lambda d: buscar_icij(d.get("nombre", "")),
    "pep":           lambda d: buscar_pep(d.get("nombre", ""), d.get("numero_documento", "")),
    "rama_judicial": lambda d: buscar_rama_judicial(
        d.get("nombre", ""),
        d.get("tipo_documento", "NIT" if d.get("nit") and not d.get("numero_documento") else "CC"),
        d.get("numero_documento", "") or d.get("nit", ""),
    ),
    "contraloria":   lambda d: buscar_contraloria(d.get("tipo_documento","CC"), d.get("numero_documento","")),
    "policia":       lambda d: buscar_policia(d.get("tipo_documento","CC"), d.get("numero_documento","")),
    "inhabilidades": lambda d: buscar_inhabilidades(d.get("tipo_documento","CC"), d.get("numero_documento",""), d.get("fecha_expedicion","")),
    "registraduria": lambda d: buscar_registraduria(d.get("numero_documento",""), d.get("fecha_expedicion","")),
    "bdme":          lambda d: buscar_bdme(d.get("tipo_documento","CC"), d.get("numero_documento","") or d.get("nit","")),
    "procuraduria":  lambda d: buscar_procuraduria(_PROC_TIPO.get(d.get("tipo_documento", "CC").upper(), 1), d.get("numero_documento","") or d.get("nit",""), d.get("nombre","")),
    "nsopw":         lambda d: buscar_nsopw(d.get("nombre", "")),
    "dian":          lambda d: buscar_dian(d.get("nombre", ""), d.get("nit", "") or d.get("numero_documento", "")),
    "pep_funcion_publica":   lambda d: buscar_pep_funcion_publica(d.get("numero_documento", ""), d.get("nombre", "")),
    "rues_croma":            lambda d: buscar_rues_croma(d.get("nit", "") or d.get("numero_documento", "")),
    "supersociedades_croma": lambda d: buscar_supersociedades_croma(d.get("nit", "") or d.get("numero_documento", "")),
}


class _JobLogger:
    """Redirige print() del hilo al campo 'log' del progreso del job (tiempo real)."""
    def __init__(self, original, job, lista_id):
        self._orig = original
        self._job = job
        self._lid = lista_id

    def write(self, text):
        self._orig.write(text)
        clean = text.strip()
        if clean:
            for p in self._job["progreso"]:
                if p["lista"] == self._lid:
                    p["log"] = clean
                    break

    def flush(self):
        self._orig.flush()


def _run_en_hilo_fresco(fn, datos, timeout=240):
    """Mantiene compatibilidad — redirige a _run_en_subprocess para bots captcha."""
    return fn(datos)


# ── Mapa: lista_id → (bot_name, lambda que extrae args de datos) ────
_CAPTCHA_SUBPROCESS = {
    "contraloria":  lambda d: ("contraloria",  [d.get("tipo_documento","CC"),   d.get("numero_documento","")]),
    "policia":      lambda d: ("policia",       [d.get("tipo_documento","CC"),   d.get("numero_documento","")]),
    "inhabilidades":lambda d: ("inhabilidades", [d.get("tipo_documento","CC"),   d.get("numero_documento",""), d.get("fecha_expedicion","")]),
    "registraduria":lambda d: ("registraduria", [d.get("numero_documento",""),   d.get("fecha_expedicion","")]),
    "bdme":         lambda d: ("bdme",          [d.get("tipo_documento","CC"), d.get("numero_documento",""), d.get("_bdme_proxy", "")]),
    "procuraduria": lambda d: ("procuraduria",  [_PROC_TIPO.get(d.get("tipo_documento", "CC").upper(), 1), d.get("numero_documento",""), d.get("nombre","")]),
}

_BDME_TIPO_MAP = {"CC":"28979","NIT":"28980","TI":"28981","CE":"28982","PA":"28983","PPT":"263418"}


_SUBPROCESS_TIMEOUTS = {
    "bdme": 360,           # BDME: 2 intentos × ~3min con GWT wait acotado
    "contraloria": 300,    # Contraloría: 2Captcha + descarga PDF + análisis Gemini
    "procuraduria": 300,   # Procuraduría: 2Captcha + descarga
    "registraduria": 120,  # Registraduría: WAF detectado rápido
}


def _bdme_portal_direct() -> bool:
    """Check if BDME portal is directly reachable (no proxy needed)."""
    try:
        sock = socket.create_connection(("eris.contaduria.gov.co", 443), timeout=8)
        sock.close()
        return True
    except (socket.timeout, socket.error, OSError):
        return False


def _bdme_find_proxy_fast() -> str:
    """
    Devuelve únicamente el proxy explícitamente configurado en COLOMBIA_PROXY,
    o '' para usar conexión directa con TLS verificado.
    Nunca descarga ni enruta credenciales BDME por proxies públicos gratuitos.
    """
    env_proxy = os.environ.get("COLOMBIA_PROXY", "").strip()
    if env_proxy:
        print(f"   🌐 Usando proxy de env: {env_proxy}")
        return env_proxy
    if _bdme_portal_direct():
        print("   ✅ Portal BDME alcanzable directamente")
    return ""


def _run_en_subprocess(lista_id: str, datos: dict, timeout: int = 300) -> dict:
    """
    Corre el bot Playwright en un subproceso totalmente aislado.
    Evita el crash de macOS por fork() dentro de greenlet.
    """
    import subprocess, json as _json

    # BDME: usa COLOMBIA_PROXY explícito o conexión directa (nunca proxies públicos)
    if lista_id == "bdme":
        proxy = _bdme_find_proxy_fast()
        if proxy == "" and not _bdme_portal_direct():
            return {"error": "Portal BDME no alcanzable directamente. Configure un proxy de confianza en COLOMBIA_PROXY.",
                    "encontrados": 0, "registros": []}
        datos = {**datos, "_bdme_proxy": proxy}

    builder = _CAPTCHA_SUBPROCESS.get(lista_id)
    if not builder:
        raise ValueError(f"Bot subprocess no configurado para: {lista_id}")

    bot_name, args = builder(datos)
    runner = os.path.join(os.path.dirname(__file__), "playwright_runner.py")
    req = _json.dumps({"bot": bot_name, "args": args})
    timeout = _SUBPROCESS_TIMEOUTS.get(lista_id, timeout)

    # Semáforo global: limita subprocesos Playwright concurrentes (SaaS multi-usuario)
    _playwright_semaphore.acquire()
    proc = None
    try:
        proc = subprocess.Popen(
            [sys.executable, runner],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None,          # stderr pasa directo al log del servidor
            start_new_session=True,  # grupo de procesos propio: bot + sus navegadores
        )
        try:
            stdout_bytes, _ = proc.communicate(input=req.encode(), timeout=timeout)
        except subprocess.TimeoutExpired:
            # Matar SOLO este bot y sus navegadores (antes un pkill mataba los de
            # todas las consultas en curso de otros usuarios)
            import signal
            try:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
            except Exception:
                pass
            raise TimeoutError(f"superó {timeout}s")
        raw = stdout_bytes.decode("utf-8", errors="replace").strip()
        rc = proc.returncode
        if not raw:
            # rc < 0 = killed by signal; -9 = SIGKILL (típico de OOM killer)
            if rc == -9 or rc == 137:
                raise RuntimeError(
                    f"Bot '{bot_name}' OOM-killed (rc={rc}). RAM insuficiente: "
                    f"libera memoria o reduce concurrencia.")
            raise RuntimeError(f"Subproceso no retornó resultado (rc={rc}).")
        resp = _json.loads(raw)
        if not resp.get("ok"):
            raise RuntimeError(resp.get("error", "Error desconocido en subproceso"))
        return resp["result"]
    finally:
        _playwright_semaphore.release()


# Timeout máx para un bot rápido (sin captcha). Evita que un portal que cuelga
# la conexión (sin responder ni cerrar) bloquee el job entero indefinidamente.
_FAST_TIMEOUT = 90  # segundos


def _run_con_timeout(fn, datos, timeout=_FAST_TIMEOUT):
    """
    Ejecuta fn(datos) con límite de tiempo en un hilo daemon.
    Si fn se cuelga (p.ej. requests sin timeout contra un portal caído),
    lanza TimeoutError en vez de bloquear el thread del job para siempre.
    El hilo colgado se abandona (daemon) y no impide que el job continúe.
    """
    result = {}

    def _worker():
        try:
            result["r"] = fn(datos)
        except Exception as e:
            result["e"] = e

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(f"superó el límite de {timeout} s; portal lento o sin respuesta")
    if "e" in result:
        raise result["e"]
    return result.get("r")


def _job_log(job: dict, lista_id: str, msg: str, status: str = None):
    """Thread-safe: actualiza el log (y opcionalmente el status) de una lista en el job."""
    for p in job["progreso"]:
        if p["lista"] == lista_id:
            p["log"] = msg
            if status:
                p["status"] = status
                if status == "buscando":
                    p["started_at"] = datetime.now().isoformat()
            break


_SCREENSHOTS_DIR = Path(__file__).parent / "static" / "screenshots"


def _limpiar_archivos():
    """
    Borra solo PDFs y PNGs temporales de /tmp generados por los bots.
    Las capturas en static/screenshots se borran únicamente cuando su job
    es purgado por purgar_jobs_antiguos() en database.py, garantizando que
    el reporte siempre pueda mostrar las imágenes mientras el job exista.
    """
    import glob as _glob
    patrones = [
        "/tmp/procuraduria_*.pdf", "/tmp/contraloria_*.pdf",
        "/tmp/policia_*.pdf",      "/tmp/bdme_*.pdf",
        "/tmp/bdme_*.png",         "/tmp/registraduria_*.pdf",
        "/tmp/inhabilidades_*.pdf",
    ]
    for pat in patrones:
        for f in _glob.glob(pat):
            try:
                Path(f).unlink()
            except Exception:
                pass


def _telemetria() -> str:
    """Snapshot corto: RAM + Chromium vivos. Seguro ante errores."""
    import subprocess as _sp
    ram = "?"
    chrom = "?"
    try:
        import psutil as _ps
        ram = f"{int(_ps.virtual_memory().used/(1024*1024))}MB"
    except Exception:
        try:
            with open("/proc/meminfo") as _f:
                _mem = {k.strip(): int(v.strip().split()[0])
                        for k, _, v in (l.partition(":") for l in _f)}
            ram = f"{(_mem.get('MemTotal',0) - _mem.get('MemAvailable',0)) // 1024}MB"
        except Exception:
            pass
    try:
        out = _sp.run(["pgrep", "-c", "-f", "chromium|chrome"],
                      capture_output=True, timeout=1)
        chrom = out.stdout.decode().strip() or "0"
    except Exception:
        pass
    return f"RAM={ram} chrom={chrom}"


_LISTAS_NAVEGADOR = {"nsopw", "interpol"}
# ICIJ: la primera carga en frío tarda ~2-3 min. Rama Judicial: 2 intentos directos de 30 s
# + respaldo con navegador; con 90 s no alcanzaba ni el reintento (BUG-06).
_TIMEOUTS_RAPIDOS = {"icij": 240, "cia": 120, "rama_judicial": 180}

_ESTADO_A_STATUS = {"limpio": "limpio", "coincidencia": "alerta", "coincidencia_nombre": "alerta",
                    "no_consultada": "error", "omitida": "omitida"}
_ESTADO_TEXTO = {"limpio": "Sin coincidencias", "coincidencia": "Coincidencia",
                 "coincidencia_nombre": "Posible homónimo — revisar",
                 "no_consultada": "No se pudo consultar", "omitida": "Omitida — no consultada"}


def _finalizar_resultado(lista_id: str, r) -> dict:
    """Asigna el estado final de una fuente. Única regla para panel, reporte y resumen:
    solo es "limpio" lo que se consultó de verdad sin coincidencias."""
    nombre_lista = LISTAS.get(lista_id, {}).get("nombre", lista_id)
    r = dict(r) if isinstance(r, dict) else {"error": "La fuente devolvió una respuesta inválida"}
    err = r.get("error")
    if "error" in r and not str(err or "").strip():
        err = "Error desconocido"
    if err:
        texto = str(err)
        if "Traceback (most recent call last)" in texto:
            print(f"[{lista_id}] traza:\n{texto}", flush=True)
            texto = f"Error interno al consultar {nombre_lista}"
        r["error"] = texto[:400]
        r["encontrados"] = 0
        r["estado"] = "no_consultada"
    else:
        r.pop("error", None)
        n = r.get("encontrados") or 0
        if r.get("omitida"):
            r["estado"] = "omitida"
        elif n > 0:
            es_homonimo = (lista_id in _LISTAS_HOMONIMO and not r.get("por_documento")) or bool(r.get("solo_nombre"))
            r["estado"] = "coincidencia_nombre" if es_homonimo else "coincidencia"
        else:
            r["estado"] = "limpio"
    r["estado_texto"] = _ESTADO_TEXTO[r["estado"]]
    r["lista_id"] = lista_id
    r["lista_nombre"] = nombre_lista
    return r


def _req_efectivos(lista_id: str, datos: dict, usa_croma: bool) -> list:
    meta = LISTAS.get(lista_id, {})
    if usa_croma:
        if lista_id == "registraduria":
            return ["numero_documento"]
        if lista_id == "rama_judicial":
            return []
        if lista_id in ("rues_croma", "supersociedades_croma"):
            if str(datos.get("nit") or "").strip() or str(datos.get("numero_documento") or "").strip():
                return []
            return ["numero_documento"]
    return list(meta.get("req", []))


def _ejecutar_una_lista(lista_id: str, datos: dict, job: dict, orig_stdout,
                         progress_key: str = None) -> dict:
    """Ejecuta UNA búsqueda individual. Thread-safe para uso con ThreadPoolExecutor.
    progress_key: clave alternativa en job["progreso"] (usado por flujo juridica donde
    la clave es "rep{idx}_{lista_id}" en vez de lista_id)."""
    meta = LISTAS.get(lista_id, {})
    nombre_lista = meta.get("nombre", lista_id)
    fn = _DESPACHADORES.get(lista_id)
    pkey = progress_key or lista_id  # clave real en job["progreso"]

    if not fn:
        return _finalizar_resultado(lista_id, {"error": "Lista no implementada", "encontrados": 0, "registros": []})

    if lista_id in _FUENTES_CROMA_NUEVAS and not _croma_disponible():
        motivo = "Requiere Croma API configurada (CROMA_API_KEY)"
        _job_log(job, pkey, f"Omitida: {motivo}")
        return _finalizar_resultado(lista_id, {"omitida": True, "motivo": motivo,
                                               "encontrados": 0, "registros": []})

    usa_croma = _usa_croma(lista_id, datos)

    # ── Datos requeridos y tipo de documento: si no aplican, "omitida" (nunca limpio) ──
    faltan = [c for c in _req_efectivos(lista_id, datos, usa_croma) if not str(datos.get(c, "") or "").strip()]
    if faltan:
        motivo = "Falta " + ", ".join(_NOMBRE_CAMPO.get(c, c) for c in faltan)
        _job_log(job, pkey, f"Omitida: {motivo}")
        return _finalizar_resultado(lista_id, {"omitida": True, "motivo": motivo,
                                               "encontrados": 0, "registros": []})
    tipos = (_TIPOS_SOPORTADOS_CROMA if usa_croma else _TIPOS_SOPORTADOS).get(lista_id)
    tipo_doc = str(datos.get("tipo_documento") or ("NIT" if lista_id in ("rues_croma", "supersociedades_croma") and datos.get("nit") else "CC")).upper()
    if lista_id in ("rues_croma", "supersociedades_croma") and datos.get("nit"):
        tipo_doc = "NIT"
    if tipos and tipo_doc not in tipos:
        motivo = f"El portal no admite el tipo de documento {tipo_doc}"
        _job_log(job, pkey, f"Omitida: {motivo}")
        return _finalizar_resultado(lista_id, {"omitida": True, "motivo": motivo,
                                               "encontrados": 0, "registros": []})

    # ── Cache ──
    if lista_id not in _NO_CACHE and not usa_croma:
        cached = _cache_get(lista_id, datos)
        if cached is not None:
            resultado = cached.copy()
            resultado["_cached"] = True
            _job_log(job, pkey, "⚡ Resultado reciente (caché)")
            return _finalizar_resultado(lista_id, resultado)

    # ── Ejecutar ──
    es_captcha = bool(meta.get("captcha")) and not usa_croma
    _job_log(job, pkey, "Consultando...", status="buscando")
    _t0 = time.time()
    print(f"[{lista_id}] inicio ({_telemetria()})", file=sys.__stdout__, flush=True)
    try:
        if es_captcha:
            if lista_id in _CAPTCHA_SUBPROCESS:
                resultado = _run_en_subprocess(lista_id, datos)
            else:
                resultado = _run_en_hilo_fresco(fn, datos)
        elif lista_id in _LISTAS_NAVEGADOR:
            # Usan navegador: el semáforo se toma FUERA del temporizador, para que
            # esperar turno no cuente como tiempo de consulta.
            with _playwright_semaphore:
                resultado = _run_con_timeout(fn, datos, 150)
        else:
            # Bots rápidos / APIs Croma: timeout duro para que un portal
            # colgado no bloquee el job entero indefinidamente.
            timeout_s = 240 if usa_croma else _TIMEOUTS_RAPIDOS.get(lista_id, _FAST_TIMEOUT)
            resultado = _run_con_timeout(fn, datos, timeout_s)
        print(f"[{lista_id}] fin en {int(time.time()-_t0)}s ({_telemetria()})", file=sys.__stdout__, flush=True)
    except TimeoutError as e:
        print(f"[{lista_id}] TIMEOUT en {int(time.time()-_t0)}s ({_telemetria()})", file=sys.__stdout__, flush=True)
        resultado = {"error": f"La fuente no respondió a tiempo: {e}", "encontrados": 0, "registros": []}
    except Exception:
        print(f"[{lista_id}] ERROR en {int(time.time()-_t0)}s ({_telemetria()})\n{traceback.format_exc()}", file=sys.__stdout__, flush=True)
        resultado = {"error": f"Error interno al consultar {nombre_lista}", "encontrados": 0, "registros": []}
    finally:
        # Limpieza automática: /tmp + screenshots > 5
        if es_captcha:
            _limpiar_archivos()

    resultado = _finalizar_resultado(lista_id, resultado)
    # Cache solo resultados completos de listas/APIs estables
    if resultado["estado"] in ("limpio", "coincidencia", "coincidencia_nombre") and lista_id not in _NO_CACHE and not usa_croma:
        _cache_set(lista_id, datos, resultado)
    return resultado


def _marcar_progreso(p: dict, resultado: dict):
    estado = resultado.get("estado") or _finalizar_resultado(p["lista"], resultado)["estado"]
    p["estado"] = estado
    p["status"] = _ESTADO_A_STATUS[estado]
    p["encontrados"] = resultado.get("encontrados", 0)
    p["finished_at"] = datetime.now().isoformat()
    if estado == "no_consultada":
        p["log"] = "No se pudo consultar"
    elif estado == "omitida":
        p["log"] = resultado.get("motivo") or "Omitida"
    elif resultado.get("_cached"):
        p["log"] = "⚡ Resultado reciente (caché)"
    else:
        p["log"] = _ESTADO_TEXTO[estado]


def ejecutar_busquedas(job_id: str, listas: list, datos: dict, consulta_id: int = None,
                       previos: dict = None):
    """Ejecuta las búsquedas en paralelo (rápidas) y secuencial (CAPTCHA/subprocess).
    previos: {lista_id: resultado} ya obtenidos (reintento): no se vuelven a consultar."""
    previos = previos or {}
    from concurrent.futures import ThreadPoolExecutor, as_completed

    listas = list(listas)
    if _croma_disponible() and not previos:
        tipo_doc = str(datos.get("tipo_documento") or "CC").upper()
        if tipo_doc != "NIT" and "pep" in listas and "pep_funcion_publica" not in listas:
            listas.append("pep_funcion_publica")
        if tipo_doc == "NIT" and any(l in listas for l in ("dian", "procuraduria", "rama_judicial", "bdme")):
            if "rues_croma" not in listas:
                listas.append("rues_croma")
            if _supersociedades_habilitada() and "supersociedades_croma" not in listas:
                listas.append("supersociedades_croma")

    job = _jobs[job_id]
    job["status"] = "running"
    job["listas"] = list(listas)   # única fuente de verdad de lo que se ejecutó (BUG-10)
    job["total_listas"] = len(listas)
    job["completadas"] = 0
    _progress_lock = threading.Lock()
    orig_stdout = sys.stdout

    # Separar listas rápidas (paralelas/Croma) de pesadas (CAPTCHA/Playwright)
    fast_listas = [lid for lid in listas if not (LISTAS.get(lid, {}).get("captcha") and not _usa_croma(lid, datos))]
    heavy_listas = [lid for lid in listas if (LISTAS.get(lid, {}).get("captcha") and not _usa_croma(lid, datos))]

    # Inicializar progreso para TODAS las listas
    for lid in listas:
        meta = LISTAS.get(lid, {})
        # "en_cola" hasta que empiece de verdad (BUG-04): antes todas salían "buscando"
        job["progreso"].append({"lista": lid, "nombre": meta.get("nombre", lid), "status": "en_cola",
                                "log": "En cola"})
        if lid in previos:
            _marcar_progreso(job["progreso"][-1], previos[lid])
            job["progreso"][-1]["log"] = "Conservado de la consulta anterior"

    results_map = dict(previos)  # lista_id → resultado
    job["completadas"] = len(results_map)
    job["resultados"] = [results_map[l] for l in listas if l in results_map]
    save_job(job_id, job)

    def _registrar_resultado(lid, resultado):
        """Thread-safe: registra resultado y actualiza progreso."""
        with _progress_lock:
            results_map[lid] = resultado
            job["completadas"] = len(results_map)
            for p in job["progreso"]:
                if p["lista"] == lid:
                    _marcar_progreso(p, resultado)
                    break
            job["resultados"] = [results_map[l] for l in listas if l in results_map]
            save_job(job_id, job)

    # ── Ejecución 100% secuencial por consulta ──
    # Correr todo en paralelo saturaba CPU en host de 2 cores:
    #   · BDME fallaba al buscar proxy (tests requests timeout por CPU ocupada)
    #   · Chromium bots morían por OOM al competir con ICIJ (~700 MB)
    # Serializar: UX más lenta pero estable. Orden pensado para mejor feedback:
    #   1º fast sin ICIJ (respuesta casi inmediata, llena la UI)
    #   2º captcha (pesados, CPU libre, BDME encuentra proxy)
    #   3º ICIJ al final (carga 700 MB sin competir con Chromium)
    fast_sin_icij = [l for l in fast_listas if l != "icij"]
    fast_icij     = [l for l in fast_listas if l == "icij"]
    orden_serial  = [l for l in fast_sin_icij + heavy_listas + fast_icij if l not in previos]

    for lid in orden_serial:
        try:
            resultado = _ejecutar_una_lista(lid, datos, job, orig_stdout)
        except Exception:
            print(f"[{lid}] error no controlado:\n{traceback.format_exc()}", flush=True)
            resultado = _finalizar_resultado(lid, {"error": "Error interno al consultar la fuente",
                                                   "encontrados": 0, "registros": []})
        _registrar_resultado(lid, resultado)

    # Resultado final en orden original
    all_results = [results_map[l] for l in listas if l in results_map]

    # Generar resumen con Gemini
    try:
        resumen = _generar_resumen_gemini(datos.get("nombre", ""), all_results)
    except Exception as e:
        resumen = f"Error al generar resumen: {e}"

    job["resumen"] = resumen
    job["status"] = "done"
    job["finished_at"] = datetime.now().isoformat()
    save_job(job_id, job)


def _generar_resumen_gemini(nombre: str, resultados: list) -> str:
    """Resumen consolidado. Nunca dice "Sin alertas" si alguna fuente no se consultó."""
    for r in resultados:
        if "estado" not in r:
            r.update(_finalizar_resultado(r.get("lista_id", ""), r))
    conf = [r for r in resultados if r["estado"] == "coincidencia"]
    homo = [r for r in resultados if r["estado"] == "coincidencia_nombre"]
    limpios = [r for r in resultados if r["estado"] == "limpio"]
    fallidas = [r for r in resultados if r["estado"] == "no_consultada"]
    aviso = _aviso_incompleto(resultados)

    if not conf and not homo:
        if aviso:
            return aviso + (f"«{nombre}» no presenta coincidencias en las {len(limpios)} fuente(s) "
                            f"que sí se consultaron.")
        return (f"✅ **Sin alertas** — «{nombre}» no aparece en ninguna de las "
                f"{len(limpios)} fuentes consultadas.")

    lineas = []
    for r in (conf + homo)[:12]:
        tipo = "coincidencia" if r["estado"] == "coincidencia" else "coincidencia solo por nombre (posible homónimo)"
        detalle = str(r.get("detalle") or "")[:200]
        if not detalle:
            regs = r.get("registros") or []
            if regs and isinstance(regs[0], dict):
                detalle = str(regs[0].get("analisis") or regs[0])[:200]
        lineas.append(f"- {r.get('lista_nombre', r.get('lista_id', ''))}: {r.get('encontrados', 0)} {tipo}. {detalle}")

    prompt = f"""Eres el motor de análisis de riesgo de cumplimiento (SARLAFT) de una empresa colombiana.
Analiza los resultados de la consulta de «{nombre}»:

{chr(10).join(lineas)}

Fuentes sin coincidencias: {len(limpios)}
Fuentes que NO se pudieron consultar: {len(fallidas)}

REGLAS: una coincidencia en listas de sanciones (OFAC, ONU, UE) o en fuentes consultadas por
documento es prioritaria. "Solo por nombre" puede ser otra persona: es informativo hasta verificarlo.
Si hay fuentes no consultadas, el resultado no es concluyente para ellas.

Entrega en español:
1. **RESUMEN EJECUTIVO** (2-3 líneas máximo)
2. **HALLAZGOS** (por fuente)
3. **NIVEL DE RIESGO**: BAJO / MEDIO / ALTO / MUY ALTO / NO CONCLUYENTE — con justificación breve
4. **RECOMENDACIÓN** para el oficial de cumplimiento (máx 2 líneas)

Sé conciso y directo."""

    try:
        return aviso + _gemini.generate_content(prompt).text
    except Exception as e:
        print(f"[resumen] LLM no disponible: {e}", flush=True)
        return aviso + "Coincidencias encontradas:\n" + "\n".join(lineas)


def _job_runner(target, job_id, *args):
    """
    Envoltura que ejecuta el target de un job garantizando un estado terminal.
    Si el target lanza una excepción no capturada, el job NO queda huérfano en
    'running' (lo que dejaría al frontend polleando para siempre): se marca 'error'.
    """
    try:
        target(job_id, *args)
    except Exception:
        import traceback as _tb
        try:
            job = _jobs.get(job_id)
            if job and job.get("status") not in ("done", "error"):
                print(f"[job {job_id}] error:\n{_tb.format_exc()}", flush=True)
                job["status"] = "error"
                job["error"] = "La consulta se interrumpió por un error técnico."
                job["resumen"] = job.get("resumen") or "La consulta falló por un error técnico. Intenta de nuevo."
                job["finished_at"] = datetime.now().isoformat()
                save_job(job_id, job)
        except Exception:
            pass


def lanzar_busquedas(listas: list, datos: dict, consulta_id: int = None) -> str:
    """Crea un job y lo lanza en background. Retorna el job_id."""
    job_id = nuevo_job(datos=datos)
    t = threading.Thread(
        target=_job_runner,
        args=(ejecutar_busquedas, job_id, listas, datos, consulta_id),
        daemon=True
    )
    t.start()
    return job_id


def lanzar_reintento(job_id_original: str) -> str:
    """BUG-04. Nuevo job con las mismas listas y datos: conserva los resultados que sí
    terminaron y vuelve a consultar solo las fuentes no consultadas. Soporta tanto
    persona natural como persona jurídica (empresa + representantes). Devuelve el job_id
    nuevo, o lanza ValueError si no aplica."""
    job = get_job(job_id_original)
    if not job:
        raise ValueError("Consulta no encontrada")
    if job.get("status") not in ("done", "error"):
        raise ValueError("La consulta todavía está en curso")
    datos = dict(job.get("datos") or {})
    resultados = [r for r in (job.get("resultados") or []) if isinstance(r, dict)]

    if datos.get("tipo_persona") == "juridica":
        empresa_resultados = [r for r in (datos.get("empresa_resultados") or []) if isinstance(r, dict)]
        if not empresa_resultados:
            empresa_resultados = [r for r in resultados if r.get("es_empresa")]
        reps_resultados = [r for r in (datos.get("representantes_resultados") or []) if isinstance(r, dict)]

        previos_empresa = {
            r["lista_id"]: r
            for r in empresa_resultados
            if r.get("lista_id") and r.get("estado") != "no_consultada"
        }

        reps_meta = [
            r for r in (datos.get("representantes") or datos.get("representantes_legales") or [])
            if isinstance(r, dict)
        ]

        def _buscar_meta_rep(rr: dict, idx: int, usados: set) -> dict:
            ced = str(rr.get("cedula") or "").strip()
            nom = str(rr.get("nombre") or "").strip().lower()
            if ced:
                for i, m in enumerate(reps_meta):
                    if i not in usados and str(m.get("cedula") or "").strip() == ced:
                        usados.add(i)
                        return m
            if nom:
                for i, m in enumerate(reps_meta):
                    if i not in usados and str(m.get("nombre") or "").strip().lower() == nom:
                        usados.add(i)
                        return m
            if idx < len(reps_meta) and idx not in usados:
                usados.add(idx)
                return reps_meta[idx]
            return {}

        reps = []
        previos_reps = []
        usados_meta = set()
        if reps_resultados:
            for idx, rr in enumerate(reps_resultados):
                meta = _buscar_meta_rep(rr, idx, usados_meta)
                nombre_r = (rr.get("nombre") or meta.get("nombre") or "").strip()
                if not nombre_r:
                    continue
                reps.append({
                    "nombre": nombre_r,
                    "cedula": (rr.get("cedula") or meta.get("cedula") or "").strip(),
                    "tipo_documento": (rr.get("tipo_documento") or meta.get("tipo_documento") or "CC").upper(),
                    "fecha_expedicion": (rr.get("fecha_expedicion") or meta.get("fecha_expedicion") or "").strip(),
                    "cargo": rr.get("cargo") or meta.get("cargo") or "Representante Legal",
                })
                previos_reps.append({
                    r["lista_id"]: r
                    for r in (rr.get("resultados") or [])
                    if isinstance(r, dict) and r.get("lista_id") and r.get("estado") != "no_consultada"
                })
            for i, meta in enumerate(reps_meta):
                if i in usados_meta:
                    continue
                nombre_r = (meta.get("nombre") or "").strip()
                if not nombre_r:
                    continue
                reps.append({
                    "nombre": nombre_r,
                    "cedula": (meta.get("cedula") or "").strip(),
                    "tipo_documento": (meta.get("tipo_documento") or "CC").upper(),
                    "fecha_expedicion": (meta.get("fecha_expedicion") or "").strip(),
                    "cargo": meta.get("cargo") or "Representante Legal",
                })
                previos_reps.append({})
        else:
            for meta in reps_meta:
                nombre_r = (meta.get("nombre") or "").strip()
                if not nombre_r:
                    continue
                reps.append({
                    "nombre": nombre_r,
                    "cedula": (meta.get("cedula") or "").strip(),
                    "tipo_documento": (meta.get("tipo_documento") or "CC").upper(),
                    "fecha_expedicion": (meta.get("fecha_expedicion") or "").strip(),
                    "cargo": meta.get("cargo") or "Representante Legal",
                })
                prev_r = {
                    r["lista_id"]: r
                    for r in resultados
                    if not r.get("es_empresa")
                    and (r.get("representante") or r.get("sujeto") or "").strip().lower() == nombre_r.lower()
                    and r.get("lista_id")
                    and r.get("estado") != "no_consultada"
                }
                previos_reps.append(prev_r)

        hay_fallidas = (
            any(r.get("estado") == "no_consultada" for r in empresa_resultados)
            or any(
                isinstance(r, dict) and r.get("estado") == "no_consultada"
                for rr in reps_resultados
                for r in (rr.get("resultados") or [])
            )
            or any(r.get("estado") == "no_consultada" for r in resultados)
            or any(
                not p.get("es_separador") and (not p.get("estado") or p.get("estado") == "no_consultada")
                for p in (job.get("progreso") or [])
            )
            or (job.get("status") == "error" and not previos_empresa and not any(previos_reps))
        )
        if not hay_fallidas:
            raise ValueError("No hay fuentes fallidas para reintentar")

        listas = list(job.get("listas") or datos.get("listas") or [])
        if not listas:
            vistas = []
            for p in (job.get("progreso") or []):
                if p.get("es_separador"):
                    continue
                m = re.match(r"^(?:emp|rep\d+)_(.+)$", str(p.get("lista") or ""))
                if m and m.group(1) in LISTAS:
                    vistas.append(m.group(1))
            for r in empresa_resultados:
                if r.get("lista_id") in LISTAS:
                    vistas.append(r["lista_id"])
            for rr in reps_resultados:
                for r in (rr.get("resultados") or []):
                    if isinstance(r, dict) and r.get("lista_id") in LISTAS:
                        vistas.append(r["lista_id"])
            for r in resultados:
                if r.get("lista_id") in LISTAS:
                    vistas.append(r["lista_id"])
            listas = list(dict.fromkeys(vistas))
        if not listas:
            listas = listas_activas(datos.get("origen", "nacional"), "juridica")

        datos_nuevo = dict(datos)
        datos_nuevo.pop("empresa_resultados", None)
        datos_nuevo.pop("representantes_resultados", None)
        datos_nuevo.pop("analisis_financiero", None)
        datos_nuevo["tipo_persona"] = "juridica"
        datos_nuevo["reintento_de"] = job_id_original
        datos_nuevo["listas"] = list(listas)
        datos_nuevo["representantes"] = list(reps)
        datos_nuevo["representantes_legales"] = list(reps)

        job_id = nuevo_job(datos=datos_nuevo)
        t = threading.Thread(
            target=_job_runner,
            args=(_ejecutar_juridica, job_id, listas, datos_nuevo, reps, None,
                  previos_empresa, previos_reps),
            daemon=True,
        )
        t.start()
        return job_id

    listas = job.get("listas") or [p["lista"] for p in job.get("progreso") or []
                                   if p.get("lista") in LISTAS]
    previos = {r["lista_id"]: r for r in resultados
               if r.get("lista_id") in listas and r.get("estado") != "no_consultada"}
    if len(previos) == len(listas):
        raise ValueError("No hay fuentes fallidas para reintentar")
    datos["reintento_de"] = job_id_original
    job_id = nuevo_job(datos=datos)
    t = threading.Thread(target=_job_runner,
                         args=(ejecutar_busquedas, job_id, listas, datos, None, previos),
                         daemon=True)
    t.start()
    return job_id


def lanzar_busquedas_juridica(listas: list, datos: dict, representantes: list,
                               consulta_id: int = None,
                               previos_empresa: dict | None = None,
                               previos_reps: list[dict] | None = None) -> str:
    """
    Crea un job padre para persona jurídica que analiza cada representante legal.
    Cada representante se analiza con las mismas listas.
    El job padre agrega resultados de todos los representantes + datos empresa.
    """
    datos["tipo_persona"] = "juridica"
    datos["listas"] = list(listas)
    datos["representantes"] = list(representantes)
    datos["representantes_legales"] = list(representantes)
    job_id = nuevo_job(datos=datos)
    t = threading.Thread(
        target=_job_runner,
        args=(_ejecutar_juridica, job_id, listas, datos, representantes, consulta_id,
              previos_empresa, previos_reps),
        daemon=True
    )
    t.start()
    return job_id


# Listas que aplican a la EMPRESA (razón social o NIT); las demás son de personas
_LISTAS_EMPRESA = {"ofac", "onu", "bm", "bid", "fsf", "dian", "icij", "procuraduria", "bdme"}
_LISTAS_EMPRESA_CROMA = _LISTAS_EMPRESA | {"rama_judicial", "bdme", "rues_croma", "supersociedades_croma"}


def _consultar_sujeto(job, job_id, prefijo, titulo, datos_sujeto, listas, orig_stdout,
                      previos: dict | None = None):
    """Ejecuta las listas para un sujeto (empresa o representante) con su bloque de progreso.
    Paraleliza las fuentes rápidas / Croma API (I/O puro) y ejecuta después las de navegador/captcha.
    previos: {lista_id: resultado_dict} ya obtenidos (reintento): no se vuelven a consultar."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    previos_validos: dict[str, dict] = {}
    for lid, res in (previos or {}).items():
        if isinstance(res, dict):
            res_norm = dict(res) if res.get("estado") else _finalizar_resultado(lid, res)
            if res_norm.get("estado") != "no_consultada":
                previos_validos[lid] = res_norm

    job["progreso"].append({"lista": f"_{prefijo}", "nombre": titulo, "status": "buscando",
                            "log": "Iniciando análisis...", "es_separador": True})
    rapidas = [
        l for l in listas
        if not (LISTAS.get(l, {}).get("captcha") and not _usa_croma(l, datos_sujeto))
        and l not in _LISTAS_NAVEGADOR
        and l != "icij"
    ]
    secuenciales = (
        [l for l in listas if l in _LISTAS_NAVEGADOR and l not in rapidas]
        + [l for l in listas if (LISTAS.get(l, {}).get("captcha") and not _usa_croma(l, datos_sujeto)) and l not in rapidas]
        + [l for l in listas if l == "icij"]
    )
    orden = rapidas + secuenciales

    resultados_por_id: dict[str, dict] = {}
    for lista_id in orden:
        prog_id = f"{prefijo}_{lista_id}"
        fila = {"lista": prog_id, "nombre": f"  ↳ {LISTAS.get(lista_id, {}).get('nombre', lista_id)}",
                "status": "pendiente", "log": ""}
        job["progreso"].append(fila)
        if lista_id in previos_validos:
            res_prev = dict(previos_validos[lista_id])
            if not res_prev.get("sujeto"):
                res_prev["sujeto"] = datos_sujeto.get("nombre", "")
            _marcar_progreso(fila, res_prev)
            fila["log"] = "Conservado de la consulta anterior"
            resultados_por_id[lista_id] = res_prev
            job["completadas"] = job.get("completadas", 0) + 1
    save_job(job_id, job)

    prog_lock = threading.Lock()

    def _correr(lista_id: str) -> tuple[str, dict]:
        prog_id = f"{prefijo}_{lista_id}"
        try:
            resultado = _ejecutar_una_lista(lista_id, datos_sujeto, job, orig_stdout, progress_key=prog_id)
        except Exception:
            print(f"[{lista_id}] error no controlado:\n{traceback.format_exc()}", file=sys.__stdout__, flush=True)
            resultado = _finalizar_resultado(lista_id, {"error": "Error interno al consultar la fuente",
                                                        "encontrados": 0, "registros": []})
        resultado["sujeto"] = datos_sujeto.get("nombre", "")
        with prog_lock:
            for p in job["progreso"]:
                if p["lista"] == prog_id:
                    _marcar_progreso(p, resultado)
                    break
            job["completadas"] = job.get("completadas", 0) + 1
            save_job(job_id, job)
        return lista_id, resultado

    rapidas_pend = [l for l in rapidas if l not in resultados_por_id]
    secuenciales_pend = [l for l in secuenciales if l not in resultados_por_id]

    if rapidas_pend:
        workers = min(6, len(rapidas_pend))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_correr, lid) for lid in rapidas_pend]
            for fut in as_completed(futs):
                lid, res = fut.result()
                resultados_por_id[lid] = res

    for lista_id in secuenciales_pend:
        lid, res = _correr(lista_id)
        resultados_por_id[lid] = res

    resultados = [resultados_por_id[lid] for lid in orden if lid in resultados_por_id]

    estados = [r["estado"] for r in resultados]
    alertas = sum(e in ("coincidencia", "coincidencia_nombre") for e in estados)
    fallidas = estados.count("no_consultada")
    for p in job["progreso"]:
        if p["lista"] == f"_{prefijo}":
            p["status"] = "alerta" if alertas else ("error" if fallidas else "limpio")
            p["log"] = (f"{alertas} alerta(s)" if alertas else "Sin coincidencias") + \
                       (f" · {fallidas} sin consultar" if fallidas else "")
            break
    return resultados


def _ejecutar_juridica(job_id: str, listas: list, datos_empresa: dict,
                        representantes: list, consulta_id: int = None,
                        previos_empresa: dict | None = None,
                        previos_reps: list[dict] | None = None):
    """Consulta la EMPRESA (razón social / NIT) y a cada representante legal."""
    job = _jobs[job_id]
    job["status"] = "running"
    job["listas"] = list(listas)
    job["datos"]["listas"] = list(listas)
    job["datos"]["tipo_persona"] = "juridica"
    job["datos"]["representantes"] = list(representantes)
    job["datos"]["representantes_legales"] = list(representantes)
    orig_stdout = sys.stdout

    nombre_empresa = (datos_empresa.get("nombre") or "").strip()
    nit = re.sub(r"\D", "", str(datos_empresa.get("nit") or datos_empresa.get("numero_documento") or ""))
    nit = nit[:9] if len(nit) == 10 else nit  # sin dígito de verificación
    if _croma_disponible():
        listas_empresa = [l for l in listas if l in _LISTAS_EMPRESA_CROMA]
        es_nacional = datos_empresa.get("origen", "nacional") == "nacional" or any(
            l in listas for l in ("procuraduria", "rama_judicial", "dian", "pep", "bdme", "rues_croma")
        )
        if es_nacional:
            for extra_emp in ("rama_judicial", "bdme", "rues_croma"):
                if extra_emp not in listas_empresa:
                    listas_empresa.append(extra_emp)
            if _supersociedades_habilitada() and "supersociedades_croma" not in listas_empresa:
                listas_empresa.append("supersociedades_croma")
        listas_rep = [l for l in listas if l not in ("rues_croma", "supersociedades_croma")]
        if ("pep" in listas_rep or es_nacional) and "pep_funcion_publica" not in listas_rep:
            listas_rep.append("pep_funcion_publica")
    else:
        listas_empresa = [l for l in listas if l in _LISTAS_EMPRESA]
        listas_rep = [l for l in listas if l not in ("rues_croma", "supersociedades_croma")]
    for lid in (previos_empresa or {}):
        if lid in LISTAS and lid not in listas_empresa:
            listas_empresa.append(lid)
    reps = [r for r in representantes if (r.get("nombre") or "").strip()]
    job["total_listas"] = len(listas_empresa) + len(listas_rep) * len(reps)
    job["completadas"] = 0
    save_job(job_id, job)

    empresa_resultados = []
    if nombre_empresa and listas_empresa:
        datos_emp = {"nombre": nombre_empresa, "tipo_documento": "NIT", "numero_documento": nit,
                     "nit": nit, "origen": datos_empresa.get("origen", "nacional")}
        empresa_resultados = _consultar_sujeto(job, job_id, "emp", f"🏢 {nombre_empresa} (empresa)",
                                               datos_emp, listas_empresa, orig_stdout,
                                               previos=previos_empresa)

    all_rep_results = []
    for idx, rep in enumerate(reps):
        nombre_rep = rep.get("nombre", "").strip()
        cedula_rep = (rep.get("cedula") or "").strip()
        cargo_rep = rep.get("cargo", "Representante Legal")
        datos_rep = {
            "nombre": nombre_rep,
            "numero_documento": cedula_rep,
            "tipo_documento": (rep.get("tipo_documento") or "CC").upper(),
            "fecha_expedicion": (rep.get("fecha_expedicion") or "").strip(),
            "nit": "",
            "origen": datos_empresa.get("origen", "nacional"),
        }
        prev_rep = previos_reps[idx] if (previos_reps and idx < len(previos_reps)) else None
        rep_resultados = _consultar_sujeto(job, job_id, f"rep{idx}", f"👤 {nombre_rep} ({cargo_rep})",
                                           datos_rep, listas_rep, orig_stdout, previos=prev_rep)
        all_rep_results.append({
            "nombre": nombre_rep,
            "cedula": cedula_rep,
            "tipo_documento": datos_rep["tipo_documento"],
            "fecha_expedicion": datos_rep["fecha_expedicion"],
            "cargo": cargo_rep,
            "resultados": rep_resultados,
        })
        save_job(job_id, job)

    # Lista plana (panel/reporte) + estructura por sujeto en datos
    resultados_planos = [dict(r, es_empresa=True) for r in empresa_resultados]
    for rep_data in all_rep_results:
        for r in rep_data["resultados"]:
            resultados_planos.append(dict(r, representante=rep_data["nombre"],
                                          representante_cedula=rep_data["cedula"],
                                          representante_cargo=rep_data["cargo"]))

    job["resultados"] = resultados_planos
    job["datos"]["empresa_resultados"] = empresa_resultados
    job["datos"]["representantes_resultados"] = all_rep_results

    try:
        resumen = _generar_resumen_juridica(datos_empresa, empresa_resultados, all_rep_results)
    except Exception as e:
        print(f"[resumen] error: {e}", flush=True)
        resumen = _aviso_incompleto(resultados_planos) + "No se pudo generar el resumen automático."

    job["resumen"] = resumen
    job["status"] = "done"
    job["finished_at"] = datetime.now().isoformat()
    save_job(job_id, job)


def _aviso_incompleto(resultados: list) -> str:
    """Texto de advertencia si alguna fuente no se consultó (vacío si todo se consultó)."""
    fallidas = [r for r in resultados if r.get("estado") == "no_consultada"]
    omitidas = [r for r in resultados if r.get("estado") == "omitida"]
    if not fallidas and not omitidas:
        return ""
    partes = []
    if fallidas:
        nombres = sorted({r.get("lista_nombre", r.get("lista_id", "")) for r in fallidas})
        partes.append(f"{len(fallidas)} consulta(s) no se pudieron completar ({', '.join(nombres)})")
    if omitidas:
        nombres = sorted({r.get("lista_nombre", r.get("lista_id", "")) for r in omitidas})
        partes.append(f"{len(omitidas)} se omitieron por falta de datos o por no aplicar ({', '.join(nombres)})")
    return ("⚠️ **Consulta incompleta** — " + "; ".join(partes)
            + ". El resultado NO es concluyente para esas fuentes: repítelas o verifícalas manualmente.\n\n")


def _generar_resumen_juridica(datos_empresa: dict, empresa_resultados: list, rep_results: list) -> str:
    """Resumen consolidado de la empresa y sus representantes."""
    nombre_empresa = datos_empresa.get("nombre", "N/D")
    nit = datos_empresa.get("nit", "N/D")
    sujetos = ([{"titulo": f"🏢 Empresa {nombre_empresa} (NIT {nit})", "resultados": empresa_resultados}]
               if empresa_resultados else [])
    sujetos += [{"titulo": f"👤 {r['nombre']} ({r['cargo']}) — doc. {r['cedula'] or 'N/D'}",
                 "resultados": r["resultados"]} for r in rep_results]
    todos = [x for suj in sujetos for x in suj["resultados"]]
    aviso = _aviso_incompleto(todos)

    lineas = [f"Empresa: {nombre_empresa} (NIT: {nit})"]
    total_confirmadas = total_homonimos = 0
    for suj in sujetos:
        rs = suj["resultados"]
        conf = [r for r in rs if r.get("estado") == "coincidencia"]
        homo = [r for r in rs if r.get("estado") == "coincidencia_nombre"]
        fall = [r for r in rs if r.get("estado") == "no_consultada"]
        limp = [r for r in rs if r.get("estado") == "limpio"]
        total_confirmadas += len(conf)
        total_homonimos += len(homo)
        lineas.append(f"\n{suj['titulo']}")
        for a in conf:
            lineas.append(f"  ⚠ COINCIDENCIA: {a.get('lista_nombre','')}: {a['encontrados']}. "
                          f"{str(a.get('detalle') or '')[:150]}")
        for a in homo:
            lineas.append(f"  ℹ {a.get('lista_nombre','')}: {a['encontrados']} coincidencia(s) solo por nombre (posibles homónimos)")
        if not conf and not homo:
            lineas.append(f"  Sin coincidencias en {len(limp)} fuente(s) consultada(s)")
        if fall:
            lineas.append(f"  ⚠ {len(fall)} fuente(s) no se pudieron consultar")

    if total_confirmadas == 0 and total_homonimos == 0:
        if aviso:
            return aviso + "Sin coincidencias en las fuentes que sí se consultaron.\n\n" + "\n".join(lineas)
        return (f"✅ **Sin alertas** — La empresa «{nombre_empresa}» y sus {len(rep_results)} "
                f"representante(s) no presentan coincidencias en las fuentes consultadas.\n\n"
                + "\n".join(lineas))

    prompt = f"""Eres el motor de análisis de riesgo de cumplimiento (SARLAFT) de una empresa colombiana.
Analiza los resultados de la empresa «{nombre_empresa}» (NIT: {nit}) y sus representantes legales:

{chr(10).join(lineas)}

REGLAS:
- "COINCIDENCIA" en listas de sanciones (OFAC, ONU, UE) o en fuentes consultadas por documento es un hallazgo a revisar con prioridad.
- "solo por nombre (posibles homónimos)" puede ser otra persona con el mismo nombre: es informativo hasta verificarlo.
- Si hay fuentes que no se pudieron consultar, dilo: el resultado no es concluyente para ellas.

Entrega en español:
1. **RESUMEN EJECUTIVO** (2-3 líneas)
2. **COINCIDENCIAS POR SUJETO**
3. **POSIBLES HOMÓNIMOS** (informativo)
4. **NIVEL DE RIESGO**: BAJO / MEDIO / ALTO / MUY ALTO / NO CONCLUYENTE
5. **RECOMENDACIÓN** (máx 2 líneas)

Sé conciso y directo."""
    try:
        return aviso + _gemini.generate_content(prompt).text
    except Exception as e:
        print(f"[resumen] LLM no disponible: {e}", flush=True)
        return aviso + "\n".join(lineas)
