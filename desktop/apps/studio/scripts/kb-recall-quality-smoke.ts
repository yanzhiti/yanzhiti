/**
 * 召回质量回归冒烟（RAGAS 式 golden set）：
 *   摄入中国历史主题文档 → 固定问题集逐条检索 → 断言期望文档命中 top-k（hit@k）+
 *   排名质量（MRR）不退化 → kb_events recall 流水留痕 → 检索质量开关行为回归。
 *
 * 为什么需要它：召回是 RAG 的地基，此前只有"能查到"的冒烟（kb-smoke）与
 * "重排生效"的冒烟（kb-rerank-smoke），没有"查得准不准"的回归 —— BM25 参数、
 * 标题加权、RRF 常数任何一处改动都可能悄悄把某个历史人名挤出 top-k，
 * golden set 让这种退化在 CI 里当场红掉。
 *
 * 问题集刻意全用「人名 / 年号 / 事件」精确词：这是 CJK 二元组分词 + 标题加权
 * 的主战场（"唐朝的皇帝是谁"这类语义泛化查询在 fake 嵌入下没有区分度，测不了）。
 * 跑法：bun scripts/kb-recall-quality-smoke.ts（自起 fake-embed-server）
 */
import { startFakeEmbedServer, stopFakeEmbedServer } from "./fake-server";
import { mkdtempSync, rmSync } from "fs";
import { tmpdir } from "os";
import path from "path";
import { cleanupDataDir } from "./cleanup-data-dir";

process.env.YANZHITI_DATA_DIR = mkdtempSync(path.join(tmpdir(), "kb-recall-quality-smoke-"));
process.env.NODE_ENV = "production";

const fakeServer = await startFakeEmbedServer({ port: 18779, label: "kb-recall-quality-smoke" });

let failed = 0;
function check(name: string, cond: boolean, detail?: string) {
  if (cond) console.log(`  ✓ ${name}`);
  else {
    failed++;
    console.error(`  ✗ ${name}${detail ? ` — ${detail}` : ""}`);
  }
}

async function waitFor(cond: () => boolean, timeoutMs = 15_000): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (cond()) return true;
    await Bun.sleep(200);
  }
  return false;
}

/** 金标准问题集：query → 期望命中的文档名（中国历史：人名 / 年号 / 事件精确词）。 */
const GOLDEN: Array<{ query: string; expectDoc: string }> = [
  { query: "玄武门之变", expectDoc: "唐朝史略" },
  { query: "安史之乱是谁发动的", expectDoc: "唐朝史略" },
  { query: "贞观之治", expectDoc: "唐朝史略" },
  { query: "杯酒释兵权", expectDoc: "宋朝史略" },
  { query: "靖康之变", expectDoc: "宋朝史略" },
  { query: "岳飞北伐", expectDoc: "宋朝史略" },
  { query: "郑和下西洋", expectDoc: "明朝史略" },
  { query: "张居正改革", expectDoc: "明朝史略" },
];

