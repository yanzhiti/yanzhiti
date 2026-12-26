/** 记忆功能前后端共享类型（RPC 边界）。 */

/**
 * 记忆分类：参照主流记忆框架的多扇区模型，
 * fact=事实 preference=偏好 experience=经验 skill=技能 other=其他。
 */
export type MemoryCategory = "fact" | "preference" | "experience" | "skill" | "other";

export const MEMORY_CATEGORIES: MemoryCategory[] = [
  "fact",
  "preference",
  "experience",
  "skill",
  "other",
];

/**
 * 记忆生命周期：
 * - active     可用（默认）；
 * - pending    待用户确认（开启「写入需确认」后 Agent 的写入先落这里，不进检索与提示词）；
 * - archived   归档：长期未被用到的低价值记忆不再注入，但仍可被检索/恢复；
 * - superseded 已被新记忆取代（冲突更新的旧事实），保留可追溯但不参与检索排序；
 * - deleted    软删除：删除只打标记，正文与事件审计保留，可经恢复入口找回。
 */
export type MemoryStatus = "active" | "pending" | "archived" | "superseded" | "deleted";

/** 参与生命周期流转的状态；deleted 不在其中——它不进任何检索/注入/维护路径，只留给恢复入口。 */
export const MEMORY_STATUSES: MemoryStatus[] = ["active", "pending", "archived", "superseded"];

/** "open" 是列表别名（除 superseded 之外），"all" 是全部；两者都不是真实存储状态。 */
export type MemoryStatusView = MemoryStatus | "all" | "open";
export const MEMORY_STATUS_VIEWS: MemoryStatusView[] = [
  "open",
  "all",
  "active",
  "pending",
  "archived",
  "superseded",
  "deleted",
];

/**
 * 把 UI 状态视图解析成实际状态集合 + 是否显示过期条目。
 *
 * 列表、检索、RPC 三处必须共用这一份解析：此前 RPC 把别名 "open" 当成 hit.status
 * 字面比较，导致默认视图带关键词搜索恒为空。规则收敛到这里后，别名不可能再漂移。
 */
export function resolveStatusView(view: MemoryStatusView | undefined): {
  statuses: MemoryStatus[];
  showExpired: boolean;
} {
  switch (view ?? "open") {
    case "all":
      return { statuses: [...MEMORY_STATUSES], showExpired: true };
    case "open":
      return { statuses: ["active", "pending", "archived"], showExpired: false };
    case "archived":
      return { statuses: ["archived"], showExpired: true };
    case "superseded":
      return { statuses: ["superseded"], showExpired: true };
    case "deleted":
      return { statuses: ["deleted"], showExpired: true };
    case "pending":
      return { statuses: ["pending"], showExpired: false };
    case "active":
    default:
      return { statuses: ["active"], showExpired: false };
  }
}

export interface MemoryEntry {
  id: number;
  content: string;
  category: MemoryCategory;
  tags: string[];
  /** manual = 界面手工录入；agent = Agent / CLI / MCP 写入。 */
  source: "manual" | "agent";
  pinned: boolean;
  usageCount: number;
  lastAccessedAt: number | null;
  createdAt: number | null;
  updatedAt: number | null;
  /** 重要度 0..1：分类默认值 + 复用/置顶加成，参与检索打分与归档判定。 */
  importance: number;
  status: MemoryStatus;
  /** 来源描述：ui / cli / rest / mcp:claude / agent:conv-12。 */
  sourceRef: string | null;
  /** 项目作用域（工作区绝对路径，NULL = 全局记忆）。 */
  scope: string | null;
  /** 被哪条记忆取代。 */
  supersededBy: number | null;
  /** 可选失效时间（毫秒时间戳）。 */
  validUntil: number | null;
  /** 演化状态（可选，仅备份/迁移时携带）：导出时写入，导入时恢复，避免备份后本能/权重归零。 */
  weight?: number;
  recallCount?: number;
  reflectionVerified?: number;
  instinct?: number;
  refractoryUntil?: number;
  lastDecayedAt?: number;
}

/** 检索命中：带分数拆解，便于 UI / 调试回答「为什么召回它」。 */
export interface MemoryHit extends MemoryEntry {
  /** 综合得分 0..1。 */
  score: number;
  /** 词法/语义相关度 0..1。 */
  relevance: number;
  /** 重要度归一 0..1。 */
  importanceScore: number;
  /** 新鲜度 0..1（按半衰期衰减）。 */
  recency: number;
  /** 命中来源：关键词 / 向量 / 两者 / 新鲜度兜底 / 效用排序补入。 */
  matched: "keyword" | "vector" | "both" | "recency_fallback" | "utility";
}

