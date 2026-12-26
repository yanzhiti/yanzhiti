/**
 * 爆炸粒子效果组件。
 *
 * 岛上挂载文件项被长按拖出销毁时，在松手位置播放粒子爆炸动画。
 * Canvas 渲染 + requestAnimationFrame，800ms 后自动清理。
 */

import { useEffect, useRef } from "react";

export type ExplosionEffectProps = {
  x: number;
  y: number;
  onDone?: () => void;
};

type Particle = {
  x: number;
  y: number;
  vx: number;
  vy: number;
  life: number;
  maxLife: number;
  size: number;
  color: string;
};

const COLORS = ["#ff6b6b", "#ffd93d", "#6bcb77", "#4d96ff", "#ff8c42"] as const;
const PARTICLE_COUNT = 24;
const DURATION_MS = 800;

export function ExplosionEffect({ x, y, onDone }: ExplosionEffectProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rafRef = useRef<number>(0);
  const startTimeRef = useRef<number>(0);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = window.devicePixelRatio || 1;
    const size = 120;
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    canvas.style.width = `${size}px`;
    canvas.style.height = `${size}px`;
    ctx.scale(dpr, dpr);

    const particles: Particle[] = [];
    for (let i = 0; i < PARTICLE_COUNT; i++) {
      const angle = (Math.PI * 2 * i) / PARTICLE_COUNT + Math.random() * 0.3;
      const speed = 1.5 + Math.random() * 2.5;
      const maxLife = DURATION_MS * (0.6 + Math.random() * 0.4);
      particles.push({
        x: size / 2,
        y: size / 2,
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed,
        life: 0,
        maxLife,
        size: 2 + Math.random() * 3,
        color: COLORS[Math.floor(Math.random() * COLORS.length)] ?? COLORS[0] ?? "#ff6b6b",
      });
    }

    startTimeRef.current = performance.now();

    const animate = (now: number) => {
      const elapsed = now - startTimeRef.current;
      if (elapsed >= DURATION_MS) {
        onDone?.();
        return;
      }

      ctx.clearRect(0, 0, size, size);

      for (const p of particles) {
        p.life += 16;
        if (p.life >= p.maxLife) continue;
        const t = p.life / p.maxLife;
        const alpha = 1 - t;
        p.x += p.vx;
        p.y += p.vy;
        p.vy += 0.08;
        p.vx *= 0.98;

        ctx.globalAlpha = alpha;
        ctx.fillStyle = p.color;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.size * (1 - t * 0.5), 0, Math.PI * 2);
        ctx.fill();
      }

      ctx.globalAlpha = 1;
      rafRef.current = requestAnimationFrame(animate);
    };

    rafRef.current = requestAnimationFrame(animate);

    return () => {
      cancelAnimationFrame(rafRef.current);
    };
  }, [onDone]);

  return (
    <canvas
      ref={canvasRef}
      style={{
        position: "fixed",
        left: `${x - 60}px`,
        top: `${y - 60}px`,
        pointerEvents: "none",
        zIndex: "var(--z-celebration)",
      }}
    />
  );
}
