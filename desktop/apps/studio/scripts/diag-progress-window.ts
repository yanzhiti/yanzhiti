/**
 * 进度窗「生产同参」诊断复现：与 update-progress-window.ts 生产调用完全一致的
 * spawn 参数（detached + stdio ignore×3 + windowsHide），但脚本注入诊断埋点：
 * started（进程起、脚本解析过）→ ui-ready（窗体与定时器就绪）→ 或 ERROR 全文。
 * 仅诊断用，不属于产品代码。
 */
import { spawn, spawnSync } from "../src/bun/proc";
import { buildWatcherScript } from "../src/bun/update-progress-window";
import { existsSync, readFileSync, rmSync } from "node:fs";

const channelRoot = "C:/Users/QQ/AppData/Local/com.xze.yanzhitidesk/stable";
const diagLog =
  "C:/Users/QQ/AppData/Local/com.xze.yanzhitidesk/stable/logs/update-progress-window-diag.log";
try {
  rmSync(diagLog, { force: true });
} catch {}

let script = buildWatcherScript({ channelRoot, newVersion: "0.1.9-diag", parentPid: 0 });
const head = `$ErrorActionPreference = 'SilentlyContinue'`;
if (!script.includes(head)) throw new Error("锚点1缺失");
script = script.replace(
  head,
  [
    `$diagLog = '${diagLog.replaceAll("'", "''")}'`,
    `Set-Content -LiteralPath $diagLog -Value ("started " + (Get-Date -Format o))`,
    `$ErrorActionPreference = 'Stop'`,
    `try {`,
  ].join("\n"),
);
if (!script.includes("$timer.Start()")) throw new Error("锚点2缺失");
script = script.replace(
  "$timer.Start()",
  `$timer.Start()\nSet-Content -LiteralPath $diagLog -Value "ui-ready"`,
);
const tail = "[System.Windows.Forms.Application]::Run()";
if (!script.includes(tail)) throw new Error("锚点3缺失");
script = script.replace(
  tail,
  [
    `} catch {`,
    `  Set-Content -LiteralPath $diagLog -Value ("ERROR: " + $_.ToString() + [Environment]::NewLine + $_.ScriptStackTrace)`,
    `  exit 1`,
    `}`,
    tail,
  ].join("\n"),
);

const encoded = Buffer.from(script, "utf16le").toString("base64");
// 与生产逐字相同的 spawn 参数（update-progress-window.ts spawnUpdateProgressWindow）
const child = spawn(
  [
    "powershell.exe",
    "-NoProfile",
    "-NonInteractive",
    "-ExecutionPolicy",
    "Bypass",
    "-EncodedCommand",
    encoded,
  ],
  { detached: true, stdio: ["ignore", "ignore", "ignore"], windowsHide: true },
);
const pid = child.pid;
child.unref();
console.log("spawned_pid:", pid);

await new Promise((r) => setTimeout(r, 15000));

const probe = spawnSync(["tasklist", "/FI", `PID eq ${pid}`, "/FO", "CSV", "/NH"], {
  stdout: "pipe",
});
const out = probe.stdout ? probe.stdout.toString() : "";
console.log("alive_after_15s:", out.includes(String(pid)));
console.log("diag_exists:", existsSync(diagLog));
if (existsSync(diagLog)) {
  console.log("diag_content:", JSON.stringify(readFileSync(diagLog, "utf8")));
} else {
  console.log("diag_content: (missing) —— 进程可能没起来或脚本头都没执行");
}
spawnSync(["taskkill", "/PID", String(pid), "/F"], { stdout: "ignore", stderr: "ignore" });
