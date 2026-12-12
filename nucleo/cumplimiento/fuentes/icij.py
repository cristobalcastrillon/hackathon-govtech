"""
ICIJ Offshore Leaks (Panama, Pandora, Paradise Papers…): búsqueda local por nombre.

Datos: CSV oficiales de https://offshoreleaks.icij.org/ guardados en
config.dir_lista("icij") por descargar_icij(). Se consolida
officers → relaciones → entidades offshore → direcciones registradas.

    descargar_icij()          baja el zip oficial y deja los 4 CSV que se usan
    cargar_datos(forzar)      carga en memoria e indexa (una vez por proceso: ~35 s y ~1 GB de RAM)
    necesita_recarga()        True si no hay datos cargados o cambiaron los CSV
    buscar_officers(nombre)   officers que contienen TODAS las palabras del nombre
    construir_resultados(off) vínculos persona → empresa offshore → dirección
    consultar(datos)          contrato de fuente (ver fuentes/base.py)
    estado()                  diagnóstico de la base

Búsqueda por tokens (cumplimiento.nombres): independiente del orden de las
palabras, de tildes, Ñ y puntuación. Si los datos no están descargados o la
consulta no tiene palabras significativas, consultar() devuelve error, nunca
"0 encontrados".
"""
from __future__ import annotations

import ctypes
import gc
import json
import logging
import os
import shutil
import threading
import time
import zipfile
from array import array
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .. import config
from ..nombres import normalizar as _normalizar_tokens, tokens as _tokens_sig, tokens_consulta
from .base import vacio

log = logging.getLogger(__name__)

URL_ZIP = "https://offshoreleaks-data.icij.org/offshoreleaks/csv/full-oldb.LATEST.zip"

# Únicos CSV del zip que se usan (intermediaries y others no se consultan).
ARCHIVOS = {
    "officers": "nodes-officers.csv",
    "entities": "nodes-entities.csv",
    "addresses": "nodes-addresses.csv",
    "relationships": "relationships.csv",
}
_META = "descarga.json"

# Mínimos esperados para considerar la base completa (dataset 2025: 771k officers,
# 814k entidades, 402k direcciones, 3.3M relaciones).
_MIN_OFFICERS = 300_000
_MIN_ENTITIES = 300_000
_MARGEN_DISCO = 200 * 1024 * 1024

MAX_OFFICERS = 10   # personas cuyo detalle se consolida en consultar()
MAX_REGISTROS = 20  # vínculos devueltos en consultar()

_COLS_OFFICER = ["node_id", "name", "countries", "country_codes", "sourceID", "valid_until", "note"]
_COLS_ENTITY = ["node_id", "name", "original_name", "jurisdiction", "jurisdiction_description",
                "company_type", "incorporation_date", "inactivation_date", "struck_off_date",
                "status", "countries", "sourceID"]
_COLS_ADDRESS = ["node_id", "address", "name", "countries", "country_codes"]
_COLS_REL = ["node_id_start", "node_id_end", "rel_type", "link", "status",
             "start_date", "end_date", "sourceID"]

# ── Estado en memoria ────────────────────────────────────────
# Todas las estructuras viven en un único objeto _Datos que se construye completo
# y luego se publica con una sola asignación (las búsquedas en curso siguen usando
# el objeto anterior hasta terminar).
_datos = None                 # type: _Datos | None
_carga_lock = threading.Lock()
_cargado_ts: float = 0.0      # time.time() de la última carga completa
_cargado_mtime: float = 0.0   # mtime máximo de los CSV usados en esa carga
_cargado_dir: str = ""        # carpeta de la que se cargó


class _Datos:
    """Instantánea inmutable de la base ICIJ en memoria."""
    __slots__ = ("off_ids", "off", "vocab", "post_starts", "post_offs", "off_ntok",
                 "ent_ids", "ent", "adr_ids", "adr", "rel_off_ids", "rel",
                 "ea_ent", "ea_adr", "mtime", "stats")


# ── Archivos ─────────────────────────────────────────────────
def directorio() -> Path:
    return config.dir_lista("icij")


