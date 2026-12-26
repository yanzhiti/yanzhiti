/**
 * 10 轮用户视角端到端测试：知识库「代码库 Wiki」功能。
 *
 * 测试从用户操作的角度出发，模拟完整的用户旅程：
 * 1. 打开知识库文档页 → 空状态看到 5 个入口卡片（含"代码库 Wiki"）
 * 2. 点击"代码库 Wiki"卡片 → 弹窗打开 → 显示弹窗标题和说明
 * 3. OpenWiki 未安装 → 显示"安装"按钮 → 点击安装 → 安装成功
 * 4. OpenWiki 已安装 → 选择目录 → 添加到知识库
 * 5. 文档列表出现 codebase 类型文档 → 显示名称
 * 6. 文档处理中 → 显示 pending 状态
 * 7. 文档处理完成 → 显示 ready 状态 + 分块数量
 * 8. 文档处理失败 → 显示 error 信息 + 重试耗尽提示
 * 9. 重新处理（reingest）已完成的文档
 * 10. 删除 codebase 文档 → 确认删除
 *
 * 技术说明：使用 happy-dom 提供真实 DOM（Radix Dialog/Portal 依赖），
 * RPC 层 mock 为固定实现，i18n 用 zh 字典。Radix Dialog 通过 Portal
 * 渲染到 document.body，所以断言需要查整个 body 而非容器。
 */
import { afterAll, beforeEach, expect, mock, test, describe } from "bun:test";
import { Window } from "happy-dom";

// ---------------------------------------------------------------------------
// happy-dom 全局注入（Radix Dialog / Portal 需要）
// ---------------------------------------------------------------------------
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

// ---------------------------------------------------------------------------
// RPC mock：模拟后端所有 RPC 调用
// ---------------------------------------------------------------------------
type DocStatus = "pending" | "parsing" | "chunking" | "embedding" | "ready" | "failed";

interface MockDoc {
  id: number;
  kbId: number;
  name: string;
  kind: string;
  sourcePath: string | null;
  url: string | null;
  repoPath: string | null;
  sizeBytes: number | null;
  charCount: number | null;
  chunkCount: number;
  embeddedCount: number;
  status: DocStatus;
  error: string | null;
  contentHash: string | null;
  indexedAt: number | null;
  createdAt: number | null;
  updatedAt: number | null;
  job: { state: string; attempts: number; maxAttempts: number } | null;
}

const mockState = {
  openwikiInstalled: false,
  openwikiVersion: null as string | null,
  docs: [] as MockDoc[],
  nextDocId: 1,
  addCodebaseCalls: [] as Array<{ kbId: number; repoPath: string }>,
  installCalls: 0,
  reingestCalls: [] as number[],
  retryCalls: [] as number[],
  deleteCalls: [] as number[],
  openFileDialogResult: { paths: [] as string[], error: null as string | null },
  reset() {
    this.openwikiInstalled = false;
    this.openwikiVersion = null;
    this.docs = [];
    this.nextDocId = 1;
    this.addCodebaseCalls = [];
    this.installCalls = 0;
    this.reingestCalls = [];
    this.retryCalls = [];
    this.deleteCalls = [];
    this.openFileDialogResult = { paths: [], error: null };
  },
};

mock.module("@lib/rpc", () => ({
  rpcClient: {
    kbDocList: async ({ kbId }: { kbId: number }) => {
      return { docs: mockState.docs.filter((d) => d.kbId === kbId) };
    },
    kbAddCodebase: async ({ kbId, repoPath }: { kbId: number; repoPath: string }) => {
      mockState.addCodebaseCalls.push({ kbId, repoPath });
      const doc: MockDoc = {
        id: mockState.nextDocId++,
        kbId,
        name: repoPath.split(/[\\/]/).pop() || "codebase",
        kind: "codebase",
        sourcePath: null,
        url: null,
        repoPath,
        sizeBytes: null,
        charCount: null,
        chunkCount: 0,
        embeddedCount: 0,
        status: "pending",
        error: null,
        contentHash: null,
        indexedAt: null,
        createdAt: Date.now(),
        updatedAt: Date.now(),
        job: { state: "queued", attempts: 0, maxAttempts: 3 },
      };
      mockState.docs.push(doc);
      return { doc };
    },
    kbOpenwikiStatus: async () => {
      return {
        installed: mockState.openwikiInstalled,
        version: mockState.openwikiVersion,
      };
    },
    kbInstallOpenwiki: async () => {
      mockState.installCalls++;
      mockState.openwikiInstalled = true;
      mockState.openwikiVersion = "0.1.0";
      return { ok: true };
    },
    kbDocReingest: async ({ id }: { id: number }) => {
      mockState.reingestCalls.push(id);
      const doc = mockState.docs.find((d) => d.id === id);
      if (doc) {
        doc.status = "pending";
        doc.job = { state: "queued", attempts: 0, maxAttempts: 3 };
      }
      return { ok: true };
    },
    kbDocRetry: async ({ id }: { id: number }) => {
      mockState.retryCalls.push(id);
      const doc = mockState.docs.find((d) => d.id === id);
      if (doc) {
        doc.status = "pending";
        doc.error = null;
        doc.job = { state: "queued", attempts: 0, maxAttempts: 3 };
      }
      return { ok: true };
    },
    kbDocDelete: async ({ id }: { id: number }) => {
      mockState.deleteCalls.push(id);
      mockState.docs = mockState.docs.filter((d) => d.id !== id);
      return { ok: true };
    },
    kbEmbedMissing: async () => ({ ok: true }),
    kbChunks: async (_opts: { docId: number }) => {
      return { chunks: [] };
    },
    openFileDialog: async (_opts: Record<string, unknown>) => {
      return mockState.openFileDialogResult;
    },
  },
}));

