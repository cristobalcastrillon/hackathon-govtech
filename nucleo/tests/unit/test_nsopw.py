"""Pruebas sin red ni navegador de cumplimiento.fuentes.nsopw."""
from contextlib import contextmanager
from pathlib import Path

import pytest

from cumplimiento.fuentes import nsopw

PNG = b"\x89PNG\r\n" + b"0" * 2000


def _offender(given, sur, middle="", aliases=(), uri=None, juris="FL"):
    return {"name": {"givenName": given, "middleName": middle, "surName": sur},
            "aliases": [{"givenName": a.split()[0], "surName": a.split()[-1]} for a in aliases],
            "age": 40, "gender": "M", "dob": "1985-03-02T00:00:00", "jurisdictionId": juris,
            "locations": [{"city": "MIAMI", "state": "FL"}],
            "offenderUri": uri or f"https://registro.example/{given}-{sur}"}


def _api(offenders, fallidas=()):
    estados = [{"jurisdictionId": j, "statusCode": 200} for j in ("FL", "TX", "CA")]
    estados += [{"jurisdictionId": j, "statusCode": 500} for j in fallidas]
    return {"statusCode": 200, "offenders": offenders, "jurisdictionStatus": estados}


@pytest.fixture(autouse=True)
def entorno(monkeypatch, tmp_path):
    monkeypatch.setenv("CUMPLI_DATOS", str(tmp_path))

    @contextmanager
    def abrir_navegador(motor="chromium", **kw):
        assert motor == "chromium"
        yield object()
    monkeypatch.setattr(nsopw.navegador, "abrir_navegador", abrir_navegador)


def _busquedas(monkeypatch, por_par):
    """por_par: {(first, last): json_api | excepción}. Devuelve los pares consultados."""
    pares = []

    def falsa(browser, first, last):
        pares.append((first, last))
        r = por_par.get((first, last), _api([]))
        if isinstance(r, Exception):
            raise r
        return PNG, r
    monkeypatch.setattr(nsopw, "_ejecutar_busqueda", falsa)
    return pares


# ── candidatos nombre/apellido ──
@pytest.mark.parametrize("nombre, esperado", [
    ("", []),
    ("SMITH", [("", "SMITH")]),
    ("John Smith", [("John", "Smith")]),
    ("JUAN PEREZ GOMEZ", [("JUAN", "PEREZ"), ("JUAN", "GOMEZ")]),
    ("JUAN CARLOS PEREZ GOMEZ", [("JUAN", "PEREZ"), ("JUAN", "GOMEZ")]),
    ("MARIA DE LA ROSA PEREZ", [("MARIA", "DE LA ROSA"), ("MARIA", "PEREZ")]),
    ("Pérez, Juan", [("Pérez", "Juan")]),
])
def test_candidatos(nombre, esperado):
    assert nsopw.candidatos_nombre_apellido(nombre) == esperado


# ── interpretar_respuesta ──
def test_interpretar_registros():
    r = nsopw.interpretar_respuesta(_api([_offender("JOHN", "SMITH", "A"),
                                          _offender("LYNN", "ALLEN", aliases=["JOHN SMITH"])]), "Smith")
    assert r["total"] == 2 and r["jurisdicciones_consultadas"] == 3 and r["jurisdicciones_con_error"] == []
    a, b = r["registros"]
    assert a["nombre"] == "JOHN A SMITH" and a["coincide_por"] == "nombre"
    assert a["fecha_nacimiento"] == "1985-03-02" and a["ubicacion"] == "MIAMI, FL"
    assert b["coincide_por"] == "alias" and b["alias"] == "JOHN SMITH"


@pytest.mark.parametrize("data, fragmento", [
    (None, "No se recibió"),
    ({"statusCode": 503}, "respondió 503"),
    ({"statusCode": 200, "offenders": None}, "respondió 200"),
])
def test_interpretar_respuesta_invalida(data, fragmento):
    with pytest.raises(nsopw.NSOPWNoDisponible, match=fragmento):
        nsopw.interpretar_respuesta(data, "Smith")


def test_interpretar_cero_resultados_con_estados_caidos_es_incompleto():
    with pytest.raises(nsopw.NSOPWNoDisponible, match="incompleta"):
        nsopw.interpretar_respuesta(_api([], fallidas=["NY", "GA"]), "Smith")


