import { afterAll, beforeEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 购买套餐弹窗回归（Trae 式购买闭环的应用内化）。
 *
 * 锁的行为：弹窗打开显示站点套餐目录（快照 plans，动态张数）；点击套餐进入
 * 扫码态（占位二维码 + 「支付方式即将接入」）；可返回重选；目录为空显示空态。
 * 支付下单属性后续接入，当前二维码是不可扫的占位图案（确定性伪随机，同套餐
 * 每次渲染一致）。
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
  "HTMLInputElement",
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

type ProviderStatusLike = {
  providerId: string;
  providerName: string;
  ok: boolean;
  balanceQuota: number;
  usedQuota: number;
  todayQuota: number;
  monthQuota: number;
  recent: unknown[];
  plans: Array<{
    id: number;
    title: string;
    subtitle: string;
    priceAmount: number;
    currency: string;
    durationUnit: string;
    durationValue: number;
    totalAmount: number;
  }>;
  purchaseUrl: string;
  fetchedAt: number;
};

let providersData: { providers: ProviderStatusLike[] } = {
  providers: [
    {
      providerId: "p1",
      providerName: "站点",
      ok: true,
      balanceQuota: 100,
      usedQuota: 0,
      todayQuota: 0,
      monthQuota: 0,
      recent: [],
      purchaseUrl: "http://x:3000/wallet",
      fetchedAt: 1,
      plans: [
        {
          id: 1,
          title: "免费版",
          subtitle: "",
          priceAmount: 0,
          currency: "CNY",
          durationUnit: "month",
          durationValue: 1,
          totalAmount: 1_000_000,
        },
        {
          id: 2,
          title: "专业版",
          subtitle: "个人主力档",
          priceAmount: 30,
          currency: "CNY",
          durationUnit: "month",
          durationValue: 1,
          totalAmount: 30_000_000,
        },
        {
          id: 3,
          title: "旗舰版",
          subtitle: "",
          priceAmount: 98,
          currency: "CNY",
          durationUnit: "month",
          durationValue: 1,
          totalAmount: 100_000_000,
        },
        {
          id: 4,
          title: "团队版",
          subtitle: "",
          priceAmount: 298,
          currency: "CNY",
          durationUnit: "year",
          durationValue: 1,
          totalAmount: 0,
        },
      ],
    },
  ],
};

mock.module("@lib/rpc", () => ({
  rpcClient: {
    quotaStatus: async () => providersData,
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { PurchaseDialog } = await import("./purchase-dialog");
const { useUILang } = await import("@stores/ui-lang");
const { translate } = await import("../../../shared/i18n");

useUILang.getState().setLang("zh");
const zh = (key: string) => translate("zh", key);

/** happy-dom 类型与 lib.dom 不兼容：容器与 root 都收窄成用到的成员。 */
type RootLike = { render(node: unknown): void; unmount(): void };
let container: ReturnType<typeof dom.document.createElement>;
let root: RootLike | null = null;

async function flush(): Promise<void> {
  // useQuery 的异步 resolve 发生在 render 的 act 之外：分帧等待让快照数据落地。
  await act(async () => {
    for (let i = 0; i < 10; i++) await new Promise((r) => setTimeout(r, 10));
  });
}

async function mount(open: boolean): Promise<void> {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  await act(async () => {
    root?.render(
      createElement(
        QueryClientProvider,
        { client: qc },
        createElement(PurchaseDialog, { open, onOpenChange: () => {} }),
      ),
    );
  });
  await flush();
}

// createRoot 在模块加载时拿到的（container 赋值发生在 beforeEach）需要绕过
// lib.dom 参数类型：统一在 beforeEach 里 cast。

const bodyText = (): string => dom.document.body.textContent ?? "";
/** happy-dom 的 DOM 类型与 lib.dom 不兼容，断言面收窄到用到的两个成员。 */
type BtnLike = { textContent?: string | null; click: () => void };
const queryButton = (label: string): BtnLike | null =>
  ([...dom.document.querySelectorAll("button")] as unknown as BtnLike[]).find((b) =>
    b.textContent?.includes(label),
  ) ?? null;

beforeEach(() => {
  dom.document.body.innerHTML = "";
  container = dom.document.createElement("div");
  dom.document.body.appendChild(container);
  root = createRoot(container as never);
});

afterAll(() => {
  root?.unmount?.();
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
});

test("打开弹窗：显示站点套餐目录（4 档，动态张数）", async () => {
  await mount(true);
  const text = bodyText();
  expect(text).toContain("免费版");
  expect(text).toContain("专业版");
  expect(text).toContain("旗舰版");
  expect(text).toContain("团队版");
  // 价格与额度
  expect(text).toContain("¥30");
  expect(text).toContain("1.000M");
  expect(text).toContain(zh("quota.purchase.title"));
});

test("点击套餐进入扫码态：占位二维码 + 即将接入提示，可返回重选", async () => {
  await mount(true);
  const card = queryButton("专业版");
  expect(card).not.toBeNull();
  await act(async () => {
    card!.click();
  });
  const text = bodyText();
  expect(text).toContain(zh("quota.purchase.pay"));
  // 扫码态顶部摘要条：套餐名 + 价格（subtitle 只在选择列表卡片上展示）。
  expect(text).toContain("专业版");
  expect(text).toContain("¥30");
  expect(text).toContain(zh("quota.purchase.comingSoon"));
  // 占位二维码是 SVG 且有定位角（3 组 finder 各 7×7 模块）
  const svg = dom.document.body.querySelector("svg[aria-label='qr-placeholder']");
  expect(svg).not.toBeNull();
  expect(svg!.querySelectorAll("rect").length).toBeGreaterThan(30);

  const back = queryButton(zh("quota.purchase.back"));
  expect(back).not.toBeNull();
  await act(async () => {
    back!.click();
  });
  expect(bodyText()).toContain(zh("quota.purchase.title"));
  expect(bodyText()).toContain("专业版");
});

test("套餐目录为空：显示空态文案，不出卡片", async () => {
  providersData = { providers: [{ ...providersData.providers[0]!, plans: [] }] };
  await mount(true);
  const text = bodyText();
  expect(text).toContain(zh("quota.purchase.empty"));
  expect(text).not.toContain("专业版");
});

test("关闭态：不渲染任何套餐内容", async () => {
  await mount(false);
  expect(bodyText()).not.toContain("专业版");
});
