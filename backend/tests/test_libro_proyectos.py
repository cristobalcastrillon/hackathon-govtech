"""Pruebas del libro mayor con proyectos de SECOP II: registro, cambios, reservas e historia."""

import json
import re
from pathlib import Path

import pytest

from backend.services import proyectos as pr
from backend.services.cupos_libro import ErrorCupo, Libro, cargar_proyectos

RAIZ = Path(__file__).resolve().parents[2]
BASE = RAIZ / "data" / "diagnostico_actual_sismo_2026.json"
DEMO = RAIZ / "data" / "demo" / "cupos_escenario_demo.json"
REAL = RAIZ / "data" / "demo" / "secop_procesos_sismo.json"
M = 1_000_000
U = "coordinador@ejemplo.gov.co"


def _proyecto(pid, descripcion, precio, **extra):
    p = {
        "proyecto_id": pid,
        "referencia": f"REF-{pid}",
        "entidad": "Alcaldía de prueba",
        "departamento": "Risaralda",
        "ciudad": "Pereira",
        "municipio_divipola": "66001",
        "descripcion": descripcion,
        "relacion_sismo": pr.DIRECTA,
        "precio_base": precio,
        "modalidad": "Contratación directa",
        "unspsc": None,
        "fase": "Presentación de oferta",
        "abierto": True,
        "adjudicado": False,
    }
    p.update(extra)
    return p


def _escribir(ruta, proyectos):
    datos = {
        "simulado": True,
        "fuente": {"dataset": "prueba"},
        "filtro": {"version_reglas": "x"},
        "proyectos": proyectos,
    }
    ruta.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def archivo(tmp_path):
    ruta = tmp_path / "procesos.json"
    _escribir(
        ruta,
        [
            _proyecto("CO1.REQ.1", "Reparación de acueducto y alcantarillado afectado por el sismo", 800 * M),
            _proyecto("CO1.REQ.2", "Mejoramiento de vivienda de familias damnificadas por el sismo", 0),
            _proyecto("CO1.REQ.3", "Arreglo de cubiertas por el sismo", 50 * M),
        ],
    )
    return ruta


@pytest.fixture
def libro(tmp_path, archivo):
    libro = Libro(tmp_path / "cupos.db", BASE, DEMO, ruta_proyectos=archivo)
    libro.vista()  # abre el libro, como en la app ya en uso
    return libro


def test_al_abrir_el_libro_entran_los_proyectos_clasificados(libro):
    v = libro.vista()
    assert v["proyectos"]["n"] == 3 and v["proyectos"]["sin_clasificar"] == 1
    agua = next(r for r in v["rubros"] if r["rubro_id"] == "AGUA_SANEAMIENTO")
    assert agua["proyectos"]["n"] == 1 and agua["proyectos"]["precio_base"] == 800 * M
    ev = libro.eventos(tipo="PROYECTO_REGISTRADO")
    assert ev["total_filtrado"] == 3
    assert all(e["tipo_ledger"] == "NEED_UPDATE" and e["payload"]["simulado"] for e in ev["eventos"])
    assert ev["eventos"][0]["payload"]["fuente"]["sha256"]


def test_sincronizar_es_idempotente_y_registra_cambios(libro, archivo):
    assert libro.sincronizar_proyectos(U)["ultima_operacion"]["eventos"] == 0
    _escribir(
        archivo,
        [
            _proyecto("CO1.REQ.1", "Reparación de acueducto y alcantarillado afectado por el sismo", 800 * M,
                      adjudicado=True, abierto=False, valor_adjudicado=790 * M),
            _proyecto("CO1.REQ.2", "Mejoramiento de vivienda de familias damnificadas por el sismo", 0),
            _proyecto("CO1.REQ.3", "Arreglo de cubiertas por el sismo", 50 * M),
            _proyecto("CO1.REQ.4", "Dotación de medicamentos para el hospital afectado por el sismo", 90 * M),
        ],
    )  # fmt: skip
    v = libro.sincronizar_proyectos(U)
    assert v["ultima_operacion"]["por_tipo"] == {
        "PROYECTO_ACTUALIZADO": 1,
        "PROYECTO_REGISTRADO": 1,
        "PROYECTOS_SINCRONIZADOS": 1,
    }
    sinc = v["proyectos"]["ultima_sincronizacion"]
    assert (sinc["en_archivo"], sinc["registrados"], sinc["actualizados"], sinc["ausentes"]) == (4, 1, 1, 0)
    p = libro.proyecto("CO1.REQ.1")
    assert p["proyecto"]["adjudicado"] is True and p["proyecto"]["valor_adjudicado"] == 790 * M
    cambio = p["historia"][0]["payload"]["cambios"]
    assert cambio["adjudicado"] == [False, True] and cambio["abierto"] == [True, False]
    assert libro.sincronizar_proyectos(U)["ultima_operacion"]["eventos"] == 0
    assert libro.verificar_cadena()["ok"]


