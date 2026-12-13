"""Genera una locución por escena con ElevenLabs, a partir del texto «voz» de video/remotion/src/guion.ts.

La clave se lee del entorno; nunca se guarda en el repositorio:
    ELEVENLABS_API_KEY=... python video/escenario/generar_voz.py [--voz VOICE_ID] [--solo 06-factura]

Deja video/remotion/public/voz/<escena>.mp3. Remotion ajusta cada escena a lo que dura su audio.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
GUION = RAIZ / "remotion" / "src" / "guion.ts"
SALIDA = RAIZ / "remotion" / "public" / "voz"
VOZ_POR_DEFECTO = "nPczCjzI2devNBz1zQrb"  # voz prediseñada de narración; cámbiela por una latinoamericana de su biblioteca
AJUSTES = {"stability": 0.5, "similarity_boost": 0.8, "style": 0.15, "use_speaker_boost": True, "speed": 1.12}


def escenas() -> list[tuple[str, str]]:
    texto = GUION.read_text(encoding="utf-8")
    pares = re.findall(r'id: "([^"]+)",.*?voz: "([^"]+)"', texto, flags=re.S)
    if len(pares) != 9:
        sys.exit(f"Esperaba 9 escenas en {GUION}, encontré {len(pares)}")
    return pares


def generar(clave: str, voz: str, texto: str, previo: str | None, siguiente: str | None) -> bytes:
    cuerpo = {
        "text": texto,
        "model_id": "eleven_multilingual_v2",
        "language_code": "es",
        "voice_settings": AJUSTES,
        # El texto vecino mantiene la entonación pareja entre escenas generadas por separado
        "previous_text": previo,
        "next_text": siguiente,
    }
    pedido = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voz}?output_format=mp3_44100_128",
        data=json.dumps(cuerpo).encode(),
        headers={"xi-api-key": clave, "Content-Type": "application/json", "Accept": "audio/mpeg"},
        method="POST",
    )
    with urllib.request.urlopen(pedido, timeout=120) as r:
        return r.read()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--voz", default=os.environ.get("ELEVENLABS_VOICE_ID", VOZ_POR_DEFECTO))
    ap.add_argument("--solo", help="genera solo esta escena (por ejemplo 06-factura)")
    args = ap.parse_args()
    clave = os.environ.get("ELEVENLABS_API_KEY")
    if not clave:
        sys.exit("Falta ELEVENLABS_API_KEY en el entorno")
    SALIDA.mkdir(parents=True, exist_ok=True)
    lista = escenas()
    for i, (eid, texto) in enumerate(lista):
        if args.solo and eid != args.solo:
            continue
        previo = lista[i - 1][1] if i else None
        siguiente = lista[i + 1][1] if i + 1 < len(lista) else None
        audio = generar(clave, args.voz, texto, previo, siguiente)
        (SALIDA / f"{eid}.mp3").write_bytes(audio)
        print(f"{eid}.mp3 · {len(audio) // 1024} KB")


if __name__ == "__main__":
    main()
