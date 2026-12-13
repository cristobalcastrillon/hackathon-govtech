"""Precio de referencia y alerta de sobrecosto (bloque B4).

Compara el precio unitario de lo que se compra con lo que el Estado ya pagó por lo mismo, y
decide antes del pago si el precio pasa, necesita el aval de un auditor o se bloquea.

De dónde salen los precios
--------------------------
La Tienda Virtual del Estado Colombiano (TVEC, datos.gov.co `rgxm-mmea`) publica cada orden de
compra con sus ítems: cantidad, unidad y valor. Con eso se calcula el precio unitario de bienes
típicos de la emergencia (carpas, colchonetas, kits, tejas, tanques...). Los contratos de SECOP II
solo traen el valor total, sin cantidades, así que no sirven para un precio por unidad.

Cada precio viejo se lleva a pesos de hoy (valor presente) con el IPC anual de Colombia del Banco
Mundial (`FP.CPI.TOTL`):  V_VP = V_t · IPC_hoy / IPC_t. Los años sin dato se proyectan con la
última variación conocida y quedan marcados como estimados.

Cómo decide (gráfico de control)
--------------------------------
1. Comparables: ítems de la misma unidad cuya descripción se parece (similitud coseno TF-IDF,
   que tiene en cuenta medidas como «3x3» o «20 kg»). Se usan los más parecidos.
2. Se trabaja con el logaritmo del precio, porque los precios son asimétricos: la línea central
   es la mediana (CL) y la dispersión es robusta, σ = 1,4826 · MAD (con un piso, para que
   precios casi idénticos no vuelvan sospechoso cualquier redondeo).
3. Límites: UWL = CL·e^(2σ) (alerta) y UCL = CL·e^(3σ) (control).
4. Puntaje 0–100 = 30·z − 20 (z = desviaciones sobre la mediana): z=2 → 40 y z=3 → 70, así el
   semáforo canónico (PASS < 40, SOFT_ALERT_AUDIT 40–69, HARD_BLOCK ≥ 70) coincide con las líneas.
5. Si hay pocos comparables el resultado es SIN_REFERENCIA: no bloquea, pero queda a la vista.

Solo se alerta por encima: pagar menos que la mediana no es sobrecosto.

Las funciones de cálculo son puras (sin red ni base de datos). La descarga está aparte
(`descargar_tvec`, `descargar_ipc`, `construir_referencia`) y la usa
`scripts/precios_referencia.py`.
"""

from __future__ import annotations

import json
import math
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

PASS = "PASS"
SOFT = "SOFT_ALERT_AUDIT"
HARD = "HARD_BLOCK"
SIN_REFERENCIA = "SIN_REFERENCIA"
ORDEN_SEMAFORO = {SIN_REFERENCIA: 0, PASS: 1, SOFT: 2, HARD: 3}

TVEC_DATASET = "rgxm-mmea"
TVEC_URL = f"https://www.datos.gov.co/resource/{TVEC_DATASET}.json"
IPC_URL = "https://api.worldbank.org/v2/country/COL/indicator/FP.CPI.TOTL"
RUTA_REFERENCIA = Path(__file__).resolve().parents[2] / "data" / "demo" / "precios_referencia_tvec.json"

PARAMETROS = {
    "similitud_minima": 0.30,  # coseno mínimo para que un ítem cuente como comparable
    "max_comparables": 40,  # se usan los más parecidos
    "min_comparables": 5,  # con menos, SIN_REFERENCIA
    "sigma_minima": 0.15,  # piso de σ en log (≈ 15 %): UWL ≥ 1,35 × CL y UCL ≥ 1,57 × CL
    "sigma_dispersa": 0.60,  # con más, la referencia es débil: conviene describir mejor el ítem
    "z_alerta": 2.0,
    "z_bloqueo": 3.0,
}

