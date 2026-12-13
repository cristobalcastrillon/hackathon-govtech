"""Descarga los procesos de SECOP II relacionados con el sismo y arma el archivo de proyectos.

La lógica está en `backend/services/secop_procesos.py` (la usa también el botón
«Actualizar desde SECOP II» de `/libro`). Este script deja el archivo de la demo, que va
a git y permite correr la app sin internet.

    ~/.venvs/cumpli/bin/python scripts/descargar_procesos_secop.py            # desde 2026-08-10
    ~/.venvs/cumpli/bin/python scripts/descargar_procesos_secop.py --desde 2026-11-01

Salidas:
    data/raw/secop_procesos_sismo_crudo.json   respuesta tal cual (no va a git)
    data/raw/divipola_municipios.json          DIVIPOLA completo (no va a git)
    data/demo/secop_procesos_sismo.json        proyectos filtrados (sí va a git)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from backend.services import secop_procesos as sp


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--desde", default="2026-08-10", help="fecha mínima de publicación (AAAA-MM-DD)")
    ap.add_argument("--salida", default=str(RAIZ / "data" / "demo" / "secop_procesos_sismo.json"))
    args = ap.parse_args()
    try:
        datos = sp.descargar(
            RAIZ / "data" / "diagnostico_actual_sismo_2026.json", args.desde, carpeta_crudos=RAIZ / "data" / "raw"
        )
    except sp.ErrorDescarga as e:
        raise SystemExit(str(e)) from e
    sp.escribir(datos, args.salida)
    print(json.dumps(datos["conteo"], ensure_ascii=False), file=sys.stderr)


if __name__ == "__main__":
    main()
