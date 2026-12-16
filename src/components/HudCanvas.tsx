import React, { useEffect, useRef } from "react";
import { HoloAvatar } from "../lib/avatar";
import { mixHex, rgba, type StonicaPalette } from "../lib/palette";
import { VisemeStream } from "../lib/viseme";

export type HudState = "IDLE" | "LISTENING" | "THINKING" | "SPEAKING" | "SLEEPING" | "MUTED";
export type HudStyle = "reactor" | "core" | "orb" | "harmonic";

interface HudCanvasProps {
  assistantName: string;
  hudStyle: HudStyle;
  state: HudState;
  audioLevel: number;
  palette: StonicaPalette;
  visemes: VisemeStream;
  glanceSeq: number;
}

export const HudCanvas: React.FC<HudCanvasProps> = ({
  assistantName,
  hudStyle,
  state,
  audioLevel,
  palette,
  visemes,
  glanceSeq,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const propsRef = useRef({ assistantName, hudStyle, state, audioLevel, palette });
  propsRef.current = { assistantName, hudStyle, state, audioLevel, palette };

  const avatarRef = useRef(new HoloAvatar());
  const pingsRef = useRef<number[]>([]);
  const prevStateRef = useRef<HudState>(state);
  const hoverRef = useRef<{ active: boolean; x: number; y: number }>({ active: false, x: 0, y: 0 });
  const historyRef = useRef<number[]>(new Array(48).fill(0));
  const bootRef = useRef(0);
  const displayLevelRef = useRef(0);

  useEffect(() => {
    if (state !== prevStateRef.current) {
      prevStateRef.current = state;
      if (hudStyle === "reactor") {
        pingsRef.current.push(performance.now() / 1000);
        if (pingsRef.current.length > 3) pingsRef.current.shift();
      }
    }
  }, [state, hudStyle]);

  useEffect(() => {
    if (glanceSeq > 0) {
      avatarRef.current.glance(0, 0.6, 1.1);
    }
  }, [glanceSeq]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    let rafId = 0;
    let t = 0;
    let lastMs = performance.now();

    const render = (nowMs: number) => {
      const dt = Math.min(0.1, (nowMs - lastMs) / 1000);
      lastMs = nowMs;
      t += dt;
      bootRef.current = Math.min(1, bootRef.current + dt / 1.2);

      const { assistantName: name, hudStyle: style, state: st, audioLevel: lvl, palette: pal } =
        propsRef.current;

      displayLevelRef.current += (lvl - displayLevelRef.current) * 0.25;
      const disp = displayLevelRef.current;
      historyRef.current.push(disp);
      if (historyRef.current.length > 48) historyRef.current.shift();

      const speaking = st === "SPEAKING";
      const vis = visemes.sample(dt, disp);
      avatarRef.current.step(
        dt,
        st,
        disp,
        speaking,
        speaking ? vis.openness : undefined,
        speaking ? vis.width : undefined
      );

      const rect = canvas.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      const targetW = Math.max(1, Math.round(rect.width * dpr));
      const targetH = Math.max(1, Math.round(rect.height * dpr));
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }

      const ctx = canvas.getContext("2d");
      if (ctx) {
        ctx.save();
        ctx.scale(dpr, dpr);
        const w = rect.width;
        const h = rect.height;

        // Background + ambient radial wash + tactical grid
        ctx.fillStyle = pal.BG;
        ctx.fillRect(0, 0, w, h);
        const bgGrad = ctx.createRadialGradient(
          w / 2,
          h / 2,
          0,
          w / 2,
          h / 2,
          Math.max(w, h) * 0.7
        );
        bgGrad.addColorStop(0, rgba(pal.PRI, 20));
        bgGrad.addColorStop(1, rgba(pal.BG, 0));
        ctx.fillStyle = bgGrad;
        ctx.fillRect(0, 0, w, h);

        ctx.strokeStyle = rgba(pal.BORDER, 70);
        ctx.lineWidth = 1;
        const step = 34;
        for (let x = 0; x < w; x += step) {
          ctx.beginPath();
          ctx.moveTo(x, 0);
          ctx.lineTo(x, h);
          ctx.stroke();
        }
        for (let y = 0; y < h; y += step) {
          ctx.beginPath();
          ctx.moveTo(0, y);
          ctx.lineTo(w, y);
          ctx.stroke();
        }

        if (style === "reactor") {
          paintReactor(ctx, w, h, t, bootRef.current, disp, st, pal, pingsRef.current, hoverRef.current);
        } else if (style === "harmonic") {
          paintHarmonic(ctx, w, h, t, bootRef.current, disp, st, name, pal);
        } else if (style === "orb") {
          paintOrb(ctx, w, h, t, disp, pal);
          paintCaption(ctx, w, h, st, pal);
        } else {
          paintCore(ctx, w, h, t, disp, st, pal, historyRef.current);
          avatarRef.current.paint(ctx, w, h, pal);
          paintCaption(ctx, w, h, st, pal);
        }

        ctx.restore();
      }

      rafId = requestAnimationFrame(render);
    };

    rafId = requestAnimationFrame(render);
    return () => cancelAnimationFrame(rafId);
  }, [visemes]);

  return (
    <canvas
      ref={canvasRef}
      style={{ width: "100%", height: "100%", display: "block" }}
      onMouseMove={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        hoverRef.current = { active: true, x: e.clientX - rect.left, y: e.clientY - rect.top };
      }}
      onMouseLeave={() => {
        hoverRef.current.active = false;
      }}
    />
  );
};

