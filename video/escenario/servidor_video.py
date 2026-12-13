"""Instancia de demostración para grabar el video (no es producción).

Arma un libro nuevo con los datos reales del repositorio (diagnóstico del sismo, escenario demo y los
897 procesos de SECOP II) y recorre el ciclo completo con una empresa FICTICIA, sobre un proceso real:

  proveedor validado → tope por rubro → asignación (adjudicación) → avance auditado → recibido
  → factura limpia y pago → factura con sobrecosto (alerta) → factura repetida (bloqueo) → pago frenado

Todo queda en el libro mayor encadenado. Luego sirve las páginas en http://127.0.0.1:5090.
El rol de quien mira se cambia con ?como=nacion|gobierno|empresa (queda en una cookie).

Uso (desde la raíz del repositorio):
    python video/escenario/servidor_video.py /ruta/a/una/carpeta/temporal
"""

from __future__ import annotations

import functools
import hashlib
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
WEB = RAIZ / "cumplimientopro" / "web"
sys.path[:0] = [str(RAIZ), str(WEB)]

import flask  # noqa: E402

import cupos_web  # noqa: E402
import facturas_web  # noqa: E402
from backend.services import dian_mock as dm  # noqa: E402
from backend.services import macheo as mc  # noqa: E402
from backend.services.cupos_libro import ErrorCupo, Libro  # noqa: E402
from ejecucion_web import carpeta_documentos  # noqa: E402

M = 1_000_000
# Proceso real de SECOP II: Alcaldía de Toro (Valle del Cauca), atención humanitaria del sismo, $100 M
PROYECTO = "CO1.REQ.11228264"
# Empresas ficticias (no existen): NIT de prueba, sin personas reales
NIT = "900111222"
EMPRESA_NOMBRE = "Suministros Humanitarios del Pacífico SAS (ficticia)"
NIT_SANCIONADA = "800999888"
# Usuarios de la demo, uno por grupo; quien recibe (Nación) no es quien adjudicó (alcaldía)
NACION, GOBIERNO, EMPRESA = "auditoria@nacion.demo", "contratacion@alcaldia.demo", "empresa@proveedor.demo"
COMO = {"nacion": NACION, "gobierno": GOBIERNO, "empresa": EMPRESA}

FIN = {
    "verificado": True, "apto": True, "ano": 2026, "endeudamiento": 0.3, "rentabilidad_patrimonio": 0.1,
    "capacidad": 2_800 * M, "segmento": "S4", "hash": "b" * 64,
}  # fmt: skip
EVAL = {
    "nit": NIT, "razon_social": EMPRESA_NOMBRE, "semaforo": "PASS", "riesgo": "BAJO", "hallazgos": [],
    "ciiu": ["4690"], "inscrito_proponente": True, "contratos_secop": 7, "capacidad": 2_800 * M,
    "evidence_hash": "a" * 64, "version_reglas": mc.VERSION_REGLAS, "financiero": FIN,
}  # fmt: skip
EVAL_SANCIONADA = {
    **EVAL, "nit": NIT_SANCIONADA, "razon_social": "Comercializadora Ejemplo SAS (ficticia)",
    "semaforo": "HARD_BLOCK", "riesgo": "ALTO", "hallazgos": [{"codigo": "PROCURADURIA", "nivel": "ALTO"}],
    "evidence_hash": "c" * 64,
}  # fmt: skip
POSTULACION = {"nit": NIT, "razon_social": EMPRESA_NOMBRE, "objeto_social": "Comercio al por mayor de elementos de ayuda humanitaria, carpas y kits",
               "ciudad": "Cali", "estado": "enviada", "job_id": "J1"}  # fmt: skip
