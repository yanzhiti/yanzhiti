/**
 * Qwen3-Coder 风格 XML 工具调用 → 结构化 toolCall 的兜底解析。
 *
 * 背景（为什么需要这个模块）：
 * ---------------------------------------------------------------------------
 * 本地 Qwen4-35B-A3B 用 Qwen3-Coder 原生的 XML 格式调用工具，例如：
 *
 *   <tool_call>
 *   <function=list_dir>
 *   <parameter=path>apps/studio/src/bun/rpc</parameter>
 *   </function>
 *   </tool_call>
 *
 * 这套格式与 OpenAI 结构化 tool_calls 不同。llama.cpp 的 XML tool-call 解析器
 * （PR #16932）只覆盖它支持列表里的模型（GLM4.5 / Kimi-K2 / Qwen3-Coder 等），
 * **不含 Qwen4**——所以 Qwen4 输出的 XML 没被服务端识别，原样泄漏进 `content`
 * 的文本块。pi-ai 的 openai-completions 适配器只读结构化的 `tool_calls` 字段，
 * 于是 Agent 眼里这就是一段普通文字：工具一个都没执行，回合却正常结束 →
 * "假完成"。表现为任务跑着跑着就断、且吐一堆 `<tool_call>` 文本。
 *
 * 这里在 stream 的 `done` 事件处做兜底：把 text block 里的 XML 解析成真正的
 * toolCall block，让 Agent 走正常的工具执行循环。这是"客户端适配"，不依赖
 * llama.cpp 是否认识 Qwen4 的 chat template。
 *
 * 设计要点：
 * - 只解析**结构完整**的 `<tool_call>...</tool_call>`（有开有合），避免把模型
 *   正文里举例说明格式的文字误当成真调用。
 * - 兼容两种真实样本：带换行（`<tool_call>\n<function=...`）和紧凑空格
 *   （`<tool_call> <function=...`）；参数值在 `<parameter=K>` 与 `</parameter>`
 *   之间，首尾空白 strip。
 * - 参数名里的 `[A-Za-z0-9_.-]`（覆盖常见 slug）；函数名同理。参数值允许任意字符
 *   含换行（用非贪婪匹配到最近的 `</parameter>`）。
 * - `arguments` 是 JsonObject；能 JSON.parse 的值（数字/布尔/对象/数组）按类型解析，
 *   否则留字符串。这与 pi-ai 对结构化参数的处理口径一致。
 * - 解析出的 toolCall `id` 本地生成（服务端没给 id）：`xml-<序号>`，保证同一回合唯一。
 */

export type ParsedXmlToolCall = {
  name: string;
  arguments: Record<string, unknown>;
};

/** 解析结果：还原出的 toolCall 列表 + 被剥离的 XML 原文段落（用于日志/审计）。 */
export type XmlToolCallParseResult = {
  toolCalls: ParsedXmlToolCall[];
  /** 从文本里移除的 XML 片段（即真正被当作工具调用的部分）。 */
  consumed: string[];
};

const TOOL_OPEN = /<tool_call\b[^>]*>/gi;
const TOOL_CLOSE = /<\/tool_call\s*>/gi;
const FUNC_NAME = /<function\s*=\s*([A-Za-z0-9_.-]+)\s*>/i;
const PARAM_RE = /<parameter\s*=\s*([A-Za-z0-9_.-]+)\s*>([\s\S]*?)<\/parameter\s*>/gi;

/** 尽量把参数值按 JSON 标量解析；失败就原样保留字符串。 */
function coerceValue(raw: string): unknown {
  const v = raw.trim();
  if (v === "") return "";
  // 只有"看起来像 JSON 字面量"才尝试 parse，避免把 "123abc" 之类误判。
  if (/^[-+]?\d+(\.\d+)?([eE][-+]?\d+)?$/.test(v) || v === "true" || v === "false" || v === "null") {
    try {
      return JSON.parse(v);
    } catch {
      /* 落到字符串 */
    }
  }
  if ((v.startsWith("{") && v.endsWith("}")) || (v.startsWith("[") && v.endsWith("]"))) {
    try {
      return JSON.parse(v);
    } catch {
      /* 落到字符串 */
    }
  }
  return raw.trim();
}

/**
 * 从一段文本里解析所有完整的 Qwen 风格 XML 工具调用。
 *
 * 纯函数、无副作用，便于单测。只返回结构完整的调用：缺 `</tool_call>`、
 * 缺 `<function=...>`、或无参数体的片段都会被跳过（当作正文）。
 */
export function parseXmlToolCalls(text: string): XmlToolCallParseResult {
  const toolCalls: ParsedXmlToolCall[] = [];
  const consumed: string[] = [];
  if (!text || text.indexOf("<tool_call") === -1) return { toolCalls, consumed };

  // 逐个扫描 <tool_call ...> ... </tool_call>，只认配对的完整块。
  let searchFrom = 0;
  while (searchFrom < text.length) {
    TOOL_OPEN.lastIndex = 0;
    const open = TOOL_OPEN.exec(text.substring(searchFrom));
    if (!open) break;
    const openAbs = searchFrom + open.index;
    const bodyStart = openAbs + open[0].length;

    TOOL_CLOSE.lastIndex = 0;
    const close = TOOL_CLOSE.exec(text.substring(bodyStart));
    if (!close) break; // 没有闭合标签 → 视为正文，停止（后面的也不再扫，避免错位）
    const bodyEnd = bodyStart + close.index;
    const block = text.slice(openAbs, bodyEnd + close[0].length);
    const inner = text.slice(bodyStart, bodyEnd);

    const fn = FUNC_NAME.exec(inner);
    if (fn) {
      const args: Record<string, unknown> = {};
      PARAM_RE.lastIndex = 0;
      let m: RegExpExecArray | null;
      while ((m = PARAM_RE.exec(inner)) !== null) {
        args[m[1]!] = coerceValue(m[2]!);
      }
      toolCalls.push({ name: fn[1]!, arguments: args });
      consumed.push(block);
    }

    searchFrom = bodyEnd + close[0].length;
  }

  return { toolCalls, consumed };
}

/**
 * 把文本里的 XML 工具调用段落剥离，保留其余正文（trim 后）。
 * 用于避免把已还原为 toolCall 的 XML 又以纯文本形式留在 content 里。
 */
export function stripXmlToolCalls(text: string, consumed: string[]): string {
  let out = text;
  for (const block of consumed) out = out.replace(block, "");
  return out.trim();
}
