import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { PASOS } from "../guion";
import { C, SANS } from "../tema";

// Barra superior con el ciclo que pide el reto; marca el paso de la escena y los ya vistos.
export const Pasos: React.FC<{ actual: number; vistos: number[] }> = ({ actual, vistos }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const entrada = spring({ frame, fps, config: { damping: 200 } });
  return (
    <div
      style={{
        position: "absolute", top: 34, left: 0, right: 0, display: "flex", justifyContent: "center", gap: 10,
        fontFamily: SANS, opacity: entrada, transform: `translateY(${(1 - entrada) * -16}px)`,
      }}
    >
      {PASOS.map((p, i) => {
        const esActual = i === actual;
        const visto = vistos.includes(i) && !esActual;
        const brillo = esActual ? interpolate(Math.sin(frame / 9), [-1, 1], [0.55, 1]) : 0;
        return (
          <div key={p} style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <div
              style={{
                display: "flex", alignItems: "center", gap: 9, padding: "9px 16px", borderRadius: 999, fontSize: 19, fontWeight: 600,
                color: esActual ? "#04120b" : visto ? C.ink : C.ink3,
                background: esActual ? C.acento : visto ? "rgba(47,182,124,.12)" : "rgba(255,255,255,.03)",
                border: `1px solid ${esActual ? C.acento : visto ? "rgba(47,182,124,.45)" : C.line2}`,
                boxShadow: esActual ? `0 0 ${18 + brillo * 18}px rgba(47,182,124,${0.35 + brillo * 0.25})` : "none",
              }}
            >
              <span
                style={{
                  width: 22, height: 22, borderRadius: 999, display: "grid", placeItems: "center", fontSize: 13, fontWeight: 800,
                  background: esActual ? "#04120b" : visto ? C.acento : "transparent",
                  color: esActual ? C.acento : visto ? "#04120b" : C.ink3, border: visto || esActual ? "none" : `1px solid ${C.line2}`,
                }}
              >
                {visto ? "✓" : i + 1}
              </span>
              {p}
            </div>
            {i < PASOS.length - 1 && <div style={{ width: 18, height: 1, background: C.line2 }} />}
          </div>
        );
      })}
    </div>
  );
};
