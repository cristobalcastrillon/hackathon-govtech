"""Libro de eventos del motor de cupos: estado, operaciones y auditoría.

Cada cambio (aporte, retiro, necesidad, aprobación de topes, reserva o cierre) es un
evento con hash SHA-256 encadenado al anterior. El estado se reconstruye siempre a
partir de los eventos: lo que se ve es exactamente lo que quedó registrado. Cada
operación valida y escribe dentro de una transacción `BEGIN IMMEDIATE`, así que dos
reservas simultáneas no pueden pasarse del cupo.

Regla de recálculo: una compra (reserva) solo descuenta del cupo y nunca mueve los
porcentajes. Los porcentajes cambian solo cuando el coordinador aprueba la propuesta
difusa o fija un ajuste manual con motivo. Los aportes, retiros y necesidades
verificadas dejan lista una propuesta nueva para aprobar.

Almacenamiento: SQLite (tabla `cupos_eventos`). Es el mismo modelo de eventos que
`outbox_events` de la guía, para pasarlo a PostgreSQL sin cambiar la lógica.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sqlite3
import threading
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import ClassVar

from backend.services import budget_engine as be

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
}
# Eventos que cambian la propuesta y justifican pedir una nueva aprobación
MOTIVO_RECALCULO = {
    "APORTE": "Entró plata nueva",
    "RETIRO_APORTE": "Salió plata de un actor",
    "NECESIDAD_VERIFICADA": "Cambió una necesidad verificada",
    "PARAMETROS": "Cambiaron los parámetros del motor",
}


class ErrorCupo(Exception):
    """Error con el formato común de la API: {"error": {"code", "message", "details"}}."""

    ESTADO_HTTP: ClassVar[dict[str, int]] = {
        "HARD_BLOCK": 409,
        "CONFLICT": 409,
        "VALIDATION": 422,
        "NOT_FOUND": 404,
        "FORBIDDEN": 403,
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
        if not valor.is_integer():
            raise ErrorCupo("VALIDATION", f"{campo} debe ser un número entero de pesos")
        valor = int(valor)
    if isinstance(valor, str):
        limpio = valor.strip().replace(".", "").replace(",", "").replace(" ", "")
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
    digitos = re.sub(r"\D", "", str(valor).split("-")[0])
    if not 5 <= len(digitos) <= 15:
        raise ErrorCupo("VALIDATION", "proveedor_nit debe tener entre 5 y 15 dígitos (sin DV)")
    return digitos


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
    else:
        raise ValueError(f"Tipo de evento desconocido: {tipo}")

    if tipo in MOTIVO_RECALCULO:
        estado["eventos_desde_tope"].append(tipo)
    estado["libro"] = ev["libro"]
    estado["seq"] = ev["seq"]
    estado["hash"] = ev["hash"]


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
)
"""


