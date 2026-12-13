"""Pantallas y API del motor de cupos y del libro mayor (bloque B2 de RECON-GUARD).

La lógica vive en `backend/services` (budget_engine y cupos_libro), en la raíz del
repositorio; aquí solo hay rutas delgadas. La app le pasa su decorador de login, una
función que devuelve el correo del usuario actual (queda en cada evento del libro) y otra
que dice si es administrador.

Grupos: cada usuario es de GOBIERNO, NACION o PROVEEDOR (los asigna un administrador o la
Nación) y solo puede hacer lo que `PERMISOS` le da a su grupo; sin grupo, solo consulta.
Los administradores pueden todo.

Variables de entorno (todas opcionales):
    CUPOS_DB_PATH            base SQLite del libro (por defecto web/cumpi-data/cupos.db)
    CUPOS_DIAGNOSTICO        datos base (por defecto data/diagnostico_actual_sismo_2026.json)
    CUPOS_ESCENARIO_DEMO     guion simulado (por defecto data/demo/cupos_escenario_demo.json)
    CUPOS_DOBLE_VALIDACION   1 = quien verifica una necesidad debe ser otra persona
    CUPOS_PROYECTOS          procesos de SECOP II del sismo (por defecto: la última descarga de CUPOS_SECOP_DESCARGA
                             si existe, si no data/demo/secop_procesos_sismo.json; "0" para no cargar proyectos)
    CUPOS_SECOP_DESCARGA     dónde guarda el botón «Actualizar desde SECOP II» lo que baja de datos.gov.co
                             (por defecto web/cumpi-data/secop_procesos_sismo.json, fuera de git)
    CUPOS_SECOP_DESDE        fecha mínima de publicación de los procesos (por defecto 2026-08-10, el día del sismo)
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from flask import Blueprint, jsonify, redirect, request

RAIZ_REPO = Path(__file__).resolve().parents[2]
if str(RAIZ_REPO) not in sys.path:
    sys.path.insert(0, str(RAIZ_REPO))

try:
    from . import ejecucion_web, estado_web, explorador_web, inicio_web, macheo_web, precios_web
except ImportError:
    import ejecucion_web
    import estado_web
    import explorador_web
    import inicio_web
    import macheo_web
    import precios_web

from backend.services import secop_procesos
from backend.services.cupos_libro import GRUPOS, NACION, PERMISOS, PROVEEDOR, ErrorCupo, Libro, permisos_de

_VERDADERO = ("1", "true", "si", "sí", "yes")


def _ruta(variable: str, defecto: Path) -> Path:
    return Path(os.environ.get(variable) or defecto)


def _ruta_diagnostico() -> Path:
    return _ruta("CUPOS_DIAGNOSTICO", RAIZ_REPO / "data" / "diagnostico_actual_sismo_2026.json")


def _ruta_descarga() -> Path:
    return _ruta("CUPOS_SECOP_DESCARGA", Path(__file__).parent / "cumpi-data" / "secop_procesos_sismo.json")


def libro_desde_entorno() -> Libro:
    return Libro(
        _ruta("CUPOS_DB_PATH", Path(__file__).parent / "cumpi-data" / "cupos.db"),
        _ruta_diagnostico(),
        _ruta("CUPOS_ESCENARIO_DEMO", RAIZ_REPO / "data" / "demo" / "cupos_escenario_demo.json"),
        exigir_doble_validacion=os.environ.get("CUPOS_DOBLE_VALIDACION", "0").strip().lower() in _VERDADERO,
        ruta_proyectos=_ruta_proyectos(),
    )


def _ruta_proyectos() -> Path | None:
    valor = os.environ.get("CUPOS_PROYECTOS", "").strip()
    if valor.lower() in ("0", "no", "false"):
        return None
    if valor:
        return Path(valor)
    descarga = _ruta_descarga()
    return descarga if descarga.exists() else RAIZ_REPO / "data" / "demo" / "secop_procesos_sismo.json"


def _lista(valor: str | None) -> set[str]:
    return {x.strip() for x in (valor or "").split(",") if x.strip()}


def crear_blueprint(
    login_required,
    usuario_actual,
    puede_reiniciar=lambda: True,
    libro=None,
    es_admin=lambda: False,
    proveedor_actual=lambda: None,
    consulta_de=lambda job_id: None,
    postulaciones=list,
    datos_abiertos=None,
    expedientes=dict,
    archivos=None,
    reporte=None,
) -> Blueprint:
    bp = Blueprint("cupos", __name__)
    cache = {"libro": libro}
    candado = threading.Lock()
    descargando = threading.Lock()

    def obtener() -> Libro:
        with candado:
            if cache["libro"] is None:
                cache["libro"] = libro_desde_entorno()
            return cache["libro"]

    def yo() -> dict:
        email = usuario_actual()
        tiene_registro, grupo = obtener().grupo_estado(email)
        if not tiene_registro and proveedor_actual():
            grupo = PROVEEDOR  # la empresa que se postuló es proveedor salvo revocación explícita
        admin = bool(es_admin())
        permisos = permisos_de(grupo, admin) | {"nuevo_libro": bool(puede_reiniciar())}
        return {"usuario": email, "grupo": grupo, "admin": admin, "permisos": permisos}

    def exigir(operacion: str) -> None:
        quien = yo()
        if quien["permisos"].get(operacion):
            return
        duenos = " o ".join(GRUPOS[g]["nombre"] for g in sorted(PERMISOS.get(operacion, ())))
        actual = GRUPOS[quien["grupo"]]["nombre"] if quien["grupo"] else "ningún grupo"
        raise ErrorCupo(
            "FORBIDDEN",
            f"Esta acción es de {duenos or 'un administrador'}; usted está en {actual}",
            {"operacion": operacion, "grupo": quien["grupo"], "grupos_permitidos": sorted(PERMISOS.get(operacion, ()))},
        )

    def cuerpo() -> dict:
        datos = request.get_json(silent=True)
        if datos is None:
            return {}
        if not isinstance(datos, dict):
            raise ErrorCupo("VALIDATION", "El cuerpo debe ser un objeto JSON")
        return datos

    @bp.errorhandler(ErrorCupo)
    def _error_cupo(e: ErrorCupo):
        return jsonify(e.a_dict()), e.http_status

    @bp.route("/cupos")
    @login_required
    def pagina():
        return inicio_web.pagina("cupos.html", "cupos", yo)

    @bp.route("/api/caps")
    @login_required
    def ver_estado():
        return jsonify(obtener().vista())

    @login_required
    def _libro_con_sesion():
        return inicio_web.pagina("libro.html", "libro", yo)

    @bp.route("/libro")
    def pagina_libro():
        """Con sesión, la pantalla de trabajo (procesos, eventos, permisos). Sin sesión, la actividad
        pública es una sección de la página de inicio."""
        if usuario_actual() in inicio_web.ANONIMO:
            return redirect("/#actividad")
        return _libro_con_sesion()

    @bp.route("/api/caps/eventos")
    @login_required
    def ver_eventos():
        a = request.args
        try:
            limite = int(a.get("limite", 200))
            libro_id = int(a["libro"]) if a.get("libro") else None
        except ValueError as e:
            raise ErrorCupo("VALIDATION", "limite y libro deben ser números") from e
        return jsonify(
            obtener().eventos(
                limite=limite,
                libro=libro_id,
                tipo=a.get("tipo") or None,
                tipo_ledger=a.get("tipo_ledger") or None,
                entidad=_lista(a.get("entidad")),
                excluir=_lista(a.get("excluir")),
                grupo=a.get("grupo") or None,
            )
        )

    @bp.route("/api/proyectos")
    @login_required
    def ver_proyectos():
        a = request.args
        abierto = a.get("abierto", "").strip().lower()
        try:
            limite, desde = int(a.get("limite", 100)), int(a.get("desde", 0))
        except ValueError as e:
            raise ErrorCupo("VALIDATION", "limite y desde deben ser números") from e
        return jsonify(
            obtener().proyectos(
                rubro=a.get("rubro") or None,
                departamento=a.get("departamento") or None,
                municipio=a.get("municipio") or None,
                relacion=a.get("relacion") or None,
                grupo=a.get("grupo") or None,
                abierto=None if not abierto else abierto in _VERDADERO,
                texto=(a.get("q") or "").strip()[:100] or None,
                limite=limite,
                desde=desde,
            )
        )

    @bp.route("/api/proyectos/<proyecto_id>")
    @login_required
    def ver_proyecto(proyecto_id):
        return jsonify(obtener().proyecto(proyecto_id))

    @bp.route("/api/proyectos/sincronizar", methods=["POST"])
    @login_required
    def sincronizar_proyectos():
        exigir("sincronizar_proyectos")
        return jsonify(obtener().sincronizar_proyectos(usuario_actual()))

    @bp.route("/api/proyectos/actualizar-secop", methods=["POST"])
    @login_required
    def actualizar_desde_secop():
        """Baja de datos.gov.co los procesos del sismo y registra en el libro lo nuevo o cambiado."""
        exigir("sincronizar_proyectos")
        if not descargando.acquire(blocking=False):
            raise ErrorCupo("CONFLICT", "Ya hay una descarga de SECOP II en curso; espere a que termine")
        try:
            desde = os.environ.get("CUPOS_SECOP_DESDE", "2026-08-10")
            try:
                datos = secop_procesos.descargar(_ruta_diagnostico(), desde)
            except secop_procesos.ErrorDescarga as e:
                raise ErrorCupo("UPSTREAM", str(e)) from e
            ruta = secop_procesos.escribir(datos, _ruta_descarga())
            vista = obtener().sincronizar_proyectos(usuario_actual(), ruta=ruta)
            vista["descarga"] = {"conteo": datos["conteo"], "fuente": datos["fuente"]}
            return jsonify(vista)
        finally:
            descargando.release()

    @bp.route("/api/proyectos/<proyecto_id>/clasificar", methods=["POST"])
    @login_required
    def clasificar_proyecto(proyecto_id):
        exigir("reclasificar_proyecto")
        return jsonify(obtener().reclasificar_proyecto(proyecto_id, cuerpo(), usuario_actual()))

    @bp.route("/api/grupos/yo")
    @login_required
    def mi_grupo():
        return jsonify({**yo(), "grupos": GRUPOS})

    @bp.route("/api/grupos")
    @login_required
    def ver_grupos():
        exigir("asignar_grupo")
        return jsonify(
            {
                "grupos": GRUPOS,
                "miembros": obtener().miembros(),
                "permisos": {k: sorted(v) for k, v in PERMISOS.items()},
            }
        )

    @bp.route("/api/grupos", methods=["POST"])
    @login_required
    def asignar_grupo():
        exigir("asignar_grupo")
        datos = cuerpo()
        email_raw = datos.get("email")
        if not isinstance(email_raw, str):
            raise ErrorCupo("VALIDATION", "Correo inválido")
        email = email_raw.strip().lower()
        grupo = datos.get("grupo") or None
        quien = yo()
        libro_ = obtener()
        if not quien["admin"] and NACION in (grupo, libro_.grupo_de(email)):
            raise ErrorCupo("FORBIDDEN", "Solo un administrador pone o quita miembros de la Nación")
        return jsonify({"grupos": GRUPOS, "miembros": libro_.asignar_grupo(email, grupo, quien["usuario"])})

    @bp.route("/api/caps/recalculate", methods=["POST"])
    @login_required
    def recalcular():
        datos = cuerpo()
        modo = str(datos.get("modo", "FUZZY_AUTO")).upper()
        exigir("fijar_manual" if modo == "MANUAL_OVERRIDE" else "aprobar_propuesta")
        if modo == "FUZZY_AUTO":
            return jsonify(obtener().aprobar_propuesta(datos, usuario_actual()))
        if modo == "MANUAL_OVERRIDE":
            return jsonify(obtener().fijar_manual(datos, usuario_actual()))
        raise ErrorCupo("VALIDATION", "modo debe ser FUZZY_AUTO o MANUAL_OVERRIDE")

    @bp.route("/api/caps/parametros", methods=["POST"])
    @login_required
    def parametros():
        exigir("fijar_parametros")
        return jsonify(obtener().fijar_parametros(cuerpo(), usuario_actual()))

    @bp.route("/api/caps/reservas", methods=["POST"])
    @login_required
    def reservar():
        exigir("reservar")
        return jsonify(obtener().reservar(cuerpo(), usuario_actual()))

    @bp.route("/api/caps/reservas/<asignacion_id>/cerrar", methods=["POST"])
    @login_required
    def cerrar_reserva(asignacion_id):
        exigir("cerrar_reserva")
        return jsonify(obtener().cerrar_reserva(asignacion_id, cuerpo(), usuario_actual()))

    @bp.route("/api/caps/libros", methods=["POST"])
    @login_required
    def nuevo_libro():
        if not puede_reiniciar():
            raise ErrorCupo("FORBIDDEN", "Solo un administrador puede abrir un libro nuevo")
        escenario = str(cuerpo().get("escenario", "base"))
        return jsonify(obtener().nuevo_libro(escenario, usuario_actual()))

    @bp.route("/api/actors/contributions", methods=["POST"])
    @login_required
    def aportar():
        exigir("aportar")
        return jsonify(obtener().aportar(cuerpo(), usuario_actual()))

    @bp.route("/api/actors/withdrawals", methods=["POST"])
    @login_required
    def retirar():
        exigir("retirar")
        return jsonify(obtener().retirar(cuerpo(), usuario_actual()))

    @bp.route("/api/needs", methods=["POST"])
    @login_required
    def registrar_necesidad():
        exigir("registrar_necesidad")
        return jsonify(obtener().registrar_necesidad(cuerpo(), usuario_actual()))

    @bp.route("/api/needs/<necesidad_id>/verify", methods=["PATCH", "POST"])
    @login_required
    def verificar_necesidad(necesidad_id):
        exigir("verificar_necesidad")
        return jsonify(obtener().verificar_necesidad(necesidad_id, usuario_actual()))

    servicio = macheo_web.Servicio(obtener, datos_abiertos)
    macheo_web.agregar_rutas(
        bp,
        login_required,
        obtener,
        yo,
        exigir,
        cuerpo,
        usuario_actual,
        es_admin,
        proveedor_actual,
        consulta_de,
        postulaciones,
        servicio,
    )
    inicio_web.agregar_rutas(bp, obtener, yo, usuario_actual, proveedor_actual, servicio)
    ejecucion_web.agregar_rutas(bp, login_required, obtener, yo, exigir, cuerpo, usuario_actual, proveedor_actual)
    estado_web.agregar_rutas(bp, login_required, obtener, yo, expedientes)
    explorador_web.agregar_rutas(bp, login_required, obtener, yo, exigir, usuario_actual, servicio, archivos, reporte)
    precios_web.agregar_rutas(bp, login_required, yo, cuerpo)
    return bp
