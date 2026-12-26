/**
 * 进度窗 spawn 参数二分定位：逐一测试 detached / windowsHide / stdio-ignore
 * 组合，找出哪个参数导致 PowerShell 静默死亡。仅诊断用。
 */
import { spawn } from "../src/bun/proc";
import { buildWatcherScript } from "../src/bun/update-progress-window";
import { existsSync, readFileSync, rmSync } from "node:fs";

const channelRoot = "C:/Users/QQ/AppData/Local/com.xze.yanzhitidesk/stable";
const diagLog =
  "C:/Users/QQ/AppData/Local/com.xze.yanzhitidesk/stable/logs/update-progress-window-diag.log";

function buildDiagScript(): string {
  let script = buildWatcherScript({ channelRoot, newVersion: "0.1.9-diag", parentPid: 0 });
  script = script.replace(
    "$ErrorActionPreference = 'SilentlyContinue'",
    [
      `$diagLog = '${diagLog.replaceAll("'", "''")}'`,
      `Set-Content -LiteralPath $diagLog -Value "started"`,
      `$ErrorActionPreference = 'Stop'`,
      `try {`,
    ].join("\n"),
  );
  script = script.replace(
    "$timer.Start()",
    `$timer.Start()\nSet-Content -LiteralPath $diagLog -Value "ui-ready"`,
  );
  script = script.replace(
    "[System.Windows.Forms.Application]::Run()",
    [
      `} catch {`,
      `  Set-Content -LiteralPath $diagLog -Value ("ERROR: " + $_.ToString())`,
      `  exit 1`,
      `}`,
      `[System.Windows.Forms.Application]::Run()`,
    ].join("\n"),
  );
  return script;
}

const encoded = Buffer.from(buildDiagScript(), "utf16le").toString("base64");
const args = [
  "powershell.exe",
  "-NoProfile",
  "-NonInteractive",
  "-ExecutionPolicy",
  "Bypass",
  "-EncodedCommand",
  encoded,
];

const variants: Array<[string, Record<string, unknown>]> = [
  ["baseline(管道+无detached)", { stdout: "pipe", stderr: "pipe" }],
  ["detached_only", { detached: true, stdout: "pipe", stderr: "pipe" }],
  ["windowsHide_only", { stdout: "pipe", stderr: "pipe", windowsHide: true }],
  ["stdio_ignore_only", { stdio: ["ignore", "ignore", "ignore"] }],
  ["detached+windowsHide", { detached: true, stdout: "pipe", stderr: "pipe", windowsHide: true }],
  ["detached+ignore", { detached: true, stdio: ["ignore", "ignore", "ignore"] }],
];

for (const [name, opts] of variants) {
  try {
    rmSync(diagLog, { force: true });
  } catch {}
  const child = spawn(args, opts as never);
  let stderr = "";
  const timer = setTimeout(() => {
    try {
      child.kill();
    } catch {}
  }, 6000);
  const exited = await child.exited.catch(() => "timeout-kill");
  clearTimeout(timer);
  await new Promise((r) => setTimeout(r, 300));
  const diag = existsSync(diagLog) ? readFileSync(diagLog, "utf8").trim() : "(missing)";
  if (child.stderr) {
    // stderr 是 ReadableStream：交给 Response 读成文本（闭包内窄化会丢失，
    // 不能把 child.stderr 直接塞进 Promise<Response> 的 executor）。
    try {
      stderr = await new Response(child.stderr).text();
    } catch {}
  }
  console.log(`--- ${name}`);
  console.log(
    `  exited=${exited} diag=${JSON.stringify(diag.slice(0, 120))}${stderr ? " stderr=" + JSON.stringify(stderr.slice(0, 300)) : ""}`,
  );
}
