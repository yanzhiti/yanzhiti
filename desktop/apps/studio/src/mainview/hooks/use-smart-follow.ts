/**
 * 智能跟随滚动 Hook（Smart Follow / Sticky Scroll）
 *
 * 解决的问题：流式输出时容器贴底跟随，用户上翻看历史的瞬间被拽回底部。
 *
 * ── 旧实现为什么修不好这个 bug ──
 * 旧版只按「距底部 80px 内算贴底」判断，用户滚轮上翻的意图根本不感知；
 * 更要命的是程序自己的 `scrollTop = scrollHeight` 也会触发 scroll 事件，
 * 该事件把 isAtBottom 重新置 true，于是下一个 token 到来时 onNewContent
 * 读到的还是 true，瞬间把用户拽回底部（React state 异步 + effect 闭包
 * 让这个旧值又多活了一个渲染周期）。另外旧版的挂监听 effect 依赖数组
 * 写死，条件渲染的容器（如「思考」折叠块展开）晚一个渲染才出现时监听
 * 永远挂不上 —— 展开后在里面滚轮上翻完全不生效。
 *
 * ── 行业方案调研（2026-10）──
 * - ChatGPT / Claude / Cursor / Perplexity：贴底才跟随，上翻即锁，出现
 *   「跳到底部」浮钮（setproduct：距底部 100px 内才自动滚；aiuxplayground：
 *   跳转控件要带未读计数，别只画个箭头）。
 * - use-stick-to-bottom（stackblitz-labs，AI 聊天场景事实标准）：
 *   · ignoreScrollToTop —— 程序写入滚动位置后记录实际落点，随后的 scroll
 *     事件落点一致即"自己人"，不当作用户逃逸（零 debounce，事件不丢）；
 *   · 滚轮事件比 scroll 事件更快感知上翻；选中文字期间暂停跟随；
 *   · ResizeObserver 感知内容增删（含缩小），不依赖 Safari 没有的
 *     overflow-anchor；速度弹簧动画替代定时 ease。
 * - react-virtuoso：atBottomStateChange + followOutput，官方示例即
 *   "贴底才 follow，离开显示 Bottom 按钮"。
 *
 * ── 本实现（取各家交集 + 补齐全部场景）──
 * 1. 意图事件立即松手：滚轮上翻 / 触摸上滑 / PageUp·Home·ArrowUp / 拖滚动条
 *    （含指针拖拽兜底）—— 不等 scroll 事件，不看滚了多远；
 * 2. 程序滚动守卫：写入后记录实际 scrollTop 落点，随后的 scroll 事件落点
 *    一致即自己人（use-stick-to-bottom 同款思路）；
 * 3. 单一阈值 + 方向判定：≤ threshold 才重新粘上，且只在视口向下/静止时粘
 *    （上翻途中的 scroll 事件不粘，杜绝"上翻一点又被拽回"）；
 * 4. smooth 飞行期间位置判定暂停（动画中途必然远离底部），但滚轮/触摸/按键
 *    可随时打断；飞完补一次贴底（目标高度可能已过期）；
 * 5. 选中文字期间不抢滚动，选完自动补滚（别把正在复制的文本拽走）；
 * 6. ResizeObserver 自动贴底：图片/代码块/markdown 重排、窗口与面板缩放都
 *    不漏（contentRef 挂内容包裹层；没挂则兜底 firstElementChild，且会在
 *    条件渲染换子元素时自动改观察目标）；
 * 7. 未读计数按 unreadCoalesceMs 合流：流式 token 每秒几十条也不会把角标炸成 999；
 * 8. 未贴底时把 overflow-anchor 交还浏览器：上方内容变化不会把阅读位置跳跑；
 * 9. 全部状态走 ref（单一事实源），state 只做渲染镜像 —— 消除旧版 onNewContent
 *    读 stale state 的竞态；挂监听不用依赖数组，条件渲染晚到的容器也能挂上。
 */

import { useCallback, useEffect, useRef, useState } from "react";

export interface SmartFollowOptions {
  /**
   * 贴底判定带宽（px）：距底部 ≤ 该值才重新粘上。
   * 旧版默认 80 且不分辨滚动方向 —— 用户上翻 60px 会被当成"还在贴底区间"
   * 径直拽回。现在配合方向判定，64px 只对"向下滚回底部"生效。
   */
  threshold?: number;
  /** 是否启用跟随（外部可关闭），默认 true */
  enabled?: boolean;
  /** 未读计数合流窗口（ms）：窗口内多次新内容只计 1 条，默认 600 */
  unreadCoalesceMs?: number;
}

