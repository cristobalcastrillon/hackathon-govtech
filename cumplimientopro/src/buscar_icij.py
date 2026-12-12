import os
import gc
import threading
import time
from array import array
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from llm_client import GenerativeModel
from matcher_nombres import normalizar as _normalizar_tokens, tokens_consulta, tokens as _tokens_sig

# ==============================================================
#  Motor de búsqueda ICIJ – Panama Papers / Pandora Papers
#  Consolida: officers → relationships → entities → addresses
#  Fuente: https://offshoreleaks.icij.org/
#
#  Contrato con web/buscadores.py (no cambiar nombres ni firmas):
#    cargar_datos(forzar=False)   carga en memoria (lanza excepción si falla)
#    buscar_officers(nombre)      -> list[dict]  (cada dict trae "node_id")
#    construir_resultados(officer)-> list[dict]
#    necesita_recarga()           -> bool (solo si cambió el mtime de los CSV)
#    _datos_cargados              -> bool
#
#  Búsqueda: por tokens (matcher_nombres), independiente del orden de las
#  palabras, de tildes, Ñ y puntuación. Un officer coincide si contiene TODAS
#  las palabras significativas de la consulta. Si la consulta no tiene palabras
#  significativas o los datos no están cargados se LANZA excepción (nunca se
#  devuelve "0 encontrados" sin haber buscado).
# ==============================================================

# ── Rutas ────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent / "full-oldb.LATEST"

F_OFFICERS      = BASE_DIR / "nodes-officers.csv"
F_RELATIONSHIPS = BASE_DIR / "relationships.csv"
F_ENTITIES      = BASE_DIR / "nodes-entities.csv"
F_ADDRESSES     = BASE_DIR / "nodes-addresses.csv"

# Mínimos esperados para considerar la base completa (dataset 2025: 771k officers,
# 814k entidades, 402k direcciones, 3.3M relaciones).
_MIN_OFFICERS = 300_000
_MIN_ENTITIES = 300_000

# ── Configuración IA ─────────────────────────────────────────
modelo_ia = GenerativeModel()  # OpenAI GPT-5-nano via llm_client

# ── Estado en memoria ────────────────────────────────────────
# Todas las estructuras viven en un único objeto _Datos que se construye
# completo y luego se publica con una sola asignación (las búsquedas en curso
# siguen usando el objeto anterior hasta terminar).
_datos = None                 # type: _Datos | None
_datos_cargados: bool = False
_carga_lock = threading.Lock()
_cargado_ts: float = 0.0      # time.time() de la última carga completa
_cargado_mtime: float = 0.0   # mtime máximo de los CSV usados en esa carga

_COLS_OFFICER = ["node_id", "name", "countries", "country_codes", "sourceID", "valid_until", "note"]
_COLS_ENTITY = ["node_id", "name", "original_name", "jurisdiction", "jurisdiction_description",
                "company_type", "incorporation_date", "inactivation_date", "struck_off_date",
                "status", "countries", "sourceID"]
_COLS_ADDRESS = ["node_id", "address", "name", "countries", "country_codes"]
_COLS_REL = ["node_id_start", "node_id_end", "rel_type", "link", "status",
             "start_date", "end_date", "sourceID"]


class _Datos:
    """Instantánea inmutable de la base ICIJ en memoria."""
    __slots__ = ("off_ids", "off", "vocab", "post_starts", "post_offs", "off_ntok",
                 "ent_ids", "ent", "adr_ids", "adr", "rel_off_ids", "rel",
                 "ea_ent", "ea_adr", "mtime", "stats")


def _csv_mtime_max() -> float:
    """Retorna el mtime más reciente de los 4 CSVs (0 si falta alguno)."""
    try:
        return max(f.stat().st_mtime for f in [F_OFFICERS, F_RELATIONSHIPS, F_ENTITIES, F_ADDRESSES])
    except Exception:
        return 0.0


def necesita_recarga() -> bool:
    """True si no está cargado o si los CSV cambiaron (mtime distinto al cargado)."""
    if not _datos_cargados:
        return True
    m = _csv_mtime_max()
    return m > 0 and m != _cargado_mtime


