import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { useT } from "@stores/ui-lang";

/**
 * 会话左侧「用户消息定位轨道」（WorkBuddy 同款）。
 *
 * 用户每发过一条消息，轨道上就有一个空心圆刻度，紧凑等间距排布、垂直居中；
 * 正在浏览到的那条刻度实心放大；点击平滑滚到该消息并短暂高亮。
 *
 * 布局约束：rail 必须放在滚动容器**外面**（absolute 定位于 relative 包裹层）——
 * 放进滚动容器会随内容一起滚走，就失去了"固定导航"的意义。
 * Agent 会话（thread-frame）与 Voice 通话记录共用本组件。
 *
 * 落点必须在真实地形上量：跳转前先把 content-visibility:auto 的离屏工具组
 * （40px 估算占位）强制成真实高度，settle 校正前还原 —— 否则飞行途中地形
 * 收缩，目标消息会被视口顶部截断（点圆点后"消息没完整显示"的根源）。
 */

/** 单条刻度按钮的高度（与 CSS .msg-rail-btn 保持一致，按 --ui-scale 缩放前） */
const RAIL_BTN_H = 16;
/** 刻度间距：默认 6px（WorkBuddy 同款紧凑排布），刻度多时压缩到最小 2px */
const RAIL_GAP_MAX = 6;
const RAIL_GAP_MIN = 2;
/** 高亮持续时长（ms） */
const FLASH_MS = 1200;
/**
 * 落点校正时机：必须晚于 useSmartFollow 的 smooth 守卫窗口（1500ms）——
 * 长距离飞行动画能飞满整个守卫窗口，校正落进窗口内会被还在飞的动画覆盖回去，
 * 表现就是"点了圆点、目标消息被视口顶部截断"。
 */
const SETTLE_MS = 1600;
/** 落点：消息顶距视口顶的呼吸距离（px）。顶栏让位距离由 jumpClearance 实测叠加 */
const JUMP_VIEW_MARGIN = 12;
/** 悬停浮窗预览的最大字符数（用户要求 20 字左右） */
const TIP_MAX_CHARS = 20;

export interface RailTarget {
  el: HTMLElement;
  /** 元素相对滚动内容顶部的偏移（含已滚过的部分） */
  top: number;
}

/**
 * 收集滚动容器里的用户消息（[data-role="user"]）并算出内容偏移。
 * 用 getBoundingClientRect 差值而不是 offsetTop —— 消息元素的 offsetParent
 * 不一定是滚动容器（中间隔了居中的内容列），差值法对任何嵌套都成立。
 */
export function collectUserTargets(scrollEl: HTMLElement): RailTarget[] {
  const base = scrollEl.getBoundingClientRect().top;
  return Array.from(scrollEl.querySelectorAll<HTMLElement>('[data-role="user"]')).map((el) => ({
    el,
    top: el.getBoundingClientRect().top - base + scrollEl.scrollTop,
  }));
}

/**
 * 跳转落点应让出的顶栏高度（px，实测含 --ui-scale 缩放）。
 *
 * 顶栏（.pi-topbar）是 absolute 悬浮层，直接压在会话区上沿 —— 滚动容器一直延伸到
 * 视口最顶端。落点若只留 JUMP_VIEW_MARGIN，消息上半截正好落进顶栏覆盖区，被盖住
 * （点圆点后"消息被挡住一半"）。Agent 会话里量到的是真实顶栏高度；没有悬浮顶栏
 * 的容器（Voice 通话记录）返回 0，落点行为与旧版一致。
 */
export function jumpClearance(scrollEl: HTMLElement): number {
  const topbar = scrollEl.closest(".pi-main")?.querySelector(".pi-topbar");
  if (!topbar) return 0;
  return Math.round(topbar.getBoundingClientRect().height);
}

/**
 * 悬停浮窗文案：剔除元信息（.msg-meta 的时间 / 模型 chip、<time>），取剩余纯文本、
 * 折叠空白、截断到 TIP_MAX_CHARS。纯函数便于单测。
 */
