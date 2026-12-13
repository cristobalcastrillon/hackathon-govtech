"""Macheo proveedor → proyecto: compuertas, similitud, grupos, libro y API."""

import functools
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from backend.services import macheo as mc
from backend.services.cupos_libro import Libro

RAIZ = Path(__file__).resolve().parents[2]
M = 1_000_000

AFINIDAD = {
    "fuente": {"contratos": "prueba"},
    "familias_total": {"7214": 100, "7211": 80, "9010": 60, "8011": 400, "5019": 50},
    "ciiu": {
        "4290": {"empresas": 9, "contratos": 120, "familias": {"7214": [70, 8], "7211": [30, 5], "8011": [20, 4]}},
        "5619": {"empresas": 6, "contratos": 90, "familias": {"9010": [60, 6], "5019": [25, 3], "8011": [5, 2]}},
    },
    "nombres_familias": {"7214": "Servicios de construcción pesada", "9010": "Restaurantes y catering"},
}


def _proyecto(pid, descripcion, unspsc, precio=50 * M, abierto=True, tipo="Obra", muni="Pereira", depto="Risaralda"):
    return {
        "proyecto_id": pid,
        "descripcion": descripcion,
        "unspsc": unspsc,
        "precio_base": precio,
        "abierto": abierto,
        "tipo_contrato": tipo,
        "municipio_nombre": muni,
        "departamento": depto,
        "rubro_id": None,
    }


PROYECTOS = [
    _proyecto("PRY1", "Construcción de muro de contención y vía terciaria afectada por el sismo", "72141100"),
    _proyecto("PRY2", "Rehabilitación de puente vehicular y vía de acceso al casco urbano", "72141000"),
    _proyecto("PRY3", "Reparación de vivienda y muro de contención en la vereda", "72111000"),
    _proyecto(
        "PRY4", "Suministro de alimentos y raciones calientes para albergues temporales", "90101600", tipo="Suministro"
    ),
    _proyecto(
        "PRY5", "Servicio de alimentación y raciones para damnificados en albergues", "90101500", tipo="Suministro"
    ),
    _proyecto("PRY6", "Construcción de vía y puente cerrado", "72141100", abierto=False),
    _proyecto("PRY7", "Construcción de vía principal y puente de gran luz", "72141100", precio=5_000 * M),
]

DD_LIMPIA = {
    "status": "done",
    "resultados": [
        {"lista_id": "onu", "estado": "limpio", "es_empresa": True, "encontrados": 0},
        {
            "lista_id": "procuraduria",
            "estado": "limpio",
            "representante": "Ana Ficticia",
            "representante_cedula": "1000000001",
        },
        {"lista_id": "contraloria", "estado": "limpio", "representante": "Ana Ficticia"},
        {"lista_id": "pep", "estado": "limpio", "representante": "Ana Ficticia"},
    ],
}


# Estados financieros reportados a la Cámara de Comercio (RUES por Croma): endeudamiento 30 %,
# rentabilidad 10 %, patrimonio 1.400 millones → procesos de hasta 2.800 millones.
FIN_OK = {
    "ano": 2025,
    "activos": 2_000 * M,
    "pasivos": 600 * M,
    "patrimonio": 1_400 * M,
    "ingresos": 3_000 * M,
    "utilidad": 140 * M,
}


def _abiertos(
    ciiu=("4290",),
    estado="ACTIVA",
    renovado=2026,
    matricula="2010-03-01",
    contratos=None,
    sanciones=(),
    rup=True,
    financieros=FIN_OK,
):
    return {
        "nit": "900111222",
        "consultado": "2026-12-13T01:00:00-05:00",
        "errores": {},
        "rues": {
            "estado_matricula": estado,
            "ultimo_ano_renovado": renovado,
            "fecha_matricula": matricula,
            "inscrito_proponente": rup,
            "ciiu": list(ciiu),
            "financieros": financieros,
            "fuente": "croma_rues",
            # Con Croma, RUES también trae representantes: nunca deben salir por la API.
            "representantes_legales": [{"nombre": "Ana Ficticia", "numero_documento": "1000000001"}],
        },
        "contratos": contratos
        if contratos is not None
        else [
            {
                "familia": "7214",
                "unspsc": "72141100",
                "valor": 300 * M,
                "departamento": "Risaralda",
                "objeto": "Construcción de vía y muro de contención",
            },
            {
                "familia": "7214",
                "unspsc": "72141000",
                "valor": 200 * M,
                "departamento": "Risaralda",
                "objeto": "Mantenimiento de puente vehicular",
            },
        ],
        "registro_secop": None,
        "sanciones": list(sanciones),
    }


POST = {
    "nit": "900111222",
    "razon_social": "Constructora Prueba SAS",
    "objeto_social": "Construcción de vías, puentes y obras civiles",
    "ciudad": "Pereira",
}