# ── consultar ──
def test_hallazgo_y_evidencia(monkeypatch, tmp_path):
    pares = _busquedas(monkeypatch, {("John", "Smith"): _api([
        _offender("JOHN", "SMITH"),
        _offender("LYNN", "ALLEN", aliases=["JOHN SMITH"]),
        _offender("JOHN", "SMITHERS"),                         # otro apellido: referencia
    ])})
    r = nsopw.consultar({"nombre": "John Smith"})
    assert pares == [("John", "Smith")]
    assert r["encontrados"] == 2 and r["otros_resultados"] == 1
    assert r["registros"][0]["nombre"] == "JOHN SMITH"          # nombre exacto antes que alias
    assert r["registros"][0]["coincidencia"] == "exacta" and r["registros"][0]["puntaje"] == 1.0
    assert r["busquedas"] == ["Nombre=John Apellido=Smith"]
    assert Path(r["evidencia"]).read_bytes() == PNG
    assert Path(r["evidencia"]).parent == tmp_path / "evidencias"
    assert "advertencia" not in r


def test_dos_candidatos_sin_duplicados(monkeypatch):
    mismo = _offender("JUAN", "PEREZ", "GOMEZ", uri="https://registro.example/1")
    pares = _busquedas(monkeypatch, {
        ("JUAN", "PEREZ"): _api([mismo]),
        ("JUAN", "GOMEZ"): _api([mismo, _offender("JUAN", "GOMEZ")]),
    })
    r = nsopw.consultar({"nombre": "JUAN CARLOS PEREZ GOMEZ", "numero_documento": "123456"})
    assert pares == [("JUAN", "PEREZ"), ("JUAN", "GOMEZ")]
    # El mismo ofensor en ambas búsquedas cuenta una vez; JUAN GOMEZ (2 de 4 palabras) es referencia
    assert r["encontrados"] == 1 and r["otros_resultados"] == 1
    assert r["registros"][0]["nombre"] == "JUAN GOMEZ PEREZ" and r["registros"][0]["puntaje"] == 0.75
    assert r["registros"][0]["busqueda"] == "Nombre=JUAN Apellido=PEREZ"
    assert len(r["evidencias"]) == 2 and "nsopw_123456_" in r["evidencia"]


def test_puntaje_bajo_queda_como_referencia(monkeypatch):
    _busquedas(monkeypatch, {("JUAN", "PEREZ"): _api([_offender("JUAN", "PEREZ")])})
    r = nsopw.consultar({"nombre": "JUAN CARLOS PEREZ GOMEZ"})
    # JUAN + PEREZ = 2 de 4 palabras (0,5): no cuenta
    assert r["encontrados"] == 0 and r["otros_resultados"] == 1
    assert "error" not in r


def test_sin_resultados_es_limpio(monkeypatch):
    _busquedas(monkeypatch, {})
    r = nsopw.consultar({"nombre": "Xqzv Plumbwick"})
    assert r["encontrados"] == 0 and r["registros"] == [] and "error" not in r


def test_estados_caidos_sin_hallazgos_es_error(monkeypatch):
    _busquedas(monkeypatch, {("John", "Smith"): _api([_offender("JOHN", "DOE", aliases=["JOHN SMITH X"])],
                                                    fallidas=["NY"])})
    # Hay un registro (alias parcial) pero no cuenta → la búsqueda incompleta es error
    r = nsopw.consultar({"nombre": "John Smith"})
    assert r["encontrados"] == 0 and "registro(s) estatal(es) no respondieron" in r["error"]


def test_estados_caidos_con_hallazgos_es_advertencia(monkeypatch):
    _busquedas(monkeypatch, {("John", "Smith"): _api([_offender("JOHN", "SMITH")], fallidas=["NY", "GA"])})
    r = nsopw.consultar({"nombre": "John Smith"})
    assert r["encontrados"] == 1 and r["advertencia"] == "2 registro(s) estatal(es) no respondieron"


def test_fallo_de_la_busqueda_es_error(monkeypatch):
    _busquedas(monkeypatch, {("John", "Smith"): nsopw.NSOPWNoDisponible("El portal NSOPW no cargó: TimeoutError")})
    r = nsopw.consultar({"nombre": "John Smith"})
    assert r["error"] == "No se pudo consultar NSOPW: El portal NSOPW no cargó: TimeoutError"
    assert r["encontrados"] == 0


def test_nombre_vacio_es_error(monkeypatch):
    _busquedas(monkeypatch, {})
    assert "nombre vacío" in nsopw.consultar({"nombre": "  "})["error"]