export function railTipText(el: HTMLElement): string {
  const clone = el.cloneNode(true) as HTMLElement;
  clone.querySelectorAll(".msg-meta, time").forEach((node) => node.remove());
  const text = (clone.textContent ?? "").replace(/\s+/g, " ").trim();
  return text.length > TIP_MAX_CHARS ? `${text.slice(0, TIP_MAX_CHARS)}…` : text;
}

/**
 * 刻度的纵向位置（紧凑等间距排布，纯函数便于单测）：
 * 一组刻度在轨道里垂直居中，间距默认 RAIL_GAP_MAX；刻度多到放不下时
 * 间距压缩（不低于 RAIL_GAP_MIN），超出部分宁可溢出也不挤成糊。
 * 返回的是按钮**中心点**的 px 坐标（调用方用 translateY(-50%) 对齐）。
 */
export function computeEvenPositions(
  count: number,
  railH: number,
  btnH: number,
  gapMax: number,
  gapMin: number,
): number[] {
  if (count <= 0) return [];
  if (count === 1) return [railH / 2];
  const pitch = Math.max(gapMin + btnH, Math.min(gapMax + btnH, (railH - btnH) / (count - 1)));
  const total = pitch * (count - 1);
  const start = (railH - total) / 2;
  return Array.from({ length: count }, (_, i) => Math.round((start + i * pitch) * 100) / 100);
}

/**
 * 当前浏览位置对应的刻度序号：以视口顶部为锚（容差 anchorPx，默认 64px），
 * 取「起点在 scrollTop + anchorPx 以上」的最近一条用户消息。
 *
 * 为什么不用"视口上部 40%"：跳转落点把目标消息顶对齐到视口顶部后，40% 线会把
 * 排在它后面、但正文也在前 40% 视口里的消息判成当前 —— 黑点跑到别的刻度上，
 * 不再是用户刚点的那颗。贴顶锚定则保证"跳到哪条，哪条就是当前"。
 * （贴底读最后一条长回答时，该消息已在视口顶上方，规则同样命中它。）
 */
export function activeRailIndex(tops: number[], scrollTop: number, anchorPx = 64): number {
  const line = scrollTop + anchorPx;
  let idx = 0;
  for (let i = 0; i < tops.length; i++) {
    if (tops[i]! <= line) idx = i;
    else break;
  }
  return idx;
}

