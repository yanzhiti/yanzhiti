/**
 * L1 12 道验证门（TS 版，对应 YANZHITI07 source_evolution.py 的 12 门管线）。
 *
 * 静态门（G1-G9）在落地前跑，命令门（G10-G12）在原子写入后跑；
 * 任一门失败立即停止，由 executor 从 checkpoint 回滚。fail-closed。
 */
import { rsiConfig } from "./config";
import { checkSignatureContract } from "./contract-guard";
import { EvolutionAnchors } from "./evolution-anchors";
import { effectiveGateParams } from "./gate-governor";
import { checkWritable } from "./invariants";
import { hasMeaningfulTsChange } from "./paired-verification";
import {
  countChangedLines,
  cyclomaticComplexity,
  danglingSymbolRefs,
  diffStats,
  effectiveLines,
  failureSummary,
  importedSymbols,
  runCommand,
  topLevelExports,
} from "./util";
import type { GateResult } from "./types";

export interface GateInput {
  rel: string;
  abs: string;
  before: string;
  after: string;
  /** 精确替换模式下的原文 / 新文。 */
  oldText?: string;
  newText?: string;
  /** 当前进化轮次（锚点门 TTL 用；缺省 = 所有活跃锚点都生效）。 */
  round?: number;
}

const gate = (name: string, ok: boolean, reason: string): GateResult => ({ name, ok, reason });

/** 去掉 import 行后的正文（用于悬空引用检测）。 */
function withoutImports(code: string): string {
  return code
    .split(/\r?\n/)
    .filter((line) => !/^\s*import\b/.test(line))
    .join("\n");
}