def test_reserva_por_proyecto_toma_su_rubro_y_respeta_el_precio_base(libro):
    v = libro.reservar({"proyecto_id": "CO1.REQ.1", "monto": 500 * M}, U)
    a = v["asignaciones"][0]
    assert (a["rubro_id"], a["municipio_divipola"], a["proyecto_id"]) == ("AGUA_SANEAMIENTO", "66001", "CO1.REQ.1")
    assert a["descripcion"].startswith("REF-CO1.REQ.1")
    with pytest.raises(ErrorCupo) as e:
        libro.reservar({"proyecto_id": "CO1.REQ.1", "monto": 400 * M}, U)
    assert e.value.code == "HARD_BLOCK" and e.value.details["exceso"] == 100 * M
    with pytest.raises(ErrorCupo) as e:
        libro.reservar({"proyecto_id": "CO1.REQ.1", "rubro_id": "SALUD", "monto": 10 * M}, U)
    assert e.value.code == "VALIDATION"
    # sin precio base publicado no hay tope por proyecto, solo el del rubro
    libro.reservar({"proyecto_id": "CO1.REQ.2", "monto": 900 * M}, U)
    # al cerrar, cuenta lo facturado y lo que sobra libera el proyecto
    libro.cerrar_reserva(a["asignacion_id"], {"monto_final": 300 * M}, U)
    libro.reservar({"proyecto_id": "CO1.REQ.1", "monto": 500 * M}, U)
    with pytest.raises(ErrorCupo) as e:
        libro.reservar({"proyecto_id": "NO-EXISTE", "monto": M}, U)
    assert e.value.code == "NOT_FOUND"


def test_proyecto_sin_rubro_se_reclasifica_con_motivo(libro):
    with pytest.raises(ErrorCupo) as e:
        libro.reservar({"proyecto_id": "CO1.REQ.3", "monto": 10 * M}, U)
    assert e.value.code == "VALIDATION"
    with pytest.raises(ErrorCupo):
        libro.reclasificar_proyecto("CO1.REQ.3", {"rubro_id": "VIVIENDA_ALBERGUE", "motivo": ""}, U)
    v = libro.reclasificar_proyecto(
        "CO1.REQ.3", {"rubro_id": "VIVIENDA_ALBERGUE", "motivo": "Cubiertas de viviendas"}, U
    )
    assert v["ultima_operacion"]["por_tipo"] == {"PROYECTO_RECLASIFICADO": 1}
    libro.reservar({"proyecto_id": "CO1.REQ.3", "monto": 10 * M}, U)
    # con cupo reservado ya no se puede mover de rubro
    with pytest.raises(ErrorCupo):
        libro.reclasificar_proyecto("CO1.REQ.3", {"rubro_id": "EDUCACION", "motivo": "Era un colegio"}, U)
    # la reclasificación manual sobrevive a una nueva sincronización
    libro.sincronizar_proyectos(U)
    assert libro.proyecto("CO1.REQ.3")["proyecto"]["rubro_id"] == "VIVIENDA_ALBERGUE"
    historia = libro.eventos(entidad="rubro:VIVIENDA_ALBERGUE")["eventos"]
    assert {e["tipo"] for e in historia} >= {"PROYECTO_RECLASIFICADO", "ASIGNACION", "PROYECTO_REGISTRADO"}


def test_filtros_de_proyectos_y_eventos(libro):
    d = libro.proyectos(rubro="SIN_CLASIFICAR")
    assert d["total"] == 1 and d["proyectos"][0]["proyecto_id"] == "CO1.REQ.3"
    assert libro.proyectos(texto="vivienda")["total"] == 1
    assert libro.proyectos(departamento="Chocó")["total"] == 0
    assert libro.proyectos(limite=2)["proyectos"][0]["precio_base"] == 800 * M
    assert d["facetas"]["rubros"]["AGUA_SANEAMIENTO"] == 1
    sin = libro.eventos(excluir={"PROYECTO_REGISTRADO", "PROYECTOS_SINCRONIZADOS"})
    assert sin["total_filtrado"] == sin["conteo_por_tipo"]["ESTADO_INICIAL"]
    assert libro.eventos(tipo_ledger="NEED_UPDATE")["total_filtrado"] == 4  # 3 proyectos + la sincronización


def test_libro_nuevo_vuelve_a_cargar_los_proyectos(libro):
    libro.reclasificar_proyecto("CO1.REQ.3", {"rubro_id": "EDUCACION", "motivo": "Cubierta de un colegio"}, U)
    v = libro.nuevo_libro("demo", U)
    assert v["proyectos"]["n"] == 3 and v["proyectos"]["sin_clasificar"] == 1
    assert libro.verificar_cadena()["ok"]