# Lo que devolverían RUES (Croma) y SECOP II para la empresa ficticia: inventado y solo para la demo
ABIERTOS = {
    "nit": NIT, "consultado": "2026-12-13T08:00:00-05:00", "errores": {}, "registro_secop": None, "sanciones": [],
    "rues": {"estado_matricula": "ACTIVA", "ultimo_ano_renovado": 2026, "fecha_matricula": "2012-05-14",
             "inscrito_proponente": True, "ciiu": ["4690", "4752"], "fuente": "demo",
             "financieros": {"ano": 2025, "activos": 2_000 * M, "pasivos": 600 * M, "patrimonio": 1_400 * M,
                             "ingresos": 3_000 * M, "utilidad": 140 * M}},
    "contratos": [
        {"familia": "3015", "unspsc": "30151500", "valor": 180 * M, "departamento": "Valle del Cauca",
         "objeto": "Suministro de elementos de ayuda humanitaria para damnificados"},
        {"familia": "5610", "unspsc": "56101500", "valor": 90 * M, "departamento": "Cauca",
         "objeto": "Suministro de carpas y kits para alojamiento temporal"},
    ],
}  # fmt: skip
GPS_TORO = {"lat": 4.6106, "lon": -76.0814, "fuente": "MANUAL"}


def _subir(libro: Libro, contenido: bytes, tipo: str, usuario: str, nombre: str, mime="application/pdf", hito=None,
           nit=NIT) -> str:  # fmt: skip
    h = hashlib.sha256(contenido).hexdigest()
    carpeta = carpeta_documentos(libro)
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / h).write_bytes(contenido)
    datos = {"contrato_id": "C-0001", "hash": h, "tipo_documento": tipo, "mime": mime, "bytes": len(contenido)}
    if nit:
        datos["nit"] = nit
    if hito:
        datos["hito_id"] = hito
    libro.cargar_documento(datos, usuario, nombre=nombre)
    return h


def _factura(libro: Libro, numero: str, sobrecosto: bool, proyecto: dict) -> tuple[str, list[dict]]:
    items = facturas_web.items_de_prueba(100 * M, sobrecosto)
    xml, _ = dm.emitir_factura_simulada(
        numero=numero, nit_emisor=NIT, razon_social_emisor=EMPRESA_NOMBRE,
        nit_adquiriente=proyecto.get("entidad_nit") or "891900000", nombre_adquiriente=proyecto.get("entidad") or "Alcaldía",
        items=items,
    )  # fmt: skip
    h = _subir(libro, xml, "FACTURA", EMPRESA, f"{numero}.xml", mime="application/xml")
    return h, items


def _revisar(libro: Libro, h: str, items: list[dict]) -> None:
    c = libro.estado()["contratos"]["C-0001"]
    datos = {"contrato_id": "C-0001", "nit": NIT, "documento": h, "items": items}
    datos["factura"] = facturas_web.para_libro(carpeta_documentos(libro), c, h)
    libro.revisar_precios(datos, EMPRESA)


def _intento(fn, *a) -> str:
    """Una operación que el sistema debe frenar: devuelve la regla (y queda BLOQUEO_REGISTRADO en el libro)."""
    try:
        fn(*a)
    except ErrorCupo as e:
        return f"{e.code} {e.regla or ''}: {e.message}"
    raise AssertionError("el control no frenó la operación")


