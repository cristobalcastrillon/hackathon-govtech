"""Explorador de la cadena (inicio del módulo Nación, `/nacion`): el libro mayor como un explorador de
bloques. Capa delgada sobre `backend.services.explorador`.

La Nación consulta y solo decide sí o no (avales y recálculo de topes; ver `PERMISOS`). Desde aquí abre
el expediente de cada proveedor: RUT, Cámara de Comercio, reporte y pantallazos de la debida diligencia
(con `consultar_expediente`). Cada apertura queda en el libro (`DOCUMENTO_CONSULTADO`, una vez por persona,
documento y día) antes de enviar el archivo. Lo ven la Nación y los administradores.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from flask import Response, jsonify, redirect, request, send_file

from backend.services import explorador as ex
from backend.services import integridad as ig
from backend.services.cupos_libro import NACION, ErrorCupo

_NIT = re.compile(r"^\d{6,15}$")
DOCUMENTOS = {"rut": "RUT", "camara_comercio": "CAMARA_COMERCIO", "reporte": "REPORTE", "captura": "CAPTURA"}
MIME = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def _sha256_archivo(ruta: str) -> str:
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(1 << 16), b""):
            h.update(bloque)
    return h.hexdigest()


def agregar_rutas(bp, login_required, obtener, yo, exigir, usuario_actual, servicio, archivos, reporte) -> None:
    def exigir_lector() -> dict:
        q = yo()
        if not (q["admin"] or q["grupo"] == NACION):
            raise ErrorCupo("FORBIDDEN", "El explorador de la cadena es de la Nación")
        return q

    def nit_valido(nit: str) -> str:
        if not _NIT.match(str(nit or "")):
            raise ErrorCupo("VALIDATION", "NIT inválido")
        return nit

    def expediente(nit: str, q: dict) -> dict:
        arch = (archivos(nit) if archivos else None) or {}
        hay = arch.get("documentos") or {}
        terminada = arch.get("consulta") == "done"
        return {
            "postulacion": bool(arch),
            "consulta": arch.get("consulta"),
            "consulta_fin": arch.get("consulta_fin"),
            "documentos": [
                {"clave": "rut", "nombre": "RUT", "hay": "rut" in hay},
                {"clave": "camara_comercio", "nombre": "Cámara de Comercio", "hay": "camara_comercio" in hay},
                {"clave": "reporte", "nombre": "Reporte de la debida diligencia", "hay": terminada and bool(reporte)},
            ],
            "diligencia": ex.diligencia(arch.get("resultados")),
            "puede_abrir": bool(q["permisos"].get("consultar_expediente")),
        }

    @bp.route("/explorador")
    @login_required
    def explorador_pagina():
        return redirect("/nacion")

    @bp.route("/api/explorador")
    @login_required
    def api_explorador():
        exigir_lector()
        libro = obtener()
        excluir = {"PROYECTO_REGISTRADO"} if request.args.get("sin_secop") in ("1", "true") else None
        ledger = request.args.get("ledger") or None
        if ledger and ledger not in ex.NOMBRE_LEDGER:
            raise ErrorCupo("VALIDATION", "ledger desconocido", {"ledgers": list(ex.NOMBRE_LEDGER)})
        hasta = request.args.get("hasta", type=int)
        pagina = libro.eventos_pagina(
            hasta=hasta, n=request.args.get("n", 25, type=int), tipo_ledger=ledger, excluir=excluir
        )
        datos = {
            "eventos": [ex.fila(e, pagina["altura"]) for e in pagina["eventos"]],
            "siguiente": pagina["siguiente"],
            "ledgers": ex.NOMBRE_LEDGER,
        }
        if not hasta:  # la primera página trae las cifras de la cadena (verificarla recalcula todos los hashes)
            datos["resumen"] = ex.resumen_cadena(libro.estado(), pagina, libro.verificar_cadena())
        return jsonify(datos)

    @bp.route("/api/explorador/evento/<int:seq>")
    @login_required
    def api_explorador_evento(seq):
        exigir_lector()
        lectura = obtener().evento(seq)
        if lectura is None:
            raise ErrorCupo("NOT_FOUND", f"No hay un evento {seq} en el libro")
        return jsonify(ex.detalle(lectura))

    @bp.route("/api/explorador/buscar")
    @login_required
    def api_explorador_buscar():
        exigir_lector()
        q = (request.args.get("q") or "").strip()
        clase = ex.que_es(q)
        libro = obtener()
        if clase is None:
            return jsonify(
                {"ir": None, "mensaje": "Escriba un número de evento, un hash, un NIT, un contrato o un proceso"}
            )
        tipo, valor = clase
        if tipo == "evento" and libro.evento(int(valor)):
            return jsonify({"ir": f"#/evento/{int(valor)}"})
        if tipo == "hash":
            seqs = libro.buscar_hash(valor)
            if len(seqs) == 1:
                return jsonify({"ir": f"#/evento/{seqs[0]}"})
            if seqs:
                return jsonify({"ir": None, "eventos": seqs, "mensaje": f"{len(seqs)} eventos empiezan así"})
        estado = libro.estado()
        if tipo == "proveedor":
            nit = ex.nit_de_busqueda(estado, valor)
            if nit:
                return jsonify({"ir": f"#/proveedor/{nit}"})
        if tipo == "contrato" and valor in estado["contratos"]:
            return jsonify({"ir": f"#/contrato/{valor}"})
        if tipo in ("proceso", "hash") and valor in estado["proyectos"]:
            return jsonify({"ir": f"#/proceso/{valor}"})
        if tipo == "cufe":
            for c in estado["contratos"].values():
                for r in (c.get("revisiones_precio") or {}).values():
                    if str((r.get("factura") or {}).get("cufe") or "").lower() == valor:
                        return jsonify(
                            {"ir": f"#/evento/{r['seq']}"} if r.get("seq") else {"ir": f"#/contrato/{c['contrato_id']}"}
                        )
        return jsonify({"ir": None, "mensaje": "No está en el libro"})

    @bp.route("/api/explorador/objeto/<clase>/<path:id_objeto>")
    @login_required
    def api_explorador_objeto(clase, id_objeto):
        """Un contrato o un proceso con su historia en la cadena."""
        exigir_lector()
        libro = obtener()
        estado = libro.estado()
        if clase == "contrato":
            c = estado["contratos"].get(id_objeto)
            if c is None:
                raise ErrorCupo("NOT_FOUND", "Contrato desconocido")
            p = estado["proyectos"].get(c.get("proyecto_id")) or {}
            datos = {
                "titulo": f"Contrato {c['contrato_id']}",
                "nit": c.get("nit"),
                "razon_social": (estado["proveedores"].get(c.get("nit")) or {}).get("razon_social"),
                "proyecto_id": c.get("proyecto_id"),
                "referencia": p.get("referencia"),
                "entidad": p.get("entidad"),
                "estado": c.get("estado"),
                "cifras": {
                    "valor": c.get("valor") or 0,
                    "facturado": ig.facturado(c),
                    "recibido": ig.recibido(c),
                    "pagado": c.get("pagado") or 0,
                },
                "enlace": f"/ejecucion#{c['contrato_id']}",
            }
            ref = f"contrato:{id_objeto}"
        elif clase == "proceso":
            p = estado["proyectos"].get(id_objeto)
            if p is None:
                raise ErrorCupo("NOT_FOUND", "Proceso desconocido")
            datos = {
                "titulo": f"Proceso {p.get('referencia') or id_objeto}",
                "proyecto_id": id_objeto,
                "entidad": p.get("entidad"),
                "descripcion": str(p.get("descripcion") or "")[:400],
                "municipio": p.get("municipio_nombre"),
                "rubro_id": p.get("rubro_id"),
                "contrato_id": p.get("contrato_id"),
                "postulantes": len(p.get("postulantes") or []),
                "cifras": {"precio_base": p.get("precio_base") or 0},
                "enlace": p.get("url"),
            }
            ref = f"proyecto:{id_objeto}"
        else:
            raise ErrorCupo("VALIDATION", "clase debe ser contrato o proceso")
        evs = libro.eventos(limite=200, entidad=ref)
        altura = max((e["seq"] for e in evs["eventos"]), default=0)
        datos["eventos"] = [ex.fila(e, estado.get("seq") or altura) for e in evs["eventos"]]
        return jsonify(datos)

    @bp.route("/api/explorador/proveedor/<nit>")
    @login_required
    def api_explorador_proveedor(nit):
        q = exigir_lector()
        libro = obtener()
        estado = libro.estado()
        nit = ex.nit_de_busqueda(estado, nit_valido(nit))
        if nit is None:
            raise ErrorCupo("NOT_FOUND", "Ese NIT no es un proveedor del libro")
        refs = {f"proveedor:{nit}"} | {f"contrato:{c}" for c, v in estado["contratos"].items() if v.get("nit") == nit}
        evs = libro.eventos(limite=200, entidad=refs)["eventos"]
        ficha = ex.proveedor(estado, nit, evs, estado.get("seq"))
        ficha["expediente"] = expediente(nit, q)
        return jsonify(ficha)

    @bp.route("/api/explorador/proveedor/<nit>/secop")
    @login_required
    def api_explorador_secop(nit):
        """Proyectos ejecutados (SECOP II), sanciones y RUES del NIT, en vivo (con la caché del macheo)."""
        exigir_lector()
        nit = nit_valido(nit)
        if nit not in obtener().estado()["proveedores"]:
            raise ErrorCupo("NOT_FOUND", "Ese NIT no es un proveedor del libro")
        return jsonify(ex.secop_publico(servicio.abiertos(nit)))

    @bp.route("/explorador/proveedor/<nit>/documento/<doc>")
    @bp.route("/explorador/proveedor/<nit>/documento/<doc>/<cid>")
    @login_required
    def explorador_documento(nit, doc, cid=None):
        """Abre un documento del expediente. Primero escribe el rastro en el libro; si no puede, no lo abre."""
        exigir_lector()
        exigir("consultar_expediente")
        nit = nit_valido(nit)
        if doc not in DOCUMENTOS:
            raise ErrorCupo("NOT_FOUND", "Documento desconocido")
        arch = archivos(nit) if archivos else None
        if not arch:
            raise ErrorCupo("NOT_FOUND", "La empresa no tiene postulación en la plataforma")
        detalle = None
        if doc in ("rut", "camara_comercio"):
            ruta = (arch.get("documentos") or {}).get(doc)
            if not ruta:
                raise ErrorCupo("NOT_FOUND", "La empresa no cargó ese documento")
            huella = _sha256_archivo(ruta)
        elif doc == "captura":
            captura = next(
                (c for n, c in (arch.get("capturas") or {}).items() if ex.id_captura(n) == str(cid or "")), None
            )
            if captura is None:
                raise ErrorCupo("NOT_FOUND", "Pantallazo desconocido")
            ruta, huella = captura["ruta"], _sha256_archivo(captura["ruta"])
            detalle = re.sub(r"[^a-z0-9_]", "", str(captura.get("lista_id") or "").lower())[:40] or None
        else:
            if not (reporte and arch.get("job_id") and arch.get("consulta") == "done"):
                raise ErrorCupo("NOT_FOUND", "La debida diligencia de esta empresa no ha terminado")
            ruta = None
            huella = hashlib.sha256(f"reporte|{arch['job_id']}|{arch.get('consulta_fin') or ''}".encode()).hexdigest()
        obtener().registrar_consulta(
            {"nit": nit, "documento": DOCUMENTOS[doc], "huella": huella, "detalle": detalle}, usuario_actual()
        )
        if ruta is None:
            cuerpo = reporte(arch["job_id"])
            if isinstance(cuerpo, tuple):  # ("Job no encontrado", 404)
                raise ErrorCupo("NOT_FOUND", "No se encontró la consulta de esta empresa")
            resp = cuerpo if isinstance(cuerpo, Response) else Response(cuerpo, mimetype="text/html")
        else:
            mime = MIME.get(Path(ruta).suffix.lower(), "application/octet-stream")
            nombre = f"{doc}-{nit}{Path(ruta).suffix.lower()}"
            resp = send_file(ruta, mimetype=mime, download_name=nombre, as_attachment=False)
        resp.headers["Cache-Control"] = "private, no-store"
        return resp
