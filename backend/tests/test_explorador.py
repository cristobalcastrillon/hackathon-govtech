"""Explorador de la cadena (Nación): solo consulta, sin datos de personas, y cada documento abierto deja rastro."""

import sqlite3

import pytest

from backend.services import explorador as ex
from backend.services.cupos_libro import ErrorCupo
from backend.tests.test_ejecucion import ALCALDIA, AUDITOR, EMPRESA, NIT, _con_postulaciones

HUELLA = "a" * 64


def test_que_es_lo_que_se_busca():
    assert ex.que_es("#120") == ("evento", "120") and ex.que_es("7") == ("evento", "7")
    assert ex.que_es("900.111.222-7") == ("proveedor", "9001112227")
    assert ex.que_es("c-12") == ("contrato", "C-0012") and ex.que_es("C-0001") == ("contrato", "C-0001")
    assert ex.que_es("D80ED1E374D4") == ("hash", "d80ed1e374d4")
    assert ex.que_es("ab" * 48) == ("cufe", "ab" * 48)
    assert ex.que_es("CO1.REQ.31") == ("proceso", "CO1.REQ.31")
    assert ex.que_es("") is None and ex.que_es("<script>") is None
    estado = {"proveedores": {NIT: {}}}
    assert ex.nit_de_busqueda(estado, NIT) == NIT and ex.nit_de_busqueda(estado, NIT + "7") == NIT
    assert ex.nit_de_busqueda(estado, "123456789") is None


def test_diligencia_y_rues_sin_personas():
    resultados = [
        {"lista_id": "onu", "lista_nombre": "ONU", "estado": "limpio", "es_empresa": True, "encontrados": 0},
        {"lista_id": "procuraduria", "estado": "coincidencia", "representante": "Ana Ficticia",
         "representante_cedula": "1000000001", "representante_cargo": "Gerente", "sujeto": "Ana Ficticia",
         "resumen": "Ana Ficticia tiene antecedentes", "detalle": "C.C. 1000000001",
         "screenshot_url": "/static/screenshots/procuraduria_ab12.png"},
        {"lista_id": "pep", "estado": "limpio", "representante": "Luis Ficticio", "representante_cedula": "1000000002"},
        {"lista_id": "ofac", "estado": "limpio", "representante": "Ana Ficticia", "representante_cedula": "1000000001"},
        {"lista_id": "rama_judicial", "estado": "coincidencia", "representante": "Luis Ficticio",
         "representante_cedula": "1000000002", "estado_texto": "Coincidencia: LUIS FICTICIO (2 procesos)",
         "origen_fuente": "Croma API", "veredicto": "REVISAR"},
        {"lista_id": "sigep", "estado": "error", "es_empresa": True, "estado_texto": "Radicado 123456789 no responde"},
    ]  # fmt: skip
    d = ex.diligencia(resultados)
    texto = str(d)
    assert "Ficticia" not in texto and "Ficticio" not in texto and "1000000001" not in texto
    assert "antecedentes" not in texto and "screenshots" not in texto
    assert d[0]["estado"] == "coincidencia" and d[0]["sujeto"] == "Representante legal 1"
    assert d[0]["cargo"] == "Gerente" and d[0]["captura"] == ex.id_captura("procuraduria_ab12.png")
    assert {x["sujeto"] for x in d} == {"Empresa", "Representante legal 1", "Representante legal 2"}
    assert next(x for x in d if x["lista_id"] == "ofac")["sujeto"] == "Representante legal 1"  # la misma persona
    rama = next(x for x in d if x["lista_id"] == "rama_judicial")
    assert rama["resultado"] is None and rama["veredicto"] == "REVISAR" and rama["fuente"] == "Croma API"
    assert next(x for x in d if x["lista_id"] == "sigep")["resultado"] is None  # números largos fuera
    assert ex.diligencia({"lista_id": "onu", "estado": "limpio", "es_empresa": True})[0]["lista"] == "onu"

    rues = {"razon_social": "Constructora SAS", "estado_matricula": "ACTIVA", "avisos_rup": [{"nombre": "x"}] * 3,
            "representantes_legales": [{"nombre": "Ana Ficticia", "numero_documento": "1000000001"}]}  # fmt: skip
    pub = ex.rues_publico(rues)
    assert pub == {"razon_social": "Constructora SAS", "estado_matricula": "ACTIVA", "avisos_rup": 3}
    s = ex.secop_publico({"rues": rues, "contratos": [{"valor": 5}, {"valor": 7}], "sanciones": []})
    assert s["contratos_total"] == 2 and s["valor_total"] == 12 and "Ficticia" not in str(s)


