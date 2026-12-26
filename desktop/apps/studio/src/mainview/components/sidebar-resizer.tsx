import { useCallback, useEffect, useRef } from "react";

import { rpcClient } from "@lib/rpc";
import { cn } from "@lib/utils";

/**
 * 侧栏右缘的拖拽调宽手柄（可复用）。
 *
 * 按住横向拖动，把宽度实时写入根节点上的指定 CSS 变量；松手后通过
 * RPC `updateSettings` 持久化到应用的 SQLite 设置库，下次启动在挂载时恢复。
 * **不要用 localStorage**：本应用的 WebView2 环境会周期性清空 localStorage
 * （实测写入 3 秒后整个 storage 被抹成空数组），设置库才是可靠的存储。
 *
 * 用途：
 *   - 全局侧栏（ui/sidebar.tsx）：变量 `--sidebar-width-user`，设置键 UI_SIDEBAR_W_PX；
 *   - Agent 会话侧栏（agent-pi.css）：变量 `--pi-sidebar-w-user`，设置键 UI_AGENT_SIDEBAR_W_PX；
 *   - 应用内设置面板（各 Screen 的 340px aside，创作/系统工作区）：走文末 AppAsideResizer 便捷封装，
 *     变量 `--app-aside-w-user`，设置键 UI_APP_ASIDE_W_PX。
 *
 * 实现约束（都实测踩过）：
 *   - move / up 监听挂 window 而不是依赖 setPointerCapture：WebView2 下对
 *     合成 pointerId 调 setPointerCapture 会抛 NotFoundError，move 事件全丢；
 *   - 定位用内联 style：负值任意类（-right-[3px]）在 Tailwind v4 下有过不生成的坑；
 *   - 拖拽期间关闭宽度过渡动画（根节点 data-sidebar-resizing，见 index.css）。
 */
type Props = {
  /** 写到根节点的宽度 CSS 变量名（px 值）。 */
  cssVar: string;
  /** 持久化用的设置键（经 RPC updateSettings 写 SQLite）。 */
  settingKey: string;
  /** 宽度下限（px）。 */
  min?: number;
  /** 宽度上限（px）；省略时取视口的 45%，封顶 640。 */
  max?: number;
  /**
   * 宽度零点取定位父元素（即侧栏本体）的左缘，而不是视口 0。
   * 应用内设置面板左边还有一级/二级导航，指针 x 不等于面板宽度，必须减去面板左缘。
   * 要求本组件直接挂在带 position:relative 的侧栏元素里（offsetParent 即侧栏）。
   */
  originFromParent?: boolean;
  /**
   * 手柄右缘相对侧栏右缘的偏移，默认 -3（悬出 3px，方便贴边抓取）。
   * 侧栏自身是 overflow 容器（如 overflow-y-auto）时会横向裁剪悬出部分并可能
   * 顶出一条横向滚动条，这种场景要传 0 让手柄完全落在侧栏内。
   */
  rightOffset?: number;
};