function paintCaption(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  state: HudState,
  pal: StonicaPalette
) {
  const labels: Record<HudState, string> = {
    IDLE: "STANDBY",
    LISTENING: "LISTENING",
    THINKING: "PROCESSING",
    SPEAKING: "SPEAKING",
    SLEEPING: "ASLEEP",
    MUTED: "MUTED",
  };
  const color =
    state === "LISTENING"
      ? pal.GREEN
      : state === "THINKING"
      ? pal.ACC
      : state === "MUTED"
      ? pal.RED
      : pal.PRI;

  ctx.save();
  ctx.fillStyle = rgba(color, 230);
  ctx.font = '16px "Kaushan Script", "Segoe Script", cursive';
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(labels[state] || state, w / 2, h - 26);
  ctx.restore();
}

function drawArcDeg(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  radius: number,
  startDeg: number,
  spanDeg: number,
  color: string,
  width: number,
  alpha: number
) {
  if (spanDeg <= 0 || radius <= 0) return;
  // Match Qt's counter-clockwise degree convention from 3 o'clock
  const a0 = (-startDeg * Math.PI) / 180;
  const a1 = (-(startDeg + spanDeg) * Math.PI) / 180;
  ctx.save();
  ctx.strokeStyle = rgba(color, alpha);
  ctx.lineWidth = Math.max(1, width);
  ctx.lineCap = "round";
  ctx.beginPath();
  ctx.arc(cx, cy, radius, a0, a1, true);
  ctx.stroke();
  ctx.restore();
}

