/**
 * 挂载拖拽覆盖窗：文件片 ghost 跟随光标（窗口本身由主进程按物理像素居中钉
 * 在光标上，这里只管把 chip 画在窗口中央），armed 变红 + 销毁提示，松手在
 * 原地（窗口中心）播放爆炸。
 *
 * 窗口是 WS_EX_TRANSPARENT 全穿透工具窗，永远收不到指针事件 —— 一切状态
 * 来自主进程 mountDragPhase 推送；建窗瞬间的推送可能早于本页加载完成
 * （petStateSync 同因），首帧用 mountDragSync 请求主动补拉。
 */

import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { Electroview } from "electrobun/view";
import type { AppRPC } from "../../bun/rpc";
import type { MountDragPhasePayload } from "../../shared/island";
import { ExplosionEffect } from "../components/explosion-effect";

const phaseListeners = new Set<(payload: MountDragPhasePayload) => void>();

const rpc = Electroview.defineRPC<AppRPC>({
  maxRequestTime: 10_000,
  handlers: {
    requests: {},
    messages: {
      mountDragPhase: (payload) => {
        for (const fn of phaseListeners) fn(payload);
      },
    },
  },
});

const electrobun = new Electroview({ rpc });

if (!electrobun.rpc) {
  throw new Error("mount-drag: Electroview RPC unavailable");
}

function subscribePhase(fn: (payload: MountDragPhasePayload) => void): () => void {
  phaseListeners.add(fn);
  return () => phaseListeners.delete(fn);
}

function formatBytes(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = n;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 100 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

function MountDragApp() {
  const [payload, setPayload] = useState<MountDragPhasePayload | null>(null);

  useEffect(() => {
    const unsub = subscribePhase(setPayload);
    // 首帧兜底：主进程的推送若早于本页加载完成，靠请求补拉当前 phase。
    electrobun
      .rpc!.request.mountDragSync(undefined)
      .then((p) => {
        if (p) setPayload(p);
      })
      .catch(() => {});
    return unsub;
  }, []);

  if (!payload || payload.phase === "explode") {
    // 爆炸阶段：chip 消失，只留粒子动画（窗口中心，120px canvas）。
    return payload?.phase === "explode" ? <ExplosionEffect x={110} y={110} /> : null;
  }

  const armed = payload.phase === "armed";
  return (
    <div
      style={{
        position: "absolute",
        left: "50%",
        top: "50%",
        transform: "translate(-50%, -50%)",
        maxWidth: 200,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        gap: 6,
        pointerEvents: "none",
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 8,
          maxWidth: 200,
          padding: "8px 12px",
          borderRadius: 12,
          background: armed ? "rgba(60, 12, 12, 0.92)" : "rgba(16, 18, 24, 0.92)",
          border: `1px solid ${armed ? "rgba(239, 68, 68, 0.85)" : "rgba(255, 255, 255, 0.14)"}`,
          boxShadow: armed
            ? "0 6px 24px rgba(239, 68, 68, 0.35)"
            : "0 6px 24px rgba(0, 0, 0, 0.45)",
          color: "#fff",
          fontSize: 12,
          lineHeight: 1.3,
        }}
      >
        <span
          style={{
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
            fontWeight: 600,
          }}
        >
          {payload.name}
        </span>
        <span style={{ color: armed ? "#fca5a5" : "rgba(255,255,255,0.55)", flexShrink: 0 }}>
          {formatBytes(payload.size)}
        </span>
      </div>
      {armed && payload.hint && (
        <div
          style={{
            padding: "2px 8px",
            borderRadius: 8,
            background: "rgba(239, 68, 68, 0.16)",
            color: "#ef4444",
            fontSize: 11,
            fontWeight: 600,
          }}
        >
          {payload.hint}
        </div>
      )}
    </div>
  );
}

const rootEl = document.getElementById("root");
if (!rootEl) throw new Error("mount-drag: #root missing");

createRoot(rootEl).render(<MountDragApp />);
