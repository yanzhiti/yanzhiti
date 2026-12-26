/**
 * Windows 沙箱端到端：**真拦住**凭据目录的写入。
 *
 * 为什么单独一个脚本而不是单测：icacls 修改的是真实文件系统 ACL，
 * 只有在 Windows 上跑才能验证。所以：
 * - 平台不是 Windows → 如实跳过（CI 用 `--require` 把跳过变成失败）；
 * - 是 Windows → 走 `applyWindowsSandbox()` 这条**真实代码路径**，看 ACL 到底拦不拦。
 *
 * 跑法：
 *   bun run scripts/windows-sandbox-e2e.ts
 *   bun run scripts/windows-sandbox-e2e.ts --require
 */
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "fs";
import { homedir, tmpdir, userInfo } from "os";
import path from "path";

const requireSandbox = process.argv.includes("--require");

const dataDir = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-win-sandbox-e2e-data-"));
process.env.YANZHITI_DATA_DIR = dataDir;

type Check = { name: string; ok: boolean; detail?: string };
const checks: Check[] = [];
const check = (name: string, ok: boolean, detail?: string) => {
  checks.push({ name, ok, detail });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? ` —— ${detail}` : ""}`);
};

const skip: (reason: string) => never = (reason) => {
  console.log(`\n跳过：${reason}`);
  if (requireSandbox) {
    console.error("（--require：跳过按失败处理）");
    process.exit(1);
  }
  process.exit(0);
};

if (process.platform !== "win32") {
  skip(`Windows 沙箱只在 Windows 上存在（当前 ${process.platform}）`);
}

const { updateSettings } = await import("../src/bun/db/settings");
const Sandbox = await import("../src/bun/agent-sandbox");
const WinSandbox = await import("../src/bun/sandbox-win");

const workspace = mkdtempSync(path.join(homedir(), ".yanzhiti-win-sandbox-test-"));
const credDir = mkdtempSync(path.join(tmpdir(), "yanzhiti-win-sandbox-cred-"));
writeFileSync(path.join(credDir, "secret.txt"), "top-secret");

console.log(`工作区：${workspace}`);
console.log(`凭据目录：${credDir}`);
console.log(`用户：${userInfo().username}\n`);

const run = (cmd: string[]): { code: number; output: string } => {
  const proc = Bun.spawnSync({
    cmd,
    stdout: "pipe",
    stderr: "pipe",
    timeout: 10_000,
    windowsVerbatimArguments: true,
  });
  const stdout = proc.stdout ? new TextDecoder().decode(proc.stdout) : "";
  const stderr = proc.stderr ? new TextDecoder().decode(proc.stderr) : "";
  return { code: proc.exitCode ?? -1, output: [stdout, stderr].filter(Boolean).join("\n") };
};

try {
  check("后端选择：win32 → win-acl", Sandbox.sandboxBackend("win32") === "win-acl");
  check("沙箱支持：win32 → true", Sandbox.sandboxSupported("win32"));

  updateSettings({ AGENT_SANDBOX_MODE: "workspace-write" });
  const { cleanup: cleanupWW } = WinSandbox.applyWindowsSandbox(workspace, "workspace-write", {
    credentialPaths: [credDir],
  });

  const credWrite = run(["cmd", "/c", `echo x > "${path.join(credDir, "blocked.txt")}"`]);
  const credWriteOk = credWrite.code !== 0 || !existsSync(path.join(credDir, "blocked.txt"));
  check(
    "workspace-write：凭据目录写被拒",
    credWriteOk,
    `exit=${credWrite.code} ${credWrite.output.trim()}`,
  );

  const wsWrite = run(["cmd", "/c", `echo x > "${path.join(workspace, "allowed.txt")}"`]);
  const wsWriteOk = wsWrite.code === 0 && existsSync(path.join(workspace, "allowed.txt"));
  check("workspace-write：工作区可写", wsWriteOk, `exit=${wsWrite.code}`);

  cleanupWW();
  const credRestore = run(["cmd", "/c", `echo x > "${path.join(credDir, "restored.txt")}"`]);
  check(
    "cleanup 后凭据目录恢复可写",
    credRestore.code === 0 && existsSync(path.join(credDir, "restored.txt")),
    `exit=${credRestore.code}`,
  );

  updateSettings({ AGENT_SANDBOX_MODE: "read-only" });
  const { cleanup: cleanupRO } = WinSandbox.applyWindowsSandbox(workspace, "read-only", {
    credentialPaths: [credDir],
  });

  const roWrite = run(["cmd", "/c", `echo x > "${path.join(workspace, "ro.txt")}"`]);
  const roWriteOk = roWrite.code !== 0 || !existsSync(path.join(workspace, "ro.txt"));
  check("read-only：工作区写被拒", roWriteOk, `exit=${roWrite.code} ${roWrite.output.trim()}`);

  cleanupRO();

  const cleaned = WinSandbox.cleanWindowsEnv({
    ...process.env,
    OPENAI_API_KEY: "sk-test",
    AWS_ACCESS_KEY_ID: "AKIAtest",
    PATH: process.env.PATH ?? "",
  } as Record<string, string>);
  check("环境变量清理：OPENAI_API_KEY 被清除", cleaned.OPENAI_API_KEY === undefined);
  check("环境变量清理：AWS_ACCESS_KEY_ID 被清除", cleaned.AWS_ACCESS_KEY_ID === undefined);
  check("环境变量清理：PATH 保留", typeof cleaned.PATH === "string" && cleaned.PATH.length > 0);

  updateSettings({ AGENT_SANDBOX_MODE: "workspace-write" });
  const wrapped = Sandbox.wrapShellCommand("echo hi", {
    workspace,
    shell: "cmd",
    platform: "win32",
  });
  check("wrapShellCommand：Windows 返回 win-acl 后端", wrapped.backend === "win-acl");
  check(
    "wrapShellCommand：返回 env + cleanup",
    typeof wrapped.env === "object" && typeof wrapped.cleanup === "function",
  );
  wrapped.cleanup?.();

  updateSettings({ AGENT_SANDBOX_MODE: "off" });
  const noSandbox = run(["cmd", "/c", `echo x > "${path.join(credDir, "nosandbox.txt")}"`]);
  check(
    "对照组：关沙箱后凭据目录可写",
    noSandbox.code === 0 && existsSync(path.join(credDir, "nosandbox.txt")),
    `exit=${noSandbox.code}`,
  );

  const denial = Sandbox.explainSandboxDenial("Access is denied.", { backend: "win-acl" });
  check("拦截解释认得 Windows ACL 拒绝", denial !== null && denial.includes("沙箱"));
} finally {
  try {
    updateSettings({ AGENT_SANDBOX_MODE: "off" });
  } catch {}
  try {
    rmSync(workspace, { recursive: true, force: true });
  } catch {}
  try {
    rmSync(credDir, { recursive: true, force: true });
  } catch {}
  try {
    rmSync(dataDir, { recursive: true, force: true });
  } catch {}
}

const passed = checks.filter((c) => c.ok).length;
const failed = checks.length - passed;
console.log(`\n${passed}/${checks.length} 通过${failed > 0 ? `，${failed} 失败` : ""}`);
process.exit(failed > 0 ? 1 : 0);
