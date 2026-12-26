/**
 * llama-server 启动前「引擎后端切换失败」的回归测试。
 *
 * 老行为：ensureLlamaBackend() 失败只写一句日志，然后拿旧引擎继续启动 ——
 * 旧引擎若是 CPU 构建，启动命令里的 --n-gpu-layers 999 只会让 llama.cpp 打一句
 * ggml_cuda_init failed 再纯 CPU 跑。用户侧看到的就是"选了 CUDA、GPU 占用 0%"，
 * 而真相淹没在几千行加载日志里。
 * 新行为：明确失败（ok:false + status=error + 日志事件），绝不带病启动。
 */
import { expect, test } from "bun:test";

import { mockModulePartial } from "../test-mocks";
import type * as LlamaEngineModule from "../llama-engine";

// 已装着引擎、但后端切换（下载对应构建）失败 —— 复现"选了 CUDA 却装不上"的现场。
// specifier 相对 src/bun/ 解析（mockModulePartial 的约定）："./llama-engine" 与
// runtimes/llama.ts 里 import 的 "../llama-engine" 是同一个文件。
await mockModulePartial<typeof LlamaEngineModule>("./llama-engine", {
  wantedBackend: () => "cuda",
  resolveLlamaBinary: async () => "C:\\fake\\llama-server.exe",
  ensureLlamaBackend: async () => ({
    ok: false,
    changed: true,
    backend: "cuda",
    error: "下载失败：GitHub 不可达",
  }),
  downloadLlamaEngine: async () => ({ ok: false, error: "下载失败：GitHub 不可达" }),
});

const { LlamaRuntime } = await import("./llama");
const { readAppLogsInMemory } = await import("../app-log");

/**
 * 挑一个当前无人监听的高位端口。
 *
 * start() 的端口预检（isServingOnPort）只认「127.0.0.1:<port>/props 返回 llama-server
 * 特征」——不显式指定端口时它会读真实设置的 SERVER_PORT。开发机上恰好跑着真实
 * 推理服务（用户实例占用默认端口 18080）时，预检会把真实服务误判成"我们的实例
 * 在跑"直接复用并返回 ok:true，测试永远到不了 ensureLlamaBackend 失败分支——
 * 单跑绿、机器上开着应用就红的环境耦合就是这样来的。显式传一个空闲端口，
 * 让测试与真实环境互不干扰。
 */
async function pickFreePort(): Promise<string> {
  for (let i = 0; i < 20; i++) {
    const port = String(40000 + Math.floor(Math.random() * 20000));
    try {
      const res = await fetch(`http://127.0.0.1:${port}/props`, {
        signal: AbortSignal.timeout(500),
      });
      if (!res.ok) return port; // 有 HTTP 服务但不是 llama-server —— 预检不会复用，够用
    } catch {
      return port; // 无人监听 —— 最佳
    }
  }
  return "48619"; // 极端兜底：随机端口池整体被占的概率可忽略
}

test.skipIf(process.platform !== "win32")(
  "后端切换失败：启动明确报错，不拿旧引擎凑合",
  async () => {
    const rt = new LlamaRuntime({ model: "fake-model.gguf", port: await pickFreePort() });
    const result = await rt.start();

    expect(result.ok).toBe(false);
    // 失败原因要透传到用户可见的报错里（"未知错误"等于没修）
    expect(result.error).toContain("cuda");
    expect(result.error).toContain("GitHub 不可达");
    // 状态与 GPU 状态如实反映失败，UI 不会显示"运行中"
    expect(rt.getStatus()).toBe("error");
    expect(rt.getGpuStatus()?.degraded).toBe(true);
    expect(rt.getLastError()).toContain("引擎后端切换为 cuda 构建失败");
    // 没有 spawn 过任何进程 —— 老行为会继续走到 spawnAndWait 拿 CPU 引擎裸奔
    expect(rt.getPid()).toBeUndefined();
    // 日志里留下可排查的痕迹（server 日志 + 应用事件日志各一份）
    expect(rt.getLogs()).toContain("引擎后端切换失败");
    expect(readAppLogsInMemory({ event: "engine.backend.switch_failed" }).length).toBeGreaterThan(
      0,
    );
  },
);
