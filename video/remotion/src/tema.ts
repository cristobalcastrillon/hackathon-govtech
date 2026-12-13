// Paleta de la portada de Forseti (static/inicio.css: --l-*), para que el video se vea como la app.
import { loadFont } from "@remotion/google-fonts/Inter";
import { loadFont as loadMono } from "@remotion/google-fonts/JetBrainsMono";

export const { fontFamily: SANS } = loadFont("normal", { weights: ["400", "500", "600", "700", "800"], subsets: ["latin"] });
export const { fontFamily: MONO } = loadMono("normal", { weights: ["400", "500"], subsets: ["latin"] });

export const C = {
  bg: "#000000",
  panel: "#0a0a0b",
  surface: "#111214",
  line: "#1f2125",
  line2: "#33363b",
  ink: "#f4f4f5",
  ink2: "#a1a1aa",
  ink3: "#71717a",
  acento: "#2fb67c",
  acento2: "#259967",
  ambar: "#eab308",
  rojo: "#f87171",
  azul: "#60a5fa",
};

export const TONO = { verde: C.acento, rojo: C.rojo, ambar: C.ambar, azul: C.azul } as const;
