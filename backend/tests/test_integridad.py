"""Integridad del libro: facturas y soportes únicos, lo facturado contra el contrato y el avance,
procesos duplicados de SECOP II, capacidad residual, constancia de recibido (cruce de tres vías) y
constancia de cada intento bloqueado."""

import hashlib
import io
import json

from backend.services import dian_mock as dm
from backend.services import integridad as ig
from backend.services import pmo
from backend.services import price_benchmark as pb
from backend.services.cupos_libro import Libro
from backend.tests.test_ejecucion import (
    ALCALDIA,
    AUDITOR,
    EMPRESA,
    FIN,
    GPS,
    NIT,
    _con_postulaciones,
    _doc,
    _error,
    _h,
    _recibir,
)
from backend.tests.test_macheo import EVAL, RAIZ, M, _proyecto
from backend.tests.test_precios_contrato import CARPA, _contrato_con_avance, _factura, _revisar, _revision

OTRA = "800999888"


# ── Procesos duplicados (funciones puras) ─────────────────────────────
def test_referencia_normalizada_y_huella():
    assert ig.referencia_normalizada("SMH-CI-0187-2026.") == ig.referencia_normalizada("SMH-CI-187-2026")
    assert ig.referencia_normalizada("SMH-CI-187-2026") == "smh ci 187 2026"
    largo = "SA-MC-006-2026 (Manifestación de interés (Menor Cuantía)) (Presentación de oferta)"
    assert ig.referencia_normalizada(largo) == ig.referencia_normalizada("SA-MC-006-2026") == "sa mc 6 2026"
    assert ig.referencia_normalizada("-UM-2173-2026-") == ig.referencia_normalizada("UM-2173-2026")
    assert ig.referencia_normalizada("Sin número") is None and ig.referencia_normalizada(None) is None
    a = {"entidad_nit": "890000001", "referencia": "CD-2315-2026"}
    assert ig.huella_proceso(a) == ig.huella_proceso({**a, "referencia": "CD-2315-2026."})
    assert len(ig.huella_proceso(a)) == 64 and ig.huella_proceso(
        {**a, "entidad_nit": "890000002"}
    ) != ig.huella_proceso(a)


def test_procesos_duplicados_solo_junta_el_mismo_proceso():
    base = {"entidad_nit": "890000001", "entidad": "Alcaldía de Prueba"}

    def p(pid, ref, desc, precio, **otros):
        return {**base, "proyecto_id": pid, "referencia": ref, "descripcion": desc, "precio_base": precio, **otros}

    proyectos = {
        x["proyecto_id"]: x
        for x in (
            p("A", "CD-2315-2026", "Alquiler de carpas", 148 * M),
            p("B", "CD-2315-2026.", "ALQUILER DE CARPAS", 148 * M),
            # Republicado con el objeto corregido y el mismo precio: el mismo proceso
            p("C", "CD-02315-2026", "Alquiler de carpas para aulas", 148 * M),
            # Prestación de servicios: mismo objeto y precio, otro número. Son contratos distintos
            p("D", "CD-1895-2026", "Profesional de apoyo", 7 * M),
            p("E", "CD-1896-2026", "Profesional de apoyo", 7 * M),
            # La misma referencia en otra entidad tampoco
            p("F", "CD-2315-2026", "Alquiler de carpas", 148 * M, entidad_nit="890000002"),
            # Misma entidad y referencia, pero otro objeto y otro precio: no se junta
            p("G", "046-CONT-2026", "Apoyo técnico", 25 * M),
            p("H", "046-CONT-2026 ", "Alquiler de maquinaria", 295 * M),
        )
    }
    gemelos = ig.procesos_duplicados(proyectos)
    assert gemelos == {"A": ["B", "C"], "B": ["A", "C"], "C": ["A", "B"]}
    assert ig.grupos_duplicados(gemelos) == [("A", "B", "C")]


# ── Procesos duplicados en el libro ───────────────────────────────────
GEMELOS = [
    {**_proyecto("DUP1", "Construcción de muro de contención y vía terciaria afectada por el sismo", "72141100"),
     "referencia": "SMH-CI-187-2026"},
    {**_proyecto("DUP2", "Construcción de muro de contención y vía terciaria afectada por el sismo", "72141100"),
     "referencia": "SMH-CI-0187-2026"},
    {**_proyecto("OTRO", "Rehabilitación de puente vehicular y vía de acceso al casco urbano", "72141000"),
     "referencia": "SMH-CI-188-2026"},
]  # fmt: skip