def armar(carpeta: Path) -> Libro:
    libro = Libro(
        carpeta / "cupos.db",
        RAIZ / "data" / "diagnostico_actual_sismo_2026.json",
        RAIZ / "data" / "demo" / "cupos_escenario_demo.json",
        ruta_proyectos=RAIZ / "data" / "demo" / "secop_procesos_sismo.json",
    )
    libro.vista()
    for email, grupo in ((NACION, "NACION"), (GOBIERNO, "GOBIERNO")):
        libro.asignar_grupo(email, grupo, "admin@demo")
    proyecto = libro.estado()["proyectos"][PROYECTO]

    # 1. Proveedor validado (listas, RUES, SECOP, capacidad) y otro que no pasa
    libro.evaluar_proveedor(EVAL, "sistema")
    libro.evaluar_proveedor(EVAL_SANCIONADA, "sistema")
    libro.postular({"nit": NIT, "proyecto_id": PROYECTO, "puntaje": 86, "version_reglas": mc.VERSION_REGLAS}, EMPRESA)

    # 2. Asignación: la alcaldía adjudica y se reserva el cupo del rubro
    libro.adjudicar({"proyecto_id": PROYECTO, "nit": NIT, "plazo_dias": 60, "fecha_inicio": "2026-11-20"}, GOBIERNO)

    # 3. Avance de los hitos 1 y 2 (60 %), auditado por la Nación
    for n, hito in enumerate(("H1", "H2"), 1):
        doc = _subir(libro, f"%PDF-1.4\n% informe hito {n} (demo)\n".encode(), "INFORME_AVANCE", EMPRESA,
                     f"informe-hito-{n}.pdf", hito=hito)  # fmt: skip
        libro.reportar_avance({"contrato_id": "C-0001", "nit": NIT, "hito_id": hito, "pct": 100, "documentos": [doc]}, EMPRESA)
        libro.auditar_avance({"contrato_id": "C-0001", "avance_id": f"V-{n:04d}", "decision": "APROBADO"}, NACION)

    # 4. Recibido: firma la Nación (no quien adjudicó), con acta y ubicación
    acta = _subir(libro, b"%PDF-1.4\n% acta de recibo parcial (demo)\n", "ACTA_RECIBO", NACION, "acta-recibo-1.pdf", nit=None)
    libro.confirmar_recibido({"contrato_id": "C-0001", "valor": 30 * M, "documentos": [acta], "gps": GPS_TORO,
                              "descripcion": "Entrega de carpas y kits en el albergue municipal"}, NACION)  # fmt: skip

    # 5. Factura limpia: DIAN simulada válida y precios dentro de la referencia → se paga
    limpia, items = _factura(libro, "FE-1001", False, proyecto)
    _revisar(libro, limpia, items)
    total = int(float(libro.estado()["contratos"]["C-0001"]["revisiones_precio"]["R-0001"]["factura"]["total"]))
    libro.registrar_pago({"contrato_id": "C-0001", "monto": total, "documento": limpia}, GOBIERNO)

    # 6. Factura con sobrecosto frente a la Tienda Virtual del Estado → alerta y pago frenado
    cara, items = _factura(libro, "FE-1002", True, proyecto)
    _revisar(libro, cara, items)
    print("pago con sobrecosto:", _intento(libro.registrar_pago, {"contrato_id": "C-0001", "monto": M}, GOBIERNO))

    # 7. La misma factura FE-1001 otra vez (otro archivo, mismo número) → bloqueada
    otra, items = _factura(libro, "FE-1001", False, proyecto)
    print("factura repetida:", _intento(_revisar, libro, otra, items))
    print("cadena:", libro.verificar_cadena())
    return libro


def servir(libro: Libro, puerto: int = 5090) -> None:
    app = flask.Flask(__name__, template_folder=str(WEB / "templates"), static_folder=str(WEB / "static"))
    app.secret_key = "solo-demo-local"

    def usuario() -> str:
        return COMO.get(flask.request.args.get("como") or flask.request.cookies.get("como") or "", NACION)

    def login_required(f):
        @functools.wraps(f)
        def g(*a, **k):
            return f(*a, **k)

        return g

    @app.after_request
    def recordar(resp):
        if flask.request.args.get("como") in COMO:
            resp.set_cookie("como", flask.request.args["como"])
        return resp

    @app.route("/")
    def inicio():  # la portada de la app (en producción la sirve app.py)
        return flask.render_template("inicio.html")

    app.register_blueprint(
        cupos_web.crear_blueprint(
            login_required, usuario, puede_reiniciar=lambda: True, libro=libro,
            es_admin=lambda: usuario() == NACION,
            proveedor_actual=lambda: POSTULACION if usuario() == EMPRESA else None,
            consulta_de=lambda job_id: {"status": "done", "resultados": [
                {"lista_id": lista, "estado": "limpio", "es_empresa": True, "encontrados": 0}
                for lista in ("onu", "ofac", "procuraduria", "contraloria", "policia", "pep")]},
            datos_abiertos=lambda nit: dict(ABIERTOS, nit=nit),
            postulaciones=lambda: [POSTULACION],
        )  # fmt: skip
    )
    app.run(host="127.0.0.1", port=puerto, threaded=True)


if __name__ == "__main__":
    base = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
    base.mkdir(parents=True, exist_ok=True)
    servir(armar(Path(tempfile.mkdtemp(dir=base))))
