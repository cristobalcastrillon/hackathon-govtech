"""
OBSOLETO – este script NO descarga ninguna lista de Europol.

Lo que descargaba (URL .../fsd/fsf/public/files/csvFullSanctionsList/content?token=...)
es el EU Financial Sanctions File: la lista consolidada de sanciones financieras de la
Unión Europea, exactamente el mismo archivo que descarga descargar_fsf.py (se verificó:
"Bases Europol/Full_Sanctions_List_UE.csv" y "Bases FSF/20260202-FULL-1_0.csv" eran
idénticos byte a byte). Europol no publica una lista descargable de sancionados; su
"EU Most Wanted" (eumostwanted.eu) es un sitio web sin archivo de datos.

Para no mantener dos copias de la misma lista, este script ahora solo delega en
descargar_fsf.py (carpeta "Bases FSF") y conserva las mismas opciones:

    python descargar_europol.py --once     # = python descargar_fsf.py --once
    python descargar_europol.py            # = servicio diario de descargar_fsf.py

La carpeta "Bases Europol" ya no se actualiza.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import descargar_fsf  # noqa: E402


def descargar_europol() -> bool:
    """Compatibilidad: descarga la lista UE (FSF) en "Bases FSF"."""
    print("ℹ️  descargar_europol.py está obsoleto: la lista es la misma de FSF (sanciones UE).", flush=True)
    return descargar_fsf.descargar_fsf()


def tarea_diaria() -> bool:
    print("ℹ️  descargar_europol.py está obsoleto: se ejecuta descargar_fsf.py.", flush=True)
    return descargar_fsf.tarea_diaria()


if __name__ == "__main__":
    print("ℹ️  descargar_europol.py está obsoleto: delegando en descargar_fsf.py (lista de sanciones UE).",
          flush=True)
    descargar_fsf.main()
