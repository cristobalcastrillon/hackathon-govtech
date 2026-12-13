"""Pruebas unitarias (sin red) para enriquecimiento Croma en proveedores_secop y app.py."""

from __future__ import annotations

import os
import sys
import tempfile
import types
import uuid
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
WEB_DIR = RAIZ / "cumplimientopro" / "web"
SRC_DIR = RAIZ / "cumplimientopro" / "src"

from backend.services import proveedores_secop as ps


def _make_fake_croma(
    *,
    disponible: bool = True,
    rues_raw: dict | None = None,
    rues_norm: dict | None = None,
    rues_error: Exception | None = None,
    reg_raw: dict | None = None,
    reg_error: Exception | None = None,
    pep_raw: dict | None = None,
    pep_error: Exception | None = None,
):
    """Construye un módulo croma_client falso siguiendo exactamente el contrato compartido."""

    class CromaError(Exception):
        pass

    class CromaAuthError(CromaError):
        pass

    class CromaCreditsError(CromaError):
        pass

    class CromaUpstreamError(CromaError):
        pass

    llamadas: list[tuple[str, tuple]] = []

    def croma_disponible() -> bool:
        return disponible

    def consultar_rues_por_nit(nit: str, *, cache: bool = True) -> dict:
        llamadas.append(("rues", (nit, cache)))
        if rues_error is not None:
            raise rues_error
        return rues_raw if rues_raw is not None else {"nit": nit, "ok": True}

    def normalizar_rues_empresa(data: dict) -> dict:
        llamadas.append(("normalizar_rues", (data,)))
        if rues_norm is not None:
            return dict(rues_norm)
        return {
            "encontrado": True,
            "nit": "900123456",
            "dv": "7",
            "razon_social": "INGENIERIA CROMA SAS",
            "sigla": "ICRO",
            "camara_comercio": "CÁMARA DE COMERCIO DE PEREIRA",
            "matricula": "123456",
            "estado_matricula": "Activa",
            "fecha_matricula": "2018-04-20",
            "ultimo_ano_renovado": 2026,
            "organizacion_juridica": "SOCIEDAD POR ACCIONES SIMPLIFICADA",
            "ciiu_principal": "4290",
            "ciiu_secundario": "7112",
            "ciius": ["4290", "7112"],
            "extincion_dominio": False,
            "financieros": {
                "ano": 2025,
                "activos": 1_500_000_000,
                "pasivos": 400_000_000,
                "patrimonio": 1_100_000_000,
                "ingresos": 2_200_000_000,
                "utilidad": 250_000_000,
            },
            "avisos_rup": [{"numero": "RUP-01"}],
            "representantes_legales": [
                {
                    "tipo_documento": "CC",
                    "numero_documento": "1000000001",
                    "nombre": "ANA PEREZ",
                    "cargo": "Representante Legal Principal",
                },
                {
                    "tipo_documento": "CC",
                    "numero_documento": "1000000002",
                    "nombre": "CARLOS GOMEZ",
                    "cargo": "Representante Legal Suplente",
                },
            ],
        }

    def consultar_registraduria(document_number: str, *, cache: bool = True) -> dict:
        llamadas.append(("registraduria", (document_number, cache)))
        if reg_error is not None:
            raise reg_error
        return reg_raw if reg_raw is not None else {"status": "ALIVE"}

    def consultar_pep(document_number: str, *, cache: bool = True) -> dict:
        llamadas.append(("pep", (document_number, cache)))
        if pep_error is not None:
            raise pep_error
        return pep_raw if pep_raw is not None else {
            "exposed_now": False,
            "related_to_exposed_now": False,
            "nombre": "",
        }

    def consultar_procuraduria(document_number: str, document_type: str = "CC", *, cache: bool = True) -> dict:
        llamadas.append(("procuraduria", (document_number, document_type, cache)))
        return {"records": []}

    mod = types.SimpleNamespace(
        CromaError=CromaError,
        CromaAuthError=CromaAuthError,
        CromaCreditsError=CromaCreditsError,
        CromaUpstreamError=CromaUpstreamError,
        croma_disponible=croma_disponible,
        consultar_rues_por_nit=consultar_rues_por_nit,
        normalizar_rues_empresa=normalizar_rues_empresa,
        consultar_registraduria=consultar_registraduria,
        consultar_pep=consultar_pep,
        consultar_procuraduria=consultar_procuraduria,
        llamadas=llamadas,
    )
    return mod


