"""Genera la base de precios de referencia para la alerta de sobrecosto (bloque B4).

Descarga de datos.gov.co las órdenes de compra de la Tienda Virtual del Estado (rgxm-mmea) que
mencionan bienes de emergencia y el IPC anual de Colombia del Banco Mundial, y escribe
data/demo/precios_referencia_tvec.json (sin nombres de personas: no se pide el solicitante y
de cada ítem se guarda la descripción, la unidad, la cantidad, el precio unitario, la fecha,
el departamento y el número de orden).

Uso:
    python -m scripts.precios_referencia [--desde 2021] [--salida ruta.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.services import price_benchmark as pb  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--desde", type=int, default=2021, help="primer año de órdenes (por defecto 2021)")
    ap.add_argument("--salida", default=str(pb.RUTA_REFERENCIA))
    args = ap.parse_args()

    ipc = pb.descargar_ipc()
    print(f"IPC: {min(ipc)}–{max(ipc)}", flush=True)
    filas = pb.descargar_tvec(args.desde)
    print(f"Órdenes TVEC descargadas: {len(filas)}", flush=True)
    ref = pb.construir_referencia(filas, ipc)
    salida = Path(args.salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(json.dumps(ref, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Ítems de referencia: {len(ref['items'])} → {salida} ({salida.stat().st_size // 1024} KB)")
    print(f"sha256 de los ítems: {ref['sha256']}")


if __name__ == "__main__":
    main()
