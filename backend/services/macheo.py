"""Macheo proveedor → proyecto: compuertas, similitud explicable y grupos de proyectos.

Tres pasos, en este orden:

1. **Compuertas del proveedor** (debida diligencia). Sin consulta terminada no se
   recomienda nada. Lista vinculante (ONU, Procuraduría/SIRI, Contraloría) o matrícula
   RUES no activa o sin renovar = HARD_BLOCK. Listas no vinculantes (PEP, OFAC, …),
   multas en SECOP, empresa creada cerca del sismo o sin registro en RUES =
   SOFT_ALERT_AUDIT: se recomienda, pero un auditor debe dar el aval.
2. **Reglas por proyecto**: abierto; dentro de su **capacidad financiera**, calculada con los
   estados financieros que la empresa reporta a la Cámara de Comercio (RUES): patrimonio
   positivo, índice de endeudamiento y rentabilidad del patrimonio (indicadores del RUP,
   Decreto 1082 de 2015) y un patrimonio de al menos `patrimonio_min_fraccion` del precio
   base. Sin estados financieros verificables no se puede postular a nada. Además, dentro
   de la capacidad probada en SECOP (`capacidad_factor` × su mayor contrato, o
   `capacidad_piso` si no tiene historial); las obras grandes exigen inscripción como
   proponente (RUP). Los umbrales son parámetros de esta plataforma, a la vista de todos.
3. **Puntaje 0–100**, suma ponderada de cuatro similitudes, cada una con su explicación:
   - actividad: qué familias UNSPSC contratan en la práctica las empresas con su CIIU
     (aprendido de contratos reales SECOP II × RUES, `data/demo/afinidad_ciiu_unspsc.json`);
   - experiencia: los UNSPSC de sus propios contratos;
   - texto: TF-IDF del objeto social y sus contratos frente a la descripción del proyecto;
   - cercanía: mismo municipio o departamento (favorece al proveedor local).
   Si un componente no tiene datos (p. ej. sin historial) los pesos se reparten entre los
   demás y el resultado lo dice.

Los proyectos se agrupan con k-means esférico (TF-IDF + familia UNSPSC) para mostrarle a
cada proveedor en qué grupos de proyectos encaja. Todo es determinista.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import ClassVar

import numpy as np

from backend.services import proyectos as pr

VERSION_REGLAS = "macheo-2026-12-13.2"
FECHA_EVENTO = date(2026, 8, 10)

PARAMETROS = {
    "pesos": {"actividad": 0.40, "experiencia": 0.25, "texto": 0.20, "cercania": 0.15},
    "umbral_recomendacion": 50,
    "capacidad_factor": 3,
    "capacidad_piso": 200_000_000,
    "rup_desde": 1_000_000_000,
    "empresa_nueva_dias": 90,
    "grupos": 14,
    # Capacidad financiera (RUES). Cada entidad fija estos umbrales en su pliego; aquí son
    # fijos para todo el sismo y se muestran a la empresa junto con su resultado.
    "financiero": {
        "patrimonio_min_fraccion": 0.5,  # el patrimonio debe ser al menos la mitad del precio base
        "endeudamiento_max": 0.70,  # pasivo total / activo total
        "rentabilidad_min": 0.0,  # utilidad / patrimonio: sin pérdidas
        "antiguedad_max_anos": 2,  # estados financieros más viejos no cuentan
    },
}

# Segmentos financieros: tamaño de un proceso por su precio base (pesos COP). Una empresa
# alcanza los segmentos que cubre su capacidad financiera.
SEGMENTOS = (
    ("S1", "Hasta $50 millones", 50_000_000),
    ("S2", "De $50 a $200 millones", 200_000_000),
    ("S3", "De $200 a $1.000 millones", 1_000_000_000),
    ("S4", "De $1.000 a $5.000 millones", 5_000_000_000),
    ("S5", "Más de $5.000 millones", None),
)
# Los procesos sin precio base publicado en SECOP II van aparte: a ellos no se les puede
# medir el tope, así que solo se exige que la empresa sea financieramente apta.
SIN_PRECIO = ("SP", "Sin precio base publicado")
CIFRAS_FINANCIERAS = ("ano", "activos", "pasivos", "patrimonio", "ingresos", "utilidad")

# Mismo criterio que el adaptador de listas de B3 (backend/services/restrictive_lists.py,
# rama feat/vendors): ONU, SIRI (Procuraduría) y Contraloría son vinculantes.
LISTAS_VINCULANTES = {"onu": "ONU", "procuraduria": "SIRI", "contraloria": "CONTRALORIA"}
HIT = {"coincidencia", "coincidencia_nombre"}
ESTADOS_EN_CURSO = {"pending", "running", "queued"}

PASS, SOFT, HARD, PENDIENTE = "PASS", "SOFT_ALERT_AUDIT", "HARD_BLOCK", "PENDIENTE"
RIESGO = {PASS: "BAJO", SOFT: "MEDIO", HARD: "ALTO"}

SECCIONES_CIIU = [  # CIIU Rev. 4 A.C. (DANE): división → sección
    (1, 3, "Agricultura, ganadería, silvicultura y pesca"),
    (5, 9, "Explotación de minas y canteras"),
    (10, 33, "Industrias manufactureras"),
    (35, 35, "Electricidad, gas y vapor"),
    (36, 39, "Agua, alcantarillado y gestión de desechos"),
    (41, 43, "Construcción"),
    (45, 47, "Comercio y reparación de vehículos"),
    (49, 53, "Transporte y almacenamiento"),
    (55, 56, "Alojamiento y servicios de comida"),
    (58, 63, "Información y comunicaciones"),
    (64, 66, "Actividades financieras y de seguros"),
    (68, 68, "Actividades inmobiliarias"),
    (69, 75, "Actividades profesionales, científicas y técnicas"),
    (77, 82, "Servicios administrativos y de apoyo"),
    (84, 84, "Administración pública y defensa"),
    (85, 85, "Educación"),
    (86, 88, "Salud humana y asistencia social"),
    (90, 93, "Actividades artísticas y de entretenimiento"),
    (94, 96, "Otras actividades de servicios"),
    (97, 98, "Actividades de los hogares"),
    (99, 99, "Organizaciones extraterritoriales"),
]


def seccion_ciiu(ciiu: str) -> str | None:
    try:
        d = int(str(ciiu)[:2])
    except ValueError:
        return None
    return next((n for a, b, n in SECCIONES_CIIU if a <= d <= b), None)


# ── 1. Debida diligencia ──────────────────────────────────────────────


def debida_diligencia(consulta: dict | None) -> dict:
    """Resume la consulta de listas de CumplimientoPRO (job de la postulación).

    `consulta` = {"status": ..., "resultados": [{lista_id, estado, encontrados, es_empresa?,
    representante?...}]}. La salida no lleva nombres ni documentos: solo listas, estados y
    el hash de la evidencia (la evidencia queda fuera de cadena).
    """
    if not consulta:
        return {"estado": "SIN_CONSULTA"}
    status = consulta.get("status")
    if status in ESTADOS_EN_CURSO:
        return {"estado": "EN_CURSO", "status": status}
    if status != "done":
        return {"estado": "ERROR", "status": status}
    resultados = consulta.get("resultados") or []
    vinculantes_hit, no_vinculantes_hit, sin_consultar, consultadas = set(), set(), set(), set()
    conteo: Counter = Counter()
    for r in resultados:
        lista, estado = str(r.get("lista_id") or ""), r.get("estado")
        conteo[estado or "no_consultada"] += 1
        sujeto = "empresa" if r.get("es_empresa") else "representante"
        if estado in HIT:
            (vinculantes_hit if lista in LISTAS_VINCULANTES else no_vinculantes_hit).add(f"{lista}:{sujeto}")
            if lista in LISTAS_VINCULANTES:
                consultadas.add(lista)
        elif lista in LISTAS_VINCULANTES:
            if estado == "limpio":
                consultadas.add(lista)
            elif estado == "no_consultada" or not estado:
                sin_consultar.add(lista)
    faltantes = sorted(set(LISTAS_VINCULANTES) - consultadas - sin_consultar)
    evidencia = sorted(
        (str(r.get("lista_id")), str(r.get("estado")), int(r.get("encontrados") or 0), bool(r.get("es_empresa")))
        for r in resultados
    )
    return {
        "estado": "TERMINADA",
        "financieros_rues": financieros_consulta(consulta),
        "vinculante_hit": bool(vinculantes_hit),
        "vinculantes": sorted(vinculantes_hit),
        "no_vinculantes": sorted(no_vinculantes_hit),
        "vinculantes_sin_consultar": sorted(sin_consultar),
        "vinculantes_faltantes": faltantes,
        "listas": dict(sorted(conteo.items())),
        "evidence_hash": hashlib.sha256(json.dumps(evidencia, separators=(",", ":")).encode()).hexdigest(),
    }


def _numero(v) -> int | None:
    if v in (None, "") or isinstance(v, bool):
        return None
    try:
        f = float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return round(f) if math.isfinite(f) else None


def _limpiar_financieros(fin) -> dict | None:
    """Solo las cifras de la empresa (persona jurídica), como enteros en pesos."""
    if not isinstance(fin, dict):
        return None
    out = {k: _numero(fin.get(k)) for k in CIFRAS_FINANCIERAS}
    return out if any(out[k] is not None for k in ("activos", "pasivos", "patrimonio")) else None


def financieros_consulta(consulta: dict | None) -> dict | None:
    """Estados financieros que trajo la consulta de RUES por Croma dentro de la verificación."""
    for r in (consulta or {}).get("resultados") or []:
        if not isinstance(r, dict) or r.get("lista_id") != "rues_croma":
            continue
        candidatos = [(r.get("rues") or {}).get("financieros") if isinstance(r.get("rues"), dict) else None]
        candidatos += [x.get("financieros") for x in r.get("registros") or [] if isinstance(x, dict)]
        for fin in candidatos:
            limpio = _limpiar_financieros(fin)
            if limpio:
                return limpio
    return None


def segmento(valor) -> dict | None:
    """Segmento financiero de un valor en pesos (precio base de un proceso o capacidad de una empresa)."""
    v = _numero(valor)
    if not v or v <= 0:
        return None
    for sid, nombre, hasta in SEGMENTOS:
        if hasta is None or v <= hasta:
            return {"id": sid, "nombre": nombre}
    return None


def _pesos(v: int) -> str:
    return f"${v:,}".replace(",", ".")


def financiero(rues: dict | None, diligencia: dict, hoy: date | None = None) -> dict:
    """Capacidad financiera con los estados financieros reportados a la Cámara de Comercio (RUES).

    Indicadores del RUP: patrimonio, índice de endeudamiento (pasivo / activo) y rentabilidad
    del patrimonio (utilidad / patrimonio). Si cumple, puede tomar procesos cuyo precio base
    no pase de patrimonio / `patrimonio_min_fraccion`. Cada indicador dice su valor, su regla
    y si cumple; `hash` es el SHA-256 de las cifras usadas, para verificarlas después.
    """
    hoy = hoy or date.today()
    p = PARAMETROS["financiero"]
    fin, fuente = None, None
    if isinstance(rues, dict) and _limpiar_financieros(rues.get("financieros")):
        fin, fuente = _limpiar_financieros(rues.get("financieros")), "RUES (Cámara de Comercio) por Croma"
    elif (diligencia or {}).get("financieros_rues"):
        fin, fuente = diligencia["financieros_rues"], "RUES (Cámara de Comercio) por Croma, en la verificación"
    base = {
        "verificado": False,
        "apto": False,
        "capacidad": 0,
        "segmento": None,
        "fuente": fuente,
        "indicadores": [],
        "hash": None,
        "endeudamiento": None,
        "rentabilidad_patrimonio": None,
        **{k: (fin or {}).get(k) for k in CIFRAS_FINANCIERAS},
    }
    if not fin:
        return {**base, "motivo": "La Cámara de Comercio (RUES) no reporta estados financieros de la empresa."}
    base["hash"] = hashlib.sha256(
        json.dumps({k: fin.get(k) for k in CIFRAS_FINANCIERAS}, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    ano, desde = fin.get("ano"), hoy.year - p["antiguedad_max_anos"]
    if ano and ano < desde:
        return {**base, "motivo": f"Los estados financieros reportados son de {ano}; se exigen de {desde} en adelante."}

    activos, pasivos, patrimonio, utilidad = (fin.get(k) for k in ("activos", "pasivos", "patrimonio", "utilidad"))
    if patrimonio is None and activos is not None and pasivos is not None:
        patrimonio = activos - pasivos
    endeudamiento = round(pasivos / activos, 4) if activos and activos > 0 and pasivos is not None else None
    rentabilidad = round(utilidad / patrimonio, 4) if utilidad is not None and patrimonio and patrimonio > 0 else None
    tope_end, tope_rent = p["endeudamiento_max"], p["rentabilidad_min"]
    indicadores = [
        {
            "clave": "patrimonio",
            "nombre": "Patrimonio",
            "valor": patrimonio,
            "regla": "mayor que $0",
            "requerido": True,
            "cumple": None if patrimonio is None else patrimonio > 0,
            "detalle": "RUES no reporta el patrimonio"
            if patrimonio is None
            else f"patrimonio de {_pesos(patrimonio)}" + ("" if patrimonio > 0 else " (negativo o en cero)"),
        },
        {
            "clave": "endeudamiento",
            "nombre": "Índice de endeudamiento",
            "valor": endeudamiento,
            "regla": f"pasivo / activo de {tope_end:.0%} o menos",
            "requerido": True,
            "cumple": None if endeudamiento is None else endeudamiento <= tope_end,
            "detalle": "RUES no reporta activos y pasivos para calcularlo"
            if endeudamiento is None
            else f"endeudamiento de {endeudamiento:.0%}"
            + ("" if endeudamiento <= tope_end else f" (máximo {tope_end:.0%})"),
        },
        {
            "clave": "rentabilidad_patrimonio",
            "nombre": "Rentabilidad del patrimonio",
            "valor": rentabilidad,
            "regla": f"utilidad / patrimonio de {tope_rent:.0%} o más (sin pérdidas)",
            "requerido": False,
            "cumple": None if rentabilidad is None else rentabilidad >= tope_rent,
            "detalle": "RUES no reporta la utilidad: no se evaluó"
            if rentabilidad is None
            else f"rentabilidad del patrimonio de {rentabilidad:.1%}"
            + ("" if rentabilidad >= tope_rent else " (reporta pérdidas)"),
        },
    ]
    apto = all(i["cumple"] is True for i in indicadores if i["requerido"]) and not any(
        i["cumple"] is False for i in indicadores
    )
    capacidad = int(patrimonio / p["patrimonio_min_fraccion"]) if apto else 0
    resultado = {
        **base,
        "patrimonio": patrimonio,
        "verificado": True,
        "apto": apto,
        "endeudamiento": endeudamiento,
        "rentabilidad_patrimonio": rentabilidad,
        "indicadores": indicadores,
        "capacidad": capacidad,
        "segmento": segmento(capacidad),
    }
    if not apto:
        fallas = [i["detalle"] for i in indicadores if i["cumple"] is False or (i["requerido"] and i["cumple"] is None)]
        resultado["motivo"] = "No cumple los indicadores financieros: " + "; ".join(fallas) + "."
    return resultado


def compuertas(diligencia: dict, abiertos: dict, hoy: date | None = None) -> dict:
    """Hallazgos del proveedor y su semáforo. `abiertos` = proveedores_secop.datos_proveedor()."""
    hoy = hoy or date.today()
    h: list[dict] = []

    def hallazgo(codigo, nivel, mensaje):
        h.append({"codigo": codigo, "nivel": nivel, "mensaje": mensaje})

    est = diligencia.get("estado")
    if est == "SIN_CONSULTA":
        hallazgo("DD_PENDIENTE", PENDIENTE, "Falta enviar la postulación para consultar las listas restrictivas.")
    elif est == "EN_CURSO":
        hallazgo("DD_PENDIENTE", PENDIENTE, "La consulta de listas restrictivas está en curso.")
    elif est != "TERMINADA":
        hallazgo(
            "DD_ERROR",
            PENDIENTE,
            "La consulta de listas restrictivas terminó con error y no pudo verificarse: repita la consulta.",
        )
    else:
        if diligencia.get("vinculante_hit"):
            nombres = sorted({LISTAS_VINCULANTES[x.split(":")[0]] for x in diligencia["vinculantes"]})
            hallazgo("LISTA_VINCULANTE", HARD, f"Coincidencia en lista vinculante: {', '.join(nombres)}.")
        incompletas = sorted(
            set(diligencia.get("vinculantes_sin_consultar") or []) | set(diligencia.get("vinculantes_faltantes") or [])
        )
        if incompletas:
            nombres = sorted(LISTAS_VINCULANTES[x] for x in incompletas if x in LISTAS_VINCULANTES)
            hallazgo("DD_INCOMPLETA", PENDIENTE, f"No se pudo consultar {', '.join(nombres)}: repita la consulta.")
        elif not diligencia.get("listas"):
            hallazgo(
                "DD_INCOMPLETA",
                PENDIENTE,
                "La consulta de listas restrictivas no devolvió resultados verificables: repita la consulta.",
            )
        if diligencia.get("no_vinculantes"):
            listas = sorted({x.split(":")[0] for x in diligencia["no_vinculantes"]})
            hallazgo(
                "LISTA_NO_VINCULANTE",
                SOFT,
                f"Coincidencia en listas no vinculantes ({', '.join(listas)}): requiere aval.",
            )

    rues = abiertos.get("rues")
    errores = abiertos.get("errores") or {}
    if "rues" in errores:
        hallazgo(
            "RUES_NO_DISPONIBLE", SOFT, "No se pudo consultar RUES; verifique el certificado de Cámara de Comercio."
        )
    elif not rues:
        hallazgo("RUES_NO_ENCONTRADO", SOFT, "El NIT no aparece en RUES como persona jurídica.")
    else:
        if rues.get("estado_matricula") != "ACTIVA":
            hallazgo(
                "RUES_INACTIVA",
                HARD,
                f"Matrícula mercantil {str(rues.get('estado_matricula') or 'sin estado').lower()}.",
            )
        renovado = rues.get("ultimo_ano_renovado")
        try:
            renovado_int = int(renovado) if renovado not in (None, "") and not isinstance(renovado, bool) else 0
        except (TypeError, ValueError):
            renovado_int = 0
        if renovado_int <= 0:
            hallazgo("RUES_SIN_RENOVAR", HARD, "La matrícula no registra año de renovación en RUES.")
        elif renovado_int < hoy.year - 1:
            hallazgo("RUES_SIN_RENOVAR", HARD, f"La matrícula no se renueva desde {renovado_int}.")
        fm = _fecha(rues.get("fecha_matricula"))
        if fm and fm >= FECHA_EVENTO - timedelta(days=PARAMETROS["empresa_nueva_dias"]):
            hallazgo(
                "EMPRESA_NUEVA",
                SOFT,
                f"Matriculada el {fm.isoformat()}, cerca o después del sismo: solo proyectos pequeños y con aval.",
            )
    sanciones = abiertos.get("sanciones") or []
    if sanciones:
        tipos = Counter(s.get("sancion") or "otra" for s in sanciones)
        hallazgo(
            "SANCIONES_SECOP",
            SOFT,
            "Antecedentes en SECOP II: " + ", ".join(f"{n} {t.lower()}" for t, n in tipos.items()) + ".",
        )

    niveles = {x["nivel"] for x in h}
    semaforo = HARD if HARD in niveles else PENDIENTE if PENDIENTE in niveles else SOFT if SOFT in niveles else PASS
    return {
        "semaforo": semaforo,
        "riesgo": RIESGO.get(semaforo),
        "habilitado": semaforo in (PASS, SOFT),
        "requiere_aval": semaforo == SOFT,
        "hallazgos": h,
    }


# ── 2. Perfil del proveedor ───────────────────────────────────────────


def perfil(postulacion: dict, abiertos: dict, diligencia: dict, hoy: date | None = None) -> dict:
    """Características del proveedor que usa el macheo (sin datos personales)."""
    rues = abiertos.get("rues") or {}
    contratos = [c for c in abiertos.get("contratos") or [] if c.get("familia")]
    registro = abiertos.get("registro_secop") or {}
    familias = Counter(c["familia"] for c in contratos)
    if registro.get("familia"):
        familias[registro["familia"]] += 0  # se registra como categoría principal sin contar contratos
    clases = Counter((c.get("unspsc") or "")[:6] for c in contratos if c.get("unspsc"))
    deptos = Counter(d for d in (lugar(c.get("departamento")) for c in contratos) if d)
    valores = [c["valor"] for c in contratos if c.get("valor")]
    ubic = [x for x in (lugar(registro.get("municipio")), lugar(postulacion.get("ciudad"))) if x]
    nueva = any(x["codigo"] == "EMPRESA_NUEVA" for x in compuertas(diligencia, abiertos, hoy)["hallazgos"])
    return {
        "nit": postulacion.get("nit"),
        "razon_social": postulacion.get("razon_social"),
        "ciiu": rues.get("ciiu") or [],
        "ciiu_secciones": sorted({s for s in (seccion_ciiu(c) for c in rues.get("ciiu") or []) if s}),
        "inscrito_proponente": bool(rues.get("inscrito_proponente")),
        "categoria_secop": registro.get("familia"),
        "categoria_secop_nombre": registro.get("categoria"),
        "experiencia": {
            "contratos": len(contratos),
            "familias": dict(familias.most_common()),
            "clases": dict(clases.most_common(30)),
            "mayor_contrato": max(valores) if valores else 0,
            "total_contratado": sum(valores),
        },
        "departamentos": [d for d, _ in deptos.most_common(5)],
        "departamento": lugar(registro.get("departamento")) or (deptos.most_common(1)[0][0] if deptos else None),
        "municipios": ubic,
        "capacidad": _capacidad(max(valores) if valores else 0, nueva),
        "empresa_nueva": nueva,
        "financiero": financiero(rues, diligencia, hoy),
        "texto": " ".join(
            [postulacion.get("objeto_social") or ""] * 2 + [c.get("objeto") or "" for c in contratos[:40]]
        ).strip(),
    }


def _capacidad(mayor: int, nueva: bool) -> int:
    piso = PARAMETROS["capacidad_piso"]
    return piso if nueva else max(piso, PARAMETROS["capacidad_factor"] * mayor)


# ── 3. Afinidad CIIU → familia UNSPSC ─────────────────────────────────


class Afinidad:
    """Tabla aprendida de contratos reales. Si un CIIU no está, se usa su grupo (3
    dígitos) o su división (2 dígitos), con descuento."""

    DESCUENTO: ClassVar[dict[int, float]] = {4: 1.0, 3: 0.85, 2: 0.7}

    def __init__(self, datos: dict | None):
        datos = datos or {}
        self.nombres = datos.get("nombres_familias") or {}
        self.fuente = datos.get("fuente") or {}
        total = datos.get("familias_total") or {}
        suma = sum(total.values()) or 1
        self.base = {f: n / suma for f, n in total.items()}
        self.tablas: dict[int, dict[str, Counter]] = {4: {}, 3: defaultdict(Counter), 2: defaultdict(Counter)}
        for c, v in (datos.get("ciiu") or {}).items():
            cont = Counter({f: x[0] for f, x in v["familias"].items()})
            self.tablas[4][c] = cont
            self.tablas[3][c[:3]].update(cont)
            self.tablas[2][c[:2]].update(cont)

    def __bool__(self) -> bool:
        return bool(self.tablas[4])

    def nombre(self, fam: str | None) -> str | None:
        return self.nombres.get(fam or "")

    def puntaje(self, ciius: list[str], fam: str | None) -> dict | None:
        """Mejor afinidad entre los CIIU del proveedor y la familia del proyecto (0–1)."""
        if not fam or not ciius:
            return None
        mejor = None
        for i, c in enumerate(ciius):
            peso = 1.0 if i == 0 else 0.8
            for nivel in (4, 3, 2):
                cont = self.tablas[nivel].get(c[:nivel])
                if not cont:
                    continue
                r = self._uno(cont, fam)
                s = r["s"] * self.DESCUENTO[nivel] * peso
                if mejor is None or s > mejor["s"]:
                    mejor = {**r, "s": s, "ciiu": c, "nivel": {4: "clase", 3: "grupo", 2: "división"}[nivel]}
                break
        return mejor

    def _uno(self, cont: Counter, fam: str) -> dict:
        total = sum(cont.values()) or 1
        top = max(cont.values()) / total
        part = cont.get(fam, 0) / total
        if part:
            lift = part / max(self.base.get(fam, 0), 1e-6)
            s = math.sqrt(min(1.0, part / top) * min(1.0, lift / 4))
            return {"s": s, "participacion": part, "veces_promedio": lift, "por": "familia"}
        seg = fam[:2]
        part_seg = sum(v for f, v in cont.items() if f[:2] == seg) / total
        if not part_seg:
            return {"s": 0.0, "participacion": 0.0, "veces_promedio": 0.0, "por": "ninguna"}
        base_seg = sum(v for f, v in self.base.items() if f[:2] == seg) or 1e-6
        lift = part_seg / base_seg
        s = 0.5 * math.sqrt(min(1.0, part_seg / top) * min(1.0, lift / 4))
        return {"s": s, "participacion": part_seg, "veces_promedio": lift, "por": "segmento"}


# ── 4. Texto (TF-IDF) y grupos (k-means esférico) ─────────────────────

_VACIAS = frozenset(
    "UBICADO UBICADA UBICADOS LOCALIZADO DONDE SISMO SISMICO SISMICA TERREMOTO EMERGENCIA CALAMIDAD DECRETO DECLARADA MANIFIESTA URGENCIA OCURRIDO OCURRIDA AGOSTO PUBLICA AFECTADO AFECTADA AFECTADOS AUNAR ESFUERZO ESFUERZOS RELACIONADA RELACIONADO ANTIOQUIA VALLE CAUCA RISARALDA CALDAS QUINDIO CHOCO COLOMBIA DE LA EL EN Y A LOS LAS DEL POR PARA CON SU SUS AL QUE UN UNA UNOS UNAS O E SE LO COMO MAS ENTRE SIN SOBRE SEGUN ESTE ESTA ESTOS ESTAS DICHO DICHA OBJETO CONTRATO CONTRATAR CONTRATACION PRESTAR PRESTACION REALIZAR EJECUTAR EJECUCION MEDIANTE MARCO ACUERDO PROCESO DEMAS NECESARIO NECESARIOS NUMERO OMITIDO FIN TODO TODOS CUAL CUALES MUNICIPIO DEPARTAMENTO DISTRITO EMPRESA ENTIDAD".split()  # noqa: SIM905
)


_SIN_LUGAR = {"", "NO DEFINIDO", "NO PROVISTO", "NO APLICA", "SIN DEFINIR"}


def lugar(v) -> str | None:
    """Nombre de municipio o departamento comparable; los marcadores de "sin dato" son None."""
    n = pr.normalizar(v)
    return None if n in _SIN_LUGAR else n


def tokens(texto: str) -> list[str]:
    out = []
    for w in pr.normalizar(texto).split():
        if len(w) < 3 or w.isdigit() or w in _VACIAS:
            continue
        if len(w) > 4 and w.endswith("ES") and w[-3] in "RLNDZ":
            w = w[:-2]
        elif len(w) > 4 and w.endswith("S"):
            w = w[:-1]
        out.append(w)
    return out


class Modelo:
    """TF-IDF sobre las descripciones de los proyectos y sus grupos temáticos."""

    def __init__(self, proyectos: list[dict], afinidad: Afinidad, k: int | None = None):
        self.afinidad = afinidad
        self.proyectos = sorted(proyectos, key=lambda p: p["proyecto_id"])
        self.indice = {p["proyecto_id"]: i for i, p in enumerate(self.proyectos)}
        docs = [Counter(tokens(p.get("descripcion") or "")) for p in self.proyectos]
        df = Counter(t for d in docs for t in d)
        n = max(len(docs), 1)
        min_df = 2 if n >= 4 else 1
        max_df = 0.6 * n if n >= 4 else n
        self.vocab = {t: i for i, t in enumerate(sorted(t for t, c in df.items() if min_df <= c <= max_df))}
        self.idf = np.zeros(len(self.vocab), dtype=np.float32)
        for t, i in self.vocab.items():
            self.idf[i] = math.log((1 + n) / (1 + df[t])) + 1
        self.X = np.vstack([self._vector(d) for d in docs]) if docs else np.zeros((0, len(self.vocab)), np.float32)
        self.grupos = self._agrupar(k or PARAMETROS["grupos"])

    def _vector(self, cont: Counter) -> np.ndarray:
        v = np.zeros(len(self.vocab), dtype=np.float32)
        for t, c in cont.items():
            i = self.vocab.get(t)
            if i is not None:
                v[i] = (1 + math.log(c)) * self.idf[i]
        norma = float(np.linalg.norm(v))
        return v / norma if norma else v

    def vector_texto(self, texto: str) -> np.ndarray:
        return self._vector(Counter(tokens(texto)))

    def terminos_comunes(self, v: np.ndarray, i: int, n: int = 4) -> list[str]:
        prod = v * self.X[i]
        inverso = {j: t for t, j in self.vocab.items()}
        return [inverso[j].lower() for j in np.argsort(-prod)[:n] if prod[j] > 0]

    def _agrupar(self, k: int) -> list[dict]:
        if len(self.proyectos) < 2 or not len(self.vocab):
            return []
        # La familia UNSPSC entra como una dimensión más, para que el grupo no dependa solo del texto.
        fams = sorted({(p.get("unspsc") or "")[:4] for p in self.proyectos if p.get("unspsc")})
        F = np.zeros((len(self.proyectos), len(fams)), dtype=np.float32)
        pos = {f: j for j, f in enumerate(fams)}
        for i, p in enumerate(self.proyectos):
            f = (p.get("unspsc") or "")[:4]
            if f in pos:
                F[i, pos[f]] = 0.6
        Z = np.hstack([self.X, F])
        Z /= np.maximum(np.linalg.norm(Z, axis=1, keepdims=True), 1e-9)
        k = min(k, len(self.proyectos))
        rng = np.random.default_rng(7)
        centros = [Z[rng.integers(len(Z))]]
        for _ in range(1, k):  # k-means++ con distancia coseno
            d = np.min(1 - np.stack([Z @ c for c in centros]), axis=0).clip(0)
            centros.append(Z[rng.choice(len(Z), p=d / d.sum()) if d.sum() else rng.integers(len(Z))])
        C = np.stack(centros)
        for _ in range(40):
            asign = np.argmax(Z @ C.T, axis=1)
            nuevo = np.stack([Z[asign == j].sum(0) if (asign == j).any() else C[j] for j in range(k)])
            nuevo /= np.maximum(np.linalg.norm(nuevo, axis=1, keepdims=True), 1e-9)
            if np.allclose(nuevo, C, atol=1e-5):
                break
            C = nuevo
        asign = np.argmax(Z @ C.T, axis=1)
        inverso = {j: t for t, j in self.vocab.items()}
        grupos = []
        for j in range(k):
            miembros = np.where(asign == j)[0]
            if not len(miembros):
                continue
            pesos = self.X[miembros].sum(0)
            terminos = [inverso[x].lower() for x in np.argsort(-pesos)[:4] if pesos[x] > 0]
            fam = Counter((self.proyectos[i].get("unspsc") or "")[:4] for i in miembros).most_common(1)[0][0]
            rubro = Counter(self.proyectos[i].get("rubro_id") or "SIN_RUBRO" for i in miembros).most_common(1)[0][0]
            grupos.append(
                {
                    "terminos": terminos,
                    "familia": fam,
                    "familia_nombre": self.afinidad.nombre(fam),
                    "rubro_id": rubro,
                    "miembros": [int(i) for i in miembros],
                }
            )
        grupos.sort(key=lambda g: -len(g["miembros"]))
        for n, g in enumerate(grupos, start=1):
            g["grupo_id"] = f"G{n:02d}"
            g["nombre"] = " · ".join(g["terminos"][:3]) or g["familia_nombre"] or g["familia"]
            g["n"] = len(g["miembros"])
            for i in g["miembros"]:
                self.proyectos[i]["_grupo"] = g["grupo_id"]
        return grupos


# ── 5. Puntaje y recomendación ────────────────────────────────────────


def reglas_proyecto(perfil_: dict, p: dict) -> list[dict]:
    """Motivos por los que un proyecto no se le recomienda a este proveedor (vacío = elegible)."""
    motivos = []
    if not p.get("abierto"):
        motivos.append({"codigo": "PROYECTO_CERRADO", "mensaje": "El proceso no está recibiendo ofertas."})
    precio = int(p.get("precio_base") or 0)
    fin = perfil_.get("financiero")
    if fin is not None:
        if not fin["verificado"]:
            motivos.append(
                {"codigo": "SIN_FINANCIEROS", "mensaje": "Sin estados financieros verificables. " + fin["motivo"]}
            )
        elif not fin["apto"]:
            motivos.append({"codigo": "FINANCIERO", "mensaje": fin["motivo"]})
        elif precio and precio > fin["capacidad"]:
            fraccion = PARAMETROS["financiero"]["patrimonio_min_fraccion"]
            motivos.append(
                {
                    "codigo": "PATRIMONIO",
                    "mensaje": f"Precio base {_pesos(precio)} sobre su capacidad financiera: su patrimonio "
                    f"({_pesos(fin['patrimonio'])}) alcanza para procesos de hasta {_pesos(fin['capacidad'])} "
                    f"(el patrimonio debe ser al menos el {fraccion:.0%} del precio base).",
                }
            )
    if precio and precio > perfil_["capacidad"]:
        motivos.append(
            {
                "codigo": "CAPACIDAD",
                "mensaje": f"Precio base {_pesos(precio)} sobre su capacidad probada en SECOP "
                f"({_pesos(perfil_['capacidad'])}).",
            }
        )
    if (
        (p.get("tipo_contrato") or "").lower().startswith("obra")
        and precio >= PARAMETROS["rup_desde"]
        and not perfil_["inscrito_proponente"]
    ):
        motivos.append(
            {"codigo": "SIN_RUP", "mensaje": "Obra grande: exige inscripción en el Registro Único de Proponentes."}
        )
    return motivos


def puntuar(perfil_: dict, p: dict, modelo: Modelo, v_texto: np.ndarray | None = None) -> dict:
    fam = (p.get("unspsc") or "")[:4] or None
    comp: dict[str, dict | None] = {}

    a = modelo.afinidad.puntaje(perfil_["ciiu"], fam) if modelo.afinidad else None
    if a is not None:
        detalle = (
            f"Las empresas con CIIU {a['ciiu']} ({a['nivel']}) dedican el {a['participacion']:.0%} de sus contratos "
            f"a {'esta familia' if a['por'] == 'familia' else 'este segmento'}, {a['veces_promedio']:.1f} veces el promedio."
            if a["participacion"]
            else f"Las empresas con CIIU {a['ciiu']} casi no contratan en esta familia."
        )
        comp["actividad"] = {"s": round(a["s"], 3), "detalle": detalle}
    else:
        comp["actividad"] = None

    exp = perfil_["experiencia"]

    def sat(n: int) -> float:
        return min(1.0, 0.6 + 0.2 * math.log2(n)) if n else 0.0

    if exp["contratos"] or perfil_.get("categoria_secop"):
        n_clase = exp["clases"].get((p.get("unspsc") or "")[:6], 0)
        n_fam = exp["familias"].get(fam or "", 0)
        n_seg = sum(n for f, n in exp["familias"].items() if fam and f[:2] == fam[:2])
        if n_clase:
            s, det = sat(n_clase), f"{n_clase} contrato(s) suyos en la misma clase UNSPSC."
        elif n_fam:
            s, det = 0.75 * sat(n_fam), f"{n_fam} contrato(s) suyos en la misma familia UNSPSC."
        elif fam and perfil_.get("categoria_secop") == fam:
            s, det = 0.6, "Es su categoría principal en el registro de proveedores de SECOP II."
        elif n_seg:
            s, det = 0.4 * sat(n_seg), f"{n_seg} contrato(s) suyos en el mismo segmento UNSPSC."
        else:
            s, det = 0.0, "Sin contratos previos en este tipo de bien o servicio."
        comp["experiencia"] = {"s": round(s, 3), "detalle": det}
    else:
        comp["experiencia"] = None

    i = modelo.indice.get(p["proyecto_id"])
    if v_texto is not None and float(np.abs(v_texto).sum()) and i is not None:
        cos = float(v_texto @ modelo.X[i])
        comunes = modelo.terminos_comunes(v_texto, i)
        comp["texto"] = {
            "s": round(min(1.0, cos / 0.3), 3),
            "detalle": ("Coinciden: " + ", ".join(comunes) + ".")
            if comunes
            else "Su objeto social no comparte términos con el proyecto.",
        }
    else:
        comp["texto"] = None

    muni, depto = lugar(p.get("municipio_nombre") or p.get("ciudad")), lugar(p.get("departamento"))
    if muni and muni in perfil_["municipios"]:
        s, det = 1.0, "Está en el mismo municipio."
    elif depto and depto == perfil_.get("departamento"):
        s, det = 0.7, "Está en su departamento."
    elif depto and depto in perfil_["departamentos"]:
        s, det = 0.6, "Ya ha contratado en este departamento."
    elif not depto:
        s, det = 0.3, "El proceso no dice dónde se ejecuta."
    else:
        s, det = 0.2, "Fuera de su zona habitual."
    comp["cercania"] = {"s": s, "detalle": det}

    pesos = PARAMETROS["pesos"]
    usados = {k: v for k, v in comp.items() if v is not None}
    suma = sum(pesos[k] for k in usados)
    total = round(100 * sum(pesos[k] * v["s"] for k, v in usados.items()) / suma) if suma else 0
    for k, v in usados.items():
        v["peso"] = round(pesos[k] / suma, 3)
    return {"puntaje": total, "componentes": comp, "sin_datos": sorted(k for k, v in comp.items() if v is None)}


def recomendar(perfil_: dict, puerta: dict, modelo: Modelo, limite: int = 30, por_grupo_max: int = 15) -> dict:
    """Proyectos recomendados, los que encajan pero no puede tomar, y sus grupos."""
    if not puerta["habilitado"]:
        return {"recomendados": [], "fuera_de_alcance": [], "grupos": [], "habilitado": False, "limite": limite}
    v = modelo.vector_texto(perfil_["texto"]) if perfil_["texto"] else None
    umbral = PARAMETROS["umbral_recomendacion"]
    recomendados, fuera = [], []
    por_grupo: dict[str, list[int]] = defaultdict(list)
    for p in modelo.proyectos:
        if not p.get("abierto"):
            continue
        r = puntuar(perfil_, p, modelo, v)
        motivos = reglas_proyecto(perfil_, p)
        fila = {**_resumen_proyecto(p, modelo), **r, "motivos": motivos, "requiere_aval": puerta["requiere_aval"]}
        por_grupo[p.get("_grupo")].append(r["puntaje"])
        if r["puntaje"] < umbral:
            continue
        (fuera if motivos else recomendados).append(fila)
    recomendados.sort(key=lambda x: (-x["puntaje"], -int(x["precio_base"] or 0)))
    fuera.sort(key=lambda x: -x["puntaje"])
    grupos = []
    for g in modelo.grupos:
        ps = por_grupo.get(g["grupo_id"], [])
        if ps:
            grupos.append(
                {
                    **{
                        k: g[k]
                        for k in ("grupo_id", "nombre", "terminos", "familia", "familia_nombre", "rubro_id", "n")
                    },
                    "abiertos": len(ps),
                    "afinidad": round(sum(sorted(ps, reverse=True)[:5]) / min(5, len(ps))),
                    "recomendados": sum(1 for r in recomendados if r["grupo_id"] == g["grupo_id"]),
                }
            )
    grupos.sort(key=lambda g: -g["afinidad"])
    # Los mejores en total y los mejores de cada grupo, para poder filtrar por grupo.
    elegidos = {r["proyecto_id"] for r in recomendados[:limite]}
    cuenta: dict[str, int] = defaultdict(int)
    for r in recomendados:
        if cuenta[r["grupo_id"]] < por_grupo_max:
            cuenta[r["grupo_id"]] += 1
            elegidos.add(r["proyecto_id"])
    return {
        "habilitado": True,
        "total_recomendados": len(recomendados),
        "limite": limite,
        "recomendados": [r for r in recomendados if r["proyecto_id"] in elegidos],
        "fuera_de_alcance": fuera[:10],
        "grupos": grupos,
    }


def listado(perfil_: dict, puerta: dict, modelo: Modelo, postulados: set[str] | frozenset = frozenset()) -> dict:
    """Todos los procesos abiertos para un proveedor habilitado, del que más le encaja al que menos.

    A diferencia de `recomendar`, no corta por umbral ni por cantidad: cada fila dice su puntaje,
    sus cuatro similitudes (0–100) y, si no puede tomarlo, por qué. El porqué en palabras de cada
    similitud sale de `puntuar` cuando se abre un proceso. Sin habilitar, la lista va vacía.
    """
    cerrados = sum(1 for p in modelo.proyectos if not p.get("abierto"))
    if not puerta["habilitado"]:
        return {"proyectos": [], "grupos": [], "segmentos": [], "cerrados": cerrados}
    v = modelo.vector_texto(perfil_["texto"]) if perfil_["texto"] else None
    umbral = PARAMETROS["umbral_recomendacion"]
    filas = []
    for p in modelo.proyectos:
        if not p.get("abierto"):
            continue
        r = puntuar(perfil_, p, modelo, v)
        motivos = [m["mensaje"] for m in reglas_proyecto(perfil_, p)]
        resumen = _resumen_proyecto(p, modelo)
        resumen["descripcion"] = (resumen["descripcion"] or "")[:220]
        filas.append(
            {
                **{k: resumen[k] for k in resumen if k not in ("tipo_contrato", "unspsc", "familia")},
                "puntaje": r["puntaje"],
                "similitudes": {k: round(c["s"] * 100) for k, c in r["componentes"].items() if c},
                "motivos": motivos,
                "recomendado": r["puntaje"] >= umbral and not motivos,
                "postulado": p["proyecto_id"] in postulados,
                "segmento": (segmento(p.get("precio_base")) or {}).get("id") or SIN_PRECIO[0],
            }
        )
    filas.sort(key=lambda x: (-x["puntaje"], -int(x["precio_base"] or 0), x["proyecto_id"]))
    por_grupo: dict[str, list[dict]] = defaultdict(list)
    for f in filas:
        por_grupo[f["grupo_id"]].append(f)
    grupos = []
    for g in modelo.grupos:
        fs = por_grupo.get(g["grupo_id"])
        if fs:
            mejores = [f["puntaje"] for f in fs[:5]]
            grupos.append(
                {
                    **{k: g[k] for k in ("grupo_id", "nombre", "terminos", "familia_nombre")},
                    "abiertos": len(fs),
                    "afinidad": round(sum(mejores) / len(mejores)),
                    "recomendados": sum(1 for f in fs if f["recomendado"]),
                }
            )
    grupos.sort(key=lambda g: -g["afinidad"])
    # Segmentos financieros: cuántos procesos hay de cada tamaño y cuántos puede tomar.
    fin = perfil_.get("financiero") or {}
    alcance = (fin.get("segmento") or {}).get("id") if fin.get("apto") else None
    orden = [sid for sid, _, _ in SEGMENTOS]
    segmentos = []
    for sid, nombre, hasta in (*SEGMENTOS, (*SIN_PRECIO, None)):
        fs = [f for f in filas if f["segmento"] == sid]
        if fs:
            segmentos.append(
                {
                    "id": sid,
                    "nombre": nombre,
                    "hasta": hasta,
                    "abiertos": len(fs),
                    "aptos": sum(1 for f in fs if not f["motivos"]),
                    "alcanza": bool(fin.get("apto"))
                    if sid == SIN_PRECIO[0]
                    else alcance is not None and orden.index(sid) <= orden.index(alcance),
                }
            )
    return {"proyectos": filas, "grupos": grupos, "segmentos": segmentos, "cerrados": cerrados}


def candidatos(p: dict, perfiles: list[tuple[dict, dict]], modelo: Modelo) -> list[dict]:
    """Proveedores habilitados que encajan con un proyecto, del mejor al peor."""
    out = []
    for perfil_, puerta in perfiles:
        if not puerta["habilitado"]:
            continue
        r = puntuar(perfil_, p, modelo, modelo.vector_texto(perfil_["texto"]) if perfil_["texto"] else None)
        out.append(
            {
                "nit": perfil_["nit"],
                "razon_social": perfil_["razon_social"],
                "riesgo": puerta["riesgo"],
                "requiere_aval": puerta["requiere_aval"],
                **r,
                "motivos": reglas_proyecto(perfil_, p),
            }
        )
    out.sort(key=lambda x: (bool(x["motivos"]), -x["puntaje"]))
    return out


def _resumen_proyecto(p: dict, modelo: Modelo) -> dict:
    fam = (p.get("unspsc") or "")[:4] or None
    return {
        "proyecto_id": p["proyecto_id"],
        "referencia": p.get("referencia"),
        "entidad": p.get("entidad"),
        "descripcion": (p.get("descripcion") or "")[:300],
        "municipio_nombre": p.get("municipio_nombre") or p.get("ciudad"),
        "departamento": p.get("departamento"),
        "rubro_id": p.get("rubro_id"),
        "precio_base": p.get("precio_base"),
        "tipo_contrato": p.get("tipo_contrato"),
        "unspsc": p.get("unspsc"),
        "familia": fam,
        "familia_nombre": modelo.afinidad.nombre(fam),
        "grupo_id": p.get("_grupo"),
        "url": p.get("url"),
    }


def _fecha(v) -> date | None:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(v or ""))
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None
