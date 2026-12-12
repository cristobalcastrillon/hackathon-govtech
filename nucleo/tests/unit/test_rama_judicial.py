"""Pruebas sin red de cumplimiento.fuentes.rama_judicial."""
import pytest
import requests

from cumplimiento.fuentes import rama_judicial as rj


class _Resp:
    def __init__(self, status, data=None, texto=None):
        self.status_code = status
        self._data = data
        self.text = texto if texto is not None else (str(data) if data is not None else "")

    def json(self):
        if self._data is None:
            raise ValueError("no es JSON")
        return self._data


def _proceso(i):
    return {"idProceso": i, "llaveProceso": f"1100131030{i:05d}", "despacho": "JUZGADO 1 CIVIL",
            "sujetosProcesales": "Demandante: JUAN PEREZ | Demandado: BANCO X"}


OK = {"procesos": [_proceso(i) for i in range(20)],
      "paginacion": {"cantidadRegistros": 57, "registrosPagina": 20, "cantidadPaginas": 3}}
MIL = {"StatusCode": 400, "Message": "Hay más de mil registros con los criterios especificados, "
                                     "favor intentarlo de nuevo con criterios más específicos."}


@pytest.fixture
def sin_navegador(monkeypatch):
    """El respaldo con navegador falla siempre (no se abre Chromium en las pruebas)."""
    llamadas = []

    def falso(url):
        llamadas.append(url)
        raise rj.RamaJudicialError("navegador no disponible en pruebas")
    monkeypatch.setattr(rj, "_consulta_navegador", falso)
    return llamadas


def _requests(monkeypatch, respuesta):
    capturado = {}

    def get(url, params=None, timeout=None, headers=None):
        capturado.update(url=url, params=params, headers=headers)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta
    monkeypatch.setattr(rj.requests, "get", get)
    return capturado


# ── _interpretar_respuesta ──
def test_interpretar_mas_de_mil():
    with pytest.raises(rj.DemasiadosResultados):
        rj._interpretar_respuesta(400, MIL)


def test_interpretar_mas_de_mil_en_texto():
    with pytest.raises(rj.DemasiadosResultados):
        rj._interpretar_respuesta(400, None, "Más de 1.000 registros")


def test_interpretar_http_error_no_es_demasiados():
    with pytest.raises(rj.RamaJudicialError) as e:
        rj._interpretar_respuesta(500, {"Message": "Error interno"})
    assert not isinstance(e.value, rj.DemasiadosResultados)
    assert "500" in str(e.value)


@pytest.mark.parametrize("data", [None, [], {"otra": 1}, {"procesos": None}])
def test_interpretar_estructura_inesperada(data):
    with pytest.raises(rj.RamaJudicialError):
        rj._interpretar_respuesta(200, data)


# ── consultar ──
def test_consultar_con_procesos(monkeypatch, sin_navegador):
    cap = _requests(monkeypatch, _Resp(200, OK))
    r = rj.consultar({"nombre": "  Juan   Pérez  ", "tipo_documento": "CC"})
    assert "error" not in r
    assert r["encontrados"] == 57            # total real, no solo la página
    assert len(r["registros"]) == 20
    assert cap["params"]["nombre"] == "Juan Pérez"
    assert cap["params"]["tipoPersona"] == "nat"
    assert cap["params"]["SoloActivos"] == "false"
    assert not sin_navegador


def test_consultar_sin_procesos_es_limpio(monkeypatch, sin_navegador):
    _requests(monkeypatch, _Resp(200, {"procesos": [], "paginacion": {"cantidadRegistros": 0}}))
    r = rj.consultar({"nombre": "Nombre Inexistente"})
    assert r == {"encontrados": 0, "registros": []}