# Bienes típicos de la emergencia que se buscan en la TVEC (en mayúsculas, sin tildes).
PALABRAS_EMERGENCIA = (
    "CARPA",
    "COLCHON",
    "COLCHONETA",
    "FRAZADA",
    "COBIJA",
    "SABANA",
    "TOLDILLO",
    "HAMACA",
    "KIT DE ASEO",
    "KIT DE COCINA",
    "KIT ESCOLAR",
    "TEJA",
    "TANQUE",
    "BOTELLON",
    "AGUA POTABLE",
    "MERCADO",
    "LINTERNA",
    "PLANTA ELECTRICA",
    "MOTOBOMBA",
    "CEMENTO",
    "BOTIQUIN",
    "CAMILLA",
    "CATRE",
    "PLASTICO NEGRO",
    "FILTRO DE AGUA",
    "ESTUFA",
    "PANAL",
)

# ── Texto ─────────────────────────────────────────────────────────────

_SIN_SENTIDO = {
    "de", "del", "la", "el", "los", "las", "con", "sin", "para", "por", "y", "en", "a", "o", "un", "una",
    "color", "tipo", "marca", "referencia", "ref", "unidad", "unidades", "und", "gsf01", "sas", "s.a",
    "incluye", "segun", "mts", "mtr", "metros", "cms", "ficha", "tecnica", "producto", "item",
}  # fmt: skip
_CODIGO = re.compile(r"\b(?:gsf\d+|xx\d+|[a-z]{1,3}\d{4,})\b")
_MEDIDA = re.compile(r"(?<![\dx.,])(\d+(?:[.,]\d+)?)\s*(kg|kgs|kilos?|gr|g|lts?|litros?|l|ml|gal|galones|mts?|m2|m|cm|mm|w|kw|kva|hp)\b")
_DIMENSION = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*x\s*(\d+(?:[.,]\d+)?)(?:\s*x\s*(\d+(?:[.,]\d+)?))?")
_N = r"\d+(?:\.\d+)?"
_PALABRA = re.compile(rf"[a-zñ]{{3,}}|{_N}x{_N}(?:x{_N})?|{_N}(?:kg|g|l|ml|gal|m2|m|cm|mm|w|kw|kva|hp)\b")
_UNIDAD_MEDIDA = {
    "kgs": "kg", "kilo": "kg", "kilos": "kg", "gr": "g", "lt": "l", "lts": "l", "litro": "l", "litros": "l",
    "galones": "gal", "mt": "m", "mts": "m",
}  # fmt: skip


def normalizar(texto: str | None) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "").replace("×", "x")).encode("ascii", "ignore").decode().lower()
    t = t.replace(";", ",")
    t = _CODIGO.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def _numero(v: str) -> str:
    return f"{float(v.replace(',', '.')):g}"


def tokens(texto: str | None) -> list[str]:
    """Palabras útiles de una descripción, con medidas («3x3», «20kg») como una sola palabra."""
    t = unicodedata.normalize("NFKD", str(texto or "").replace("×", "x")).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"(\d);(\d)", r"\1.\2", t)  # la TVEC escribe los decimales con punto y coma
    t = _CODIGO.sub(" ", t)
    t = _DIMENSION.sub(lambda m: " " + "x".join(_numero(x) for x in m.groups() if x) + " ", t)
    t = _MEDIDA.sub(lambda m: f" {_numero(m.group(1))}{_UNIDAD_MEDIDA.get(m.group(2), m.group(2))} ", t)
    return [w for w in _PALABRA.findall(t) if w not in _SIN_SENTIDO]


_UNIDADES = {
    "unidad": "UNIDAD", "und": "UNIDAD", "un": "UNIDAD", "u": "UNIDAD", "unidades": "UNIDAD",
    "kilogramo": "KILOGRAMO", "kg": "KILOGRAMO", "kilo": "KILOGRAMO",
    "litro": "LITRO", "l": "LITRO", "lt": "LITRO",
    "galon": "GALON", "gal": "GALON",
    "metro": "METRO", "m": "METRO", "ml": "METRO",
    "metro cuadrado": "METRO_CUADRADO", "m2": "METRO_CUADRADO",
    "caja": "CAJA", "paquete": "PAQUETE", "kit": "KIT", "rollo": "ROLLO", "bulto": "BULTO", "par": "PAR",
}  # fmt: skip


