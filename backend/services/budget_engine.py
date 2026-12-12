"""Motor de cupos por rubro (bloque B2): prioridad difusa y reparto con techo.

Funciones puras: sin base de datos, sin red y sin framework. Todo el dinero va en
pesos COP enteros (AGENTS.md §7) y cada reparto cuadra al peso.

Cómo funciona
-------------
1. Prioridad difusa de 0 a 100 por rubro, con cuatro entradas: la brecha relativa
   (lo que le falta frente a su necesidad), la urgencia humanitaria, la severidad del
   daño y la vulnerabilidad del territorio. Las reglas son de tipo Sugeno de orden
   cero: cada una tiene una salida fija y el puntaje es el promedio de las salidas
   ponderado por cuánto se activa cada regla. Por eso se puede explicar regla a regla.
2. Reparto de la plata libre: primero los pisos que fije el coordinador; después,
   llenado con techo, en proporción a prioridad^k × lo que le falta al rubro y sin
   pasar de su necesidad. El redondeo al peso es por resto mayor (Hamilton).
3. Si todos los rubros quedan cubiertos, lo que sobra va a una reserva visible.

Al cubrirse un rubro bajan su prioridad y lo que le falta, así que recibe menos de
la plata nueva, y esa plata va a los rubros que más la necesitan.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

# Estados de rubro (vocabulario canónico, AGENTS.md §7)
ACTIVE = "ACTIVE"
BLOCKED_CAP = "BLOCKED_CAP"
FROZEN_DEFICIT = "FROZEN_DEFICIT"
COMPLETED = "COMPLETED"

RESERVA = "__reserva__"  # clave de la plata sin destino dentro de los pesos vigentes
ESCALA_PESO = 1_000_000  # resolución entera de pesos y porcentajes (1 = 0,0001 %)


# ── Conjuntos difusos ─────────────────────────────────────────────────
def _baja(x: float, a: float, b: float) -> float:
    if x <= a:
        return 1.0
    if x >= b:
        return 0.0
    return (b - x) / (b - a)


def _alta(x: float, a: float, b: float) -> float:
    if x <= a:
        return 0.0
    if x >= b:
        return 1.0
    return (x - a) / (b - a)


def conjuntos(x: float, cortes: tuple[float, float, float, float]) -> dict[str, float]:
    """Pertenencia a baja / media / alta. Las tres suman 1 en todo punto."""
    a, b, c, d = cortes
    return {
        "baja": _baja(x, a, b),
        "media": min(_alta(x, a, b), _baja(x, c, d)),
        "alta": _alta(x, c, d),
    }


# Brecha relativa (0-1): cruces en 0,25 y 0,70, como define el diagnóstico.
CORTES_BRECHA = (0.10, 0.40, 0.55, 0.85)
# Urgencia, severidad y vulnerabilidad (0-100): cruces en 42,5 y 82,5.
CORTES_0_100 = (30.0, 55.0, 70.0, 95.0)

# Nombre de cada conjunto por variable, para explicar las reglas.
ETIQUETAS = {
    "brecha": {"baja": "baja", "media": "media", "alta": "alta"},
    "urgencia": {"baja": "baja", "media": "media", "alta": "crítica"},
    "severidad": {"baja": "leve", "media": "severa", "alta": "colapso"},
    "vulnerabilidad": {"baja": "baja", "media": "media", "alta": "alta"},
}


# ── Reglas ────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Regla:
    codigo: str
    texto: str
    salida: float
    activacion: Callable[[dict[str, dict[str, float]]], float]


def _agravante(m: dict[str, dict[str, float]]) -> float:
    return max(m["severidad"]["alta"], m["vulnerabilidad"]["alta"])


REGLAS: tuple[Regla, ...] = (
    Regla("R1", "Brecha baja: el rubro está casi cubierto", 10, lambda m: m["brecha"]["baja"]),
    Regla(
        "R2",
        "Urgencia crítica y brecha alta",
        95,
        lambda m: min(m["urgencia"]["alta"], m["brecha"]["alta"]),
    ),
    Regla(
        "R3",
        "Urgencia crítica y brecha media",
        70,
        lambda m: min(m["urgencia"]["alta"], m["brecha"]["media"]),
    ),
    Regla(
        "R4",
        "Urgencia media y brecha alta, con daño en colapso o territorio muy vulnerable",
        70,
        lambda m: min(m["urgencia"]["media"], m["brecha"]["alta"], _agravante(m)),
    ),
    Regla(
        "R5",
        "Urgencia media y brecha alta, sin agravantes",
        50,
        lambda m: min(m["urgencia"]["media"], m["brecha"]["alta"], 1 - _agravante(m)),
    ),
    Regla(
        "R6",
        "Urgencia media y brecha media",
        40,
        lambda m: min(m["urgencia"]["media"], m["brecha"]["media"]),
    ),
    Regla(
        "R7",
        "Urgencia baja y brecha alta",
        35,
        lambda m: min(m["urgencia"]["baja"], m["brecha"]["alta"]),
    ),
    Regla(
        "R8",
        "Urgencia baja y brecha media",
        20,
        lambda m: min(m["urgencia"]["baja"], m["brecha"]["media"]),
    ),
    Regla(
        "R9",
        "Daño en colapso en territorio muy vulnerable, con brecha alta",
        90,
        lambda m: min(m["severidad"]["alta"], m["vulnerabilidad"]["alta"], m["brecha"]["alta"]),
    ),
)

BANDAS = (("P1", 80.0), ("P2", 60.0), ("P3", 40.0), ("P4", 0.0))


def banda(puntaje: float) -> str:
    """Banda del Fondo Milagro: P1 80-100, P2 60-79, P3 40-59, P4 0-39."""
    for nombre, minimo in BANDAS:
        if puntaje >= minimo:
            return nombre
    return "P4"


def evaluar_prioridad(brecha_relativa: float, urgencia: float, severidad: float, vulnerabilidad: float) -> dict:
    """Puntaje difuso 0-100 con las reglas que se activaron, para explicarlo."""
    g = min(1.0, max(0.0, float(brecha_relativa)))
    entradas = {
        "brecha_relativa": round(g, 4),
        "urgencia": float(urgencia),
        "severidad": float(severidad),
        "vulnerabilidad": float(vulnerabilidad),
    }
    if g <= 0:
        return {
            "puntaje": 0.0,
            "banda": "P4",
            "cubierta": True,
            "entradas": entradas,
            "pertenencias": {},
            "reglas": [
                {
                    "codigo": "R0",
                    "texto": "Necesidad cubierta: el rubro ya no compite por plata nueva",
                    "activacion": 1.0,
                    "salida": 0.0,
                }
            ],
        }
    m = {
        "brecha": conjuntos(g, CORTES_BRECHA),
        "urgencia": conjuntos(urgencia, CORTES_0_100),
        "severidad": conjuntos(severidad, CORTES_0_100),
        "vulnerabilidad": conjuntos(vulnerabilidad, CORTES_0_100),
    }
    activas = [(regla, regla.activacion(m)) for regla in REGLAS]
    denominador = sum(a for _, a in activas)
    puntaje = sum(a * regla.salida for regla, a in activas) / denominador
    puntaje = round(puntaje, 2)
    return {
        "puntaje": puntaje,
        "banda": banda(puntaje),
        "cubierta": False,
        "entradas": entradas,
        "pertenencias": {var: {ETIQUETAS[var][k]: round(v, 3) for k, v in conj.items()} for var, conj in m.items()},
        "reglas": [
            {
                "codigo": regla.codigo,
                "texto": regla.texto,
                "activacion": round(a, 3),
                "salida": regla.salida,
            }
            for regla, a in activas
            if a > 0.005
        ],
    }


def peso_prioridad(puntaje: float, exponente: int = 1) -> int:
    """Peso entero de la prioridad. Con exponente > 1 la prioridad pesa más que la brecha."""
    return round((max(0.0, puntaje) / 100.0) ** exponente * ESCALA_PESO)


# ── Repartos exactos ──────────────────────────────────────────────────
def repartir_hamilton(total: int, pesos: dict[str, int]) -> dict[str, int]:
    """Reparte `total` pesos en proporción a `pesos` (enteros), cuadrando al peso.

    Cada parte recibe el piso de su cuota y los pesos que faltan van a las cuotas con
    mayor resto (método de Hamilton). Desempate determinista: más peso, luego id.
    """
    if total < 0:
        raise ValueError("No se puede repartir un total negativo")
    positivos = {k: p for k, p in pesos.items() if p > 0}
    suma = sum(positivos.values())
    partes = {k: 0 for k in pesos}
    if total == 0 or suma == 0:
        return partes
    restos = {}
    for k, p in positivos.items():
        partes[k], restos[k] = divmod(total * p, suma)
    faltan = total - sum(partes.values())
    for k in sorted(positivos, key=lambda k: (-restos[k], -positivos[k], k))[:faltan]:
        partes[k] += 1
    return partes


def llenar_con_techo(bolsa: int, techos: dict[str, int], pesos: dict[str, int]) -> tuple[dict[str, int], int]:
    """Llenado con techo: reparte `bolsa` según peso × lo que le falta a cada rubro.

    Ningún rubro pasa de su techo; lo que le sobraría se vuelve a repartir entre los
    que todavía tienen espacio. Devuelve (agregado por rubro, sobrante sin destino).
    """
    agregado = {k: 0 for k in techos}
    resto = bolsa
    activos = [k for k in techos if techos[k] > 0 and pesos.get(k, 0) > 0]
    while resto > 0 and activos:
        partes = repartir_hamilton(resto, {k: pesos[k] * (techos[k] - agregado[k]) for k in activos})
        resto = 0
        siguen = []
        for k in activos:
            libre = techos[k] - agregado[k]
            if partes[k] >= libre:
                agregado[k] += libre
                resto += partes[k] - libre
            else:
                agregado[k] += partes[k]
                siguen.append(k)
        activos = siguen
    return agregado, resto


def porcentajes_a_pesos(porcentajes: dict[str, float]) -> dict[str, int]:
    """Convierte % (0-100, hasta 4 decimales) en pesos enteros; lo que falta va a reserva."""
    pesos = {}
    for k, pct in porcentajes.items():
        valor = float(pct)
        if not 0 <= valor <= 100:
            raise ValueError(f"El porcentaje de {k} debe estar entre 0 y 100")
        pesos[k] = round(valor * ESCALA_PESO / 100)
    suma = sum(pesos.values())
    exceso = suma - ESCALA_PESO
    if 0 < exceso <= max(1, len(pesos)) * 100:  # redondeo de la pantalla (hasta 0,01 pp por rubro)
        mayor = max(pesos, key=lambda k: (pesos[k], k))
        pesos[mayor] -= exceso
        suma = ESCALA_PESO
    if suma > ESCALA_PESO:
        raise ValueError(f"Los porcentajes suman {suma * 100 / ESCALA_PESO:.4f} %, más de 100 %")
    pesos[RESERVA] = ESCALA_PESO - suma
    return pesos


def topes_con_pesos(total_general: int, pesos: dict[str, int]) -> dict[str, int]:
    """Parte de la bolsa general de cada rubro según los pesos vigentes (incluye reserva)."""
    if sum(p for p in pesos.values() if p > 0) == 0:
        return {**{k: 0 for k in pesos}, RESERVA: total_general}
    partes = repartir_hamilton(total_general, pesos)
    partes.setdefault(RESERVA, 0)
    return partes


# ── Estado de un rubro ────────────────────────────────────────────────
def estado_rubro(tope: int, obligado: int, necesidad: int) -> dict:
    """Disponible, déficit, excedente sobre la necesidad y estado canónico."""
    disponible = max(0, tope - obligado)
    deficit = max(0, obligado - tope)
    if deficit > 0:
        estado = FROZEN_DEFICIT
    elif obligado >= necesidad:
        estado = COMPLETED
    elif disponible == 0:
        estado = BLOCKED_CAP
    else:
        estado = ACTIVE
    return {
        "disponible": disponible,
        "deficit": deficit,
        "excedente": max(0, tope - max(necesidad, obligado)),
        "estado": estado,
    }


def pct(parte: int, total: int) -> float:
    return round(100.0 * parte / total, 2) if total else 0.0


# ── Propuesta difusa ──────────────────────────────────────────────────
@dataclass
class RubroEntrada:
    rubro_id: str
    necesidad: int
    obligado: int
    dirigido: int = 0
    urgencia: float = 0.0
    severidad: float = 0.0
    vulnerabilidad: float = 0.0


@dataclass
class Parametros:
    """Lo que el coordinador ajusta de la propuesta (no cambia los topes vigentes).

    exponente: 1 reparte por prioridad × brecha; 2-4 le da más peso a la prioridad.
    pisos_pct: % mínimo del total que se le garantiza a un rubro (sin pasar su necesidad).
    fase_pct: % de la necesidad que se busca cubrir en el horizonte actual (100 = toda).
    """

    exponente: int = 1
    pisos_pct: dict[str, float] = field(default_factory=dict)
    fase_pct: dict[str, float] = field(default_factory=dict)

    @classmethod
    def desde_dict(cls, datos: dict | None) -> Parametros:
        datos = datos or {}
        return cls(
            exponente=int(datos.get("exponente", 1)),
            pisos_pct={k: float(v) for k, v in (datos.get("pisos_pct") or {}).items()},
            fase_pct={k: float(v) for k, v in (datos.get("fase_pct") or {}).items()},
        )

    def a_dict(self) -> dict:
        return {
            "exponente": self.exponente,
            "pisos_pct": {k: v for k, v in sorted(self.pisos_pct.items()) if v > 0},
            "fase_pct": {k: v for k, v in sorted(self.fase_pct.items()) if v != 100},
        }

    def validar(self, rubro_ids: Iterable[str]) -> None:
        ids = set(rubro_ids)
        if not 1 <= self.exponente <= 4:
            raise ValueError("El exponente de prioridad debe estar entre 1 y 4")
        for nombre, valores, minimo in (("piso", self.pisos_pct, 0), ("fase", self.fase_pct, 1)):
            for k, v in valores.items():
                if k not in ids:
                    raise ValueError(f"Rubro desconocido en {nombre}: {k}")
                if not minimo <= v <= 100:
                    raise ValueError(f"El {nombre} de {k} debe estar entre {minimo} y 100 %")
        if sum(self.pisos_pct.values()) > 100:
            raise ValueError("Los pisos suman más de 100 %")


def necesidad_en_fase(necesidad: int, fase_pct: float) -> int:
    return necesidad * round(fase_pct * 100) // 10_000


def _cuota(total: int, porcentaje: float) -> int:
    return total * round(porcentaje * 10_000) // ESCALA_PESO


def prioridad_rubro(r: RubroEntrada, parametros: Parametros) -> dict:
    nf = necesidad_en_fase(r.necesidad, parametros.fase_pct.get(r.rubro_id, 100.0))
    brecha = 1 - r.obligado / nf if nf > 0 else 0.0
    return evaluar_prioridad(brecha, r.urgencia, r.severidad, r.vulnerabilidad)


def proponer_cupos(rubros: list[RubroEntrada], total_general: int, parametros: Parametros) -> dict:
    """Topes sugeridos por el motor difuso. Cumple sum(topes) + reserva == total, al peso.

    - Lo ya obligado y lo dirigido a un rubro se respetan siempre (base del rubro).
    - La bolsa libre es la plata general que no está obligada.
    - Si la plata general no alcanza para lo obligado, el recorte se reparte en
      proporción a lo que cada rubro tiene obligado con plata general, y esos rubros
      quedan en FROZEN_DEFICIT.
    """
    parametros.validar(r.rubro_id for r in rubros)
    ids = [r.rubro_id for r in rubros]
    total = total_general + sum(r.dirigido for r in rubros)
    nf = {r.rubro_id: necesidad_en_fase(r.necesidad, parametros.fase_pct.get(r.rubro_id, 100.0)) for r in rubros}
    base = {r.rubro_id: max(r.obligado, r.dirigido) for r in rubros}
    bloqueado = {r.rubro_id: max(0, r.obligado - r.dirigido) for r in rubros}
    bolsa = total_general - sum(bloqueado.values())
    prioridad = {r.rubro_id: prioridad_rubro(r, parametros) for r in rubros}
    piso = {k: 0 for k in ids}
    agregado = {k: 0 for k in ids}
    reserva = 0

    if bolsa < 0:
        general = repartir_hamilton(total_general, bloqueado)
    else:
        techo = {k: max(0, nf[k] - base[k]) for k in ids}
        pide = {}
        for k in ids:
            objetivo = min(nf[k], _cuota(total, parametros.pisos_pct.get(k, 0.0)))
            pide[k] = min(techo[k], max(0, objetivo - base[k]))
        piso = pide if sum(pide.values()) <= bolsa else repartir_hamilton(bolsa, pide)
        pesos = {k: peso_prioridad(prioridad[k]["puntaje"], parametros.exponente) for k in ids}
        extra, reserva = llenar_con_techo(bolsa - sum(piso.values()), {k: techo[k] - piso[k] for k in ids}, pesos)
        agregado = {k: piso[k] + extra[k] for k in ids}
        general = {k: bloqueado[k] + agregado[k] for k in ids}

    assert sum(general.values()) + reserva == total_general, "el reparto no cuadra"
    salida = []
    for r in rubros:
        k = r.rubro_id
        tope = r.dirigido + general[k]
        salida.append(
            {
                "rubro_id": k,
                "necesidad_fase": nf[k],
                "tope": tope,
                "general": general[k],
                "agregado": agregado[k],
                "piso": piso[k],
                "pct_total": pct(tope, total),
                "pct_plata_libre": pct(agregado[k], bolsa) if bolsa > 0 else 0.0,
                "prioridad": prioridad[k],
                **estado_rubro(tope, r.obligado, r.necesidad),
            }
        )
    return {
        "total": total,
        "total_general": total_general,
        "bolsa_libre": max(0, bolsa),
        "deficit_global": max(0, -bolsa),
        "reserva": reserva,
        "pesos": {**general, RESERVA: reserva},
        "parametros": parametros.a_dict(),
        "rubros": salida,
    }
