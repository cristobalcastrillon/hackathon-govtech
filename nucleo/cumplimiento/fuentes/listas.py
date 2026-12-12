"""
Búsqueda en las listas descargadas: OFAC, ONU, BID, UE (FSF) y DIAN.

Coincidencia por palabras completas sin importar orden, tildes ni puntuación
(cumplimiento.nombres), con un índice invertido que se construye una vez por
versión del archivo. Además:
  · segunda pasada para registros con MENOS nombres que el consultado
    (cliente "JUAN CARLOS PEREZ GOMEZ" vs lista "PEREZ GOMEZ, Juan"), marcados
    para verificación;
  · búsqueda por número de documento (≥ 6 dígitos) en los campos de documentos.
"""
from __future__ import annotations

import logging
import re
import threading
import time
import xml.etree.ElementTree as ET

from .. import config
from .. import nombres as mn
from .base import omitida, vacio

log = logging.getLogger(__name__)

MAX_REGISTROS = 20
_INDICES: dict = {}
_INDICES_LOCK = threading.Lock()


def _txt(v) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return ""
    v = str(v).strip()
    return "" if v in ("-0-", "nan", "NaN") else v


def _indice(clave: str, archivos: list, construir) -> dict:
    """construir(archivos) -> (registros, variantes_por_registro, texto_documentos).
    El índice se reconstruye solo si cambió algún archivo (ruta + fecha)."""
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
        log.info("[%s] índice: %s registros en %.1fs", clave, len(regs), time.time() - t0)
        return hit


def buscar_en_lista(clave: str, archivos: list, construir, nombre: str, documento: str = "",
                    max_res: int = MAX_REGISTROS) -> dict:
    archivos = [f for f in archivos if f.exists()]
    if not archivos:
        return vacio(f"La lista {clave.upper()} no está descargada (ejecuta: python -m cumplimiento "
                     f"descargar {clave})")
    tiene_nombre = bool(mn.tokens_consulta(nombre))
    doc = re.sub(r"\D", "", str(documento or ""))
    if not tiene_nombre and len(doc) < 6:
        return vacio("Nombre vacío o sin palabras significativas")
    ind = _indice(clave, archivos, construir)
    ids = set(ind["idx"].buscar(nombre)) if tiene_nombre else set()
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
    orden = sorted(por_doc) + sorted(ids - por_doc)
    registros = []
    for i in orden[:max_res]:
        r = dict(ind["regs"][i])
        if i in por_doc:
            r["coincide_por"] = "número de documento"
        elif i in incompletos:
            r["coincide_por"] = "nombre (el registro tiene menos nombres que el consultado — verificar)"
        registros.append(r)
    return {"encontrados": len(orden), "registros": registros}


# ── OFAC ──────────────────────────────────────────────────────────
def _construir_ofac(archivos):
    import pandas as pd
    ofac_dir = config.dir_lista("ofac")
    regs, variantes, docs, alias = [], [], [], {}
    for alt in ("ALT.CSV", "CONS_ALT.CSV"):
        f = ofac_dir / alt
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
            obs = _txt(row[11]) if len(row) > 11 else ""
            regs.append({"nombre": nombre, "tipo": _txt(row[2]) if len(row) > 2 else "",
                         "programa": _txt(row[3]) if len(row) > 3 else "",
                         "observaciones": obs[:300],
                         "fuente": "OFAC " + ("Consolidada" if es_cons else "SDN"), "id_ofac": ent})
            variantes.append([nombre] + alias.get((es_cons, ent), []))
            docs.append(obs)
    return regs, variantes, docs


def consultar_ofac(datos: dict) -> dict:
    d = config.dir_lista("ofac")
    return buscar_en_lista("ofac", [d / "SDN.CSV", d / "CONS_PRIM.CSV"], _construir_ofac,
                           datos.get("nombre", ""), datos.get("numero_documento") or datos.get("nit", ""))