def test_procesos_que_ya_no_aparecen_quedan_anotados(libro, archivo):
    _escribir(
        archivo, [_proyecto("CO1.REQ.1", "Reparación de acueducto y alcantarillado afectado por el sismo", 800 * M)]
    )
    v = libro.sincronizar_proyectos(U)
    assert v["ultima_operacion"]["por_tipo"] == {"PROYECTOS_SINCRONIZADOS": 1}
    ev = libro.eventos(tipo="PROYECTOS_SINCRONIZADOS")["eventos"][0]["payload"]
    assert ev["ausentes"] == 2 and ev["ausentes_muestra"] == ["CO1.REQ.2", "CO1.REQ.3"]
    assert v["proyectos"]["n"] == 3  # no se borran: el libro conserva la historia


def test_archivo_invalido(tmp_path):
    ruta = tmp_path / "malo.json"
    _escribir(ruta, [_proyecto("CO1.REQ.1", "Sismo", 1), _proyecto("CO1.REQ.1", "Sismo", 1)])
    with pytest.raises(ErrorCupo):
        cargar_proyectos(ruta)
    ruta.write_text("no es json")
    with pytest.raises(ErrorCupo):
        cargar_proyectos(ruta)


def test_archivo_real_de_secop_es_valido_y_sin_datos_personales():
    datos = cargar_proyectos(REAL)
    assert datos["fuente"]["simulado"] is False and len(datos["proyectos"]) > 100
    texto = REAL.read_text(encoding="utf-8")
    for campo in ("nombre_del_proveedor", "nit_del_proveedor", "nombre_del_adjudicador", "nombre_del_procedimiento"):
        assert campo not in texto
    for p in datos["proyectos"]:
        assert not re.search(r"\d{7,}", p["descripcion"])
        assert not pr.es_contrato_personal(p["descripcion"])
        assert p["municipio_divipola"] is None or re.fullmatch(r"\d{5}", p["municipio_divipola"])


def test_sincronizar_con_otro_archivo_lo_deja_vigente(tmp_path, archivo):
    libro = Libro(tmp_path / "cupos.db", BASE, DEMO)  # sin proyectos configurados
    with pytest.raises(ErrorCupo):
        libro.sincronizar_proyectos(U)
    v = libro.sincronizar_proyectos(U, ruta=archivo)  # el libro se abre en esta misma llamada
    assert v["ultima_operacion"]["por_tipo"] == {"PROYECTO_REGISTRADO": 3, "PROYECTOS_SINCRONIZADOS": 1}
    assert libro.nuevo_libro("base", U)["proyectos"]["n"] == 3


def test_grupos_en_el_libro(libro):
    from backend.services.cupos_libro import GOBIERNO, NACION, grupo_de_orden

    assert grupo_de_orden("Nacional") == NACION and grupo_de_orden("Territorial") == GOBIERNO
    assert grupo_de_orden("Corporación Autónoma") == GOBIERNO and grupo_de_orden(None) is None
    libro.asignar_grupo("UNGRD@ejemplo.gov.co", NACION, "admin")
    assert libro.grupo_de("ungrd@ejemplo.gov.co") == NACION
    v = libro.aportar(
        {"actor_nombre": "Donante", "tipo_actor": "PRIVADO", "tipo_aporte": "GENERAL", "monto": M},
        "ungrd@ejemplo.gov.co",
    )
    ev = libro.eventos(limite=1)["eventos"][0]
    assert ev["tipo"] == "APORTE" and ev["payload"]["grupo_actor"] == NACION and v["version"] == ev["seq"]
    # sin grupo no se marca nada
    libro.aportar({"actor_nombre": "Donante", "tipo_actor": "PRIVADO", "tipo_aporte": "GENERAL", "monto": M}, U)
    assert "grupo_actor" not in libro.eventos(limite=1)["eventos"][0]["payload"]
    # el escenario demo marca quién hace cada paso
    libro.nuevo_libro("demo", U)
    pasos = [
        e
        for e in libro.eventos(limite=300)["eventos"]
        if e["payload"].get("simulado") and e["tipo"] != "PROYECTO_REGISTRADO"
    ]
    por_tipo = {e["tipo"]: e["payload"].get("grupo_actor") for e in pasos}
    assert por_tipo["NECESIDAD_REGISTRADA"] == GOBIERNO and por_tipo["NECESIDAD_VERIFICADA"] == NACION
    assert por_tipo["ASIGNACION"] == NACION
    assert libro.verificar_cadena()["ok"]
