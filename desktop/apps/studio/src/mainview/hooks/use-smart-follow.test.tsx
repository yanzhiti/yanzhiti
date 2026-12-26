import { afterAll, afterEach, expect, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 智能跟随滚动（use-smart-follow）回归测试。
 *
 * 钉住的都是用户报过的问题或行业公认的边界场景：
 *   1. 贴底时流式追加瞬时跟随（不用 smooth，避免"拉橡皮筋"）；
 *   2. 滚轮上翻 → 立即松手，后续 token 不再拽回（旧版缺陷：程序自身的
 *      scrollTop 写入会触发 scroll 事件把 isAtBottom 置回 true，加上 effect
 *      闭包让旧值多活一个渲染周期，用户"刚一上翻就被拽回底部"）；
 *   3. 程序自己的 scroll 事件不误判成用户逃逸（use-stick-to-bottom 同款守卫）；
 *   4. 上翻途中不重新粘上；滚回底部才粘，并清未读；
 *   5. 未读计数按合流窗口合并，不被流式 token 炸成 999；
 *   6. stickToBottom（发送消息意图）：瞬间贴底清未读；
 *   7. smooth 飞行期间位置判定不松手，滚轮可随时打断；
 *   8. 选中文字期间不抢滚动，选完自动补滚；
 *   9. enabled=false 时不跟随；
 *   10. ResizeObserver 内容增高自动贴底（图片 / 代码块重排场景）；
 *   11. PageUp 键盘松手；输入框里的翻页键不抢；
 *   12. 滚动条拖拽上滚松手（指针按下 + 移动 + 上滚）；
 *   13. 条件渲染的容器（「思考」折叠块展开）晚一个渲染出现时，监听也要挂上
 *       （旧版 bug：挂监听 effect 依赖数组写死，展开后滚轮上翻完全不生效）。
 */

import type { SmartFollowOptions } from "./use-smart-follow";

const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "localStorage",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
  "HTMLInputElement",
  "HTMLTextAreaElement",
  "Element",
  "Node",
  "Text",
  "DocumentFragment",
  "SVGElement",
  "DOMRect",
  "CustomElementRegistry",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "KeyboardEvent",
  "FocusEvent",
  "InputEvent",
  "MutationObserver",
  "ResizeObserver",
  "NodeFilter",
  "requestAnimationFrame",
  "cancelAnimationFrame",
  "getComputedStyle",
  "matchMedia",
] as const;
const savedGlobals = new Map<string, unknown>();
for (const key of DOM_GLOBALS) {
  const value = (dom as unknown as Record<string, unknown>)[key];
  if (value === undefined) continue;
  savedGlobals.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = value;
}
(globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

/** ResizeObserver 打桩：抓住回调供测试手动触发（模拟内容高度变化）。 */
class FakeResizeObserver {
  static instances: FakeResizeObserver[] = [];
  private cb: () => void;
  constructor(cb: () => void) {
    this.cb = cb;
    FakeResizeObserver.instances.push(this);
  }
  observe() {
    this.cb(); // 浏览器首次 observe 后会立即回调一次
  }
  unobserve() {}
  disconnect() {}
  /** 测试辅助：模拟一次内容尺寸变化 */
  fire() {
    this.cb();
  }
}
const savedResizeObserver = (globalThis as unknown as Record<string, unknown>).ResizeObserver;
(globalThis as unknown as Record<string, unknown>).ResizeObserver = FakeResizeObserver;

/** getSelection 打桩：返回测试指定的选区。 */
type FakeSelection = { isCollapsed: boolean; anchorNode: Node | null; focusNode: Node | null };
let fakeSelection: FakeSelection | null = null;
const savedGetSelection = (window as unknown as { getSelection?: unknown }).getSelection;
(window as unknown as { getSelection: () => FakeSelection | null }).getSelection = () =>
  fakeSelection;

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { followDecision, useSmartFollow } = await import("./use-smart-follow");

afterAll(() => {
  (globalThis as unknown as Record<string, unknown>).ResizeObserver = savedResizeObserver;
  (window as unknown as { getSelection?: unknown }).getSelection = savedGetSelection;
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

afterEach(() => {
  for (const el of Array.from(document.body.children)) el.remove();
  FakeResizeObserver.instances.length = 0;
  fakeSelection = null;
});

// ── 伪布局：happy-dom 不做排版，scrollHeight/clientHeight/scrollTop 全部按需伪造 ──

type FakeScroller = {
  /** 内容长高（流式追加 / 图片加载） */
  grow: (by: number) => void;
  getTop: () => number;
  /** 模拟用户滚动：改 scrollTop 并派发 scroll 事件 */
  userScrollTo: (top: number) => void;
  /** 只派发 scroll 事件（浏览器补发的程序滚动事件） */
  fireScroll: () => void;
};

const fakeCache = new WeakMap<HTMLElement, FakeScroller>();

function fakeScroller(el: HTMLElement, clientHeight: number): FakeScroller {
  let scrollHeight = clientHeight;
  let top = 0;
  const maxTop = () => Math.max(0, scrollHeight - clientHeight);
  const clamp = (v: number) => Math.max(0, Math.min(v, maxTop()));
  const fireScroll = () => el.dispatchEvent(new Event("scroll"));
  Object.defineProperty(el, "scrollHeight", { configurable: true, get: () => scrollHeight });
  Object.defineProperty(el, "clientHeight", { configurable: true, get: () => clientHeight });
  Object.defineProperty(el, "scrollTop", {
    configurable: true,
    get: () => top,
    set: (v: number) => {
      top = clamp(v);
    },
  });
  // happy-dom 的元素级 scrollTo 不产生 scroll 事件；用瞬时版本代替
  el.scrollTo = ((opts: { top?: number }) => {
    top = clamp(opts.top ?? top);
    fireScroll();
  }) as never;
  return {
    grow: (by) => {
      scrollHeight += by;
    },
    getTop: () => top,
    userScrollTo: (v) => {
      top = clamp(v);
      fireScroll();
    },
    fireScroll,
  };
}

// ── 测试夹具 ──

function Harness({ opts, show }: { opts?: SmartFollowOptions; show?: boolean }) {
  const api = useSmartFollow(opts);
  return createElement(
    "div",
    null,
    show === false
      ? null
      : createElement(
          "div",
          { ref: api.scrollRef, "data-testid": "scroller" },
          createElement("div", { ref: api.contentRef, "data-testid": "content" }, "content"),
        ),
    createElement("span", { "data-testid": "stuck" }, String(api.isAtBottom)),
    createElement("span", { "data-testid": "unread" }, String(api.unreadCount)),
    createElement(
      "button",
      { "data-testid": "new", type: "button", onClick: () => api.onNewContent() },
      "new",
    ),
    createElement(
      "button",
      { "data-testid": "smooth", type: "button", onClick: () => api.scrollToBottom() },
      "smooth",
    ),
    createElement(
      "button",
      { "data-testid": "instant", type: "button", onClick: () => api.stickToBottom() },
      "instant",
    ),
    createElement(
      "button",
      { "data-testid": "offset", type: "button", onClick: () => api.scrollToOffset(1000) },
      "offset",
    ),
  );
}

function makeWheelEvent(deltaY: number): Event {
  const WE = (dom as unknown as { WheelEvent?: new (type: string, init?: unknown) => Event })
    .WheelEvent;
  if (WE) return new WE("wheel", { deltaY, bubbles: true, cancelable: true });
  const e = new Event("wheel", { bubbles: true, cancelable: true });
  (e as unknown as { deltaY: number }).deltaY = deltaY;
  return e;
}

async function mount(opts?: SmartFollowOptions, show = true) {
  FakeResizeObserver.instances.length = 0;
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  const render = async (next: { opts?: SmartFollowOptions; show?: boolean }) => {
    await act(async () => {
      root.render(createElement(Harness, { opts: next.opts, show: next.show ?? show }));
    });
  };
  await render({ opts, show });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });

  const scrollerEl = () => container.querySelector<HTMLElement>('[data-testid="scroller"]');
  const fake = (): FakeScroller => {
    const el = scrollerEl();
    if (!el) throw new Error("scroller 没渲染出来");
    let f = fakeCache.get(el);
    if (!f) {
      f = fakeScroller(el, 100);
      fakeCache.set(el, f);
    }
    return f;
  };
  const stuck = () => container.querySelector('[data-testid="stuck"]')!.textContent;
  const unread = () => Number(container.querySelector('[data-testid="unread"]')!.textContent);
  const click = async (id: string) => {
    await act(async () => {
      container.querySelector<HTMLButtonElement>(`[data-testid="${id}"]`)!.click();
      await new Promise((r) => setTimeout(r, 0));
    });
  };
  const wheel = async (deltaY: number) => {
    await act(async () => {
      scrollerEl()!.dispatchEvent(makeWheelEvent(deltaY));
      await new Promise((r) => setTimeout(r, 0));
    });
  };
  /** 模拟用户滚动（包在 act 里，保证状态更新已刷新到 DOM） */
  const userScroll = async (top: number) => {
    await act(async () => {
      fake().userScrollTo(top);
      await new Promise((r) => setTimeout(r, 0));
    });
  };
  const key = async (k: string, target?: HTMLElement) => {
    await act(async () => {
      (target ?? document.body).dispatchEvent(
        new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true }),
      );
      await new Promise((r) => setTimeout(r, 0));
    });
  };
  const pointer = async (type: string, el: HTMLElement, x: number, y: number) => {
    await act(async () => {
      el.dispatchEvent(new PointerEvent(type, { clientX: x, clientY: y, bubbles: true }));
      await new Promise((r) => setTimeout(r, 0));
    });
  };
  const select = async (sel: FakeSelection | null) => {
    fakeSelection = sel;
    await act(async () => {
      document.dispatchEvent(new Event("selectionchange"));
      await new Promise((r) => setTimeout(r, 0));
    });
  };
  const resize = async () => {
    const instances = FakeResizeObserver.instances;
    const ro = instances[instances.length - 1];
    if (!ro) throw new Error("ResizeObserver 没挂上");
    await act(async () => {
      ro.fire();
      await new Promise((r) => setTimeout(r, 0));
    });
  };
  return {
    container,
    scrollerEl,
    fake,
    stuck,
    unread,
    click,
    wheel,
    userScroll,
    key,
    pointer,
    select,
    resize,
    rerender: render,
    unmount: async () => {
      await act(async () => {
        root.unmount();
      });
    },
  };
}

