/**
 * 进度窗冒烟测试：用真实参数生成 PowerShell 看门狗脚本并拉起 ~6s，
 * 验证窗口能正常渲染（进程存活即脚本无语法/运行时错误），随后关闭。
 * 仅本机验证用，不属于产品代码。
 */
import { spawn } from "bun";
import { buildWatcherScript } from "../src/bun/update-progress-window";

const channelRoot = "C:/Users/QQ/AppData/Local/com.xze.yanzhitidesk/stable";
const script = buildWatcherScript({ channelRoot, newVersion: "0.1.8-preview", parentPid: 0 });
const encoded = Buffer.from(script, "utf16le").toString("base64");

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
  { stdout: "pipe", stderr: "pipe" },
);

await new Promise((r) => setTimeout(r, 6000));
const alive = child.exitCode === null && child.signalCode === null;
console.log("alive_after_6s:", alive);
console.log("exitCode:", child.exitCode, "signalCode:", child.signalCode);
const stderr = await new Response(child.stderr).text();
const stdout = await new Response(child.stdout).text();
if (stderr) console.log("stderr:", stderr.slice(0, 2000));
if (stdout) console.log("stdout:", stdout.slice(0, 500));
child.kill();
process.exit(alive ? 0 : 1);
