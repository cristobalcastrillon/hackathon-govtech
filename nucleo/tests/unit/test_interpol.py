"""Pruebas sin red ni navegador de cumplimiento.fuentes.interpol."""
import json
from contextlib import contextmanager
from urllib.parse import parse_qs, urlparse

import pytest

from cumplimiento.fuentes import interpol as ip


def _notice(forename, name, eid, nac=("CO",), dob="1970/01/01"):
    return {"forename": forename, "name": name, "entity_id": eid,
            "nationalities": list(nac), "date_of_birth": dob}


class _Pagina:
    """Página falsa: evaluate(_FETCH_JS, urls) responde con `api(tipo, name, page, forename)`."""

    def __init__(self, api, fallo_goto=None):
        self.api = api
        self.fallo_goto = fallo_goto
        self.urls = []

    def goto(self, url, timeout=None, wait_until=None):
        assert url == ip.PAGE_URL
        if self.fallo_goto:
            raise self.fallo_goto

    def evaluate(self, js, urls):
        assert js == ip._FETCH_JS
        out = []
        for u in urls:
            self.urls.append(u)
            p = urlparse(u)
            q = {k: v[0] for k, v in parse_qs(p.query).items()}
            tipo = p.path.split("/notices/v1/", 1)[1]
            status, data = self.api(tipo, q.get("name"), int(q.get("page", 1)), q.get("forename"))
            out.append({"url": u, "status": status, "body": json.dumps(data) if data is not None else "x"})
        return out


@pytest.fixture
def firefox(monkeypatch):
    estado = {}

    def instalar(api, fallo_goto=None):
        pagina = _Pagina(api, fallo_goto)
        estado["pagina"] = pagina

        class _Ctx:
            def new_page(self):
                return pagina

        class _Browser:
            def new_context(self, **kw):
                estado["contexto"] = kw
                return _Ctx()

        @contextmanager
        def abrir_navegador(motor="chromium", **kw):
            estado["motor"] = motor
            yield _Browser()
        monkeypatch.setattr(ip.navegador, "abrir_navegador", abrir_navegador)
        monkeypatch.setattr(ip.time, "sleep", lambda s: None)
        return estado
    return instalar


def _resp(notices, total=None):
    return 200, {"total": len(notices) if total is None else total, "_embedded": {"notices": notices}}


# ── _coincidencia ──
B = {"JUAN", "CARLOS", "PEREZ", "GOMEZ"}


@pytest.mark.parametrize("forename, name, esperado", [
    ("JUAN CARLOS", "PEREZ GOMEZ", "exacta"),
    ("JUAN", "PEREZ", "alta"),                      # subconjunto de lo buscado
    ("JUAN CARLOS ANDRES", "PEREZ GOMEZ", "alta"),  # lo buscado está contenido
    ("JUAN ANDRES", "PEREZ RUIZ", "parcial"),       # comparte nombre y apellido, sobran otras
    ("ANDRES", "PEREZ", None),                      # sin nombre en común
    ("JUAN", "RUIZ", None),                         # sin apellido en común
    ("", "PEREZ GOMEZ", "parcial"),                 # sin nombres de pila
    ("", "PEREZ RUIZ", None),
])
def test_coincidencia(forename, name, esperado):
    assert ip._coincidencia({"forename": forename, "name": name}, B) == esperado


def test_una_palabra_reporta_todo_lo_que_la_contiene():
    assert ip._coincidencia({"forename": "ANA", "name": "PEREZ"}, {"PEREZ"}) == "alta"


def test_palabras_sin_tildes_ni_particulas():
    assert ip._palabras("José de la Peña Y Núñez") == ["JOSE", "PENA", "NUNEZ"]


def test_registro_con_url_de_ficha():
    r = ip._registro("RED", _notice("JUAN", "PEREZ", "2025/7474"), "alta")
    assert r["url"].endswith("Red-Notices/View-Red-Notices#2025-7474")
    assert r["notificacion"].startswith("Roja") and r["nacionalidad"] == "CO"


