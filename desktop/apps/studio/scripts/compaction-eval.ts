/**
 * 压缩评估脚本（M3：summary vs summary-strict 对比实验）。
 *
 * 用法：
 *   bun run --cwd apps/studio scripts/compaction-eval.ts \
 *     [--db <yanzhiti-desk.db>] [--log <app.log>] [--since-days 7]
 *
 * 不传 --db / --log 时自动解析当前数据目录（YANZHITI_DATA_DIR 环境变量优先，
 * 否则 getUserDataDir()）。**只读**：SQLite 以 readonly 打开，app.log 只读不写。
 *
 * 四个指标（对应 M3 规划）：
 * 1. 摘要链成功率 —— app.log：summary_ok / (summary_ok + summary_failed)；
 *    strict 口径看保障链触发率 strict_fallback / (summary_ok + strict_fallback)，
 *    目标 <10%。
 * 2. 压缩路径耗时 —— app.log detail.durationMs（agent.ts 埋点，覆盖模型摘要 +
 *    保障链全程），按事件分列 P50/P95；strict 保障链目标 <150s（硬上限）。
 * 3. 断片率 —— DB：同一 (conversation, path) 的相邻两次 read_file 之间夹有压缩
 *    事件 → 记一次「压缩后重读」；断片率 = 压缩后重读次数 / 压缩次数。strict 应
 *    显著低于 summary（机械摘要保住了事实，模型不必重读）。
 * 4. 超窗与守卫 —— app.log：agent.compact.overflow（收口后仍超窗）与
 *    agent.compact.guard_recovered（压缩丢指令被补回）次数，不高于基线。
 *
 * 模式判定（DB 文案口径）：轨迹行 output 前缀区分
 * - 「上下文摘要：」 = summary 模式模型摘要成功
 * - 「纯摘要化保障链」 = strict 保障链生效（机械摘要 / 缩减重试）
 * - 「上下文压缩：省略」 = 确定性裁剪（summary 失败退回 / trim 模式）
 * - 「上下文收口：」 = 收口卸历史（所有模式共用）
 */
import { existsSync, readFileSync, statSync } from "fs";
import { Database } from "bun:sqlite";

// ── 参数解析 ────────────────────────────────────────────────────────────────

function parseArgs(argv: string[]): {
  db?: string;
  log?: string;
  sinceDays: number;
} {
  let db: string | undefined;
  let log: string | undefined;
  let sinceDays = 7;
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--db") db = argv[++i];
    else if (arg === "--log") log = argv[++i];
    else if (arg === "--since-days") sinceDays = Number(argv[++i]) || 7;
  }
  return { db, log, sinceDays };
}

/** 解析数据目录：与 src/bun/paths.ts 同一逻辑的最小复刻（避免 import 链拉副作用）。 */
function resolveDataDir(): string {
  const env = process.env.YANZHITI_DATA_DIR;
  if (env) return env;
  // paths.ts 的兜底：%APPDATA%/yanzhiti-desk.yanzhiti.com/<channel>，无 channel 时取主目录
  const appdata = process.env.APPDATA;
  if (appdata) return `${appdata}\\yanzhiti-desk.yanzhiti.com\\main`;
  return "";
}

function resolvePaths(db?: string, log?: string): { dbPath: string; logPath: string } {
  const dataDir = resolveDataDir();
  const dbPath = db ?? (dataDir ? `${dataDir}\\yanzhiti-desk.db` : "");
  const logPath = log ?? (dataDir ? `${dataDir}\\logs\\app.log` : "");
  if (!dbPath || !existsSync(dbPath)) {
    console.error(`[compaction-eval] 找不到数据库：${dbPath || "（未提供，且无法解析数据目录）"}`);
    console.error("用 --db 显式指定，或设置 YANZHITI_DATA_DIR。");
    process.exit(1);
  }
  return { dbPath, logPath };
}

// ── 统计工具 ────────────────────────────────────────────────────────────────

function percentile(sorted: number[], p: number): number {
  if (sorted.length === 0) return 0;
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil((p / 100) * sorted.length) - 1));
  return sorted[index]!;
}

function ratio(part: number, whole: number): string {
  if (whole === 0) return "n/a";
  return `${((part / whole) * 100).toFixed(1)}%（${part}/${whole}）`;
}

function p50p95(values: number[]): string {
  if (values.length === 0) return "n/a";
  const sorted = [...values].sort((a, b) => a - b);
  return `P50=${(percentile(sorted, 50) / 1000).toFixed(1)}s P95=${(percentile(sorted, 95) / 1000).toFixed(1)}s（n=${sorted.length}）`;
}

// ── app.log 侧：成功率 / 耗时 / 超窗 ────────────────────────────────────────