export interface MemorySaveResult {
  memory: MemoryEntry;
  /** created=新建；merged=与已有记忆合并；pending=待确认；blocked 由 error 返回。 */
  action: "created" | "merged" | "pending";
  /** merged：并入的既有条目 id。 */
  mergedWith?: number;
  /** 被本次写入取代的旧记忆 id。 */
  superseded?: number[];
  /** 因写入冷却被拒绝取代的旧记忆 id（刚写入不久，先让用户确认再取代）。 */
  supersedeBlocked?: number[];
}

export interface MemoryStats {
  total: number;
  active: number;
  pending: number;
  archived: number;
  superseded: number;
  /** 软删除（deleted 状态）条数：行保留在库、可在界面恢复。 */
  deleted: number;
  pinned: number;
  /** 项目作用域记忆条数。 */
  scoped: number;
  agentWritten: number;
  updatedLast7d: number;
  /** 记忆正文总字符数（估算上下文成本）。 */
  chars: number;
  byCategory: Record<MemoryCategory, number>;
  /** 检索次数 / 命中次数（命中 = 至少返回 1 条）。 */
  searches: number;
  hitSearches: number;
  /** 写入合并次数与安全拦截次数。 */
  merges: number;
  blocked: number;
  /** 归档总数（累计）。 */
  archivedTotal: number;
  /** 已过期但仍处于 active 状态的条数（等待维护归档；不计入 active 可用数）。 */
  expiredActive: number;
  /** 已向量化的条数与嵌入模型名（未配置为空）。 */
  embedded: number;
  embeddingModel: string;
}

/** 记忆图谱模式：tag=标签共现地图；entity=三元组实体关系图。 */
export type MemoryGraphMode = "tag" | "entity";

/** 图谱节点上附带的一条示例记忆（只截取展示所需字段）。 */
export interface MemoryGraphSample {
  id: number;
  content: string;
  category: MemoryCategory;
}

/** 图谱节点：坐标由主进程离线算好，前端只渲染，不跑物理动画。 */
export interface MemoryGraphNode {
  id: string;
  label: string;
  kind: "tag" | "entity";
  /** 出现次数（标签=含该标签的记忆数；实体=三元组提及次数）。 */
  count: number;
  /** 剪枝后的连接数。 */
  degree: number;
  x: number;
  y: number;
  r: number;
  /** 是否常显标签（总览时只显示高度节点）。 */
  labelOn: boolean;
  color: string;
  group: number;
  samples: MemoryGraphSample[];
}

export interface MemoryGraphLink {
  source: string;
  target: string;
  weight: number;
  /** 实体模式下聚合的关系名（最多 3 个，用 / 连接）。 */
  relation?: string;
}

export interface MemoryGraphStats {
  mode: MemoryGraphMode;
  memories: number;
  triples: number;
  /** 剪枝前候选节点数。 */
  candidates: number;
  /** 剪枝后节点数。 */
  nodes: number;
  links: number;
  droppedNodes: number;
  droppedLinks: number;
  generatedAt: number;
}

export interface MemoryGraphData {
  mode: MemoryGraphMode;
  nodes: MemoryGraphNode[];
  links: MemoryGraphLink[];
  stats: MemoryGraphStats;
}
export interface MemoryEventEntry {
  id: number;
  memoryId: number | null;
  action: string;
  detail: unknown;
  createdAt: number | null;
}

/**
 * 写入与注入的硬约束：前后端共用，UI 校验与服务端裁剪保持一致。
 * 数值对齐主流记忆系统的默认量级（单条一句话、注入块千字符级）。
 */
export const MEMORY_LIMITS = {
  /**
   * 单条记忆正文上限（字符）。
   * 500 会拦下 ESDF 定位 / TRD 定稿这类天然偏长的决策记忆（实测 501-750 字符被拒之门外），
   * 提到 2000；再超限走规则压缩（见 bun/memory.ts 的 compressMemoryContent），不再直接拒绝。
   */
  maxContentChars: 2000,
  /** 单条记忆标签数与单个标签长度上限。 */
  maxTags: 8,
  maxTagChars: 24,
  /** Agent 侧单次检索返回条数上限。 */
  maxSearchLimit: 20,
  /** 常驻核心记忆块预算（字符）与条数上限。 */
  coreBudgetChars: 1200,
  coreMaxItems: 8,
  /** 单轮按需召回预算（字符）与条数上限。 */
  recallBudgetChars: 2400,
  recallMaxItems: 8,
  /** 同步到外部 Agent 上下文文件的托管区块预算。 */
  syncBudgetChars: 4000,
  syncMaxItems: 60,
} as const;

