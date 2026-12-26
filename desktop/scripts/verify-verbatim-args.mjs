// 验证 windowsVerbatimArguments 修复：对比修复前后 cmd.exe 对引号/管道符的解析
// Node.js 的 child_process.spawn 与 Bun.spawn 的 windowsVerbatimArguments 行为一致
import { spawnSync } from "node:child_process";

const command = 'powershell -Command "Get-Command node | Select-Object -ExpandProperty Source"';

function run(verbatim) {
  const r = spawnSync("cmd.exe", ["/c", command], {
    windowsVerbatimArguments: verbatim,
    encoding: "utf8",
    timeout: 15000,
  });
  return { stdout: (r.stdout || "").trim(), stderr: (r.stderr || "").trim(), status: r.status };
}

console.log("=== 命令 ===");
console.log(command);

console.log("\n=== 修复前（默认转义，模拟 Bun.spawn 无 windowsVerbatimArguments）===");
const before = run(false);
console.log("stdout:", before.stdout || "(空)");
console.log("stderr:", before.stderr || "(空)");
console.log("exit:", before.status);

console.log("\n=== 修复后（windowsVerbatimArguments: true）===");
const after = run(true);
console.log("stdout:", after.stdout || "(空)");
console.log("stderr:", after.stderr || "(空)");
console.log("exit:", after.status);

// 简单引号命令
const simpleCmd = 'powershell -Command "echo hello-from-ps"';
console.log("\n=== 简单引号命令 ===");
console.log("命令:", simpleCmd);
const s1 = spawnSync("cmd.exe", ["/c", simpleCmd], { encoding: "utf8", timeout: 10000 });
const s2 = spawnSync("cmd.exe", ["/c", simpleCmd], {
  encoding: "utf8",
  timeout: 10000,
  windowsVerbatimArguments: true,
});
console.log("默认转义 stdout:", (s1.stdout || "").trim() || "(空)", "| exit:", s1.status);
console.log("verbatim   stdout:", (s2.stdout || "").trim() || "(空)", "| exit:", s2.status);