export function SidebarResizer({
  cssVar,
  settingKey,
  min = 200,
  max,
  originFromParent,
  rightOffset = -3,
}: Props) {
  const clamp = useCallback(
    (x: number) =>
      Math.min(Math.max(x, min), max ?? Math.min(640, Math.round(window.innerWidth * 0.45))),
    [min, max],
  );

  // 挂载时恢复上次调好的宽度（设置库里存的是 px 字符串）。
  useEffect(() => {
    let cancelled = false;
    void rpcClient
      .getSettings(undefined)
      .then((res) => {
        if (cancelled) return;
        const saved = Number(res?.settings?.[settingKey]);
        const effectiveMax = max ?? Math.min(640, Math.round(window.innerWidth * 0.45));
        if (Number.isFinite(saved) && saved >= min && saved <= effectiveMax) {
          document.documentElement.style.setProperty(cssVar, `${Math.round(saved)}px`);
        }
      })
      .catch(() => {
        // 拿不到设置就保持默认宽度，不打断界面。
      });
    return () => {
      cancelled = true;
    };
  }, [cssVar, settingKey, min, max]);

  const dragging = useRef(false);
  // 宽度零点（视口 x）：按下时定格，move/up 期间侧栏自身宽度变化不影响换算。
  const originX = useRef(0);

  const onMove = useCallback(
    (e: PointerEvent) => {
      if (!dragging.current) return;
      document.documentElement.style.setProperty(
        cssVar,
        `${Math.round(clamp(e.clientX - originX.current))}px`,
      );
    },
    [clamp, cssVar],
  );

  const finish = useCallback(() => {
    if (!dragging.current) return;
    dragging.current = false;
    delete document.documentElement.dataset.sidebarResizing;
    window.removeEventListener("pointermove", onMove);
  }, [onMove]);

  const onUp = useCallback(
    (e: PointerEvent) => {
      if (!dragging.current) return;
      const w = Math.round(clamp(e.clientX - originX.current));
      document.documentElement.style.setProperty(cssVar, `${w}px`);
      // 持久化走设置库（localStorage 在本应用会被环境清掉，不可用）。
      void rpcClient.updateSettings({ settings: { [settingKey]: String(w) } }).catch(() => {
        // 写失败也只是下次启动不记忆宽度，不影响当前会话。
      });
      finish();
    },
    [clamp, cssVar, settingKey, finish],
  );

  const onPointerDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      e.preventDefault();
      dragging.current = true;
      // 侧栏不贴视口左缘时（应用内设置面板左边还有导航栏），指针 x 要减去侧栏左缘才是宽度。
      const parent = originFromParent ? (e.currentTarget.offsetParent as HTMLElement | null) : null;
      originX.current = parent ? parent.getBoundingClientRect().left : 0;
      // 拖拽期间：禁宽度过渡 + 禁文本选中（否则拖过列表会拉出一片蓝色选区）。
      document.documentElement.dataset.sidebarResizing = "1";
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp, { once: true });
      window.addEventListener("pointercancel", finish, { once: true });
    },
    [originFromParent, onMove, onUp, finish],
  );

  // 卸载兜底：拖到一半组件被切走（如路由跳转）时不留悬挂监听。
  useEffect(
    () => () => {
      window.removeEventListener("pointermove", onMove);
    },
    [onMove],
  );

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      title="拖动调整宽度"
      onPointerDown={onPointerDown}
      style={{ position: "absolute", top: 0, bottom: 0, right: rightOffset, width: 7 }}
      className="group z-20 cursor-col-resize touch-none select-none"
    >
      {/* 常态只有一条 2px 的透明分隔线，悬停 / 拖拽时点亮，视觉上与原生分隔条一致。 */}
      <div
        className={cn(
          "mx-auto h-full w-[2px] bg-transparent transition-colors duration-150",
          "group-hover:bg-foreground/25 group-active:bg-foreground/40",
        )}
      />
    </div>
  );
}

/**
 * 应用内设置面板（各 Screen 左侧 340px aside）的拖拽手柄便捷封装。
 *
 * 所有同款布局共享同一个宽度变量与设置键——在任意一页拖过的宽度，其余页面同步生效，
 * 与全局侧栏共享 `--sidebar-width-user` 的做法一致。两个固定参数的原因：
 *   - originFromParent：面板左边有一级/二级导航，宽度零点是面板左缘而非视口 0
 *     （要求 aside 带 relative，让手柄的 offsetParent 指向面板本体）；
 *   - rightOffset=0：面板自身 overflow-y-auto 会横向裁剪悬出部分并顶出横向滚动条。
 */
export function AppAsideResizer() {
  return (
    <SidebarResizer
      cssVar="--app-aside-w-user"
      settingKey="UI_APP_ASIDE_W_PX"
      min={280}
      originFromParent
      rightOffset={0}
    />
  );
}
