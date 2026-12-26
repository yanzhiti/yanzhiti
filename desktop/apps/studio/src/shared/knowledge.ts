/**
 * 知识库（本地 RAG）共享类型：bun 主进程与 mainview 都要用，
 * 不 import 任何运行时模块，保持类型-only。
 */

/** 数据源类型：本地文件 / 手写笔记 / 网页 / 代码库 Wiki（OpenWiki 产出）。 */
export type KbDocKind = "file" | "note" | "web" | "codebase";

/** 摄取管道状态：pending → parsing → chunking → (embedding) → ready | failed。 */
export type KbDocStatus = "pending" | "parsing" | "chunking" | "embedding" | "ready" | "failed";

/** 单条命中来源（关键词 / 向量 / 两者都命中）。 */
export type KbHitMethod = "keyword" | "vector" | "both" | "graph";

/** 聊天回答里的引用溯源（存在 assistant 消息行上）。 */
export type KbCitation = {
  /** 注入上下文里的编号，正文以 [n] 标注。 */
  n: number;
  kbId: number;
  kbName: string;
  docId: number;
  docName: string;
  /** 文档内分块序号（1 起）。 */
  seq: number;
  /** 内容开头预览，悬浮提示用。 */
  snippet: string;
};

/** 检索管线单阶段原始分（召回测试页展开显示各阶段贡献；聊天链路不消费）。 */
export type KbStageScore = {
  /** bm25（关键词原始分）| vector（余弦相似度）| rrf（融合分）| rerank（重排 0-1）| graph（图谱加分） */
  stage: "bm25" | "vector" | "rrf" | "rerank" | "graph";
  /** 该阶段的原始分（未归一化，仅供调参对比）。 */
  score: number;
};

/** 单条召回命中（召回测试页与检索内部共用）。 */
export type KbHit = {
  kbId: number;
  kbName: string;
  docId: number;
  docName: string;
  chunkId: number;
  seq: number;
  content: string;
  charCount: number;
  /** 融合后归一化得分（0-1，仅展示排序用）。 */
  score: number;
  method: KbHitMethod;
  keywordScore: number | null;
  vectorScore: number | null;
  /** 经过重排模型二次打分时为 true，rerankScore 为其相关性得分（0-1）。 */
  reranked?: boolean;
  rerankScore?: number | null;
  /** 分块所在标题路径（摄取时记录），引用与调试用。 */
  headingPath?: string | null;
  /** 在来源正文中的字符偏移（开启相邻分块合并时覆盖整段范围）。 */
  charStart?: number | null;
  charEnd?: number | null;
  /** 合并了相邻分块时，被并入的分块序号（含自身）。 */
  mergedSeqs?: number[];
  /** 各检索阶段原始分（召回测试页展开显示；聊天链路不消费）。 */
  stages?: KbStageScore[];
};

/**
 * 答案归因校验结果（存 assistant 消息行上，异步完成后推给前端）。
 *
 * 设计约束：**标注不拦截** —— 校验器自己也会出错，结果只作为参考信息展示，
 * 绝不阻止答案返回。失败（status=failed）时界面不显示任何标记。
 */
export type KbVerification = {
  status: "done" | "failed";
  /** 参与校验的断言句总数。 */
  total: number;
  /** 被检索证据支持的句子数。 */
  supported: number;
  /** 未被证据支持的句子序号（1 起，按正文顺序）。 */
  unsupported: number[];
  /** 完成本次校验的模型（口径参考：同一答案换模型重验结果可能不同）。 */
  model: string;
  /** 校验耗时（毫秒）。 */
  elapsedMs: number;
};

/** 摄取队列中的一条作业（文档列表据此展示「排队中 / 第 2 次重试」）。 */
export type KbIngestJobView = {
  docId: number;
  state: "queued" | "running" | "done" | "failed" | "canceled";
  attempts: number;
  maxAttempts: number;
  nextRunAt: number;
  lastError: string | null;
};

/** 检索索引的运行时占用（治理页展示，帮助判断内存与规模）。 */
export type KbIndexStats = {
  kbId: number;
  chunks: number;
  vectors: number;
  dimensions: number;
  terms: number;
  bytes: number;
  builtAt: number;
};

/** 审计流水条目：谁在什么时候导入/删除/检索了什么。 */
export type KbEventEntry = {
  id: number;
  kbId: number | null;
  docId: number | null;
  action: string;
  detail: unknown;
  actor: string;
  createdAt: number | null;
};

// ---------------------------------------------------------------------------
// RAG 基准评估：把"调参凭体感"变成量化指标。
// 评估集存在知识库行上（eval_set 列，JSON 数组），每条用例是一个真实提问
// + 期望命中的文档/关键词；kbEval 逐条跑召回，汇总 hitRate 与最佳排名。
// ---------------------------------------------------------------------------

/** 评估集单条用例。 */
export type KbEvalCase = {
  /** 真实提问（与用户实际问法一致，不要改写成关键词）。 */
  query: string;
  /** 期望命中的文档 id 列表（hitRate 分母；与 expectedKeywords 至少填一项）。 */
  expectedDocIds?: number[];
  /** 期望命中的关键词（命中内容含任一即算部分命中，用于无文档标注时的粗判）。 */
  expectedKeywords?: string[];
};

/** 单条用例的评估结果。 */
export type KbEvalCaseResult = {
  query: string;
  /** 期望文档出现在召回结果里的比例（0-1）；无文档标注时按关键词命中比例算。 */
  hitRate: number;
  /** 期望文档中的最高排名（1 起；全部未命中为 null）。 */
  bestRank: number | null;
  /** 本条召回的命中条数。 */
  recalled: number;
  /** 召回内容里命中的期望关键词数（有标注时）。 */
  keywordHits: number;
  /** 该条耗时 ms。 */
  elapsedMs: number;
};

/** 评估汇总（存 kb_events action=eval 的 detail，也直接回给前端）。 */
export type KbEvalResult = {
  cases: KbEvalCaseResult[];
  /** 平均 hitRate（0-1）。 */
  avgHitRate: number;
  /** 平均最佳排名（越小越好；全部未命中的用例按排名 = topK+1 计入）。 */
  avgBestRank: number;
  /** 用例数。 */
  total: number;
  /** 总耗时 ms。 */
  elapsedMs: number;
};

// ---------------------------------------------------------------------------
// 知识图谱三元组：摄取时 LLM 抽取的（主-谓-宾），检索时实体匹配加分。
// ---------------------------------------------------------------------------

/** 知识图谱三元组视图（召回测试页图谱面板展示用）。 */
export type KbTripleView = {
  id: number;
  docId: number;
  docName: string;
  chunkId: number;
  subject: string;
  relation: string;
  object: string;
};
