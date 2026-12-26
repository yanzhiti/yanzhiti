/**
 * 生产路径冒烟探针（门 6.5）—— 移植自 YANZHITI07 `smoke_probes.py`。
 *
 * 事故驱动：`import` 成功 ≠ 调用契约正确（07 里 6f21cc51 把签名改坏，
 * 导入验证通过、真实反思通道 100% TypeError 哑火 656 轮）。
 * 对登记过的引擎核心文件，在**真实生产调用路径**上用子进程做一次廉价冒烟：
 *   - 子进程隔离执行（不 reload 长驻进程模块、绝无副作用）；
 *   - 不调 LLM / 网络，单次 <10s；
 *   - 未登记探针的文件 → 直接通过（登记是增量工作，不阻碍进化）；
 *   - 本模块永不抛异常。
 *
 * 每个探针 = 一段在 bun 子进程里执行的断言脚本：子进程先 `import` 目标模块为 `mod`，
 * 再执行探针体内的 `ok(cond, name)` 断言；全部通过打印 `PROBE-OK <n>`。
 */
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { rsiConfig } from "./config";
import { runCommand } from "./util";

interface ProbeSpec {
  /** 探针可读性名称。 */
  name: string;
  /** 断言体（可使用 `mod` 与 `ok(cond, name)`）。 */
  body: string;
}

const RSI = "apps/studio/src/bun/rsi";

/** 探针注册表：仓库相对路径 → 冒烟断言。 */
export const PROBE_REGISTRY: Record<string, ProbeSpec> = {
  [`${RSI}/util.ts`]: {
    name: "util 契约",
    body: `
ok(typeof mod.extractJson === "function", "extractJson 导出");
const parsed = mod.extractJson('{"a":1}');
ok(parsed && parsed.a === 1, "extractJson 基础解析");
ok(mod.countChangedLines("a\\nb", "a\\nc") === 2, "countChangedLines LCS 计数");
ok(mod.topLevelExports("export const x = 1;").has("x"), "topLevelExports 能抽导出");
ok(mod.failureSummary("FAIL sample").length === 1, "failureSummary 能抽失败行");
`,
  },
  [`${RSI}/edit-contract.ts`]: {
    name: "编辑契约契约",
    body: `
ok(typeof mod.settleContract === "function", "settleContract 导出");
const rec = mod.settleContract({ llmShouldAdopt: true, machineShouldAdopt: false, confidence: 0.9 });
ok(rec.verdict === "overclaimed", "契约结算 overclaimed");
ok(typeof rec.brier === "number", "Brier 计算");
`,
  },
  [`${RSI}/gate-governor.ts`]: {
    name: "门控治理器契约",
    body: `
ok(typeof mod.seedParams === "function", "seedParams 导出");
const seed = mod.seedParams();
ok(Object.keys(seed).length === 7, "种子 7 个参数齐全");
ok(typeof mod.effectiveGateParams().max_diff_lines === "number", "effectiveGateParams 返回数值");
ok(typeof mod.innovationSlotOpen(8, 4) === "boolean", "innovationSlotOpen 可用");
`,
  },
  [`${RSI}/paired-verification.ts`]: {
    name: "机器四件套契约",
    body: `
ok(typeof mod.hasMeaningfulTsChange === "function", "hasMeaningfulTsChange 导出");
ok(mod.hasMeaningfulTsChange("const a = 1;", "// c\\nconst a = 1;") === false, "注释-only 不算改动");
ok(mod.hasMeaningfulTsChange("const a = 1;", "const a = 2;") === true, "真实改动判定");
ok(typeof mod.evaluateSourceMachineGate === "function", "machine gate 导出");
`,
  },
  [`${RSI}/champion-gate.ts`]: {
    name: "champion 门契约",
    body: `
ok(typeof mod.championGateVerdict === "function", "championGateVerdict 导出");
const v = mod.championGateVerdict({ candidateScore: 0.9, champion: null });
ok(v.ok === true && v.verdict === "no_champion", "无 champion 放行");
`,
  },
  [`${RSI}/failure-ledger.ts`]: {
    name: "失败账本契约",
    body: `
ok(typeof mod.classifyReason === "function", "classifyReason 导出");
ok(mod.classifyReason("M-DIFF-SIZE 超限") === "diff_size", "拒因归类");
ok(typeof mod.FailureLedger === "function", "FailureLedger 导出");
`,
  },
  [`${RSI}/veto-gate.ts`]: {
    name: "否决门契约",
    body: `
const g = new mod.VetoGate();
ok(g.check({ target: "apps/studio/src/bun/rsi/util.ts", action: "modify_source_diff" }).vetoed === false, "普通目标放行");
ok(g.check({ target: "apps/studio/src/bun/rsi/rsi-loop.ts", action: "modify_source_diff" }).vetoed === true, "核心循环被否决");
`,
  },
  [`${RSI}/patch-integrity-gate.ts`]: {
    name: "补丁完整性门契约",
    body: `
const g = new mod.PatchIntegrityGate();
const r = g.check({ filePath: "x.ts", oldCode: "export function f(s) {\\n  if (s) return s.x;\\n  return 0;\\n}\\n", newCode: "export function f(s) {\\n  return true;\\n}\\n" });
ok(r.passed === false && r.ruleId === "M-HOLLOWING", "掏空判定可用");
`,
  },
  [`${RSI}/evolution-anchors.ts`]: {
    name: "进化锚点契约",
    body: `
const a = mod.deriveAnchors({ round: 1, file: "x.ts", before: "export function f() {\\n  return g();\\n}\\n", after: "function helper() {\\n  return 1;\\n}\\nexport function f() {\\n  return helper();\\n}\\n" });
ok(Array.isArray(a), "deriveAnchors 返回数组");
ok(a.some((x: any) => x.kind === "mustContain" && x.pattern === "helper"), "派生 mustContain 锚点");
`,
  },
  [`${RSI}/replay-audit.ts`]: {
    name: "反事实回放契约",
    body: `
const seed = { max_diff_lines: 200, cc_tolerance: 0, cc_ratio: 1, arch_max_cc: 16, min_interval_sec: 300, max_per_day: 24, progressive_max_per_day: 2 };
const rep = mod.auditRejections([{ id: "r1", round: 1, file: "x.ts", action: "modify_source_diff", reason: "", adopted: false, score: 0, timestamp: "", gates: [{ name: "G6-diff-limit", ok: false, reason: "变动 243 行（+1/-1 摘要），上限 200" }] }], seed);
ok(rep.counterfactuals.length === 1 && rep.counterfactuals[0].needed === 243, "反事实计数可用");
`,
  },
  [`${RSI}/archive.ts`]: {
    name: "存档契约",
    body: `
const a = new mod.Archive();
ok(typeof a.summary === "function" && typeof a.summary().total === "number", "summary 可用");
ok(typeof a.championEntry === "function", "championEntry 可用");
`,
  },
};

