"""Datos abiertos del proveedor y de lo que contratan las empresas según su actividad.

Fuentes (datos.gov.co, sin token):
- RUES `c82u-588k`: CIIU principal, secundario y otros dos; estado y renovación de la
  matrícula; inscripción como proponente.
- SECOP II Contratos `jbjy-vk9h`: los contratos de un NIT (UNSPSC, valor, lugar).
- SECOP II Proveedores `qmzu-gj57`: categoría UNSPSC principal del proveedor y los nombres
  de las familias UNSPSC.
- SECOP II Multas y sanciones `it5q-hg94`: multas o cláusulas penales del documento.

Datos personales: a RUES y a SECOP solo se les piden columnas de la empresa; nunca el
representante legal, teléfonos ni correos. Las filas de RUES de personas naturales se
descartan. La afinidad CIIU→UNSPSC solo guarda conteos agregados (sin NIT) y solo pares
vistos en al menos `MIN_EMPRESAS` empresas.
"""

from __future__ import annotations

import logging
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from backend.services.secop_procesos import HORA_COLOMBIA, ErrorDescarga, _get

log = logging.getLogger(__name__)

_CROMA_UNSET = object()
croma_client = _CROMA_UNSET

URL_RUES = "https://www.datos.gov.co/resource/c82u-588k.json"
URL_CONTRATOS = "https://www.datos.gov.co/resource/jbjy-vk9h.json"
URL_PROVEEDORES = "https://www.datos.gov.co/resource/qmzu-gj57.json"
URL_SANCIONES = "https://www.datos.gov.co/resource/it5q-hg94.json"

COLUMNAS_RUES = [
    "numero_identificacion",
    "categoria_matricula",
    "organizacion_juridica",
    "estado_matricula",
    "fecha_matricula",
    "ultimo_ano_renovado",
    "fecha_renovacion",
    "inscripcion_proponente",
    "camara_comercio",
    "cod_ciiu_act_econ_pri",
    "cod_ciiu_act_econ_sec",
    "ciiu3",
    "ciiu4",
]
CAMPOS_CIIU = ("cod_ciiu_act_econ_pri", "cod_ciiu_act_econ_sec", "ciiu3", "ciiu4")
MIN_EMPRESAS = 2
LOTE_RUES = 100
__all__ = ["ErrorDescarga", "rues_por_nit", "datos_proveedor", "perfil_proveedor"]


def _cargar_croma():
    """Importa cumplimientopro/src/croma_client.py de forma perezosa si está disponible."""
    global croma_client
    if croma_client is _CROMA_UNSET:
        src_dir = str(Path(__file__).resolve().parents[2] / "cumplimientopro" / "src")
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        try:
            import croma_client as _cc

            croma_client = _cc
        except ImportError:
            croma_client = None
    return croma_client


def _limpiar_nit(nit: str) -> str:
    """Devuelve solo los dígitos del NIT sin dígito de verificación si viene con guion."""
    raw = str(nit or "").strip()
    if "-" in raw:
        raw = raw.split("-", 1)[0]
    return solo_digitos(raw)


def _extraer_ciius_croma(norm: dict) -> list[str]:
    candidatos = list(norm.get("ciius") or [])
    for k in ("ciiu_principal", "ciiu_secundario"):
        if norm.get(k):
            candidatos.append(norm[k])
    out: list[str] = []
    for item in candidatos:
        m = re.search(r"\d{4}", str(item or ""))
        if m:
            cod = m.group(0)
            if cod != "0000" and cod not in out:
                out.append(cod)
    return out


def _normalizar_fecha_iso(v) -> str | None:
    s = str(v or "").strip()
    if not s:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return _fecha_rues(s)


def _entero_opcional(v) -> int | None:
    if v in (None, "") or isinstance(v, bool):
        return None
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return None


