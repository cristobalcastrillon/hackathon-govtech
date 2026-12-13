import React from "react";
import { Easing, Img, OffthreadVideo, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import type { Camara, Resalte, Toma } from "../guion";
import { C, MONO, SANS, TONO } from "../tema";

export const VENTANA = { x: 160, y: 196, w: 1600, h: 736, barra: 42 };

function camaraEn(camara: Camara[], p: number): Required<Camara> {
  const k = camara.map((c) => ({ t: c.t, y: c.y, zoom: c.zoom ?? 1, x: c.x ?? 0 }));
  if (p <= k[0].t) return k[0];
  for (let i = 0; i < k.length - 1; i++) {
    const a = k[i];
    const b = k[i + 1];
    if (p <= b.t) {
      const e = Easing.inOut(Easing.cubic)((p - a.t) / (b.t - a.t || 1));
      return { t: p, y: a.y + (b.y - a.y) * e, zoom: a.zoom + (b.zoom - a.zoom) * e, x: a.x + (b.x - a.x) * e };
    }
  }
  return k[k.length - 1];
}

const Marco: React.FC<{ r: Resalte; activo: boolean; frameLocal: number; escala: number }> = ({ r, activo, frameLocal, escala }) => {
  const { fps } = useVideoConfig();
  const ent = spring({ frame: frameLocal, fps, config: { damping: 18, stiffness: 120 } });
  const color = TONO[r.tono ?? "verde"];
  const pulso = interpolate(Math.sin(frameLocal / 7), [-1, 1], [0.4, 1]);
  const inv = 1 / escala; // grosores y etiquetas a tamaño constante en pantalla
  return (
    <div
      style={{
        position: "absolute", left: r.x - 6, top: r.y - 6, width: r.w + 12, height: r.h + 12, borderRadius: 10,
        border: `${2.5 * inv}px solid ${color}`, opacity: ent,
        transform: `scale(${interpolate(ent, [0, 1], [1.04, 1])})`,
        boxShadow: activo
          ? `0 0 0 9999px rgba(0,0,0,${0.5 * ent}), 0 0 ${26 * pulso * inv}px ${color}`
          : `0 0 ${10 * inv}px ${color}55`,
      }}
    >
      {r.etiqueta && activo && (
        <div
          style={{
            position: "absolute", left: -2 * inv, bottom: "100%", marginBottom: 10 * inv, whiteSpace: "nowrap",
            transformOrigin: "bottom left", transform: `scale(${inv})`,
            background: color, color: "#05070a", fontFamily: SANS, fontWeight: 700, fontSize: 24, padding: "8px 16px",
            borderRadius: 10, boxShadow: "0 10px 30px rgba(0,0,0,.5)",
            opacity: interpolate(frameLocal, [4, 12], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }),
          }}
        >
          {r.etiqueta}
        </div>
      )}
    </div>
  );
};

// Una toma: la captura real dentro de una ventana de navegador, con cámara (paneo y zoom) y resaltados.
export const Navegador: React.FC<{ toma: Toma; duracion: number }> = ({ toma, duracion }) => {
  const frame = useCurrentFrame();
  if (toma.clip) {
    return (
      <div style={{ position: "absolute", inset: 0, overflow: "hidden", background: C.bg }}>
        <OffthreadVideo src={staticFile(`clips/${toma.clip}`)} muted style={{ width: "100%", height: "100%", objectFit: "cover", objectPosition: "top" }} />
      </div>
    );
  }
  const p = Math.min(1, Math.max(0, frame / duracion));
  const cam = camaraEn(toma.camara, p);
  const anchoVista = VENTANA.w;
  const altoVista = VENTANA.h - VENTANA.barra;
  const s = (anchoVista / toma.ancho) * cam.zoom;
  // que la cámara no se salga de la imagen
  const maxY = Math.max(0, toma.alto - altoVista / s);
  const y = Math.min(Math.max(0, cam.y), maxY);
  const maxX = Math.max(0, toma.ancho - anchoVista / s);
  const x = Math.min(Math.max(0, cam.x), maxX);
  const activos = (toma.resaltes ?? []).filter((r) => p >= r.desde && (r.hasta === undefined || p < r.hasta));
  const ultimo = activos[activos.length - 1];
  return (
    <div style={{ position: "absolute", inset: 0, overflow: "hidden", background: C.bg }}>
      <div style={{ position: "absolute", left: 0, top: 0, transformOrigin: "0 0", transform: `scale(${s}) translate(${-x}px, ${-y}px)` }}>
        <Img src={staticFile(`capturas/${toma.archivo}`)} style={{ width: toma.ancho, height: toma.alto, display: "block" }} />
        {activos.map((r) => (
          <Marco key={`${r.x}-${r.y}`} r={r} activo={r === ultimo} frameLocal={frame - r.desde * duracion} escala={s} />
        ))}
      </div>
    </div>
  );
};

export const BarraNavegador: React.FC<{ url: string }> = ({ url }) => (
  <div
    style={{
      height: VENTANA.barra, display: "flex", alignItems: "center", gap: 14, padding: "0 16px",
      background: "#0d0e10", borderBottom: `1px solid ${C.line}`,
    }}
  >
    <div style={{ display: "flex", gap: 8 }}>
      {["#ff5f57", "#febc2e", "#28c840"].map((c) => (
        <div key={c} style={{ width: 12, height: 12, borderRadius: 99, background: c, opacity: 0.85 }} />
      ))}
    </div>
    <div
      style={{
        flex: 1, maxWidth: 720, margin: "0 auto", height: 26, borderRadius: 8, background: "#16181b", border: `1px solid ${C.line}`,
        color: C.ink2, fontFamily: MONO, fontSize: 15, display: "flex", alignItems: "center", justifyContent: "center", gap: 8,
      }}
    >
      <span style={{ color: C.acento }}>●</span> forseti · {url}
    </div>
    <div style={{ width: 52 }} />
  </div>
);
