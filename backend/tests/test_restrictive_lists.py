"""Pruebas del adaptador de listas restrictivas contra el contrato de schemas/.

pip install -r backend/requirements.txt
python -m pytest backend/tests -q
"""

import json
from pathlib import Path
from typing import ClassVar

import jsonschema
import pytest

from backend.services import restrictive_lists as rl

RAIZ = Path(__file__).resolve().parents[2]
SCHEMA = json.loads(
    (RAIZ / "schemas/restrictive_lists_result.schema.json").read_text(encoding="utf-8")
)
EJEMPLO = json.loads(
    (RAIZ / "schemas/restrictive_lists_result.example.json").read_text(encoding="utf-8")
)


def validar(resultado):
    jsonschema.validate(resultado, SCHEMA)


@pytest.fixture(autouse=True)
def modo_demo(monkeypatch):
    monkeypatch.setenv("RESTRICTIVE_LISTS_MODE", "demo")
    monkeypatch.delenv("RESTRICTIVE_LISTS_DEMO_FILE", raising=False)


def test_ejemplo_del_contrato_es_valido():
    validar(EJEMPLO)


def test_documento_por_defecto_limpio_y_marcado_simulado():
    r = rl.consultar("900-123.456", "CONSTRUCTORA EJEMPLO SAS")
    validar(r)
    assert r["documento"] == "900123456"
    assert r["vinculante_hit"] is False
    assert r["no_vinculante_hits"] == []
    assert r["simulado"] is True
    # Contraloría no admite NIT: queda fuera de las consultadas y se puede detectar
    assert "CONTRALORIA" not in r["fuentes_consultadas"]
    assert rl.fuentes_vinculantes_faltantes(r, incluir_secop=False) == ["CONTRALORIA"]


def test_pep_es_no_vinculante():
    r = rl.consultar("999000002", "PERSONA FICTICIA", tipo_documento="CC")
    validar(r)
    assert r["vinculante_hit"] is False
    assert r["no_vinculante_hits"] == ["PEP"]


def test_onu_es_vinculante_y_ofac_no():
    r = rl.consultar("999000003", "EMPRESA FICTICIA")
    validar(r)
    assert r["vinculante_hit"] is True
    assert r["no_vinculante_hits"] == ["OFAC"]


def test_procuraduria_cuenta_como_siri_vinculante():
    r = rl.consultar("999000004", "PERSONA FICTICIA", tipo_documento="CC")
    validar(r)
    assert r["vinculante_hit"] is True
    assert "SIRI" in r["fuentes_consultadas"]


def test_vinculante_no_consultada_no_se_declara_limpio():
    with pytest.raises(rl.ConsultaIncompleta) as e:
        rl.consultar("999000005", "PERSONA FICTICIA", tipo_documento="CC")
    assert e.value.fuentes == ["SIRI"]


def test_secop_caducidad_bloquea_y_multas_informan():
    r = rl.consultar(
        "999000001",
        "X",
        tipo_documento="CC",
        secop=rl.SancionesSecop(caducidad=False, multas=2),
    )
    validar(r)
    assert r["vinculante_hit"] is False
    assert r["no_vinculante_hits"] == ["SECOP_MULTAS"]
    assert {"SECOP_CADUCIDAD", "SECOP_MULTAS"} <= set(r["fuentes_consultadas"])
    assert rl.fuentes_vinculantes_faltantes(r) == []

    r = rl.consultar(
        "999000001", "X", tipo_documento="CC", secop=rl.SancionesSecop(caducidad=True)
    )
    assert r["vinculante_hit"] is True


def test_evidence_hash_es_sha256_de_la_evidencia():
    r, evidencia = rl.consultar_con_evidencia("999000003", "EMPRESA FICTICIA")
    assert r["evidence_hash"] == rl.hash_evidencia(evidencia)
    assert len(r["evidence_hash"]) == 64


def test_tipo_documento_invalido():
    with pytest.raises(ValueError):
        rl.consultar("123", "X", tipo_documento="RUT")


