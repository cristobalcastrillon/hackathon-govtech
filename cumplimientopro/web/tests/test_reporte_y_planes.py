"""Regresiones: BUG-11 (markdown en el reporte), BUG-12, BUG-13, BUG-19 y BUG-20."""
import os
import uuid

import pytest

os.environ.setdefault("CUMPI_SECRET", "secreto-solo-para-pruebas-123456")


@pytest.fixture(scope="module")
def app_mod():
    import app as app_mod
    return app_mod


@pytest.fixture()
def cliente(app_mod):
    db = app_mod.db
    emp = db.crear_empresa(f"Empresa Prueba {uuid.uuid4().hex[:6]}", uuid.uuid4().hex[:9])
    uid = db.crear_usuario(emp, "Usuaria Prueba", f"{uuid.uuid4().hex[:8]}@ejemplo.test", "Clave-larga-123")
    c = app_mod.app.test_client()
    with c.session_transaction() as s:
        s["user_id"] = uid
        s["sv"] = db.get_usuario(uid).get("session_version") or 0
    c.empresa_id = emp
    return c


def test_sin_markdown(app_mod):
    assert app_mod._sin_markdown("⚠️ **Consulta interrumpida** — x\n## Título\n- uno") == \
        "⚠️ Consulta interrumpida — x\nTítulo\n• uno"


def test_reporte_inexistente_es_pagina_html(cliente):
    r = cliente.get(f"/reporte/{uuid.uuid4()}")
    assert r.status_code == 404
    html = r.get_data(as_text=True)
    assert "<title>" in html and 'href="/"' in html


def test_reporte_interrumpido_sin_asteriscos_en_resumen_ejecutivo(app_mod, cliente):
    import buscadores as b
    job = {"status": "error", "datos": {"nombre": "Persona Prueba", "empresa_id": cliente.empresa_id},
           "resultados": [b._finalizar_resultado("ofac", {"encontrados": 0, "registros": []})],
           "progreso": [{"lista": "ofac", "estado": "limpio"}], "listas": ["ofac"],
           "resumen": "⚠️ **Consulta interrumpida** — el servidor se reinició."}
    jid = str(uuid.uuid4())
    app_mod.db.save_job(jid, job)
    html = cliente.get(f"/reporte/{jid}").get_data(as_text=True)
    i = html.index("rpt-executive-summary")
    assert "**" not in html[i:i + 300]


def test_planes_con_tildes(app_mod):
    nombres = {p["nombre"] for p in app_mod.db.get_planes()} if hasattr(app_mod.db, "get_planes") else set()
    assert not nombres or ("Estandar" not in nombres and "Estándar" in nombres)


def test_suscripcion_informa_modo_libre(cliente):
    d = cliente.get("/api/suscripcion").get_json()
    assert "modo_libre" in d


def test_reportes_devuelven_status(app_mod, cliente):
    jid = str(uuid.uuid4())
    app_mod.db.save_job(jid, {"status": "error", "datos": {"nombre": "X", "empresa_id": cliente.empresa_id},
                              "resultados": [], "progreso": []})
    reps = cliente.get("/api/reportes").get_json()
    assert any(r["job_id"] == jid and r["status"] == "error" for r in reps)