def test_campos_ocultan_correos_y_personas():
    payload = {"usuario": "x@y.co", "nota": "llamar a pepe@correo.com", "nit": NIT, "hash": "b" * 64,
               "grupo_actor": "NACION", "representante": "Ana", "items": [1, 2], "factura": {"cufe": "c" * 96}}  # fmt: skip
    c = {x["campo"]: x for x in ex.campos(payload)}
    assert "usuario" not in c and "representante" not in c and "@" not in str(c)
    assert c["nota"]["valor"] == "llamar a (correo oculto)" and c["hash"]["hash"] and c["items"]["valor"] == "1, 2"
    assert c["factura › cufe"]["valor"] == "c" * 96


def test_rastro_de_documentos_y_lecturas_de_la_cadena(tmp_path):
    libro = _con_postulaciones(tmp_path, "PRY1")
    assert libro.registrar_consulta({"nit": NIT, "documento": "RUT", "huella": HUELLA}, AUDITOR)
    assert not libro.registrar_consulta({"nit": NIT, "documento": "rut", "huella": HUELLA}, AUDITOR)  # mismo día
    assert libro.registrar_consulta({"nit": NIT, "documento": "RUT", "huella": HUELLA}, "otra@ejemplo.com")
    datos = {"nit": NIT, "documento": "CAPTURA", "huella": "b" * 64, "detalle": "ofac"}
    assert libro.registrar_consulta(datos, AUDITOR)
    for malo, codigo in (
        ({"nit": "123456789", "documento": "RUT", "huella": HUELLA}, "NOT_FOUND"),
        ({"nit": NIT, "documento": "CEDULA", "huella": HUELLA}, "VALIDATION"),
        ({"nit": NIT, "documento": "RUT", "huella": "xyz"}, "VALIDATION"),
        ({"nit": NIT, "documento": "CAPTURA", "huella": HUELLA, "detalle": "Ana Ficticia"}, "VALIDATION"),
    ):
        with pytest.raises(ErrorCupo) as e:
            libro.registrar_consulta(malo, AUDITOR)
        assert e.value.code == codigo
    estado = libro.estado()
    consultas = estado["consultas"]
    assert [c["documento"] for c in consultas] == ["RUT", "RUT", "CAPTURA"] and consultas[2]["detalle"] == "ofac"

    # Un evento con sus vecinos, como una transacción
    ultimo = estado["seq"]
    lectura = libro.evento(ultimo)
    assert lectura["integro"] and lectura["siguiente_hash"] is None and lectura["altura"] == ultimo
    anterior = libro.evento(ultimo - 1)
    assert anterior["siguiente_hash"] == lectura["evento"]["hash"] == estado["hash"]
    assert lectura["evento"]["prev_hash"] == anterior["evento"]["hash"]
    assert libro.evento(ultimo + 5) is None
    det = ex.detalle(lectura)
    assert det["nombre"] == "Documento del expediente consultado" and det["confirmaciones"] == 0
    assert det["grupo"] is None and "@" not in str(det) and "usuario" not in det

    # Páginas hacia atrás, por tipo de libro y sin la carga de SECOP II
    p = libro.eventos_pagina(n=2)
    assert [e["seq"] for e in p["eventos"]] == [ultimo, ultimo - 1] and p["siguiente"] == ultimo - 2
    vet = libro.eventos_pagina(n=100, tipo_ledger="VENDOR_VET")["eventos"]
    assert vet and all(e["tipo_ledger"] == "VENDOR_VET" for e in vet)
    sin = libro.eventos_pagina(n=100, excluir={"PROYECTO_REGISTRADO"})["eventos"]
    assert all(e["tipo"] != "PROYECTO_REGISTRADO" for e in sin)
    assert libro.buscar_hash(estado["hash"][:12]) == [ultimo] and libro.buscar_hash("zz") == []

    # La ficha del proveedor no lleva correos
    evs = libro.eventos(limite=200, entidad=f"proveedor:{NIT}")["eventos"]
    ficha = ex.proveedor(estado, NIT, evs, ultimo)
    assert ficha["postulaciones"][0]["proyecto_id"] == "PRY1" and len(ficha["consultas"]) == 3
    assert ficha["consultas"][0]["documento_nombre"] == "Pantallazo de la debida diligencia"
    assert "@" not in str(ficha) and ex.proveedor(estado, "123", [], 1) is None

    # Si alguien cambia un evento a mano, el explorador lo muestra
    with sqlite3.connect(tmp_path / "cupos.db") as conn:
        conn.execute("UPDATE cupos_eventos SET payload = ? WHERE seq = ?", ('{"nit": "1"}', ultimo - 1))
    assert not libro.evento(ultimo - 1)["integro"]


