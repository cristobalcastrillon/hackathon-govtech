"""
Descarga la Lista Consolidada del Consejo de Seguridad de la ONU en "Bases ONU/".

Deja DOS archivos (ambos con escritura atómica .tmp + os.replace):
    consolidated_onu.xml        XML oficial completo (alias, FOURTH_NAME, documentos…)
    Lista_Restringida_ONU.xlsx  resumen tabular: TIPO, DATAID, FIRST_NAME, SECOND_NAME,
                                THIRD_NAME, FOURTH_NAME, NOMBRE_COMPLETO, ALIAS (separados
                                por " | "), NOMBRE_ORIGINAL, UN_LIST_TYPE, REFERENCE_NUMBER,
                                LISTED_ON, NACIONALIDAD, FECHA_NACIMIENTO, DOCUMENTOS, COMMENTS1

Validación antes de reemplazar: XML bien formado con raíz CONSOLIDATED_LIST, al menos
500 individuos y 100 entidades, y no más de 20 % menos registros que el XML actual.
Si no valida, NO se toca ningún archivo y el proceso sale con código ≠ 0.

Uso:
    python descargar_onu.py --once     # una descarga y sale (0 = OK, 1 = falló)
    python descargar_onu.py            # servicio: ahora y luego a diario 07:00
"""
import argparse
import io
import os
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime

import requests

# Versión en español (mismos campos de nombre que /en/). Sin parámetros de Google Analytics.
URL_ONU = "https://scsanctions.un.org/resources/xml/sp/consolidated.xml"
URL_ONU_RESPALDO = "https://scsanctions.un.org/resources/xml/en/consolidated.xml"

MIN_INDIVIDUOS = 500
MIN_ENTIDADES = 100
MAX_CAIDA = 0.20

# Directorio raíz del proyecto
SRC_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SRC_DIR) if os.path.basename(SRC_DIR) == 'src' else SRC_DIR
ONU_DIR = os.path.join(BASE_DIR, "Bases ONU")
RUTA_XML = os.path.join(ONU_DIR, "consolidated_onu.xml")
RUTA_XLSX = os.path.join(ONU_DIR, "Lista_Restringida_ONU.xlsx")


def _log(msg: str):
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def _escribir_atomico(ruta: str, datos: bytes):
    tmp = ruta + ".tmp"
    with open(tmp, "wb") as f:
        f.write(datos)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


def _txt(el, tag) -> str:
    x = el.find(tag)
    return x.text.strip() if x is not None and x.text else ""


def _contar(raiz) -> tuple:
    return len(raiz.findall(".//INDIVIDUAL")), len(raiz.findall(".//ENTITY"))


def validar_xml(datos: bytes):
    """Devuelve la raíz si el XML es válido; lanza ValueError si no."""
    try:
        raiz = ET.fromstring(datos)
    except ET.ParseError as e:
        raise ValueError(f"XML mal formado: {e}")
    if raiz.tag != "CONSOLIDATED_LIST":
        raise ValueError(f"raíz inesperada <{raiz.tag}>")
    ind, ent = _contar(raiz)
    if ind < MIN_INDIVIDUOS or ent < MIN_ENTIDADES:
        raise ValueError(f"solo {ind} individuos y {ent} entidades (mínimo {MIN_INDIVIDUOS}/{MIN_ENTIDADES})")
    if os.path.exists(RUTA_XML):
        try:
            pi, pe = _contar(ET.parse(RUTA_XML).getroot())
            if ind + ent < (1 - MAX_CAIDA) * (pi + pe):
                raise ValueError(f"{ind + ent} registros frente a {pi + pe} del archivo actual (caída > {MAX_CAIDA:.0%})")
        except ET.ParseError:
            pass  # el actual está dañado: se reemplaza
    return raiz


