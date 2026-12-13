"""Genera cumplimientopro/web/static/img/mapa-sismo.svg: dónde se publicaron los procesos de
SECOP II del sismo (data/demo/secop_procesos_sismo.json, coordenadas de la ciudad de la
entidad) y el epicentro. Solo usa datos agregados por municipio: no hay datos de personas.

Uso: python scripts/generar_mapa_sismo.py
"""

import collections
import json
import math
import pathlib

RAIZ = pathlib.Path(__file__).resolve().parents[1]
ENTRADA = RAIZ / "data/demo/secop_procesos_sismo.json"
SALIDA = RAIZ / "cumplimientopro/web/static/img/mapa-sismo.svg"

# Epicentro según data/diagnostico_actual_sismo_2026.json: San José del Palmar (Chocó).
# Coordenadas aproximadas de su cabecera municipal (no vienen en el repo).
EPICENTRO = ("San José del Palmar", 4.896, -76.234)

LON0, LON1, LAT0, LAT1 = -79.6, -71.0, 1.2, 11.6  # recuadro que cubre todos los puntos
ESC = 100  # px por grado


def xy(lat: float, lon: float) -> tuple[float, float]:
    return round((lon - LON0) * ESC, 1), round((LAT1 - lat) * ESC, 1)


def main() -> None:
    procesos = json.loads(ENTRADA.read_text(encoding="utf-8"))["proyectos"]
    puntos: dict[tuple[float, float], int] = collections.Counter()
    nombres: dict[tuple[float, float], str] = {}
    for p in procesos:
        if p.get("lat") is None or p.get("lon") is None:
            continue
        k = (round(p["lat"], 2), round(p["lon"], 2))
        puntos[k] += 1
        nombres.setdefault(k, p.get("municipio_nombre") or p.get("ciudad") or "")
    w, h = (LON1 - LON0) * ESC, (LAT1 - LAT0) * ESC
    ex, ey = xy(EPICENTRO[1], EPICENTRO[2])
    partes = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" role="img" '
        f'aria-label="Procesos de SECOP II del sismo por municipio y epicentro en {EPICENTRO[0]}">',
        "<style>.o{fill:none;stroke:#00e599;transform-origin:%spx %spx;animation:o 4s ease-out infinite}"
        ".o2{animation-delay:1.3s}.o3{animation-delay:2.6s}"
        "@keyframes o{from{transform:scale(.15);opacity:.9}to{transform:scale(1);opacity:0}}"
        "@media (prefers-reduced-motion:reduce){.o{animation:none;opacity:.35}}"
        "text{font:500 24px ui-monospace,Menlo,Consolas,monospace;fill:#a1a1aa;letter-spacing:.04em}</style>"
        % (ex, ey),
    ]
    # retícula de meridianos y paralelos cada grado
    for lon in range(math.ceil(LON0), math.floor(LON1) + 1):
        x = (lon - LON0) * ESC
        partes.append(f'<line x1="{x:.0f}" y1="0" x2="{x:.0f}" y2="{h:.0f}" stroke="#ffffff" stroke-opacity=".06"/>')
    for lat in range(math.ceil(LAT0), math.floor(LAT1) + 1):
        y = (LAT1 - lat) * ESC
        partes.append(f'<line x1="0" y1="{y:.0f}" x2="{w:.0f}" y2="{y:.0f}" stroke="#ffffff" stroke-opacity=".06"/>')
    # ondas del epicentro
    for c in ("o", "o o2", "o o3"):
        partes.append(f'<circle class="{c}" cx="{ex}" cy="{ey}" r="260" stroke-width="2"/>')
    # municipios con procesos: el área crece con el número de procesos
    for (lat, lon), n in sorted(puntos.items(), key=lambda kv: kv[1]):
        x, y = xy(lat, lon)
        r = round(3 + 2.2 * math.sqrt(n), 1)
        partes.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="#00e599" fill-opacity=".22" stroke="#00e599" stroke-opacity=".7"/>')
    partes.append(f'<circle cx="{ex}" cy="{ey}" r="7" fill="#fff"/>')
    # etiqueta del epicentro a la izquierda (al oeste no hay procesos que tapar)
    partes.append(f'<line x1="{ex - 10}" y1="{ey}" x2="{ex - 60}" y2="{ey}" stroke="#f4f4f5" stroke-opacity=".6"/>')
    partes.append(f'<text x="{ex - 70}" y="{ey - 8}" text-anchor="end" style="fill:#f4f4f5">EPICENTRO</text>')
    partes.append(f'<text x="{ex - 70}" y="{ey + 22}" text-anchor="end">{EPICENTRO[0].upper()}</text>')
    # los 4 municipios con más procesos, en una columna a la derecha con línea guía
    top = sorted(puntos.most_common(4), key=lambda kv: -kv[0][0])
    col = max(xy(*k)[0] for k, _ in top) + 90
    ys = [xy(*k)[1] for k, _ in top]
    for i in range(1, len(ys)):  # separa las etiquetas al menos 46 px
        ys[i] = max(ys[i], ys[i - 1] + 46)
    for ((lat, lon), n), ty in zip(top, ys):
        x, y = xy(lat, lon)
        partes.append(f'<polyline points="{x + 6},{y} {col - 40},{ty} {col - 10},{ty}" fill="none" stroke="#a1a1aa" stroke-opacity=".5"/>')
        partes.append(f'<text x="{col}" y="{ty + 8}">{nombres[(lat, lon)].upper()} · {n}</text>')
    partes.append("</svg>")
    SALIDA.write_text("\n".join(partes) + "\n", encoding="utf-8")
    print(f"{SALIDA.relative_to(RAIZ)}: {len(puntos)} municipios, {sum(puntos.values())} procesos con ubicación")


if __name__ == "__main__":
    main()
