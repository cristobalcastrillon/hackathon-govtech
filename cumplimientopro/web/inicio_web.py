"""Panel de inicio: el flujo del gasto del sismo visto por Gobierno, Nación o Proveedores.

`GET /api/inicio` es público a propósito: solo lleva cifras agregadas del presupuesto, los
rubros, los procesos de SECOP II, los proveedores y el libro. Nunca correos, nombres de
personas ni NIT. Si hay sesión, agrega el grupo del usuario y el estado de su postulación.
"""

from __future__ import annotations

import threading
from collections import Counter, defaultdict

from flask import jsonify

from backend.services import macheo as mc
from backend.services.cupos_libro import GRUPOS

ANONIMO = {"", "desconocido", None}


def _sin_usuario(d: dict | None) -> dict | None:
    return {k: v for k, v in d.items() if k != "usuario"} if d else None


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
        },
        "macheo": {
            "pesos": mc.PARAMETROS["pesos"],
            "umbral": mc.PARAMETROS["umbral_recomendacion"],
            "version_reglas": mc.VERSION_REGLAS,
        },
    }


def agregar_rutas(bp, obtener, yo, usuario_actual, proveedor_actual, servicio) -> None:
    cache: dict = {"firma": None, "datos": None}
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