def descargar_icij():
    """Descarga/actualiza los CSVs de ICIJ desde el repositorio oficial."""
    import urllib.request
    import zipfile
    BASE_URL = "https://offshoreleaks-data.icij.org/offshoreleaks/csv/full-oldb.LATEST.zip"
    dest_zip = BASE_DIR.parent / "full-oldb.LATEST.zip"
    print("[ICIJ] Descargando datos actualizados desde ICIJ...")
    try:
        urllib.request.urlretrieve(BASE_URL, dest_zip)
        with zipfile.ZipFile(dest_zip, 'r') as z:
            z.extractall(BASE_DIR.parent)
        dest_zip.unlink(missing_ok=True)
        print("[ICIJ] ✅ Descarga completada.")
        return True
    except Exception as e:
        print(f"[ICIJ] ❌ Error descargando: {e}")
        return False


# ──────────────────────────────────────────────────────────────
def normalizar(texto: str) -> str:
    """Compatibilidad: quita tildes y pasa a minúsculas."""
    if not texto or not isinstance(texto, str):
        return ""
    return _normalizar_tokens(texto).lower()


def _val(row: dict, *keys) -> str:
    """Retorna el primer valor no vacío entre las claves dadas, o 'N/D'."""
    for k in keys:
        v = row.get(k, "")
        if v is None:
            continue
        try:
            if pd.isna(v):
                continue
        except (TypeError, ValueError):
            pass
        if str(v).strip():
            return str(v).strip()
    return "N/D"


def _leer_csv(path: Path, cols: list, categoricas: tuple = ()) -> pd.DataFrame:
    """Lee solo las columnas usadas; node ids como int64, columnas repetitivas
    como category (ahorra mucha RAM frente a dicts de Python)."""
    dtype = {}
    for c in cols:
        if c.startswith("node_id"):
            dtype[c] = "int64"
        elif c in categoricas:
            dtype[c] = "category"
        else:
            dtype[c] = object
    df = pd.read_csv(path, usecols=cols, dtype=dtype, keep_default_na=False,
                     na_values=[], low_memory=False)
    return df


def _ordenar_por_id(df: pd.DataFrame, col: str = "node_id"):
    df = df.drop_duplicates(subset=[col], keep="first")
    df = df.sort_values(col, kind="stable").reset_index(drop=True)
    ids = df[col].to_numpy(dtype=np.int64)
    return ids, df


def _posiciones(ids_ordenados: np.ndarray, valores: np.ndarray) -> np.ndarray:
    """Para cada valor, su posición en ids_ordenados o -1 si no está."""
    if len(ids_ordenados) == 0:
        return np.full(len(valores), -1, dtype=np.int64)
    pos = np.searchsorted(ids_ordenados, valores)
    pos_c = np.minimum(pos, len(ids_ordenados) - 1)
    ok = ids_ordenados[pos_c] == valores
    return np.where(ok, pos_c, -1)


def _construir_indice_tokens(nombres) -> tuple:
    """Índice invertido token → posiciones de officers (arrays numpy compactos)."""
    vocab: dict = {}
    codes = array("i")
    offs = array("i")
    ntok = array("H")
    for pos, nombre in enumerate(nombres):
        toks = set(_normalizar_tokens(nombre).split())
        ntok.append(min(len(_tokens_sig(nombre)), 65535))
        for tk in toks:
            c = vocab.get(tk)
            if c is None:
                c = len(vocab)
                vocab[tk] = c
            codes.append(c)
            offs.append(pos)
    codes_np = np.frombuffer(codes, dtype=np.int32).copy()
    offs_np = np.frombuffer(offs, dtype=np.int32).copy()
    del codes, offs
    orden = np.lexsort((offs_np, codes_np))
    codes_np = codes_np[orden]
    offs_np = offs_np[orden]
    starts = np.searchsorted(codes_np, np.arange(len(vocab) + 1, dtype=np.int32)).astype(np.int64)
    del codes_np, orden
    return vocab, starts, offs_np, np.frombuffer(ntok, dtype=np.uint16).copy()


