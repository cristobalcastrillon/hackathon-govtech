"""Aprende qué familias UNSPSC contratan en la práctica las empresas de cada CIIU.

Cruza los contratos SECOP II (`jbjy-vk9h`) firmados con empresas (NIT) en los
departamentos afectados con el CIIU de esas empresas en RUES (`c82u-588k`). El
resultado es una tabla agregada (sin NIT) que usa el macheo proveedor→proyecto.

    ~/.venvs/cumpli/bin/python scripts/aprender_afinidad_ciiu_unspsc.py              # desde 2024-01-01
    ~/.venvs/cumpli/bin/python scripts/aprender_afinidad_ciiu_unspsc.py --desde 2025-01-01

Salida: data/demo/afinidad_ciiu_unspsc.json (va a git; pesa poco).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from backend.services import proveedores_secop as ps
from backend.services.secop_procesos import DEPARTAMENTOS_SECOP, HORA_COLOMBIA


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--desde", default="2024-01-01", help="fecha mínima de firma del contrato (AAAA-MM-DD)")
    ap.add_argument("--salida", default=str(RAIZ / "data" / "demo" / "afinidad_ciiu_unspsc.json"))
    args = ap.parse_args()
    t = time.time()
    deps = list(DEPARTAMENTOS_SECOP.values())
    contratos = ps.contratos_region(args.desde, deps)
    print(f"{len(contratos)} contratos con UNSPSC ({time.time() - t:.0f} s)", flush=True)
    nits = sorted({n for n, _ in contratos})
    ciius: dict[str, list[str]] = {}
    for i in range(0, len(nits), 2000):
        filas = ps.rues_por_nits(nits[i : i + 2000])
        for nit, fs in filas.items():
            r = ps.resumen_rues(fs)
            if r and r["ciiu"]:
                ciius[nit] = r["ciiu"]
        print(
            f"  RUES {min(i + 2000, len(nits))}/{len(nits)} NIT, {len(ciius)} con CIIU ({time.time() - t:.0f} s)",
            flush=True,
        )
    datos = ps.aprender_afinidad(contratos, ciius)
    salida = {
        "simulado": False,
        "fuente": {
            "contratos": f"SECOP II Contratos Electrónicos (jbjy-vk9h) {ps.URL_CONTRATOS}",
            "rues": f"RUES (c82u-588k) {ps.URL_RUES}",
            "nombres": f"SECOP II Proveedores (qmzu-gj57) {ps.URL_PROVEEDORES}",
            "desde": args.desde,
            "departamentos": deps,
            "descargado": datetime.now(HORA_COLOMBIA).isoformat(timespec="seconds"),
            "min_empresas_por_par": ps.MIN_EMPRESAS,
        },
        **datos,
        "nombres_familias": ps.nombres_familias(),
    }
    Path(args.salida).write_text(json.dumps(salida, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    c = datos["conteo"]
    print(
        f"Listo en {time.time() - t:.0f} s: {c['contratos_con_ciiu']} de {c['contratos']} contratos con CIIU, "
        f"{c['ciiu']} CIIU, {len(salida['nombres_familias'])} nombres de familias → {args.salida}"
    )


if __name__ == "__main__":
    main()
