import React from "react";
import { AbsoluteFill, Audio, Sequence, interpolate, staticFile, useVideoConfig } from "remotion";
import { ESCENAS } from "./guion";
import { EscenaCierre, EscenaGancho, EscenaPantalla, EscenaProblema } from "./Escenas";
import { Subtitulos } from "./componentes/Subtitulos";

export type Props = {
  duraciones: number[]; // frames por escena (con voz: lo que dura su audio)
  conVoz: boolean[];
  conMusica: boolean;
  subtitulos: boolean;
};

export const INICIO_VOZ = 6; // la voz entra 0,2 s después del corte

export const Video: React.FC<Props> = ({ duraciones, conVoz, conMusica, subtitulos }) => {
  const { durationInFrames } = useVideoConfig();
  let desde = 0;
  return (
    <AbsoluteFill style={{ background: "#000" }}>
      {ESCENAS.map((e, i) => {
        const dur = duraciones[i];
        const inicio = desde;
        desde += dur;
        const vistos = ESCENAS.slice(0, i).map((x) => x.paso).filter((p): p is number => p !== undefined);
        const Comp = { gancho: EscenaGancho, problema: EscenaProblema, cierre: EscenaCierre }[e.tipo as "gancho"];
        return (
          <Sequence key={e.id} from={inicio} durationInFrames={dur} name={e.id}>
            {e.tipo === "pantalla" ? <EscenaPantalla e={e} duracion={dur} vistos={vistos} /> : <Comp e={e} duracion={dur} />}
            {conVoz[i] && (
              <Sequence from={INICIO_VOZ} layout="none">
                <Audio src={staticFile(`voz/${e.id}.mp3`)} />
              </Sequence>
            )}
            {subtitulos && <Subtitulos texto={e.subtitulo} inicio={INICIO_VOZ} duracion={dur - INICIO_VOZ - 8} />}
          </Sequence>
        );
      })}
      {conMusica && (
        <Audio
          src={staticFile("musica/fondo.mp3")}
          loop
          volume={(f) => interpolate(f, [0, 30, durationInFrames - 60, durationInFrames], [0, 0.12, 0.12, 0], { extrapolateRight: "clamp" })}
        />
      )}
    </AbsoluteFill>
  );
};
