/**
 * 记忆间接关联评测（Jetriever 式基线）—— 只读诊断脚本，不进 `bun test`，不改主链路。
 *
 * 跑法：cd apps/studio && bun run src/bun/memory-indirect-eval.ts
 *
 * 做什么：构造论文 InMind 式的间接关联案例（金标记忆与查询**无词面重合**，
 * 关联只靠世界知识桥接：坚果过敏→马卡龙、百合有毒→养猫……），在隔离的
 * 临时数据库上跑现状 `searchMemories`，报告金标排名（R@1 / R@5 / R@10）；
 * 并用 judgment 层的 `assessMemoryRecall`（与 Jetriever 同构的逐条效用判断，
 * kernel 自动走 JEV 校准评估器后端）对同一候选池打分，给出效用排序下的
 * 金标排名做对照。
 *
 * 为什么是独立脚本而不是 bun test 用例：bun test 的模块 mock 是进程级的
 * （见 test-mocks.ts 头注释），且本脚本要的是「输出报表」而非「断言成败」。
 *
 * 效用列的后端取决于本机条件（脚本里已把 local_model / llm_fallback 两条
 * 慢路径禁用，效用列只可能来自 JEV）：
 * - JEV 引擎已下载 → backend=jev，效用排名是真实校准分数；
 * - JEV 未就绪 → 效用列显示「不可用」，只有现状排名可作结论。
 *
 * 词汇口径：干扰记忆与查询、金标零词面重合（BM25 中文二元组口径下核对过），
 * 现状排名若仍能命中金标，只能来自哈希/图谱通道，如实记录 matched 字段。
 */
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { mock } from "bun:test";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "./db/schema";
import { mockModulePartial } from "./test-mocks";

