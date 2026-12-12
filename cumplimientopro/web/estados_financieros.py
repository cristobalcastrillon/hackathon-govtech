"""
Extracción y análisis de estados financieros (balance y estado de resultados).

Antes: se cortaba el texto del PDF en 20.000 caracteres (en PDFs largos el estado
de resultados quedaba por fuera), los PDFs escaneados se enviaban completos a un
modelo pequeño que devolvía la plantilla en ceros, la IA multiplicaba ella misma
por miles/millones y también calculaba los indicadores. Nada se validaba.

Ahora:
1. Páginas: si el PDF tiene texto, se eligen las páginas del balance y del estado
   de resultados por sus títulos y rubros; si es escaneado, se envían las páginas
   como imágenes a un modelo con visión.
2. La IA solo TRANSCRIBE las cifras tal como aparecen y la unidad declarada; la app
   convierte a pesos, completa totales derivables y valida que el balance cuadre.
   Si no cuadra o faltan rubros clave, se reintenta con el modelo superior.
3. Los indicadores se calculan con fórmulas. La IA solo da la lectura cualitativa y
   el cupo sugerido, que la app limita con reglas (≤ 60 % del activo corriente y
   ≤ 50 % del patrimonio). Sin cifras confiables no se emite análisis.
"""
import base64
import io
import json
import os
import re
from datetime import datetime

_GEMINI = os.environ.get("LLM_PROVIDER", "openai").strip().lower() == "gemini"
# gpt-5-mini y gpt-5 ya no existen en la API (dic. 2026): base gpt-6-luna, respaldo gpt-5.4-mini
MODELO = os.environ.get("LLM_MODEL_FINANZAS") or ("gemini-2.5-flash-lite" if _GEMINI else "gpt-6-luna")
MODELO_RESPALDO = os.environ.get("LLM_MODEL_FINANZAS_RESPALDO") or (
    "gemini-3.5-flash-lite" if _GEMINI else "gpt-5.4-mini")
RAZONAMIENTO = os.environ.get("LLM_REASONING_FINANZAS", "low")
MAX_PAGINAS_IMAGEN = 12
MAX_CARACTERES = 45000

CAMPOS = ["activos_corrientes", "activos_no_corrientes", "activos_totales",
          "pasivos_corrientes", "pasivos_no_corrientes", "pasivos_totales", "patrimonio",
          "ingresos", "costos", "utilidad_bruta", "gastos_operacionales", "utilidad_operacional",
          "gastos_financieros", "utilidad_neta", "efectivo_equivalentes", "cuentas_por_cobrar",
          "inventarios", "cuentas_por_pagar", "deuda_financiera", "capital_social"]
CLAVE = ["activos_totales", "pasivos_totales", "patrimonio", "ingresos", "utilidad_neta"]
ESCALA = {"pesos": 1, "miles": 1_000, "millones": 1_000_000}

_TITULOS = re.compile(r"ESTADOS?\s+DE\s+SITUACI[OÓ]N\s+FINANCIERA|BALANCE\s+GENERAL|ESTADOS?\s+DE\s+RESULTADOS?"
                      r"|RESULTADO\s+INTEGRAL|ESTADO\s+DE\s+P[EÉ]RDIDAS\s+Y\s+GANANCIAS", re.I)
_RUBROS = re.compile(r"TOTAL\s+(DEL\s+)?ACTIVOS?|TOTAL\s+(DEL\s+)?PASIVOS?|TOTAL\s+(DEL\s+)?PATRIMONIO"
                     r"|INGRESOS\s+DE\s+ACTIVIDADES|INGRESOS\s+OPERACIONALES|COSTOS?\s+DE\s+VENTAS"
                     r"|UTILIDAD|P[EÉ]RDIDA|RESULTADO\s+DEL\s+(EJERCICIO|PERIODO)|ACTIVOS?\s+CORRIENTES?", re.I)

