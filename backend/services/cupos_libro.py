"""Libro mayor de la emergencia: cupos, proyectos y reservas en una sola cadena.

Cada cambio (aporte, retiro, necesidad, aprobación de topes, proyecto de SECOP II,
reclasificación, reserva o cierre) es un evento con hash SHA-256 encadenado al anterior. El estado se reconstruye siempre a
partir de los eventos: lo que se ve es exactamente lo que quedó registrado. Cada
operación valida y escribe dentro de una transacción `BEGIN IMMEDIATE`, así que dos
reservas simultáneas no pueden pasarse del cupo.

Regla de recálculo: una compra (reserva) solo descuenta del cupo y nunca mueve los
porcentajes. Los porcentajes cambian solo cuando el coordinador aprueba la propuesta
difusa o fija un ajuste manual con motivo. Los aportes, retiros y necesidades
verificadas dejan lista una propuesta nueva para aprobar.

Proyectos: procesos reales de SECOP II (archivo de `scripts/descargar_procesos_secop.py`).
Al sincronizar, cada proceso nuevo entra como PROYECTO_REGISTRADO con su clasificación por
rubro y la versión de las reglas; si cambia en SECOP (fase, adjudicación, valores) entra
un PROYECTO_ACTUALIZADO con lo que cambió. Una reserva puede apuntar a un proyecto: toma
su rubro y municipio, y no puede pasar el precio base del proceso.

Grupos: GOBIERNO (alcaldías y gobernaciones), NACION (UNGRD, Fondo Milagro, ministerios) y
PROVEEDOR. Cada usuario pertenece a uno (tabla `cupos_grupos`, con historia) y cada evento que
escribe lleva `grupo_actor`. Los proyectos toman su grupo del orden de la entidad en SECOP II
(Nacional → NACION; Territorial o Corporación Autónoma → GOBIERNO). `PERMISOS` dice qué
operación puede hacer cada grupo; la capa web lo hace cumplir.

Almacenamiento: SQLite (tablas `cupos_eventos` y `cupos_grupos`). Es el mismo modelo de eventos que
`outbox_events` de la guía, para pasarlo a PostgreSQL sin cambiar la lógica.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import logging
import math
import re
import sqlite3
import threading
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlparse

from backend.services import budget_engine as be
from backend.services import pmo
from decimal import ROUND_HALF_UP, Decimal

from backend.services import dian_mock as dm
from backend.services import integridad as ig
from backend.services import price_benchmark as pb
from backend.services import proyectos as pr

log = logging.getLogger(__name__)

MILLON = 1_000_000
MONTO_MAXIMO = 10**16  # tope de cordura: 10.000 billones de pesos
HORA_COLOMBIA = timezone(timedelta(hours=-5))
HASH_CERO = "0" * 64

TIPOS_ACTOR = ("PUBLICO", "FONDO_MILAGRO", "ONG", "PRIVADO")
ALIAS_TIPO_ACTOR = {"PRIVADO_ONG": "PRIVADO"}
TIPOS_APORTE = ("GENERAL", "DIRIGIDO")
FUZZY_AUTO = "FUZZY_AUTO"
MANUAL_OVERRIDE = "MANUAL_OVERRIDE"

# Tipo de evento -> evento canónico del ledger (AGENTS.md §7)
TIPO_LEDGER = {
    "ESTADO_INICIAL": "CAP_CHANGE",
    "APORTE": "CAP_CHANGE",
    "RETIRO_APORTE": "CAP_CHANGE",
    "PROPUESTA_APROBADA": "CAP_CHANGE",
    "TOPE_MANUAL": "CAP_CHANGE",
    "PARAMETROS": "CAP_CHANGE",
    "NECESIDAD_REGISTRADA": "NEED_UPDATE",
    "NECESIDAD_VERIFICADA": "NEED_UPDATE",
    "ASIGNACION": "ALLOCATION",
    "CIERRE_ASIGNACION": "ALLOCATION",
    # Un proceso de contratación publicado es una necesidad de gasto: NEED_UPDATE.
    # (Proponer al equipo un evento canónico PROJECT si se quiere separar.)
    "PROYECTO_REGISTRADO": "NEED_UPDATE",
    "PROYECTO_ACTUALIZADO": "NEED_UPDATE",
    "PROYECTO_RECLASIFICADO": "NEED_UPDATE",
    "PROYECTOS_SINCRONIZADOS": "NEED_UPDATE",
    # Debida diligencia del proveedor y su postulación a un proyecto (macheo).
    "PROVEEDOR_EVALUADO": "VENDOR_VET",
    "PROVEEDOR_POSTULADO": "VENDOR_VET",
    # Aval del auditor a la postulación de un proveedor con alertas (SOFT_ALERT_AUDIT).
    "POSTULACION_AVALADA": "VENDOR_VET",
    # Aval del auditor a un posible fraccionamiento (la misma entidad le da a la misma empresa varios
    # contratos de lo mismo que juntos pasan un umbral). Es una verificación previa a la adjudicación,
    # como el aval de la postulación.
    "FRACCIONAMIENTO_AVALADO": "VENDOR_VET",
    # Ejecución: el contrato compromete cupo (ALLOCATION); documentos, avances auditados y la
    # solicitud de cierre son lo recibido (RECEIPT_GEE); los pagos son DISBURSEMENT.
    "CONTRATO_ADJUDICADO": "ALLOCATION",
    "DOCUMENTO_CARGADO": "RECEIPT_GEE",
    "AVANCE_REPORTADO": "RECEIPT_GEE",
    "AVANCE_AUDITADO": "RECEIPT_GEE",
    "CIERRE_SOLICITADO": "RECEIPT_GEE",
    "CIERRE_DEVUELTO": "RECEIPT_GEE",
    "PAGO_REGISTRADO": "DISBURSEMENT",
    "CONTRATO_FINALIZADO": "ALLOCATION",
    # Lo que la empresa reporta de su ejecución (estado del proyecto y gasto con soporte) también es
    # evidencia recibida: RECEIPT_GEE. No mueve plata del libro.
    "ESTADO_REPORTADO": "RECEIPT_GEE",
    "GASTO_REPORTADO": "RECEIPT_GEE",
    # Precio de cada factura frente a la Tienda Virtual del Estado (bloque B4) y su aval.
    "PRECIOS_REVISADOS": "RECEIPT_GEE",
    "PRECIOS_AVALADOS": "RECEIPT_GEE",
    # Constancia de recibido (guía §4.3): la entidad confirma lo entregado, con acta o fotos y ubicación.
    "RECIBIDO_CONFIRMADO": "RECEIPT_GEE",
    # Intento que una regla de integridad bloqueó (factura o archivo repetido, proceso duplicado, sin
    # capacidad residual…). El vocabulario canónico no tiene un evento de rechazo: se propone VENDOR_VET
    # porque es la verificación de lo que intentó un actor.
    "BLOQUEO_REGISTRADO": "VENDOR_VET",
    # Rastro de quién abrió un documento del expediente de un proveedor (RUT, Cámara de Comercio,
    # pantallazo o reporte de la debida diligencia) desde el explorador de la Nación. Ley 1581: el
    # libro guarda qué documento y su huella, nunca el contenido.
    "DOCUMENTO_CONSULTADO": "VENDOR_VET",
}

# Documentos del expediente de un proveedor que la Nación abre desde el explorador (con rastro).
DOCUMENTOS_EXPEDIENTE = {
    "RUT": "RUT",
    "CAMARA_COMERCIO": "Certificado de Cámara de Comercio",
    "REPORTE": "Reporte de la debida diligencia",
    "CAPTURA": "Pantallazo de la debida diligencia",
}
# Eventos que cambian la propuesta y justifican pedir una nueva aprobación
MOTIVO_RECALCULO = {
    "APORTE": "Entró plata nueva",
    "RETIRO_APORTE": "Salió plata de un actor",
    "NECESIDAD_VERIFICADA": "Cambió una necesidad verificada",
    "PARAMETROS": "Cambiaron los parámetros del motor",
}

# Los tres grupos de la plataforma (propuesta para el vocabulario canónico de AGENTS §7).
GOBIERNO, NACION, PROVEEDOR = "GOBIERNO", "NACION", "PROVEEDOR"
GRUPOS = {
    GOBIERNO: {
        "nombre": "Gobierno territorial",
        "quienes": "Alcaldías y gobernaciones",
        "hace": "Publica proyectos, reporta necesidades, adjudica sus procesos y audita el avance de los contratos",
    },
    NACION: {
        "nombre": "Nación",
        "quienes": "UNGRD, Fondo Milagro y ministerios",
        "hace": "Consulta la cadena y decide sí o no: avala postulaciones, facturas y fraccionamientos, aprueba topes y verifica necesidades",
    },
    PROVEEDOR: {
        "nombre": "Proveedores",
        "quienes": "Empresas que contratan con el Estado",
        "hace": "Pasan la debida diligencia, se postulan y, si ganan, reportan avance, estado y gasto de sus contratos",
    },
}
# Qué operación del libro puede hacer cada grupo. Lo que no está aquí lo hace solo un administrador.
# La Nación consulta (explorador de la cadena) y solo decide sí o no: avala postulaciones, facturas y
# posibles fraccionamientos, aprueba el recálculo de topes y verifica necesidades (pedido de Daniel,
# 2026-12-13). Lo demás que hacía (aportes, topes a mano, reservas, adjudicar y pagar procesos
# nacionales) queda para un administrador; Gobierno territorial sigue con lo de sus procesos.
# Un conjunto vacío = solo un administrador (`permisos_de` le da todo).
PERMISOS: dict[str, set[str]] = {
    "aportar": set(),
    "retirar": set(),
    "aprobar_propuesta": {NACION},
    "fijar_manual": set(),
    "fijar_parametros": set(),
    "registrar_necesidad": {GOBIERNO},
    "verificar_necesidad": {NACION},
    "reservar": set(),
    "cerrar_reserva": set(),
    "sincronizar_proyectos": set(),
    "reclasificar_proyecto": {GOBIERNO},
    "asignar_grupo": set(),
    "evaluar_proveedor": set(),
    "avalar_postulacion": {NACION},
    "avalar_fraccionamiento": {NACION},
    "consultar_expediente": {NACION},
    "postular": {PROVEEDOR},
    "adjudicar": {GOBIERNO},
    "cargar_documento": {PROVEEDOR, GOBIERNO},
    "reportar_avance": {PROVEEDOR},
    "reportar_estado": {PROVEEDOR},
    "reportar_gasto": {PROVEEDOR},
    "solicitar_cierre": {PROVEEDOR},
    "auditar_avance": {GOBIERNO},
    "registrar_pago": {GOBIERNO},
    "confirmar_recibido": {GOBIERNO},
    "revisar_precios": {PROVEEDOR, GOBIERNO},
    "avalar_precios": {NACION},
    "finalizar_contrato": {GOBIERNO},
}
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[^@\s]{2,}$")


def grupo_de_orden(orden: str | None) -> str | None:
    """Grupo de una entidad según el orden que publica SECOP II."""
    o = pr.normalizar(orden)
    if o == "NACIONAL":
        return NACION
    if o in ("TERRITORIAL", "CORPORACION AUTONOMA"):
        return GOBIERNO
    return None


def permisos_de(grupo: str | None, admin: bool = False) -> dict[str, bool]:
    return {op: admin or (grupo in grupos) for op, grupos in PERMISOS.items()} | {"nuevo_libro": admin}


# Campos de un proyecto que se guardan, y los que se siguen para registrar cambios.
CAMPOS_PROYECTO = (
    "proyecto_id", "referencia", "entidad", "entidad_nit", "entidad_orden", "departamento", "ciudad",
    "municipio_divipola", "municipio_nombre", "lat", "lon", "ubicacion_segun", "descripcion", "relacion_sismo",
    "fecha_publicacion", "fecha_ultima_publicacion", "precio_base", "modalidad", "tipo_contrato",
    "unspsc", "fase", "estado", "abierto", "adjudicado", "valor_adjudicado", "respuestas",
    "proveedores_unicos", "url",
)  # fmt: skip
CAMPOS_SEGUIMIENTO = tuple(c for c in CAMPOS_PROYECTO if c not in ("proyecto_id", "lat", "lon"))
_ID_PROYECTO = re.compile(r"^[A-Za-z0-9._\-]{3,60}$")
_NIT = re.compile(r"^\d{6,15}$")
CAMPOS_EVALUACION = (
    "nit",
    "razon_social",
    "semaforo",
    "riesgo",
    "habilitado",
    "hallazgos",
    "ciiu",
    "inscrito_proponente",
    "contratos_secop",
    "capacidad",
    "evidence_hash",
    "version_reglas",
    "financiero",  # capacidad financiera (RUES); las evaluaciones anteriores no lo traen
)
SEMAFOROS_PROVEEDOR = ("PASS", "SOFT_ALERT_AUDIT", "HARD_BLOCK", "PENDIENTE")

# Ejecución de contratos (portal del proveedor y PMO). El estado del contrato usa el vocabulario
# canónico de asignaciones (AGENTS §7): RESERVED sin pagos, PARTIAL con pagos, CLOSED y CANCELLED.
TIPOS_DOCUMENTO = {
    "ACTA_INICIO": "Acta de inicio",
    "PLAN_TRABAJO": "Plan de trabajo y cronograma",
    "INFORME_AVANCE": "Informe de avance",
    "REGISTRO_FOTOGRAFICO": "Registro fotográfico",
    "FACTURA": "Factura",
    "POLIZA": "Póliza",
    "ACTA_RECIBO": "Acta de recibo a satisfacción",
    "INFORME_FINAL": "Informe final",
    "OTRO": "Otro soporte",
}
MIME_DOCUMENTO = (
    "application/pdf",
    "application/xml",  # factura electrónica (UBL 2.1)
    "image/jpeg",
    "image/png",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
)
DOCUMENTO_MAX_BYTES = 15 * 1024 * 1024
PLAZO_POR_DEFECTO = 90
# Hitos si quien adjudica no define otros: nombre, peso (%) y en qué parte del plazo vence.
HITOS_POR_DEFECTO = (
    ("Acta de inicio y plan de trabajo", 20, 0.2),
    ("Avance intermedio", 40, 0.6),
    ("Entrega final y recibo a satisfacción", 40, 1.0),
)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
# Gasto que la empresa reporta, por concepto. Es lo que dice la empresa con su soporte: no es un pago.
CONCEPTOS_GASTO = {
    "MATERIALES": "Materiales e insumos",
    "MANO_DE_OBRA": "Mano de obra",
    "TRANSPORTE": "Transporte y logística",
    "EQUIPOS": "Equipos y maquinaria",
    "SUBCONTRATOS": "Subcontratos",
    "ADMINISTRACION": "Administración e imprevistos",
    "OTROS": "Otros",
}
# Cómo dice la empresa que va su proyecto: mismo vocabulario que el semáforo de la PMO.
SEMAFOROS_ESTADO = ("AL_DIA", "EN_RIESGO", "ATRASADO")
# Los textos libres van al libro (inmutable): no se aceptan correos, teléfonos ni números de documento.
_PII_CORREO = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
# Siete o más dígitos seguidos (cédula, celular, NIT) salvo que sean plata: "$1500000" o "1500000 pesos".
_PII_NUMERO = re.compile(
    r"(?<![\d.,$])(?<!\$ )\d{7,}(?![\d.,])(?!\s*(?:pesos|cop|millones)\b)|\b3\d{2}[ -]\d{3}[ -]\d{4}\b",
    re.IGNORECASE,
)
RIESGOS_PROVEEDOR = ("BAJO", "MEDIO", "ALTO")


class ErrorCupo(Exception):
    """Error con el formato común de la API: {"error": {"code", "message", "details"}}."""

    ESTADO_HTTP: ClassVar[dict[str, int]] = {
        "HARD_BLOCK": 409,
        "CONFLICT": 409,
        "VALIDATION": 422,
        "NOT_FOUND": 404,
        "FORBIDDEN": 403,
        "UPSTREAM": 502,
    }

    def __init__(
        self,
        code: str,
        message: str,
        details: dict | None = None,
        *,
        regla: str | None = None,
        objeto: str | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        # Regla de integridad (integridad.REGLAS) que bloqueó: el intento queda en el libro.
        self.regla, self.objeto = regla, objeto

    @property
    def http_status(self) -> int:
        return self.ESTADO_HTTP.get(self.code, 400)

    def a_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}


# ── Datos base ────────────────────────────────────────────────────────
def _sha256_archivo(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def cargar_diagnostico(ruta: str | Path) -> dict:
    """Lee data/diagnostico_actual_sismo_2026.json y lo pasa a pesos enteros.

    El tope inicial de cada rubro es el % de la política (Decreto 1379/2026) sobre el
    total; lo dirigido a un rubro va por dentro de su tope inicial.
    """
    ruta = Path(ruta)
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    pres = datos["presupuesto_actual"]
    if pres.get("moneda") != "COP_MILLONES":
        raise ValueError(f"Moneda no soportada en {ruta.name}: {pres.get('moneda')}")
    advertencias = [
        (
            "Urgencia, severidad y vulnerabilidad son semillas del diagnóstico (estimadas), "
            "no mediciones: ajústelas cuando lleguen datos de EDAN/RUD."
        ),
    ]
    nota = (datos.get("metadata") or {}).get("nota_metodologica")
    if nota:
        advertencias.append(f"Nota del diagnóstico: {nota}")

    rubros = []
    for r in datos["rubros_diagnostico"]:
        v = r["variables_fuzzy_actuales"]
        rubros.append(
            {
                "rubro_id": r["rubro_id"],
                "nombre": r["nombre"],
                "macro_bloque": r.get("macro_bloque_fondo_milagro"),
                "es_obra_civil": bool(r.get("es_obra_civil")),
                "necesidad": int(r["necesidad_pae_cop_m"]) * MILLON,
                "obligado": int(r["obligado_actual_cop_m"]) * MILLON,
                "ejecutado_secop": int(r.get("ejecutado_secop_actual_cop_m", 0)) * MILLON,
                "comprometido_apoyos": int(r.get("comprometido_apoyos_cop_m", 0)) * MILLON,
                "urgencia": float(v["urgencia_humanitaria_0_100"]),
                "severidad": float(v["severidad_dano_0_100"]),
                "vulnerabilidad": float(v["vulnerabilidad_territorial_0_100"]),
                "variables_estimadas": True,
                "banda_diagnostico": r.get("banda_prioridad_actual"),
                "peso_politica_pct": float(r.get("peso_politica_inicial_pct", 0)),
                "peso_dano_pct": float(r.get("peso_dano_pae_pct", 0)),
                "cupo_politica": int(r["cupo_inicial_politica_cop_m"]) * MILLON,
            }
        )
    ids = {r["rubro_id"] for r in rubros}

    actores = []
    for a in pres["actores_aportantes"]:
        tipo = a["tipo"]
        if tipo in ALIAS_TIPO_ACTOR:
            advertencias.append(
                f"El actor {a['actor_id']} trae el tipo '{tipo}', que no es canónico; "
                f"se trata como {ALIAS_TIPO_ACTOR[tipo]} (mezcla privados y ONG)."
            )
            tipo = ALIAS_TIPO_ACTOR[tipo]
        if tipo not in TIPOS_ACTOR:
            raise ValueError(f"Tipo de actor desconocido: {tipo}")
        modalidad = a["modalidad_aporte"]
        if modalidad not in TIPOS_APORTE:
            raise ValueError(f"Modalidad de aporte desconocida: {modalidad}")
        destino = a.get("rubro_destino")
        if modalidad == "DIRIGIDO" and destino not in ids:
            raise ValueError(f"Aporte dirigido a un rubro desconocido: {destino}")
        actores.append(
            {
                "actor_id": a["actor_id"],
                "nombre": a["nombre"],
                "tipo": tipo,
                "tipo_aporte": modalidad,
                "rubro_id": destino if modalidad == "DIRIGIDO" else None,
                "monto": int(a["monto_cop_m"]) * MILLON,
            }
        )

    dirigido = {k: 0 for k in ids}
    for a in actores:
        if a["tipo_aporte"] == "DIRIGIDO":
            dirigido[a["rubro_id"]] += a["monto"]
    total_general = sum(a["monto"] for a in actores if a["tipo_aporte"] == "GENERAL")
    pesos = {}
    for r in rubros:
        parte = r["cupo_politica"] - dirigido[r["rubro_id"]]
        if parte < 0:
            raise ValueError(f"El cupo inicial de {r['rubro_id']} es menor que lo dirigido")
        pesos[r["rubro_id"]] = parte
    reserva = total_general - sum(pesos.values())
    if reserva < 0:
        raise ValueError("Los cupos iniciales suman más que el presupuesto")
    pesos[be.RESERVA] = reserva

    return {
        "fuente": {
            "archivo": ruta.name,
            "sha256": _sha256_archivo(ruta),
            "evento": (datos.get("metadata") or {}).get("evento"),
            "fecha_corte": pres.get("fecha_corte"),
        },
        "rubros": rubros,
        "actores": actores,
        "pesos_iniciales": pesos,
        "motivo_inicial": "Porcentajes de la política inicial (Decreto 1379/2026)",
        "advertencias": advertencias,
    }


# ── Validación de entradas ────────────────────────────────────────────
def _entero(valor, campo: str, *, permitir_cero=False, permitir_negativo=False) -> int:
    if isinstance(valor, bool):
        raise ErrorCupo("VALIDATION", f"{campo} debe ser un número entero de pesos")
    if isinstance(valor, float):
        if not math.isfinite(valor) or not valor.is_integer():
            raise ErrorCupo("VALIDATION", f"{campo} debe ser un número entero de pesos")
        valor = int(valor)
    if isinstance(valor, str):
        limpio = valor.strip().replace(" ", "")
        if not re.fullmatch(r"-?\d+", limpio):
            raise ErrorCupo("VALIDATION", f"{campo} debe ser un número entero de pesos")
        valor = int(limpio)
    if not isinstance(valor, int):
        raise ErrorCupo("VALIDATION", f"{campo} es obligatorio")
    if abs(valor) > MONTO_MAXIMO:
        raise ErrorCupo("VALIDATION", f"{campo} es demasiado grande")
    if valor < 0 and not permitir_negativo:
        raise ErrorCupo("VALIDATION", f"{campo} no puede ser negativo")
    if valor == 0 and not permitir_cero:
        raise ErrorCupo("VALIDATION", f"{campo} no puede ser cero")
    return valor


def _texto(valor, campo: str, *, minimo=0, maximo=300) -> str:
    texto = re.sub(r"\s+", " ", str(valor or "")).strip()
    if len(texto) < minimo:
        raise ErrorCupo("VALIDATION", f"{campo} debe tener al menos {minimo} caracteres")
    return texto[:maximo]


def _divipola(valor) -> str | None:
    if valor in (None, ""):
        return None
    texto = str(valor).strip()
    if not re.fullmatch(r"\d{5}", texto):
        raise ErrorCupo("VALIDATION", "municipio_divipola debe ser un código DIVIPOLA de 5 dígitos")
    return texto


def _nit(valor) -> str | None:
    if valor in (None, ""):
        return None
    if isinstance(valor, (bool, list, dict)):
        raise ErrorCupo("VALIDATION", "proveedor_nit debe tener entre 5 y 15 dígitos (sin DV)")
    digitos = re.sub(r"\D", "", str(valor).split("-")[0])
    if not 5 <= len(digitos) <= 15:
        raise ErrorCupo("VALIDATION", "proveedor_nit debe tener entre 5 y 15 dígitos (sin DV)")
    return digitos


def _url_segura(valor) -> str | None:
    """Acepta solo URLs http:// o https:// con host; descarta javascript:, data:, etc."""
    if not isinstance(valor, str):
        return None
    texto = valor.strip()
    if not texto:
        return None
    parsed = urlparse(texto)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return None
    return texto[:500]


