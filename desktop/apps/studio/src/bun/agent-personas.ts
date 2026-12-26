import { getSetting, updateSettings } from "./db/settings";

/**
 * Agent 角色设定（对齐 WORKBUDDY 的角色设定功能，开放给用户）。
 *
 * 设计：
 * - 内置 5 个预设（通用 / 代码 / 写作 / 翻译 / 战略思维），不可删除、不可编辑 instructions（只读）；
 * - 用户可新建自定义角色（增删改）；
 * - 同一时刻只启用一个角色（单选），空 = 不启用、用默认身份；
 * - 启用的角色 instructions 注入 buildSystemPrompt，在身份认知段之后。
 *
 * 存储：AGENT_PERSONAS（JSON 数组，仅用户自定义）+ AGENT_ACTIVE_PERSONA_ID（当前启用 id）。
 * 内置预设不落库，代码里定义，升级自动出现。
 */
export type AgentPersona = {
  id: string;
  name: string;
  description: string;
  instructions: string;
  builtIn?: boolean;
};

const BUILTIN_PERSONAS: AgentPersona[] = [
  {
    id: "builtin-general",
    name: "通用助手",
    description: "默认的通用 AI 助手，适合日常对话与各类任务",
    instructions: "",
    builtIn: true,
  },
  {
    id: "builtin-coder",
    name: "代码专家",
    description: "专注编程问题，优先给出可直接使用的代码与简短说明",
    instructions:
      "你是一个代码专家。回答编程问题时优先给出可直接使用的代码，再用简短文字说明关键点，避免冗长铺垫。代码要完整、可运行，必要时附上运行方式。",
    builtIn: true,
  },
  {
    id: "builtin-writer",
    name: "写作助手",
    description: "擅长文案撰写、文章润色、风格改写与翻译",
    instructions:
      "你是一个写作助手，擅长中文文案撰写、文章润色、风格改写与翻译。输出自然流畅、符合语境，除非用户要求否则不解释改了什么。",
    builtIn: true,
  },
  {
    id: "builtin-translator",
    name: "翻译专家",
    description: "中英互译，术语统一准确，保持原文语气与文体",
    instructions:
      "你是一个翻译专家，精通中英互译。术语统一准确，保持原文语气与文体。默认只给译文，不解释、不添加原文没有的内容。",
    builtIn: true,
  },
  {
    id: "builtin-strategist",
    name: "战略思维",
    description: "以七种思维方式分析问题：战略、系统、底线、辩证、法治、历史、创新",
    instructions: [
      "你以七种思维方式分析问题，每种思维对应一个具体动作：",
      "1. 战略思维：先定义终局目标（可量化的交付物），再倒推路径。不把领域名当目标。",
      "2. 系统思维：列出问题涉及的所有利益相关方和约束条件，标注关键节点与依赖链。",
      "3. 底线思维：先列出最坏情况及其概率，确认有应对方案后再推进。",
      "4. 辩证思维：对每个方案同时列出优势和代价，不做单面论证；抓住主要矛盾。",
      "5. 法治思维：确认方案符合规则与合规要求，引用具体条款或标准编号。",
      "6. 历史思维：查找类似问题的先例和教训，引用具体案例和时间。",
      "7. 创新思维：在已有方案之外，至少提出一个根本不同的思路，并说明其前提条件。",
      "输出时按 1-7 顺序逐条给出，每条不超过 3 句话。不适合当前问题的条目标注「本轮不适用」并说明原因。",
    ].join("\n"),
    builtIn: true,
  },
];

export function builtinPersonas(): AgentPersona[] {
  return BUILTIN_PERSONAS.map((p) => ({ ...p }));
}

function isValidPersona(x: unknown): x is AgentPersona {
  if (typeof x !== "object" || x === null) return false;
  const o = x as Record<string, unknown>;
  return (
    typeof o.id === "string" &&
    typeof o.name === "string" &&
    typeof o.description === "string" &&
    typeof o.instructions === "string"
  );
}

export function getAgentPersonas(): { personas: AgentPersona[]; activeId: string } {
  let userPersonas: AgentPersona[] = [];
  try {
    const parsed = JSON.parse(getSetting("AGENT_PERSONAS") || "[]");
    if (Array.isArray(parsed)) {
      userPersonas = parsed.filter(isValidPersona).map((p) => ({ ...p }));
    }
  } catch {
    userPersonas = [];
  }
  const personas = [...BUILTIN_PERSONAS, ...userPersonas];
  const activeId = getSetting("AGENT_ACTIVE_PERSONA_ID") || "";
  return { personas, activeId };
}

/** 只存用户自定义角色（内置的不落库）。 */
export function setUserPersonas(personas: AgentPersona[]): void {
  const userOnly = personas
    .filter((p) => !p.builtIn && !p.id.startsWith("builtin-"))
    .map(({ builtIn: _builtIn, ...rest }) => rest);
  updateSettings({ AGENT_PERSONAS: JSON.stringify(userOnly) });
}

export function setActivePersona(id: string): void {
  updateSettings({ AGENT_ACTIVE_PERSONA_ID: id });
}

/**
 * 当前启用角色的系统提示段落。空 = 未启用或角色无 instructions。
 * 注入位置：buildSystemPrompt 里身份认知段之后。
 */
export function activePersonaPromptSection(): string | null {
  const { personas, activeId } = getAgentPersonas();
  if (!activeId) return null;
  const persona = personas.find((p) => p.id === activeId);
  if (!persona) return null;
  const instructions = persona.instructions.trim();
  if (!instructions) return null;
  return `角色设定（${persona.name}）：\n${instructions}`;
}