_PROMPT = """Eres contador público en Colombia. Del documento (estados financieros de una empresa)
transcribe las cifras del ESTADO DE SITUACIÓN FINANCIERA (balance general) y del ESTADO DE
RESULTADOS para CADA período (columna) que aparezca, normalmente el año actual y el anterior.

REGLAS:
- Copia cada número TAL COMO APARECE en el documento: no multipliques ni conviertas unidades.
  Números entre paréntesis o con signo menos son negativos.
- En "unidad" indica lo que declara el documento: "pesos", "miles" (p. ej. "cifras expresadas en
  miles de pesos", "(000)") o "millones". Si no lo dice, "no_indicada".
- Usa los TOTALES del documento: total activo corriente, total activo no corriente, total activo,
  total pasivo corriente / no corriente / total, total patrimonio, ingresos de actividades
  ordinarias (ventas), costo de ventas, utilidad bruta, gastos de administración y ventas,
  utilidad operacional, gastos financieros, utilidad (pérdida) neta del ejercicio.
- Si un rubro NO aparece, pon null. NUNCA pongas 0 por no encontrarlo.
- Un guion "-" en la columna de un rubro que sí aparece significa cero: pon 0.
- Si el documento no contiene estados financieros legibles, devuelve "periodos": [].

Responde SOLO este JSON:
{"empresa": "razón social", "nit": "NIT sin dígito de verificación", "unidad": "pesos|miles|millones|no_indicada",
 "dictamen_auditor": "limpio|con_salvedades|negativo|abstencion|no_disponible",
 "notas_relevantes": "máx 300 caracteres",
 "periodos": [{"periodo": "2025", "fecha_corte": "2025-12-31",
   "activos_corrientes": null, "activos_no_corrientes": null, "activos_totales": null,
   "pasivos_corrientes": null, "pasivos_no_corrientes": null, "pasivos_totales": null, "patrimonio": null,
   "ingresos": null, "costos": null, "utilidad_bruta": null, "gastos_operacionales": null,
   "utilidad_operacional": null, "gastos_financieros": null, "utilidad_neta": null,
   "efectivo_equivalentes": null, "cuentas_por_cobrar": null, "inventarios": null,
   "cuentas_por_pagar": null, "deuda_financiera": null, "capital_social": null}]}"""


def _cliente():
    from openai import OpenAI
    timeout = float(os.environ.get("LLM_TIMEOUT_FINANZAS", "180"))
    if os.environ.get("LLM_PROVIDER", "openai").strip().lower() == "gemini":
        # Misma API (compatible con OpenAI) en el servicio de Gemini
        return OpenAI(api_key=os.environ.get("GEMINI_API_KEY", ""), timeout=timeout, max_retries=1,
                      base_url=os.environ.get("GEMINI_BASE_URL")
                      or "https://generativelanguage.googleapis.com/v1beta/openai/")
    return OpenAI(api_key=os.environ.get("OPENAI_API_KEY", ""), timeout=timeout, max_retries=1)


def _llm_json(contenido, modelo):
    params = {"model": modelo, "messages": [{"role": "user", "content": contenido}],
              "response_format": {"type": "json_object"}}
    if modelo.startswith(("gpt-5", "gpt-6", "gemini-3", "gemini-4")):
        params["reasoning_effort"] = RAZONAMIENTO
    resp = _cliente().chat.completions.create(**params)
    texto = (resp.choices[0].message.content or "").strip()
    if not texto:
        raise ValueError("la IA no devolvió respuesta")
    return json.loads(texto)


# ── Lectura del PDF ────────────────────────────────────────────────
def _textos_paginas(file_bytes):
    """Texto de cada página con la lectura que capte más cifras entre pdfplumber y
    PyMuPDF: según cómo se generó el PDF, una de las dos puede devolver letras
    separadas ("A C T I V O S") y perder todos los números de la tabla."""
    import fitz
    import pdfplumber
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            plumber = [(p.extract_text() or "") for p in pdf.pages]
    except Exception:
        plumber = []
    try:
        with fitz.open(stream=file_bytes, filetype="pdf") as doc:
            mupdf = [p.get_text() or "" for p in doc]
    except Exception:
        mupdf = []
    n = max(len(plumber), len(mupdf))
    plumber += [""] * (n - len(plumber))
    mupdf += [""] * (n - len(mupdf))
    def valor(t):
        return (_cifras(t), len(_RUBROS.findall(t)), len(t.strip()))
    return [a if valor(a) >= valor(b) else b for a, b in zip(plumber, mupdf)]