def _rutas() -> dict:
    d = directorio()
    return {k: d / v for k, v in ARCHIVOS.items()}


def datos_disponibles() -> bool:
    """Los 4 CSV están descargados."""
    return all(p.is_file() for p in _rutas().values())


def _csv_mtime_max() -> float:
    """mtime más reciente de los 4 CSV (0 si falta alguno)."""
    try:
        return max(p.stat().st_mtime for p in _rutas().values())
    except OSError:
        return 0.0


def necesita_recarga() -> bool:
    """True si no está cargado o si los CSV cambiaron (mtime o carpeta distintos)."""
    if _datos is None:
        return True
    if str(directorio()) != _cargado_dir:
        return True
    m = _csv_mtime_max()
    return m > 0 and m != _cargado_mtime


def mensaje_no_descargada() -> str:
    return (f"Base ICIJ no descargada: ejecuta python -m cumplimiento descargar icij "
            f"(baja ~70 MB y deja ~600 MB de CSV en {directorio()})")


# ── Descarga ─────────────────────────────────────────────────
def _libre(carpeta: Path) -> int:
    return shutil.disk_usage(carpeta).free


def _mb(n: int) -> str:
    return f"{n / 1024 / 1024:,.0f} MB"


def _contar_filas(path: Path) -> int:
    with open(path, "rb") as f:
        return max(0, sum(chunk.count(b"\n") for chunk in iter(lambda: f.read(1 << 20), b"")) - 1)


def _validar_csv(path: Path, columnas: list, minimo: int = 0) -> None:
    """Cabecera con las columnas usadas y, si se pide, un mínimo de filas."""
    with open(path, encoding="utf-8", errors="replace") as f:
        cabecera = [c.strip().strip('"') for c in f.readline().strip().split(",")]
    faltan = [c for c in columnas if c not in cabecera]
    if faltan:
        raise RuntimeError(f"{path.name}: faltan columnas {', '.join(faltan)}")
    if minimo:
        n = _contar_filas(path)
        if n < minimo:
            raise RuntimeError(f"{path.name}: solo {n:,} filas (se esperaban al menos {minimo:,})")


