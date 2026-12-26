/**
 * verify 工具的核心逻辑：项目类型探测 + 白名单命令执行 + 失败摘要提取。
 *
 * 这个模块解决闭环里最常断的一环 ——「改完 → 验证 → 再改」。没有它时模型改完
 * 代码经常直接交差（或者用裸 bash 跑一条命令、在几百行输出里翻失败原因）；
 * verify 把"跑什么命令"（按项目类型探测）和"失败在哪"（结构化摘要）都收进来，
 * 模型只需要选 scope：lint / typecheck / test。
 *
 * 安全模型：**命令一律由探测器从固定模板生成**（`<包管理器> run <脚本名>` /
 * `cargo test` / `make lint` 这类枚举组合），模型与用户都不能往里注入命令文本；
 * 脚本名还要过 `SCRIPT_NAME_RE` 字符白名单（防仓库作者把 shell 元字符写进
 * package.json 的脚本名）。执行走与 bash 工具相同的 shell 解析、进程组杀死与
 * 输出读取路径，但不做沙箱包装 —— lint/test 类命令写工作区外的场景罕见，
 * 而沙箱后端的平台差异会让 verify 在部分机器上神秘失败，可靠性优先。
 *
 * 工具定义（createVerifyTool）在 agent-tools.ts —— 那里能拿到 ToolContext
 * （权限/路径校验）与工具注册表，这里保持纯逻辑 + 执行器，方便单测。
 */
import { existsSync, readFileSync } from "fs";
import { join } from "path";

import { augmentPath, resolveShell } from "./agent-sandbox";
import { killProcessTree, readOutputBounded } from "./runtimes/proc";
import { spawn } from "./proc";

export type VerifyScope = "lint" | "typecheck" | "test";

export const VERIFY_SCOPES: VerifyScope[] = ["lint", "typecheck", "test"];

export type VerifyEcosystem = "node" | "python" | "rust" | "go" | "make";

/**
 * 一个生态探测出的验证命令。命令字符串**只**来自本文件的模板，
 * 不接受外部输入 —— 这是 verify 免于命令注入的全部依据。
 */
export type VerifyPlan = {
  ecosystem: VerifyEcosystem;
  commands: Partial<Record<VerifyScope, string>>;
};

/**
 * node 脚本名的字符白名单：package.json 的脚本是仓库作者写的任意字符串，
 * 语义上只是个名字，但拼进 `${manager} run <name>` 后会被 shell 解析 ——
 * 名字里带 `;` / `&&` / 反引号就是注入。只放行安全的名字字符。
 */
const SCRIPT_NAME_RE = /^[a-zA-Z0-9][a-zA-Z0-9:_-]*$/;

/** 读文件为字符串；读不到（权限/编码）返回 null 而不是抛。 */
function readText(file: string): string | null {
  try {
    return readFileSync(file, "utf8");
  } catch {
    return null;
  }
}

function detectNodePlan(root: string): VerifyPlan | null {
  const pkgRaw = readText(join(root, "package.json"));
  if (pkgRaw === null) return null;
  let scripts: Record<string, string>;
  try {
    const pkg = JSON.parse(pkgRaw) as { scripts?: Record<string, string> };
    scripts = pkg.scripts && typeof pkg.scripts === "object" ? pkg.scripts : {};
  } catch {
    return null; // JSON 坏了就当没有 node 生态，让 bash 兜底
  }
  const manager = ["bun.lockb", "bun.lock"].some((f) => existsSync(join(root, f)))
    ? "bun"
    : existsSync(join(root, "pnpm-lock.yaml"))
      ? "pnpm"
      : existsSync(join(root, "yarn.lock"))
        ? "yarn"
        : "npm";
  const commands: Partial<Record<VerifyScope, string>> = {};
  /** 精确名优先（`lint`），否则取第一个 `lint:*` 形态的脚本名。 */
  const pick = (exact: string[], prefix: string): string | undefined => {
    for (const name of exact) if (scripts[name]) return name;
    return Object.keys(scripts).find((key) => key.startsWith(prefix) && SCRIPT_NAME_RE.test(key));
  };
  const lint = pick(["lint"], "lint:");
  if (lint) commands.lint = `${manager} run ${lint}`;
  const typecheck = pick(["typecheck", "type-check", "check-types", "tsc"], "typecheck:");
  if (typecheck) commands.typecheck = `${manager} run ${typecheck}`;
  if (scripts["test"]) {
    commands.test = `${manager} run test`;
  } else if (manager === "bun") {
    commands.test = "bun test"; // bun 内置 test runner，无 scripts.test 也能跑
  }
  if (Object.keys(commands).length === 0) return null;
  return { ecosystem: "node", commands };
}