# ── flujo del formulario con una página falsa ──
class _Locator:
    def __init__(self, pagina, sel):
        self.p, self.sel = pagina, sel

    def count(self):
        return 1

    def is_visible(self):
        return True

    def scroll_into_view_if_needed(self, timeout=None):
        pass

    def click(self, timeout=None):
        self.p.acciones.append(("click", self.sel))


class _RespApi:
    def __init__(self, status, data):
        self.status, self._data, self.url = status, data, "https://nsopw-api.ojp.gov/nsopw/v1/v1.0/search"

    def json(self):
        return self._data


class _Pagina:
    def __init__(self, api_status=200, api_data=None, status_portal=200, campos=True):
        self.api = _RespApi(api_status, api_data)
        self.status_portal, self.campos, self.acciones = status_portal, campos, []

    def goto(self, url, wait_until=None, timeout=None):
        assert url == nsopw.URL_NSOPW
        return type("R", (), {"status": self.status_portal})()

    def wait_for_timeout(self, ms):
        pass

    def wait_for_load_state(self, *a, **k):
        pass

    def locator(self, sel):
        return _Locator(self, sel)

    def fill(self, sel, valor, timeout=None):
        if not self.campos:
            raise TimeoutError(sel)
        self.acciones.append(("fill", sel, valor))

    @contextmanager
    def expect_response(self, pred, timeout=None):
        info = type("I", (), {})()
        yield info
        assert pred(type("X", (), {"url": self.api.url, "request": type("Q", (), {"method": "POST"})()})())
        info.value = self.api

    def evaluate(self, js):
        pass

    def screenshot(self, full_page=None, type=None):
        return PNG


def _con_pagina(monkeypatch, pagina):
    cerrado = []

    class _Ctx:
        def new_page(self):
            return pagina

        def close(self):
            cerrado.append(True)
    monkeypatch.setattr(nsopw.navegador, "nuevo_contexto", lambda browser, motor, **kw: _Ctx())
    return cerrado


def test_formulario_completo(monkeypatch):
    pagina = _Pagina(api_data=_api([_offender("JOHN", "SMITH")]))
    cerrado = _con_pagina(monkeypatch, pagina)
    r = nsopw.consultar_nsopw(object(), "John", "Smith")
    assert r["total"] == 1 and r["screenshot"] == PNG
    assert ("click", nsopw.SEL_BTN_TERMINOS) in pagina.acciones
    assert ("fill", nsopw.SEL_FIRSTNAME, "John") in pagina.acciones
    assert ("fill", nsopw.SEL_LASTNAME, "Smith") in pagina.acciones
    assert pagina.acciones[-1] == ("click", nsopw.SEL_BTN_SEARCH)
    assert cerrado == [True]


def test_formulario_api_con_error_http(monkeypatch):
    _con_pagina(monkeypatch, _Pagina(api_status=502))
    with pytest.raises(nsopw.NSOPWNoDisponible, match="respondió 502"):
        nsopw.consultar_nsopw(object(), "John", "Smith")


def test_portal_con_error_http(monkeypatch):
    cerrado = _con_pagina(monkeypatch, _Pagina(status_portal=503))
    with pytest.raises(nsopw.NSOPWNoDisponible, match="respondió 503"):
        nsopw.consultar_nsopw(object(), "John", "Smith")
    assert cerrado == [True]


def test_formulario_cambiado(monkeypatch):
    _con_pagina(monkeypatch, _Pagina(campos=False))
    with pytest.raises(nsopw.NSOPWNoDisponible, match="llenar el formulario"):
        nsopw.consultar_nsopw(object(), "John", "Smith")


def test_apellido_obligatorio():
    with pytest.raises(ValueError):
        nsopw.consultar_nsopw(object(), "John", " ")


def test_orden_nombre_principal_antes_que_alias(monkeypatch):
    _busquedas(monkeypatch, {("John", "Smith"): _api([
        _offender("ALONZO", "SMITH", aliases=["JOHN SMITH"]),     # exacta solo por alias
        _offender("JOHN", "SMITH", "WILLIAM", uri="u2"),          # contenida por su nombre
        _offender("JOHN", "SMITH", uri="u3"),                     # exacta por su nombre
    ])})
    r = nsopw.consultar({"nombre": "John Smith"})
    assert [x["nombre"] for x in r["registros"]] == ["JOHN SMITH", "JOHN WILLIAM SMITH", "ALONZO SMITH"]
