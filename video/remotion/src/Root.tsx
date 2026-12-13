import React from "react";
import { CalculateMetadataFunction, Composition, staticFile } from "remotion";
import { getAudioDurationInSeconds } from "@remotion/media-utils";
import { ESCENAS, FPS, PAUSA_TRAS_VOZ } from "./guion";
import { INICIO_VOZ, Props, Video } from "./Video";

async function existe(ruta: string): Promise<boolean> {
  try {
    const r = await fetch(staticFile(ruta), { method: "HEAD" });
    return r.ok;
  } catch {
    return false;
  }
}

// Si hay voz grabada (public/voz/<escena>.mp3), cada escena dura lo que su locución; si no, lo del guion.
const calcular: CalculateMetadataFunction<Props> = async ({ props }) => {
  const conVoz: boolean[] = [];
  const duraciones: number[] = [];
  for (const e of ESCENAS) {
    const ruta = `voz/${e.id}.mp3`;
    let segundos = e.segundos;
    let hay = false;
    if (await existe(ruta)) {
      try {
        const audio = await getAudioDurationInSeconds(staticFile(ruta));
        segundos = Math.max(audio + PAUSA_TRAS_VOZ + INICIO_VOZ / FPS, e.tipo === "cierre" ? 5 : 3);
        hay = true;
      } catch {
        /* archivo dañado: se usa la duración del guion */
      }
    }
    conVoz.push(hay);
    duraciones.push(Math.round(segundos * FPS));
  }
  const conMusica = await existe("musica/fondo.mp3");
  return {
    durationInFrames: duraciones.reduce((a, b) => a + b, 0),
    props: { ...props, duraciones, conVoz, conMusica },
  };
};

export const Root: React.FC = () => (
  <Composition
    id="Forseti"
    component={Video}
    width={1920}
    height={1080}
    fps={FPS}
    durationInFrames={ESCENAS.reduce((a, e) => a + Math.round(e.segundos * FPS), 0)}
    defaultProps={{ duraciones: ESCENAS.map((e) => Math.round(e.segundos * FPS)), conVoz: ESCENAS.map(() => false), conMusica: false, subtitulos: true }}
    calculateMetadata={calcular}
  />
);