def test_debida_diligencia_separa_vinculantes_y_no_guarda_personas():
    dd = mc.debida_diligencia(DD_LIMPIA)
    assert dd["estado"] == "TERMINADA" and not dd["vinculante_hit"] and not dd["no_vinculantes"]
    assert "Ana" not in json.dumps(dd) and "1000000001" not in json.dumps(dd)
    con_hit = {
        "status": "done",
        "resultados": DD_LIMPIA["resultados"]
        + [{"lista_id": "onu", "estado": "coincidencia_nombre", "representante": "X"}],
    }
    assert mc.debida_diligencia(con_hit)["vinculante_hit"]
    pep = {
        "status": "done",
        "resultados": [
            {"lista_id": "pep", "estado": "coincidencia"},
            {"lista_id": "contraloria", "estado": "no_consultada"},
        ],
    }
    d = mc.debida_diligencia(pep)
    assert d["no_vinculantes"] == ["pep:representante"] and d["vinculantes_sin_consultar"] == ["contraloria"]
    assert mc.debida_diligencia({"status": "running"})["estado"] == "EN_CURSO"
    assert mc.debida_diligencia(None)["estado"] == "SIN_CONSULTA"
    assert (
        mc.debida_diligencia(DD_LIMPIA)["evidence_hash"]
        == dd["evidence_hash"]
        != mc.debida_diligencia(con_hit)["evidence_hash"]
    )


def test_compuertas():
    dd = mc.debida_diligencia(DD_LIMPIA)
    hoy = date(2026, 12, 13)
    assert mc.compuertas(dd, _abiertos(), hoy)["semaforo"] == "PASS"
    assert mc.compuertas(dd, _abiertos(estado="CANCELADA"), hoy)["semaforo"] == "HARD_BLOCK"
    assert mc.compuertas(dd, _abiertos(renovado=2023), hoy)["hallazgos"][0]["codigo"] == "RUES_SIN_RENOVAR"
    nueva = mc.compuertas(dd, _abiertos(matricula="2026-09-01"), hoy)
    assert nueva["semaforo"] == "SOFT_ALERT_AUDIT" and nueva["requiere_aval"] and nueva["habilitado"]
    multas = mc.compuertas(dd, _abiertos(sanciones=[{"sancion": "Multa"}]), hoy)
    assert multas["riesgo"] == "MEDIO"
    pendiente = mc.compuertas(mc.debida_diligencia({"status": "running"}), _abiertos(), hoy)
    assert pendiente["semaforo"] == "PENDIENTE" and not pendiente["habilitado"]
    sin_rues = mc.compuertas(dd, dict(_abiertos(), rues=None), hoy)
    assert sin_rues["hallazgos"][0]["codigo"] == "RUES_NO_ENCONTRADO" and sin_rues["habilitado"]


def test_afinidad_aprendida_y_respaldo_por_grupo():
    af = mc.Afinidad(AFINIDAD)
    alta, generica = af.puntaje(["4290"], "7214"), af.puntaje(["4290"], "8011")
    assert alta["s"] > 0.8 > generica["s"]  # 8011 es común a todos: poca especificidad
    assert "veces_promedio" in alta and alta["nivel"] == "clase"
    respaldo = af.puntaje(["4299"], "7214")
    assert respaldo["nivel"] == "grupo" and respaldo["s"] < alta["s"]
    assert af.puntaje(["5619"], "7214")["s"] == 0
    assert af.puntaje([], "7214") is None


