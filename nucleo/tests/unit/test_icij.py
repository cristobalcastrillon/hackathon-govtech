"""Pruebas de la fuente ICIJ con CSV pequeños (mismas columnas que Offshore Leaks)."""
import csv
import io
import os
import zipfile

import pytest

from cumplimiento.fuentes import icij

CAB_OFFICERS = ["node_id", "name", "countries", "country_codes", "sourceID", "valid_until", "note"]
CAB_ENTITIES = ["node_id", "name", "original_name", "former_name", "jurisdiction", "jurisdiction_description",
                "company_type", "address", "internal_id", "incorporation_date", "inactivation_date",
                "struck_off_date", "dorm_date", "status", "service_provider", "ibcRUC", "country_codes",
                "countries", "sourceID", "valid_until", "note"]
CAB_ADDRESSES = ["node_id", "address", "name", "countries", "country_codes", "sourceID", "valid_until", "note"]
CAB_REL = ["node_id_start", "node_id_end", "rel_type", "link", "status", "start_date", "end_date", "sourceID"]

OFFICERS = [
    {"node_id": 12000001, "name": "JUAN CARLOS PÉREZ GÓMEZ", "countries": "Colombia", "country_codes": "COL",
     "sourceID": "Panama Papers"},
    {"node_id": 12000002, "name": "Pérez, Juan", "countries": "Panama", "country_codes": "PAN",
     "sourceID": "Pandora Papers"},
    {"node_id": 12000003, "name": "MARIA LOPEZ", "countries": "Colombia", "country_codes": "COL",
     "sourceID": "Paradise Papers"},
    {"node_id": 12000004, "name": "ACME HOLDINGS LIMITED", "countries": "Bahamas", "country_codes": "BHS",
     "sourceID": "Bahamas Leaks"},
    {"node_id": 12000005, "name": "JUANITA PEREZ", "countries": "Mexico", "country_codes": "MEX",
     "sourceID": "Panama Papers"},
]
ENTITIES = [
    {"node_id": 10000001, "name": "OFFSHORE UNO LTD.", "original_name": "OFFSHORE UNO LTD.",
     "jurisdiction": "BVI", "jurisdiction_description": "British Virgin Islands", "company_type": "Business Company",
     "incorporation_date": "01-JAN-2005", "struck_off_date": "02-FEB-2010", "status": "Defaulted",
     "countries": "Colombia", "sourceID": "Panama Papers"},
    {"node_id": 10000002, "name": "ACME TRUST", "original_name": "ACME TRUST S.A.", "jurisdiction": "PAN",
     "jurisdiction_description": "", "status": "Active", "countries": "Panama", "sourceID": "Pandora Papers"},
]
ADDRESSES = [
    {"node_id": 24000001, "address": "CALLE 1, CIUDAD DE PANAMA", "countries": "Panama", "country_codes": "PAN"},
    {"node_id": 24000002, "address": "", "name": "AVENIDA 2, BOGOTA", "countries": "Colombia",
     "country_codes": "COL"},
]
RELACIONES = [
    {"node_id_start": 12000001, "node_id_end": 10000001, "rel_type": "officer_of", "link": "shareholder of",
     "start_date": "01-JAN-2005", "sourceID": "Panama Papers"},
    # duplicada: no debe contar dos veces
    {"node_id_start": 12000001, "node_id_end": 10000001, "rel_type": "officer_of", "link": "shareholder of",
     "start_date": "01-JAN-2005", "sourceID": "Panama Papers"},
    # entidad → officer: se invierte
    {"node_id_start": 10000002, "node_id_end": 12000002, "rel_type": "officer_of", "link": "beneficiary of",
     "sourceID": "Pandora Papers"},
    {"node_id_start": 10000001, "node_id_end": 24000001, "rel_type": "registered_address",
     "link": "registered address", "sourceID": "Panama Papers"},
    {"node_id_start": 12000003, "node_id_end": 24000002, "rel_type": "registered_address",
     "link": "registered address", "sourceID": "Paradise Papers"},
    {"node_id_start": 12000004, "node_id_end": 10000002, "rel_type": "officer_of", "link": "director of",
     "sourceID": "Bahamas Leaks"},
]


def _csv(cabecera, filas) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cabecera, lineterminator="\n")
    w.writeheader()
    for f in filas:
        w.writerow({k: f.get(k, "") for k in cabecera})
    return buf.getvalue()


def _contenidos():
    return {
        "nodes-officers.csv": _csv(CAB_OFFICERS, OFFICERS),
        "nodes-entities.csv": _csv(CAB_ENTITIES, ENTITIES),
        "nodes-addresses.csv": _csv(CAB_ADDRESSES, ADDRESSES),
        "relationships.csv": _csv(CAB_REL, RELACIONES),
    }


@pytest.fixture
def datos_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CUMPLI_DATOS", str(tmp_path))
    monkeypatch.setattr(icij, "_MIN_OFFICERS", 0)
    monkeypatch.setattr(icij, "_MIN_ENTITIES", 0)
    icij.descargar_de_memoria()
    yield tmp_path
    icij.descargar_de_memoria()


