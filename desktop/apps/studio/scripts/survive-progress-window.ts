/**
 * 存活验证：用生产代码路径（spawnUpdateProgressWindow）拉起进度窗后
 * runner 立即退出，验证窗进程能跨父进程退出存活。仅诊断用。
 */
import { spawnUpdateProgressWindow } from "../src/bun/update-progress-window";

const ok = spawnUpdateProgressWindow({
  channelRoot: "C:/Users/QQ/AppData/Local/com.xze.yanzhitidesk/stable",
  newVersion: "0.1.9-fix",
  // 用 runner 自己的 PID：runner 一退出，窗口就该从隐藏转为显示。
  parentPid: process.pid,
});
console.log("spawned:", ok);
// 不等不清理，立即退出 —— 窗口必须自己活下来