export interface SmartFollowResult {
  /** 滚动容器 ref */
  scrollRef: React.RefObject<HTMLDivElement | null>;
  /**
   * 内容包裹层 ref（可选）。挂上后由 ResizeObserver 自动感知内容高度变化，
   * 流式之外的重排（图片加载、代码块渲染、窗口缩放）也能自动贴底；
   * 不挂则兜底用容器的第一个子元素。
   */
  contentRef: React.RefObject<HTMLDivElement | null>;
  /** 是否贴底跟随中（渲染态：浮钮显隐 / 未读清零都看它） */
  isAtBottom: boolean;
  /** 离开期间到达的新内容"波数"（按 unreadCoalesceMs 合流） */
  unreadCount: number;
  /** 平滑回到底部（用户点浮钮；尊重 prefers-reduced-motion） */
  scrollToBottom: () => void;
  /**
   * 平滑滚到指定内容偏移（消息定位轨道等外部跳转用）。
   * 与直接 el.scrollTo 的区别：飞行注册进本 hook 的守卫 —— 流式 token 不会中途
   * 把视口拽回底部，落点也不被当成用户逃逸；同时视为阅读意图，松开跟随。
   */
  scrollToOffset: (top: number) => void;
  /** 瞬间贴底并重新粘上（发送消息等明确意图） */
  stickToBottom: () => void;
  /** 新内容到来时调用；内部按意图 / 位置决定是否跟随 */
  onNewContent: () => void;
}

const DEFAULT_THRESHOLD = 64;
const DEFAULT_UNREAD_COALESCE_MS = 600;
/** 程序滚动落点匹配容差（亚像素 / 页面缩放场景） */
const PROGRAMMATIC_TOLERANCE = 2;
/** smooth 飞行守卫窗口：期间位置类松手暂停，意图类松手立即生效 */
const SMOOTH_GUARD_MS = 1500;
/** 意图事件新鲜期：该窗口内的 scroll 事件才允许位置类松手 */
const INTENT_FRESH_MS = 400;
/** 指针位移超过该值才算"拖拽"（区别于点击） */
const DRAG_SLOP = 4;
/** 滚动条命中区宽度（scrollbar-gutter: stable 常驻预留） */
const SCROLLBAR_HIT_WIDTH = 16;

/**
 * 滞回判定（纯函数，便于单测）：
 * - 未粘上且贴进带宽 → engage；未粘上但还在带宽外 → hold；
 * - 粘着但超出带宽 → release；粘着且在带宽内 → hold。
 */
export function followDecision(
  distToBottom: number,
  stuck: boolean,
  threshold: number,
): "engage" | "release" | "hold" {
  if (!stuck) return distToBottom <= threshold ? "engage" : "hold";
  return distToBottom > threshold ? "release" : "hold";
}