def test_coincidencia_solo_nombre_en_vinculante_cuenta_como_hit():
    f = rl._normalizar_fuente(
        {"lista_id": "onu", "estado": "coincidencia_nombre", "encontrados": 1}
    )
    assert f["fuente"] == "ONU" and f["estado"] == "coincidencia_nombre"


def test_estado_desconocido_es_no_consultada():
    assert rl._normalizar_fuente({"lista_id": "onu"})["estado"] == "no_consultada"


# ── Modo CumplimientoPRO con un servidor falso ──


class _Resp:
    def __init__(self, status, data):
        self.status_code, self._data = status, data

    def json(self):
        return self._data


class _SesionFalsa:
    llamadas: ClassVar[list] = []

    def __init__(self):
        self.polls = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, url, json=None, timeout=None):
        _SesionFalsa.llamadas.append((url, json))
        if url.endswith("/login"):
            return _Resp(200, {"ok": True})
        return _Resp(200, {"job_id": "j1", "ok": True})

    def get(self, url, timeout=None):
        self.polls += 1
        if self.polls == 1:
            return _Resp(200, {"status": "running"})
        return _Resp(
            200,
            {
                "status": "done",
                "resultados": [
                    {"lista_id": "onu", "estado": "limpio", "encontrados": 0},
                    {"lista_id": "procuraduria", "estado": "limpio", "encontrados": 0},
                    {"lista_id": "ofac", "estado": "coincidencia", "encontrados": 1},
                ],
            },
        )


def test_modo_cumplimientopro(monkeypatch):
    import requests

    monkeypatch.setenv("RESTRICTIVE_LISTS_MODE", "cumplimientopro")
    monkeypatch.setenv("CUMPLIMIENTOPRO_URL", "http://cpro.local/")
    monkeypatch.setenv("CUMPLIMIENTOPRO_EMAIL", "servicio@ejemplo.org")
    monkeypatch.setenv("CUMPLIMIENTOPRO_PASSWORD", "x")
    monkeypatch.setattr(requests, "Session", _SesionFalsa)
    monkeypatch.setattr(rl.time, "sleep", lambda s: None)
    _SesionFalsa.llamadas = []

    r = rl.consultar(
        "900123456", "EMPRESA FICTICIA", listas=["onu", "procuraduria", "ofac"]
    )
    validar(r)
    assert r == {
        **r,
        "vinculante_hit": False,
        "no_vinculante_hits": ["OFAC"],
        "simulado": False,
    }
    assert r["fuentes_consultadas"] == ["ONU", "SIRI", "OFAC"]
    url, cuerpo = _SesionFalsa.llamadas[1]
    assert url == "http://cpro.local/api/analizar"
    assert cuerpo["datos"] == {
        "nombre": "EMPRESA FICTICIA",
        "tipo_documento": "NIT",
        "numero_documento": "900123456",
        "nit": "900123456",
    }


def test_modo_cumplimientopro_lista_faltante_en_job_bloquea(monkeypatch):
    import requests

    monkeypatch.setenv("RESTRICTIVE_LISTS_MODE", "cumplimientopro")
    monkeypatch.setenv("CUMPLIMIENTOPRO_URL", "http://cpro.local")
    monkeypatch.setenv("CUMPLIMIENTOPRO_EMAIL", "servicio@ejemplo.org")
    monkeypatch.setenv("CUMPLIMIENTOPRO_PASSWORD", "x")
    monkeypatch.setattr(requests, "Session", _SesionFalsa)
    monkeypatch.setattr(rl.time, "sleep", lambda s: None)

    with pytest.raises(rl.ConsultaIncompleta) as e:
        rl.consultar("900123456", "EMPRESA FICTICIA", listas=["onu", "contraloria"])
    assert e.value.fuentes == ["CONTRALORIA"]


def test_modo_cumplimientopro_sin_configuracion(monkeypatch):
    monkeypatch.setenv("RESTRICTIVE_LISTS_MODE", "cumplimientopro")
    monkeypatch.delenv("CUMPLIMIENTOPRO_URL", raising=False)
    with pytest.raises(rl.ErrorCumplimientoPro):
        rl.consultar("900123456", "X")
