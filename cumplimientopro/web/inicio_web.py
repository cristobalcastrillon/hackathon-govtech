"""Entrada a la aplicación y módulos por grupo: Gobierno territorial, Nación y Proveedores.

`GET /` es la página pública (de venta): qué es Forseti, cifras agregadas y el acceso de cada
grupo. Cada módulo tiene su intranet (`/gobierno`, `/nacion`, `/proveedores`), que pide iniciar
sesión: sin sesión lleva a `/login?modulo=...`. La intranet de Proveedores muestra la empresa del
usuario; la de Gobierno y Nación, su bandeja de trabajo. Las pantallas compartidas (`/cupos`,
`/libro`, `/macheo`) se muestran dentro del módulo desde el que se abren.

`GET /api/inicio` es público a propósito: solo lleva cifras agregadas del presupuesto, los
rubros, los procesos de SECOP II, los proveedores y el libro. Nunca correos, nombres de
personas ni NIT. Si hay sesión, agrega el grupo del usuario y el estado de su postulación.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import threading
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from flask import g, jsonify, make_response, redirect, render_template, request

from backend.services import macheo as mc
from backend.services import proyectos as pr
from backend.services.cupos_libro import GRUPOS

ANONIMO = {"", "desconocido", None}
COOKIE_MODULO = "cumpi_modulo"
RAIZ_REPO = Path(__file__).resolve().parents[2]
RESPALDO_SECOP = RAIZ_REPO / "data" / "demo" / "secop_procesos_sismo.json"

EPICENTRO_SISMO: dict = {
    "nombre": "San José del Palmar",
    "departamento": "Chocó",
    "lat": 4.9708,
    "lon": -76.2286,
    "magnitud": 7.4,
    "fecha": "2026-08-10",
}

ETIQUETAS_RUBRO: dict[str, str] = {
    "VIVIENDA_ALBERGUE": "Vivienda y albergue",
    "EDUCACION": "Educación",
    "SALUD": "Salud y protección",
    "AGUA_SANEAMIENTO": "Agua y saneamiento",
    "VIAS_INFRAESTRUCTURA": "Vías e infraestructura",
    "REACTIVACION_PRODUCTIVA": "Reactivación productiva",
    "SIN_CLASIFICAR": "Otros / Por clasificar",
}

DIVIPOLA_DEPTO: dict[str, str] = {
    "05": "Antioquia",
    "08": "Atlántico",
    "11": "Distrito Capital de Bogotá",
    "13": "Bolívar",
    "15": "Boyacá",
    "17": "Caldas",
    "18": "Caquetá",
    "19": "Cauca",
    "20": "Cesar",
    "23": "Córdoba",
    "25": "Cundinamarca",
    "27": "Chocó",
    "41": "Huila",
    "44": "La Guajira",
    "47": "Magdalena",
    "50": "Meta",
    "52": "Nariño",
    "54": "Norte de Santander",
    "63": "Quindío",
    "66": "Risaralda",
    "68": "Santander",
    "70": "Sucre",
    "73": "Tolima",
    "76": "Valle del Cauca",
    "81": "Arauca",
    "85": "Casanare",
    "86": "Putumayo",
    "88": "San Andrés y Providencia",
    "91": "Amazonas",
    "94": "Guainía",
    "95": "Guaviare",
    "97": "Vaupés",
    "99": "Vichada",
}

_RE_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_VALORES_VACIOS = {"", "no definido", "sin dato", "n/a", "none", "null"}

# Cada módulo: su barra, sus pestañas (clave de página, ruta, título) y lo que se hace en él.
MODULOS: dict[str, dict] = {
    "proveedores": {
        "clave": "proveedores",
        "grupo": "PROVEEDOR",
        "nombre": "Proveedores",
        "quienes": "Empresas (personas jurídicas) que quieren trabajar en la reconstrucción",
        "inicio": "/proveedores",
        "pestanas": [
            ("inicio", "/proveedores", "Mi empresa"),
            ("postulacion", "/postulacion", "Mi postulación"),
            ("macheo", "/macheo", "Proyectos con Match"),
            ("portal", "/portal", "Mis contratos"),
        ],
        "hace": [
            "Postular la empresa con su RUT y su Cámara de Comercio",
            "Pasar la debida diligencia (listas restrictivas, RUES y SECOP II)",
            "Ver los proyectos con Match y postularse",
            "Si gana: subir documentos, reportar el avance por hito y pedir el cierre",
        ],
    },
    "gobierno": {
        "clave": "gobierno",
        "grupo": "GOBIERNO",
        "nombre": "Gobierno territorial",
        "quienes": "Alcaldías y gobernaciones",
        "inicio": "/gobierno",
        "pestanas": [
            ("inicio", "/gobierno", "Mi bandeja"),
            ("estado", "/estado", "Tablero del Estado"),
            ("cupos", "/cupos", "Necesidades y rubros"),
            ("libro", "/libro", "Procesos y actividad"),
            ("ejecucion", "/ejecucion", "Contratos y PMO"),
            ("precios", "/precios", "Precios de referencia"),
        ],
        "hace": [
            "Reportar las necesidades de su territorio por rubro",
            "Proponer el rubro de sus procesos de SECOP II",
            "Adjudicar sus procesos, auditar el avance y pagar lo aprobado",
            "Comparar precios con la Tienda Virtual del Estado antes de comprar o pagar",
        ],
    },
    "nacion": {
        "clave": "nacion",
        "grupo": "NACION",
        "nombre": "Nación",
        "quienes": "UNGRD, Fondo Milagro y entidades nacionales",
        "inicio": "/nacion",
        # La Nación consulta (explorador de la cadena) y solo decide sí o no (pedido de Daniel, 2026-12-13).
        "pestanas": [
            ("inicio", "/nacion", "Explorador de la cadena"),
            ("estado", "/estado", "Tablero del Estado"),
            ("cupos", "/cupos", "Topes por rubro"),
            ("libro", "/libro", "Procesos SECOP II"),
            ("macheo", "/macheo", "Proveedores postulados"),
            ("ejecucion", "/ejecucion", "Contratos y PMO"),
            ("precios", "/precios", "Precios de referencia"),
        ],
        "hace": [
            "Consultar la cadena: cada evento con su hash, quién lo hizo y qué encadena",
            "Abrir el expediente de cada proveedor: RUT, Cámara de Comercio, debida diligencia y proyectos ejecutados",
            "Decir sí o no: avalar postulaciones, facturas y posibles fraccionamientos",
            "Aprobar el recálculo de topes y verificar las necesidades de los territorios",
        ],
    },
}
DE_GRUPO = {m["grupo"]: k for k, m in MODULOS.items()}
PAGINAS_COMPARTIDAS = ("estado", "cupos", "libro", "macheo", "ejecucion", "precios")


def _tiene(clave: str | None, pagina: str) -> bool:
    return clave in MODULOS and any(p == pagina for p, _, _ in MODULOS[clave]["pestanas"])


def modulo_para(pagina: str, grupo: str | None, admin: bool, pedido: str | None, guardado: str | None) -> str:
    """Módulo cuya barra lleva una pantalla compartida: el pedido (?m=, lo ponen las pestañas), el del
    grupo del usuario, el último que abrió o, si ninguno la tiene, Nación (o Proveedores en /macheo
    para quien no es de la Nación). El grupo va antes que el último abierto: una empresa que miró el
    módulo de la Nación sigue viendo sus proyectos en /macheo."""
    for clave in (pedido, DE_GRUPO.get(grupo or ""), guardado):
        if _tiene(clave, pagina):
            return clave
    if pagina == "macheo" and not admin and grupo != "NACION":
        return "proveedores"
    if not _tiene("nacion", pagina):
        return next(clave for clave in MODULOS if _tiene(clave, pagina))
    return "nacion"


def _recordar(resp, clave: str):
    resp.set_cookie(COOKIE_MODULO, clave, max_age=30 * 86400, samesite="Lax", httponly=True, secure=request.is_secure)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def pagina(plantilla: str, clave_pagina: str, yo):
    """Pinta una pantalla compartida dentro de su módulo, con la barra y el título de ese módulo."""
    q = yo()
    clave = modulo_para(clave_pagina, q["grupo"], q["admin"], request.args.get("m"), request.cookies.get(COOKIE_MODULO))
    m = MODULOS[clave]
    titulo = next(t for p, _, t in m["pestanas"] if p == clave_pagina)
    return _recordar(make_response(render_template(plantilla, modulo=m, activo=clave_pagina, titulo=titulo)), clave)


_SOBRAN = {"S.A.S", "SAS", "S.A.S.", "S.A.", "SA", "LTDA", "LTDA.", "E.U.", "DE", "DEL", "LA", "LAS", "LOS", "Y", "&"}


def contratos_del_libro(estado: dict, nit: str | None) -> int:
    """Contratos adjudicados a la empresa: «Mis contratos» solo aparece si hay alguno."""
    if not nit:
        return 0
    return sum(1 for c in (estado.get("contratos") or {}).values() if c.get("nit") == nit)


def _iniciales(nombre: str) -> str:
    """Dos letras para el avatar: «CONTROL & RISK SAS» → «CR»; un correo → su primera letra."""
    base = nombre.split("@")[0].replace(".", " ").replace("_", " ")
    palabras = [w for w in base.split() if w.upper() not in _SOBRAN and w[:1].isalnum()]
    return ("".join(w[0] for w in palabras[:2]) or base[:1] or "?").upper()


def _sin_usuario(d: dict | None) -> dict | None:
    return {k: v for k, v in d.items() if k != "usuario"} if d else None


def _numero_coord(valor, minimo: float, maximo: float) -> float | None:
    if valor is None or isinstance(valor, bool):
        return None
    try:
        num = float(valor)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num < minimo or num > maximo:
        return None
    return num


def _slug(texto: str) -> str:
    plano = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plano.lower()).strip("-") or "municipio"


def _texto_valido(valor: str | None) -> str:
    texto = re.sub(r"\s+", " ", str(valor or "")).strip()
    return "" if texto.lower() in _VALORES_VACIOS else texto


def _limpiar_texto_publico(texto: str | None, max_len: int = 110) -> str:
    limpio = pr.limpiar_descripcion(texto or "", maximo=max(max_len * 2, 240))
    limpio = _RE_EMAIL.sub("[correo omitido]", limpio)
    limpio = re.sub(r"\s+", " ", limpio).strip()
    if len(limpio) > max_len:
        limpio = limpio[: max_len - 1].rstrip(" ,;:-") + "…"
    return limpio


def _rubro_de_proyecto(p: dict) -> str:
    rid = p.get("rubro_id")
    if rid:
        return str(rid)
    if "clasificacion" not in p:
        clas = pr.clasificar(p.get("descripcion") or "", p.get("unspsc"))
        if clas.get("rubro_id"):
            return str(clas["rubro_id"])
    return "SIN_CLASIFICAR"


def _precio_entero(valor) -> int:
    if valor is None or isinstance(valor, bool):
        return 0
    try:
        num = int(round(float(valor)))
        return num if num > 0 else 0
    except (TypeError, ValueError):
        return 0


def datos_mapa(proyectos: list[dict], etiquetas_rubro: dict[str, str] | None = None) -> dict:
    """Agrega los proyectos georreferenciados por municipio para el mapa plano público (0 PII)."""
    etiquetas = dict(ETIQUETAS_RUBRO)
    if etiquetas_rubro:
        for k, v in etiquetas_rubro.items():
            etiquetas.setdefault(k, v)

    grupos: dict[str, dict] = {}
    rubros_proc: Counter = Counter()
    rubros_monto: defaultdict[str, int] = defaultdict(int)
    total_procesos = 0
    total_abiertos = 0
    total_monto = 0

    for p in proyectos:
        lat = _numero_coord(p.get("lat"), -90.0, 90.0)
        lon = _numero_coord(p.get("lon"), -180.0, 180.0)
        if lat is None or lon is None or (lat == 0.0 and lon == 0.0):
            continue

        divipola = re.sub(r"\D", "", str(p.get("municipio_divipola") or ""))
        nombre = _texto_valido(p.get("municipio_nombre")) or _texto_valido(p.get("ciudad"))
        depto = _texto_valido(p.get("departamento"))
        if not depto and len(divipola) >= 2:
            depto = DIVIPOLA_DEPTO.get(divipola[:2], "")
        if not nombre:
            nombre = depto or "Municipio sin nombre"
        if not depto:
            depto = "Sin departamento"

        clave = divipola if len(divipola) == 5 else f"{pr.normalizar(nombre)}|{pr.normalizar(depto)}"
        g = grupos.get(clave)
        if g is None:
            g = {
                "nombre": nombre,
                "departamento": depto,
                "sum_lat": 0.0,
                "sum_lon": 0.0,
                "procesos": 0,
                "abiertos": 0,
                "monto_cop": 0,
                "rubros": Counter(),
                "candidatos": [],
            }
            grupos[clave] = g
        elif g["departamento"] == "Sin departamento" and depto != "Sin departamento":
            g["departamento"] = depto

        abierto = bool(p.get("abierto"))
        precio = _precio_entero(p.get("precio_base"))
        rubro_id = _rubro_de_proyecto(p)

        g["sum_lat"] += lat
        g["sum_lon"] += lon
        g["procesos"] += 1
        g["abiertos"] += int(abierto)
        g["monto_cop"] += precio
        g["rubros"][rubro_id] += 1

        titulo = _limpiar_texto_publico(p.get("descripcion") or p.get("referencia") or "Proceso SECOP II", 110)
        entidad = _limpiar_texto_publico(p.get("entidad") or "Entidad territorial", 120)
        estado = _texto_valido(p.get("estado")) or ("Abierto" if abierto else "Cerrado")
        g["candidatos"].append(
            (
                int(abierto),
                precio,
                str(p.get("proyecto_id") or "")[:64],
                {
                    "id": str(p.get("proyecto_id") or "")[:64],
                    "titulo": titulo,
                    "entidad": entidad,
                    "precio_base": precio,
                    "rubro": rubro_id,
                    "estado": estado[:60],
                },
            )
        )

        total_procesos += 1
        total_abiertos += int(abierto)
        total_monto += precio
        rubros_proc[rubro_id] += 1
        rubros_monto[rubro_id] += precio

    slugs_base = Counter(_slug(g["nombre"]) for g in grupos.values())
    slugs_usados: set[str] = set()
    municipios: list[dict] = []
    deptos_unicos: set[str] = set()

    for g in sorted(grupos.values(), key=lambda x: (-x["procesos"], -x["monto_cop"], x["nombre"])):
        n = g["procesos"]
        base = _slug(g["nombre"])
        slug_id = f"{base}-{_slug(g['departamento'])}" if slugs_base[base] > 1 else base
        if slug_id in slugs_usados:
            i = 2
            while f"{slug_id}-{i}" in slugs_usados:
                i += 1
            slug_id = f"{slug_id}-{i}"
        slugs_usados.add(slug_id)

        rubros_ord = dict(sorted(g["rubros"].items(), key=lambda kv: (kv[0] == "SIN_CLASIFICAR", -kv[1], kv[0])))
        clasificados = [(k, v) for k, v in g["rubros"].items() if k != "SIN_CLASIFICAR"]
        if clasificados:
            rubro_principal = min(clasificados, key=lambda kv: (-kv[1], kv[0]))[0]
        else:
            rubro_principal = "SIN_CLASIFICAR"

        g["candidatos"].sort(key=lambda item: (-item[0], -item[1], item[2]))
        muestra = [item[3] for item in g["candidatos"][:4]]

        if g["departamento"] != "Sin departamento":
            deptos_unicos.add(g["departamento"])

        municipios.append(
            {
                "id": slug_id,
                "nombre": g["nombre"],
                "departamento": g["departamento"],
                "lat": round(g["sum_lat"] / n, 6),
                "lon": round(g["sum_lon"] / n, 6),
                "procesos": n,
                "abiertos": g["abiertos"],
                "monto_cop": g["monto_cop"],
                "rubro_principal": rubro_principal,
                "rubros": rubros_ord,
                "muestra": muestra,
            }
        )

    rubros_totales = [
        {
            "id": rid,
            "nombre": etiquetas.get(rid, rid.replace("_", " ").capitalize()),
            "procesos": count,
            "monto_cop": rubros_monto[rid],
        }
        for rid, count in sorted(
            rubros_proc.items(),
            key=lambda kv: (kv[0] == "SIN_CLASIFICAR", -kv[1], -rubros_monto[kv[0]], kv[0]),
        )
    ]

    return {
        "epicentro": dict(EPICENTRO_SISMO),
        "totales": {
            "municipios": len(municipios),
            "departamentos": len(deptos_unicos),
            "procesos": total_procesos,
            "abiertos": total_abiertos,
            "monto_cop": total_monto,
        },
        "rubros_totales": rubros_totales,
        "municipios": municipios,
    }


def resumen(libro, modelo: mc.Modelo | None = None) -> dict:
    """Cifras del flujo completo, sin datos de personas."""
    v = libro.vista()
    est = libro.estado()
    ev = libro.eventos(limite=1)
    proyectos = list(est["proyectos"].values())

    por_depto: dict[str, dict] = defaultdict(
        lambda: {"n": 0, "abiertos": 0, "precio_base": 0, "GOBIERNO": 0, "NACION": 0}
    )
    abiertos_grupo: Counter = Counter()
    for p in proyectos:
        d = por_depto[p.get("departamento") or "Sin dato"]
        d["n"] += 1
        d["abiertos"] += int(bool(p.get("abierto")))
        d["precio_base"] += p.get("precio_base") or 0
        if p.get("grupo") in ("GOBIERNO", "NACION"):
            d[p["grupo"]] += 1
            abiertos_grupo[p["grupo"]] += int(bool(p.get("abierto")))
    por_grupo = {g: {**x, "abiertos": abiertos_grupo[g]} for g, x in v["proyectos"]["por_grupo"].items()}

    por_tipo_actor: Counter = Counter()
    for a in v["actores"]:
        por_tipo_actor[a["tipo"]] += a["total"]
    reservas = v["asignaciones"]
    nec = v["necesidades"]

    grupos_proyectos = []
    if modelo is not None:
        for g in modelo.grupos:  # miembros = posiciones en modelo.proyectos
            grupos_proyectos.append(
                {
                    "grupo_id": g["grupo_id"],
                    "nombre": g["nombre"],
                    "familia_nombre": g.get("familia_nombre"),
                    "n": g["n"],
                    "abiertos": sum(bool(modelo.proyectos[i].get("abierto")) for i in g["miembros"]),
                }
            )

    return {
        "grupos": GRUPOS,
        "simulado": v["simulado"],
        "presupuesto": {
            **{
                k: v["totales"][k]
                for k in (
                    "total",
                    "general",
                    "dirigido",
                    "necesidad",
                    "obligado",
                    "cobertura_pct",
                    "disponible",
                    "deficit",
                )
            },
            "actores": len(v["actores"]),
            "por_tipo_actor": dict(por_tipo_actor),
        },
        "rubros": [
            {
                "rubro_id": r["rubro_id"],
                "nombre": r["nombre"],
                "necesidad": r["necesidad"],
                "obligado": r["obligado"],
                "cobertura_pct": r["cobertura_pct"],
                "tope": r["vigente"]["tope"],
                "disponible": r["vigente"]["disponible"],
                "estado": r["vigente"]["estado"],
                "puntaje": r["prioridad"]["puntaje"],
                "banda": r["prioridad"]["banda"],
                "proyectos": r["proyectos"],
            }
            for r in v["rubros"]
        ],
        "recalculo": {"sugerido": v["recalculo"]["sugerido"], "motivos": v["recalculo"]["motivos"]},
        "necesidades": {
            "total": len(nec),
            "verificadas": sum(1 for n in nec if n.get("estado") == "VERIFICADA_UNGRD"),
            "pendientes": sum(1 for n in nec if n.get("estado") == "PENDIENTE"),
        },
        "proyectos": {
            "n": v["proyectos"]["n"],
            "abiertos": sum(1 for p in proyectos if p.get("abierto")),
            "precio_base": v["proyectos"]["precio_base"],
            "sin_clasificar": v["proyectos"]["sin_clasificar"],
            "con_reserva": v["proyectos"]["con_reserva"],
            "ultima_sincronizacion": _sin_usuario(v["proyectos"]["ultima_sincronizacion"]),
            "por_grupo": por_grupo,
            "por_departamento": sorted(({"departamento": k, **x} for k, x in por_depto.items()), key=lambda x: -x["n"]),
        },
        "proveedores": v["proveedores"],
        "grupos_proyectos": grupos_proyectos,
        "reservas": {
            "n": len(reservas),
            "monto": sum(a.get("monto") or 0 for a in reservas),
            "por_estado": dict(Counter(a.get("estado") for a in reservas)),
        },
        "libro": {
            "libro": v["libro"],
            "eventos": v["version"],
            "hash_cabeza": (v["hash_cabeza"] or "")[:16],
            "cadena_ok": ev["verificacion"]["ok"],
            "ultimo_evento": ev["eventos"][0]["creado"] if ev["eventos"] else None,
            "por_ledger": ev["conteo_por_ledger"],
            "por_grupo": ev.get("conteo_por_grupo") or {},
        },
        "macheo": {
            "pesos": mc.PARAMETROS["pesos"],
            "umbral": mc.PARAMETROS["umbral_recomendacion"],
            "version_reglas": mc.VERSION_REGLAS,
        },
    }


def agregar_rutas(bp, obtener, yo, usuario_actual, proveedor_actual, servicio) -> None:
    cache: dict = {"firma": None, "datos": None}
    cache_mapa: dict = {"clave": None, "datos": None}
    candado = threading.Lock()

    def cifras() -> dict:
        libro = obtener()
        e = libro.estado()
        firma = e["seq"], e["libro"]
        with candado:
            if cache["firma"] != firma:
                try:
                    modelo = servicio.modelo()
                except Exception:  # noqa: BLE001 - sin grupos de proyectos el panel sigue
                    modelo = None
                cache["datos"], cache["firma"] = resumen(libro, modelo), firma
            return cache["datos"]

    def _tiene_coord(p: dict) -> bool:
        lat = _numero_coord(p.get("lat"), -90.0, 90.0)
        lon = _numero_coord(p.get("lon"), -180.0, 180.0)
        return lat is not None and lon is not None and not (lat == 0.0 and lon == 0.0)

    def _cabeza_libro(libro) -> tuple | None:
        """Firma O(1) del último evento en SQLite para evitar reconstruir todo el libro en cada GET."""
        conectar = getattr(libro, "_conectar", None)
        if not callable(conectar):
            return None
        try:
            with contextlib.closing(conectar()) as conn:
                fila = conn.execute(
                    "SELECT libro, seq, hash FROM cupos_eventos ORDER BY id DESC LIMIT 1"
                ).fetchone()
            if fila is None:
                return None
            return (fila["libro"], fila["seq"], fila["hash"])
        except Exception:  # noqa: BLE001 - fallback seguro a libro.estado()
            return None

    def _firma_respaldo() -> tuple:
        if RESPALDO_SECOP.is_file():
            st = RESPALDO_SECOP.stat()
            return ("respaldo", st.st_mtime_ns, st.st_size)
        return ("vacio", 0, 0)

    def mapa_agregado() -> dict:
        libro = obtener()
        cabeza = _cabeza_libro(libro)
        if cabeza is not None:
            with candado:
                if cache_mapa.get("cabeza") == cabeza and cache_mapa["datos"] is not None:
                    if cache_mapa.get("usa_respaldo"):
                        if cache_mapa.get("firma_respaldo") == _firma_respaldo():
                            base = dict(cache_mapa["datos"])
                            return base
                    else:
                        base = dict(cache_mapa["datos"])
                        return base

        est = libro.estado()
        proyectos_libro = list((est.get("proyectos") or {}).values())
        con_coord = any(_tiene_coord(p) for p in proyectos_libro)
        firma_resp = _firma_respaldo() if not con_coord else None
        if con_coord:
            clave = (len(proyectos_libro), f"{est.get('libro', '')}:{est.get('hash') or est.get('seq', 0)}")
        else:
            clave = (0, f"{firma_resp[0]}:{firma_resp[1]}:{firma_resp[2]}")
        cabeza_actual = (est.get("libro"), est.get("seq"), est.get("hash"))

        with candado:
            if cache_mapa["clave"] != clave:
                if con_coord:
                    fuente = proyectos_libro
                elif RESPALDO_SECOP.is_file():
                    try:
                        crudo = json.loads(RESPALDO_SECOP.read_text(encoding="utf-8"))
                        fuente = crudo.get("proyectos", []) if isinstance(crudo, dict) else []
                    except Exception:  # noqa: BLE001 - respaldo corrupto o ilegible
                        fuente = []
                else:
                    fuente = []
                etiquetas = {
                    rid: (r.get("nombre") or rid)
                    for rid, r in (est.get("rubros") or {}).items()
                    if isinstance(r, dict)
                }
                cache_mapa["datos"] = datos_mapa(fuente, etiquetas_rubro=etiquetas)
                cache_mapa["clave"] = clave
            cache_mapa["cabeza"] = cabeza_actual
            cache_mapa["usa_respaldo"] = not con_coord
            cache_mapa["firma_respaldo"] = firma_resp
            base = dict(cache_mapa["datos"])
        return base

    def contratos_de(nit: str | None) -> int:
        if not nit:
            return 0
        try:
            return contratos_del_libro(obtener().estado(), nit)
        except Exception:  # noqa: BLE001 - la barra nunca debe tumbar la página
            return 0

    @bp.app_context_processor
    def _sesion_en_plantillas():
        """`nav_sesion()` en las plantillas de la barra: quién entró y su grupo (se calcula solo si se usa)."""

        def nav_sesion() -> dict:
            email = usuario_actual()
            if email in ANONIMO:
                return {"autenticado": False, "usuario": None, "grupo": None, "admin": False}
            if "_nav_sesion" in g:  # se pide varias veces por página (barra, chip de la cuenta)
                return g._nav_sesion
            q = yo()
            post = proveedor_actual()  # la empresa del usuario: nombre e iniciales del chip de la cuenta
            empresa = (post.get("razon_social") or "").strip() if post else ""
            g._nav_sesion = {"autenticado": True, "usuario": q["usuario"], "grupo": q["grupo"], "admin": q["admin"],
                             "empresa": empresa or None, "iniciales": _iniciales(empresa or q["usuario"] or ""),
                             "contratos": contratos_de(post.get("nit") if post else None)}
            return g._nav_sesion

        return {"nav_sesion": nav_sesion, "MODULOS": MODULOS, "PAGINAS_COMPARTIDAS": PAGINAS_COMPARTIDAS}

    def _inicio_de(clave: str):
        def vista():
            if usuario_actual() in ANONIMO:  # intranet: primero se inicia sesión en el portal del módulo
                return redirect(f"/login?modulo={clave}")
            m = MODULOS[clave]
            if clave == "nacion":  # la Nación entra al explorador de la cadena (explorador_web)
                html = render_template("explorador.html", modulo=m, activo="inicio", titulo="Explorador de la cadena")
            else:
                html = render_template("modulo.html", modulo=m, activo="inicio", titulo=m["nombre"])
            return _recordar(make_response(html), clave)

        vista.__name__ = f"modulo_{clave}"
        return vista

    for clave, m in MODULOS.items():  # intranet de cada grupo (con sesión)
        bp.add_url_rule(m["inicio"], f"modulo_{clave}", _inicio_de(clave))

    @bp.route("/entrar")
    def entrar():
        """Destino al iniciar sesión: el módulo del grupo; la empresa con la postulación sin enviar, a terminarla.
        `?modulo=` es el portal que se eligió en el login: vale para un administrador o para quien aún no
        tiene grupo; quien tiene grupo entra siempre al suyo."""
        if usuario_actual() in ANONIMO:
            return redirect("/")
        q = yo()
        pedido = request.args.get("modulo")
        clave = DE_GRUPO.get(q["grupo"] or "")
        if pedido in MODULOS and (q["admin"] or not clave):
            clave = pedido
        if clave == "proveedores":
            post = proveedor_actual()
            if post and post.get("estado") in (None, "", "borrador"):
                return redirect("/postulacion")
        return redirect(MODULOS[clave]["inicio"] if clave else "/")

    @bp.route("/api/inicio")
    def api_inicio():
        datos = dict(cifras())
        email = usuario_actual()
        sesion = {"autenticado": email not in ANONIMO, "grupo": None, "admin": False, "empresa": None}
        if sesion["autenticado"]:
            y = yo()
            post = proveedor_actual()
            sesion.update(
                usuario=y["usuario"],
                grupo=y["grupo"],
                admin=y["admin"],
                empresa={"razon_social": post["razon_social"], "estado": post["estado"]} if post else None,
            )
        datos["sesion"] = sesion
        return jsonify(datos)

    @bp.route("/api/inicio/mapa")
    def api_inicio_mapa():
        resp = jsonify(mapa_agregado())
        resp.headers["Cache-Control"] = "no-store"
        return resp
