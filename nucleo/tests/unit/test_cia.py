"""Pruebas sin red de cumplimiento.fuentes.cia."""
import pytest
import requests

from cumplimiento.fuentes import cia

PD = cia._PAGE_DATA


class _Resp:
    def __init__(self, status, data=None, texto=""):
        self.status_code = status
        self._data = data
        self.text = texto

    def json(self):
        if self._data is None:
            raise ValueError("no es JSON")
        return self._data


def _nodos():
    nodos = [{"country": "Colombia", "leaders": [{"name": "Gustavo PETRO Urrego"},
                                                 {"name": "Francia ELENA Marquez Mina"}, {"name": ""}]},
             {"country": "Congo, Democratic Republic of the", "leaders": [{"name": "Felix TSHISEKEDI"}]},
             {"country": "Côte d'Ivoire", "leaders": [{"name": "Alassane OUATTARA"}]},
             {"country": "Peru", "leaders": [{"name": "Juan Carlos PETRO Diaz"}]}]
    nodos += [{"country": f"Pais {i}", "leaders": [{"name": f"Lider NUMERO {i}"}]} for i in range(160)]
    return nodos


def _pagina_pais(pais, lideres, fecha="2026-11-30"):
    return {"result": {"data": {"page": {"country": pais, "date_updated": fecha, "leaders": lideres}}}}


RUTAS_OK = {
    PD + "foreign-governments/page-data.json": _Resp(200, {"staticQueryHashes": ["111", "222"]}),
    PD + "sq/d/111.json": _Resp(200, {"data": {"site": {"x": 1}}}),
    PD + "sq/d/222.json": _Resp(200, {"data": {"leaders": {"nodes": _nodos()}}}),
    PD + "foreign-governments/colombia/page-data.json": _Resp(200, _pagina_pais("Colombia", [
        {"name": "Gustavo PETRO Urrego", "title": "Pres.", "honorific": ""},
        {"name": "Francia ELENA Marquez Mina", "title": "Vice Pres.", "honorific": "Dr."},
        {"name": "VACANT", "title": "Min. of X"}])),
    PD + "foreign-governments/peru/page-data.json": _Resp(200, _pagina_pais("Peru", [
        {"name": "Juan Carlos PETRO Diaz", "title": "Min. of Finance"}])),
}


@pytest.fixture(autouse=True)
def sin_cache(monkeypatch):
    monkeypatch.setattr(cia, "_cache_paises", {})
    monkeypatch.setattr(cia, "_cache_indice", {"ts": 0.0, "nodos": None})


def _web(monkeypatch, rutas):
    pedidas = []

    def get(url, headers=None, timeout=None):
        pedidas.append(url)
        r = rutas.get(url, _Resp(404))
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(cia._session, "get", get)
    return pedidas


def test_slugify():
    assert cia._slugify("Congo, Democratic Republic of the") == "congo-democratic-republic-of-the"
    assert cia._slugify("Côte d'Ivoire") == "cote-divoire"
    assert cia._slugify("Bahamas, The") == "bahamas-the"


def test_respaldo_tiene_todos_los_paises():
    assert len(cia._SLUGS_RESPALDO) == 199 and "colombia" in cia._SLUGS_RESPALDO


def test_coincidencia_con_cargo(monkeypatch):
    pedidas = _web(monkeypatch, RUTAS_OK)
    r = cia.consultar({"nombre": "Gustavo Petro"})
    assert r["encontrados"] == 1
    reg = r["registros"][0]
    assert reg["cargo"] == "Pres." and reg["pais"] == "Colombia"
    assert reg["nombre"] == "Gustavo PETRO Urrego"
    assert reg["fecha"] == "Last updated: 2026-11-30"
    assert r["paises_buscados"] == 164 and r["paises_con_resultado"] == ["Colombia"]
    assert r["paises_fallidos"] == [] and "homónimos" in r["nota"]
    # Solo se pide el detalle del país con coincidencia
    assert sum("foreign-governments/" in u and "/page-data.json" in u and "colombia" not in u
               and u != PD + "foreign-governments/page-data.json" for u in pedidas) == 0