def test_recomienda_lo_suyo_respeta_reglas_y_agrupa():
    modelo = mc.Modelo([dict(p) for p in PROYECTOS], mc.Afinidad(AFINIDAD), k=2)
    dd = mc.debida_diligencia(DD_LIMPIA)
    abiertos = _abiertos(rup=False)
    puerta = mc.compuertas(dd, abiertos, date(2026, 12, 13))
    perfil = mc.perfil(POST, abiertos, dd, date(2026, 12, 13))
    assert perfil["capacidad"] == 900 * M and perfil["ciiu_secciones"] == ["Construcción"]
    rec = mc.recomendar(perfil, puerta, modelo)
    ids = [r["proyecto_id"] for r in rec["recomendados"]]
    assert ids[:2] == ["PRY1", "PRY2"] or set(ids[:2]) == {"PRY1", "PRY2"}
    assert "PRY4" not in ids and "PRY5" not in ids and "PRY6" not in ids
    fuera = {r["proyecto_id"]: [m["codigo"] for m in r["motivos"]] for r in rec["fuera_de_alcance"]}
    assert fuera["PRY7"] == ["PATRIMONIO", "CAPACIDAD", "SIN_RUP"]
    top = rec["recomendados"][0]["componentes"]
    assert set(top) == {"actividad", "experiencia", "texto", "cercania"} and "CIIU 4290" in top["actividad"]["detalle"]
    assert top["cercania"]["s"] == 1.0
    # dos grupos: obras y alimentación
    grupos = {g["grupo_id"]: g for g in modelo.grupos}
    por_proyecto = {p["proyecto_id"]: p["_grupo"] for p in modelo.proyectos}
    assert por_proyecto["PRY4"] == por_proyecto["PRY5"] != por_proyecto["PRY1"] == por_proyecto["PRY2"]
    assert len(grupos) == 2 and rec["grupos"][0]["grupo_id"] == por_proyecto["PRY1"]
    # sin historial ni CIIU: el puntaje se reparte entre texto y cercanía y lo dice
    nuevo = mc.perfil(POST, dict(_abiertos(ciiu=(), contratos=[])), dd)
    r = mc.puntuar(nuevo, modelo.proyectos[0], modelo, modelo.vector_texto(nuevo["texto"]))
    assert r["sin_datos"] == ["actividad", "experiencia"]
    # bloqueado: sin recomendaciones
    bloqueado = mc.compuertas(dd, _abiertos(estado="CANCELADA"))
    assert mc.recomendar(perfil, bloqueado, modelo)["recomendados"] == []


def test_listado_trae_todos_los_abiertos_ordenados():
    modelo = mc.Modelo([dict(p) for p in PROYECTOS], mc.Afinidad(AFINIDAD), k=2)
    dd = mc.debida_diligencia(DD_LIMPIA)
    abiertos = _abiertos(rup=False)
    puerta = mc.compuertas(dd, abiertos, date(2026, 12, 13))
    perfil = mc.perfil(POST, abiertos, dd, date(2026, 12, 13))
    d = mc.listado(perfil, puerta, modelo, {"PRY2"})
    filas = {f["proyecto_id"]: f for f in d["proyectos"]}
    # todos los abiertos, también los de puntaje bajo y los que no puede tomar; el cerrado no
    assert set(filas) == {"PRY1", "PRY2", "PRY3", "PRY4", "PRY5", "PRY7"} and d["cerrados"] == 1
    puntajes = [f["puntaje"] for f in d["proyectos"]]
    assert puntajes == sorted(puntajes, reverse=True)
    assert filas["PRY4"]["puntaje"] < mc.PARAMETROS["umbral_recomendacion"] and not filas["PRY4"]["recomendado"]
    assert filas["PRY7"]["motivos"] and not filas["PRY7"]["recomendado"]
    assert filas["PRY1"]["recomendado"] and set(filas["PRY1"]["similitudes"]) == {
        "actividad",
        "experiencia",
        "texto",
        "cercania",
    }
    assert filas["PRY2"]["postulado"] and not filas["PRY1"]["postulado"]
    assert sum(g["abiertos"] for g in d["grupos"]) == 6 and d["grupos"][0]["afinidad"] >= d["grupos"][-1]["afinidad"]
    # sin habilitar no hay lista
    bloqueado = mc.compuertas(dd, _abiertos(estado="CANCELADA"))
    assert mc.listado(perfil, bloqueado, modelo)["proyectos"] == []


