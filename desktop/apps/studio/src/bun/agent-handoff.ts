/**
 * 上下文交接机制（对齐 JAZ 的 `prev_history` + 子调用交接）。
 *
 * JAZ 的核心做法：窗口接近满时，Agent 生成进度摘要 + 下一步计划 + 完整历史引用，
 * 传给新的执行轮次。关键洞察是**交接不是丢弃**——被裁剪掉的信息仍然保留在
 * `agent_events` 表中，新轮次可以通过 `search_history` 工具检索。
 *
 * 当前系统的压缩流水线（`makeContextTransform`）在窗口 60% 时裁剪中间消息，
 * 只保留首尾。问题是：模型不知道被裁剪掉的信息仍然可检索，所以它"以为忘了"。
 *
 * 这个模块做两件事：
 * 1. **交接消息**：在压缩裁剪发生时，注入一条结构化的交接消息，明确告诉模型：
 *    - 有多少条历史被省略
 *    - 这些历史仍然可以通过 `search_history` 工具搜索
 *    - 当前进度摘要（从已有的摘要或最近消息中提取）
 *    - 建议的下一步
 *
 * 2. **交接提示注入**：在系统提示中增加一段"上下文交接指南"，教会模型
 *    如何使用 `search_history` 找回被压缩掉的信息。
 *
 * 与 JAZ 的区别：
 * - JAZ 用 `prev_history` 对象直接传递完整历史，子 Agent 可以写代码检索
 * - 我们用 `search_history` 工具间接检索，因为本地模型不支持代码执行
 * - JAZ 的交接是显式的子调用，我们是在同一会话内的压缩时注入
 *
 * 设计约束：
 * - 交接消息本身要短（本地模型窗口有限），不超过 200 token
 * - 不修改压缩算法本身，只在压缩结果上追加交接提示
 * - 交接提示只在压缩实际发生时才注入（没压缩就不需要）
 */

import { existsSync } from "node:fs";
import { join } from "node:path";

// ---------------------------------------------------------------------------
// 交接消息生成
// ---------------------------------------------------------------------------

/** 压缩交接消息的模板。 */
const HANDOFF_TEMPLATE = (droppedCount: number, hasSummary: boolean) => {
  const parts: string[] = [];
  parts.push(`（上下文交接：已省略中间 ${droppedCount} 条历史消息。`);
  if (hasSummary) {
    parts.push("前面的内容已压缩为摘要，摘要保留了关键结论和文件名。");
  }
  parts.push(
    "省略的历史完整保留在数据库中，你可以用 search_history 工具按关键词、工具名或事件类型搜索找回。",
  );
  // 2026-11-16 修复 B1：模型在压缩点容易把"交接"误当成阶段终点，输出"上下文交接确认、
  // 接着继续"这类元话语就交还控制权（现场：会话49 压缩后待办 0/3 就停）。明确钉死：
  // 交接不是结束，收到交接消息后必须立即继续调用工具推进任务，禁止只回复说明就停。
  parts.push(
    "这不是任务结束：收到本消息后必须立即继续调用工具推进未完成的任务，禁止只回复『交接确认／继续／接下来』之类的说明就停下。）",
  );
  return parts.join("");
};

/**
 * 生成压缩交接消息。
 *
 * @param droppedCount 被省略的消息条数
 * @param hasSummary 是否已有摘要覆盖了部分历史
 * @returns 交接消息文本，或 null（如果没有压缩发生）
 */
export function handoffMessage(droppedCount: number, hasSummary: boolean): string | null {
  if (droppedCount <= 0) return null;
  return HANDOFF_TEMPLATE(droppedCount, hasSummary);
}

// ---------------------------------------------------------------------------
// 系统提示中的交接指南
// ---------------------------------------------------------------------------

/**
 * 注入到系统提示中的上下文交接指南。
 *
 * 这段指南教会模型在需要被压缩掉的信息时，主动使用 search_history 工具
 * 而不是"以为忘了"就放弃或重新执行。
 *
 * 只在会话经历过压缩后才注入（由 agent.ts 的系统提示构建逻辑控制）。
 */
