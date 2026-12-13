"""Pruebas del libro de eventos: cupos, bloqueos, déficit, aprobación y auditoría."""

import sqlite3
import threading
from pathlib import Path

import pytest

from backend.services import budget_engine as be
from backend.services.cupos_libro import ErrorCupo, Libro

RAIZ = Path(__file__).resolve().parents[2]
BASE = RAIZ / "data" / "diagnostico_actual_sismo_2026.json"
DEMO = RAIZ / "data" / "demo" / "cupos_escenario_demo.json"
M = 1_000_000
U1, U2 = "territorio@ejemplo.gov.co", "coordinador@ejemplo.gov.co"


@pytest.fixture
def libro(tmp_path):
    return Libro(tmp_path / "cupos.db", BASE, DEMO)


def _rubro(vista, rubro_id):
    return next(r for r in vista["rubros"] if r["rubro_id"] == rubro_id)


def test_estado_inicial_reproduce_los_cupos_de_la_politica(libro):
    v = libro.vista()
    assert v["totales"]["total"] == 16_300_000 * M
    assert v["totales"]["dirigido"] == 700_000 * M
    assert _rubro(v, "VIVIENDA_ALBERGUE")["vigente"]["tope"] == 5_705_000 * M
    assert _rubro(v, "REACTIVACION_PRODUCTIVA")["vigente"]["disponible"] == 3_724_928 * M
    assert _rubro(v, "SALUD")["vigente"]["tope"] == 1_956_000 * M
    assert v["tope_vigente"]["modo"] == "MANUAL_OVERRIDE"
    assert v["recalculo"]["sugerido"] is True
    assert any("PRIVADO_ONG" in a for a in v["advertencias"])
    assert all(r["variables"]["estimadas"] for r in v["rubros"])


def test_aporte_general_escala_con_los_porcentajes_vigentes(libro):
    antes = libro.vista()
    v = libro.aportar(
        {"actor_nombre": "Donante Uno", "tipo_actor": "PRIVADO", "tipo_aporte": "GENERAL", "monto": 1_630_000 * M},
        U2,
    )
    assert v["totales"]["total"] == 17_930_000 * M
    salud_antes = _rubro(antes, "SALUD")["vigente"]["tope"]
    assert _rubro(v, "SALUD")["vigente"]["tope"] > salud_antes
    assert "Entró plata nueva" in v["recalculo"]["motivos"]


def test_aporte_dirigido_solo_sube_su_rubro(libro):
    antes = {r["rubro_id"]: r["vigente"]["tope"] for r in libro.vista()["rubros"]}
    v = libro.aportar(
        {
            "actor_nombre": "Fundación Agua",
            "tipo_actor": "ONG",
            "tipo_aporte": "DIRIGIDO",
            "rubro_id": "AGUA_SANEAMIENTO",
            "monto": 500_000 * M,
        },
        U2,
    )
    for r in v["rubros"]:
        delta = 500_000 * M if r["rubro_id"] == "AGUA_SANEAMIENTO" else 0
        assert r["vigente"]["tope"] == antes[r["rubro_id"]] + delta


def test_reserva_descuenta_bloquea_al_llenarse_y_no_recalcula(libro):
    salud = _rubro(libro.vista(), "SALUD")["vigente"]
    v = libro.reservar({"rubro_id": "SALUD", "monto": salud["disponible"], "descripcion": "Insumos médicos"}, U1)
    r = _rubro(v, "SALUD")
    assert r["vigente"]["estado"] == be.BLOCKED_CAP and r["vigente"]["disponible"] == 0
    assert r["vigente"]["tope"] == salud["tope"], "una compra no mueve el tope"
    assert v["tope_vigente"]["seq"] == 1, "ni los porcentajes"
    with pytest.raises(ErrorCupo) as e:
        libro.reservar({"rubro_id": "SALUD", "monto": 1, "descripcion": "Otra compra"}, U1)
    assert e.value.code == "HARD_BLOCK" and e.value.http_status == 409


def test_reserva_por_encima_del_disponible_se_bloquea(libro):
    disponible = _rubro(libro.vista(), "AGUA_SANEAMIENTO")["vigente"]["disponible"]
    with pytest.raises(ErrorCupo) as e:
        libro.reservar({"rubro_id": "AGUA_SANEAMIENTO", "monto": disponible + 1, "descripcion": "Carrotanques"}, U1)
    assert e.value.code == "HARD_BLOCK" and e.value.details["faltante"] == 1


def test_cierre_con_remanente_devuelve_el_cupo(libro):
    v = libro.reservar({"rubro_id": "VIAS_INFRAESTRUCTURA", "monto": 100 * M, "descripcion": "Escombros"}, U1)
    disponible = _rubro(v, "VIAS_INFRAESTRUCTURA")["vigente"]["disponible"]
    v = libro.cerrar_reserva("A-0001", {"monto_final": 92 * M}, U2)
    assert _rubro(v, "VIAS_INFRAESTRUCTURA")["vigente"]["disponible"] == disponible + 8 * M
    assert v["asignaciones"][0]["estado"] == "CLOSED" and v["asignaciones"][0]["remanente"] == 8 * M
    with pytest.raises(ErrorCupo):
        libro.cerrar_reserva("A-0001", {"monto_final": 1}, U2)


