import React, { useEffect, useRef } from "react";
import { rgba, type StonicaPalette } from "../lib/palette";

export const CursorReticle: React.FC<{ palette: StonicaPalette }> = ({ palette }) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const palRef = useRef(palette);
  palRef.current = palette;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let visible = false;
    let hot = false;
    let phase = 0;
    const target = { x: -1000, y: -1000 };
    const pos = { x: -1000, y: -1000 };

    const onMove = (e: MouseEvent) => {
      target.x = e.clientX;
      target.y = e.clientY;
      if (!visible) {
        pos.x = e.clientX;
        pos.y = e.clientY;
        visible = true;
      }
      const el = document.elementFromPoint(e.clientX, e.clientY) as HTMLElement | null;
      hot = Boolean(
        el &&
          (el.tagName === "BUTTON" ||
            el.tagName === "A" ||
            el.tagName === "SELECT" ||
            el.getAttribute("role") === "button" ||
            window.getComputedStyle(el).cursor === "pointer")
      );
    };

    const onLeave = () => {
      visible = false;
    };

    window.addEventListener("mousemove", onMove);
    document.addEventListener("mouseleave", onLeave);

    let rafId = 0;
    const tick = () => {
      const w = 84;
      const h = 84;
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      const ctx = canvas.getContext("2d");
      if (ctx) {
        ctx.clearRect(0, 0, w, h);
        if (visible) {
          pos.x += (target.x - pos.x) * 0.45;
          pos.y += (target.y - pos.y) * 0.45;
          canvas.style.transform = `translate(${Math.round(pos.x - w / 2)}px, ${Math.round(pos.y - h / 2)}px)`;

          phase = (phase + 0.7) % 10;
          const pal = palRef.current;
          const accent = hot ? pal.TEXT : pal.PRI;
          const alpha = hot ? 215 : 120;
          const radius = hot ? 14 : 11;
          const cx = w / 2;
          const cy = h / 2;

          ctx.save();
          ctx.strokeStyle = rgba(accent, alpha);
          ctx.lineWidth = 1.3;
          ctx.lineCap = "round";
          ctx.setLineDash([1.6, 2.6]);
          ctx.lineDashOffset = -phase;
          ctx.beginPath();
          ctx.arc(cx, cy, radius, 0, Math.PI * 2);
          ctx.stroke();

          ctx.setLineDash([]);
          const angle = (phase * 12 * Math.PI) / 180;
          ctx.strokeStyle = rgba(accent, Math.max(0, alpha - 45));
          ctx.lineWidth = 1.1;
          for (let i = 0; i < 4; i++) {
            const a = angle + (i * Math.PI) / 2;
            ctx.beginPath();
            ctx.moveTo(cx + Math.cos(a) * (radius + 4), cy + Math.sin(a) * (radius + 4));
            ctx.lineTo(cx + Math.cos(a) * (radius + 8), cy + Math.sin(a) * (radius + 8));
            ctx.stroke();
          }

          ctx.strokeStyle = rgba(accent, hot ? 90 : 42);
          ctx.lineWidth = 1;
          for (let i = 0; i < 4; i++) {
            const a = (i * Math.PI) / 2;
            ctx.beginPath();
            ctx.moveTo(cx + Math.cos(a) * (radius + 11), cy + Math.sin(a) * (radius + 11));
            ctx.lineTo(cx + Math.cos(a) * (radius + 18), cy + Math.sin(a) * (radius + 18));
            ctx.stroke();
          }

          ctx.fillStyle = rgba(accent, alpha);
          ctx.beginPath();
          ctx.arc(cx, cy, 1.5, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }
      }
      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseleave", onLeave);
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      style={{
        position: "fixed",
        top: 0,
        left: 0,
        width: 84,
        height: 84,
        pointerEvents: "none",
        zIndex: 90,
      }}
    />
  );
};