def _libro_con(tmp_path, proyectos):
    comun = {
        "relacion_sismo": "DIRECTA",
        "entidad_orden": "Territorial",
        "municipio_divipola": "66001",
        "entidad": "Alcaldía de Prueba",
        "entidad_nit": "890000001",
    }
    ruta = tmp_path / "procesos.json"
    datos = {"simulado": True, "fuente": {"dataset": "prueba"}, "proyectos": [{**comun, **p} for p in proyectos]}
    ruta.write_text(json.dumps(datos))
    libro = Libro(
        tmp_path / "cupos.db",
        RAIZ / "data" / "diagnostico_actual_sismo_2026.json",
        RAIZ / "data" / "demo" / "cupos_escenario_demo.json",
        ruta_proyectos=ruta,
    )
    libro.vista()
    return libro


def _postular(libro, nit, pid, quien=EMPRESA):
    return libro.postular({"nit": nit, "proyecto_id": pid, "puntaje": 80, "version_reglas": "x"}, quien)


def test_proceso_publicado_dos_veces_se_contrata_una_vez(tmp_path):
    libro = _libro_con(tmp_path, GEMELOS)
    sincronizacion = libro.eventos(tipo="PROYECTOS_SINCRONIZADOS")["eventos"][0]["payload"]
    assert sincronizacion["duplicados"] == 1 and sincronizacion["duplicados_muestra"] == [["DUP1", "DUP2"]]
    lista = {p["proyecto_id"]: p["gemelos"] for p in libro.proyectos()["proyectos"]}
    assert lista == {"DUP1": ["DUP2"], "DUP2": ["DUP1"], "OTRO": []}
    assert libro.proyecto("DUP1")["proyecto"]["huella"] == libro.proyecto("DUP2")["proyecto"]["huella"]

    libro.evaluar_proveedor({**EVAL, "financiero": FIN}, "sistema")
    libro.evaluar_proveedor(
        {**EVAL, "nit": OTRA, "razon_social": "Otra Constructora SAS", "financiero": FIN}, "sistema"
    )
    _postular(libro, NIT, "DUP1")
    # La misma empresa no se postula dos veces al mismo proceso, aunque SECOP II lo publique dos veces
    err = _error(_postular, libro, NIT, "DUP2")
    assert err.code == "HARD_BLOCK" and err.regla == "PROCESO_DUPLICADO" and "DUP1" in err.message
    _error(_postular, libro, NIT, "DUP2")  # el reintento no llena el libro
    bloqueos = libro.eventos(tipo="BLOQUEO_REGISTRADO")["eventos"]
    assert len(bloqueos) == 1
    b = bloqueos[0]
    assert b["tipo_ledger"] == "VENDOR_VET" and b["payload"]["regla"] == "PROCESO_DUPLICADO"
    assert b["payload"]["proyecto_id"] == "DUP2" and b["payload"]["nit"] == NIT
    assert b["payload"]["detalles"] == {"gemelos": ["DUP1"]} and b["payload"].get("grupo_actor") is None
    assert "@" not in json.dumps(b["payload"])  # sin correos en el libro

    # Otra empresa sí puede postularse a la otra publicación mientras no haya contrato
    _postular(libro, OTRA, "DUP2", "otra@ejemplo.com")
    libro.adjudicar({"proyecto_id": "DUP1", "nit": NIT}, ALCALDIA)
    err = _error(libro.adjudicar, {"proyecto_id": "DUP2", "nit": OTRA}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.regla == "PROCESO_DUPLICADO" and err.details["contrato_id"] == "C-0001"
    # Ni se reserva cupo dos veces para el mismo proceso
    err = _error(libro.reservar, {"proyecto_id": "DUP2", "monto": 1 * M}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.regla == "PROCESO_DUPLICADO" and "DUP1" in err.message
    # Y ninguna otra empresa entra al proceso ya contratado por su otra publicación
    libro.evaluar_proveedor({**EVAL, "nit": "800777666", "financiero": FIN}, "sistema")
    err = _error(_postular, libro, "800777666", "DUP2", "tercera@ejemplo.com")
    assert err.regla == "PROCESO_DUPLICADO" and "C-0001" in err.message
    assert [b["regla"] for b in libro.estado()["bloqueos"]] == ["PROCESO_DUPLICADO"] * 4
    assert libro.verificar_cadena()["ok"] is True


# ── Capacidad residual ────────────────────────────────────────────────
def test_capacidad_residual_no_deja_tomar_mas_de_lo_que_se_puede(tmp_path):
    libro = _con_postulaciones(tmp_path, "PRY1", evaluacion={**EVAL, "financiero": {**FIN, "capacidad": 80 * M}})
    assert ig.comprometido(libro.estado()["contratos"], NIT) == (0, [])
    libro.adjudicar({"proyecto_id": "PRY1", "nit": NIT}, ALCALDIA)  # 50 millones por cobrar
    assert ig.comprometido(libro.estado()["contratos"], NIT) == (50 * M, ["C-0001"])
    # PRY2 tiene precio base de 50 millones: de sus 80 de capacidad, solo le quedan 30
    err = _error(_postular, libro, NIT, "PRY2")
    assert err.code == "HARD_BLOCK" and err.regla == "CAPACIDAD_RESIDUAL"
    assert err.details["disponible"] == 30 * M and err.details["contratos"] == ["C-0001"]
    detalles = libro.eventos(tipo="BLOQUEO_REGISTRADO")["eventos"][0]["payload"]["detalles"]
    assert detalles["comprometido"] == 50 * M and detalles["capacidad_financiera"] == 80 * M
    # Lo pagado deja de estar comprometido
    _doc(libro, 1, hito="H1")
    libro.reportar_avance(
        {"contrato_id": "C-0001", "nit": NIT, "hito_id": "H1", "pct": 100, "documentos": [_h(1)]}, EMPRESA
    )
    libro.auditar_avance({"contrato_id": "C-0001", "avance_id": "V-0001", "decision": "APROBADO"}, AUDITOR)
    _recibir(libro, 91, 10 * M)
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 10 * M}, ALCALDIA)
    assert ig.comprometido(libro.estado()["contratos"], NIT) == (40 * M, ["C-0001"])


