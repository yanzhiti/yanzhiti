#!/usr/bin/env bun
/**
 * 启动 30B 同传专用翻译模型（Hy-SimulMT-30B-A3B-Interleave 纯文本版）。
 *
 * 用 mmap 模式加载 18.4GB GGUF，物理内存仅占 ~5GB（按需分页，不锁内存）。
 * 启动后自动健康检查，并打印 yanzhiti 同传页要填的配置信息。
 *
 * 用法：bun run scripts/start-simul-mt-30b.ts [--port 8085] [--model <path>]
 *
 * 前置条件：
 *   - 已生成纯文本 GGUF（剥离音频编码器的 766 张量版本）
 *   - llama-server 在 ~/.yanzhiti/local_models/bin/ 下
 */
import { existsSync } from "node:fs";
import { join } from "node:path";
import { homedir } from "node:os";

const home = homedir();
const isWin = process.platform === "win32";
const llamaServer = join(
  home,
  ".yanzhiti",
  "local_models",
  "bin",
  isWin ? "llama-server.exe" : "llama-server",
);
const defaultModel = join(
  home,
  ".lmstudio",
  "models",
  "tencent",
  "Hy-SimulMT-30B-A3B-Interleave-GGUF",
  "Hy-SimulMT-30B-A3B-Interleave-Q4_K_M-text-only.gguf",
);

const args = process.argv.slice(2);
let port = 8085;
let modelFile = defaultModel;
for (let i = 0; i < args.length; i++) {
  if (args[i] === "--port" && args[i + 1]) {
    port = Number(args[i + 1]);
    i++;
  }
  if (args[i] === "--model" && args[i + 1]) {
    modelFile = args[i + 1]!;
    i++;
  }
}

if (!existsSync(llamaServer)) {
  console.error("✗ 找不到 llama-server：", llamaServer);
  console.error("  请先在 yanzhiti 中下载 llama.cpp 运行时。");
  process.exit(1);
}
if (!existsSync(modelFile)) {
  console.error("✗ 找不到 30B 纯文本模型文件：", modelFile);
  console.error("  请先运行 GGUF 音频编码器剥离脚本生成纯文本版本。");
  process.exit(1);
}

async function isPortFree(p: number): Promise<boolean> {
  try {
    const res = await fetch(`http://127.0.0.1:${p}/v1/models`, {
      signal: AbortSignal.timeout(500),
    });
    return !res.ok;
  } catch {
    return true;
  }
}

for (let p = port; p < port + 100; p++) {
  if (await isPortFree(p)) {
    port = p;
    break;
  }
}

console.log(`正在启动 30B 同传模型...`);
console.log(`  模型：${modelFile}`);
console.log(`  端口：${port}`);
console.log(`  参数：-c 512 -b 512 --load-mode mmap -ngl 0（CPU only，按需分页）`);
console.log();

const proc = Bun.spawn(
  [
    llamaServer,
    "-m",
    modelFile,
    "-c",
    "512",
    "-b",
    "512",
    "--load-mode",
    "mmap",
    "--host",
    "127.0.0.1",
    "--port",
    String(port),
    "-ngl",
    "0",
  ],
  { stdout: "inherit", stderr: "inherit" },
);

process.on("SIGINT", () => {
  try {
    proc.kill();
  } catch {
    /* */
  }
  process.exit(0);
});
process.on("SIGTERM", () => {
  try {
    proc.kill();
  } catch {
    /* */
  }
  process.exit(0);
});

let healthy = false;
let modelId = modelFile;
for (let i = 0; i < 45; i++) {
  await new Promise((r) => setTimeout(r, 2000));
  try {
    const res = await fetch(`http://127.0.0.1:${port}/v1/models`, {
      signal: AbortSignal.timeout(3000),
    });
    if (res.ok) {
      const data = (await res.json()) as { data?: { id: string }[] };
      modelId = data.data?.[0]?.id ?? modelFile;
      healthy = true;
      break;
    }
  } catch {
    /* 还在加载 */
  }
}

if (!healthy) {
  console.error("\n✗ 模型启动超时（90 秒内未响应 /v1/models）");
  try {
    proc.kill();
  } catch {
    /* */
  }
  process.exit(1);
}

console.log("\n✅ 30B 同传模型已就绪！");
console.log("\n在 yanzhiti 同声传译页 →「同传模型配置」中填入：");
console.log(`  模型名：${modelId}`);
console.log(`  API 地址：http://127.0.0.1:${port}/v1`);
console.log(`  API Key：（留空）`);
console.log("\n系统会自动检测 interleave 模式并适配。");
console.log("按 Ctrl+C 停止。\n");

await proc.exited;