def _cifras(texto):
    """Montos con separador de miles (1.234.567): las páginas de los estados tienen decenas;
    el índice, la carta del revisor y las notas narrativas casi ninguno."""
    return len(re.findall(r"\d{1,3}(?:[.,]\d{3})+", texto or ""))


def _seleccionar_paginas(textos, maximo=8):
    """Páginas del balance y del estado de resultados: muchas cifras y título o rubros.
    Se agregan las vecinas con cifras (continuaciones) y se prefieren las primeras:
    los estados van antes que las notas."""
    candidatas = set()
    for i, t in enumerate(textos):
        if _cifras(t) >= 12 and (_TITULOS.search(t[:900]) or len(_RUBROS.findall(t)) >= 3):
            candidatas.add(i)
            for j in (i - 1, i + 1):
                if 0 <= j < len(textos) and _cifras(textos[j]) >= 12:
                    candidatas.add(j)
    elegidas, total = [], 0
    for i in sorted(candidatas):
        if len(elegidas) >= maximo or total + len(textos[i]) > MAX_CARACTERES:
            break
        elegidas.append(i)
        total += len(textos[i])
    if not elegidas:  # sin páginas reconocibles: las primeras hasta el límite
        for i, t in enumerate(textos):
            if total + len(t) > MAX_CARACTERES or len(elegidas) >= maximo:
                break
            elegidas.append(i)
            total += len(t)
    return elegidas


def _paginas_para_vision(textos, elegidas, maximo=10):
    """Para leer como imagen: las páginas elegidas, sus vecinas con poco texto (tablas
    pegadas como imagen) y, en PDFs mixtos, las páginas escaneadas del comienzo, donde
    suelen ir los estados (antes de las notas)."""
    v = set(elegidas)
    for i in elegidas:
        for j in (i - 2, i - 1, i + 1, i + 2):
            if 0 <= j < len(textos) and len(textos[j].strip()) < 500:
                v.add(j)
    v |= {j for j in range(1, min(15, len(textos))) if len(textos[j].strip()) < 50}
    return sorted(v)[:maximo]


def _parece_camara_de_comercio(textos):
    t = " ".join(textos[:3]).upper()
    return "CAMARA DE COMERCIO" in t.replace("Á", "A") and "CERTIFICA" in t and \
        not any(_cifras(x) >= 12 for x in textos)


def _imagenes_paginas(file_bytes, paginas=None, maximo=MAX_PAGINAS_IMAGEN):
    import fitz
    imagenes = []
    with fitz.open(stream=file_bytes, filetype="pdf") as doc:
        indices = paginas if paginas is not None else range(len(doc))
        for i in list(indices)[:maximo]:
            pix = doc[i].get_pixmap(matrix=fitz.Matrix(1.8, 1.8))
            imagenes.append(base64.b64encode(pix.tobytes("jpeg", jpg_quality=80)).decode())
    return imagenes


def _contenido_imagenes(imagenes, nota):
    contenido = [{"type": "text", "text": _PROMPT + "\n\n" + nota}]
    contenido += [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}", "detail": "high"}}
                  for b in imagenes]
    return contenido