// ── 纯函数 ──

test("followDecision：滞回矩阵", () => {
  expect(followDecision(0, false, 64)).toBe("engage");
  expect(followDecision(64, false, 64)).toBe("engage");
  expect(followDecision(65, false, 64)).toBe("hold");
  expect(followDecision(0, true, 64)).toBe("hold");
  expect(followDecision(64, true, 64)).toBe("hold");
  expect(followDecision(65, true, 64)).toBe("release");
});

// ── 跟随 / 松手 ──

test("贴底时流式追加：瞬时跟随到底部", async () => {
  const h = await mount();
  expect(h.stuck()).toBe("true");
  h.fake().grow(200); // 内容 100 → 300
  await h.click("new");
  expect(h.fake().getTop()).toBe(200); // scrollHeight - clientHeight
  h.fake().grow(100); // 400
  await h.click("new");
  expect(h.fake().getTop()).toBe(300);
  await h.unmount();
});

test("滚轮上翻：立即松手，后续 token 不再拽回（用户报的核心 bug）", async () => {
  const h = await mount();
  h.fake().grow(400);
  await h.click("new");
  expect(h.fake().getTop()).toBe(400);

  await h.wheel(-120); // 用户刚往上滚了一下
  expect(h.stuck()).toBe("false");

  h.fake().grow(200); // 新 token 继续到来
  await h.click("new");
  expect(h.fake().getTop()).toBe(400); // 位置纹丝不动，不再被拽回底部
  expect(h.unread()).toBeGreaterThanOrEqual(1); // 未读角标计数
  await h.unmount();
});

