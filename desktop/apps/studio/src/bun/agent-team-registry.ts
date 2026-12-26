/**
 * Agent 类型注册表（对齐 Lauren Ten #1：让 AI 造 AI）。
 *
 * **核心理念**：总管 Agent 根据工作性质生成专职 Agent，定期检查表现、自动调整。
 *
 * 设计约束：
 * - 预置三种类型（explore/general/review）由代码定义，不可覆盖、不可删除；
 * - 动态注册的类型持久化到设备库 `agent_types`，重启后恢复（原来只存在进程内，
 *   注册完一重启就回到预置 —— 这正是"让 AI 造 AI"一直是空壳的根因）；
 * - 质量评分由 agent-quality.ts 维护，注册表只存规格；
 * - 禁止工具由各类型自己的白名单约束（不再有独立账本模块）；
 * - 类型规格真正被 runSubagent 读取（见 agent.ts 的 getAgentSpec 调用）。
 */
import { eq } from "drizzle-orm";
import { logEvent } from "./app-log";
import { deviceDb } from "./db";
import { agentTypes } from "./db/device-schema";

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

/** Agent 规格定义。 */
export interface AgentSpec {
  /** 类型名（kebab-case，如 "code-reviewer"）。 */
  name: string;
  /** 人类可读描述（总管 Agent 用它选择类型）。 */
  description: string;
  /** 系统提示模板（支持 {workspace} {task} 占位符）。 */
  systemPromptTemplate: string;
  /** 工具白名单（空 = 全部工具；非空 = 只给这些工具）。 */
  allowedTools: string[];
  /** 工具黑名单（即使白名单里有也排除）。 */
  forbiddenTools: string[];
  /** 只读模式（true = 只给只读工具，等同 explore）。 */
  readOnly: boolean;
  /** 创建者。 */
  createdBy: "builtin" | "agent";
  /** 创建时间。 */
  createdAt: number;
  /** 群体协作角色：leader 拆解任务，teammate 执行子任务。 */
  role?: "leader" | "teammate";
}

// ---------------------------------------------------------------------------
// 预置类型（兼容现有 task 工具的 explore / general / review）
// ---------------------------------------------------------------------------

const BUILTIN_SPECS: AgentSpec[] = [
  {
    name: "explore",
    description: "只读搜索：在工作区中查找文件、代码、配置，不修改任何东西。",
    systemPromptTemplate:
      "你是 YANZHITI DESK 的探索子智能体，只做只读调研工作。\n" +
      "工作区根目录：{workspace}\n" +
      "任务：{task}\n" +
      "你只有一个回合的上下文：直接用工具把事做完，然后给出结论。\n" +
      "最终答复必须自包含（主 Agent 看不到你的中间过程），先给结论再给关键证据（文件:行号）。\n" +
      "你没有写权限，只做只读工作。",
    allowedTools: [],
    forbiddenTools: ["write_file", "bash", "create_skill", "write_skill", "write_plan"],
    readOnly: true,
    createdBy: "builtin",
    createdAt: 0,
  },
  {
    name: "general",
    description: "通用执行：有完整工具集，可读写文件、跑命令，做自包含的工作。",
    systemPromptTemplate:
      "你是 YANZHITI DESK 的通用子智能体，被主 Agent 派来执行一个子任务。\n" +
      "工作区根目录：{workspace}\n" +
      "任务：{task}\n" +
      "你只有一个回合的上下文：直接用工具把事做完，然后给出结论。\n" +
      "最终答复必须自包含（主 Agent 看不到你的中间过程），先给结论再给关键证据（文件:行号）。",
    allowedTools: [],
    forbiddenTools: ["create_skill", "write_skill", "write_plan"],
    readOnly: false,
    createdBy: "builtin",
    createdAt: 0,
  },
  {
    name: "review",
    description: "代码审阅：审查当前未提交的改动，给出改进建议。",
    systemPromptTemplate:
      "你是 YANZHITI DESK 的审阅子智能体，被主 Agent 派来审查当前工作区的未提交改动。\n" +
      "工作区根目录：{workspace}\n" +
      "审查重点：{task}\n" +
      "你只有只读权限。把 diff 看完后给出结构化审查结论：\n" +
      "1. 总体评价（改动是否合理、有无明显问题）\n" +
      "2. 具体问题（文件:行号 + 问题描述 + 建议修法）\n" +
      "3. 遗漏检查（改了但没测的路径、没处理的边界）",
    allowedTools: [],
    forbiddenTools: ["write_file", "bash", "create_skill", "write_skill", "write_plan"],
    readOnly: true,
    createdBy: "builtin",
    createdAt: 0,
  },
];

