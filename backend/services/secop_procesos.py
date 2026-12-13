"""Descarga de los procesos de SECOP II del sismo y armado del archivo de proyectos.

Fuente: SECOP II - Procesos de Contratación (datos.gov.co, `p6dx-8zbt`) y DIVIPOLA
(`pqwj-3fi4`) para el código de municipio. Lo usan `scripts/descargar_procesos_secop.py`
(para el archivo de la demo, que va a git) y el botón «Actualizar desde SECOP II» de
`/libro`, que guarda su copia fuera de git y sincroniza el libro.

Datos personales: solo se piden a SECOP las columnas del proceso. No se descargan nombre
del procedimiento (a veces es el nombre del contratista), proveedor adjudicado ni
adjudicador. Se excluyen los contratos de servicios profesionales o de apoyo a la gestión
y se ocultan los números largos de las descripciones.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.services import proyectos as pr

URL_PROCESOS = "https://www.datos.gov.co/resource/p6dx-8zbt.json"
URL_DIVIPOLA = "https://www.datos.gov.co/resource/pqwj-3fi4.json"
HORA_COLOMBIA = timezone(timedelta(hours=-5))
PAGINA = 1000

# Departamentos afectados, con el nombre exacto que usa p6dx-8zbt. Los códigos salen de los
# territorios prioritarios del diagnóstico; se verifica al arrancar que coincidan.
DEPARTAMENTOS_SECOP = {
    "27": "Chocó",
    "76": "Valle del Cauca",
    "66": "Risaralda",
    "17": "Caldas",
    "63": "Quindío",
}
COLUMNAS = [
    "id_del_proceso",
    "referencia_del_proceso",
    "entidad",
    "nit_entidad",
    "ordenentidad",
    "departamento_entidad",
    "ciudad_entidad",
    "descripci_n_del_procedimiento",
    "fase",
    "fecha_de_publicacion_del",
    "fecha_de_ultima_publicaci",
    "precio_base",
    "modalidad_de_contratacion",
    "tipo_de_contrato",
    "codigo_principal_de_categoria",
    "estado_del_procedimiento",
    "estado_de_apertura_del_proceso",
    "adjudicado",
    "valor_total_adjudicacion",
    "conteo_de_respuestas_a_ofertas",
    "proveedores_unicos_con",
    "urlproceso",
]
NO_SON_PROYECTOS = {"SOLICITUD DE INFORMACION A LOS PROVEEDORES"}


INTENTOS = 3
ESPERA_RED = 60  # segundos por consulta; con 3 intentos la peor descarga cabe en el timeout de gunicorn (300 s)


def _get(url: str, params: dict) -> list:
    consulta = url + "?" + urllib.parse.urlencode(params)
    for intento in range(INTENTOS):
        try:
            with urllib.request.urlopen(consulta, timeout=ESPERA_RED) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # red inestable o límite de datos.gov.co
            if intento == INTENTOS - 1:
                raise ErrorDescarga(f"datos.gov.co no respondió: {e}") from e
            print(f"  reintento {intento + 1} ({e})", file=sys.stderr)
            time.sleep(3 * (intento + 1))
    return []


def _entero(valor) -> int:
    try:
        return int(float(valor or 0))
    except (TypeError, ValueError):
        return 0


def _fecha(valor: str | None) -> str | None:
    if not valor:
        return None
    try:
        return datetime.fromisoformat(valor[:19]).replace(tzinfo=HORA_COLOMBIA).isoformat()
    except ValueError:
        return None


def _url(valor) -> str | None:
    if isinstance(valor, dict):
        return valor.get("url")
    return valor or None


class ErrorDescarga(Exception):
    """SECOP II o DIVIPOLA no respondieron, o los datos base no cuadran con el filtro."""


def departamentos_del_diagnostico(ruta_diagnostico: str | Path) -> dict[str, str]:
    diag = json.loads(Path(ruta_diagnostico).read_text(encoding="utf-8"))
    codigos = {t["divipola"][:2] for t in diag["territorios_prioritarios"] if t["divipola"] != "00000"}
    if codigos != set(DEPARTAMENTOS_SECOP):
        raise ErrorDescarga(f"Los departamentos del diagnóstico ({sorted(codigos)}) no coinciden con el filtro")
    return DEPARTAMENTOS_SECOP


def indice_divipola(filas: list[dict]) -> tuple[dict, dict]:
    por_depto, por_nombre = {}, {}
    for f in filas:
        codigo = str(f.get("idmupio", "")).zfill(5)
        nombre = pr.normalizar(f.get("nommpio"))
        dato = {
            "divipola": codigo,
            "nombre": f.get("nommpio"),
            "lat": float(f["mpiolatitud"]) if f.get("mpiolatitud") else None,
            "lon": float(f["mpiolongitud"]) if f.get("mpiolongitud") else None,
        }
        por_depto[(codigo[:2], nombre)] = dato
        por_nombre.setdefault(nombre, []).append(dato)
    return por_depto, por_nombre


def _buscar(nombre: str, depto: str | None, por_depto: dict, por_nombre: dict) -> dict | None:
    if depto and (depto, nombre) in por_depto:
        return por_depto[(depto, nombre)]
    candidatos = por_nombre.get(nombre, [])
    return candidatos[0] if len(candidatos) == 1 else None


def ubicar(ciudad, departamento, descripcion, por_depto: dict, por_nombre: dict) -> tuple[dict | None, str | None]:
    """Municipio por la ciudad de la entidad o, si no la hay, por 'municipio de X' en la descripción."""
    depto = next((c for c, n in DEPARTAMENTOS_SECOP.items() if pr.normalizar(n) == pr.normalizar(departamento)), None)
    nombre = pr.normalizar(ciudad)
    if nombre and nombre not in ("NO DEFINIDO", "NO APLICA"):
        lugar = _buscar(nombre, depto, por_depto, por_nombre)
        if lugar:
            return lugar, "ciudad_entidad"
    for candidato in pr.municipios_mencionados(descripcion):
        lugar = _buscar(candidato, depto, por_depto, por_nombre)
        if lugar:
            return lugar, "descripcion"
    return None, None


def descargar_procesos(desde: str, afectados: dict[str, str]) -> list[dict]:
    desc = "upper(descripci_n_del_procedimiento)"
    directa = " OR ".join(f"{desc} like '%{p}%'" for p in ("SISMO", "TERREMOTO", "SÍSMICO"))
    probable = " OR ".join(f"{desc} like '%{p}%'" for p in ("CALAMIDAD", "URGENCIA MANIFIESTA", "DAMNIFICAD"))
    deptos = ",".join(f"'{n}'" for n in afectados.values())
    where = (
        f"fecha_de_publicacion_del >= '{desde}T00:00:00' AND "
        f"(({directa}) OR (departamento_entidad in ({deptos}) AND ({probable})))"
    )
    filas, offset = [], 0
    while True:
        pagina = _get(
            URL_PROCESOS,
            {
                "$select": ",".join(COLUMNAS),
                "$where": where,
                "$order": "id_del_proceso",
                "$limit": PAGINA,
                "$offset": offset,
            },
        )
        filas.extend(pagina)
        print(f"  procesos de SECOP II: {len(filas)}", file=sys.stderr)
        if len(pagina) < PAGINA:
            return filas
        offset += PAGINA


def armar_proyectos(crudos: list[dict], afectados: dict[str, str], por_depto, por_nombre) -> tuple[list, dict]:
    nombres_afectados = set(afectados.values())
    conteo = {"descargados": len(crudos), "sin_relacion": 0, "personales": 0, "no_son_proyectos": 0, "duplicados": 0}
    elegidos: dict[str, dict] = {}
    for f in crudos:
        descripcion = pr.limpiar_descripcion(f.get("descripci_n_del_procedimiento"))
        relacion = pr.relacion_sismo(descripcion, f.get("departamento_entidad"), nombres_afectados)
        if not relacion:
            conteo["sin_relacion"] += 1
            continue
        if pr.es_contrato_personal(descripcion, f.get("tipo_de_contrato")):
            conteo["personales"] += 1
            continue
        if pr.normalizar(f.get("modalidad_de_contratacion")) in NO_SON_PROYECTOS:
            conteo["no_son_proyectos"] += 1
            continue
        pid = f["id_del_proceso"]
        if pid in elegidos:
            conteo["duplicados"] += 1
            if (f.get("fecha_de_ultima_publicaci") or "") <= elegidos[pid]["_ultima"]:
                continue
        lugar, fuente_lugar = ubicar(
            f.get("ciudad_entidad"), f.get("departamento_entidad"), descripcion, por_depto, por_nombre
        )
        elegidos[pid] = {
            "_ultima": f.get("fecha_de_ultima_publicaci") or "",
            "proyecto_id": pid,
            "referencia": f.get("referencia_del_proceso"),
            "entidad": f.get("entidad"),
            "entidad_nit": f.get("nit_entidad"),
            "entidad_orden": f.get("ordenentidad"),
            "departamento": f.get("departamento_entidad"),
            "ciudad": f.get("ciudad_entidad"),
            "municipio_divipola": lugar["divipola"] if lugar else None,
            "municipio_nombre": lugar["nombre"] if lugar else None,
            "lat": lugar["lat"] if lugar else None,
            "lon": lugar["lon"] if lugar else None,
            "ubicacion_segun": fuente_lugar,
            "descripcion": descripcion,
            "relacion_sismo": relacion,
            "fecha_publicacion": _fecha(f.get("fecha_de_publicacion_del")),
            "fecha_ultima_publicacion": _fecha(f.get("fecha_de_ultima_publicaci")),
            "precio_base": _entero(f.get("precio_base")),
            "modalidad": f.get("modalidad_de_contratacion"),
            "tipo_contrato": f.get("tipo_de_contrato"),
            "unspsc": (f.get("codigo_principal_de_categoria") or "").replace("V1.", "") or None,
            "fase": f.get("fase"),
            "estado": f.get("estado_del_procedimiento"),
            "abierto": (f.get("estado_de_apertura_del_proceso") or "").lower() == "abierto",
            "adjudicado": (f.get("adjudicado") or "").lower() in ("si", "sí"),
            "valor_adjudicado": _entero(f.get("valor_total_adjudicacion")),
            "respuestas": _entero(f.get("conteo_de_respuestas_a_ofertas")),
            "proveedores_unicos": _entero(f.get("proveedores_unicos_con")),
            "url": _url(f.get("urlproceso")),
        }
    proyectos = [{k: v for k, v in p.items() if k != "_ultima"} for p in elegidos.values()]
    proyectos.sort(key=lambda p: (-p["precio_base"], p["proyecto_id"]))
    conteo["proyectos"] = len(proyectos)
    return proyectos, conteo


def descargar(
    ruta_diagnostico: str | Path, desde: str = "2026-08-10", carpeta_crudos: str | Path | None = None
) -> dict:
    """Baja SECOP II y DIVIPOLA y devuelve el archivo de proyectos (sin escribirlo)."""
    afectados = departamentos_del_diagnostico(ruta_diagnostico)
    divipola = _get(URL_DIVIPOLA, {"$limit": 5000})
    por_depto, por_nombre = indice_divipola(divipola)
    crudos = descargar_procesos(desde, afectados)
    if not crudos:
        raise ErrorDescarga("SECOP II no devolvió procesos: no se cambia nada")
    texto_crudo = json.dumps(crudos, ensure_ascii=False, sort_keys=True)
    if carpeta_crudos:
        carpeta = Path(carpeta_crudos)
        carpeta.mkdir(parents=True, exist_ok=True)
        (carpeta / "divipola_municipios.json").write_text(json.dumps(divipola, ensure_ascii=False), encoding="utf-8")
        (carpeta / "secop_procesos_sismo_crudo.json").write_text(texto_crudo, encoding="utf-8")

    proyectos, conteo = armar_proyectos(crudos, afectados, por_depto, por_nombre)
    conteo["con_municipio"] = sum(1 for p in proyectos if p["municipio_divipola"])
    conteo["por_relacion"] = {
        r: sum(1 for p in proyectos if p["relacion_sismo"] == r) for r in (pr.DIRECTA, pr.PROBABLE)
    }
    return {
        "simulado": False,
        "fuente": {
            "dataset": "SECOP II - Procesos de Contratación (p6dx-8zbt)",
            "url": URL_PROCESOS,
            "divipola": URL_DIVIPOLA,
            "descargado": datetime.now(HORA_COLOMBIA).isoformat(timespec="seconds"),
            "desde": desde,
            "sha256_crudo": hashlib.sha256(texto_crudo.encode("utf-8")).hexdigest(),
        },
        "filtro": {
            "version_reglas": pr.VERSION_REGLAS,
            "departamentos_afectados": afectados,
            "criterio": (
                "Descripción que nombra el sismo o terremoto (DIRECTA), o calamidad pública, urgencia "
                "manifiesta o damnificados en un departamento afectado (PROBABLE). Se excluyen servicios "
                "profesionales o de apoyo a la gestión y solicitudes de información."
            ),
        },
        "conteo": conteo,
        "proyectos": proyectos,
    }


def escribir(datos: dict, ruta: str | Path) -> Path:
    """Escribe el archivo con un proyecto por línea (diffs pequeños entre descargas), sin dejarlo a medias."""
    datos = dict(datos)
    lista = datos.pop("proyectos")
    cabeza = json.dumps(datos, ensure_ascii=False, indent=1)[:-2]
    lineas = ",\n".join("  " + json.dumps(p, ensure_ascii=False, sort_keys=True) for p in lista)
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(ruta.suffix + ".tmp")
    temporal.write_text(f'{cabeza},\n "proyectos": [\n{lineas}\n ]\n}}\n', encoding="utf-8")
    temporal.replace(ruta)
    return ruta
