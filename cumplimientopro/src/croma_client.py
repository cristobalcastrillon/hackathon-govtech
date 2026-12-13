"""
Cliente REST para la API de Croma (https://api.croma.run).

Centraliza consultas oficiales de Colombia (Procuraduría, Registraduría, RUES,
Contraloría, Policía, BDME, PEP Función Pública, Rama Judicial y Supersociedades)
con soporte síncrono/asíncrono (`Prefer: wait=50` + polling 202) y caché persistente
en SQLite (WAL) que nunca almacena errores.

Configuración leída dinámicamente desde `os.environ`:
- CROMA_API_KEY: clave Bearer (si falta o está vacía, `croma_disponible()` es False).
- CROMA_BASE_URL: URL base (default: https://api.croma.run).
- CROMA_CACHE_TTL_HOURS: vigencia del caché SQLite en horas (default: 24).
- CROMA_CACHE_DB: ruta al archivo SQLite de caché.
- CROMA_POLL_TIMEOUT_SECONDS: tiempo máximo de espera para jobs 202 (default: 220).
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import requests

# ── Excepciones ────────────────────────────────────────────────────

class CromaError(RuntimeError):
    """Error base al interactuar con la API de Croma."""


class CromaAuthError(CromaError):
    """Credencial ausente, inválida o sin permisos (HTTP 401/403)."""


class CromaCreditsError(CromaError):
    """Créditos insuficientes en la cuenta de Croma (HTTP 402)."""


class CromaUpstreamError(CromaError):
    """Error upstream, timeout, red o estado terminal fallido de un job."""


# ── Constantes y validaciones ──────────────────────────────────────

DEFAULT_BASE_URL = "https://api.croma.run"
DEFAULT_CACHE_TTL_HOURS = 24.0
DEFAULT_POLL_TIMEOUT_SECONDS = 220.0
DEFAULT_CACHE_DB = (
    Path(__file__).resolve().parent.parent / "web" / "cumpi-data" / "croma_cache.db"
)

_PESOS_DIAN = (3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71)

_DOC_TYPES_PROCURADURIA = {"CC", "CE", "NIT", "PEP", "PPT"}
_DOC_TYPES_CONTRALORIA = {"CC", "CE", "TI", "PA", "PEP", "PPT"}
_DOC_TYPES_POLICIA = {"CC", "CE", "PA", "DPO"}
_DOC_TYPES_BDME = {"CC", "NIT", "TI", "CE", "PA", "RC", "PPT"}
_DOC_TYPES_RAMA_JUDICIAL = {"CC", "NIT", "CE", "TI", "PA", "RC", "PEP", "PPT"}

_RETRYABLE_STATUS = {429, 502, 503, 504}
_TERMINAL_FAILURE_STATES = {"failed", "canceled", "cancelled", "expired", "error"}
_PENDING_STATES = {"queued", "pending", "running", "in_progress", "processing"}


# ── Configuración dinámica desde os.environ ────────────────────────

def _get_api_key() -> str:
    return (os.environ.get("CROMA_API_KEY") or "").strip()


def croma_disponible() -> bool:
    """Devuelve True solo si CROMA_API_KEY está configurada y no vacía en os.environ."""
    return bool(_get_api_key())


def _get_base_url() -> str:
    raw = (os.environ.get("CROMA_BASE_URL") or DEFAULT_BASE_URL).strip()
    return (raw or DEFAULT_BASE_URL).rstrip("/")


def _get_cache_ttl_hours() -> float:
    raw = (os.environ.get("CROMA_CACHE_TTL_HOURS") or "").strip()
    if not raw:
        return DEFAULT_CACHE_TTL_HOURS
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_CACHE_TTL_HOURS


def _get_cache_db_path() -> Path:
    raw = (os.environ.get("CROMA_CACHE_DB") or "").strip()
    return Path(raw) if raw else DEFAULT_CACHE_DB


def _get_poll_timeout_seconds() -> float:
    raw = (os.environ.get("CROMA_POLL_TIMEOUT_SECONDS") or "").strip()
    if not raw:
        return DEFAULT_POLL_TIMEOUT_SECONDS
    try:
        val = float(raw)
        return val if val > 0 else DEFAULT_POLL_TIMEOUT_SECONDS
    except ValueError:
        return DEFAULT_POLL_TIMEOUT_SECONDS


# ── Helpers de normalización de documentos y NIT ───────────────────

def _calcular_dv(nit_digitos: str) -> str:
    suma = sum(int(d) * p for d, p in zip(reversed(nit_digitos), _PESOS_DIAN))
    r = suma % 11
    return str(r if r in (0, 1) else 11 - r)


def _limpiar_nit(nit: str) -> str:
    """Normaliza un NIT colombiano devolviendo solo los dígitos sin dígito de verificación."""
    texto = str(nit or "").strip().upper()
    texto = re.sub(r"^\s*N\.?\s*I\.?\s*T\.?\s*[:.#]?\s*", "", texto)
    m = re.match(r"^([\d.,\s]*\d)\s*[-–]\s*(\d)\s*$", texto)
    if m:
        digitos = re.sub(r"\D", "", m.group(1))
    else:
        m2 = re.match(r"^([\d.,]*\d)\s+(\d)\s*$", texto)
        if m2 and len(re.sub(r"\D", "", m2.group(1))) >= 6:
            digitos = re.sub(r"\D", "", m2.group(1))
        else:
            digitos = re.sub(r"\D", "", texto)
            if (
                len(digitos) == 10
                and digitos[0] in "89"
                and digitos[-1] == _calcular_dv(digitos[:-1])
            ):
                digitos = digitos[:-1]
    if not digitos or not (4 <= len(digitos) <= 15):
        raise ValueError(f"NIT inválido para consulta Croma: {nit!r}")
    return digitos


def _limpiar_documento(numero: str, doc_type: str = "CC") -> str:
    tipo = (doc_type or "CC").strip().upper()
    if tipo == "NIT":
        return _limpiar_nit(numero)
    raw = str(numero or "").strip()
    if tipo in {"CC", "TI", "RC"}:
        limpio = re.sub(r"\D", "", raw)
    else:
        limpio = re.sub(r"[\s.\-]", "", raw).upper()
    if not limpio:
        raise ValueError(f"Número de documento vacío o inválido para tipo {tipo}")
    return limpio


def _validar_tipo_doc(document_type: str, permitidos: set[str], fuente: str) -> str:
    tipo = (document_type or "CC").strip().upper()
    if tipo not in permitidos:
        raise ValueError(
            f"Tipo de documento '{tipo}' no soportado por {fuente}. "
            f"Permitidos: {', '.join(sorted(permitidos))}"
        )
    return tipo


# ── Caché persistente en SQLite (WAL) ──────────────────────────────

def _payload_canonico(payload: dict[str, Any]) -> str:
    logico = {k: v for k, v in payload.items() if k != "cache"}
    return json.dumps(logico, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _abrir_cache_conn(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS croma_cache (
            endpoint TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            PRIMARY KEY (endpoint, payload_json)
        )
        """
    )
    return conn


