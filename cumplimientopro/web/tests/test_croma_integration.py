"""Tests unitarios y de integración (con mocks, 0 llamadas a red) para Croma API."""
from __future__ import annotations

import contextlib
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest

import buscadores as b
import croma_client as cc


class _FakeResp:
    def __init__(self, status_code: int, payload: Any = None, headers: dict | None = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


@pytest.fixture()
def croma_env(monkeypatch, tmp_path):
    """Activa un entorno Croma aislado con clave ficticia y caché SQLite temporal."""
    db_path = tmp_path / "cache_croma_pruebas.db"
    monkeypatch.setenv("CROMA_API_KEY", "croma_fake_unit_test_token")
    monkeypatch.setenv("CROMA_BASE_URL", "https://api.croma.test")
    monkeypatch.setenv("CROMA_CACHE_TTL_HOURS", "24")
    monkeypatch.setenv("CROMA_CACHE_DB", str(db_path))
    monkeypatch.setenv("CROMA_ENABLE_SUPERSOCIEDADES", "1")
    monkeypatch.setattr(cc.time, "sleep", lambda _s: None)
    return db_path


# ── 1. Disponibilidad y configuración dinámica ─────────────────────

def test_croma_disponible_dinamico(monkeypatch):
    monkeypatch.delenv("CROMA_API_KEY", raising=False)
    assert cc.croma_disponible() is False
    monkeypatch.setenv("CROMA_API_KEY", "   ")
    assert cc.croma_disponible() is False
    monkeypatch.setenv("CROMA_API_KEY", "token-de-prueba")
    assert cc.croma_disponible() is True


# ── 2. Cliente REST: sync 200, async 202 + polling, caché y errores ─

def test_sync_200_headers_y_nit_sin_dv(croma_env, monkeypatch):
    llamadas = []

    def fake_post(url, headers=None, json=None, timeout=None):
        llamadas.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return _FakeResp(200, {"data": {"found": True, "has_records": False, "entries": []}})

    monkeypatch.setattr(cc.requests, "post", fake_post)
    data = cc.consultar_procuraduria("901.928.149-0", "NIT")
    assert data["has_records"] is False
    assert len(llamadas) == 1
    req = llamadas[0]
    assert req["url"] == "https://api.croma.test/co/procuraduria/disciplinary-records/v1"
    assert req["headers"]["Authorization"] == "Bearer croma_fake_unit_test_token"
    assert req["headers"]["Content-Type"] == "application/json"
    assert req["headers"]["Prefer"] == "wait=50"
    assert req["json"] == {"document_type": "NIT", "document_number": "901928149", "cache": True}


def test_async_202_polling_respetando_retry_after(croma_env, monkeypatch):
    sleeps = []
    polls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResp(
            202,
            {"job": {"id": "job-123", "status": "queued", "status_url": "/jobs/job-123"}},
            headers={"Retry-After": "2"},
        )

    def fake_get(url, headers=None, timeout=None):
        polls.append((url, headers))
        if len(polls) == 1:
            return _FakeResp(
                202,
                {"job": {"id": "job-123", "status": "running"}},
                headers={"Retry-After": "1"},
            )
        return _FakeResp(
            200,
            {
                "job": {"id": "job-123", "status": "completed"},
                "data": {"status": "ALIVE", "document_number": "10203040"},
            },
        )

    monkeypatch.setattr(cc.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(cc.requests, "post", fake_post)
    monkeypatch.setattr(cc.requests, "get", fake_get)

    res = cc.consultar_registraduria("0010203040")
    assert res == {"status": "ALIVE", "document_number": "10203040"}
    assert len(polls) == 2
    assert polls[0][0] == "https://api.croma.test/jobs/job-123"
    assert sleeps == [2.0, 1.0]


@pytest.mark.parametrize("estado_terminal", ["failed", "canceled", "expired"])
def test_async_202_estados_fallidos_lanzan_upstream_error(croma_env, monkeypatch, estado_terminal):
    monkeypatch.setattr(
        cc.requests,
        "post",
        lambda *a, **k: _FakeResp(202, {"job": {"status": "queued", "status_url": "https://api.croma.test/jobs/j9"}}),
    )
    monkeypatch.setattr(
        cc.requests,
        "get",
        lambda *a, **k: _FakeResp(200, {"job": {"status": estado_terminal, "error": "portal caido"}}),
    )
    with pytest.raises(cc.CromaUpstreamError, match=estado_terminal):
        cc.consultar_policia("10203040", "CC")


def test_cache_sqlite_hit_y_expiracion_y_limpieza(croma_env, monkeypatch):
    contador = {"post": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        contador["post"] += 1
        return _FakeResp(200, {"data": {"found": True, "is_fiscally_liable": False, "records": []}})

    monkeypatch.setattr(cc.requests, "post", fake_post)

    r1 = cc.consultar_contraloria("52123456", "CC")
    r2 = cc.consultar_contraloria("52123456", "CC")
    assert r1 == r2
    assert contador["post"] == 1  # segunda llamada 0 requests HTTP

    # cache=False fuerza consulta fresca
    cc.consultar_contraloria("52123456", "CC", cache=False)
    assert contador["post"] == 2

    # Forzar expiración en SQLite -> al leer limpia la entrada vencida y reconsulta
    with contextlib.closing(sqlite3.connect(str(croma_env))) as conn:
        conn.execute("UPDATE croma_cache SET expires_at = ?", (time.time() - 10,))
        conn.commit()
    cc.consultar_contraloria("52123456", "CC")
    assert contador["post"] == 3

    # limpiar_cache() borra todo
    cc.limpiar_cache()
    cc.consultar_contraloria("52123456", "CC")
    assert contador["post"] == 4


def test_errores_401_402_502_no_se_cachean_y_reintento_502(croma_env, monkeypatch):
    intentos = {"n": 0}

    # 401 -> CromaAuthError (sin reintento ni caché)
    monkeypatch.setattr(
        cc.requests,
        "post",
        lambda *a, **k: _FakeResp(401, {"error": {"message": "Invalid token croma_fake_unit_test_token"}}),
    )
    with pytest.raises(cc.CromaAuthError) as exc401:
        cc.consultar_pep("10203040")
    assert "croma_fake_unit_test_token" not in str(exc401.value)

    # 402 -> CromaCreditsError
    monkeypatch.setattr(cc.requests, "post", lambda *a, **k: _FakeResp(402, {"message": "Insufficient credits"}))
    with pytest.raises(cc.CromaCreditsError):
        cc.consultar_pep("10203040")

    # 502 -> reintenta y luego CromaUpstreamError; jamás cachea
    def fake_502(*a, **k):
        intentos["n"] += 1
        return _FakeResp(502, {"message": "Bad Gateway"})

    monkeypatch.setattr(cc.requests, "post", fake_502)
    with pytest.raises(cc.CromaUpstreamError):
        cc.consultar_pep("10203040")
    assert intentos["n"] == 3  # 1 intento inicial + 2 reintentos

    # Verificar que 0 filas quedaron en caché tras los errores
    if Path(croma_env).exists():
        with contextlib.closing(sqlite3.connect(str(croma_env))) as conn:
            filas = conn.execute("SELECT COUNT(*) FROM croma_cache").fetchone()[0]
        assert filas == 0


def test_reintento_429_exitoso_en_segundo_intento(croma_env, monkeypatch):
    llamadas = []

    def fake_post(*a, **k):
        llamadas.append(1)
        if len(llamadas) == 1:
            return _FakeResp(429, {"message": "Rate limited"}, headers={"Retry-After": "1"})
        return _FakeResp(200, {"data": {"found": False, "exposed_now": False}})

    monkeypatch.setattr(cc.requests, "post", fake_post)
    res = cc.consultar_pep("79123456")
    assert res["exposed_now"] is False
    assert len(llamadas) == 2


# ── 3. normalizar_rues_empresa (contrato compartido) ───────────────

def test_normalizar_rues_empresa_completo():
    raw = {
        "found": True,
        "document_number": "900843898",
        "entity": {
            "name": "CONSTRUCTORA ANDINA S.A.S.",
            "acronym": "CONSTRUANDINA",
            "verification_digit": "4",
            "chamber": {"name": "BOGOTA", "code": "04"},
            "registration_number": "02567890",
            "registration_status": "ACTIVA",
            "registration_date": "2015-04-12",
            "last_renewal_date": "2026-03-28",
            "legal_organization": "SOCIEDAD POR ACCIONES SIMPLIFICADA",
            "detail": {
                "domain_forfeiture": False,
                "economic_activities": [
                    {"code": "4111", "description": "Construcción de edificios"},
                    {"code": "4290", "description": "Obras de ingeniería civil"},
                    {"code": "7112", "description": "Actividades de ingeniería"},
                ],
                "financials": [
                    {
                        "year": 2024,
                        "total_assets": 1000000000,
                        "total_liabilities": 400000000,
                        "equity": 600000000,
                        "operating_income": 850000000,
                        "net_income": 90000000,
                    },
                    {
                        "year": 2025,
                        "total_assets": 2500000000,
                        "total_liabilities": 900000000,
                        "equity": 1600000000,
                        "operating_income": 1800000000,
                        "net_income": 210000000,
                    },
                ],
                "rup_notices": [{"numero_proponente": "12345", "estado": "VIGENTE"}],
                "related_parties": [
                    {
                        "document_type": "CC",
                        "document_number": "80123456",
                        "name": "CARLOS PEREZ GOMEZ",
                        "role": "Representante Legal - Principal",
                    },
                    {
                        "document_type": "CE",
                        "document_number": "554433",
                        "name": "MARIA LOPEZ DIAZ",
                        "role": "Representante Legal - Suplente",
                    },
                ],
            },
        },
    }
    norm = cc.normalizar_rues_empresa(raw)
    claves_esperadas = {
        "encontrado", "nit", "dv", "razon_social", "sigla", "camara_comercio",
        "matricula", "estado_matricula", "fecha_matricula", "ultimo_ano_renovado",
        "organizacion_juridica", "ciiu_principal", "ciiu_secundario", "ciius",
        "extincion_dominio", "financieros", "avisos_rup", "representantes_legales",
    }
    assert set(norm.keys()) == claves_esperadas
    assert norm["encontrado"] is True
    assert norm["nit"] == "900843898"
    assert norm["dv"] == "4"
    assert norm["razon_social"] == "CONSTRUCTORA ANDINA S.A.S."
    assert norm["sigla"] == "CONSTRUANDINA"
    assert norm["camara_comercio"] == "BOGOTA"
    assert norm["matricula"] == "02567890"
    assert norm["estado_matricula"] == "ACTIVA"
    assert norm["fecha_matricula"] == "2015-04-12"
    assert norm["ultimo_ano_renovado"] == 2026
    assert norm["ciiu_principal"] == "4111"
    assert norm["ciiu_secundario"] == "4290"
    assert norm["ciius"] == ["4111", "4290", "7112"]
    assert norm["extincion_dominio"] is False
    assert norm["financieros"] == {
        "ano": 2025,
        "activos": 2500000000,
        "pasivos": 900000000,
        "patrimonio": 1600000000,
        "ingresos": 1800000000,
        "utilidad": 210000000,
    }
    assert len(norm["avisos_rup"]) == 1
    assert norm["representantes_legales"] == [
        {
            "tipo_documento": "CC",
            "numero_documento": "80123456",
            "nombre": "CARLOS PEREZ GOMEZ",
            "cargo": "Representante Legal - Principal",
        },
        {
            "tipo_documento": "CE",
            "numero_documento": "554433",
            "nombre": "MARIA LOPEZ DIAZ",
            "cargo": "Representante Legal - Suplente",
        },
    ]


def test_normalizar_rues_empresa_no_encontrada():
    norm = cc.normalizar_rues_empresa({"found": False, "document_number": "999999999"})
    assert norm["encontrado"] is False
    assert norm["extincion_dominio"] is None
    assert norm["financieros"] is None
    assert norm["representantes_legales"] == []
    assert norm["ciius"] == []


# ── 4. Mapeo completo en buscadores.py con Croma activo ────────────

def test_buscadores_procuraduria_cc_y_nit(croma_env, monkeypatch):
    monkeypatch.setattr(
        cc,
        "consultar_procuraduria",
        lambda doc, tipo="CC", **k: {
            "found": True,
            "document_type": tipo,
            "document_number": doc,
            "full_name": "ANA GOMEZ",
            "has_records": False,
            "entries": [],
        },
    )
    r_cc = b.buscar_procuraduria(1, "52123456", "Ana Gomez")
    assert r_cc["estado"] == "limpio"
    assert r_cc["encontrados"] == 0
    assert r_cc["veredicto"] == "LIMPIO"
    assert r_cc["fuente_api"] == "croma"
    assert "no registra" in r_cc["resumen"].lower()

    # NIT con sanción disciplinaria/inhabilidad contractual
    monkeypatch.setattr(
        cc,
        "consultar_procuraduria",
        lambda doc, tipo="CC", **k: {
            "found": True,
            "document_type": tipo,
            "document_number": doc,
            "full_name": "CONSTRUCTORA X SAS",
            "has_records": True,
            "entries": [{"type": "Inhabilidad contractual", "description": "Sanción Ley 80 vigente"}],
        },
    )
    r_nit = b.buscar_procuraduria(2, "900111222", "Constructora X SAS")
    assert r_nit["estado"] == "coincidencia"
    assert r_nit["encontrados"] == 1
    assert r_nit["veredicto"] == "HALLAZGO"
    assert r_nit["fuente_api"] == "croma"


def test_buscadores_registraduria_alive_y_deceased(croma_env, monkeypatch):
    monkeypatch.setattr(
        cc,
        "consultar_registraduria",
        lambda doc, **k: {"found": True, "document_number": doc, "status": "ALIVE", "full_name": "JUAN PEREZ"},
    )
    r_vivo = b.buscar_registraduria("10203040")
    assert r_vivo["estado"] == "limpio"
    assert r_vivo["encontrados"] == 0
    assert r_vivo["veredicto"] == "LIMPIO"
    assert r_vivo["fuente_api"] == "croma"

    monkeypatch.setattr(
        cc,
        "consultar_registraduria",
        lambda doc, **k: {"found": True, "document_number": doc, "status": "DECEASED"},
    )
    r_fall = b.buscar_registraduria("10203040")
    assert r_fall["estado"] == "coincidencia"
    assert r_fall["encontrados"] == 1
    assert r_fall["veredicto"] == "HALLAZGO"
    assert r_fall["fuente_api"] == "croma"
    assert "fallecimiento" in r_fall["resumen"].lower()


def test_buscadores_contraloria_policia_bdme(croma_env, monkeypatch):
    # Contraloría hallazgo
    monkeypatch.setattr(
        cc,
        "consultar_contraloria",
        lambda doc, tipo="CC", **k: {
            "found": True,
            "is_fiscally_liable": True,
            "records": [{"entity": "Gobernación", "summary": "Fallo con responsabilidad fiscal"}],
        },
    )
    rc = b.buscar_contraloria("CC", "80111222")
    assert rc["estado"] == "coincidencia"
    assert rc["veredicto"] == "HALLAZGO"
    assert rc["fuente_api"] == "croma"

    # Policía limpio
    monkeypatch.setattr(
        cc,
        "consultar_policia",
        lambda doc, tipo="CC", **k: {
            "has_criminal_record": False,
            "status": "NO TIENE ASUNTOS PENDIENTES CON LAS AUTORIDADES JUDICIALES",
            "records": [],
        },
    )
    rp = b.buscar_policia("CC", "80111222")
    assert rp["estado"] == "limpio"
    assert rp["veredicto"] == "LIMPIO"
    assert rp["fuente_api"] == "croma"

    # BDME moroso por NIT
    monkeypatch.setattr(
        cc,
        "consultar_bdme",
        lambda doc, tipo="CC", **k: {
            "found": True,
            "is_debtor": True,
            "bulletin_period": "2026-05-31",
            "debtor_records": [{"creditor_entity": "DIAN", "status": "MOROSO"}],
        },
    )
    rb = b.buscar_bdme("NIT", "900555666")
    assert rb["estado"] == "coincidencia"
    assert rb["encontrados"] == 1
    assert rb["veredicto"] == "HALLAZGO"
    assert rb["fuente_api"] == "croma"


def test_buscadores_rama_judicial_por_documento_no_es_homonimo(croma_env, monkeypatch):
    monkeypatch.setattr(
        cc,
        "consultar_rama_judicial_por_documento",
        lambda doc, tipo="CC", **k: {
            "cases": [
                {
                    "registration_number": "11001310300120250012300",
                    "court": "Juzgado 01 Civil del Circuito",
                    "department": "BOGOTA",
                    "start_date": "2025-02-01",
                    "last_action_date": "2026-01-15",
                    "parties_text": "DEMANDANTE vs EMPRESA SAS",
                }
            ],
            "pagination": {"total": 1},
        },
    )
    r = b.buscar_rama_judicial("EMPRESA SAS", "NIT", "900555666")
    final = b._finalizar_resultado("rama_judicial", r)
    assert final["estado"] == "coincidencia"  # por documento exacto, NO coincidencia_nombre
    assert final["encontrados"] == 1
    assert final["veredicto"] == "HALLAZGO"
    assert final["fuente_api"] == "croma"


def test_buscadores_pep_funcion_publica_activo_y_familiar(croma_env, monkeypatch):
    monkeypatch.setattr(
        cc,
        "consultar_pep",
        lambda doc, **k: {
            "found": True,
            "name": "PEDRO ALCALDE",
            "exposed_now": True,
            "exposed_until": "2028-12-31",
            "related_to_exposed_now": False,
            "positions": [{"position": "Secretario de Infraestructura", "entity": "Alcaldía"}],
        },
    )
    r_pep = b.buscar_pep_funcion_publica("79111222")
    assert r_pep["estado"] == "coincidencia"
    assert r_pep["veredicto"] == "HALLAZGO"
    assert r_pep["exposed_now"] is True
    assert r_pep["fuente_api"] == "croma"

    # Cónyuge / familiar PEP
    monkeypatch.setattr(
        cc,
        "consultar_pep",
        lambda doc, **k: {
            "found": True,
            "name": "LAURA CONYUGE",
            "exposed_now": False,
            "related_to_exposed_now": True,
            "related_to": [{"name": "PEDRO ALCALDE", "relationship": "Cónyuge"}],
        },
    )
    r_fam = b.buscar_pep_funcion_publica("52999888")
    assert r_fam["estado"] == "coincidencia"
    assert r_fam["related_to_exposed_now"] is True
    assert "familiar" in r_fam["resumen"].lower() or "cónyuge" in r_fam["resumen"].lower()


def test_buscadores_rues_extincion_dominio_y_activa(croma_env, monkeypatch):
    monkeypatch.setattr(
        cc,
        "consultar_rues_por_nit",
        lambda nit, **k: {
            "found": True,
            "document_number": "900888777",
            "entity": {
                "name": "EMPRESA RIESGO SAS",
                "registration_status": "ACTIVA",
                "last_renewal_date": "2026-03-15",
                "detail": {
                    "domain_forfeiture": True,
                    "financials": [{"year": 2025, "total_assets": 500000000}],
                    "related_parties": [{"document_type": "CC", "document_number": "1234567", "name": "JUAN X", "role": "Gerente"}],
                },
            },
        },
    )
    r_crit = b.buscar_rues_croma("900888777")
    assert r_crit["estado"] == "coincidencia"
    assert r_crit["alerta_critica"] is True
    assert r_crit["veredicto"] == "HALLAZGO"
    assert "EXTINCIÓN DE DOMINIO" in r_crit["resumen"]
    assert r_crit["fuente_api"] == "croma"

    # Activa sin extinción de dominio -> limpio con financieros y representantes expuestos
    monkeypatch.setattr(
        cc,
        "consultar_rues_por_nit",
        lambda nit, **k: {
            "found": True,
            "document_number": "900123456",
            "entity": {
                "name": "PROVEEDOR SANO SAS",
                "registration_status": "ACTIVA",
                "last_renewal_date": "2026-03-20",
                "detail": {
                    "domain_forfeiture": False,
                    "financials": [{"year": 2025, "total_assets": 900000000, "equity": 600000000}],
                    "related_parties": [{"document_type": "CC", "document_number": "778899", "name": "SOFIA R", "role": "Rep Legal"}],
                },
            },
        },
    )
    r_ok = b.buscar_rues_croma("900123456")
    assert r_ok["estado"] == "limpio"
    assert r_ok["encontrados"] == 0
    assert r_ok["rues"]["representantes_legales"][0]["nombre"] == "SOFIA R"
    assert "Financieros" in r_ok["resumen"]


def test_buscadores_supersociedades_croma_y_toggle(croma_env, monkeypatch):
    monkeypatch.setattr(
        cc,
        "consultar_supersociedades_accionistas",
        lambda nit, **k: {
            "found": True,
            "document_number": "900249127",
            "filing": {"year": 2025},
            "shareholders": [
                {"name": "HOLDING ALPHA SAS", "document_type": "NIT", "document_number": "900111222", "ownership_percentage": 60.0},
                {"name": "CARLOS SOCIO", "document_type": "CC", "document_number": "79000111", "ownership_percentage": 40.0},
            ],
            "subsidiaries": [{"name": "FILIAL SUR SAS", "ownership_percentage": 100.0}],
            "statutory_auditors": [{"name": "AUDITORES LTDA", "role": "Revisor Fiscal"}],
        },
    )
    r = b.buscar_supersociedades_croma("900249127")
    assert r["estado"] == "limpio"
    assert r["veredicto"] == "LIMPIO"
    assert r["fuente_api"] == "croma"
    assert len(r["accionistas"]) == 2
    assert len(r["filiales"]) == 1
    assert len(r["revisores_fiscales"]) == 1
    assert "HOLDING ALPHA SAS" in r["resumen"]

    # Deshabilitado por variable de entorno -> omitida
    monkeypatch.setenv("CROMA_ENABLE_SUPERSOCIEDADES", "0")
    r_off = b.buscar_supersociedades_croma("900249127")
    assert r_off.get("omitida") is True


def test_fail_closed_ante_errores_croma(croma_env, monkeypatch):
    for exc_cls in (cc.CromaAuthError, cc.CromaCreditsError, cc.CromaUpstreamError):
        monkeypatch.setattr(cc, "consultar_procuraduria", lambda *a, **k: (_ for _ in ()).throw(exc_cls("fallo")))
        raw = b.buscar_procuraduria("CC", "10203040")
        final = b._finalizar_resultado("procuraduria", raw)
        assert final["estado"] == "no_consultada"
        assert final["estado"] != "limpio"
        assert final["veredicto"] == "INDETERMINADO"
        assert final["fuente_api"] == "croma"
        assert final["error"]


def test_ejecutar_una_lista_usa_croma_sin_playwright_ni_fecha_expedicion(croma_env, monkeypatch):
    subprocess_llamado = {"n": 0}
    monkeypatch.setattr(b, "_run_en_subprocess", lambda *a, **k: subprocess_llamado.__setitem__("n", 1))
    monkeypatch.setattr(
        cc,
        "consultar_registraduria",
        lambda doc, **k: {"found": True, "status": "ALIVE", "document_number": doc},
    )
    job = {"progreso": [{"lista": "registraduria", "nombre": "Registraduría", "status": "en_cola", "log": ""}]}
    # Sin fecha_expedicion: con Croma NO debe omitirse ni abrir Playwright
    res = b._ejecutar_una_lista(
        "registraduria",
        {"nombre": "Carlos Prueba", "tipo_documento": "CC", "numero_documento": "10203040"},
        job,
        b.sys.stdout,
    )
    assert subprocess_llamado["n"] == 0
    assert res["estado"] == "limpio"
    assert res["fuente_api"] == "croma"


def test_juridica_con_croma_incluye_rues_supersociedades_bdme_rama_y_pep(croma_env, monkeypatch):
    consultadas = []

    def fake_ejecutar(lista_id, datos, job, orig_stdout, progress_key=None):
        consultadas.append((progress_key, lista_id))
        return b._finalizar_resultado(lista_id, {"encontrados": 0, "registros": [], "fuente_api": "croma"})

    monkeypatch.setattr(b, "_ejecutar_una_lista", fake_ejecutar)
    monkeypatch.setattr(b, "_generar_resumen_juridica", lambda *a, **k: "ok")
    monkeypatch.setattr(b, "save_job", lambda *a, **k: None)

    jid = b.nuevo_job({"nombre": "Empresa Demo SAS", "nit": "900123456"})
    b._ejecutar_juridica(
        jid,
        ["ofac", "procuraduria", "pep"],
        {"nombre": "Empresa Demo SAS", "nit": "900123456", "origen": "nacional"},
        [{"nombre": "Ana Rep", "cedula": "52123456", "tipo_documento": "CC", "cargo": "Gerente"}],
    )
    emp_listas = {lid for pk, lid in consultadas if pk and pk.startswith("emp_")}
    rep_listas = {lid for pk, lid in consultadas if pk and pk.startswith("rep0_")}
    assert {"procuraduria", "rama_judicial", "bdme", "rues_croma", "supersociedades_croma"} <= emp_listas
    assert "pep_funcion_publica" in rep_listas
    assert "rues_croma" not in rep_listas


def test_sin_croma_api_key_conserva_flujo_previo(monkeypatch):
    monkeypatch.delenv("CROMA_API_KEY", raising=False)
    assert cc.croma_disponible() is False
    assert b._usa_croma("procuraduria") is False
    job = {"progreso": [{"lista": "rues_croma", "nombre": "RUES", "status": "en_cola", "log": ""}]}
    res = b._ejecutar_una_lista(
        "rues_croma",
        {"nombre": "Empresa SAS", "tipo_documento": "NIT", "numero_documento": "900123456", "nit": "900123456"},
        job,
        b.sys.stdout,
    )
    assert res["estado"] == "omitida"


def test_buscadores_bdme_croma_esquema_real_reported(croma_env, monkeypatch):
    monkeypatch.setattr(
        cc,
        "consultar_bdme",
        lambda doc, tipo="CC", **k: {
            "checked_at": "2026-12-13T03:58:00Z",
            "document_number": doc,
            "document_type": tipo,
            "document_type_label": "NIT",
            "reported": False,
            "deudor_moroso": {"reported": False, "message": "NO SE ENCUENTRA REPORTADO EN EL BDME"},
            "incumplimiento_acuerdos": {"reported": False, "message": "SIN INCUMPLIMIENTO DE ACUERDOS"},
        },
    )
    r_ok = b.buscar_bdme("NIT", "901928149")
    assert r_ok["estado"] == "limpio"
    assert r_ok["encontrados"] == 0
    assert r_ok["veredicto"] == "LIMPIO"
    assert r_ok["fuente_api"] == "croma"
    assert "NO SE ENCUENTRA REPORTADO" in r_ok["registros"][0]["analisis"]

    monkeypatch.setattr(
        cc,
        "consultar_bdme",
        lambda doc, tipo="CC", **k: {
            "reported": True,
            "deudor_moroso": {"reported": True, "message": "REPORTADO POR MORA LEY 901"},
            "incumplimiento_acuerdos": {"reported": False, "message": ""},
        },
    )
    r_hit = b.buscar_bdme("NIT", "901928149")
    assert r_hit["estado"] == "coincidencia"
    assert r_hit["encontrados"] == 1
    assert r_hit["veredicto"] == "HALLAZGO"
    assert "LEY 901" in r_hit["registros"][0]["analisis"]

