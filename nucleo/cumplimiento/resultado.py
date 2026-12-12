"""
Estado final de cada fuente, hallazgos y nivel de riesgo global.

Única regla: solo es "limpio" lo que se consultó de verdad sin coincidencias.

    limpio               consultada, sin coincidencias
    coincidencia         aparece (listas de sanciones, o fuentes consultadas por documento)
    coincidencia_nombre  aparece solo por nombre: posible homónimo, revisar
    no_consultada        la consulta no se completó (error, captcha, portal caído…)
    omitida              no aplica o faltan datos (tipo de documento, fecha…)
"""
from __future__ import annotations

from .fuentes import FUENTES

LIMPIO, COINCIDENCIA, HOMONIMO, NO_CONSULTADA, OMITIDA = (
    "limpio", "coincidencia", "coincidencia_nombre", "no_consultada", "omitida")

ESTADO_TEXTO = {
    LIMPIO: "Sin coincidencias",
    COINCIDENCIA: "Coincidencia",
    HOMONIMO: "Posible homónimo — revisar",
    NO_CONSULTADA: "No se pudo consultar",
    OMITIDA: "Omitida — no consultada",
}

# Nivel de riesgo de una coincidencia confirmada en cada fuente
NIVEL_COINCIDENCIA = {
    "ofac": "alto", "onu": "alto", "fsf": "alto", "europol": "alto", "interpol": "alto",
    "inhabilidades": "alto", "dian": "alto",
    "policia": "medio", "procuraduria": "medio", "contraloria": "medio", "registraduria": "medio",
    "bdme": "medio", "bm": "medio", "bid": "medio", "pep": "medio",
}


def finalizar(fuente_id: str, r) -> dict:
    """Asigna estado y estado_texto al resultado crudo de una fuente."""
    meta = FUENTES.get(fuente_id)
    nombre = meta.nombre if meta else fuente_id
    r = dict(r) if isinstance(r, dict) else {"error": "La fuente devolvió una respuesta inválida"}
    err = r.get("error")
    if "error" in r and not str(err or "").strip():
        err = "Error desconocido"
    if err:
        texto = str(err)
        if "Traceback (most recent call last)" in texto:
            texto = f"Error interno al consultar {nombre}"
        r["error"] = texto[:400]
        r["encontrados"] = 0
        r["estado"] = NO_CONSULTADA
    else:
        r.pop("error", None)
        n = r.get("encontrados") or 0
        if r.get("omitida"):
            r["estado"] = OMITIDA
        elif n > 0:
            homonimo = (meta.homonimo if meta else False) or r.get("solo_nombre")
            r["estado"] = HOMONIMO if homonimo else COINCIDENCIA
        else:
            r["estado"] = LIMPIO
    r.setdefault("registros", [])
    r["estado_texto"] = ESTADO_TEXTO[r["estado"]]
    r["fuente"] = fuente_id
    r["fuente_nombre"] = nombre
    return r


def hallazgo(r: dict) -> dict | None:
    """Hallazgo (nivel + descripción) de un resultado finalizado; None si está limpio."""
    sujeto = f" [{r['sujeto']}]" if r.get("sujeto") else ""
    nombre = r.get("fuente_nombre", r.get("fuente", ""))
    e = r.get("estado")
    if e == NO_CONSULTADA:
        return {"nivel": "no_consultada", "descripcion": f"{nombre}{sujeto}: no se pudo consultar. {r.get('error', '')}"}
    if e == OMITIDA:
        return {"nivel": "informativa", "descripcion": f"{nombre}{sujeto}: omitida — {r.get('motivo') or 'no aplica'}."}
    if e == HOMONIMO:
        return {"nivel": "informativa", "descripcion": f"{nombre}{sujeto}: {r.get('encontrados', 0)} "
                                                      f"coincidencia(s) solo por nombre (posible homónimo — verificar)."}
    if e == COINCIDENCIA:
        nivel = NIVEL_COINCIDENCIA.get(r.get("fuente", ""), "medio")
        return {"nivel": nivel, "descripcion": f"{nombre}{sujeto}: {r.get('encontrados', 0)} coincidencia(s)."}
    return None


def nivel_global(resultados: list) -> str:
    """MUY ALTO | ALTO | MEDIO | BAJO | NO CONCLUYENTE."""
    niveles = [h["nivel"] for h in (hallazgo(r) for r in resultados) if h]
    reales = [n for n in niveles if n in ("alto", "medio", "bajo")]
    if reales.count("alto") >= 2:
        return "MUY ALTO"
    for n in ("alto", "medio", "bajo"):
        if n in reales:
            return n.upper()
    if any(r.get("estado") == NO_CONSULTADA for r in resultados):
        return "NO CONCLUYENTE"
    return "BAJO"


def aviso_incompleto(resultados: list) -> str:
    """Advertencia si alguna fuente no se consultó (vacío si todo se consultó)."""
    fallidas = [r for r in resultados if r.get("estado") == NO_CONSULTADA]
    omitidas = [r for r in resultados if r.get("estado") == OMITIDA]
    if not fallidas and not omitidas:
        return ""
    partes = []
    if fallidas:
        nombres = sorted({r.get("fuente_nombre", r.get("fuente", "")) for r in fallidas})
        partes.append(f"{len(fallidas)} consulta(s) no se pudieron completar ({', '.join(nombres)})")
    if omitidas:
        nombres = sorted({r.get("fuente_nombre", r.get("fuente", "")) for r in omitidas})
        partes.append(f"{len(omitidas)} se omitieron por falta de datos o por no aplicar ({', '.join(nombres)})")
    return ("⚠️ Consulta incompleta — " + "; ".join(partes)
            + ". El resultado NO es concluyente para esas fuentes: repítelas o verifícalas manualmente.\n\n")
