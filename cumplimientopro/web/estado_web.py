"""Tablero del Estado (/estado): plata, prioridades difusas por completitud, proyectos,
proveedores con sus documentos y su consulta SARLAFT, y pagos pendientes, en una pantalla.

Capa delgada sobre `backend.services.tablero_estado`. Solo lo ven Gobierno territorial,
Nación y los administradores. Los PDF de la postulación (RUT, Cámara de Comercio) y el
reporte de listas siguen la regla de la app: solo los abre un administrador, así que el
enlace va solo para él; los demás ven si el documento está y cómo salió la consulta. Los
soportes de los contratos sí los abre cualquier entidad (`/api/ejecucion/documento/<sha>`).
"""

from __future__ import annotations

try:
    from . import inicio_web
except ImportError:
    import inicio_web
from flask import jsonify

from backend.services import tablero_estado
from backend.services.cupos_libro import GOBIERNO, NACION, ErrorCupo


def _enlaces_admin(fila: dict, exp: dict) -> dict:
    """Enlaces de la postulación para un administrador (las rutas que ya protege la app)."""
    enlaces = {}
    empresa_id = exp.get("empresa_id")
    if empresa_id is not None:
        for d in fila["documentos"]:
            if d["clave"] in ("rut", "camara_comercio") and d["tiene"]:
                enlaces[d["clave"]] = f"/documentos/{int(empresa_id)}/{d['clave']}"
    if exp.get("job_id") and exp.get("consulta") == "done":
        enlaces["sarlaft"] = f"/reporte/{exp['job_id']}"
    return enlaces


def agregar_rutas(bp, login_required, obtener, yo, expedientes) -> None:
    def es_entidad() -> bool:
        q = yo()
        return q["admin"] or q["grupo"] in (GOBIERNO, NACION)

    @bp.route("/estado")
    @login_required
    def pagina_estado():
        return inicio_web.pagina("estado.html", "estado", yo)

    @bp.route("/api/estado")
    @login_required
    def api_estado():
        if not es_entidad():
            raise ErrorCupo("FORBIDDEN", "El tablero del Estado es de Gobierno territorial y Nación")
        libro = obtener()
        estado = libro.estado()
        exps = {nit: e for nit, e in (expedientes() or {}).items() if nit}
        datos = tablero_estado.tablero(libro.vista(), estado, exps)
        admin = yo()["admin"]
        for fila in datos["proveedores"]["lista"]:
            fila["enlaces"] = _enlaces_admin(fila, exps.get(fila["nit"]) or {}) if admin else {}
        datos["puede_abrir_postulacion"] = admin
        return jsonify(datos)