function paintReactor(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  t: number,
  boot: number,
  level: number,
  state: HudState,
  pal: StonicaPalette,
  pings: number[],
  hover: { active: boolean; x: number; y: number }
) {
  const cx = w / 2;
  const cy = h / 2;
  const u = Math.min(w, h) / 400;
  const rr = (v: number) => v * u;
  const ease = 1 - Math.pow(1 - boot, 3);
  const signal = pal.PRI;
  const hi = mixHex(pal.PRI, "#ffffff", 0.58);
  const dim = pal.PRI_DIM;
  const line = pal.BORDER;
  const muted = pal.TEXT_DIM;
  const accent =
    state === "LISTENING"
      ? pal.GREEN
      : state === "THINKING"
      ? pal.ACC
      : state === "MUTED"
      ? pal.RED
      : pal.PRI;

  // Ambient wash
  const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, rr(230));
  halo.addColorStop(0, rgba(signal, 22 + Math.round(level * 20)));
  halo.addColorStop(0.55, rgba(signal, 7));
  halo.addColorStop(1, rgba(signal, 0));
  ctx.fillStyle = halo;
  ctx.beginPath();
  ctx.arc(cx, cy, rr(230), 0, Math.PI * 2);
  ctx.fill();

  // Outer hairline
  ctx.strokeStyle = rgba(line, 190);
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.arc(cx, cy, rr(186), 0, Math.PI * 2);
  ctx.stroke();

  // Dotted ring (120 dots)
  ctx.fillStyle = rgba(dim, 180);
  for (let i = 0; i < 120; i++) {
    const ang = (i * 3 * Math.PI) / 180;
    ctx.beginPath();
    ctx.arc(cx + Math.cos(ang) * rr(174), cy + Math.sin(ang) * rr(174), rr(1.5), 0, Math.PI * 2);
    ctx.fill();
  }

  // Thick segmented ring + glowing sweep segments
  for (let i = 0; i < 10; i++) {
    drawArcDeg(ctx, cx, cy, rr(150), i * 36, 28.8, dim, rr(22), 215);
  }
  const glowRot = (t * -4) % 360;
  for (const base of [0, 180]) {
    drawArcDeg(ctx, cx, cy, rr(150), glowRot + base, 28.8, hi, rr(26), 40);
    drawArcDeg(ctx, cx, cy, rr(150), glowRot + base, 28.8, hi, rr(22), 225);
  }

  // Counter-rotating dash ring
  const r4 = (t * -2.571) % 360;
  for (const base of [0, 180]) {
    drawArcDeg(ctx, cx, cy, rr(124), r4 + base, 108, signal, rr(2), 235);
  }

  // Inner hairline
  ctx.strokeStyle = rgba(line, 175);
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.arc(cx, cy, rr(110), 0, Math.PI * 2);
  ctx.stroke();

  // Fine tick ring
  const r6 = (t * 6) % 360;
  for (let i = 0; i < 20; i++) {
    drawArcDeg(ctx, cx, cy, rr(98), r6 + i * 18, 14.4, signal, rr(5), 240);
  }

  // Rotating text ring
  const ringText =
    "STONICA CORE // FORGE // PATCH // SCOUT // QUILL // RELAY // LEDGER // 41 TASKS CLOSED OVERNIGHT // SPEND UNDER BUDGET // ";
  const n = ringText.length;
  const textRot = ((t * 3) % 360) * (Math.PI / 180);
  ctx.save();
  ctx.font = `${Math.max(6, Math.round(7 * u))}px "JetBrains Mono", Consolas, monospace`;
  ctx.fillStyle = rgba(muted, 205);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (let i = 0; i < n; i++) {
    const ch = ringText[i];
    if (ch === " ") continue;
    const ang = textRot + (i / n) * Math.PI * 2 - Math.PI / 2;
    const px = cx + Math.cos(ang) * rr(189);
    const py = cy + Math.sin(ang) * rr(189);
    ctx.save();
    ctx.translate(px, py);
    ctx.rotate(ang + Math.PI / 2);
    ctx.fillText(ch, 0, 0);
    ctx.restore();
  }
  ctx.restore();

  // Centre gradient disc
  const disc = ctx.createRadialGradient(cx, cy, 0, cx, cy, rr(80));
  disc.addColorStop(0, rgba(pal.BG, 235));
  disc.addColorStop(0.7, rgba(pal.BG, 220));
  disc.addColorStop(0.86, rgba(signal, 85));
  disc.addColorStop(0.96, rgba(hi, 175));
  disc.addColorStop(1, rgba(hi, 0));
  ctx.fillStyle = disc;
  ctx.beginPath();
  ctx.arc(cx, cy, rr(80), 0, Math.PI * 2);
  ctx.fill();

  // Core boundary + inner dashed ring
  ctx.strokeStyle = rgba(hi, 55);
  ctx.lineWidth = Math.max(1, rr(4));
  ctx.beginPath();
  ctx.arc(cx, cy, rr(80), 0, Math.PI * 2);
  ctx.stroke();

  ctx.strokeStyle = rgba(hi, 225);
  ctx.lineWidth = Math.max(1, rr(1.5));
  ctx.beginPath();
  ctx.arc(cx, cy, rr(80), 0, Math.PI * 2);
  ctx.stroke();

  const innerRot = (t * -12) % 360;
  for (let i = 0; i < 30; i++) {
    drawArcDeg(ctx, cx, cy, rr(66), innerRot + i * 12, 8, dim, Math.max(1, rr(1)), 195);
  }

  // Ping pulses
  const nowSec = performance.now() / 1000;
  for (let i = pings.length - 1; i >= 0; i--) {
    const age = nowSec - pings[i];
    if (age > 1.15) {
      pings.splice(i, 1);
      continue;
    }
    const p = Math.max(0, Math.min(1, age / 1.15));
    const radius = rr(82) * (1 + 1.35 * p);
    ctx.strokeStyle = rgba(hi, Math.round(155 * (1 - p)));
    ctx.lineWidth = Math.max(0.6, rr(2) * (1 - p) + 0.6);
    ctx.beginPath();
    ctx.arc(cx, cy, radius, 0, Math.PI * 2);
    ctx.stroke();
  }

  // Centre readout
  const value = Math.round(Math.min(99, 3 + level * 96) * ease);
  ctx.save();
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillStyle = rgba(muted, 235);
  ctx.font = `${Math.max(7, Math.round(8.4 * u))}px "Segoe UI", sans-serif`;
  ctx.fillText("C O R E   L O A D", cx, cy - rr(30));

  const bigTxt = String(value).padStart(2, "0");
  const smallTxt = "/99";
  const bigPx = Math.max(14, Math.round(34.4 * u));
  const smallPx = Math.max(7, Math.round(15 * u));
  ctx.font = `${bigPx}px "JetBrains Mono", Consolas, monospace`;
  const bigW = ctx.measureText(bigTxt).width;
  ctx.font = `${smallPx}px "JetBrains Mono", Consolas, monospace`;
  const smallW = ctx.measureText(smallTxt).width;
  const totalW = bigW + rr(2) + smallW;
  const x0 = cx - totalW / 2;

  ctx.textAlign = "left";
  ctx.textBaseline = "alphabetic";
  const baseline = cy + rr(12);
  ctx.font = `${bigPx}px "JetBrains Mono", Consolas, monospace`;
  ctx.fillStyle = rgba(hi, 245);
  ctx.fillText(bigTxt, x0, baseline);
  ctx.font = `${smallPx}px "JetBrains Mono", Consolas, monospace`;
  ctx.fillStyle = rgba(signal, 225);
  ctx.fillText(smallTxt, x0 + bigW + rr(2), baseline);

  const subMap: Record<HudState, string> = {
    IDLE: "CORE ONLINE",
    LISTENING: "LISTENING",
    SPEAKING: "TRANSMITTING",
    THINKING: "PROCESSING",
    SLEEPING: "STANDBY",
    MUTED: "MIC MUTED",
  };
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `${Math.max(9, Math.round(11.5 * u))}px "Kaushan Script", "Segoe Script", cursive`;
  ctx.fillStyle = rgba(accent, 230);
  ctx.fillText(subMap[state] || state, cx, cy + rr(34));
  ctx.restore();

  // Hover crosshair
  if (hover.active) {
    const mx = Math.max(0, Math.min(w, hover.x));
    const my = Math.max(0, Math.min(h, hover.y));
    ctx.strokeStyle = rgba(signal, 42);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, my);
    ctx.lineTo(w, my);
    ctx.moveTo(mx, 0);
    ctx.lineTo(mx, h);
    ctx.stroke();
    ctx.strokeStyle = rgba(hi, 95);
    ctx.strokeRect(mx - rr(8), my - rr(8), rr(16), rr(16));
  }
}