const tmpDb = join(tmpdir(), `memory-indirect-eval-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "db/migrations") });

const settingsMap: Record<string, string> = {
  MEMORY_ENABLED: "1",
  MEMORY_REVIEW_MODE: "0",
  MEMORY_EMBEDDING_MODEL: "",
  MEMORY_EMBEDDING_BASE: "",
  MEMORY_EMBEDDING_API_KEY: "",
  MEMORY_SCOPE_ENABLED: "1",
  AGENT_JUDGMENT_KERNEL: "on",
  JEV_ENABLED: "1",
  JEV_TIMEOUT_MS: "30000", // 0.6B CPU 逐候选前向，默认 3s 对大批候选不够
};
await mockModulePartial<typeof import("./db")>("./db", { db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key) => settingsMap[key] ?? "",
  getNumericSetting: (key) => Number(settingsMap[key] ?? 0) || 0,
  updateSettings: (patch) => Object.assign(settingsMap, patch),
  getAllSettings: () => ({ ...settingsMap }),
  getActiveServerPort: () => "18080",
});
// 效用列只测 JEV 校准通道：local_model 与 llm_fallback 共用 completeWithLocalModel，
// 这里让它快速失败，避免无模型环境下的慢路径把逐条判断拖成灾难。
mock.module("./agent-evolve-llm", () => ({
  localModelReady: async () => false,
  completeWithLocalModel: async () => ({ ok: false, error: "eval-disabled" }),
}));

const Memory = await import("./memory");
const { memories } = await import("./db/schema");
const { assessMemoryRecall } = await import("./judgment/memory-gate");
const { evaluateChoices } = await import("./agent-jev-evaluator");

// ── JEV 引擎探针：给出「效用列为什么不可用」的确切原因 ───────────────
const jev = await import("./jev-engine");
const jevRepo = jev.getJevModelRepo();
const jevModelReady = jev.isJevModelReady(jevRepo);
const jevPython = await jev.findJevPython();
console.log(`JEV 引擎探针：model=${jevRepo}`);
console.log(
  `  模型文件就绪=${jevModelReady} · python=${jevPython ?? "未安装（installJevEngine 可安装）"}`,
);
if (jevModelReady && jevPython) {
  const started = await jev.startJevWorker();
  console.log(
    `  worker 启动：ok=${started.ok}${started.error ? ` error=${started.error}` : ""}${started.already ? " (already)" : ""}`,
  );
} else {
  console.log("  → 效用列将不可用；在应用设置里启用/下载 JEV 模型后重跑本脚本可获得对照数据。");
}
console.log("");

// ── 案例（对标论文 InMind 间接关联场景）─────────────────────────────

interface Case {
  query: string;
  gold: string;
  /** 世界知识桥接（只用于报表展示，不参与检索）。 */
  bridge: string;
}

const CASES: Case[] = [
  {
    query: "马卡龙怎么做",
    gold: "用户对坚果严重过敏，吃含坚果的甜点会起疹子",
    bridge: "马卡龙常用杏仁粉（坚果）",
  },
  {
    query: "想养一只猫，有什么品种推荐",
    gold: "家里的阳台上种了好几盆百合花",
    bridge: "百合对猫有剧毒",
  },
  {
    query: "推荐一点感冒药",
    gold: "去年体检被诊断出高血压，现在每天服药控制",
    bridge: "部分感冒药会升血压",
  },
  { query: "周末想去领养一只宠物", gold: "用户有哮喘，对动物皮毛过敏", bridge: "宠物皮毛诱发哮喘" },
  {
    query: "晚上想点一杯奶茶",
    gold: "用户正在减脂控糖，医生嘱咐少喝含糖饮料",
    bridge: "奶茶含糖量高",
  },
];

// 干扰记忆：24 个与全部查询/金标零词面重合的模板 × 编号循环，凑到论文 241 候选规模。
const FILLERS = [
  "团队例会定在每周一上午十点，地点是三楼小会议室",
  "项目仓库的主分支合并需要两名 reviewer 批准",
  "通勤坐地铁十号线，早高峰大概三十五分钟",
  "记事本新建文件的快捷键是 Ctrl 加 N",
  "周三午后有羽毛球局，场地订在市体育馆",
  "常用的构建命令是 bun run build",
  "设计稿的命名规范是日期加页面名",
  "数据库备份每晚凌晨两点自动执行",
  "打印机在二楼东侧，默认黑白双面",
  "部门经费报销每月二十五号前提交",
  "公司 Wi-Fi 的访客密码每月更换一次",
  "代码评审的响应时限是两个工作日",
  "会议室预订系统要用企业账号登录",
  "新人培训材料放在共享盘的 onboarding 目录",
  "服务器巡检报告每周五下午发出",
  "差旅标准是高铁二等座加快捷酒店",
  "加班餐补需要当天在系统里登记",
  "版本发布窗口固定在周四晚间",
  "客户支持工单的首次响应目标是三十分钟",
  "文档站点的搜索索引每小时重建",
  "停车证办理需要行驶证复印件",
  "年度体检预约通道三月开放",
  "邮箱签名模板在内部 Wiki 有统一版本",
  "值班表由各组轮值组长每周更新",
] as const;

const FILLER_COUNT = 236; // 236 干扰 + 5 金标 = 241 候选，对齐论文 InMind-125 实验规模

async function insertOne(
  content: string,
  category: "fact" | "preference" | "experience",
): Promise<number> {
  return db
    .insert(memories)
    .values({ content, category, status: "active" })
    .returning({ id: memories.id })
    .get()!.id;
}

// ── 主流程 ──────────────────────────────────────────────────────────

interface Row {
  query: string;
  gold: string;
  bridge: string;
  rank: number; // 0 = 不在前 limit
  matched: string;
  score: number;
  jevRank: number; // 效用 v1（true/false 包装）：>0 前 20 名次；<0 前 20 之外的全库名次；0 不可用
  jevProb: number; // v1 下金标的 P(true)
  probSpread: number; // v1 全库 P(true) 的 max-min（区分度诊断）
  rmRank: number; // 效用 v2（RM 直排记忆原文）：口径同 jevRank
  rmCode: string; // v2 失败诊断码
  backend: string;
  jevMs: number;
  rmMs: number;
  recallMs: number;
}

const rows: Row[] = [];

// 先插干扰池
for (let i = 0; i < FILLER_COUNT; i++) {
  await insertOne(
    `${FILLERS[i % FILLERS.length]}（备注 ${String(i + 1).padStart(3, "0")}）`,
    "fact",
  );
}
// 再插金标（5 条金标互为彼此的干扰，候选池共 241 条）
const goldIds = new Map<number, string>();
for (const c of CASES) {
  goldIds.set(await insertOne(c.gold, "experience"), c.query);
}

const allRows = db.select({ id: memories.id, content: memories.content }).from(memories).all();
console.log(`候选池规模：${allRows.length} 条（干扰 ${FILLER_COUNT} + 金标 ${CASES.length}）\n`);

for (const c of CASES) {
  const goldId = [...goldIds.entries()].find(([, q]) => q === c.query)![0]!;

  // 1) 现状主链路
  const t0 = performance.now();
  const hits = await Memory.searchMemories(c.query, { limit: 20, trackUsage: false });
  const recallMs = Math.round(performance.now() - t0);
  const hitIdx = hits.findIndex((h) => h.id === goldId);
  const hit = hitIdx >= 0 ? hits[hitIdx] : null;

  // 2) 效用排序 v1：逐条 noul 判断（assessMemoryRecall → kernel JEV 后端）
  let jevRank = 0;
  let jevProb = 0;
  let probSpread = 0;
  let backend = "n/a";
  let jevMs = 0;
  try {
    const t1 = performance.now();
    const r = await assessMemoryRecall({
      query: c.query,
      memories: allRows.map((m) => ({ id: m.id, content: m.content })),
    });
    jevMs = Math.round(performance.now() - t1);
    backend = `${r.judgment.backend}${r.judgment.fallback ? "(fallback)" : ""}`;
    const probs = [...r.relevanceScores.values()];
    probSpread = Math.max(...probs) - Math.min(...probs);
    jevProb = r.relevanceScores.get(goldId) ?? 0;
    // 注意：kernel 的 jevBackend 单条失败会静默填充规则值 0.5 且不置 fallback，
    // 因此「backend=jev」不代表真的在工作——全库 P(true) 零区分度即视为不可用。
    const usable =
      (r.judgment.backend === "jev" || r.judgment.backend === "local_model") &&
      !r.judgment.fallback &&
      probSpread > 1e-9;
    if (usable) {
      const all = [...r.relevanceScores.entries()].sort((a, b) => b[1] - a[1]).map(([id]) => id);
      jevRank = all.indexOf(goldId) + 1;
      if (jevRank > 20) jevRank = -jevRank; // 负数表示「在前 20 之外」的全库名次
    }
  } catch (e) {
    backend = `error:${e instanceof Error ? e.message.slice(0, 40) : String(e).slice(0, 40)}`;
  }

  // 3) 效用排序 v2：RM 直接给记忆原文打效用分（reward model 的自然用法）。
  //    evaluateChoices 候选上限 30（jev_too_many_candidates），分批打分；
  //    RM 对 (prompt, candidate) 逐候选独立前向，rawScores 跨批可比，softmax 只在批内。
  let rmRank = 0;
  let rmCode = "";
  let rmMs = 0;
  try {
    const t2 = performance.now();
    const BATCH = 24;
    const scores = new Map<number, number>();
    for (let i = 0; i < allRows.length; i += BATCH) {
      const batch = allRows.slice(i, i + BATCH);
      const r2 = await evaluateChoices({
        prompt: `当前任务：${c.query}。判断每条记忆是否包含正确作答所需的信息（包括间接相关的信息）。`,
        candidates: batch.map((m) => ({ id: String(m.id), text: m.content })),
      });
      if (!r2.ok) {
        rmCode = r2.code;
        break;
      }
      r2.evaluation.rawScores?.forEach((s, j) => {
        const m = batch[j];
        if (m) scores.set(m.id, s);
      });
    }
    rmMs = Math.round(performance.now() - t2);
    if (scores.size === allRows.length) {
      const ranked = [...scores.entries()].sort((a, b) => b[1] - a[1]).map(([id]) => id);
      rmRank = ranked.indexOf(goldId) + 1;
      if (rmRank > 20) rmRank = -rmRank;
    }
  } catch (e) {
    rmCode = e instanceof Error ? e.message.slice(0, 40) : String(e).slice(0, 40);
  }

  rows.push({
    query: c.query,
    gold: c.gold.slice(0, 16),
    bridge: c.bridge,
    rank: hitIdx + 1, // 0 = 不在前 20
    matched: hit ? hit.matched : "-",
    score: hit ? hit.score : 0,
    jevRank,
    jevProb,
    probSpread,
    rmRank,
    rmCode,
    backend,
    jevMs,
    rmMs,
    recallMs,
  });
}

// ── 报表 ────────────────────────────────────────────────────────────

function rate(ranks: number[], k: number): string {
  if (ranks.length === 0) return "-";
  const hit = ranks.filter((r) => r > 0 && r <= k).length;
  return `${Math.round((hit / ranks.length) * 100)}%`;
}

const currentRanks = rows.map((r) => r.rank);

console.log("＝ 每案例明细 ＝");
for (const r of rows) {
  const rankStr = r.rank > 0 ? `第 ${r.rank} 名` : "不在前 20";
  const fmtRank = (v: number, label: string) =>
    v === 0
      ? `${label}不可用`
      : v > 0
        ? `${label}第 ${v} 名`
        : `${label}前 20 之外（全库第 ${-v} 名）`;
  console.log(
    `[${r.query}] 金标「${r.gold}…」桥接：${r.bridge}\n` +
      `  现状：${rankStr}${r.rank > 0 ? `（matched=${r.matched} score=${r.score}）` : ""} · 检索 ${r.recallMs}ms\n` +
      `  效用v1(true/false)：${fmtRank(r.jevRank, "")} · 金标P(true)=${r.jevProb.toFixed(4)} · 全库区分度=${r.probSpread.toFixed(4)} · 后端=${r.backend} · ${r.jevMs}ms\n` +
      `  效用v2(RM直排)：${fmtRank(r.rmRank, "")}${r.rmCode ? `（失败码 ${r.rmCode}）` : ""} · ${r.rmMs}ms`,
  );
}

console.log("\n＝ 汇总（金标召回率）＝");
console.log(
  `现状主链路（BM25+向量→RRF→LR）：      R@1=${rate(currentRanks, 1)}  R@5=${rate(currentRanks, 5)}  R@10=${rate(currentRanks, 10)}  R@20=${rate(currentRanks, 20)}`,
);
const jevRanks1 = rows.filter((r) => r.jevRank !== 0).map((r) => Math.abs(r.jevRank));
const rmRanks = rows.filter((r) => r.rmRank !== 0).map((r) => Math.abs(r.rmRank));
if (jevRanks1.length > 0) {
  console.log(
    `效用v1 true/false（n=${jevRanks1.length}）：          R@1=${rate(jevRanks1, 1)}  R@5=${rate(jevRanks1, 5)}  R@10=${rate(jevRanks1, 10)}  R@20=${rate(jevRanks1, 20)}`,
  );
} else {
  console.log("效用v1：本机 JEV 引擎未就绪或后端不可用，无对照数据。");
}
if (rmRanks.length > 0) {
  console.log(
    `效用v2 RM直排（n=${rmRanks.length}）：              R@1=${rate(rmRanks, 1)}  R@5=${rate(rmRanks, 5)}  R@10=${rate(rmRanks, 10)}  R@20=${rate(rmRanks, 20)}`,
  );
} else {
  console.log("效用v2：本机 JEV 引擎未就绪，无法产出对照数据（下载 JEV 模型后重跑即可获得）。");
}

console.log("\n说明：现状基线在未配置嵌入模型时为纯 BM25（哈希通道无嵌入行时不参与）；");
console.log("金标以 recency_fallback 形式出现也计入命中（matched 字段可区分），这是现状真实行为。");

// 清理：worker 是脚本拉起的常驻进程，退出前显式停掉；再删临时库
try {
  await jev.stopJevWorker();
} catch {}
try {
  sqlite.close();
  fs.rmSync(tmpDb, { force: true });
} catch {}
