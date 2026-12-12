"""
Adaptador de listas restrictivas: CumplimientoPRO -> contrato `restrictive_lists_result`.

Es el ÚNICO punto de integración con CumplimientoPRO (AGENTS.md §5). La salida
cumple `schemas/restrictive_lists_result.schema.json`.

Uso:
    from backend.services.restrictive_lists import consultar, consultar_con_evidencia

    resultado = consultar("900123456", "CONSTRUCTORA EJEMPLO SAS", tipo_documento="NIT")
    resultado, evidencia = consultar_con_evidencia(...)   # evidencia -> PostgreSQL (fuera de cadena)

Modos (variable RESTRICTIVE_LISTS_MODE):
    demo             (por defecto) lee data/demo/restrictive_lists.json, sin internet.
                     Siempre devuelve "simulado": true.
    cumplimientopro  llama a la app CumplimientoPRO por HTTP (login + /api/analizar +
                     /api/job/<id>). Cada consulta gasta cupo del plan de esa cuenta.
                     Se integra como servicio y no copiando su código: CumplimientoPRO
                     es propietario y este repositorio es MIT.

Clasificación (guía §3.1):
    Vinculantes -> vinculante_hit = true -> HARD_BLOCK:
        ONU, SIRI (Procuraduría), CONTRALORIA, SECOP_CADUCIDAD.
    Todo lo demás (OFAC, PEP, DIAN ficticios, Banco Mundial, UE, ...) con coincidencia
    va en no_vinculante_hits y sube el puntaje de riesgo.
    En una fuente vinculante, una coincidencia solo por nombre (posible homónimo)
    también cuenta como hit: en listas restrictivas el peor error es el falso negativo.

Fuentes que no se pudieron consultar:
    - Vinculante con error (captcha, portal caído, tiempo agotado) -> se lanza
      ConsultaIncompleta: no se puede afirmar que el proveedor está limpio.
    - Omitida porque no aplica al tipo de documento (p. ej. Contraloría no admite NIT
      en CumplimientoPRO) -> no se lista en fuentes_consultadas. Quien llama ve el hueco
      con `fuentes_vinculantes_faltantes()` y debe consultar a las personas naturales
      (beneficiarios finales / representantes) con su cédula.
    - No vinculante con error -> se omite de fuentes_consultadas, sin bloquear.

SECOP (multas y caducidad) no está en CumplimientoPRO: lo calcula quien llama desde
ClickHouse (`ch_secop_sanctions`) y lo pasa en `secop=SancionesSecop(...)`.

evidence_hash = SHA-256 del JSON canónico de la evidencia (lo que devuelve
consultar_con_evidencia). Solo el hash va al ledger; la evidencia, que puede traer
datos personales de las listas, se guarda fuera de cadena (Ley 1581).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

# ── Vocabulario ──────────────────────────────────────────────────────────

# id de lista en CumplimientoPRO -> nombre canónico en este proyecto
NOMBRE_CANONICO: dict[str, str] = {
    "onu": "ONU",
    "procuraduria": "SIRI",
    "contraloria": "CONTRALORIA",
    "ofac": "OFAC",
    "pep": "PEP",
    "dian": "DIAN_FICTICIOS",
    "bm": "BANCO_MUNDIAL",
    "bid": "BID",
    "fsf": "UE",
    "policia": "POLICIA",
    "inhabilidades": "INHABILIDADES_POLICIA",
    "rama_judicial": "RAMA_JUDICIAL",
    "bdme": "BDME",
    "interpol": "INTERPOL",
    "icij": "ICIJ",
    "cia": "CIA_LIDERES",
    "nsopw": "NSOPW",
    "registraduria": "REGISTRADURIA",
}

VINCULANTES: frozenset[str] = frozenset(
    {"ONU", "SIRI", "CONTRALORIA", "SECOP_CADUCIDAD"}
)

# Listas que se piden por defecto: las vinculantes + las informativas rápidas.
LISTAS_POR_DEFECTO = [
    "onu",
    "procuraduria",
    "contraloria",
    "ofac",
    "pep",
    "dian",
    "bm",
    "bid",
    "fsf",
]

TIPOS_DOCUMENTO = {"CC", "CE", "TI", "PA", "PEP", "PPT", "NIT"}

_RAIZ = Path(__file__).resolve().parents[2]
_ZONA = ZoneInfo("America/Bogota")


class ConsultaIncompleta(RuntimeError):
    """Una fuente vinculante no se pudo consultar: no hay base para declarar limpio."""

    def __init__(self, documento: str, fuentes: list[str], detalle: dict[str, str]):
        self.documento = documento
        self.fuentes = fuentes
        self.detalle = detalle
        super().__init__(f"Fuentes vinculantes no consultadas: {', '.join(fuentes)}")


class ErrorCumplimientoPro(RuntimeError):
    """CumplimientoPRO no respondió como se esperaba (login, cupo, job fallido, tiempo)."""


@dataclass(frozen=True)
class SancionesSecop:
    """Resumen de `ch_secop_sanctions` para el documento, calculado por quien llama."""

    caducidad: bool = False
    multas: int = 0


# ── API pública ──────────────────────────────────────────────────────────


def consultar(
    documento: str,
    nombre: str,
    tipo_documento: str = "NIT",
    listas: list[str] | None = None,
    secop: SancionesSecop | None = None,
) -> dict[str, Any]:
    """Consulta el documento y devuelve el resultado según el contrato."""
    return consultar_con_evidencia(documento, nombre, tipo_documento, listas, secop)[0]


def consultar_con_evidencia(
    documento: str,
    nombre: str,
    tipo_documento: str = "NIT",
    listas: list[str] | None = None,
    secop: SancionesSecop | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Como consultar(), pero devuelve también la evidencia cuyo SHA-256 es evidence_hash."""
    documento = _solo_digitos(documento)
    if not documento:
        raise ValueError("documento debe tener al menos un dígito")
    tipo_documento = (tipo_documento or "NIT").upper()
    if tipo_documento not in TIPOS_DOCUMENTO:
        raise ValueError(f"tipo_documento no válido: {tipo_documento}")
    listas = listas or _listas_configuradas()

    modo = os.environ.get("RESTRICTIVE_LISTS_MODE", "demo").strip().lower()
    if modo == "demo":
        crudos, simulado = _consultar_demo(documento), True
    elif modo == "cumplimientopro":
        crudos, simulado = (
            _consultar_cumplimientopro(documento, nombre, tipo_documento, listas),
            False,
        )
    else:
        raise ValueError(f"RESTRICTIVE_LISTS_MODE desconocido: {modo}")

    fuentes = [_normalizar_fuente(r) for r in crudos]
    if secop is not None:
        fuentes += _fuentes_secop(secop)

    no_consultadas = {
        f["fuente"]: f.get("motivo", "")
        for f in fuentes
        if f["estado"] == "no_consultada" and f["fuente"] in VINCULANTES
    }
    if no_consultadas:
        raise ConsultaIncompleta(documento, sorted(no_consultadas), no_consultadas)

    consultadas = [
        f
        for f in fuentes
        if f["estado"] in ("limpio", "coincidencia", "coincidencia_nombre")
    ]
    con_hit = [f["fuente"] for f in consultadas if f["estado"] != "limpio"]

    evidencia = {
        "documento": documento,
        "tipo_documento": tipo_documento,
        "consultado_en": datetime.now(_ZONA).isoformat(timespec="seconds"),
        "simulado": simulado,
        "fuentes": fuentes,
    }
    resultado = {
        "documento": documento,
        "vinculante_hit": any(f in VINCULANTES for f in con_hit),
        "no_vinculante_hits": _sin_repetir(f for f in con_hit if f not in VINCULANTES),
        "fuentes_consultadas": _sin_repetir(f["fuente"] for f in consultadas),
        "evidence_hash": hash_evidencia(evidencia),
        "simulado": simulado,
    }
    return resultado, evidencia