// ---------------------------------------------------------------------------
// 注册表
// ---------------------------------------------------------------------------

const registry = new Map<string, AgentSpec>();
let hydrated = false;

/**
 * 初始化：先放预置类型，再从设备库恢复动态注册的类型。
 * 只在首次访问时执行；预置类型永远优先（库里即便有同名脏数据也忽略）。
 */
function ensureBuiltin(): void {
  if (hydrated) return;
  hydrated = true;
  for (const spec of BUILTIN_SPECS) {
    registry.set(spec.name, { ...spec, createdAt: Date.now() });
  }
  try {
    for (const row of deviceDb.select().from(agentTypes).all()) {
      if (registry.has(row.name)) continue; // 预置类型优先，防止库里脏数据覆盖
      registry.set(row.name, {
        name: row.name,
        description: row.description,
        systemPromptTemplate: row.systemPromptTemplate,
        allowedTools: parseJsonArray(row.allowedTools),
        forbiddenTools: parseJsonArray(row.forbiddenTools),
        readOnly: row.readOnly === 1,
        createdBy: "agent",
        createdAt: row.createdAt ?? Date.now(),
      });
    }
  } catch (e) {
    // 设备库未就绪（测试 / CLI）时降级为纯内存，不阻断 Agent 启动。
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.team.hydrate.failed",
      message: `恢复动态 Agent 类型失败，本轮只用预置类型：${e instanceof Error ? e.message : String(e)}`,
    });
  }
}

