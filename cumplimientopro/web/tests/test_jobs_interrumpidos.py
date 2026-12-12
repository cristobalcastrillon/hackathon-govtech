"""Regresiones del reporte de errores: BUG-02 y BUG-04 (jobs interrumpidos), BUG-10."""
import json
import time

import pytest

import buscadores as b
import database as db

LISTAS = ["ofac", "onu", "registraduria", "procuraduria", "icij", "bdme"]


def _job_interrumpido():
    """Como la consulta 1 del reporte: 2 terminaron y 4 seguían "buscando"/en cola."""
    progreso = [{"lista": l, "nombre": b.LISTAS[l]["nombre"], "status": "buscando", "log": ""}
                for l in LISTAS]
    resultados = []
    for p, est in zip(progreso[:2], ("limpio", "coincidencia_nombre")):
        r = b._finalizar_resultado(p["lista"], {"encontrados": int(est != "limpio"), "registros": [],
                                                "solo_nombre": True})
        resultados.append(r)
        b._marcar_progreso(p, r)
    return {"status": "running", "progreso": progreso, "resultados": resultados,
            "datos": {"nombre": "Persona Prueba", "empresa_id": 1}, "created_at": "x"}


def test_cerrar_fuentes_interrumpidas_completa_resultados():
    job = db.cerrar_fuentes_interrumpidas(_job_interrumpido())
    assert len(job["resultados"]) == len(LISTAS)
    nuevas = [r for r in job["resultados"] if r.get("interrumpida")]
    assert {r["lista_id"] for r in nuevas} == set(LISTAS[2:])
    assert all(r["estado"] == "no_consultada" for r in nuevas)
    assert db.contadores_job(job) == (len(LISTAS), len(LISTAS))


def test_huerfanos_en_la_base_quedan_completos():
    db.init_db()
    job = _job_interrumpido()
    db.save_job("job-huerfano", job)
    assert db.marcar_jobs_huerfanos_como_error() >= 1
    cargado = db.load_job("job-huerfano")
    assert cargado["status"] == "error"
    assert len(cargado["resultados"]) == len(LISTAS)
    assert sum(r["estado"] == "no_consultada" for r in cargado["resultados"]) == 4
    assert "Consulta interrumpida" in cargado["resumen"]
    # Los contadores salen del progreso aunque la base no los guarde
    assert db.contadores_job(cargado) == (6, 6)


def test_reintento_conserva_terminadas_y_consulta_solo_fallidas(monkeypatch):
    db.init_db()
    consultadas = []

    def falsa(lista_id, datos, job, orig_stdout, progress_key=None):
        consultadas.append(lista_id)
        return b._finalizar_resultado(lista_id, {"encontrados": 0, "registros": []})

    monkeypatch.setattr(b, "_ejecutar_una_lista", falsa)
    monkeypatch.setattr(b, "_generar_resumen_gemini", lambda nombre, res: "ok")

    job = db.cerrar_fuentes_interrumpidas(_job_interrumpido())
    job["status"] = "error"
    job["listas"] = LISTAS
    db.save_job("job-original", job)
    with b._jobs_lock:
        b._jobs.pop("job-original", None)

    nuevo = b.lanzar_reintento("job-original")
    for _ in range(100):
        if b.get_job(nuevo)["status"] == "done":
            break
        time.sleep(0.05)
    final = b.get_job(nuevo)
    assert final["status"] == "done"
    assert sorted(consultadas) == sorted(LISTAS[2:])
    assert [r["lista_id"] for r in final["resultados"]] == LISTAS
    assert final["resultados"][1]["estado"] == "coincidencia_nombre"  # se conservó
    assert final["listas"] == LISTAS
    assert final["datos"]["reintento_de"] == "job-original"


def test_reintento_sin_fallidas_no_aplica():
    db.init_db()
    job = {"status": "done", "listas": ["ofac"], "datos": {},
           "resultados": [b._finalizar_resultado("ofac", {"encontrados": 0, "registros": []})],
           "progreso": [{"lista": "ofac"}]}
    db.save_job("job-completo", job)
    with pytest.raises(ValueError):
        b.lanzar_reintento("job-completo")
