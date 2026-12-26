/**
 * Work2Skill: 技能归纳提示词。
 *
 * 核心设计原则来自 Work2Skill 论文：
 * 1. 泛化实例值，保留关系规则（坐标/时间戳 → 语义目标；选择规则/步骤先后 → 必须保留）
 * 2. 技能自包含（执行者无需回看录屏）
 * 3. 归纳与执行分离（交付可读的程序性指导）
 * 4. 带着疑问取证（草稿出现未解决问题 → 回查证据）
 */
import { formatEvidenceForPrompt, type EvidenceIndex } from "../recorder/evidence-index";

/** 系统提示：技能编写规则。 */
const SYSTEM_PROMPT = `你是一个技能归纳专家。你的任务是从人类操作录制中归纳出可复用的技能（SKILL.md）。

## 技能编写规则

1. **泛化实例值**：
   - 具体路径（/home/user/project）→ <项目目录>
   - 具体包名（my-app）→ <应用名称>
   - 具体端口号（3000）→ <端口号>
   - 具体时间戳 → <时间>
   - 但保留有语义的固定值（如配置文件名、环境变量名）

2. **保留关系规则**：
   - 步骤先后顺序（先装依赖再跑测试）
   - 选择逻辑（如果输出有 error 则...）
   - 数量约束（至少需要 3 个参数）
   - 完成检查（看到 "done" 或退出码 0 表示成功）

3. **技能自包含**：
   - 执行者无需回看录屏
   - 关键指令不能藏在缺失上下文中
   - 每一步都要写清楚"做什么"和"怎么验证"

4. **输出格式**：严格按 SKILL.md 格式：
   - # 技能名称
   - > 一句话描述
   - ## 适用场景
   - ## 步骤
   - ## 完成检查
   - ## 常见问题

5. **语言**：中文为主，命令和代码保持原文。`;

/**
 * 构建归纳请求的用户提示。
 */
export function buildInductionPrompt(
  evidence: EvidenceIndex,
  recordingTitle: string,
): { system: string; user: string } {
  const evidenceText = formatEvidenceForPrompt(evidence);

  const user = `## 录制信息
标题: ${recordingTitle}
来源: 终端操作录制

${evidenceText}

## 任务
请从以上操作录制中归纳出一个可复用的技能。要求：
1. 识别哪些是实例值（需要泛化），哪些是关系规则（必须保留）
2. 写出清晰的步骤，每步包含：操作描述、具体命令、预期输出、完成检查
3. 如果录制中有失败步骤，在"常见问题"中说明如何避免
4. 技能必须自包含 —— 执行者只看 SKILL.md 就能完成任务

请直接输出 SKILL.md 内容，不要加额外解释。`;

  return { system: SYSTEM_PROMPT, user };
}
