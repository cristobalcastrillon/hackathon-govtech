"""Precios de referencia (bloque B4): consulta antes de comprar, sin escribir en el libro.

La entidad describe lo que va a comprar (o lo que le facturan) y ve el gráfico de control:
cada compra parecida de la Tienda Virtual del Estado llevada a pesos de hoy, la mediana y los
límites de alerta y de bloqueo. La revisión que sí queda en el libro es la de las facturas de un
contrato (`/api/ejecucion/contrato/<id>/precios`, en ejecucion_web).
"""

from __future__ import annotations

try:
    from . import inicio_web
except ImportError:
    import inicio_web
from flask import jsonify

from backend.services import price_benchmark as pb
from backend.services.cupos_libro import ErrorCupo


def referencia() -> pb.Referencia:
    """La misma base de precios que usa el libro al revisar facturas (se carga una vez)."""
    try:
        return pb.referencia_compartida()
    except FileNotFoundError:
        raise ErrorCupo("UPSTREAM", "Falta la base de precios de referencia (scripts/precios_referencia.py)") from None


def agregar_rutas(bp, login_required, yo, cuerpo) -> None:
    @bp.route("/precios")
    @login_required
    def pagina_precios():
        return inicio_web.pagina("precios.html", "precios", yo)

    @bp.route("/api/precios/consultar", methods=["POST"])
    @login_required
    def precios_consultar():
        try:
            r = pb.evaluar_factura(referencia(), cuerpo().get("items"))
        except ValueError as e:
            raise ErrorCupo("VALIDATION", str(e)) from None
        return jsonify(r)

    @bp.route("/api/precios/fuente")
    @login_required
    def precios_fuente():
        ref = referencia()
        return jsonify(
            {
                "fuente": ref.fuente,
                "generado": ref.generado,
                "sha256": ref.sha256,
                "items": len(ref.items),
                "anio_valor_presente": ref.anio_hoy,
                "ipc": ref.ipc,
                "parametros": pb.PARAMETROS,
            }
        )
