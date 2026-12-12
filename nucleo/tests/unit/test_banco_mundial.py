"""Pruebas sin red de cumplimiento.fuentes.banco_mundial."""
import json
import time

import pytest
import requests

from cumplimiento.fuentes import banco_mundial as bm


class _Resp:
    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data

    def json(self):
        if self._data is None:
            raise ValueError("no es JSON")
        return self._data


ESPECIALES = [
    {"SUPP_ID": 1, "SUPP_NAME": "ACME CONSTRUCCIONES S.A.S.", "SUPP_TYPE_CODE": "F",
     "COUNTRY_NAME": "Colombia", "SUPP_CITY": "BOGOTA", "SUPP_ADDR": "CALLE 1",
     "DEBAR_FROM_DATE": "2020-01-01", "DEBAR_TO_DATE": "2999-12-31",
     "DEBAR_REASON": "Fraudulent Practice", "ELIG_STAT": "DEBARRED", "INELIGIBLY_STATUS": "Permanent",
     "ADD_SUPP_INFO": ""},
    {"SUPP_ID": 2, "SUPP_NAME": "MR. JUAN CARLOS PÉREZ GÓMEZ", "SUPP_TYPE_CODE": "I",
     "COUNTRY_NAME": "Peru", "DEBAR_FROM_DATE": "2021-05-01", "DEBAR_TO_DATE": "2028-05-01",
     "DEBAR_REASON": "Collusive Practice", "ELIG_STAT": "X-DEBARRED", "ADD_SUPP_INFO": ""},
    {"SUPP_ID": 3, "SUPP_NAME": "ZETA HOLDINGS LIMITED", "SUPP_TYPE_CODE": "U",
     "COUNTRY_NAME": "Kenya", "ELIG_STAT": "DEBARRED",
     "ADD_SUPP_INFO": "also known as OMEGA TRADING CO."},
]


def _lista(n=600):
    return ESPECIALES + [{"SUPP_ID": 100 + i, "SUPP_NAME": f"FIRMA RELLENO {i}", "SUPP_TYPE_CODE": "F"}
                         for i in range(n)]


def _ok(firmas=None):
    return _Resp(200, {"response": {"ZPROCSUPP": firmas if firmas is not None else _lista()}})


@pytest.fixture(autouse=True)
def entorno(monkeypatch, tmp_path):
    monkeypatch.setenv("CUMPLI_DATOS", str(tmp_path))
    monkeypatch.delenv("BM_API_KEY", raising=False)
    monkeypatch.delenv("BM_CACHE_HORAS", raising=False)
    monkeypatch.delenv("BM_CACHE_MAX_HORAS", raising=False)
    monkeypatch.setattr(bm, "_cache", {"ts": 0.0, "firmas": []})
    monkeypatch.setattr(bm, "_llave_renovada", {"valor": ""})
    monkeypatch.setattr(bm, "renovar_api_key", lambda: pytest.fail("no debe abrir el navegador"))


def _api(monkeypatch, por_llave):
    """por_llave: dict llave -> respuesta (o excepción). Devuelve las llaves usadas."""
    usadas = []

    def get(url, headers=None, timeout=None):
        assert url == bm.URL_BM_API
        usadas.append(headers["apikey"])
        r = por_llave.get(headers["apikey"], _Resp(401, {"statusCode": 401}))
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(bm.requests, "get", get)
    return usadas


# ── llave de la API ──
def test_usa_bm_api_key_de_config(monkeypatch):
    monkeypatch.setenv("BM_API_KEY", "llave-env")
    usadas = _api(monkeypatch, {"llave-env": _ok()})
    r = bm.consultar({"nombre": "Acme Construcciones"})
    assert usadas == ["llave-env"]
    assert r["encontrados"] == 1


def test_llave_rechazada_se_renueva_y_se_guarda(monkeypatch, tmp_path):
    monkeypatch.setenv("BM_API_KEY", "vencida")
    usadas = _api(monkeypatch, {"nueva": _ok()})
    monkeypatch.setattr(bm, "renovar_api_key", lambda: "nueva")
    r = bm.consultar({"nombre": "Acme"})
    assert usadas == ["vencida", "nueva"]
    assert r["encontrados"] == 1
    assert (tmp_path / "cache" / bm.ARCHIVO_LLAVE).read_text() == "nueva"


def test_sin_llave_renueva_directamente(monkeypatch):
    usadas = _api(monkeypatch, {"nueva": _ok()})
    monkeypatch.setattr(bm, "renovar_api_key", lambda: "nueva")
    assert bm.consultar({"nombre": "Acme"})["encontrados"] == 1
    assert usadas == ["nueva"]


def test_llave_guardada_en_disco_se_reutiliza(monkeypatch, tmp_path):
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / bm.ARCHIVO_LLAVE).write_text("guardada")
    monkeypatch.setenv("BM_API_KEY", "vencida")
    usadas = _api(monkeypatch, {"guardada": _ok()})
    assert bm.consultar({"nombre": "Acme"})["encontrados"] == 1
    assert usadas == ["vencida", "guardada"]


def test_renovacion_fallida_es_error(monkeypatch):
    _api(monkeypatch, {})

    def falla():
        raise RuntimeError("Timeout 60000ms exceeded.\nlog...")
    monkeypatch.setattr(bm, "renovar_api_key", falla)
    r = bm.consultar({"nombre": "Acme"})
    assert "no se pudo renovar" in r["error"] and "Timeout 60000ms" in r["error"]
    assert r["encontrados"] == 0


