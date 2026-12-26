#!/usr/bin/env bun
/**
 * Windows 本机 WebView2 GPU 合成异常时用它启动应用：
 * 主窗口与 F12 开发者工具都空白，但 bundle / RPC 正常，就是渲染层问题。
 * 该脚本只做一件事：设置 WebView2 的 --disable-gpu 后按正常 dev 流程启动。
 *
 * 跑法：bun run --cwd apps/studio dev:nogpu
 */
import { spawn } from "../src/bun/proc";

process.env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = "--disable-gpu";

const bun = process.execPath;
const child = spawn([bun, "run", "start"], {
  cwd: import.meta.dir + "/..",
  stdin: "inherit",
  stdout: "inherit",
  stderr: "inherit",
});
process.exit(await child.exited);