# ── consultar ──
def test_consulta_completa_filtra_parciales(firefox):
    def api(tipo, name, page, forename):
        if tipo == "red" and name == "PEREZ":
            return _resp([_notice("JUAN CARLOS", "PEREZ GOMEZ", "2020/1"),
                          _notice("JUAN ANDRES", "PEREZ RUIZ", "2020/2"),
                          _notice("MARIA", "PEREZ", "2020/3")])
        if tipo == "yellow" and name == "GOMEZ":
            return _resp([_notice("CARLOS", "GOMEZ", "2021/9", nac=())])
        return _resp([])
    estado = firefox(api)
    r = ip.consultar({"nombre": "Juan Carlos Pérez Gómez"})
    assert estado["motor"] == "firefox" and estado["contexto"] == {"locale": "es-419"}
    assert r["encontrados"] == 2 and r["homonimos_parciales"] == 1
    assert [x["coincidencia"] for x in r["registros"]] == ["exacta", "alta"]
    assert r["registros"][1]["notificacion"].startswith("Amarilla")
    # 3 categorías × 4 palabras
    assert len(estado["pagina"].urls) == 12
    assert all("resultPerPage=160" in u for u in estado["pagina"].urls)


def test_sin_coincidencias_es_limpio(firefox):
    firefox(lambda *a: _resp([]))
    assert ip.consultar({"nombre": "Nombre Inventado"}) == {
        "encontrados": 0, "registros": [], "homonimos_parciales": 0}


def test_reintenta_una_vez(firefox):
    llamadas = {"n": 0}

    def api(tipo, name, page, forename):
        llamadas["n"] += 1
        return (403, None) if llamadas["n"] <= 2 else _resp([])
    estado = firefox(api)
    r = ip.consultar({"nombre": "Ana"})
    assert "error" not in r
    assert len(estado["pagina"].urls) == 3 + 2   # 2 fallidas se repiten


def test_403_persistente_es_error(firefox):
    firefox(lambda *a: (403, None))
    r = ip.consultar({"nombre": "Juan Perez"})
    assert r["error"].startswith("No se pudo consultar Interpol")
    assert "HTTP 403" in r["error"] and r["encontrados"] == 0


def test_json_sin_total_es_error(firefox):
    firefox(lambda *a: (200, {"mensaje": "captcha"}))
    assert "no respondió" in ip.consultar({"nombre": "Juan Perez"})["error"]


def test_pagina_no_carga_es_error(firefox):
    firefox(lambda *a: _resp([]), fallo_goto=TimeoutError("45000ms"))
    assert "no cargó" in ip.consultar({"nombre": "Juan Perez"})["error"]


def test_paginacion(firefox):
    def api(tipo, name, page, forename):
        if tipo == "red" and name == "PEREZ":
            n = [_notice("JUAN", "PEREZ", f"2020/{page}")]
            return _resp(n, total=200)
        return _resp([])
    estado = firefox(api)
    r = ip.consultar({"nombre": "Juan Perez"})
    assert r["encontrados"] == 2
    assert any("name=PEREZ" in u and "page=2" in u for u in estado["pagina"].urls)


def test_apellido_muy_comun_se_refina_con_nombres(firefox):
    def api(tipo, name, page, forename):
        if tipo == "red" and name == "PEREZ":
            if forename == "JUAN":
                return _resp([_notice("JUAN", "PEREZ", "2020/77")])
            return _resp([], total=5000)
        return _resp([])
    estado = firefox(api)
    r = ip.consultar({"nombre": "Juan Perez"})
    assert r["encontrados"] == 1
    assert any("forename=JUAN" in u for u in estado["pagina"].urls)


def test_demasiados_resultados_de_una_palabra_es_error(firefox):
    firefox(lambda tipo, name, page, forename: _resp([], total=5000) if tipo == "red" else _resp([]))
    assert "demasiados resultados" in ip.consultar({"nombre": "Perez"})["error"]


def test_nombre_vacio_es_error(firefox):
    firefox(lambda *a: pytest.fail("no debe consultar"))
    assert "vacío" in ip.consultar({"nombre": "de la"})["error"]


def test_maximo_20_registros(firefox):
    firefox(lambda tipo, name, page, forename:
            _resp([_notice("ANA", "PEREZ", f"2020/{i}") for i in range(30)]) if tipo == "red" else _resp([]))
    r = ip.consultar({"nombre": "Ana Perez"})
    assert r["encontrados"] == 30 and len(r["registros"]) == 20
