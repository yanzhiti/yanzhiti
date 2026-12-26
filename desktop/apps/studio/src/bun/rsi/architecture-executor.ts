/**
 * L3 架构执行器：把架构候选翻译成 L1 执行器可消费的编辑描述（oldText/newText）。
 *
 * 本文件只做翻译与验证，绝不写文件；落盘由 L1 executor 完成。
 * ADD_MODULE → 新建 TS 模块骨架；ADD_CONNECTION → 在被依赖方的调用方文件插入 import；
 * REMOVE_MODULE / SPLIT / MERGE / RESTRUCTURE → 带 [RSI:L3 NO-OP] 标记的待人工确认编辑。
 * no_raise：异常 translator 返回带原因的 no-op 编辑，verify 返回失败 union。
 */
import { dirname, relative } from "node:path";
import {
  ArchitectureVerifier,
  type ArchitectureCandidate,
  type ConnectionSpec,
  type ModuleSpec,
} from "./architecture-search";
import { ArchitectureFitnessChecker } from "./architecture-fitness";

export interface ArchitectureEdit {
  file: string;
  oldText: string;
  newText: string;
}

const NOOP = "[RSI:L3 NO-OP]";
const FALLBACK_FILE = "apps/studio/src/bun/rsi/architecture-executor.ts";

const ident = (name: string): string => {
  const cleaned = name.replace(/[^A-Za-z0-9_$]/g, "_");
  return /^[A-Za-z_$]/.test(cleaned) ? cleaned : `_${cleaned}`;
};

function skeleton(module: ModuleSpec): string {
  return [
    "/**",
    ` * ${module.responsibility}（L3 架构搜索生成的 ${module.layer} 层骨架）。`,
    " */",
    "",
    `export function ${ident(module.name)}(): void {`,
    "  // 由 L1 执行器补全实现",
    "}",
    "",
  ].join("\n");
}

function importLine(conn: ConnectionSpec, byName: Map<string, ModuleSpec>): string | undefined {
  const from = byName.get(conn.from);
  const to = byName.get(conn.to);
  if (!from || !to) return undefined;
  const rel = relative(dirname(from.file), to.file).split("\\").join("/").replace(/\.tsx?$/, "");
  const spec = rel.startsWith(".") ? rel : `./${rel}`;
  return `import type { ${ident(to.name)} } from "${spec}";\n`;
}

export class ArchitectureExecutor {
  translate(candidate: ArchitectureCandidate): ArchitectureEdit[] {
    const edits: ArchitectureEdit[] = [];
    try {
      const byName = new Map<string, ModuleSpec>();
      for (const module of candidate.modules) byName.set(module.name, module);

      // ADD_MODULE：每个模块生成一份新文件骨架（oldText 为空）。
      for (const module of candidate.modules) {
        edits.push({ file: module.file, oldText: "", newText: skeleton(module) });
      }

      // ADD_CONNECTION：import/call 连接在被依赖方文件插入 import；data 连接无需 import。
      for (const conn of candidate.connections) {
        const line = conn.kind === "data" ? undefined : importLine(conn, byName);
        if (line) {
          const importer = byName.get(conn.from);
          edits.push({
            file: importer?.file ?? candidate.modules[0]?.file ?? FALLBACK_FILE,
            oldText: "",
            newText: line,
          });
        } else {
          const reason = conn.kind === "data" ? "data 连接只表达数据流" : "连接端点模块缺失";
          edits.push(this.noOp(candidate, `${conn.from}→${conn.to}`, `${reason}，不生成 import`));
        }
      }

      // 其余算子需要 L1 结合源码上下文确认，此处只留下明确标记的 no-op。
      for (const op of ["REMOVE_MODULE", "SPLIT_MODULE", "MERGE_MODULES", "LAYER_RESTRUCTURE"] as const) {
        edits.push(this.noOp(candidate, op, "该算子需 L1 执行器结合源码上下文确认，L3 只产出候选描述"));
      }
    } catch (error) {
      edits.push(this.noOp(candidate, "translate", `翻译异常: ${String(error)}`));
    }
    return edits;
  }

  verify(candidate: ArchitectureCandidate): { ok: boolean; reason: string } {
    try {
      const structure = new ArchitectureVerifier().verify(candidate);
      if (!structure.ok) return { ok: false, reason: structure.violations.join("; ") };
      const fitness = new ArchitectureFitnessChecker().check(candidate);
      if (!fitness.ok) return { ok: false, reason: fitness.violations.join("; ") };
      return { ok: true, reason: "ok" };
    } catch (error) {
      return { ok: false, reason: `架构校验异常: ${String(error)}` };
    }
  }

  private noOp(candidate: ArchitectureCandidate, subject: string, reason: string): ArchitectureEdit {
    return {
      file: candidate.modules[0]?.file ?? FALLBACK_FILE,
      oldText: "",
      newText: `${NOOP} ${subject}: ${reason}\n`,
    };
  }
}
