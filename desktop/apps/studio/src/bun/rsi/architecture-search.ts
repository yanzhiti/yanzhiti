/**
 * L3 架构搜索：候选生成、6 个变异算子、层级校验、适应度评分与 JSONL 存档。
 *
 * 移植自 YANZHITI07 `auto_evolve/engine/architecture_search.py`
 * （ADD / REMOVE / SPLIT / MERGE / CONNECT / RESTRUCTURE），层级规则
 * core → service → interface → tool：只允许从外层向内层依赖，同层允许。
 *
 * 约定：no_raise（非法变异回退到原候选、落盘失败静默），只产出候选描述，
 * 不直接改写源码；所有数组/记录索引都按可能 undefined 处理。
 */
import { resolve } from "node:path";
import { isRecord, uid } from "./util";
import { JsonlStore } from "./store";

export interface ModuleSpec {
  name: string;
  layer: "core" | "service" | "interface" | "tool";
  file: string;
  responsibility: string;
}

export interface ConnectionSpec {
  from: string;
  to: string;
  kind: "import" | "call" | "data";
}

export interface ArchitectureCandidate {
  id: string;
  version: number;
  modules: ModuleSpec[];
  connections: ConnectionSpec[];
  parent?: string;
  fitness?: number;
}

export type MutationOp =
  | "ADD_MODULE"
  | "REMOVE_MODULE"
  | "SPLIT_MODULE"
  | "MERGE_MODULES"
  | "ADD_CONNECTION"
  | "LAYER_RESTRUCTURE";

const LAYERS: readonly ModuleSpec["layer"][] = ["core", "service", "interface", "tool"];
const OPS: readonly MutationOp[] = [
  "ADD_MODULE",
  "REMOVE_MODULE",
  "SPLIT_MODULE",
  "MERGE_MODULES",
  "ADD_CONNECTION",
  "LAYER_RESTRUCTURE",
];
const MAX_MODULES = 40;

const clamp01 = (n: number): number => Math.min(1, Math.max(0, Number.isFinite(n) ? n : 0));
const rank = (layer: ModuleSpec["layer"]): number => LAYERS.indexOf(layer);
const fileFor = (layer: ModuleSpec["layer"], name: string): string =>
  `apps/studio/src/bun/rsi/${layer}/${name}.ts`;

function clone(c: ArchitectureCandidate): ArchitectureCandidate {
  return {
    id: c.id,
    version: c.version,
    modules: c.modules.map((m) => ({ ...m })),
    connections: c.connections.map((k) => ({ ...k })),
    parent: c.parent,
    fitness: c.fitness,
  };
}

function uniqueName(modules: ModuleSpec[], base: string): string {
  const used = new Set(modules.map((m) => m.name));
  let name = base;
  for (let i = 2; used.has(name); i += 1) name = `${base}_${i}`;
  return name;
}

function seedCandidate(): ArchitectureCandidate {
  const modules: ModuleSpec[] = [
    { name: "core", layer: "core", file: fileFor("core", "core"), responsibility: "核心领域逻辑" },
    { name: "service", layer: "service", file: fileFor("service", "service"), responsibility: "业务编排服务" },
    { name: "interface", layer: "interface", file: fileFor("interface", "interface"), responsibility: "对外接口适配" },
  ];
  return {
    id: uid("arch-"),
    version: 0,
    modules,
    connections: [
      { from: "service", to: "core", kind: "import" },
      { from: "interface", to: "service", kind: "call" },
    ],
  };
}

/** 6 算子变异器：默认按 version 轮转，全部为真实数组变换。 */
export class ArchitectureMutator {
  mutate(candidate: ArchitectureCandidate, op?: MutationOp): ArchitectureCandidate {
    try {
      const next = this.prepareNext(candidate);
      this.applyOperation(next, this.selectOp(candidate, op));
      return next;
    } catch {
      return clone(candidate);
    }
  }

  private prepareNext(candidate: ArchitectureCandidate): ArchitectureCandidate {
    const next = clone(candidate);
    next.id = uid("arch-");
    next.version = candidate.version + 1;
    next.parent = candidate.id;
    next.fitness = undefined;
    return next;
  }