export function MessageRail({
  scrollRef,
  scrollToOffset,
}: {
  scrollRef: React.RefObject<HTMLElement | null>;
  /** 受 smart-follow 守卫保护的平滑跳转（agent / voice 从 useSmartFollow 传入） */
  scrollToOffset?: (top: number) => void;
}) {
  const t = useT();
  const railRef = useRef<HTMLDivElement | null>(null);
  const flashTimerRef = useRef<number | null>(null);
  /** 点击后的一小段守卫期：平滑飞行途中不刷新当前刻度（否则黑点沿途中逐颗跳，像"按顺序跳"） */
  const clickGuardUntilRef = useRef(0);
  /** 落点校正：飞行结束后重测目标位置补一次精确落点；期间用户插过手就不打扰 */
  const settleTimerRef = useRef<number | null>(null);
  const intentCleanupRef = useRef<(() => void) | null>(null);
  const jumpIntentRef = useRef(false);
  /** 远跳两帧校正用的 rAF（重复点击 / 卸载时取消） */
  const hopRafsRef = useRef(new Set<number>());
  /**
   * 落点测量期间被强制成真实渲染的离屏工具组。`.tool-group` 是
   * content-visibility:auto + 40px 估算占位：目标偏移按"假地形"量，平滑飞行
   * 途中占位逐个变成真实高度，落点必然偏（目标消息被视口顶部截断）。
   * 点击时先强制真实高度、量完再跳，settle 校正前还原（渲染过的组有
   * contain-intrinsic-size:auto 的记忆尺寸，还原后地形不变）。
   */
  const forcedGroupsRef = useRef<HTMLElement[] | null>(null);
  /** 上次布局签名：内容偏移 / 内容高度 / 轨道高度都没变就不重算，避免 setState 回环 */
  const layoutSigRef = useRef("");
  const [count, setCount] = useState(0);
  /** 每个刻度中心的 px 坐标（小地图映射 + 防重叠），长度恒等于 count */
  const [positions, setPositions] = useState<number[]>([]);
  const [active, setActive] = useState(0);
  /** 轨道尺寸变化信号：触发重渲染让 layout effect 重算位置 */
  const [, setRailTick] = useState(0);

  // 父组件在消息增删 / 流式更新时必然重渲染，所以这里不带依赖数组：
  // 每次渲染后重测一遍（列表很小，代价可忽略），签名没变时 setState 自行 bail out，
  // 不会形成无限更新链 —— 无头环境拿不到 DOM，也不能在渲染期 querySelectorAll。
  // 顺手把悬停浮窗的预览文案同步进去（React 渲染期拿不到 DOM 收集结果，只能命令式喂）。
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => {
    const scrollEl = scrollRef.current;
    const rail = railRef.current;
    if (!scrollEl) return;
    const targets = collectUserTargets(scrollEl);
    setCount(targets.length);
    const railH = rail?.getBoundingClientRect().height || 0;
    const sig = `${targets.length}|${Math.round(railH)}`;
    if (sig !== layoutSigRef.current) {
      layoutSigRef.current = sig;
      setPositions(computeEvenPositions(targets.length, railH, RAIL_BTN_H, RAIL_GAP_MAX, RAIL_GAP_MIN));
    }
    const btns = rail?.querySelectorAll<HTMLElement>(".msg-rail-btn");
    targets.forEach((target, i) => {
      const tip = btns?.[i]?.querySelector<HTMLElement>(".msg-rail-tip");
      if (tip) tip.textContent = railTipText(target.el);
    });
  });

  // 轨道高度随窗口 / 面板缩放变化时重算位置（消息没变也需要重排）
  useEffect(() => {
    const rail = railRef.current;
    if (!rail || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      const railH = rail.getBoundingClientRect().height;
      const sig = `rail|${Math.round(railH)}`;
      if (sig === layoutSigRef.current) return;
      // 置空签名让下面的渲染后重测逻辑接手（tops 要从滚动容器现取）
      layoutSigRef.current = "";
      setRailTick((n) => n + 1);
    });
    ro.observe(rail);
    return () => ro.disconnect();
  }, []);

  // 滚动时切换当前刻度（rAF 节流；每帧重算偏移，流式增高后数值也不会过期）。
  useEffect(() => {
    const scrollEl = scrollRef.current;
    if (!scrollEl) return;
    let raf = 0;
    const onScroll = () => {
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        // 点击跳转的飞行途中冻结当前刻度：黑点直达目标，不沿途逐颗跳
        if (Date.now() < clickGuardUntilRef.current) return;
        const tops = collectUserTargets(scrollEl).map((target) => target.top);
        if (tops.length === 0) return;
        // 锚点跟着落点走：跳转把消息顶停在"顶栏高 + 12 + 6"处，锚点必须比它大，
        // 否则缩放放大（顶栏 >64px）时刚点中的刻度会被前一颗抢走
        const anchor = Math.max(64, jumpClearance(scrollEl) + JUMP_VIEW_MARGIN + 6);
        setActive(activeRailIndex(tops, scrollEl.scrollTop, anchor));
      });
    };
    scrollEl.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      scrollEl.removeEventListener("scroll", onScroll);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [scrollRef]);

  useEffect(() => {
    // 这两个 ref 存的是"最新清理句柄 / rAF 集合"而非 DOM 节点，卸载时取 .current
    // 正是想要的最新值 —— 下面两条 eslint 建议是误报，照抄反而会拿到挂载时的旧值。
    // eslint-disable-next-line react-hooks/exhaustive-deps
    const rafs = hopRafsRef.current;
    return () => {
      if (flashTimerRef.current != null) clearTimeout(flashTimerRef.current);
      if (settleTimerRef.current != null) clearTimeout(settleTimerRef.current);
      // eslint-disable-next-line react-hooks/exhaustive-deps
      intentCleanupRef.current?.();
      // 卸载时别把强制渲染留在 DOM 上（restoreForcedGroups 是 useCallback([])，恒等）
      restoreForcedGroups();
      for (const raf of rafs) cancelAnimationFrame(raf);
      rafs.clear();
    };
  }, []);

  /** 还原强制渲染（引用 chip 双击跳转同款解法，见 composer.tsx 的 locateQuoteSource） */
  const restoreForcedGroups = useCallback(() => {
    const groups = forcedGroupsRef.current;
    forcedGroupsRef.current = null;
    if (!groups) return;
    for (const g of groups) g.style.contentVisibility = "";
  }, []);

  /** 把会话里所有离屏工具组强制成真实高度，返回是否强制过（真实渲染很便宜：折叠行） */
  const revealRealTerrain = useCallback((scrollEl: HTMLElement) => {
    const groups = scrollEl.querySelectorAll<HTMLElement>(".tool-group");
    if (groups.length === 0) return;
    const forced: HTMLElement[] = [];
    for (const g of groups) {
      if (g.style.contentVisibility === "visible") continue;
      g.style.contentVisibility = "visible";
      forced.push(g);
    }
    if (forced.length > 0) forcedGroupsRef.current = forced;
  }, []);

  const jump = useCallback(
    (index: number) => {
      const scrollEl = scrollRef.current;
      if (!scrollEl) return;
      // 上一次跳转还没走到 settle 就被这次点击打断：先还原上次的强制渲染，
      // 再按当前地形重新强制（下面 revealRealTerrain）。
      restoreForcedGroups();
      let targets = collectUserTargets(scrollEl);
      if (!targets[index]) return;
      // 落点必须在真实地形上量：先把 content-visibility:auto 的离屏工具组
      // 渲染成真实高度，再重测（否则 40px 估算占位会让飞行落偏，目标消息
      // 被视口顶部截断）。
      revealRealTerrain(scrollEl);
      if (forcedGroupsRef.current) targets = collectUserTargets(scrollEl);
      const target = targets[index];
      if (!target) {
        restoreForcedGroups();
        return;
      }
      // 消息顶对齐"顶栏下沿"，再留一点呼吸距离（顶栏是悬浮层，压在视口上沿，
      // 只留呼吸距离会让消息上半截被盖住）
      const clearance = jumpClearance(scrollEl) + JUMP_VIEW_MARGIN;
      const want = Math.max(target.top - clearance, 0);
      // 远跳（> 2 屏）：地形已强制成真实高度，但沿途的图片等懒加载资源仍是
      // 未加载尺寸，先瞬移到目标处触发加载，两帧后按实测位置平滑走完最后一跳。
      // 近跳地形已渲染，直接 smooth。
      const dist = Math.abs(want - scrollEl.scrollTop);
      if (dist > scrollEl.clientHeight * 2) {
        scrollEl.scrollTop = Math.max(want - scrollEl.clientHeight / 2, 0);
        const raf = requestAnimationFrame(() =>
          requestAnimationFrame(() => {
            hopRafsRef.current.delete(raf);
            const el2 = scrollRef.current;
            if (!el2) return;
            const t2 = collectUserTargets(el2)[index];
            if (!t2) return;
            const want2 = Math.max(t2.top - clearance, 0);
            if (scrollToOffset) scrollToOffset(want2);
            else el2.scrollTo({ top: want2, behavior: "smooth" });
          }),
        );
        hopRafsRef.current.add(raf);
      } else if (scrollToOffset) {
        scrollToOffset(want);
      } else {
        scrollEl.scrollTo({ top: want, behavior: "smooth" });
      }
      setActive(index);
      // 高亮：先清旧的再强制 reflow，连续点击同一刻度也能重放动画。
      scrollEl.querySelectorAll(".msg-rail-flash").forEach((el) => el.classList.remove("msg-rail-flash"));
      void target.el.offsetWidth;
      target.el.classList.add("msg-rail-flash");
      clickGuardUntilRef.current = Date.now() + FLASH_MS;
      // 落点校正：点击那一刻量的偏移，飞到之后可能已经过期（截图/图片加载、
      // markdown 重排都会让上方内容增高，把目标消息顶出视口）。飞完重测一次，
      // 没到位就补；用户中途滚过 / 点过就不打扰。
      if (settleTimerRef.current != null) clearTimeout(settleTimerRef.current);
      intentCleanupRef.current?.();
      jumpIntentRef.current = false;
      const onIntent = () => {
        jumpIntentRef.current = true;
      };
      scrollEl.addEventListener("wheel", onIntent, { passive: true });
      scrollEl.addEventListener("touchmove", onIntent, { passive: true });
      scrollEl.addEventListener("pointerdown", onIntent);
      window.addEventListener("keydown", onIntent);
      intentCleanupRef.current = () => {
        scrollEl.removeEventListener("wheel", onIntent);
        scrollEl.removeEventListener("touchmove", onIntent);
        scrollEl.removeEventListener("pointerdown", onIntent);
        window.removeEventListener("keydown", onIntent);
      };
      settleTimerRef.current = window.setTimeout(() => {
        settleTimerRef.current = null;
        intentCleanupRef.current?.();
        intentCleanupRef.current = null;
        // 先还原估算占位再校正：飞行途中所有组都渲染过，contain-intrinsic-size:auto
        // 已记住真实高度，还原后地形不变；但必须在还原后的最终地形上量落点。
        restoreForcedGroups();
        const el = scrollRef.current;
        if (!el || jumpIntentRef.current) return;
        const landed = collectUserTargets(el)[index];
        if (!landed) return;
        const want = Math.max(landed.top - jumpClearance(el) - JUMP_VIEW_MARGIN, 0);
        // behavior:"auto" 会中止可能还没飞完的 smooth 动画再落点；直接写 scrollTop
        // 在长距离飞行（>SETTLE_MS）中会被在飞的动画覆盖回去。
        if (Math.abs(el.scrollTop - want) > 2) el.scrollTo({ top: want, behavior: "auto" });
      }, SETTLE_MS);
      if (flashTimerRef.current != null) clearTimeout(flashTimerRef.current);
      flashTimerRef.current = window.setTimeout(() => {
        target.el.classList.remove("msg-rail-flash");
        flashTimerRef.current = null;
      }, FLASH_MS);
    },
    [scrollRef, scrollToOffset, restoreForcedGroups, revealRealTerrain],
  );

  // 只有 1 条用户消息也显示：这个点的意义就是快速定位，一条同样有用
  if (count < 1 || positions.length !== count) return null;
  return (
    <div ref={railRef} className="msg-rail" role="group" aria-label={t("agent.messageRail.label")}>
      {positions.map((top, i) => (
        <button
          key={i}
          type="button"
          className={`msg-rail-btn${i === active ? " active" : ""}`}
          style={{ top: `${top}px` }}
          aria-label={t("agent.messageRail.jump", { n: String(i + 1) })}
          aria-current={i === active ? "true" : undefined}
          onClick={() => jump(i)}
        >
          <span className="msg-rail-tick" aria-hidden />
          {/* 悬停浮窗：文案由 layout effect 从对应消息 DOM 命令式写入 */}
          <span className="msg-rail-tip" aria-hidden />
        </button>
      ))}
    </div>
  );
}
