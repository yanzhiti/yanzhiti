/**
 * APEX 资产管线：L0–L4 进化权限表、锚点回归测试（永不进化）、
 * 可复用 .paw 程序资产、程序路由/组合、缺口检测、进化预算，
 * 以及谱系存档（含失败分支复活）。
 *
 * 移植自 YANZHITI07 `auto_evolve/engine/apex_layer.py`，按本项目
 * TypeScript/Bun 体系重写。全部 no_raise；落盘只走 ./store 的引擎数据目录。
 */
import type { EvolutionLevel, GapType } from "./types";
import { rsiConfig } from "./config";
import { JsonlStore, loadJson, saveJson } from "./store";
import { isRecord } from "./util";

type Mutation = "add" | "replace" | "tune" | "delete";

/** 可复用的程序资产（概念上对应一个 .paw 程序）。 */
export interface EvolutionProgram {
  id: string;
  name: string;
  description: string;
  steps: string[];
  health: number;
  score: number;
  mounts: number;
  createdAt: string;
}

/** L0 全禁；L1 增删调优；L2 仅增替换；L3 全开；L4 仅调优。 */
export class EvolutionPermissionTable {
  private readonly rules: Record<EvolutionLevel, ReadonlySet<Mutation>> = {
    L0: new Set<Mutation>(),
    L1: new Set<Mutation>(["add", "replace", "tune"]),
    L2: new Set<Mutation>(["add", "replace"]),
    L3: new Set<Mutation>(["add", "replace", "tune", "delete"]),
    L4: new Set<Mutation>(["tune"]),
  };

  check(level: EvolutionLevel, action: Mutation): boolean {
    return this.rules[level]?.has(action) ?? false;
  }
}

/** 锚点回归测试：add 之后只读，verify 报告缺失/失败的锚点。 */
export class AnchorTestSuite {
  private readonly anchors: Record<string, string>;

  constructor() {
    const raw = loadJson<unknown>("anchor-tests.json");
    this.anchors = {};
    if (isRecord(raw)) {
      for (const [name, content] of Object.entries(raw)) {
        if (typeof content === "string") this.anchors[name] = content;
      }
    }
  }

  add(name: string, content: string): void {
    if (!name || Object.prototype.hasOwnProperty.call(this.anchors, name)) return;
    this.anchors[name] = content;
    saveJson("anchor-tests.json", this.anchors);
  }

  verify(results: Array<{ name: string; ok: boolean }>): { ok: boolean; regressions: string[] } {
    const regressions: string[] = [];
    for (const name of Object.keys(this.anchors)) {
      const result = results.find((item) => item.name === name);
      if (!result || !result.ok) regressions.push(name);
    }
    return { ok: regressions.length === 0, regressions };
  }

  list(): string[] {
    return Object.keys(this.anchors);
  }
}

const tokenize = (text: string): string[] =>
  text.toLowerCase().match(/[a-z0-9\u4e00-\u9fa5]+/g) ?? [];

function isProgram(value: unknown): value is EvolutionProgram {
  return (
    isRecord(value) &&
    typeof value.id === "string" &&
    typeof value.name === "string" &&
    typeof value.description === "string" &&
    Array.isArray(value.steps) &&
    value.steps.every((step: unknown) => typeof step === "string") &&
    typeof value.health === "number" &&
    typeof value.score === "number" &&
    typeof value.mounts === "number" &&
    typeof value.createdAt === "string"
  );
}

/** 程序资产库：按 token 重合度检索、记录挂载次数、按健康度剪枝。 */
export class ProgramLibrary {
  private programs: EvolutionProgram[];

  constructor(_dataDir?: string) {
    void _dataDir; // 持久化统一走引擎数据目录，拒绝外部路径写入
    const raw = loadJson<unknown>("programs.json");
    this.programs = Array.isArray(raw) ? raw.filter(isProgram) : [];
  }

  private persist(): void {
    saveJson("programs.json", this.programs);
  }

  register(program: EvolutionProgram): void {
    const index = this.programs.findIndex((item) => item.id === program.id);
    if (index >= 0) this.programs[index] = program;
    else this.programs.push(program);
    this.persist();
  }

  retrieve(taskDescription: string): EvolutionProgram | undefined {
    const query = new Set(tokenize(taskDescription));
    if (query.size === 0) return undefined;
    let best: EvolutionProgram | undefined;
    let bestScore = 0;
    for (const program of this.programs) {
      const tokens = new Set(tokenize(`${program.name} ${program.description} ${program.steps.join(" ")}`));
      let overlap = 0;
      for (const token of query) if (tokens.has(token)) overlap += 1;
      const score = overlap / query.size;
      if (score > bestScore || (score === bestScore && best && program.mounts > best.mounts)) {
        bestScore = score;
        best = program;
      }
    }
    return best;
  }

  list(): EvolutionProgram[] {
    return [...this.programs];
  }

  recordMount(id: string): void {
    const program = this.programs.find((item) => item.id === id);
    if (!program) return;
    program.mounts += 1;
    this.persist();
  }

  prune(threshold?: number): number {
    const floor = threshold ?? 0.2;
    const before = this.programs.length;
    this.programs = this.programs.filter((program) => program.health >= floor);
    const removed = before - this.programs.length;
    if (removed > 0) this.persist();
    return removed;
  }
}

/** 路由/组合：命中单个程序或输出显式串联管线。 */
export class ProgramRouter {
  constructor(private readonly library: ProgramLibrary) {}

  route(task: string): EvolutionProgram | undefined {
    return this.library.retrieve(task);
  }