# ──────────────────────────────────────────────────────────────
def cargar_datos(forzar: bool = False):
    """Carga los 4 CSVs del ICIJ en memoria y construye índices de búsqueda.

    - Sin forzar: solo carga si aún no hay datos en memoria.
    - forzar=True: recarga (el hilo de app.py lo llama solo si necesita_recarga(),
      es decir, si cambió el mtime de los CSV).
    Construye todas las estructuras nuevas y solo al final reemplaza las viejas;
    si la carga falla se conservan los datos anteriores y se lanza la excepción.
    """
    global _datos, _datos_cargados, _cargado_ts, _cargado_mtime

    if _datos_cargados and not forzar:
        return

    with _carga_lock:
        if _datos_cargados and not forzar:
            return

        faltan = [str(f) for f in (F_OFFICERS, F_RELATIONSHIPS, F_ENTITIES, F_ADDRESSES) if not f.exists()]
        if faltan:
            raise FileNotFoundError(f"Base ICIJ no disponible: faltan archivos {', '.join(faltan)}")

        mtime = _csv_mtime_max()
        t0 = time.time()
        print("\n  Cargando bases de datos ICIJ (índice por tokens)...", flush=True)
        d = _Datos()
        d.mtime = mtime

        # ── Officers ──────────────────────────────────────────────
        off = _leer_csv(F_OFFICERS, _COLS_OFFICER,
                        categoricas=("countries", "country_codes", "sourceID", "valid_until", "note"))
        d.off_ids, d.off = _ordenar_por_id(off)
        del off
        if len(d.off_ids) < _MIN_OFFICERS:
            raise RuntimeError(f"Base ICIJ incompleta: solo {len(d.off_ids):,} officers")
        d.vocab, d.post_starts, d.post_offs, d.off_ntok = _construir_indice_tokens(d.off["name"].tolist())
        print(f"   ✅ {len(d.off_ids):,} officers | {len(d.vocab):,} palabras índice "
              f"({time.time()-t0:.1f}s)", flush=True)

        # ── Entities ──────────────────────────────────────────────
        ent = _leer_csv(F_ENTITIES, _COLS_ENTITY,
                        categoricas=("jurisdiction", "jurisdiction_description", "company_type",
                                     "incorporation_date", "inactivation_date", "struck_off_date",
                                     "status", "countries", "sourceID"))
        # original_name suele repetir name: no duplicar el string en memoria
        same = ent["original_name"].to_numpy() == ent["name"].to_numpy()
        ent.loc[same, "original_name"] = ""
        d.ent_ids, d.ent = _ordenar_por_id(ent)
        del ent, same
        if len(d.ent_ids) < _MIN_ENTITIES:
            raise RuntimeError(f"Base ICIJ incompleta: solo {len(d.ent_ids):,} entidades")
        print(f"   ✅ {len(d.ent_ids):,} entities ({time.time()-t0:.1f}s)", flush=True)

        # ── Addresses ─────────────────────────────────────────────
        adr = _leer_csv(F_ADDRESSES, _COLS_ADDRESS, categoricas=("countries", "country_codes"))
        d.adr_ids, d.adr = _ordenar_por_id(adr)
        del adr
        print(f"   ✅ {len(d.adr_ids):,} direcciones ({time.time()-t0:.1f}s)", flush=True)

        # ── Relationships ─────────────────────────────────────────
        rel = _leer_csv(F_RELATIONSHIPS, _COLS_REL,
                        categoricas=("rel_type", "link", "status", "start_date", "end_date", "sourceID"))
        print(f"   relationships.csv leído: {len(rel):,} filas ({time.time()-t0:.1f}s)", flush=True)
        ini = rel["node_id_start"].to_numpy()
        fin = rel["node_id_end"].to_numpy()
        ini_es_off = _posiciones(d.off_ids, ini) >= 0
        fin_es_off = _posiciones(d.off_ids, fin) >= 0
        ini_es_ent = _posiciones(d.ent_ids, ini) >= 0

        # Caso 1: officer → X     |  Caso 3: entidad → officer (se invierte)
        r1 = rel[ini_es_off].copy()
        r1["_invertida"] = False
        r3 = rel[ini_es_ent & fin_es_off].copy()
        r3["node_id_start"], r3["node_id_end"] = r3["node_id_end"].to_numpy(), r3["node_id_start"].to_numpy()
        r3["_invertida"] = True
        ro = pd.concat([r1, r3], ignore_index=True)
        del r1, r3
        for c in ("rel_type", "link", "status", "start_date", "end_date", "sourceID"):
            if ro[c].dtype.name != "category":
                ro[c] = ro[c].astype("category")
        ro = ro.drop_duplicates().sort_values("node_id_start", kind="stable").reset_index(drop=True)
        d.rel_off_ids = ro["node_id_start"].to_numpy(dtype=np.int64)
        d.rel = ro
        del ro

        # Caso 2: entidad → dirección
        es_dir = rel["rel_type"].astype(str).str.lower().str.contains("address", na=False).to_numpy()
        m2 = ini_es_ent & es_dir
        ea_ent = ini[m2]
        ea_adr = fin[m2]
        orden = np.argsort(ea_ent, kind="stable")
        d.ea_ent = ea_ent[orden]
        d.ea_adr = ea_adr[orden]
        del rel, ini, fin, ini_es_off, fin_es_off, ini_es_ent, es_dir, m2, ea_ent, ea_adr, orden

        n_off_con_rel = len(np.unique(d.rel_off_ids))
        d.stats = {
            "officers": int(len(d.off_ids)), "entidades": int(len(d.ent_ids)),
            "direcciones": int(len(d.adr_ids)), "relaciones_officer": int(len(d.rel_off_ids)),
            "officers_con_relacion": int(n_off_con_rel), "vocabulario": len(d.vocab),
        }
        print(f"   ✅ Relaciones — {n_off_con_rel:,} officers con vínculos | "
              f"{len(np.unique(d.ea_ent)):,} entidades con dirección ({time.time()-t0:.1f}s total)", flush=True)

        # Publicar la nueva instantánea (asignación atómica)
        _datos = d
        _cargado_mtime = mtime
        _cargado_ts = time.time()
        _datos_cargados = True
        del d
        gc.collect()
        try:  # devolver al sistema la memoria liberada por la instantánea anterior
            import ctypes
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass
        print(f"  ✅ Carga ICIJ completada en {time.time()-t0:.1f}s\n", flush=True)


