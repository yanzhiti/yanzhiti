/**
 * 源码完整性护栏 —— 防止自进化把引擎自己的关键接口改坏。
 *
 * 真实事故：自进化把 local-llm.ts 的 chatRaw 返回类型从 RsiResult<string>
 * 改成 {content,raw}，但调用方没跟着改 → typecheck 挂、fetch URL invalid、
 * 10 小时会话全程空转。这是"编译过但系统坏了"的典型。
 *
 * 策略：对受保护文件校验关键 API 签名仍在；签名被破坏直接拒绝落地。
 */
export interface IntegrityRule {
  file: string;
  /** 必须存在的模式（正则）。 */
  required: Array<{ pattern: RegExp; label: string }>;
}

const ENGINE_DIR = "apps/studio/src/bun/rsi/";

/** 关键契约：这些签名被改坏会让整个引擎停摆。 */
export const INTEGRITY_RULES: IntegrityRule[] = [
  {
    file: `${ENGINE_DIR}local-llm.ts`,
    required: [
      { pattern: /async function chatRaw\(prompt: string, options: ChatOptions\): Promise<RsiResult<string>>/, label: "chatRaw 返回 RsiResult<string>" },
      { pattern: /export async function chatText\(/, label: "chatText 导出" },
      { pattern: /export async function chatJson\(/, label: "chatJson 导出" },
      { pattern: /export async function discoverEndpoint\(/, label: "discoverEndpoint 导出" },
      { pattern: /endpoint\.baseUrl\}\/chat\/completions/, label: "chat/completions URL 拼接" },
    ],
  },
  {
    file: `${ENGINE_DIR}rsi-loop.ts`,
    required: [
      { pattern: /export class RsiLoop/, label: "RsiLoop 导出" },
      { pattern: /async runCycle\(\): Promise<CycleResult>/, label: "runCycle 契约" },
      { pattern: /start\(intervalMs\?: number\): void/, label: "start 契约" },
    ],
  },
  {
    file: `${ENGINE_DIR}executor.ts`,
    required: [
      { pattern: /export class Executor/, label: "Executor 导出" },
      { pattern: /async apply\(proposal: Proposal, round: number/, label: "apply 契约" },
    ],
  },
  {
    file: `${ENGINE_DIR}proposer.ts`,
    required: [
      { pattern: /export async function propose\(/, label: "propose 导出" },
      { pattern: /export function buildProposalPrompt\(/, label: "buildProposalPrompt 导出" },
    ],
  },
];

export interface IntegrityVerdict {
  ok: boolean;
  reason: string;
}

/** 检查改动后的某个文件是否仍满足关键契约。 */
export function checkIntegrity(rel: string, after: string): IntegrityVerdict {
  const rules = INTEGRITY_RULES.filter((r) => r.file === rel);
  for (const rule of rules) {
    for (const req of rule.required) {
      if (!req.pattern.test(after)) {
        return { ok: false, reason: `源码完整性护栏：${rel} 缺少「${req.label}」契约，拒绝落地` };
      }
    }
  }
  return { ok: true, reason: "关键契约完好" };
}
