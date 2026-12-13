"""Pruebas de reintento parcial para personas jurídicas, actualización de postulaciones y reporte."""
import io
import os
import time
import uuid

import pytest

os.environ.setdefault("CUMPI_SECRET", "secreto-solo-para-pruebas-123456")

import buscadores as bus
import database as db


def _esperar_job(job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        j = bus.get_job(job_id)
        if j and j.get("status") in ("done", "error"):
            return j
        time.sleep(0.02)
    return bus.get_job(job_id)


@pytest.fixture(scope="module")
def app_mod():
    import app as app_mod
    app_mod.app.config["RATELIMIT_ENABLED"] = False
    if app_mod.limiter:
        app_mod.limiter.enabled = False
    return app_mod


def _nit():
    return str(900000000 + uuid.uuid4().int % 99999999)


def _registrar_y_postular(app_mod, monkeypatch, tmp_path):
    """Registra un proveedor, sube documentos ficticios y envía la postulación."""
    monkeypatch.setattr(app_mod, "UPLOAD_DIR", tmp_path)
    nit = _nit()

    def extraer(contenido):
        texto = contenido.decode("latin-1")
        if "RUT" in texto:
            return {"tipo_documento_fuente": "RUT", "nit": nit,
                    "razon_social": "PROVEEDOR REINTENTO SAS", "ciudad": "Bogotá",
                    "representantes_legales": [{"nombre": "ANA PEREZ", "cedula": ""}]}
        return {"razon_social": "PROVEEDOR REINTENTO SAS", "nit": nit, "objeto_social": "Servicios",
                "representantes_legales": [{"nombre": "ANA PEREZ", "cedula": "1000000001"}]}

    monkeypatch.setattr(app_mod.ext, "extraer_camara_comercio", extraer)

    client = app_mod.app.test_client()
    r = client.post("/api/registro", json={
        "razon_social": "Proveedor Reintento SAS",
        "nit": nit,
        "nombre": "Contacto Prueba",
        "email": f"reintento-{uuid.uuid4().hex[:8]}@ejemplo.test",
        "password": "Clave-larga-123",
    })
    assert r.status_code == 200, r.get_json()

    for tipo, etiqueta in (("rut", "RUT"), ("camara_comercio", "CAMARA")):
        pdf = (io.BytesIO(b"%PDF-1.4\n" + f"{etiqueta} NIT={nit}\n".encode() + b"x" * 200), f"{tipo}.pdf")
        ru = client.post("/api/postulacion/documento", data={"tipo": tipo, "file": pdf},
                         content_type="multipart/form-data")
        assert ru.status_code == 200, ru.get_json()

    return client, nit


def test_actualizar_job_postulacion_en_db(app_mod):
    nit = _nit()
    uid, err = db.registrar_proveedor("Empresa DB SAS", nit, "Contacto", f"db-{uuid.uuid4().hex[:8]}@ejemplo.test",
                                      "Clave-larga-123")
    assert uid and not err
    emp = db.get_empresa_by_nit(nit)
    old_id = f"job-old-{uuid.uuid4().hex[:8]}"
    new_id = f"job-new-{uuid.uuid4().hex[:8]}"
    db.completar_envio_postulacion(emp["id"], old_id)

    assert db.actualizar_job_postulacion(old_id, new_id) is True
    post = db.get_postulacion(emp["id"])
    assert post["job_id"] == new_id

    # Si no existe el old_job_id, retorna False
    assert db.actualizar_job_postulacion("job-inexistente", new_id) is False


def test_reintento_juridica_conserva_limpios_y_coincidencias_y_solo_reconsulta_fallidas(monkeypatch):
    db.init_db()
    monkeypatch.setattr(bus, "_croma_disponible", lambda: False)
    monkeypatch.setattr(bus, "_generar_resumen_juridica", lambda d, er, rr: "Resumen OK")

    consultas = []  # lista de (sujeto_nombre, lista_id, tipo_documento, fecha_expedicion)

    def ejecutar_falsa(lista_id, datos_sujeto, job, orig_stdout, progress_key=None):
        consultas.append((
            datos_sujeto.get("nombre"),
            lista_id,
            datos_sujeto.get("tipo_documento"),
            datos_sujeto.get("fecha_expedicion", ""),
        ))
        return bus._finalizar_resultado(lista_id, {"encontrados": 0, "registros": []})

    monkeypatch.setattr(bus, "_ejecutar_una_lista", ejecutar_falsa)

    listas = ["ofac", "onu", "procuraduria", "registraduria"]
    rep1 = {
        "nombre": "Ana Pérez",
        "cedula": "1000000001",
        "tipo_documento": "CE",
        "fecha_expedicion": "03/05/2010",
        "cargo": "Representante Legal",
    }
    rep2 = {
        "nombre": "Carlos Gómez",
        "cedula": "1000000002",
        "tipo_documento": "CC",
        "fecha_expedicion": "15/08/2012",
        "cargo": "Suplente",
    }

    emp_res = [
        bus._finalizar_resultado("ofac", {"encontrados": 0, "registros": []}),
        bus._finalizar_resultado("onu", {"encontrados": 1, "registros": [{"nombre": "ALERTA ONU"}]}),
        bus._finalizar_resultado("procuraduria", {"error": "Captcha falló", "encontrados": 0, "registros": []}),
    ]
    rep1_res = [
        bus._finalizar_resultado("ofac", {"encontrados": 0, "registros": []}),
        bus._finalizar_resultado("onu", {"encontrados": 0, "registros": []}),
        bus._finalizar_resultado("procuraduria", {"encontrados": 0, "registros": []}),
        bus._finalizar_resultado("registraduria", {"error": "Timeout portal", "encontrados": 0, "registros": []}),
    ]
    rep2_res = [
        bus._finalizar_resultado("ofac", {"encontrados": 0, "registros": []}),
        bus._finalizar_resultado("onu", {"encontrados": 0, "registros": []}),
        bus._finalizar_resultado("procuraduria", {"encontrados": 0, "registros": []}),
        bus._finalizar_resultado("registraduria", {"encontrados": 0, "registros": []}),
    ]

    orig_id = f"jur-orig-{uuid.uuid4().hex[:8]}"
    job_orig = {
        "status": "done",
        "progreso": [],
        "resultados": (
            [dict(r, es_empresa=True) for r in emp_res]
            + [dict(r, representante=rep1["nombre"]) for r in rep1_res]
            + [dict(r, representante=rep2["nombre"]) for r in rep2_res]
        ),
        "resumen": "Parcial",
        "datos": {
            "nombre": "ACME COLOMBIA SAS",
            "tipo_persona": "juridica",
            "origen": "nacional",
            "tipo_documento": "NIT",
            "numero_documento": "900123456",
            "nit": "900123456",
            "empresa_id": 1,
            "representantes": [rep1, rep2],
            "empresa_resultados": emp_res,
            "representantes_resultados": [
                {"nombre": rep1["nombre"], "cedula": rep1["cedula"], "cargo": rep1["cargo"], "resultados": rep1_res},
                {"nombre": rep2["nombre"], "cedula": rep2["cedula"], "cargo": rep2["cargo"], "resultados": rep2_res},
            ],
        },
        "created_at": "2026-12-13T00:00:00",
        "finished_at": "2026-12-13T00:01:00",
    }
    # Guardar solo en SQLite (sin _jobs en memoria) para verificar recarga completa desde DB
    db.save_job(orig_id, job_orig)
    with bus._jobs_lock:
        bus._jobs.pop(orig_id, None)

    nuevo_id = bus.lanzar_reintento(orig_id)
    final = _esperar_job(nuevo_id)

    assert final["status"] == "done"
    assert final["datos"]["reintento_de"] == orig_id
    # Solo se consultaron las 2 fuentes fallidas: procuraduria (empresa) y registraduria (rep1).
    # rep2 no tuvo fallas, así que NO se consultó ninguna fuente para rep2.
    assert sorted((s, l) for s, l, _, _ in consultas) == [
        ("ACME COLOMBIA SAS", "procuraduria"),
        ("Ana Pérez", "registraduria"),
    ]
    # Verificar que Ana Pérez conservó tipo_documento="CE" y fecha_expedicion="03/05/2010"
    consulta_ana = next(c for c in consultas if c[0] == "Ana Pérez")
    assert consulta_ana[2] == "CE"
    assert consulta_ana[3] == "03/05/2010"

    # Verificar que se conservaron limpios y coincidencias previas
    emp_final = {r["lista_id"]: r for r in final["datos"]["empresa_resultados"]}
    assert emp_final["ofac"]["estado"] == "limpio"
    assert emp_final["onu"]["estado"] == "coincidencia"
    assert emp_final["onu"]["registros"] == [{"nombre": "ALERTA ONU"}]
    assert emp_final["procuraduria"]["estado"] == "limpio"

    rep1_final = {r["lista_id"]: r for r in final["datos"]["representantes_resultados"][0]["resultados"]}
    assert rep1_final["registraduria"]["estado"] == "limpio"
    assert all(r["estado"] == "limpio" for r in rep1_final.values())

    rep2_final = {r["lista_id"]: r for r in final["datos"]["representantes_resultados"][1]["resultados"]}
    assert set(rep2_final) == set(listas)
    assert all(r["estado"] == "limpio" for r in rep2_final.values())

    # Verificar contadores de progreso coherentes
    assert final["completadas"] == final["total_listas"] == 3 + 4 * 2
    assert final["datos"]["representantes"][0]["tipo_documento"] == "CE"
    assert final["datos"]["representantes"][0]["fecha_expedicion"] == "03/05/2010"


def test_reintento_juridica_rechaza_si_no_hay_fallidas():
    db.init_db()
    jid = f"jur-ok-{uuid.uuid4().hex[:8]}"
    emp_res = [bus._finalizar_resultado("ofac", {"encontrados": 0, "registros": []})]
    rep_res = [bus._finalizar_resultado("ofac", {"encontrados": 0, "registros": []})]
    job = {
        "status": "done",
        "progreso": [
            {"lista": "_emp", "es_separador": True, "status": "limpio"},
            {"lista": "emp_ofac", "estado": "limpio", "status": "limpio"},
            {"lista": "_rep0", "es_separador": True, "status": "limpio"},
            {"lista": "rep0_ofac", "estado": "limpio", "status": "limpio"},
        ],
        "resultados": [dict(emp_res[0], es_empresa=True), dict(rep_res[0], representante="Ana")],
        "datos": {
            "nombre": "SIN FALLAS SAS",
            "tipo_persona": "juridica",
            "empresa_id": 1,
            "representantes": [{"nombre": "Ana", "cedula": "123"}],
            "empresa_resultados": emp_res,
            "representantes_resultados": [{"nombre": "Ana", "cedula": "123", "resultados": rep_res}],
        },
        "created_at": "2026-12-13T00:00:00",
        "finished_at": "2026-12-13T00:01:00",
    }
    db.save_job(jid, job)
    with bus._jobs_lock:
        bus._jobs.pop(jid, None)

    with pytest.raises(ValueError, match="No hay fuentes fallidas"):
        bus.lanzar_reintento(jid)


def test_reintento_juridica_rechaza_si_en_curso():
    db.init_db()
    jid = f"jur-run-{uuid.uuid4().hex[:8]}"
    db.save_job(jid, {
        "status": "running",
        "progreso": [],
        "resultados": [],
        "datos": {"nombre": "EN CURSO SAS", "tipo_persona": "juridica", "empresa_id": 1},
        "created_at": "2026-12-13T00:00:00",
    })
    with bus._jobs_lock:
        bus._jobs.pop(jid, None)

    with pytest.raises(ValueError, match="todavía está en curso"):
        bus.lanzar_reintento(jid)


def test_api_reintentar_actualiza_postulacion_y_retorna_consulta(app_mod, monkeypatch, tmp_path):
    monkeypatch.setattr(bus, "_croma_disponible", lambda: False)
    monkeypatch.setattr(bus, "_generar_resumen_juridica", lambda d, er, rr: "Resumen OK")

    client, nit = _registrar_y_postular(app_mod, monkeypatch, tmp_path)

    # Interceptar el envío inicial para sembrar un job jurídico terminado con 1 falla
    orig_job_id = f"post-orig-{uuid.uuid4().hex[:8]}"

    def lanzar_fake(listas, datos, representantes, consulta_id=None, **kwargs):
        datos = dict(datos)
        datos["tipo_persona"] = "juridica"
        datos["listas"] = ["ofac", "procuraduria"]
        datos["representantes"] = list(representantes)
        datos["representantes_legales"] = list(representantes)
        emp_res = [
            bus._finalizar_resultado("ofac", {"encontrados": 0, "registros": []}),
            bus._finalizar_resultado("procuraduria", {"error": "Portal caído", "encontrados": 0, "registros": []}),
        ]
        rep_res = [
            bus._finalizar_resultado("ofac", {"encontrados": 0, "registros": []}),
            bus._finalizar_resultado("procuraduria", {"encontrados": 0, "registros": []}),
        ]
        datos["empresa_resultados"] = emp_res
        datos["representantes_resultados"] = [{
            "nombre": representantes[0]["nombre"],
            "cedula": representantes[0]["cedula"],
            "tipo_documento": representantes[0].get("tipo_documento", "CC"),
            "fecha_expedicion": representantes[0].get("fecha_expedicion", ""),
            "cargo": representantes[0].get("cargo", "Representante Legal"),
            "resultados": rep_res,
        }]
        job = {
            "status": "done",
            "progreso": [],
            "resultados": [dict(r, es_empresa=True) for r in emp_res]
                          + [dict(r, representante=representantes[0]["nombre"]) for r in rep_res],
            "resumen": "Incompleto",
            "datos": datos,
            "created_at": "2026-12-13T00:00:00",
            "finished_at": "2026-12-13T00:01:00",
        }
        db.save_job(orig_job_id, job)
        with bus._jobs_lock:
            bus._jobs[orig_job_id] = job
        return orig_job_id

    monkeypatch.setattr(bus, "lanzar_busquedas_juridica", lanzar_fake)

    rep = {"nombre": "Ana Ficticia Pérez", "cedula": "1000000001", "fecha_expedicion": "03/05/2010",
           "cargo": "Representante legal"}
    r_env = client.post("/api/postulacion/enviar", json={
        "datos": {"razon_social": "Proveedor Reintento SAS", "ciudad": "Bogotá"},
        "representantes": [rep],
    })
    assert r_env.status_code == 200, r_env.get_json()
    assert r_env.get_json()["consulta"]["job_id"] == orig_job_id

    # Verificar que el reporte del job original muestra tiene_fallidas / botón de reintento
    r_rep = client.get(f"/reporte/{orig_job_id}")
    assert r_rep.status_code == 200
    assert orig_job_id.encode() in r_rep.data

    # Al reintentar, solo debe consultarse procuraduria para la empresa
    consultadas = []

    def ejecutar_falsa(lista_id, datos_sujeto, job, orig_stdout, progress_key=None):
        consultadas.append((datos_sujeto.get("nombre"), lista_id))
        return bus._finalizar_resultado(lista_id, {"encontrados": 0, "registros": []})

    monkeypatch.setattr(bus, "_ejecutar_una_lista", ejecutar_falsa)

    r_retry = client.post(f"/api/job/{orig_job_id}/reintentar")
    assert r_retry.status_code == 200, r_retry.get_json()
    payload = r_retry.get_json()
    assert payload["ok"] is True
    nuevo_id = payload["job_id"]
    assert nuevo_id != orig_job_id
    assert payload["consulta"]["job_id"] == nuevo_id

    final = _esperar_job(nuevo_id)
    assert final["status"] == "done"
    assert consultadas == [("Proveedor Reintento SAS", "procuraduria")]

    # La postulación ahora apunta al nuevo job_id
    post_json = client.get("/api/postulacion").get_json()
    assert post_json["consulta"]["job_id"] == nuevo_id
    assert post_json["consulta"]["status"] == "done"

    # Reintentar de nuevo sobre el job ya limpio debe dar HTTP 400
    r_retry2 = client.post(f"/api/job/{nuevo_id}/reintentar")
    assert r_retry2.status_code == 400
    assert "No hay fuentes fallidas" in r_retry2.get_json()["error"]


def test_lanzar_busquedas_juridica_guarda_representantes_en_datos(monkeypatch):
    db.init_db()
    monkeypatch.setattr(bus, "_croma_disponible", lambda: False)
    monkeypatch.setattr(bus, "_generar_resumen_juridica", lambda d, er, rr: "OK")
    monkeypatch.setattr(
        bus, "_ejecutar_una_lista",
        lambda lista_id, datos_sujeto, job, orig_stdout, progress_key=None:
            bus._finalizar_resultado(lista_id, {"encontrados": 0, "registros": []}),
    )

    reps = [{"nombre": "Luis Rojas", "cedula": "99887766", "tipo_documento": "PA",
             "fecha_expedicion": "01/02/2020", "cargo": "Gerente"}]
    jid = bus.lanzar_busquedas_juridica(
        ["ofac"],
        {"nombre": "EMPRESA TEST SAS", "nit": "900999888", "empresa_id": 1},
        reps,
    )
    final = _esperar_job(jid)
    assert final["status"] == "done"
    assert final["datos"]["representantes"] == reps
    assert final["datos"]["representantes_legales"] == reps
