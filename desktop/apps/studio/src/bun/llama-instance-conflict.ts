/**
 * llama-server 外部实例冲突检测。
 *
 * ## 为什么要这个
 * App 自己的已启动注册表（model-servers.ts entries）只认**自己起的**服务；
 * 独立脚本 shell 起的 llama-server 不在注册表里。现场：用户之前用 scripts/qwen4
 * 起了 8080 的独立服务，又在 App 里点启动 18080 —— 两个 Qwen4（各 ~12GB 权重 +
 * 11.5GB Engram + KV cache）挤 16GB 内存/显存，第二个在加载阶段 `MoE cache is
 * disabled` + `GGML_ASSERT(ctx->mem_buffer != NULL) failed` 直接崩（exit 9），
 * 报错在 llama.cpp 深处，用户根本想不到是「开了一个重复的自己」。
 *
 * 所以启动前扫一下：有没有**外部** llama-server 正在加载**同一模型文件**，有就
 * 清晰提示并拒绝启动，而不是让用户撞 OOM 或莫名其妙的断言失败。
 *
 * 只检测不动作：绝不擅自杀别人的进程（那可能是用户故意开着的服务）—— 交回上层
 * 决定是提示、复用还是接管。纯函数部分可单测，进程扫描用 proc.ts 的 spawnSync
 * （Windows 上 windowsHide，不弹黑窗）。
 */
import { spawnSync } from "./proc";

export type LlamaInstance = {
  pid: number;
  /** 完整命令行（可能含 -m/--model 路径）。 */
  commandLine: string;
  /** 从命令行解析出的模型路径（若有）。 */
  modelPath?: string;
};

/** 把进程命令行里的模型路径规范化，用于比较：去引号 / 统一斜杠 / 去首尾空白。 */
function normalizePath(p: string): string {
  let s = p.trim();
  // 去掉成对引号（"C:\..." / 'C:\...'）
  if (
    (s.startsWith('"') && s.endsWith('"')) ||
    (s.startsWith("'") && s.endsWith("'"))
  ) {
    s = s.slice(1, -1);
  }
  return s.replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
}

/**
 * 从 llama-server 命令行里抽出 `-m` / `--model` / `--model=...` 的参数值。
 * llama.cpp 两种写法都支持：`-m path`、`--model path`、`--model=path`。
 */
export function extractModelPath(commandLine: string): string | undefined {
  // --model=xxx / -m=xxx
  const eq = commandLine.match(/(?:^|\s)(?:--model|-m)=("[^"]+"|'[^']+'|\S+)/i);
  if (eq?.[1]) return eq[1];
  // -m xxx / --model xxx（--alias、--mmproj 等长参数不能误吃）
  const sp = commandLine.match(/(?:^|\s)(?:--model|-m)\s+("[^"]+"|'[^']+'|\S+)/i);
  return sp?.[1];
}

/** 两个模型路径是否指向同一文件（规范化全路径相等，或 basename 相等兜底）。 */
export function sameModelPath(a: string | undefined, b: string | undefined): boolean {
  if (!a || !b) return false;
  const na = normalizePath(a);
  const nb = normalizePath(b);
  if (na === nb) return true;
  // 不同目录同名文件也算冲突（保守：宁可提示让用户确认，也别漏掉资源争抢）
  const ba = na.split("/").pop();
  const bb = nb.split("/").pop();
  return !!ba && ba === bb;
}

/**
 * 从进程列表里找出与目标模型冲突的外部 llama-server 实例。
 * `excludePid`：自己这边实例的 pid（若已知），排除掉，避免自查。
 */
export function findConflictingLlamaInstances(
  processes: LlamaInstance[],
  targetModel: string,
  excludePid?: number,
): LlamaInstance[] {
  return processes.filter((p) => {
    if (excludePid && p.pid === excludePid) return false;
    return sameModelPath(p.modelPath ?? extractModelPath(p.commandLine), targetModel);
  });
}

/** 解析 `ps -eo pid=,command=` 的一行（macOS / Linux）。 */
function parsePsLine(line: string): LlamaInstance | null {
  const m = line.trim().match(/^(\d+)\s+(.*)$/);
  if (!m) return null;
  const commandLine = m[2] ?? "";
  if (!/llama-server/i.test(commandLine)) return null;
  return { pid: Number(m[1]), commandLine, modelPath: extractModelPath(commandLine) };
}

/**
 * 扫描当前机器上正在运行的 llama-server 进程（只列出带模型路径的）。
 * 失败（权限 / 命令不存在）时返回空数组——检测是尽力而为，绝不能因为探测失败
 * 就阻止用户启动；真正的冲突由下面的 OOM 防护兜底。
 */
export function scanLlamaServerProcesses(): LlamaInstance[] {
  try {
    if (process.platform === "win32") {
      const ps = 'Get-CimInstance Win32_Process -Filter "Name=\'llama-server.exe\'" | ForEach-Object { "$($_.ProcessId)`t$($_.CommandLine)" }';
      const r = spawnSync({
        cmd: ["powershell", "-NoProfile", "-Command", ps],
        stdin: "ignore",
        stdout: "pipe",
        stderr: "pipe",
        timeout: 5000,
      });
      if (r.exitCode !== 0) return [];
      const out = r.stdout?.toString("utf8") ?? "";
      const result: LlamaInstance[] = [];
      for (const line of out.split(/\r?\n/)) {
        const tab = line.indexOf("\t");
        if (tab < 0) continue;
        const pid = Number(line.slice(0, tab).trim());
        const commandLine = line.slice(tab + 1).trim();
        if (pid > 0 && commandLine) {
          result.push({ pid, commandLine, modelPath: extractModelPath(commandLine) });
        }
      }
      return result;
    }
    // macOS / Linux
    const r = spawnSync({
      cmd: ["ps", "-eo", "pid=,command="],
      stdin: "ignore",
      stdout: "pipe",
      stderr: "pipe",
      timeout: 5000,
    });
    if (r.exitCode !== 0) return [];
    const out = r.stdout?.toString("utf8") ?? "";
    return out
      .split(/\r?\n/)
      .map(parsePsLine)
      .filter((x): x is LlamaInstance => x !== null);
  } catch {
    return [];
  }
}

/** 人类可读的冲突提示（给 UI / 日志用）。 */
export function conflictMessage(conflicts: LlamaInstance[]): string {
  if (conflicts.length === 0) return "";
  const ids = conflicts.map((c) => `#${c.pid}`).join("、");
  return (
    `检测到已有 ${conflicts.length} 个 llama-server 实例正在加载同一模型（进程 ${ids}）。` +
    `本机内存/显存有限，重复启动会导致加载失败（GGML_ASSERT / MoE cache disabled）。` +
    `请先停止那些实例，或直接使用它们提供的服务，再启动当前模型。`
  );
}
