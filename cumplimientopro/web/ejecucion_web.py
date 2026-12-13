"""Ejecución de contratos: portal del proveedor (/portal) y PMO de la entidad (/ejecucion).

Capa delgada sobre el libro mayor (`backend.services.cupos_libro`) y los indicadores
(`backend.services.pmo`). La app decide quién actúa: una empresa actúa con el NIT de su
postulación; Gobierno territorial y Nación, como entidad. Los documentos se guardan en
`cumpi-data/documentos_contratos/<sha256>`; al libro va solo el hash, y el nombre original
queda en la tabla `cupos_archivos`. A la empresa no se le muestran correos de nadie: cada
evento dice si lo hizo la empresa o la entidad.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from pathlib import Path
from urllib.parse import quote

try:
    from . import facturas_web, inicio_web
except ImportError:
    import facturas_web
    import inicio_web
from flask import Response, jsonify, redirect, request

from backend.services import conciliacion as conc
from backend.services import integridad as ig
from backend.services import pmo
from backend.services.cupos_libro import (
    CONCEPTOS_GASTO,
    DOCUMENTO_MAX_BYTES,
    GOBIERNO,
    GRUPOS,
    HITOS_POR_DEFECTO,
    NACION,
    PLAZO_POR_DEFECTO,
    TIPOS_DOCUMENTO,
    ErrorCupo,
    gemelos_de,
    grupo_de_orden,
    topes_vigentes,
)

log = logging.getLogger(__name__)

# Extensión → (tipo MIME, firmas de inicio del archivo). Lo que no cuadra no se guarda.
EXTENSIONES = {
    ".pdf": ("application/pdf", (b"%PDF",)),
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", (b"PK\x03\x04",)),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", (b"PK\x03\x04",)),
    # Factura electrónica (UBL 2.1); el contenido lo revisa doc_extractor al leerla.
    ".xml": ("application/xml", (b"<?xml", b"\xef\xbb\xbf<?xml", b"<Invoice", b"<AttachedDocument")),
}
EXTENSION_DE = {mime: ext for ext, (mime, _) in EXTENSIONES.items() if ext != ".jpeg"}
NOMBRE_EVENTO = {
    "CONTRATO_ADJUDICADO": "Contrato adjudicado",
    "DOCUMENTO_CARGADO": "Documento cargado",
    "AVANCE_REPORTADO": "Avance reportado",
    "AVANCE_AUDITADO": "Avance auditado",
    "PAGO_REGISTRADO": "Pago registrado",
    "CIERRE_SOLICITADO": "Cierre solicitado",
    "CIERRE_DEVUELTO": "Cierre devuelto",
    "CONTRATO_FINALIZADO": "Contrato finalizado",
    "ESTADO_REPORTADO": "Estado reportado",
    "GASTO_REPORTADO": "Gasto reportado",
    "PRECIOS_REVISADOS": "Factura validada",
    "PRECIOS_AVALADOS": "Decisión del auditor sobre la factura",
    "BLOQUEO_REGISTRADO": "Intento bloqueado",
    "RECIBIDO_CONFIRMADO": "Recibido confirmado",
}
SEMAFORO_PRECIO = {
    "PASS": "precio normal",
    "SOFT_ALERT_AUDIT": "alerta: pide aval",
    "HARD_BLOCK": "sobrecosto: bloqueado",
    "SIN_REFERENCIA": "sin precio de referencia",
}
NOMBRE_SEMAFORO = {"AL_DIA": "Al día", "EN_RIESGO": "En riesgo", "ATRASADO": "Atrasado"}
CAMPOS_PROYECTO = (
    "proyecto_id",
    "referencia",
    "entidad",
    "entidad_orden",
    "municipio_nombre",
    "departamento",
    "precio_base",
    "modalidad",
    "rubro_id",
    "url",
)


def _pesos(v) -> str:
    return f"${int(v or 0):,}".replace(",", ".")


def carpeta_documentos(libro) -> Path:
    return Path(libro.ruta_db).parent / "documentos_contratos"


def resumen_proyecto(p: dict) -> dict:
    return {k: p.get(k) for k in CAMPOS_PROYECTO} | {"descripcion": (p.get("descripcion") or "")[:300]}


def ficha(estado: dict, c: dict, hoy=None) -> dict:
    """Lo que va en una lista de contratos: el proceso, la empresa y los indicadores PMO."""
    return {
        "contrato_id": c["contrato_id"],
        "proyecto": resumen_proyecto(estado["proyectos"].get(c["proyecto_id"], {})),
        "nit": c["nit"],
        "razon_social": c["razon_social"],
        "valor": c["valor"],
        "estado": c["estado"],
        "fecha_inicio": c["fecha_inicio"],
        "fecha_fin": c["fecha_fin"],
        "cierre": (c.get("cierre") or {}).get("estado"),
        "pmo": pmo.indicadores(c, hoy),
    }


def _hito_nombre(c: dict, hito_id) -> str:
    return next((h["nombre"] for h in c["hitos"] if h["hito_id"] == hito_id), hito_id or "")


def _resumen_evento(c: dict, ev: dict) -> tuple[str, str]:
    """(quién, qué) de un evento del contrato, sin correos."""
    t, p = ev["tipo"], ev["payload"]
    entidad = GRUPOS.get(p.get("grupo_actor") or "", {}).get("nombre", "Entidad")
    if t == "CONTRATO_ADJUDICADO":
        texto = (
            f"Adjudicado por {_pesos(p['valor'])}, plazo de {p['plazo_dias']} días "
            f"({p['fecha_inicio']} a {p['fecha_fin']}), {len(p['hitos'])} hitos"
        )
        return entidad, texto + (" · con aval" if p.get("aval") else "")
    if t == "DOCUMENTO_CARGADO":
        quien = "Empresa" if p.get("autor") == "PROVEEDOR" else entidad
        hito = f" del hito «{_hito_nombre(c, p['hito_id'])}»" if p.get("hito_id") else ""
        return (
            quien,
            f"{TIPOS_DOCUMENTO.get(p['tipo_documento'], p['tipo_documento'])}{hito} · sha256 {p['hash'][:12]}…",
        )
    if t == "AVANCE_REPORTADO":
        hito = _hito_nombre(c, p["hito_id"])
        return (
            "Empresa",
            f"{p['avance_id']}: reporta {p['pct']} % del hito «{hito}» con {len(p['documentos'])} documento(s)",
        )
    if t == "AVANCE_AUDITADO":
        if p["decision"] == "APROBADO":
            texto = f"{p['avance_id']}: aprueba {p['pct_aprobado']} % del hito «{_hito_nombre(c, p['hito_id'])}»"
        else:
            texto = f"{p['avance_id']}: rechaza el avance del hito «{_hito_nombre(c, p['hito_id'])}»"
        return entidad, texto + (f". {p['observacion']}" if p.get("observacion") else "")
    if t == "PAGO_REGISTRADO":
        return entidad, f"{p['pago_id']}: paga {_pesos(p['monto'])}; lleva {_pesos(p['pagado_despues'])}"
    if t == "ESTADO_REPORTADO":
        texto = f"{p['estado_id']}: reporta el proyecto «{NOMBRE_SEMAFORO.get(p['semaforo'], p['semaforo'])}»"
        if p.get("pct_estimado") is not None:
            texto += f", estima {p['pct_estimado']} % de avance"
        return "Empresa", f"{texto}. {p['resumen'][:140]}"
    if t == "GASTO_REPORTADO":
        concepto = CONCEPTOS_GASTO.get(p["concepto"], p["concepto"])
        soportes = len(p["documentos"])
        texto = f"{p['gasto_id']}: {concepto} por {_pesos(p['monto'])} ({p['fecha']}) con {soportes} soporte(s)"
        return "Empresa", f"{texto}; lleva {_pesos(p['gastado_despues'])}"
    if t == "CIERRE_SOLICITADO":
        return "Empresa", f"Pide el cierre con {len(p['documentos'])} documento(s)"
    if t == "CIERRE_DEVUELTO":
        return entidad, f"Devuelve el cierre: {p['observacion']}"
    if t == "PRECIOS_REVISADOS":
        quien = "Empresa" if p.get("grupo_actor") == "PROVEEDOR" else entidad
        valor = (p.get("avance") or {}).get("valor_factura", p["valor_total"])
        texto = f"{p['revision_id']}: factura de {_pesos(valor)}, {SEMAFORO_PRECIO.get(p['semaforo'], p['semaforo'])}"
        if p.get("sobrecosto_estimado"):
            texto += f" · sobrecosto estimado {_pesos(p['sobrecosto_estimado'])}"
        if p.get("avance"):
            texto += f" · facturado en el contrato {_pesos(p['avance']['facturado_despues'])}"
        return quien, texto
    if t == "RECIBIDO_CONFIRMADO":
        hito = f" del hito «{_hito_nombre(c, p['hito_id'])}»" if p.get("hito_id") else ""
        u = p.get("ubicacion") or {}
        lugar = f" · a {u['distancia_km']:g} km del sitio" if u.get("distancia_km") is not None else ""
        return entidad, (
            f"{p['recibido_id']}: recibe{hito} {_pesos(p['valor'])} ({p['fecha']}) con {len(p['documentos'])} "
            f"soporte(s){lugar}; lleva {_pesos(p['recibido_despues'])}"
        )
    if t == "BLOQUEO_REGISTRADO":
        quien = "Empresa" if p.get("grupo_actor") == "PROVEEDOR" else entidad
        return quien, f"{p.get('nombre') or p['regla']}: {p['motivo']}"
    if t == "PRECIOS_AVALADOS":
        verbo = "avala" if p["decision"] == "APROBADA" else "rechaza"
        return entidad, f"{p['revision_id']}: el auditor {verbo} el precio. {p['observacion']}"
    if t == "CONTRATO_FINALIZADO":
        texto = (
            f"Finaliza el contrato: pagado {_pesos(p['pagado'])}, devuelve {_pesos(p['liberado'])} al cupo del rubro"
        )
        if p.get("anticipado"):
            texto += f" · terminación anticipada: {p.get('observacion') or ''}"
        return entidad, texto
    return entidad, t


def detalle(libro, estado: dict, c: dict, hoy=None, usuario: str | None = None, entidad: bool = True) -> dict:
    """Todo el contrato: indicadores, curva S, hitos, documentos, avances, pagos y seguimiento.

    `usuario` solo sirve para saber si quien mira adjudicó el contrato (entonces no puede firmar la
    constancia de recibido); el correo de quien adjudicó nunca sale. A la empresa (`entidad=False`) no
    se le dice en qué contrato de otra empresa está la factura que se parece a la suya.
    """
    nombres = libro.nombres_archivos([d["hash"] for d in c["documentos"]])
    eventos = libro.eventos(limite=500, entidad=f"contrato:{c['contrato_id']}")["eventos"]
    pendientes = {a["hito_id"]: a for a in c["avances"].values() if a["estado"] == "EN_REVISION"}
    return {
        **ficha(estado, c, hoy),
        "plazo_dias": c["plazo_dias"],
        "aval": c.get("aval"),
        "hitos": [
            h
            | {
                "en_revision": (pendientes.get(h["hito_id"]) or {}).get("pct"),
                "avance_pendiente": (pendientes.get(h["hito_id"]) or {}).get("avance_id"),
            }
            for h in c["hitos"]
        ],
        "documentos": [
            {
                **{
                    k: d.get(k)
                    for k in (
                        "hash",
                        "tipo_documento",
                        "bytes",
                        "mime",
                        "hito_id",
                        "autor",
                        "creado",
                        "seq",
                        "evento_hash",
                    )
                },
                "tipo_nombre": TIPOS_DOCUMENTO.get(d["tipo_documento"], d["tipo_documento"]),
                "nombre": nombres.get(d["hash"]),
            }
            for d in reversed(c["documentos"])
        ],
        "avances": [
            {
                **{k: a.get(k) for k in ("avance_id", "hito_id", "pct", "documentos", "nota", "estado", "creado")},
                "hito_nombre": _hito_nombre(c, a["hito_id"]),
                "auditoria": {k: (a["auditoria"] or {}).get(k) for k in ("pct_aprobado", "observacion", "creado")}
                if a.get("auditoria")
                else None,
            }
            for a in sorted(c["avances"].values(), key=lambda a: a["seq"], reverse=True)
        ],
        "pagos": [
            {k: x.get(k) for k in ("pago_id", "monto", "documento", "nota", "creado")} for x in reversed(c["pagos"])
        ],
        "estados": [{k: v for k, v in x.items() if k != "usuario"} for x in reversed(c.get("estados", []))],
        "gastos": [
            {k: v for k, v in x.items() if k != "usuario"}
            | {"concepto_nombre": CONCEPTOS_GASTO.get(x["concepto"], x["concepto"])}
            for x in reversed(c.get("gastos", []))
        ],
        "recibidos": [
            {k: v for k, v in x.items() if k not in ("usuario", "grupo_actor")}
            | {
                "quien": GRUPOS.get(x.get("grupo_actor") or "", {}).get("nombre", "Entidad"),
                "hito_nombre": _hito_nombre(c, x["hito_id"]) if x.get("hito_id") else None,
            }
            for x in reversed(c.get("recibidos") or [])
        ],
        "soportes_recibido_usados": sorted(ig.soportes_usados(c)),
        "adjudico_usted": bool(usuario) and usuario == (c.get("adjudicado") or {}).get("usuario"),
        "gantt": pmo.gantt(c, hoy),
        "cierre_detalle": {k: v for k, v in (c.get("cierre") or {}).items() if k not in ("usuario", "devuelto")}
        or None,
        "finalizado": {k: v for k, v in (c.get("finalizado") or {}).items() if k != "usuario"} or None,
        "revisiones_precio": [
            {k: v for k, v in r.items() if k != "usuario"}
            | {
                "parecidas": [x for x in r.get("parecidas") or [] if entidad or x["senales"] != ["OTRA_EMPRESA"]],
                "aval": {k: v for k, v in (r.get("aval") or {}).items() if k != "usuario"} or None,
                "valor_factura": ig.valor_factura(r),
                "cuenta": ig.cuenta(r),
                "pagado_con": ig.pagado_con(c, r["documento"]),
            }
            for r in sorted((c.get("revisiones_precio") or {}).values(), key=lambda r: r["seq"], reverse=True)
        ],
        "curva": pmo.curva(c),
        "seguimiento": [
            {
                "seq": e["seq"],
                "creado": e["creado"],
                "tipo": e["tipo"],
                "nombre": NOMBRE_EVENTO.get(e["tipo"], e["tipo"]),
                "tipo_ledger": e["tipo_ledger"],
                "hash": e["hash"],
                **dict(zip(("quien", "que"), _resumen_evento(c, e))),
            }
            for e in eventos
        ],
    }


# Flask ordena las llaves del JSON: el orden en que se muestran va aparte, en listas.
CATALOGOS = {
    "tipos_documento": TIPOS_DOCUMENTO,
    "conceptos_gasto": CONCEPTOS_GASTO,
    "orden_conceptos": list(CONCEPTOS_GASTO),
    "semaforos": NOMBRE_SEMAFORO,
    "orden_semaforos": list(NOMBRE_SEMAFORO),
}


def _verificar_archivo(archivo) -> tuple[bytes, str, str]:
    """(bytes, tipo MIME, nombre) de un archivo subido, o ErrorCupo si no sirve."""
    if archivo is None or not archivo.filename:
        raise ErrorCupo("VALIDATION", "Adjunte un archivo")
    nombre = os.path.basename(archivo.filename.replace("\\", "/"))
    ext = os.path.splitext(nombre)[1].lower()
    if ext not in EXTENSIONES:
        raise ErrorCupo("VALIDATION", "Solo se aceptan PDF, JPG, PNG, XLSX, DOCX o XML (factura electrónica)")
    datos = archivo.read(DOCUMENTO_MAX_BYTES + 1)
    if not datos:
        raise ErrorCupo("VALIDATION", "El archivo está vacío")
    if len(datos) > DOCUMENTO_MAX_BYTES:
        raise ErrorCupo("VALIDATION", "El archivo pasa de 15 MB")
    mime, firmas = EXTENSIONES[ext]
    if not any(datos.startswith(f) for f in firmas):
        raise ErrorCupo("VALIDATION", f"El archivo no es un {ext[1:].upper()} válido")
    return datos, mime, nombre


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CUFE = re.compile(r"^[0-9a-f]{96}$")


def apariciones(estado: dict, sha: str | None, cufe: str | None, puede_ver) -> list[dict]:
    """Dónde está en el libro un archivo (por su SHA-256) o una factura (por su CUFE).

    A quien no ve el contrato (otra empresa) solo se le dice en qué contrato está y cuándo entró:
    ni el valor ni la empresa.
    """
    out = []
    for c in sorted(estado["contratos"].values(), key=lambda c: c["contrato_id"]):
        ve = puede_ver(c)
        for d in c["documentos"]:
            if sha and d["hash"] == sha:
                out.append(
                    {
                        "contrato_id": c["contrato_id"],
                        "que": "DOCUMENTO",
                        "tipo_nombre": TIPOS_DOCUMENTO.get(d["tipo_documento"], d["tipo_documento"]),
                        **{k: d.get(k) for k in ("creado", "seq", "evento_hash")},
                        "es_suyo": ve,
                    }
                )
        for r in (c.get("revisiones_precio") or {}).values():
            mismo_cufe = cufe and ((r.get("factura") or {}).get("cufe") or "").lower() == cufe
            if (sha and r["documento"] == sha) or mismo_cufe:
                x = {
                    "contrato_id": c["contrato_id"],
                    "que": "FACTURA",
                    "revision_id": r["revision_id"],
                    **{k: r.get(k) for k in ("creado", "seq", "evento_hash")},
                    "es_suyo": ve,
                }
                if ve:
                    x |= {
                        "numero": (r.get("factura") or {}).get("numero"),
                        "semaforo": r["semaforo"],
                        "aval": (r.get("aval") or {}).get("decision"),
                        "valor_factura": ig.valor_factura(r),
                        "pagado_con": ig.pagado_con(c, r["documento"]),
                    }
                out.append(x)
    return out


def integridad(estado: dict, es_suyo) -> dict:
    """Procesos duplicados de SECOP II e intentos que el libro bloqueó (sin correos)."""
    duplicados = []
    for grupo in ig.grupos_duplicados(gemelos_de(estado)):
        proyectos = [estado["proyectos"][pid] for pid in grupo]
        if not any(es_suyo(p) for p in proyectos):
            continue
        filas = []
        for p in proyectos:
            c = estado["contratos"].get(p.get("contrato_id") or "")
            filas.append(
                resumen_proyecto(p)
                | {
                    "estado": p.get("estado"),
                    "fecha_publicacion": (p.get("fecha_publicacion") or "")[:10] or None,
                    "contrato_id": c["contrato_id"] if c and c["estado"] != "CANCELLED" else None,
                    "postulantes": len(p.get("postulantes", [])),
                }
            )
        duplicados.append({"huella": ig.huella_proceso(proyectos[0]), "proyectos": filas})
    duplicados.sort(key=lambda g: -max(x["precio_base"] or 0 for x in g["proyectos"]))

    def visible(b: dict) -> bool:
        if b.get("contrato_id") in estado["contratos"]:
            c = estado["contratos"][b["contrato_id"]]
            return es_suyo(estado["proyectos"].get(c["proyecto_id"], {}))
        return es_suyo(estado["proyectos"].get(b.get("proyecto_id") or "", {}))

    bloqueos = [
        {k: v for k, v in b.items() if k != "usuario"}
        | {
            "nombre": ig.REGLAS.get(b["regla"], b["regla"]),
            "empresa": (estado["proveedores"].get(b.get("nit") or "") or {}).get("razon_social"),
        }
        for b in reversed(estado["bloqueos"])
        if visible(b)
    ]
    return {
        "duplicados": duplicados,
        "procesos_repetidos": sum(len(g["proyectos"]) for g in duplicados),
        "bloqueos": bloqueos[:100],
        "bloqueos_total": len(bloqueos),
        "por_regla": {r: sum(1 for b in bloqueos if b["regla"] == r) for r in ig.REGLAS},
        "reglas": ig.REGLAS,
    }


def rues_emisor(nit: str) -> dict | None:
    """RUES del NIT que factura, consultado por Croma (responde su caché si la consulta es reciente).

    None si Croma no está configurado o falla: la factura sigue y la regla RUES queda como nota. Al
    libro va el resultado de la comparación, no la razón social."""
    try:
        import croma_client
    except ImportError:
        return None
    try:
        if not croma_client.croma_disponible():
            return None
        from backend.services import proveedores_secop as ps

        r = ps.rues_por_nit(nit)
    except Exception as e:  # noqa: BLE001 — la consulta externa no detiene la revisión de la factura
        log.warning("RUES por Croma falló al revisar una factura (%s)", type(e).__name__)
        return None
    if not r:
        return {"fuente": "CROMA", "encontrado": False}
    return {
        "fuente": "CROMA" if r.get("fuente") == "croma_rues" else "DATOS_GOV",
        "encontrado": True,
        "estado_matricula": r.get("estado_matricula"),
        "razon_social": r.get("razon_social"),
    }


def estado_fraccionamiento(estado: dict, p: dict, nit: str, hoy) -> dict:
    """¿Adjudicarle este proceso a esa empresa partiría una compra? Se mira con el precio base."""
    precio = int(p.get("precio_base") or 0)
    frac = ig.fraccionamiento(estado, p, nit, precio, hoy) if precio > 0 else None
    if not frac:
        return {"estado": "NO_REQUIERE"}
    dado = (p.get("avales_fraccionamiento") or {}).get(nit)
    cubre = ig.aval_cubre(dado, frac)
    out = {
        "estado": dado["decision"] if cubre else "PENDIENTE",
        **{k: frac[k] for k in ("umbral", "umbral_nombre", "umbral_valor", "valor", "total", "ventana_dias")},
        "contratos": [
            {
                "contrato_id": cid,
                "valor": estado["contratos"][cid]["valor"],
                **{
                    k: estado["proyectos"].get(estado["contratos"][cid]["proyecto_id"], {}).get(k)
                    for k in ("referencia", "descripcion", "unspsc")
                },
                "adjudicado": (estado["contratos"][cid].get("adjudicado") or {}).get("creado"),
            }
            for cid in frac["contratos"]
        ],
    }
    if cubre:
        out |= {"observacion": dado["observacion"], "creado": dado["creado"]}
    return out


def conciliacion_de(estado: dict, es_suyo) -> dict:
    return conc.conciliar(
        estado, topes_vigentes(estado), lambda c: es_suyo(estado["proyectos"].get(c["proyecto_id"], {}))
    )


def estado_aval(postulante: dict, prov: dict) -> dict:
    """Aval del auditor a una postulación: NO_REQUIERE (sin alertas), PENDIENTE, APROBADA o RECHAZADA."""
    if prov.get("semaforo") != "SOFT_ALERT_AUDIT":
        return {"estado": "NO_REQUIERE"}
    aval = postulante.get("aval")
    if not aval:
        return {"estado": "PENDIENTE"}
    return {"estado": aval["decision"], "observacion": aval["observacion"], "creado": aval["creado"]}


def agregar_rutas(bp, login_required, obtener, yo, exigir, cuerpo, usuario_actual, proveedor_actual):
    def es_entidad() -> bool:
        q = yo()
        return q["admin"] or q["grupo"] in (GOBIERNO, NACION)

    def nit_que_actua() -> str | None:
        """None si actúa una entidad; el NIT de la postulación si actúa una empresa."""
        if es_entidad():
            return None
        post = proveedor_actual()
        if not post:
            raise ErrorCupo("FORBIDDEN", "Solo la empresa del contrato o una entidad pueden hacer esto")
        return post["nit"]

    def contrato_visible(estado: dict, contrato_id: str) -> dict:
        c = estado["contratos"].get(contrato_id)
        if c and not es_entidad():
            post = proveedor_actual()
            if not post or post.get("nit") != c["nit"]:
                c = None
        if c is None:
            raise ErrorCupo("NOT_FOUND", f"Contrato desconocido: {contrato_id}")
        return c

    def responder_contrato(contrato_id: str):
        libro = obtener()
        estado = libro.estado()
        c = contrato_visible(estado, contrato_id)
        return jsonify(detalle(libro, estado, c, usuario=usuario_actual(), entidad=es_entidad()))

    facturas_web.agregar_rutas(bp, login_required, obtener, cuerpo, contrato_visible, carpeta_documentos)

    @bp.route("/portal")
    @login_required
    def pagina_portal():
        post = proveedor_actual()
        if not es_entidad() and post and not inicio_web.contratos_del_libro(obtener().estado(), post.get("nit")):
            return redirect("/proveedores")  # sin contrato asignado no hay «Mis contratos»
        return inicio_web.pagina("ejecucion.html", "portal", yo)

    @bp.route("/ejecucion")
    @login_required
    def pagina_ejecucion():
        return inicio_web.pagina("ejecucion.html", "ejecucion", yo)

    @bp.route("/api/ejecucion/yo")
    @login_required
    def ejecucion_yo():
        post = proveedor_actual()
        if not post:
            raise ErrorCupo("NOT_FOUND", "Esta cuenta no tiene una postulación de proveedor")
        estado = obtener().estado()
        nit = post["nit"]
        mios = [c for c in estado["contratos"].values() if c["nit"] == nit]
        postulaciones = []
        for pid in (estado["proveedores"].get(nit) or {}).get("postulaciones", []):
            proyecto = estado["proyectos"].get(pid, {})
            c = estado["contratos"].get(proyecto.get("contrato_id") or "")
            situacion = "EN_EVALUACION"
            postulante = next((x for x in proyecto.get("postulantes", []) if x["nit"] == nit), {})
            aval = estado_aval(postulante, estado["proveedores"].get(nit) or {})["estado"]
            if aval == "PENDIENTE":
                situacion = "EN_AVAL"
            elif aval == "RECHAZADA":
                situacion = "NO_AVALADA"
            if c and c["estado"] != "CANCELLED":
                situacion = "ADJUDICADA" if c["nit"] == nit else "ADJUDICADA_A_OTRA"
            postulaciones.append(
                {
                    "proyecto": resumen_proyecto(proyecto),
                    "situacion": situacion,
                    "contrato_id": c["contrato_id"] if situacion == "ADJUDICADA" else None,
                    "puntaje": next((x["puntaje"] for x in proyecto.get("postulantes", []) if x["nit"] == nit), None),
                }
            )
        return jsonify(
            {
                "nit": nit,
                "razon_social": post.get("razon_social"),
                "cartera": pmo.cartera(mios),
                "contratos": [ficha(estado, c) for c in sorted(mios, key=lambda c: c["contrato_id"], reverse=True)],
                "postulaciones": postulaciones,
                **CATALOGOS,
            }
        )

    @bp.route("/api/ejecucion/contratos")
    @login_required
    def ejecucion_contratos():
        if not es_entidad():
            raise ErrorCupo("FORBIDDEN", "La PMO de contratos es de Gobierno territorial y Nación")
        estado = obtener().estado()
        q = yo()
        solo_territorial = not q["admin"] and q["grupo"] == GOBIERNO

        def es_suyo(proyecto: dict) -> bool:
            return not solo_territorial or grupo_de_orden(proyecto.get("entidad_orden")) != NACION

        contratos = sorted(
            (c for c in estado["contratos"].values() if es_suyo(estado["proyectos"].get(c["proyecto_id"], {}))),
            key=lambda c: c["contrato_id"],
            reverse=True,
        )
        por_auditar = [
            {
                "contrato_id": c["contrato_id"],
                "avance_id": a["avance_id"],
                "razon_social": c["razon_social"],
                "hito": _hito_nombre(c, a["hito_id"]),
                "pct": a["pct"],
                "aprobado": next(h["pct_aprobado"] for h in c["hitos"] if h["hito_id"] == a["hito_id"]),
                "documentos": len(a["documentos"]),
                "nota": a.get("nota"),
                "creado": a["creado"],
            }
            for c in contratos
            for a in c["avances"].values()
            if a["estado"] == "EN_REVISION"
        ]
        por_adjudicar, por_avalar, por_avalar_frac = [], [], []
        hoy = pmo.hoy_colombia()
        for p in estado["proyectos"].values():
            actual = estado["contratos"].get(p.get("contrato_id") or "")
            if not p.get("postulantes") or (actual and actual["estado"] != "CANCELLED") or not es_suyo(p):
                continue
            postulantes = []
            for x in sorted(p["postulantes"], key=lambda x: -x["puntaje"]):
                prov = estado["proveedores"].get(x["nit"]) or {}
                fin = prov.get("financiero") or {}
                postulantes.append(
                    {
                        "nit": x["nit"],
                        "razon_social": x["razon_social"],
                        "puntaje": x["puntaje"],
                        "semaforo": prov.get("semaforo"),
                        "habilitado": prov.get("habilitado"),
                        "aval": estado_aval(x, prov),
                        "fraccionamiento": estado_fraccionamiento(estado, p, x["nit"], hoy),
                        "hallazgos": prov.get("hallazgos") or [],
                        "financiero": {k: fin.get(k) for k in ("verificado", "apto", "capacidad", "segmento")}
                        if fin
                        else None,
                    }
                )
            for y in postulantes:
                if y["fraccionamiento"]["estado"] == "PENDIENTE":
                    por_avalar_frac.append(
                        {
                            "proyecto": resumen_proyecto(p),
                            **{k: y[k] for k in ("nit", "razon_social", "puntaje", "fraccionamiento")},
                        }
                    )
                if y["aval"]["estado"] == "PENDIENTE":
                    por_avalar.append(
                        {
                            "proyecto": resumen_proyecto(p),
                            **{k: y[k] for k in ("nit", "razon_social", "puntaje", "hallazgos")},
                        }
                    )
            por_adjudicar.append(
                {
                    "proyecto": resumen_proyecto(p),
                    "grupo": grupo_de_orden(p.get("entidad_orden")),
                    "postulantes": postulantes,
                }
            )
        por_adjudicar.sort(key=lambda x: -max(y["puntaje"] for y in x["postulantes"]))
        gemelos = gemelos_de(estado)
        for x in por_adjudicar:
            x["gemelos"] = [
                {
                    "proyecto_id": gid,
                    "referencia": estado["proyectos"][gid].get("referencia"),
                    "contrato_id": (
                        estado["contratos"].get(estado["proyectos"][gid].get("contrato_id") or "") or {}
                    ).get("contrato_id"),
                }
                for gid in gemelos.get(x["proyecto"]["proyecto_id"], [])
            ]
        return jsonify(
            {
                "cartera": pmo.cartera(contratos),
                "contratos": [ficha(estado, c) for c in contratos],
                "por_auditar": por_auditar,
                "cierres": [
                    ficha(estado, c) for c in contratos if (c.get("cierre") or {}).get("estado") == "SOLICITADO"
                ],
                "por_adjudicar": por_adjudicar,
                "por_avalar": por_avalar,
                "por_avalar_fraccionamiento": por_avalar_frac,
                "precios_por_avalar": [
                    {
                        "contrato_id": c["contrato_id"],
                        "razon_social": c["razon_social"],
                        **{
                            k: r[k] for k in ("revision_id", "semaforo", "valor_total", "sobrecosto_estimado", "creado")
                        },
                    }
                    for c in contratos
                    for r in (c.get("revisiones_precio") or {}).values()
                    if r["semaforo"] in ("SOFT_ALERT_AUDIT", "HARD_BLOCK") and not r["aval"]
                ],
                "plazo_por_defecto": PLAZO_POR_DEFECTO,
                "hitos_por_defecto": [{"nombre": n, "peso": w} for n, w, _ in HITOS_POR_DEFECTO],
                "alcance": "Procesos territoriales" if solo_territorial else "Todos los procesos",
                "integridad": integridad(estado, es_suyo),
                "conciliacion": conciliacion_de(estado, es_suyo),
                **CATALOGOS,
            }
        )

    @bp.route("/api/ejecucion/verificar")
    @login_required
    def ejecucion_verificar():
        """¿Este archivo o esta factura ya está en el libro? Por huella SHA-256 o por CUFE."""
        sha = (request.args.get("hash") or "").strip().lower()
        cufe = (request.args.get("cufe") or "").strip().lower()
        if not (_SHA256.match(sha) or _CUFE.match(cufe)):
            raise ErrorCupo(
                "VALIDATION", "Indique la huella SHA-256 del archivo (64 caracteres) o el CUFE de la factura (96)"
            )
        libro = obtener()
        estado = libro.estado()
        # La entidad ve todo; una empresa, solo sus contratos; quien no es ninguna, solo dónde está
        ve_todo = es_entidad()
        nit = None if ve_todo else (proveedor_actual() or {}).get("nit")
        encontrado = apariciones(
            estado,
            sha if _SHA256.match(sha) else None,
            cufe if _CUFE.match(cufe) else None,
            lambda c: ve_todo or (nit is not None and c["nit"] == nit),
        )
        cadena = libro.verificar_cadena()
        return jsonify(
            {
                "hash": sha or None,
                "cufe": cufe or None,
                "registrada": bool(encontrado),
                "apariciones": encontrado,
                "cadena": {"ok": cadena["ok"], "eventos": cadena["eventos"]},
                "libro": {"seq": estado["seq"], "hash": estado["hash"]},
            }
        )

    @bp.route("/api/ejecucion/contrato/<contrato_id>")
    @login_required
    def ejecucion_contrato(contrato_id):
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/adjudicar", methods=["POST"])
    @login_required
    def ejecucion_adjudicar():
        exigir("adjudicar")
        datos = cuerpo()
        libro = obtener()
        libro.adjudicar(datos, usuario_actual())
        cid = libro.estado()["proyectos"][str(datos.get("proyecto_id"))]["contrato_id"]
        return responder_contrato(cid)

    @bp.route("/api/ejecucion/aval", methods=["POST"])
    @login_required
    def ejecucion_aval():
        exigir("avalar_postulacion")
        datos = cuerpo()
        datos = {k: datos.get(k) for k in ("proyecto_id", "nit", "decision", "observacion")}
        libro = obtener()
        libro.avalar_postulacion(datos, usuario_actual())
        proyecto = libro.estado()["proyectos"][str(datos["proyecto_id"])]
        x = next(x for x in proyecto["postulantes"] if x["nit"] == str(datos["nit"]))
        return jsonify({"proyecto_id": proyecto["proyecto_id"], "nit": x["nit"], "aval": x["aval"]})

    @bp.route("/api/ejecucion/fraccionamiento/aval", methods=["POST"])
    @login_required
    def ejecucion_aval_fraccionamiento():
        exigir("avalar_fraccionamiento")
        d = cuerpo()
        datos = {k: d.get(k) for k in ("proyecto_id", "nit", "decision", "observacion", "valor")}
        libro = obtener()
        libro.avalar_fraccionamiento(datos, usuario_actual())
        p = libro.estado()["proyectos"][str(datos["proyecto_id"])]
        aval = p["avales_fraccionamiento"][str(datos["nit"])]
        campos = ("decision", "observacion", "contratos", "total", "umbral", "creado")
        return jsonify({"proyecto_id": p["proyecto_id"], "nit": datos["nit"], "aval": {k: aval[k] for k in campos}})

    @bp.route("/api/ejecucion/conciliacion")
    @login_required
    def ejecucion_conciliacion():
        """Cuadre por rubro, por contrato y por factura (equivale a GET /api/dashboard/reconciliation)."""
        if not es_entidad():
            raise ErrorCupo("FORBIDDEN", "La conciliación es de Gobierno territorial y Nación")
        q = yo()
        solo_territorial = not q["admin"] and q["grupo"] == GOBIERNO
        return jsonify(
            conciliacion_de(
                obtener().estado(),
                lambda p: not solo_territorial or grupo_de_orden(p.get("entidad_orden")) != NACION,
            )
        )

    @bp.route("/api/ejecucion/contrato/<contrato_id>/documentos", methods=["POST"])
    @login_required
    def ejecucion_documento(contrato_id):
        exigir("cargar_documento")
        datos, mime, nombre = _verificar_archivo(request.files.get("archivo"))
        sha = hashlib.sha256(datos).hexdigest()
        libro = obtener()
        libro.cargar_documento(
            {
                "contrato_id": contrato_id,
                "nit": nit_que_actua(),
                "hash": sha,
                "tipo_documento": request.form.get("tipo_documento"),
                "hito_id": request.form.get("hito_id") or None,
                "mime": mime,
                "bytes": len(datos),
            },
            usuario_actual(),
            nombre=nombre,
        )
        carpeta = carpeta_documentos(libro)
        carpeta.mkdir(parents=True, exist_ok=True)
        destino = carpeta / sha
        if not destino.exists():
            temporal = carpeta / f".{sha}.{os.getpid()}.tmp"
            temporal.write_bytes(datos)
            temporal.replace(destino)
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/documento/<sha>")
    @login_required
    def ejecucion_descargar(sha):
        libro = obtener()
        estado = libro.estado()
        dueno = next((c for c in estado["contratos"].values() for d in c["documentos"] if d["hash"] == sha), None)
        if dueno is None:
            raise ErrorCupo("NOT_FOUND", "Documento desconocido")
        c = contrato_visible(estado, dueno["contrato_id"])
        doc = next(d for d in c["documentos"] if d["hash"] == sha)
        ruta = carpeta_documentos(libro) / sha
        if not ruta.is_file():
            raise ErrorCupo("NOT_FOUND", "El archivo no está en el servidor")
        datos = ruta.read_bytes()
        if hashlib.sha256(datos).hexdigest() != sha:
            raise ErrorCupo("CONFLICT", "El archivo guardado no coincide con su hash en el libro")
        nombre = libro.nombres_archivos([sha]).get(sha) or f"{doc['tipo_documento'].lower()}-{sha[:8]}"
        if not os.path.splitext(nombre)[1]:
            nombre += EXTENSION_DE.get(doc["mime"], "")
        return Response(
            datos,
            mimetype=doc["mime"],
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
            },
        )

    @bp.route("/api/ejecucion/contrato/<contrato_id>/avance", methods=["POST"])
    @login_required
    def ejecucion_avance(contrato_id):
        exigir("reportar_avance")
        datos = {**cuerpo(), "contrato_id": contrato_id, "nit": nit_que_actua()}
        obtener().reportar_avance(datos, usuario_actual())
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/contrato/<contrato_id>/auditar", methods=["POST"])
    @login_required
    def ejecucion_auditar(contrato_id):
        exigir("auditar_avance")
        obtener().auditar_avance({**cuerpo(), "contrato_id": contrato_id}, usuario_actual())
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/contrato/<contrato_id>/pago", methods=["POST"])
    @login_required
    def ejecucion_pago(contrato_id):
        exigir("registrar_pago")
        obtener().registrar_pago({**cuerpo(), "contrato_id": contrato_id}, usuario_actual())
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/contrato/<contrato_id>/recibido", methods=["POST"])
    @login_required
    def ejecucion_recibido(contrato_id):
        exigir("confirmar_recibido")
        d = cuerpo()
        datos = {
            "contrato_id": contrato_id,
            "nit": nit_que_actua(),
            **{k: d.get(k) for k in ("hito_id", "valor", "fecha", "descripcion", "documentos", "gps")},
        }
        obtener().confirmar_recibido(datos, usuario_actual())
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/contrato/<contrato_id>/estado", methods=["POST"])
    @login_required
    def ejecucion_estado(contrato_id):
        exigir("reportar_estado")
        datos = {**cuerpo(), "contrato_id": contrato_id, "nit": nit_que_actua()}
        obtener().reportar_estado(datos, usuario_actual())
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/contrato/<contrato_id>/gasto", methods=["POST"])
    @login_required
    def ejecucion_gasto(contrato_id):
        exigir("reportar_gasto")
        datos = {**cuerpo(), "contrato_id": contrato_id, "nit": nit_que_actua()}
        obtener().reportar_gasto(datos, usuario_actual())
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/contrato/<contrato_id>/precios", methods=["POST"])
    @login_required
    def ejecucion_precios(contrato_id):
        exigir("revisar_precios")
        d = cuerpo()
        datos = {
            "contrato_id": contrato_id,
            "nit": nit_que_actua(),
            "documento": d.get("documento"),
            "items": d.get("items"),
        }
        libro = obtener()
        c = contrato_visible(libro.estado(), contrato_id)
        # El encabezado de la factura (CUFE, número, totales) lo lee el servidor, no lo manda el navegador.
        datos["factura"] = facturas_web.para_libro(carpeta_documentos(libro), c, d.get("documento"))
        # Conciliación con RUES: el servidor consulta por Croma el NIT que factura (el del contrato).
        datos["rues"] = rues_emisor(c["nit"])
        libro.revisar_precios(datos, usuario_actual())
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/contrato/<contrato_id>/precios/aval", methods=["POST"])
    @login_required
    def ejecucion_precios_aval(contrato_id):
        exigir("avalar_precios")
        d = cuerpo()
        datos = {"contrato_id": contrato_id, **{k: d.get(k) for k in ("revision_id", "decision", "observacion")}}
        obtener().avalar_precios(datos, usuario_actual())
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/contrato/<contrato_id>/cierre", methods=["POST"])
    @login_required
    def ejecucion_cierre(contrato_id):
        exigir("solicitar_cierre")
        datos = {**cuerpo(), "contrato_id": contrato_id, "nit": nit_que_actua()}
        obtener().solicitar_cierre(datos, usuario_actual())
        return responder_contrato(contrato_id)

    @bp.route("/api/ejecucion/contrato/<contrato_id>/finalizar", methods=["POST"])
    @login_required
    def ejecucion_finalizar(contrato_id):
        exigir("finalizar_contrato")
        obtener().finalizar_contrato({**cuerpo(), "contrato_id": contrato_id}, usuario_actual())
        return responder_contrato(contrato_id)