def test_todas_las_palabras_y_orden_libre(monkeypatch):
    _web(monkeypatch, RUTAS_OK)
    r = cia.consultar({"nombre": "petro"})
    assert r["encontrados"] == 2
    assert sorted(r["paises_con_resultado"]) == ["Colombia", "Peru"]
    assert cia.consultar({"nombre": "Urrego Gustavo Petro"})["encontrados"] == 1
    assert cia.consultar({"nombre": "Gustavo Petro Diaz"})["encontrados"] == 0


def test_honorifico_y_vacantes(monkeypatch):
    _web(monkeypatch, RUTAS_OK)
    lideres = cia.obtener_lideres_pais("colombia")
    assert [x["nombre"] for x in lideres] == ["Gustavo PETRO Urrego", "Dr. Francia ELENA Marquez Mina"]


def test_sin_coincidencias_es_limpio(monkeypatch):
    pedidas = _web(monkeypatch, RUTAS_OK)
    r = cia.consultar({"nombre": "Nombre Inventado Xyz"})
    assert r == {"encontrados": 0, "registros": [], "paises_buscados": 164,
                 "paises_con_resultado": [], "paises_fallidos": []}
    assert len(pedidas) == 3   # índice + 2 static queries, ningún país


def test_pais_con_coincidencia_que_falla_es_error(monkeypatch):
    rutas = dict(RUTAS_OK)
    rutas[PD + "foreign-governments/colombia/page-data.json"] = _Resp(503)
    _web(monkeypatch, rutas)   # el respaldo HTML también responde 404
    r = cia.consultar({"nombre": "Gustavo Petro"})
    assert "No se pudo consultar CIA" in r["error"] and "503" in r["error"]
    assert r["encontrados"] == 0


def test_falla_parcial_con_otras_coincidencias(monkeypatch):
    rutas = dict(RUTAS_OK)
    rutas[PD + "foreign-governments/peru/page-data.json"] = requests.Timeout()
    _web(monkeypatch, rutas)
    r = cia.consultar({"nombre": "Petro"})
    assert r["encontrados"] == 1 and len(r["paises_fallidos"]) == 1
    assert "Peru" in r["paises_fallidos"][0]


def test_sin_indice_barre_pais_por_pais(monkeypatch):
    rutas = {PD + f"foreign-governments/{s}/page-data.json": _Resp(200, _pagina_pais(s, [
        {"name": f"Lider {s.upper()}", "title": "Pres."}])) for s in cia._SLUGS_RESPALDO}
    rutas[PD + "foreign-governments/colombia/page-data.json"] = RUTAS_OK[
        PD + "foreign-governments/colombia/page-data.json"]
    pedidas = _web(monkeypatch, rutas)   # el índice responde 404
    r = cia.consultar({"nombre": "Gustavo Petro Urrego"})
    assert r["encontrados"] == 1 and r["paises_buscados"] == 199
    assert r["registros"][0]["cargo"] == "Pres."
    assert len(pedidas) == 1 + 199


def test_sin_indice_y_paises_caidos_es_error(monkeypatch):
    _web(monkeypatch, {})
    r = cia.consultar({"nombre": "Gustavo Petro"})
    assert "error" in r and r["encontrados"] == 0


def test_respaldo_html(monkeypatch):
    html = """<html><body><nav>World Leaders – Foreign Governments – Directory of officials</nav>
      <p>Last Updated: 2026-11-30</p>
      <div class="leader-info">Pres.Gustavo PETRO Urrego</div>
      <div class="leader-info">VACANT</div></body></html>"""
    _web(monkeypatch, {cia.BASE_URL + "colombia/": _Resp(200, texto=html)})
    lideres = cia.obtener_lideres_pais("colombia")
    assert len(lideres) == 1
    assert "PETRO" in lideres[0]["nombre"] and lideres[0]["fecha"] == "Last Updated: 2026-11-30"


def test_json_no_valido(monkeypatch):
    _web(monkeypatch, {PD + "foreign-governments/colombia/page-data.json": _Resp(200, None)})
    with pytest.raises(cia.CIANoDisponible, match="no es JSON"):
        cia.obtener_lideres_pais("colombia")


def test_nombre_vacio_es_error(monkeypatch):
    _web(monkeypatch, RUTAS_OK)
    assert "vacío" in cia.consultar({"nombre": "  "})["error"]
