"""
Resumen ejecutivo de una consulta (persona o empresa con representantes).

Sin coincidencias el resumen es determinista (no se gasta IA). Con coincidencias se
pide a la IA un análisis SARLAFT; si la IA no está disponible se devuelve el listado
de coincidencias. Nunca dice "Sin alertas" si alguna fuente no se consultó.
"""
from __future__ import annotations

import logging

from . import llm
from .resultado import COINCIDENCIA, HOMONIMO, LIMPIO, NO_CONSULTADA, aviso_incompleto

log = logging.getLogger(__name__)


def _detalle(r: dict) -> str:
    detalle = str(r.get("detalle") or "")[:200]
    if not detalle:
        regs = r.get("registros") or []
        if regs and isinstance(regs[0], dict):
            detalle = str(regs[0].get("analisis") or regs[0])[:200]
    return detalle


def _pedir_ia(prompt: str) -> str:
    if not llm.disponible():
        raise RuntimeError("OPENAI_API_KEY no configurada")
    return llm.GenerativeModel().generate_content(prompt).text


def persona(nombre: str, resultados: list) -> str:
    conf = [r for r in resultados if r["estado"] == COINCIDENCIA]
    homo = [r for r in resultados if r["estado"] == HOMONIMO]
    limpios = [r for r in resultados if r["estado"] == LIMPIO]
    fallidas = [r for r in resultados if r["estado"] == NO_CONSULTADA]
    aviso = aviso_incompleto(resultados)

    if not conf and not homo:
        if aviso:
            return aviso + f"«{nombre}» no presenta coincidencias en las {len(limpios)} fuente(s) que sí se consultaron."
        return f"✅ Sin alertas — «{nombre}» no aparece en ninguna de las {len(limpios)} fuentes consultadas."

    lineas = []
    for r in (conf + homo)[:12]:
        tipo = "coincidencia" if r["estado"] == COINCIDENCIA else "coincidencia solo por nombre (posible homónimo)"
        lineas.append(f"- {r['fuente_nombre']}: {r.get('encontrados', 0)} {tipo}. {_detalle(r)}")

    prompt = f"""Eres el motor de análisis de riesgo de cumplimiento (SARLAFT) de una empresa colombiana.
Analiza los resultados de la consulta de «{nombre}»:

{chr(10).join(lineas)}

Fuentes sin coincidencias: {len(limpios)}
Fuentes que NO se pudieron consultar: {len(fallidas)}

REGLAS: una coincidencia en listas de sanciones (OFAC, ONU, UE) o en fuentes consultadas por
documento es prioritaria. "Solo por nombre" puede ser otra persona: es informativo hasta verificarlo.
Si hay fuentes no consultadas, el resultado no es concluyente para ellas.

Entrega en español:
1. **RESUMEN EJECUTIVO** (2-3 líneas máximo)
2. **HALLAZGOS** (por fuente)
3. **NIVEL DE RIESGO**: BAJO / MEDIO / ALTO / MUY ALTO / NO CONCLUYENTE — con justificación breve
4. **RECOMENDACIÓN** para el oficial de cumplimiento (máx 2 líneas)

Sé conciso y directo."""
    try:
        return aviso + _pedir_ia(prompt)
    except Exception as e:
        log.info("Resumen sin IA (%s)", e)
        return aviso + "Coincidencias encontradas:\n" + "\n".join(lineas)


def empresa(datos_empresa: dict, empresa_resultados: list, representantes: list) -> str:
    """representantes: [{"nombre", "cedula", "cargo", "resultados": [...]}]"""
    nombre_empresa = datos_empresa.get("nombre", "N/D")
    nit = datos_empresa.get("nit") or datos_empresa.get("numero_documento") or "N/D"
    sujetos = ([{"titulo": f"Empresa {nombre_empresa} (NIT {nit})", "resultados": empresa_resultados}]
               if empresa_resultados else [])
    sujetos += [{"titulo": f"{r['nombre']} ({r['cargo']}) — doc. {r['cedula'] or 'N/D'}",
                 "resultados": r["resultados"]} for r in representantes]
    todos = [x for s in sujetos for x in s["resultados"]]
    aviso = aviso_incompleto(todos)

    lineas = [f"Empresa: {nombre_empresa} (NIT: {nit})"]
    total_conf = total_homo = 0
    for s in sujetos:
        rs = s["resultados"]
        conf = [r for r in rs if r.get("estado") == COINCIDENCIA]
        homo = [r for r in rs if r.get("estado") == HOMONIMO]
        fall = [r for r in rs if r.get("estado") == NO_CONSULTADA]
        limp = [r for r in rs if r.get("estado") == LIMPIO]
        total_conf += len(conf)
        total_homo += len(homo)
        lineas.append(f"\n{s['titulo']}")
        for a in conf:
            lineas.append(f"  ⚠ COINCIDENCIA: {a['fuente_nombre']}: {a['encontrados']}. {str(a.get('detalle') or '')[:150]}")
        for a in homo:
            lineas.append(f"  ℹ {a['fuente_nombre']}: {a['encontrados']} coincidencia(s) solo por nombre (posibles homónimos)")
        if not conf and not homo:
            lineas.append(f"  Sin coincidencias en {len(limp)} fuente(s) consultada(s)")
        if fall:
            lineas.append(f"  ⚠ {len(fall)} fuente(s) no se pudieron consultar")

    if total_conf == 0 and total_homo == 0:
        if aviso:
            return aviso + "Sin coincidencias en las fuentes que sí se consultaron.\n\n" + "\n".join(lineas)
        return (f"✅ Sin alertas — La empresa «{nombre_empresa}» y sus {len(representantes)} "
                f"representante(s) no presentan coincidencias en las fuentes consultadas.\n\n" + "\n".join(lineas))

    prompt = f"""Eres el motor de análisis de riesgo de cumplimiento (SARLAFT) de una empresa colombiana.
Analiza los resultados de la empresa «{nombre_empresa}» (NIT: {nit}) y sus representantes legales:

{chr(10).join(lineas)}

REGLAS:
- "COINCIDENCIA" en listas de sanciones (OFAC, ONU, UE) o en fuentes consultadas por documento es un hallazgo a revisar con prioridad.
- "solo por nombre (posibles homónimos)" puede ser otra persona con el mismo nombre: es informativo hasta verificarlo.
- Si hay fuentes que no se pudieron consultar, dilo: el resultado no es concluyente para ellas.

Entrega en español:
1. **RESUMEN EJECUTIVO** (2-3 líneas)
2. **COINCIDENCIAS POR SUJETO**
3. **POSIBLES HOMÓNIMOS** (informativo)
4. **NIVEL DE RIESGO**: BAJO / MEDIO / ALTO / MUY ALTO / NO CONCLUYENTE
5. **RECOMENDACIÓN** (máx 2 líneas)

Sé conciso y directo."""
    try:
        return aviso + _pedir_ia(prompt)
    except Exception as e:
        log.info("Resumen sin IA (%s)", e)
        return aviso + "\n".join(lineas)