def test_api_del_explorador(tmp_path, monkeypatch):
    from backend.tests import test_macheo as tm

    rut = tmp_path / "rut.pdf"
    rut.write_bytes(b"%PDF-1.4 rut de prueba")
    captura = tmp_path / "procuraduria_ab12.png"
    captura.write_bytes(b"\x89PNG prueba")
    resultados = [
        *tm.DD_LIMPIA["resultados"],
        {"lista_id": "procuraduria", "estado": "limpio", "representante": "Ana Ficticia",
         "representante_cedula": "1000000001", "screenshot_url": "/static/screenshots/procuraduria_ab12.png"},
    ]  # fmt: skip
    expediente = {
        "documentos": {"rut": str(rut)},
        "capturas": {"procuraduria_ab12.png": {"ruta": str(captura), "lista_id": "procuraduria"}},
        "resultados": resultados,
        "job_id": "J1",
        "consulta": "done",
        "consulta_fin": "2026-12-13T09:00:00",
    }
    c = tm._cliente_macheo(
        tmp_path,
        monkeypatch,
        archivos=lambda nit: expediente if nit == NIT else None,
        reporte=lambda job_id: "<h1>Reporte de prueba</h1>",
    )
    s = c.sesion
    s["usuario"] = "constructora@ejemplo.com"
    assert c.get("/api/macheo/yo/proyectos").status_code == 200
    assert c.post("/api/macheo/postular", json={"proyecto_id": "PRY1"}).status_code == 200
    assert c.get("/api/explorador").status_code == 403  # una empresa no ve el explorador
    s.update(usuario="admin@ejemplo.com", admin=True)
    for email, grupo in ((ALCALDIA, "GOBIERNO"), (AUDITOR, "NACION")):
        assert c.post("/api/grupos", json={"email": email, "grupo": grupo}).status_code == 200
    assert c.get("/api/explorador").status_code == 200  # el administrador sí

    s.update(usuario=ALCALDIA, admin=False)
    assert c.get("/api/explorador").status_code == 403
    assert c.get(f"/explorador/proveedor/{NIT}/documento/rut").status_code == 403

    # La Nación: su inicio es el explorador
    s["usuario"] = AUDITOR
    html = c.get("/nacion").get_data(as_text=True)
    assert 'id="ex-vista"' in html and "Explorador de la cadena" in html and "explorador.js" in html
    d = c.get("/api/explorador?sin_secop=1").get_json()
    r = d["resumen"]
    assert r["integra"] and r["altura"] == r["eventos_verificados"] and r["proveedores"] == 1
    assert d["eventos"][0]["tipo"] == "PROVEEDOR_POSTULADO" and "@" not in str(d)
    assert all(e["tipo"] != "PROYECTO_REGISTRADO" for e in d["eventos"])
    assert c.get("/api/explorador?ledger=OTRO").status_code == 422

    assert c.get(f"/api/explorador/buscar?q={NIT}").get_json()["ir"] == f"#/proveedor/{NIT}"
    assert c.get(f"/api/explorador/buscar?q={NIT}7").get_json()["ir"] == f"#/proveedor/{NIT}"  # con el DV
    assert c.get("/api/explorador/buscar?q=%231").get_json()["ir"] == "#/evento/1"
    assert c.get(f"/api/explorador/buscar?q={r['hash_cabeza'][:16]}").get_json()["ir"] == f"#/evento/{r['altura']}"
    assert c.get("/api/explorador/buscar?q=PRY1").get_json()["ir"] == "#/proceso/PRY1"
    assert c.get("/api/explorador/buscar?q=123456789").get_json()["ir"] is None
    assert c.get("/api/explorador/objeto/proceso/PRY1").get_json()["eventos"]

    p = c.get(f"/api/explorador/proveedor/{NIT}")
    texto = p.get_data(as_text=True)
    assert p.status_code == 200 and "Ficticia" not in texto and "1000000001" not in texto and "@" not in texto
    p = p.get_json()
    x = p["expediente"]
    assert x["puede_abrir"] and {d["clave"]: d["hay"] for d in x["documentos"]} == {
        "rut": True, "camara_comercio": False, "reporte": True,
    }  # fmt: skip
    cap = next(r for r in x["diligencia"] if r["captura"])
    assert cap["lista_id"] == "procuraduria" and cap["sujeto"] == "Representante legal 1"
    assert p["postulaciones"][0]["proyecto_id"] == "PRY1" and p["consultas"] == []
    secop = c.get(f"/api/explorador/proveedor/{NIT}/secop")
    assert secop.status_code == 200 and "Ficticia" not in secop.get_data(as_text=True)
    assert secop.get_json()["rues"]["estado_matricula"] == "ACTIVA"

    # Abrir el RUT: primero queda el rastro en la cadena, después se envía el archivo
    r = c.get(f"/explorador/proveedor/{NIT}/documento/rut")
    assert r.status_code == 200 and r.data == rut.read_bytes() and r.mimetype == "application/pdf"
    assert r.headers["Cache-Control"] == "private, no-store"
    assert c.get(f"/explorador/proveedor/{NIT}/documento/rut").status_code == 200  # mismo día: un solo evento
    r = c.get(f"/explorador/proveedor/{NIT}/documento/captura/{cap['captura']}")
    assert r.status_code == 200 and r.mimetype == "image/png"
    r = c.get(f"/explorador/proveedor/{NIT}/documento/reporte")
    assert r.status_code == 200 and b"Reporte de prueba" in r.data
    assert c.get(f"/explorador/proveedor/{NIT}/documento/camara_comercio").status_code == 404
    assert c.get(f"/explorador/proveedor/{NIT}/documento/captura/0000").status_code == 404
    assert c.get(f"/explorador/proveedor/{NIT}/documento/cedula").status_code == 404
    consultas = c.get(f"/api/explorador/proveedor/{NIT}").get_json()["consultas"]
    assert [x["documento"] for x in consultas] == ["REPORTE", "CAPTURA", "RUT"]
    assert consultas[1]["detalle"] == "procuraduria" and consultas[0]["grupo"] == "NACION"
    e = c.get(f"/api/explorador/evento/{consultas[0]['seq']}").get_json()
    assert e["tipo"] == "DOCUMENTO_CONSULTADO" and e["tipo_ledger"] == "VENDOR_VET" and e["grupo"] == "NACION"
    assert e["refs"] == {"nit": NIT} and "@" not in str(e)

    # La Nación solo decide sí o no: no aporta, no reserva, no adjudica ni paga
    assert c.post("/api/actors/contributions", json={}).status_code == 403
    assert c.post("/api/ejecucion/adjudicar", json={"proyecto_id": "PRY1", "nit": NIT}).status_code == 403
    assert c.post("/api/ejecucion/contrato/C-0001/pago", json={}).status_code == 403
    assert c.post(f"/api/macheo/proveedor/{NIT}/evaluar").status_code == 403
    assert c.post("/api/caps/reservas", json={}).status_code == 403
    s.update(usuario=EMPRESA)
    assert c.get(f"/explorador/proveedor/{NIT}/documento/rut").status_code == 403