function detectPythonPlan(root: string): VerifyPlan | null {
  const pyprojectPath = join(root, "pyproject.toml");
  const pyproject = readText(pyprojectPath);
  const setupCfg = readText(join(root, "setup.cfg"));
  const commands: Partial<Record<VerifyScope, string>> = {};
  const hasPytest =
    existsSync(join(root, "pytest.ini")) ||
    existsSync(join(root, "conftest.py")) ||
    (pyproject?.includes("[tool.pytest.ini_options]") ?? false) ||
    (setupCfg?.includes("[tool:pytest]") ?? false);
  if (hasPytest) commands.test = "pytest";
  const hasRuff =
    existsSync(join(root, "ruff.toml")) ||
    existsSync(join(root, ".ruff.toml")) ||
    (pyproject?.includes("[tool.ruff") ?? false);
  if (hasRuff) commands.lint = "ruff check .";
  const hasMypy =
    existsSync(join(root, "mypy.ini")) ||
    (pyproject?.includes("[tool.mypy") ?? false) ||
    (setupCfg?.includes("[mypy]") ?? false);
  if (hasMypy) commands.typecheck = "mypy .";
  if (Object.keys(commands).length === 0) return null;
  return { ecosystem: "python", commands };
}

function detectRustPlan(root: string): VerifyPlan | null {
  if (!existsSync(join(root, "Cargo.toml"))) return null;
  return {
    ecosystem: "rust",
    commands: { typecheck: "cargo check", test: "cargo test" },
  };
}

function detectGoPlan(root: string): VerifyPlan | null {
  if (!existsSync(join(root, "go.mod"))) return null;
  return {
    ecosystem: "go",
    commands: {
      lint: "go vet ./...",
      typecheck: "go build ./...",
      test: "go test ./...",
    },
  };
}