def descargar_icij(url: str = URL_ZIP, timeout: int = 600) -> dict:
    """Descarga el zip oficial de Offshore Leaks y deja en config.dir_lista("icij")
    los 4 CSV que usa la búsqueda. Comprueba antes el espacio en disco (tamaño del zip
    por HEAD y tamaño descomprimido por el índice del zip). Los CSV nuevos se validan
    (columnas y número mínimo de filas) antes de reemplazar los anteriores: si algo
    falla se conservan los que había y se lanza RuntimeError.
    Devuelve {"directorio", "archivos": {nombre: bytes}, "zip_bytes", "publicado", "descargado"}."""
    import requests

    destino = directorio()
    destino.mkdir(parents=True, exist_ok=True)
    tmp = destino / "full-oldb.LATEST.zip.part"
    zip_path = destino / "full-oldb.LATEST.zip"
    temporales: list[Path] = []
    try:
        cab = requests.head(url, allow_redirects=True, timeout=30)
        cab.raise_for_status()
        tam_zip = int(cab.headers.get("content-length") or 0)
        publicado = cab.headers.get("last-modified", "")
        libre = _libre(destino)
        if tam_zip and libre < tam_zip + _MARGEN_DISCO:
            raise RuntimeError(f"Espacio insuficiente para descargar ICIJ: el zip ocupa {_mb(tam_zip)} "
                               f"y hay {_mb(libre)} libres en {destino}")
        log.info("Descargando ICIJ (%s) desde %s", _mb(tam_zip) if tam_zip else "tamaño desconocido", url)

        with requests.get(url, stream=True, timeout=(30, timeout)) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for bloque in r.iter_content(chunk_size=1 << 20):
                    f.write(bloque)
        if tam_zip and tmp.stat().st_size != tam_zip:
            raise RuntimeError(f"Descarga incompleta de ICIJ: {tmp.stat().st_size:,} de {tam_zip:,} bytes")
        os.replace(tmp, zip_path)

        with zipfile.ZipFile(zip_path) as z:
            miembros = {}
            for info in z.infolist():
                nombre = Path(info.filename).name
                if nombre in ARCHIVOS.values() and not info.is_dir():
                    miembros[nombre] = info
            faltan = [n for n in ARCHIVOS.values() if n not in miembros]
            if faltan:
                raise RuntimeError(f"El zip de ICIJ no trae {', '.join(faltan)}")
            necesario = sum(i.file_size for i in miembros.values())
            libre = _libre(destino)
            if libre < necesario + _MARGEN_DISCO:
                raise RuntimeError(f"Espacio insuficiente para descomprimir ICIJ: se necesitan "
                                   f"{_mb(necesario)} y hay {_mb(libre)} libres en {destino}")
            for nombre, info in miembros.items():
                parcial = destino / (nombre + ".nuevo")
                temporales.append(parcial)
                with z.open(info) as src, open(parcial, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)

        _validar_csv(destino / (ARCHIVOS["officers"] + ".nuevo"), _COLS_OFFICER, _MIN_OFFICERS)
        _validar_csv(destino / (ARCHIVOS["entities"] + ".nuevo"), _COLS_ENTITY, _MIN_ENTITIES)
        _validar_csv(destino / (ARCHIVOS["addresses"] + ".nuevo"), _COLS_ADDRESS)
        _validar_csv(destino / (ARCHIVOS["relationships"] + ".nuevo"), _COLS_REL)

        tamanos = {}
        for nombre in ARCHIVOS.values():
            final = destino / nombre
            os.replace(destino / (nombre + ".nuevo"), final)
            tamanos[nombre] = final.stat().st_size
        temporales.clear()
        meta = {"url": url, "publicado": publicado, "zip_bytes": zip_path.stat().st_size,
                "descargado": datetime.now().isoformat(timespec="seconds"), "archivos": tamanos}
        (destino / _META).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        log.info("ICIJ descargado en %s (%s)", destino, _mb(sum(tamanos.values())))
        return {"directorio": str(destino), **meta}
    except Exception as e:
        log.error("Error descargando ICIJ: %s", e)
        if isinstance(e, RuntimeError):
            raise
        raise RuntimeError(f"No se pudo descargar ICIJ: {e}") from e
    finally:
        for p in [tmp, zip_path, *temporales]:
            p.unlink(missing_ok=True)


# ── Carga e índice ───────────────────────────────────────────
def _val(row: dict, *keys) -> str:
    """Primer valor no vacío entre las claves dadas, o 'N/D'."""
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
    """Lee solo las columnas usadas; node ids como int64 y columnas repetitivas como
    category (ahorra mucha RAM frente a dicts de Python)."""
    dtype = {}
    for c in cols:
        if c.startswith("node_id"):
            dtype[c] = "int64"
        elif c in categoricas:
            dtype[c] = "category"
        else:
            dtype[c] = object
    return pd.read_csv(path, usecols=cols, dtype=dtype, keep_default_na=False,
                       na_values=[], low_memory=False)


def _ordenar_por_id(df: pd.DataFrame, col: str = "node_id"):
    df = df.drop_duplicates(subset=[col], keep="first")
    df = df.sort_values(col, kind="stable").reset_index(drop=True)
    return df[col].to_numpy(dtype=np.int64), df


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


