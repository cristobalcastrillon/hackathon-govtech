"""Pruebas sin red de cumplimiento.fuentes.pep."""
import json
import time

import pytest
import requests

from cumplimiento.fuentes import pep


class _Resp:
    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data

    def json(self):
        if self._data is None:
            raise ValueError("no es JSON")
        return self._data


def _fila(nombre, doc, cargo="CONCEJAL"):
    return {"numero_documento": doc, "nombre_pep": nombre, "denominacion_cargo": cargo,
            "nombre_entidad": "CONCEJO MUNICIPAL", "fecha_vinculacion": "2024-01-01T00:00:00.000",
            "enlace_hoja_vida_sigep": {"url": f"https://sigep.example/{doc}"}}


ESPECIALES = [
    _fila("GUSTAVO FRANCISCO PETRO URREGO", "13456789", "PRESIDENTE"),
    _fila("ALBA ROCÍO GÓMEZ HERNÁNDEZ", "52123456"),
    _fila("ALBA ROCIO GOMEZ HERNANDEZ", "39111222"),      # homónimo con otro documento
    _fila("ALBA ROCIO GOMEZ HERNANDEZ", ""),              # homónimo sin documento
    _fila("MARÍA PÉREZ", "0071234"),                      # ceros a la izquierda
]


@pytest.fixture(autouse=True)
def entorno(monkeypatch, tmp_path):
    """Caché en carpeta temporal, memoria vacía y base mínima de 30 filas."""
    monkeypatch.setenv("CUMPLI_DATOS", str(tmp_path))
    monkeypatch.setattr(pep, "_MIN_FILAS", 10)
    monkeypatch.setattr(pep, "_cache", {"ts": 0.0, "registros": [], "indice": None, "por_doc": {}})
    for var in ("PEP_CACHE_HORAS", "PEP_CACHE_MAX_HORAS", "PEP_TIMEOUT"):
        monkeypatch.delenv(var, raising=False)


def _base_falsa():
    return ESPECIALES + [_fila(f"PERSONA {i} RELLENO", str(1000 + i)) for i in range(25)]


def _api(monkeypatch, respuesta=None):
    """Simula la API Socrata; cuenta las llamadas."""
    llamadas = []

    def get(url, params=None, headers=None, timeout=None):
        llamadas.append(params)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta if respuesta is not None else _Resp(200, _base_falsa())
    monkeypatch.setattr(pep.requests, "get", get)
    return llamadas


# ── descarga ──
def test_descarga_aplana_enlace_y_guarda_en_disco(monkeypatch, tmp_path):
    llamadas = _api(monkeypatch)
    r = pep.consultar({"nombre": "Gustavo Petro Urrego"})
    assert r["encontrados"] == 1 and r["solo_nombre"] is True
    assert r["registros"][0]["enlace_hoja_vida_sigep"] == "https://sigep.example/13456789"
    assert llamadas[0]["$limit"] == pep._PAGINA
    copia = json.loads((tmp_path / "cache" / pep.ARCHIVO_CACHE).read_text(encoding="utf-8"))
    assert len(copia["registros"]) == 30


def test_pocas_filas_es_error(monkeypatch):
    _api(monkeypatch, _Resp(200, [_fila("UNO", "1")]))
    r = pep.consultar({"nombre": "Uno"})
    assert "solo 1 registros" in r["error"] and r["encontrados"] == 0


@pytest.mark.parametrize("respuesta, fragmento", [
    (_Resp(503), "respondió 503"),
    (_Resp(200, None), "no es JSON"),
    (_Resp(200, {"error": True}), "estructura inesperada"),
    (requests.Timeout(), "no respondió a tiempo"),
    (requests.ConnectionError(), "No se pudo conectar"),
])
def test_fallos_de_api_son_error(monkeypatch, respuesta, fragmento):
    _api(monkeypatch, respuesta)
    r = pep.consultar({"nombre": "Gustavo Petro"})
    assert fragmento in r["error"]
    assert r["error"].startswith("No se pudo consultar SIGEP (PEP)")
    assert r["encontrados"] == 0


def test_estructura_sin_nombre_pep_es_error(monkeypatch):
    _api(monkeypatch, _Resp(200, [{"otro": i} for i in range(20)]))
    assert "nombre_pep" in pep.consultar({"nombre": "Juan"})["error"]