# ── ONU ───────────────────────────────────────────────────────────
def _construir_onu(archivos):
    regs, variantes, docs = [], [], []
    raiz = ET.parse(archivos[0]).getroot()
    for tipo, tag_alias, tag_doc in (("INDIVIDUAL", "INDIVIDUAL_ALIAS", "INDIVIDUAL_DOCUMENT"),
                                     ("ENTITY", "ENTITY_ALIAS", None)):
        for n in raiz.iter(tipo):
            nombre = " ".join(_txt(n.findtext(t)) for t in
                              ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME")).strip()
            nombre = re.sub(r"\s+", " ", nombre)
            if not nombre:
                continue
            alias = [_txt(a.findtext("ALIAS_NAME")) for a in n.findall(tag_alias)]
            alias.append(_txt(n.findtext("NAME_ORIGINAL_SCRIPT")))
            nums = [_txt(d.findtext("NUMBER")) for d in n.findall(tag_doc)] if tag_doc else []
            regs.append({"nombre": nombre, "tipo": "Persona" if tipo == "INDIVIDUAL" else "Entidad",
                         "referencia": _txt(n.findtext("REFERENCE_NUMBER")),
                         "lista": _txt(n.findtext("UN_LIST_TYPE")),
                         "fecha_inclusion": _txt(n.findtext("LISTED_ON")),
                         "fuente": "ONU – Lista Consolidada"})
            variantes.append([nombre] + [a for a in alias if a])
            docs.append(" ".join(nums) + " " + _txt(n.findtext("COMMENTS1")))
    return regs, variantes, docs


def consultar_onu(datos: dict) -> dict:
    return buscar_en_lista("onu", [config.dir_lista("onu") / "consolidated_onu.xml"], _construir_onu,
                           datos.get("nombre", ""), datos.get("numero_documento") or datos.get("nit", ""))


# ── BID ───────────────────────────────────────────────────────────
def _construir_bid(archivos):
    import pandas as pd
    df = pd.read_csv(archivos[0], dtype=str, encoding="utf-8-sig", on_bad_lines="skip")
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


def consultar_bid(datos: dict) -> dict:
    return buscar_en_lista("bid", [config.dir_lista("bid") / "sanctioned_firms_individuals_dataset.csv"],
                           _construir_bid, datos.get("nombre", ""))


# ── UE (FSF) ──────────────────────────────────────────────────────
def _construir_ue(archivos):
    import pandas as pd
    df = pd.read_csv(sorted(archivos)[-1], sep=";", dtype=str, encoding="utf-8-sig", on_bad_lines="skip")
    if "Naal_wholename" not in df.columns:
        raise ValueError("el archivo de sanciones UE no tiene la columna 'Naal_wholename'")
    col_doc = next((c for c in df.columns if c.lower() == "iden_number"), None)
    cols = ["Entity_logical_id", "Subject_type", "Naal_programme", "Naal_wholename",
            "Naal_firstname", "Naal_middlename", "Naal_lastname"] + ([col_doc] if col_doc else [])
    por_ent: dict = {}
    for row in df[cols].itertuples(index=False, name=None):
        e = por_ent.get(row[0])
        if e is None:
            e = por_ent[row[0]] = {"nombres": [], "docs": set(), "tipo": _txt(row[1]), "programa": _txt(row[2])}
        for v in (_txt(row[3]), " ".join(x for x in (_txt(row[4]), _txt(row[5]), _txt(row[6])) if x)):
            if v and v not in e["nombres"]:
                e["nombres"].append(v)
        if col_doc and _txt(row[7]):
            e["docs"].add(_txt(row[7]))
    regs, variantes, docs = [], [], []
    for ent, e in por_ent.items():
        if not e["nombres"]:
            continue
        # Se muestra preferiblemente un nombre en alfabeto latino
        visible = max(e["nombres"], key=lambda n: sum(c.isascii() and c.isalpha() for c in n))
        regs.append({"nombre": visible, "tipo": e["tipo"], "programa": e["programa"],
                     "id_ue": _txt(ent), "fuente": "UE – Sanciones financieras (FSF)"})
        variantes.append(e["nombres"])
        docs.append(" ".join(e["docs"]))
    return regs, variantes, docs


def consultar_fsf(datos: dict) -> dict:
    d = config.dir_lista("fsf")
    archivos = sorted(list(d.glob("*.csv")) + list(d.glob("*.CSV")))[-1:] if d.exists() else []
    if not archivos:
        return vacio("La lista FSF no está descargada (ejecuta: python -m cumplimiento descargar fsf)")
    return buscar_en_lista("fsf", archivos, _construir_ue, datos.get("nombre", ""))


def consultar_europol(datos: dict) -> dict:
    # El archivo de "Europol" era la misma lista de sanciones financieras de la UE que FSF.
    return omitida("Es la misma lista de sanciones de la UE que «FSF – Sanciones Financieras UE»")


# ── DIAN ──────────────────────────────────────────────────────────
def _construir_dian(archivos):
    import pandas as pd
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
                     **{k: _txt(v) for k, v in row.items() if k not in (col_nombre, col_nit, "_pagina") and _txt(v)},
                     "fuente": "DIAN – Proveedores ficticios"})
        variantes.append([nombre])
        docs.append(_txt(row.get(col_nit)) if col_nit else "")
    return regs, variantes, docs


def consultar_dian(datos: dict) -> dict:
    d = config.dir_lista("dian")
    archivos = sorted(d.glob("*.xlsx"))[-1:] if d.exists() else []
    if not archivos:
        return vacio("La lista DIAN no está descargada (ejecuta: python -m cumplimiento descargar dian)")
    return buscar_en_lista("dian", archivos, _construir_dian, datos.get("nombre", ""),
                           datos.get("nit") or datos.get("numero_documento", ""))


def version_listas() -> float:
    """Fecha de modificación más reciente de las listas locales (invalida la caché)."""
    mt = 0.0
    raiz = config.listas_dir()
    if raiz.exists():
        for f in raiz.rglob("*"):
            if f.is_file() and not f.name.endswith(".tmp"):
                mt = max(mt, f.stat().st_mtime)
    return mt