def test_retiro_de_aporte_congela_rubro_sin_cancelar_contratos(libro):
    v = libro.reservar({"rubro_id": "SALUD", "monto": 1_500_000 * M, "descripcion": "Hospital de campaña"}, U1)
    v = libro.retirar(
        {
            "actor_id": "FONDO_MILAGRO_BASE",
            "tipo_aporte": "GENERAL",
            "monto": 8_000_000 * M,
            "motivo": "Recorte del Fondo",
        },
        U2,
    )
    salud = _rubro(v, "SALUD")
    assert salud["vigente"]["estado"] == be.FROZEN_DEFICIT and salud["vigente"]["deficit"] > 0
    assert salud["obligado"] == 1_548_145 * M, "lo obligado no se toca"
    with pytest.raises(ErrorCupo) as e:
        libro.reservar({"rubro_id": "SALUD", "monto": 1, "descripcion": "Más insumos"}, U1)
    assert e.value.code == "HARD_BLOCK"
    # El coordinador inyecta plata y aprueba: sale del déficit
    libro.aportar({"actor_id": "FONDO_MILAGRO_BASE", "tipo_aporte": "GENERAL", "monto": 8_000_000 * M}, U2)
    v = libro.aprobar_propuesta({"motivo": "Restituir el recorte"}, U2)
    assert _rubro(v, "SALUD")["vigente"]["estado"] != be.FROZEN_DEFICIT


def test_aprobar_propuesta_aplica_los_topes_sugeridos(libro):
    v0 = libro.vista()
    sugeridos = {r["rubro_id"]: r["propuesta"]["tope"] for r in v0["rubros"]}
    v = libro.aprobar_propuesta({"motivo": "Aplicar priorización difusa", "version": v0["version"]}, U2)
    assert {r["rubro_id"]: r["vigente"]["tope"] for r in v["rubros"]} == sugeridos
    assert v["tope_vigente"]["modo"] == "FUZZY_AUTO" and v["tope_vigente"]["usuario"] == U2
    assert v["recalculo"]["sugerido"] is False


def test_aprobar_con_version_vieja_es_conflicto(libro):
    v0 = libro.vista()
    libro.aportar({"actor_id": "PGN_ADICION_2026", "tipo_aporte": "GENERAL", "monto": 10 * M}, U2)
    with pytest.raises(ErrorCupo) as e:
        libro.aprobar_propuesta({"motivo": "Aplicar", "version": v0["version"]}, U2)
    assert e.value.code == "CONFLICT"


def test_ajuste_manual_exige_motivo_y_avisa_deficit(libro):
    libro.reservar({"rubro_id": "EDUCACION", "monto": 2_000_000 * M, "descripcion": "Aulas temporales"}, U1)
    with pytest.raises(ErrorCupo):
        libro.fijar_manual({"porcentajes": {"EDUCACION": 5}}, U2)
    pct = {
        "VIVIENDA_ALBERGUE": 40,
        "EDUCACION": 5,
        "SALUD": 15,
        "AGUA_SANEAMIENTO": 15,
        "VIAS_INFRAESTRUCTURA": 10,
        "REACTIVACION_PRODUCTIVA": 15,
    }
    v = libro.fijar_manual({"porcentajes": pct, "motivo": "Reasignación del comité"}, U2)
    assert _rubro(v, "EDUCACION")["vigente"]["estado"] == be.FROZEN_DEFICIT
    assert v["tope_vigente"]["modo"] == "MANUAL_OVERRIDE"
    eventos = libro.eventos()["eventos"]
    assert eventos[0]["tipo"] == "TOPE_MANUAL" and eventos[0]["payload"]["quedan_en_deficit"] == ["EDUCACION"]


def test_necesidad_solo_cuenta_cuando_se_verifica(libro):
    antes = _rubro(libro.vista(), "AGUA_SANEAMIENTO")["necesidad"]
    v = libro.registrar_necesidad(
        {
            "rubro_id": "AGUA_SANEAMIENTO",
            "monto": 300_000 * M,
            "municipio_divipola": "27660",
            "descripcion": "Acueductos rurales",
        },
        U1,
    )
    assert _rubro(v, "AGUA_SANEAMIENTO")["necesidad"] == antes
    v = libro.verificar_necesidad("N-0001", U2)
    assert _rubro(v, "AGUA_SANEAMIENTO")["necesidad"] == antes + 300_000 * M
    assert v["necesidades"][0]["estado"] == "VERIFICADA_UNGRD"


def test_doble_validacion_cuando_se_exige(tmp_path):
    libro = Libro(tmp_path / "c.db", BASE, exigir_doble_validacion=True)
    libro.registrar_necesidad({"rubro_id": "SALUD", "monto": 10 * M, "descripcion": "Puesto de salud"}, U1)
    with pytest.raises(ErrorCupo) as e:
        libro.verificar_necesidad("N-0001", U1)
    assert e.value.code == "FORBIDDEN"
    libro.verificar_necesidad("N-0001", U2)