def cargar_datos(forzar: bool = False) -> None:
    """Carga los 4 CSV en memoria y construye los índices de búsqueda.

    Sin forzar solo carga si hace falta (necesita_recarga(): no hay datos en memoria,
    cambió la carpeta o se actualizaron los CSV); forzar=True recarga siempre.
    Construye todo nuevo y solo al final reemplaza lo anterior: si la carga falla se
    conservan los datos previos y se lanza la excepción (FileNotFoundError si no
    están descargados).
    """
    global _datos, _cargado_ts, _cargado_mtime, _cargado_dir

    if not forzar and not necesita_recarga():
        return

    with _carga_lock:
        if not forzar and not necesita_recarga():
            return  # otro hilo ya la cargó mientras se esperaba el candado

        carpeta = str(directorio())

        rutas = _rutas()
        faltan = [p.name for p in rutas.values() if not p.is_file()]
        if faltan:
            raise FileNotFoundError(f"{mensaje_no_descargada()} (faltan {', '.join(faltan)})")

        mtime = _csv_mtime_max()
        t0 = time.time()
        log.info("Cargando base ICIJ desde %s (índice por tokens)…", carpeta)
        d = _Datos()
        d.mtime = mtime

        # ── Officers ──
        off = _leer_csv(rutas["officers"], _COLS_OFFICER,
                        categoricas=("countries", "country_codes", "sourceID", "valid_until", "note"))
        d.off_ids, d.off = _ordenar_por_id(off)
        del off
        if len(d.off_ids) < _MIN_OFFICERS:
            raise RuntimeError(f"Base ICIJ incompleta: solo {len(d.off_ids):,} officers")
        d.vocab, d.post_starts, d.post_offs, d.off_ntok = _construir_indice_tokens(d.off["name"].tolist())
        log.info("ICIJ: %s officers | %s palabras en el índice (%.1fs)",
                 f"{len(d.off_ids):,}", f"{len(d.vocab):,}", time.time() - t0)

        # ── Entidades ──
        ent = _leer_csv(rutas["entities"], _COLS_ENTITY,
                        categoricas=("jurisdiction", "jurisdiction_description", "company_type",
                                     "incorporation_date", "inactivation_date", "struck_off_date",
                                     "status", "countries", "sourceID"))
        # original_name suele repetir name: no duplicar el texto en memoria
        same = ent["original_name"].to_numpy() == ent["name"].to_numpy()
        ent.loc[same, "original_name"] = ""
        d.ent_ids, d.ent = _ordenar_por_id(ent)
        del ent, same
        if len(d.ent_ids) < _MIN_ENTITIES:
            raise RuntimeError(f"Base ICIJ incompleta: solo {len(d.ent_ids):,} entidades")
        log.info("ICIJ: %s entidades (%.1fs)", f"{len(d.ent_ids):,}", time.time() - t0)

        # ── Direcciones ──
        adr = _leer_csv(rutas["addresses"], _COLS_ADDRESS, categoricas=("countries", "country_codes"))
        d.adr_ids, d.adr = _ordenar_por_id(adr)
        del adr
        log.info("ICIJ: %s direcciones (%.1fs)", f"{len(d.adr_ids):,}", time.time() - t0)

        # ── Relaciones ──
        rel = _leer_csv(rutas["relationships"], _COLS_REL,
                        categoricas=("rel_type", "link", "status", "start_date", "end_date", "sourceID"))
        log.info("ICIJ: relationships.csv leído, %s filas (%.1fs)", f"{len(rel):,}", time.time() - t0)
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
        log.info("ICIJ: %s officers con vínculos | %s entidades con dirección (%.1fs)",
                 f"{n_off_con_rel:,}", f"{len(np.unique(d.ea_ent)):,}", time.time() - t0)

        # Publicar la nueva instantánea (asignación atómica)
        _datos = d
        _cargado_mtime = mtime
        _cargado_ts = time.time()
        _cargado_dir = carpeta
        del d
        gc.collect()
        try:  # devolver al sistema la memoria liberada por la instantánea anterior
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass
        log.info("Carga ICIJ completada en %.1fs", time.time() - t0)


def descargar_de_memoria() -> None:
    """Libera la base cargada (la próxima consulta la vuelve a cargar)."""
    global _datos, _cargado_dir
    with _carga_lock:
        _datos = None
        _cargado_dir = ""
    gc.collect()


