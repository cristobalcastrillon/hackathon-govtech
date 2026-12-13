import React from "react";
import {
  AbsoluteFill, Easing, Img, Sequence, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig,
} from "remotion";
import type { Escena } from "./guion";
import { BarraNavegador, Navegador, VENTANA } from "./componentes/Navegador";
import { Isotipo } from "./componentes/Isotipo";
import { Pasos } from "./componentes/Pasos";
import { C, MONO, SANS } from "./tema";

const FUNDIDO = 10;

const Fondo: React.FC = () => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(1200px 700px at ${30 + Math.sin(frame / 120) * 6}% -10%, rgba(47,182,124,.13), transparent 60%),
                     radial-gradient(900px 600px at 100% 110%, rgba(96,165,250,.07), transparent 60%), ${C.bg}`,
      }}
    >
      <AbsoluteFill
        style={{
          backgroundImage: `linear-gradient(${C.line} 1px, transparent 1px), linear-gradient(90deg, ${C.line} 1px, transparent 1px)`,
          backgroundSize: "64px 64px", opacity: 0.25,
          maskImage: "radial-gradient(ellipse at center, black 30%, transparent 75%)",
        }}
      />
    </AbsoluteFill>
  );
};

function fundido(frame: number, duracion: number) {
  return interpolate(frame, [0, FUNDIDO, duracion - FUNDIDO, duracion], [0, 1, 1, 0], {
    extrapolateLeft: "clamp", extrapolateRight: "clamp",
  });
}

// ── Escena con capturas reales de la app ────────────────────────────────
export const EscenaPantalla: React.FC<{ e: Escena; duracion: number; vistos: number[] }> = ({ e, duracion, vistos }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const ent = spring({ frame, fps, config: { damping: 200 }, durationInFrames: 22 });
  return (
    <AbsoluteFill style={{ opacity: fundido(frame, duracion) }}>
      <Fondo />
      {e.paso !== undefined && <Pasos actual={e.paso} vistos={vistos} />}
      <div style={{ position: "absolute", left: VENTANA.x, top: 104, fontFamily: SANS, transform: `translateX(${(1 - ent) * -30}px)`, opacity: ent }}>
        <div style={{ color: C.acento, fontSize: 18, fontWeight: 700, letterSpacing: 2.5, textTransform: "uppercase" }}>{e.kicker}</div>
        <div style={{ color: C.ink, fontSize: 46, fontWeight: 700, letterSpacing: -1, marginTop: 2 }}>{e.titulo}</div>
      </div>
      <div
        style={{
          position: "absolute", left: VENTANA.x, top: VENTANA.y, width: VENTANA.w, height: VENTANA.h, borderRadius: 16,
          overflow: "hidden", border: `1px solid ${C.line2}`, background: C.bg,
          boxShadow: "0 40px 120px rgba(0,0,0,.65), 0 0 0 1px rgba(255,255,255,.02)",
          transform: `translateY(${(1 - ent) * 40}px) scale(${interpolate(ent, [0, 1], [0.97, 1])})`,
        }}
      >
        {(e.tomas ?? []).map((t, i) => {
          const desde = Math.round(t.desde * duracion);
          const hasta = Math.round(t.hasta * duracion);
          const dur = hasta - desde;
          return (
            <Sequence key={t.archivo} from={desde} durationInFrames={dur} layout="none">
              <TomaConBarra t={t} dur={dur} primera={i === 0} />
            </Sequence>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};

const TomaConBarra: React.FC<{ t: NonNullable<Escena["tomas"]>[number]; dur: number; primera: boolean }> = ({ t, dur, primera }) => {
  const frame = useCurrentFrame();
  const op = primera ? 1 : interpolate(frame, [0, 9], [0, 1], { extrapolateRight: "clamp" });
  return (
    <AbsoluteFill style={{ opacity: op }}>
      <BarraNavegador url={t.url} />
      <div style={{ position: "absolute", top: VENTANA.barra, left: 0, right: 0, bottom: 0 }}>
        <Navegador toma={t} duracion={dur} />
      </div>
    </AbsoluteFill>
  );
};

// ── 1. Gancho: el sismo y las cifras del reto ───────────────────────────
const Cifra: React.FC<{ valor: string; texto: string; desde: number; color?: string }> = ({ valor, texto, desde, color = C.ink }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = spring({ frame: frame - desde, fps, config: { damping: 16, stiffness: 110 } });
  return (
    <div
      style={{
        padding: "18px 24px", borderRadius: 14, border: `1px solid ${C.line2}`, background: "rgba(17,18,20,.8)",
        opacity: s, transform: `translateY(${(1 - s) * 24}px)`, minWidth: 330,
      }}
    >
      <div style={{ fontSize: 44, fontWeight: 800, color, letterSpacing: -1 }}>{valor}</div>
      <div style={{ fontSize: 20, color: C.ink2, marginTop: 4 }}>{texto}</div>
    </div>
  );
};

export const EscenaGancho: React.FC<{ e: Escena; duracion: number }> = ({ duracion }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t1 = spring({ frame: frame - 4, fps, config: { damping: 200 } });
  const t2 = spring({ frame: frame - 26, fps, config: { damping: 200 } });
  const conteo = interpolate(frame, [70, 120], [0, 58.29], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing.out(Easing.cubic) });
  const mapa = interpolate(frame, [0, duracion], [1.08, 1.18]);
  return (
    <AbsoluteFill style={{ opacity: fundido(frame, duracion), fontFamily: SANS }}>
      <Fondo />
      <AbsoluteFill style={{ opacity: 0.55 }}>
        <Img
          src={staticFile("capturas/01_inicio.jpg")}
          style={{
            width: 1920, height: 1080, objectFit: "cover", objectPosition: "75% 40%", transform: `scale(${mapa})`, transformOrigin: "70% 40%",
            maskImage: "linear-gradient(90deg, transparent 48%, black 78%)",
          }}
        />
      </AbsoluteFill>
      <div style={{ position: "absolute", left: 150, top: 200, width: 1000 }}>
        <div style={{ fontFamily: MONO, color: C.acento, fontSize: 26, letterSpacing: 2, opacity: t1, transform: `translateY(${(1 - t1) * 14}px)` }}>
          10 · 08 · 2026 — 7,4 Mw
        </div>
        <div style={{ color: C.ink, fontSize: 84, fontWeight: 800, lineHeight: 1.02, letterSpacing: -2.5, marginTop: 18, opacity: t2, transform: `translateY(${(1 - t2) * 24}px)` }}>
          Un sismo golpea<br />el Pacífico y el Eje Cafetero
        </div>
        <div style={{ marginTop: 44, display: "flex", alignItems: "baseline", gap: 18, opacity: interpolate(frame, [64, 76], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }) }}>
          <span style={{ color: C.ambar, fontSize: 120, fontWeight: 800, letterSpacing: -4, fontVariantNumeric: "tabular-nums" }}>
            ${conteo.toFixed(2).replace(".", ",")}
          </span>
          <span style={{ color: C.ink2, fontSize: 36, fontWeight: 600 }}>billones de necesidad</span>
        </div>
        <div style={{ display: "flex", gap: 18, marginTop: 40 }}>
          <Cifra valor="16" texto="departamentos en emergencia económica" desde={130} />
          <Cifra valor="84 %" texto="de los contratos del sismo, directos" desde={146} color={C.rojo} />
          <Cifra valor="+$1 billón" texto="privado, fuera de los registros" desde={162} />
        </div>
      </div>
      <div style={{ position: "absolute", left: 150, bottom: 150, color: C.ink3, fontSize: 17, opacity: interpolate(frame, [140, 160], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }) }}>
        Cifras del reto «Gasto de la emergencia» · Hackathon GovTech · PNUD
      </div>
    </AbsoluteFill>
  );
};

// ── 2. Problema: el control después vs. el control antes ────────────────
const Linea: React.FC<{ titulo: string; color: string; pasos: { t: string; control?: boolean }[]; desde: number; nota: string }> = ({
  titulo, color, pasos, desde, nota,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 28 }}>
      <div style={{ width: 250, color, fontSize: 30, fontWeight: 800 }}>{titulo}</div>
      {pasos.map((p, i) => {
        const s = spring({ frame: frame - desde - i * 7, fps, config: { damping: 15, stiffness: 120 } });
        return (
          <React.Fragment key={i}>
            {i > 0 && <div style={{ width: 46 * s, height: 2, background: C.line2 }} />}
            <div
              style={{
                padding: "16px 24px", borderRadius: 12, fontSize: 27, fontWeight: 700, opacity: s, transform: `scale(${0.8 + 0.2 * s})`,
                color: p.control ? "#05070a" : C.ink, background: p.control ? color : C.surface,
                border: `1px solid ${p.control ? color : C.line2}`, boxShadow: p.control ? `0 0 30px ${color}66` : "none",
              }}
            >
              {p.t}
            </div>
          </React.Fragment>
        );
      })}
      <div style={{ color: C.ink2, fontSize: 22, marginLeft: 14, opacity: interpolate(frame, [desde + 40, desde + 52], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }) }}>
        {nota}
      </div>
    </div>
  );
};

export const EscenaProblema: React.FC<{ e: Escena; duracion: number }> = ({ duracion }) => {
  const frame = useCurrentFrame();
  const tachado = interpolate(frame, [120, 140], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <AbsoluteFill style={{ opacity: fundido(frame, duracion), fontFamily: SANS }}>
      <Fondo />
      <div style={{ position: "absolute", left: 150, top: 250, display: "flex", flexDirection: "column", gap: 110 }}>
        <div style={{ position: "relative" }}>
          <Linea titulo="Hoy" color={C.rojo} desde={8} nota="meses después, con la plata girada"
            pasos={[{ t: "Asignar" }, { t: "Contratar" }, { t: "Pagar" }, { t: "Auditar", control: true }]} />
          <div style={{ position: "absolute", left: 270, top: "50%", height: 3, width: 770 * tachado, background: C.rojo, opacity: 0.8 }} />
        </div>
        <Linea titulo="Con Forseti" color={C.acento} desde={140} nota="cada control, antes de soltar la plata"
          pasos={[{ t: "Topes", control: true }, { t: "Asignar" }, { t: "Validar", control: true }, { t: "Pagar" }]} />
      </div>
      <div
        style={{
          position: "absolute", left: 150, top: 640, fontSize: 76, fontWeight: 800, letterSpacing: -1.5, color: C.ink,
          opacity: interpolate(frame, [190, 205], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }),
        }}
      >
        Revisar <span style={{ color: C.acento }}>antes</span> de pagar.
      </div>
    </AbsoluteFill>
  );
};

// ── 9. Cierre ───────────────────────────────────────────────────────────
export const EscenaCierre: React.FC<{ e: Escena; duracion: number }> = ({ duracion }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const logo = interpolate(frame, [4, 30], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const s = spring({ frame: frame - 18, fps, config: { damping: 200 } });
  const s2 = spring({ frame: frame - 40, fps, config: { damping: 200 } });
  const s3 = spring({ frame: frame - 70, fps, config: { damping: 200 } });
  return (
    <AbsoluteFill style={{ opacity: interpolate(frame, [0, FUNDIDO], [0, 1], { extrapolateRight: "clamp" }), fontFamily: SANS }}>
      <Fondo />
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", flexDirection: "column" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 28 }}>
          <Isotipo size={120} progreso={logo} />
          <div style={{ color: C.ink, fontSize: 130, fontWeight: 800, letterSpacing: -4, opacity: s, transform: `translateX(${(1 - s) * -20}px)` }}>Forseti</div>
        </div>
        <div style={{ color: C.ink, fontSize: 48, fontWeight: 600, marginTop: 30, opacity: s2, transform: `translateY(${(1 - s2) * 16}px)` }}>
          Cada peso de la emergencia, <span style={{ color: C.acento }}>donde se necesita</span>.
        </div>
        <div style={{ marginTop: 70, display: "flex", flexDirection: "column", alignItems: "center", gap: 12, opacity: s3, color: C.ink2, fontSize: 23 }}>
          <div>Datos reales: SECOP II · RUES · Tienda Virtual del Estado · IPC del Banco Mundial</div>
          <div style={{ color: C.ink3 }}>Simulado y marcado: validación DIAN del CUFE · Empresa de la demo: ficticia</div>
          <div style={{ fontFamily: MONO, color: C.acento, fontSize: 24, marginTop: 14 }}>github.com/cristobalcastrillon/hackathon-govtech</div>
          <div style={{ color: C.ink3, fontSize: 18, marginTop: 6 }}>Hackathon GovTech · PNUD · Reto «Gasto de la emergencia»</div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
