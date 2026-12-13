"""Proyectos de la emergencia a partir de procesos de SECOP II: filtro y clasificación.

Funciones puras (sin red ni base de datos). Las usan el script de descarga, para decidir
qué procesos entran al archivo de proyectos, y el libro mayor, que guarda en cada evento
el resultado y la versión de las reglas con que se tomó la decisión.

- `relacion_sismo`: DIRECTA si la descripción nombra el sismo o terremoto (palabra
  completa: "sismorresistente" no cuenta); PROBABLE si habla de calamidad pública,
  urgencia manifiesta o damnificados y la entidad está en un departamento afectado.
- `es_contrato_personal`: contratos de servicios profesionales o de apoyo a la gestión
  (casi siempre personas naturales), sea cual sea el tipo de contrato que declare la
  entidad. No son proyectos y traen datos personales: se excluyen.
- `limpiar_descripcion`: espacios simples y números de 7 o más dígitos ocultos
  (matrículas inmobiliarias, cédulas, cuentas).
- `clasificar`: rubro del motor de cupos por palabras clave de la descripción, con el
  segmento UNSPSC como apoyo. Si la evidencia es débil o empata, queda sin clasificar;
  el coordinador puede reclasificar en el libro con un motivo.
"""

from __future__ import annotations

import re
import unicodedata

VERSION_REGLAS = "proyectos-2026-12-12.2"
DIRECTA = "DIRECTA"
PROBABLE = "PROBABLE"

_DIRECTA = re.compile(r"\bSISMOS?\b|\bTERREMOTOS?\b|\b(EVENTO|MOVIMIENTO|FENOMENO) SISMICO\b")
_PROBABLE = re.compile(r"\bCALAMIDAD PUBLICA\b|\bURGENCIA MANIFIESTA\b|\bDAMNIFICAD")
_PERSONAL = re.compile(r"SERVICIOS PROFESIONALES|APOYO A LA GESTION|PERSONA NATURAL")

# (patrón, peso) por rubro. Peso 3 = término propio del rubro; 2 = fuerte; 1 = indicio.
REGLAS: dict[str, list[tuple[str, int]]] = {
    "VIVIENDA_ALBERGUE": [
        (r"\bVIVIENDAS?\b", 3),
        (r"\bALBERGUES?\b", 3),
        (r"SUBSIDIOS?.{0,40}ARRIEND|\bARRIENDOS?\b", 3),
        (r"\bREUBICACION", 2),
        (r"\bCARPAS?\b|\bCOLCHONETAS?\b|\bFRAZADAS?\b|\bCOBIJAS?\b|\bHAMACAS?\b", 2),
        (r"\bHABITACIONES\b|\bCOCINAS?\b", 1),
        (r"\bDAMNIFICAD|\bFAMILIAS AFECTADAS\b", 1),
    ],
    "EDUCACION": [
        (r"\bCOLEGIOS?\b|\bESCUELAS?\b", 3),
        (r"\b(INSTITUCION|INSTITUCIONES|SEDE|SEDES|CENTRO|CENTROS) EDUCATIV", 3),
        (r"\bAULAS?\b", 3),
        (r"\bEDUCATIV|\bESCOLAR(ES)?\b|\bESTUDIANTES\b", 2),
        (r"\bUNIVERSIDAD|\bUNIVERSITARI", 2),
    ],
    "SALUD": [
        (r"\bHOSPITAL|\b(PUESTO|PUESTOS|CENTRO|CENTROS) DE SALUD\b", 3),
        (r"\bMEDICAMENTOS?\b|\bINSUMOS MEDIC|\bDISPOSITIVOS MEDIC", 3),
        (r"\bAMBULANCIAS?\b|\bPSICOSOCIAL", 3),
        (r"\bSALUD\b", 2),
        (r"\b(AYUDA|AYUDAS|ASISTENCIA) HUMANITARIA|\bKITS? (DE )?(ASEO|ALIMENT|HUMANITARI|MERCADO)", 2),
        (r"\bMERCADOS\b|\bALIMENTOS\b|\bALIMENTARI", 2),
    ],
    "AGUA_SANEAMIENTO": [
        (r"\bACUEDUCTOS?\b|\bALCANTARILLADOS?\b|\bBOCATOMAS?\b", 3),
        (r"\bAGUA POTABLE\b|\bCARROTANQUES?\b|\bPOTABILIZ", 3),
        (r"\bPLANTAS? DE TRATAMIENTO\b|\bPTAP\b|\bPTAR\b|\bSANEAMIENTO\b", 3),
        (r"\b(BATERIAS|UNIDADES) SANITARIAS\b|\bTANQUES? DE ALMACENAMIENTO\b", 2),
        (r"\bAGUA\b|\bTANQUES?\b", 1),
    ],
    "VIAS_INFRAESTRUCTURA": [
        (r"\bVIAS?\b|\bVIAL(ES)?\b|\bCARRETERAS?\b|\bPUENTES?\b", 3),
        (r"\bPAVIMENT|\bPLACA HUELLA\b", 3),
        (r"\bDEMOLICION|\bESCOMBROS?\b|\bREMOCION DE (MASA|MATERIAL|ESCOMBRO)", 3),
        (r"\bMAQUINARIA (AMARILLA|PESADA)\b|\bRETROEXCAVADORA|\bVOLQUETA", 2),
        (r"\bREDES? ELECTRICAS?\b|\bENERGIA ELECTRICA\b|\bALUMBRADO\b|\bCONECTIVIDAD\b", 2),
        (r"\bMUROS? DE CONTENCION\b|\bTALUD(ES)?\b|\bDESLIZAMIENTO", 2),
        (r"\bMITIGACION (DEL |DE )?RIESGO", 1),
    ],
    "REACTIVACION_PRODUCTIVA": [
        (r"\bPRODUCTIV|\bEMPRENDIMIENTO|\bEMPRENDEDOR", 3),
        (r"\bM?I?PYMES?\b|\bCOMERCIANTES\b|\bCAPITAL SEMILLA\b|\bREACTIVACION ECONOMICA\b", 3),
        (r"\bAGROPECUARI|\bAGRICOLA|\bAGRICULTOR|\bPECUARI|\bGANADER", 3),
        (r"\bSEMILLAS?\b|\bEMPLEO\b", 2),
    ],
}
_REGLAS_COMPILADAS = {r: [(re.compile(p), w, p) for p, w in reglas] for r, reglas in REGLAS.items()}