type CompactLogStats = {
  summaryOk: number;
  summaryFailed: number;
  strictFallback: number;
  strictExhausted: number;
  overflow: number;
  guardRecovered: number;
  durationsSummaryOk: number[];
  durationsStrictFallback: number[];
  fallbackModes: Record<string, number>;
};

function analyzeAppLog(logPath: string, sinceMs: number): CompactLogStats {
  const stats: CompactLogStats = {
    summaryOk: 0,
    summaryFailed: 0,
    strictFallback: 0,
    strictExhausted: 0,
    overflow: 0,
    guardRecovered: 0,
    durationsSummaryOk: [],
    durationsStrictFallback: [],
    fallbackModes: {},
  };
  if (!existsSync(logPath)) {
    console.warn(`[compaction-eval] app.log 不存在（跳过 app.log 指标）：${logPath}`);
    return stats;
  }
  const lines = readFileSync(logPath, "utf8").split("\n");
  for (const line of lines) {
    if (!line.trim()) continue;
    let entry: { ts?: number; event?: string; detail?: { durationMs?: number; mode?: string } };
    try {
      entry = JSON.parse(line);
    } catch {
      continue; // 轮转边界 / 半行：跳过
    }
    if (typeof entry.ts === "number" && entry.ts < sinceMs) continue;
    switch (entry.event) {
      case "agent.compact.summary_ok":
        stats.summaryOk += 1;
        if (typeof entry.detail?.durationMs === "number")
          stats.durationsSummaryOk.push(entry.detail.durationMs);
        break;
      case "agent.compact.summary_failed":
        stats.summaryFailed += 1;
        break;
      case "agent.compact.strict_fallback":
        stats.strictFallback += 1;
        if (typeof entry.detail?.durationMs === "number")
          stats.durationsStrictFallback.push(entry.detail.durationMs);
        if (typeof entry.detail?.mode === "string")
          stats.fallbackModes[entry.detail.mode] = (stats.fallbackModes[entry.detail.mode] ?? 0) + 1;
        break;
      case "agent.compact.strict_exhausted":
        stats.strictExhausted += 1;
        break;
      case "agent.compact.overflow":
        stats.overflow += 1;
        break;
      case "agent.compact.guard_recovered":
        stats.guardRecovered += 1;
        break;
    }
  }
  return stats;
}

// ── DB 侧：压缩事件分类 + 断片率 ───────────────────────────────────────────

type DbStats = {
  summaryCompacts: number;
  strictCompacts: number;
  trims: number;
  fits: number;
  deferred: number;
  manual: number;
  compactIds: number[]; // 参与"压缩后重读"判定的压缩事件 id（成功压缩类）
  rereads: number;
  rereadSamples: { path: string; conversationId: number }[];
};

function analyzeDb(dbPath: string, sinceMs: number): DbStats {
  const stats: DbStats = {
    summaryCompacts: 0,
    strictCompacts: 0,
    trims: 0,
    fits: 0,
    deferred: 0,
    manual: 0,
    compactIds: [],
    rereads: 0,
    rereadSamples: [],
  };
  const db = new Database(dbPath, { readonly: true });
  try {
    // 压缩轨迹行按文案前缀分类（口径见文件头注释）。时间过滤用 id 兜底：
    // agent_events 没有 ts 列，行数按 id 单调递增，这里用 --since-days 只能近似
    // （按行号占比裁剪不精确），报告里标注 DB 口径是全量统计。
    type Row = { id: number; conversation_id: number; output: string };
    const compactRows = db
      .prepare(
        `SELECT id, conversation_id, output FROM agent_events
         WHERE tool_name = 'compact' AND kind = 'status' ORDER BY id`,
      )
      .all() as Row[];
    for (const row of compactRows) {
      const output = row.output ?? "";
      if (output.startsWith("上下文摘要：")) {
        stats.summaryCompacts += 1;
        stats.compactIds.push(row.id);
      } else if (output.startsWith("纯摘要化保障链")) {
        stats.strictCompacts += 1;
        stats.compactIds.push(row.id);
      } else if (output.startsWith("上下文压缩：省略")) {
        stats.trims += 1;
      } else if (output.startsWith("上下文收口：")) {
        stats.fits += 1;
      } else if (output.includes("推迟压缩")) {
        stats.deferred += 1;
      } else if (output.startsWith("手动压缩：")) {
        stats.manual += 1;
        stats.compactIds.push(row.id);
      }
    }
    void sinceMs; // DB 全量口径（见上注释）

    // 断片率：同一 (conversation, path) 相邻两次 read_file 之间夹有成功压缩事件。
    type ReadRow = { id: number; conversation_id: number; args: string | null };
    const readRows = db
      .prepare(
        `SELECT id, conversation_id, args FROM agent_events
         WHERE tool_name = 'read_file' AND kind = 'tool_start' AND args IS NOT NULL
         ORDER BY id`,
      )
      .all() as ReadRow[];
    const compactIdSet = new Set(stats.compactIds);
    const lastRead = new Map<string, { id: number; conversationId: number }>();
    const compactIdToConv = new Map<number, number>();
    for (const row of compactRows) compactIdToConv.set(row.id, row.conversation_id);
    for (const row of readRows) {
      let path: string | undefined;
      try {
        path = (JSON.parse(row.args ?? "{}") as { path?: string }).path;
      } catch {
        continue;
      }
      if (!path) continue;
      const key = `${row.conversation_id}\u0000${path}`;
      const previous = lastRead.get(key);
      if (previous) {
        // 两次读取之间的压缩事件：同一会话、id 在两次读取之间。
        const compactedBetween = [...compactIdToConv.entries()].some(
          ([compactId, conv]) =>
            conv === row.conversation_id &&
            compactId > previous.id &&
            compactId < row.id &&
            compactIdSet.has(compactId),
        );
        if (compactedBetween) {
          stats.rereads += 1;
          if (stats.rereadSamples.length < 5)
            stats.rereadSamples.push({ path, conversationId: row.conversation_id });
        }
      }
      lastRead.set(key, { id: row.id, conversationId: row.conversation_id });
    }
  } finally {
    db.close();
  }
  return stats;
}