def test_capacidad_financiera_con_estados_de_la_camara():
    hoy = date(2026, 12, 13)
    dd = mc.debida_diligencia(DD_LIMPIA)
    f = mc.financiero({"financieros": FIN_OK}, dd, hoy)
    assert f["verificado"] and f["apto"] and f["capacidad"] == 2_800 * M and f["segmento"]["id"] == "S4"
    assert f["endeudamiento"] == 0.3 and f["rentabilidad_patrimonio"] == 0.1 and len(f["hash"]) == 64
    assert [i["cumple"] for i in f["indicadores"]] == [True, True, True]
    # el caso real de la primera empresa: 20 millones de patrimonio, sin pasivos ni utilidad
    real = mc.financiero(
        {"financieros": {"ano": 2026, "activos": 20 * M, "pasivos": 0, "patrimonio": 20 * M, "utilidad": 0}}, dd, hoy
    )
    assert real["apto"] and real["capacidad"] == 40 * M and real["segmento"]["id"] == "S1"
    perfil = mc.perfil(POST, dict(_abiertos(financieros=None), rues={"financieros": real_fin(20)}), dd, hoy)
    motivos = mc.reglas_proyecto(perfil, PROYECTOS[0])  # 50 millones
    assert [m["codigo"] for m in motivos] == ["PATRIMONIO"] and "hasta $40.000.000" in motivos[0]["mensaje"]
    # muy endeudada, con pérdidas, sin datos o con datos viejos: no apta y lo dice
    endeudada = mc.financiero({"financieros": {**FIN_OK, "pasivos": 1_700 * M, "patrimonio": 300 * M}}, dd, hoy)
    assert not endeudada["apto"] and "endeudamiento de 85%" in endeudada["motivo"] and endeudada["capacidad"] == 0
    perdidas = mc.financiero({"financieros": {**FIN_OK, "utilidad": -50 * M}}, dd, hoy)
    assert not perdidas["apto"] and "pérdidas" in perdidas["motivo"]
    sin = mc.financiero({}, dd, hoy)
    assert not sin["verificado"] and "no reporta estados financieros" in sin["motivo"]
    viejo = mc.financiero({"financieros": {**FIN_OK, "ano": 2020}}, dd, hoy)
    assert not viejo["verificado"] and "se exigen de 2024" in viejo["motivo"]
    sin_perfil = mc.perfil(POST, _abiertos(financieros=None), dd, hoy)
    assert {m["codigo"] for p in PROYECTOS for m in mc.reglas_proyecto(sin_perfil, p)} >= {"SIN_FINANCIEROS"}
    assert all(any(m["codigo"] == "SIN_FINANCIEROS" for m in mc.reglas_proyecto(sin_perfil, p)) for p in PROYECTOS)
    # sin RUES en los datos abiertos, toma las cifras que trajo la verificación (sin los representantes)
    consulta = {
        "status": "done",
        "resultados": DD_LIMPIA["resultados"]
        + [
            {
                "lista_id": "rues_croma",
                "estado": "limpio",
                "es_empresa": True,
                "registros": [{"financieros": FIN_OK, "representantes_legales": [{"nombre": "Ana Ficticia"}]}],
            }
        ],
    }
    dd2 = mc.debida_diligencia(consulta)
    assert dd2["financieros_rues"]["patrimonio"] == 1_400 * M and "Ana" not in json.dumps(dd2)
    f2 = mc.financiero(None, dd2, hoy)
    assert f2["apto"] and "en la verificación" in f2["fuente"] and f2["hash"] == f["hash"]


def real_fin(millones):
    return {"ano": 2026, "activos": millones * M, "pasivos": 0, "patrimonio": millones * M, "utilidad": 0}


def test_listado_por_segmento_financiero():
    sin_precio = _proyecto("PRY8", "Demolición de vivienda afectada por el sismo", "72141100", precio=0)
    modelo = mc.Modelo([dict(p) for p in [*PROYECTOS, sin_precio]], mc.Afinidad(AFINIDAD), k=2)
    dd = mc.debida_diligencia(DD_LIMPIA)
    hoy = date(2026, 12, 13)
    abiertos = _abiertos(financieros=real_fin(60))  # hasta 120 millones: S1 y S2
    puerta = mc.compuertas(dd, abiertos, hoy)
    perfil = mc.perfil(POST, abiertos, dd, hoy)
    d = mc.listado(perfil, puerta, modelo)
    segs = {x["id"]: x for x in d["segmentos"]}
    # 50 millones cae en «hasta $50 millones»; 5.000 millones, en «de $1.000 a $5.000 millones»
    assert set(segs) == {"S1", "S4", "SP"} and segs["S1"]["alcanza"] and not segs["S4"]["alcanza"]
    assert segs["S1"]["aptos"] == 5 and segs["S4"]["aptos"] == 0
    assert {f["proyecto_id"]: f["segmento"] for f in d["proyectos"]}["PRY7"] == "S4"
    # sin precio publicado: sin tope que medir, basta con ser apta; los segmentos suman todo
    assert segs["SP"] == {**segs["SP"], "abiertos": 1, "aptos": 1, "alcanza": True}
    assert sum(x["abiertos"] for x in d["segmentos"]) == len(d["proyectos"])
    no_apta = mc.perfil(POST, _abiertos(financieros=None), dd, hoy)
    segs = {x["id"]: x for x in mc.listado(no_apta, puerta, modelo)["segmentos"]}
    assert not any(x["alcanza"] or x["aptos"] for x in segs.values())


# ── Libro ─────────────────────────────────────────────────────────────


def _archivo_proyectos(tmp_path):
    comun = {"relacion_sismo": "DIRECTA", "entidad_orden": "Territorial", "municipio_divipola": "66001"}
    ruta = tmp_path / "procesos.json"
    ruta.write_text(
        json.dumps(
            {"simulado": True, "fuente": {"dataset": "prueba"}, "proyectos": [{**comun, **p} for p in PROYECTOS]}
        )
    )
    return ruta


def _libro(tmp_path):
    return Libro(
        tmp_path / "cupos.db",
        RAIZ / "data" / "diagnostico_actual_sismo_2026.json",
        RAIZ / "data" / "demo" / "cupos_escenario_demo.json",
        ruta_proyectos=_archivo_proyectos(tmp_path),
    )