// ---------------------------------------------------------------------------
// 导入测试组件
// ---------------------------------------------------------------------------
const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { KbDocsTab } = await import("./docs-tab");
const { translate } = await import("../../../shared/i18n");

const zh = (key: string, params?: Record<string, string>) => translate("zh", key, params);

// ---------------------------------------------------------------------------
// 辅助函数
// ---------------------------------------------------------------------------

const mockKb = {
  id: 1,
  name: "测试知识库",
  description: null,
  embeddingModel: "bge-m3",
  embeddingBase: "http://127.0.0.1:8123",
  embeddingApiKey: "",
  embeddingDim: 1024,
  rerankModel: "",
  rerankBase: "",
  rerankApiKey: "",
  chunkSize: 512,
  chunkOverlap: 64,
  topK: 5,
  minScore: 0.3,
  expandNeighbors: false,
  mcpExposed: false,
  evalSet: null,
  docCount: 0,
  chunkCount: 0,
  embeddedCount: 0,
  createdAt: Date.now(),
  updatedAt: Date.now(),
};

/** 等待异步操作完成（query 解析 / 微任务 / requestAnimationFrame） */
const flush = (ms = 60) =>
  act(async () => {
    await new Promise((r) => setTimeout(r, ms));
  });

async function renderDocsTab(): Promise<{
  container: HTMLDivElement;
  root: ReturnType<typeof createRoot>;
  text: () => string;
  unmount: () => Promise<void>;
  /** 在整个 document.body 中查找包含指定文本的可点击元素并点击 */
  clickByText: (text: string) => boolean;
  /** 在整个 document.body 中查找按钮（含 tooltip/title 属性） */
  findButton: (selector: string) => HTMLButtonElement | null;
}> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0, staleTime: 0 } },
  });
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(QueryClientProvider, { client }, createElement(KbDocsTab, { kb: mockKb })),
    );
  });
  // 等待 query 解析后组件重渲染
  await flush();

  return {
    container,
    root,
    text: () => document.body.textContent ?? "",
    unmount: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
    clickByText: (t: string): boolean => {
      const els = Array.from(document.querySelectorAll("button, [role='button']"));
      const el = els.find((b) => b.textContent?.includes(t));
      if (el) {
        act(() => {
          (el as HTMLButtonElement).click();
        });
        return true;
      }
      return false;
    },
    findButton: (selector: string): HTMLButtonElement | null => {
      // 先试 title 属性，再试 aria-label
      return (
        document.querySelector(`button[title="${selector}"]`) ??
        document.querySelector(`button[aria-label="${selector}"]`)
      );
    },
  };
}

// ---------------------------------------------------------------------------
// 清理 & 还原
// ---------------------------------------------------------------------------

beforeEach(() => {
  mockState.reset();
  // 清理 body 中残留的 Portal DOM
  document.body.innerHTML = "";
});

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

// ---------------------------------------------------------------------------
// 10 轮用户视角测试
// ---------------------------------------------------------------------------