// ── 主流程 ─────────────────────────────────────────────────────────────────

function main(): void {
  const args = parseArgs(process.argv.slice(2));
  const sinceMs = Date.now() - args.sinceDays * 24 * 3600 * 1000;
  const { dbPath, logPath } = resolvePaths(args.db, args.log);

  console.log("== YANZHITI 压缩评估（M3：summary vs summary-strict）==");
  console.log(`DB: ${dbPath}（全量口径，agent_events 无时间列）`);
  console.log(
    `app.log: ${logPath}${existsSync(logPath) ? `（近 ${args.sinceDays} 天，mtime ${new Date(statSync(logPath).mtime).toLocaleString()}）` : "（不存在，跳过）"}`,
  );
  console.log("");

  const logStats = analyzeAppLog(logPath, sinceMs);
  const dbStats = analyzeDb(dbPath, sinceMs);

  // 指标 1：摘要链成功率
  console.log("[1] 摘要链成功率");
  console.log(
    `    summary 模式成功率：${ratio(logStats.summaryOk, logStats.summaryOk + logStats.summaryFailed)}`,
  );
  console.log(
    `    strict 保障链触发率：${ratio(logStats.strictFallback, logStats.summaryOk + logStats.strictFallback)}（目标 <10%）`,
  );
  const modes = Object.entries(logStats.fallbackModes)
    .map(([mode, count]) => `${mode}=${count}`)
    .join("，");
  if (modes) console.log(`    保障链构成：${modes}`);
  if (logStats.strictExhausted > 0)
    console.log(`    ⚠ strict 保障链无产物（strict_exhausted）：${logStats.strictExhausted} 次`);

  // 指标 2：压缩耗时
  console.log("[2] 压缩路径耗时（埋点 durationMs）");
  console.log(`    summary_ok：${p50p95(logStats.durationsSummaryOk)}`);
  console.log(`    strict_fallback：${p50p95(logStats.durationsStrictFallback)}（硬上限 150s）`);

  // 指标 3：断片率
  console.log("[3] 断片率（压缩后重读同一文件）");
  const compactCount = dbStats.compactIds.length;
  console.log(`    压缩事件（成功类）：${compactCount} 次（summary=${dbStats.summaryCompacts} strict=${dbStats.strictCompacts} 手动=${dbStats.manual}）`);
  console.log(`    确定性裁剪发生：${dbStats.trims} 次（strict 模式应为 0）；收口卸历史：${dbStats.fits} 次；门推迟：${dbStats.deferred} 次`);
  console.log(`    压缩后重读：${ratio(dbStats.rereads, compactCount)}（越低越好，strict 应显著低于 summary）`);
  for (const sample of dbStats.rereadSamples)
    console.log(`      · 会话 ${sample.conversationId}：${sample.path}`);

  // 指标 4：超窗与守卫
  console.log("[4] 超窗与守卫");
  console.log(`    收口后仍超窗（overflow）：${logStats.overflow} 次`);
  console.log(`    压缩守卫补回指令（guard_recovered）：${logStats.guardRecovered} 次`);

  console.log("");
  console.log("对比方法：先用默认 summary 模式跑 2 天记下本报告，再切");
  console.log("AGENT_COMPACT_MODE=summary-strict 跑 2 天，对比 [1]/[3] 的变化与 [2] 的 P95。");
}

main();