EVAL = {
    "nit": "900111222",
    "razon_social": "Constructora Prueba SAS",
    "semaforo": "PASS",
    "riesgo": "BAJO",
    "hallazgos": [],
    "ciiu": ["4290"],
    "inscrito_proponente": True,
    "contratos_secop": 2,
    "capacidad": 900 * M,
    "evidence_hash": "a" * 64,
    "version_reglas": mc.VERSION_REGLAS,
}


def test_libro_registra_evaluacion_solo_si_cambia_y_postulacion(tmp_path):
    from backend.services.cupos_libro import ErrorCupo

    libro = _libro(tmp_path)
    libro.vista()
    v = libro.evaluar_proveedor(EVAL, "sistema")
    assert v["ultima_operacion"]["por_tipo"] == {"PROVEEDOR_EVALUADO": 1}
    assert libro.evaluar_proveedor(EVAL, "sistema")["ultima_operacion"]["eventos"] == 0
    assert libro.evaluar_proveedor({**EVAL, "capacidad": 1_200 * M}, "sistema")["ultima_operacion"]["eventos"] == 1
    v = libro.postular(
        {
            "nit": "900111222",
            "proyecto_id": "PRY1",
            "puntaje": 88,
            "componentes": {"actividad": 0.9},
            "version_reglas": "x",
        },
        "empresa@ejemplo.com",
    )
    assert v["proveedores"] == {"evaluados": 1, "habilitados": 1, "por_semaforo": {"PASS": 1}, "postulaciones": 1}
    with pytest.raises(ErrorCupo) as e:
        libro.postular(
            {"nit": "900111222", "proyecto_id": "PRY1", "puntaje": 88, "version_reglas": "x"}, "empresa@ejemplo.com"
        )
    assert e.value.code == "CONFLICT"
    with pytest.raises(ErrorCupo) as e:
        libro.postular(
            {"nit": "900111222", "proyecto_id": "PRY6", "puntaje": 50, "version_reglas": "x"}, "empresa@ejemplo.com"
        )
    assert e.value.code == "VALIDATION"
    libro.evaluar_proveedor(
        {
            **EVAL,
            "semaforo": "HARD_BLOCK",
            "riesgo": "ALTO",
            "hallazgos": [{"codigo": "RUES_INACTIVA", "nivel": "HARD_BLOCK"}],
        },
        "sistema",
    )
    with pytest.raises(ErrorCupo) as e:
        libro.postular(
            {"nit": "900111222", "proyecto_id": "PRY2", "puntaje": 80, "version_reglas": "x"}, "empresa@ejemplo.com"
        )
    assert e.value.code == "HARD_BLOCK"
    with pytest.raises(ErrorCupo):
        libro.evaluar_proveedor({**EVAL, "nit": "12-34"}, "sistema")
    eventos = libro.eventos(limite=50, entidad={"proveedor:900111222"})["eventos"]
    assert {e["tipo_ledger"] for e in eventos} == {"VENDOR_VET"} and len(eventos) == 4
    assert libro.estado()["proyectos"]["PRY1"]["postulantes"][0]["puntaje"] == 88
    assert libro.verificar_cadena()["ok"]


# ── API ───────────────────────────────────────────────────────────────


def _cliente_macheo(tmp_path, monkeypatch, **extra):
    flask = pytest.importorskip("flask")
    sys.path.insert(0, str(RAIZ / "cumplimientopro" / "web"))
    import cupos_web

    ruta_af = tmp_path / "afinidad.json"
    ruta_af.write_text(json.dumps(AFINIDAD))
    monkeypatch.setenv("CUPOS_AFINIDAD", str(ruta_af))
    sesion = {"usuario": None, "admin": False}
    posts = {
        "constructora@ejemplo.com": {**POST, "estado": "enviada", "job_id": "J1"},
        "sancionada@ejemplo.com": {
            "nit": "800999888",
            "razon_social": "Sancionada SAS",
            "objeto_social": "Obras civiles",
            "ciudad": "Cali",
            "estado": "enviada",
            "job_id": "J2",
        },
    }
    jobs = {
        "J1": DD_LIMPIA,
        "J2": {
            "status": "done",
            "resultados": [{"lista_id": "procuraduria", "estado": "coincidencia", "representante": "Persona Ficticia"}],
        },
    }
    abiertos = {"900111222": _abiertos(), "800999888": dict(_abiertos(), nit="800999888")}
    llamadas = []

    def datos_abiertos(nit):
        llamadas.append(nit)
        return abiertos[nit]

    def login_required(f):
        @functools.wraps(f)
        def envuelta(*a, **k):
            if not sesion["usuario"]:
                return flask.jsonify({"error": "No autenticado"}), 401
            return f(*a, **k)

        return envuelta

    app = flask.Flask(__name__, template_folder=str(RAIZ / "cumplimientopro" / "web" / "templates"))
    app.register_blueprint(
        cupos_web.crear_blueprint(
            login_required,
            lambda: sesion["usuario"],
            puede_reiniciar=lambda: sesion["admin"],
            libro=_libro(tmp_path),
            es_admin=lambda: sesion["admin"],
            proveedor_actual=lambda: posts.get(sesion["usuario"]),
            consulta_de=lambda job_id: jobs.get(job_id),
            postulaciones=lambda: list(posts.values()),
            datos_abiertos=datos_abiertos,
            **extra,  # p. ej. archivos= y reporte= del explorador de la Nación
        )
    )
    c = app.test_client()
    c.sesion, c.llamadas = sesion, llamadas
    return c