def estado() -> dict:
    """Información de la base cargada (para diagnóstico)."""
    d = _datos
    if d is None:
        return {"cargado": False}
    return {"cargado": True, "cargado_en": datetime.fromtimestamp(_cargado_ts).isoformat(timespec="seconds"),
            "csv_mtime": datetime.fromtimestamp(_cargado_mtime).isoformat(timespec="seconds"), **d.stats}


def _datos_actuales() -> "_Datos":
    d = _datos
    if d is None or not _datos_cargados:
        raise RuntimeError("La base ICIJ no está cargada en memoria")
    return d


def _fila(df: pd.DataFrame, pos: int) -> dict:
    out = {}
    for c in df.columns:
        v = df[c].iat[pos]
        if v is None or (isinstance(v, float) and np.isnan(v)):
            v = ""
        out[c] = v if isinstance(v, str) else str(v)
    return out


# ──────────────────────────────────────────────────────────────
def buscar_officers(nombre: str) -> list:
    """
    Retorna los officers (dicts con node_id, name, countries, country_codes,
    sourceID, …) que contienen TODAS las palabras significativas del nombre,
    en cualquier orden y sin importar tildes/Ñ/puntuación.
    Orden: primero los que no tienen palabras extra (coincidencia exacta).
    Lanza ValueError si el nombre no tiene palabras significativas y
    RuntimeError si la base no está cargada.
    """
    q = tokens_consulta(nombre)
    if not q:
        raise ValueError("El nombre a buscar en ICIJ está vacío o no tiene palabras significativas")
    d = _datos_actuales()

    listas = []
    for t in q:
        code = d.vocab.get(t)
        if code is None:
            return []
        listas.append(d.post_offs[d.post_starts[code]:d.post_starts[code + 1]])
    listas.sort(key=len)
    cand = listas[0]
    for arr in listas[1:]:
        cand = np.intersect1d(cand, arr, assume_unique=True)
        if len(cand) == 0:
            return []

    # Mejor coincidencia primero: menos palabras sobrantes respecto a la consulta
    extra = d.off_ntok[cand].astype(np.int64) - len(q)
    orden = np.argsort(extra, kind="stable")
    resultados = []
    for p in cand[orden]:
        row = _fila(d.off, int(p))
        row["node_id"] = str(int(d.off_ids[p]))
        resultados.append(row)
    return resultados