# Segmento UNSPSC (2 primeros dígitos) -> rubro. Solo es un indicio (peso 1).
SEGMENTO_UNSPSC = {
    "42": "SALUD",  # equipo médico
    "51": "SALUD",  # medicamentos
    "85": "SALUD",  # servicios de salud
    "50": "SALUD",  # alimentos (asistencia humanitaria)
    "60": "EDUCACION",  # materiales educativos
    "86": "EDUCACION",  # servicios educativos
    "83": "AGUA_SANEAMIENTO",  # servicios públicos
    "22": "VIAS_INFRAESTRUCTURA",  # maquinaria de construcción
    "26": "VIAS_INFRAESTRUCTURA",  # generación y distribución de energía
    "39": "VIAS_INFRAESTRUCTURA",  # sistemas eléctricos e iluminación
    "10": "REACTIVACION_PRODUCTIVA",  # material vegetal y animal
    "21": "REACTIVACION_PRODUCTIVA",  # maquinaria agrícola
    "70": "REACTIVACION_PRODUCTIVA",  # servicios agropecuarios
}


def normalizar(texto: str | None) -> str:
    """Mayúsculas, sin tildes ni signos, espacios simples."""
    plano = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9]+", " ", plano.upper())).strip()


def relacion_sismo(descripcion: str, departamento: str | None, departamentos_afectados: set[str]) -> str | None:
    texto = normalizar(descripcion)
    if _DIRECTA.search(texto):
        return DIRECTA
    if normalizar(departamento) in {normalizar(d) for d in departamentos_afectados} and _PROBABLE.search(texto):
        return PROBABLE
    return None


def es_contrato_personal(descripcion: str, tipo_contrato: str | None = None) -> bool:
    """El tipo de contrato no basta: muchas entidades registran estos contratos como 'Otro'."""
    return bool(_PERSONAL.search(normalizar(descripcion)))


_NUMERO_LARGO = re.compile(r"\d[\d.\-\s]{5,}\d")


def limpiar_descripcion(texto: str | None, maximo: int = 500) -> str:
    plano = re.sub(r"\s+", " ", str(texto or "")).strip()
    plano = _NUMERO_LARGO.sub(
        lambda m: m.group(0) if len(re.sub(r"\D", "", m.group(0))) < 7 else "[número omitido]", plano
    )
    return plano[:maximo]


_MUNICIPIO_EN_TEXTO = re.compile(r"\bMUNICIPIOS? DE ([A-Z ]{3,40})")


def municipios_mencionados(descripcion: str) -> list[str]:
    """Candidatos a nombre de municipio tras 'municipio de', del más largo al más corto."""
    candidatos = []
    for m in _MUNICIPIO_EN_TEXTO.finditer(normalizar(descripcion)):
        palabras = m.group(1).split()[:4]
        candidatos += [" ".join(palabras[:n]) for n in range(len(palabras), 0, -1)]
    return candidatos


def segmento_unspsc(codigo: str | None) -> str | None:
    digitos = re.sub(r"\D", "", str(codigo or "").replace("V1.", ""))
    return digitos[:2] if len(digitos) >= 2 else None


def clasificar(descripcion: str, unspsc: str | None = None) -> dict:
    """Rubro sugerido con su evidencia. Determinista: mismo texto, mismo resultado."""
    texto = normalizar(descripcion)
    puntajes: dict[str, int] = {}
    evidencia: dict[str, list[str]] = {}
    for rubro, reglas in _REGLAS_COMPILADAS.items():
        for patron, peso, fuente in reglas:
            m = patron.search(texto)
            if m:
                puntajes[rubro] = puntajes.get(rubro, 0) + peso
                evidencia.setdefault(rubro, []).append(m.group(0).strip())
    seg = segmento_unspsc(unspsc)
    if seg in SEGMENTO_UNSPSC:
        rubro = SEGMENTO_UNSPSC[seg]
        puntajes[rubro] = puntajes.get(rubro, 0) + 1
        evidencia.setdefault(rubro, []).append(f"UNSPSC {seg}")

    orden = sorted(puntajes.items(), key=lambda kv: (-kv[1], kv[0]))
    mejor, puntaje = orden[0] if orden else (None, 0)
    segundo = orden[1][1] if len(orden) > 1 else 0
    margen = puntaje - segundo
    if puntaje >= 4 and margen >= 2:
        confianza = "ALTA"
    elif puntaje >= 2 and margen >= 1:
        confianza = "MEDIA"
    else:
        confianza, mejor = None, None
    return {
        "rubro_id": mejor,
        "confianza": confianza,
        "puntajes": dict(orden),
        "evidencia": evidencia,
        "version_reglas": VERSION_REGLAS,
    }
