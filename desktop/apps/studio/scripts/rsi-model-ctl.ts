#!/usr/bin/env bun
/**
 * RSI 内置引擎模型控制：start / stop。
 *
 * - start：后台启动 llama.cpp 的 llama-server，等待 /v1/models 就绪后返回
 * - stop ：按 PID 文件结束模型进程树（验证门前调用，给 typecheck/test 腾内存）
 *
 * 这两个命令被 `.rsi/config.json` 的 cyclePrepareCommand / verifyPrepareCommand 调用，
 * 必须快速返回，不能阻塞，所以启动用 detached + ignore stdio。
 */
import { spawn, spawnSync } from "../src/bun/proc";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

const REPO_ROOT = resolve(import.meta.dir, "../..");
const PID_FILE = resolve(REPO_ROOT, ".rsi", "internal-model.pid");
const SERVER_EXE = "C:\\Users\\Admin\\AppData\\Local\\com.xze.yanzhitidesk\\dev\\engines\\llamacpp\\current\\llama-server.exe";
const MODEL = "D:\\Models\\kelsey1337\\Ternary-Bonsai-2.5-27B-Uncensored-MTP-GGUF\\Ternary-Bonsai-2.5-27B-Uncensored-Q2_0.gguf";
const PORT = 18080;
const URL = `http://127.0.0.1:${PORT}/v1/models`;

async function ready(): Promise<boolean> {
  try {
    const res = await fetch(URL, { signal: AbortSignal.timeout(1500) });
    return res.ok;
  } catch {
    return false;
  }
}

async function start(): Promise<void> {
  if (await ready()) {
    console.log("[rsi-model] already running");
    return;
  }
  const child = spawn(
    [
      SERVER_EXE,
      "--model", MODEL,
      "--host", "127.0.0.1",
      "--port", String(PORT),
      "--alias", "ternary-bonsai-2.5-27b-uncensored-mtp",
      "-c", "32768",
      "--n-gpu-layers", "99",
      "--jinja",
      "--no-webui",
    ],
    { cwd: REPO_ROOT, stdin: "ignore", stdout: "ignore", stderr: "ignore", detached: true, windowsHide: true },
  );
  child.unref();
  // PID 用 filetime 兜底：Windows 上 pid 可能复用，这里够用
  const pid = child.pid;
  try {
    writeFileSync(PID_FILE, String(pid), "utf8");
  } catch {
    // no_raise
  }
  for (let i = 0; i < 60; i += 1) {
    if (await ready()) {
      console.log(`[rsi-model] started pid=${pid}`);
      return;
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  console.error("[rsi-model] start timeout");
  process.exit(1);
}

/** 按监听端口找真实 PID（比 PID 文件可靠：模型重启后 PID 会变）。 */
function pidByPort(): string {
  const netstat = spawnSync(["netstat.exe", "-ano", "-p", "TCP"], { cwd: REPO_ROOT });
  const out = netstat.stdout.toString();
  const match = out
    .split(/\r?\n/)
    .find((line) => line.includes(`:${PORT}`) && line.toUpperCase().includes("LISTENING"));
  return match?.trim().split(/\s+/).pop() ?? "";
}

function stop(): void {
  // 优先按端口找真实 PID，pid 文件兜底
  let pid = pidByPort();
  if (!/^\d+$/.test(pid)) {
    try {
      if (existsSync(PID_FILE)) pid = readFileSync(PID_FILE, "utf8").trim();
    } catch {
      // no_raise
    }
  }
  if (!/^\d+$/.test(pid)) {
    console.log("[rsi-model] not running");
    return;
  }
  spawnSync(["taskkill.exe", "/PID", pid, "/T", "/F"], { cwd: REPO_ROOT });
  // 等端口真正释放，否则后续 typecheck 仍与模型抢内存
  for (let i = 0; i < 20; i += 1) {
    if (!pidByPort()) break;
    Bun.sleepSync(250);
  }
  console.log(`[rsi-model] stopped pid=${pid} portReleased=${!pidByPort()}`);
}

const cmd = process.argv[2] ?? "start";
if (cmd === "stop") stop();
else await start();
