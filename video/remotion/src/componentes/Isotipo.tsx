import React from "react";
import { C } from "../tema";

// Isotipo de Forseti (templates/_logo.html): un rectángulo con esquina redonda, una barra y un cuarto de círculo.
export const Isotipo: React.FC<{ size: number; color?: string; progreso?: number }> = ({ size, color = C.acento, progreso = 1 }) => {
  const p = (i: number) => Math.min(1, Math.max(0, progreso * 3 - i));
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" style={{ overflow: "visible" }}>
      <path d="M2 22V9A7 7 0 0 1 9 2V22Z" fill={color} style={{ opacity: p(0), transform: `translateY(${(1 - p(0)) * 4}px)` }} />
      <path d="M11 2H22V9H11Z" fill={color} style={{ opacity: p(1), transform: `translateX(${(1 - p(1)) * 4}px)` }} />
      <path d="M11 11H18A7 7 0 0 1 11 18Z" fill={color} style={{ opacity: p(2), transform: `translateX(${(1 - p(2)) * 4}px)` }} />
    </svg>
  );
};