def normalizar_unidad(u: str | None) -> str:
    t = normalizar(u).rstrip(".")
    return _UNIDADES.get(t, t.upper().replace(" ", "_") or "UNIDAD")


# ── IPC y valor presente ─────────────────────────────────────────────


def ipc_de(ipc: dict, anio: int) -> tuple[float, bool]:
    """(índice, estimado). Fuera de la serie se proyecta con la última (o primera) variación anual."""
    anios = sorted(int(a) for a in ipc)
    serie = {int(a): float(v) for a, v in ipc.items()}
    if anio in serie:
        return serie[anio], False
    if anio > anios[-1]:
        crecimiento = serie[anios[-1]] / serie[anios[-2]] if len(anios) > 1 else 1.0
        return serie[anios[-1]] * crecimiento ** (anio - anios[-1]), True
    crecimiento = serie[anios[1]] / serie[anios[0]] if len(anios) > 1 else 1.0
    return serie[anios[0]] / crecimiento ** (anios[0] - anio), True


def a_valor_presente(valor: float, anio: int, anio_hoy: int, ipc: dict) -> float:
    return valor * ipc_de(ipc, anio_hoy)[0] / ipc_de(ipc, anio)[0]


# ── Ítems de la TVEC ─────────────────────────────────────────────────

# «105;0 Unidad GSF01-JUEGO DE SABANAS ... de PANAMERICANA S.A. para 8.334.165;00 COP»
_ITEM_TVEC = re.compile(
    r"(?P<cantidad>\d[\d.]*;\d+)\s+(?P<unidad>Peso \(COP\)|[^\s\d][^\s]*)\s+(?P<descripcion>.+)\s+de\s+"
    r"(?P<proveedor>[^;]+?)\s+para\s+(?P<valor>\d[\d.]*;\d{2})\s+COP\s*$"
)


def _cifra(v: str) -> float:
    return float(v.replace(".", "").replace(";", "."))


def items_tvec(fila: dict) -> list[dict]:
    """Ítems con precio unitario de una orden de la TVEC. Descarta impuestos, fletes y valores raros."""
    texto = str(fila.get("items_solicitud_inicial") or "")
    completos = str(fila.get("items") or "")
    crudos = [x for x in re.split(r"(?<=COP);\s*", texto) if x.strip()]
    hallados = [m for m in (_ITEM_TVEC.search(c.strip()) for c in crudos) if m]
    # Dónde empieza cada ítem dentro de «items», para completar las descripciones recortadas sin
    # tragarse el ítem siguiente.
    inicios = sorted(
        {i for m in hallados if (i := completos.find(m["descripcion"].strip().removesuffix("...").strip()[:15])) >= 0}
    )
    salida = []
    for m in hallados:
        if m["unidad"].startswith("Peso"):
            continue
        cantidad, valor = _cifra(m["cantidad"]), _cifra(m["valor"])
        if cantidad <= 0 or valor <= 0:
            continue
        desc = m["descripcion"].strip()
        if desc.endswith("..."):  # la TVEC recorta; la descripción completa está en «items»
            prefijo = desc[:-3].strip()
            i = completos.find(prefijo)
            if i >= 0:
                fin = next((j for j in inicios if j > i), len(completos))
                desc = completos[i:fin].rstrip("; ")
            else:
                desc = prefijo
        n = normalizar(desc)
        if not n or re.search(r"gravamen|flete|transporte|envio|instalacion|iva\b", n):
            continue
        unitario = valor / cantidad
        if not 100 <= unitario <= 5_000_000_000:
            continue
        salida.append(
            {
                "descripcion": re.sub(r"\s+", " ", re.sub(r"(?i)\bgsf\d+\s*-\s*", "", desc)).strip()[:200],
                "unidad": normalizar_unidad(m["unidad"]),
                "cantidad": cantidad,
                "precio_unitario": round(unitario),
                "fecha": str(fila.get("fecha") or "")[:10],
                "anio": int(str(fila.get("a_o") or str(fila.get("fecha") or "0")[:4])),
                "departamento": fila.get("departamento"),
                "orden": str(fila.get("identificador_de_la_orden") or ""),
            }
        )
    return salida