def hash_evidencia(evidencia: dict[str, Any]) -> str:
    """SHA-256 (hex minúscula) del JSON canónico: claves ordenadas, sin espacios, UTF-8."""
    canonico = json.dumps(
        evidencia, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def fuentes_vinculantes_faltantes(
    resultado: dict[str, Any], incluir_secop: bool = True
) -> list[str]:
    """Vinculantes que no quedaron en fuentes_consultadas (omitidas o no pedidas)."""
    esperadas = VINCULANTES if incluir_secop else VINCULANTES - {"SECOP_CADUCIDAD"}
    return sorted(esperadas - set(resultado["fuentes_consultadas"]))


# ── Normalización ────────────────────────────────────────────────────────


def _normalizar_fuente(r: dict[str, Any]) -> dict[str, Any]:
    """Resultado de una lista de CumplimientoPRO -> registro de evidencia."""
    lista_id = str(r.get("lista_id") or "")
    estado = r.get("estado")
    if estado not in (
        "limpio",
        "coincidencia",
        "coincidencia_nombre",
        "omitida",
        "no_consultada",
    ):
        # Mismo criterio que CumplimientoPRO: sin estado reconocible no hay "limpio".
        estado = "no_consultada"
    out: dict[str, Any] = {
        "fuente": NOMBRE_CANONICO.get(lista_id, lista_id.upper()),
        "lista_id": lista_id,
        "estado": estado,
        "encontrados": int(r.get("encontrados") or 0),
    }
    motivo = r.get("error") or r.get("motivo")
    if motivo:
        out["motivo"] = str(motivo)[:300]
    if r.get("registros"):
        out["registros"] = r["registros"]
    return out


def _fuentes_secop(s: SancionesSecop) -> list[dict[str, Any]]:
    return [
        {
            "fuente": "SECOP_CADUCIDAD",
            "lista_id": "secop",
            "estado": "coincidencia" if s.caducidad else "limpio",
            "encontrados": int(s.caducidad),
        },
        {
            "fuente": "SECOP_MULTAS",
            "lista_id": "secop",
            "estado": "coincidencia" if s.multas else "limpio",
            "encontrados": int(s.multas),
        },
    ]


def _sin_repetir(valores) -> list[str]:
    return list(dict.fromkeys(valores))


def _solo_digitos(valor: Any) -> str:
    return "".join(c for c in str(valor or "") if c.isdigit())


def _listas_configuradas() -> list[str]:
    valor = os.environ.get("CUMPLIMIENTOPRO_LISTAS", "").strip()
    return [x.strip() for x in valor.split(",") if x.strip()] or list(
        LISTAS_POR_DEFECTO
    )


# ── Modo demo (offline) ──────────────────────────────────────────────────


def _consultar_demo(documento: str) -> list[dict[str, Any]]:
    ruta = Path(
        os.environ.get("RESTRICTIVE_LISTS_DEMO_FILE")
        or _RAIZ / "data/demo/restrictive_lists.json"
    )
    with open(ruta, encoding="utf-8") as f:
        fixtures = json.load(f)
    caso = fixtures.get(documento) or fixtures["_default"]
    return [
        {"lista_id": lista_id, **datos} for lista_id, datos in caso["listas"].items()
    ]


# ── Modo CumplimientoPRO (HTTP) ──────────────────────────────────────────


def _consultar_cumplimientopro(
    documento: str, nombre: str, tipo_documento: str, listas: list[str]
) -> list[dict]:
    import requests  # solo hace falta en este modo

    url = _env_obligatoria("CUMPLIMIENTOPRO_URL").rstrip("/")
    timeout_total = int(os.environ.get("CUMPLIMIENTOPRO_TIMEOUT_S", "600"))
    datos = {
        "nombre": nombre or documento,
        "tipo_documento": tipo_documento,
        "numero_documento": documento,
    }
    if tipo_documento == "NIT":
        datos["nit"] = documento

    with requests.Session() as s:
        r = s.post(
            f"{url}/login",
            timeout=30,
            json={
                "email": _env_obligatoria("CUMPLIMIENTOPRO_EMAIL"),
                "password": _env_obligatoria("CUMPLIMIENTOPRO_PASSWORD"),
            },
        )
        if r.status_code != 200:
            raise ErrorCumplimientoPro(f"Login rechazado ({r.status_code})")

        r = s.post(
            f"{url}/api/analizar", timeout=30, json={"listas": listas, "datos": datos}
        )
        if r.status_code != 200:
            raise ErrorCumplimientoPro(
                f"/api/analizar respondió {r.status_code}: {_error_de(r)}"
            )
        job_id = r.json()["job_id"]

        limite = time.monotonic() + timeout_total
        espera = 2.0
        while True:
            r = s.get(f"{url}/api/job/{job_id}", timeout=30)
            if r.status_code != 200:
                raise ErrorCumplimientoPro(
                    f"/api/job respondió {r.status_code}: {_error_de(r)}"
                )
            job = r.json()
            if job.get("status") == "done":
                break
            if job.get("status") == "error":
                raise ErrorCumplimientoPro(f"El job {job_id} terminó con error")
            if time.monotonic() > limite:
                raise ErrorCumplimientoPro(
                    f"El job {job_id} no terminó en {timeout_total} s"
                )
            time.sleep(espera)
            espera = min(espera * 1.5, 10.0)

    resultados = {r.get("lista_id"): r for r in job.get("resultados") or []}
    # Una lista pedida que no volvió en el job cuenta como no consultada.
    return [
        resultados.get(l)
        or {
            "lista_id": l,
            "estado": "no_consultada",
            "error": "Sin resultado en el job",
        }
        for l in listas
    ]


def _env_obligatoria(nombre: str) -> str:
    valor = os.environ.get(nombre, "").strip()
    if not valor:
        raise ErrorCumplimientoPro(f"Falta la variable de entorno {nombre}")
    return valor


def _error_de(r) -> str:
    try:
        return str(r.json().get("error", ""))[:200]
    except ValueError:
        return ""