def test_libro_guarda_y_hace_cumplir_la_capacidad_financiera(tmp_path):
    from backend.services.cupos_libro import ErrorCupo

    libro = _libro(tmp_path)
    libro.vista()
    fin = {
        "verificado": True,
        "apto": True,
        "ano": 2026,
        "endeudamiento": 0.0,
        "rentabilidad_patrimonio": 0.0,
        "capacidad": 40 * M,
        "segmento": "S1",
        "hash": "b" * 64,
    }
    libro.evaluar_proveedor({**EVAL, "financiero": fin}, "sistema")
    assert libro.proveedor("900111222")["financiero"]["capacidad"] == 40 * M
    assert libro.evaluar_proveedor({**EVAL, "financiero": fin}, "sistema")["ultima_operacion"]["eventos"] == 0
    with pytest.raises(ErrorCupo) as e:  # 50 millones > 40 millones, aunque se llame al libro directamente
        libro.postular({"nit": "900111222", "proyecto_id": "PRY1", "puntaje": 90, "version_reglas": "x"}, "e@x.co")
    assert e.value.code == "HARD_BLOCK" and e.value.details["capacidad_financiera"] == 40 * M
    libro.evaluar_proveedor({**EVAL, "financiero": {**fin, "apto": False, "capacidad": 0}}, "sistema")
    with pytest.raises(ErrorCupo) as e:
        libro.postular({"nit": "900111222", "proyecto_id": "PRY1", "puntaje": 90, "version_reglas": "x"}, "e@x.co")
    assert e.value.code == "HARD_BLOCK"
    libro.evaluar_proveedor({**EVAL, "financiero": {**fin, "capacidad": 100 * M}}, "sistema")
    libro.postular({"nit": "900111222", "proyecto_id": "PRY1", "puntaje": 90, "version_reglas": "x"}, "e@x.co")
    for malo in ({"hash": "xyz"}, {"endeudamiento": "alto"}, {"ano": "2026"}, {"segmento": "grande"}):
        with pytest.raises(ErrorCupo) as e:
            libro.evaluar_proveedor({**EVAL, "financiero": {**fin, **malo}}, "sistema")
        assert e.value.code == "VALIDATION"
    assert libro.verificar_cadena()["ok"]