test("程序自己的 scroll 事件不误判成用户逃逸", async () => {
  const h = await mount();
  h.fake().grow(300);
  await h.click("new"); // pin 到 300
  h.fake().fireScroll(); // 浏览器补发的 scroll 事件，落点与写入一致
  expect(h.stuck()).toBe("true"); // 没有被自己的滚动事件打成"用户逃逸"
  h.fake().grow(100);
  await h.click("new");
  expect(h.fake().getTop()).toBe(400); // 仍然在跟随
  await h.unmount();
});

test("上翻途中不重新粘上；滚回底部才粘并清未读", async () => {
  const h = await mount();
  h.fake().grow(400); // scrollHeight 500，maxTop 400
  await h.click("new");
  await h.wheel(-120); // 松手
  await h.userScroll(350); // 用户上翻 50px（距底 50，仍在 64px 带宽内）
  expect(h.stuck()).toBe("false"); // 上翻方向不粘（旧版会在这里直接把用户拽回）
  h.fake().grow(100); // scrollHeight 600，底部已是 500
  await h.click("new");
  expect(h.fake().getTop()).toBe(350); // 依然不动
  await h.userScroll(500); // 用户自己滚回（新）底部
  expect(h.stuck()).toBe("true");
  expect(h.unread()).toBe(0);
  await h.unmount();
});