// 静态门集合用 class 组织语义更清晰（与 YANZHITI07 的 SourceCodeEvolutionExecutor 对齐），
// 不是可实例化对象；oxlint 的 no-extraneous-class 在此处属风格提示。
// eslint-disable-next-line typescript/no-extraneous-class
export class GateRunner {
  /** G1-G9：纯内存静态门，写入前执行。 */
  static run(input: GateInput): GateResult[] {
    const cfg = rsiConfig();
    const out: GateResult[] = [];

    // G1 路径边界 / 红线 / 沙箱
    const writable = checkWritable(input.rel);
    out.push(gate("G1-path-boundary", writable.ok, writable.reason));
    if (!writable.ok) return out;

    // G2 可解析（Bun.Transpiler）
    let parsed = true;
    if (/\.(ts|tsx|js|mjs)$/i.test(input.rel)) {
      try {
        const transpiler = new Bun.Transpiler({
          loader: /\.tsx$/i.test(input.rel) ? "tsx" : "ts",
        });
        transpiler.transformSync(input.after);
      } catch (error) {
        parsed = false;
        out.push(gate("G2-parse", false, `语法不可解析: ${String(error).slice(0, 300)}`));
      }
    }
    if (parsed) out.push(gate("G2-parse", true, "可编译"));

    // G3 顶层导出符号保全
    const beforeExports = topLevelExports(input.before);
    const afterExports = topLevelExports(input.after);
    const missing = [...beforeExports].filter((name) => !afterExports.has(name));
    out.push(
      gate(
        "G3-export-preservation",
        missing.length === 0,
        missing.length === 0
          ? `${beforeExports.size} 个导出符号全部保留`
          : `丢失导出符号: ${missing.slice(0, 8).join(", ")}`,
      ),
    );

    // G4 引用悬空预检：删除 import 但正文仍使用该符号
    const beforeImports = importedSymbols(input.before);
    const afterImports = importedSymbols(input.after);
    const body = withoutImports(input.after);
    const dangling = [...beforeImports]
      .filter((name) => !afterImports.has(name))
      .filter((name) => new RegExp(`\\b${name.replace(/\$/g, "\\$")}\\b`).test(body));
    out.push(
      gate(
        "G4-import-integrity",
        dangling.length === 0,
        dangling.length === 0
          ? "无悬空引用"
          : `删除 import 后仍被引用: ${dangling.slice(0, 8).join(", ")}`,
      ),
    );

    // G5 体量保全（防截断/删空）
    const oldLines = effectiveLines(input.before);
    const newLines = effectiveLines(input.after);
    const volumeOk =
      oldLines < cfg.minLineAbs || newLines >= oldLines * cfg.minLineRatio;
    out.push(
      gate(
        "G5-volume-preservation",
        volumeOk,
        volumeOk
          ? `有效行 ${oldLines}→${newLines}`
          : `有效行由 ${oldLines} 缩水到 ${newLines}（低于 ${Math.round(cfg.minLineRatio * 100)}%），疑似输出截断`,
      ),
    );

    // G6 diff 限幅（自适应治理器开启时读治理器有效阈值，否则读环境种子）
    const gateParams = effectiveGateParams();
    const maxDiff = Math.round(gateParams.max_diff_lines);
    // 与 M-DIFF-SIZE 同口径的真实行级 diff（旧版只看 old/new 片段长度差，常常恒为 0）
    const changedLines = countChangedLines(input.before, input.after);
    const stats = diffStats(input.before, input.after);
    out.push(
      gate(
        "G6-diff-limit",
        changedLines <= maxDiff,
        `变动 ${changedLines} 行（+${stats.added}/-${stats.removed} 摘要），上限 ${maxDiff}`,
      ),
    );

    // G7 复杂度：相对判定 + 有界增加容忍（cc ≤ max(base+tolerance, base*ratio)）
    // 老代码可能本就超绝对上限（如架构搜索器 50），默认 tolerance=0/ratio=1 时
    // 与旧判据「不得增加」完全等价；受控放宽由自适应治理器证据驱动、有界可逆。
    const beforeCc = cyclomaticComplexity(input.before);
    const afterCc = cyclomaticComplexity(input.after);
    const allowedCc = Math.max(
      beforeCc + gateParams.cc_tolerance,
      Math.floor(beforeCc * gateParams.cc_ratio),
    );
    const complexityOk = afterCc <= allowedCc || afterCc <= cfg.maxCyclomaticNew;
    out.push(
      gate(
        "G7-complexity",
        complexityOk,
        `圈复杂度 ${beforeCc}→${afterCc}（有界增加上限 ${allowedCc}，参考上限 ${cfg.maxCyclomaticNew}）`,
      ),
    );

    // G8 空心化：新增的非导出函数/常量必须有引用
    const declared = (src: string): Set<string> => {
      const names = new Set<string>();
      for (const m of src.matchAll(/^\s*(?:async\s+)?function\s+([A-Za-z_$][\w$]*)/gm)) {
        if (m[1]) names.add(m[1]);
      }
      for (const m of src.matchAll(/^\s*const\s+([A-Za-z_$][\w$]*)\s*=/gm)) {
        if (m[1]) names.add(m[1]);
      }
      return names;
    };
    const newDecls = [...declared(input.after)].filter((n) => !declared(input.before).has(n));
    const hollow = newDecls.filter((name) => {
      if (name.startsWith("_") || afterExports.has(name)) return false;
      const count = input.after.match(new RegExp(`\\b${name.replace(/\$/g, "\\$")}\\b`, "g"))?.length ?? 0;
      return count <= 1;
    });
    out.push(
      gate(
        "G8-no-hollowing",
        hollow.length === 0,
        hollow.length === 0
          ? "无零引用新增成员"
          : `新增零引用成员: ${hollow.slice(0, 8).join(", ")}`,
      ),
    );

    // G9 精确替换（最关键：杜绝 LLM 改错段落）
    if (input.oldText !== undefined && input.newText !== undefined) {
      const first = input.before.indexOf(input.oldText);
      const second = first >= 0 ? input.before.indexOf(input.oldText, first + 1) : -1;
      if (first < 0) {
        out.push(gate("G9-exact-replacement", false, "old_text 在原文中不存在"));
      } else if (second >= 0) {
        out.push(gate("G9-exact-replacement", false, "old_text 在原文中出现多次，无法唯一锁定"));
      } else {
        const expected = input.before.replace(input.oldText, input.newText);
        const exact = expected === input.after;
        out.push(
          gate(
            "G9-exact-replacement",
            exact,
            exact ? "精确替换一致" : "new_text 之外还存在未授权的内容改动",
          ),
        );
      }
    } else {
      out.push(gate("G9-exact-replacement", true, "非精确替换模式，跳过"));
    }

    // G9b 悬空符号门：弱模型爱在 newText 里凭空引用不存在的类型/函数
    // （G2 只验语法、G4 只查被删 import，都拦不住）。判据借鉴
    // YANZHITI07 `_prefilter_nonexistent_targets` 与采纳账面诚实性修复。
    // 默认开启，可用 YZT_RSI_DANGLING_GATE=0 关闭以防极端误报。
    if (cfg.danglingSymbolGate && input.newText !== undefined) {
      const dangling = danglingSymbolRefs(input.newText, input.after);
      out.push(
        gate(
          "G9b-dangling-symbol",
          dangling.length === 0,
          dangling.length === 0
            ? "newText 引用的符号均有定义或为内置"
            : `悬空符号（落地后源码无定义）: ${dangling.slice(0, 10).join(", ")}`,
        ),
      );
    }

    // G13 无操作门（M-NO-OP，2026-12-23 审计修复）：剥掉注释/空白后无实质差异的
    // 补丁直接拒（旧链路只改一行注释的补丁能过静态门）。
    const meaningful = hasMeaningfulTsChange(input.before, input.after);
    out.push(
      gate(
        "G13-no-op",
        meaningful,
        meaningful ? "存在非注释/非空白的真实代码差异" : "补丁无任何非注释/非空白的代码改动（空补丁）",
      ),
    );

    // G14-anchors（本仓原创：进化锚点回归锁）：之前采纳的改进不得被后来的提案改回。
    const anchorRes = new EvolutionAnchors().check(input.rel, input.after, input.round);
    out.push(gate("G14-anchors", anchorRes.ok, anchorRes.reason));

    // G15-contract（契约漂移守卫）：签名变窄但同文件调用点未同步 → 必炸，拒绝。
    const contractRes = checkSignatureContract(input.before, input.after, input.rel);
    out.push(
      gate(
        "G15-contract",
        contractRes.ok,
        contractRes.ok
          ? `签名契约一致${contractRes.warnings.length > 0 ? `（跨文件告警 ${contractRes.warnings.length} 条）` : ""}`
          : `签名契约破坏: ${contractRes.issues.slice(0, 3).join("; ")}`,
      ),
    );

    return out;
  }