def test_renovacion_sin_llave_es_error(monkeypatch):
    _api(monkeypatch, {})
    monkeypatch.setattr(bm, "renovar_api_key", lambda: "")
    assert "no se pudo renovar" in bm.consultar({"nombre": "Acme"})["error"]


# ── validación de la respuesta ──
@pytest.mark.parametrize("respuesta, fragmento", [
    (_Resp(500), "respondió 500"),
    (_Resp(200, None), "no es JSON"),
    (_Resp(200, ["lista"]), "estructura inesperada"),
    (_Resp(200, {"response": {"OTRA": []}}), "cambió de estructura"),
    (_ok(ESPECIALES), "solo 3 registros"),
    (_ok([{"X": 1}] * 600), "falta SUPP_NAME"),
    (requests.Timeout(), "no respondió a tiempo"),
])
def test_respuestas_invalidas_son_error(monkeypatch, respuesta, fragmento):
    monkeypatch.setenv("BM_API_KEY", "k")
    _api(monkeypatch, {"k": respuesta})
    r = bm.consultar({"nombre": "Acme"})
    assert fragmento in r["error"] and r["encontrados"] == 0


def test_estructura_alternativa_sin_response(monkeypatch):
    monkeypatch.setenv("BM_API_KEY", "k")
    _api(monkeypatch, {"k": _Resp(200, {"Z01_SOUP_FIRM_EXP_V": _lista()})})
    assert bm.consultar({"nombre": "Zeta Holdings"})["encontrados"] == 1


# ── búsqueda y formato ──
def test_formato_del_registro(monkeypatch):
    monkeypatch.setenv("BM_API_KEY", "k")
    _api(monkeypatch, {"k": _ok()})
    r = bm.consultar({"nombre": "ACME CONSTRUCCIONES SAS"})
    reg = r["registros"][0]
    assert reg["nombre"] == "ACME CONSTRUCCIONES S.A.S."
    assert reg["hasta"] == "Indefinida"
    assert reg["tipo"] == "Empresa"
    assert reg["estado"] == "Inhabilitado por el Banco Mundial"
    assert reg["pais"] == "Colombia" and reg["id_bm"] == "1"


def test_individuo_orden_libre_sin_tildes_e_inhabilitacion_cruzada(monkeypatch):
    monkeypatch.setenv("BM_API_KEY", "k")
    _api(monkeypatch, {"k": _ok()})
    r = bm.consultar({"nombre": "perez gomez juan carlos"})
    reg = r["registros"][0]
    assert r["encontrados"] == 1
    assert reg["tipo"] == "Individual" and reg["hasta"] == "2028-05-01"
    assert reg["estado"].startswith("Inhabilitación cruzada")


def test_busca_en_alias(monkeypatch):
    monkeypatch.setenv("BM_API_KEY", "k")
    _api(monkeypatch, {"k": _ok()})
    r = bm.consultar({"nombre": "Omega Trading"})
    assert r["encontrados"] == 1 and r["registros"][0]["tipo"] == "Otro (U)"


def test_sin_coincidencias_es_limpio(monkeypatch):
    monkeypatch.setenv("BM_API_KEY", "k")
    _api(monkeypatch, {"k": _ok()})
    assert bm.consultar({"nombre": "Nadie Inexistente"}) == {"encontrados": 0, "registros": []}


def test_maximo_20_registros(monkeypatch):
    monkeypatch.setenv("BM_API_KEY", "k")
    _api(monkeypatch, {"k": _ok()})
    r = bm.consultar({"nombre": "Firma Relleno"})
    assert r["encontrados"] == 600 and len(r["registros"]) == 20


def test_nombre_vacio_es_error(monkeypatch):
    monkeypatch.setenv("BM_API_KEY", "k")
    _api(monkeypatch, {"k": _ok()})
    assert "vacío" in bm.consultar({"nombre": "de la"})["error"]


# ── caché en disco ──
def test_copia_en_disco(monkeypatch, tmp_path):
    monkeypatch.setenv("BM_API_KEY", "k")
    usadas = _api(monkeypatch, {"k": _ok()})
    bm.consultar({"nombre": "Acme"})
    assert (tmp_path / "cache" / bm.ARCHIVO_CACHE).exists()
    monkeypatch.setattr(bm, "_cache", {"ts": 0.0, "firmas": []})   # nuevo proceso
    assert bm.consultar({"nombre": "Acme"})["encontrados"] == 1
    assert len(usadas) == 1


def test_copia_vencida_se_usa_si_la_api_falla(monkeypatch, tmp_path):
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / bm.ARCHIVO_CACHE).write_text(
        json.dumps({"ts": time.time() - 30 * 3600, "firmas": _lista()}))
    monkeypatch.setenv("BM_API_KEY", "k")
    _api(monkeypatch, {"k": _Resp(502)})
    r = bm.consultar({"nombre": "Acme"})
    assert "error" not in r and r["encontrados"] == 1


def test_copia_muy_vieja_no_se_usa(monkeypatch, tmp_path):
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / bm.ARCHIVO_CACHE).write_text(
        json.dumps({"ts": time.time() - 100 * 3600, "firmas": _lista()}))
    monkeypatch.setenv("BM_API_KEY", "k")
    _api(monkeypatch, {"k": _Resp(502)})
    assert "respondió 502" in bm.consultar({"nombre": "Acme"})["error"]