def test_api_macheo(tmp_path, monkeypatch):
    c = _cliente_macheo(tmp_path, monkeypatch)
    c.sesion["usuario"] = "constructora@ejemplo.com"
    assert c.get("/api/grupos/yo").get_json()["grupo"] == "PROVEEDOR"
    r = c.get("/api/macheo/yo")
    assert r.status_code == 200
    d = r.get_json()
    assert d["puerta"]["semaforo"] == "PASS" and d["libro"]["semaforo"] == "PASS"
    assert [x["proyecto_id"] for x in d["recomendados"]][:2] in (["PRY1", "PRY2"], ["PRY2", "PRY1"])
    assert "Ana" not in r.get_data(as_text=True) and "texto" not in d["perfil"]
    c.get("/api/macheo/yo")
    assert c.llamadas == ["900111222"]  # datos abiertos en caché
    assert c.get("/api/caps").get_json()["proveedores"]["evaluados"] == 1  # la segunda vista no escribe

    r = c.post("/api/macheo/postular", json={"proyecto_id": "PRY1"})
    assert r.status_code == 200 and r.get_json()["puntaje"] >= 50
    assert c.post("/api/macheo/postular", json={"proyecto_id": "PRY1"}).status_code == 409
    r = c.post("/api/macheo/postular", json={"proyecto_id": "PRY7"})
    assert r.status_code == 422 and r.get_json()["error"]["details"]["motivos"][0]["codigo"] == "PATRIMONIO"
    assert c.get("/api/macheo/proveedores").status_code == 403
    assert c.get("/api/macheo/proyecto/PRY1").status_code == 403
    ev = c.get("/api/caps/eventos?entidad=proveedor:900111222").get_json()["eventos"]
    assert ev[0]["tipo"] == "PROVEEDOR_POSTULADO" and ev[0]["payload"]["grupo_actor"] == "PROVEEDOR"

    c.sesion["usuario"] = "sancionada@ejemplo.com"
    d = c.get("/api/macheo/yo").get_json()
    assert d["puerta"]["semaforo"] == "HARD_BLOCK" and d["recomendados"] == []
    assert "Persona Ficticia" not in json.dumps(d)
    r = c.post("/api/macheo/postular", json={"proyecto_id": "PRY2"})
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "HARD_BLOCK"

    c.sesion.update(usuario="admin@ejemplo.gov.co", admin=True)
    assert c.post("/api/grupos", json={"email": "ungrd@ejemplo.gov.co", "grupo": "NACION"}).status_code == 200
    c.sesion.update(usuario="ungrd@ejemplo.gov.co", admin=False)
    filas = {f["nit"]: f for f in c.get("/api/macheo/proveedores").get_json()["proveedores"]}
    assert filas["900111222"]["postulaciones"] == 1 and filas["800999888"]["semaforo"] == "HARD_BLOCK"
    d = c.get("/api/macheo/proyecto/PRY2").get_json()
    assert [x["nit"] for x in d["candidatos"]] == ["900111222"]
    assert c.get("/api/macheo/proyecto/PRY1").get_json()["postulantes"][0]["nit"] == "900111222"
    assert c.post("/api/macheo/proveedor/900111222/evaluar").status_code == 403  # la Nación consulta
    c.sesion.update(usuario="admin@ejemplo.gov.co", admin=True)
    r = c.post("/api/macheo/proveedor/900111222/evaluar")
    assert r.status_code == 200 and c.llamadas.count("900111222") == 2  # forzó la consulta
    assert c.get("/api/macheo/proveedor/123456789").status_code == 404


def test_api_lista_completa_en_la_postulacion(tmp_path, monkeypatch):
    c = _cliente_macheo(tmp_path, monkeypatch)
    c.sesion["usuario"] = "constructora@ejemplo.com"
    r = c.get("/api/macheo/yo/proyectos")
    assert r.status_code == 200
    d = r.get_json()
    assert d["estado"] == "VALIDADO" and d["validacion"]["semaforo"] == "PASS"
    assert d["validacion"]["camara"]["estado_matricula"] == "ACTIVA" and d["validacion"]["camara"]["ciiu"]
    assert d["validacion"]["libro"]["evidence_hash"] and d["cerrados"] == 1
    assert d["validacion"]["financiero"]["apto"] and d["validacion"]["financiero"]["capacidad"] == 2_800 * M
    assert {x["id"] for x in d["segmentos"]} == {"S1", "S4"} and d["reglas_financieras"]["endeudamiento_max"] == 0.7
    assert len(d["proyectos"]) == 6 and "Ana" not in r.get_data(as_text=True)
    assert c.post("/api/macheo/postular", json={"proyecto_id": "PRY1"}).status_code == 200
    filas = {f["proyecto_id"]: f for f in c.get("/api/macheo/yo/proyectos").get_json()["proyectos"]}
    assert filas["PRY1"]["postulado"] and not filas["PRY2"]["postulado"]
    det = c.get("/api/macheo/yo/proyecto/PRY7").get_json()
    assert [m["codigo"] for m in det["motivos"]] == ["PATRIMONIO", "CAPACIDAD"]
    assert "patrimonio ($1.400.000.000)" in det["motivos"][0]["mensaje"] and det["componentes"]["actividad"]["detalle"]
    assert c.get("/api/macheo/yo/proyecto/NO-EXISTE").status_code == 404

    c.sesion["usuario"] = "sancionada@ejemplo.com"
    d = c.get("/api/macheo/yo/proyectos").get_json()
    assert d["estado"] == "BLOQUEADO" and d["proyectos"] == [] and "Persona Ficticia" not in json.dumps(d)

    c.sesion["usuario"] = "otra@ejemplo.gov.co"
    assert c.get("/api/macheo/yo/proyectos").status_code == 404
    c.sesion["usuario"] = None
    assert c.get("/api/macheo/yo/proyectos").status_code == 401

    # la validación y todos los procesos abiertos viven en «Proyectos con Match», no en la postulación
    web = RAIZ / "cumplimientopro" / "web"
    html = (web / "templates" / "postulacion.html").read_text(encoding="utf-8")
    assert "proyectos_postulacion.js" not in html and 'id="btn-reporte"' in html
    macheo = (web / "templates" / "macheo.html").read_text(encoding="utf-8")
    assert "proyectos_postulacion.js" in macheo and 'id="pp-validacion"' in macheo and 'id="pp-todos"' in macheo