export const HANDOFF_SYSTEM_SECTION = [
  "## 上下文交接",
  "",
  "当上下文被压缩时，中间的历史消息会被省略，但这些信息并没有丢失——它们完整保留在数据库中。",
  "如果你需要引用之前读过但现在看不到的内容：",
  "- 用 search_history 按关键词搜索工具输出（如文件内容、命令结果）",
  "- 用 search_history tool_name='read_file' 找之前读过的文件",
  "- 用 search_history kind='error' 查看之前的错误记录",
  "不要因为看不到就重新执行——先搜索，很可能之前的输出还在历史里。",
  "",
  "【压缩不是任务结束】收到交接消息只意味着上下文被裁剪，绝不代表当前任务告一段落。",
  "禁止在交接点输出『上下文交接确认』『我继续跑…』『接下来…』之类的说明后就停下、把控制权交还用户。",
  "交接后必须立即继续调用工具推进未完成的任务清单；只有任务真正做完（或确实卡住需要用户输入）才收尾。",
].join("\n");

/**
 * 判断是否应该注入交接指南。
 *
 * 条件：会话已经经历过至少一次压缩（compactedDropped > 0）。
 * 这避免了在会话刚开始时就注入不必要的提示。
 */
export function shouldInjectHandoffGuide(compactedDropped: number): boolean {
  return compactedDropped > 0;
}
// ---------------------------------------------------------------------------
// 收网结论核验（InfiAgent 的错误传播警告 → 确定性防线）
// ---------------------------------------------------------------------------

/** 结论里被当作引用路径的候选：含路径分隔符的 token（排除 URL 与纯代码片段）。 */
const PATH_LIKE_PATTERN = /(?<![\w/\\.@-])(?:[\w.-]+[/\\])+[\w.-]+/g;

/** 单次核验至多检查的路径数（防超长结论把核验变慢）。 */
const MAX_PATH_CHECKS = 8;

/** 结论过短的判定线：收网结论是收网后唯一的权威状态，太短大概率不自包含。 */
const MIN_REPORT_CHARS = 80;

/**
 * 对 rewind 收网结论做确定性核验（fail-open：只给提醒，不阻断收网）。
 *
 * InfiAgent 明确警告：错误的中间结论**会被写进持久状态并跨步传播**——收网结论
 * 恰好是收网后唯一留下的"权威状态"，错了模型会一直信。这里拦不住语义错误，
 * 但能确定性拦住两类硬伤：
 * 1. **引用了工作区里不存在的路径** —— 十有八九是幻觉或拼错，模型应在收网前核实；
 * 2. **结论过短** —— 中间过程整段被替换，几十个字的结论带不走证据。
 *
 * 返回提醒文本（无需提醒时返回 null）。fileExists 可注入（测试用），默认 existsSync。
 */
export function verifyRewindReport(
  report: string,
  workspace: string,
  fileExists: (path: string) => boolean = existsSync,
): string | null {
  const cautions: string[] = [];

  // 1) 过短提醒
  if (report.trim().length < MIN_REPORT_CHARS) {
    cautions.push(
      `结论只有 ${report.trim().length} 字 —— 收网后打点起的中间过程会被这份结论整体替换，` +
        "请确认它自包含（结论 + 证据 + 文件:行号），需要细节的部分模型只能重新查询。",
    );
  }

  // 2) 路径存在性检查：结论里提到的相对路径若在工作区不存在，提前提醒。
  const candidates = [...new Set(report.match(PATH_LIKE_PATTERN) ?? [])]
    .filter((token) => {
      if (/^https?:/i.test(token)) return false; // URL
      if (/\.(ts|tsx|js|jsx|py|json|md|txt|css|html|log|ya?ml|toml|sh|sql|xml|csv)$/.test(token))
        return true;
      // 无扩展名但有分隔符的路径也可能是目录引用（如 src/bun/db）—— 一并核验。
      return /[/\\]/.test(token);
    })
    .slice(0, MAX_PATH_CHECKS);
  const missing = candidates.filter((token) => {
    try {
      return !fileExists(join(workspace, token)) && !fileExists(token);
    } catch {
      return false; // 检查失败按存在处理（fail-open）
    }
  });
  if (missing.length > 0) {
    cautions.push(
      `结论引用了工作区中不存在的路径：${missing.join("、")}。` +
        "可能是拼写或相对层级写错 —— 下游会把这份结论当权威依据，请先核实再继续。",
    );
  }

  return cautions.length > 0 ? cautions.join("\n") : null;
}
