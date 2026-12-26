/**
 * 提示词信噪比优化（对齐 Claude Code 的精简系统提示）。
 *
 * 问题：当前 agent 模式的系统提示有 20+ 条准则，弱模型容易在大量准则中迷失。
 * Chat 模式已做极简化（只有身份 + 模式指令），agent 模式没有。
 *
 * 机制：
 * - 按任务类型（文件操作 / 调试 / 调研 / 媒体生成）裁剪准则
 * - 弱模型只保留核心 8 条，强模型保留全部
 * - 工具相关准则（浏览器/桌面/邮件等）只在模型实际选了该工具后才注入
 *
 * 开关：AGENT_PROMPT_TRIM_MODE（off / on），默认 off。
 * off = 使用原始 20+ 条准则；on = 按场景精简。
 *
 * 逃生路径：精简逻辑失败 → fail-open（返回全部准则）。
 */
import { getSetting } from "./db/settings";
import { detectModelTier, resolveAutoMode } from "./agent-model-tier";
import { logEvent } from "./app-log";

export function promptTrimMode(): "off" | "on" {
  const raw = resolveAutoMode(getSetting("AGENT_PROMPT_TRIM_MODE"), "on");
  return raw === "on" ? "on" : "off";
}

/** 核心准则（不可裁剪的 8 条）。 */
const CORE_GUIDELINES: string[] = [
  "1. 路径尽量用相对工作区的相对路径；绝对路径只允许落在工作区内用于写操作。",
  "2. 一次只调用当下最需要的工具，拿到结果再决定下一步，不要成批猜测。",
  "3. 改代码优先用 apply_patch；只有单点小改才用 edit_file，新建整份文件用 write_file。",
  "4. 不要「打开文件碰运气」：先用 grep / glob 定位，再用 read_file 的 offset / limit 读需要的段落。",
  "5. 多步任务（3 步以上）先用 todo_write 列出清单，每完成一步就更新状态。",
  "6. 需求不确定时用 ask_user 问清楚再动手，不要自己替用户做选择。",
  "7. 有副作用的操作可能触发用户授权弹窗：被拒绝时不要硬绕，换思路或直接问用户。",
  "8. 做完之前先验证（verify 工具）。没法验证就明说没验证，不要用「应该没问题」糊过去。",
];

/** 扩展准则（弱模型裁掉，强模型保留）。编号从 9 开始，衔接 CORE 1-8。 */
const EXTENDED_GUIDELINES: string[] = [
  "9. 删除文件 / 目录一律用 delete_file 工具：内容会进回收站。不要用 bash 的 rm。",
  "10. 子智能体要先摸底再决定：自己先用 grep / glob / read 看清范围，不要开局就派。",
  "11. 应用里存着用户和 Agent 生成过的图片 / 语音 / 视频：写文档要配图配声时，先用 media_search 找现成的复用。",
  "12. 你有浏览器控制能力（browser_control 工具）。",
  "13. 你有系统桌面操作能力（desktop 工具）。",
  "14. 你有剪贴板能力（clipboard 工具）。",
  "15. 你有图片编辑能力（image_edit 工具）。",
  "16. 你有邮件发送能力（send_mail 工具）。",
  "17. 你有文件下载能力（file_download 工具）。",
  "18. 你有截屏能力（screenshot 工具）。",
  "19. 你有系统信息查询能力（system_info 工具）。",
  "20. 你有文件压缩能力（file_compress 工具）。",
  "21. 你有进程管理能力（process_manage 工具）。",
  "22. 你有文本差异比较能力（text_diff 工具）。",
];

/**
 * 根据模型档位和模式决定要注入的准则列表。
 *
 * @param mode Agent 模式（chat 不走这里）
 * @returns { core: string[], extended: string[] } 要注入的准则
 */
export function resolveGuidelines(_mode: string): { core: string[]; extended: string[] } {
  if (promptTrimMode() !== "on") {
    // off = 返回全部
    return { core: CORE_GUIDELINES, extended: EXTENDED_GUIDELINES };
  }

  try {
    const tier = detectModelTier();

    // 弱模型：只保留核心 8 条，裁掉扩展准则
    if (tier === "weak") {
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.prompt_trim.trimmed",
        message: `弱模型提示词精简：核心 ${CORE_GUIDELINES.length} 条，扩展准则已裁剪`,
      });
      return { core: CORE_GUIDELINES, extended: [] };
    }

    // 强模型：保留全部（信噪比问题不大）
    return { core: CORE_GUIDELINES, extended: EXTENDED_GUIDELINES };
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.prompt_trim.detect_error",
      message: `resolveGuidelines 异常，fail-open 返回全部准则：${e instanceof Error ? e.message : String(e)}`,
    });
    return { core: CORE_GUIDELINES, extended: EXTENDED_GUIDELINES };
  }
}
