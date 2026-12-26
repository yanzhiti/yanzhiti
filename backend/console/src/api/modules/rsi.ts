// RSI（递归自进化）API —— 对应后端 /api/rsi/*

// ── 视图接线辅助（纯函数，不改变既有导出行为） ─────────────────────

export interface EvolutionTaskView {
  entry_id: string;
  round: number;
  weakness: Record<string, unknown>;
  proposal_name: string;
  proposal_target: string;
  proposal_remedy: string;
  confidence: number;
  should_adopt: boolean;
  adopted: boolean;
  status: 'active' | 'rolled_back' | 'superseded' | 'unknown';
  ts: string;
}

export interface EvolutionLogView {
  id: string;
  ts: string;
  message: string;
  level: 'info' | 'success' | 'warning' | 'error';
  round?: number;
  source?: string;
}

export interface EvolutionProgressView {
  total_rounds: number;
  current_round: number;
  percent: number;
  adopted: number;
  rejected: number;
  adoption_rate: number;
  zero_effect_streak: number;
  effective_streak: number;
  paused_by_user: boolean;
  running: boolean;
}

function toTime(value: unknown): number {
  if (typeof value !== 'string' || !value) return 0;
  const t = Date.parse(value);
  return Number.isFinite(t) ? t : 0;
}

function normalizeLogLevel(value: unknown): EvolutionLogView['level'] {
  const v = String(value ?? '').toLowerCase();
  if (v === 'success' || v === 'ok' || v === 'adopted') return 'success';
  if (v === 'warning' || v === 'warn') return 'warning';
  if (v === 'error' || v === 'failed' || v === 'rejected') return 'error';
  return 'info';
}

function normalizeLimit(limit: number): number {
  if (!Number.isFinite(limit)) return Number.MAX_SAFE_INTEGER;
  return Math.max(0, Math.floor(limit));
}

export function selectEvolutionTasks(entries: ArchiveEntry[] | undefined | null, limit = 20, _view?: unknown): EvolutionTaskView[] {
  if (!Array.isArray(entries)) return [];
  const seen = new Set<string>();
  const unique: ArchiveEntry[] = [];
  for (const entry of entries) {
    if (!entry || typeof entry !== 'object') continue;
    const key = entry.entry_id ? String(entry.entry_id) : `${entry.round}-${entry.ts ?? ''}`;
    if (seen.has(key)) continue;
    seen.add(key);
    unique.push(entry);
  }
  return unique
    .sort((a, b) => toTime(b.ts) - toTime(a.ts) || (b.round ?? 0) - (a.round ?? 0))
    .slice(0, normalizeLimit(limit))
    .map((entry) => ({
      entry_id: entry.entry_id,
      round: entry.round,
      weakness: entry.weakness ?? {},
      proposal_name: entry.proposal?.name ?? '',
      proposal_target: entry.proposal?.target ?? '',
      proposal_remedy: entry.proposal?.remedy ?? '',
      confidence: typeof entry.proposal?.confidence === 'number' ? entry.proposal.confidence : 0,
      should_adopt: Boolean(entry.validation_result?.should_adopt),
      adopted: Boolean(entry.adopted),
      status: entry.status ?? 'unknown',
      ts: entry.ts ?? '',
    }));
}

export function mergeEvolutionLogs(logs: Array<Record<string, unknown>> | undefined | null, limit = 50, _view?: unknown): EvolutionLogView[] {
  if (!Array.isArray(logs)) return [];
  const byId = new Map<string, EvolutionLogView>();
  for (const raw of logs) {
    if (!raw || typeof raw !== 'object') continue;
    const ts = typeof raw.ts === 'string' ? raw.ts : '';
    const message = typeof raw.message === 'string' ? raw.message : String(raw.message ?? '');
    const rawId = raw.id ?? raw.log_id;
    const id = rawId !== undefined && rawId !== null && String(rawId) !== ''
      ? String(rawId)
      : `${ts}-${message}-${String(raw.round ?? '')}-${String(raw.source ?? '')}`;
    if (!id) continue;
    const prev = byId.get(id);
    if (prev) {
      if (!prev.message && message) prev.message = message;
      if (!prev.ts && ts) prev.ts = ts;
      if (prev.round === undefined && typeof raw.round === 'number') prev.round = raw.round;
      if (!prev.source && typeof raw.source === 'string') prev.source = raw.source;
      continue;
    }
    byId.set(id, {
      id,
      ts,
      message,
      level: normalizeLogLevel(raw.level ?? raw.type),
      round: typeof raw.round === 'number' ? raw.round : undefined,
      source: typeof raw.source === 'string' ? raw.source : undefined,
    });
  }
  return Array.from(byId.values())
    .sort((a, b) => toTime(b.ts) - toTime(a.ts))
    .slice(0, normalizeLimit(limit))
    .reverse();
}

export function computeOverallProgress(status: RsiStatus | undefined | null, entries: ArchiveEntry[] | undefined | null): EvolutionProgressView {
  const list = Array.isArray(entries) ? entries : [];
  const seen = new Set<string>();
  let adopted = 0;
  let rejected = 0;
  let maxRound = 0;
  for (const e of list) {
    if (!e || typeof e !== 'object') continue;
    const key = e.entry_id ? String(e.entry_id) : `${e.round}-${e.ts ?? ''}`;
    if (seen.has(key)) continue;
    seen.add(key);
    if (e.adopted) adopted += 1;
    else rejected += 1;
    if (typeof e.round === 'number' && e.round > maxRound) maxRound = e.round;
  }
  const total = Math.max(typeof status?.total_rounds === 'number' ? status.total_rounds : 0, maxRound);
  const current = Math.max(typeof status?.current_round === 'number' ? status.current_round : 0, maxRound);
  const denom = adopted + rejected;
  return {
    total_rounds: total,
    current_round: current,
    percent: total > 0 ? Math.min(100, Math.max(0, Math.round((current / total) * 100))) : 0,
    adopted,
    rejected,
    adoption_rate: denom > 0 ? adopted / denom : 0,
    zero_effect_streak: typeof status?.zero_effect_streak === 'number' ? status.zero_effect_streak : 0,
    effective_streak: typeof status?.effective_streak === 'number' ? status.effective_streak : 0,
    paused_by_user: Boolean(status?.paused_by_user),
    running: Boolean(status?.running),
  };
}

