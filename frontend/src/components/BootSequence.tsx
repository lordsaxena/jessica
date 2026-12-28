"use client";

import { useEffect, useRef, useState } from "react";

const END = 16; // seconds
const TAU = Math.PI * 2;
const clamp = (v: number) => Math.max(0, Math.min(1, v));
// fades a scene in at `a` and out at `b`
const win = (t: number, a: number, b: number) => clamp((t - a) / 0.5) * clamp((b - t) / 0.5);
const blue = (a: number, l = 60) => `hsla(192,100%,${l}%,${a})`;
const gold = (a: number) => `hsla(40,100%,58%,${a})`;
const LOG = [
  "MAIN POWER ........ ONLINE",
  "ARC REACTOR ....... STABLE",
  "NEURAL CORE ....... LINKED",
  "VOICE INTERFACE ... READY",
  "HUD CALIBRATION ... COMPLETE",
  "ALL SYSTEMS ....... NOMINAL",
];

export default function BootSequence() {
  const ref = useRef<HTMLCanvasElement>(null);
  const [done, setDone] = useState(false);

  useEffect(() => {
    const c = ref.current;
    const g = c?.getContext("2d");
    if (!c || !g || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setDone(true);
      return;
    }
    let w = 0, h = 0, raf = 0, start = 0;
    const resize = () => {
      const d = Math.min(window.devicePixelRatio, 2);
      w = window.innerWidth;
      h = window.innerHeight;
      c.width = w * d;
      c.height = h * d;
      g.setTransform(d, 0, 0, d, 0, 0);
    };
    resize();

    const stars = Array.from({ length: 220 }, () => [Math.random(), Math.random(), Math.random()]);

    const arc = (x: number, y: number, r: number, from: number, len: number, width: number, alpha: number, l = 60) => {
      g.beginPath();
      g.arc(x, y, r, from, from + len);
      g.lineWidth = width;
      g.strokeStyle = blue(alpha, l);
      g.stroke();
    };
    const glow = (x: number, y: number, r: number, alpha: number) => {
      const f = g.createRadialGradient(x, y, 0, x, y, r);
      f.addColorStop(0, blue(alpha, 70));
      f.addColorStop(1, blue(0));
      g.fillStyle = f;
      g.fillRect(x - r, y - r, r * 2, r * 2);
    };
    const reactor = (x: number, y: number, r: number, t: number, a: number) => {
      glow(x, y, r * 2.2, 0.4 * a);
      arc(x, y, r * 1.2, 0, TAU, 2, 0.6 * a);
      arc(x, y, r * 1.3, t, 1.2, 4, a);
      for (let i = 0; i < 10; i++) {
        const at = (i / 10) * TAU + t * 0.25;
        arc(x, y, r * 0.86, at, 0.46, r * 0.26, 0.75 * a, 68);
        for (let k = 0; k < 4; k++) {
          g.beginPath();
          g.arc(x, y, r * 0.86, at + 0.08 + k * 0.09, at + 0.11 + k * 0.09);
          g.lineWidth = r * 0.3;
          g.strokeStyle = gold(0.8 * a);
          g.stroke();
        }
      }
      arc(x, y, r * 0.6, 0, TAU, r * 0.04, a, 85);
      for (const [size, width] of [[0.5, 0.07], [0.27, 0.03]]) {
        g.beginPath();
        for (let i = 0; i < 3; i++) {
          const at = Math.PI / 2 + (i * TAU) / 3;
          g.lineTo(x + Math.cos(at) * r * size, y + Math.sin(at) * r * size);
        }
        g.closePath();
        g.lineWidth = r * width;
        g.strokeStyle = blue(a, 88);
        g.stroke();
      }
      glow(x, y, r * 0.45, a * (0.7 + 0.2 * Math.sin(t * 6)));
    };

    // corner frame, typed boot log, power gauges and altitude-style ticks
    const hud = (t: number) => {
      const a = clamp(t / 0.8), m = 18, wide = w > 760;
      const fs = wide ? 12 : 10;
      g.lineWidth = 2;
      g.strokeStyle = gold(0.7 * a);
      for (const [cx, cy, i, j] of [[m, m, 1, 1], [w - m, m, -1, 1], [w - m, h - m, -1, -1], [m, h - m, 1, -1]]) {
        g.beginPath();
        g.moveTo(cx + i * 60, cy);
        g.lineTo(cx + i * 14, cy);
        g.lineTo(cx, cy + j * 14);
        g.lineTo(cx, cy + j * 60);
        g.stroke();
      }
      g.font = `${fs}px 'JetBrains Mono', monospace`;
      g.textAlign = "left";
      g.fillStyle = gold(a);
      g.fillText("J.E.S.S.I.C.A  //  MARK I BOOT", m + 16, m + 24);
      LOG.forEach((line, i) => {
        const chars = Math.floor((t - 1 - i * 2) * 40);
        if (chars > 0) {
          g.fillStyle = blue(0.85 * a, 72);
          g.fillText(line.slice(0, chars), m + 16, h - m - 20 - (LOG.length - 1 - i) * (fs + 5));
        }
      });
      const power = clamp(t / (END - 2));
      g.textAlign = "right";
      g.fillStyle = gold(a);
      g.fillText(`POWER ${Math.round(power * 100)}%`, w - m - 16, m + 24);
      for (let i = 0; i < 20; i++) {
        g.fillStyle = i / 20 < power ? blue(0.9 * a) : blue(0.15 * a);
        g.fillRect(w - m - 176 + i * 8, m + 34, 5, 10);
      }
      if (!wide) return;
      for (let i = 0; i < 25; i++) {
        const ty = h * 0.25 + ((i * 18 + t * 30) % (h * 0.5));
        g.fillStyle = blue(0.5 * a);
        g.fillRect(m + 4, ty, i % 5 ? 8 : 18, 1);
        g.fillRect(w - m - (i % 5 ? 12 : 22), ty, i % 5 ? 8 : 18, 1);
      }
    };

    const draw = (now: number) => {
      start ||= now;
      const t = (now - start) / 1000;
      if (t >= END) return setDone(true);
      const x = w / 2, y = h / 2, u = Math.min(w, h);

      g.globalCompositeOperation = "source-over";
      g.fillStyle = "#01060f";
      g.fillRect(0, 0, w, h);
      g.globalCompositeOperation = "lighter";
      glow(x, y, u * 0.8, 0.12);
      for (const [sx, sy, sz] of stars) {
        g.fillStyle = blue(sz * clamp((t - 7) / 1), 75);
        g.fillRect((sx * w + t * sz * 8) % w, sy * h, 1.5, 1.5);
      }

      // 1. target lock: pulsing corner brackets around an iris
      let a = win(t, 0.2, 4.4);
      if (a) {
        const s = u * (0.09 + 0.012 * Math.sin(t * 4));
        g.lineWidth = 4;
        g.strokeStyle = blue(a);
        for (const [i, j] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
          g.beginPath();
          g.moveTo(x + i * s, y + j * s * 0.6);
          g.lineTo(x + i * s, y + j * s);
          g.lineTo(x + i * s * 0.6, y + j * s);
          g.stroke();
        }
        for (let i = 1; i <= 3; i++) arc(x, y, u * 0.02 * i, t * (i % 2 ? 2 : -2), 3.8, 3, a);
        glow(x, y, u * 0.07, 0.6 * a);
        for (let i = 0; i < 6; i++) arc(x, y, u * 0.17, (i * TAU) / 6 + t * 0.5, 0.7, 2, a * 0.7);
        g.fillStyle = gold(a);
        g.textAlign = "center";
        g.font = "12px 'JetBrains Mono', monospace";
        g.fillText(t < 2.6 ? "SCANNING USER" : "IDENTITY CONFIRMED", x, y + u * 0.23);
      }

      // 2. warp tunnel: streaks and segmented HUD rings
      a = win(t, 4, 8.2);
      if (a) {
        for (let i = 0; i < 130; i++) {
          const ang = i * 2.399, p = (t * 0.9 + (i * 0.618) % 1) % 1;
          const r1 = u * 0.08 + p * p * Math.max(w, h) * 0.7, r2 = r1 + p * u * 0.22;
          g.beginPath();
          g.moveTo(x + Math.cos(ang) * r1, y + Math.sin(ang) * r1);
          g.lineTo(x + Math.cos(ang) * r2, y + Math.sin(ang) * r2);
          g.lineWidth = 1 + p * 2;
          g.strokeStyle = blue(a * p, 70);
          g.stroke();
        }
        const grow = 0.6 + clamp((t - 4) / 3) * 0.5;
        for (let i = 1; i <= 7; i++)
          for (let k = 0; k < 3; k++)
            if (i === 3 || i === 6) {
              g.beginPath();
              g.arc(x, y, u * 0.045 * i * grow + 7, -t * 1.5 + (k * TAU) / 3, -t * 1.5 + (k * TAU) / 3 + 0.35);
              g.lineWidth = 5;
              g.strokeStyle = gold(a);
              g.stroke();
            } else arc(x, y, u * 0.045 * i * grow, t * (i % 2 ? 1 : -1.4) * (1 + i / 9) + (k * TAU) / 3, 0.6 + (i % 3) * 0.4, i % 3 ? 3 : 9, a * 0.8);
        glow(x, y, u * 0.1, 0.8 * a);
      }

      // 3. energy orb with a sweeping crescent (returns at the end)
      a = Math.max(win(t, 7.7, 10.2), win(t, 14.3, END));
      if (a) {
        const r = u * 0.14;
        glow(x, y, r * 2.4, 0.55 * a);
        for (let i = 0; i < 14; i++)
          arc(x + Math.cos(i * 2 + t) * r * 0.3, y + Math.sin(i * 3 - t) * r * 0.3, r * (0.2 + (i % 5) * 0.1), t * (1 + (i % 4)) + i, 1.8, 2, 0.5 * a, 75);
        arc(x, y, r, 0, TAU, 3, a);
        for (let i = 0; i < 8; i++) arc(x, y, r * 1.15, t * 4 + i * 0.22, 0.6, r * 0.03 * (i + 1), a * 0.3, 80);
      }

      // 4. reactor, front view
      a = win(t, 9.8, 11.2);
      if (a) reactor(x, y, u * 0.15, t, a);

      // 5. stacked coil that turns from side view to face the viewer
      a = win(t, 10.8, 12.8);
      if (a) {
        const side = 1 - clamp((t - 11.7) / 1);
        for (let i = 7; i >= 0; i--) {
          g.save();
          g.translate(x + (i - 3.5) * u * 0.065 * side, y);
          g.scale(1 - 0.65 * side, 1);
          arc(0, 0, u * 0.14, 0, TAU, u * 0.014, a * (i ? 0.55 : 1), 65);
          arc(0, 0, u * 0.1, t * 3 + i, 4.5, 3, a * 0.6);
          g.restore();
        }
        g.fillStyle = blue(a * side, 80);
        g.fillRect(x - u * 0.4, y - 1, u * 0.8, 2);
      }

      // 6. reactor with side wings and floor reflection
      a = win(t, 12.4, 14.8);
      if (a) {
        const r = u * 0.14, open = clamp((t - 12.6) / 0.8);
        for (const dir of [-1, 1])
          for (let i = 0; i < 4; i++) {
            const px = x + dir * (r * 1.4 + i * r * 0.75 * open), ph = r * (0.75 - i * 0.05);
            g.lineWidth = 2;
            g.strokeStyle = blue(a * open * 0.8);
            g.strokeRect(px - r * 0.25, y - ph / 2, r * 0.5, ph);
            g.fillStyle = blue(a * open * 0.15);
            g.fillRect(px - r * 0.25, y - ph / 2, r * 0.5, ph);
          }
        reactor(x, y, r, t, a);
        g.save();
        g.translate(x, y + r * 1.6);
        g.scale(1, 0.22);
        for (let i = 1; i <= 4; i++) arc(0, 0, r * 0.5 * i, t * (i % 2 ? 1 : -1), 5, 4, (a * 0.7) / i);
        g.restore();
      }

      hud(t);

      // name plate
      const n = Math.max(win(t, 9.8, 11.2), win(t, 12.6, END));
      if (n) {
        g.textAlign = "center";
        g.font = `bold ${Math.max(12, u * 0.028)}px 'JetBrains Mono', monospace`;
        g.fillStyle = blue(n, 85);
        g.fillText("J . E . S . S . I . C . A", x, y + u * 0.3);
      }

      c.style.opacity = String(clamp((END - t) / 0.8));
      raf = requestAnimationFrame(draw);
    };

    const skip = () => setDone(true);
    window.addEventListener("resize", resize);
    window.addEventListener("keydown", skip);
    raf = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", resize);
      window.removeEventListener("keydown", skip);
    };
  }, []);

  if (done) return null;
  return (
    <canvas
      ref={ref}
      onClick={() => setDone(true)}
      aria-label="Startup animation. Click or press any key to skip."
      style={{ position: "fixed", inset: 0, width: "100%", height: "100%", zIndex: 100, background: "#01060f", cursor: "pointer" }}
    />
  );
}