def _resumen_rues_desde_croma(norm: dict, nit: str) -> dict:
    ciius = _extraer_ciius_croma(norm)
    estado = str(norm.get("estado_matricula") or "").strip().upper() or None
    camara = norm.get("camara_comercio") or None
    fin_raw = norm.get("financieros")
    financieros = None
    if isinstance(fin_raw, dict):
        financieros = {
            "ano": _entero_opcional(fin_raw.get("ano")),
            "activos": fin_raw.get("activos"),
            "pasivos": fin_raw.get("pasivos"),
            "patrimonio": fin_raw.get("patrimonio"),
            "ingresos": fin_raw.get("ingresos"),
            "utilidad": fin_raw.get("utilidad"),
        }
    avisos_rup = list(norm.get("avisos_rup") or [])
    reps = list(norm.get("representantes_legales") or [])
    return {
        "fuente": "croma_rues",
        "nit": _limpiar_nit(norm.get("nit") or nit),
        "dv": str(norm.get("dv") or ""),
        "razon_social": str(norm.get("razon_social") or "").strip() or None,
        "sigla": str(norm.get("sigla") or "").strip() or None,
        "estado_matricula": estado,
        "organizacion_juridica": norm.get("organizacion_juridica") or None,
        "fecha_matricula": _normalizar_fecha_iso(norm.get("fecha_matricula")),
        "ultimo_ano_renovado": _entero_opcional(norm.get("ultimo_ano_renovado")),
        "inscrito_proponente": bool(avisos_rup),
        "camara_comercio": camara,
        "camara": camara,
        "matricula": norm.get("matricula") or None,
        "ciiu": ciius,
        "ciius": list(ciius),
        "ciiu_principal": ciius[0] if ciius else None,
        "extincion_dominio": norm.get("extincion_dominio"),
        "financieros": financieros,
        "avisos_rup": avisos_rup,
        "representantes_legales": reps,
        "matriculas": 1,
    }


