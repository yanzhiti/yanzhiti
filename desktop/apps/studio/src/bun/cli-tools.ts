/**
 * 原生搜索 CLI（ripgrep）的解析与执行封装。
 *
 * 为什么：`grep` / `glob` 工具的 JS 实现（walkDir + 逐文件 readFileSync）在
 * 大仓库上又慢又费 Token；ripgrep 是单二进制的同类工具，毫秒级完成，且默认
 * 尊重 .gitignore（node_modules 等天然排除）。这里不把 rg 打进安装包 —— 而是
 * 按下面的检测链找一台机器上**已经有的** rg（开发者机器大多装过），找不到就
 * 安静地回退 JS 实现（调用方负责），**任何情况下不报错、不阻塞**。
 *
 * 检测链（先到先得）：
 * 1. 设置项 `AGENT_CLI_RG_PATH`（用户显式指定的绝对路径）；
 * 2. 数据目录 `engines/cli/rg[.exe]`（用户手动放的，与 engines/ 下其他引擎同位）;
 * 3. `node_modules/@vscode/ripgrep/bin/rg`（开发环境装了该包时）；
 * 4. PATH 里能跑通 `rg --version` 的 rg。
 *
 * 结果进程级缓存（检测要试跑一次 rg，不能每条搜索都来一遍）。
 */
import { existsSync } from "fs";
import { join } from "path";

import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import { getDataDir } from "./paths";
import { killProcessTree } from "./runtimes/proc";
import { spawn, spawnSync } from "./proc";

/** Windows 上的可执行名要带扩展名，其他平台裸名。 */
const RG_NAME = process.platform === "win32" ? "rg.exe" : "rg";

/**
 * 候选路径列表（按优先级）。独立成函数主要是为了可测 —— 测试不必真装 rg。
 */
export function ripgrepCandidates(): string[] {
  const out: string[] = [];
  try {
    const configured = getSetting("AGENT_CLI_RG_PATH");
    if (configured?.trim()) out.push(configured.trim());
  } catch {
    // 设置表不可用（极早期 / 独立进程）：跳过这一档，不影响后面的检测。
  }
  out.push(join(getDataDir("engines", "cli"), RG_NAME));
  // import.meta.dir 是主进程 bundle 目录（源码运行 = src/bun，打包后 = bun/），
  // node_modules 在项目根 / app 根，都在向上两层的范围里。
  for (const base of [
    import.meta.dir,
    join(import.meta.dir, ".."),
    join(import.meta.dir, "..", ".."),
  ]) {
    out.push(join(base, "node_modules", "@vscode", "ripgrep", "bin", RG_NAME));
  }
  return out;
}

let cachedRipgrep: string | null | undefined;

/** 试跑一个候选：要求能启动且 `--version` 输出像 ripgrep（防同名假货）。 */
function probeRipgrep(candidate: string): boolean {
  try {
    // spawnSync 是阻塞调用，异常候选会卡住事件循环；加 5s 超时兜底。
    const proc = spawnSync([candidate, "--version"], {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "ignore",
      timeout: 5_000,
    });
    if (proc.exitCode !== 0) return false;
    const out = new TextDecoder().decode(proc.stdout ?? new Uint8Array());
    return /ripgrep \d/i.test(out);
  } catch {
    return false;
  }
}

/**
 * 解析可用的 ripgrep。返回绝对路径（或 PATH 可执行名 "rg"）；不可用返回 null。
 * 结果缓存；`force` 供测试与「用户改了设置项之后」重测。
 */
export function resolveRipgrep(force = false): string | null {
  if (!force && cachedRipgrep !== undefined) return cachedRipgrep;
  for (const candidate of [...ripgrepCandidates(), "rg"]) {
    // 绝对路径候选先 existsSync 粗筛（省一次 spawn）；裸名 "rg" 交给 PATH 探测。
    if (candidate !== "rg" && !existsSync(candidate)) continue;
    if (probeRipgrep(candidate)) {
      cachedRipgrep = candidate;
      return candidate;
    }
  }
  cachedRipgrep = null;
  return null;
}