# ── 1. Enriquecimiento en backend/services/proveedores_secop.py ───────


def test_rues_por_nit_usa_croma_cuando_disponible(monkeypatch):
    fake = _make_fake_croma(disponible=True)
    monkeypatch.setattr(ps, "croma_client", fake)

    def no_llamar_datos_gov(*args, **kwargs):
        raise AssertionError("No debe consultar datos.gov.co cuando Croma RUES responde")

    monkeypatch.setattr(ps, "rues_por_nits", no_llamar_datos_gov)

    res = ps.rues_por_nit("900.123.456-7")
    assert res is not None
    assert res["fuente"] == "croma_rues"
    assert res["nit"] == "900123456"
    assert res["razon_social"] == "INGENIERIA CROMA SAS"
    assert res["estado_matricula"] == "ACTIVA"
    assert res["fecha_matricula"] == "2018-04-20"
    assert res["ultimo_ano_renovado"] == 2026
    assert res["camara"] == "CÁMARA DE COMERCIO DE PEREIRA"
    assert res["camara_comercio"] == "CÁMARA DE COMERCIO DE PEREIRA"
    assert res["ciiu"] == ["4290", "7112"]
    assert res["ciius"] == ["4290", "7112"]
    assert res["extincion_dominio"] is False
    assert res["inscrito_proponente"] is True
    assert res["financieros"]["activos"] == 1_500_000_000
    assert res["financieros"]["patrimonio"] == 1_100_000_000
    assert res["financieros"]["ingresos"] == 2_200_000_000
    assert len(res["representantes_legales"]) == 2
    assert fake.llamadas[0] == ("rues", ("900123456", True))


def test_rues_por_nit_fallback_datos_gov_cuando_croma_no_disponible(monkeypatch):
    fake = _make_fake_croma(disponible=False)
    monkeypatch.setattr(ps, "croma_client", fake)
    monkeypatch.setattr(
        ps,
        "rues_por_nits",
        lambda nits: {
            "900123456": [
                {
                    "numero_identificacion": "900123456",
                    "categoria_matricula": "SOCIEDAD",
                    "organizacion_juridica": "SAS",
                    "estado_matricula": "ACTIVA",
                    "fecha_matricula": "20190510",
                    "ultimo_ano_renovado": "2025",
                    "inscripcion_proponente": "000123",
                    "camara_comercio": "BOGOTA",
                    "cod_ciiu_act_econ_pri": "4111",
                    "cod_ciiu_act_econ_sec": "4290",
                }
            ]
        },
    )

    res = ps.rues_por_nit("900123456")
    assert res is not None
    assert res["fuente"] == "datos_gov"
    assert res["estado_matricula"] == "ACTIVA"
    assert res["fecha_matricula"] == "2019-05-10"
    assert res["ultimo_ano_renovado"] == 2025
    assert res["camara"] == "BOGOTA"
    assert res["ciiu"] == ["4111", "4290"]
    assert res["ciius"] == ["4111", "4290"]
    assert fake.llamadas == []


def test_rues_por_nit_fallback_datos_gov_cuando_croma_falla(monkeypatch):
    fake = _make_fake_croma(disponible=True)

    def fallar(nit: str, *, cache: bool = True):
        raise fake.CromaUpstreamError("timeout RUES")

    fake.consultar_rues_por_nit = fallar
    monkeypatch.setattr(ps, "croma_client", fake)
    monkeypatch.setattr(
        ps,
        "rues_por_nits",
        lambda nits: {
            "900555444": [
                {
                    "numero_identificacion": "900555444",
                    "estado_matricula": "ACTIVA",
                    "fecha_matricula": "20200115",
                    "ultimo_ano_renovado": "2026",
                    "camara_comercio": "MEDELLIN",
                    "cod_ciiu_act_econ_pri": "6201",
                }
            ]
        },
    )

    res = ps.rues_por_nit("900555444")
    assert res is not None
    assert res["fuente"] == "datos_gov"
    assert res["camara"] == "MEDELLIN"
    assert res["ciiu"] == ["6201"]