def estado() -> dict:
    """Información de la base (descarga y carga en memoria), para diagnóstico."""
    info = {"directorio": str(directorio()), "descargada": datos_disponibles()}
    meta = directorio() / _META
    if meta.is_file():
        try:
            info["descarga"] = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    d = _datos
    if d is None:
        info["cargado"] = False
        return info
    info.update(cargado=True,
                cargado_en=datetime.fromtimestamp(_cargado_ts).isoformat(timespec="seconds"),
                csv_mtime=datetime.fromtimestamp(_cargado_mtime).isoformat(timespec="seconds"),
                **d.stats)
    return info


def _datos_actuales() -> _Datos:
    d = _datos
    if d is None:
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


# ── Búsqueda ─────────────────────────────────────────────────
def _posiciones_officers(d: _Datos, nombre: str) -> np.ndarray:
    """Posiciones de los officers que contienen todas las palabras significativas del
    nombre, ordenadas de mejor a peor (menos palabras sobrantes primero)."""
    q = tokens_consulta(nombre)
    if not q:
        raise ValueError("El nombre a buscar en ICIJ está vacío o no tiene palabras significativas")

    listas = []
    for t in q:
        code = d.vocab.get(t)
        if code is None:
            return np.empty(0, dtype=np.int32)
        listas.append(d.post_offs[d.post_starts[code]:d.post_starts[code + 1]])
    listas.sort(key=len)
    cand = listas[0]
    for arr in listas[1:]:
        cand = np.intersect1d(cand, arr, assume_unique=True)
        if len(cand) == 0:
            return cand

    extra = d.off_ntok[cand].astype(np.int64) - len(q)
    return cand[np.argsort(extra, kind="stable")]


def buscar_officers(nombre: str, limite: int | None = None) -> list:
    """Officers (dicts con node_id, name, countries, country_codes, sourceID, …) que
    contienen TODAS las palabras significativas del nombre, en cualquier orden y sin
    importar tildes/Ñ/puntuación. Primero los que no tienen palabras de más.
    Lanza ValueError si el nombre no tiene palabras significativas y RuntimeError si
    la base no está cargada."""
    d = _datos_actuales()
    posiciones = _posiciones_officers(d, nombre)
    if limite is not None:
        posiciones = posiciones[:limite]
    resultados = []
    for p in posiciones:
        row = _fila(d.off, int(p))
        row["node_id"] = str(int(d.off_ids[p]))
        resultados.append(row)
    return resultados


def _direccion(adr: dict) -> dict:
    return {
        "direccion_texto": _val(adr, "address", "name"),
        "direccion_paises": _val(adr, "countries"),
        "direccion_codigos": _val(adr, "country_codes"),
    }


_SIN_DIRECCION = {"direccion_texto": "N/D", "direccion_paises": "N/D", "direccion_codigos": "N/D"}


def _direccion_de_entidad(d: _Datos, entity_id: int) -> dict:
    """Dirección registrada de una entidad (vía relaciones entidad → dirección)."""
    i = np.searchsorted(d.ea_ent, entity_id)
    while i < len(d.ea_ent) and d.ea_ent[i] == entity_id:
        p = _posiciones(d.adr_ids, np.array([d.ea_adr[i]], dtype=np.int64))[0]
        if p >= 0:
            return _direccion(_fila(d.adr, int(p)))
        i += 1
    return dict(_SIN_DIRECCION)


def construir_resultados(officer_row: dict, max_vinculos: int = 500) -> list:
    """Para un officer, registros consolidados officer → relación → empresa offshore
    + dirección registrada.

    Si el officer está en la base pero no tiene empresa vinculada (solo dirección o
    vínculo con otro officer) devuelve UN registro con sus datos y empresa "N/D":
    figurar en las filtraciones ya es un hallazgo y no debe reportarse como 0.
    max_vinculos acota el detalle de officers "nominee" con miles de empresas."""
    return _vinculos(_datos_actuales(), officer_row, max_vinculos)