def _direccion_de_entidad(d: "_Datos", entity_id: int) -> dict:
    """Busca la dirección registrada de una entidad via relationships."""
    i = np.searchsorted(d.ea_ent, entity_id)
    while i < len(d.ea_ent) and d.ea_ent[i] == entity_id:
        p = _posiciones(d.adr_ids, np.array([d.ea_adr[i]], dtype=np.int64))[0]
        if p >= 0:
            adr = _fila(d.adr, int(p))
            return {
                "direccion_texto":   _val(adr, "address", "name"),
                "direccion_paises":  _val(adr, "countries"),
                "direccion_codigos": _val(adr, "country_codes"),
            }
        i += 1
    return {
        "direccion_texto":   "N/D",
        "direccion_paises":  "N/D",
        "direccion_codigos": "N/D",
    }


def construir_resultados(officer_row: dict, max_vinculos: int = 500) -> list:
    """
    Para un officer, devuelve lista de registros consolidados:
    officer → relación → empresa offshore + dirección registrada.

    Si el officer está en la base pero no tiene ninguna empresa vinculada
    (p.ej. solo dirección o vínculo con otro officer), devuelve UN registro con
    los datos de la persona y empresa "N/D": figurar en las filtraciones ya es
    un hallazgo y no debe reportarse como 0 resultados.
    max_vinculos limita el detalle para officers "nominee" con miles de
    empresas (el conteo mostrado queda acotado, nunca en 0).
    """
    d = _datos_actuales()
    nid_txt = str(officer_row.get("node_id", "")).strip()
    if not nid_txt.isdigit():
        raise ValueError(f"Registro ICIJ sin node_id válido: {officer_row.get('name', '')!r}")
    nid = int(nid_txt)

    results = []
    vistos = set()
    i0 = int(np.searchsorted(d.rel_off_ids, nid, side="left"))
    i1 = int(np.searchsorted(d.rel_off_ids, nid, side="right"))
    direccion_officer = None
    for i in range(i0, i1):
        rel = _fila(d.rel, i)
        otro = int(d.rel["node_id_end"].iat[i])
        pe = _posiciones(d.ent_ids, np.array([otro], dtype=np.int64))[0]
        if pe < 0:
            if direccion_officer is None and "address" in rel.get("rel_type", "").lower():
                pa = _posiciones(d.adr_ids, np.array([otro], dtype=np.int64))[0]
                if pa >= 0:
                    a = _fila(d.adr, int(pa))
                    direccion_officer = {
                        "direccion_texto":   _val(a, "address", "name"),
                        "direccion_paises":  _val(a, "countries"),
                        "direccion_codigos": _val(a, "country_codes"),
                    }
            continue  # la relación apunta a un nodo que no es entidad
        if len(results) >= max_vinculos:
            break
        clave = (otro, rel.get("rel_type"), rel.get("link"), rel.get("start_date"), rel.get("end_date"))
        if clave in vistos:
            continue
        vistos.add(clave)
        ent = _fila(d.ent, int(pe))
        dir_info = _direccion_de_entidad(d, otro)

        results.append({
            # Persona
            "persona_nombre":  _val(officer_row, "name"),
            "persona_paises":  _val(officer_row, "countries"),
            "persona_fuente":  _val(officer_row, "sourceID"),
            # Relación
            "relacion_tipo":   _val(rel, "rel_type"),
            "relacion_link":   _val(rel, "link"),
            "fecha_inicio":    _val(rel, "start_date"),
            "fecha_fin":       _val(rel, "end_date"),
            "relacion_estado": _val(rel, "status"),
            # Empresa offshore
            "empresa_nombre":         _val(ent, "name"),
            "empresa_nombre_original":_val(ent, "original_name"),
            "empresa_jurisdiccion":   _val(ent, "jurisdiction_description", "jurisdiction"),
            "empresa_tipo":           _val(ent, "company_type"),
            "empresa_fecha_inc":      _val(ent, "incorporation_date"),
            "empresa_fecha_baja":     _val(ent, "inactivation_date", "struck_off_date"),
            "empresa_estado":         _val(ent, "status"),
            "empresa_paises":         _val(ent, "countries"),
            "empresa_fuente":         _val(ent, "sourceID"),
            # Dirección registrada
            **dir_info,
        })

    if not results:
        sin_dir = {"direccion_texto": "N/D", "direccion_paises": "N/D", "direccion_codigos": "N/D"}
        results.append({
            "persona_nombre":  _val(officer_row, "name"),
            "persona_paises":  _val(officer_row, "countries"),
            "persona_fuente":  _val(officer_row, "sourceID"),
            "relacion_tipo":   "N/D",
            "relacion_link":   "Figura en la base ICIJ sin empresa vinculada registrada",
            "fecha_inicio":    "N/D",
            "fecha_fin":       "N/D",
            "relacion_estado": "N/D",
            "empresa_nombre":         "N/D",
            "empresa_nombre_original":"N/D",
            "empresa_jurisdiccion":   "N/D",
            "empresa_tipo":           "N/D",
            "empresa_fecha_inc":      "N/D",
            "empresa_fecha_baja":     "N/D",
            "empresa_estado":         "N/D",
            "empresa_paises":         "N/D",
            "empresa_fuente":         _val(officer_row, "sourceID"),
            **(direccion_officer or sin_dir),
        })

    return results