function paintCore(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  t: number,
  level: number,
  state: HudState,
  pal: StonicaPalette,
  history: number[]
) {
  const cx = w / 2;
  const cy = h / 2;
  const radius = Math.min(w, h) * 0.33;

  const count = history.length;
  for (let i = 0; i < count; i++) {
    const val = history[i];
    const angle = (i / count) * Math.PI * 2 - Math.PI / 2;
    const inner = radius * 1.18;
    const outer = inner + 4 + val * radius * 0.28;
    ctx.strokeStyle = rgba(pal.PRI, 70 + Math.round(val * 140));
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(angle) * inner, cy + Math.sin(angle) * inner);
    ctx.lineTo(cx + Math.cos(angle) * outer, cy + Math.sin(angle) * outer);
    ctx.stroke();
  }

  const speed = state === "THINKING" ? 2.4 : state === "SPEAKING" ? 1.3 : state === "LISTENING" ? 0.7 : 0.35;
  const arcs: Array<[number, number]> = [
    [1.02, 1.5],
    [1.1, 0.8],
    [1.16, 0.5],
  ];
  arcs.forEach(([rr, span], idx) => {
    const base = t * speed * (idx % 2 === 0 ? 1 : -1) + idx * 1.7;
    ctx.strokeStyle = rgba(pal.PRI, 120 - idx * 30);
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.arc(cx, cy, radius * rr, base, base + span);
    ctx.stroke();
  });

  for (const [rr, alpha] of [
    [0.82, 60],
    [0.6, 45],
    [0.38, 30],
  ]) {
    ctx.strokeStyle = rgba(pal.PRI, alpha);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(cx, cy, radius * rr, 0, Math.PI * 2);
    ctx.stroke();
  }
}

