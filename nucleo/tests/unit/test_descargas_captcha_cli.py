"""Validación de descargas (sin red), cliente 2Captcha simulado y línea de comandos."""
import io
import json
import zipfile

import pytest

from cumplimiento import captcha
from cumplimiento.descargas import bid, dian, fsf, ofac, onu


class Resp:
    def __init__(self, status=200, content=b"", data=None, headers=None):
        self.status_code, self.content, self._data, self.headers = status, content, data, headers or {}
        self.text = content.decode("latin-1") if isinstance(content, bytes) else str(content)

    def json(self):
        return self._data


def _sdn(n):
    return "\n".join(f'{i},"PERSONA {i}","individual","X"' + ',"-0-"' * 8 for i in range(1, n + 1)).encode("latin-1")


# ── OFAC ──
def test_ofac_valida_y_escribe(datos_tmp, monkeypatch):
    monkeypatch.setattr(ofac.requests, "get", lambda url, timeout: Resp(content=_sdn(15000)))
    assert ofac.descargar_archivo("SDN.CSV")
    assert (datos_tmp / "listas" / "ofac" / "SDN.CSV").exists()


def test_ofac_rechaza_html_y_pocas_filas(datos_tmp):
    with pytest.raises(ValueError, match="HTML"):
        ofac.validar("SDN.CSV", b"<!DOCTYPE html><html>")
    with pytest.raises(ValueError, match="mínimo"):
        ofac.validar("SDN.CSV", _sdn(10))


def test_ofac_rechaza_caida_grande(datos_tmp):
    d = datos_tmp / "listas" / "ofac"
    d.mkdir(parents=True)
    (d / "SDN.CSV").write_bytes(_sdn(20000))
    with pytest.raises(ValueError, match="caída"):
        ofac.validar("SDN.CSV", _sdn(15000))


def test_ofac_falla_conserva_anterior(datos_tmp, monkeypatch):
    d = datos_tmp / "listas" / "ofac"
    d.mkdir(parents=True)
    (d / "SDN.CSV").write_bytes(b"anterior")
    monkeypatch.setattr(ofac.requests, "get", lambda url, timeout: Resp(status=503))
    assert ofac.descargar_archivo("SDN.CSV") is False
    assert (d / "SDN.CSV").read_bytes() == b"anterior"


# ── ONU ──
def _onu_xml(ind, ent):
    return ("<CONSOLIDATED_LIST><INDIVIDUALS>" + "<INDIVIDUAL><FIRST_NAME>A</FIRST_NAME></INDIVIDUAL>" * ind +
            "</INDIVIDUALS><ENTITIES>" + "<ENTITY><FIRST_NAME>E</FIRST_NAME></ENTITY>" * ent +
            "</ENTITIES></CONSOLIDATED_LIST>").encode()


def test_onu(datos_tmp, monkeypatch):
    with pytest.raises(ValueError, match="mínimo"):
        onu.validar(_onu_xml(10, 10))
    with pytest.raises(ValueError, match="mal formado"):
        onu.validar(b"<CONSOLIDATED_LIST>")
    monkeypatch.setattr(onu.requests, "get", lambda url, timeout: Resp(content=_onu_xml(600, 120)))
    assert onu.descargar() and onu.ruta_xml().exists()


# ── BID ──
def test_bid(datos_tmp, monkeypatch):
    filas = "Title,Entity,Country,From,To\n" + "".join(f"Firma {i},Firm,PE,2020,2025\n" for i in range(600))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("datos/" + bid.CSV_PRINCIPAL, filas)
    monkeypatch.setattr(bid.requests, "get", lambda *a, **k: Resp(content=buf.getvalue()))
    assert bid.descargar()
    assert (datos_tmp / "listas" / "bid" / bid.CSV_PRINCIPAL).exists()
    monkeypatch.setattr(bid.requests, "get", lambda *a, **k: Resp(content=b"no es zip"))
    assert bid.descargar() is False


# ── FSF ──
def test_fsf_contar_y_nombre():
    csv = "Date_file;Entity_logical_id;Naal_wholename\n" + "".join(f"10/12/2026;{i // 2};N{i}\n" for i in range(10))
    assert fsf.contar(csv.encode()) == (10, 5, "10/12/2026")
    with pytest.raises(ValueError, match="columna"):
        fsf.contar(b"a;b\n1;2\n")
    assert fsf.nombre_destino('attachment; filename="20261210-FULL-1_0.csv"', "") == "20261210-FULL-1_0.csv"
    assert fsf.nombre_destino("", "10/12/2026") == "20261210-FULL.csv"