def test_consultar_mas_de_mil_es_error_con_requiere_mas_datos(monkeypatch, sin_navegador):
    _requests(monkeypatch, _Resp(400, MIL))
    r = rj.consultar({"nombre": "Juan"})
    assert r["error"].startswith("No se pudo consultar la Rama Judicial")
    assert "más de 1.000" in r["error"]
    assert r["requiere_mas_datos"] is True
    assert r["encontrados"] == 0
    assert not sin_navegador                 # no se reintenta con navegador


def test_consultar_nit_busca_persona_juridica(monkeypatch, sin_navegador):
    cap = _requests(monkeypatch, _Resp(200, OK))
    rj.consultar({"nombre": "Constructora ABC SAS", "tipo_documento": "NIT"})
    assert cap["params"]["tipoPersona"] == "jur"


def test_error_directo_reintenta_con_navegador(monkeypatch):
    _requests(monkeypatch, _Resp(403, None, "Forbidden"))
    urls = []

    def navegador_ok(url):
        urls.append(url)
        return rj._interpretar_respuesta(200, OK)
    monkeypatch.setattr(rj, "_consulta_navegador", navegador_ok)
    r = rj.consultar({"nombre": "Juan Perez"})
    assert r["encontrados"] == 57
    assert urls and "nombre=Juan+Perez" in urls[0] and urls[0].startswith(rj.PROC_URL)


def test_navegador_detecta_mas_de_mil(monkeypatch):
    _requests(monkeypatch, requests.ConnectionError("caído"))
    monkeypatch.setattr(rj, "_consulta_navegador", lambda url: rj._interpretar_respuesta(400, MIL))
    r = rj.consultar({"nombre": "Juan"})
    assert r["requiere_mas_datos"] is True and "error" in r


def test_ambos_fallan_es_error(monkeypatch, sin_navegador):
    _requests(monkeypatch, requests.Timeout())
    r = rj.consultar({"nombre": "Juan Perez"})
    assert "no respondió a tiempo" in r["error"]
    assert "reintento con navegador" in r["error"]
    assert r["requiere_mas_datos"] is False
    assert r["encontrados"] == 0
    assert len(sin_navegador) == 1


def test_respuesta_no_json_es_error(monkeypatch, sin_navegador):
    _requests(monkeypatch, _Resp(200, None, "<html>mantenimiento</html>"))
    r = rj.consultar({"nombre": "Juan Perez"})
    assert "no es JSON" in r["error"]


def test_nombre_vacio_es_error(monkeypatch, sin_navegador):
    _requests(monkeypatch, AssertionError("no debe llamarse"))
    r = rj.consultar({"nombre": "   "})
    assert "vacío" in r["error"]


def _secuencia(monkeypatch, respuestas):
    """requests.get devuelve las respuestas en orden."""
    pendientes = list(respuestas)
    monkeypatch.setattr(rj, "_PAUSA_503", 0)
    monkeypatch.setattr(rj.requests, "get", lambda *a, **k: pendientes.pop(0))
    return pendientes


def test_503_se_reintenta_una_vez(monkeypatch, sin_navegador):
    pendientes = _secuencia(monkeypatch, [_Resp(503, None, "The service is unavailable."), _Resp(200, OK)])
    r = rj.consultar({"nombre": "Rodolfo Hernandez Suarez"})
    assert r["encontrados"] == 57 and not pendientes and not sin_navegador


def test_503_persistente_es_error(monkeypatch, sin_navegador):
    _secuencia(monkeypatch, [_Resp(503, None, "The service is unavailable.")] * 2)
    r = rj.consultar({"nombre": "Rodolfo Hernandez Suarez"})
    assert "respondió 503" in r["error"] and r["requiere_mas_datos"] is False
    assert len(sin_navegador) == 1


def test_503_y_luego_mas_de_mil(monkeypatch, sin_navegador):
    _secuencia(monkeypatch, [_Resp(503, None, "The service is unavailable."), _Resp(400, MIL)])
    r = rj.consultar({"nombre": "Juan"})
    assert r["requiere_mas_datos"] is True and not sin_navegador