# ──────────────────────────────────────────────────────────────
def analizar_con_gemini(resultados: list, nombre_buscado: str) -> str:
    """Usa el LLM para resumir y calificar el riesgo de los registros encontrados."""
    if not resultados:
        return "Sin registros para analizar."

    detalle = []
    for i, r in enumerate(resultados[:15], 1):
        detalle.append(
            f"[{i}] Persona: {r['persona_nombre']} ({r['persona_paises']}) | "
            f"Rol: {r['relacion_link']} ({r['relacion_tipo']}) | "
            f"Empresa: {r['empresa_nombre']} | "
            f"Jurisdicción: {r['empresa_jurisdiccion']} | "
            f"Constituida: {r['empresa_fecha_inc']} | "
            f"Estado: {r['empresa_estado']} | "
            f"Dirección: {r['direccion_texto'][:80]} | "
            f"Fuente: {r['empresa_fuente']}"
        )

    prompt = f"""Eres el motor de análisis de riesgo de cumplimiento corporativo de una entidad financiera latinoamericana.
Analiza los siguientes registros del ICIJ (Panama Papers, Pandora Papers, etc.) para la búsqueda de «{nombre_buscado}»:

{chr(10).join(detalle)}

Entrega en español:
1. **RESUMEN**: ¿Qué tipo de vínculos offshore tiene esta persona/entidad? (máx 3 líneas)
2. **JURISDICCIONES DE RIESGO**: Lista los paraísos fiscales identificados.
3. **ROL EN LAS ESTRUCTURAS**: ¿Es director, accionista, beneficiario final, otro?
4. **NIVEL DE RIESGO**: BAJO / MEDIO / ALTO / MUY ALTO – con justificación en máx 2 líneas.
5. **RECOMENDACIÓN**: Acción sugerida para el oficial de cumplimiento (máx 2 líneas).

Sé conciso y directo. Si hay múltiples personas con el mismo nombre, indica que se requiere validación adicional."""

    try:
        resp = modelo_ia.generate_content(prompt)
        return resp.text
    except Exception as e:
        return f"Error al consultar el modelo de IA: {e}"


