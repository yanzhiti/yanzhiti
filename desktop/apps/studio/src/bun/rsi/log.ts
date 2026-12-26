/**
 * RSI 日志：事件级记录同时进引擎自有账本与统一 app.log（no_raise）。
 * app.log 的 source 用 "agent"，event 统一 "rsi.*" 前缀，便于 `yanzhiti logs --source agent` 过滤。
 */
import { JsonlStore } from "./store";
import { nowIso } from "./util";

type Level = "debug" | "info" | "warn" | "error";

const events = new JsonlStore<Record<string, unknown>>("rsi-events.jsonl");

export function rsiLog(
  level: Level,
  event: string,
  message: string,
  detail?: Record<string, unknown>,
): void {
  const name = event.startsWith("rsi.") ? event : `rsi.${event}`;
  events.append({ ts: nowIso(), level, event: name, message, detail: detail ?? {} });
  try {
    void import("../app-log").then(({ logEvent }) => {
      logEvent({
        level,
        source: "agent",
        event: name,
        message,
        detail: detail as Record<string, unknown> | undefined,
      });
    }).catch(() => {
      // no_raise: app-log 不可用时引擎自有账本仍然有效
    });
  } catch {
    // no_raise
  }
}

export function rsiEvents(): Array<Record<string, unknown>> {
  return events.all();
}