// ── 未读计数 ──

test("未读计数按合流窗口合并，不被流式 token 炸成 999", async () => {
  const h = await mount();
  h.fake().grow(400);
  await h.click("new"); // 先贴底（scrollTop > 0，滚轮上翻才松得了手）
  await h.wheel(-120); // 松手
  await h.click("new");
  await h.click("new");
  await h.click("new");
  expect(h.unread()).toBe(1);
  await h.unmount();
});

test("合流窗口设为 0 时每次新内容都计数", async () => {
  const h = await mount({ unreadCoalesceMs: 0 });
  h.fake().grow(400);
  await h.click("new");
  await h.wheel(-120);
  await h.click("new");
  await h.click("new");
  await h.click("new");
  expect(h.unread()).toBe(3);
  await h.unmount();
});

// ── 明确意图 ──

test("stickToBottom（发送消息意图）：瞬间贴底并清未读", async () => {
  const h = await mount();
  h.fake().grow(400);
  await h.click("new");
  await h.wheel(-120);
  expect(h.stuck()).toBe("false");
  await h.click("instant");
  expect(h.stuck()).toBe("true");
  expect(h.fake().getTop()).toBe(400);
  expect(h.unread()).toBe(0);
  await h.unmount();
});

test("smooth 回底：飞行期间位置判定不松手，滚轮可随时打断", async () => {
  const h = await mount();
  h.fake().grow(400);
  await h.click("new");
  await h.wheel(-120); // 先松手
  expect(h.stuck()).toBe("false");
  await h.click("smooth"); // 点浮钮：乐观置粘 + smooth 飞行
  expect(h.stuck()).toBe("true");
  await h.userScroll(100); // 模拟 smooth 动画中途（远离底部）
  expect(h.stuck()).toBe("true"); // 飞行中不因为"不在底部"而松手
  await h.wheel(-120); // 用户反悔：滚轮立即打断
  expect(h.stuck()).toBe("false");
  await h.unmount();
});

// ── 选文字 / 开关 / 重排 ──