  private selectOp(candidate: ArchitectureCandidate, op?: MutationOp): MutationOp {
    const idx = candidate.version % OPS.length;
    const fallback = OPS[idx] ?? "ADD_MODULE";
    return op ?? fallback;
  }

  private resolveOp(candidate: ArchitectureCandidate, op?: MutationOp): MutationOp {
    return this.selectOp(candidate, op);
  }

  private applyOperation(next: ArchitectureCandidate, op: MutationOp): void {
    const action = this.operationActions()[op];
    action?.(next);
  }

  private operationActions(): Record<MutationOp, (next: ArchitectureCandidate) => void> {
    return {
      ADD_MODULE: (n) => this.add(n),
      REMOVE_MODULE: (n) => this.remove(n),
      SPLIT_MODULE: (n) => this.split(n),
      MERGE_MODULES: (n) => this.merge(n),
      ADD_CONNECTION: (n) => this.connect(n),
      LAYER_RESTRUCTURE: (n) => this.restructure(n),
    };
  }

  private add(next: ArchitectureCandidate): void {
    const layer = LAYERS[next.version % LAYERS.length] ?? "core";
    const name = uniqueName(next.modules, `mod_${next.version}`);
    next.modules.push({ name, layer, file: fileFor(layer, name), responsibility: `自动生成的${layer}层模块` });
  }

  private remove(next: ArchitectureCandidate): void {
    if (next.modules.length <= 1) return this.add(next);
    const idx = next.version % next.modules.length;
    const target = next.modules[idx];
    if (!target) return this.add(next);
    next.modules.splice(idx, 1);
    next.connections = next.connections.filter((k) => k.from !== target.name && k.to !== target.name);
  }

  private split(next: ArchitectureCandidate): void {
    const idx = next.version % next.modules.length;
    const target = next.modules[idx];
    if (!target) return this.add(next);
    const a = uniqueName(next.modules, `${target.name}_a`);
    const b = uniqueName(next.modules, `${target.name}_b`);
    next.modules.splice(
      idx,
      1,
      { ...target, name: a, file: fileFor(target.layer, a), responsibility: `${target.responsibility}（输入侧）` },
      { ...target, name: b, file: fileFor(target.layer, b), responsibility: `${target.responsibility}（输出侧）` },
    );
    next.connections = next.connections.map((k) => ({
      ...k,
      from: k.from === target.name ? a : k.from,
      to: k.to === target.name ? a : k.to,
    }));
    next.connections.push({ from: b, to: a, kind: "call" });
  }

  private merge(next: ArchitectureCandidate): void {
    if (next.modules.length < 2) return this.add(next);
    const i = next.version % next.modules.length;
    const a = next.modules[i];
    const b = next.modules[(i + 1) % next.modules.length];
    if (!a || !b || a.name === b.name) return this.add(next);
    const merged = uniqueName(next.modules.filter((m) => m !== a && m !== b), `merge_${a.name}_${b.name}`);
    const layer = rank(a.layer) <= rank(b.layer) ? a.layer : b.layer;
    next.modules = next.modules.filter((m) => m !== a && m !== b);
    next.modules.push({ name: merged, layer, file: fileFor(layer, merged), responsibility: `${a.responsibility} + ${b.responsibility}` });
    const rename = (name: string): string => (name === a.name || name === b.name ? merged : name);
    next.connections = this.dedupeConnections(next.connections, rename);
  }

  private dedupeConnections(
    connections: ConnectionSpec[],
    rename: (name: string) => string,
  ): ConnectionSpec[] {
    const seen = new Set<string>();
    return connections
      .map((k) => ({ ...k, from: rename(k.from), to: rename(k.to) }))
      .filter((k) => {
        if (k.from === k.to) return false;
        const key = `${k.from}|${k.to}|${k.kind}`;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      });
  }

  private connect(next: ArchitectureCandidate): void {
    if (next.modules.length < 2) return this.add(next);
    const first = next.modules[next.version % next.modules.length];
    const second = next.modules[(next.version + 1) % next.modules.length];
    if (!first || !second || first.name === second.name) return this.add(next);
    const src = rank(first.layer) >= rank(second.layer) ? first : second;
    const dst = src === first ? second : first;
    const kind = (["import", "call", "data"] as const)[next.version % 3] ?? "import";
    if (next.connections.some((k) => k.from === src.name && k.to === dst.name && k.kind === kind)) {
      return this.add(next);
    }
    next.connections.push({ from: src.name, to: dst.name, kind });
  }

