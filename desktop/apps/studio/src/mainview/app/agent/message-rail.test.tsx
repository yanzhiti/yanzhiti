import { afterAll, afterEach, beforeEach, describe, expect, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 消息定位轨道（message-rail）的回归测试。
 *
 * happy-dom 没有布局引擎，getBoundingClientRect 全是零值 rect —— 所以这里
 * 钉住的是"与布局无关"的行为：
 *   1. activeRailIndex 纯函数（真正负责"当前浏览到哪条"的判定逻辑）；
 *   2. 每条 [data-role="user"] 渲染一个刻度按钮，aria-label 用 i18n 中文词条；
 *   3. 用户消息不足 2 条时整条轨道不渲染；
 *   4. 点击刻度 → 调 scrollTo 平滑滚动 + 目标消息挂上 msg-rail-flash 高亮；
 *   5. 重复点击同一刻度，flash 类先摘再挂（动画可重放）。
 * 刻度位置 / 间距压缩依赖真实布局，不在无头环境断言。
 */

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
  "Element",
  "Node",
  "Text",
  "DocumentFragment",
  "SVGElement",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "KeyboardEvent",
  "MutationObserver",
  "ResizeObserver",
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

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

const { act, createElement, createRef } = await import("react");
const { createRoot } = await import("react-dom/client");
const { MessageRail, activeRailIndex, collectUserTargets, computeEvenPositions, railTipText, jumpClearance } =
  await import("./message-rail");
const { useUILang } = await import("@stores/ui-lang");
const { translate } = await import("../../../shared/i18n");

const zh = (key: string, params?: Record<string, string>) => translate("zh", key, params);

/** 构造滚动容器：n 条用户消息 + m 条助手消息交错，data-role 属性即可被轨道收集。 */
function buildScrollEl(userCount: number): HTMLElement {
  const scrollEl = document.createElement("div");
  for (let i = 0; i < userCount; i++) {
    const user = document.createElement("div");
    user.setAttribute("data-role", "user");
    user.textContent = `用户消息 ${i + 1}`;
    scrollEl.appendChild(user);
    const assistant = document.createElement("div");
    assistant.textContent = `助手消息 ${i + 1}`;
    scrollEl.appendChild(assistant);
  }
  document.body.appendChild(scrollEl);
  return scrollEl;
}

let container: HTMLElement;
let root: ReturnType<typeof createRoot> | null = null;

beforeEach(() => {
  useUILang.getState().setLang("zh");
  for (const el of Array.from(document.body.children)) el.remove();
  container = document.createElement("div");
  document.body.appendChild(container);
});

afterEach(async () => {
  if (root) {
    const r = root;
    root = null;
    await act(async () => {
      r.unmount();
    });
  }
  for (const el of Array.from(document.body.children)) el.remove();
});

async function renderRail(scrollEl: HTMLElement) {
  const ref = createRef<HTMLElement>();
  // ref 直接指到测试构造的滚动容器，绕开 React 挂载 ref 的时序
  Object.defineProperty(ref, "current", { value: scrollEl, writable: true });
  if (!root) root = createRoot(container);
  await act(async () => {
    root!.render(createElement(MessageRail, { scrollRef: ref }));
  });
}

async function renderRailWithOffset(scrollEl: HTMLElement, scrollToOffset: (top: number) => void) {
  const ref = createRef<HTMLElement>();
  Object.defineProperty(ref, "current", { value: scrollEl, writable: true });
  if (!root) root = createRoot(container);
  await act(async () => {
    root!.render(createElement(MessageRail, { scrollRef: ref, scrollToOffset }));
  });
}

describe("activeRailIndex 纯函数", () => {
  test("视口顶 + 64px 容差以上的最近一条胜出", () => {
    // tops: 0 / 300 / 900；滚动到 400 → 判定线 464 → 第 2 条
    expect(activeRailIndex([0, 300, 900], 400)).toBe(1);
  });

  test("跳转落点（目标消息顶对齐视口顶部）：黑点就是点的那颗，不被后面的抢走", () => {
    // 点第 2 条落位：scrollTop = 300-12 = 288；下一条在 300 后隔了 300px 正文
    expect(activeRailIndex([0, 300, 900], 288)).toBe(1);
  });

  test("贴底读最后一条长回答：最后一条仍是当前", () => {
    expect(activeRailIndex([0, 300, 900], 900)).toBe(2);
  });

  test("还在第一条附近时是第 0 条", () => {
    expect(activeRailIndex([100, 500, 900], 0)).toBe(0);
  });

  test("空列表返回 0（防御）", () => {
    expect(activeRailIndex([], 100)).toBe(0);
  });
});

describe("collectUserTargets", () => {
  test("只收集 [data-role=\"user\"]，数量与顺序正确", () => {
    const scrollEl = buildScrollEl(3);
    const targets = collectUserTargets(scrollEl);
    expect(targets).toHaveLength(3);
    expect(targets[0]!.el.textContent).toBe("用户消息 1");
    expect(targets[2]!.el.textContent).toBe("用户消息 3");
  });
});

describe("jumpClearance 落点顶栏让位", () => {
  test("没有悬浮顶栏的容器（Voice 通话记录）返回 0，落点行为不变", () => {
    const scrollEl = buildScrollEl(1);
    expect(jumpClearance(scrollEl)).toBe(0);
  });

  test("Agent 会话：量 .pi-topbar 实际高度（顶栏悬浮在会话区上沿，落点必须让过它）", () => {
    const main = document.createElement("div");
    main.className = "pi-main";
    const topbar = document.createElement("div");
    topbar.className = "pi-topbar";
    // happy-dom 无布局引擎，直接钉住实测高度（46px×ui-scale 的量取发生在运行时）
    topbar.getBoundingClientRect = () => ({ height: 57.5, top: 0 }) as DOMRect;
    const scrollEl = document.createElement("div");
    main.appendChild(topbar);
    main.appendChild(scrollEl);
    document.body.appendChild(main);
    expect(jumpClearance(scrollEl)).toBe(58); // Math.round(57.5)
  });
});

describe("railTipText 悬停预览文案", () => {
  test("取纯文本并折叠空白", () => {
    const el = document.createElement("div");
    el.textContent = "  第一行\n第二行   第三行  ";
    expect(railTipText(el)).toBe("第一行 第二行 第三行");
  });

  test("超过 20 字截断加省略号", () => {
    const el = document.createElement("div");
    el.textContent = "字".repeat(25);
    expect(railTipText(el)).toBe(`${"字".repeat(20)}…`);
  });

  test("剔除 .msg-meta / time 元信息，时间不进预览", () => {
    const el = document.createElement("div");
    el.innerHTML =
      '<div class="msg-bubble-user">帮我总结截图的Ai相关的新闻</div>' +
      '<div class="msg-meta"><span>17:10</span></div>';
    expect(railTipText(el)).toBe("帮我总结截图的Ai相关的新闻");
  });
});

describe("computeEvenPositions 紧凑等间距排布", () => {
  const RAIL_H = 600;
  const BTN_H = 16;

  test("一组刻度垂直居中，中心间距 = 间距 + 按钮高", () => {
    // 3 个刻度、最大视觉间距 6 → 中心 pitch 22，总高 44，起点 (600-44)/2 = 278
    const positions = computeEvenPositions(3, RAIL_H, BTN_H, 6, 2);
    expect(positions).toEqual([278, 300, 322]);
  });

  test("单刻度居中", () => {
    expect(computeEvenPositions(1, RAIL_H, BTN_H, 6, 2)).toEqual([300]);
  });

  test("刻度多到放不下时间距压缩但不低于下限（宁可溢出不挤糊）", () => {
    // 50 个刻度：需要的 (50-1)*22=1078 > 584 → pitch 压到下限 2+16=18
    const positions = computeEvenPositions(50, RAIL_H, BTN_H, 6, 2);
    expect(positions[1]! - positions[0]!).toBe(18);
    expect(positions).toHaveLength(50);
  });

  test("防御：count=0 返回空", () => {
    expect(computeEvenPositions(0, RAIL_H, BTN_H, 6, 2)).toEqual([]);
  });
});

describe("MessageRail 渲染与交互", () => {
  test("每条用户消息一个刻度，aria-label 是 i18n 中文词条", async () => {
    const scrollEl = buildScrollEl(3);
    await renderRail(scrollEl);
    const buttons = container.querySelectorAll<HTMLButtonElement>(".msg-rail-btn");
    expect(buttons).toHaveLength(3);
    expect(buttons[0]!.getAttribute("aria-label")).toBe(zh("agent.messageRail.jump", { n: "1" }));
    expect(buttons[2]!.getAttribute("aria-label")).toBe(zh("agent.messageRail.jump", { n: "3" }));
  });

  test("悬停浮窗元素存在，且文案同步自对应消息", async () => {
    const scrollEl = buildScrollEl(3);
    await renderRail(scrollEl);
    const tips = container.querySelectorAll<HTMLElement>(".msg-rail-tip");
    expect(tips).toHaveLength(3);
    expect(tips[0]!.textContent).toBe("用户消息 1");
    expect(tips[2]!.textContent).toBe("用户消息 3");
  });

  test("只有 1 条用户消息：也显示单颗刻度（快速定位的意义就在这）", async () => {
    const scrollEl = buildScrollEl(1);
    await renderRail(scrollEl);
    const buttons = container.querySelectorAll<HTMLButtonElement>(".msg-rail-btn");
    expect(buttons).toHaveLength(1);
    expect(buttons[0]!.getAttribute("aria-label")).toBe(zh("agent.messageRail.jump", { n: "1" }));
  });

  test("没有任何用户消息：整条轨道不渲染", async () => {
    const scrollEl = buildScrollEl(0);
    await renderRail(scrollEl);
    expect(container.querySelector(".msg-rail")).toBeNull();
  });

  test("点击刻度：scrollTo 平滑滚动 + 目标消息挂上 flash 高亮", async () => {
    const scrollEl = buildScrollEl(3);
    const calls: Array<{ top: number; behavior: string }> = [];
    (scrollEl as unknown as { scrollTo: (o: { top: number; behavior: string }) => void }).scrollTo =
      (o) => calls.push(o);
    await renderRail(scrollEl);

    const buttons = container.querySelectorAll<HTMLButtonElement>(".msg-rail-btn");
    await act(async () => {
      buttons[1]!.click();
    });

    expect(calls).toHaveLength(1);
    expect(calls[0]!.behavior).toBe("smooth");
    // happy-dom 无布局，偏移全是 0 → top 钳在 0
    expect(calls[0]!.top).toBe(0);
    const userMsgs = scrollEl.querySelectorAll('[data-role="user"]');
    expect(userMsgs[1]!.classList.contains("msg-rail-flash")).toBe(true);
    expect(userMsgs[0]!.classList.contains("msg-rail-flash")).toBe(false);
  });

  test("传入 scrollToOffset 时走守卫跳转（不被流式跟随拽回），不再裸调 scrollTo", async () => {
    const scrollEl = buildScrollEl(3);
    const rawCalls: number[] = [];
    (scrollEl as unknown as { scrollTo: (o: { top: number }) => void }).scrollTo = (o) =>
      rawCalls.push(o.top);
    const guardedCalls: number[] = [];
    await renderRailWithOffset(scrollEl, (top) => guardedCalls.push(top));

    const buttons = container.querySelectorAll<HTMLButtonElement>(".msg-rail-btn");
    await act(async () => {
      buttons[2]!.click();
    });
    expect(guardedCalls).toEqual([0]); // 偏移 0 - 12 钳到 0
    expect(rawCalls).toHaveLength(0);
    expect(scrollEl.querySelectorAll('[data-role="user"]')[2]!.classList.contains("msg-rail-flash")).toBe(
      true,
    );
  });

  test("点击定位：先把离屏工具组强制成真实高度再量落点，卸载时还原", async () => {
    const scrollEl = buildScrollEl(2);
    // 助手消息里塞两个 content-visibility 离屏工具组（agent 会话的真实结构）
    const groups: HTMLElement[] = [];
    for (let i = 0; i < 2; i++) {
      const g = document.createElement("div");
      g.className = "tool-group";
      scrollEl.appendChild(g);
      groups.push(g);
    }
    (scrollEl as unknown as { scrollTo: () => void }).scrollTo = () => {};
    await renderRail(scrollEl);

    const buttons = container.querySelectorAll<HTMLButtonElement>(".msg-rail-btn");
    await act(async () => {
      buttons[0]!.click();
    });
    // 全部强制成真实渲染：落点测量不能基于 40px 估算占位（假地形会让目标消息
    // 被视口顶部截断）
    for (const g of groups) expect(g.style.contentVisibility).toBe("visible");

    // 卸载还原（settle 计时器随卸载清掉，清理路径兜底）
    const r = root;
    root = null;
    await act(async () => {
      r!.unmount();
    });
    for (const g of groups) expect(g.style.contentVisibility).toBe("");
  });

  test("重复点击同一刻度：flash 先摘再挂，不叠加", async () => {
    const scrollEl = buildScrollEl(3);
    (scrollEl as unknown as { scrollTo: () => void }).scrollTo = () => {};
    await renderRail(scrollEl);

    const buttons = container.querySelectorAll<HTMLButtonElement>(".msg-rail-btn");
    const target = scrollEl.querySelectorAll('[data-role="user"]')[0]!;
    await act(async () => {
      buttons[0]!.click();
    });
    expect(target.classList.contains("msg-rail-flash")).toBe(true);
    await act(async () => {
      buttons[0]!.click();
    });
    // 摘掉重挂：仍然恰好一个 flash 类（不会出现双计时器把类摘丢）
    expect(target.classList.contains("msg-rail-flash")).toBe(true);
    expect(scrollEl.querySelectorAll(".msg-rail-flash")).toHaveLength(1);
  });

  test("点击后该刻度带 active 标记（aria-current）", async () => {
    const scrollEl = buildScrollEl(3);
    (scrollEl as unknown as { scrollTo: () => void }).scrollTo = () => {};
    await renderRail(scrollEl);

    const buttons = container.querySelectorAll<HTMLButtonElement>(".msg-rail-btn");
    await act(async () => {
      buttons[2]!.click();
    });
    expect(buttons[2]!.getAttribute("aria-current")).toBe("true");
    expect(buttons[0]!.getAttribute("aria-current")).toBeNull();
  });
});
