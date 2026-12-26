import { Type } from "typebox";
import { CodemodeSandbox, type CodemodeTool } from "@earendil-works/pi-codemode";
import type { BuiltTool } from "./agent-tools";

/**
 * Code Mode（pi-codemode）：模型写一段 JavaScript 在 QuickJS 沙箱里跑，
 * 脚本里可以批量调用注入的只读工具（read_file / list_dir / glob / grep）。
 * **嵌套的工具调用不进 LLM 上下文**——只有脚本的 text() 输出和 return 值回来，
 * 一次往返干完"读 30 个文件做汇总"这类活，对本地小模型尤其省轮次。
 *
 * 沙箱环境（pi-codemode 契约）：无 fetch / timer / require / process，
 * 唯一能力是调 `tools.<name>(args)`；`text(v)` 输出给模型，`return` 的值
 * JSON 序列化后也带回；`store/load` 跨调用保持（进程级，见下方 store）。
 *
 * 安全模型：
 * - 只桥**只读**工具，白名单硬编码在 `CODEMODE_TOOL_WHITELIST`。
 *   bash / write_file / edit_file / apply_patch 绝不进沙箱 —— 一段脚本里
 *   跑 N 条命令等于绕过逐条审批，这条红线不碰。
 * - 桥进去的 read_file / list_dir / glob / grep **内部自带** assertReadable
 *   （agent-tools.ts）：工作区外直接抛错。脚本调用走的是同一段工具代码，
 *   路径约束原样生效，不存在"借沙箱读工作区之外"的口子。
 */

/** 桥进沙箱的只读工具白名单：新增必须逐个过一遍内部路径校验。 */
const CODEMODE_TOOL_WHITELIST = new Set(["read_file", "list_dir", "glob", "grep"]);

/** 脚本整体执行上限：一批 read_file 跑得慢也该有尽头（工具内部无网络等待）。 */
const CODEMODE_TIMEOUT_MS = 120_000;

/** 回给模型的内容上限（与 afterToolCall 的展示截断同一量级，双保险）。 */
const CODEMODE_RESULT_MAX_CHARS = 24_000;

/**
 * 沙箱 store：进程级内存 Map（不落库 —— 脚本中间值不值得持久化由用的人自己权衡，
 * 重启丢失是可接受语义）。多会话共享：值全是 JSON，key 由脚本自己命名，
 * 用前缀区分场景是脚本的自我修养。
 */
const codemodeStore: Record<string, unknown> = {};

function applyStoreWrites(writes: { set: Record<string, unknown>; delete: string[] }) {
  for (const key of writes.delete) delete codemodeStore[key];
  Object.assign(codemodeStore, writes.set);
}

function contentText(result: { content: unknown }): string {
  const blocks = Array.isArray(result.content)
    ? (result.content as { type?: string; text?: string }[])
    : [];
  return blocks
    .map((b) => (b?.type === "text" && typeof b.text === "string" ? b.text : "[image]"))
    .join("\n");
}

/** 把 BuiltTool 桥成沙箱工具：execute 的文本结果作为 resolved 值回给脚本。 */
function bridgeTools(tools: BuiltTool[]): CodemodeTool[] {
  const out: CodemodeTool[] = [];
  for (const tool of tools) {
    if (!CODEMODE_TOOL_WHITELIST.has(tool.name)) continue;
    out.push({
      name: tool.name,
      description: tool.description,
      // typebox TSchema 就是 JSON Schema 对象；沙箱只拿它渲染声明，不验证值。
      inputSchema: tool.parameters as Record<string, unknown>,
      execute: async (args, { signal }) => {
        const result = await tool.execute("codemode", args ?? {}, signal);
        const text = contentText(result);
        // 两类失败都要抛给脚本：显式 isError，以及 agent-tools 的软失败约定
        // （errorResult 只带 details.error，不给模型设 isError —— 直连时模型
        // 自己读文本悟，脚本里必须变成 rejected promise，否则错误文本会被
        // 当成文件内容继续参与计算）。
        const softFailed =
          result.details != null &&
          typeof result.details === "object" &&
          typeof (result.details as { error?: unknown }).error === "string";
        if (result.isError === true || softFailed) {
          throw new Error(text || `tool ${tool.name} failed`);
        }
        return text;
      },
    });
  }
  return out;
}