  private restructure(next: ArchitectureCandidate): void {
    const target = next.modules[next.version % next.modules.length];
    if (target) {
      const original = target.layer;
      const newLayer = LAYERS[(rank(target.layer) + 1) % LAYERS.length] ?? original;
      target.layer = newLayer;
      if (!new ArchitectureVerifier().verify(next).ok) target.layer = original;
    }
    // 无论层级是否可调整，都把文件路径归一化到当前 layer（真实变换）。
    for (const m of next.modules) m.file = fileFor(m.layer, m.name);
  }
}

/** 层级/唯一性/连通性校验；所有依赖方向必须 from 外层 → to 内层或同层。 */
export class ArchitectureVerifier {
  verify(candidate: ArchitectureCandidate): { ok: boolean; violations: string[] } {
    const violations: string[] = [];
    const names = new Set<string>();
    for (const m of candidate.modules) {
      if (!m.name) violations.push("存在空模块名");
      if (names.has(m.name)) violations.push(`重复模块名: ${m.name}`);
      names.add(m.name);
    }
    if (candidate.modules.length > MAX_MODULES) {
      violations.push(`模块数 ${candidate.modules.length} 超过上限 ${MAX_MODULES}`);
    }
    for (const k of candidate.connections) {
      if (k.from === k.to) {
        violations.push(`自连接: ${k.from}`);
        continue;
      }
      if (!names.has(k.from)) violations.push(`悬空连接起点: ${k.from}`);
      if (!names.has(k.to)) violations.push(`悬空连接终点: ${k.to}`);
      const from = candidate.modules.find((m) => m.name === k.from);
      const to = candidate.modules.find((m) => m.name === k.to);
      if (from && to && rank(from.layer) < rank(to.layer)) {
        violations.push(`层级方向违规: ${from.layer}(${from.name}) → ${to.layer}(${to.name})`);
      }
    }
    return { ok: violations.length === 0, violations };
  }
}

/** 0..1 评分：模块数量、连接密度、分层整洁度、无重复/结构合法。 */
export class ArchitectureEvaluator {
  evaluate(candidate: ArchitectureCandidate): number {
    try {
      const count = candidate.modules.length;
      if (count === 0) return 0;
      const violations = new ArchitectureVerifier().verify(candidate).violations;
      const structural = violations.length === 0 ? 1 : Math.max(0, 1 - violations.length * 0.15);
      const noDuplicates = violations.some((v) => v.startsWith("重复")) ? 0 : 1;
      const countScore = count <= 5 ? count / 5 : count <= 20 ? 1 : Math.max(0.2, 1 - (count - 20) / 20);
      const ratio = candidate.connections.length / count;
      const densityScore = 1 - Math.min(1, Math.abs(ratio - 1) / 2);
      let cleanliness = 1;
      for (const k of candidate.connections) {
        const from = candidate.modules.find((m) => m.name === k.from);
        const to = candidate.modules.find((m) => m.name === k.to);
        if (from && to && rank(from.layer) < rank(to.layer)) {
          cleanliness -= 1 / Math.max(1, candidate.connections.length);
        }
      }
      const score =
        0.25 * countScore +
        0.2 * densityScore +
        0.35 * clamp01(cleanliness) +
        0.2 * (noDuplicates * 0.5 + structural * 0.5);
      return Math.round(clamp01(score) * 1000) / 1000;
    } catch {
      return 0;
    }
  }
}

function isLayer(value: unknown): value is ModuleSpec["layer"] {
  return value === "core" || value === "service" || value === "interface" || value === "tool";
}