def test_inicio_publico_solo_cifras_agregadas(tmp_path, monkeypatch):
    c = _cliente_macheo(tmp_path, monkeypatch)
    r = c.get("/api/inicio")  # sin sesión: el panel de inicio es público
    assert r.status_code == 200
    d = r.get_json()
    assert d["sesion"] == {"autenticado": False, "grupo": None, "admin": False, "empresa": None}
    assert set(d["grupos"]) == {"GOBIERNO", "NACION", "PROVEEDOR"}
    assert d["proyectos"]["n"] == 7 and d["libro"]["cadena_ok"] is True
    assert sum(x["n"] for x in d["proyectos"]["por_departamento"]) == 7
    assert d["macheo"]["umbral"] == mc.PARAMETROS["umbral_recomendacion"]

    c.sesion["usuario"] = "constructora@ejemplo.com"
    c.get("/api/macheo/yo")  # deja la evaluación en el libro
    d = c.get("/api/inicio").get_json()
    assert d["sesion"]["grupo"] == "PROVEEDOR" and d["sesion"]["empresa"]["estado"] == "enviada"
    assert d["proveedores"]["evaluados"] == 1

    c.sesion["usuario"] = None
    texto = c.get("/api/inicio").get_data(as_text=True)
    assert json.loads(texto)["proveedores"]["evaluados"] == 1
    for prohibido in ("@", "900111222", "Constructora", "Ana"):  # ni correos, ni NIT, ni nombres
        assert prohibido not in texto


def test_modulos_por_grupo_y_entrada(tmp_path, monkeypatch):
    c = _cliente_macheo(tmp_path, monkeypatch)
    import inicio_web  # ya en sys.path por _cliente_macheo

    for ruta, clave in (("/proveedores", "proveedores"), ("/gobierno", "gobierno"), ("/nacion", "nacion")):
        r = c.get(ruta)  # intranet: sin sesión lleva al login de ese portal
        assert r.status_code == 302 and r.headers["Location"].endswith(f"/login?modulo={clave}")
    assert c.get("/entrar").headers["Location"].endswith("/")
    landing = (RAIZ / "cumplimientopro" / "web" / "templates" / "inicio.html").read_text(encoding="utf-8")
    # La página pública presenta a los actores sin botones de login: iniciar sesión solo en la barra,
    # el hero y el cierre; la actividad es una sección de la misma página.
    assert "/login?modulo=" not in landing and landing.count('href="/login"') == 3
    assert 'id="actividad"' in landing and 'id="actores"' in landing

    c.sesion["usuario"] = "constructora@ejemplo.com"  # empresa con la postulación enviada
    assert c.get("/entrar").headers["Location"].endswith("/proveedores")
    assert c.get("/entrar?modulo=nacion").headers["Location"].endswith("/proveedores")  # con grupo, entra al suyo
    html = c.get("/proveedores").get_data(as_text=True)  # su intranet, con su sesión
    assert "<span>Proveedores</span>" in html and "Intranet" in html and "/logout" in html
    for ruta, nombre in (("/gobierno", "Gobierno territorial"), ("/nacion", "Nación")):
        assert f"<span>{nombre}</span>" in c.get(ruta).get_data(as_text=True)  # puede consultar otras
    r = c.get("/macheo")
    html = r.get_data(as_text=True)
    assert "<span>Proveedores</span>" in html and "Proyectos que le encajan" in html and "/logout" in html
    assert "cumpi_modulo=proveedores" in r.headers["Set-Cookie"]
    html = c.get("/cupos?m=gobierno").get_data(as_text=True)  # se pide el módulo: barra y título de Gobierno
    assert "<span>Gobierno territorial</span>" in html and "<h1>Necesidades y rubros" in html
    assert "<span>Gobierno territorial</span>" in c.get("/libro").get_data(as_text=True)  # recuerda el módulo
    assert "<span>Proveedores</span>" in c.get("/macheo").get_data(as_text=True)  # Gobierno no tiene /macheo

    c.sesion.update(usuario="admin@ejemplo.gov.co", admin=True)
    assert c.post("/api/grupos", json={"email": "ungrd@ejemplo.gov.co", "grupo": "NACION"}).status_code == 200
    c.sesion.update(usuario="ungrd@ejemplo.gov.co", admin=False)
    assert c.get("/entrar").headers["Location"].endswith("/nacion")

    assert inicio_web.modulo_para("macheo", "NACION", False, None, None) == "nacion"
    assert inicio_web.modulo_para("macheo", None, False, None, None) == "proveedores"
    assert inicio_web.modulo_para("cupos", "PROVEEDOR", False, "x", None) == "nacion"  # valor raro: el de la página