# ── Facturas ──────────────────────────────────────────────────────────
def _validar(libro, n, items, numero=None):
    _doc(libro, n, tipo="FACTURA")
    datos = {"contrato_id": "C-0001", "nit": NIT, "documento": _h(n), "items": items}
    return libro.revisar_precios({**datos, "factura": _factura(items, numero=numero or f"FE-{n}")}, EMPRESA)


def test_factura_se_mide_contra_el_avance_y_el_contrato(tmp_path):
    libro = _contrato_con_avance(tmp_path)  # contrato de 50 M con el hito 1 aprobado: 10 M
    _revisar(libro, 2, 3_000_000)  # 6 M + IVA = 7,14 M: cabe en el avance
    r = _revision(libro, "R-0001")
    assert r["semaforo"] == pb.PASS and {v["estado"] for v in r["validacion"]} == {"OK"}
    assert [v["regla"] for v in r["validacion"]] == [
        "ARCHIVO_UNICO", "NO_REPETIDA", "DIAN", "PRECIO", "VALOR_CONTRATO", "AVANCE", "AVANCE_APROBADO", "RECIBIDO",
    ]  # fmt: skip
    assert r["avance"] == {
        "valor_contrato": 50 * M,
        "aprobado": 10 * M,
        "reportado": 10 * M,
        "valor_factura": 7_140_000,
        "facturado_antes": 0,
        "facturado_despues": 7_140_000,
    }
    assert len(r["evento_hash"]) == 64

    # La segunda cobra por delante de la obra: 14,28 M facturados con 10 M de avance
    _revisar(libro, 3, 3_000_000)
    r = _revision(libro, "R-0002")
    assert r["semaforo"] == pb.SOFT and r["semaforo_precio"] == pb.PASS
    assert any("por delante de la obra" in m for m in r["motivos"])
    estados = {v["regla"]: v["estado"] for v in r["validacion"]}
    assert estados["AVANCE"] == "ALERTA" and estados["AVANCE_APROBADO"] == "INFO" and estados["PRECIO"] == "OK"
    assert estados["RECIBIDO"] == "INFO"
    c = libro.estado()["contratos"]["C-0001"]
    indicadores = pmo.indicadores(c)
    assert ig.facturado(c) == indicadores["facturado"] == 14_280_000 and indicadores["reportado_valor"] == 10 * M
    assert any("por delante de la obra" in a for a in indicadores["alertas"])

    # Lo facturado no pasa el valor del contrato
    _validar(libro, 4, [{**CARPA, "cantidad": 10, "precio_unitario": 3_000_000}])  # 35,7 M: suma 49,98 M
    err = _error(_revisar, libro, 5, 3_000_000)
    assert err.code == "HARD_BLOCK" and err.regla == "FACTURA_SOBRE_CONTRATO" and "pasaría el valor" in err.message
    b = libro.eventos(tipo="BLOQUEO_REGISTRADO")["eventos"][0]
    assert b["tipo_ledger"] == "VENDOR_VET" and b["payload"]["contrato_id"] == "C-0001"
    assert b["payload"]["detalles"] == {"valor_contrato": 50 * M, "valor_factura": 7_140_000, "facturado": 49_980_000}
    assert b["payload"].get("grupo_actor") is None and "@" not in json.dumps(b["payload"])

    # Una factura rechazada por el auditor deja de contar como facturada
    obs = "Cobra materiales que todavía no llegan a la obra"
    libro.avalar_precios(
        {"contrato_id": "C-0001", "revision_id": "R-0003", "decision": "RECHAZADA", "observacion": obs}, AUDITOR
    )
    _revisar(libro, 6, 3_000_000)
    assert ig.facturado(libro.estado()["contratos"]["C-0001"]) == 21_420_000
    assert libro.verificar_cadena()["ok"] is True