/** 探针执行脚本模板（子进程）：import 目标模块 → 跑断言 → 打印 PROBE-OK。 */
function probeScript(moduleUrl: string, body: string): string {
  return `const checked: string[] = [];
const ok = (cond: unknown, name: string): void => {
  if (!cond) throw new Error("FAILED: " + name);
  checked.push(name);
};
const mod: Record<string, any> = await import(${JSON.stringify(moduleUrl)});
${body}
console.log("PROBE-OK " + checked.length + " " + checked.join("|"));
`;
}

export interface SmokeResult {
  ok: boolean;
  reason: string;
  skipped?: boolean;
}

/**
 * 对登记过的文件跑一次生产路径冒烟（子进程）。
 * 未登记 → 放行（skipped=true）；探针失败 → ok=false 带输出摘要。
 */
export async function runProductionSmoke(relPath: string, timeoutMs = 60_000): Promise<SmokeResult> {
  try {
    const spec = PROBE_REGISTRY[relPath];
    if (!spec) return { ok: true, reason: "smoke_probe: 未登记探针，放行", skipped: true };
    const cfg = rsiConfig();
    const abs = resolve(cfg.repoRoot, relPath);
    const dir = mkdtempSync(join(tmpdir(), "yanzhiti-rsi-probe-"));
    try {
      const scriptPath = join(dir, "probe.ts");
      writeFileSync(scriptPath, probeScript(pathToFileURL(abs).href, spec.body), "utf8");
      const result = await runCommand(["bun", scriptPath], cfg.repoRoot, timeoutMs);
      const out = result.output.trim();
      if (result.ok && out.includes("PROBE-OK")) {
        return { ok: true, reason: `smoke_probe ${spec.name}: ${out.split(/\r?\n/).pop()?.slice(0, 120)}` };
      }
      const summary = out.split(/\r?\n/).filter(Boolean).slice(-4).join(" | ").slice(0, 300);
      return { ok: false, reason: `smoke_probe ${spec.name} 失败(exit ${result.code}): ${summary || "无输出"}` };
    } finally {
      try {
        rmSync(dir, { recursive: true, force: true });
      } catch {
        // no_raise
      }
    }
  } catch (error) {
    return { ok: false, reason: `smoke_probe 自身异常: ${String(error).slice(0, 200)}` };
  }
}