function paintHarmonic(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  t: number,
  boot: number,
  level: number,
  state: HudState,
  name: string,
  pal: StonicaPalette
) {
  const cx = w / 2;
  const cy = h / 2;
  const base = Math.min(w, h);
  const ease = 1 - Math.pow(1 - boot, 3);
  const active = state === "SPEAKING" || state === "LISTENING";

  const outerR = base * 0.355 * ease;
  const waveR = base * 0.255 * ease;
  const coreR = base * 0.185 * ease;
  if (outerR < 6) return;

  // Corner brackets
  const arm = Math.max(6, base * 0.035);
  const inset = 7;
  ctx.strokeStyle = rgba(pal.PRI, 235);
  ctx.lineWidth = Math.max(1, base * 0.0035);
  for (const [x, y, dx, dy] of [
    [inset, inset, 1, 1],
    [w - inset, inset, -1, 1],
    [inset, h - inset, 1, -1],
    [w - inset, h - inset, -1, -1],
  ]) {
    ctx.beginPath();
    ctx.moveTo(x + dx * arm, y);
    ctx.lineTo(x, y);
    ctx.lineTo(x, y + dy * arm);
    ctx.stroke();
  }

  // Header labels
  ctx.save();
  ctx.font = `${Math.max(7, Math.round(base * 0.026))}px "JetBrains Mono", Consolas, monospace`;
  ctx.fillStyle = rgba(pal.TEXT_DIM, 220);
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  ctx.fillText("HARMONIC ENVELOPE // 48kHz", base * 0.05, base * 0.07);
  ctx.fillStyle = rgba(pal.PRI, 235);
  ctx.textAlign = "right";
  ctx.fillText(`PROFILE: ${name} // LIVE`, w - base * 0.05, base * 0.07);
  ctx.restore();

  // Rotating dashed outer ring
  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate((t * 9 * Math.PI) / 180);
  ctx.strokeStyle = rgba(pal.PRI, 170);
  ctx.lineWidth = Math.max(1, base * 0.0032);
  ctx.setLineDash([11, 4, 2, 4]);
  ctx.beginPath();
  ctx.arc(0, 0, outerR, 0, Math.PI * 2);
  ctx.stroke();
  ctx.restore();

  // Harmonic waveform ring
  const amp = base * (0.01 + 0.016 * level) * (active ? 1.6 : 1.0);
  const phase = t * (active ? 1.8 : 0.8);
  const points = 220;
  ctx.beginPath();
  for (let i = 0; i <= points; i++) {
    const angle = (i / points) * Math.PI * 2;
    const wave1 = Math.sin(angle * 6 + phase) * amp;
    const wave2 = Math.cos(angle * 4 - phase * 0.7) * (amp * 0.55);
    const radius = waveR + wave1 + wave2;
    const x = cx + Math.cos(angle) * radius;
    const y = cy + Math.sin(angle) * radius;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.closePath();
  for (const [lw, alpha] of [
    [Math.max(3, base * 0.016), 26],
    [Math.max(2, base * 0.009), 60],
    [Math.max(1.2, base * 0.0045), 245],
  ]) {
    ctx.strokeStyle = rgba(pal.PRI, alpha);
    ctx.lineWidth = lw;
    ctx.stroke();
  }

  // Inner core
  const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR);
  grad.addColorStop(0, rgba(pal.PANEL2, 235));
  grad.addColorStop(1, rgba(pal.BG, 225));
  ctx.fillStyle = grad;
  ctx.strokeStyle = rgba(pal.PRI, 120);
  ctx.lineWidth = Math.max(1, base * 0.003);
  ctx.beginPath();
  ctx.arc(cx, cy, coreR, 0, Math.PI * 2);
  ctx.fill();
  ctx.stroke();

  // Name + status
  ctx.save();
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillStyle = rgba(pal.PRI, 250);
  ctx.font = `bold ${Math.max(10, Math.round(base * 0.05))}px "Orbitron", "Segoe UI", sans-serif`;
  ctx.fillText(name, cx, cy - base * 0.025);

  const statusMap: Record<HudState, string> = {
    IDLE: "STANDBY",
    LISTENING: "LISTENING",
    THINKING: "PROCESSING",
    SPEAKING: "SPEAKING",
    SLEEPING: "ASLEEP",
    MUTED: "MUTED",
  };
  ctx.fillStyle = rgba(active ? pal.PRI : pal.TEXT_DIM, 235);
  ctx.font = `${Math.max(8, Math.round(base * 0.03))}px "Segoe UI", sans-serif`;
  ctx.fillText(statusMap[state] || state, cx, cy + base * 0.03);
  ctx.restore();

  // Symmetric equalizer bars
  const barCount = 24;
  const start = outerR * 1.22;
  const available = w / 2 - base * 0.04;
  const spacing = Math.max(2.5, (available - start) / barCount);
  const maxHalf = base * 0.045;
  ctx.lineCap = "round";
  ctx.lineWidth = Math.max(1, base * 0.007);
  for (const side of [-1, 1]) {
    for (let i = 0; i < barCount; i++) {
      const taper = Math.pow(1 - i / barCount, 1.55);
      const pulse = active
        ? 0.55 + 0.45 * Math.sin(t * 3.2 - i * 0.45)
        : 0.85 + 0.15 * Math.sin(t * 1.5 - i * 0.3);
      const half = Math.max(1, taper * maxHalf * (0.6 + 0.4 * pulse) * (1 + level));
      const alpha = Math.round(255 * (0.25 + taper * 0.75));
      const x = cx + side * (start + i * spacing);
      ctx.strokeStyle = rgba(pal.PRI, alpha);
      ctx.beginPath();
      ctx.moveTo(x, cy - half);
      ctx.lineTo(x, cy + half);
      ctx.stroke();
    }
  }
}