# ── Producto principal y medidas ─────────────────────────────────────

_CORTAS = {"kit", "set", "gel", "pan"}
_MEDIDA_TOKEN = re.compile(r"^(\d+(?:\.\d+)?)([a-z0-9]+)$")


def _singular(p: str) -> str:
    if p.endswith("es") and len(p) > 5 and p[-3] not in "aeiou":
        return p[:-2]
    return p[:-1] if p.endswith("s") and len(p) > 4 else p


def producto(toks: list[str]) -> str | None:
    """Producto principal: la primera palabra de verdad (salta prefijos de catálogo como «dts», «gs»)."""
    for t in toks:
        if t.isalpha() and (len(t) >= 4 or t in _CORTAS):
            return _singular(t)
    return None


def medidas(toks: list[str]) -> dict[str, tuple[float, ...]]:
    """Medidas de una descripción: dimensiones («3x3») y magnitudes con unidad («1000l», «5kva»)."""
    res: dict[str, tuple[float, ...]] = {}
    for t in toks:
        if "x" in t and t[0].isdigit() and "dim" not in res:
            res["dim"] = tuple(sorted((float(n) for n in t.split("x")), reverse=True)[:2])
        else:
            m = _MEDIDA_TOKEN.match(t)
            if m and not m.group(2).isdigit() and m.group(2) not in res:
                res[m.group(2)] = (float(m.group(1)),)
    return res


def _cerca(a: float, b: float, tolerancia: float = 0.15) -> bool:
    """Iguales con un margen; acepta la misma medida en metros y en centímetros (×100)."""
    return any(abs(a * k - b) <= tolerancia * max(a * k, b) for k in (1, 100, 0.01))


def medidas_compatibles(q: dict, c: dict) -> bool:
    """Si las dos descripciones traen la misma clase de medida, deben coincidir."""
    for clave in q.keys() & c.keys():
        a, b = q[clave], c[clave]
        if len(a) != len(b) or not all(_cerca(x, y) for x, y in zip(a, b)):
            return False
    return True


# ── Referencia y comparables ─────────────────────────────────────────


