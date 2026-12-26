import { rpcClient } from "@lib/rpc";

/**
 * webview ↔ 主进程 RPC 通道诊断。
 *
 * 背景：BootGate 用 getSettings 探测主进程通道就绪，但探测失败时只显示「连接中」，
 * 分不清是 preload 注入坏了（__electrobun 缺失）还是 RPC 通道坏了（双 Electroview
 * 实例冲突、socket 没连上）。本模块检查 preload 全局变量 + 实调 getSettings，
 * 把结构化结果用 console.error 输出 —— Electrobun dev 模式会把它转发到主进程
 * stdout（前缀 [webview:N]），发布前冒烟脚本靠 grep `[rpc-diag]` 闭环判定通道就绪。
 *
 * 生产构建不转发 console.error，所以零噪声；任何模式下都可从 devtools 调
 * `window.__rpcDiag()` 手动触发。
 */
export interface RpcDiagResult {
  ok: boolean;
  /** 失败阶段：preload 全局变量缺失 / RPC 调用失败 */
  failPhase: "preload" | "rpc" | null;
  preload: {
    hasElectrobun: boolean;
    webviewId: string | null;
    rpcSocketPort: number | null;
    hostSocketPort: number | null;
    hasHostBridge: boolean;
    platform: string | null;
  };
  rpc: {
    getSettingsOk: boolean;
    error: string | null;
    durationMs: number;
  };
  /**
   * views:// 里 navigator.clipboard 的真实可用性。views:// 是自定义协议、
   * 非安全上下文，SecureContext API（clipboard 等）可能整个不存在 —— 复制按钮
   * 只调 navigator.clipboard 且静默 catch 就会"点了没反应"。这里只探测、不改
   * 行为：确凿的可用性证据进 dev 日志，供决定哪些调用点需要主进程桥回落。
   */
  clipboard: {
    hasClipboardObject: boolean;
    hasWriteText: boolean;
    hasReadText: boolean;
    isSecureContext: boolean;
  };
  timestamp: number;
}

/** 跑一次诊断，结果同时通过 console.error 输出（dev → 主进程 stdout）。 */
export async function runRpcDiag(): Promise<RpcDiagResult> {
  const w = globalThis as Record<string, unknown>;

  const preload = {
    hasElectrobun: typeof w.__electrobun === "object" && w.__electrobun !== null,
    webviewId: (w.__electrobunWebviewId as string) ?? null,
    rpcSocketPort: (w.__electrobunRpcSocketPort as number) ?? null,
    hostSocketPort: (w.__electrobunHostSocketPort as number) ?? null,
    hasHostBridge:
      typeof w.__electrobunHostBridge === "object" && w.__electrobunHostBridge !== null,
    platform: (w.__electrobunPlatform as string) ?? null,
  };

  const start = Date.now();
  let getSettingsOk = false;
  let error: string | null = null;
  try {
    await rpcClient.getSettings();
    getSettingsOk = true;
  } catch (e) {
    error = e instanceof Error ? e.message : String(e);
  }
  const durationMs = Date.now() - start;

  const failPhase: RpcDiagResult["failPhase"] = !preload.hasElectrobun
    ? "preload"
    : !getSettingsOk
      ? "rpc"
      : null;

  const nav = globalThis.navigator as Navigator | undefined;
  const clipboard = {
    hasClipboardObject: Boolean(nav?.clipboard),
    hasWriteText: typeof nav?.clipboard?.writeText === "function",
    hasReadText: typeof nav?.clipboard?.readText === "function",
    isSecureContext: Boolean((globalThis as { isSecureContext?: boolean }).isSecureContext),
  };

  const result: RpcDiagResult = {
    ok: failPhase === null,
    failPhase,
    preload,
    rpc: { getSettingsOk, error, durationMs },
    clipboard,
    timestamp: Date.now(),
  };

  console.error(`[rpc-diag] ${JSON.stringify(result)}`);
  return result;
}

let installed = false;

/**
 * 挂载诊断：在 main.tsx 调一次。自动跑一次（fire-and-forget，不阻塞渲染），
 * 并暴露 window.__rpcDiag 供手动调用。幂等，多次调用安全。
 */
export function installRpcDiag(): void {
  if (installed) return;
  installed = true;
  (globalThis as Record<string, unknown>).__rpcDiag = runRpcDiag;
  void runRpcDiag();
}