def _cache_get(endpoint: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    ttl_hours = _get_cache_ttl_hours()
    if ttl_hours <= 0:
        return None
    db_path = _get_cache_db_path()
    canonical = _payload_canonico(payload)
    now = time.time()
    try:
        with contextlib.closing(_abrir_cache_conn(db_path)) as conn:
            conn.execute("DELETE FROM croma_cache WHERE expires_at <= ?", (now,))
            row = conn.execute(
                "SELECT response_json FROM croma_cache "
                "WHERE endpoint = ? AND payload_json = ? AND expires_at > ?",
                (endpoint, canonical, now),
            ).fetchone()
            conn.commit()
            if not row:
                return None
            parsed = json.loads(row[0])
            return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _cache_set(endpoint: str, payload: dict[str, Any], data: dict[str, Any]) -> None:
    ttl_hours = _get_cache_ttl_hours()
    if ttl_hours <= 0 or not isinstance(data, dict):
        return
    db_path = _get_cache_db_path()
    canonical = _payload_canonico(payload)
    now = time.time()
    expires_at = now + ttl_hours * 3600.0
    try:
        with contextlib.closing(_abrir_cache_conn(db_path)) as conn:
            conn.execute(
                """
                INSERT INTO croma_cache (endpoint, payload_json, response_json, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(endpoint, payload_json) DO UPDATE SET
                    response_json = excluded.response_json,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (endpoint, canonical, json.dumps(data, ensure_ascii=False), now, expires_at),
            )
            conn.commit()
    except Exception:
        pass


def limpiar_cache(db_path: str | Path | None = None) -> None:
    """Elimina todas las entradas del caché SQLite de Croma (útil en tests)."""
    ruta = Path(db_path) if db_path is not None else _get_cache_db_path()
    if not ruta.exists():
        return
    with contextlib.closing(_abrir_cache_conn(ruta)) as conn:
        conn.execute("DELETE FROM croma_cache")
        conn.commit()


# ── Capa HTTP (sync 200, async 202 + polling, reintentos) ──────────

def _sanitizar_mensaje(msg: str, api_key: str) -> str:
    texto = str(msg or "").strip()
    if api_key and api_key in texto:
        texto = texto.replace(api_key, "[REDACTED]")
    return texto[:400]


def _extraer_error_http(resp: requests.Response, api_key: str) -> str:
    try:
        body = resp.json()
    except Exception:
        body = None
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("detail") or err.get("code") or str(err)
        else:
            msg = err or body.get("message") or body.get("detail")
        if msg:
            return _sanitizar_mensaje(str(msg), api_key)
    texto = getattr(resp, "text", "") or ""
    if texto.strip():
        return _sanitizar_mensaje(texto.strip(), api_key)
    return f"HTTP {resp.status_code}"


def _parse_retry_after(resp: requests.Response, default: float = 1.5) -> float:
    headers = getattr(resp, "headers", None) or {}
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None:
        return default
    try:
        val = float(str(raw).strip())
        return max(0.0, min(val, 15.0))
    except ValueError:
        return default


def _request_con_reintentos(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    api_key: str,
    json_body: dict[str, Any] | None = None,
    timeout: float = 65.0,
    max_retries: int = 2,
) -> requests.Response:
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            if method == "POST":
                resp = requests.post(url, headers=headers, json=json_body, timeout=timeout)
            else:
                resp = requests.get(url, headers=headers, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(0.5 * (2 ** attempt))
                continue
            raise CromaUpstreamError(
                _sanitizar_mensaje(f"Error de red conectando con Croma: {exc}", api_key)
            ) from exc
        except requests.RequestException as exc:
            raise CromaUpstreamError(
                _sanitizar_mensaje(f"Error HTTP consultando Croma: {exc}", api_key)
            ) from exc

        code = resp.status_code
        if code in (401, 403):
            raise CromaAuthError(
                f"Error de autenticación Croma (HTTP {code}): {_extraer_error_http(resp, api_key)}"
            )
        if code == 402:
            raise CromaCreditsError(
                f"Créditos insuficientes en Croma (HTTP 402): {_extraer_error_http(resp, api_key)}"
            )
        if code in _RETRYABLE_STATUS:
            if attempt < max_retries:
                delay = _parse_retry_after(resp, default=0.5 * (2 ** attempt))
                time.sleep(delay)
                continue
            raise CromaUpstreamError(
                f"Servicio Croma no disponible (HTTP {code}): {_extraer_error_http(resp, api_key)}"
            )
        return resp

    raise CromaUpstreamError(
        _sanitizar_mensaje(f"Error consultando Croma tras reintentos: {last_exc}", api_key)
    )


def _extraer_payload_data(body: Any, api_key: str) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise CromaUpstreamError("Croma devolvió una respuesta JSON no estructurada")
    if "data" in body:
        data = body["data"]
        if isinstance(data, dict):
            return data
        raise CromaUpstreamError("El campo 'data' de Croma no es un objeto JSON")
    return body


def _resolver_job_async(
    initial_resp: requests.Response,
    initial_body: Any,
    *,
    api_key: str,
    base_url: str,
) -> dict[str, Any]:
    body = initial_body if isinstance(initial_body, dict) else {}
    job_obj = body.get("job") if isinstance(body.get("job"), dict) else {}
    status_url = (
        job_obj.get("status_url")
        or body.get("status_url")
        or (getattr(initial_resp, "headers", None) or {}).get("Location")
        or (getattr(initial_resp, "headers", None) or {}).get("location")
    )
    if not status_url:
        raise CromaUpstreamError("Respuesta HTTP 202 de Croma sin 'job.status_url'")
    if str(status_url).startswith("/"):
        status_url = f"{base_url}{status_url}"

    poll_headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    deadline = time.monotonic() + _get_poll_timeout_seconds()
    curr_resp = initial_resp
    max_polls = 60

    for _ in range(max_polls):
        delay = _parse_retry_after(curr_resp, default=1.5)
        if delay > 0:
            time.sleep(delay)

        poll_resp = _request_con_reintentos(
            "GET",
            str(status_url),
            headers=poll_headers,
            api_key=api_key,
            timeout=30.0,
        )
        try:
            poll_body = poll_resp.json()
        except Exception as exc:
            raise CromaUpstreamError(
                f"Respuesta inválida al consultar job de Croma (HTTP {poll_resp.status_code})"
            ) from exc

        if not isinstance(poll_body, dict):
            raise CromaUpstreamError("Estado de job de Croma no es un objeto JSON")

        p_job = poll_body.get("job") if isinstance(poll_body.get("job"), dict) else {}
        status = str(p_job.get("status") or poll_body.get("status") or "").strip().lower()

        if status == "completed" or (
            poll_resp.status_code == 200
            and "data" in poll_body
            and status not in _PENDING_STATES
            and status not in _TERMINAL_FAILURE_STATES
        ):
            return _extraer_payload_data(poll_body, api_key)

        if status in _TERMINAL_FAILURE_STATES:
            err_detail = p_job.get("error") or poll_body.get("error") or poll_body.get("message") or status
            if isinstance(err_detail, dict):
                err_detail = err_detail.get("message") or err_detail.get("detail") or str(err_detail)
            raise CromaUpstreamError(
                _sanitizar_mensaje(
                    f"Job de Croma terminó en estado '{status}': {err_detail}", api_key
                )
            )

        if poll_resp.status_code in (200, 202) and (status in _PENDING_STATES or not status):
            if time.monotonic() >= deadline:
                break
            curr_resp = poll_resp
            continue

        raise CromaUpstreamError(
            f"Error consultando estado de job Croma (HTTP {poll_resp.status_code}): "
            f"{_extraer_error_http(poll_resp, api_key)}"
        )

    raise CromaUpstreamError("Tiempo de espera agotado esperando resultado de job en Croma")


def _post(
    endpoint: str,
    payload: dict[str, Any],
    *,
    use_cache: bool = True,
    is_async: bool = True,
    prefer_wait: int = 50,
) -> dict[str, Any]:
    api_key = _get_api_key()
    if not api_key:
        raise CromaAuthError("CROMA_API_KEY no está configurada en el entorno")

    if use_cache:
        cached = _cache_get(endpoint, payload)
        if cached is not None:
            return cached

    base_url = _get_base_url()
    url = f"{base_url}{endpoint}"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if is_async and prefer_wait is not None:
        headers["Prefer"] = f"wait={int(prefer_wait)}"

    timeout = float(prefer_wait + 15) if is_async else 30.0
    resp = _request_con_reintentos(
        "POST",
        url,
        headers=headers,
        api_key=api_key,
        json_body=payload,
        timeout=timeout,
    )

    if resp.status_code in (200, 201):
        try:
            body = resp.json()
        except Exception as exc:
            raise CromaUpstreamError(
                f"Croma devolvió JSON inválido (HTTP {resp.status_code})"
            ) from exc
        data = _extraer_payload_data(body, api_key)
    elif resp.status_code == 202:
        try:
            body = resp.json()
        except Exception:
            body = {}
        data = _resolver_job_async(resp, body, api_key=api_key, base_url=base_url)
    else:
        raise CromaUpstreamError(
            f"Croma respondió HTTP {resp.status_code}: {_extraer_error_http(resp, api_key)}"
        )

    _cache_set(endpoint, payload, data)
    return data


# ── Endpoints públicos de Croma (docs.usecroma.com) ────────────────

def consultar_procuraduria(
    document_number: str,
    document_type: str = "CC",
    *,
    cache: bool = True,
) -> dict[str, Any]:
    """POST /co/procuraduria/disciplinary-records/v1 (CC, CE, NIT, PEP, PPT)."""
    doc_type = _validar_tipo_doc(document_type, _DOC_TYPES_PROCURADURIA, "Procuraduría")
    doc_num = _limpiar_documento(document_number, doc_type)
    payload = {
        "document_type": doc_type,
        "document_number": doc_num,
        "cache": bool(cache),
    }
    return _post(
        "/co/procuraduria/disciplinary-records/v1",
        payload,
        use_cache=bool(cache),
        is_async=True,
    )


def consultar_registraduria(
    document_number: str,
    *,
    cache: bool = True,
) -> dict[str, Any]:
    """POST /co/registraduria/vital-status/v1 (CC: 5-12 dígitos sin cero inicial)."""
    doc_num = re.sub(r"\D", "", str(document_number or "")).lstrip("0")
    if not (5 <= len(doc_num) <= 12):
        raise ValueError(
            "Número de cédula inválido para Registraduría (debe tener entre 5 y 12 dígitos sin cero inicial)"
        )
    payload = {
        "document_number": doc_num,
        "cache": bool(cache),
    }
    return _post(
        "/co/registraduria/vital-status/v1",
        payload,
        use_cache=bool(cache),
        is_async=True,
    )


def consultar_rues_por_nit(
    nit: str,
    *,
    cache: bool = True,
) -> dict[str, Any]:
    """POST /co/rues/entity-by-nit/v1 (NIT sin DV)."""
    nit_sin_dv = _limpiar_nit(nit)
    payload = {
        "document_number": nit_sin_dv,
        "cache": bool(cache),
    }
    return _post(
        "/co/rues/entity-by-nit/v1",
        payload,
        use_cache=bool(cache),
        is_async=True,
    )


def buscar_rues_por_nombre(
    name: str,
    *,
    page: int = 1,
    cache: bool = True,
) -> dict[str, Any]:
    """POST /co/rues/entities-by-name/v1."""
    nombre = str(name or "").strip()
    if not nombre:
        raise ValueError("El nombre a buscar en RUES no puede estar vacío")
    payload = {
        "name": nombre,
        "page": max(1, int(page)),
        "cache": bool(cache),
    }
    return _post(
        "/co/rues/entities-by-name/v1",
        payload,
        use_cache=bool(cache),
        is_async=True,
    )


def consultar_contraloria(
    document_number: str,
    document_type: str = "CC",
    *,
    cache: bool = True,
) -> dict[str, Any]:
    """POST /co/contraloria/fiscal-records/v1 (CC, CE, TI, PA, PEP, PPT)."""
    doc_type = _validar_tipo_doc(document_type, _DOC_TYPES_CONTRALORIA, "Contraloría")
    doc_num = _limpiar_documento(document_number, doc_type)
    payload = {
        "document_type": doc_type,
        "document_number": doc_num,
        "cache": bool(cache),
    }
    return _post(
        "/co/contraloria/fiscal-records/v1",
        payload,
        use_cache=bool(cache),
        is_async=True,
    )


def consultar_policia(
    document_number: str,
    document_type: str = "CC",
    *,
    cache: bool = True,
) -> dict[str, Any]:
    """POST /co/policia/criminal-records/v1 (CC, CE, PA, DPO)."""
    doc_type = _validar_tipo_doc(document_type, _DOC_TYPES_POLICIA, "Policía Nacional")
    doc_num = _limpiar_documento(document_number, doc_type)
    payload = {
        "document_type": doc_type,
        "document_number": doc_num,
        "cache": bool(cache),
    }
    return _post(
        "/co/policia/criminal-records/v1",
        payload,
        use_cache=bool(cache),
        is_async=True,
    )


def consultar_bdme(
    document_number: str,
    document_type: str = "CC",
    *,
    cache: bool = True,
) -> dict[str, Any]:
    """POST /co/contaduria/state-delinquent-debtors/v1 (CC, NIT, TI, CE, PA, RC, PPT)."""
    doc_type = _validar_tipo_doc(document_type, _DOC_TYPES_BDME, "BDME")
    doc_num = _limpiar_documento(document_number, doc_type)
    payload = {
        "document_type": doc_type,
        "document_number": doc_num,
        "cache": bool(cache),
    }
    return _post(
        "/co/contaduria/state-delinquent-debtors/v1",
        payload,
        use_cache=bool(cache),
        is_async=True,
    )


def consultar_pep(
    document_number: str,
    *,
    cache: bool = True,
) -> dict[str, Any]:
    """POST /co/funcion-publica-pep/person/v1 (Dataset 1 crédito)."""
    doc_num = re.sub(r"[\s.,\-]", "", str(document_number or "")).strip()
    if not doc_num:
        raise ValueError("El número de documento para consulta PEP no puede estar vacío")
    payload = {"document_number": doc_num}
    return _post(
        "/co/funcion-publica-pep/person/v1",
        payload,
        use_cache=bool(cache),
        is_async=False,
    )


def consultar_rama_judicial_por_documento(
    document_number: str,
    document_type: str = "CC",
    *,
    cache: bool = True,
) -> dict[str, Any]:
    """POST /co/rama-judicial/cases-by-document/v1 (CC, NIT, CE, TI, PA, RC, PEP, PPT)."""
    doc_type = _validar_tipo_doc(document_type, _DOC_TYPES_RAMA_JUDICIAL, "Rama Judicial")
    doc_num = _limpiar_documento(document_number, doc_type)
    payload = {
        "document_type": doc_type,
        "document_number": doc_num,
        "cache": bool(cache),
    }
    return _post(
        "/co/rama-judicial/cases-by-document/v1",
        payload,
        use_cache=bool(cache),
        is_async=True,
    )


def consultar_supersociedades_accionistas(
    nit: str,
    *,
    cache: bool = True,
) -> dict[str, Any]:
    """POST /co/supersociedades/shareholders/v1 (NIT sin DV)."""
    nit_sin_dv = _limpiar_nit(nit)
    payload = {"document_number": nit_sin_dv}
    return _post(
        "/co/supersociedades/shareholders/v1",
        payload,
        use_cache=bool(cache),
        is_async=False,
    )


# ── Normalización compartida de RUES (contrato con croma-autofill) ─

def _first_present(sources: list[dict[str, Any]], *keys: str) -> Any:
    for src in sources:
        if not isinstance(src, dict):
            continue
        for k in keys:
            val = src.get(k)
            if val is not None and val != "":
                return val
    return None


def _as_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, dict):
        return str(val.get("name") or val.get("label") or val.get("code") or "").strip()
    return str(val).strip()


def _as_int_or_none(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    m = re.search(r"\b((?:19|20)\d{2})\b", str(val))
    if m:
        return int(m.group(1))
    try:
        return int(str(val).strip())
    except ValueError:
        return None


def _as_number_or_none(val: Any) -> float | int | None:
    if val is None or isinstance(val, bool) or val == "":
        return None
    if isinstance(val, (int, float)):
        return val
    try:
        s = str(val).strip().replace(",", "")
        f = float(s)
        return int(f) if f.is_integer() else f
    except ValueError:
        return None


def _normalizar_ciius(sources: list[dict[str, Any]]) -> tuple[str, str, list[str]]:
    ciius: list[str] = []

    def _add(item: Any) -> None:
        if not item:
            return
        if isinstance(item, dict):
            code = _as_str(item.get("code") or item.get("ciiu") or item.get("codigo"))
        else:
            code = _as_str(item)
        if code and code not in ciius:
            ciius.append(code)

    prim = _first_present(
        sources,
        "primary_ciiu",
        "ciiu_primary",
        "ciiu_principal",
        "primary_activity",
        "main_activity",
    )
    sec = _first_present(
        sources,
        "secondary_ciiu",
        "ciiu_secondary",
        "ciiu_secundario",
        "secondary_activity",
    )
    _add(prim)
    _add(sec)

    for key in ("ciius", "ciiu_codes", "economic_activities", "activities", "ciiu"):
        for src in sources:
            val = src.get(key) if isinstance(src, dict) else None
            if isinstance(val, list):
                for item in val:
                    _add(item)
            elif isinstance(val, dict):
                _add(val.get("primary") or val.get("principal"))
                _add(val.get("secondary") or val.get("secundario"))
                for extra_k in ("other", "additional", "codes", "list"):
                    extra = val.get(extra_k)
                    if isinstance(extra, list):
                        for item in extra:
                            _add(item)
                if not any(k in val for k in ("primary", "principal", "secondary", "secundario")):
                    _add(val)
            elif isinstance(val, str):
                _add(val)

    ciiu_principal = ciius[0] if len(ciius) >= 1 else ""
    ciiu_secundario = ciius[1] if len(ciius) >= 2 else ""
    return ciiu_principal, ciiu_secundario, ciius


def _normalizar_financieros(sources: list[dict[str, Any]]) -> dict[str, Any] | None:
    raw = _first_present(
        sources,
        "financials",
        "financial_statements",
        "financial_info",
        "financieros",
    )
    if not raw:
        return None

    chosen: dict[str, Any] | None = None
    if isinstance(raw, dict):
        chosen = raw
    elif isinstance(raw, list):
        dicts = [x for x in raw if isinstance(x, dict)]
        if dicts:
            chosen = max(
                dicts,
                key=lambda x: _as_int_or_none(x.get("year") or x.get("fiscal_year") or x.get("ano")) or 0,
            )
    if not chosen:
        return None

    fin = {
        "ano": _as_int_or_none(chosen.get("year") or chosen.get("fiscal_year") or chosen.get("ano")),
        "activos": _as_number_or_none(
            chosen.get("total_assets") if chosen.get("total_assets") is not None else (
                chosen.get("assets") if chosen.get("assets") is not None else chosen.get("activos")
            )
        ),
        "pasivos": _as_number_or_none(
            chosen.get("total_liabilities") if chosen.get("total_liabilities") is not None else (
                chosen.get("liabilities") if chosen.get("liabilities") is not None else chosen.get("pasivos")
            )
        ),
        "patrimonio": _as_number_or_none(
            chosen.get("equity") if chosen.get("equity") is not None else (
                chosen.get("net_worth") if chosen.get("net_worth") is not None else chosen.get("patrimonio")
            )
        ),
        "ingresos": _as_number_or_none(
            chosen.get("operating_income") if chosen.get("operating_income") is not None else (
                chosen.get("revenue") if chosen.get("revenue") is not None else (
                    chosen.get("income") if chosen.get("income") is not None else chosen.get("ingresos")
                )
            )
        ),
        "utilidad": _as_number_or_none(
            chosen.get("net_income") if chosen.get("net_income") is not None else (
                chosen.get("net_profit") if chosen.get("net_profit") is not None else (
                    chosen.get("profit") if chosen.get("profit") is not None else (
                        chosen.get("period_result") if chosen.get("period_result") is not None else chosen.get("utilidad")
                    )
                )
            )
        ),
    }
    if all(v is None for v in fin.values()):
        return None
    return fin


def _normalizar_avisos_rup(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    raw = _first_present(sources, "rup_notices", "rup_publications", "avisos_rup", "rup")
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        nested = raw.get("notices") or raw.get("publications")
        if isinstance(nested, list):
            return [dict(item) for item in nested if isinstance(item, dict)]
        return [dict(raw)] if raw else []
    return []


def _normalizar_representantes(sources: list[dict[str, Any]]) -> list[dict[str, str]]:
    raw = _first_present(sources, "related_parties", "legal_representatives", "representantes_legales")
    if not isinstance(raw, list):
        return []
    salida: list[dict[str, str]] = []
    vistos: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        tipo_doc = _as_str(item.get("document_type") or item.get("tipo_documento")).upper()
        num_doc = _as_str(item.get("document_number") or item.get("numero_documento") or item.get("cedula"))
        nombre = _as_str(item.get("name") or item.get("full_name") or item.get("nombre"))
        cargo = _as_str(item.get("role") or item.get("position") or item.get("cargo"))
        if not nombre and not num_doc:
            continue
        clave = (num_doc, nombre.upper())
        if clave in vistos:
            continue
        vistos.add(clave)
        salida.append(
            {
                "tipo_documento": tipo_doc,
                "numero_documento": num_doc,
                "nombre": nombre,
                "cargo": cargo,
            }
        )
    return salida


def normalizar_rues_empresa(data: dict[str, Any] | None) -> dict[str, Any]:
    """Normaliza la respuesta de RUES (`entity-by-nit/v1`) al contrato compartido."""
    base = data if isinstance(data, dict) else {}
    if isinstance(base.get("data"), dict) and "entity" not in base and "found" not in base:
        base = base["data"]

    entity = base.get("entity") if isinstance(base.get("entity"), dict) else {}
    detail = entity.get("detail") if isinstance(entity.get("detail"), dict) else (
        base.get("detail") if isinstance(base.get("detail"), dict) else {}
    )
    sources = [detail, entity, base]

    nit = _as_str(_first_present(sources, "nit", "document_number", "tax_id"))
    dv = _as_str(_first_present(sources, "verification_digit", "check_digit", "dv"))
    razon_social = _as_str(_first_present(sources, "name", "legal_name", "business_name", "razon_social"))
    sigla = _as_str(_first_present(sources, "acronym", "sigla", "short_name"))
    camara = _as_str(
        _first_present(sources, "chamber_name", "chamber", "chamber_of_commerce", "camara_comercio", "chamber_code")
    )
    matricula = _as_str(
        _first_present(sources, "registration_number", "registration_id", "matricula", "commercial_registration")
    )
    estado_matricula = _as_str(
        _first_present(sources, "registration_status", "status", "estado_matricula")
    )
    fecha_matricula = _as_str(
        _first_present(sources, "registration_date", "fecha_matricula", "incorporation_date")
    )

    ultimo_ano = _as_int_or_none(
        _first_present(
            sources,
            "last_renewal_year",
            "ultimo_ano_renovado",
            "last_renewal_date",
        )
    )
    if ultimo_ano is None:
        renewals = _first_present(sources, "renewals")
        if isinstance(renewals, list):
            anos = [
                y
                for y in (
                    _as_int_or_none(r.get("year") or r.get("date") if isinstance(r, dict) else r)
                    for r in renewals
                )
                if y is not None
            ]
            if anos:
                ultimo_ano = max(anos)

    organizacion = _as_str(
        _first_present(sources, "legal_organization", "organization_type", "organizacion_juridica", "entity_type")
    )
    ciiu_principal, ciiu_secundario, ciius = _normalizar_ciius(sources)

    ext_dom: bool | None = None
    for src in sources:
        if isinstance(src, dict) and "domain_forfeiture" in src:
            val = src.get("domain_forfeiture")
            ext_dom = bool(val) if val is not None else None
            break
        if isinstance(src, dict) and "extincion_dominio" in src:
            val = src.get("extincion_dominio")
            ext_dom = bool(val) if val is not None else None
            break

    financieros = _normalizar_financieros(sources)
    avisos_rup = _normalizar_avisos_rup(sources)
    representantes = _normalizar_representantes(sources)

    found_raw = base.get("found")
    if isinstance(found_raw, bool):
        encontrado = found_raw
    else:
        encontrado = bool(razon_social or matricula or entity)

    return {
        "encontrado": encontrado,
        "nit": nit,
        "dv": dv,
        "razon_social": razon_social,
        "sigla": sigla,
        "camara_comercio": camara,
        "matricula": matricula,
        "estado_matricula": estado_matricula,
        "fecha_matricula": fecha_matricula,
        "ultimo_ano_renovado": ultimo_ano,
        "organizacion_juridica": organizacion,
        "ciiu_principal": ciiu_principal,
        "ciiu_secundario": ciiu_secundario,
        "ciius": ciius,
        "extincion_dominio": ext_dom,
        "financieros": financieros,
        "avisos_rup": avisos_rup,
        "representantes_legales": representantes,
    }