  /** G10-G12：对真实文件树跑项目自己的验证命令。 */
  static async runCommands(
    onOutput?: (output: string) => void,
    baselineFailures?: string[],
  ): Promise<GateResult[]> {
    const cfg = rsiConfig();
    const results: GateResult[] = [];
    const baseline = new Set(baselineFailures ?? []);
    for (const [name, argv, soft] of [
      ["G10-typecheck", cfg.verify.typecheck, false],
      ["G11-test", cfg.verify.test, false],
      // lint 的输出含大量不稳定告警（本次实测基线 223 条里有动态内容），
      // 作为硬门只会制造假失败。降级为软门：记录但不阻断采纳。
      ["G12-lint", cfg.verify.lint, true],
    ] as Array<[string, string[], boolean]>) {
      if (argv.length === 0) continue;
      const result = await runCommand(argv, cfg.repoRoot, cfg.verifyTimeoutMs);
      onOutput?.(result.output);
      const failures = failureSummary(result.output, 200);
      const newFailures = failures.filter((line) => !baseline.has(line));
      const timedOut = result.output.includes("command timed out");
      const ok = timedOut
        ? false
        : baselineFailures !== undefined
          ? newFailures.length === 0
          : result.ok;
      const summary = failures.slice(0, 8).join(" | ");
      results.push(
        gate(
          name,
          ok,
          ok
            ? `${soft ? "软门" : "通过"}${baselineFailures !== undefined && failures.length > 0 ? `（${failures.length} 条基线失败，无新增）` : ""}`
            : `${timedOut ? "验证命令超时（未通过）" : `exit ${result.code}`}${newFailures.length > 0 ? `，新增失败 ${newFailures.length} 条` : ""}: ${summary || "无摘要"}`,
        ),
      );
      // 软门失败不阻断；硬门失败立即停止（渐进式验证）
      if (!ok && !soft) break;
    }
    return results;
  }
}
