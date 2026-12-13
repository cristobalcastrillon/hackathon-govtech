"""Mapa plano de Colombia por departamentos para la página de inicio (/).

Lee los límites departamentales de geoBoundaries (gbOpen COL ADM1, fuente IGAC 2024, CC BY 4.0;
ver data/SOURCES.md), los proyecta en plano (equirectangular con la escala de la latitud media),
los simplifica (Douglas-Peucker) y escribe un JSON chico que el navegador dibuja en SVG:

    {"viewBox": "...", "proyeccion": {...}, "departamentos": [{"nombre", "iso", "d"}], "fuente": {...}}

San Andrés, Providencia y Santa Catalina va aparte en un recuadro (queda lejos del continente).

Uso:
    python scripts/mapa_colombia.py <geoBoundaries-COL-ADM1_simplified.geojson> \
        cumplimientopro/web/static/mapa/colombia-departamentos.json
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

ANCHO = 1000  # unidades del viewBox
TOLERANCIA = 0.012  # grados: ~1,3 km, suficiente para el tamaño en pantalla
ISLAS = "San Andrés, Providencia y Santa Catalina"
# Recorte del continente (lon/lat) y del recuadro de las islas
CONTINENTE = (-79.1, -66.8, -4.3, 12.6)
RECUADRO_ISLAS = (-81.8, -81.3, 12.4, 13.45)


def _dp(puntos: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Douglas-Peucker iterativo."""
    if len(puntos) < 4:
        return puntos
    guardar = [False] * len(puntos)
    guardar[0] = guardar[-1] = True
    pila = [(0, len(puntos) - 1)]
    while pila:
        a, b = pila.pop()
        (x1, y1), (x2, y2) = puntos[a], puntos[b]
        dx, dy = x2 - x1, y2 - y1
        largo = math.hypot(dx, dy)
        peor, idx = 0.0, -1
        for i in range(a + 1, b):
            x0, y0 = puntos[i]
            # anillo cerrado (a y b son el mismo punto): distancia al punto
            dist = abs(dy * x0 - dx * y0 + x2 * y1 - y2 * x1) / largo if largo else math.hypot(x0 - x1, y0 - y1)
            if dist > peor:
                peor, idx = dist, i
        if peor > tol and idx > 0:
            guardar[idx] = True
            pila += [(a, idx), (idx, b)]
    return [p for p, g in zip(puntos, guardar) if g]


def _anillos(geom: dict):
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    for poly in polys:
        yield from poly


def construir(geo: dict, sha256: str) -> dict:
    lon0, lon1, lat0, lat1 = CONTINENTE
    k = math.cos(math.radians((lat0 + lat1) / 2))
    escala = ANCHO / ((lon1 - lon0) * k)
    alto = round((lat1 - lat0) * escala)

    def xy(lon: float, lat: float) -> tuple[float, float]:
        return (lon - lon0) * k * escala, (lat1 - lat) * escala

    # Recuadro de las islas arriba a la izquierda (sobre el mar Caribe), con su propia escala
    ix0, ix1, iy0, iy1 = RECUADRO_ISLAS
    caja = (14, 14, 110, 170)  # x, y, ancho, alto en el viewBox
    esc_i = min(caja[2] / ((ix1 - ix0) * k), caja[3] / (iy1 - iy0))

    def xy_islas(lon: float, lat: float) -> tuple[float, float]:
        return caja[0] + (lon - ix0) * k * esc_i, caja[1] + (iy1 - lat) * esc_i

    deptos = []
    for f in geo["features"]:
        nombre = f["properties"]["shapeName"]
        islas = nombre == ISLAS
        trazos = []
        for anillo in _anillos(f["geometry"]):
            simple = _dp([(float(x), float(y)) for x, y, *_ in anillo], TOLERANCIA / (6 if islas else 1))
            if len(simple) < 4:
                continue
            pts = [(xy_islas if islas else xy)(lon, lat) for lon, lat in simple]
            ancho_bb = max(p[0] for p in pts) - min(p[0] for p in pts)
            alto_bb = max(p[1] for p in pts) - min(p[1] for p in pts)
            if not islas and ancho_bb < 1.2 and alto_bb < 1.2:  # islotes invisibles a este tamaño
                continue
            trazos.append("M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + "Z")
        if trazos:
            deptos.append({"nombre": nombre, "iso": f["properties"].get("shapeISO"), "islas": islas, "d": "".join(trazos)})
    deptos.sort(key=lambda d: d["nombre"])
    return {
        "viewBox": f"0 0 {ANCHO} {alto}",
        "proyeccion": {"lon0": lon0, "lat1": lat1, "k": k, "escala": escala},
        "recuadro_islas": {"x": caja[0], "y": caja[1], "ancho": caja[2], "alto": caja[3]},
        "departamentos": deptos,
        "fuente": {
            "nombre": "geoBoundaries gbOpen COL ADM1 (IGAC, 2024)",
            "licencia": "CC BY 4.0",
            "url": "https://www.geoboundaries.org/api/current/gbOpen/COL/ADM1/",
            "sha256": sha256,
            "tolerancia_grados": TOLERANCIA,
        },
    }


def main() -> None:
    origen, destino = Path(sys.argv[1]), Path(sys.argv[2])
    crudo = origen.read_bytes()
    datos = construir(json.loads(crudo), hashlib.sha256(crudo).hexdigest())
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(datos, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    puntos = sum(d["d"].count("L") + d["d"].count("M") for d in datos["departamentos"])
    print(f"{len(datos['departamentos'])} departamentos, {puntos} puntos, {destino.stat().st_size // 1024} KB -> {destino}")


if __name__ == "__main__":
    main()
