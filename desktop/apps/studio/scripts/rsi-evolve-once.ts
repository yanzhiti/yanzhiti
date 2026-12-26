#!/usr/bin/env bun
/**
 * 一键跑一轮源码自进化（本机 LM Studio 版）：
 * 1) 加载本地模型（16k 上下文，思考模型有足够 token 输出 JSON）
 * 2) 跑 `yanzhiti rsi cycle --rounds 1`
 * 3) 生成提案后自动卸载模型，给 typecheck/test/lint 腾出内存
 *
 * 跑法：bun run --cwd apps/studio rsi:once
 */
import { spawn } from "../src/bun/proc";
import { homedir } from "node:os";
import { join } from "node:path";

const lms = join(homedir(), ".lmstudio", "bin", "lms.exe");
const model = process.env.YZT_RSI_MODEL ?? "ternary-bonsai-2.5-27b-uncensored-mtp";
const root = join(import.meta.dir, "..");
const cli = join(root, "bin", "yanzhiti.ts");

const load = spawn([lms, "load", model, "--gpu", "max", "-c", "16384", "-y"], {
  cwd: root,
  stdin: "ignore",
  stdout: "inherit",
  stderr: "inherit",
});
const loadCode = await load.exited;
if (loadCode !== 0) {
  console.error("[rsi:once] 模型加载失败");
  process.exit(loadCode ?? 1);
}

process.env.YZT_RSI_VERIFY_PREPARE = JSON.stringify([lms, "unload"]);
const cycle = spawn([process.execPath, cli, "rsi", "cycle", "--rounds", "1"], {
  cwd: root,
  stdin: "ignore",
  stdout: "inherit",
  stderr: "inherit",
  env: process.env as Record<string, string>,
});
process.exit(await cycle.exited);