# ── Números y validación ───────────────────────────────────────────
def _numero(v):
    """'1.234.567' / '(12.345)' / '-1,234.50' / 1234 -> float (None si no es número)."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if s in ("-", "–", "—"):
        return 0.0  # en los estados financieros un guion en la cifra es cero
    if not s or s.lower() in ("null", "none", "n/a", "nd"):
        return None
    negativo = s.startswith("(") and s.endswith(")") or s.startswith("-") or s.endswith("-")
    s = re.sub(r"[^0-9.,]", "", s)
    if not s:
        return None
    if "." in s and "," in s:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        s = s.replace("," if dec == "." else ".", "").replace(dec, ".")
    elif s.count(".") > 1 or s.count(",") > 1:
        s = s.replace(".", "").replace(",", "")
    elif "." in s or "," in s:
        sep = "." if "." in s else ","
        entero, frac = s.split(sep)
        s = entero + frac if len(frac) == 3 else entero + "." + frac
    try:
        n = float(s)
    except ValueError:
        return None
    return -n if negativo else n


def _cerca(a, b, tol=0.015):
    return a is not None and b is not None and abs(a - b) <= tol * max(abs(a), abs(b), 1)


def _anio(p):
    m = re.search(r"(19|20)\d{2}", f"{p.get('fecha_corte') or ''} {p.get('periodo') or ''}")
    return int(m.group(0)) if m else 0


def _normalizar(crudo):
    """Convierte a pesos, completa derivables, ordena períodos y valida."""
    unidad = str(crudo.get("unidad") or crudo.get("unidad_original") or "no_indicada").lower()
    unidad = "miles" if "mil" in unidad and "millon" not in unidad else (
        "millones" if "millon" in unidad else ("pesos" if "peso" in unidad else "no_indicada"))
    factor = ESCALA.get(unidad, 1)
    periodos, advertencias = [], []
    for p in crudo.get("periodos") or []:
        q = {"periodo": str(p.get("periodo") or "").strip(), "fecha_corte": p.get("fecha_corte")}
        for c in CAMPOS:
            n = _numero(p.get(c))
            q[c] = None if n is None else n * factor
        for c in ("costos", "gastos_operacionales", "gastos_financieros"):  # se manejan como valores positivos
            if q[c] is not None:
                q[c] = abs(q[c])
        if q["activos_totales"] is None and None not in (q["activos_corrientes"], q["activos_no_corrientes"]):
            q["activos_totales"] = q["activos_corrientes"] + q["activos_no_corrientes"]
        if q["pasivos_totales"] is None and None not in (q["pasivos_corrientes"], q["pasivos_no_corrientes"]):
            q["pasivos_totales"] = q["pasivos_corrientes"] + q["pasivos_no_corrientes"]
        if q["patrimonio"] is None and None not in (q["activos_totales"], q["pasivos_totales"]):
            q["patrimonio"] = q["activos_totales"] - q["pasivos_totales"]
        if q["utilidad_bruta"] is None and None not in (q["ingresos"], q["costos"]):
            q["utilidad_bruta"] = q["ingresos"] - q["costos"]
        if any(q[c] is not None for c in CAMPOS):
            periodos.append(q)
    periodos.sort(key=_anio)  # del más antiguo al más reciente (el último es el actual)

    cuadra, subtotales = [], []
    for q in periodos:
        etiqueta = q["periodo"] or "período"
        faltan = [c for c in CLAVE if q[c] is None]
        if faltan:
            advertencias.append(f"{etiqueta}: no se encontró {', '.join(f.replace('_', ' ') for f in faltan)}")
        a, pa, pt = q["activos_totales"], q["pasivos_totales"], q["patrimonio"]
        if None not in (a, pa, pt):
            ok = _cerca(a, pa + pt)
            cuadra.append(ok)
            if not ok:
                advertencias.append(f"{etiqueta}: el balance no cuadra (activos ≠ pasivos + patrimonio)")
        # Subtotales: de ellos salen la razón corriente y el capital de trabajo
        for corr, no_corr, total, nombre in (("activos_corrientes", "activos_no_corrientes", "activos_totales", "activo"),
                                             ("pasivos_corrientes", "pasivos_no_corrientes", "pasivos_totales", "pasivo")):
            c1, c2, t = q[corr], q[no_corr], q[total]
            if t is None or c1 is None:
                continue
            ok = _cerca(t, c1 + c2) if c2 is not None else abs(c1) <= abs(t) * 1.001
            subtotales.append(ok)
            if not ok:
                advertencias.append(f"{etiqueta}: {nombre} corriente + no corriente ≠ {nombre} total")
        if a is not None and 0 < abs(a) < 1_000_000:
            advertencias.append(f"{etiqueta}: activos menores a $1 millón: revisa la unidad (¿miles o millones?)")
    if unidad == "no_indicada" and periodos:
        advertencias.append("El documento no indica la unidad: se asumieron pesos")
    completos = [q for q in periodos if all(q[c] is not None for c in CLAVE)]
    return {
        "empresa": crudo.get("empresa") or "",
        "nit": re.sub(r"\D", "", str(crudo.get("nit") or ""))[:12],
        "unidad_original": unidad,
        "dictamen_auditor": crudo.get("dictamen_auditor") or "no_disponible",
        "notas_relevantes": str(crudo.get("notas_relevantes") or "")[:300],
        "periodos": periodos,
        "validacion": {
            "balance_cuadra": bool(cuadra) and all(cuadra),
            "periodos_completos": len(completos),
            "subtotales_cuadran": all(subtotales),
            "confiable": bool(completos) and bool(cuadra) and all(cuadra) and all(subtotales),
            "advertencias": advertencias[:12],
        },
    }


def _puntaje(res):
    v = res["validacion"]
    return (v["confiable"], v["periodos_completos"], v["balance_cuadra"], v["subtotales_cuadran"],
            -len(v["advertencias"]))


# ── Extracción ─────────────────────────────────────────────────────
def extraer(file_bytes):
    """Estados financieros del PDF -> dict con periodos en pesos y validación.
    Intentos (se detiene en el primero confiable): texto con el modelo base, imagen de
    las páginas con el modelo base, y lo mismo con el modelo superior."""
    try:
        textos = _textos_paginas(file_bytes)
    except Exception:
        textos = []
    if textos and _parece_camara_de_comercio(textos):
        return {"error": "El documento parece un certificado de Cámara de Comercio, no estados financieros.",
                "periodos": []}

    intentos = []
    if sum(len(t) for t in textos) >= 200:
        elegidas = _seleccionar_paginas(textos)
        texto = _PROMPT + "\n\nTEXTO (páginas " + ", ".join(str(i + 1) for i in elegidas) + "):\n" + \
            "\n\n".join(f"--- Página {i + 1} ---\n{textos[i]}" for i in elegidas)
        vision = _paginas_para_vision(textos, elegidas)
        intentos = [("texto", MODELO, lambda: texto, f"texto de {len(elegidas)} página(s)"),
                    ("imagen", MODELO, lambda: _contenido_imagenes(
                        _imagenes_paginas(file_bytes, vision), "Estas son las páginas de los estados financieros."),
                     f"imagen de {len(vision)} página(s)"),
                    ("texto", MODELO_RESPALDO, lambda: texto, f"texto de {len(elegidas)} página(s)"),
                    ("imagen", MODELO_RESPALDO, lambda: _contenido_imagenes(
                        _imagenes_paginas(file_bytes, vision), "Estas son las páginas de los estados financieros."),
                     f"imagen de {len(vision)} página(s)")]
    else:
        def escaneado():
            imgs = _imagenes_paginas(file_bytes)
            if not imgs:
                raise ValueError("el PDF no tiene páginas legibles")
            return _contenido_imagenes(imgs, "El documento está escaneado: estas son sus páginas.")
        intentos = [("imagen", MODELO, escaneado, "páginas escaneadas"),
                    ("imagen", MODELO_RESPALDO, escaneado, "páginas escaneadas")]

    mejor, errores, cache = None, [], {}
    for tipo, modelo, armar, fuente in intentos:
        try:
            if tipo not in cache:
                cache[tipo] = armar()
            res = _normalizar(_llm_json(cache[tipo], modelo))
        except Exception as e:
            errores.append(f"{modelo}/{tipo}: {e}")
            continue
        res["modelo"], res["fuente"] = modelo, fuente
        if mejor is None or _puntaje(res) > _puntaje(mejor):
            mejor = res
        if mejor["validacion"]["confiable"]:
            break
    if mejor is None:
        return {"error": "No se pudieron leer los estados financieros: " + "; ".join(errores)[:300], "periodos": []}
    if not mejor["periodos"]:
        return {"error": "No se encontraron cifras de balance ni de estado de resultados en el documento.",
                "periodos": []}
    return mejor


# ── Análisis ───────────────────────────────────────────────────────
def _div(a, b, pct=False):
    if a is None or b in (None, 0):
        return None
    return round(a / b * (100 if pct else 1), 2)


def indicadores(q):
    ac, pc = q.get("activos_corrientes"), q.get("pasivos_corrientes")
    return {
        "razon_corriente": _div(ac, pc),
        "prueba_acida": _div(None if ac is None else ac - (q.get("inventarios") or 0), pc),
        "nivel_endeudamiento": _div(q.get("pasivos_totales"), q.get("activos_totales"), True),
        "endeudamiento_financiero": _div(q.get("deuda_financiera"), q.get("activos_totales"), True),
        "margen_bruto": _div(q.get("utilidad_bruta"), q.get("ingresos"), True),
        "margen_operacional": _div(q.get("utilidad_operacional"), q.get("ingresos"), True),
        "margen_neto": _div(q.get("utilidad_neta"), q.get("ingresos"), True),
        "roe": _div(q.get("utilidad_neta"), q.get("patrimonio"), True),
        "roa": _div(q.get("utilidad_neta"), q.get("activos_totales"), True),
        "capital_trabajo_neto": None if None in (ac, pc) else ac - pc,
    }


def _variaciones(periodos):
    """Cambios fuertes entre los dos últimos períodos (calculados, no estimados)."""
    if len(periodos) < 2:
        return []
    ant, act = periodos[-2], periodos[-1]
    out = []
    for campo, nombre in (("ingresos", "Ingresos"), ("utilidad_neta", "Utilidad neta"),
                          ("patrimonio", "Patrimonio"), ("pasivos_totales", "Pasivos"),
                          ("activos_totales", "Activos"), ("cuentas_por_cobrar", "Cuentas por cobrar")):
        a, b = ant.get(campo), act.get(campo)
        if a in (None, 0) or b is None:
            continue
        cambio = (b - a) / abs(a) * 100
        if abs(cambio) >= 40:
            out.append({"indicador": nombre,
                        "descripcion": f"{nombre} {'aumentó' if cambio > 0 else 'disminuyó'} {abs(cambio):.0f} % "
                                       f"entre {ant.get('periodo')} y {act.get('periodo')}.",
                        "severidad": "alta" if abs(cambio) >= 80 else "media"})
        if campo == "utilidad_neta" and a > 0 > b:
            out.append({"indicador": nombre, "severidad": "alta",
                        "descripcion": f"Pasó de utilidad a pérdida entre {ant.get('periodo')} y {act.get('periodo')}."})
    return out


def analizar(eeff, datos_camara=None, resultados_listas=None):
    """Dictamen de riesgo crediticio. Indicadores con fórmulas; la IA da la lectura."""
    periodos = [p for p in (eeff.get("periodos") or []) if isinstance(p, dict)]
    val = eeff.get("validacion") or {}
    utiles = [p for p in periodos if all(p.get(c) not in (None, "") for c in CLAVE)]
    if not utiles:
        return {"error": "No hay cifras suficientes en los estados financieros para un análisis crediticio "
                         "(faltan activos, pasivos, patrimonio, ingresos o utilidad neta)."}
    actual = utiles[-1]
    ind = indicadores(actual)
    variaciones = _variaciones(utiles)
    listas = []
    for r in resultados_listas or []:
        estado = r.get("estado") or ("no_consultada" if r.get("error") else
                                     ("coincidencia" if r.get("encontrados") else "limpio"))
        if estado in ("coincidencia", "coincidencia_nombre", "no_consultada"):
            listas.append(f"- {r.get('lista_nombre', r.get('lista_id'))}: {estado.replace('_', ' ')}")
    camara = ""
    if datos_camara:
        camara = "\n".join(f"- {k}: {v}" for k, v in datos_camara.items() if v)
    prompt = f"""Eres analista de riesgo crediticio en Colombia. Con estos datos YA CALCULADOS (no recalcules
los indicadores), da tu lectura del riesgo de otorgar crédito comercial.