class Referencia:
    """Base de precios unitarios con un índice TF-IDF para encontrar comparables."""

    def __init__(self, datos: dict, anio_hoy: int | None = None):
        self.fuente = datos.get("fuente", {})
        self.generado = datos.get("generado")
        self.sha256 = datos.get("sha256")
        self.ipc = {int(a): float(v) for a, v in datos["ipc"].items()}
        self.anio_hoy = anio_hoy or datetime.now(timezone.utc).year
        self.items = datos["items"]
        listas = [tokens(x["descripcion"]) for x in self.items]
        self._tokens = [Counter(t) for t in listas]
        self._producto = [producto(t) for t in listas]
        self._medidas = [medidas(t) for t in listas]
        df = Counter(t for c in self._tokens for t in c)
        n = max(len(self.items), 1)
        self._idf = {t: math.log((1 + n) / (1 + f)) + 1 for t, f in df.items()}
        self._vectores = [self._vector(c) for c in self._tokens]
        self._indice: dict[str, list[int]] = {}
        for i, c in enumerate(self._tokens):
            for t in c:
                self._indice.setdefault(t, []).append(i)
        self._vp = [a_valor_presente(x["precio_unitario"], x["anio"], self.anio_hoy, self.ipc) for x in self.items]

    @classmethod
    def desde_archivo(cls, ruta: str | Path = RUTA_REFERENCIA, anio_hoy: int | None = None) -> Referencia:
        return cls(json.loads(Path(ruta).read_text(encoding="utf-8")), anio_hoy)

    def _vector(self, conteo: Counter) -> dict[str, float]:
        v = {t: (1 + math.log(f)) * self._idf.get(t, 1.0) for t, f in conteo.items()}
        norma = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norma for t, x in v.items()}

    def comparables(self, descripcion: str, unidad: str | None = None) -> list[dict]:
        """Ítems de la misma unidad y el mismo producto principal, con medidas compatibles, del más
        parecido al menos y sobre la similitud mínima."""
        toks = tokens(descripcion)
        q = self._vector(Counter(toks))
        if not q:
            return []
        u = normalizar_unidad(unidad)
        prod, med = producto(toks), medidas(toks)
        candidatos = {i for t in q for i in self._indice.get(t, ())}
        res = []
        for i in candidatos:
            if self.items[i]["unidad"] != u or self._producto[i] != prod:
                continue
            if not medidas_compatibles(med, self._medidas[i]):
                continue
            v = self._vectores[i]
            sim = sum(x * v.get(t, 0.0) for t, x in q.items())
            if sim >= PARAMETROS["similitud_minima"]:
                res.append((sim, i))
        res.sort(key=lambda x: (-x[0], self.items[x[1]]["orden"]))
        return [
            {**self.items[i], "similitud": round(s, 3), "precio_vp": round(self._vp[i])}
            for s, i in res[: PARAMETROS["max_comparables"]]
        ]


_COMPARTIDA: Referencia | None = None


def referencia_compartida() -> Referencia:
    """La base versionada (data/demo), cargada una sola vez por proceso. FileNotFoundError si falta."""
    global _COMPARTIDA
    if _COMPARTIDA is None:
        if not RUTA_REFERENCIA.exists():
            raise FileNotFoundError(f"Falta {RUTA_REFERENCIA}: corra scripts/precios_referencia.py")
        _COMPARTIDA = Referencia.desde_archivo()
    return _COMPARTIDA