def xml_a_dataframe(raiz):
    import pandas as pd
    registros = []
    for tipo, tag, tag_alias in (("INDIVIDUO", "INDIVIDUAL", "INDIVIDUAL_ALIAS"),
                                 ("ENTIDAD", "ENTITY", "ENTITY_ALIAS")):
        for el in raiz.iter(tag):
            nombres = [_txt(el, t) for t in ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME")]
            alias = [_txt(a, "ALIAS_NAME") for a in el.findall(tag_alias)]
            nac = [v.text.strip() for v in el.findall("NATIONALITY/VALUE") if v.text]
            fnac = []
            for d in el.findall("INDIVIDUAL_DATE_OF_BIRTH"):
                fnac.append(_txt(d, "DATE") or _txt(d, "YEAR") or
                            "-".join(x for x in (_txt(d, "FROM_YEAR"), _txt(d, "TO_YEAR")) if x))
            docs = []
            for d in el.findall("INDIVIDUAL_DOCUMENT"):
                docs.append(" ".join(x for x in (_txt(d, "TYPE_OF_DOCUMENT"), _txt(d, "NUMBER"),
                                                 _txt(d, "ISSUING_COUNTRY")) if x))
            registros.append({
                "TIPO": tipo,
                "DATAID": _txt(el, "DATAID"),
                "FIRST_NAME": nombres[0],
                "SECOND_NAME": nombres[1],
                "THIRD_NAME": nombres[2],
                "FOURTH_NAME": nombres[3],
                "NOMBRE_COMPLETO": " ".join(n for n in nombres if n),
                "ALIAS": " | ".join(a for a in alias if a),
                "NOMBRE_ORIGINAL": _txt(el, "NAME_ORIGINAL_SCRIPT"),
                "UN_LIST_TYPE": _txt(el, "UN_LIST_TYPE"),
                "REFERENCE_NUMBER": _txt(el, "REFERENCE_NUMBER"),
                "LISTED_ON": _txt(el, "LISTED_ON"),
                "NACIONALIDAD": " | ".join(nac),
                "FECHA_NACIMIENTO": " | ".join(f for f in fnac if f),
                "DOCUMENTOS": " | ".join(d for d in docs if d),
                "COMMENTS1": _txt(el, "COMMENTS1"),
            })
    return pd.DataFrame(registros)


def decodificar_xml_a_excel(ruta_xml, ruta_excel):
    """Compatibilidad: convierte un XML ya guardado a Excel (escritura atómica)."""
    with open(ruta_xml, "rb") as f:
        raiz = validar_xml(f.read())
    _guardar_excel(raiz, ruta_excel)


def _guardar_excel(raiz, ruta_excel) -> int:
    df = xml_a_dataframe(raiz)
    buf = io.BytesIO()
    df.to_excel(buf, index=False, engine="openpyxl")
    _escribir_atomico(ruta_excel, buf.getvalue())
    return len(df)


def descargar_y_procesar() -> bool:
    os.makedirs(ONU_DIR, exist_ok=True)
    datos, raiz, errores = None, None, []
    for url in (URL_ONU, URL_ONU_RESPALDO):
        _log(f"Descargando lista ONU: {url}")
        try:
            resp = requests.get(url, timeout=(30, 180))
            if resp.status_code != 200:
                raise ValueError(f"HTTP {resp.status_code}")
            raiz = validar_xml(resp.content)
            datos = resp.content
            break
        except Exception as e:
            errores.append(f"{url}: {e}")
            _log(f"⚠️  {e}")
    if raiz is None:
        _log("❌ Lista ONU NO actualizada (se conservan los archivos anteriores): " + "; ".join(errores))
        return False
    try:
        ind, ent = _contar(raiz)
        _escribir_atomico(RUTA_XML, datos)
        n = _guardar_excel(raiz, RUTA_XLSX)
        _log(f"✅ ONU: {ind} individuos + {ent} entidades (generado {raiz.get('dateGenerated', '?')}); "
             f"XML {len(datos)/1024:,.0f} KB y Excel con {n} filas en {ONU_DIR}")
        return True
    except Exception as e:
        _log(f"❌ Error guardando la lista ONU: {e}")
        return False


def tarea_diaria() -> bool:
    print("\n" + "=" * 60)
    _log("INICIANDO ACTUALIZACIÓN LISTA ONU")
    print("=" * 60)
    ok = descargar_y_procesar()
    print("=" * 60)
    return ok


def main():
    ap = argparse.ArgumentParser(description="Descarga la Lista Consolidada ONU")
    ap.add_argument("--once", action="store_true", help="descargar una vez y salir (código 0/1)")
    args = ap.parse_args()

    if args.once:
        sys.exit(0 if tarea_diaria() else 1)

    import schedule  # solo en modo servicio
    print("==================================================")
    print(" Servicio Programado de Actualización Listas ONU ")
    print("==================================================")
    print(f"La base se descargará en:\n{ONU_DIR}\n")
    schedule.every().day.at("07:00").do(tarea_diaria)
    tarea_diaria()
    print("Siguiente descarga programada todos los días a las 07:00 AM (Ctrl+C para detener).")
    while True:
        schedule.run_pending()
        time.sleep(60)


if __name__ == "__main__":
    main()
