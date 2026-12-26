/**
 * P2 真实轮次边界：turn_id 序号分配与 NULL-safe 读取（纯函数 + db 辅助）。
 *
 * 背景：agent_events.turn_id 列存在且有索引，但主轨迹写入路径（recordEvent / chat.ts）
 * 从不填它——只有 B2 可观测 collector 写，而那条路径本机从未触发。故 db 里历史行
 * turn_id 全 NULL，无法派生跨续跑序列（见 RELEASE §10「已知限制」）。
 *
 * 本模块定义 turn_id 的语义与分配规则（用户拍板，2026-12-06）：
 * - **按 assistant message 计**：每插入一条 assistant message 分配一个新 turn_id；
 *   自动续跑轮同样插入新 message，因此天然产生可区分的轮次边界。
 * - **会话内单调递增，仅删除会话重置**；不随新用户消息 / 续跑 / 换模型重置。
 * - **isContinuation 不新增列**：复用现有 `toolName:"goal"` 的「自动继续推进」事件
 *   标记续跑轮；该事件须锚定到**新续跑轮**的 turn_id（时序陷阱：它写于新 message
 *   插入之前，实现须保证拿到新轮序号而非上一轮，见 agent.ts 的 maybeContinueGoal）。
 * - **序号不得只靠内存**：会话重载 / 重启后从 `max(turn_id)+1` 恢复；fork/导入后的
 *   新轮次从 `max(已有 turn_id)+1` 续编、不从 1 重排。
 * - **NULL-safe**：历史行 turn_id 为 NULL，读取时归入「未知回合」桶，不参与分组、不报错。
 *
 * 证据等级：构造单测（③），验收分配 / 恢复 / 兼容逻辑，不依赖 app.log 重建。
 */

import { eq, sql } from "drizzle-orm";
import { db } from "./db";
import { agentEvents } from "./db/schema";

/** 未知回合的哨兵：turn_id 为 NULL 的历史行归入此桶，不参与轮次分组。 */
export const UNKNOWN_TURN_ID = -1;

/**
 * 求某会话当前最大的 turn_id（用于分配下一个），返回 0 表示无（首轮 +1 = 1）。
 * turn_id 是 text 列，字典序 max 会在两位数出错（'9' > '10'），故 CAST 成 integer。
 * 只查 agent_events 已落库的 turn_id —— 保证会话重载 / 重启 / fork 后可恢复。
 */
export function maxTurnId(conversationId: number): number {
  const row = db
    .select({ m: sql<number | null>`max(cast(${agentEvents.turnId} as integer))` })
    .from(agentEvents)
    .where(eq(agentEvents.conversationId, conversationId))
    .get();
  const n = Number(row?.m);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

/**
 * 分配下一个 turn_id = max(已有非空 turn_id, 内存已分配最大值) + 1。
 * `inMemoryFloor` 覆盖同进程内尚未落库的序号，防止回退；db max 覆盖重载 / fork。
 * fork / 导入后的新会话因 db 带着原会话的 turn_id，自然续编而非从 1 重排。
 */
export function nextTurnId(conversationId: number, inMemoryFloor = 0): number {
  return Math.max(maxTurnId(conversationId), inMemoryFloor) + 1;
}

/**
 * NULL-safe 分组：把事件流按 turn_id 分桶，NULL / 空串 / NaN 归入 UNKNOWN_TURN_ID 桶。
 * 供 fixture 派生 / 按轮查询使用，保证读旧数据不抛错。
 */
export function groupByTurn<T extends { turnId: string | number | null }>(
  events: T[],
): Map<number, T[]> {
  const buckets = new Map<number, T[]>();
  for (const e of events) {
    const key = normalizeTurnId(e.turnId);
    const bucket = buckets.get(key) ?? [];
    bucket.push(e);
    buckets.set(key, bucket);
  }
  return buckets;
}

/** 单个 turn_id 归一化：NULL / 空串 / 非数值 → UNKNOWN_TURN_ID（未知回合桶）。 */
export function normalizeTurnId(v: string | number | null | undefined): number {
  if (v === null || v === undefined) return UNKNOWN_TURN_ID;
  const n = Number(v);
  if (!Number.isFinite(n) || n <= 0) return UNKNOWN_TURN_ID;
  return n;
}

/**
 * 判定一条事件是否「自动续跑轮」的 goal 标记事件。
 * isContinuation 不新增列：靠 `toolName === "goal"` 且 output 含「自动继续推进」。
 * 与「续跑上限已停」「停止推进」「恢复推进」等其它 goal 事件区分（它们不含该文案）。
 */
export function isContinuationGoalEvent(e: {
  toolName?: string | null;
  output?: string | null;
}): boolean {
  return e.toolName === "goal" && (e.output ?? "").includes("自动继续推进");
}

/** agent_events.turn_id 是 text 列，分配时转字符串存储。 */
export function toTurnIdValue(n: number): string {
  return String(n);
}
