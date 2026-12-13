"""Explorador de la cadena (pantalla de la Nación): el libro mayor visto como un explorador de bloques.

Funciones puras sobre los eventos y el estado del libro (`cupos_libro`); no escriben nada. Cada evento
es una «transacción» con su hash, el hash anterior, su número (la altura) y las confirmaciones (los
eventos que vinieron después y lo encadenan). Un proveedor es como una «dirección»: su NIT, sus eventos,
sus contratos, lo que le han pagado y su debida diligencia.

Ley 1581: lo que sale de aquí no lleva correos, nombres ni cédulas de personas. Los correos de quién
escribió cada evento se reemplazan por su grupo; la debida diligencia sale por lista y sujeto
(«Empresa», «Representante legal 1») con su resultado; el detalle (nombres, certificados) solo se ve
abriendo el documento, y esa apertura queda en el libro (`DOCUMENTO_CONSULTADO`).
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from backend.services import integridad as ig
from backend.services.cupos_libro import DOCUMENTOS_EXPEDIENTE, GRUPOS, TIPO_LEDGER

NOMBRE_EVENTO = {
    "ESTADO_INICIAL": "Apertura del libro",
    "APORTE": "Aporte recibido",
    "RETIRO_APORTE": "Retiro de un aporte",
    "PROPUESTA_APROBADA": "Topes aprobados (recálculo difuso)",
    "TOPE_MANUAL": "Tope fijado a mano",
    "PARAMETROS": "Parámetros del motor",
    "NECESIDAD_REGISTRADA": "Necesidad reportada",
    "NECESIDAD_VERIFICADA": "Necesidad verificada",
    "ASIGNACION": "Cupo reservado",
    "CIERRE_ASIGNACION": "Reserva cerrada",
    "PROYECTO_REGISTRADO": "Proceso de SECOP II registrado",
    "PROYECTO_ACTUALIZADO": "Proceso de SECOP II actualizado",
    "PROYECTO_RECLASIFICADO": "Proceso reclasificado de rubro",
    "PROYECTOS_SINCRONIZADOS": "Sincronización con SECOP II",
    "PROVEEDOR_EVALUADO": "Debida diligencia del proveedor",
    "PROVEEDOR_POSTULADO": "Postulación a un proceso",
    "POSTULACION_AVALADA": "Decisión del auditor sobre la postulación",
    "FRACCIONAMIENTO_AVALADO": "Decisión del auditor sobre un posible fraccionamiento",
    "CONTRATO_ADJUDICADO": "Contrato adjudicado",
    "DOCUMENTO_CARGADO": "Documento cargado al contrato",
    "AVANCE_REPORTADO": "Avance reportado",
    "AVANCE_AUDITADO": "Avance auditado",
    "CIERRE_SOLICITADO": "Cierre solicitado",
    "CIERRE_DEVUELTO": "Cierre devuelto",
    "PAGO_REGISTRADO": "Pago registrado",
    "CONTRATO_FINALIZADO": "Contrato finalizado",
    "ESTADO_REPORTADO": "Estado del proyecto reportado",
    "GASTO_REPORTADO": "Gasto reportado",
    "PRECIOS_REVISADOS": "Factura validada",
    "PRECIOS_AVALADOS": "Decisión del auditor sobre la factura",
    "RECIBIDO_CONFIRMADO": "Constancia de recibido",
    "BLOQUEO_REGISTRADO": "Intento bloqueado",
    "DOCUMENTO_CONSULTADO": "Documento del expediente consultado",
}
NOMBRE_LEDGER = {
    "CAP_CHANGE": "Cupos y topes",
    "NEED_UPDATE": "Necesidades y procesos",
    "VENDOR_VET": "Debida diligencia",
    "ALLOCATION": "Asignación y contratos",
    "RECEIPT_GEE": "Evidencia recibida",
    "DISBURSEMENT": "Pagos",
}
SIN_GRUPO = "Administrador o sistema"

# Lo que mueve plata en cada tipo de evento (en pesos), para la columna «Monto».
_MONTO = ("monto", "valor", "monto_final", "valor_total")
# Claves que nunca salen, aunque no traigan una arroba: personas, contactos y rutas del servidor.
_OCULTAS = re.compile(
    r"usuario|email|correo|telefono|celular|cedula|representante|contacto|ruta|password", re.IGNORECASE
)
_CORREO = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_HEX = re.compile(r"^[0-9a-f]+$")


def grupo_de(ev: dict) -> str | None:
    g = (ev.get("payload") or {}).get("grupo_actor")
    return g if g in GRUPOS else None


def nombre_grupo(g: str | None) -> str:
    return GRUPOS[g]["nombre"] if g in GRUPOS else SIN_GRUPO


def monto_de(ev: dict) -> int | None:
    p = ev.get("payload") or {}
    if ev.get("tipo") == "PROYECTO_REGISTRADO":
        v = (p.get("proyecto") or {}).get("precio_base")
        return v if isinstance(v, int) and not isinstance(v, bool) else None
    for k in _MONTO:
        v = p.get(k)
        if isinstance(v, int) and not isinstance(v, bool):
            return v
    return None


def referencias(ev: dict) -> dict:
    """Los objetos que toca un evento y que el explorador sabe abrir."""
    p = ev.get("payload") or {}
    refs = {k: p[k] for k in ("nit", "contrato_id", "proyecto_id", "rubro_id") if isinstance(p.get(k), str)}
    if ev.get("tipo") == "PROYECTO_REGISTRADO" and (p.get("proyecto") or {}).get("proyecto_id"):
        refs["proyecto_id"] = p["proyecto"]["proyecto_id"]
    return refs


def _pesos(v: int) -> str:
    return "$" + f"{v:,}".replace(",", ".")


def resumen(ev: dict) -> str:
    """Una línea que dice qué pasó, sin correos ni nombres de personas."""
    p, tipo = ev.get("payload") or {}, ev.get("tipo")
    monto = monto_de(ev)
    if tipo == "PROYECTO_REGISTRADO":
        pr = p.get("proyecto") or {}
        return f"{pr.get('referencia') or pr.get('proyecto_id')} · {str(pr.get('entidad') or '')[:60]}"
    if tipo == "PROVEEDOR_EVALUADO":
        return f"NIT {p.get('nit')}: semáforo {p.get('semaforo')}, riesgo {p.get('riesgo') or '—'}"
    if tipo in ("POSTULACION_AVALADA", "FRACCIONAMIENTO_AVALADO", "PRECIOS_AVALADOS"):
        return f"{p.get('decision')} · {p.get('nit') or p.get('contrato_id') or ''}".strip(" ·")
    if tipo == "DOCUMENTO_CONSULTADO":
        doc = DOCUMENTOS_EXPEDIENTE.get(p.get("documento"), p.get("documento"))
        return f"{doc} del NIT {p.get('nit')}" + (f" ({p['detalle']})" if p.get("detalle") else "")
    if tipo == "BLOQUEO_REGISTRADO":
        return str(p.get("nombre") or p.get("regla") or "")
    partes = [x for x in (p.get("contrato_id"), p.get("proyecto_id"), p.get("rubro_id")) if x]
    if p.get("nit") and not p.get("contrato_id"):
        partes.append(f"NIT {p['nit']}")
    if monto is not None:
        partes.append(_pesos(monto))
    return " · ".join(str(x) for x in partes)


def fila(ev: dict, altura: int | None = None) -> dict:
    """Un evento como fila del explorador (sin el correo de quién lo escribió)."""
    g = grupo_de(ev)
    out = {
        "seq": ev["seq"],
        "hash": ev["hash"],
        "prev_hash": ev["prev_hash"],
        "creado": ev["creado"],
        "tipo": ev["tipo"],
        "nombre": NOMBRE_EVENTO.get(ev["tipo"], ev["tipo"]),
        "tipo_ledger": ev.get("tipo_ledger") or TIPO_LEDGER.get(ev["tipo"]),
        "grupo": g,
        "grupo_nombre": nombre_grupo(g),
        "monto": monto_de(ev),
        "refs": referencias(ev),
        "resumen": resumen(ev),
    }
    out["ledger_nombre"] = NOMBRE_LEDGER.get(out["tipo_ledger"], out["tipo_ledger"])
    if altura is not None:
        out["confirmaciones"] = max(0, altura - ev["seq"])
    return out


def _etiqueta(ruta: str) -> str:
    return ruta.replace("_", " ").replace(".", " › ")


def _valor(v: Any) -> Any:
    if isinstance(v, str):
        return _CORREO.sub("(correo oculto)", v)[:300]
    return v


def campos(payload: Any, prefijo: str = "", limite: int = 80) -> list[dict]:
    """El payload aplanado en campos legibles, sin correos ni datos de personas."""
    out: list[dict] = []

    def recorrer(x: Any, ruta: str) -> None:
        if len(out) >= limite:
            return
        clave = ruta.rsplit(".", 1)[-1]
        if ruta and _OCULTAS.search(clave):
            return
        if isinstance(x, dict):
            for k in sorted(x):
                recorrer(x[k], f"{ruta}.{k}" if ruta else str(k))
        elif isinstance(x, list):
            if all(not isinstance(y, (dict, list)) for y in x):
                texto = ", ".join(str(_valor(y)) for y in x[:20]) + (f" … (+{len(x) - 20})" if len(x) > 20 else "")
                out.append({"campo": _etiqueta(ruta), "valor": texto or "—"})
            else:
                out.append({"campo": _etiqueta(ruta), "valor": f"{len(x)} elemento(s)"})
        else:
            es_hash = isinstance(x, str) and len(x) == 64 and bool(_HEX.match(x))
            out.append({"campo": _etiqueta(ruta), "valor": _valor(x), **({"hash": True} if es_hash else {})})

    recorrer(payload, prefijo)
    return out


def detalle(lectura: dict) -> dict:
    """Un evento como «transacción»: `lectura` es `Libro.evento(seq)`."""
    ev = lectura["evento"]
    p = dict(ev.get("payload") or {})
    if ev["tipo"] == "ESTADO_INICIAL":  # trae el diagnóstico completo: basta con decir de dónde salió
        p = {"escenario": p.get("escenario"), "fuente": (p.get("base") or {}).get("fuente")}
    return {
        **fila(ev, lectura["altura"]),
        "libro": ev["libro"],
        "altura": lectura["altura"],
        "siguiente_hash": lectura["siguiente_hash"],
        "integro": lectura["integro"],
        "campos": campos(p),
    }


def que_es(q: str) -> tuple[str, str] | None:
    """Clasifica lo que se busca: ('evento', seq) · ('hash', prefijo) · ('proveedor', nit) ·
    ('contrato', id) · ('proceso', id) · ('cufe', cufe)."""
    q = str(q or "").strip()
    if not q:
        return None
    if re.fullmatch(r"#?\d{1,6}", q):
        return ("evento", q.lstrip("#"))
    limpio = re.sub(r"[.\s-]", "", q)
    if re.fullmatch(r"\d{7,15}", limpio):
        return ("proveedor", limpio)  # con o sin dígito de verificación: lo resuelve nit_de_busqueda
    if re.fullmatch(r"(?i)c-?\d{1,6}", q):
        return ("contrato", "C-" + re.sub(r"\D", "", q).zfill(4))
    if re.fullmatch(r"(?i)[0-9a-f]{96}", q):
        return ("cufe", q.lower())
    if re.fullmatch(r"(?i)[0-9a-f]{8,64}", q):
        return ("hash", q.lower())
    if re.fullmatch(r"[A-Za-z0-9._\-]{3,60}", q):
        return ("proceso", q)
    return None


def nit_de_busqueda(estado: dict, nit: str) -> str | None:
    """El NIT tal como está en el libro (con o sin dígito de verificación)."""
    provs = estado.get("proveedores") or {}
    if nit in provs:
        return nit
    if len(nit) >= 7 and nit[:-1] in provs:  # escribieron el DV pegado
        return nit[:-1]
    return None


def _sujetos(resultados: list[dict]) -> dict[str, str]:
    """Etiqueta de cada representante («Representante legal 1»…) sin su nombre ni su cédula."""
    vistos: dict[str, str] = {}
    for r in resultados:
        if r.get("es_empresa"):
            continue
        clave = hashlib.sha256(str(r.get("representante_cedula") or r.get("representante") or "").encode()).hexdigest()
        if clave not in vistos:
            vistos[clave] = f"Representante legal {len(vistos) + 1}"
    return vistos


def id_captura(nombre_archivo: str) -> str:
    """Identificador público de un pantallazo (el nombre del archivo puede llevar datos de la consulta)."""
    return hashlib.sha256(str(nombre_archivo).encode()).hexdigest()[:16]


def _sin_persona(texto: Any, r: dict, n: int) -> str | None:
    """Un texto corto de la consulta, solo si no trae el nombre ni el documento de la persona consultada
    (ni ningún número largo): así un `estado_texto` como «Coincidencia: <nombre>» no sale."""
    t = str(texto or "").strip()[:n]
    if not t or re.search(r"\d{6,}", t) or _CORREO.search(t):
        return None
    bajo = t.lower()
    for k in ("representante", "representante_cedula", "sujeto", "nombre", "nombre_pep"):
        v = str(r.get(k) or "").strip().lower()
        if len(v) > 3 and v in bajo:
            return None
    return t


def diligencia(resultados: list[dict] | dict | None) -> list[dict]:
    """La debida diligencia por lista y sujeto, sin nombres, cédulas ni el texto de los hallazgos."""
    if isinstance(resultados, dict):  # un job viejo guarda un solo resultado (como lo lee _generar_reporte)
        resultados = [resultados]
    resultados = [r for r in (resultados or []) if isinstance(r, dict)]
    sujetos = _sujetos(resultados)
    out = []
    for r in resultados:
        if r.get("es_empresa"):
            sujeto = "Empresa"
        else:
            clave = hashlib.sha256(
                str(r.get("representante_cedula") or r.get("representante") or "").encode()
            ).hexdigest()
            sujeto = sujetos.get(clave, "Representante legal")
        url = str(r.get("screenshot_url") or "")
        nombre = url.rsplit("/", 1)[-1] if url.startswith("/static/screenshots/") else ""
        out.append(
            {
                "lista_id": str(r.get("lista_id") or ""),
                "lista": str(r.get("lista_nombre") or r.get("lista_id") or ""),
                "sujeto": sujeto,
                "cargo": None if r.get("es_empresa") else _sin_persona(r.get("representante_cargo"), r, 60),
                "estado": str(r.get("estado") or "")[:20],
                "resultado": _sin_persona(r.get("estado_texto"), r, 120),
                "veredicto": _sin_persona(r.get("veredicto"), r, 40),
                "fuente": _sin_persona(r.get("origen_fuente") or r.get("fuente_api"), r, 60),
                "encontrados": r.get("encontrados") if isinstance(r.get("encontrados"), int) else None,
                "captura": id_captura(nombre) if nombre else None,
            }
        )
    orden = {"coincidencia": 0, "error": 1}
    out.sort(key=lambda x: (orden.get(x["estado"], 2), x["sujeto"] != "Empresa", x["sujeto"], x["lista"]))
    return out


def rues_publico(rues: dict | None) -> dict | None:
    """RUES (Croma o datos.gov.co) sin representantes legales ni avisos con nombres."""
    if not isinstance(rues, dict):
        return None
    campos_rues = (
        "fuente",
        "razon_social",
        "sigla",
        "estado_matricula",
        "organizacion_juridica",
        "fecha_matricula",
        "ultimo_ano_renovado",
        "inscrito_proponente",
        "camara_comercio",
        "matricula",
        "ciiu",
        "extincion_dominio",
        "financieros",
        "matriculas",
    )
    out = {k: rues.get(k) for k in campos_rues if rues.get(k) is not None}
    if rues.get("avisos_rup"):
        out["avisos_rup"] = len(rues["avisos_rup"])
    return out


def secop_publico(datos: dict | None) -> dict:
    """Lo que SECOP II y RUES dicen del NIT (proyectos ejecutados, sanciones), para la ficha."""
    datos = datos or {}
    contratos = [c for c in (datos.get("contratos") or []) if isinstance(c, dict)]
    return {
        "consultado": datos.get("consultado"),
        "rues": rues_publico(datos.get("rues")),
        "registro_secop": datos.get("registro_secop"),
        "contratos": contratos[:100],
        "contratos_total": len(contratos),
        "valor_total": sum(c.get("valor") or 0 for c in contratos),
        "sanciones": datos.get("sanciones") or [],
        "errores": datos.get("errores") or {},
    }


def proveedor(estado: dict, nit: str, eventos: list[dict], altura: int | None = None) -> dict | None:
    """Ficha del proveedor, como la página de una dirección en un explorador de bloques."""
    prov = (estado.get("proveedores") or {}).get(nit)
    if prov is None:
        return None
    proyectos = estado.get("proyectos") or {}
    contratos = [c for c in (estado.get("contratos") or {}).values() if c.get("nit") == nit]
    filas_c = []
    for c in sorted(contratos, key=lambda c: c["contrato_id"]):
        p = proyectos.get(c.get("proyecto_id")) or {}
        filas_c.append(
            {
                "contrato_id": c["contrato_id"],
                "proyecto_id": c.get("proyecto_id"),
                "referencia": p.get("referencia"),
                "entidad": p.get("entidad"),
                "valor": c.get("valor") or 0,
                "facturado": ig.facturado(c),
                "recibido": ig.recibido(c),
                "pagado": c.get("pagado") or 0,
                "estado": c.get("estado"),
            }
        )
    postulaciones = []
    for pid in prov.get("postulaciones") or []:
        p = proyectos.get(pid) or {}
        x = next((y for y in p.get("postulantes") or [] if y.get("nit") == nit), {})
        postulaciones.append(
            {
                "proyecto_id": pid,
                "referencia": p.get("referencia"),
                "entidad": p.get("entidad"),
                "precio_base": p.get("precio_base"),
                "puntaje": x.get("puntaje"),
                "aval": (x.get("aval") or {}).get("decision"),
                "contrato_id": p.get("contrato_id"),
            }
        )
    fin = prov.get("financiero") or {}
    consultas = [
        {
            "documento": c.get("documento"),
            "documento_nombre": DOCUMENTOS_EXPEDIENTE.get(c.get("documento"), c.get("documento")),
            "detalle": c.get("detalle"),
            "grupo": c.get("grupo_actor") if c.get("grupo_actor") in GRUPOS else None,
            "grupo_nombre": nombre_grupo(c.get("grupo_actor")),
            "creado": c.get("creado"),
            "seq": c.get("seq"),
        }
        for c in estado.get("consultas") or []
        if c.get("nit") == nit
    ]
    return {
        "nit": nit,
        "razon_social": prov.get("razon_social"),
        "semaforo": prov.get("semaforo"),
        "riesgo": prov.get("riesgo"),
        "habilitado": prov.get("habilitado"),
        "hallazgos": prov.get("hallazgos") or [],
        "ciiu": prov.get("ciiu") or [],
        "inscrito_proponente": prov.get("inscrito_proponente"),
        "contratos_secop": prov.get("contratos_secop"),
        "capacidad": prov.get("capacidad"),
        "financiero": {
            k: fin.get(k)
            for k in ("verificado", "apto", "ano", "capacidad", "endeudamiento", "rentabilidad_patrimonio", "segmento")
        }
        if fin
        else None,
        "evidence_hash": prov.get("evidence_hash"),
        "evaluaciones": prov.get("evaluaciones"),
        "evaluado": {k: (prov.get("evaluado") or {}).get(k) for k in ("creado", "seq")},
        "postulaciones": postulaciones,
        "contratos": filas_c,
        "totales": {
            "contratos": len(filas_c),
            "contratado": sum(c["valor"] for c in filas_c),
            "facturado": sum(c["facturado"] for c in filas_c),
            "recibido": sum(c["recibido"] for c in filas_c),
            "pagado": sum(c["pagado"] for c in filas_c),
        },
        "bloqueos": sum(1 for b in estado.get("bloqueos") or [] if b.get("nit") == nit),
        "consultas": consultas[::-1],
        "eventos": [fila(e, altura) for e in eventos],
    }


def resumen_cadena(estado: dict, pagina: dict, verificacion: dict) -> dict:
    """Las cifras de arriba del explorador: altura, último hash, si la cadena está íntegra, y totales."""
    contratos = list((estado.get("contratos") or {}).values())
    return {
        "libro": pagina.get("libro"),
        "altura": pagina.get("altura") or 0,
        "hash_cabeza": estado.get("hash"),
        "integra": bool(verificacion.get("ok")),
        "eventos_verificados": verificacion.get("eventos"),
        "falla_en": verificacion.get("falla_en"),
        "proveedores": len(estado.get("proveedores") or {}),
        "contratos": len(contratos),
        "contratado": sum(c.get("valor") or 0 for c in contratos),
        "pagado": sum(c.get("pagado") or 0 for c in contratos),
        "procesos": len(estado.get("proyectos") or {}),
        "consultas": len(estado.get("consultas") or []),
    }