def test_parametros_cambian_la_propuesta_no_los_topes(libro):
    v0 = libro.vista()
    v = libro.fijar_parametros({"pisos_pct": {"SALUD": 12}, "motivo": "Proteger salud (P1 humanitario)"}, U2)
    assert _rubro(v, "SALUD")["propuesta"]["pct_total"] >= 12
    assert _rubro(v, "SALUD")["vigente"]["tope"] == _rubro(v0, "SALUD")["vigente"]["tope"]
    with pytest.raises(ErrorCupo):
        libro.fijar_parametros({"exponente": 7, "motivo": "Probar"}, U2)


def test_cadena_de_hashes_detecta_alteraciones(libro):
    libro.aportar({"actor_id": "PGN_ADICION_2026", "tipo_aporte": "GENERAL", "monto": 5 * M}, U2)
    assert libro.verificar_cadena()["ok"] is True
    with sqlite3.connect(libro.ruta_db) as conn:
        conn.execute("UPDATE cupos_eventos SET payload = replace(payload, '5000000', '9000000') WHERE seq = 2")
    resultado = libro.verificar_cadena()
    assert resultado["ok"] is False and resultado["falla_en"]["seq"] == 2


def test_reservas_concurrentes_nunca_pasan_el_cupo(libro):
    disponible = _rubro(libro.vista(), "SALUD")["vigente"]["disponible"]
    monto = disponible // 10 + 1  # caben 9, no 10
    exitos, bloqueos = [], []

    def intentar():
        try:
            libro.reservar({"rubro_id": "SALUD", "monto": monto, "descripcion": "Compra concurrente"}, U1)
            exitos.append(1)
        except ErrorCupo as e:
            bloqueos.append(e.code)

    hilos = [threading.Thread(target=intentar) for _ in range(40)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert len(exitos) == 9 and len(bloqueos) == 31 and set(bloqueos) == {"HARD_BLOCK"}
    assert _rubro(libro.vista(), "SALUD")["vigente"]["disponible"] == disponible - 9 * monto


def test_nuevo_libro_demo_conserva_la_historia(libro):
    libro.aportar({"actor_id": "PGN_ADICION_2026", "tipo_aporte": "GENERAL", "monto": 5 * M}, U2)
    v = libro.nuevo_libro("demo", U2)
    assert v["libro"] == 2 and v["simulado"] is True
    assert _rubro(v, "SALUD")["vigente"]["tope"] > 0
    assert v["asignaciones"] and all(a["simulado"] for a in v["asignaciones"])
    assert any(n["estado"] == "VERIFICADA_UNGRD" for n in v["necesidades"])
    assert v["recalculo"]["sugerido"] is True
    assert libro.verificar_cadena()["ok"] is True
    assert libro.eventos(libro=1)["eventos"], "el libro anterior sigue ahí"


def test_entradas_invalidas(libro):
    casos = [
        (libro.aportar, {"actor_nombre": "X", "tipo_actor": "PRIVADO", "tipo_aporte": "GENERAL", "monto": 10}),
        (libro.aportar, {"actor_nombre": "Donante", "tipo_actor": "MARCIANO", "tipo_aporte": "GENERAL", "monto": 10}),
        (libro.aportar, {"actor_nombre": "Donante", "tipo_actor": "PRIVADO", "tipo_aporte": "GENERAL", "monto": 10.5}),
        (libro.reservar, {"rubro_id": "NO_EXISTE", "monto": 10, "descripcion": "Compra"}),
        (libro.reservar, {"rubro_id": "SALUD", "monto": 10, "descripcion": "Compra", "municipio_divipola": "123"}),
        (libro.retirar, {"actor_id": "PGN_ADICION_2026", "monto": 10**15, "motivo": "Recorte grande"}),
    ]
    for funcion, datos in casos:
        with pytest.raises(ErrorCupo):
            funcion(datos, U2)
    assert libro.vista()["version"] == 1, "ninguna operación inválida dejó evento"


def test_ajuste_manual_con_los_porcentajes_vigentes_no_cambia_topes(libro):
    v0 = libro.vista()
    pct = {r["rubro_id"]: r["vigente"]["pct_bolsa_general"] for r in v0["rubros"]}
    v = libro.fijar_manual({"porcentajes": pct, "motivo": "Confirmar los porcentajes vigentes"}, U2)
    # Un % con 4 decimales tiene precisión de 0,0001 % de la bolsa general (15,6 millones aquí)
    precision = v0["totales"]["general"] // 1_000_000
    for antes, despues in zip(v0["rubros"], v["rubros"]):
        assert abs(antes["vigente"]["tope"] - despues["vigente"]["tope"]) <= precision


def test_actor_nuevo_con_tildes(libro):
    v = libro.aportar(
        {"actor_nombre": "Cooperación Española", "tipo_actor": "ONG", "tipo_aporte": "GENERAL", "monto": 10 * M}, U2
    )
    assert any(a["actor_id"] == "COOPERACION_ESPANOLA" for a in v["actores"])
