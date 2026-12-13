"""Lectura automática de facturas y DIAN simulada en el contrato (bloque B4).

- `POST /api/ejecucion/contrato/<id>/factura/leer {documento}`: lee una factura ya cargada (XML sin
  IA; PDF o foto con la IA configurada en la app) y devuelve los campos, la confianza y lo que
  diría la DIAN simulada. No escribe en el libro: la persona revisa los ítems y luego envía la
  revisión (`/precios`), que vuelve a leer el encabezado en el servidor (`para_libro`).
- `GET /api/ejecucion/contrato/<id>/factura-prueba[?sobrecosto=1]`: XML de una factura **de
  prueba** de la DIAN simulada, a nombre de la empresa y la entidad del contrato, para la demo.

La IA es la misma de la app (`llm_client`: OPENAI_API_KEY, o GEMINI/VERTEX según LLM_PROVIDER).
Sin clave configurada, el XML se lee igual y del PDF salen solo los datos generales.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from flask import Response, jsonify, request

from backend.services import dian_mock as dm
from backend.services import doc_extractor as de
from backend.services.cupos_libro import ErrorCupo

log = logging.getLogger(__name__)
_LECTURAS: dict[str, dict] = {}  # sha256 → lectura (la IA no se paga dos veces por el mismo archivo)
_MAX_LECTURAS = 200

# Ítems de la factura de prueba: precios cercanos a la mediana de la TVEC; con sobrecosto, la carpa
# va a casi tres veces la mediana (bloqueo).
ITEMS_PRUEBA = (
    ("Carpa 3x3 blanca con paredes y estructura", "UNIDAD", 1, 3_200_000, 9_000_000),
    ("Kit de aseo personal", "UNIDAD", 10, 30_000, 30_000),  # en la TVEC los kits se venden por unidad
    ("Tanque de agua 1000 litros", "UNIDAD", 1, 900_000, 900_000),
)


def ia_disponible() -> bool:
    if os.environ.get("FACTURAS_IA", "1") == "0":
        return False
    proveedor = os.environ.get("LLM_PROVIDER", "openai").lower()
    clave = {"gemini": "GEMINI_API_KEY", "vertex": "VERTEX_API_KEY"}.get(proveedor, "OPENAI_API_KEY")
    return bool(os.environ.get(clave))


def _llm(prompt: str, media: tuple[str, bytes] | None) -> str:
    try:
        from . import llm_client
    except ImportError:
        import llm_client
    contenido = prompt if media is None else [prompt, {"mime_type": media[0], "data": base64.b64encode(media[1]).decode()}]
    return llm_client.GenerativeModel().generate_content(contenido).text


def _archivo(carpeta: Path, c: dict, sha) -> tuple[bytes, str]:
    doc = next((d for d in c["documentos"] if d["hash"] == sha), None) if isinstance(sha, str) else None
    if doc is None or doc["tipo_documento"] != "FACTURA":
        raise ErrorCupo("VALIDATION", "Indique una factura ya cargada en el contrato")
    ruta = carpeta / sha
    if not ruta.is_file():
        raise ErrorCupo("NOT_FOUND", "El archivo no está en el servidor")
    datos = ruta.read_bytes()
    if hashlib.sha256(datos).hexdigest() != sha:
        raise ErrorCupo("CONFLICT", "El archivo guardado no coincide con su hash en el libro")
    return datos, doc["mime"]


def leer(carpeta: Path, c: dict, sha, con_ia: bool = True) -> dict:
    """Lectura de la factura; ErrorCupo VALIDATION si no se puede leer."""
    if sha in _LECTURAS and (_LECTURAS[sha]["con_ia"] or not con_ia):
        return _LECTURAS[sha]["lectura"]
    datos, mime = _archivo(carpeta, c, sha)
    usar_ia = con_ia and ia_disponible() and not de.es_xml(datos, mime)
    try:
        lectura = de.extraer_factura(datos, mime, llm=_llm if usar_ia else None)
    except de.FacturaIlegible as e:
        raise ErrorCupo("VALIDATION", str(e)) from None
    except Exception as e:  # la IA falló (red, cuota, clave): se sigue sin ella
        log.warning("Lectura de factura con IA falló (%s); se lee sin IA", type(e).__name__)
        try:
            lectura = de.extraer_factura(datos, mime)
        except de.FacturaIlegible as e2:
            raise ErrorCupo("VALIDATION", f"La IA no respondió y {str(e2)[0].lower()}{str(e2)[1:]}") from None
        lectura["avisos"].append("La IA no respondió: escriba los ítems")
        usar_ia = False
    if len(_LECTURAS) >= _MAX_LECTURAS:
        _LECTURAS.pop(next(iter(_LECTURAS)))
    _LECTURAS[sha] = {"lectura": lectura, "con_ia": usar_ia or de.es_xml(datos, mime)}
    return lectura


def para_libro(carpeta: Path, c: dict, sha) -> dict | None:
    """Encabezado de la factura leído en el servidor para la revisión (sin llamar a la IA)."""
    try:
        lectura = leer(carpeta, c, sha, con_ia=False)
    except ErrorCupo:
        return None
    return {**{k: v for k, v in lectura["factura"].items() if k != "items"}, "lectura": lectura["fuente"]}


def items_de_prueba(valor_contrato: int, sobrecosto: bool) -> list[dict]:
    """Un juego de ítems que cabe en la cuarta parte del contrato (al menos un juego)."""
    juego = sum(cant * (caro if sobrecosto else normal) for _, _, cant, normal, caro in ITEMS_PRUEBA)
    k = max(1, (valor_contrato // 4) // juego)
    if juego > valor_contrato:  # contrato muy pequeño: solo kits
        d, u, _, p, _ = ITEMS_PRUEBA[1]
        return [{"descripcion": d, "unidad": u, "cantidad": max(1, (valor_contrato // 4) // p), "precio_unitario": p}]
    return [
        {"descripcion": d, "unidad": u, "cantidad": cant * k, "precio_unitario": caro if sobrecosto else normal}
        for d, u, cant, normal, caro in ITEMS_PRUEBA
    ]


def agregar_rutas(bp, login_required, obtener, cuerpo, contrato_visible, carpeta_documentos) -> None:
    @bp.route("/api/ejecucion/contrato/<contrato_id>/factura/leer", methods=["POST"])
    @login_required
    def factura_leer(contrato_id):
        libro = obtener()
        estado = libro.estado()
        c = contrato_visible(estado, contrato_id)
        lectura = leer(carpeta_documentos(libro), c, cuerpo().get("documento"))
        proyecto = estado["proyectos"].get(c["proyecto_id"], {})
        dian = dm.validar(lectura["factura"], nit_emisor=c["nit"], nit_adquiriente=proyecto.get("entidad_nit"))
        return jsonify({**lectura, "dian": dian, "ia_disponible": ia_disponible()})

    @bp.route("/api/ejecucion/contrato/<contrato_id>/factura-prueba")
    @login_required
    def factura_prueba(contrato_id):
        estado = obtener().estado()
        c = contrato_visible(estado, contrato_id)
        proyecto = estado["proyectos"].get(c["proyecto_id"], {})
        sobrecosto = request.args.get("sobrecosto") == "1"
        ahora = datetime.now()
        numero = f"SIM{ahora:%y%m%d%H%M%S}{ahora.microsecond // 1000:03d}"
        xml, _ = dm.emitir_factura_simulada(
            numero=numero,
            nit_emisor=c["nit"],
            razon_social_emisor=c.get("razon_social") or c["nit"],
            # Sin NIT de la entidad en SECOP II, el de consumidor final que usa la DIAN (solo en la prueba).
            nit_adquiriente=proyecto.get("entidad_nit") or "222222222222",
            nombre_adquiriente=proyecto.get("entidad") or "Entidad del contrato",
            items=items_de_prueba(c["valor"], sobrecosto),
            momento=ahora,
        )
        nombre = f"factura-prueba-{contrato_id}-{numero}{'-sobrecosto' if sobrecosto else ''}.xml"
        return Response(xml, mimetype="application/xml", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}"})
