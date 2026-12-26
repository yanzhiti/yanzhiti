/**
 * TypeScript 文件结构索引 —— YANZHITI07 `agent_dev.py::_structure_index/_render_index` 的 TS 移植。
 *
 * 目的：给模型「函数名/类名/方法名 + 行号区间」而不是全文摘录，
 * 让模型输出「target + 完整新函数体」而非「old_text/new_text 逐字复制」。
 * 后者一旦缩进差一点就过不了 G9 精确替换门，是采纳率的主要杀手。
 */
export interface SymbolSpan {
  name: string;
  kind: "func" | "class" | "method";
  /** 1-based 行号区间（含端点）。 */
  start: number;
  end: number;
  /** 所属类名（method 时有值）。 */
  owner?: string;
}

/** 用 Bun.Transpiler.scan 提取声明行，再用括号计数找结束行。 */
export function buildStructureIndex(source: string): SymbolSpan[] {
  const lines = source.split(/\r?\n/);
  const spans: SymbolSpan[] = [];
  const declaration =
    /^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)/;
  let currentClass: string | undefined;
  let classIndent = -1;

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i] ?? "";
    const indent = line.length - line.trimStart().length;
    if (currentClass !== undefined && line.trim() !== "" && indent <= classIndent) {
      currentClass = undefined;
      classIndent = -1;
    }
    const match = declaration.exec(line);
    if (!match) continue;
    const name = match[1] ?? "";
    const isClass = /\bclass\s/.test(line);
    const isFunc = /\bfunction\*?\s/.test(line);
    const isVar = /\b(?:const|let|var)\s/.test(line);
    if (!isClass && !isFunc && !isVar) continue;
    const kind: SymbolSpan["kind"] = isClass ? "class" : currentClass !== undefined ? "method" : "func";
    // 箭头函数常量不是声明式函数体，不列入（避免误替换）
    if (isVar && !/[=]\s*(?:async\s*)?\(/.test(line) && !/=>/.test(line)) {
      spans.push({ name, kind: "func", start: i + 1, end: findBlockEnd(lines, i) + 1 });
    } else if (isFunc || isClass) {
      spans.push({ name, kind, start: i + 1, end: findBlockEnd(lines, i) + 1, owner: currentClass });
    }
    if (isClass) {
      currentClass = name;
      classIndent = indent;
    }
  }
  return spans;
}

/** 从声明行往下找配对花括号结束行（跳过字符串与注释）。 */
function findBlockEnd(lines: string[], start: number): number {
  let depth = 0;
  let seen = false;
  let inString: string | undefined;
  for (let i = start; i < lines.length; i += 1) {
    const line = lines[i] ?? "";
    for (let j = 0; j < line.length; j += 1) {
      const ch = line[j] ?? "";
      if (inString) {
        if (ch === "\\") {
          j += 1;
        } else if (ch === inString) {
          inString = undefined;
        }
        continue;
      }
      if (ch === '"' || ch === "'" || ch === "`") {
        inString = ch;
      } else if (ch === "{") {
        depth += 1;
        seen = true;
      } else if (ch === "}") {
        depth -= 1;
        if (seen && depth === 0) return i;
      }
    }
  }
  return Math.min(lines.length - 1, start + 60);
}

/** 渲染成给模型的紧凑索引文本。 */
export function renderStructureIndex(spans: SymbolSpan[], maxLines = 160): string {
  const lines: string[] = [];
  for (const s of spans) {
    if (lines.length >= maxLines) {
      lines.push("  ... (结构索引已截断)");
      break;
    }
    const label = s.owner ? `${s.owner}.${s.name}` : s.name;
    lines.push(`  ${label}  (L${s.start}-L${s.end}, ${s.kind})`);
  }
  return lines.join("\n");
}

/** 按目标名定位并替换：返回替换后的全文；找不到或歧义返回 undefined。 */
export function replaceBySymbol(
  source: string,
  target: string,
  newCode: string,
): string | undefined {
  const spans = buildStructureIndex(source);
  const candidates = spans.filter(
    (s) => s.name === target || (s.owner ? `${s.owner}.${s.name}` === target : false),
  );
  if (candidates.length !== 1) return undefined;
  const span = candidates[0];
  if (!span) return undefined;
  const lines = source.split(/\r?\n/);
  const before = lines.slice(0, span.start - 1);
  const after = lines.slice(span.end);
  const replacement = newCode.replace(/\r?\n$/, "").split(/\r?\n/);
  return [...before, ...replacement, ...after].join("\n");
}
