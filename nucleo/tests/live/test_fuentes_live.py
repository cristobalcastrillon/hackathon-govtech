"""
Pruebas EN VIVO: consultas reales a cada fuente por internet.

    python -m pytest -m live -v

Para cada fuente por nombre se consulta un nombre que DEBE aparecer y uno inventado
que NO debe aparecer; "funciona" = la consulta se completa y da el estado esperado.

Los portales por documento con CAPTCHA necesitan claves (TWOCAPTCHA_API_KEY, OPENAI_API_KEY,
BDME_USUARIO/BDME_PASSWORD) y los datos de una persona real que consiente la consulta:
CUMPLI_PRUEBA_NOMBRE, CUMPLI_PRUEBA_CEDULA, CUMPLI_PRUEBA_FECHA_EXP (DD/MM/AAAA).
Sin ellos esas consultas se omiten; igualmente se comprueba que cada portal carga y
tiene el formulario que usa el bot.
"""
import glob
import os
import xml.etree.ElementTree as ET

import pytest

from cumplimiento import config, motor
from cumplimiento.texto import limpiar_datos

pytestmark = pytest.mark.live

INVENTADO = "Zxqvort Plumbeck Yanduri"


def _primero_onu():
    raiz = ET.parse(config.dir_lista("onu") / "consolidated_onu.xml").getroot()
    n = next(raiz.iter("INDIVIDUAL"))
    return " ".join((n.findtext(t) or "") for t in ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME")).strip()


def _primero_bid():
    import pandas as pd
    return pd.read_csv(config.dir_lista("bid") / "sanctioned_firms_individuals_dataset.csv", dtype=str)["Title"].dropna().iloc[0]


def _primero_dian():
    import pandas as pd
    df = pd.read_excel(sorted(glob.glob(str(config.dir_lista("dian") / "*.xlsx")))[-1], dtype=str)
    return df[df["ESTADO"] == "VIGENTE"]["NOMBRE O RAZON SOCIAL"].iloc[0]


# fuente -> (nombre que debe aparecer, estado esperado)
POSITIVOS = {
    "ofac": ("Nicolas Maduro Moros", "coincidencia"),
    "onu": (_primero_onu, "coincidencia"),
    "bid": (_primero_bid, "coincidencia"),
    "fsf": ("Diosdado Cabello Rondon", "coincidencia"),
    "dian": (_primero_dian, "coincidencia"),
    "bm": ("CASS CONSTRUCTORES S.A.S.", "coincidencia"),
    "pep": ("Gustavo Petro Urrego", "coincidencia_nombre"),
    "cia": ("Abelardo de la Espriella", "coincidencia_nombre"),
    "icij": ("Ian Cameron", "coincidencia_nombre"),
    "rama_judicial": ("Ernesto Samper Pizano", "coincidencia_nombre"),
    "interpol": ("Nicolas Rodriguez Bautista", "coincidencia"),
    "nsopw": ("John Smith", "coincidencia_nombre"),
}

LISTAS_LOCALES = {"ofac", "onu", "bid", "fsf", "dian", "icij"}


def _requiere_lista(fuente):
    if fuente in LISTAS_LOCALES:
        d = config.dir_lista(fuente)
        if not d.exists() or not any(d.iterdir()):
            pytest.skip(f"lista {fuente} no descargada: python -m cumplimiento descargar {fuente}")


def _consultar(fuente, datos):
    return motor.consultar_fuente(fuente, limpiar_datos(datos), usar_cache=False)


@pytest.mark.parametrize("fuente", list(POSITIVOS))
def test_positivo(fuente):
    _requiere_lista(fuente)
    nombre, esperado = POSITIVOS[fuente]
    nombre = nombre() if callable(nombre) else nombre
    r = _consultar(fuente, {"nombre": nombre})
    assert r["estado"] == esperado, f"{fuente} con «{nombre}»: {r['estado']} — {r.get('error', '')}"
    assert r["encontrados"] >= 1 and r["registros"]


@pytest.mark.parametrize("fuente", list(POSITIVOS))
def test_negativo(fuente):
    _requiere_lista(fuente)
    r = _consultar(fuente, {"nombre": INVENTADO})
    if fuente == "nsopw" and r["estado"] == "no_consultada" and "no respondieron" in r.get("error", ""):
        pytest.xfail(f"NSOPW no puede confirmar 'limpio' mientras haya registros estatales caídos: {r['error']}")
    assert r["estado"] == "limpio", f"{fuente}: {r['estado']} — {r.get('error', '')}"


def test_busqueda_por_documento_en_listas():
    """OFAC trae cédulas venezolanas en las observaciones: se encuentra por número."""
    r = _consultar("ofac", {"nombre": "Persona Distinta", "numero_documento": "5892464"})
    assert r["estado"] == "coincidencia"
    assert any(x.get("coincide_por") == "número de documento" for x in r["registros"])


def test_rama_judicial_demasiados_resultados_no_es_limpio():
    r = _consultar("rama_judicial", {"nombre": "Gustavo Petro Urrego"})
    assert r["estado"] in ("no_consultada", "coincidencia_nombre")
    if r["estado"] == "no_consultada":
        assert r.get("requiere_mas_datos") is True


def test_flujo_completo_sin_captcha():
    """Persona en todas las fuentes que no necesitan claves, con resumen."""
    from cumplimiento.fuentes import SIN_CAPTCHA
    inf = motor.consultar({"nombre": "Nicolas Maduro Moros"}, fuentes=SIN_CAPTCHA, usar_cache=False)
    est = {r["fuente"]: r["estado"] for r in inf["resultados"]}
    assert est["ofac"] == "coincidencia"
    assert inf["nivel_riesgo"] in ("ALTO", "MUY ALTO")
    assert "Sin alertas" not in inf["resumen"]


def test_flujo_empresa():
    inf = motor.consultar_empresa({"nombre": "CASS CONSTRUCTORES S.A.S."},
                                  [{"nombre": INVENTADO, "cedula": "1234567890"}],
                                  fuentes=["ofac", "bm", "pep", "policia"], usar_cache=False)
    emp = {r["fuente"]: r["estado"] for r in inf["empresa_resultados"]}
    assert emp == {"ofac": "limpio", "bm": "coincidencia"}       # pep y policía no aplican a empresas
    rep = {r["fuente"]: r["estado"] for r in inf["representantes"][0]["resultados"]}
    assert rep["ofac"] == "limpio" and rep["bm"] == "limpio" and rep["pep"] == "limpio"
    assert rep["policia"] in ("no_consultada", "limpio")         # sin 2Captcha: no consultada


# ── Portales por documento con CAPTCHA ──────────────────────────────
CLAVES_FUENTE = {
    "contraloria": ["TWOCAPTCHA_API_KEY"],
    "policia": ["TWOCAPTCHA_API_KEY"],
    "procuraduria": ["TWOCAPTCHA_API_KEY"],
    "registraduria": ["TWOCAPTCHA_API_KEY"],
    "inhabilidades": ["TWOCAPTCHA_API_KEY", "OPENAI_API_KEY"],
    "bdme": ["TWOCAPTCHA_API_KEY", "OPENAI_API_KEY", "BDME_USUARIO", "BDME_PASSWORD"],
}


@pytest.mark.parametrize("fuente", list(CLAVES_FUENTE))
def test_portal_captcha_consulta_completa(fuente):
    faltan = [c for c in CLAVES_FUENTE[fuente] if not config.clave(c)]
    faltan += [v for v in ("CUMPLI_PRUEBA_CEDULA", "CUMPLI_PRUEBA_FECHA_EXP") if not os.environ.get(v)]
    if faltan:
        pytest.skip("faltan " + ", ".join(faltan))
    r = _consultar(fuente, {"nombre": os.environ.get("CUMPLI_PRUEBA_NOMBRE", "Persona de prueba"),
                            "tipo_documento": "CC", "numero_documento": os.environ["CUMPLI_PRUEBA_CEDULA"],
                            "fecha_expedicion": os.environ["CUMPLI_PRUEBA_FECHA_EXP"]})
    assert r["estado"] in ("limpio", "coincidencia"), f"{fuente}: {r['estado']} — {r.get('error', '')}"
    assert r.get("detalle")


@pytest.mark.parametrize("fuente", list(CLAVES_FUENTE))
def test_portal_captcha_sin_claves_no_es_limpio(fuente, sin_claves):
    r = _consultar(fuente, {"nombre": "X", "tipo_documento": "CC", "numero_documento": "1234567890",
                            "fecha_expedicion": "01/01/2010"})
    assert r["estado"] == "no_consultada" and "no configurada" in r["error"]


# (fuente, motor, url, iframe o None, selectores que el bot necesita)
PORTALES = [
    ("contraloria", "chromium", "https://cfiscal.contraloria.gov.co/certificados/certificadopersonanatural.aspx",
     None, ["#ddlTipoDocumento", "#txtNumeroDocumento", "#btnBuscar", "iframe[src*='recaptcha']"]),
    ("policia", "chromium", "https://antecedentes.policia.gov.co:7005/WebJudicial/antecedentes.xhtml",
     None, ["label[for='aceptaOption:0']", "#continuarBtn"]),
    ("inhabilidades", "chromium", "https://inhabilidades.policia.gov.co:8080/",
     None, ["#tipo", "#nuip", "#fechaExpNuip", "#cbCondiciones"]),
    ("registraduria", "firefox", "https://certvigenciacedula.registraduria.gov.co/Datos.aspx",
     None, ["#ContentPlaceHolder1_TextBox1", "#ContentPlaceHolder1_DropDownList1", "#ContentPlaceHolder1_Button1"]),
    ("procuraduria", "chromium", "https://www.procuraduria.gov.co/Pages/Generacion-de-antecedentes.aspx",
     "iframe.embed-responsive-item", ["#ddlTipoID"]),
    ("bdme", "chromium", "https://eris.contaduria.gov.co/BDME/", None, ["text=Consultas al Boletín"]),
]


@pytest.mark.parametrize("fuente,motor_nav,url,iframe,selectores", PORTALES, ids=[p[0] for p in PORTALES])
def test_portal_carga_y_tiene_formulario(fuente, motor_nav, url, iframe, selectores):
    from cumplimiento import navegador
    with navegador.abrir_pagina(motor_nav) as page:
        page.goto(url, timeout=90000, wait_until="domcontentloaded")
        raiz = page.frame_locator(iframe) if iframe else page
        for sel in selectores:
            raiz.locator(sel).first.wait_for(state="attached", timeout=60000)