def _ahora() -> str:
    return datetime.now(HORA_COLOMBIA).isoformat(timespec="seconds")


def _hash_evento(ev: dict) -> str:
    cuerpo = {k: ev[k] for k in ("libro", "seq", "creado", "tipo", "usuario", "payload", "prev_hash")}
    texto = json.dumps(cuerpo, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


# ── Estado a partir de eventos ────────────────────────────────────────
def _estado_vacio() -> dict:
    return {
        "libro": None,
        "seq": 0,
        "hash": HASH_CERO,
        "fuente": {},
        "orden": [],
        "rubros": {},
        "actores": {},
        "pesos_vigentes": {},
        "tope": {},
        "parametros": be.Parametros().a_dict(),
        "asignaciones": {},
        "necesidades": {},
        "eventos_desde_tope": [],
        "advertencias": [],
        "simulado": False,
        "proyectos": {},
        "proveedores": {},
        "contratos": {},
        "fuente_proyectos": None,
        "ultima_sincronizacion": None,
        "gemelos": None,  # procesos duplicados: se calculan al pedirlos (gemelos_de)
        "bloqueos": [],
        "consultas": [],  # DOCUMENTO_CONSULTADO: quién abrió qué documento de un expediente
    }


def gemelos_de(estado: dict) -> dict[str, list[str]]:
    """Procesos duplicados de SECOP II (integridad.procesos_duplicados), una vez por estado."""
    if estado.get("gemelos") is None:
        estado["gemelos"] = ig.procesos_duplicados(estado["proyectos"])
    return estado["gemelos"]


def aplicar_evento(estado: dict, ev: dict) -> None:
    """Aplica un evento ya validado. Es la única forma de cambiar el estado."""
    tipo, p = ev["tipo"], ev["payload"]
    if tipo == "ESTADO_INICIAL":
        base = p["base"]
        estado["fuente"] = base["fuente"]
        estado["advertencias"] = list(base["advertencias"])
        estado["orden"] = [r["rubro_id"] for r in base["rubros"]]
        estado["rubros"] = {
            r["rubro_id"]: {**r, "necesidad_inicial": r["necesidad"], "obligado_inicial": r["obligado"]}
            for r in base["rubros"]
        }
        estado["actores"] = {}
        for a in base["actores"]:
            actor = estado["actores"].setdefault(
                a["actor_id"],
                {"actor_id": a["actor_id"], "nombre": a["nombre"], "tipo": a["tipo"], "general": 0, "dirigido": {}},
            )
            _sumar_aporte(actor, a["tipo_aporte"], a["rubro_id"], a["monto"])
        estado["pesos_vigentes"] = dict(base["pesos_iniciales"])
        estado["tope"] = {
            "modo": MANUAL_OVERRIDE,
            "motivo": base["motivo_inicial"],
            "usuario": ev["usuario"],
            "seq": ev["seq"],
            "creado": ev["creado"],
        }
        estado["parametros"] = be.Parametros().a_dict()
        estado["asignaciones"] = {}
        estado["necesidades"] = {}
        estado["eventos_desde_tope"] = []
        estado["simulado"] = bool(p.get("escenario") not in (None, "base"))
        estado["proyectos"] = {}
        estado["fuente_proyectos"] = None
        estado["ultima_sincronizacion"] = None
    elif tipo in ("APORTE", "RETIRO_APORTE"):
        actor = estado["actores"].setdefault(
            p["actor_id"],
            {
                "actor_id": p["actor_id"],
                "nombre": p["actor_nombre"],
                "tipo": p["tipo_actor"],
                "general": 0,
                "dirigido": {},
            },
        )
        signo = 1 if tipo == "APORTE" else -1
        _sumar_aporte(actor, p["tipo_aporte"], p.get("rubro_id"), signo * p["monto"])
    elif tipo == "NECESIDAD_REGISTRADA":
        estado["necesidades"][p["necesidad_id"]] = {
            "necesidad_id": p["necesidad_id"],
            "rubro_id": p["rubro_id"],
            "monto": p["monto"],
            "municipio_divipola": p.get("municipio_divipola"),
            "descripcion": p["descripcion"],
            "estado": "PENDIENTE",
            "registro": {"usuario": ev["usuario"], "creado": ev["creado"], "seq": ev["seq"]},
            "verificacion": None,
            "simulado": bool(p.get("simulado")),
        }
    elif tipo == "NECESIDAD_VERIFICADA":
        n = estado["necesidades"][p["necesidad_id"]]
        n["estado"] = "VERIFICADA_UNGRD"
        n["verificacion"] = {
            "usuario": ev["usuario"],
            "creado": ev["creado"],
            "seq": ev["seq"],
            "misma_persona": bool(p.get("misma_persona")),
        }
        estado["rubros"][n["rubro_id"]]["necesidad"] += n["monto"]
    elif tipo in ("PROPUESTA_APROBADA", "TOPE_MANUAL"):
        estado["pesos_vigentes"] = dict(p["pesos"])
        estado["tope"] = {
            "modo": FUZZY_AUTO if tipo == "PROPUESTA_APROBADA" else MANUAL_OVERRIDE,
            "motivo": p["motivo"],
            "usuario": ev["usuario"],
            "seq": ev["seq"],
            "creado": ev["creado"],
        }
        estado["eventos_desde_tope"] = []
    elif tipo == "PARAMETROS":
        estado["parametros"] = p["parametros"]
    elif tipo == "ASIGNACION":
        estado["asignaciones"][p["asignacion_id"]] = {
            **{
                k: p.get(k)
                for k in (
                    "asignacion_id",
                    "rubro_id",
                    "monto",
                    "descripcion",
                    "proveedor_nit",
                    "municipio_divipola",
                    "actor_id",
                    "proyecto_id",
                )
            },
            "estado": "RESERVED",
            "monto_final": None,
            "remanente": 0,
            "usuario": ev["usuario"],
            "creado": ev["creado"],
            "seq": ev["seq"],
            "simulado": bool(p.get("simulado")),
        }
        estado["rubros"][p["rubro_id"]]["obligado"] += p["monto"]
    elif tipo == "CIERRE_ASIGNACION":
        a = estado["asignaciones"][p["asignacion_id"]]
        a["estado"] = p["estado"]
        a["monto_final"] = p["monto_final"]
        a["remanente"] = p["remanente"]
        a["cerrado"] = {"usuario": ev["usuario"], "creado": ev["creado"], "seq": ev["seq"]}
        estado["rubros"][a["rubro_id"]]["obligado"] -= p["remanente"]
    elif tipo == "PROYECTO_REGISTRADO":
        estado["proyectos"][p["proyecto_id"]] = {
            **p["proyecto"],
            "grupo": grupo_de_orden(p["proyecto"].get("entidad_orden")),
            "clasificacion": p["clasificacion"],
            "rubro_id": p["clasificacion"]["rubro_id"],
            "reclasificado": None,
            "registro": {"usuario": ev["usuario"], "creado": ev["creado"], "seq": ev["seq"]},
            "actualizado": None,
        }
        estado["fuente_proyectos"] = p["fuente"]
        estado["gemelos"] = None
    elif tipo == "PROYECTO_ACTUALIZADO":
        proyecto = estado["proyectos"][p["proyecto_id"]]
        for campo, (_antes, despues) in p["cambios"].items():
            proyecto[campo] = despues
        if "entidad_orden" in p["cambios"]:
            proyecto["grupo"] = grupo_de_orden(proyecto.get("entidad_orden"))
        if p.get("clasificacion"):
            proyecto["clasificacion"] = p["clasificacion"]
            proyecto["rubro_id"] = p["clasificacion"]["rubro_id"]
        proyecto["actualizado"] = {"usuario": ev["usuario"], "creado": ev["creado"], "seq": ev["seq"]}
        estado["fuente_proyectos"] = p["fuente"]
        estado["gemelos"] = None
    elif tipo == "PROYECTOS_SINCRONIZADOS":
        estado["fuente_proyectos"] = p["fuente"]
        estado["ultima_sincronizacion"] = {
            "usuario": ev["usuario"],
            "creado": ev["creado"],
            "seq": ev["seq"],
            **{k: p[k] for k in ("en_archivo", "registrados", "actualizados", "ausentes")},
            "duplicados": p.get("duplicados"),
        }
    elif tipo == "PROYECTO_RECLASIFICADO":
        proyecto = estado["proyectos"][p["proyecto_id"]]
        proyecto["rubro_id"] = p["rubro_id"]
        proyecto["reclasificado"] = {
            "antes": p["antes"],
            "motivo": p["motivo"],
            "usuario": ev["usuario"],
            "creado": ev["creado"],
            "seq": ev["seq"],
        }
    elif tipo == "PROVEEDOR_EVALUADO":
        anterior = estado["proveedores"].get(p["nit"], {})
        estado["proveedores"][p["nit"]] = {
            **{k: p.get(k) for k in CAMPOS_EVALUACION},
            "evaluado": {"usuario": ev["usuario"], "creado": ev["creado"], "seq": ev["seq"]},
            "evaluaciones": anterior.get("evaluaciones", 0) + 1,
            "postulaciones": anterior.get("postulaciones", []),
        }
        # Una evaluación nueva cambia la evidencia: los avales dados sobre la anterior dejan de valer.
        for pid in anterior.get("postulaciones", []):
            for x in estado["proyectos"].get(pid, {}).get("postulantes", []):
                if x["nit"] == p["nit"] and x.get("aval"):
                    x["aval"] = None
    elif tipo == "PROVEEDOR_POSTULADO":
        estado["proveedores"][p["nit"]]["postulaciones"].append(p["proyecto_id"])
        estado["proyectos"][p["proyecto_id"]].setdefault("postulantes", []).append(
            {
                "nit": p["nit"],
                "razon_social": p["razon_social"],
                "puntaje": p["puntaje"],
                "seq": ev["seq"],
                "aval": None,
            }
        )
    elif tipo == "POSTULACION_AVALADA":
        x = next(x for x in estado["proyectos"][p["proyecto_id"]]["postulantes"] if x["nit"] == p["nit"])
        x["aval"] = {
            "decision": p["decision"],
            "observacion": p["observacion"],
            "usuario": ev["usuario"],
            "creado": ev["creado"],
            "seq": ev["seq"],
        }
    elif tipo == "FRACCIONAMIENTO_AVALADO":
        estado["proyectos"][p["proyecto_id"]].setdefault("avales_fraccionamiento", {})[p["nit"]] = {
            **{k: p[k] for k in ("decision", "observacion", "contratos", "total", "umbral", "valor")},
            "usuario": ev["usuario"],
            "creado": ev["creado"],
            "seq": ev["seq"],
        }
    elif tipo in EVENTOS_CONTRATO:
        _aplicar_contrato(estado, ev)
    elif tipo == "BLOQUEO_REGISTRADO":
        campos = (
            "regla",
            "operacion",
            "motivo",
            "objeto",
            "contrato_id",
            "proyecto_id",
            "nit",
            "detalles",
            "grupo_actor",
        )
        estado["bloqueos"].append(
            {k: p.get(k) for k in campos}
            | {"usuario": ev["usuario"], "creado": ev["creado"], "seq": ev["seq"], "hash": ev["hash"]}
        )
    elif tipo == "DOCUMENTO_CONSULTADO":
        estado.setdefault("consultas", []).append(
            {k: p.get(k) for k in ("nit", "documento", "detalle", "huella", "grupo_actor")}
            | {"usuario": ev["usuario"], "creado": ev["creado"], "seq": ev["seq"], "hash": ev["hash"]}
        )
    else:
        raise ValueError(f"Tipo de evento desconocido: {tipo}")

    if tipo in MOTIVO_RECALCULO:
        estado["eventos_desde_tope"].append(tipo)
    estado["libro"] = ev["libro"]
    estado["seq"] = ev["seq"]
    estado["hash"] = ev["hash"]


EVENTOS_CONTRATO = (
    "CONTRATO_ADJUDICADO",
    "DOCUMENTO_CARGADO",
    "AVANCE_REPORTADO",
    "AVANCE_AUDITADO",
    "PAGO_REGISTRADO",
    "CIERRE_SOLICITADO",
    "CIERRE_DEVUELTO",
    "CONTRATO_FINALIZADO",
    "ESTADO_REPORTADO",
    "GASTO_REPORTADO",
    "PRECIOS_REVISADOS",
    "PRECIOS_AVALADOS",
    "RECIBIDO_CONFIRMADO",
)


def _aplicar_contrato(estado: dict, ev: dict) -> None:
    tipo, p = ev["tipo"], ev["payload"]
    quien = {"usuario": ev["usuario"], "creado": ev["creado"], "seq": ev["seq"]}
    if tipo == "CONTRATO_ADJUDICADO":
        campos = ("contrato_id", "proyecto_id", "nit", "razon_social", "valor", "plazo_dias", "fecha_inicio")
        estado["contratos"][p["contrato_id"]] = {
            **{k: p[k] for k in campos},
            "fecha_fin": p["fecha_fin"],
            "asignacion_id": p["asignacion_id"],
            "aval": p.get("aval"),
            "fraccionamiento": p.get("fraccionamiento"),
            "hitos": [{**h, "pct_aprobado": 0} for h in p["hitos"]],
            "estado": "RESERVED",
            "documentos": [],
            "avances": {},
            "pagos": [],
            "pagado": 0,
            "estados": [],
            "gastos": [],
            "gastado": 0,
            "recibidos": [],
            "recibido": 0,
            "cierre": None,
            "finalizado": None,
            "adjudicado": quien,
        }
        estado["proyectos"][p["proyecto_id"]]["contrato_id"] = p["contrato_id"]
        return
    c = estado["contratos"][p["contrato_id"]]
    if tipo == "DOCUMENTO_CARGADO":
        c["documentos"].append(
            {k: p.get(k) for k in ("hash", "tipo_documento", "bytes", "mime", "hito_id", "autor")}
            | quien
            | {"evento_hash": ev["hash"]}
        )
    elif tipo == "AVANCE_REPORTADO":
        c["avances"][p["avance_id"]] = {
            **{k: p.get(k) for k in ("avance_id", "hito_id", "pct", "documentos", "nota")},
            "estado": "EN_REVISION",
            "auditoria": None,
            **quien,
        }
    elif tipo == "AVANCE_AUDITADO":
        av = c["avances"][p["avance_id"]]
        av["estado"] = p["decision"]
        av["auditoria"] = {"pct_aprobado": p["pct_aprobado"], "observacion": p.get("observacion")} | quien
        if p["decision"] == "APROBADO":
            hito = next(h for h in c["hitos"] if h["hito_id"] == av["hito_id"])
            hito["pct_aprobado"] = max(hito["pct_aprobado"], p["pct_aprobado"])
    elif tipo == "PAGO_REGISTRADO":
        c["pagos"].append({k: p.get(k) for k in ("pago_id", "monto", "documento", "nota")} | quien)
        c["pagado"] += p["monto"]
        c["estado"] = "PARTIAL"
    elif tipo == "ESTADO_REPORTADO":
        campos = ("estado_id", "corte", "semaforo", "resumen", "logros", "problemas", "pct_estimado", "documentos")
        c["estados"].append({k: p.get(k) for k in campos} | quien)
    elif tipo == "GASTO_REPORTADO":
        campos = ("gasto_id", "concepto", "monto", "fecha", "descripcion", "documentos", "hito_id")
        c["gastos"].append({k: p.get(k) for k in campos} | quien)
        c["gastado"] += p["monto"]
    elif tipo == "RECIBIDO_CONFIRMADO":
        campos = ("recibido_id", "hito_id", "valor", "fecha", "descripcion", "documentos", "ubicacion", "grupo_actor")
        c.setdefault("recibidos", []).append({k: p.get(k) for k in campos} | quien | {"evento_hash": ev["hash"]})
        c["recibido"] = c.get("recibido", 0) + p["valor"]
    elif tipo == "CIERRE_SOLICITADO":
        c["cierre"] = {"estado": "SOLICITADO", "documentos": p["documentos"], "nota": p.get("nota"), **quien}
    elif tipo == "CIERRE_DEVUELTO":
        c["cierre"] = {**c["cierre"], "estado": "DEVUELTO", "observacion": p["observacion"], "devuelto": quien}
    elif tipo == "PRECIOS_REVISADOS":
        campos = ("revision_id", "documento", "semaforo", "puntaje", "valor_total", "sobrecosto_estimado", "items")
        c.setdefault("revisiones_precio", {})[p["revision_id"]] = {
            **{
                k: p.get(k)
                for k in campos
                + ("sin_referencia", "fuente", "semaforo_precio", "factura", "dian", "motivos", "validacion", "avance")
                + ("parecidas", "rues")
            },
            "aval": None,
            **quien,
            "evento_hash": ev["hash"],
        }
    elif tipo == "PRECIOS_AVALADOS":
        r = c["revisiones_precio"][p["revision_id"]]
        r["aval"] = {"decision": p["decision"], "observacion": p["observacion"]} | quien
    elif tipo == "CONTRATO_FINALIZADO":
        c["estado"] = p["estado"]
        c["finalizado"] = {
            k: p.get(k) for k in ("pagado", "liberado", "anticipado", "observacion", "pct_fisico")
        } | quien
        if c["cierre"]:
            c["cierre"]["estado"] = "APROBADO"


def entidades_de(ev: dict, grupo_proyecto: dict[str, str | None] | None = None) -> set[str]:
    """Entidades que toca un evento ("rubro:SALUD", "proyecto:CO1.REQ.1", "grupo:NACION"…), para su historia.

    El grupo de un evento es el de quien lo escribió (`grupo_actor`) y el del proyecto que toca.
    """
    p = ev["payload"]
    claves = (
        ("rubro", "rubro_id"),
        ("proyecto", "proyecto_id"),
        ("asignacion", "asignacion_id"),
        ("necesidad", "necesidad_id"),
        ("actor", "actor_id"),
        ("proveedor", "nit"),
        ("contrato", "contrato_id"),
    )
    refs = {f"{nombre}:{p[campo]}" for nombre, campo in claves if p.get(campo)}
    if ev["tipo"] == "PROYECTO_RECLASIFICADO" and p.get("antes"):
        refs.add(f"rubro:{p['antes']}")
    if (p.get("clasificacion") or {}).get("rubro_id"):
        refs.add(f"rubro:{p['clasificacion']['rubro_id']}")
    grupos = {p.get("grupo_actor")}
    if ev["tipo"] == "PROYECTO_REGISTRADO":
        grupos.add(grupo_de_orden(p["proyecto"].get("entidad_orden")))
    elif p.get("proyecto_id") and grupo_proyecto:
        grupos.add(grupo_proyecto.get(p["proyecto_id"]))
    refs |= {f"grupo:{g}" for g in grupos if g}
    return refs


def _reservado_por_proyecto(estado: dict) -> dict[str, int]:
    """Lo comprometido por proyecto: reservas abiertas por su monto, cerradas por lo facturado."""
    total: dict[str, int] = {}
    for a in estado["asignaciones"].values():
        if a.get("proyecto_id"):
            monto = a["monto"] if a["estado"] == "RESERVED" else (a["monto_final"] or 0)
            total[a["proyecto_id"]] = total.get(a["proyecto_id"], 0) + monto
    return total


def cargar_proyectos(ruta: str | Path) -> dict:
    """Lee y valida el archivo de proyectos de SECOP II. No escribe nada."""
    ruta = Path(ruta)
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        crudos = datos["proyectos"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ErrorCupo("VALIDATION", f"Archivo de proyectos ilegible: {ruta.name}") from e
    proyectos, vistos = [], set()
    for i, c in enumerate(crudos):
        if not isinstance(c, dict):
            raise ErrorCupo("VALIDATION", f"Proyecto {i} debe ser un objeto JSON")
        pid = str(c.get("proyecto_id", ""))
        if not _ID_PROYECTO.match(pid) or pid in vistos:
            raise ErrorCupo("VALIDATION", f"Proyecto {i} con id inválido o repetido: {pid!r}")
        vistos.add(pid)
        if c.get("relacion_sismo") not in (pr.DIRECTA, pr.PROBABLE):
            raise ErrorCupo("VALIDATION", f"Proyecto {pid}: relacion_sismo inválida")
        p = {k: c.get(k) for k in CAMPOS_PROYECTO}
        for campo in ("precio_base", "valor_adjudicado", "respuestas", "proveedores_unicos"):
            p[campo] = _entero(c.get(campo) or 0, campo, permitir_cero=True)
        p["municipio_divipola"] = _divipola(c.get("municipio_divipola"))
        p["abierto"], p["adjudicado"] = bool(c.get("abierto")), bool(c.get("adjudicado"))
        p["descripcion"] = pr.limpiar_descripcion(c.get("descripcion"))
        p["url"] = _url_segura(c.get("url"))
        for campo in (
            "referencia",
            "entidad",
            "departamento",
            "ciudad",
            "municipio_nombre",
            "modalidad",
            "tipo_contrato",
            "fase",
            "estado",
        ):
            p[campo] = str(p[campo])[:200] if p[campo] is not None else None
        proyectos.append(p)
    fuente = dict(datos.get("fuente") or {})
    if "url" in fuente:
        fuente["url"] = _url_segura(fuente.get("url"))
    fuente.update(
        {
            "archivo": ruta.name,
            "sha256": _sha256_archivo(ruta),
            "version_reglas_filtro": (datos.get("filtro") or {}).get("version_reglas"),
            "simulado": bool(datos.get("simulado")),
        }
    )
    return {"fuente": fuente, "proyectos": proyectos}


def _sumar_aporte(actor: dict, tipo_aporte: str, rubro_id: str | None, monto: int) -> None:
    if tipo_aporte == "GENERAL":
        actor["general"] += monto
    else:
        actor["dirigido"][rubro_id] = actor["dirigido"].get(rubro_id, 0) + monto


# ── Vista: lo que ven la API y la pantalla ────────────────────────────
def _totales_aportes(estado: dict) -> tuple[int, dict[str, int]]:
    general = sum(a["general"] for a in estado["actores"].values())
    dirigido = {k: 0 for k in estado["orden"]}
    for a in estado["actores"].values():
        for k, v in a["dirigido"].items():
            dirigido[k] += v
    return general, dirigido


def _entradas(estado: dict, dirigido: dict[str, int]) -> list[be.RubroEntrada]:
    return [
        be.RubroEntrada(
            rubro_id=k,
            necesidad=estado["rubros"][k]["necesidad"],
            obligado=estado["rubros"][k]["obligado"],
            dirigido=dirigido[k],
            urgencia=estado["rubros"][k]["urgencia"],
            severidad=estado["rubros"][k]["severidad"],
            vulnerabilidad=estado["rubros"][k]["vulnerabilidad"],
        )
        for k in estado["orden"]
    ]


def topes_vigentes(estado: dict) -> dict:
    """Topes con los porcentajes vigentes sobre la plata que hay hoy."""
    total_general, dirigido = _totales_aportes(estado)
    partes = be.topes_con_pesos(total_general, estado["pesos_vigentes"])
    rubros = {}
    for k in estado["orden"]:
        r = estado["rubros"][k]
        tope = dirigido[k] + partes.get(k, 0)
        rubros[k] = {"tope": tope, "general": partes.get(k, 0), "dirigido": dirigido[k]}
        rubros[k].update(be.estado_rubro(tope, r["obligado"], r["necesidad"]))
    return {
        "total_general": total_general,
        "total": total_general + sum(dirigido.values()),
        "reserva": partes.get(be.RESERVA, 0),
        "rubros": rubros,
    }


def construir_vista(estado: dict) -> dict:
    vig = topes_vigentes(estado)
    total_general, dirigido = _totales_aportes(estado)
    parametros = be.Parametros.desde_dict(estado["parametros"])
    prop = be.proponer_cupos(_entradas(estado, dirigido), total_general, parametros)
    total = vig["total"]
    propuesta_por_rubro = {p["rubro_id"]: p for p in prop["rubros"]}

    reservado_proyecto = _reservado_por_proyecto(estado)
    por_rubro: dict[str | None, dict] = {}
    for proy in estado["proyectos"].values():
        x = por_rubro.setdefault(proy["rubro_id"], {"n": 0, "abiertos": 0, "precio_base": 0, "reservado": 0})
        x["n"] += 1
        x["abiertos"] += int(proy["abierto"])
        x["precio_base"] += proy["precio_base"]
        x["reservado"] += reservado_proyecto.get(proy["proyecto_id"], 0)
    vacio = {"n": 0, "abiertos": 0, "precio_base": 0, "reservado": 0}
    por_grupo = {g: {"n": 0, "precio_base": 0, "reservado": 0} for g in GRUPOS}
    for proy in estado["proyectos"].values():
        if proy.get("grupo") in por_grupo:
            x = por_grupo[proy["grupo"]]
            x["n"] += 1
            x["precio_base"] += proy["precio_base"]
            x["reservado"] += reservado_proyecto.get(proy["proyecto_id"], 0)

    rubros = []
    max_cambio = 0.0
    for k in estado["orden"]:
        r = estado["rubros"][k]
        v = vig["rubros"][k]
        p = propuesta_por_rubro[k]
        pct_vigente = be.pct(v["tope"], total)
        cambio = round(p["pct_total"] - pct_vigente, 2)
        max_cambio = max(max_cambio, abs(cambio))
        rubros.append(
            {
                "rubro_id": k,
                "nombre": r["nombre"],
                "macro_bloque": r["macro_bloque"],
                "es_obra_civil": r["es_obra_civil"],
                "banda_diagnostico": r["banda_diagnostico"],
                "peso_politica_pct": r["peso_politica_pct"],
                "necesidad": r["necesidad"],
                "necesidad_inicial": r["necesidad_inicial"],
                "necesidad_fase": p["necesidad_fase"],
                "obligado": r["obligado"],
                "dirigido": dirigido[k],
                "cobertura_pct": be.pct(r["obligado"], r["necesidad"]),
                "variables": {
                    "urgencia": r["urgencia"],
                    "severidad": r["severidad"],
                    "vulnerabilidad": r["vulnerabilidad"],
                    "estimadas": r["variables_estimadas"],
                },
                "prioridad": p["prioridad"],
                "proyectos": por_rubro.get(k, vacio),
                "vigente": {
                    "tope": v["tope"],
                    "pct_total": pct_vigente,
                    "pct_bolsa_general": round(100.0 * v["general"] / vig["total_general"], 4)
                    if vig["total_general"]
                    else 0.0,
                    "disponible": v["disponible"],
                    "deficit": v["deficit"],
                    "excedente": v["excedente"],
                    "estado": v["estado"],
                },
                "propuesta": {
                    "tope": p["tope"],
                    "pct_total": p["pct_total"],
                    "pct_plata_libre": p["pct_plata_libre"],
                    "agregado": p["agregado"],
                    "piso": p["piso"],
                    "disponible": p["disponible"],
                    "deficit": p["deficit"],
                    "estado": p["estado"],
                    "cambio_pp": cambio,
                },
            }
        )

    motivos = []
    if max_cambio >= 0.5:
        motivos.append(f"La propuesta difusa cambia algún rubro en {max_cambio:.1f} puntos del total")
    for tipo in dict.fromkeys(estado["eventos_desde_tope"]):
        motivos.append(MOTIVO_RECALCULO[tipo])
    llenos = [x["rubro_id"] for x in rubros if x["vigente"]["estado"] == be.BLOCKED_CAP]
    if llenos:
        motivos.append("Rubros con el cupo lleno: " + ", ".join(llenos))
    congelados = [x["rubro_id"] for x in rubros if x["vigente"]["estado"] == be.FROZEN_DEFICIT]
    if congelados:
        motivos.append("Rubros en déficit (FROZEN_DEFICIT): " + ", ".join(congelados))
    con_cola = [x["rubro_id"] for x in rubros if x["vigente"]["excedente"] > 0]
    if con_cola:
        motivos.append("Plata por encima de la necesidad en: " + ", ".join(con_cola))
    sugerido = max_cambio >= 0.5 or bool(congelados) or bool(con_cola)

    obligado = sum(x["obligado"] for x in rubros)
    necesidad = sum(x["necesidad"] for x in rubros)
    asignaciones = sorted(estado["asignaciones"].values(), key=lambda a: a["seq"], reverse=True)
    necesidades = sorted(estado["necesidades"].values(), key=lambda n: n["registro"]["seq"], reverse=True)
    return {
        "libro": estado["libro"],
        "version": estado["seq"],
        "hash_cabeza": estado["hash"],
        "moneda": "COP",
        "simulado": estado["simulado"],
        "fuente": estado["fuente"],
        "tope_vigente": estado["tope"],
        "parametros": estado["parametros"],
        "totales": {
            "total": total,
            "general": total_general,
            "dirigido": sum(dirigido.values()),
            "necesidad": necesidad,
            "obligado": obligado,
            "cobertura_pct": be.pct(obligado, necesidad),
            "disponible": sum(x["vigente"]["disponible"] for x in rubros),
            "deficit": sum(x["vigente"]["deficit"] for x in rubros),
            "reserva_vigente": vig["reserva"],
            "bolsa_libre": prop["bolsa_libre"],
            "reserva_propuesta": prop["reserva"],
            "deficit_global": prop["deficit_global"],
        },
        "proyectos": {
            "n": len(estado["proyectos"]),
            "sin_clasificar": por_rubro.get(None, vacio)["n"],
            "precio_base": sum(x["precio_base"] for x in por_rubro.values()),
            "con_reserva": len(reservado_proyecto),
            "fuente": estado["fuente_proyectos"],
            "ultima_sincronizacion": estado["ultima_sincronizacion"],
            "por_grupo": por_grupo,
        },
        "proveedores": {
            "evaluados": len(estado["proveedores"]),
            "habilitados": sum(1 for x in estado["proveedores"].values() if x["habilitado"]),
            "por_semaforo": dict(Counter(x["semaforo"] for x in estado["proveedores"].values())),
            "postulaciones": sum(len(x["postulaciones"]) for x in estado["proveedores"].values()),
        },
        "rubros": rubros,
        "recalculo": {"sugerido": sugerido, "cambio_max_pp": max_cambio, "motivos": motivos},
        "actores": sorted(
            (
                {
                    "actor_id": a["actor_id"],
                    "nombre": a["nombre"],
                    "tipo": a["tipo"],
                    "general": a["general"],
                    "dirigido": {k: v for k, v in a["dirigido"].items() if v},
                    "total": a["general"] + sum(a["dirigido"].values()),
                }
                for a in estado["actores"].values()
            ),
            key=lambda a: -a["total"],
        ),
        "asignaciones": asignaciones,
        "necesidades": necesidades,
        "advertencias": estado["advertencias"],
    }


# ── Libro persistente ─────────────────────────────────────────────────
_ESQUEMA = """
CREATE TABLE IF NOT EXISTS cupos_eventos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    libro       INTEGER NOT NULL,
    seq         INTEGER NOT NULL,
    creado      TEXT    NOT NULL,
    tipo        TEXT    NOT NULL,
    tipo_ledger TEXT    NOT NULL,
    usuario     TEXT    NOT NULL,
    payload     TEXT    NOT NULL,
    prev_hash   TEXT    NOT NULL,
    hash        TEXT    NOT NULL UNIQUE,
    UNIQUE (libro, seq)
);
-- Quién pertenece a qué grupo. Solo se agregan filas: la vigente es la última por correo.
CREATE TABLE IF NOT EXISTS cupos_grupos (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    email        TEXT    NOT NULL,
    grupo        TEXT,
    asignado_por TEXT    NOT NULL,
    creado       TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS cupos_grupos_email ON cupos_grupos (email, id);
-- Nombre original de los documentos de los contratos. En el libro solo va su hash.
CREATE TABLE IF NOT EXISTS cupos_archivos (
    hash   TEXT PRIMARY KEY,
    nombre TEXT NOT NULL,
    creado TEXT NOT NULL
);
"""


class Libro:
    """Libro de cupos en SQLite. Seguro entre hilos y entre procesos."""

    def __init__(
        self,
        ruta_db: str | Path,
        ruta_base: str | Path,
        ruta_demo: str | Path | None = None,
        exigir_doble_validacion: bool = False,
        ruta_proyectos: str | Path | None = None,
    ):
        self.ruta_db = Path(ruta_db)
        self.ruta_proyectos = Path(ruta_proyectos) if ruta_proyectos else None
        self._escritos: list[str] = []
        self.ruta_base = Path(ruta_base)
        self.ruta_demo = Path(ruta_demo) if ruta_demo else None
        self.exigir_doble_validacion = exigir_doble_validacion
        self._candado = threading.RLock()
        self.ruta_db.parent.mkdir(parents=True, exist_ok=True)
        self._grupo_actual: str | None = None
        with contextlib.closing(self._conectar()) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(_ESQUEMA)

    # -- infraestructura
    def _conectar(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.ruta_db, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    @staticmethod
    def _fila_a_evento(fila: sqlite3.Row) -> dict:
        ev = dict(fila)
        ev["payload"] = json.loads(ev["payload"])
        return ev

    def _libro_actual(self, conn: sqlite3.Connection) -> int | None:
        fila = conn.execute("SELECT MAX(libro) AS libro FROM cupos_eventos").fetchone()
        return fila["libro"]

    def _eventos_de(self, conn: sqlite3.Connection, libro: int) -> list[dict]:
        filas = conn.execute("SELECT * FROM cupos_eventos WHERE libro = ? ORDER BY seq", (libro,)).fetchall()
        return [self._fila_a_evento(f) for f in filas]

    def _ultimo_hash(self, conn: sqlite3.Connection) -> str:
        fila = conn.execute("SELECT hash FROM cupos_eventos ORDER BY id DESC LIMIT 1").fetchone()
        return fila["hash"] if fila else HASH_CERO

    def _escribir(self, conn, estado: dict, libro: int, tipo: str, payload: dict, usuario: str) -> dict:
        if self._grupo_actual and "grupo_actor" not in payload:
            payload["grupo_actor"] = self._grupo_actual
        ev = {
            "libro": libro,
            "seq": estado["seq"] + 1 if estado["libro"] == libro else 1,
            "creado": _ahora(),
            "tipo": tipo,
            "usuario": usuario,
            "payload": payload,
            "prev_hash": estado["hash"] if estado["libro"] == libro else self._ultimo_hash(conn),
        }
        ev["hash"] = _hash_evento(ev)
        self._escritos.append(tipo)
        conn.execute(
            "INSERT INTO cupos_eventos (libro, seq, creado, tipo, tipo_ledger, usuario, payload, prev_hash, hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ev["libro"],
                ev["seq"],
                ev["creado"],
                tipo,
                TIPO_LEDGER[tipo],
                usuario,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                ev["prev_hash"],
                ev["hash"],
            ),
        )
        aplicar_evento(estado, ev)
        return ev

    def _abrir_libro(self, conn, usuario: str, escenario: str) -> dict:
        libro = (self._libro_actual(conn) or 0) + 1
        estado = _estado_vacio()
        base = cargar_diagnostico(self.ruta_base)
        self._escribir(conn, estado, libro, "ESTADO_INICIAL", {"escenario": escenario, "base": base}, usuario)
        if self.ruta_proyectos and self.ruta_proyectos.exists():
            for tipo, payload in self._op_sincronizar_proyectos(estado, {}, usuario):
                self._escribir(conn, estado, libro, tipo, payload, usuario)
        if escenario == "demo":
            if not self.ruta_demo or not self.ruta_demo.exists():
                raise ErrorCupo("NOT_FOUND", "No hay escenario de demostración configurado")
            guion = json.loads(self.ruta_demo.read_text(encoding="utf-8"))
            for paso in guion["operaciones"]:
                datos = {k: v for k, v in paso.items() if k not in ("op", "usuario", "grupo")}
                quien = paso.get("usuario", "escenario-demo")
                for tipo, payload in self._preparar(paso["op"], estado, datos, quien):
                    payload["simulado"] = True
                    payload["grupo_actor"] = paso.get("grupo", NACION)
                    self._escribir(conn, estado, libro, tipo, payload, quien)
        return estado

    def _transaccion(self, operacion: str, datos: dict, usuario: str) -> dict:
        usuario = _texto(usuario, "usuario", minimo=1, maximo=120)
        with self._candado, contextlib.closing(self._conectar()) as conn:
            self._escritos = []
            conn.execute("BEGIN IMMEDIATE")
            self._grupo_actual = self._grupo_en(conn, usuario)
            try:
                if operacion == "nuevo_libro":
                    estado = self._abrir_libro(conn, usuario, datos.get("escenario", "base"))
                else:
                    estado = self._estado_en(conn, usuario)
                    for tipo, payload in self._preparar(operacion, estado, datos, usuario):
                        self._escribir(conn, estado, estado["libro"], tipo, payload, usuario)
                conn.execute("COMMIT")
            except ErrorCupo as e:
                conn.execute("ROLLBACK")
                if e.regla and operacion != "nuevo_libro":
                    self._registrar_bloqueo(conn, operacion, datos, e, usuario)
                raise
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            finally:
                self._grupo_actual = None
            # Si el libro se abrió en esta misma llamada, lo que trajo al abrirse (p. ej. los proyectos)
            # también se escribió ahora; solo se omite el evento de apertura.
            escritos = [t for t in self._escritos if t != "ESTADO_INICIAL"]
        vista = construir_vista(estado)
        vista["ultima_operacion"] = {
            "operacion": operacion,
            "eventos": len(escritos),
            "por_tipo": {t: escritos.count(t) for t in dict.fromkeys(escritos)},
        }
        return vista

    # Detalles del error que pueden ir al libro con el bloqueo: identificadores y montos, nada más.
    _DETALLES_BLOQUEO = (
        "contrato_id",
        "revision_id",
        "gemelos",
        "contratos",
        "valor",
        "valor_contrato",
        "valor_factura",
        "facturado",
        "pagado_con_factura",
        "capacidad_financiera",
        "comprometido",
        "disponible",
        "precio_base",
        "recibido",
        "recibido_id",
        "aprobado",
        "pagado",
        "pedido",
        "maximo",
        "umbral",
        "umbral_valor",
        "total",
        "ventana_dias",
    )

    def _registrar_bloqueo(self, conn, operacion: str, datos: dict, e: ErrorCupo, usuario: str) -> None:
        """Escribe BLOQUEO_REGISTRADO: una vez por persona, operación, regla y objeto (los reintentos no llenan el libro)."""
        objeto = str(e.objeto or "")[:200]
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.Error:
            log.exception("No se pudo abrir la transacción para registrar el bloqueo %s", e.regla)
            return
        try:
            estado = self._estado_en(conn, usuario)
            clave = (e.regla, operacion, objeto, usuario)
            repetido = any((b["regla"], b["operacion"], b["objeto"], b["usuario"]) == clave for b in estado["bloqueos"])
            if not repetido:
                detalles = {
                    k: v
                    for k, v in e.details.items()
                    if k in self._DETALLES_BLOQUEO
                    and (
                        (isinstance(v, (int, str)) and not isinstance(v, bool))
                        or (isinstance(v, list) and all(isinstance(x, str) for x in v))
                    )
                }
                payload = {
                    "regla": e.regla,
                    "nombre": ig.REGLAS.get(e.regla, e.regla),
                    "operacion": operacion,
                    "motivo": e.message[:400],
                    "objeto": objeto,
                    "detalles": detalles,
                    **{k: datos[k][:60] for k in ("contrato_id", "proyecto_id") if isinstance(datos.get(k), str)},
                }
                if isinstance(datos.get("nit"), str) and _NIT.match(datos["nit"]):
                    payload["nit"] = datos["nit"]
                self._escribir(conn, estado, estado["libro"], "BLOQUEO_REGISTRADO", payload, usuario)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            log.exception("No se pudo registrar el bloqueo %s", e.regla)

    @staticmethod
    def _contrato_activo(estado: dict, proyecto: dict) -> dict | None:
        c = estado["contratos"].get(proyecto.get("contrato_id") or "")
        return c if c and c["estado"] != "CANCELLED" else None

    def _estado_en(self, conn, usuario: str = "sistema") -> dict:
        libro = self._libro_actual(conn)
        if libro is None:
            return self._abrir_libro(conn, usuario, "base")
        estado = _estado_vacio()
        for ev in self._eventos_de(conn, libro):
            aplicar_evento(estado, ev)
        return estado

    def estado(self) -> dict:
        """Estado interno reconstruido (para pruebas y depuración)."""
        with contextlib.closing(self._conectar()) as conn:
            conn.execute("BEGIN")
            try:
                libro = self._libro_actual(conn)
                if libro is not None:
                    estado = _estado_vacio()
                    for ev in self._eventos_de(conn, libro):
                        aplicar_evento(estado, ev)
                    conn.execute("COMMIT")
                    return estado
                conn.execute("ROLLBACK")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        with self._candado, contextlib.closing(self._conectar()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                estado = self._estado_en(conn)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return estado

    # -- consultas
    def vista(self) -> dict:
        return construir_vista(self.estado())

    def eventos(
        self,
        limite: int = 200,
        libro: int | None = None,
        tipo: str | None = None,
        tipo_ledger: str | None = None,
        entidad: str | set[str] | None = None,
        excluir: set[str] | None = None,
        grupo: str | None = None,
    ) -> dict:
        """Eventos del libro, del más reciente al más antiguo, con filtros opcionales.

        `entidad` acepta referencias como "proyecto:CO1.REQ.1" o "rubro:SALUD" (ver
        `entidades_de`); `excluir` quita tipos de evento (p. ej. el registro masivo de proyectos).
        """
        limite = max(1, min(int(limite), 1000))
        entidades = {entidad} if isinstance(entidad, str) else set(entidad or ())
        excluir = set(excluir or ())
        with contextlib.closing(self._conectar()) as conn:
            libro_consulta = libro if libro is not None else self._libro_actual(conn)
            if libro_consulta is None:
                filas = []
            else:
                filas = conn.execute(
                    "SELECT * FROM cupos_eventos WHERE libro = ? ORDER BY seq DESC", (libro_consulta,)
                ).fetchall()
        if libro is None and libro_consulta is None:
            estado_inicial = self.estado()
            libro_consulta = estado_inicial["libro"]
            with contextlib.closing(self._conectar()) as conn:
                filas = conn.execute(
                    "SELECT * FROM cupos_eventos WHERE libro = ? ORDER BY seq DESC", (libro_consulta,)
                ).fetchall()
        libro = libro_consulta
        todos = [self._fila_a_evento(f) for f in filas]
        grupo_proyecto: dict[str, str | None] = {}
        for e in reversed(todos):
            if e["tipo"] == "PROYECTO_REGISTRADO":
                grupo_proyecto[e["payload"]["proyecto_id"]] = grupo_de_orden(
                    e["payload"]["proyecto"].get("entidad_orden")
                )
            elif e["tipo"] == "PROYECTO_ACTUALIZADO" and "entidad_orden" in (e["payload"].get("cambios") or {}):
                grupo_proyecto[e["payload"]["proyecto_id"]] = grupo_de_orden(
                    e["payload"]["cambios"]["entidad_orden"][1]
                )
        eventos, total = [], 0
        por_tipo: dict[str, int] = {}
        por_ledger: dict[str, int] = {}
        por_grupo: dict[str, int] = dict.fromkeys(GRUPOS, 0)
        for ev in todos:
            refs = entidades_de(ev, grupo_proyecto)
            for g in GRUPOS:
                por_grupo[g] += f"grupo:{g}" in refs
            por_tipo[ev["tipo"]] = por_tipo.get(ev["tipo"], 0) + 1
            por_ledger[ev["tipo_ledger"]] = por_ledger.get(ev["tipo_ledger"], 0) + 1
            if (tipo and ev["tipo"] != tipo) or (tipo_ledger and ev["tipo_ledger"] != tipo_ledger):
                continue
            if ev["tipo"] in excluir:
                continue
            if entidades and not (entidades & refs):
                continue
            if grupo and f"grupo:{grupo}" not in refs:
                continue
            total += 1
            if len(eventos) < limite:
                if ev["tipo"] == "ESTADO_INICIAL":
                    ev["payload"] = {"escenario": ev["payload"]["escenario"], "fuente": ev["payload"]["base"]["fuente"]}
                eventos.append(ev)
        return {
            "libro": libro,
            "eventos": eventos,
            "total_filtrado": total,
            "conteo_por_tipo": por_tipo,
            "conteo_por_ledger": por_ledger,
            "conteo_por_grupo": por_grupo,
            "verificacion": self.verificar_cadena(),
        }

    def proyectos(
        self,
        rubro: str | None = None,
        departamento: str | None = None,
        municipio: str | None = None,
        relacion: str | None = None,
        grupo: str | None = None,
        abierto: bool | None = None,
        texto: str | None = None,
        limite: int = 100,
        desde: int = 0,
    ) -> dict:
        """Proyectos del libro con filtros, del más costoso al menos costoso."""
        estado = self.estado()
        reservado = _reservado_por_proyecto(estado)
        gemelos = gemelos_de(estado)
        buscado = pr.normalizar(texto) if texto else ""
        todos = sorted(estado["proyectos"].values(), key=lambda p: (-p["precio_base"], p["proyecto_id"]))
        facetas = {"rubros": {}, "departamentos": {}, "grupos": {}}
        elegidos = []
        for p in todos:
            clave_rubro = p["rubro_id"] or "SIN_CLASIFICAR"
            facetas["rubros"][clave_rubro] = facetas["rubros"].get(clave_rubro, 0) + 1
            depto = p["departamento"] or "No Definido"
            facetas["departamentos"][depto] = facetas["departamentos"].get(depto, 0) + 1
            clave_grupo = p.get("grupo") or "SIN_GRUPO"
            facetas["grupos"][clave_grupo] = facetas["grupos"].get(clave_grupo, 0) + 1
            if grupo and clave_grupo != grupo:
                continue
            if rubro and clave_rubro != rubro:
                continue
            if departamento and depto != departamento:
                continue
            if municipio and p["municipio_divipola"] != municipio:
                continue
            if relacion and p["relacion_sismo"] != relacion:
                continue
            if abierto is not None and p["abierto"] != abierto:
                continue
            if buscado and buscado not in pr.normalizar(
                f"{p['descripcion']} {p['entidad']} {p['referencia']} {p['ciudad']}"
            ):
                continue
            elegidos.append(p)
        limite = max(1, min(int(limite), 500))
        desde = max(0, int(desde))
        pagina = [
            {
                **{k: p[k] for k in CAMPOS_PROYECTO if k not in ("lat", "lon")},
                "rubro_id": p["rubro_id"],
                "grupo": p.get("grupo"),
                "confianza": p["clasificacion"]["confianza"],
                "reclasificado": bool(p["reclasificado"]),
                "reservado": reservado.get(p["proyecto_id"], 0),
                "gemelos": gemelos.get(p["proyecto_id"], []),
            }
            for p in elegidos[desde : desde + limite]
        ]
        return {
            "total": len(elegidos),
            "desde": desde,
            "limite": limite,
            "proyectos": pagina,
            "facetas": facetas,
            "fuente": estado["fuente_proyectos"],
            "libro": estado["libro"],
        }

    def proyecto(self, proyecto_id: str) -> dict:
        """Un proyecto con su clasificación, sus reservas y su historia en el libro."""
        estado = self.estado()
        p = estado["proyectos"].get(proyecto_id)
        if p is None:
            raise ErrorCupo("NOT_FOUND", f"Proyecto desconocido: {proyecto_id}")
        asignaciones = [a for a in estado["asignaciones"].values() if a.get("proyecto_id") == proyecto_id]
        refs = {f"proyecto:{proyecto_id}"} | {f"asignacion:{a['asignacion_id']}" for a in asignaciones}
        historia = self.eventos(limite=200, libro=estado["libro"], entidad=refs)
        return {
            "proyecto": {
                **p,
                "reservado": _reservado_por_proyecto(estado).get(proyecto_id, 0),
                "gemelos": gemelos_de(estado).get(proyecto_id, []),
                "huella": ig.huella_proceso(p),
            },
            "asignaciones": sorted(asignaciones, key=lambda a: a["seq"], reverse=True),
            "historia": historia["eventos"],
            "verificacion": historia["verificacion"],
            "rubros": [{"rubro_id": k, "nombre": estado["rubros"][k]["nombre"]} for k in estado["orden"]],
        }

    def verificar_cadena(self) -> dict:
        """Recalcula los hashes de todos los libros y verifica el encadenamiento."""
        with contextlib.closing(self._conectar()) as conn:
            filas = conn.execute("SELECT * FROM cupos_eventos ORDER BY id").fetchall()
        previo = HASH_CERO
        for f in filas:
            ev = self._fila_a_evento(f)
            if ev["prev_hash"] != previo or _hash_evento(ev) != ev["hash"]:
                return {
                    "ok": False,
                    "eventos": len(filas),
                    "falla_en": {"libro": ev["libro"], "seq": ev["seq"], "tipo": ev["tipo"]},
                }
            previo = ev["hash"]
        return {"ok": True, "eventos": len(filas), "hash_cabeza": previo}

    # -- operaciones públicas
    def aportar(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("aportar", datos, usuario)

    def retirar(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("retirar", datos, usuario)

    def registrar_necesidad(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("registrar_necesidad", datos, usuario)

    def verificar_necesidad(self, necesidad_id: str, usuario: str) -> dict:
        return self._transaccion("verificar_necesidad", {"necesidad_id": necesidad_id}, usuario)

    def reservar(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("reservar", datos, usuario)

    def cerrar_reserva(self, asignacion_id: str, datos: dict, usuario: str) -> dict:
        return self._transaccion("cerrar_reserva", {**datos, "asignacion_id": asignacion_id}, usuario)

    def aprobar_propuesta(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("aprobar_propuesta", datos, usuario)

    def fijar_manual(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("fijar_manual", datos, usuario)

    def fijar_parametros(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("fijar_parametros", datos, usuario)

    # -- grupos
    @staticmethod
    def _grupo_fila_en(conn, email: str | None) -> tuple[bool, str | None]:
        if not isinstance(email, str):
            return False, None
        correo = email.strip().lower()
        if not correo:
            return False, None
        fila = conn.execute(
            "SELECT grupo FROM cupos_grupos WHERE email = ? ORDER BY id DESC LIMIT 1", (correo,)
        ).fetchone()
        return (True, fila["grupo"]) if fila else (False, None)

    @classmethod
    def _grupo_en(cls, conn, email: str | None) -> str | None:
        return cls._grupo_fila_en(conn, email)[1]

    def grupo_de(self, email: str | None) -> str | None:
        with contextlib.closing(self._conectar()) as conn:
            return self._grupo_en(conn, email)

    def grupo_estado(self, email: str | None) -> tuple[bool, str | None]:
        """Devuelve (tiene_registro_explicito, grupo_actual) para distinguir revocación explícita."""
        with contextlib.closing(self._conectar()) as conn:
            return self._grupo_fila_en(conn, email)

    def miembros(self) -> list[dict]:
        """Miembros vigentes de cada grupo (el último cambio por correo; los retirados no salen)."""
        with contextlib.closing(self._conectar()) as conn:
            filas = conn.execute(
                "SELECT g.email, g.grupo, g.asignado_por, g.creado FROM cupos_grupos g"
                " JOIN (SELECT email, MAX(id) AS id FROM cupos_grupos GROUP BY email) u ON u.id = g.id"
                " WHERE g.grupo IS NOT NULL ORDER BY g.grupo, g.email"
            ).fetchall()
        return [dict(f) for f in filas]

    def asignar_grupo(self, email: str, grupo: str | None, asignado_por: str) -> list[dict]:
        """Pone (o quita, con grupo None) a un usuario en un grupo. Queda la historia en la tabla."""
        if not isinstance(email, str):
            raise ErrorCupo("VALIDATION", "Correo inválido")
        email = email.strip().lower()
        if not _EMAIL.match(email):
            raise ErrorCupo("VALIDATION", "Correo inválido")
        if grupo is not None and (not isinstance(grupo, str) or grupo not in GRUPOS):
            raise ErrorCupo("VALIDATION", f"Grupo inválido: {grupo}", {"grupos": list(GRUPOS)})
        asignado_por = _texto(asignado_por, "usuario", minimo=1, maximo=120)
        with self._candado, contextlib.closing(self._conectar()) as conn:
            conn.execute(
                "INSERT INTO cupos_grupos (email, grupo, asignado_por, creado) VALUES (?, ?, ?, ?)",
                (email, grupo, asignado_por, _ahora()),
            )
        return self.miembros()

    def sincronizar_proyectos(self, usuario: str, ruta: str | Path | None = None) -> dict:
        """Registra lo nuevo o cambiado del archivo de proyectos. Con `ruta`, ese archivo pasa a ser
        el vigente (también para los libros nuevos que se abran después)."""
        with self._candado:
            if ruta:
                self.ruta_proyectos = Path(ruta)
            return self._transaccion("sincronizar_proyectos", {}, usuario)

    def reclasificar_proyecto(self, proyecto_id: str, datos: dict, usuario: str) -> dict:
        return self._transaccion("reclasificar_proyecto", {**datos, "proyecto_id": proyecto_id}, usuario)

    def evaluar_proveedor(self, evaluacion: dict, usuario: str) -> dict:
        """Registra la debida diligencia de un proveedor (VENDOR_VET). Si nada cambió desde la
        última evaluación no escribe: el libro guarda cambios, no consultas repetidas."""
        return self._transaccion("evaluar_proveedor", evaluacion, usuario)

    def postular(self, postulacion: dict, usuario: str) -> dict:
        """Postula un proveedor habilitado a un proyecto abierto, con el puntaje del macheo."""
        return self._transaccion("postular", postulacion, usuario)

    def avalar_postulacion(self, datos: dict, usuario: str) -> dict:
        """El auditor (Nación) avala o no la postulación de un proveedor con alertas (SOFT_ALERT_AUDIT).
        Sin aval aprobado ese proveedor no se puede adjudicar."""
        return self._transaccion("avalar_postulacion", datos, usuario)

    def avalar_fraccionamiento(self, datos: dict, usuario: str) -> dict:
        """El auditor (Nación) avala o no un contrato que, con otros de la misma entidad a la misma
        empresa por lo mismo, pasa un umbral que ninguno pasa solo. Sin aval no se adjudica."""
        return self._transaccion("avalar_fraccionamiento", datos, usuario)

    def proveedor(self, nit: str) -> dict | None:
        return self.estado()["proveedores"].get(str(nit))

    def registrar_consulta(self, datos: dict, usuario: str) -> bool:
        """Deja en el libro que alguien abrió un documento del expediente de un proveedor
        ({nit, documento: RUT|CAMARA_COMERCIO|REPORTE|CAPTURA, huella, detalle?}). Una vez por
        persona, documento y día. Devuelve True si escribió el evento."""
        vista = self._transaccion("registrar_consulta", datos, usuario)
        return bool(vista["ultima_operacion"]["eventos"])

    # -- lectura para el explorador de la cadena
    def evento(self, seq: int, libro: int | None = None) -> dict | None:
        """Un evento con sus vecinos: el hash del anterior y del siguiente, la altura del libro y si su
        hash y su enlace con el anterior se recalculan iguales."""
        seq = int(seq)
        with contextlib.closing(self._conectar()) as conn:
            libro = libro if libro is not None else self._libro_actual(conn)
            if libro is None:
                return None
            filas = conn.execute(
                "SELECT * FROM cupos_eventos WHERE libro = ? AND seq BETWEEN ? AND ? ORDER BY seq",
                (libro, seq - 1, seq + 1),
            ).fetchall()
            altura = conn.execute("SELECT MAX(seq) FROM cupos_eventos WHERE libro = ?", (libro,)).fetchone()[0]
        por_seq = {f["seq"]: self._fila_a_evento(f) for f in filas}
        ev = por_seq.get(seq)
        if ev is None:
            return None
        anterior, siguiente = por_seq.get(seq - 1), por_seq.get(seq + 1)
        enlazado = anterior is None or ev["prev_hash"] == anterior["hash"]
        return {
            "evento": ev,
            "altura": altura,
            "siguiente_hash": siguiente["hash"] if siguiente else None,
            "integro": enlazado and _hash_evento(ev) == ev["hash"],
        }

    def eventos_pagina(
        self, hasta: int | None = None, n: int = 25, tipo_ledger: str | None = None, excluir: set[str] | None = None
    ) -> dict:
        """Eventos del libro actual, del más reciente hacia atrás desde `hasta` (incluido)."""
        n = max(1, min(int(n), 100))
        excluir = sorted(set(excluir or ()))
        with contextlib.closing(self._conectar()) as conn:
            libro = self._libro_actual(conn)
            if libro is None:
                return {"libro": None, "altura": 0, "eventos": [], "siguiente": None}
            altura = conn.execute("SELECT MAX(seq) FROM cupos_eventos WHERE libro = ?", (libro,)).fetchone()[0]
            sql, args = "SELECT * FROM cupos_eventos WHERE libro = ? AND seq <= ?", [libro, int(hasta or altura)]
            if tipo_ledger:
                sql += " AND tipo_ledger = ?"
                args.append(tipo_ledger)
            if excluir:
                sql += f" AND tipo NOT IN ({','.join('?' * len(excluir))})"
                args += excluir
            filas = conn.execute(sql + " ORDER BY seq DESC LIMIT ?", (*args, n + 1)).fetchall()
        eventos = [self._fila_a_evento(f) for f in filas[:n]]
        return {
            "libro": libro,
            "altura": altura,
            "eventos": eventos,
            "siguiente": filas[n]["seq"] if len(filas) > n else None,
        }

    def buscar_hash(self, prefijo: str, limite: int = 5) -> list[int]:
        """Números de evento (libro actual) cuyo hash empieza por `prefijo` (8 a 64 caracteres hex)."""
        prefijo = str(prefijo or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{8,64}", prefijo):
            return []
        with contextlib.closing(self._conectar()) as conn:
            libro = self._libro_actual(conn)
            if libro is None:
                return []
            filas = conn.execute(
                "SELECT seq FROM cupos_eventos WHERE libro = ? AND hash LIKE ? ORDER BY seq LIMIT ?",
                (libro, prefijo + "%", int(limite)),
            ).fetchall()
        return [f["seq"] for f in filas]

    # -- ejecución de contratos (portal del proveedor y PMO)
    def adjudicar(self, datos: dict, usuario: str) -> dict:
        """Adjudica un proceso a un proveedor que se postuló: reserva el cupo y abre el contrato."""
        return self._transaccion("adjudicar", datos, usuario)

    def cargar_documento(self, datos: dict, usuario: str, nombre: str | None = None) -> dict:
        """Registra un documento del contrato. En el libro va su hash; el nombre queda aparte."""
        vista = self._transaccion("cargar_documento", datos, usuario)
        if nombre:
            limpio = re.sub(r"[\x00-\x1f/\\]+", " ", str(nombre)).strip()[:150] or None
            if limpio:
                with contextlib.closing(self._conectar()) as conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO cupos_archivos (hash, nombre, creado) VALUES (?, ?, ?)",
                        (datos["hash"], limpio, _ahora()),
                    )
                    conn.commit()
        return vista

    def nombres_archivos(self, hashes) -> dict[str, str]:
        hashes = [h for h in hashes if isinstance(h, str) and _SHA256.match(h)]
        if not hashes:
            return {}
        with contextlib.closing(self._conectar()) as conn:
            filas = conn.execute(
                f"SELECT hash, nombre FROM cupos_archivos WHERE hash IN ({','.join('?' * len(hashes))})", hashes
            ).fetchall()
        return {f[0]: f[1] for f in filas}

    def reportar_avance(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("reportar_avance", datos, usuario)

    def auditar_avance(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("auditar_avance", datos, usuario)

    def registrar_pago(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("registrar_pago", datos, usuario)

    def reportar_estado(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("reportar_estado", datos, usuario)

    def reportar_gasto(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("reportar_gasto", datos, usuario)

    def confirmar_recibido(self, datos: dict, usuario: str) -> dict:
        """Constancia de recibido: alguien de la entidad que no adjudicó el contrato confirma lo
        entregado, con acta o fotos ya cargadas y la ubicación (guía §4.3)."""
        return self._transaccion("confirmar_recibido", datos, usuario)

    def solicitar_cierre(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("solicitar_cierre", datos, usuario)

    def revisar_precios(self, datos: dict, usuario: str) -> dict:
        """Compara los precios unitarios de una factura del contrato con la Tienda Virtual del
        Estado (gráfico de control a valor presente) y deja el resultado en el libro."""
        return self._transaccion("revisar_precios", datos, usuario)

    def avalar_precios(self, datos: dict, usuario: str) -> dict:
        """El auditor (Nación) avala o rechaza una factura con alerta de precio. Un HARD_BLOCK solo
        se puede rechazar: esa factura no se paga."""
        return self._transaccion("avalar_precios", datos, usuario)

    def finalizar_contrato(self, datos: dict, usuario: str) -> dict:
        return self._transaccion("finalizar_contrato", datos, usuario)

    def nuevo_libro(self, escenario: str, usuario: str) -> dict:
        if escenario not in ("base", "demo"):
            raise ErrorCupo("VALIDATION", "El escenario debe ser 'base' o 'demo'")
        return self._transaccion("nuevo_libro", {"escenario": escenario}, usuario)

    # -- validación de cada operación: devuelve los eventos a escribir
    def _preparar(self, operacion: str, estado: dict, datos: dict, usuario: str) -> list[tuple[str, dict]]:
        preparar = getattr(self, f"_op_{operacion}", None)
        if preparar is None:
            raise ErrorCupo("VALIDATION", f"Operación desconocida: {operacion}")
        if datos is not None and not isinstance(datos, dict):
            raise ErrorCupo("VALIDATION", "Los datos de la operación deben ser un objeto JSON")
        return preparar(estado, datos or {}, usuario)

    @staticmethod
    def _rubro(estado: dict, rubro_id) -> str:
        if not isinstance(rubro_id, str) or rubro_id not in estado["rubros"]:
            raise ErrorCupo("NOT_FOUND", f"Rubro desconocido: {rubro_id}", {"rubros": estado["orden"]})
        return rubro_id

    @staticmethod
    def _version(estado: dict, datos: dict) -> None:
        esperada = datos.get("version")
        if esperada not in (None, ""):
            esperada_int = _entero(esperada, "version", permitir_cero=True)
            if esperada_int != estado["seq"]:
                raise ErrorCupo(
                    "CONFLICT",
                    "El libro cambió mientras revisaba la propuesta; vuelva a cargarla antes de aprobar",
                    {"version_esperada": esperada_int, "version_actual": estado["seq"]},
                )

    def _op_aportar(self, estado, datos, usuario):
        tipo_aporte = str(datos.get("tipo_aporte", "")).upper()
        if tipo_aporte not in TIPOS_APORTE:
            raise ErrorCupo("VALIDATION", "tipo_aporte debe ser GENERAL o DIRIGIDO")
        rubro_id = self._rubro(estado, datos.get("rubro_id")) if tipo_aporte == "DIRIGIDO" else None
        monto = _entero(datos.get("monto"), "monto")
        actor_id = _texto(datos.get("actor_id"), "actor_id", maximo=60)
        if actor_id and actor_id in estado["actores"]:
            actor = estado["actores"][actor_id]
            nombre, tipo_actor = actor["nombre"], actor["tipo"]
        else:
            nombre = _texto(datos.get("actor_nombre"), "actor_nombre", minimo=3, maximo=160)
            tipo_actor = ALIAS_TIPO_ACTOR.get(
                str(datos.get("tipo_actor", "")).upper(), str(datos.get("tipo_actor", "")).upper()
            )
            if tipo_actor not in TIPOS_ACTOR:
                raise ErrorCupo("VALIDATION", f"tipo_actor debe ser uno de {', '.join(TIPOS_ACTOR)}")
            if not actor_id:
                plano = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode()
                actor_id = re.sub(r"[^A-Z0-9]+", "_", plano.upper()).strip("_")[:50] or "ACTOR"
                while actor_id in estado["actores"]:
                    actor_id += "_2"
        payload = {
            "actor_id": actor_id,
            "actor_nombre": nombre,
            "tipo_actor": tipo_actor,
            "tipo_aporte": tipo_aporte,
            "rubro_id": rubro_id,
            "monto": monto,
            "soporte": _texto(datos.get("soporte"), "soporte", maximo=300) or None,
        }
        return [("APORTE", payload)]

    def _op_retirar(self, estado, datos, usuario):
        actor_id = datos.get("actor_id")
        if not isinstance(actor_id, str) or actor_id not in estado["actores"]:
            raise ErrorCupo("NOT_FOUND", f"Actor desconocido: {actor_id}")
        actor = estado["actores"][actor_id]
        tipo_aporte = str(datos.get("tipo_aporte", "GENERAL")).upper()
        if tipo_aporte not in TIPOS_APORTE:
            raise ErrorCupo("VALIDATION", "tipo_aporte debe ser GENERAL o DIRIGIDO")
        rubro_id = self._rubro(estado, datos.get("rubro_id")) if tipo_aporte == "DIRIGIDO" else None
        monto = _entero(datos.get("monto"), "monto")
        disponible = actor["general"] if tipo_aporte == "GENERAL" else actor["dirigido"].get(rubro_id, 0)
        if monto > disponible:
            raise ErrorCupo(
                "VALIDATION",
                "El actor no tiene ese monto comprometido",
                {"comprometido": disponible, "pedido": monto},
            )
        motivo = _texto(datos.get("motivo"), "motivo", minimo=5, maximo=500)
        payload = {
            "actor_id": actor_id,
            "actor_nombre": actor["nombre"],
            "tipo_actor": actor["tipo"],
            "tipo_aporte": tipo_aporte,
            "rubro_id": rubro_id,
            "monto": monto,
            "motivo": motivo,
        }
        return [("RETIRO_APORTE", payload)]

    def _op_registrar_necesidad(self, estado, datos, usuario):
        rubro_id = self._rubro(estado, datos.get("rubro_id"))
        monto = _entero(datos.get("monto"), "monto", permitir_negativo=True)
        payload = {
            "necesidad_id": f"N-{len(estado['necesidades']) + 1:04d}",
            "rubro_id": rubro_id,
            "monto": monto,
            "municipio_divipola": _divipola(datos.get("municipio_divipola")),
            "descripcion": _texto(datos.get("descripcion"), "descripcion", minimo=5),
            "soporte": _texto(datos.get("soporte"), "soporte", maximo=300) or None,
        }
        return [("NECESIDAD_REGISTRADA", payload)]

    def _op_verificar_necesidad(self, estado, datos, usuario):
        nid = datos.get("necesidad_id")
        n = estado["necesidades"].get(nid) if isinstance(nid, str) else None
        if n is None:
            raise ErrorCupo("NOT_FOUND", f"Necesidad desconocida: {nid}")
        if n["estado"] != "PENDIENTE":
            raise ErrorCupo("VALIDATION", f"La necesidad {nid} ya está {n['estado']}")
        misma = n["registro"]["usuario"] == usuario
        if misma and self.exigir_doble_validacion:
            raise ErrorCupo(
                "FORBIDDEN",
                "Doble validación: quien verifica una necesidad debe ser distinto de quien la registró",
            )
        nueva = estado["rubros"][n["rubro_id"]]["necesidad"] + n["monto"]
        if nueva < 0:
            raise ErrorCupo("VALIDATION", "La corrección dejaría la necesidad del rubro en negativo")
        return [("NECESIDAD_VERIFICADA", {"necesidad_id": nid, "misma_persona": misma})]

    @staticmethod
    def _proyecto(estado: dict, proyecto_id) -> dict:
        proyecto = estado["proyectos"].get(proyecto_id) if isinstance(proyecto_id, str) else None
        if proyecto is None:
            raise ErrorCupo("NOT_FOUND", f"Proyecto desconocido: {proyecto_id}")
        return proyecto

    def _op_reservar(self, estado, datos, usuario):
        proyecto_id_in = datos.get("proyecto_id")
        proyecto = self._proyecto(estado, proyecto_id_in) if proyecto_id_in not in (None, "") else None
        if proyecto:
            reservado = _reservado_por_proyecto(estado)
            for gid in gemelos_de(estado).get(proyecto["proyecto_id"], []):
                if reservado.get(gid):
                    raise ErrorCupo(
                        "HARD_BLOCK",
                        f"Este proceso es el mismo que {gid} (misma entidad y referencia en SECOP II), que ya tiene "
                        "cupo reservado: el cupo de un proceso se reserva una sola vez",
                        {"gemelos": gemelos_de(estado)[proyecto["proyecto_id"]]},
                        regla="PROCESO_DUPLICADO",
                        objeto=proyecto["proyecto_id"],
                    )
            if not proyecto["rubro_id"]:
                raise ErrorCupo(
                    "VALIDATION",
                    "El proyecto no tiene rubro: reclasifíquelo (con motivo) antes de reservar",
                    {"proyecto_id": proyecto["proyecto_id"]},
                )
            if datos.get("rubro_id") and datos["rubro_id"] != proyecto["rubro_id"]:
                raise ErrorCupo(
                    "VALIDATION",
                    f"El proyecto está clasificado en {proyecto['rubro_id']}; reclasifíquelo si corresponde a otro rubro",
                    {"proyecto_id": proyecto["proyecto_id"], "rubro_proyecto": proyecto["rubro_id"]},
                )
            rubro_id = proyecto["rubro_id"]
        else:
            rubro_id = self._rubro(estado, datos.get("rubro_id"))
        actual = topes_vigentes(estado)["rubros"][rubro_id]
        if "pct_disponible" in datos and datos["pct_disponible"] is not None:  # solo para guiones de demostración
            pct_disp = _entero(datos["pct_disponible"], "pct_disponible", permitir_cero=True)
            if not 0 <= pct_disp <= 100:
                raise ErrorCupo("VALIDATION", "pct_disponible debe estar entre 0 y 100")
            monto = actual["disponible"] * pct_disp // 100
        else:
            monto = _entero(datos.get("monto"), "monto")
        detalle = {
            "rubro_id": rubro_id,
            "estado": actual["estado"],
            "tope": actual["tope"],
            "disponible": actual["disponible"],
            "pedido": monto,
        }
        if actual["estado"] == be.FROZEN_DEFICIT:
            raise ErrorCupo("HARD_BLOCK", "Rubro en déficit (FROZEN_DEFICIT): no admite nuevas asignaciones", detalle)
        if actual["estado"] == be.COMPLETED:
            raise ErrorCupo("HARD_BLOCK", "La necesidad del rubro ya está cubierta", detalle)
        if monto <= 0 or monto > actual["disponible"]:
            detalle["faltante"] = max(0, monto - actual["disponible"])
            raise ErrorCupo("HARD_BLOCK", "El monto supera el cupo disponible del rubro", detalle)
        actor_id = datos.get("actor_id")
        if actor_id not in (None, ""):
            if not isinstance(actor_id, str) or actor_id not in estado["actores"]:
                raise ErrorCupo("NOT_FOUND", f"Actor desconocido: {actor_id}")
        else:
            actor_id = None
        nit_raw = (
            datos.get("proveedor_nit") if datos.get("proveedor_nit") not in (None, "") else datos.get("nit_proveedor")
        )
        proveedor_nit = _nit(nit_raw)
        if proveedor_nit:
            prov = estado["proveedores"].get(proveedor_nit)
            if prov and prov.get("semaforo") == "HARD_BLOCK":
                raise ErrorCupo(
                    "HARD_BLOCK",
                    "El proveedor está bloqueado (HARD_BLOCK) en debida diligencia y no puede recibir reservas",
                    {
                        "proveedor_nit": proveedor_nit,
                        "semaforo": prov["semaforo"],
                        "hallazgos": prov.get("hallazgos", []),
                    },
                )
        descripcion = datos.get("descripcion")
        municipio = datos.get("municipio_divipola")
        if proyecto:
            ya = _reservado_por_proyecto(estado).get(proyecto["proyecto_id"], 0)
            if proyecto["precio_base"] and ya + monto > proyecto["precio_base"]:
                raise ErrorCupo(
                    "HARD_BLOCK",
                    "La reserva supera el precio base del proceso en SECOP II",
                    {
                        "proyecto_id": proyecto["proyecto_id"],
                        "precio_base": proyecto["precio_base"],
                        "ya_reservado": ya,
                        "pedido": monto,
                        "exceso": ya + monto - proyecto["precio_base"],
                    },
                )
            descripcion = (
                descripcion or f"{proyecto['referencia'] or proyecto['proyecto_id']}: {proyecto['descripcion']}"[:300]
            )
            municipio = municipio or proyecto["municipio_divipola"]
        payload = {
            "asignacion_id": f"A-{len(estado['asignaciones']) + 1:04d}",
            "rubro_id": rubro_id,
            "monto": monto,
            "descripcion": _texto(descripcion, "descripcion", minimo=5),
            "proveedor_nit": proveedor_nit,
            "municipio_divipola": _divipola(municipio),
            "actor_id": actor_id,
            "proyecto_id": proyecto["proyecto_id"] if proyecto else None,
            "disponible_antes": actual["disponible"],
        }
        return [("ASIGNACION", payload)]

    def _op_cerrar_reserva(self, estado, datos, usuario):
        aid = datos.get("asignacion_id")
        a = estado["asignaciones"].get(aid) if isinstance(aid, str) else None
        if a is None:
            raise ErrorCupo("NOT_FOUND", f"Asignación desconocida: {aid}")
        if a["estado"] != "RESERVED":
            raise ErrorCupo("VALIDATION", f"La asignación {aid} ya está {a['estado']}")
        contrato = next((c for c in estado["contratos"].values() if c["asignacion_id"] == aid), None)
        if contrato:
            raise ErrorCupo(
                "VALIDATION",
                f"Esta reserva es del contrato {contrato['contrato_id']}: se cierra al finalizar el contrato",
                {"contrato_id": contrato["contrato_id"]},
            )
        if "pct_final" in datos and datos["pct_final"] is not None:  # solo para guiones de demostración
            pct_final = _entero(datos["pct_final"], "pct_final", permitir_cero=True)
            if not 0 <= pct_final <= 100:
                raise ErrorCupo("VALIDATION", "pct_final debe estar entre 0 y 100")
            monto_final = a["monto"] * pct_final // 100
        else:
            monto_final = _entero(datos.get("monto_final"), "monto_final", permitir_cero=True)
        if monto_final < 0:
            raise ErrorCupo("VALIDATION", "monto_final no puede ser negativo")
        if monto_final > a["monto"]:
            raise ErrorCupo(
                "HARD_BLOCK",
                "Lo facturado no puede superar lo asignado",
                {"asignado": a["monto"], "facturado": monto_final},
            )
        payload = {
            "asignacion_id": aid,
            "monto_final": monto_final,
            "remanente": a["monto"] - monto_final,
            "estado": "CLOSED" if monto_final > 0 else "CANCELLED",
            "barrido": "AUTO_SWEEP" if monto_final < a["monto"] else None,
        }
        return [("CIERRE_ASIGNACION", payload)]

    def _op_aprobar_propuesta(self, estado, datos, usuario):
        self._version(estado, datos)
        motivo = _texto(datos.get("motivo"), "motivo", minimo=5, maximo=500)
        total_general, dirigido = _totales_aportes(estado)
        parametros = be.Parametros.desde_dict(estado["parametros"])
        prop = be.proponer_cupos(_entradas(estado, dirigido), total_general, parametros)
        payload = {
            "motivo": motivo,
            "version_base": estado["seq"],
            "parametros": prop["parametros"],
            "pesos": prop["pesos"],
            "resumen": {p["rubro_id"]: {"tope": p["tope"], "pct_total": p["pct_total"]} for p in prop["rubros"]},
        }
        return [("PROPUESTA_APROBADA", payload)]

    def _op_fijar_manual(self, estado, datos, usuario):
        self._version(estado, datos)
        motivo = _texto(datos.get("motivo"), "motivo", minimo=5, maximo=500)
        porcentajes = datos.get("porcentajes")
        if porcentajes is None:
            porcentajes = {}
        if not isinstance(porcentajes, dict):
            raise ErrorCupo("VALIDATION", "porcentajes debe ser un objeto JSON")
        if set(porcentajes) - set(estado["rubros"]):
            raise ErrorCupo("NOT_FOUND", "Hay rubros desconocidos en los porcentajes")
        if any(isinstance(v, bool) for v in porcentajes.values()):
            raise ErrorCupo("VALIDATION", "Los porcentajes deben ser numéricos")
        try:
            pesos = be.porcentajes_a_pesos({k: porcentajes.get(k, 0) for k in estado["orden"]})
        except (TypeError, ValueError) as e:
            raise ErrorCupo("VALIDATION", str(e)) from e
        payload = {
            "motivo": motivo,
            "version_base": estado["seq"],
            "porcentajes_bolsa_general": {k: float(porcentajes.get(k, 0)) for k in estado["orden"]},
            "pesos": pesos,
        }
        # Avisar qué quedaría congelado, sin impedirlo: el coordinador decide.
        prueba = copy.deepcopy(estado)
        prueba["pesos_vigentes"] = pesos
        vig = topes_vigentes(prueba)["rubros"]
        payload["quedan_en_deficit"] = [k for k in estado["orden"] if vig[k]["estado"] == be.FROZEN_DEFICIT]
        return [("TOPE_MANUAL", payload)]

    def _op_fijar_parametros(self, estado, datos, usuario):
        actual = be.Parametros.desde_dict(estado["parametros"])
        exponente = datos.get("exponente", actual.exponente)
        pisos_pct = datos.get("pisos_pct", actual.pisos_pct)
        fase_pct = datos.get("fase_pct", actual.fase_pct)
        if isinstance(exponente, bool):
            raise ErrorCupo("VALIDATION", "exponente debe ser un número entero entre 1 y 4")
        if pisos_pct is not None and not isinstance(pisos_pct, dict):
            raise ErrorCupo("VALIDATION", "pisos_pct debe ser un objeto JSON")
        if fase_pct is not None and not isinstance(fase_pct, dict):
            raise ErrorCupo("VALIDATION", "fase_pct debe ser un objeto JSON")
        if any(isinstance(v, bool) for v in (pisos_pct or {}).values()) or any(
            isinstance(v, bool) for v in (fase_pct or {}).values()
        ):
            raise ErrorCupo("VALIDATION", "Los porcentajes de pisos y fases deben ser numéricos")
        try:
            nuevos = be.Parametros.desde_dict(
                {
                    "exponente": exponente,
                    "pisos_pct": pisos_pct,
                    "fase_pct": fase_pct,
                }
            )
            nuevos.validar(estado["orden"])
        except (TypeError, ValueError, AttributeError) as e:
            raise ErrorCupo("VALIDATION", str(e)) from e
        motivo = _texto(datos.get("motivo"), "motivo", minimo=5, maximo=500)
        return [("PARAMETROS", {"parametros": nuevos.a_dict(), "motivo": motivo})]

    def _op_sincronizar_proyectos(self, estado, datos, usuario):
        if not self.ruta_proyectos or not self.ruta_proyectos.exists():
            raise ErrorCupo("NOT_FOUND", "No hay archivo de proyectos configurado (CUPOS_PROYECTOS)")
        archivo = cargar_proyectos(self.ruta_proyectos)
        fuente = archivo["fuente"]
        eventos = []
        for nuevo in archivo["proyectos"]:
            pid = nuevo["proyecto_id"]
            actual = estado["proyectos"].get(pid)
            if actual is None:
                clasificacion = pr.clasificar(nuevo["descripcion"], nuevo["unspsc"])
                payload = {"proyecto_id": pid, "proyecto": nuevo, "clasificacion": clasificacion, "fuente": fuente}
                eventos.append(("PROYECTO_REGISTRADO", payload))
                continue
            cambios = {c: [actual.get(c), nuevo[c]] for c in CAMPOS_SEGUIMIENTO if actual.get(c) != nuevo[c]}
            clasificacion = None
            if not actual["reclasificado"] and (
                "descripcion" in cambios
                or "unspsc" in cambios
                or actual["clasificacion"]["version_reglas"] != pr.VERSION_REGLAS
            ):
                clasificacion = pr.clasificar(nuevo["descripcion"], nuevo["unspsc"])
                if clasificacion == actual["clasificacion"]:
                    clasificacion = None
            if cambios or clasificacion:
                payload = {"proyecto_id": pid, "cambios": cambios, "clasificacion": clasificacion, "fuente": fuente}
                eventos.append(("PROYECTO_ACTUALIZADO", payload))
        # Cada versión nueva del archivo (cada descarga de SECOP II) deja constancia en el libro, aunque
        # ningún proceso haya cambiado: quién la trajo, cuándo y el hash de lo descargado.
        anterior = estado["fuente_proyectos"] or {}
        if anterior.get("sha256") != fuente.get("sha256"):
            en_archivo = {p["proyecto_id"] for p in archivo["proyectos"]}
            ausentes = sorted(pid for pid in estado["proyectos"] if pid not in en_archivo)
            resumen = {
                "fuente": fuente,
                "en_archivo": len(archivo["proyectos"]),
                "registrados": sum(1 for t, _ in eventos if t == "PROYECTO_REGISTRADO"),
                "actualizados": sum(1 for t, _ in eventos if t == "PROYECTO_ACTUALIZADO"),
                "ausentes": len(ausentes),
                "ausentes_muestra": ausentes[:50],
            }
            todos = {**estado["proyectos"], **{p["proyecto_id"]: p for p in archivo["proyectos"]}}
            grupos = ig.grupos_duplicados(ig.procesos_duplicados(todos))
            resumen["duplicados"] = len(grupos)
            resumen["duplicados_muestra"] = [list(g) for g in grupos[:30]]
            eventos.append(("PROYECTOS_SINCRONIZADOS", resumen))
        if fuente.get("simulado"):
            for _, payload in eventos:
                payload["simulado"] = True
        return eventos

    def _op_evaluar_proveedor(self, estado, datos, usuario):
        nit = str(datos.get("nit") or "") if not isinstance(datos.get("nit"), (bool, list, dict)) else ""
        if not _NIT.match(nit):
            raise ErrorCupo("VALIDATION", "NIT inválido: solo dígitos, sin dígito de verificación")
        semaforo = datos.get("semaforo")
        if not isinstance(semaforo, str) or semaforo not in SEMAFOROS_PROVEEDOR:
            raise ErrorCupo("VALIDATION", f"semaforo debe ser uno de {', '.join(SEMAFOROS_PROVEEDOR)}")
        riesgo = datos.get("riesgo")
        if riesgo is not None and (not isinstance(riesgo, str) or riesgo not in RIESGOS_PROVEEDOR):
            raise ErrorCupo("VALIDATION", "riesgo debe ser BAJO, MEDIO o ALTO")
        hallazgos_raw = datos.get("hallazgos")
        if hallazgos_raw is None:
            hallazgos_raw = []
        if not isinstance(hallazgos_raw, list) or not all(
            isinstance(h, dict) and "codigo" in h and "nivel" in h for h in hallazgos_raw
        ):
            raise ErrorCupo("VALIDATION", "hallazgos debe ser una lista de objetos con codigo y nivel")
        ciiu_raw = datos.get("ciiu")
        if ciiu_raw is None:
            ciiu_raw = []
        if not isinstance(ciiu_raw, (list, tuple)):
            raise ErrorCupo("VALIDATION", "ciiu debe ser una lista de códigos")
        contratos_secop = _entero(
            0 if datos.get("contratos_secop") is None else datos.get("contratos_secop"),
            "contratos_secop",
            permitir_cero=True,
        )
        capacidad = _entero(
            0 if datos.get("capacidad") is None else datos.get("capacidad"),
            "capacidad",
            permitir_cero=True,
        )
        payload = {
            "nit": nit,
            "razon_social": _texto(datos.get("razon_social"), "razon_social", minimo=1, maximo=160),
            "semaforo": semaforo,
            "riesgo": riesgo,
            "habilitado": semaforo in ("PASS", "SOFT_ALERT_AUDIT"),
            "hallazgos": [{"codigo": str(h["codigo"])[:40], "nivel": str(h["nivel"])[:20]} for h in hallazgos_raw],
            "ciiu": [str(c)[:4] for c in ciiu_raw][:4],
            "inscrito_proponente": bool(datos.get("inscrito_proponente")),
            "contratos_secop": contratos_secop,
            "capacidad": capacidad,
            "evidence_hash": datos.get("evidence_hash"),
            "version_reglas": _texto(datos.get("version_reglas"), "version_reglas", minimo=1, maximo=40),
        }
        if payload["evidence_hash"] is not None and not re.fullmatch(r"[0-9a-f]{64}", str(payload["evidence_hash"])):
            raise ErrorCupo("VALIDATION", "evidence_hash debe ser SHA-256 en hex minúscula")
        payload["financiero"] = self._financiero(datos.get("financiero"))
        anterior = estado["proveedores"].get(nit)
        if anterior and all(anterior[k] == payload[k] for k in CAMPOS_EVALUACION if k != "razon_social"):
            return []
        return [("PROVEEDOR_EVALUADO", payload)]

    @staticmethod
    def _financiero(fin) -> dict | None:
        """Capacidad financiera de la evaluación: indicadores y tope, sin las cifras (quedan en su hash)."""
        if fin is None:
            return None
        if not isinstance(fin, dict):
            raise ErrorCupo("VALIDATION", "financiero debe ser un objeto JSON")
        hash_ = fin.get("hash")
        if hash_ is not None and not re.fullmatch(r"[0-9a-f]{64}", str(hash_)):
            raise ErrorCupo("VALIDATION", "financiero.hash debe ser SHA-256 en hex minúscula")

        def razon(clave):
            v = fin.get(clave)
            if v is None:
                return None
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ErrorCupo("VALIDATION", f"financiero.{clave} debe ser numérico")
            return round(float(v), 4)

        ano = fin.get("ano")
        if ano is not None and (isinstance(ano, bool) or not isinstance(ano, int) or not 1900 <= ano <= 2100):
            raise ErrorCupo("VALIDATION", "financiero.ano debe ser un año")
        segmento = fin.get("segmento")
        if segmento is not None and (not isinstance(segmento, str) or not re.fullmatch(r"S\d", segmento)):
            raise ErrorCupo("VALIDATION", "financiero.segmento debe ser S1 a S9")
        verificado = fin.get("verificado") is True
        apto = verificado and fin.get("apto") is True
        return {
            "verificado": verificado,
            "apto": apto,
            "ano": ano,
            "endeudamiento": razon("endeudamiento"),
            "rentabilidad_patrimonio": razon("rentabilidad_patrimonio"),
            "capacidad": _entero(fin.get("capacidad") or 0, "financiero.capacidad", permitir_cero=True) if apto else 0,
            "segmento": segmento if apto else None,
            "hash": hash_,
        }

    def _op_postular(self, estado, datos, usuario):
        nit = str(datos.get("nit") or "") if not isinstance(datos.get("nit"), (bool, list, dict)) else ""
        prov = estado["proveedores"].get(nit)
        if prov is None:
            raise ErrorCupo("VALIDATION", "El proveedor no tiene debida diligencia registrada en el libro")
        if not prov["habilitado"]:
            raise ErrorCupo(
                "HARD_BLOCK",
                "El proveedor no está habilitado para postularse",
                {"semaforo": prov["semaforo"], "hallazgos": prov["hallazgos"]},
            )
        proyecto = self._proyecto(estado, datos.get("proyecto_id"))
        if not proyecto["abierto"]:
            raise ErrorCupo("VALIDATION", "El proceso ya no recibe ofertas")
        pid = proyecto["proyecto_id"]
        if pid in prov["postulaciones"]:
            raise ErrorCupo("CONFLICT", "Ya está postulado a este proyecto")
        for gid in gemelos_de(estado).get(pid, []):
            gemelo = estado["proyectos"][gid]
            otro = self._contrato_activo(estado, gemelo)
            if gid in prov["postulaciones"] or otro:
                motivo = (
                    "y ya está postulado allí: una empresa se postula una sola vez al mismo proceso"
                    if gid in prov["postulaciones"]
                    else f"y ya se contrató ({otro['contrato_id']}): un proceso no se contrata dos veces"
                )
                raise ErrorCupo(
                    "HARD_BLOCK",
                    f"Este proceso es el mismo que {gid} (misma entidad y referencia en SECOP II) {motivo}",
                    {"gemelos": gemelos_de(estado)[pid]},
                    regla="PROCESO_DUPLICADO",
                    objeto=f"{pid}|{nit}",
                )
        # La capacidad financiera la vuelve a revisar el libro: nadie se postula por encima de ella.
        fin = prov.get("financiero")
        if fin is not None:
            precio = int(proyecto.get("precio_base") or 0)
            if not fin["apto"]:
                raise ErrorCupo(
                    "HARD_BLOCK",
                    "El proveedor no tiene capacidad financiera verificada para postularse",
                    {"financiero": fin},
                )
            if precio and precio > fin["capacidad"]:
                raise ErrorCupo(
                    "HARD_BLOCK",
                    "El precio base del proceso supera la capacidad financiera del proveedor",
                    {"precio_base": precio, "capacidad_financiera": fin["capacidad"]},
                )
            usado, abiertos = ig.comprometido(estado["contratos"], nit)
            if precio and usado and precio > fin["capacidad"] - usado:
                raise ErrorCupo(
                    "HARD_BLOCK",
                    "Con lo que le falta por cobrar de sus contratos abiertos, la empresa ya no tiene capacidad "
                    "residual para este proceso",
                    {
                        "precio_base": precio,
                        "capacidad_financiera": fin["capacidad"],
                        "comprometido": usado,
                        "disponible": max(0, fin["capacidad"] - usado),
                        "contratos": abiertos,
                    },
                    regla="CAPACIDAD_RESIDUAL",
                    objeto=f"{pid}|{nit}",
                )
        puntaje_raw = datos.get("puntaje")
        puntaje = _entero(0 if puntaje_raw is None else puntaje_raw, "puntaje", permitir_cero=True)
        if not 0 <= puntaje <= 100:
            raise ErrorCupo("VALIDATION", "puntaje debe estar entre 0 y 100")
        comps_raw = datos.get("componentes")
        if comps_raw is None:
            comps_raw = {}
        if not isinstance(comps_raw, dict):
            raise ErrorCupo("VALIDATION", "componentes debe ser un objeto JSON")
        componentes = {}
        for k, v in comps_raw.items():
            if isinstance(v, bool):
                raise ErrorCupo("VALIDATION", "Los valores de componentes deben ser numéricos")
            try:
                fv = float(v)
            except (TypeError, ValueError) as e:
                raise ErrorCupo("VALIDATION", "Los valores de componentes deben ser numéricos") from e
            if not math.isfinite(fv):
                raise ErrorCupo("VALIDATION", "Los valores de componentes deben ser finitos")
            componentes[str(k)[:20]] = round(fv, 3)
        payload = {
            "nit": nit,
            "razon_social": prov["razon_social"],
            "proyecto_id": proyecto["proyecto_id"],
            "puntaje": puntaje,
            "componentes": componentes,
            "requiere_aval": prov["semaforo"] == "SOFT_ALERT_AUDIT",
            "riesgo": prov["riesgo"],
            "version_reglas": _texto(datos.get("version_reglas"), "version_reglas", minimo=1, maximo=40),
            "grupo_actor": PROVEEDOR,
        }
        return [("PROVEEDOR_POSTULADO", payload)]

    # -- ejecución de contratos -------------------------------------------------------------
    @staticmethod
    def _contrato(estado: dict, contrato_id, abierto: bool = True) -> dict:
        c = estado["contratos"].get(contrato_id) if isinstance(contrato_id, str) else None
        if c is None:
            raise ErrorCupo("NOT_FOUND", f"Contrato desconocido: {contrato_id}")
        if abierto and c["estado"] in ("CLOSED", "CANCELLED"):
            raise ErrorCupo("VALIDATION", f"El contrato {c['contrato_id']} ya está finalizado")
        return c

    @staticmethod
    def _empresa(c: dict, datos: dict) -> str | None:
        """NIT de la empresa que actúa (lo pone la app según la sesión); None si actúa una entidad."""
        nit = _nit(datos.get("nit"))
        if nit is not None and nit != c["nit"]:
            raise ErrorCupo("FORBIDDEN", "Este contrato es de otra empresa")
        return nit

    @staticmethod
    def _hito(c: dict, hito_id) -> dict:
        hito = next((h for h in c["hitos"] if h["hito_id"] == hito_id), None)
        if hito is None:
            raise ErrorCupo("NOT_FOUND", f"Hito desconocido: {hito_id}", {"hitos": [h["hito_id"] for h in c["hitos"]]})
        return hito

    @staticmethod
    def _documentos_de(c: dict, hashes, minimo: int = 1) -> list[str]:
        if not isinstance(hashes, list) or not minimo <= len(hashes) <= 10:
            raise ErrorCupo("VALIDATION", f"Adjunte entre {minimo} y 10 documentos ya cargados al contrato")
        cargados = {d["hash"] for d in c["documentos"]}
        unicos: list[str] = []
        for h in hashes:
            if not isinstance(h, str) or h not in cargados:
                raise ErrorCupo("VALIDATION", "Ese documento no está cargado en el contrato", {"hash": str(h)[:64]})
            if h not in unicos:
                unicos.append(h)
        return unicos

    @staticmethod
    def _fecha(valor, campo: str) -> date:
        try:
            f = date.fromisoformat(str(valor)[:10])
        except ValueError:
            raise ErrorCupo("VALIDATION", f"{campo} debe ser una fecha AAAA-MM-DD") from None
        if not date(2026, 1, 1) <= f <= date(2030, 12, 31):
            raise ErrorCupo("VALIDATION", f"{campo} debe estar entre 2026 y 2030")
        return f

    @classmethod
    def _hitos(cls, hitos, inicio: date, fin: date) -> list[dict]:
        dias = (fin - inicio).days
        if hitos in (None, []):
            return [
                {
                    "hito_id": f"H{i}",
                    "nombre": nombre,
                    "peso": peso,
                    "fecha": (inicio + timedelta(days=max(1, round(dias * parte)))).isoformat(),
                }
                for i, (nombre, peso, parte) in enumerate(HITOS_POR_DEFECTO, 1)
            ]
        if not isinstance(hitos, list) or not 1 <= len(hitos) <= 12:
            raise ErrorCupo("VALIDATION", "Defina entre 1 y 12 hitos")
        out, previa = [], inicio
        for i, h in enumerate(hitos, 1):
            if not isinstance(h, dict):
                raise ErrorCupo("VALIDATION", f"Hito {i} debe ser un objeto JSON")
            peso = _entero(h.get("peso"), f"hito {i}: peso")
            if not 1 <= peso <= 100:
                raise ErrorCupo("VALIDATION", f"Hito {i}: el peso debe estar entre 1 y 100")
            if h.get("fecha"):
                f = cls._fecha(h["fecha"], f"hito {i}: fecha")
            else:
                f = inicio + timedelta(days=max(1, round(dias * i / len(hitos))))
            if not previa <= f <= fin:
                raise ErrorCupo("VALIDATION", f"Hito {i}: la fecha debe estar entre {previa} y {fin}")
            previa = f
            nombre = _texto(h.get("nombre"), f"hito {i}: nombre", minimo=3, maximo=120)
            out.append({"hito_id": f"H{i}", "nombre": nombre, "peso": peso, "fecha": f.isoformat()})
        suma = sum(h["peso"] for h in out)
        if suma != 100:
            raise ErrorCupo("VALIDATION", f"Los pesos de los hitos deben sumar 100 (suman {suma})")
        return out

    @staticmethod
    def _nota(valor, campo: str = "nota", minimo: int = 0, mensaje: str | None = None, maximo: int = 500) -> str | None:
        """Texto libre que va al libro: sin correos, teléfonos ni números de documento (Ley 1581)."""
        texto = re.sub(r"\s+", " ", str(valor or "")).strip()[:maximo]
        if len(texto) < minimo:
            raise ErrorCupo("VALIDATION", mensaje or f"{campo} debe tener al menos {minimo} caracteres")
        if _PII_CORREO.search(texto) or _PII_NUMERO.search(texto):
            raise ErrorCupo(
                "VALIDATION",
                f"{campo}: no escriba correos, teléfonos ni números de documento; el texto queda en el libro",
                {"campo": campo},
            )
        return texto or None

    def _entidad_del_contrato(self, estado: dict, c: dict) -> None:
        """Gobierno territorial no audita, paga ni cierra contratos de procesos nacionales."""
        proyecto = estado["proyectos"].get(c["proyecto_id"], {})
        if self._grupo_actual == GOBIERNO and grupo_de_orden(proyecto.get("entidad_orden")) == NACION:
            raise ErrorCupo("FORBIDDEN", "Este contrato es de un proceso nacional: lo gestiona la Nación")

    @staticmethod
    def _base_contrato(c: dict) -> dict:
        return {"contrato_id": c["contrato_id"], "proyecto_id": c["proyecto_id"], "nit": c["nit"]}

    def _op_adjudicar(self, estado, datos, usuario):
        proyecto = self._proyecto(estado, datos.get("proyecto_id"))
        actual = estado["contratos"].get(proyecto.get("contrato_id") or "")
        if actual and actual["estado"] != "CANCELLED":
            raise ErrorCupo(
                "CONFLICT",
                f"El proceso ya tiene el contrato {actual['contrato_id']}",
                {"contrato_id": actual["contrato_id"]},
            )
        if self._grupo_actual == GOBIERNO and grupo_de_orden(proyecto.get("entidad_orden")) == NACION:
            raise ErrorCupo("FORBIDDEN", "Este proceso es de una entidad nacional: lo adjudica la Nación")
        for gid in gemelos_de(estado).get(proyecto["proyecto_id"], []):
            otro = self._contrato_activo(estado, estado["proyectos"][gid])
            if otro:
                raise ErrorCupo(
                    "HARD_BLOCK",
                    f"Este proceso es el mismo que {gid} (misma entidad y referencia en SECOP II), que ya tiene el "
                    f"contrato {otro['contrato_id']}: un proceso no se contrata dos veces",
                    {"contrato_id": otro["contrato_id"], "gemelos": gemelos_de(estado)[proyecto["proyecto_id"]]},
                    regla="PROCESO_DUPLICADO",
                    objeto=proyecto["proyecto_id"],
                )
        nit = _nit(datos.get("nit"))
        prov = estado["proveedores"].get(nit or "")
        if prov is None:
            raise ErrorCupo("NOT_FOUND", f"El proveedor {nit} no está evaluado en el libro")
        if not any(x["nit"] == nit for x in proyecto.get("postulantes", [])):
            raise ErrorCupo("VALIDATION", "El proveedor no se postuló a este proceso")
        if not prov.get("habilitado") or prov.get("semaforo") in ("HARD_BLOCK", "PENDIENTE"):
            raise ErrorCupo(
                "HARD_BLOCK",
                "El proveedor no está habilitado en la debida diligencia",
                {"semaforo": prov.get("semaforo"), "hallazgos": prov.get("hallazgos", [])},
            )
        aval = None
        if prov.get("semaforo") == "SOFT_ALERT_AUDIT":
            postulante = next(x for x in proyecto["postulantes"] if x["nit"] == nit)
            dado = postulante.get("aval")
            if dado is None:
                raise ErrorCupo(
                    "VALIDATION",
                    "El proveedor tiene alertas (SOFT_ALERT_AUDIT): falta el aval del auditor a esta postulación",
                    {"aval": "PENDIENTE", "hallazgos": prov.get("hallazgos", [])},
                )
            if dado["decision"] != "APROBADA":
                raise ErrorCupo(
                    "HARD_BLOCK",
                    "El auditor no avaló esta postulación: no se puede adjudicar a este proveedor",
                    {"aval": dado["decision"], "observacion": dado["observacion"]},
                )
            aval = dado["observacion"]
        precio = int(proyecto.get("precio_base") or 0)
        valor = _entero(datos["valor"], "valor") if datos.get("valor") not in (None, "") else precio
        if valor <= 0:
            raise ErrorCupo("VALIDATION", "Indique el valor del contrato: el proceso no tiene precio base")
        fin = prov.get("financiero")
        if fin is not None and (not fin["apto"] or valor > fin["capacidad"]):
            raise ErrorCupo(
                "HARD_BLOCK",
                "El valor del contrato supera la capacidad financiera del proveedor",
                {"valor": valor, "capacidad_financiera": fin["capacidad"]},
            )
        usado, abiertos = ig.comprometido(estado["contratos"], nit)
        if fin is not None and usado and valor > fin["capacidad"] - usado:
            raise ErrorCupo(
                "HARD_BLOCK",
                f"La empresa ya tiene {len(abiertos)} contrato(s) abiertos con "
                f"{ig._pesos(usado)} por cobrar: con este pasaría su capacidad financiera "
                f"({ig._pesos(fin['capacidad'])})",
                {
                    "valor": valor,
                    "capacidad_financiera": fin["capacidad"],
                    "comprometido": usado,
                    "disponible": max(0, fin["capacidad"] - usado),
                    "contratos": abiertos,
                },
                regla="CAPACIDAD_RESIDUAL",
                objeto=f"{proyecto['proyecto_id']}|{nit}",
            )
        frac = ig.fraccionamiento(estado, proyecto, nit, valor, pmo.hoy_colombia())
        if frac:
            frac = self._aval_fraccionamiento(proyecto, nit, frac, usuario)
        plazo = _entero(datos.get("plazo_dias") or PLAZO_POR_DEFECTO, "plazo_dias")
        if not 1 <= plazo <= 1095:
            raise ErrorCupo("VALIDATION", "El plazo debe estar entre 1 y 1.095 días")
        inicio = self._fecha(datos.get("fecha_inicio") or _ahora()[:10], "fecha_inicio")
        fin_fecha = inicio + timedelta(days=plazo)
        hitos = self._hitos(datos.get("hitos"), inicio, fin_fecha)
        cid = f"C-{len(estado['contratos']) + 1:04d}"
        texto = f"Contrato {cid} · {proyecto.get('referencia') or proyecto['proyecto_id']}: {proyecto['descripcion']}"
        reserva = self._op_reservar(
            estado,
            {"proyecto_id": proyecto["proyecto_id"], "monto": valor, "proveedor_nit": nit, "descripcion": texto[:300]},
            usuario,
        )[0]
        contrato = {
            "contrato_id": cid,
            "proyecto_id": proyecto["proyecto_id"],
            "nit": nit,
            "razon_social": prov.get("razon_social"),
            "valor": valor,
            "plazo_dias": plazo,
            "fecha_inicio": inicio.isoformat(),
            "fecha_fin": fin_fecha.isoformat(),
            "hitos": hitos,
            "asignacion_id": reserva[1]["asignacion_id"],
            "aval": aval,
            "semaforo_proveedor": prov.get("semaforo"),
            "fraccionamiento": frac,
        }
        return [reserva, ("CONTRATO_ADJUDICADO", contrato)]

    @staticmethod
    def _aval_fraccionamiento(proyecto: dict, nit: str, frac: dict, usuario: str) -> dict:
        """Un posible fraccionamiento se adjudica solo con el aval del auditor, y lo adjudica otra persona."""
        dado = (proyecto.get("avales_fraccionamiento") or {}).get(nit)
        n = len(frac["contratos"])
        detalle = {k: frac[k] for k in ("contratos", "valor", "total", "umbral", "umbral_valor", "ventana_dias")}
        objeto = f"{proyecto['proyecto_id']}|{nit}"
        if not ig.aval_cubre(dado, frac):
            raise ErrorCupo(
                "HARD_BLOCK",
                f"Posible fraccionamiento: la entidad ya le dio a esta empresa {n} contrato(s) de lo mismo en "
                f"{frac['ventana_dias']} días ({', '.join(frac['contratos'])}); con este suman "
                f"{ig._pesos(frac['total'])} y pasan {frac['umbral_nombre']} ({ig._pesos(frac['umbral_valor'])}), "
                "aunque ninguno la pasa solo. Se adjudica solo con el aval del auditor (Nación)",
                detalle,
                regla="FRACCIONAMIENTO",
                objeto=objeto,
            )
        if dado["decision"] != "APROBADA":
            raise ErrorCupo(
                "HARD_BLOCK",
                "El auditor no avaló este contrato: con los otros de la misma entidad a la misma empresa por lo "
                "mismo parte una compra que pasa un umbral",
                {**detalle, "observacion": dado["observacion"]},
                regla="FRACCIONAMIENTO",
                objeto=objeto,
            )
        if dado["usuario"] == usuario:
            raise ErrorCupo(
                "FORBIDDEN", "Quien avaló el posible fraccionamiento no adjudica el contrato: lo hace otra persona"
            )
        return {**frac, "aval": {"observacion": dado["observacion"], "seq": dado["seq"]}}

    def _op_registrar_consulta(self, estado, datos, usuario):
        nit = _nit(datos.get("nit"))
        if not nit or nit not in estado["proveedores"]:
            raise ErrorCupo("NOT_FOUND", "Ese NIT no es un proveedor evaluado en el libro")
        documento = str(datos.get("documento") or "").upper()
        if documento not in DOCUMENTOS_EXPEDIENTE:
            raise ErrorCupo("VALIDATION", f"documento debe ser uno de {', '.join(DOCUMENTOS_EXPEDIENTE)}")
        huella = str(datos.get("huella") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", huella):
            raise ErrorCupo("VALIDATION", "huella debe ser el SHA-256 (64 caracteres hex) del documento")
        detalle = str(datos.get("detalle") or "")[:40]
        if detalle and not re.fullmatch(r"[a-z0-9_]+", detalle):
            raise ErrorCupo("VALIDATION", "detalle solo admite la clave de la lista (letras, números y _)")
        hoy = _ahora()[:10]
        clave = (usuario, nit, documento, huella)
        if any(
            (c.get("usuario"), c.get("nit"), c.get("documento"), c.get("huella")) == clave
            and str(c.get("creado") or "")[:10] == hoy
            for c in estado.get("consultas", [])
        ):
            return []  # ya consta hoy: abrirlo otra vez no llena el libro
        payload = {"nit": nit, "documento": documento, "huella": huella}
        if detalle:
            payload["detalle"] = detalle
        return [("DOCUMENTO_CONSULTADO", payload)]

    def _op_avalar_fraccionamiento(self, estado, datos, usuario):
        proyecto = self._proyecto(estado, datos.get("proyecto_id"))
        nit = _nit(datos.get("nit"))
        if not any(x["nit"] == nit for x in proyecto.get("postulantes", [])):
            raise ErrorCupo("NOT_FOUND", "El proveedor no se postuló a este proceso")
        actual = estado["contratos"].get(proyecto.get("contrato_id") or "")
        if actual and actual["estado"] != "CANCELLED":
            raise ErrorCupo("CONFLICT", f"El proceso ya tiene el contrato {actual['contrato_id']}")
        precio = int(proyecto.get("precio_base") or 0)
        valor = _entero(datos["valor"], "valor") if datos.get("valor") not in (None, "") else precio
        if valor <= 0:
            raise ErrorCupo("VALIDATION", "Indique el valor del contrato: el proceso no tiene precio base")
        frac = ig.fraccionamiento(estado, proyecto, nit, valor, pmo.hoy_colombia())
        if frac is None:
            raise ErrorCupo(
                "VALIDATION",
                "Este contrato no parte una compra (no pasa un umbral con otros de lo mismo): no necesita aval",
            )
        decision = str(datos.get("decision") or "").upper()
        if decision not in ("APROBADA", "RECHAZADA"):
            raise ErrorCupo("VALIDATION", "decision debe ser APROBADA o RECHAZADA")
        observacion = self._nota(
            datos.get("observacion"),
            minimo=15,
            mensaje="Escriba la observación (al menos 15 caracteres): por qué son compras distintas o por qué no",
        )
        anterior = (proyecto.get("avales_fraccionamiento") or {}).get(nit)
        if ig.aval_cubre(anterior, frac):
            raise ErrorCupo("CONFLICT", "Ese contrato ya tiene la decisión del auditor")
        payload = {
            "proyecto_id": proyecto["proyecto_id"],
            "nit": nit,
            "decision": decision,
            "observacion": observacion,
            **{k: frac[k] for k in ("contratos", "total", "umbral", "valor")},
            "umbral_valor": frac["umbral_valor"],
            "anterior": anterior["decision"] if anterior else None,
            "grupo_actor": NACION,
        }
        return [("FRACCIONAMIENTO_AVALADO", payload)]

    def _op_avalar_postulacion(self, estado, datos, usuario):
        proyecto = self._proyecto(estado, datos.get("proyecto_id"))
        nit = _nit(datos.get("nit"))
        postulante = next((x for x in proyecto.get("postulantes", []) if x["nit"] == nit), None)
        if postulante is None:
            raise ErrorCupo("NOT_FOUND", "El proveedor no se postuló a este proceso")
        prov = estado["proveedores"][nit]
        if prov.get("semaforo") != "SOFT_ALERT_AUDIT":
            raise ErrorCupo(
                "VALIDATION",
                "Esta postulación no necesita aval: solo lo piden los proveedores con alertas (SOFT_ALERT_AUDIT)",
                {"semaforo": prov.get("semaforo")},
            )
        actual = estado["contratos"].get(proyecto.get("contrato_id") or "")
        if actual and actual["estado"] != "CANCELLED":
            raise ErrorCupo("CONFLICT", f"El proceso ya tiene el contrato {actual['contrato_id']}")
        decision = str(datos.get("decision") or "").upper()
        if decision not in ("APROBADA", "RECHAZADA"):
            raise ErrorCupo("VALIDATION", "decision debe ser APROBADA o RECHAZADA")
        observacion = self._nota(
            datos.get("observacion"),
            minimo=15,
            mensaje="Escriba la observación del aval (al menos 15 caracteres): qué revisó y por qué decide así",
        )
        anterior = postulante.get("aval")
        if anterior and anterior["decision"] == decision and anterior["observacion"] == observacion:
            return []
        payload = {
            "nit": nit,
            "razon_social": prov.get("razon_social"),
            "proyecto_id": proyecto["proyecto_id"],
            "decision": decision,
            "observacion": observacion,
            "hallazgos": prov.get("hallazgos", []),
            "evidence_hash": prov.get("evidence_hash"),
            "anterior": anterior["decision"] if anterior else None,
            "grupo_actor": NACION,
        }
        return [("POSTULACION_AVALADA", payload)]

    def _op_cargar_documento(self, estado, datos, usuario):
        c = self._contrato(estado, datos.get("contrato_id"))
        nit = self._empresa(c, datos)
        h = str(datos.get("hash") or "")
        if not _SHA256.match(h):
            raise ErrorCupo("VALIDATION", "hash debe ser SHA-256 en hex minúscula")
        if any(d["hash"] == h for d in c["documentos"]):
            raise ErrorCupo("CONFLICT", "Ese archivo ya está cargado en el contrato")
        tipo = str(datos.get("tipo_documento") or "").upper()
        if tipo not in TIPOS_DOCUMENTO:
            raise ErrorCupo("VALIDATION", "Tipo de documento desconocido", {"tipos": list(TIPOS_DOCUMENTO)})
        if datos.get("mime") not in MIME_DOCUMENTO:
            raise ErrorCupo("VALIDATION", "Solo se aceptan PDF, JPG, PNG, XLSX, DOCX o XML")
        tam = _entero(datos.get("bytes"), "bytes")
        if tam > DOCUMENTO_MAX_BYTES:
            raise ErrorCupo("VALIDATION", "El archivo pasa de 15 MB")
        self._archivo_unico(estado, c, h, tipo)
        hito_id = datos.get("hito_id") or None
        if hito_id:
            self._hito(c, hito_id)
        return [
            (
                "DOCUMENTO_CARGADO",
                {
                    **self._base_contrato(c),
                    "hash": h,
                    "tipo_documento": tipo,
                    "bytes": tam,
                    "mime": datos["mime"],
                    "hito_id": hito_id,
                    "autor": "PROVEEDOR" if nit else "ENTIDAD",
                },
            )
        ]

    @staticmethod
    def _archivo_unico(estado: dict, c: dict, h: str, tipo: str) -> None:
        """Un mismo archivo (misma huella SHA-256) no es soporte de dos contratos; solo «Otro soporte» se repite."""
        for otro in estado["contratos"].values():
            if otro["contrato_id"] == c["contrato_id"]:
                continue
            previo = next((d for d in otro["documentos"] if d["hash"] == h), None)
            if previo and not (tipo == "OTRO" and previo["tipo_documento"] == "OTRO"):
                raise ErrorCupo(
                    "HARD_BLOCK",
                    f"Ese archivo ya está en el libro como soporte del contrato {otro['contrato_id']}: "
                    "un mismo soporte no respalda dos contratos",
                    {"contrato_id": otro["contrato_id"]},
                    regla="ARCHIVO_REPETIDO",
                    objeto=f"{h}|{c['contrato_id']}",
                )

    def _op_reportar_avance(self, estado, datos, usuario):
        c = self._contrato(estado, datos.get("contrato_id"))
        if not self._empresa(c, datos):
            raise ErrorCupo("FORBIDDEN", "Solo la empresa del contrato reporta avances")
        if (c["cierre"] or {}).get("estado") == "SOLICITADO":
            raise ErrorCupo("VALIDATION", "El cierre del contrato está en revisión")
        hito = self._hito(c, datos.get("hito_id"))
        pct = _entero(datos.get("pct"), "pct")
        if not 1 <= pct <= 100:
            raise ErrorCupo("VALIDATION", "El avance del hito va de 1 a 100 %")
        if pct <= hito["pct_aprobado"]:
            raise ErrorCupo(
                "VALIDATION", f"El hito ya tiene {hito['pct_aprobado']} % aprobado: reporte un avance mayor"
            )
        if any(a["hito_id"] == hito["hito_id"] and a["estado"] == "EN_REVISION" for a in c["avances"].values()):
            raise ErrorCupo("CONFLICT", "Ya hay un avance de este hito esperando la auditoría")
        documentos = self._documentos_de(c, datos.get("documentos"))
        n = sum(len(x["avances"]) for x in estado["contratos"].values()) + 1
        return [
            (
                "AVANCE_REPORTADO",
                {
                    **self._base_contrato(c),
                    "avance_id": f"V-{n:04d}",
                    "hito_id": hito["hito_id"],
                    "pct": pct,
                    "documentos": documentos,
                    "nota": self._nota(datos.get("nota")),
                },
            )
        ]

    def _op_auditar_avance(self, estado, datos, usuario):
        c = self._contrato(estado, datos.get("contrato_id"))
        self._entidad_del_contrato(estado, c)
        av = c["avances"].get(datos.get("avance_id")) if isinstance(datos.get("avance_id"), str) else None
        if av is None:
            raise ErrorCupo("NOT_FOUND", f"Avance desconocido: {datos.get('avance_id')}")
        if av["estado"] != "EN_REVISION":
            raise ErrorCupo("VALIDATION", "Ese avance ya fue auditado")
        if av["usuario"] == usuario:
            raise ErrorCupo("FORBIDDEN", "Quien reporta un avance no puede auditarlo")
        decision = str(datos.get("decision") or "").upper()
        if decision not in ("APROBADO", "RECHAZADO"):
            raise ErrorCupo("VALIDATION", "decision debe ser APROBADO o RECHAZADO")
        hito = self._hito(c, av["hito_id"])
        pct_aprobado = 0
        if decision == "APROBADO":
            pedido = datos.get("pct_aprobado")
            pct_aprobado = _entero(pedido, "pct_aprobado") if pedido not in (None, "") else av["pct"]
            if not hito["pct_aprobado"] < pct_aprobado <= av["pct"]:
                raise ErrorCupo("VALIDATION", f"Apruebe entre {hito['pct_aprobado'] + 1} y {av['pct']} % del hito")
        explicar = decision == "RECHAZADO" or pct_aprobado < av["pct"]
        observacion = self._nota(
            datos.get("observacion"),
            minimo=10 if explicar else 0,
            mensaje="Explique la decisión en la observación (al menos 10 caracteres)",
        )
        return [
            (
                "AVANCE_AUDITADO",
                {
                    **self._base_contrato(c),
                    "avance_id": av["avance_id"],
                    "hito_id": hito["hito_id"],
                    "decision": decision,
                    "pct_reportado": av["pct"],
                    "pct_aprobado": pct_aprobado,
                    "observacion": observacion,
                },
            )
        ]

    def _op_registrar_pago(self, estado, datos, usuario):
        c = self._contrato(estado, datos.get("contrato_id"))
        self._entidad_del_contrato(estado, c)
        monto = _entero(datos.get("monto"), "monto")
        self._precios_permiten_pagar(c, datos.get("documento") or None)
        documento = datos.get("documento") or None
        if documento:
            self._documentos_de(c, [documento])
            if next(d for d in c["documentos"] if d["hash"] == documento)["tipo_documento"] == "FACTURA":
                r = next((r for r in (c.get("revisiones_precio") or {}).values() if r["documento"] == documento), None)
                if r is None:
                    raise ErrorCupo(
                        "VALIDATION",
                        "Esa factura no ha pasado por el validador: valídela en la pestaña Facturas antes de pagarla",
                    )
                ya = ig.pagado_con(c, documento)
                if ya + monto > ig.valor_factura(r):
                    raise ErrorCupo(
                        "HARD_BLOCK",
                        f"Ese pago pasa el valor de la factura {r['revision_id']}: vale {ig._pesos(ig.valor_factura(r))} "
                        f"y ya se pagaron {ig._pesos(ya)} con ella",
                        {
                            "revision_id": r["revision_id"],
                            "valor_factura": ig.valor_factura(r),
                            "pagado_con_factura": ya,
                        },
                        regla="PAGO_SOBRE_FACTURA",
                        objeto=documento,
                    )
        aprobado = pmo.valor_aprobado(c)
        if c["pagado"] + monto > aprobado:
            raise ErrorCupo(
                "HARD_BLOCK",
                "No se paga lo que no está auditado: el pago supera el avance aprobado",
                {
                    "valor": c["valor"],
                    "aprobado": aprobado,
                    "pagado": c["pagado"],
                    "pedido": monto,
                    "maximo": aprobado - c["pagado"],
                },
            )
        # Cruce de tres vías (guía §4.3): tampoco se paga lo que la entidad no ha recibido.
        recibido = ig.recibido(c)
        if c["pagado"] + monto > recibido:
            maximo = max(0, min(aprobado, recibido) - c["pagado"])
            raise ErrorCupo(
                "HARD_BLOCK",
                f"No se paga lo que la entidad no ha recibido: hay {ig._pesos(recibido)} con constancia de recibido "
                f"y ya se pagaron {ig._pesos(c['pagado'])}. Se puede pagar hasta {ig._pesos(maximo)}",
                {"aprobado": aprobado, "recibido": recibido, "pagado": c["pagado"], "pedido": monto, "maximo": maximo},
                regla="PAGO_SIN_RECIBIDO",
                objeto=f"{c['contrato_id']}|{recibido}",
            )
        n = sum(len(x["pagos"]) for x in estado["contratos"].values()) + 1
        return [
            (
                "PAGO_REGISTRADO",
                {
                    **self._base_contrato(c),
                    "pago_id": f"P-{n:04d}",
                    "monto": monto,
                    "documento": documento,
                    "nota": self._nota(datos.get("nota")),
                    "pagado_despues": c["pagado"] + monto,
                },
            )
        ]

    def _op_confirmar_recibido(self, estado, datos, usuario):
        """Constancia de recibido: la firma la entidad, nunca quien adjudicó el contrato ni la empresa."""
        c = self._contrato(estado, datos.get("contrato_id"))
        if self._empresa(c, datos):
            raise ErrorCupo("FORBIDDEN", "La constancia de recibido la firma la entidad, no la empresa")
        self._entidad_del_contrato(estado, c)
        if usuario == (c.get("adjudicado") or {}).get("usuario"):
            raise ErrorCupo(
                "HARD_BLOCK",
                "Quien adjudicó el contrato no firma su constancia de recibido: la firma otra persona de la "
                "entidad (segregación de funciones)",
                {"contrato_id": c["contrato_id"]},
                regla="RECIBIDO_POR_QUIEN_ASIGNA",
                objeto=c["contrato_id"],
            )
        valor = _entero(datos.get("valor"), "valor")
        ya = ig.recibido(c)
        if ya + valor > c["valor"]:
            raise ErrorCupo(
                "HARD_BLOCK",
                f"Con esta constancia lo recibido ({ig._pesos(ya + valor)}) pasaría el valor del contrato "
                f"({ig._pesos(c['valor'])}): ya hay {ig._pesos(ya)} recibido",
                {"valor_contrato": c["valor"], "recibido": ya, "valor": valor},
                regla="RECIBIDO_SOBRE_CONTRATO",
                objeto=c["contrato_id"],
            )
        hoy = pmo.hoy_colombia()
        fecha = self._fecha(datos.get("fecha") or hoy.isoformat(), "fecha")
        if not date.fromisoformat(c["fecha_inicio"]) <= fecha <= hoy:
            raise ErrorCupo("VALIDATION", f"La fecha de recibo va del inicio del contrato ({c['fecha_inicio']}) a hoy")
        hito_id = datos.get("hito_id") or None
        if hito_id:
            hito_id = self._hito(c, hito_id)["hito_id"]
        documentos = self._documentos_de(c, datos.get("documentos") or [])
        tipos = {d["hash"]: d["tipo_documento"] for d in c["documentos"]}
        if not any(tipos[h] in ig.SOPORTES_RECIBIDO for h in documentos):
            raise ErrorCupo(
                "VALIDATION",
                "Adjunte el acta de recibo o las fotos de la entrega: cárguelas antes como «Acta de recibo a "
                "satisfacción» o «Registro fotográfico»",
            )
        usados = ig.soportes_usados(c)
        for h in documentos:
            if h in usados:
                raise ErrorCupo(
                    "HARD_BLOCK",
                    f"Ese soporte ya respalda la constancia {usados[h]}: cada constancia lleva sus propias actas o fotos",
                    {"recibido_id": usados[h]},
                    regla="SOPORTE_RECIBIDO_REPETIDO",
                    objeto=f"{h}|{c['contrato_id']}",
                )
        gps = datos.get("gps")
        if not isinstance(gps, dict) or gps.get("lat") in (None, "") or gps.get("lon") in (None, ""):
            raise ErrorCupo(
                "VALIDATION",
                "Falta la ubicación de la entrega: use «Usar mi ubicación» o escriba la latitud y la longitud",
            )
        try:
            lat, lon = float(gps["lat"]), float(gps["lon"])
        except (TypeError, ValueError):
            raise ErrorCupo(
                "VALIDATION", "La latitud y la longitud deben ser números (por ejemplo 4.81 y -75.69)"
            ) from None
        if not (-4.3 <= lat <= 13.5 and -82.0 <= lon <= -66.8):
            raise ErrorCupo("VALIDATION", "Esa ubicación no está en Colombia: revise la latitud y la longitud")
        fuente = str(gps.get("fuente") or "").upper()
        ubicacion = ig.ubicacion_recibido(
            lat,
            lon,
            fuente if fuente in ig.FUENTES_GPS else "MANUAL",
            estado["proyectos"].get(c["proyecto_id"], {}),
        )
        n = sum(len(x.get("recibidos") or []) for x in estado["contratos"].values()) + 1
        return [
            (
                "RECIBIDO_CONFIRMADO",
                {
                    **self._base_contrato(c),
                    "recibido_id": f"RC-{n:04d}",
                    "hito_id": hito_id,
                    "valor": valor,
                    "fecha": fecha.isoformat(),
                    "descripcion": self._nota(
                        datos.get("descripcion"),
                        "descripcion",
                        minimo=10,
                        maximo=500,
                        mensaje="Cuente qué se recibió (al menos 10 caracteres)",
                    ),
                    "documentos": documentos,
                    "ubicacion": ubicacion,
                    "recibido_despues": ya + valor,
                },
            )
        ]

    def _op_reportar_estado(self, estado, datos, usuario):
        """Reporte de estado de la empresa: cómo va, qué logró, qué problemas o riesgos tiene."""
        c = self._contrato(estado, datos.get("contrato_id"))
        if not self._empresa(c, datos):
            raise ErrorCupo("FORBIDDEN", "Solo la empresa del contrato reporta su estado")
        semaforo = str(datos.get("semaforo") or "").upper()
        if semaforo not in SEMAFOROS_ESTADO:
            raise ErrorCupo("VALIDATION", f"semaforo debe ser uno de {', '.join(SEMAFOROS_ESTADO)}")
        hoy = pmo.hoy_colombia()
        corte = self._fecha(datos.get("corte") or hoy.isoformat(), "corte")
        if not date.fromisoformat(c["fecha_inicio"]) <= corte <= hoy:
            raise ErrorCupo("VALIDATION", f"La fecha de corte va del inicio del contrato ({c['fecha_inicio']}) a hoy")
        resumen = self._nota(
            datos.get("resumen"),
            "resumen",
            minimo=20,
            maximo=1000,
            mensaje="Cuente en el resumen cómo va el proyecto (al menos 20 caracteres)",
        )
        problemas = self._nota(datos.get("problemas"), "problemas", maximo=1000)
        if semaforo != "AL_DIA" and not problemas:
            raise ErrorCupo("VALIDATION", "Si el proyecto no va al día, cuente qué problemas o riesgos tiene")
        pct = datos.get("pct_estimado")
        pct_estimado = None
        if pct not in (None, ""):
            pct_estimado = _entero(pct, "pct_estimado", permitir_cero=True)
            if pct_estimado > 100:
                raise ErrorCupo("VALIDATION", "El avance estimado va de 0 a 100 %")
        n = sum(len(x["estados"]) for x in estado["contratos"].values()) + 1
        return [
            (
                "ESTADO_REPORTADO",
                {
                    **self._base_contrato(c),
                    "estado_id": f"E-{n:04d}",
                    "corte": corte.isoformat(),
                    "semaforo": semaforo,
                    "resumen": resumen,
                    "logros": self._nota(datos.get("logros"), "logros", maximo=1000),
                    "problemas": problemas,
                    "pct_estimado": pct_estimado,
                    "documentos": self._documentos_de(c, datos.get("documentos") or [], minimo=0),
                },
            )
        ]

    def _op_reportar_gasto(self, estado, datos, usuario):
        """Gasto ejecutado que reporta la empresa, por concepto y con su factura o soporte."""
        c = self._contrato(estado, datos.get("contrato_id"))
        if not self._empresa(c, datos):
            raise ErrorCupo("FORBIDDEN", "Solo la empresa del contrato reporta su gasto")
        concepto = str(datos.get("concepto") or "").upper()
        if concepto not in CONCEPTOS_GASTO:
            raise ErrorCupo("VALIDATION", f"concepto debe ser uno de {', '.join(CONCEPTOS_GASTO)}")
        monto = _entero(datos.get("monto"), "monto")
        if monto > c["valor"]:
            raise ErrorCupo(
                "VALIDATION",
                "Un solo gasto no puede pasar el valor del contrato",
                {"valor": c["valor"], "pedido": monto},
            )
        hoy = pmo.hoy_colombia()
        fecha = self._fecha(datos.get("fecha") or hoy.isoformat(), "fecha")
        if fecha > hoy:
            raise ErrorCupo("VALIDATION", "La fecha del gasto no puede ser futura")
        hito_id = datos.get("hito_id") or None
        if hito_id:
            hito_id = self._hito(c, hito_id)["hito_id"]
        n = sum(len(x["gastos"]) for x in estado["contratos"].values()) + 1
        return [
            (
                "GASTO_REPORTADO",
                {
                    **self._base_contrato(c),
                    "gasto_id": f"G-{n:04d}",
                    "concepto": concepto,
                    "monto": monto,
                    "fecha": fecha.isoformat(),
                    "descripcion": self._nota(
                        datos.get("descripcion"),
                        "descripcion",
                        minimo=5,
                        maximo=300,
                        mensaje="Describa el gasto (al menos 5 caracteres)",
                    ),
                    "hito_id": hito_id,
                    "documentos": self._documentos_de(c, datos.get("documentos")),
                    "gastado_despues": c["gastado"] + monto,
                },
            )
        ]

    # -- precio de las facturas (bloque B4)
    referencia_precios: pb.Referencia | None = None  # las pruebas ponen una propia

    def _referencia_precios(self) -> pb.Referencia:
        if self.referencia_precios is not None:
            return self.referencia_precios
        try:
            return pb.referencia_compartida()
        except FileNotFoundError:
            raise ErrorCupo(
                "UPSTREAM", "Falta la base de precios de referencia (scripts/precios_referencia.py)"
            ) from None

    @staticmethod
    def _precios_permiten_pagar(c: dict, documento: str | None) -> None:
        """No se gira mientras haya una factura con sobrecosto sin resolver, ni contra una factura
        bloqueada, rechazada o con alerta sin aval."""
        revisiones = (c.get("revisiones_precio") or {}).values()
        pendientes = [r for r in revisiones if r["semaforo"] in (pb.SOFT, pb.HARD) and not r["aval"]]
        if pendientes:
            r = pendientes[0]
            raise ErrorCupo(
                "HARD_BLOCK",
                "Hay una factura con alerta (precio o DIAN) sin resolver: el auditor debe avalarla o rechazarla antes de pagar",
                {
                    "revision_id": r["revision_id"],
                    "semaforo": r["semaforo"],
                    "sobrecosto_estimado": r["sobrecosto_estimado"],
                },
            )
        r = next((r for r in revisiones if documento and r["documento"] == documento), None)
        if r and (r["semaforo"] == pb.HARD or (r["aval"] or {}).get("decision") == "RECHAZADA"):
            raise ErrorCupo(
                "HARD_BLOCK",
                "Esa factura está bloqueada o fue rechazada (precio o DIAN): no se paga",
                {"revision_id": r["revision_id"], "semaforo": r["semaforo"]},
            )

    def _op_revisar_precios(self, estado, datos, usuario):
        c = self._contrato(estado, datos.get("contrato_id"))
        self._empresa(c, datos)
        documento = datos.get("documento")
        doc = next((d for d in c["documentos"] if d["hash"] == documento), None) if isinstance(documento, str) else None
        if doc is None or doc["tipo_documento"] != "FACTURA":
            raise ErrorCupo("VALIDATION", "Indique una factura ya cargada en el contrato")
        revisiones = c.get("revisiones_precio") or {}
        if any(r["documento"] == documento for r in revisiones.values()):
            raise ErrorCupo(
                "CONFLICT", "Esa factura ya tiene revisión de precios: si cambió, cargue la factura corregida"
            )
        for x in datos.get("items") if isinstance(datos.get("items"), list) else []:
            if isinstance(x, dict):  # la descripción queda en el libro: sin correos, teléfonos ni documentos
                self._nota(x.get("descripcion"), "descripcion", maximo=300)
        try:
            r = pb.evaluar_factura(self._referencia_precios(), datos.get("items"), con_puntos=False)
        except ValueError as e:
            raise ErrorCupo("VALIDATION", str(e)) from None
        factura = self._factura_leida(datos.get("factura"))
        self._archivo_unico(estado, c, documento, "FACTURA")
        self._factura_no_duplicada(estado, c, factura)
        proyecto = estado["proyectos"].get(c["proyecto_id"], {})
        dian = dm.validar(factura, nit_emisor=c["nit"], nit_adquiriente=proyecto.get("entidad_nit"))
        semaforo, motivos = self._semaforo_factura(r, factura, dian)
        valor = ig.valor_factura({"factura": factura, "valor_total": r["valor_total"]})
        # Conciliación: facturas parecidas en todo el libro y el emisor frente a RUES (Croma).
        parecidas = ig.facturas_parecidas(estado, c, factura, valor, r["items"])
        leida = datos.get("factura") if isinstance(datos.get("factura"), dict) else {}
        rues = ig.conciliacion_rues(self._rues(datos.get("rues")), leida.get("razon_social_emisor"))
        if parecidas:
            semaforo = max(semaforo, pb.SOFT, key=pb.ORDEN_SEMAFORO.get)
            motivos.append(ig.texto_parecidas(parecidas))
        if rues["estado"] in (ig.ALERTA, ig.BLOQUEO):
            semaforo = max(semaforo, pb.HARD if rues["estado"] == ig.BLOQUEO else pb.SOFT, key=pb.ORDEN_SEMAFORO.get)
            motivos.append(f"RUES: {rues['detalle']}")
        if max(valor, r["valor_total"]) > c["valor"]:
            raise ErrorCupo(
                "HARD_BLOCK",
                "La factura vale más que el contrato",
                {"valor_contrato": c["valor"], "valor_factura": max(valor, r["valor_total"])},
                regla="FACTURA_SOBRE_CONTRATO",
                objeto=documento,
            )
        # Lo facturado en el contrato (sin las facturas bloqueadas o rechazadas) no pasa su valor.
        antes = ig.facturado(c)
        if antes + valor > c["valor"]:
            raise ErrorCupo(
                "HARD_BLOCK",
                f"Con esta factura lo facturado ({ig._pesos(antes + valor)}) pasaría el valor del contrato "
                f"({ig._pesos(c['valor'])}): ya hay {ig._pesos(antes)} facturado",
                {"valor_contrato": c["valor"], "valor_factura": valor, "facturado": antes},
                regla="FACTURA_SOBRE_CONTRATO",
                objeto=documento,
            )
        # Y se mira contra el avance: cobrar más de lo que la misma empresa reporta como hecho pide aval.
        aprobado, reportado = pmo.valor_aprobado(c), pmo.valor_reportado(c)
        validacion = ig.verificacion_factura(
            valor=valor,
            antes=antes,
            valor_contrato=c["valor"],
            aprobado=aprobado,
            reportado=reportado,
            dian=dian,
            semaforo_precio=r["semaforo"],
            recibido=ig.recibido(c),
            parecidas=parecidas,
            rues=rues,
        )
        if antes + valor > reportado:
            semaforo = max(semaforo, pb.SOFT, key=pb.ORDEN_SEMAFORO.get)
            motivos.append(next(v["detalle"] for v in validacion if v["regla"] == "AVANCE"))
        n = sum(len(x.get("revisiones_precio") or {}) for x in estado["contratos"].values()) + 1
        ref_items = ("n", "cl", "uwl", "ucl", "sigma_log", "dispersa", "desde", "hasta")
        items = [
            {
                **{
                    k: x[k]
                    for k in ("descripcion", "unidad", "cantidad", "precio_unitario", "valor", "veredicto", "puntaje")
                },
                "referencia": {k: x["referencia"].get(k) for k in ref_items if k in x["referencia"]},
                "sobrecosto_estimado": x.get("sobrecosto_estimado", 0),
                "explicacion": x["explicacion"],
            }
            for x in r["items"]
        ]
        return [
            (
                "PRECIOS_REVISADOS",
                {
                    **self._base_contrato(c),
                    "revision_id": f"R-{n:04d}",
                    "documento": documento,
                    "semaforo": semaforo,
                    "semaforo_precio": r["semaforo"],
                    "motivos": motivos,
                    # Sin NIT ni razón social: el emisor es la empresa del contrato y el adquiriente su entidad.
                    "factura": {k: factura.get(k) for k in ("numero", "cufe", "fecha", "subtotal", "total", "lectura")},
                    "dian": dian,
                    "puntaje": r["puntaje"],
                    "valor_total": r["valor_total"],
                    "sobrecosto_estimado": r["sobrecosto_estimado"],
                    "sin_referencia": r["sin_referencia"],
                    "items": items,
                    "fuente": r["fuente"],
                    "validacion": validacion,
                    "parecidas": parecidas,
                    "rues": {k: rues[k] for k in ("fuente", "estado", "estado_matricula", "activa", "nombre_coincide")},
                    "avance": {
                        "valor_contrato": c["valor"],
                        "aprobado": aprobado,
                        "reportado": reportado,
                        "valor_factura": valor,
                        "facturado_antes": antes,
                        "facturado_despues": antes + valor,
                    },
                },
            )
        ]

    @staticmethod
    def _factura_leida(f) -> dict:
        """Encabezado de la factura que leyó el servidor (doc_extractor): solo campos conocidos."""
        if not isinstance(f, dict):
            return {"lectura": None}
        texto = {k: str(f[k]).strip()[:120] for k in dm.CAMPOS_CUFE + ("cufe",) if f.get(k) not in (None, "")}
        return {**texto, "lectura": str(f.get("lectura") or "")[:40] or None}

    @staticmethod
    def _rues(r) -> dict | None:
        """Lo que trajo el servidor de RUES (por Croma) para el NIT que factura. La razón social se usa
        para comparar y no se guarda."""
        if not isinstance(r, dict) or r.get("fuente") not in ("CROMA", "DATOS_GOV"):
            return None
        return {
            "fuente": r["fuente"],
            "encontrado": bool(r.get("encontrado")),
            "estado_matricula": str(r.get("estado_matricula") or "")[:40] or None,
            "razon_social": str(r.get("razon_social") or "")[:160] or None,
        }

    @staticmethod
    def _factura_no_duplicada(estado: dict, c: dict, f: dict) -> None:
        """Duplicado exacto en cualquier contrato: mismo CUFE, o mismo número del mismo emisor."""
        cufe, numero = (f.get("cufe") or "").lower(), dm.numero_normalizado(f.get("numero"))
        for otro in estado["contratos"].values():
            for r in (otro.get("revisiones_precio") or {}).values():
                previa = r.get("factura") or {}
                mismo_cufe = cufe and (previa.get("cufe") or "").lower() == cufe
                mismo_numero = (
                    numero and otro["nit"] == c["nit"] and dm.numero_normalizado(previa.get("numero")) == numero
                )
                if mismo_cufe or mismo_numero:
                    raise ErrorCupo(
                        "HARD_BLOCK",
                        f"Factura duplicada: {'ese CUFE' if mismo_cufe else 'ese número de factura de la misma empresa'} ya se presentó en el contrato {otro['contrato_id']} ({r['revision_id']})",
                        {"contrato_id": otro["contrato_id"], "revision_id": r["revision_id"]},
                        regla="FACTURA_REPETIDA",
                        objeto=f"{c['contrato_id']}|{cufe or numero}",
                    )

    @staticmethod
    def _semaforo_factura(r: dict, f: dict, dian: dict) -> tuple[str, list[str]]:
        """Semáforo de la factura: el peor entre el precio, la DIAN simulada y el cuadre de los ítems."""
        motivos, semaforo = [], r["semaforo"]
        if r["semaforo"] in (pb.SOFT, pb.HARD):
            motivos.append("Precio por encima de lo que pagó el Estado por lo mismo")

        def subir(a: str, motivo: str) -> None:
            nonlocal semaforo
            semaforo = max(semaforo, a, key=pb.ORDEN_SEMAFORO.get)
            motivos.append(motivo)

        if dian["estado"] == dm.RECHAZADA:
            subir(pb.HARD, f"DIAN simulada: {dian['motivo']}")
        elif dian["estado"] == dm.NO_VERIFICABLE:
            subir(pb.SOFT, f"DIAN simulada sin validar: {dian['motivo']}")
        subtotal = f.get("subtotal")
        if subtotal:
            base = int(Decimal(subtotal).quantize(Decimal(1), rounding=ROUND_HALF_UP))
            if abs(r["valor_total"] - base) > max(len(r["items"]), base // 200):
                detalle = f"Los ítems suman {r['valor_total']:,} y la factura dice {base:,} antes de impuestos".replace(
                    ",", "."
                )
                if f.get("lectura") == "XML_UBL":
                    raise ErrorCupo(
                        "VALIDATION", detalle + ": revise los ítems", {"items": r["valor_total"], "subtotal": base}
                    )
                subir(pb.SOFT, detalle)
        return semaforo, motivos

    def _op_avalar_precios(self, estado, datos, usuario):
        c = self._contrato(estado, datos.get("contrato_id"))
        rid = datos.get("revision_id")
        r = (c.get("revisiones_precio") or {}).get(rid) if isinstance(rid, str) else None
        if r is None:
            raise ErrorCupo("NOT_FOUND", f"Revisión de precios desconocida: {rid}")
        self._entidad_del_contrato(estado, c)
        if r["semaforo"] not in (pb.SOFT, pb.HARD):
            raise ErrorCupo("VALIDATION", "Esa factura no tiene alerta de precio: no necesita aval")
        if r["aval"]:
            raise ErrorCupo("CONFLICT", "Esa revisión ya tiene decisión del auditor")
        if r["usuario"] == usuario:
            raise ErrorCupo("FORBIDDEN", "Quien registró la factura no puede avalarla")
        decision = str(datos.get("decision") or "").upper()
        if decision not in ("APROBADA", "RECHAZADA"):
            raise ErrorCupo("VALIDATION", "decision debe ser APROBADA o RECHAZADA")
        if r["semaforo"] == pb.HARD and decision == "APROBADA":
            raise ErrorCupo(
                "HARD_BLOCK",
                "Una factura bloqueada (precio sobre el límite de control o rechazada por la DIAN) no se puede avalar: solo rechazar",
            )
        observacion = self._nota(
            datos.get("observacion"),
            "observacion",
            minimo=15,
            mensaje="Explique la decisión en la observación (al menos 15 caracteres)",
        )
        return [
            (
                "PRECIOS_AVALADOS",
                {**self._base_contrato(c), "revision_id": rid, "decision": decision, "observacion": observacion},
            )
        ]

    def _op_solicitar_cierre(self, estado, datos, usuario):
        c = self._contrato(estado, datos.get("contrato_id"))
        if not self._empresa(c, datos):
            raise ErrorCupo("FORBIDDEN", "Solo la empresa del contrato pide el cierre")
        if (c["cierre"] or {}).get("estado") == "SOLICITADO":
            raise ErrorCupo("CONFLICT", "El cierre ya está pedido y en revisión")
        faltan = [h for h in c["hitos"] if h["pct_aprobado"] < 100]
        if faltan:
            raise ErrorCupo(
                "VALIDATION",
                "Faltan hitos por aprobar al 100 %: "
                + ", ".join(f"{h['nombre']} ({h['pct_aprobado']} %)" for h in faltan),
                {"hitos": [h["hito_id"] for h in faltan]},
            )
        documentos = self._documentos_de(c, datos.get("documentos"))
        return [
            (
                "CIERRE_SOLICITADO",
                {**self._base_contrato(c), "documentos": documentos, "nota": self._nota(datos.get("nota"))},
            )
        ]

    def _op_finalizar_contrato(self, estado, datos, usuario):
        c = self._contrato(estado, datos.get("contrato_id"))
        self._entidad_del_contrato(estado, c)
        decision = str(datos.get("decision") or "APROBADO").upper()
        pedido = (c["cierre"] or {}).get("estado") == "SOLICITADO"
        if decision == "RECHAZADO":
            if not pedido:
                raise ErrorCupo("VALIDATION", "No hay una solicitud de cierre que devolver")
            observacion = self._nota(
                datos.get("observacion"), minimo=10, mensaje="Explique qué falta para cerrar (al menos 10 caracteres)"
            )
            return [("CIERRE_DEVUELTO", {**self._base_contrato(c), "observacion": observacion})]
        if decision != "APROBADO":
            raise ErrorCupo("VALIDATION", "decision debe ser APROBADO o RECHAZADO")
        if any(a["estado"] == "EN_REVISION" for a in c["avances"].values()):
            raise ErrorCupo("VALIDATION", "Hay avances sin auditar: audítelos antes de finalizar")
        observacion = self._nota(
            datos.get("observacion"),
            minimo=0 if pedido else 15,
            mensaje="Sin solicitud de cierre de la empresa es una terminación anticipada: "
            "explique el motivo (al menos 15 caracteres)",
        )
        aprobado = pmo.valor_aprobado(c)
        if c["pagado"] < aprobado:
            falta_recibir = max(0, aprobado - ig.recibido(c))
            raise ErrorCupo(
                "VALIDATION",
                "Pague lo aprobado antes de liquidar el contrato"
                + (
                    f": antes falta confirmar el recibido de {ig._pesos(falta_recibir)} (pestaña Recibido)"
                    if falta_recibir
                    else ""
                ),
                {"aprobado": aprobado, "pagado": c["pagado"], "falta": aprobado - c["pagado"]},
            )
        a = estado["asignaciones"][c["asignacion_id"]]
        pagado = c["pagado"]
        cierre_reserva = {
            "asignacion_id": a["asignacion_id"],
            "monto_final": pagado,
            "remanente": a["monto"] - pagado,
            "estado": "CLOSED" if pagado > 0 else "CANCELLED",
            "barrido": "AUTO_SWEEP" if pagado < a["monto"] else None,
        }
        final = {
            **self._base_contrato(c),
            "estado": "CLOSED" if pagado > 0 else "CANCELLED",
            "pagado": pagado,
            "liberado": c["valor"] - pagado,
            "anticipado": not pedido,
            "observacion": observacion,
            "pct_fisico": pmo.pct_fisico(c),
        }
        return [("CIERRE_ASIGNACION", cierre_reserva), ("CONTRATO_FINALIZADO", final)]

    def _op_reclasificar_proyecto(self, estado, datos, usuario):
        proyecto = self._proyecto(estado, datos.get("proyecto_id"))
        rubro_id = datos.get("rubro_id") or None
        if rubro_id is not None:
            self._rubro(estado, rubro_id)
        if rubro_id == proyecto["rubro_id"]:
            raise ErrorCupo("VALIDATION", "El proyecto ya está en ese rubro")
        reservado = _reservado_por_proyecto(estado).get(proyecto["proyecto_id"], 0)
        if reservado:
            raise ErrorCupo(
                "VALIDATION",
                "El proyecto ya tiene cupo reservado en su rubro: cierre o cancele la reserva antes de reclasificar",
                {"reservado": reservado},
            )
        motivo = _texto(datos.get("motivo"), "motivo", minimo=5, maximo=500)
        payload = {
            "proyecto_id": proyecto["proyecto_id"],
            "rubro_id": rubro_id,
            "antes": proyecto["rubro_id"],
            "motivo": motivo,
            "clasificacion_automatica": proyecto["clasificacion"]["rubro_id"],
        }
        return [("PROYECTO_RECLASIFICADO", payload)]