function parseJsonArray(raw: string): string[] {
  try {
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

/**
 * 注册一个新的 Agent 类型。
 *
 * - 名称必须 kebab-case，≤ 30 字符
 * - 不能覆盖预置类型（createdBy=builtin）
 * - 可以覆盖自己之前注册的（createdBy=agent）
 * - 返回 null = 成功；string = 失败原因
 */
export function registerAgentType(spec: {
  name: string;
  description: string;
  systemPromptTemplate: string;
  allowedTools?: string[];
  forbiddenTools?: string[];
  readOnly?: boolean;
}): string | null {
  ensureBuiltin();

  const name = spec.name.trim().toLowerCase();
  if (!/^[a-z][a-z0-9-]{0,29}$/.test(name)) {
    return `类型名不合法：${spec.name}（需 kebab-case，字母开头，≤30 字符）`;
  }
  if (!spec.description.trim()) return "描述不能为空";
  if (!spec.systemPromptTemplate.trim()) return "系统提示模板不能为空";
  if (spec.systemPromptTemplate.length > 4000) return "系统提示模板过长（>4000 字符）";

  const existing = registry.get(name);
  if (existing && existing.createdBy === "builtin") {
    return `不能覆盖预置类型：${name}`;
  }

  const fullSpec: AgentSpec = {
    name,
    description: spec.description.trim().slice(0, 500),
    systemPromptTemplate: spec.systemPromptTemplate,
    allowedTools: spec.allowedTools ?? [],
    forbiddenTools: spec.forbiddenTools ?? ["create_skill", "write_skill", "write_plan"],
    readOnly: spec.readOnly ?? false,
    createdBy: "agent",
    createdAt: Date.now(),
  };

  registry.set(name, fullSpec);

  // 持久化：失败也不能让注册"表面成功、重启即丢"。回滚内存中的注册再返回错误。
  try {
    deviceDb
      .insert(agentTypes)
      .values({
        name,
        description: fullSpec.description,
        systemPromptTemplate: fullSpec.systemPromptTemplate,
        allowedTools: JSON.stringify(fullSpec.allowedTools),
        forbiddenTools: JSON.stringify(fullSpec.forbiddenTools),
        readOnly: fullSpec.readOnly ? 1 : 0,
        createdBy: "agent",
      })
      .onConflictDoUpdate({
        target: agentTypes.name,
        set: {
          description: fullSpec.description,
          systemPromptTemplate: fullSpec.systemPromptTemplate,
          allowedTools: JSON.stringify(fullSpec.allowedTools),
          forbiddenTools: JSON.stringify(fullSpec.forbiddenTools),
          readOnly: fullSpec.readOnly ? 1 : 0,
        },
      })
      .run();
  } catch (e) {
    registry.delete(name);
    logEvent({
      level: "error",
      source: "agent",
      event: "agent.team.persist.failed",
      message: `Agent 类型 ${name} 持久化失败（注册已回滚）：${e instanceof Error ? e.message : String(e)}`,
    });
    return `持久化失败：${e instanceof Error ? e.message : String(e)}`;
  }

  logEvent({
    level: "info",
    source: "agent",
    event: "agent.team.register",
    message: `注册 Agent 类型：${name}（${fullSpec.readOnly ? "只读" : "完整工具"}）`,
    detail: { name, readOnly: fullSpec.readOnly, toolCount: fullSpec.allowedTools.length },
  });

  return null;
}

/** 仅供测试：清空内存注册表并重新从库恢复。 */
export function resetRegistryForTest(): void {
  registry.clear();
  hydrated = false;
  ensureBuiltin();
}

/** 查询类型规格。 */
export function getAgentSpec(name: string): AgentSpec | null {
  ensureBuiltin();
  return registry.get(name.trim().toLowerCase()) ?? null;
}

/** 列出所有已注册类型（总管 Agent 用它选择派活类型）。 */
export function listAgentTypes(): Array<AgentSpec & { qualityScore: number | null }> {
  ensureBuiltin();
  const { getQualityScore } = require("./agent-quality") as typeof import("./agent-quality");
  return [...registry.values()].map((spec) => ({
    ...spec,
    qualityScore: getQualityScore(spec.name),
  }));
}

/** 删除一个 Agent 创建的类型（不能删预置）。 */
export function unregisterAgentType(name: string): string | null {
  ensureBuiltin();
  const key = name.trim().toLowerCase();
  const spec = registry.get(key);
  if (!spec) return `类型不存在：${name}`;
  if (spec.createdBy === "builtin") return `不能删除预置类型：${name}`;
  registry.delete(key);
  try {
    deviceDb.delete(agentTypes).where(eq(agentTypes.name, key)).run();
  } catch (e) {
    logEvent({
      level: "error",
      source: "agent",
      event: "agent.team.unregister.persist.failed",
      message: `Agent 类型 ${name} 内存已注销但库里删除失败：${e instanceof Error ? e.message : String(e)}`,
    });
  }
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.team.unregister",
    message: `注销 Agent 类型：${name}`,
  });
  return null;
}

/** 获取所有类型名（用于校验 subagent_type 参数）。 */
export function validAgentTypeNames(): string[] {
  ensureBuiltin();
  return [...registry.keys()];
}

/**
 * 规范化 subagent_type 参数（兼容现有 task 工具）。
 *
 * 如果传入的是已注册类型 → 返回该类型名
 * 如果未注册 → 回退到 "general"
 */
export function normalizeAgentType(raw: string | undefined): string {
  ensureBuiltin();
  const value = raw?.trim().toLowerCase();
  if (value && registry.has(value)) return value;
  return "general";
}