/** 测试用：重置缓存。 */
export function resetRipgrepCache(): void {
  cachedRipgrep = undefined;
}

/**
 * JS 正则语法里 ripgrep（Rust regex）不支持、必须回退 JS 实现的模式：
 * 环视（lookahead / lookbehind）与反向引用。其余常用子集（字符类、量词、
 * 分组、命名分组、`\b`、`\p{...}`）两边语义一致。
 */
export function ripgrepPatternSupported(pattern: string): boolean {
  // 先去掉空白再检测：既覆盖 "(? =)" 这类带空格的写法，也不受模式里的
  // 多行排版干扰。四种环视：(?= (?! (?<= (?<!；注意 (?<name>…) 是命名分组
  // （支持），不能被 "<" 一并误伤 —— 所以 lookbehind 必须看到 "<=" 或 "<!"。
  const compact = pattern.replace(/\s+/g, "");
  if (/\(\?(?:=|!|<=|<!)/.test(compact)) return false;
  return !/\\[1-9]/.test(compact); // \1 反向引用
}

export type RipgrepRunResult = {
  /** 0 = 有匹配；1 = 无匹配；2 = rg 自身报错（正则语法等）；-1 = 超时 / 启动失败。 */
  code: number;
  stdout: string;
  stderr: string;
  timedOut: boolean;
};

/** rg 输出的内存硬上限：超限杀进程、丢弃尾部（调用方最终还会做展示层截断）。 */
const RG_MAX_OUTPUT_BYTES = 2 * 1024 * 1024;

/**
 * 跑一条 rg 命令。参数是**数组**（不经 shell，模式串再怪也只是 rg 的参数，
 * 不存在注入面）；带超时与输出上限。超时/超限按 rg 的崩溃处理（code 2 回退 JS）。
 */
export async function runRipgrep(
  args: string[],
  options: { cwd?: string; timeoutMs?: number } = {},
): Promise<RipgrepRunResult> {
  const rg = resolveRipgrep();
  if (!rg) return { code: -1, stdout: "", stderr: "ripgrep not available", timedOut: false };
  const timeoutMs = options.timeoutMs ?? 30_000;
  try {
    const proc = spawn([rg, ...args], {
      cwd: options.cwd,
      stdout: "pipe",
      stderr: "pipe",
      stdin: "ignore",
      detached: process.platform !== "win32",
    });
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      killProcessTree(proc, "SIGKILL");
    }, timeoutMs);
    try {
      const [stdout, stderr] = await Promise.all([
        readCapped(proc.stdout),
        readCapped(proc.stderr),
      ]);
      const code = await proc.exited;
      if (timedOut) {
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.cli.rg_timeout",
          message: `ripgrep 超时（${timeoutMs}ms）：${args.join(" ").slice(0, 200)}`,
        });
        return { code: -1, stdout: "", stderr: "ripgrep timed out", timedOut: true };
      }
      return { code, stdout, stderr, timedOut: false };
    } finally {
      clearTimeout(timer);
    }
  } catch (e) {
    return {
      code: -1,
      stdout: "",
      stderr: e instanceof Error ? e.message : String(e),
      timedOut: false,
    };
  }
}

/** 读流但设字节上限，超限即停止读取（调用方拿到的是截断后的输出）。 */
async function readCapped(
  stream: ReadableStream<Uint8Array> | number | undefined,
): Promise<string> {
  if (!stream || typeof stream === "number") return "";
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  const chunks: Uint8Array[] = [];
  let total = 0;
  let capped = false;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value) continue;
      total += value.length;
      chunks.push(value);
      if (total >= RG_MAX_OUTPUT_BYTES) {
        capped = true;
        break;
      }
    }
  } catch {
    // 流被杀 / 取消：保留已读部分
  } finally {
    await reader.cancel().catch(() => {});
  }
  const text = chunks.map((c) => decoder.decode(c, { stream: true })).join("") + decoder.decode();
  return capped ? `${text}\n[输出超过 ${RG_MAX_OUTPUT_BYTES} 字节，已截断]` : text;
}
