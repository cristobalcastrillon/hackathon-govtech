"""
matcher_nombres – coincidencia de nombres por tokens, independiente del orden,
de tildes, de la Ñ, de la puntuación y de los espacios.

Pensado para listas restrictivas (SARLAFT): el peor error es el FALSO NEGATIVO,
así que la regla base es tolerante con el formato pero estricta con el contenido:

    Un registro COINCIDE con la consulta si TODOS los tokens significativos de la
    consulta aparecen como tokens completos en el registro, en cualquier orden.

    consulta "Hernández Gómez Juan"  ↔  registro "JUAN CARLOS HERNANDEZ GOMEZ"  → coincide
    consulta "JUAN PEREZ"            ↔  registro "PEREZ, Juan"                  → coincide
    consulta "ANA"                   ↔  registro "MARIANA LOPEZ"                → NO (token completo)

Normalización (normalizar / tokens):
    - Mayúsculas, sin tildes ni diacríticos (Á→A, Ü→U, Ç→C) y Ñ→N.
    - Apóstrofos y puntos se eliminan uniendo ("O'BRIEN"→"OBRIEN", "S.A.S."→"SAS").
    - El resto de puntuación ( , ; - / ( ) etc.) se vuelve espacio.
    - Espacios colapsados.
    - tokens() descarta partículas (DE, DEL, LA, LAS, LOS, Y) y tokens de 1 carácter.
    - En la CONSULTA también se ignoran las formas societarias (SAS, SA, LTDA, LLC,
      INC, CORP, LTD, …) para que "CONSTRUCTORA ABC SAS" encuentre "CONSTRUCTORA ABC".
      Si la consulta quedara vacía por ese filtro se conservan esos tokens.

API pública (estable – la usan buscar_pep, buscar_bm, buscar_cia_leaders, buscar_icij
y está pensada para usarse desde web/buscadores.py en OFAC/ONU/UE/DIAN/BID):

    normalizar(texto) -> str
        Texto normalizado completo (incluye partículas y tokens de 1 letra).

    tokens(texto, *, consulta=False) -> list[str]
        Tokens significativos, sin duplicados, en orden de aparición.
        consulta=True además quita formas societarias (ver arriba).

    tokens_consulta(texto) -> list[str]
        Atajo de tokens(texto, consulta=True).

    coincide(consulta, registro) -> bool
        registro puede ser str o un iterable de str (p.ej. [nombre, alias1, alias2]).
        Con iterable, coincide si ALGUNA de las variantes coincide por sí sola
        (no se mezclan tokens de alias distintos).
        Consulta sin tokens significativos → False (nunca "coincide con todo").

    detalle(consulta, registro) -> dict
        {"coincide": bool, "tipo": "exacta"|"contenida"|"parcial"|"ninguna",
         "puntaje": float 0..1 (fracción de tokens de la consulta presentes),
         "tokens_consulta": [...], "encontrados": [...], "faltantes": [...],
         "variante": str (la variante del registro que mejor coincidió)}
        tipo "exacta"   = mismos tokens en ambos lados (orden libre)
        tipo "contenida"= todos los de la consulta están, el registro tiene más
        tipo "parcial"  = solo algunos (coincide=False; útil para revisión manual)

    filtrar(consulta, registros, campos) -> list
        registros: iterable de dicts; campos: lista de claves (o callable que
        devuelve str/lista de str). Devuelve los registros que coinciden, ordenados
        de mejor a peor (exacta antes que contenida, menos tokens sobrantes primero).

    class IndiceTokens
        Índice invertido para listas grandes (ICIJ, OFAC…):
            idx = IndiceTokens()
            idx.agregar(id_registro, "NOMBRE DEL REGISTRO")   # o lista de variantes
            idx.construir()                                    # congela el índice
            ids = idx.buscar("consulta")                       # ids que coinciden
        buscar() aplica exactamente la misma regla que coincide().
            idx.buscar_parcial("consulta", min_tokens=2, min_fraccion=0.6)
                -> {id: n_tokens}  posibles coincidencias para revisión manual
                (registros que no traen TODAS las palabras del cliente).

Ejemplo de uso en web/buscadores.py (OFAC):

    from matcher_nombres import coincide, tokens_consulta
    if not tokens_consulta(nombre):
        raise ValueError("Nombre vacío o sin palabras significativas")
    mask = df[1].fillna("").map(lambda x: coincide(nombre, x))
    hits = df[mask]

No hay coincidencia difusa (errores de digitación): rapidfuzz no está instalado en
la imagen. Si se instala en el futuro, agregarlo como capa adicional aquí.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Callable, Iterable

__all__ = [
    "PARTICULAS", "FORMAS_SOCIETARIAS", "normalizar", "tokens", "tokens_consulta",
    "coincide", "detalle", "filtrar", "IndiceTokens",
]

# Partículas que no aportan a la identidad del nombre ("MARIA DE LOS ANGELES").
PARTICULAS = frozenset({"DE", "DEL", "LA", "LAS", "LOS", "Y"})

# Formas societarias inequívocas que se ignoran SOLO en la consulta.
# No incluye tokens cortos ambiguos como SA, CO o EN que pueden ser apellidos reales
# en personas naturales (p. ej. "JUAN SA", "LUIS CO", "MARIA EN").
FORMAS_SOCIETARIAS = frozenset({
    "SAS", "LTDA", "LTD", "LIMITED", "LLC", "INC", "CORP", "CORPORATION",
    "SCA", "SCS", "EIRL", "SRL", "SAC", "SPA", "GMBH", "PLC", "COMPANY",
    "LLP", "ESP", "LIQUIDACION",
})

# Formas societarias ampliadas cuando explícitamente se consulta una persona jurídica.
FORMAS_SOCIETARIAS_EMPRESA = FORMAS_SOCIETARIAS | frozenset({
    "SA", "CO", "CIA", "EU", "SL", "AG", "BV", "NV", "LP",
})

_RE_SIGLA = re.compile(
    r"(?<![A-Z0-9])(?:[A-Z]\.){2,}(?![A-Z0-9])"
    r"|(?<![A-Z0-9])(?:[A-Z]\.)+[A-Z](?![A-Z0-9])"
)
_RE_UNIR = re.compile(r"[\'’‘`´]")          # solo apóstrofos se unen ("O'BRIEN"→"OBRIEN")
_RE_NO_ALNUM = re.compile(r"[^A-Z0-9]+")     # puntos restantes y puntuación → espacio


def normalizar(texto) -> str:
    """Mayúsculas, sin tildes, Ñ→N, sin puntuación, espacios colapsados."""
    if texto is None:
        return ""
    if not isinstance(texto, str):
        texto = str(texto)
    if not texto:
        return ""
    t = unicodedata.normalize("NFKD", texto)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.upper()
    # Letras que NFKD no descompone
    t = t.replace("Ø", "O").replace("Æ", "AE").replace("Œ", "OE").replace("ß", "SS").replace("Đ", "D").replace("Ł", "L")
    # Unir siglas con puntos ("S.A.S."→"SAS", "S.A."→"SA") sin fusionar "J.PEREZ"→"JPEREZ"
    t = _RE_SIGLA.sub(lambda m: m.group(0).replace(".", ""), t)
    t = _RE_UNIR.sub("", t)
    t = _RE_NO_ALNUM.sub(" ", t)
    return t.strip()


def tokens(texto, *, consulta: bool = False, es_empresa: bool = False) -> list:
    """Tokens significativos (len>=2, sin partículas), sin duplicados, en orden.
    consulta=True además descarta formas societarias (si queda algo)."""
    vistos = set()
    out = []
    for tk in normalizar(texto).split():
        if len(tk) < 2 or tk in PARTICULAS or tk in vistos:
            continue
        vistos.add(tk)
        out.append(tk)
    if consulta:
        formas = FORMAS_SOCIETARIAS_EMPRESA if es_empresa else FORMAS_SOCIETARIAS
        sin_soc = []
        for i, tk in enumerate(out):
            if tk in formas:
                continue
            # "EN LIQUIDACION" se ignora como frase societaria sin borrar el apellido "EN"
            if tk == "EN" and i + 1 < len(out) and out[i + 1] == "LIQUIDACION":
                continue
            sin_soc.append(tk)
        if sin_soc:
            return sin_soc
    return out


def tokens_consulta(texto, *, es_empresa: bool = False) -> list:
    """Tokens que se exigirán al registro (ver coincide)."""
    return tokens(texto, consulta=True, es_empresa=es_empresa)


def _variantes(registro) -> list:
    if registro is None:
        return []
    if isinstance(registro, str):
        return [registro]
    try:
        return [v for v in registro if v is not None and str(v).strip()]
    except TypeError:
        return [str(registro)]


def _set_registro(texto) -> frozenset:
    # En el registro se conservan TODOS los tokens normalizados (incluye partículas
    # y formas societarias) para que la pertenencia nunca falle por el filtro.
    return frozenset(normalizar(texto).split())


def coincide(consulta, registro) -> bool:
    """True si todos los tokens significativos de la consulta están en el registro
    (o en alguna de sus variantes si registro es una lista)."""
    q = tokens_consulta(consulta)
    if not q:
        return False
    for v in _variantes(registro):
        s = _set_registro(v)
        if all(t in s for t in q):
            return True
    return False


def detalle(consulta, registro) -> dict:
    """Información de la coincidencia (ver docstring del módulo)."""
    q = tokens_consulta(consulta)
    mejor = {"coincide": False, "tipo": "ninguna", "puntaje": 0.0,
             "tokens_consulta": q, "encontrados": [], "faltantes": list(q),
             "variante": "", "sobrantes": 0}
    if not q:
        return mejor
    for v in _variantes(registro):
        s = _set_registro(v)
        enc = [t for t in q if t in s]
        if not enc:
            continue
        falt = [t for t in q if t not in s]
        punt = len(enc) / len(q)
        sig_reg = set(tokens(v, consulta=True))
        sobrantes = len(sig_reg - set(q))
        if not falt:
            tipo = "exacta" if sobrantes == 0 else "contenida"
        else:
            tipo = "parcial"
        cand = {"coincide": not falt, "tipo": tipo, "puntaje": round(punt, 3),
                "tokens_consulta": q, "encontrados": enc, "faltantes": falt,
                "variante": str(v), "sobrantes": sobrantes}
        if (cand["puntaje"], -cand["sobrantes"]) > (mejor["puntaje"], -mejor["sobrantes"]) \
                or mejor["tipo"] == "ninguna":
            mejor = cand
    return mejor


def _orden(det: dict) -> tuple:
    rango = {"exacta": 0, "contenida": 1, "parcial": 2, "ninguna": 3}[det["tipo"]]
    return (rango, det.get("sobrantes", 0))


def filtrar(consulta, registros: Iterable, campos) -> list:
    """Devuelve los registros (dicts) que coinciden, mejor coincidencia primero.
    campos: lista de claves cuyos valores son variantes del nombre, o un callable
    registro -> str | list[str]."""
    if not tokens_consulta(consulta):
        return []
    if callable(campos):
        extraer: Callable = campos
    else:
        claves = list(campos)

        def extraer(r):
            return [r.get(k) for k in claves if r.get(k)]
    res = []
    for r in registros:
        d = detalle(consulta, extraer(r))
        if d["coincide"]:
            res.append((_orden(d), len(res), r))
    res.sort(key=lambda x: (x[0], x[1]))
    return [r for _, _, r in res]


class IndiceTokens:
    """Índice invertido token → ids. Misma regla que coincide().

    Memoria: un set de ids por token durante la carga; construir() lo congela en
    tuplas ordenadas. Para listas de cientos de miles de nombres conviene usar ids
    enteros.
    """

    def __init__(self):
        self._tmp: dict = {}
        self._idx: dict = {}
        self._var_to_id: list = []
        self._n = 0
        self._construido = False

    def agregar(self, id_registro, registro) -> None:
        # Cada variante (nombre principal o alias) se indexa por separado con su
        # propio id interno para no mezclar tokens entre alias distintos.
        for v in _variantes(registro):
            toks = _set_registro(v)
            if not toks:
                continue
            vid = len(self._var_to_id)
            self._var_to_id.append(id_registro)
            for tk in toks:
                self._tmp.setdefault(tk, set()).add(vid)
        self._n += 1

    def construir(self) -> "IndiceTokens":
        self._idx = {tk: frozenset(vids) for tk, vids in self._tmp.items()}
        self._tmp = {}
        self._construido = True
        return self

    def __len__(self):
        return self._n

    @property
    def vocabulario(self) -> int:
        return len(self._idx)

    def buscar(self, consulta) -> set:
        if not self._construido:
            raise RuntimeError("IndiceTokens.buscar() antes de construir()")
        q = tokens_consulta(consulta)
        if not q:
            return set()
        conjuntos = []
        for t in q:
            vids = self._idx.get(t)
            if not vids:
                return set()
            conjuntos.append(vids)
        conjuntos.sort(key=len)
        res = set(conjuntos[0])
        for c in conjuntos[1:]:
            res &= c
            if not res:
                break
        return {self._var_to_id[vid] for vid in res}

    def buscar_parcial(self, consulta, min_tokens: int = 2, min_fraccion: float = 0.6) -> dict:
        """Ids que contienen AL MENOS min_tokens y min_fraccion de los tokens de la
        consulta en UNA MISMA variante → {id: tokens_encontrados}. Útil para una
        segunda pasada de "posibles coincidencias" (revisión manual) cuando el
        registro no trae todas las palabras del cliente, p.ej. cliente
        "JUAN CARLOS PEREZ GOMEZ" vs lista "PEREZ GOMEZ, Juan" (falta CARLOS →
        buscar() no lo devuelve). Con consultas de 1 token equivale a buscar()."""
        if not self._construido:
            raise RuntimeError("IndiceTokens.buscar_parcial() antes de construir()")
        q = tokens_consulta(consulta)
        if not q:
            return {}
        necesarios = max(min(min_tokens, len(q)), -(-int(min_fraccion * 100) * len(q) // 100))
        cuenta: dict = {}
        for t in q:
            for vid in self._idx.get(t, ()):
                cuenta[vid] = cuenta.get(vid, 0) + 1
        out: dict = {}
        for vid, n in cuenta.items():
            if n >= necesarios:
                id_reg = self._var_to_id[vid]
                if n > out.get(id_reg, 0):
                    out[id_reg] = n
        return out