@pytest.fixture
def base(datos_dir):
    carpeta = datos_dir / "listas" / "icij"
    carpeta.mkdir(parents=True)
    for nombre, texto in _contenidos().items():
        (carpeta / nombre).write_text(texto, encoding="utf-8")
    return carpeta


# ── Sin datos / entradas inválidas ──────────────────────────────────
def test_sin_descargar_devuelve_error(datos_dir):
    r = icij.consultar({"nombre": "Juan Perez"})
    assert r["encontrados"] == 0
    assert r["error"].startswith("Base ICIJ no descargada")
    assert not icij.datos_disponibles()
    assert icij.estado()["cargado"] is False


@pytest.mark.parametrize("nombre", ["", "   ", "de la", "y"])
def test_nombre_sin_palabras_significativas(base, nombre):
    r = icij.consultar({"nombre": nombre})
    assert r["encontrados"] == 0 and "error" in r


def test_base_incompleta_es_error(base, monkeypatch):
    monkeypatch.setattr(icij, "_MIN_OFFICERS", 1000)
    r = icij.consultar({"nombre": "Juan Perez"})
    assert r["encontrados"] == 0
    assert "incompleta" in r["error"]


# ── Búsqueda ────────────────────────────────────────────────────────
def test_consulta_con_coincidencias(base):
    r = icij.consultar({"nombre": "Juan Pérez"})
    assert "error" not in r
    assert r["personas"] == 2           # JUANITA PEREZ no coincide (token completo)
    assert r["encontrados"] == 2        # un vínculo por persona (la relación duplicada no cuenta)
    assert r["solo_nombre"] is True
    regs = r["registros"]
    # primero la coincidencia exacta ("Pérez, Juan"), luego la que tiene palabras de más
    assert regs[0]["persona_nombre"] == "Pérez, Juan"
    assert regs[0]["empresa_nombre"] == "ACME TRUST"           # relación entidad → officer invertida
    assert regs[0]["relacion_link"] == "beneficiary of"
    assert regs[0]["empresa_jurisdiccion"] == "PAN"            # sin descripción usa el código
    assert regs[0]["empresa_nombre_original"] == "ACME TRUST S.A."
    assert regs[1]["persona_nombre"] == "JUAN CARLOS PÉREZ GÓMEZ"
    assert regs[1]["empresa_nombre"] == "OFFSHORE UNO LTD."
    assert regs[1]["empresa_nombre_original"] == "N/D"         # igual al nombre: no se duplica
    assert regs[1]["empresa_jurisdiccion"] == "British Virgin Islands"
    assert regs[1]["empresa_fecha_baja"] == "02-FEB-2010"
    assert regs[1]["direccion_texto"] == "CALLE 1, CIUDAD DE PANAMA"
    assert regs[1]["persona_fuente"] == "Panama Papers"


def test_orden_de_palabras_y_tildes_no_importan(base):
    a = icij.consultar({"nombre": "gomez perez juan carlos"})
    b = icij.consultar({"nombre": "JUAN CARLOS PEREZ GOMEZ"})
    assert a["encontrados"] == b["encontrados"] == 1
    assert a["registros"][0]["persona_nombre"] == "JUAN CARLOS PÉREZ GÓMEZ"


def test_sin_coincidencias_es_limpio(base):
    r = icij.consultar({"nombre": "Pedro Infante"})
    assert r == {"encontrados": 0, "registros": [], "personas": 0}


def test_officer_sin_empresa_es_hallazgo(base):
    r = icij.consultar({"nombre": "Maria Lopez"})
    assert r["encontrados"] == 1
    reg = r["registros"][0]
    assert reg["empresa_nombre"] == "N/D"
    assert reg["relacion_link"] == "Figura en la base ICIJ sin empresa vinculada registrada"
    assert reg["direccion_texto"] == "AVENIDA 2, BOGOTA"     # dirección propia del officer
    assert reg["empresa_fuente"] == "Paradise Papers"


def test_empresa_ignora_forma_societaria_en_consulta(base):
    r = icij.consultar({"nombre": "ACME HOLDINGS S.A.S."})
    assert r["encontrados"] == 1
    assert r["registros"][0]["persona_nombre"] == "ACME HOLDINGS LIMITED"
    assert r["registros"][0]["relacion_link"] == "director of"


def test_limite_de_personas(base, monkeypatch):
    monkeypatch.setattr(icij, "MAX_OFFICERS", 1)
    r = icij.consultar({"nombre": "Juan Perez"})
    assert r["personas"] == 2 and r["encontrados"] == 1
    assert "primeras 1" in r["nota"]


def test_buscar_officers_y_construir_resultados(base):
    icij.cargar_datos()
    offs = icij.buscar_officers("perez juan")
    assert [o["node_id"] for o in offs] == ["12000002", "12000001"]
    assert icij.buscar_officers("perez juan", limite=1)[0]["name"] == "Pérez, Juan"
    assert icij.buscar_officers("Zzzz Inexistente") == []
    with pytest.raises(ValueError):
        icij.buscar_officers("de los")
    with pytest.raises(ValueError):
        icij.construir_resultados({"name": "X", "node_id": ""})
    vinculos = icij.construir_resultados(offs[1], max_vinculos=0)
    assert vinculos[0]["empresa_nombre"] == "N/D"   # acotado: nunca vacío