function truncate(text: string): string {
  return text.length > CODEMODE_RESULT_MAX_CHARS
    ? `${text.slice(0, CODEMODE_RESULT_MAX_CHARS)}\n…(截断，完整 ${text.length} 字符)`
    : text;
}

export interface CodemodeToolDeps {
  /** 当前会话可用的完整工具集（按白名单过滤后桥入沙箱）。 */
  tools: BuiltTool[];
}

/**
 * codemode 工具本体。availableTools 传**当轮的完整工具数组**（toolsForMode 的
 * 产物），桥接层自己按白名单挑 —— 这样工具清单变化（MCP / 扩展工具增减）时
 * codemode 不需要单独维护一份注册逻辑。
 */
export function createCodemodeTool(deps: CodemodeToolDeps): BuiltTool {
  const bridged = bridgeTools(deps.tools);
  const toolNames = bridged.map((t) => t.name).join(" / ");
  return {
    name: "codemode",
    label: "Code mode",
    description:
      "Run a JavaScript snippet in a sandbox to batch-call read-only tools without extra LLM turns. " +
      "`code` is the body of an async function (return / top-level await work). " +
      `Available tools: ${toolNames}. Call as tools.read_file({ path: "..." }) etc. ` +
      "Use text(value) to emit output the model sees, and return a JSON-serializable value. " +
      "store(key, value) / load(key) persist across calls. " +
      "No fetch, timers, require, or filesystem access besides the tools. " +
      "Best for: aggregating many files, iterative search-and-refine loops, computing summaries.",
    parameters: Type.Object({
      code: Type.String({
        description:
          'JavaScript source (async function body). Example: const pkg = await tools.read_file({ path: "package.json" }); text(pkg.length); return "ok";',
      }),
    }),
    execute: async (_toolCallId, params: { code: string }, signal) => {
      if (typeof params.code !== "string" || params.code.trim().length === 0) {
        return {
          content: [{ type: "text" as const, text: "codemode: code is empty" }],
          details: { error: "empty code" },
          isError: true,
        };
      }
      if (bridged.length === 0) {
        return {
          content: [{ type: "text" as const, text: "codemode: no read-only tools available" }],
          details: { error: "no bridged tools" },
          isError: true,
        };
      }
      const sandbox = new CodemodeSandbox({
        timeoutMs: CODEMODE_TIMEOUT_MS,
        tools: bridged,
      });
      try {
        const result = await sandbox.execute(params.code, { signal, store: codemodeStore });
        const parts: { type: "text"; text: string }[] = [];
        for (const item of result.output) {
          if (item.type === "text") parts.push({ type: "text", text: item.text });
        }
        if (result.ok) {
          applyStoreWrites(result.storeWrites);
          if (result.value !== undefined) {
            parts.push({
              type: "text",
              text: `return: ${truncate(JSON.stringify(result.value, null, 2))}`,
            });
          }
          const text = parts.map((p) => p.text).join("\n");
          return {
            content: [{ type: "text" as const, text: truncate(text || "(no output)") }],
            details: {
              calls: result.calls,
              storeKeys: Object.keys(codemodeStore),
              outputItems: result.output.length,
            },
          };
        }
        const text = parts.map((p) => p.text).join("\n");
        const errText = `codemode failed (${result.error.kind}): ${result.error.message}`;
        return {
          content: [
            {
              type: "text" as const,
              text: truncate([errText, text].filter(Boolean).join("\n")),
            },
          ],
          details: { error: result.error, calls: result.calls },
          isError: true,
        };
      } finally {
        void sandbox.close().catch(() => {});
      }
    },
  };
}