def test_un_soporte_no_respalda_dos_contratos(tmp_path):
    libro = _con_postulaciones(tmp_path, "PRY1", "PRY2")
    libro.adjudicar({"proyecto_id": "PRY1", "nit": NIT}, ALCALDIA)
    libro.adjudicar({"proyecto_id": "PRY2", "nit": NIT}, ALCALDIA)

    def subir(contrato, n, tipo):
        datos = {"contrato_id": contrato, "nit": NIT, "hash": _h(n), "tipo_documento": tipo}
        return libro.cargar_documento(datos | {"mime": "application/pdf", "bytes": 1200}, EMPRESA)

    subir("C-0001", 7, "FACTURA")
    err = _error(subir, "C-0002", 7, "FACTURA")
    assert err.code == "HARD_BLOCK" and err.regla == "ARCHIVO_REPETIDO" and "C-0001" in err.message
    # Ni disfrazada de «Otro soporte»
    assert _error(subir, "C-0002", 7, "OTRO").regla == "ARCHIVO_REPETIDO"
    # Solo «Otro soporte» se puede repetir (por ejemplo, el RUT de la empresa)
    subir("C-0001", 8, "OTRO")
    subir("C-0002", 8, "OTRO")
    bloqueos = libro.eventos(tipo="BLOQUEO_REGISTRADO")["eventos"]
    assert len(bloqueos) == 1 and bloqueos[0]["payload"]["detalles"] == {"contrato_id": "C-0001"}
    # El intento queda en la historia del contrato donde se intentó
    historia = libro.eventos(entidad="contrato:C-0002")["eventos"]
    assert "BLOQUEO_REGISTRADO" in {e["tipo"] for e in historia}


def test_pago_contra_factura_validada_y_sin_pasar_su_valor(tmp_path):
    libro = _contrato_con_avance(tmp_path)
    _doc(libro, 2, tipo="FACTURA")
    err = _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": M, "documento": _h(2)}, ALCALDIA)
    assert err.code == "VALIDATION" and "validador" in err.message
    items = [{**CARPA, "precio_unitario": 3_000_000}]
    datos = {"contrato_id": "C-0001", "nit": NIT, "documento": _h(2), "items": items}
    libro.revisar_precios({**datos, "factura": _factura(items, numero="FE-2")}, EMPRESA)
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 6 * M, "documento": _h(2)}, ALCALDIA)
    err = _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": 2 * M, "documento": _h(2)}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.regla == "PAGO_SOBRE_FACTURA"
    assert err.details["pagado_con_factura"] == 6 * M and err.details["valor_factura"] == 7_140_000
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 1_140_000, "documento": _h(2)}, ALCALDIA)
    assert ig.pagado_con(libro.estado()["contratos"]["C-0001"], _h(2)) == 7_140_000