def test_perfil_proveedor_enriquece_rues_con_croma(monkeypatch):
    fake = _make_fake_croma(disponible=True)
    monkeypatch.setattr(ps, "croma_client", fake)
    monkeypatch.setattr(ps, "contratos_de", lambda nit: [])
    monkeypatch.setattr(ps, "registro_secop", lambda nit: None)
    monkeypatch.setattr(ps, "sanciones_de", lambda nit: [])

    perfil = ps.perfil_proveedor("900123456-7")
    assert perfil["nit"] == "900123456"
    assert perfil["errores"] == {}
    assert perfil["rues"]["fuente"] == "croma_rues"
    assert perfil["rues"]["razon_social"] == "INGENIERIA CROMA SAS"


# ── 2. Endpoints Croma y reporte en cumplimientopro/web/app.py ────────


@pytest.fixture(scope="module")
def app_mod():
    pytest.importorskip("flask")
    os.environ.setdefault("CUMPI_DB_PATH", str(Path(tempfile.mkdtemp()) / "croma_enrichment.db"))
    os.environ.setdefault("CUMPI_SECRET", "secreto-solo-para-pruebas-croma-123456")
    for p in (str(WEB_DIR), str(SRC_DIR)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import app as web_app

    web_app.app.config["RATELIMIT_ENABLED"] = False
    if web_app.limiter:
        web_app.limiter.enabled = False
    return web_app


def _registrar_cliente(app_mod, nit: str | None = None):
    nit = nit or str(900000000 + uuid.uuid4().int % 99999999)
    c = app_mod.app.test_client()
    r = c.post(
        "/api/registro",
        json={
            "razon_social": "Mi Empresa Inicial SAS",
            "nit": nit,
            "nombre": "Contacto Prueba",
            "email": f"{uuid.uuid4().hex[:8]}@ejemplo.test",
            "password": "Clave-segura-123",
        },
    )
    assert r.status_code == 200, r.get_json()
    return c, nit


def test_croma_estado_requiere_login_y_reporta_disponible(app_mod, monkeypatch):
    anon = app_mod.app.test_client()
    assert anon.get("/api/croma/estado").status_code == 401

    c, _ = _registrar_cliente(app_mod)
    monkeypatch.setattr(app_mod, "croma_client", _make_fake_croma(disponible=False))
    r = c.get("/api/croma/estado")
    assert r.status_code == 200 and r.get_json() == {"disponible": False}

    monkeypatch.setattr(app_mod, "croma_client", _make_fake_croma(disponible=True))
    r = c.get("/api/croma/estado")
    assert r.status_code == 200 and r.get_json() == {"disponible": True}


def test_autollenar_empresa_503_cuando_croma_no_disponible(app_mod, monkeypatch):
    c, _ = _registrar_cliente(app_mod)
    monkeypatch.setattr(app_mod, "croma_client", _make_fake_croma(disponible=False))
    r = c.post("/api/croma/autollenar-empresa", json={})
    assert r.status_code == 503
    assert r.get_json()["ok"] is False


def test_autollenar_empresa_no_sobrescribe_datos_usuario_en_borrador(app_mod, monkeypatch):
    c, nit = _registrar_cliente(app_mod, nit="900888777")
    # Usuario edita manualmente razón social, ciudad y un representante
    r_put = c.put(
        "/api/postulacion",
        json={
            "datos": {"razon_social": "Mi Razón Editada SAS", "ciudad": "Medellín"},
            "representantes": [
                {
                    "nombre": "ANA PEREZ",
                    "tipo_documento": "CC",
                    "cedula": "1000000001",
                    "cargo": "Gerente Editado",
                    "fecha_expedicion": "01/02/2015",
                }
            ],
        },
    )
    assert r_put.status_code == 200

    fake = _make_fake_croma(disponible=True)
    monkeypatch.setattr(app_mod, "croma_client", fake)

    r = c.post("/api/croma/autollenar-empresa", json={"guardar_borrador": True})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["ok"] is True
    assert body["borrador_actualizado"] is True
    assert body["representantes_agregados"] == 1
    assert fake.llamadas[0] == ("rues", (nit, True))

    post = c.get("/api/postulacion").get_json()
    # Lo editado por el usuario NO se sobrescribe
    assert post["datos"]["razon_social"] == "Mi Razón Editada SAS"
    assert post["datos"]["ciudad"] == "Medellín"
    # Campos faltantes SÍ se pre-llenan
    assert post["datos"]["tipo_empresa"] == "SOCIEDAD POR ACCIONES SIMPLIFICADA"
    assert post["datos"]["fecha_constitucion"] == "20/04/2018"
    # Representantes: sin duplicar 1000000001, conservando cargo/fecha del usuario, y agregando 1000000002
    assert len(post["representantes"]) == 2
    rep_ana = next(r for r in post["representantes"] if r["cedula"] == "1000000001")
    rep_carlos = next(r for r in post["representantes"] if r["cedula"] == "1000000002")
    assert rep_ana["cargo"] == "Gerente Editado"
    assert rep_ana["fecha_expedicion"] == "01/02/2015"
    assert rep_carlos["nombre"] == "CARLOS GOMEZ"
    assert rep_carlos["cargo"] == "Representante Legal Suplente"


def test_autollenar_empresa_separa_dv_y_maneja_errores_croma(app_mod, monkeypatch):
    c, _ = _registrar_cliente(app_mod)
    fake = _make_fake_croma(disponible=True)
    monkeypatch.setattr(app_mod, "croma_client", fake)

    r = c.post("/api/croma/autollenar-empresa", json={"nit": "901.234.567-7"})
    assert r.status_code == 200
    assert fake.llamadas[0] == ("rues", ("901234567", True))

    # CromaCreditsError -> 402
    monkeypatch.setattr(
        app_mod, "croma_client", _make_fake_croma(disponible=True)
    )
    cc_credits = app_mod.croma_client
    cc_credits.consultar_rues_por_nit = lambda nit, *, cache=True: (_ for _ in ()).throw(
        cc_credits.CromaCreditsError("no credits")
    )
    r402 = c.post("/api/croma/autollenar-empresa", json={"nit": "901234567"})
    assert r402.status_code == 402 and r402.get_json()["ok"] is False

    # CromaAuthError -> 503
    cc_auth = _make_fake_croma(disponible=True)
    cc_auth.consultar_rues_por_nit = lambda nit, *, cache=True: (_ for _ in ()).throw(
        cc_auth.CromaAuthError("bad key")
    )
    monkeypatch.setattr(app_mod, "croma_client", cc_auth)
    r503 = c.post("/api/croma/autollenar-empresa", json={"nit": "901234567"})
    assert r503.status_code == 503 and r503.get_json()["ok"] is False

    # CromaUpstreamError -> 502
    cc_up = _make_fake_croma(disponible=True)
    cc_up.consultar_rues_por_nit = lambda nit, *, cache=True: (_ for _ in ()).throw(
        cc_up.CromaUpstreamError("502 gateway")
    )
    monkeypatch.setattr(app_mod, "croma_client", cc_up)
    r502 = c.post("/api/croma/autollenar-empresa", json={"nit": "901234567"})
    assert r502.status_code == 502 and r502.get_json()["ok"] is False

    # No encontrado -> 404
    monkeypatch.setattr(
        app_mod, "croma_client", _make_fake_croma(disponible=True, rues_norm={"encontrado": False})
    )
    r404 = c.post("/api/croma/autollenar-empresa", json={"nit": "901234567"})
    assert r404.status_code == 404 and r404.get_json()["encontrado"] is False


def test_autollenar_persona_cc_valida_y_alertas(app_mod, monkeypatch):
    c, _ = _registrar_cliente(app_mod)
    fake = _make_fake_croma(
        disponible=True,
        reg_raw={"status": "DECEASED"},
        pep_raw={"exposed_now": True, "related_to_exposed_now": True, "nombre": "JUAN PEREZ"},
    )
    monkeypatch.setattr(app_mod, "croma_client", fake)

    r = c.post("/api/croma/autollenar-persona", json={"tipo_documento": "CC", "numero_documento": "1.020.304.050"})
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d["ok"] is True
    assert d["numero_documento"] == "1020304050"
    assert d["nombre"] == "JUAN PEREZ"
    assert d["registraduria"]["estado"] == "DECEASED"
    assert d["pep"]["exposed_now"] is True
    assert d["pep"]["related_to_exposed_now"] is True
    codigos = {a["codigo"] for a in d["alertas"]}
    assert codigos == {"CEDULA_FALLECIDO", "PEP_ACTIVO", "FAMILIAR_PEP"}
    assert [op for op, _ in fake.llamadas] == ["registraduria", "pep"]


def test_autollenar_persona_omite_registraduria_si_no_es_cc_valida(app_mod, monkeypatch):
    c, _ = _registrar_cliente(app_mod)
    fake = _make_fake_croma(
        disponible=True,
        pep_raw={"exposed_now": False, "related_to_exposed_now": True, "nombre": "MARIA EXTR"},
    )
    monkeypatch.setattr(app_mod, "croma_client", fake)

    # CE no consulta Registraduría, sí consulta PEP
    r = c.post("/api/croma/autollenar-persona", json={"tipo_documento": "CE", "numero_documento": "AB123456"})
    assert r.status_code == 200
    d = r.get_json()
    assert d["registraduria"]["consultada"] is False
    assert d["pep"]["related_to_exposed_now"] is True
    assert [op for op, _ in fake.llamadas] == ["pep"]

    # CC con cero inicial tampoco consulta Registraduría
    fake.llamadas.clear()
    r2 = c.post("/api/croma/autollenar-persona", json={"tipo_documento": "CC", "numero_documento": "01234567"})
    assert r2.status_code == 200
    assert r2.get_json()["registraduria"]["consultada"] is False
    assert [op for op, _ in fake.llamadas] == ["pep"]


def test_autollenar_persona_validacion_y_errores(app_mod, monkeypatch):
    c, _ = _registrar_cliente(app_mod)
    monkeypatch.setattr(app_mod, "croma_client", _make_fake_croma(disponible=False))

    assert c.post("/api/croma/autollenar-persona", json={"tipo_documento": "CC"}).status_code == 400
    assert c.post("/api/croma/autollenar-persona", json={"tipo_documento": "INVALIDO", "numero_documento": "123456"}).status_code == 400
    assert c.post("/api/croma/autollenar-persona", json={"tipo_documento": "CC", "numero_documento": "10203040"}).status_code == 503

    cc_err = _make_fake_croma(disponible=True)
    cc_err.consultar_pep = lambda doc, *, cache=True: (_ for _ in ()).throw(cc_err.CromaUpstreamError("upstream fail"))
    monkeypatch.setattr(app_mod, "croma_client", cc_err)
    r502 = c.post("/api/croma/autollenar-persona", json={"tipo_documento": "CC", "numero_documento": "10203040"})
    assert r502.status_code == 502 and r502.get_json()["ok"] is False


def test_reporte_renderiza_fuentes_croma_y_etiqueta_origen(app_mod):
    c, nit = _registrar_cliente(app_mod)
    with c.session_transaction() as sess:
        emp_id = sess["empresa_id"]

    job_id = str(uuid.uuid4())
    job = {
        "status": "done",
        "datos": {
            "nombre": "INGENIERIA CROMA SAS",
            "nit": nit,
            "tipo_persona": "juridica",
            "empresa_id": emp_id,
        },
        "resultados": [
            {
                "lista_id": "pep_funcion_publica",
                "lista_nombre": "PEP Función Pública (Colombia)",
                "estado": "coincidencia",
                "encontrados": 1,
                "via": "croma",
                "sujeto": "JUAN PEREZ",
                "registros": [{"nombre": "JUAN PEREZ", "pep_activo": "Sí", "entidad": "Ministerio"}],
            },
            {
                "lista_id": "rues_croma",
                "lista_nombre": "RUES Mercantil (Croma)",
                "estado": "coincidencia",
                "estado_texto": "Extinción de dominio",
                "alerta_critica": True,
                "encontrados": 1,
                "es_empresa": True,
                "sujeto": "INGENIERIA CROMA SAS",
                "registros": [{"razon_social": "INGENIERIA CROMA SAS", "estado_matricula": "ACTIVA", "extincion_dominio": "Sí"}],
            },
            {
                "lista_id": "supersociedades_croma",
                "lista_nombre": "SuperSociedades Accionistas (Croma)",
                "estado": "limpio",
                "encontrados": 0,
                "es_empresa": True,
                "sujeto": "INGENIERIA CROMA SAS",
                "registros": [{"analisis": "Accionista: INVERSIONES ABC SAS (60%)"}],
            },
            {
                "lista_id": "rama_judicial",
                "lista_nombre": "Rama Judicial",
                "estado": "limpio",
                "encontrados": 0,
                "es_empresa": True,
                "fuente_api": "croma",
                "por_documento": True,
                "sujeto": "INGENIERIA CROMA SAS",
                "registros": [],
            },
        ],
        "progreso": [],
        "resumen": "Resumen de prueba con fuentes Croma API.",
    }
    app_mod.db.save_job(job_id, job)

    # Verifica contrato de _entrada_reporte y _hallazgo_de
    entrada_rama = app_mod._entrada_reporte(job["resultados"][3])
    assert entrada_rama["origen_fuente"] == "Croma API"
    assert entrada_rama["busca_por_nombre"] is False

    entrada_rues = app_mod._entrada_reporte(job["resultados"][1])
    assert entrada_rues["alerta_critica"] is True
    assert app_mod._hallazgo_de(entrada_rues)["nivel"] == "alto"

    r = c.get(f"/reporte/{job_id}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Croma API" in html
    assert '<span class="rpt-origen-tag">croma</span>' not in html
    assert "PEP Función Pública (Colombia)" in html
    assert "RUES Mercantil (Croma)" in html
    assert "SuperSociedades Accionistas (Croma)" in html
    assert "Información societaria consultada" in html
    assert "Accionista: INVERSIONES ABC SAS (60%)" in html
    assert "rpt-risk-alto" in html


def test_contrato_real_croma_client_sin_red(app_mod, monkeypatch):
    """Verifica integración con el módulo real croma_client (normalizar_rues_empresa y env) sin llamadas HTTP."""
    if str(SRC_DIR) not in sys.path:
        sys.path.insert(0, str(SRC_DIR))
    import croma_client as real_cc

    monkeypatch.setattr(app_mod, "croma_client", real_cc)
    monkeypatch.setattr(ps, "croma_client", real_cc)

    # Sin CROMA_API_KEY -> disponible False
    monkeypatch.delenv("CROMA_API_KEY", raising=False)
    c, _ = _registrar_cliente(app_mod)
    assert c.get("/api/croma/estado").get_json() == {"disponible": False}
    assert c.post("/api/croma/autollenar-empresa", json={}).status_code == 503

    # Con CROMA_API_KEY ficticia y consultar_rues_por_nit mockeado -> normalizar_rues_empresa real
    monkeypatch.setenv("CROMA_API_KEY", "fake-unit-test-token")
    assert c.get("/api/croma/estado").get_json() == {"disponible": True}
    raw_rues = {
        "found": True,
        "entity": {
            "nit": "900999888",
            "verification_digit": "1",
            "name": "CONSTRUCTORA REAL CONTRACT SAS",
            "chamber_name": "CAMARA DE COMERCIO DE CALI",
            "registration_number": "998877",
            "registration_status": "ACTIVA",
            "registration_date": "2017-03-15",
            "last_renewal_year": 2026,
            "legal_organization": "SAS",
            "primary_ciiu": "4290",
            "domain_forfeiture": False,
            "financials": {"year": 2025, "total_assets": 900000000, "equity": 500000000, "operating_income": 1200000000},
            "related_parties": [
                {"document_type": "CC", "document_number": "1098765432", "name": "LAURA RIOS", "role": "Gerente"}
            ],
        },
    }
    monkeypatch.setattr(real_cc, "consultar_rues_por_nit", lambda nit, *, cache=True: raw_rues)

    res_ps = ps.rues_por_nit("900.999.888-1")
    assert res_ps["fuente"] == "croma_rues"
    assert res_ps["razon_social"] == "CONSTRUCTORA REAL CONTRACT SAS"
    assert res_ps["ciiu"] == ["4290"]
    assert res_ps["financieros"]["activos"] == 900000000

    res_api = c.post("/api/croma/autollenar-empresa", json={"nit": "900999888-1"})
    assert res_api.status_code == 200
    emp = res_api.get_json()["empresa"]
    assert emp["encontrado"] is True
    assert emp["razon_social"] == "CONSTRUCTORA REAL CONTRACT SAS"
    assert emp["representantes_legales"][0]["numero_documento"] == "1098765432"