describe("知识库「代码库 Wiki」功能 — 10 轮用户视角测试", () => {
  test("第1轮：空状态页显示「代码库 Wiki」入口卡片", async () => {
    const { text, unmount } = await renderDocsTab();
    // 空状态应该显示 SourceTiles，包含 5 个入口
    expect(text()).toContain(zh("kb.docs.addCodebase"));
    expect(text()).toContain(zh("kb.docs.tileCodebaseDesc"));
    // 其他 4 个入口也在
    expect(text()).toContain(zh("kb.docs.addFile"));
    expect(text()).toContain(zh("kb.docs.addFolder"));
    expect(text()).toContain(zh("kb.docs.addNote"));
    expect(text()).toContain(zh("kb.docs.addWeb"));
    await unmount();
  });

  test("第2轮：点击「代码库 Wiki」→ 弹窗打开 → 显示弹窗标题和说明", async () => {
    const { clickByText, text, unmount } = await renderDocsTab();
    // 点击"代码库 Wiki"入口（SourceTiles 里的按钮）
    const clicked = clickByText(zh("kb.docs.addCodebase"));
    expect(clicked).toBe(true);
    // 等待弹窗渲染
    await flush();
    // 弹窗应该打开，显示弹窗标题和描述
    expect(text()).toContain(zh("kb.codebase.desc"));
    // 应该显示说明文字
    expect(text()).toContain(zh("kb.codebase.hint"));
    await unmount();
  });

  test("第3轮：OpenWiki 未安装 → 显示「安装」按钮 → 点击安装 → 安装成功", async () => {
    const { clickByText, text, unmount } = await renderDocsTab();
    // 打开弹窗
    clickByText(zh("kb.docs.addCodebase"));
    await flush();
    // 等待 OpenWiki 状态查询完成
    await flush();
    // 应该显示"未安装"状态
    expect(text()).toContain(zh("kb.codebase.notInstalled"));
    // 应该显示安装按钮
    expect(text()).toContain(zh("kb.codebase.installBtn"));
    // 点击安装
    clickByText(zh("kb.codebase.installBtn"));
    await flush();
    // 安装被调用
    expect(mockState.installCalls).toBe(1);
    // 安装成功后应该显示已安装
    await flush();
    expect(text()).toContain(zh("kb.codebase.installed"));
    await unmount();
  });

  test("第4轮：OpenWiki 已安装 → 选择目录 → 添加到知识库", async () => {
    // 预设 OpenWiki 已安装
    mockState.openwikiInstalled = true;
    mockState.openwikiVersion = "0.2.0";
    // 预设文件选择器返回一个目录
    mockState.openFileDialogResult = {
      paths: ["/home/user/my-project"],
      error: null,
    };

    const { clickByText, text, unmount } = await renderDocsTab();
    // 打开弹窗
    clickByText(zh("kb.docs.addCodebase"));
    await flush();
    await flush();
    // 应该显示已安装
    expect(text()).toContain(zh("kb.codebase.installed"));
    // 点击"添加到知识库"
    const added = clickByText(zh("kb.codebase.add"));
    expect(added).toBe(true);
    await flush();
    // kbAddCodebase 应被调用
    expect(mockState.addCodebaseCalls.length).toBe(1);
    expect(mockState.addCodebaseCalls[0]!.kbId).toBe(1);
    expect(mockState.addCodebaseCalls[0]!.repoPath).toBe("/home/user/my-project");
    await unmount();
  });

  test("第5轮：添加后文档列表出现 codebase 类型文档 → 显示名称", async () => {
    // 预设已有一个 codebase 文档
    mockState.docs.push({
      id: 1,
      kbId: 1,
      name: "my-project",
      kind: "codebase",
      sourcePath: null,
      url: null,
      repoPath: "/home/user/my-project",
      sizeBytes: null,
      charCount: 1200,
      chunkCount: 5,
      embeddedCount: 3,
      status: "ready",
      error: null,
      contentHash: "abc123",
      indexedAt: Date.now(),
      createdAt: Date.now(),
      updatedAt: Date.now(),
      job: null,
    });

    const { text, unmount } = await renderDocsTab();
    // 文档列表应该显示文档名
    expect(text()).toContain("my-project");
    // 应该显示 ready 状态
    expect(text()).toContain(zh("kb.status.ready"));
    // 工具条应该显示"代码库 Wiki"按钮（有数据时的工具条）
    expect(text()).toContain(zh("kb.docs.addCodebase"));
    await unmount();
  });

  test("第6轮：文档处理中 → 显示 pending 状态", async () => {
    mockState.docs.push({
      id: 2,
      kbId: 1,
      name: "processing-repo",
      kind: "codebase",
      sourcePath: null,
      url: null,
      repoPath: "/home/user/processing-repo",
      sizeBytes: null,
      charCount: null,
      chunkCount: 0,
      embeddedCount: 0,
      status: "pending",
      error: null,
      contentHash: null,
      indexedAt: null,
      createdAt: Date.now(),
      updatedAt: Date.now(),
      job: { state: "queued", attempts: 0, maxAttempts: 3 },
    });

    const { text, unmount } = await renderDocsTab();
    expect(text()).toContain("processing-repo");
    // pending 状态应该显示对应文本
    expect(text()).toContain(zh("kb.status.pending"));
    await unmount();
  });

  test("第7轮：文档处理完成 → 显示 ready 状态 + 分块数量", async () => {
    mockState.docs.push({
      id: 3,
      kbId: 1,
      name: "completed-repo",
      kind: "codebase",
      sourcePath: null,
      url: null,
      repoPath: "/home/user/completed-repo",
      sizeBytes: null,
      charCount: 5000,
      chunkCount: 20,
      embeddedCount: 20,
      status: "ready",
      error: null,
      contentHash: "def456",
      indexedAt: Date.now(),
      createdAt: Date.now(),
      updatedAt: Date.now(),
      job: null,
    });

    const { text, unmount } = await renderDocsTab();
    expect(text()).toContain("completed-repo");
    expect(text()).toContain(zh("kb.status.ready"));
    // 应该显示分块数量
    expect(text()).toContain(zh("kb.docs.chunkCounts", { embedded: "20", total: "20" }));
    await unmount();
  });

  test("第8轮：文档处理失败 → 显示 error 信息 + 重试耗尽提示", async () => {
    mockState.docs.push({
      id: 4,
      kbId: 1,
      name: "failed-repo",
      kind: "codebase",
      sourcePath: null,
      url: null,
      repoPath: "/home/user/failed-repo",
      sizeBytes: null,
      charCount: null,
      chunkCount: 0,
      embeddedCount: 0,
      status: "failed",
      error: "OpenWiki 生成失败：npm install -g openwiki 未安装",
      contentHash: null,
      indexedAt: null,
      createdAt: Date.now(),
      updatedAt: Date.now(),
      job: { state: "failed", attempts: 3, maxAttempts: 3 },
    });

    const { text, unmount } = await renderDocsTab();
    expect(text()).toContain("failed-repo");
    expect(text()).toContain(zh("kb.status.failed"));
    // 应该显示错误信息
    expect(text()).toContain("OpenWiki 生成失败");
    // 应该显示重试已耗尽的提示
    expect(text()).toContain(zh("kb.docs.retryExhausted"));
    await unmount();
  });

  test("第9轮：重新处理（reingest）已完成的 codebase 文档", async () => {
    mockState.docs.push({
      id: 5,
      kbId: 1,
      name: "reingest-repo",
      kind: "codebase",
      sourcePath: null,
      url: null,
      repoPath: "/home/user/reingest-repo",
      sizeBytes: null,
      charCount: 3000,
      chunkCount: 15,
      embeddedCount: 15,
      status: "ready",
      error: null,
      contentHash: "ghi789",
      indexedAt: Date.now(),
      createdAt: Date.now(),
      updatedAt: Date.now(),
      job: null,
    });

    const { container, text, unmount } = await renderDocsTab();
    expect(text()).toContain("reingest-repo");

    // DocRow 里的操作按钮组有 4 个按钮：chunks / (retry, only if failed) / reingest / delete
    // 对 ready 文档，按钮顺序是：chunks(list) → reingest(refresh) → delete(trash)
    // reingest 是倒数第二个按钮
    const docRow = Array.from(container.querySelectorAll("[class*='group/doc']"))[0]!;
    expect(docRow).toBeDefined();
    const actionBtns = docRow.querySelectorAll("button");
    // ready 文档：3 个操作按钮（chunks + reingest + delete）
    expect(actionBtns.length).toBeGreaterThanOrEqual(3);
    // reingest 是第 2 个按钮（index 1，因为 chunks 是第 0 个）
    const reingestBtn = actionBtns[1]!;

    // 点击 reingest
    act(() => {
      reingestBtn.click();
    });
    await flush();

    // reingest 应被调用
    expect(mockState.reingestCalls).toContain(5);
    await unmount();
  });

  test("第10轮：删除 codebase 文档 → 确认删除 → 文档从列表消失", async () => {
    mockState.docs.push({
      id: 6,
      kbId: 1,
      name: "delete-repo",
      kind: "codebase",
      sourcePath: null,
      url: null,
      repoPath: "/home/user/delete-repo",
      sizeBytes: null,
      charCount: 2000,
      chunkCount: 10,
      embeddedCount: 10,
      status: "ready",
      error: null,
      contentHash: "jkl012",
      indexedAt: Date.now(),
      createdAt: Date.now(),
      updatedAt: Date.now(),
      job: null,
    });

    const { container, text, unmount } = await renderDocsTab();
    expect(text()).toContain("delete-repo");

    // DocRow 操作按钮：ready 文档有 3 个按钮（chunks + reingest + delete）
    // delete 是最后一个按钮
    const docRow = Array.from(container.querySelectorAll("[class*='group/doc']"))[0]!;
    expect(docRow).toBeDefined();
    const actionBtns = docRow.querySelectorAll("button");
    expect(actionBtns.length).toBeGreaterThanOrEqual(3);
    const deleteBtn = actionBtns[actionBtns.length - 1]!;

    // 点击删除 → 弹出确认对话框
    act(() => {
      deleteBtn.click();
    });
    await flush();

    // 应该显示删除确认弹窗
    expect(text()).toContain(zh("kb.docs.deleteTitle"));
    expect(text()).toContain(zh("kb.docs.deleteBody"));

    // 找到确认删除按钮（弹窗里的 destructive 按钮，含"删除"文本）
    // Dialog 通过 Portal 渲染到 document.body，所以在全局查
    // shadcn Button 渲染为 data-variant="destructive"
    const allBtns = Array.from(document.querySelectorAll("button"));
    const confirmBtn = allBtns.find(
      (b) =>
        b.textContent?.includes(zh("common.delete")) &&
        b.getAttribute("data-variant") === "destructive",
    );
    expect(confirmBtn).not.toBeUndefined();

    // 点击确认删除
    act(() => {
      (confirmBtn as HTMLButtonElement).click();
    });
    await flush();

    // delete 应被调用
    expect(mockState.deleteCalls).toContain(6);
    // 文档应该从 mockState 中被移除
    expect(mockState.docs.find((d) => d.id === 6)).toBeUndefined();
    await unmount();
  });

  test("第11轮（附加）：「选择代码库目录」按钮独立操作 → 选完显示已选目录", async () => {
    // 预设文件选择器返回一个目录
    mockState.openFileDialogResult = {
      paths: ["/home/user/my-repo"],
      error: null,
    };

    const { clickByText, text, unmount } = await renderDocsTab();
    // 打开弹窗
    clickByText(zh("kb.docs.addCodebase"));
    await flush();
    await flush();

    // 点击"选择代码库目录"按钮
    const picked = clickByText(zh("kb.codebase.chooseDir"));
    expect(picked).toBe(true);
    await flush();

    // 应该显示已选目录
    expect(text()).toContain(zh("kb.codebase.selectedDir"));
    expect(text()).toContain("/home/user/my-repo");
    await unmount();
  });

  test("第12轮（附加）：文件选择器返回 error → 显示错误信息", async () => {
    // 预设文件选择器返回错误
    mockState.openFileDialogResult = {
      paths: [],
      error: "Failed to open dialog",
    };

    const { clickByText, text, unmount } = await renderDocsTab();
    // 打开弹窗
    clickByText(zh("kb.docs.addCodebase"));
    await flush();
    await flush();

    // 点击"选择代码库目录"按钮
    clickByText(zh("kb.codebase.chooseDir"));
    await flush();

    // 应该显示错误信息（不静默吞掉）
    expect(text()).toContain("Failed to open dialog");
    await unmount();
  });

  test("第13轮（附加）：未选目录直接点「添加到知识库」→ 自动打开文件选择器", async () => {
    // 预设 OpenWiki 已安装
    mockState.openwikiInstalled = true;
    mockState.openwikiVersion = "1.0.0";
    // 预设文件选择器返回一个目录
    mockState.openFileDialogResult = {
      paths: ["/home/user/auto-pick"],
      error: null,
    };

    const { clickByText, unmount } = await renderDocsTab();
    // 打开弹窗
    clickByText(zh("kb.docs.addCodebase"));
    await flush();
    await flush();

    // 不选目录，直接点"添加到知识库"
    const added = clickByText(zh("kb.codebase.add"));
    expect(added).toBe(true);
    await flush();

    // kbAddCodebase 应被调用（mutation 内部先打开文件选择器再添加）
    expect(mockState.addCodebaseCalls.length).toBe(1);
    expect(mockState.addCodebaseCalls[0]!.repoPath).toBe("/home/user/auto-pick");
    await unmount();
  });
});