# ── Carga, recarga y estado ────────────────────────────────────────
def test_estado_y_recarga(base):
    assert icij.necesita_recarga()
    icij.cargar_datos()
    est = icij.estado()
    assert est["cargado"] and est["descargada"]
    assert est["officers"] == 5 and est["entidades"] == 2 and est["direcciones"] == 2
    assert est["officers_con_relacion"] == 4
    assert not icij.necesita_recarga()
    antes = icij._datos
    icij.cargar_datos()
    assert icij._datos is antes                      # sin cambios no recarga
    f = base / "nodes-officers.csv"
    f.write_text(f.read_text(encoding="utf-8") + "12000006,NUEVO OFFICER,,,,,\n", encoding="utf-8")
    st = f.stat()
    os.utime(f, (st.st_atime, st.st_mtime + 60))
    assert icij.necesita_recarga()
    r = icij.consultar({"nombre": "Nuevo Officer"})  # la consulta recarga los CSV actualizados
    assert r["encontrados"] == 1 and icij._datos is not antes
    assert not icij.necesita_recarga()
    icij.cargar_datos(forzar=True)
    assert icij.estado()["officers"] == 6


def test_falla_de_recarga_conserva_datos(base):
    icij.cargar_datos()
    (base / "relationships.csv").unlink()
    with pytest.raises(FileNotFoundError):
        icij.cargar_datos(forzar=True)
    # la instantánea anterior sigue sirviendo
    assert icij.consultar({"nombre": "Juan Perez"})["encontrados"] == 2


# ── Descarga ────────────────────────────────────────────────────────
class _Resp:
    def __init__(self, contenido=b"", headers=None):
        self.contenido = contenido
        self.headers = headers or {}

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self.contenido), chunk_size):
            yield self.contenido[i:i + chunk_size]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _zip(archivos: dict, prefijo: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for nombre, texto in archivos.items():
            z.writestr(prefijo + nombre, texto)
        z.writestr(prefijo + "nodes-intermediaries.csv", "node_id,name\n1,X\n")
    return buf.getvalue()


def _simular_red(monkeypatch, contenido: bytes):
    import requests
    llamadas = []
    monkeypatch.setattr(requests, "head", lambda url, **kw: llamadas.append(("HEAD", url)) or _Resp(
        headers={"content-length": str(len(contenido)), "last-modified": "Mon, 07 Dec 2026 15:10:55 GMT"}))
    monkeypatch.setattr(requests, "get", lambda url, **kw: llamadas.append(("GET", url)) or _Resp(contenido))
    return llamadas


def test_descarga_extrae_solo_los_csv_usados(datos_dir, monkeypatch):
    llamadas = _simular_red(monkeypatch, _zip(_contenidos(), prefijo="full-oldb/"))
    r = icij.descargar_icij()
    carpeta = datos_dir / "listas" / "icij"
    assert [m for m, _ in llamadas] == ["HEAD", "GET"]
    assert sorted(p.name for p in carpeta.iterdir()) == sorted(
        ["descarga.json", "nodes-addresses.csv", "nodes-entities.csv", "nodes-officers.csv", "relationships.csv"])
    assert r["publicado"].startswith("Mon, 07 Dec 2026")
    assert set(r["archivos"]) == set(icij.ARCHIVOS.values())
    assert icij.estado()["descarga"]["zip_bytes"] == r["zip_bytes"]
    assert icij.consultar({"nombre": "Juan Perez"})["encontrados"] == 2


def test_descarga_sin_espacio_no_descarga(datos_dir, monkeypatch):
    llamadas = _simular_red(monkeypatch, _zip(_contenidos()))
    monkeypatch.setattr(icij, "_libre", lambda carpeta: 10)
    with pytest.raises(RuntimeError, match="Espacio insuficiente"):
        icij.descargar_icij()
    assert [m for m, _ in llamadas] == ["HEAD"]


def test_descarga_invalida_conserva_los_anteriores(base, monkeypatch):
    archivos = _contenidos()
    del archivos["relationships.csv"]
    _simular_red(monkeypatch, _zip(archivos))
    antes = (base / "nodes-officers.csv").read_bytes()
    with pytest.raises(RuntimeError, match="relationships.csv"):
        icij.descargar_icij()
    assert (base / "nodes-officers.csv").read_bytes() == antes
    assert sorted(p.name for p in base.iterdir()) == sorted(icij.ARCHIVOS.values())


def test_descarga_valida_columnas(base, monkeypatch):
    archivos = _contenidos()
    archivos["nodes-officers.csv"] = "node_id,nombre\n1,X\n"
    _simular_red(monkeypatch, _zip(archivos))
    with pytest.raises(RuntimeError, match="faltan columnas"):
        icij.descargar_icij()
    assert "name" in (base / "nodes-officers.csv").read_text(encoding="utf-8").splitlines()[0]
    assert not list(base.glob("*.nuevo")) and not list(base.glob("*.zip*"))
