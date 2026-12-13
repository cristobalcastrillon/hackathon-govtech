import React from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { C, SANS } from "../tema";

// Subtítulos a partir del guion: se parte en frases cortas y cada una dura según su largo.
// (Si se exporta el JSON con tiempos de ElevenLabs, se puede cambiar por @remotion/elevenlabs.)
export function frases(texto: string, maxCar = 70): string[] {
  const partes = texto.match(/[^.:;!?]+[.:;!?]*/g)?.map((x) => x.trim()).filter(Boolean) ?? [texto];
  const cortar = (p: string): string[] => {
    if (p.length <= maxCar) return [p];
    // corta en la coma más cercana a la mitad; si no hay, en el espacio más cercano
    const mitad = p.length / 2;
    const comas = [...p.matchAll(/, /g)].map((m) => (m.index ?? 0) + 1);
    const espacios = [...p.matchAll(/ /g)].map((m) => m.index ?? 0);
    const candidatos = comas.filter((i) => i > p.length * 0.25 && i < p.length * 0.75);
    const lista = candidatos.length ? candidatos : espacios;
    const i = lista.reduce((a, b) => (Math.abs(b - mitad) < Math.abs(a - mitad) ? b : a), lista[0]);
    return [...cortar(p.slice(0, i).trim()), ...cortar(p.slice(i).trim())];
  };
  return partes.flatMap(cortar);
}

export const Subtitulos: React.FC<{ texto: string; inicio: number; duracion: number }> = ({ texto, inicio, duracion }) => {
  const frame = useCurrentFrame() - inicio;
  const fs = frases(texto);
  const total = fs.reduce((a, f) => a + f.length, 0);
  let acum = 0;
  const tramos = fs.map((f) => {
    const a = (acum / total) * duracion;
    acum += f.length;
    return { f, a, b: (acum / total) * duracion };
  });
  const t = tramos.find((x) => frame >= x.a && frame < x.b) ?? (frame >= duracion ? null : tramos[0]);
  if (!t || frame < 0) return null;
  const op = interpolate(frame, [t.a, t.a + 5, t.b - 4, t.b], [0, 1, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <div style={{ position: "absolute", left: 0, right: 0, bottom: 46, display: "flex", justifyContent: "center" }}>
      <div
        style={{
          maxWidth: 1500, padding: "12px 26px", borderRadius: 14, background: "rgba(0,0,0,.72)", border: `1px solid ${C.line}`,
          color: C.ink, fontFamily: SANS, fontSize: 34, fontWeight: 500, lineHeight: 1.3, textAlign: "center", opacity: op,
          backdropFilter: "blur(6px)",
        }}
      >
        {t.f}
      </div>
    </div>
  );
};