def solo_digitos(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


def familia(codigo) -> str | None:
    """'V1.72141100' → '7214' (familia UNSPSC)."""
    d = solo_digitos(str(codigo or "").replace("V1.", ""))
    return d[:4] if len(d) >= 4 and d[:4] != "0000" else None


def ciius_de(fila: dict) -> list[str]:
    """CIIU de 4 dígitos de una fila de RUES, el principal primero y sin repetir."""
    out = []
    for campo in CAMPOS_CIIU:
        c = solo_digitos(fila.get(campo))
        if len(c) == 4 and c != "0000" and c not in out:
            out.append(c)
    return out


def _es_persona_natural(fila: dict) -> bool:
    return "NATURAL" in str(fila.get("categoria_matricula") or "").upper()


# ── Consultas por NIT ─────────────────────────────────────────────────


def rues_por_nits(nits: list[str]) -> dict[str, list[dict]]:
    """Filas de RUES de cada NIT (puede haber varias matrículas). Sin personas naturales."""
    out: dict[str, list[dict]] = defaultdict(list)
    nits = sorted({solo_digitos(n) for n in nits if solo_digitos(n)})
    for i in range(0, len(nits), LOTE_RUES):
        lote = nits[i : i + LOTE_RUES]
        filas = _get(
            URL_RUES,
            {
                "$select": ",".join(COLUMNAS_RUES),
                "$where": "numero_identificacion in(" + ",".join(f"'{n}'" for n in lote) + ")",
                "$limit": 5000,
            },
        )
        for f in filas:
            if not _es_persona_natural(f):
                out[f["numero_identificacion"]].append(f)
    return dict(out)


def resumen_rues(filas: list[dict]) -> dict | None:
    """Una sola vista de la empresa en RUES: la matrícula activa más reciente manda."""
    if not filas:
        return None

    def clave(f):
        return (
            f.get("estado_matricula") == "ACTIVA",
            str(f.get("ultimo_ano_renovado") or ""),
            str(f.get("fecha_matricula") or ""),
        )

    principal = max(filas, key=clave)
    ciius: list[str] = []
    for f in sorted(filas, key=clave, reverse=True):
        ciius += [c for c in ciius_de(f) if c not in ciius]
    proponente = solo_digitos(principal.get("inscripcion_proponente"))
    camara = principal.get("camara_comercio")
    return {
        "fuente": "datos_gov",
        "estado_matricula": principal.get("estado_matricula"),
        "organizacion_juridica": principal.get("organizacion_juridica"),
        "fecha_matricula": _fecha_rues(principal.get("fecha_matricula")),
        "ultimo_ano_renovado": _entero(principal.get("ultimo_ano_renovado")),
        "inscrito_proponente": bool(proponente.strip("0")),
        "camara_comercio": camara,
        "camara": camara,
        "ciiu": ciius,
        "ciius": list(ciius),
        "matriculas": len(filas),
    }


def rues_por_nit(nit: str) -> dict | None:
    """Consulta RUES para un NIT usando Croma API cuando está disponible, con fallback a datos.gov.co."""
    nit_limpio = _limpiar_nit(nit)
    if not nit_limpio:
        return None

    cc = _cargar_croma()
    if cc is not None:
        try:
            if cc.croma_disponible():
                raw = cc.consultar_rues_por_nit(nit_limpio)
                norm = cc.normalizar_rues_empresa(raw)
                if isinstance(norm, dict) and norm.get("encontrado"):
                    return _resumen_rues_desde_croma(norm, nit_limpio)
        except Exception as exc:
            log.warning("Croma RUES falló para NIT %s; usando fallback datos.gov.co (%s)", nit_limpio, type(exc).__name__)

    return resumen_rues(rues_por_nits([nit_limpio]).get(nit_limpio, []))


def contratos_de(nit: str, limite: int = 500) -> list[dict]:
    """Contratos SECOP II firmados por el NIT, del más reciente al más antiguo."""
    filas = _get(
        URL_CONTRATOS,
        {
            "$select": "id_contrato,codigo_de_categoria_principal,valor_del_contrato,departamento,ciudad,"
            "estado_contrato,fecha_de_firma,objeto_del_contrato,tipo_de_contrato",
            "$where": f"documento_proveedor='{solo_digitos(nit)}' AND tipodocproveedor='NIT'",
            "$order": "fecha_de_firma DESC",
            "$limit": limite,
        },
    )
    return [
        {
            "familia": familia(f.get("codigo_de_categoria_principal")),
            "unspsc": solo_digitos(str(f.get("codigo_de_categoria_principal") or "").replace("V1.", "")) or None,
            "valor": _entero(f.get("valor_del_contrato")),
            "departamento": f.get("departamento"),
            "ciudad": f.get("ciudad"),
            "estado": f.get("estado_contrato"),
            "fecha": (f.get("fecha_de_firma") or "")[:10] or None,
            "objeto": re.sub(r"\d{7,}", "[número omitido]", str(f.get("objeto_del_contrato") or ""))[:300],
            "tipo": f.get("tipo_de_contrato"),
        }
        for f in filas
    ]


def registro_secop(nit: str) -> dict | None:
    """Registro del proveedor en SECOP II (sin datos de contacto ni representante)."""
    filas = _get(
        URL_PROVEEDORES,
        {
            "$select": "codigo_categoria_principal,descripcion_categoria_principal,departamento,municipio,"
            "esta_activa,espyme,tama_o_entidad,fecha_creacion,tipo_empresa",
            "$where": f"nit='{solo_digitos(nit)}' AND es_entidad='No'",
            "$limit": 5,
        },
    )
    if not filas:
        return None
    f = filas[0]
    return {
        "familia": familia(f.get("codigo_categoria_principal")),
        "categoria": f.get("descripcion_categoria_principal") if familia(f.get("codigo_categoria_principal")) else None,
        "departamento": f.get("departamento"),
        "municipio": f.get("municipio"),
        "activa": str(f.get("esta_activa") or "").upper().startswith("S"),
        "pyme": str(f.get("espyme") or "").upper().startswith("S"),
        "tamano": f.get("tama_o_entidad"),
    }


def sanciones_de(nit: str) -> list[dict]:
    """Multas, cláusulas penales y comentarios negativos registrados en SECOP II."""
    filas = _get(
        URL_SANCIONES,
        {
            "$select": "tipo,tipo_de_sancion,estado,fecha_evento,valor",
            "$where": f"as_codigo_proveedor_objeto='{solo_digitos(nit)}'",
            "$limit": 100,
        },
    )
    return [
        {
            "tipo": f.get("tipo"),
            "sancion": f.get("tipo_de_sancion"),
            "estado": f.get("estado"),
            "fecha": (f.get("fecha_evento") or "")[:10] or None,
            "valor": _entero(f.get("valor")),
        }
        for f in filas
        if "positiv" not in str(f.get("tipo") or "").lower()
    ]


def datos_proveedor(nit: str) -> dict:
    """Todo lo que los datos abiertos (y Croma RUES si está activo) dicen de un NIT. Cada fuente que falle queda anotada."""
    nit = _limpiar_nit(nit)
    out: dict = {"nit": nit, "consultado": datetime.now(HORA_COLOMBIA).isoformat(timespec="seconds"), "errores": {}}
    for clave, fn in (
        ("rues", lambda: rues_por_nit(nit)),
        ("contratos", lambda: contratos_de(nit)),
        ("registro_secop", lambda: registro_secop(nit)),
        ("sanciones", lambda: sanciones_de(nit)),
    ):
        try:
            out[clave] = fn()
        except ErrorDescarga as e:
            out[clave] = None
            out["errores"][clave] = str(e)[:200]
    return out


perfil_proveedor = datos_proveedor


# ── Afinidad CIIU → familia UNSPSC, aprendida de contratos reales ─────


def contratos_region(desde: str, departamentos: list[str]) -> list[dict]:
    """(NIT, familia UNSPSC) de los contratos firmados con empresas en esos departamentos."""
    deps = ",".join("'" + d.replace("'", "''") + "'" for d in departamentos)
    out, pagina, offset = [], 50000, 0
    while True:
        filas = _get(
            URL_CONTRATOS,
            {
                "$select": "documento_proveedor,codigo_de_categoria_principal",
                "$where": f"tipodocproveedor='NIT' AND fecha_de_firma >= '{desde}' AND departamento in ({deps})",
                "$order": "id_contrato",
                "$limit": pagina,
                "$offset": offset,
            },
        )
        out += [
            (solo_digitos(f.get("documento_proveedor")), familia(f.get("codigo_de_categoria_principal"))) for f in filas
        ]
        if len(filas) < pagina:
            return [(n, fam) for n, fam in out if n and fam]
        offset += pagina


def nombres_familias() -> dict[str, str]:
    """Nombre en español de cada familia UNSPSC, tomado del registro de proveedores."""
    filas = _get(
        URL_PROVEEDORES,
        {
            "$select": "codigo_categoria_principal,descripcion_categoria_principal",
            "$group": "codigo_categoria_principal,descripcion_categoria_principal",
            "$limit": 5000,
        },
    )
    out = {}
    for f in filas:
        fam = familia(f.get("codigo_categoria_principal"))
        if fam and f.get("descripcion_categoria_principal") and fam not in out:
            out[fam] = f["descripcion_categoria_principal"].strip()
    return dict(sorted(out.items()))


def aprender_afinidad(contratos: list[tuple[str, str]], ciius_por_nit: dict[str, list[str]]) -> dict:
    """Cuenta, para cada CIIU, en qué familias UNSPSC contratan sus empresas.

    El CIIU principal pesa 1 y los demás 0,5. Se guardan solo conteos: contratos
    (ponderados) y empresas distintas, y solo pares con al menos MIN_EMPRESAS empresas.
    """
    contratos_cf: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    empresas_cf: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    total_f: dict[str, float] = defaultdict(float)
    con_ciiu = 0
    for nit, fam in contratos:
        ciius = ciius_por_nit.get(nit)
        if not ciius:
            continue
        con_ciiu += 1
        total_f[fam] += 1
        for i, c in enumerate(ciius):
            contratos_cf[c][fam] += 1.0 if i == 0 else 0.5
            empresas_cf[c][fam].add(nit)
    ciiu = {}
    for c in sorted(contratos_cf):
        fams = {
            f: [round(contratos_cf[c][f], 1), len(empresas_cf[c][f])]
            for f in sorted(contratos_cf[c])
            if len(empresas_cf[c][f]) >= MIN_EMPRESAS
        }
        empresas = len(set().union(*empresas_cf[c].values()))
        if fams and empresas >= MIN_EMPRESAS:
            ciiu[c] = {"empresas": empresas, "contratos": round(sum(contratos_cf[c].values()), 1), "familias": fams}
    return {
        "conteo": {
            "contratos": len(contratos),
            "contratos_con_ciiu": con_ciiu,
            "nits": len({n for n, _ in contratos}),
            "nits_con_ciiu": len(ciius_por_nit),
            "ciiu": len(ciiu),
        },
        "familias_total": {f: total_f[f] for f in sorted(total_f)},
        "ciiu": ciiu,
    }


def _entero(v) -> int:
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return 0


def _fecha_rues(v) -> str | None:
    d = solo_digitos(v)
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else None