class Libro:
    """Libro de cupos en SQLite. Seguro entre hilos y entre procesos."""

    def __init__(
        self,
        ruta_db: str | Path,
        ruta_base: str | Path,
        ruta_demo: str | Path | None = None,
        exigir_doble_validacion: bool = False,
    ):
        self.ruta_db = Path(ruta_db)
        self.ruta_base = Path(ruta_base)
        self.ruta_demo = Path(ruta_demo) if ruta_demo else None
        self.exigir_doble_validacion = exigir_doble_validacion
        self._candado = threading.RLock()
        self.ruta_db.parent.mkdir(parents=True, exist_ok=True)
        with self._conectar() as conn:
            conn.execute(_ESQUEMA)

    # -- infraestructura
    def _conectar(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.ruta_db, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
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
        if escenario == "demo":
            if not self.ruta_demo or not self.ruta_demo.exists():
                raise ErrorCupo("NOT_FOUND", "No hay escenario de demostración configurado")
            guion = json.loads(self.ruta_demo.read_text(encoding="utf-8"))
            for paso in guion["operaciones"]:
                datos = {k: v for k, v in paso.items() if k not in ("op", "usuario")}
                quien = paso.get("usuario", "escenario-demo")
                for tipo, payload in self._preparar(paso["op"], estado, datos, quien):
                    payload["simulado"] = True
                    self._escribir(conn, estado, libro, tipo, payload, quien)
        return estado

    def _transaccion(self, operacion: str, datos: dict, usuario: str) -> dict:
        usuario = _texto(usuario, "usuario", minimo=1, maximo=120)
        with self._candado, self._conectar() as conn:
            conn.execute("BEGIN IMMEDIATE")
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
        return construir_vista(estado)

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
        with self._candado, self._conectar() as conn:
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

    def eventos(self, limite: int = 200, libro: int | None = None) -> dict:
        with self._conectar() as conn:
            libro = libro or self._libro_actual(conn)
            filas = conn.execute(
                "SELECT * FROM cupos_eventos WHERE libro = ? ORDER BY seq DESC LIMIT ?",
                (libro, max(1, min(int(limite), 1000))),
            ).fetchall()
        eventos = []
        for f in filas:
            ev = self._fila_a_evento(f)
            if ev["tipo"] == "ESTADO_INICIAL":
                ev["payload"] = {"escenario": ev["payload"]["escenario"], "fuente": ev["payload"]["base"]["fuente"]}
            eventos.append(ev)
        return {"libro": libro, "eventos": eventos, "verificacion": self.verificar_cadena()}

    def verificar_cadena(self) -> dict:
        """Recalcula los hashes de todos los libros y verifica el encadenamiento."""
        with self._conectar() as conn:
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

    def nuevo_libro(self, escenario: str, usuario: str) -> dict:
        if escenario not in ("base", "demo"):
            raise ErrorCupo("VALIDATION", "El escenario debe ser 'base' o 'demo'")
        return self._transaccion("nuevo_libro", {"escenario": escenario}, usuario)

    # -- validación de cada operación: devuelve los eventos a escribir
    def _preparar(self, operacion: str, estado: dict, datos: dict, usuario: str) -> list[tuple[str, dict]]:
        preparar = getattr(self, f"_op_{operacion}", None)
        if preparar is None:
            raise ErrorCupo("VALIDATION", f"Operación desconocida: {operacion}")
        return preparar(estado, datos or {}, usuario)

    @staticmethod
    def _rubro(estado: dict, rubro_id) -> str:
        if rubro_id not in estado["rubros"]:
            raise ErrorCupo("NOT_FOUND", f"Rubro desconocido: {rubro_id}", {"rubros": estado["orden"]})
        return rubro_id

    @staticmethod
    def _version(estado: dict, datos: dict) -> None:
        esperada = datos.get("version")
        if esperada not in (None, "") and int(esperada) != estado["seq"]:
            raise ErrorCupo(
                "CONFLICT",
                "El libro cambió mientras revisaba la propuesta; vuelva a cargarla antes de aprobar",
                {"version_esperada": int(esperada), "version_actual": estado["seq"]},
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
        if actor_id not in estado["actores"]:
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
        n = estado["necesidades"].get(nid)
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

    def _op_reservar(self, estado, datos, usuario):
        rubro_id = self._rubro(estado, datos.get("rubro_id"))
        actual = topes_vigentes(estado)["rubros"][rubro_id]
        if "pct_disponible" in datos:  # solo para guiones de demostración
            monto = actual["disponible"] * int(datos["pct_disponible"]) // 100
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
        if datos.get("actor_id") and datos["actor_id"] not in estado["actores"]:
            raise ErrorCupo("NOT_FOUND", f"Actor desconocido: {datos['actor_id']}")
        payload = {
            "asignacion_id": f"A-{len(estado['asignaciones']) + 1:04d}",
            "rubro_id": rubro_id,
            "monto": monto,
            "descripcion": _texto(datos.get("descripcion"), "descripcion", minimo=5),
            "proveedor_nit": _nit(datos.get("proveedor_nit")),
            "municipio_divipola": _divipola(datos.get("municipio_divipola")),
            "actor_id": datos.get("actor_id") or None,
            "disponible_antes": actual["disponible"],
        }
        return [("ASIGNACION", payload)]

    def _op_cerrar_reserva(self, estado, datos, usuario):
        aid = datos.get("asignacion_id")
        a = estado["asignaciones"].get(aid)
        if a is None:
            raise ErrorCupo("NOT_FOUND", f"Asignación desconocida: {aid}")
        if a["estado"] != "RESERVED":
            raise ErrorCupo("VALIDATION", f"La asignación {aid} ya está {a['estado']}")
        if "pct_final" in datos:  # solo para guiones de demostración
            monto_final = a["monto"] * int(datos["pct_final"]) // 100
        else:
            monto_final = _entero(datos.get("monto_final"), "monto_final", permitir_cero=True)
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
        porcentajes = datos.get("porcentajes") or {}
        if set(porcentajes) - set(estado["rubros"]):
            raise ErrorCupo("NOT_FOUND", "Hay rubros desconocidos en los porcentajes")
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
        nuevos = be.Parametros.desde_dict(
            {
                "exponente": datos.get("exponente", actual.exponente),
                "pisos_pct": datos.get("pisos_pct", actual.pisos_pct),
                "fase_pct": datos.get("fase_pct", actual.fase_pct),
            }
        )
        try:
            nuevos.validar(estado["orden"])
        except ValueError as e:
            raise ErrorCupo("VALIDATION", str(e)) from e
        motivo = _texto(datos.get("motivo"), "motivo", minimo=5, maximo=500)
        return [("PARAMETROS", {"parametros": nuevos.a_dict(), "motivo": motivo})]
