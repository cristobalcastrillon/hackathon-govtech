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

import threading
from collections import Counter, defaultdict

from flask import jsonify, make_response, redirect, render_template, request

from backend.services import macheo as mc
from backend.services.cupos_libro import GRUPOS

ANONIMO = {"", "desconocido", None}
COOKIE_MODULO = "cumpi_modulo"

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
        "pestanas": [
            ("inicio", "/nacion", "Mi bandeja"),
            ("estado", "/estado", "Tablero del Estado"),
            ("cupos", "/cupos", "Topes por rubro"),
            ("libro", "/libro", "Actividad"),
            ("macheo", "/macheo", "Proveedores postulados"),
            ("ejecucion", "/ejecucion", "Contratos y PMO"),
            ("precios", "/precios", "Precios de referencia"),
        ],
        "hace": [
            "Registrar aportes y aprobar los topes por rubro",
            "Verificar las necesidades que reportan los territorios",
            "Revisar la debida diligencia de los proveedores",
            "Seguir la ejecución de los contratos: avance, pagos y alertas",
            "Avalar o rechazar las facturas con alerta de sobrecosto",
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

    @bp.app_context_processor
    def _sesion_en_plantillas():
        """`nav_sesion()` en las plantillas de la barra: quién entró y su grupo (se calcula solo si se usa)."""

        def nav_sesion() -> dict:
            email = usuario_actual()
            if email in ANONIMO:
                return {"autenticado": False, "usuario": None, "grupo": None, "admin": False}
            q = yo()
            return {"autenticado": True, "usuario": q["usuario"], "grupo": q["grupo"], "admin": q["admin"]}

        return {"nav_sesion": nav_sesion, "MODULOS": MODULOS, "PAGINAS_COMPARTIDAS": PAGINAS_COMPARTIDAS}

    def _inicio_de(clave: str):
        def vista():
            if usuario_actual() in ANONIMO:  # intranet: primero se inicia sesión en el portal del módulo
                return redirect(f"/login?modulo={clave}")
            m = MODULOS[clave]
            return _recordar(
                make_response(render_template("modulo.html", modulo=m, activo="inicio", titulo=m["nombre"])), clave
            )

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