# ── caché ──
def test_usa_copia_en_disco_vigente_sin_red(monkeypatch, tmp_path):
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / pep.ARCHIVO_CACHE).write_text(
        json.dumps({"ts": time.time() - 3600, "registros": _base_falsa()}), encoding="utf-8")
    llamadas = _api(monkeypatch, AssertionError("no debe descargar"))
    r = pep.consultar({"nombre": "petro urrego gustavo"})
    assert r["encontrados"] == 1 and not llamadas


def test_copia_vencida_se_usa_si_la_descarga_falla(monkeypatch, tmp_path):
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / pep.ARCHIVO_CACHE).write_text(
        json.dumps({"ts": time.time() - 20 * 3600, "registros": _base_falsa()}), encoding="utf-8")
    _api(monkeypatch, _Resp(500))
    r = pep.consultar({"nombre": "Gustavo Petro"})
    assert "error" not in r and r["encontrados"] == 1


def test_copia_demasiado_vieja_no_se_usa(monkeypatch, tmp_path):
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / pep.ARCHIVO_CACHE).write_text(
        json.dumps({"ts": time.time() - 72 * 3600, "registros": _base_falsa()}), encoding="utf-8")
    _api(monkeypatch, _Resp(500))
    assert "respondió 500" in pep.consultar({"nombre": "Gustavo Petro"})["error"]


def test_copia_vencida_se_reemplaza(monkeypatch, tmp_path):
    (tmp_path / "cache").mkdir()
    ruta = tmp_path / "cache" / pep.ARCHIVO_CACHE
    ruta.write_text(json.dumps({"ts": 1.0, "registros": _base_falsa()[:15]}), encoding="utf-8")
    llamadas = _api(monkeypatch)
    pep.consultar({"nombre": "Gustavo Petro"})
    assert len(llamadas) == 1
    assert len(json.loads(ruta.read_text(encoding="utf-8"))["registros"]) == 30


# ── filtro por documento (homónimos) ──
def test_documento_confirma_y_descarta_homonimos(monkeypatch):
    _api(monkeypatch)
    r = pep.consultar({"nombre": "Gomez Alba Rocio", "numero_documento": "52123456"})
    assert r["encontrados"] == 1
    assert r["registros"][0]["numero_documento"] == "52123456"
    assert r["homonimos_descartados"] == 1
    assert "solo_nombre" not in r


def test_homonimo_con_otro_documento_no_cuenta(monkeypatch):
    _api(monkeypatch)
    r = pep.consultar({"nombre": "Gustavo Petro", "numero_documento": "99999999"})
    assert r == {"encontrados": 0, "registros": [], "homonimos_descartados": 1}


def test_homonimo_sin_documento_queda_solo_nombre(monkeypatch):
    _api(monkeypatch)
    r = pep.consultar({"nombre": "Alba Rocio Gomez Hernandez", "numero_documento": "11111111"})
    assert r["encontrados"] == 1 and r["solo_nombre"] is True
    assert r["registros"][0]["numero_documento"] == ""
    assert r["homonimos_descartados"] == 2


def test_documento_encuentra_aunque_el_nombre_difiera(monkeypatch):
    _api(monkeypatch)
    r = pep.consultar({"nombre": "Gustavo Petro", "numero_documento": "52123456"})
    assert r["encontrados"] == 1 and r["registros"][0]["nombre_pep"] == "ALBA ROCÍO GÓMEZ HERNÁNDEZ"


def test_documento_ignora_ceros_a_la_izquierda(monkeypatch):
    _api(monkeypatch)
    r = pep.consultar({"nombre": "Maria Perez", "numero_documento": "71234"})
    assert r["encontrados"] == 1 and "solo_nombre" not in r


def test_sin_documento_es_solo_nombre(monkeypatch):
    _api(monkeypatch)
    r = pep.consultar({"nombre": "Alba Rocio Gomez"})
    assert r["encontrados"] == 3 and r["solo_nombre"] is True


def test_nombre_sin_coincidencias(monkeypatch):
    _api(monkeypatch)
    r = pep.consultar({"nombre": "Xyzzy Inexistente", "numero_documento": "123456"})
    assert r == {"encontrados": 0, "registros": [], "homonimos_descartados": 0}


def test_nombre_vacio_es_error(monkeypatch):
    _api(monkeypatch)
    assert "vacío" in pep.consultar({"nombre": "de la"})["error"]