Empresa: {eeff.get('empresa') or 'N/D'}
Cámara de comercio:
{camara or '- sin datos'}
Período actual ({actual.get('periodo')}), cifras en pesos:
{json.dumps({c: actual.get(c) for c in CAMPOS}, ensure_ascii=False)}
Indicadores (porcentajes ya multiplicados por 100): {json.dumps(ind, ensure_ascii=False)}
Variaciones entre períodos: {json.dumps(variaciones, ensure_ascii=False) or '[]'}
Advertencias de la lectura del documento: {json.dumps(val.get('advertencias') or [], ensure_ascii=False)}
Due diligence (solo lo relevante): {chr(10).join(listas) or 'sin coincidencias ni fuentes fallidas'}

Pautas de cupo: base 15-40 % del patrimonio (hasta 50 % si la razón corriente > 1,5); nunca más del 60 %
del activo corriente; conservador si razón corriente < 1, endeudamiento > 70 %, pérdidas o patrimonio
negativo; reducir mucho o negar con coincidencias en listas de sanciones.

Responde SOLO este JSON:
{{"fortalezas": ["..."], "debilidades": ["..."], "nivel_riesgo_crediticio": "bajo|medio|alto|muy_alto",
  "score_crediticio": 0, "monto_maximo_credito_sugerido": 0, "justificacion_monto": "3-5 oraciones",
  "recomendacion": "otorgar_credito|otorgar_con_condiciones|no_otorgar_credito",
  "recomendacion_detalle": "3-5 oraciones que integren lo financiero y el due diligence"}}"""
    try:
        r = _llm_json(prompt, MODELO)
    except Exception as e:
        return {"error": f"No se pudo generar el análisis crediticio: {e}"}

    # Límites duros del cupo (la IA propone, las reglas mandan)
    monto = max(0.0, _numero(r.get("monto_maximo_credito_sugerido")) or 0.0)
    topes = []
    if actual.get("activos_corrientes") is not None:
        topes.append(actual["activos_corrientes"] * 0.6)
    if actual.get("patrimonio") is not None:
        topes.append(actual["patrimonio"] * 0.5)
    tope = max(0.0, min(topes)) if topes else None
    nota_tope = ""
    if tope is not None and monto > tope:
        nota_tope = f" El cupo propuesto se limitó a ${tope:,.0f} (máximo entre 60 % del activo corriente y 50 % del patrimonio)."
        monto = tope
    if (actual.get("patrimonio") or 0) <= 0:
        monto = 0.0
    recomendacion = r.get("recomendacion") if r.get("recomendacion") in (
        "otorgar_credito", "otorgar_con_condiciones", "no_otorgar_credito") else "otorgar_con_condiciones"
    if monto == 0:
        recomendacion = "no_otorgar_credito"
    try:
        score = max(0, min(100, int(float(r.get("score_crediticio") or 0))))
    except (TypeError, ValueError):
        score = 0
    nivel = r.get("nivel_riesgo_crediticio") if r.get("nivel_riesgo_crediticio") in (
        "bajo", "medio", "alto", "muy_alto") else "medio"
    notas = list(val.get("advertencias") or [])
    return {
        "indicadores": ind,
        "variaciones_sospechosas": variaciones,
        "fortalezas": [str(x) for x in (r.get("fortalezas") or [])][:6],
        "debilidades": [str(x) for x in (r.get("debilidades") or [])][:6],
        "nivel_riesgo_crediticio": nivel,
        "score_crediticio": score,
        "monto_maximo_credito_sugerido": round(monto),
        "justificacion_monto": str(r.get("justificacion_monto") or "") + nota_tope,
        "recomendacion": recomendacion,
        "recomendacion_detalle": str(r.get("recomendacion_detalle") or ""),
        "cifras_coherentes": bool(val.get("confiable", True)),
        "nota_cifras": ("Revisa las cifras: " + "; ".join(notas)) if notas else "",
        "periodo_analizado": actual.get("periodo"),
        "generado": datetime.now().isoformat(timespec="seconds"),
    }
