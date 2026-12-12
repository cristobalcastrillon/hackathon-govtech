"""Pantalla y API del motor de cupos (bloque B2 de RECON-GUARD) dentro de la app web.

La lógica vive en `backend/services` (budget_engine y cupos_libro), en la raíz del
repositorio; aquí solo hay rutas delgadas. La app le pasa su decorador de login y una
función que devuelve el correo del usuario actual, que queda en cada evento del libro.

Variables de entorno (todas opcionales):
    CUPOS_DB_PATH            base SQLite del libro (por defecto web/cumpi-data/cupos.db)
    CUPOS_DIAGNOSTICO        datos base (por defecto data/diagnostico_actual_sismo_2026.json)
    CUPOS_ESCENARIO_DEMO     guion simulado (por defecto data/demo/cupos_escenario_demo.json)
    CUPOS_DOBLE_VALIDACION   1 = quien verifica una necesidad debe ser otra persona
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from flask import Blueprint, jsonify, render_template, request

RAIZ_REPO = Path(__file__).resolve().parents[2]
if str(RAIZ_REPO) not in sys.path:
    sys.path.insert(0, str(RAIZ_REPO))

from backend.services.cupos_libro import ErrorCupo, Libro

_VERDADERO = ("1", "true", "si", "sí", "yes")


def _ruta(variable: str, defecto: Path) -> Path:
    return Path(os.environ.get(variable) or defecto)


def libro_desde_entorno() -> Libro:
    return Libro(
        _ruta("CUPOS_DB_PATH", Path(__file__).parent / "cumpi-data" / "cupos.db"),
        _ruta("CUPOS_DIAGNOSTICO", RAIZ_REPO / "data" / "diagnostico_actual_sismo_2026.json"),
        _ruta("CUPOS_ESCENARIO_DEMO", RAIZ_REPO / "data" / "demo" / "cupos_escenario_demo.json"),
        exigir_doble_validacion=os.environ.get("CUPOS_DOBLE_VALIDACION", "0").strip().lower() in _VERDADERO,
    )


def crear_blueprint(login_required, usuario_actual, puede_reiniciar=lambda: True, libro=None) -> Blueprint:
    bp = Blueprint("cupos", __name__)
    cache = {"libro": libro}
    candado = threading.Lock()

    def obtener() -> Libro:
        with candado:
            if cache["libro"] is None:
                cache["libro"] = libro_desde_entorno()
            return cache["libro"]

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
        return render_template("cupos.html")

    @bp.route("/api/caps")
    @login_required
    def ver_estado():
        return jsonify(obtener().vista())

    @bp.route("/api/caps/eventos")
    @login_required
    def ver_eventos():
        try:
            limite = int(request.args.get("limite", 200))
            libro_id = int(request.args["libro"]) if request.args.get("libro") else None
        except ValueError as e:
            raise ErrorCupo("VALIDATION", "limite y libro deben ser números") from e
        return jsonify(obtener().eventos(limite=limite, libro=libro_id))

    @bp.route("/api/caps/recalculate", methods=["POST"])
    @login_required
    def recalcular():
        datos = cuerpo()
        modo = str(datos.get("modo", "FUZZY_AUTO")).upper()
        if modo == "FUZZY_AUTO":
            return jsonify(obtener().aprobar_propuesta(datos, usuario_actual()))
        if modo == "MANUAL_OVERRIDE":
            return jsonify(obtener().fijar_manual(datos, usuario_actual()))
        raise ErrorCupo("VALIDATION", "modo debe ser FUZZY_AUTO o MANUAL_OVERRIDE")

    @bp.route("/api/caps/parametros", methods=["POST"])
    @login_required
    def parametros():
        return jsonify(obtener().fijar_parametros(cuerpo(), usuario_actual()))

    @bp.route("/api/caps/reservas", methods=["POST"])
    @login_required
    def reservar():
        return jsonify(obtener().reservar(cuerpo(), usuario_actual()))

    @bp.route("/api/caps/reservas/<asignacion_id>/cerrar", methods=["POST"])
    @login_required
    def cerrar_reserva(asignacion_id):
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
        return jsonify(obtener().aportar(cuerpo(), usuario_actual()))

    @bp.route("/api/actors/withdrawals", methods=["POST"])
    @login_required
    def retirar():
        return jsonify(obtener().retirar(cuerpo(), usuario_actual()))

    @bp.route("/api/needs", methods=["POST"])
    @login_required
    def registrar_necesidad():
        return jsonify(obtener().registrar_necesidad(cuerpo(), usuario_actual()))

    @bp.route("/api/needs/<necesidad_id>/verify", methods=["PATCH", "POST"])
    @login_required
    def verificar_necesidad(necesidad_id):
        return jsonify(obtener().verificar_necesidad(necesidad_id, usuario_actual()))

    return bp
