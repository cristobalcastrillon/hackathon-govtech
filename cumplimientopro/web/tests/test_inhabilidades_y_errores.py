"""Regresiones: BUG-03 (Inhabilidades sin depender de la IA) y BUG-16 (mensajes de error)."""
import pytest

import buscadores as b
import veredicto as vd

ipb = pytest.importorskip("inhabilidades_policia_bot")
DOC = "1000812324"  # ficticio

CERT_LIMPIO = f"""Consulta de Inhabilidades — Ley 1918 de 2018
Tipo documento: Cédula de Ciudadanía  Número: {DOC}
El ciudadano NO REGISTRA INHABILIDAD para desempeñar cargos, oficios o profesiones
que involucren una relación directa y habitual con menores de edad."""


def test_certificado_limpio_sin_ia():
    assert vd.leer(ipb.veredicto_por_texto(CERT_LIMPIO, DOC)) == vd.LIMPIO


def test_certificado_con_inhabilidad():
    texto = CERT_LIMPIO.replace("NO REGISTRA INHABILIDAD", "REGISTRA INHABILIDAD")
    assert vd.leer(ipb.veredicto_por_texto(texto, DOC)) == vd.HALLAZGO


@pytest.mark.parametrize("texto", [
    CERT_LIMPIO.replace(DOC, "99999999"),                         # otro documento
    "Términos y Condiciones. Digite el número de documento",       # formulario
    f'Documento {DOC}. Si aparece "NO REGISTRA INHABILIDAD" ...',  # frase solo citada
    "",
])
def test_texto_no_concluyente_va_a_la_ia(texto):
    assert ipb.veredicto_por_texto(texto, DOC) is None


def test_fallo_de_ia_con_captura_es_revision_manual():
    analisis = vd.formatear(vd.INDETERMINADO, f"{vd.ERROR_IA}: Error code: 400")
    r = b._finalizar_resultado("inhabilidades",
                               b._resultado_bot("Inhabilidades", analisis, "/static/screenshots/x.png"))
    assert r["estado"] == "no_consultada" and r["revision_manual"]
    assert "Error code" not in r["error"]
    assert r["registros"][0]["screenshot_url"]


def test_error_sin_prefijo_repetido():
    analisis = vd.formatear(vd.INDETERMINADO, "El portal mostró un error")
    r = b._resultado_bot("la Contraloría", analisis)
    assert r["error"] == "El portal mostró un error"
    assert not r["registros"]


def test_rama_judicial_reintenta_timeout_transitorio(monkeypatch):
    rj = pytest.importorskip("rama_judicial_bot")
    llamadas = []

    class Resp:
        status_code, text = 200, "{}"

        def json(self):
            return {"procesos": [], "paginacion": {"cantidadRegistros": 0}}

    def falso(*a, **k):
        llamadas.append(1)
        if len(llamadas) == 1:
            raise rj.requests.Timeout()
        return Resp()

    monkeypatch.setattr(rj.requests, "get", falso)
    monkeypatch.setattr(rj.time, "sleep", lambda s: None)
    assert rj._consulta_directa(rj.PROC_URL, {"pagina": "1"})["procesos"] == []
    assert len(llamadas) == 2
    assert b._TIMEOUTS_RAPIDOS["rama_judicial"] > 90