function rowToCandidate(value: unknown): ArchitectureCandidate | undefined {
  if (!isRecord(value)) return undefined;
  if (typeof value.id !== "string" || typeof value.version !== "number") return undefined;
  if (!Array.isArray(value.modules) || !Array.isArray(value.connections)) return undefined;
  const modules: unknown[] = value.modules;
  const connections: unknown[] = value.connections;
  const modulesOk = modules.every(
    (m) =>
      isRecord(m) &&
      typeof m.name === "string" &&
      isLayer(m.layer) &&
      typeof m.file === "string" &&
      typeof m.responsibility === "string",
  );
  const connectionsOk = connections.every(
    (k) =>
      isRecord(k) &&
      typeof k.from === "string" &&
      typeof k.to === "string" &&
      (k.kind === "import" || k.kind === "call" || k.kind === "data"),
  );
  if (!modulesOk || !connectionsOk) return undefined;
  const parent = typeof value.parent === "string" ? value.parent : undefined;
  const fitness = typeof value.fitness === "number" ? value.fitness : undefined;
  return {
    id: value.id,
    version: value.version,
    modules: modules as unknown as ModuleSpec[],
    connections: connections as unknown as ConnectionSpec[],
    parent,
    fitness,
  };
}

function candidateToRow(c: ArchitectureCandidate): Record<string, unknown> {
  return {
    id: c.id,
    version: c.version,
    modules: c.modules.map((m) => ({ ...m })),
    connections: c.connections.map((k) => ({ ...k })),
    parent: c.parent,
    fitness: c.fitness,
  };
}

/** 架构候选存档：JSONL `rsi-architecture.jsonl`，可指定 dataDir 覆盖默认目录。 */
export class ArchitectureArchive {
  private readonly store: JsonlStore<Record<string, unknown>>;

  constructor(dataDir?: string) {
    this.store = new JsonlStore<Record<string, unknown>>("rsi-architecture.jsonl");
    if (dataDir) {
      try {
        // JsonlStore.file 仅编译期 readonly；运行时可重指向以尊重显式 dataDir。
        Object.defineProperty(this.store, "file", {
          value: resolve(dataDir, "rsi-architecture.jsonl"),
          configurable: true,
        });
      } catch {
        // no_raise: 回退到 rsiConfig().dataDir
      }
    }
  }

  save(candidate: ArchitectureCandidate): void {
    try {
      this.store.append(candidateToRow(candidate));
    } catch {
      // no_raise
    }
  }

  list(): ArchitectureCandidate[] {
    try {
      return this.store
        .all()
        .map((row) => rowToCandidate(row))
        .filter((c): c is ArchitectureCandidate => c !== undefined);
    } catch {
      return [];
    }
  }

  best(): ArchitectureCandidate | undefined {
    const rows = this.list();
    let best = rows[0];
    for (const row of rows.slice(1)) {
      if (!best) {
        best = row;
        continue;
      }
      const bestScore = typeof best.fitness === "number" ? best.fitness : Number.NEGATIVE_INFINITY;
      const rowScore = typeof row.fitness === "number" ? row.fitness : Number.NEGATIVE_INFINITY;
      if (rowScore > bestScore || (!Number.isFinite(bestScore) && !Number.isFinite(rowScore))) best = row;
    }
    return best ? clone(best) : undefined;
  }
}

/** 搜索主循环：变异 → 校验（最多 6 次改算子）→ 评分 → 存档 → 择优。 */
export class ArchitectureSearchLoop {
  private readonly archive: ArchitectureArchive;
  private readonly mutator = new ArchitectureMutator();
  private readonly verifier = new ArchitectureVerifier();
  private readonly evaluator = new ArchitectureEvaluator();

  constructor(archive?: ArchitectureArchive) {
    this.archive = archive ?? new ArchitectureArchive();
  }

  runCycle(parent?: ArchitectureCandidate): ArchitectureCandidate {
    const base = parent ?? seedCandidate();
    try {
      const start = base.version % OPS.length;
      let chosen = base;
      for (let i = 0; i < OPS.length; i += 1) {
        const op = OPS[(start + i) % OPS.length] ?? "ADD_MODULE";
        const trial = this.mutator.mutate(base, op);
        if (this.verifier.verify(trial).ok) {
          chosen = trial;
          break;
        }
      }
      const score = this.evaluator.evaluate(chosen);
      chosen = { ...chosen, fitness: score };
      this.archive.save(chosen);
      const parentScore = parent
        ? typeof parent.fitness === "number"
          ? parent.fitness
          : this.evaluator.evaluate(parent)
        : Number.NEGATIVE_INFINITY;
      if (!parent || score >= parentScore) return chosen;
      return { ...parent, fitness: parentScore };
    } catch {
      return base;
    }
  }
}