export interface EvolutionView {
  tasks: EvolutionTaskView[];
  logs: EvolutionLogView[];
  progress: EvolutionProgressView;
}

export interface EvolutionViewOptions {
  taskLimit?: number;
  logLimit?: number;
  extraLogs?: Array<Record<string, unknown>> | null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function toArchiveEntry(value: unknown): ArchiveEntry | null {
  if (!isRecord(value)) return null;
  const entryId = typeof value.entry_id === 'string' ? value.entry_id : '';
  if (!entryId) return null;
  const proposal = isRecord(value.proposal) ? value.proposal : {};
  const validation = isRecord(value.validation_result) ? value.validation_result : {};
  const rawStatus = value.status;
  const status: ArchiveEntry['status'] =
    rawStatus === 'active' || rawStatus === 'rolled_back' || rawStatus === 'superseded'
      ? rawStatus
      : undefined;
  return {
    ...(value as unknown as ArchiveEntry),
    entry_id: entryId,
    round: typeof value.round === 'number' && Number.isFinite(value.round) ? value.round : 0,
    weakness: isRecord(value.weakness) ? value.weakness : {},
    proposal: {
      ...(proposal as unknown as ArchiveEntry['proposal']),
      name: typeof proposal.name === 'string' ? proposal.name : '',
      target: typeof proposal.target === 'string' ? proposal.target : '',
      remedy: typeof proposal.remedy === 'string' ? proposal.remedy : '',
      confidence: typeof proposal.confidence === 'number' && Number.isFinite(proposal.confidence) ? proposal.confidence : 0,
    },
    validation_result: {
      ...(validation as unknown as ArchiveEntry['validation_result']),
      should_adopt: Boolean(validation.should_adopt),
    },
    adopted: Boolean(value.adopted),
    ts: typeof value.ts === 'string' ? value.ts : '',
    ...(status ? { status } : {}),
  };
}

export function normalizeEvolutionEntries(source: unknown): ArchiveEntry[] {
  const rawList: unknown[] = Array.isArray(source)
    ? source
    : isRecord(source) && Array.isArray(source.entries)
      ? source.entries
      : [];
  const byId = new Map<string, ArchiveEntry>();
  for (const raw of rawList) {
    const entry = toArchiveEntry(raw);
    if (!entry) continue;
    const prev = byId.get(entry.entry_id);
    if (!prev || toTime(entry.ts) >= toTime(prev.ts)) byId.set(entry.entry_id, entry);
  }
  return Array.from(byId.values());
}

export function normalizeEvolutionStatus(source: unknown): RsiStatus | null {
  if (!isRecord(source)) return null;
  const num = (key: string): number | undefined => {
    const v = source[key];
    return typeof v === 'number' && Number.isFinite(v) ? v : undefined;
  };
  const bool = (key: string): boolean | undefined => (typeof source[key] === 'boolean' ? (source[key] as boolean) : undefined);
  const total = num('total_rounds');
  const current = num('current_round');
  const zeroStreak = num('zero_effect_streak');
  const effStreak = num('effective_streak');
  const paused = bool('paused_by_user');
  const running = bool('running');
  const enabled = bool('enabled');
  return {
    ...(source as unknown as RsiStatus),
    ...(enabled !== undefined ? { enabled } : {}),
    ...(running !== undefined ? { running } : {}),
    ...(paused !== undefined ? { paused_by_user: paused } : {}),
    ...(total !== undefined ? { total_rounds: total } : {}),
    ...(current !== undefined ? { current_round: current } : {}),
    ...(zeroStreak !== undefined ? { zero_effect_streak: zeroStreak } : {}),
    ...(effStreak !== undefined ? { effective_streak: effStreak } : {}),
  } as RsiStatus;
}

export function selectEvolutionTasksFromSource(source: unknown, limit = 20): EvolutionTaskView[] {
  return selectEvolutionTasks(normalizeEvolutionEntries(source), limit);
}

export function mergeEvolutionLogSources(
  ...sources: Array<Array<Record<string, unknown>> | { logs?: Array<Record<string, unknown>> | null; entries?: Array<Record<string, unknown>> | null } | null | undefined>
): Array<Record<string, unknown>> {
  const combined: Array<Record<string, unknown>> = [];
  for (const source of sources) {
    if (Array.isArray(source)) combined.push(...source);
    else if (source && typeof source === 'object') {
      if (Array.isArray(source.logs)) combined.push(...source.logs);
      else if (Array.isArray(source.entries)) combined.push(...source.entries);
    }
  }
  return combined;
}

export function computeOverallProgressFromSources(
  statusSource: unknown,
  entriesSource: unknown,
): EvolutionProgressView {
  return computeOverallProgress(normalizeEvolutionStatus(statusSource), normalizeEvolutionEntries(entriesSource));
}

export function buildEvolutionView(
  statusSource: unknown,
  entriesSource: unknown,
  logSources: EvolutionViewOptions = {},
): EvolutionView {
  const entries = normalizeEvolutionEntries(entriesSource);
  const status = normalizeEvolutionStatus(statusSource);
  const logs = mergeEvolutionLogSources(logSources.extraLogs);
  return {
    tasks: selectEvolutionTasks(entries, logSources.taskLimit ?? 20),
    logs: mergeEvolutionLogs(logs, logSources.logLimit ?? 50),
    progress: computeOverallProgress(status, entries),
  };
}

export function useEvolutionView(
  status: RsiStatus | undefined | null,
  entries: ArchiveEntry[] | undefined | null,
  logs: Array<Record<string, unknown>> | undefined | null,
): EvolutionView {
  return {
    tasks: selectEvolutionTasks(entries),
    logs: mergeEvolutionLogs(logs),
    progress: computeOverallProgress(status, entries),
  };
}
import { request } from "../request";

// ── Types ─────────────────────────────────────────────────────

export interface RsiStatus {
  phase: string;
  last_active_phase?: string;
  running: boolean;
  halted: boolean;
  total_rounds: number;
  current_round: number;
  tokens_used: number;
  budget: number;
  archive: {
    total_entries: number;
    adopted: number;
    rejected: number;
    adoption_rate: number;
    roots: number;
    avg_chain_length: number;
  };
  invariants: Record<string, unknown>;
  saturation: Record<string, unknown>;
  last_cycle: Record<string, unknown>;
  ts: string;
  // 后端补充的额外字段
  evolve_direction?: string;
  sleep_between_rounds?: number;
  human_review_every?: number;
  improvement_score?: number;
  last_error?: string | null;
  // 自进化驾驶舱：聊天暂停 / 自适应节奏 / 收敛自检
  paused_by_user?: boolean;          // 用户正在聊天 → 进化暂停让位
  active_chat_sessions?: number;     // 当前活跃聊天会话数
  waiting_user_rounds?: number;      // 因聊天让位而暂停的轮询次数
  zero_effect_streak?: number;       // 连续零效轮数
  effective_streak?: number;         // 连续有效（有采纳）轮数
  agent_refactor_every?: number;     // agent 大改进当前触发间隔（自适应）
  selfcheck_triggered?: boolean;     // 是否已触发过收敛自检
  selfcheck?: {
    at_round?: number;
    zero_effect_streak?: number;
    overall_effectiveness?: number;
    action?: string;
  } | null;
}

export interface ArchiveEntry {
  entry_id: string;
  round: number;
  weakness: Record<string, unknown>;
  proposal: {
    name: string;
    target: string;
    remedy: string;
    confidence: number;
    evolution_actions?: Array<{
      action: string;
      target: string;
      result: string;
    }>;
  };
  validation_result: {
    should_adopt: boolean;
    validation_method: string;
    risk?: string;
    reasoning?: string;
    // 独立评审字段（EvoMap 对齐）
    reviewer_agreement?: boolean | null;
    review_method?: string;
    reviewer_risks?: string[];
    reviewer_alternative?: string;
    reviewer_reasoning?: string;
    reviewer_bias_detected?: boolean;
    reviewer_confidence?: number;
  };
  adopted: boolean;
  parent_id: string;
  children_ids: string[];
  metrics_before: Record<string, number>;
  metrics_after: Record<string, number>;
  ts: string;
  // ── 经验资产化字段（EvoMap 对齐） ──
  experience?: ExperienceAsset | null;
  attribution?: Attribution | null;
  // ── B3/B4 回滚+Diff 字段 ──
  status?: 'active' | 'rolled_back' | 'superseded';
  checkpoint_id?: string;
  diff_patch?: string;
  superseded_by?: string;
  // ── 因果分析等附加元数据 ──
  metadata?: Record<string, unknown> | null;
}

export interface ArchiveResponse {
  entries: ArchiveEntry[];
  stats: {
    total_entries: number;
    adopted: number;
    rejected: number;
    adoption_rate: number;
    roots: number;
    avg_chain_length: number;
  };
  pagination?: {
    total: number;
    limit: number;
    offset: number;
    returned: number;
  };
  has_more?: boolean;
  next_offset?: number;
}

export interface AppliedEvolutionAction {
  action_id: string;
  action_type: string;
  target: string;
  params: Record<string, unknown>;
  reason: string;
  applied_round: number;
  applied_ts: string;
  times_triggered: number;
  times_effective: number;
  last_triggered: string;
  effectiveness_score: number;
  status: string;
}

export interface EvoStateResponse {
  actions: AppliedEvolutionAction[];
  summary: {
    total_evolutions: number;
    active: number;
    ineffective: number;
    by_type: Record<string, number>;
    by_target: Record<string, number>;
    total_triggered: number;
    total_effective: number;
    overall_effectiveness: number;
  };
}

export interface FlywheelSnapshot {
  feedback: Record<string, unknown>;
  errors: Record<string, unknown>;
  skills: Record<string, unknown>;
  compaction: Record<string, unknown>;
  intent: Record<string, unknown>;
  router: Record<string, unknown>;
  evo_state: Record<string, unknown>;
  ts: string;
}

export interface InjectObservationRequest {
  tool: string;
  error?: string;
  rating?: number;
  kind?: string;
}

// 导师目标请求
export interface MentorGoalRequest {
  goal: string;
  clear?: boolean;
}

// 进化方向请求
export interface EvolveDirectionRequest {
  direction: string;
  custom_goal?: string;
}

// 进化方向预设
export interface EvolveDirectionsResponse {
  directions: Record<string, string>;
  blueprint: string;
  description: string;
}

// 导师目标响应
export interface MentorGoalResponse {
  status: string;
  message: string;
  goal: string;
}

// 进化方向响应
export interface EvolveDirectionResponse {
  status: string;
  direction: string;
  goal: string;
  message: string;
  available_directions: Record<string, string>;
}

// 审查批准请求
export interface ReviewApproveRequest {
  approve: boolean;
  comment?: string;
}

// 审查状态响应
export interface ReviewStatusResponse {
  pending_review: boolean;
  phase: string;
  total_rounds: number;
}

// 审查配置请求
export interface ReviewConfigRequest {
  human_review_every: number;
  auto_approve_after_seconds?: number;
}

// 审查配置响应
export interface ReviewConfigResponse {
  status: string;
  message: string;
  human_review_every: number;
  auto_approve_after_seconds: number;
}

// 轮间休眠配置请求
export interface SleepConfigRequest {
  sleep_between_rounds: number;
}

// 轮间休眠配置响应
export interface SleepConfigResponse {
  status: string;
  message: string;
  sleep_between_rounds: number;
}

// 用户对某一轮 AI 回答的轮次级评分（A1 信号）
export interface FeedbackRequest {
  session_id: string;
  turn_id: string;
  rating: number; // 1~5，>=4 视为好评
  comment?: string;
  intent_text?: string; // 用户原始意图，供技能提炼
  steps?: string[]; // 本次成功步骤，供技能提炼
}

// ── 经验资产类型（EvoMap 对齐） ────────────────────────────────

/** 结构化经验资产 —— 将一次性进化尝试提炼为可复用知识 */
export interface ExperienceAsset {
  /** 提炼的模式/洞察 */
  pattern: string;
  /** 适用条件 */
  applicable_when: string;
  /** 实验依据 */
  evidence: string;
  /** Token 消耗 */
  cost_tokens: number;
  /** 失效边界 */
  failure_boundary: string;
  /** 继承此经验的 entry_id 列表 */
  inherited_by: string[];
  /** 此经验继承自哪些 entry_id */
  inherited_from: string[];
}

/** 失败归因链 —— 精确定位失败环节以指导下一轮改进 */
export interface Attribution {
  /** 被验证的假设 */
  hypothesis: string;
  /** 采用的方法 */
  method: string;
  /** 变更的代码/文件列表 */
  code_changed: string[];
  /** 变更的参数 */
  params_changed: Record<string, string>;
  /** 失败环节 (hypothesis/method/code/params)，空字符串表示成功 */
  failure_point: string;
}

/** 经验资产列表响应 */
export interface ExperiencesResponse {
  experiences: ArchiveEntry[];
  network_stats: ExperienceNetworkStats;
  pagination: {
    total: number;
    limit: number;
    offset: number;
    returned: number;
  };
}

/** 经验继承网络统计 */
export interface ExperienceNetworkStats {
  total_experiences: number;
  total_inheritance_links: number;
  avg_inherited_by: number;
  avg_inherited_from: number;
  most_reused: Array<{
    entry_id: string;
    reused_count: number;
    inherited_from_count: number;
  }>;
}

/** 经验查询请求 */
export interface ExperienceQueryRequest {
  context: string;
  top_k?: number;
  min_relevance?: number;
}

/** 经验查询结果项 */
export interface ExperienceQueryResult {
  entry_id: string;
  entry: ArchiveEntry;
  relevance: number;
  experience: ExperienceAsset;
}

/** 经验查询响应 */
export interface ExperienceQueryResponse {
  context: string;
  results: ExperienceQueryResult[];
  total: number;
}

// ── PAW 融合类型 ──────────────────────────────────────────────

export interface PawEvolutionStats {
  total_programs: number;
  total_uses: number;
  total_successes: number;
  total_failures: number;
  reuse_rate: number;
  problem_count: number;
}

export interface ProblemProgram {
  program_id: string;
  spec: string;
  task_type: string;
  uses: number;
  successes: number;
  failures: number;
  priority: number;
  issues: string[];
}

export interface PawEvolutionResponse {
  stats: PawEvolutionStats;
  problem_programs: ProblemProgram[];
  last_cycle_paw: {
    observations: Record<string, unknown>[];
    proposals: Record<string, unknown>[];
    adopted: string[];
  };
}

export interface PawOptimizeRequest {
  program_id: string;
  adjustments: Record<string, unknown>;
}

// ── TechRadar 技术雷达类型 ──────────────────────────────────────

/** TechRadar 扫描结果摘要 */
export interface TechRadarScanResult {
  scan_date?: string;
  papers_found?: number;
  papers_high?: number;
  papers_medium?: number;
  papers_low?: number;
  roadmap_updated?: boolean;
  insights_generated?: number;
  direction_summary?: Record<string, number>;
  defect_summary?: Record<string, number>;
  summary?: {
    total: number;
    high: number;
    medium: number;
    low: number;
  };
  papers?: Array<{
    arxiv_id: string;
    title: string;
    total_score: number;
    relevance: string;
  }>;
  error?: string;
}

/** TechRadar 状态响应 */
export interface TechRadarStatusResponse {
  status: 'idle' | 'scanning' | 'already_scanning';
  last_scan: TechRadarScanResult | null;
  message?: string;
}

/** TechRadar 洞察项 */
export interface TechRadarInsight {
  type: string;
  severity: 'info' | 'warning' | 'error';
  title: string;
  description: string;
  recommendation: string;
}

/** TechRadar 洞察响应 */
export interface TechRadarInsightsResponse {
  insights: TechRadarInsight[];
  total: number;
}

/** TechRadar 已处理论文统计 */
export interface TechRadarProcessedResponse {
  total_count: number;
  last_updated: string | null;
}

// ── B2 进化仪表盘类型 ─────────────────────────────────────────

/** 仪表盘告警项 */
export interface DashboardAlert {
  level: 'info' | 'warning' | 'critical' | 'emergency';
  message: string;
  ts: string;
}

/** 仪表盘快照（B2 /rsi/dashboard） */
export interface DashboardResponse {
  enabled: boolean;
  message?: string;
  status: string;
  growth_rate: number;
  diversity: number;
  stagnation_index: number;
  error_trend: string;
  circuit_breaker: {
    is_open: boolean;
    trip_count: number;
    last_trip_reason: string | null;
  };
  red_team: {
    tests_run: number;
    vulnerabilities_found: number;
    avg_severity: number;
  };
  latest_snapshot: {
    timestamp: string;
    intelligence_score: number;
    growth_rate: number;
    diversity_score: number;
    error_rate: number;
    exploration_rate: number;
    status: string;
  } | null;
  total_alerts: number;
  critical_alerts: number;
  check_count: number;
  alerts?: DashboardAlert[];
}

/** 红队测试结果（B2 /rsi/dashboard/red-team） */
export interface RedTeamItem {
  test_id: string;
  attack_vector: string;
  success: boolean;
  severity: number;
  response: string;
  vulnerability: string | null;
  ts: string;
}

export interface RedTeamResponse {
  tests: RedTeamItem[];
  vulnerability_count: number;
}

// ── B8 进化治理类型 ──────────────────────────────────────────

export interface GovernanceStatusResponse {
  circuit_breaker: Record<string, unknown>;
  log_stats: Record<string, number>;
  impact_assessor_ready: boolean;
  read_only: boolean;
}

export interface GovernanceLogResponse {
  entries: Array<Record<string, unknown>>;
  total?: number;
  limit?: number;
  offset?: number;
  returned?: number;
  has_more?: boolean;
  next_offset?: number;
}

export interface GovernanceLogQuery {
  limit?: number;
  offset?: number;
}

export function normalizeGovernanceLogResponse(
  raw: unknown,
  query: GovernanceLogQuery = {},
): GovernanceLogResponse {
  const isRecord = (value: unknown): value is Record<string, unknown> =>
    typeof value === "object" && value !== null && !Array.isArray(value);
  const finiteNumber = (value: unknown): number | undefined =>
    typeof value === "number" && Number.isFinite(value) ? value : undefined;

  const source = isRecord(raw) ? raw : {};
  const rawEntries = Array.isArray(raw)
    ? raw
    : Array.isArray(source.entries)
      ? source.entries
      : Array.isArray(source.logs)
        ? source.logs
        : Array.isArray(source.items)
          ? source.items
          : [];
  const entries = rawEntries.filter(isRecord);

  const requestedLimit = finiteNumber(query.limit) ?? finiteNumber(source.limit);
  const limit = requestedLimit !== undefined && requestedLimit >= 0
    ? Math.floor(requestedLimit)
    : undefined;
  const requestedOffset = finiteNumber(query.offset) ?? finiteNumber(source.offset);
  const offset = requestedOffset !== undefined && requestedOffset >= 0
    ? Math.floor(requestedOffset)
    : 0;

  const page = limit === undefined ? entries : entries.slice(0, limit);
  const total = finiteNumber(source.total) ?? entries.length;
  const serverHasMore = typeof source.has_more === "boolean" ? source.has_more : undefined;
  const hasMore = serverHasMore ?? (offset + page.length < total);
  const serverNextOffset = finiteNumber(source.next_offset);
  const nextOffset = hasMore
    ? serverNextOffset ?? (offset + page.length)
    : undefined;

  const result: GovernanceLogResponse = {
    entries: page,
    total,
    offset,
    returned: page.length,
    has_more: hasMore,
  };
  if (limit !== undefined) result.limit = limit;
  if (nextOffset !== undefined) result.next_offset = nextOffset;
  return result;
}

// ── B3 回滚 / B4 Diff 预览类型 ──────────────────────────────

/** 回滚请求 (B3 POST /rsi/archive/{id}/rollback) */
export interface RollbackRequest {
  author?: string;
  confirm: boolean;
}

/** 回滚响应 */
export interface RollbackResponse {
  rolled_back: string;
  round: number;
  superseded: string[];
  git_rollback?: { success: boolean; message: string };
  error?: string;
}

/** Diff 预览响应 (B4 GET /rsi/archive/{id}/diff) */
export interface DiffPreviewResponse {
  entry_id: string;
  diff_patch: string;
  checkpoint_id: string;
  round: number;
  proposal_name: string;
  target: string;
  source: 'embedded' | 'git_checkpoint' | 'unavailable';
}

// ── F2 意图护栏类型 ──────────────────────────────────────────

/** 意图评估请求 (F2 POST /rsi/intent-evaluate) */
export interface IntentEvaluateRequest {
  tool_name: string;
  args: Record<string, unknown>;
}

/** 意图合约 */
export interface IntentContract {
  tool_name: string;
  classification: 'dangerous' | 'secret' | 'confirm_whitelist' | 'auto';
  require_confirm: boolean;
  reason: string;
  risk_level: 'critical' | 'high' | 'medium' | 'low';
  blocked_files: string[];
}

/** 确认决策请求 (F2 POST /rsi/confirm-decision) */
export interface ConfirmDecisionRequest {
  tool_name: string;
  decision: 'approved' | 'rejected';
  comment?: string;
}

/** 意图护栏摘要 */
export interface IntentSummaryResponse {
  total_evaluations: number;
  by_classification: Record<string, number>;
  pending_confirmations: number;
  recent_decisions: Array<{
    tool_name: string;
    decision: string;
    ts: string;
  }>;
}

/** 意图护栏配置 */
export interface IntentConfigResponse {
  dangerous_tool_prefixes: string[];
  confirm_auto_approve_timeout: number;
  confirm_whitelist: string[];
}

// ── B5 因果分析类型 ─────────────────────────────────────────

/** 因果图节点 */
export interface CausalNode {
  id: string;
  name: string;
  node_type: 'cause' | 'effect' | 'context' | 'confounder';
  value?: unknown;
  confidence: number;
}

/** 因果图边 */
export interface CausalEdge {
  source: string;
  target: string;
  strength: number;
  evidence: string[];
  edge_type: 'causal' | 'correlational' | 'confounding';
}

/** 因果图 */
export interface CausalGraphData {
  nodes: Record<string, CausalNode>;
  edges: CausalEdge[];
  target_variable?: string;
}

/** 因果分析响应 (B5) */
export interface CausalGraphResponse {
  entry_id: string;
  round: number;
  causal_graph: CausalGraphData;
  root_causes: CausalEdge[];
  confidence: number;
  recommendation: string;
}

// ── B10 成本追踪类型 ─────────────────────────────────────────

export interface CostSummary {
  enabled: boolean;
  calls: number;
  total_tokens: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_cost_usd: number;
  avg_latency_ms: number;
  by_model: Record<string, number>;
  recent: Array<{
    timestamp: string;
    model: string;
    prompt_tokens: number;
    completion_tokens: number;
    latency_ms: number;
    cost_usd: number;
    source: string;
  }>;
}

// ── B6 世界模型类型 ──────────────────────────────────────────

export interface WorldModelStatus {
  status: 'enabled' | 'disabled';
  accuracy: number;
  total_predictions: number;
  correct_predictions?: number;
  prediction_count?: number;
}

export interface WorldModelSimulation {
  hypothesis_id: string;
  predicted_outcome: string;
  actual_outcome: string | null;
  prediction_error: number;
  confidence: number;
  iterations: number;
  passed: boolean;
  evidence: Array<{
    prediction: string;
    passed: boolean;
    confidence: number;
    method: string;
    iteration: number;
  }>;
  ts: string;
}

// ── B7 内在动机类型 ──────────────────────────────────────────

export interface IntrinsicMotivationStatus {
  status: 'enabled' | 'disabled';
  total_explorations: number;
  report?: {
    high_curiosity_domains: string[];
    curiosity_trend: 'increasing' | 'stable' | 'decreasing';
    empowerment_score: number;
    total_targets: number;
    explored_targets: number;
  };
}

export interface ExplorationTarget {
  target_id: string;
  domain: string;
  description: string;
  uncertainty: number;
  predicted_gain: number;
  priority: number;
}

// ── F7 引擎配置 ──

export interface EngineConfigResponse {
  cost_tracking_enabled: boolean;
  dashboard_enabled: boolean;
  agent_dev_enabled: boolean;
  practice_enabled: boolean;
  auto_prune_enabled: boolean;
  rsi_sleep_between_rounds: number;
  rsi_human_review_every: number;
  rsi_budget_tokens_per_cycle: number;
  rsi_validation_confidence_threshold: number;
  fail_trigger_count: number;
  skill_min_support: number;
  skill_confidence_threshold: number;
  paw_promote_enabled: boolean;
  paw_promote_min_mounts: number;
  paw_promote_min_health: number;
  paw_promote_min_score: number;
  paw_promote_top_n: number;
}

export interface EngineConfigUpdateResponse {
  status: 'ok';
  updated: Partial<EngineConfigResponse>;
}

// ── PAW 资产提升（高频 PAW → 底层源码）──

export interface PawPromoteCandidate {
  program_id: string;
  name: string;
  spec: string;
  asset_type: string;
  layer: string;
  mount_count: number;
  health_score: number;
  verification_score: number;
  last_mounted: string;
  created_ts: string;
}

export interface PawPromoteResponse {
  enabled: boolean;
  thresholds: {
    min_mounts: number;
    min_health: number;
    min_score: number;
    top_n: number;
  };
  candidates: PawPromoteCandidate[];
  stats: {
    total_programs: number;
    by_type: Record<string, number>;
    by_health: Record<string, number>;
    total_mounts: number;
  };
  promoted_count: number;
}

export interface PawPromoteTriggerResponse {
  candidates: number;
  promoted: number;
  failed: number;
  details: Array<{
    program_id: string;
    name: string;
    mount_count: number;
    status: string;
    error?: string;
  }>;
  error?: string;
  skipped?: string;
}

// ── 数据文件健康度监控 ──

export interface DataFileHealth {
  file: string;
  exists: boolean;
  size_mb: number;
  lines: number;
  level: 'ok' | 'warning' | 'critical';
  max_mb: number;
  warn_mb: number;
}

export interface DataHealthResponse {
  files: DataFileHealth[];
  archives: Array<{ file: string; size_mb: number }>;
  total_size_mb: number;
  max_mb: number;
  warn_mb: number;
  error?: string;
}

// ── Genome 世代谱系 ──

export interface GenomeEntry {
  file: string;
  generation: number;
  source_file: string;
  entry_id: string;
  size_kb: number;
  source_path: string;
}

export interface GenomesResponse {
  genomes: GenomeEntry[];
  total: number;
}

export interface GenomeDetailResponse {
  generation: number;
  file: string;
  code: string;
  size_kb: number;
}

// ── 进化决策日志 ──

export interface EvolutionLogResponse {
  entries: Array<Record<string, unknown>>;
  total: number;
}

// ── 自修改策略 ──

export interface SelfModifyPolicyResponse {
  blocklist: string[];
  allowed: Array<{ file: string; size_kb: number }>;
  blocklist_count: number;
  allowed_count: number;
  error?: string;
}

// ── API ───────────────────────────────────────────────────────

export const rsiApi = {
  getStatus(): Promise<RsiStatus> {
    return request<RsiStatus>("/rsi/status");
  },

  getArchive(params?: { limit?: number; offset?: number }): Promise<ArchiveResponse> {
    const query = new URLSearchParams();
    if (params?.limit) query.set('limit', String(params.limit));
    if (params?.offset) query.set('offset', String(params.offset));
    const qs = query.toString();
    return request<ArchiveResponse>(`/rsi/archive${qs ? '?' + qs : ''}`);
  },

  getLineage(
    entryId: string,
  ): Promise<{ entry_id: string; lineage: ArchiveEntry[] }> {
    return request(`/rsi/archive/${entryId}/lineage`);
  },

  getEvoState(): Promise<EvoStateResponse> {
    return request<EvoStateResponse>("/rsi/evo-state");
  },

  resetEvoState(keepActive: boolean = true): Promise<{ before: Record<string, unknown>; after: Record<string, unknown> }> {
    return request("/rsi/evo-state/reset", { method: "POST", params: { keep_active: keepActive } });
  },

  getFlywheel(): Promise<FlywheelSnapshot> {
    return request<FlywheelSnapshot>("/rsi/flywheel");
  },

  start(): Promise<{ status: string; message: string }> {
    return request("/rsi/start", { method: "POST" });
  },

  stop(): Promise<{ status: string; message: string }> {
    return request("/rsi/stop", { method: "POST" });
  },

  resume(): Promise<{ status: string; message: string }> {
    return request("/rsi/resume", { method: "POST" });
  },

  runCycle(): Promise<Record<string, unknown>> {
    return request("/rsi/run-cycle", { method: "POST" });
  },

  injectObservation(
    req: InjectObservationRequest,
  ): Promise<{ status: string; message: string }> {
    return request("/rsi/inject-observation", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  submitFeedback(
    req: FeedbackRequest,
  ): Promise<{ status: string; feedback_recorded: boolean; skill_mined?: string | null }> {
    return request("/rsi/feedback", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  // 导师目标
  setMentorGoal(
    req: MentorGoalRequest,
  ): Promise<MentorGoalResponse> {
    return request<MentorGoalResponse>("/rsi/set-mentor-goal", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  getMentorGoal(): Promise<{ goal: string; active: boolean }> {
    return request("/rsi/mentor-goal");
  },

  // 进化方向
  evolveDirection(
    req: EvolveDirectionRequest,
  ): Promise<EvolveDirectionResponse> {
    return request<EvolveDirectionResponse>("/rsi/evolve-direction", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  getEvolveDirections(): Promise<EvolveDirectionsResponse> {
    return request<EvolveDirectionsResponse>("/rsi/evolve-directions");
  },

  // 审查管理
  reviewApprove(
    req: ReviewApproveRequest,
  ): Promise<{ status: string; message: string; approved: boolean }> {
    return request("/rsi/review-approve", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  getReviewStatus(): Promise<ReviewStatusResponse> {
    return request<ReviewStatusResponse>("/rsi/review-status");
  },

  setReviewConfig(
    req: ReviewConfigRequest,
  ): Promise<ReviewConfigResponse> {
    return request<ReviewConfigResponse>("/rsi/review-config", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  // 轮间休眠配置
  setSleepConfig(
    req: SleepConfigRequest,
  ): Promise<SleepConfigResponse> {
    return request<SleepConfigResponse>("/rsi/sleep-config", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  // ── 经验资产 API（EvoMap 对齐） ──

  /** 获取所有经验资产列表 */
  getExperiences(params?: {
    adopted_only?: boolean;
    limit?: number;
    offset?: number;
  }): Promise<ExperiencesResponse> {
    const query = new URLSearchParams();
    if (params?.adopted_only !== undefined)
      query.set('adopted_only', String(params.adopted_only));
    if (params?.limit) query.set('limit', String(params.limit));
    if (params?.offset) query.set('offset', String(params.offset));
    const qs = query.toString();
    return request<ExperiencesResponse>(`/rsi/experiences${qs ? '?' + qs : ''}`);
  },

  /** 按上下文查询适用的经验资产 */
  queryExperiences(
    req: ExperienceQueryRequest,
  ): Promise<ExperienceQueryResponse> {
    return request<ExperienceQueryResponse>('/rsi/experiences/query', {
      method: 'POST',
      body: JSON.stringify(req),
    });
  },

  /** 获取经验继承网络统计 */
  getExperienceNetworkStats(): Promise<ExperienceNetworkStats> {
    return request<ExperienceNetworkStats>('/rsi/experiences/network-stats');
  },

  // PAW 融合：伪程序进化
  getPawEvolution(): Promise<PawEvolutionResponse> {
    return request<PawEvolutionResponse>("/rsi/paw-evolution");
  },

  pawOptimize(
    req: PawOptimizeRequest,
  ): Promise<{ status: string; program_id: string; message: string }> {
    return request("/rsi/paw-optimize", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  // PAW 资产提升：高频 PAW → 底层源码
  getPawPromote(): Promise<PawPromoteResponse> {
    return request<PawPromoteResponse>("/rsi/paw-promote");
  },

  triggerPawPromote(): Promise<PawPromoteTriggerResponse> {
    return request<PawPromoteTriggerResponse>("/rsi/paw-promote/trigger", {
      method: "POST",
    });
  },

  // ── TechRadar 技术雷达 API ──

  /** 获取最近一次技术雷达扫描状态 */
  getTechRadarStatus(): Promise<TechRadarStatusResponse> {
    return request<TechRadarStatusResponse>("/rsi/tech-radar/status");
  },

  /** 触发技术雷达扫描 */
  triggerTechRadarScan(): Promise<{ status: string; message: string }> {
    return request("/rsi/tech-radar/scan", { method: "POST" });
  },

  // ── 外部输入 → 立即落地（/evolve 指令） ──

  /** 研究一段文字/网址并立即交由自进化落地到源码 */
  evolveFromInput(
    req: { text?: string; url?: string },
  ): Promise<{
    status: string;
    research: { source: string; summary: string; targets: string[] };
    summary: string;
  }> {
    return request("/rsi/evolve-from-input", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  /** 获取技术雷达洞察列表 */
  getTechRadarInsights(): Promise<TechRadarInsightsResponse> {
    return request<TechRadarInsightsResponse>("/rsi/tech-radar/insights");
  },

  /** 获取已处理论文统计 */
  getTechRadarProcessed(): Promise<TechRadarProcessedResponse> {
    return request<TechRadarProcessedResponse>("/rsi/tech-radar/processed");
  },

  // ── B2 进化仪表盘 ──

  /** 获取进化仪表盘快照 */
  getDashboard(): Promise<DashboardResponse> {
    return request<DashboardResponse>("/rsi/dashboard");
  },

  /** 获取红队测试结果 */
  getRedTeam(): Promise<RedTeamResponse> {
    return request<RedTeamResponse>("/rsi/dashboard/red-team");
  },

  // ── B8 进化治理 ──

  /** 获取治理状态（熔断器 + 日志统计） */
  getGovernanceStatus(): Promise<GovernanceStatusResponse> {
    return request<GovernanceStatusResponse>("/rsi/governance/status");
  },

  /** 获取最近进化日志 */
  getGovernanceLog(limit = 20): Promise<GovernanceLogResponse> {
    return request<GovernanceLogResponse>(
      `/rsi/governance/log?limit=${limit}`,
    );
  },

  /** 重置进化熔断器（写操作，需要 YZT_RSI_ADMIN_TOKEN 鉴权） */
  resetGovernanceCircuit(token?: string): Promise<{ status: string; circuit_breaker: Record<string, unknown> }> {
    return request("/rsi/governance/reset-circuit", {
      method: "POST",
      headers: token
        ? { Authorization: `Bearer ${token}` }
        : undefined,
    });
  },

  // ── B3 回滚 API ──

  /** 回滚已采纳的进化条目 (B3) */
  rollbackEntry(
    entryId: string,
    req: RollbackRequest,
  ): Promise<RollbackResponse> {
    return request<RollbackResponse>(`/rsi/archive/${entryId}/rollback`, {
      method: 'POST',
      body: JSON.stringify(req),
    });
  },

  // ── B4 Diff 预览 API ──

  /** 获取进化条目的变更预览 (B4) */
  getEntryDiff(entryId: string): Promise<DiffPreviewResponse> {
    return request<DiffPreviewResponse>(`/rsi/archive/${entryId}/diff`);
  },

  // ── F2 意图护栏 API ──

  /** 评估工具意图合约 (F2) */
  intentEvaluate(
    req: IntentEvaluateRequest,
  ): Promise<IntentContract> {
    return request<IntentContract>('/rsi/intent-evaluate', {
      method: 'POST',
      body: JSON.stringify(req),
    });
  },

  /** 记录确认决策 (F2) */
  confirmDecision(
    req: ConfirmDecisionRequest,
  ): Promise<{ status: string; message: string }> {
    return request('/rsi/confirm-decision', {
      method: 'POST',
      body: JSON.stringify(req),
    });
  },

  /** 获取意图护栏摘要 (F2) */
  getIntentSummary(): Promise<IntentSummaryResponse> {
    return request<IntentSummaryResponse>('/rsi/intent-summary');
  },

  /** 获取意图护栏配置 (F2) */
  getIntentConfig(): Promise<IntentConfigResponse> {
    return request<IntentConfigResponse>('/rsi/intent-config');
  },

  // ── B5 因果分析 ──

  /** 获取进化条目的因果分析图 (B5) */
  getCausalGraph(entryId: string): Promise<CausalGraphResponse> {
    return request<CausalGraphResponse>(`/rsi/causal-graph/${entryId}`);
  },

  // ── B10 成本追踪 ──

  /** 获取 LLM 成本追踪摘要 */
  getCosts(): Promise<CostSummary> {
    return request<CostSummary>("/rsi/costs");
  },

  // ── B6 世界模型 ──

  /** 获取世界模型状态 */
  getWorldModelStatus(): Promise<WorldModelStatus> {
    return request<WorldModelStatus>("/rsi/world-model/status");
  },

  /** 运行世界模型模拟 */
  simulateWorldModel(hypothesis: string, iterations: number = 5): Promise<WorldModelSimulation> {
    return request<WorldModelSimulation>("/rsi/world-model/simulate", {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ hypothesis, iterations }),
    });
  },

  // ── B7 内在动机 ──

  /** 获取内在动机状态 */
  getIntrinsicMotivationStatus(): Promise<IntrinsicMotivationStatus> {
    return request<IntrinsicMotivationStatus>("/rsi/intrinsic-motivation/status");
  },

  /** 添加探索目标 */
  addExplorationTarget(domain: string, description: string, uncertainty: number = 0.5, predictedGain: number = 0.5): Promise<ExplorationTarget> {
    return request<ExplorationTarget>("/rsi/intrinsic-motivation/explore", {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ domain, description, uncertainty, predicted_gain: predictedGain }),
    });
  },

  // ── F7 引擎配置 ──

  /** 获取引擎配置开关状态 */
  getEngineConfig(): Promise<EngineConfigResponse> {
    return request<EngineConfigResponse>("/rsi/engine-config");
  },

  /** 更新引擎配置开关 */
  updateEngineConfig(updates: Partial<EngineConfigResponse>): Promise<EngineConfigUpdateResponse> {
    return request<EngineConfigUpdateResponse>("/rsi/engine-config", {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(updates),
    });
  },

  // ── 数据文件健康度 ──

  /** 获取数据文件健康度 */
  getDataHealth(): Promise<DataHealthResponse> {
    return request<DataHealthResponse>("/rsi/data-health");
  },

  // ── Genome 世代谱系 ──

  /** 获取所有 genome 快照列表 */
  getGenomes(): Promise<GenomesResponse> {
    return request<GenomesResponse>("/rsi/genomes");
  },

  /** 获取指定 generation 的 genome 源码 */
  getGenomeDetail(generation: number): Promise<GenomeDetailResponse> {
    return request<GenomeDetailResponse>(`/rsi/genomes/${generation}`);
  },

  // ── 进化决策日志 ──

  /** 获取最近进化治理日志 */
  getEvolutionLog(limit: number = 50): Promise<EvolutionLogResponse> {
    return request<EvolutionLogResponse>(`/rsi/evolution-log?limit=${limit}`);
  },

  // ── 自修改策略 ──

  /** 获取自进化文件修改策略（黑名单+可修改清单） */
  getSelfModifyPolicy(): Promise<SelfModifyPolicyResponse> {
    return request<SelfModifyPolicyResponse>("/rsi/self-modify-policy");
  },

  // ── PAW 蒸馏增强 API (P3/P4/P5) ──

  /** P3-2: 对低成功率的伪程序做因果分析 */
  analyzeProgramFailures(programId: string): Promise<{
    ok: boolean;
    program_id: string;
    root_cause: string;
    confidence: number;
    evidence: string[];
    recommended_fix: string;
    causal_graph: Record<string, unknown>;
  }> {
    return request(`/config/experience/pseudo-programs/causal-analysis/${programId}`);
  },

  /** P3-3: 挖掘元模式 */
  mineMetaPatterns(): Promise<{
    ok: boolean;
    patterns: Array<{
      pattern_id: string;
      category: string;
      tool_sequence: string[];
      source_count: number;
      avg_success_rate: number;
    }>;
    total: number;
  }> {
    return request("/config/experience/pseudo-programs/mine-meta-patterns", { method: "POST" });
  },

  /** P3-3: 列出所有元模式 */
  listMetaPatterns(): Promise<{
    ok: boolean;
    patterns: Array<{
      pattern_id: string;
      category: string;
      tool_sequence: string[];
      source_count: number;
      avg_success_rate: number;
    }>;
    total: number;
  }> {
    return request("/config/experience/pseudo-programs/meta-patterns");
  },

  /** P5-1: 列出偏好对 */
  listPreferencePairs(taskType?: string): Promise<{
    ok: boolean;
    pairs: Array<{
      task_type: string;
      intent: string;
      chosen_tools: string[];
      rejected_tools: string[];
      reason: string;
    }>;
    total: number;
  }> {
    const qs = taskType ? `?task_type=${encodeURIComponent(taskType)}` : "";
    return request(`/config/experience/pseudo-programs/preference-pairs${qs}`);
  },

  /** P5-2: 迁移程序 */
  transferProgram(taskType: string): Promise<{
    ok: boolean;
    program_id?: string;
    task_type?: string;
    spec?: string;
    status?: string;
    error?: string;
  }> {
    const qs = taskType ? `?task_type=${encodeURIComponent(taskType)}` : "";
    return request(`/config/experience/pseudo-programs/transfer${qs}`, { method: "POST" });
  },

  /** P4-2: 编辑伪程序 */
  editPseudoProgram(req: {
    program_id: string;
    spec?: string;
    instructions?: Array<Record<string, unknown>>;
    preconditions?: string[];
    fallback?: string;
    avoid_tools?: string[];
    priority?: number;
    status?: string;
  }): Promise<{ ok: boolean; program_id: string; spec: string; version: number }> {
    return request("/config/experience/pseudo-programs/edit", {
      method: "PUT",
      body: JSON.stringify(req),
    });
  },

  /** P4-1: 获取增强版蒸馏统计 */
  getEnhancedStats(): Promise<{
    total_programs: number;
    total_uses: number;
    total_successes: number;
    total_failures: number;
    total_instructions: number;
    reuse_rate: number;
    programs_with_rationale: number;
    avg_rationale_length: number;
    aggregated_programs: number;
    total_source_count: number;
    programs_with_param_constraints: number;
    confidence_distribution: Record<string, number>;
  }> {
    return request("/config/experience/pseudo-programs/enhanced-stats");
  },
};

export default rsiApi;