/** Makefile 目标解析：行首非 tab、冒号前的第一个词；`.PHONY` 等点目标跳过。 */
function makefileTargets(content: string): Set<string> {
  const targets = new Set<string>();
  for (const rawLine of content.split("\n")) {
    if (rawLine.startsWith("\t") || rawLine.startsWith(" ")) continue;
    const line = rawLine.replace(/#.*$/, "").trim();
    const match = /^([a-zA-Z0-9][^:=\s]*)\s*(?:[^:]*):/.exec(line);
    if (match?.[1] && !match[1].startsWith(".")) targets.add(match[1]);
  }
  return targets;
}

function detectMakePlan(root: string): VerifyPlan | null {
  const makefile = ["GNUmakefile", "makefile", "Makefile"].find((f) => existsSync(join(root, f)));
  if (!makefile) return null;
  const content = readText(join(root, makefile));
  if (content === null) return null;
  const targets = makefileTargets(content);
  const commands: Partial<Record<VerifyScope, string>> = {};
  if (targets.has("lint")) commands.lint = "make lint";
  if (targets.has("typecheck") || targets.has("type-check")) {
    commands.typecheck = targets.has("typecheck") ? "make typecheck" : "make type-check";
  }
  if (targets.has("test")) commands.test = "make test";
  else if (targets.has("check")) commands.test = "make check";
  if (Object.keys(commands).length === 0) return null;
  return { ecosystem: "make", commands };
}

/**
 * 探测一个目录的验证命令。多栈项目（package.json + Cargo.toml）会返回多个
 * plan，verify 工具按 scope 逐个执行 —— 全栈都要绿才算绿。
 */
export function detectVerifyPlans(root: string): VerifyPlan[] {
  const plans: VerifyPlan[] = [];
  for (const detect of [
    detectNodePlan,
    detectPythonPlan,
    detectRustPlan,
    detectGoPlan,
    detectMakePlan,
  ]) {
    const plan = detect(root);
    if (plan) plans.push(plan);
  }
  return plans;
}

export type VerifyRunResult = {
  scope: VerifyScope;
  ecosystem: VerifyEcosystem;
  command: string;
  /** 进程退出码；null = 没能启动（工具未安装等）。 */
  exitCode: number | null;
  output: string;
  durationMs: number;
  timedOut: boolean;
  /** 用户停止了本轮运行（工具执行被 abort），进程组已一并终止。 */
  aborted: boolean;
};

/** 各 scope 的超时：test 可能跑很久（慢测试 / 集成测试），其余给紧一点。 */
const SCOPE_TIMEOUT_MS: Record<VerifyScope, number> = {
  lint: 180_000,
  typecheck: 180_000,
  test: 300_000,
};

/**
 * 执行一条验证命令。spawn 语义与 bash 工具对齐：同一条 shell 解析
 * （Windows = cmd.exe）、同样的进程组杀死（timeout / 平台差异见
 * runtimes/proc.ts 的 killProcessTree）、同一套"不以 EOF 为准"的输出读取。
 */
export async function runVerifyCommand(input: {
  scope: VerifyScope;
  ecosystem: VerifyEcosystem;
  command: string;
  cwd: string;
  timeoutMs?: number;
  /** 用户停止本轮 Agent 运行时中止：杀进程组，结果标记 aborted。 */
  signal?: AbortSignal;
}): Promise<VerifyRunResult> {
  const { shell, shellFlag } = resolveShell();
  const timeoutMs = input.timeoutMs ?? SCOPE_TIMEOUT_MS[input.scope];
  const started = Date.now();
  const base = {
    scope: input.scope,
    ecosystem: input.ecosystem,
    command: input.command,
    durationMs: 0,
  };
  try {
    const proc = spawn([shell, shellFlag, input.command], {
      cwd: input.cwd,
      stdout: "pipe",
      stderr: "pipe",
      stdin: "ignore",
      detached: process.platform !== "win32",
      env: { ...process.env, PATH: augmentPath() },
      ...(process.platform === "win32" ? { windowsVerbatimArguments: true } : {}),
    });
    let timedOut = false;
    let aborted = false;
    const killGroup = () => killProcessTree(proc);
    const killGroupForce = () => killProcessTree(proc, "SIGKILL");
    const timer = setTimeout(() => {
      timedOut = true;
      killGroup();
      setTimeout(killGroupForce, 2000);
    }, timeoutMs);
    const onAbort = () => {
      aborted = true;
      killGroup();
      setTimeout(killGroupForce, 2000);
    };
    input.signal?.addEventListener("abort", onAbort, { once: true });
    if (input.signal?.aborted) onAbort();
    try {
      const [stdout, stderr] = await Promise.all([
        readOutputBounded(proc.stdout, proc.exited),
        readOutputBounded(proc.stderr, proc.exited),
      ]);
      const exitCode = await proc.exited;
      const output = [stdout, stderr].filter((s) => s.trim().length > 0).join("\n");
      return {
        ...base,
        exitCode,
        output,
        durationMs: Date.now() - started,
        timedOut,
        aborted,
      };
    } finally {
      clearTimeout(timer);
      input.signal?.removeEventListener("abort", onAbort);
    }
  } catch (e) {
    return {
      ...base,
      exitCode: null,
      output: e instanceof Error ? e.message : String(e),
      durationMs: Date.now() - started,
      timedOut: false,
      aborted: false,
    };
  }
}

/**
 * 从验证输出里提取"值得先看"的行：error / FAIL / `file:line:` 形态的诊断行、
 * pytest/vitest 的 `N failed` 摘要行。去重、限量 —— 它的用途是**置顶**到工具
 * 结果最前面，长输出被尾部截断时失败原因不至于一起被截掉。
 */
export function summarizeFailures(output: string, max = 30): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const rawLine of output.split("\n")) {
    if (out.length >= max) break;
    const line = rawLine.trim();
    if (line.length < 8) continue;
    const looksDiagnostic = /^([A-Za-z]:[\\/][^:\s]*|[^:\s]+):\d+(:\d+)?:/.test(line);
    const looksFailure =
      /error/i.test(line) ||
      /\bFAIL(ED|URE|ING)?\b/.test(line) ||
      /[✗]/.test(line) ||
      /\d+ (failed|error)s?/i.test(line);
    if (!looksDiagnostic && !looksFailure) continue;
    // 噪声：成功摘要里的 "0 failed" / "no issues"
    if (/\b0 (failed|error)s?\b|no issues|no problems/i.test(line)) continue;
    const key = line.slice(0, 120);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(line.slice(0, 200));
  }
  return out;
}

/** 单段验证结果的模型友好格式。 */
export function formatVerifySection(result: VerifyRunResult): string {
  const seconds = (result.durationMs / 1000).toFixed(1);
  const head = `[verify:${result.scope}] ${result.ecosystem} · ${result.command}`;
  if (result.aborted) {
    return `${head}\n⏹ 已随本轮运行停止一并终止（跑了 ${seconds}s）。`;
  }
  if (result.exitCode === null) {
    return `${head}\n⚠ 无法启动（${result.output.slice(0, 200)}）—— 对应工具可能未安装或不在 PATH；可用 bash 手动确认。`;
  }
  if (result.timedOut) {
    return `${head}\n⏱ 超时（${seconds}s），已终止进程组。可用 bash 跑同一命令看它卡在哪一步。`;
  }
  if (result.exitCode === 0) {
    return `${head}\n✅ 通过（exit 0，${seconds}s）`;
  }
  const failures = summarizeFailures(result.output);
  const tail = result.output.slice(-3000);
  const parts = [`${head}`, `❌ 失败（exit ${result.exitCode}，${seconds}s）`];
  if (failures.length > 0) {
    parts.push(`失败摘要（${failures.length} 条，摘自完整输出）：`);
    for (const f of failures) parts.push(`- ${f}`);
  }
  parts.push(`--- 输出尾部 ---\n${tail || "(no output)"}`);

  return parts.join("\n");
}