export function useSmartFollow(options: SmartFollowOptions = {}): SmartFollowResult {
  const {
    threshold = DEFAULT_THRESHOLD,
    enabled = true,
    unreadCoalesceMs = DEFAULT_UNREAD_COALESCE_MS,
  } = options;

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const contentRef = useRef<HTMLDivElement | null>(null);

  // 最新选项进 ref：监听只挂一次，选项变化不能靠重挂监听来生效
  const optsRef = useRef({ threshold, enabled, unreadCoalesceMs });
  useEffect(() => {
    optsRef.current = { threshold, enabled, unreadCoalesceMs };
  });

  // ── 单一事实源：ref 同步更新，state 只做渲染镜像 ──
  const stuckRef = useRef(true);
  const [isAtBottom, setIsAtBottom] = useState(true);

  /** 程序滚动守卫：写入后记录实际落点，随后落点一致的 scroll 事件即"自己人" */
  const programmaticTopRef = useRef<number | null>(null);
  /** smooth 动画进行中（到此时间戳前，位置类判定暂停） */
  const smoothUntilRef = useRef(0);
  /** 最近一次用户意图事件时间戳（滚轮上翻 / 触摸 / 按键 / 指针按下） */
  const lastIntentAtRef = useRef(0);
  /** 指针按在容器里（滚动条拖拽 / 框选） */
  const pointerDownRef = useRef(false);
  const dragMovedRef = useRef(false);
  const pointerStartRef = useRef<{ x: number; y: number } | null>(null);
  /** 用户在容器内按住选文字 */
  const selectingRef = useRef(false);
  /** 上一条 scroll 事件的 scrollTop（判断滚动方向） */
  const lastScrollTopRef = useRef(0);
  /** 当前挂上监听的元素 */
  const attachedElRef = useRef<HTMLElement | null>(null);
  /** ResizeObserver 当前观察的目标（[内容包裹层, 容器自身] 或仅容器） */
  const roTargetsRef = useRef<Element[]>([]);
  const roRef = useRef<ResizeObserver | null>(null);
  const staleTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const settleTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // 未读计数直接进 state（旧版用 ref + version counter 强制重渲染，读数发生在
  // render 阶段会被 React Compiler 规则拦；一个计数器本身不需要 ref）。
  const [unreadCount, setUnreadCount] = useState(0);
  const lastUnreadAtRef = useRef(0);

  const setStuck = useCallback((next: boolean) => {
    if (stuckRef.current === next) return;
    stuckRef.current = next;
    // 贴底跟随时关掉浏览器原生锚定（位置完全由我们接管）；
    // 用户上翻阅读时交还浏览器：上方内容变化不会把阅读位置跳跑。
    const el = scrollRef.current;
    if (el) el.style.overflowAnchor = next ? "none" : "auto";
    setIsAtBottom(next);
  }, []);

  const countUnread = useCallback(() => {
    const now = Date.now();
    if (now - lastUnreadAtRef.current < optsRef.current.unreadCoalesceMs) return;
    lastUnreadAtRef.current = now;
    setUnreadCount((n) => n + 1);
  }, []);

  const clearUnread = useCallback(() => {
    // 已经是 0 时 React 会自行 bail out，不会引发多余重渲染
    setUnreadCount(0);
  }, []);

  /** 瞬时贴底（流式跟随 / 明确意图共用；带程序滚动守卫） */
  const pinToBottom = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight; // 浏览器按 maxScroll clamp
    programmaticTopRef.current = el.scrollTop; // 读回实际落点
    // 兜底清窗：防止"没有后续 scroll 事件"时守卫值过期
    // （例如用户刚好滚回同一落点，会被误判成自己人）
    if (staleTimerRef.current) clearTimeout(staleTimerRef.current);
    staleTimerRef.current = setTimeout(() => {
      staleTimerRef.current = null;
      programmaticTopRef.current = null;
    }, 120);
  }, []);

  /** 打断浏览器原生 smooth 动画：以 instant 滚到当前所在位置 */
  const cancelSmooth = useCallback(() => {
    smoothUntilRef.current = 0;
    const el = scrollRef.current;
    if (!el || typeof el.scrollTo !== "function") return;
    el.scrollTo({ top: el.scrollTop, behavior: "auto" });
    programmaticTopRef.current = el.scrollTop;
  }, []);

  /** 用户意图松手：滚轮上翻 / 触摸上滑 / 翻页键 / 拖滚动条 */
  const releaseByIntent = useCallback(() => {
    lastIntentAtRef.current = Date.now();
    cancelSmooth();
    setStuck(false);
  }, [cancelSmooth, setStuck]);

  // ── 各输入通道的处理器（全部稳定 identity，监听只挂一次）──

  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const top = el.scrollTop;
    const dist = el.scrollHeight - top - el.clientHeight;
    const now = Date.now();

    // 1) 自己人的程序滚动：落点与写入值一致 → 放行，不当用户逃逸
    if (programmaticTopRef.current != null) {
      const expected = programmaticTopRef.current;
      programmaticTopRef.current = null;
      if (Math.abs(top - expected) <= PROGRAMMATIC_TOLERANCE) {
        lastScrollTopRef.current = top;
        return;
      }
    }

    const scrollingUp = top < lastScrollTopRef.current - 1;
    lastScrollTopRef.current = top;

    // 2) smooth 飞行中：位置类判定暂停（动画中途必然远离底部）。
    //    意图类松手（滚轮 / 触摸 / 按键）在各自监听里已立即生效。
    if (now < smoothUntilRef.current) return;

    // 3) 按住选文字：位置不动
    if (selectingRef.current) return;

    // 4) 指针拖拽中向上滚 = 用户要离开（滚动条拖拽；点击不产生 scroll，不会误伤）
    if (pointerDownRef.current && dragMovedRef.current && scrollingUp) {
      setStuck(false);
      return;
    }

    // 5) 滞回 + 方向判定：只有视口向下 / 静止时才重新粘上，
    //    上翻途中的 scroll 事件不粘（杜绝"上翻一点又被拽回"）。
    const decision = followDecision(dist, stuckRef.current, optsRef.current.threshold);
    if (decision === "engage" && !scrollingUp) {
      setStuck(true);
      clearUnread();
      return;
    }
    if (decision === "release") {
      // 只有"近期有用户意图"或"确实在向上滚"才松手：上方内容增高会把 dist
      // 撑大而 scrollTop 不变，那不是用户想走。
      if (now - lastIntentAtRef.current <= INTENT_FRESH_MS || scrollingUp) setStuck(false);
    }
  }, [clearUnread, setStuck]);

  const handleWheel = useCallback(
    (e: WheelEvent) => {
      const el = scrollRef.current;
      if (!el) return;
      // 已经在顶部还往上滚 = 滚不动，别松手（否则贴底态会被一次无效滚轮打掉）
      if (e.deltaY < 0 && el.scrollTop > 0) releaseByIntent();
    },
    [releaseByIntent],
  );

  const touchStartRef = useRef<number | null>(null);

  const handleTouchStart = useCallback((e: TouchEvent) => {
    touchStartRef.current = e.touches[0]?.clientY ?? null;
  }, []);

  const handleTouchMove = useCallback(
    (e: TouchEvent) => {
      const el = scrollRef.current;
      const start = touchStartRef.current;
      if (!el || start == null) return;
      const y = e.touches[0]?.clientY;
      if (y == null) return;
      if (start - y > DRAG_SLOP && el.scrollTop > 0) releaseByIntent();
    },
    [releaseByIntent],
  );

  const handleKeyDown = useCallback(
    (e: KeyboardEvent) => {
      const el = scrollRef.current;
      if (!el) return;
      const target = e.target as HTMLElement | null;
      // 输入区里的方向键 / 翻页键归它们自己
      if (target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)))
        return;
      // 只关心"本该滚动这个容器"的按键场景：焦点在容器内 / 页面空白处；
      // 顶栏按钮等无关焦点处的方向键不抢。
      const inThread =
        target == null ||
        target === (window as unknown as HTMLElement) ||
        target === document.body ||
        target === document.documentElement ||
        (typeof Node !== "undefined" && target instanceof Node && el.contains(target));
      if (!inThread) return;
      if (el.scrollHeight <= el.clientHeight || el.scrollTop <= 0) return;
      const key = e.key;
      if (key === "PageUp" || key === "Home" || key === "ArrowUp" || (key === " " && e.shiftKey)) {
        releaseByIntent();
      }
    },
    [releaseByIntent],
  );

  const handlePointerDown = useCallback(
    (e: PointerEvent) => {
      const el = scrollRef.current;
      if (!el) return;
      pointerDownRef.current = true;
      dragMovedRef.current = false;
      pointerStartRef.current = { x: e.clientX, y: e.clientY };
      lastIntentAtRef.current = Date.now();
      // 滚动条常驻预留区（scrollbar-gutter: stable）：拖拽 / 点按轨道都是明确意图
      if (
        el.scrollHeight > el.clientHeight &&
        typeof e.offsetX === "number" &&
        e.offsetX >= el.clientWidth - SCROLLBAR_HIT_WIDTH
      ) {
        releaseByIntent();
      }
    },
    [releaseByIntent],
  );

  const handlePointerMove = useCallback((e: PointerEvent) => {
    if (!pointerDownRef.current || dragMovedRef.current) return;
    const start = pointerStartRef.current;
    if (!start) return;
    if (Math.abs(e.clientX - start.x) > DRAG_SLOP || Math.abs(e.clientY - start.y) > DRAG_SLOP) {
      dragMovedRef.current = true;
    }
  }, []);

  const endPointer = useCallback(() => {
    pointerDownRef.current = false;
    dragMovedRef.current = false;
    pointerStartRef.current = null;
  }, []);

  const handleSelectionChange = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const sel = typeof window.getSelection === "function" ? window.getSelection() : null;
    const resume = () => {
      // 选完了 / 选区挪走了：粘着就补一次贴底（这期间积压的内容一次性追上）
      if (stuckRef.current && optsRef.current.enabled && Date.now() >= smoothUntilRef.current) {
        pinToBottom();
      }
    };
    if (!sel) {
      if (selectingRef.current) {
        selectingRef.current = false;
        resume();
      }
      return;
    }
    if (sel.isCollapsed) {
      if (selectingRef.current) {
        selectingRef.current = false;
        resume();
      }
      return;
    }
    const anchor = sel.anchorNode;
    const focus = sel.focusNode;
    if ((anchor && el.contains(anchor)) || (focus && el.contains(focus))) {
      selectingRef.current = true;
    } else if (selectingRef.current) {
      // 选区挪到了容器外：恢复跟随
      selectingRef.current = false;
      resume();
    }
  }, [pinToBottom]);

  const attach = useCallback(
    (el: HTMLElement) => {
      el.addEventListener("scroll", handleScroll, { passive: true });
      el.addEventListener("wheel", handleWheel, { passive: true });
      el.addEventListener("touchstart", handleTouchStart, { passive: true });
      el.addEventListener("touchmove", handleTouchMove, { passive: true });
      el.addEventListener("pointerdown", handlePointerDown);
      el.addEventListener("pointermove", handlePointerMove);
      el.addEventListener("pointerup", endPointer);
      el.addEventListener("pointercancel", endPointer);
      window.addEventListener("keydown", handleKeyDown);
      document.addEventListener("selectionchange", handleSelectionChange);

      // 内容高度变化自动贴底（图片 / 代码块 / markdown 重排 / 窗口与面板缩放）
      const content = contentRef.current ?? el.firstElementChild;
      if (content && typeof ResizeObserver !== "undefined") {
        const ro = new ResizeObserver(() => {
          if (!optsRef.current.enabled) return;
          if (selectingRef.current || !stuckRef.current) return;
          if (Date.now() < smoothUntilRef.current) return;
          pinToBottom();
        });
        roTargetsRef.current = [content, el];
        ro.observe(content);
        ro.observe(el);
        roRef.current = ro;
      } else {
        roTargetsRef.current = [el];
      }
      // 初始锚定策略 + 方向基线
      el.style.overflowAnchor = stuckRef.current ? "none" : "auto";
      lastScrollTopRef.current = el.scrollTop;
    },
    [
      handleScroll,
      handleWheel,
      handleTouchStart,
      handleTouchMove,
      handlePointerDown,
      handlePointerMove,
      endPointer,
      handleKeyDown,
      handleSelectionChange,
      pinToBottom,
    ],
  );

  const detach = useCallback(
    (el: HTMLElement) => {
      el.removeEventListener("scroll", handleScroll);
      el.removeEventListener("wheel", handleWheel);
      el.removeEventListener("touchstart", handleTouchStart);
      el.removeEventListener("touchmove", handleTouchMove);
      el.removeEventListener("pointerdown", handlePointerDown);
      el.removeEventListener("pointermove", handlePointerMove);
      el.removeEventListener("pointerup", endPointer);
      el.removeEventListener("pointercancel", endPointer);
      window.removeEventListener("keydown", handleKeyDown);
      document.removeEventListener("selectionchange", handleSelectionChange);
      roRef.current?.disconnect();
      roRef.current = null;
      roTargetsRef.current = [];
    },
    [
      handleScroll,
      handleWheel,
      handleTouchStart,
      handleTouchMove,
      handlePointerDown,
      handlePointerMove,
      endPointer,
      handleKeyDown,
      handleSelectionChange,
    ],
  );

  // ── 监听挂载 ──
  // 注意：这里刻意不用依赖数组。条件渲染的容器（如「思考」折叠块展开）会晚一个
  // 渲染才出现，依赖数组写死会导致监听永远挂不上 —— 旧版的 bug：展开思考块后
  // 在里面滚轮上翻完全不生效（isAtBottom 永远停在初始的 true）。
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (el !== attachedElRef.current) {
      if (attachedElRef.current) detach(attachedElRef.current);
      attachedElRef.current = el;
      attach(el);
      return;
    }
    // 元素没换，但内容包裹层可能被条件渲染换掉了：把观察目标切到新的那个
    if (roRef.current) {
      const want = contentRef.current ?? el.firstElementChild;
      if (want && roTargetsRef.current[0] !== want) {
        roRef.current.disconnect();
        roTargetsRef.current = [want, el];
        roRef.current.observe(want);
        roRef.current.observe(el);
      }
    }
  });

  // 卸载收尾（只跑一次）
  useEffect(() => {
    return () => {
      const el = attachedElRef.current;
      if (el) detach(el);
      attachedElRef.current = null;
      if (staleTimerRef.current) clearTimeout(staleTimerRef.current);
      if (settleTimerRef.current) clearTimeout(settleTimerRef.current);
    };
  }, [detach]);

  // 外部把 enabled 从 false 拨回 true（如「思考」块展开）：若当前就在贴底区间，
  // 恢复粘着，否则保持松手态。
  const wasEnabledRef = useRef(enabled);
  useEffect(() => {
    const el = scrollRef.current;
    if (enabled && !wasEnabledRef.current && el) {
      if (el.scrollHeight - el.scrollTop - el.clientHeight <= optsRef.current.threshold) {
        setStuck(true);
        clearUnread();
      }
    }
    wasEnabledRef.current = enabled;
  }, [enabled, setStuck, clearUnread]);

  /** 平滑回到底部（用户点浮钮） */
  const scrollToBottom = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    cancelSmooth();
    if (settleTimerRef.current) clearTimeout(settleTimerRef.current);
    setStuck(true);
    clearUnread();
    const reduced =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const target = el.scrollHeight;
    if (reduced || typeof el.scrollTo !== "function") {
      pinToBottom();
      return;
    }
    el.scrollTo({ top: target, behavior: "smooth" });
    // 飞行期间：位置类松手暂停；飞完补一次贴底（smooth 目标是发起那一刻的高度，
    // 流式内容可能又长高了；飞行途中到达的新内容由 settle 一并追上）。
    smoothUntilRef.current = Date.now() + SMOOTH_GUARD_MS;
    settleTimerRef.current = setTimeout(() => {
      settleTimerRef.current = null;
      if (stuckRef.current && !selectingRef.current && optsRef.current.enabled) {
        pinToBottom();
        clearUnread();
      }
    }, SMOOTH_GUARD_MS);
  }, [cancelSmooth, clearUnread, pinToBottom, setStuck]);

  /**
   * 平滑滚到指定内容偏移（外部跳转入口，消息定位轨道用）。
   * - 飞行期走 smoothUntilRef 守卫：handleScroll 暂停位置判定，onNewContent /
   *   ResizeObserver 期间也不会 pin 回底部（stuck 已显式松开，双保险）；
   * - 跳去历史位置 = 阅读意图：显式 setStuck(false)，流式内容只进未读计数；
   * - 落点校正不在这里做：点击后内容会增高（图片加载 / markdown 重排），
     死数字会过期把目标顶出视口 —— 由调用方飞行结束后**重测**目标位置补落点；
   * - 尊重 prefers-reduced-motion：直接落点。
   */
  const scrollToOffset = useCallback(
    (top: number) => {
      const el = scrollRef.current;
      if (!el) return;
      cancelSmooth();
      if (settleTimerRef.current) {
        clearTimeout(settleTimerRef.current);
        settleTimerRef.current = null;
      }
      setStuck(false);
      const clamped = Math.max(top, 0);
      const reduced =
        typeof window.matchMedia === "function" &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (reduced || typeof el.scrollTo !== "function") {
        el.scrollTop = clamped; // 浏览器按 maxScroll clamp
        programmaticTopRef.current = el.scrollTop;
        return;
      }
      el.scrollTo({ top: clamped, behavior: "smooth" });
      smoothUntilRef.current = Date.now() + SMOOTH_GUARD_MS;
    },
    [cancelSmooth, setStuck],
  );

  /** 瞬间贴底并重新粘上（发送消息等明确意图） */
  const stickToBottom = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    cancelSmooth();
    if (settleTimerRef.current) {
      clearTimeout(settleTimerRef.current);
      settleTimerRef.current = null;
    }
    setStuck(true);
    clearUnread();
    pinToBottom();
  }, [cancelSmooth, clearUnread, pinToBottom, setStuck]);

  /** 新内容到来：贴底 → 瞬时跳（不用 smooth，流式追加时 smooth 会"拉橡皮筋"） */
  const onNewContent = useCallback(() => {
    if (!optsRef.current.enabled) return;
    const el = scrollRef.current;
    if (!el) return;
    if (selectingRef.current || !stuckRef.current || Date.now() < smoothUntilRef.current) {
      countUnread();
      return;
    }
    pinToBottom();
  }, [countUnread, pinToBottom]);

  return {
    scrollRef,
    contentRef,
    isAtBottom,
    unreadCount,
    scrollToBottom,
    scrollToOffset,
    stickToBottom,
    onNewContent,
  };
}
