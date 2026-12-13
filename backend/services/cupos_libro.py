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
import math
import re
import sqlite3
import threading
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlparse

from backend.services import budget_engine as be
from backend.services import proyectos as pr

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
        "hace": "Publica proyectos, reporta necesidades y propone el rubro de sus proyectos",
    },
    NACION: {
        "nombre": "Nación",
        "quienes": "UNGRD, Fondo Milagro y ministerios",
        "hace": "Pone la plata, aprueba topes, verifica necesidades, reserva cupo y trae SECOP II",
    },
    PROVEEDOR: {
        "nombre": "Proveedores",
        "quienes": "Empresas que contratan con el Estado",
        "hace": "Pasan la debida diligencia, ven los proyectos que les encajan y se postulan",
    },
}
# Qué operación del libro puede hacer cada grupo. Lo que no está aquí lo hace solo un administrador.
PERMISOS: dict[str, set[str]] = {
    "aportar": {NACION},
    "retirar": {NACION},
    "aprobar_propuesta": {NACION},
    "fijar_manual": {NACION},
    "fijar_parametros": {NACION},
    "registrar_necesidad": {GOBIERNO, NACION},
    "verificar_necesidad": {NACION},
    "reservar": {NACION},
    "cerrar_reserva": {NACION},
    "sincronizar_proyectos": {NACION},
    "reclasificar_proyecto": {GOBIERNO, NACION},
    "asignar_grupo": {NACION},
    "evaluar_proveedor": {NACION},
    "postular": {PROVEEDOR},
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

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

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
        "fuente_proyectos": None,
        "ultima_sincronizacion": None,
    }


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
    elif tipo == "PROYECTOS_SINCRONIZADOS":
        estado["fuente_proyectos"] = p["fuente"]
        estado["ultima_sincronizacion"] = {
            "usuario": ev["usuario"],
            "creado": ev["creado"],
            "seq": ev["seq"],
            **{k: p[k] for k in ("en_archivo", "registrados", "actualizados", "ausentes")},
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
    elif tipo == "PROVEEDOR_POSTULADO":
        estado["proveedores"][p["nit"]]["postulaciones"].append(p["proyecto_id"])
        estado["proyectos"][p["proyecto_id"]].setdefault("postulantes", []).append(
            {"nit": p["nit"], "razon_social": p["razon_social"], "puntaje": p["puntaje"], "seq": ev["seq"]}
        )
    else:
        raise ValueError(f"Tipo de evento desconocido: {tipo}")

    if tipo in MOTIVO_RECALCULO:
        estado["eventos_desde_tope"].append(tipo)
    estado["libro"] = ev["libro"]
    estado["seq"] = ev["seq"]
    estado["hash"] = ev["hash"]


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
            "proyecto": {**p, "reservado": _reservado_por_proyecto(estado).get(proyecto_id, 0)},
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

    def proveedor(self, nit: str) -> dict | None:
        return self.estado()["proveedores"].get(str(nit))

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
        if proyecto["proyecto_id"] in prov["postulaciones"]:
            raise ErrorCupo("CONFLICT", "Ya está postulado a este proyecto")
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
