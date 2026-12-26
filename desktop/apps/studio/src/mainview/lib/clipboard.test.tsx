import { afterAll, afterEach, expect, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 主视图共享剪贴板通道（navigator → 主进程 RPC 桥）的行为规范。
 *
 * 背景：views:// 下 navigator.clipboard 可能因非安全上下文 / 权限策略不可用
 * （rpc/index.ts 的 webviewClipboardWrite 注释自证），任何只调
 * navigator.clipboard.writeText 且静默 catch 的复制按钮都会"点了没反应"。
 * 必须成立的行为：
 *   1. navigator.clipboard.writeText 可用且成功 → true，不触碰 RPC 桥；
 *   2. navigator.clipboard.writeText 抛异常 → 回落 rpcClient.webviewClipboardWrite；
 *   3. navigator.clipboard 不存在（非安全上下文的典型表现）→ 直接走桥；
 *   4. 桥也不可用（抛异常或 ok=false）→ false（调用方据此反馈失败）。
 */

const dom = new Window({ url: "http://localhost/" });
// 只需要 navigator / window：模块加载期会碰它们。
const savedGlobals = new Map<string, unknown>();
for (const key of ["window", "navigator"] as const) {
  const value = (dom as unknown as Record<string, unknown>)[key];
  if (value === undefined) continue;
  savedGlobals.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = value;
}

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  rpcClient.webviewClipboardWrite = origBridgeWrite;
  rpcClient.webviewClipboardRead = origBridgeRead;
});

/** navigator.clipboard.writeText 的行为；"absent" 表示整个 clipboard 不存在。 */
let navWriteMode: "ok" | "throw" | "absent" = "ok";
/** webviewClipboardWrite（桥）的返回 ok 值；null 表示桥抛异常。 */
let bridgeOk: boolean | null = true;
let bridgeCalls: string[] = [];

// 加载真实 @lib/rpc 前，Electroview 构造时会在 window.__electrobun 上挂收包
// 函数（.hutch/devkit/api/browser/index.ts init()），没有这个桩导入即崩。
// 不设 __electrobunHostSocketPort/__electrobunWebviewId，socket 初始化会直接跳过。
(globalThis.window as unknown as Record<string, unknown>).__electrobun = {
  receiveMessageFromHost() {},
  receiveMessageFromBun() {},
};

// 不用 mock.module 替换 @lib/rpc：那是进程级整体替换，会把残缺的 rpcClient
// 毒化给之后加载的 command-client 等测试（它们 connect 时要从同一个对象拿
// 指挥中心配置，缺方法就再也连不上）。改为直接猴补 rpcClient 的两个剪贴板
// 方法 —— 所有持有者是同一个对象引用，属性变更会传播，注册表零污染。
const realRpc = await import("@lib/rpc");
const rpcClient = realRpc.rpcClient as unknown as Record<string, unknown>;
const origBridgeWrite = rpcClient.webviewClipboardWrite;
const origBridgeRead = rpcClient.webviewClipboardRead;
rpcClient.webviewClipboardWrite = async ({ text }: { text: string }) => {
  bridgeCalls.push(text);
  if (bridgeOk === null) throw new Error("bridge unavailable");
  return { ok: bridgeOk };
};
rpcClient.webviewClipboardRead = async () => {
  if (bridgeOk === null) throw new Error("bridge unavailable");
  return { ok: true, text: "bridge-text" };
};

const { writeClipboardText } = await import("./clipboard");

function stubNavigatorClipboard(mode: "ok" | "throw" | "absent") {
  const value =
    mode === "absent"
      ? undefined
      : {
          writeText: async (text: string) => {
            if (mode === "throw") throw new Error("not allowed");
            return text;
          },
        };
  Object.defineProperty(globalThis.navigator, "clipboard", { value, configurable: true });
}

afterEach(() => {
  bridgeCalls = [];
  navWriteMode = "ok";
  bridgeOk = true;
});

test("navigator 可用且写入成功：true，不触碰桥", async () => {
  stubNavigatorClipboard("ok");
  expect(await writeClipboardText("hello")).toBe(true);
  expect(bridgeCalls).toHaveLength(0);
});

test("navigator 写入抛异常：回落桥", async () => {
  stubNavigatorClipboard("throw");
  expect(await writeClipboardText("hello")).toBe(true);
  expect(bridgeCalls).toEqual(["hello"]);
});

test("navigator.clipboard 不存在：直接走桥", async () => {
  stubNavigatorClipboard("absent");
  expect(await writeClipboardText("hello")).toBe(true);
  expect(bridgeCalls).toEqual(["hello"]);
});

test("navigator 失败且桥返回 ok=false：false", async () => {
  stubNavigatorClipboard("throw");
  bridgeOk = false;
  expect(await writeClipboardText("hello")).toBe(false);
  expect(bridgeCalls).toEqual(["hello"]);
});

test("navigator 失败且桥也抛异常：false", async () => {
  stubNavigatorClipboard("absent");
  bridgeOk = null;
  expect(await writeClipboardText("hello")).toBe(false);
});