function paintOrb(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  t: number,
  level: number,
  pal: StonicaPalette
) {
  const cx = w / 2;
  const cy = h / 2;
  const radius = Math.min(w, h) * 0.3;

  const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, radius * (1.1 + 0.2 * level));
  glow.addColorStop(0, rgba(pal.ACC2, 200));
  glow.addColorStop(0.4, rgba(pal.PRI, 120));
  glow.addColorStop(0.75, rgba(pal.ACC, 40));
  glow.addColorStop(1, rgba(pal.ACC, 0));
  ctx.fillStyle = glow;
  ctx.beginPath();
  ctx.arc(cx, cy, radius * 1.35, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = rgba(pal.PRI, 90 + Math.round(level * 120));
  for (let i = 0; i < 24; i++) {
    const angle = t * 0.6 + (i / 24) * Math.PI * 2;
    const rr = radius * (0.72 + 0.1 * Math.sin(t * 1.4 + i));
    const px = cx + Math.cos(angle) * rr;
    const py = cy + Math.sin(angle * 1.3) * rr * 0.72;
    ctx.beginPath();
    ctx.arc(px, py, 1.8, 0, Math.PI * 2);
    ctx.fill();
  }

  ctx.fillStyle = rgba(pal.WHITE, 190);
  ctx.beginPath();
  ctx.arc(cx, cy, radius * 0.34, 0, Math.PI * 2);
  ctx.fill();
}
