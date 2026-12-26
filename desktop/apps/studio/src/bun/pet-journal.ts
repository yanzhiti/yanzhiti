/**
 * 白泽的周记（岛宠一体 B7 §1.C 成长日记）。
 *
 * 每周把「这一周真实发生的事」写成一篇故事化复盘，送达通知中心 —— 不弹岛、
 * 不打扰，素材全部来自落库数据（usage_turns / knowledge_docs），统计为零才
 * 不写（绝不编造数字）。明确不学 Loomy 的 gacha/签到：这里没有虚荣数值。
 *
 * 周记是确定性模板拼装（不调模型）：宠物开口要快、要免费、要可测试；
 * 话术质量靠模板打磨，不靠运行时生成。
 */
import { db } from "./db/index";
import { knowledgeDocs, usageTurns } from "./db/schema";
import { getSetting, updateSettings } from "./db/settings";
import { notify } from "./notifications";
import { gte, sql } from "drizzle-orm";

const JOURNAL_KEY = "PET_JOURNAL_LAST";
const WEEK_MS = 7 * 24 * 60 * 60 * 1000;

/** 周记的一条统计行。 */
type JournalStat = {
  turns: number;
  okTurns: number;
  docs: number;
  /** 本周占比最高的任务类型（没有回合时为 null）。 */
  topTaskType: string | null;
};

function collectStats(since: number): JournalStat {
  const stat: JournalStat = { turns: 0, okTurns: 0, docs: 0, topTaskType: null };
  try {
    const rows = db
      .select({
        taskType: usageTurns.taskType,
        n: sql<number>`count(*)`,
        ok: sql<number>`sum(case when ${usageTurns.success} = 1 then 1 else 0 end)`,
      })
      .from(usageTurns)
      .where(gte(usageTurns.createdAt, since))
      .groupBy(usageTurns.taskType)
      .all();
    // 行数最多的类型 = 「本周主要在忙的事」（分组数很小，内存里挑一遍即可）。
    let best: { type: string; n: number } | null = null;
    for (const row of rows) {
      stat.turns += row.n;
      stat.okTurns += row.ok;
      if (!best || row.n > best.n) best = { type: row.taskType, n: row.n };
    }
    stat.topTaskType = best?.type ?? null;
    stat.docs =
      db
        .select({ n: sql<number>`count(*)` })
        .from(knowledgeDocs)
        .where(gte(knowledgeDocs.createdAt, since))
        .get()?.n ?? 0;
  } catch {
    // 库没就绪 / 查询失败：按零素材处理，这周不写。
    stat.turns = 0;
    stat.okTurns = 0;
    stat.docs = 0;
    stat.topTaskType = null;
  }
  return stat;
}

/**
 * 到点就写一篇周记（notify 落通知中心），返回是否真的写了。
 *
 * 节奏：距上一篇 ≥7 天才有资格写；没素材（零回合且零文档）不写、只推进
 * 时间戳 —— 免得每周一固定弹一篇「本周什么都没发生」的空话。
 */
export function maybeWritePetJournal(now = Date.now()): boolean {
  const lastRaw = getSetting(JOURNAL_KEY);
  const last = lastRaw ? Number(lastRaw) : 0;
  if (Number.isFinite(last) && last > 0 && now - last < WEEK_MS) return false;

  // 上限回看 30 天：上次周记更久远时（长期没开机），也别把半年前的账翻出来。
  const since = last > 0 ? Math.max(last, now - 30 * 24 * 60 * 60 * 1000) : now - WEEK_MS;
  const stat = collectStats(since);
  if (stat.turns === 0 && stat.docs === 0) {
    updateSettings({ PET_JOURNAL_LAST: String(now) });
    return false;
  }

  const parts: string[] = [];
  if (stat.turns > 0) {
    parts.push(
      stat.okTurns === stat.turns
        ? `陪你跑完了 ${stat.turns} 个回合，一次都没摔跤`
        : `陪你跑了 ${stat.turns} 个回合（${stat.okTurns} 个顺利到家）`,
    );
  }
  if (stat.docs > 0) parts.push(`往知识之海里衔了 ${stat.docs} 块石头`);
  if (stat.topTaskType && stat.turns > 0) parts.push(`大多时候在忙「${stat.topTaskType}」`);
  const body =
    parts.length > 0
      ? `这周${parts.join("、")}。小岛又热闹了一点 —— 点开我看看。`
      : "这周岛上很安静。";
  notify({ kind: "info", title: "白泽的周记", body });
  updateSettings({ PET_JOURNAL_LAST: String(now) });
  return true;
}

/** 主进程启动时调用一次：5 分钟后检查（避开启动风暴），此后每 6 小时检查。 */
export function startPetJournal(): void {
  const check = () => {
    try {
      maybeWritePetJournal();
    } catch {
      // 周记是锦上添花，任何失败都静默 —— 不为装饰性内容引入错误路径。
    }
  };
  const first = setTimeout(check, 5 * 60_000);
  first.unref?.();
  const timer = setInterval(check, 6 * 60 * 60 * 1000);
  timer.unref?.();
}
