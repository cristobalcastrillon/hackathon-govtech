"""Toma las capturas del video desde la instancia de demostración (servidor_video.py en el puerto 5090).

Deja JPG a 2x en video/remotion/public/capturas/, que es lo que usa Remotion. Requiere Playwright con Chromium.

Uso, con servidor_video.py corriendo:
    python video/escenario/capturar.py
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

B = "http://127.0.0.1:5090"
OUT = Path(__file__).resolve().parents[1] / "remotion" / "public" / "capturas"

# El recuadro de la sección que empieza con un título dado (para recortarla entera)
JS_SECCION = """(texto) => {
  const els=[...document.querySelectorAll('h1,h2,h3,h4,summary,.titulo,b,strong')].filter(e=>e.textContent.trim().startsWith(texto));
  if(!els.length) return null;
  let e=els[0];
  while(e.parentElement && e.parentElement!==document.body){
    const r=e.getBoundingClientRect(); if(r.width>900 && (e.tagName==='SECTION'||/card|panel|caja|bloque|ej-|seccion/.test(e.className))) break; e=e.parentElement;}
  const r=e.getBoundingClientRect(); return {x:r.x+scrollX,y:r.y+scrollY,width:r.width,height:r.height};
}"""


def guardar(png: bytes, nombre: str) -> None:
    Image.open(io.BytesIO(png)).convert("RGB").save(OUT / f"{nombre}.jpg", quality=86, optimize=True)


def ir(pg, url: str, espera: int = 2500, hash_: bool = False) -> None:
    pg.goto(B + url)
    pg.wait_for_load_state("networkidle")
    pg.wait_for_timeout(espera)
    if hash_:  # las pestañas del contrato se abren con #C-0001/<pestaña>
        pg.reload()
        pg.wait_for_load_state("networkidle")
        pg.wait_for_timeout(espera)


def clip(pg, x, y, w, h) -> bytes:
    return pg.screenshot(clip={"x": x, "y": y, "width": w, "height": h}, full_page=True)


def seccion(pg, texto: str, pad: int = 16) -> bytes:
    r = pg.evaluate(JS_SECCION, texto)
    if not r:
        raise SystemExit(f"No encontré la sección «{texto}»")
    return clip(pg, max(0, r["x"] - pad), max(0, r["y"] - pad), r["width"] + 2 * pad, r["height"] + 2 * pad)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_context(viewport={"width": 1600, "height": 900}, device_scale_factor=2).new_page()
        errores: list[str] = []
        pg.on("pageerror", lambda e: errores.append(str(e)))

        ir(pg, "/?como=nacion", 4000)
        guardar(pg.screenshot(), "01_inicio")
        ir(pg, "/estado")
        guardar(clip(pg, 140, 70, 1320, 1010), "02_estado")
        ir(pg, "/cupos")
        guardar(seccion(pg, "Rubros: tope vigente"), "03_cupos")
        ir(pg, "/macheo?como=empresa", 4000)
        guardar(clip(pg, 140, 220, 1320, 870), "04_match")
        ir(pg, "/ejecucion?como=nacion")
        guardar(clip(pg, 140, 80, 1320, 700), "05_ejecucion")
        guardar(seccion(pg, "Conciliación"), "10_conciliacion")
        guardar(seccion(pg, "Integridad del libro"), "11_integridad")
        ir(pg, "/ejecucion#C-0001/facturas", hash_=True)
        guardar(seccion(pg, "Facturas validadas"), "06_facturas")
        # Cronograma y recibido: el encabezado del contrato y su pestaña (la ficha empieza en y≈3020 en 1600 px)
        ir(pg, "/ejecucion#C-0001/cronograma", hash_=True)
        guardar(clip(pg, 160, 3020, 1280, 450), "07_cronograma")
        ir(pg, "/ejecucion#C-0001/recibido", hash_=True)
        arriba = Image.open(io.BytesIO(clip(pg, 160, 3020, 1280, 445)))
        abajo = Image.open(io.BytesIO(clip(pg, 160, 4145, 1280, 175)))  # «Constancias en el libro»
        junta = Image.new("RGB", (arriba.width, arriba.height + abajo.height + 40))
        junta.paste(arriba, (0, 0))
        junta.paste(abajo, (0, arriba.height + 40))
        junta.save(OUT / "09_recibido.jpg", quality=86, optimize=True)
        ir(pg, "/libro")
        guardar(clip(pg, 140, 80, 1320, 820), "12_libro")
        b.close()
    print("Capturas en", OUT, "· errores de JavaScript:", errores or "ninguno")


if __name__ == "__main__":
    main()