def _vinculos(d: _Datos, officer_row: dict, max_vinculos: int = 500) -> list:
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
                    direccion_officer = _direccion(_fila(d.adr, int(pa)))
            continue  # la relación apunta a un nodo que no es entidad
        if len(results) >= max_vinculos:
            break
        clave = (otro, rel.get("rel_type"), rel.get("link"), rel.get("start_date"), rel.get("end_date"))
        if clave in vistos:
            continue
        vistos.add(clave)
        ent = _fila(d.ent, int(pe))

        results.append({
            # Persona
            "persona_nombre": _val(officer_row, "name"),
            "persona_paises": _val(officer_row, "countries"),
            "persona_fuente": _val(officer_row, "sourceID"),
            # Relación
            "relacion_tipo": _val(rel, "rel_type"),
            "relacion_link": _val(rel, "link"),
            "fecha_inicio": _val(rel, "start_date"),
            "fecha_fin": _val(rel, "end_date"),
            "relacion_estado": _val(rel, "status"),
            # Empresa offshore
            "empresa_nombre": _val(ent, "name"),
            "empresa_nombre_original": _val(ent, "original_name"),
            "empresa_jurisdiccion": _val(ent, "jurisdiction_description", "jurisdiction"),
            "empresa_tipo": _val(ent, "company_type"),
            "empresa_fecha_inc": _val(ent, "incorporation_date"),
            "empresa_fecha_baja": _val(ent, "inactivation_date", "struck_off_date"),
            "empresa_estado": _val(ent, "status"),
            "empresa_paises": _val(ent, "countries"),
            "empresa_fuente": _val(ent, "sourceID"),
            # Dirección registrada
            **_direccion_de_entidad(d, otro),
        })

    if not results:
        results.append({
            "persona_nombre": _val(officer_row, "name"),
            "persona_paises": _val(officer_row, "countries"),
            "persona_fuente": _val(officer_row, "sourceID"),
            "relacion_tipo": "N/D",
            "relacion_link": "Figura en la base ICIJ sin empresa vinculada registrada",
            "fecha_inicio": "N/D",
            "fecha_fin": "N/D",
            "relacion_estado": "N/D",
            "empresa_nombre": "N/D",
            "empresa_nombre_original": "N/D",
            "empresa_jurisdiccion": "N/D",
            "empresa_tipo": "N/D",
            "empresa_fecha_inc": "N/D",
            "empresa_fecha_baja": "N/D",
            "empresa_estado": "N/D",
            "empresa_paises": "N/D",
            "empresa_fuente": _val(officer_row, "sourceID"),
            **(direccion_officer or _SIN_DIRECCION),
        })
    return results


# ── Fuente ───────────────────────────────────────────────────
def consultar(datos: dict) -> dict:
    """Busca el nombre entre los officers de las filtraciones ICIJ y consolida los
    vínculos de las primeras MAX_OFFICERS personas. Las coincidencias son solo por
    nombre (posibles homónimos)."""
    nombre = str(datos.get("nombre") or "").strip()
    if not tokens_consulta(nombre):
        return vacio(error="No se pudo consultar ICIJ: el nombre está vacío o no tiene palabras significativas")
    if _datos is None and not datos_disponibles():
        return vacio(error=mensaje_no_descargada())
    try:
        cargar_datos()
        d = _datos_actuales()  # misma instantánea durante toda la consulta
        posiciones = _posiciones_officers(d, nombre)
        vinculos = []
        for p in posiciones[:MAX_OFFICERS]:
            off = _fila(d.off, int(p))
            off["node_id"] = str(int(d.off_ids[p]))
            vinculos.extend(_vinculos(d, off))
    except Exception as e:
        log.warning("ICIJ: consulta fallida para %r: %s", nombre, e)
        return vacio(error=f"No se pudo consultar ICIJ: {e}")

    if not vinculos:
        return {"encontrados": 0, "registros": [], "personas": 0}
    personas = int(len(posiciones))
    nota = f"{personas} persona(s) con ese nombre en ICIJ"
    if personas > MAX_OFFICERS:
        nota += f" (detalle de las primeras {MAX_OFFICERS})"
    nota += f"; {len(vinculos)} vínculo(s) — coincidencia por nombre, posibles homónimos"
    return {"encontrados": len(vinculos), "registros": vinculos[:MAX_REGISTROS],
            "personas": personas, "solo_nombre": True, "nota": nota}