def _mediana(xs: list[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def puntaje_de_z(z: float) -> int:
    """30·z − 20 acotado a 0–100: z=2 → 40 (alerta) y z=3 → 70 (bloqueo)."""
    return int(max(0, min(100, round(30 * z - 20))))


def semaforo_de(puntaje: int) -> str:
    return HARD if puntaje >= 70 else SOFT if puntaje >= 40 else PASS


def evaluar_item(ref: Referencia, item: dict) -> dict:
    """Gráfico de control de un ítem: línea central, límites, puntaje, semáforo y sobrecosto estimado."""
    descripcion = str(item.get("descripcion") or "").strip()
    unidad = normalizar_unidad(item.get("unidad"))
    cantidad = float(item.get("cantidad") or 0)
    precio = int(item.get("precio_unitario") or 0)
    base = {
        "descripcion": descripcion,
        "unidad": unidad,
        "cantidad": cantidad,
        "precio_unitario": precio,
        "valor": round(precio * cantidad),
    }
    comps = ref.comparables(descripcion, unidad)
    if len(comps) < PARAMETROS["min_comparables"]:
        return {
            **base,
            "veredicto": SIN_REFERENCIA,
            "puntaje": None,
            "referencia": {"n": len(comps)},
            "puntos": comps,
            "explicacion": (
                f"Solo hay {len(comps)} compras parecidas en la Tienda Virtual del Estado: no alcanza para "
                f"un precio de referencia (mínimo {PARAMETROS['min_comparables']}). Revise el precio a mano."
            ),
        }
    logs = [math.log(c["precio_vp"]) for c in comps]
    m = _mediana(logs)
    mad = _mediana([abs(x - m) for x in logs])
    sigma = max(1.4826 * mad, PARAMETROS["sigma_minima"])
    cl, uwl, ucl = (round(math.exp(m + k * sigma)) for k in (0, PARAMETROS["z_alerta"], PARAMETROS["z_bloqueo"]))
    z = (math.log(precio) - m) / sigma if precio > 0 else 0.0
    puntaje = puntaje_de_z(z)
    veredicto = semaforo_de(puntaje)
    veces = precio / cl if cl else 0
    if veredicto == HARD:
        texto = f"El precio es {veces:.1f} veces la mediana de {len(comps)} compras parecidas y pasa el límite de control."
    elif veredicto == SOFT:
        texto = f"El precio es {veces:.1f} veces la mediana de {len(comps)} compras parecidas: necesita el aval de un auditor."
    else:
        texto = f"El precio está dentro de lo pagado en {len(comps)} compras parecidas."
    dispersa = sigma > PARAMETROS["sigma_dispersa"]
    if dispersa:
        texto += " Ojo: esas compras tienen precios muy distintos entre sí; detalle medidas y material para afinar."
    return {
        **base,
        "veredicto": veredicto,
        "puntaje": puntaje,
        "z": round(z, 2),
        "veces_mediana": round(veces, 2),
        "referencia": {
            "n": len(comps),
            "cl": cl,
            "uwl": uwl,
            "ucl": ucl,
            "sigma_log": round(sigma, 4),
            "dispersa": dispersa,
            "anio_valor_presente": ref.anio_hoy,
            "desde": min(c["fecha"] for c in comps),
            "hasta": max(c["fecha"] for c in comps),
        },
        # Solo hay sobrecosto cuando el precio sale de lo normal: un poco sobre la mediana no lo es.
        "sobrecosto_estimado": round(max(0, precio - cl) * cantidad) if veredicto in (SOFT, HARD) else 0,
        "exceso_sobre_limite": round(max(0, precio - ucl) * cantidad),
        "puntos": comps,
        "explicacion": texto,
    }


def validar_items(items) -> list[dict]:
    """Ítems limpios de una factura o una cotización, o ValueError con el motivo."""
    if not isinstance(items, list) or not items:
        raise ValueError("Agregue al menos un ítem con descripción, unidad, cantidad y precio unitario")
    if len(items) > 100:
        raise ValueError("Máximo 100 ítems por revisión")
    limpios = []
    for n, x in enumerate(items, 1):
        if not isinstance(x, dict):
            raise ValueError(f"Ítem {n}: formato inválido")
        desc = re.sub(r"\s+", " ", str(x.get("descripcion") or "")).strip()
        if len(desc) < 3 or len(desc) > 300:
            raise ValueError(f"Ítem {n}: la descripción va de 3 a 300 caracteres")
        try:
            cantidad = float(str(x.get("cantidad")).replace(",", "."))
            precio = int(str(x.get("precio_unitario")).replace(".", "").replace(" ", ""))
        except (TypeError, ValueError):
            raise ValueError(f"Ítem {n}: cantidad y precio unitario deben ser números") from None
        if not 0 < cantidad <= 10_000_000 or not math.isfinite(cantidad):
            raise ValueError(f"Ítem {n}: la cantidad debe ser mayor que cero")
        if not 0 < precio <= 100_000_000_000:
            raise ValueError(f"Ítem {n}: el precio unitario va en pesos enteros, mayor que cero")
        limpios.append(
            {"descripcion": desc, "unidad": normalizar_unidad(x.get("unidad")), "cantidad": cantidad, "precio_unitario": precio}
        )
    return limpios


def evaluar_factura(ref: Referencia, items: list[dict], con_puntos: bool = True) -> dict:
    """Revisión de precios de varios ítems: el peor semáforo manda."""
    evaluados = [evaluar_item(ref, x) for x in validar_items(items)]
    con_ref = [x for x in evaluados if x["veredicto"] != SIN_REFERENCIA]
    # Los ítems sin referencia no bloquean ni avalan: manda el peor de los que sí tienen.
    semaforo = max((x["veredicto"] for x in con_ref), key=ORDEN_SEMAFORO.get) if con_ref else SIN_REFERENCIA
    if not con_puntos:
        evaluados = [{k: v for k, v in x.items() if k != "puntos"} for x in evaluados]
    return {
        "semaforo": semaforo,
        "puntaje": max((x["puntaje"] for x in con_ref), default=None),
        "items": evaluados,
        "valor_total": sum(x["valor"] for x in evaluados),
        "sobrecosto_estimado": sum(x.get("sobrecosto_estimado", 0) for x in evaluados),
        "sin_referencia": sum(1 for x in evaluados if x["veredicto"] == SIN_REFERENCIA),
        "fuente": {
            "tvec": TVEC_DATASET,
            "referencia_sha256": ref.sha256,
            "referencia_generada": ref.generado,
            "anio_valor_presente": ref.anio_hoy,
            "parametros": dict(PARAMETROS),
        },
    }


# ── Descarga (red) ───────────────────────────────────────────────────


def _get_json(url: str, params: dict, intentos: int = 3, espera: float = 60):
    consulta = f"{url}?{urllib.parse.urlencode(params)}"
    for n in range(intentos):
        try:
            with urllib.request.urlopen(consulta, timeout=espera) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            if n == intentos - 1:
                raise
            time.sleep(2 * (n + 1))
    return None


def descargar_ipc() -> dict[int, float]:
    datos = _get_json(IPC_URL, {"format": "json", "date": "2010:2030", "per_page": 100})
    return {int(r["date"]): float(r["value"]) for r in datos[1] if r.get("value") is not None}


def descargar_tvec(desde_anio: int, palabras=PALABRAS_EMERGENCIA, limite_por_palabra: int = 5000) -> list[dict]:
    """Órdenes de la TVEC que mencionan bienes de emergencia. Nunca pide el nombre del solicitante."""
    campos = "a_o,fecha,identificador_de_la_orden,departamento,items_solicitud_inicial,items"
    filas: dict[str, dict] = {}
    for palabra in palabras:
        lote = _get_json(
            TVEC_URL,
            {
                "$select": campos,
                "$where": f"upper(items_solicitud_inicial) like '%{palabra}%' and a_o >= '{desde_anio}'",
                "$limit": limite_por_palabra,
                "$order": "identificador_de_la_orden",
            },
        )
        for f in lote or []:
            filas[str(f.get("identificador_de_la_orden"))] = f
    return list(filas.values())


def construir_referencia(filas: list[dict], ipc: dict, palabras=PALABRAS_EMERGENCIA) -> dict:
    """Base de referencia: solo los ítems que nombran un bien de emergencia, sin repetir orden+ítem."""
    claves = [normalizar(p) for p in palabras]
    items, vistos = [], set()
    for f in filas:
        for x in items_tvec(f):
            n = normalizar(x["descripcion"])
            if not any(k in n for k in claves):
                continue
            clave = (x["orden"], n, x["precio_unitario"])
            if clave in vistos:
                continue
            vistos.add(clave)
            items.append(x)
    items.sort(key=lambda x: (x["fecha"], x["orden"], x["descripcion"]))
    cuerpo = {
        "fuente": {
            "tvec": f"datos.gov.co {TVEC_DATASET} (Tienda Virtual del Estado Colombiano, órdenes de compra)",
            "ipc": "Banco Mundial FP.CPI.TOTL (IPC anual de Colombia, 2010 = 100)",
            "palabras": list(palabras),
        },
        "generado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ipc": {str(a): v for a, v in sorted(ipc.items())},
        "items": items,
    }
    import hashlib

    cuerpo["sha256"] = hashlib.sha256(
        json.dumps(cuerpo["items"], ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    return cuerpo