# ──────────────────────────────────────────────────────────────
def sep(char="─", n=68): print(char * n)


def imprimir_tabla(resultados: list, max_registros: int = 20):
    """Imprime los resultados en formato de tabla legible en terminal."""
    total = len(resultados)
    mostrar = resultados[:max_registros]

    for i, r in enumerate(mostrar, 1):
        sep()
        print(f"  [{i}/{total}]  {r['persona_nombre']}  |  {r['persona_paises']}")
        print(f"  Fuente datos:   {r['empresa_fuente']}")
        sep("·")
        print(f"  Relación:       {r['relacion_tipo']}  |  Link: {r['relacion_link']}")
        print(f"  Vigencia:       {r['fecha_inicio']} → {r['fecha_fin']}")
        if r["relacion_estado"] != "N/D":
            print(f"  Estado rel.:    {r['relacion_estado']}")

        sep("·")
        print(f"  Empresa:        {r['empresa_nombre']}")
        if r["empresa_nombre_original"] != "N/D":
            print(f"  Nombre orig.:   {r['empresa_nombre_original']}")
        print(f"  Jurisdicción:   {r['empresa_jurisdiccion']}")
        if r["empresa_tipo"] != "N/D":
            print(f"  Tipo empresa:   {r['empresa_tipo']}")
        print(f"  Constituida:    {r['empresa_fecha_inc']}  |  Estado: {r['empresa_estado']}")
        if r["empresa_fecha_baja"] != "N/D":
            print(f"  Dada de baja:   {r['empresa_fecha_baja']}")
        print(f"  País entidad:   {r['empresa_paises']}")

        sep("·")
        print(f"  Dirección reg.: {r['direccion_texto']}")
        print(f"  País dirección: {r['direccion_paises']}")
        print()

    if total > max_registros:
        print(f"  (Mostrando {max_registros} de {total} registros totales)\n")


# ──────────────────────────────────────────────────────────────
def main():
    print("\n" + "═" * 68)
    print("   MOTOR DE BÚSQUEDA ICIJ – OFFSHORE LEAKS")
    print("   Panama Papers | Pandora Papers | Paradise Papers | más")
    print(f"   {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("═" * 68 + "\n")

    try:
        cargar_datos()
    except FileNotFoundError as e:
        print(f"\n  ❌ Archivo no encontrado: {e}")
        print(f"     Verifica que los CSVs estén en: {BASE_DIR}\n")
        return
    except Exception as e:
        print(f"\n  ❌ Error al cargar datos: {e}\n")
        return

    while True:
        sep("═")
        nombre = input("  Nombre a buscar (persona u organización): ").strip()

        if not nombre:
            print("  ⚠️  El nombre es obligatorio.")
            if input("  ¿Reintentar? (s/n): ").strip().lower() != "s":
                break
            continue

        print(f"\n  Buscando «{nombre}» en registros ICIJ...\n")

        try:
            officers_encontrados = buscar_officers(nombre)
        except Exception as e:
            print(f"  ❌ No se pudo buscar: {e}\n")
            continue

        if not officers_encontrados:
            sep("═")
            print(f"\n  ✅ RESULTADO: «{nombre}» NO aparece en los registros")
            print("     de officers/directores de las filtraciones ICIJ.\n")
        else:
            todos_resultados = []
            for off in officers_encontrados[:10]:
                todos_resultados.extend(construir_resultados(off))

            sep("═")
            print(f"\n  ⚠️  ALERTA – {len(officers_encontrados)} persona(s) encontrada(s) | "
                  f"{len(todos_resultados)} vínculo(s) (primeras 10 personas)\n")
            imprimir_tabla(todos_resultados)

            sep("═")
            print("  ANÁLISIS DE RIESGO (IA):")
            sep()
            analisis = analizar_con_gemini(todos_resultados, nombre)
            for linea in analisis.split("\n"):
                print(f"  {linea}")
            print()

        sep("═")
        if input("  ¿Realizar otra consulta? (s/n): ").strip().lower() != "s":
            print("\n  ¡Hasta luego!\n")
            break


if __name__ == "__main__":
    main()