# ── Constancia de recibido (cruce de tres vías) ───────────────────────
def test_ubicacion_del_recibido_sin_el_punto_exacto():
    proyecto = {"lat": 4.8143, "lon": -75.6946}
    u = ig.ubicacion_recibido(4.81437, -75.69461, "NAVEGADOR", proyecto)
    assert u["lat"] == 4.81 and u["lon"] == -75.69 and u["fuente"] == "NAVEGADOR" and not u["lejos"]
    assert u["huella"] == hashlib.sha256(b"4.814370,-75.694610").hexdigest() and u["distancia_km"] < 0.1
    lejos = ig.ubicacion_recibido(6.2442, -75.5812, "MANUAL", proyecto)  # Medellín, a ~160 km de Pereira
    assert lejos["lejos"] and 150 < lejos["distancia_km"] < 170
    assert ig.ubicacion_recibido(4.8, -75.7, "MANUAL", {})["distancia_km"] is None


def test_constancia_de_recibido_y_sus_reglas(tmp_path):
    libro = _contrato_con_avance(tmp_path)  # hito 1 aprobado (10 M) y recibido (10 M, acta _h(90))
    c = libro.estado()["contratos"]["C-0001"]
    rc = c["recibidos"][0]
    assert rc["recibido_id"] == "RC-0001" and rc["valor"] == 10 * M and rc["documentos"] == [_h(90)]
    assert rc["ubicacion"]["lat"] == 4.81 and "4.8143" not in json.dumps(rc)
    ev = libro.eventos(tipo="RECIBIDO_CONFIRMADO")["eventos"][0]
    assert ev["tipo_ledger"] == "RECEIPT_GEE" and ev["payload"]["recibido_despues"] == 10 * M
    base = {"contrato_id": "C-0001", "descripcion": "Entrega del frente 2", "gps": GPS}

    # Segregación: quien adjudicó (la alcaldía) no firma el recibido; el intento queda en el libro
    _doc(libro, 20, tipo="REGISTRO_FOTOGRAFICO", nit=None)
    err = _error(libro.confirmar_recibido, {**base, "valor": M, "documentos": [_h(20)]}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.regla == "RECIBIDO_POR_QUIEN_ASIGNA"
    # Ni la empresa: la constancia es de la entidad
    datos = {**base, "valor": M, "documentos": [_h(20)], "nit": NIT}
    assert _error(libro.confirmar_recibido, datos, EMPRESA).code == "FORBIDDEN"
    # Un soporte respalda una sola constancia
    err = _error(libro.confirmar_recibido, {**base, "valor": M, "documentos": [_h(90)]}, AUDITOR)
    assert err.code == "HARD_BLOCK" and err.regla == "SOPORTE_RECIBIDO_REPETIDO" and "RC-0001" in err.message
    # El soporte es un acta o fotos de la entrega, no un informe ni una factura
    _doc(libro, 21, tipo="INFORME_AVANCE", nit=None)
    err = _error(libro.confirmar_recibido, {**base, "valor": M, "documentos": [_h(21)]}, AUDITOR)
    assert err.code == "VALIDATION" and "acta de recibo" in err.message
    # Ubicación obligatoria y dentro de Colombia; fecha entre el inicio del contrato y hoy
    datos = {**base, "valor": M, "documentos": [_h(20)]}
    assert "ubicación" in _error(libro.confirmar_recibido, {**datos, "gps": {}}, AUDITOR).message
    err = _error(libro.confirmar_recibido, {**datos, "gps": {"lat": 40.4, "lon": -3.7}}, AUDITOR)
    assert "no está en Colombia" in err.message
    err = _error(libro.confirmar_recibido, {**datos, "fecha": "2026-11-30"}, AUDITOR)
    assert err.code == "VALIDATION" and "inicio del contrato" in err.message
    # Lo recibido no pasa el valor del contrato (50 M)
    err = _error(libro.confirmar_recibido, {**datos, "valor": 41 * M}, AUDITOR)
    assert err.code == "HARD_BLOCK" and err.regla == "RECIBIDO_SOBRE_CONTRATO"
    # Se puede recibir por delante del avance aprobado, pero se paga lo menor de los dos
    libro.confirmar_recibido({**datos, "valor": 5 * M, "hito_id": "H2"}, AUDITOR)
    c = libro.estado()["contratos"]["C-0001"]
    i = pmo.indicadores(c)
    assert ig.recibido(c) == 15 * M and i["recibido"] == 15 * M and i["saldo_por_pagar"] == 10 * M
    err = _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": 11 * M}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.regla is None  # lo frena primero el avance aprobado

    bloqueos = libro.eventos(tipo="BLOQUEO_REGISTRADO")["eventos"]
    assert {b["payload"]["regla"] for b in bloqueos} == {
        "RECIBIDO_POR_QUIEN_ASIGNA", "SOPORTE_RECIBIDO_REPETIDO", "RECIBIDO_SOBRE_CONTRATO",
    }  # fmt: skip
    assert "@" not in json.dumps([b["payload"] for b in bloqueos])
    assert libro.verificar_cadena()["ok"] is True


def test_pago_sin_recibido_queda_bloqueado_y_en_el_libro(tmp_path):
    libro = _con_postulaciones(tmp_path, "PRY1")
    libro.adjudicar({"proyecto_id": "PRY1", "nit": NIT, "fecha_inicio": "2026-12-01"}, ALCALDIA)
    _doc(libro, 1, hito="H1")
    libro.reportar_avance(
        {"contrato_id": "C-0001", "nit": NIT, "hito_id": "H1", "pct": 100, "documentos": [_h(1)]}, EMPRESA
    )
    libro.auditar_avance({"contrato_id": "C-0001", "avance_id": "V-0001", "decision": "APROBADO"}, AUDITOR)
    i = pmo.indicadores(libro.estado()["contratos"]["C-0001"])
    assert i["saldo_por_pagar"] == 0 and i["sin_recibido"] == 10 * M and i["aprobado_sin_pagar"] == 10 * M
    err = _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": 4 * M}, ALCALDIA)
    assert err.code == "HARD_BLOCK" and err.regla == "PAGO_SIN_RECIBIDO" and err.details["maximo"] == 0
    _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": 3 * M}, ALCALDIA)  # reintento: no se repite
    b = libro.eventos(tipo="BLOQUEO_REGISTRADO")["eventos"]
    assert len(b) == 1 and b[0]["payload"]["detalles"] == {
        "aprobado": 10 * M, "recibido": 0, "pagado": 0, "pedido": 4 * M, "maximo": 0,
    }  # fmt: skip
    _recibir(libro, 2, 4 * M)
    libro.registrar_pago({"contrato_id": "C-0001", "monto": 4 * M}, ALCALDIA)
    err = _error(libro.registrar_pago, {"contrato_id": "C-0001", "monto": M}, ALCALDIA)
    assert err.regla == "PAGO_SIN_RECIBIDO" and "hasta $0" in err.message
    assert len(libro.eventos(tipo="BLOQUEO_REGISTRADO")["eventos"]) == 2  # otro total recibido, otro objeto


# ── Web: verificador e integridad ─────────────────────────────────────
def test_api_verificador_e_integridad(tmp_path, monkeypatch):
    from backend.tests.test_macheo import _cliente_macheo

    monkeypatch.setenv("FACTURAS_IA", "0")
    c = _cliente_macheo(tmp_path, monkeypatch)
    s = c.sesion
    s["usuario"] = "constructora@ejemplo.com"
    c.get("/api/macheo/yo/proyectos")
    assert c.post("/api/macheo/postular", json={"proyecto_id": "PRY1"}).status_code == 200
    s.update(usuario="admin@ejemplo.com", admin=True)
    assert c.post("/api/grupos", json={"email": ALCALDIA, "grupo": "GOBIERNO"}).status_code == 200
    s.update(usuario=ALCALDIA, admin=False)
    r = c.post("/api/ejecucion/adjudicar", json={"proyecto_id": "PRY1", "nit": NIT, "fecha_inicio": "2026-12-01"})
    assert r.status_code == 200
    integridad = c.get("/api/ejecucion/contratos").get_json()["integridad"]
    assert (
        integridad["duplicados"] == [] and integridad["bloqueos"] == [] and "FACTURA_REPETIDA" in integridad["reglas"]
    )

    # La empresa verifica su factura antes de subirla: no está en el libro
    s["usuario"] = "constructora@ejemplo.com"
    items = [{"descripcion": "Carpa 3x3 blanca", "unidad": "UNIDAD", "cantidad": 1, "precio_unitario": 3_000_000}]
    xml, _ = dm.emitir_factura_simulada(
        numero="FE-77", nit_emisor=NIT, razon_social_emisor="Constructora Prueba SAS", nit_adquiriente="890000001",
        nombre_adquiriente="Alcaldía de prueba", items=items,
    )  # fmt: skip
    sha = hashlib.sha256(xml).hexdigest()
    no = c.get(f"/api/ejecucion/verificar?hash={sha}").get_json()
    assert no["registrada"] is False and no["apariciones"] == [] and no["cadena"]["ok"] is True
    assert c.get("/api/ejecucion/verificar?hash=xyz").status_code == 422

    # La sube en la pestaña Facturas; desde ese momento el libro la conoce
    datos = {"archivo": (io.BytesIO(xml), "FE-77.xml"), "tipo_documento": "FACTURA"}
    r = c.post("/api/ejecucion/contrato/C-0001/documentos", data=datos, content_type="multipart/form-data")
    assert r.status_code == 200
    doc = r.get_json()["documentos"][0]
    assert doc["hash"] == sha and len(doc["evento_hash"]) == 64
    si = c.get(f"/api/ejecucion/verificar?hash={sha}").get_json()
    assert si["registrada"] and len(si["apariciones"]) == 1
    a = si["apariciones"][0]
    assert a["contrato_id"] == "C-0001" and a["que"] == "DOCUMENTO" and a["es_suyo"]
    assert a["evento_hash"] == doc["evento_hash"] and a["tipo_nombre"] == "Factura" and si["libro"]["seq"] == a["seq"]

    # Validada, también se encuentra por su CUFE
    lectura = c.post("/api/ejecucion/contrato/C-0001/factura/leer", json={"documento": sha}).get_json()
    r = c.post("/api/ejecucion/contrato/C-0001/precios", json={"documento": sha, "items": lectura["factura"]["items"]})
    assert r.status_code == 200, r.get_json()
    rev = r.get_json()["revisiones_precio"][0]
    assert rev["valor_factura"] == 3_570_000 and rev["cuenta"] and rev["pagado_con"] == 0
    assert rev["validacion"][0]["regla"] == "ARCHIVO_UNICO"
    por_cufe = c.get(f"/api/ejecucion/verificar?cufe={lectura['factura']['cufe']}").get_json()
    assert [x["que"] for x in por_cufe["apariciones"]] == ["FACTURA"] and por_cufe["apariciones"][0][
        "numero"
    ] == "FE-77"
    assert r.get_json()["seguimiento"][0]["nombre"] == "Factura validada"

    # Otra empresa que la verifique sabe que ya está en el libro, pero no cuánto vale
    s["usuario"] = "sancionada@ejemplo.com"
    ajena = c.get(f"/api/ejecucion/verificar?cufe={lectura['factura']['cufe']}").get_json()["apariciones"]
    assert [x["contrato_id"] for x in ajena] == ["C-0001"] and not ajena[0]["es_suyo"]
    assert not {"valor_factura", "numero", "pagado_con"} & ajena[0].keys()
    # La entidad ve todo
    s["usuario"] = ALCALDIA
    suya = c.get(f"/api/ejecucion/verificar?hash={sha}").get_json()["apariciones"]
    assert [x["que"] for x in suya] == ["DOCUMENTO", "FACTURA"] and suya[1]["valor_factura"] == 3_570_000

    # Subir la misma factura otra vez: el libro la rechaza y deja constancia, visible en el panel de integridad
    s["usuario"] = "constructora@ejemplo.com"
    datos = {"archivo": (io.BytesIO(xml), "otra vez.xml"), "tipo_documento": "FACTURA"}
    r = c.post("/api/ejecucion/contrato/C-0001/documentos", data=datos, content_type="multipart/form-data")
    assert r.status_code == 409 and "ya está cargado" in r.get_json()["error"]["message"]
    s["usuario"] = ALCALDIA
    integridad = c.get("/api/ejecucion/contratos").get_json()["integridad"]
    assert integridad["bloqueos_total"] == 0  # repetir en el mismo contrato es un error de validación, no un intento