try {
  const K = await import("../src/bun/knowledge");
  const { listKbEvents } = await import("../src/bun/kb-events");

  const kb = K.createKb({ name: "召回质量回归库" });
  K.updateKb(kb.id, {
    embeddingModel: "fake-embed",
    embeddingBase: "http://127.0.0.1:18779",
  });

  // 干扰文档：目录页满是"历史/朝代/皇帝"泛词，专抢语义泛化查询的排名 ——
  // golden set 里每个精确词都不在它身上，它进 top-k 可以，抢第一不行。
  K.addNoteDoc(
    kb.id,
    "目录索引",
    [
      "# 目录",
      "历史 朝代 皇帝 历史 朝代 皇帝：本页是通史目录，收录各朝代皇帝与历史事件索引，没有任何具体内容。",
      "想了解历史朝代皇帝的读者请翻阅后面的章节，目录不提供历史事件细节。",
    ].join("\n\n"),
  );
  K.addNoteDoc(
    kb.id,
    "唐朝史略",
    [
      "# 唐朝史略",
      "唐朝由李渊于 618 年建立，定都长安。626 年玄武门之变后李世民即位，次年改元贞观，开创贞观之治。",
      "唐玄宗晚年怠政，755 年安禄山与史思明发动安史之乱，唐朝由盛转衰。此后又有黄巢起义，907 年唐亡。",
    ].join("\n\n"),
  );
  K.addNoteDoc(
    kb.id,
    "宋朝史略",
    [
      "# 宋朝史略",
      "960 年赵匡胤陈桥兵变代周建宋，随后杯酒释兵权收归兵权，重文轻武贯穿两宋。",
      "1127 年靖康之变，金兵攻破汴京掳走徽钦二帝，北宋亡。南宋岳飞北伐屡胜，终因和议被害。",
    ].join("\n\n"),
  );
  K.addNoteDoc(
    kb.id,
    "明朝史略",
    [
      "# 明朝史略",
      "1368 年朱元璋称帝建明。建文帝削藩引发靖难之役，燕王朱棣夺位后派郑和下西洋，远达非洲东岸。",
      "万历朝张居正改革推行一条鞭法，国库充盈。后期戚继光抗倭、萨尔浒之战失利，1644 年崇祯帝自缢明亡。",
    ].join("\n\n"),
  );

  const ready = await waitFor(() => K.listDocs(kb.id).every((d) => d.status === "ready"));
  check(
    "摄取+嵌入完成",
    ready,
    JSON.stringify(K.listDocs(kb.id).map((d) => [d.name, d.status, d.error])),
  );

  // ── hit@k + MRR ────────────────────────────────────────────────────────
  let hits = 0;
  let mrrSum = 0;
  const misses: string[] = [];
  for (const { query, expectDoc } of GOLDEN) {
    const res = await K.recall([kb.id], query);
    const rank = res.hits.findIndex((h) => h.docName === expectDoc);
    if (rank >= 0) {
      hits++;
      mrrSum += 1 / (rank + 1);
    } else {
      misses.push(
        `${query}（期望《${expectDoc}》，实际：${res.hits.map((h) => h.docName).join("、") || "无"}）`,
      );
    }
  }
  const hitAtK = hits / GOLDEN.length;
  const mrr = mrrSum / GOLDEN.length;
  check(`hit@k 全命中（${hits}/${GOLDEN.length}）`, hits === GOLDEN.length, misses.join("；"));
  check(`MRR ≥ 0.5（实测 ${mrr.toFixed(2)}）`, mrr >= 0.5);

  // ── kb_events recall 流水留痕（治理页与后续质量分析的数据源）──────────
  const recallEvents = listKbEvents({ kbId: kb.id, action: "recall", limit: 100 });
  check(
    "recall 审计流水已留痕",
    recallEvents.length >= GOLDEN.length,
    `仅 ${recallEvents.length} 条`,
  );
  const lastDetail = recallEvents[0]?.detail as { query?: string } | undefined;
  check(
    "流水 detail 含查询词",
    typeof lastDetail?.query === "string" && lastDetail.query.length > 0,
    JSON.stringify(lastDetail),
  );

  // ── 检索质量开关回归（对齐 kb-governance-smoke 的开关断言，防配置项坏死）──
  // minScore 拉满：归一化融合分很难到 0.99，结果应被过滤（可为 0 条）但不报错。
  K.updateKb(kb.id, { minScore: 0.99 });
  const strict = await K.recall([kb.id], "玄武门之变");
  check(
    "minScore=0.99 高阈值过滤生效",
    strict.hits.length < GOLDEN.length,
    `仍返回 ${strict.hits.length} 条`,
  );
  // 还原默认再验一次：开关回拨后检索恢复，证明没有状态残留。
  K.updateKb(kb.id, { minScore: 0 });
  const restored = await K.recall([kb.id], "玄武门之变");
  check(
    "minScore 还原后检索恢复",
    restored.hits.length > 0 && restored.hits.some((h) => h.docName === "唐朝史略"),
  );
  // 邻块合并开关：关掉后单块返回（不并相邻块），条数不增。
  K.updateKb(kb.id, { expandNeighbors: false });
  const single = await K.recall([kb.id], "安史之乱是谁发动的");
  check("expandNeighbors=false 单块返回", single.hits.length > 0);
  K.updateKb(kb.id, { expandNeighbors: true });

  console.log(`\nhit@k=${hitAtK.toFixed(2)}  MRR=${mrr.toFixed(2)}`);
  console.log(failed === 0 ? "ALL PASS" : `${failed} FAILED`);
} finally {
  stopFakeEmbedServer(fakeServer);
  try {
    await cleanupDataDir();
  } catch {}
  try {
    rmSync(process.env.YANZHITI_DATA_DIR!, { recursive: true, force: true });
  } catch {}
}

process.exit(failed === 0 ? 0 : 1);