  compose(a: EvolutionProgram, b: EvolutionProgram): string {
    const left = a.steps.map((step) => `  - ${step}`).join("\n") || "  - (no steps)";
    const right = b.steps.map((step) => `  - ${step}`).join("\n") || "  - (no steps)";
    return [
      `# compose: ${a.name} -> ${b.name}`,
      `P_${a.id}.output -> P_${b.id}.input`,
      `${a.name} steps:`,
      left,
      `${b.name} steps:`,
      right,
    ].join("\n");
  }
}

const STEP_SPLIT = /\s*(?:->|=>|;|，|,|然后|接着|之后|再)\s*|\bthen\b|\band then\b/i;

/** 缺口检测：无程序→新能力，执行失败→程序退化，两段无组合→组合缺失。 */
export class GapDetector {
  constructor(private readonly library: ProgramLibrary) {}

  detect(taskInput: string, executionResult: { ok: boolean; missing?: string[] }): GapType {
    const parts = taskInput
      .split(STEP_SPLIT)
      .map((part) => part.trim())
      .filter(Boolean);
    const program = this.library.retrieve(taskInput);
    if (!program) return parts.length >= 2 ? "COMPOSITE_MISSING" : "NEW_CAPABILITY";
    if (!executionResult.ok) return "PROGRAM_DEGRADED";
    return "NONE";
  }
}

/** 进化预算：每周编译次数与 token 上限，来自配置默认值。 */
export class EvolutionBudget {
  private readonly weeklyCompiles: number;
  private readonly tokenLimit: number;
  private usedCompiles = 0;
  private usedTokens = 0;

  constructor(opts?: { weeklyCompiles?: number; tokenLimit?: number }) {
    const budgets = rsiConfig().budgets;
    this.weeklyCompiles = opts?.weeklyCompiles ?? budgets.weeklyCompiles;
    this.tokenLimit = opts?.tokenLimit ?? budgets.tokensPerCycle;
  }

  canSpend(compiles = 0, tokens = 0): boolean {
    return (
      this.usedCompiles + compiles <= this.weeklyCompiles &&
      this.usedTokens + tokens <= this.tokenLimit
    );
  }

  spend(compiles: number, tokens: number): void {
    this.usedCompiles += compiles;
    this.usedTokens += tokens;
  }

  summary(): Record<string, number> {
    return {
      weeklyCompiles: this.weeklyCompiles,
      tokenLimit: this.tokenLimit,
      usedCompiles: this.usedCompiles,
      usedTokens: this.usedTokens,
      remainingCompiles: Math.max(0, this.weeklyCompiles - this.usedCompiles),
      remainingTokens: Math.max(0, this.tokenLimit - this.usedTokens),
    };
  }

  reset(): void {
    this.usedCompiles = 0;
    this.usedTokens = 0;
  }
}

/** 谱系节点：parent 构成树，adopted=false 且分数达标者可复活。 */
export interface LineageNode {
  id: string;
  parent?: string;
  adopted: boolean;
  score: number;
  timestamp: string;
}

type LineageRow = LineageNode & Record<string, unknown>;

export class LineageArchive {
  private readonly store: JsonlStore<LineageRow>;

  constructor(_dataDir?: string) {
    void _dataDir; // 持久化统一走引擎数据目录，拒绝外部路径写入
    this.store = new JsonlStore<LineageRow>("rsi-lineage.jsonl");
  }

  record(node: LineageNode): void {
    this.store.append(node as LineageRow);
  }

  tree(rootId?: string): LineageNode[] {
    const rows = this.store.all();
    if (!rootId) return rows;
    const children = new Map<string, LineageNode[]>();
    for (const row of rows) {
      if (!row.parent) continue;
      const kids = children.get(row.parent) ?? [];
      kids.push(row);
      children.set(row.parent, kids);
    }
    const out: LineageNode[] = [];
    const seen = new Set<string>();
    const visit = (id: string): void => {
      if (seen.has(id)) return;
      seen.add(id);
      const node = rows.find((row) => row.id === id);
      if (node) out.push(node);
      for (const kid of children.get(id) ?? []) visit(kid.id);
    };
    visit(rootId);
    return out;
  }

  resurrectionCandidates(minScore = 0.5): LineageNode[] {
    return this.store
      .all()
      .filter((row) => !row.adopted && row.score >= minScore)
      .sort((a, b) => b.score - a.score);
  }

  summary(): Record<string, number> {
    const rows = this.store.all();
    const adopted = rows.filter((row) => row.adopted).length;
    return {
      total: rows.length,
      adopted,
      failed: rows.length - adopted,
      candidates: this.resurrectionCandidates().length,
    };
  }
}

let cachedSingletons: {
  permissions: EvolutionPermissionTable;
  anchors: AnchorTestSuite;
  library: ProgramLibrary;
  router: ProgramRouter;
  gaps: GapDetector;
  budget: EvolutionBudget;
  lineage: LineageArchive;
} | undefined;

/** 模块级单例：多个子系统共享同一份资产库与路由。 */
export function getApexSingletons(): {
  permissions: EvolutionPermissionTable;
  anchors: AnchorTestSuite;
  library: ProgramLibrary;
  router: ProgramRouter;
  gaps: GapDetector;
  budget: EvolutionBudget;
  lineage: LineageArchive;
} {
  if (!cachedSingletons) {
    const library = new ProgramLibrary();
    cachedSingletons = {
      permissions: new EvolutionPermissionTable(),
      anchors: new AnchorTestSuite(),
      library,
      router: new ProgramRouter(library),
      gaps: new GapDetector(library),
      budget: new EvolutionBudget(),
      lineage: new LineageArchive(),
    };
  }
  return cachedSingletons;
}