# ── DIAN ──
def test_dian_validar_filas():
    fila = {"NIT": "900", "NOMBRE O RAZON SOCIAL": "X"}
    assert len(dian.validar_filas([fila] * 10, 10, minimo=5)) == 10
    with pytest.raises(ValueError, match="mínimo"):
        dian.validar_filas([fila] * 3, 3, minimo=5)
    with pytest.raises(ValueError, match="texto del PDF"):
        dian.validar_filas([fila] * 10, 20, minimo=5)
    assert dian.fecha_de_url("https://x/Proveedores-Ficticios-20-11-2026.pdf").isoformat() == "2026-11-20"
    assert dian.fecha_de_url("https://x/Proveedores-Ficticios-20112026.pdf").isoformat() == "2026-11-20"


def test_dian_busca_fecha_mas_reciente(monkeypatch):
    from datetime import date
    existentes = {"https://www.dian.gov.co/Proveedores_Ficticios/Proveedores-Ficticios-20112026.pdf",
                  "https://www.dian.gov.co/Proveedores_Ficticios/Proveedores-Ficticios-01-10-2026.pdf"}
    monkeypatch.setattr(dian, "_existe", lambda url, s: url in existentes)
    url, d = dian.buscar_pdf_por_patron_url(dias_atras=60, hoy=date(2026, 12, 12))
    assert d == date(2026, 11, 20) and url.endswith("20112026.pdf")


# ── 2Captcha ──
def test_captcha_sin_clave(sin_claves):
    assert not captcha.disponible()
    with pytest.raises(captcha.CaptchaError, match="no está configurada"):
        captcha.solicitar({"method": "base64"})


def test_captcha_flujo(monkeypatch):
    monkeypatch.setenv("TWOCAPTCHA_API_KEY", "k")
    monkeypatch.setattr(captcha, "POLL_INTERVALO", 0)
    polls = iter([{"status": 0, "request": "CAPCHA_NOT_READY"}, {"status": 1, "request": "TOKEN123"}])
    monkeypatch.setattr(captcha.requests, "post", lambda *a, **k: Resp(data={"status": 1, "request": "77"}))
    monkeypatch.setattr(captcha.requests, "get", lambda *a, **k: Resp(data=next(polls)))
    assert captcha.solicitar({"method": "userrecaptcha"}) == "TOKEN123"


def test_captcha_clave_mala_no_reintenta(monkeypatch):
    monkeypatch.setenv("TWOCAPTCHA_API_KEY", "k")
    llamadas = []

    def post(*a, **k):
        llamadas.append(1)
        return Resp(data={"status": 0, "request": "ERROR_WRONG_USER_KEY"})
    monkeypatch.setattr(captcha.requests, "post", post)
    with pytest.raises(captcha.CaptchaError, match="WRONG_USER_KEY"):
        captcha.solicitar({"method": "base64"})
    assert len(llamadas) == 1


# ── CLI ──
def test_cli_fuentes(capsys):
    from cumplimiento.__main__ import main
    assert main(["fuentes"]) == 0
    out = capsys.readouterr().out
    assert "ofac" in out and "procuraduria" in out and "europol" not in out


def test_cli_consultar_json(datos_tmp, sin_claves, tmp_path, capsys):
    from cumplimiento.__main__ import main
    salida = tmp_path / "inf.json"
    assert main(["consultar", "--nombre", "Juan Perez", "--fuentes", "ofac,europol", "--json", str(salida),
                 "--silencioso"]) == 0
    inf = json.loads(salida.read_text(encoding="utf-8"))
    estados = {r["fuente"]: r["estado"] for r in inf["resultados"]}
    assert estados == {"ofac": "no_consultada", "europol": "omitida"}  # lista no descargada = no consultada
    assert "NO CONCLUYENTE" in capsys.readouterr().out


def test_cli_errores(capsys):
    from cumplimiento.__main__ import main
    with pytest.raises(SystemExit):
        main(["consultar", "--nombre", "x", "--fuentes", "inventada"])
    assert main(["consultar", "--nombre", "x", "--documento", "1", "--fuentes", "ofac"]) == 2


def test_representante_cli():
    from cumplimiento.__main__ import _representante
    assert _representante("Ana Gómez;52123456;Gerente;15/03/2001") == {
        "nombre": "Ana Gómez", "cedula": "52123456", "cargo": "Gerente", "fecha_expedicion": "15/03/2001"}