test("选中文字期间不抢滚动，选完自动补滚", async () => {
  const h = await mount();
  h.fake().grow(400); // scrollHeight 500，maxTop 400
  await h.click("new");
  expect(h.fake().getTop()).toBe(400);

  const content = h.container.querySelector('[data-testid="content"]')!;
  await h.select({ isCollapsed: false, anchorNode: content, focusNode: content });
  h.fake().grow(100); // scrollHeight 600，maxTop 500
  await h.click("new");
  expect(h.fake().getTop()).toBe(400); // 选文字期间不拽（maxTop 已变 500）

  await h.select({ isCollapsed: true, anchorNode: null, focusNode: null });
  expect(h.fake().getTop()).toBe(500); // 选完补滚追平
  await h.unmount();
});

test("enabled=false：不跟随也不计未读", async () => {
  const h = await mount({ enabled: false });
  h.fake().grow(400);
  await h.click("new");
  expect(h.fake().getTop()).toBe(0);
  expect(h.unread()).toBe(0);
  await h.unmount();
});

test("ResizeObserver：内容增高自动贴底（图片 / 代码块重排场景）", async () => {
  const h = await mount();
  h.fake().grow(300); // 不点 new，模拟非消息类的重排
  await h.resize();
  expect(h.fake().getTop()).toBe(300);
  await h.unmount();
});

// ── 键盘 / 滚动条 ──

test("PageUp 松手；输入框里的 PageUp 不抢", async () => {
  const h = await mount();
  h.fake().grow(400);
  await h.click("new");
  await h.key("PageUp");
  expect(h.stuck()).toBe("false");

  await h.click("instant");
  expect(h.stuck()).toBe("true");
  const ta = document.createElement("textarea");
  h.container.appendChild(ta);
  await h.key("PageUp", ta);
  expect(h.stuck()).toBe("true"); // 输入框里的翻页键归输入框自己
  await h.unmount();
});

test("滚动条拖拽上滚：松手（指针按下 + 移动 + 上滚）", async () => {
  const h = await mount();
  h.fake().grow(400);
  await h.click("new");
  const el = h.scrollerEl()!;
  await h.pointer("pointerdown", el, 50, 50);
  await h.pointer("pointermove", el, 60, 60); // 超过拖拽阈值
  await h.userScroll(350); // 拖拽中向上滚 50px（距底 50，在带宽内）
  expect(h.stuck()).toBe("false"); // 拖拽上滚即使用户意图，不看距离
  await h.unmount();
});

// ── 旧版 bug 专项 ──

test("条件渲染的容器（思考块展开）：晚出现也要挂上监听", async () => {
  const h = await mount(undefined, false);
  expect(h.scrollerEl()).toBeNull();

  await h.rerender({ show: true }); // 折叠块展开，容器晚一个渲染出现
  h.fake().grow(400);
  await h.click("new");
  expect(h.fake().getTop()).toBe(400); // 跟随生效

  await h.wheel(-120);
  expect(h.stuck()).toBe("false"); // 滚轮监听也挂上了（旧版这里永远 true）
  await h.unmount();
});

// ── scrollToOffset（消息定位轨道的守卫跳转）──

test("scrollToOffset：跳转即松开跟随，流式 token 不拽回", async () => {
  const h = await mount();
  h.fake().grow(400);
  await h.click("new");
  await h.click("offset"); // 跳到内容偏移 1000（被 maxScroll=400 clamp）
  expect(h.stuck()).toBe("false");
  await h.click("new"); // 跳转守卫期内来了新内容
  expect(h.fake().getTop()).toBe(400); // 不被 pin 回底部之外的地方，位置稳定
  expect(h.unread()).toBe(1); // 只计未读
  await h.unmount();
});

test("scrollToOffset：落点校正交由轨道实测（hook 不做数值校正，避免过期偏移拽偏）", async () => {
  const h = await mount();
  // 内容 100、视口 100：目标 1000 被 clamp 到 0
  await h.click("offset");
  expect(h.fake().getTop()).toBe(0);
  // 校正窗口内内容长高：hook 保持沉默，位置不被动
  h.fake().grow(2000);
  await act(async () => {
    await new Promise((r) => setTimeout(r, 1600));
  });
  expect(h.fake().getTop()).toBe(0);
  await h.unmount();
});
