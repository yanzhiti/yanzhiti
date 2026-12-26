#!/usr/bin/env bun
/**
 * RSI 持续自进化会话（默认 10 小时）。
 *
 * 跑法：bun run --cwd apps/studio rsi:session [小时数]
 * 用串行调度（RsiLoop.start 已保证上一轮结束才排下一轮），
 * 到时自动 stop 并以退出码 0 结束，便于外层观察。
 */
import { getEngine } from "../src/bun/rsi/orchestrator";
import { rsiLog } from "../src/bun/rsi/log";

const hours = Math.max(0.01, Number(process.argv[2] ?? "10") || 10);
const durationMs = Math.round(hours * 60 * 60 * 1000);
const intervalMs = 60_000;

const engine = getEngine();
const started = Date.now();
rsiLog("info", "session.start", `RSI 自进化会话启动：${hours} 小时`, {
  hours,
  durationMs,
  intervalMs,
  startedAt: new Date(started).toISOString(),
});
console.log(`[RSI] 自进化会话启动：${hours} 小时（${new Date(started).toISOString()}）`);

engine.start(intervalMs);

const stop = (): void => {
  if (!engine.loop.status().running) return;
  engine.stop();
  const elapsed = Date.now() - started;
  rsiLog("info", "session.stop", `RSI 自进化会话结束`, {
    elapsedMs: elapsed,
    adopted: engine.archive.summary().accepted,
    rejected: engine.archive.summary().rejected,
  });
  console.log(
    `[RSI] 会话结束：${(elapsed / 3_600_000).toFixed(2)} 小时，` +
      `采纳 ${engine.archive.summary().accepted} / 拒绝 ${engine.archive.summary().rejected}`,
  );
  process.exit(0);
};

const timer = setTimeout(stop, durationMs);
process.once("SIGINT", () => {
  clearTimeout(timer);
  stop();
});
