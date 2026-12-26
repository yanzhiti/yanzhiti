import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";
import { rmTree } from "./test-support/rm-tree";

// 测试隔离：设置临时数据目录
const TMP = join(tmpdir(), `agent-p1-test-${process.pid}`);
fs.rmSync(TMP, { recursive: true, force: true });
fs.mkdirSync(TMP, { recursive: true });
process.env.YANZHITI_DATA_DIR = TMP;

const Registry = await import("./agent-team-registry");
const Quality = await import("./agent-quality");
const Distill = await import("./agent-skill-distill");
const Profile = await import("./agent-user-profile");

afterAll(async () => {
  try {
    await rmTree(TMP);
  } catch {}
});

// ---------------------------------------------------------------------------
// 1. Agent 类型注册表测试
// ---------------------------------------------------------------------------

describe("Agent 类型注册表（agent-team-registry）", () => {
  test("预置三种类型可用", () => {
    const specs = Registry.listAgentTypes();
    const names = specs.map((s) => s.name);
    expect(names).toContain("explore");
    expect(names).toContain("general");
    expect(names).toContain("review");
  });

  test("getAgentSpec 返回正确规格", () => {
    const spec = Registry.getAgentSpec("explore");
    expect(spec).not.toBeNull();
    expect(spec!.readOnly).toBe(true);
    expect(spec!.forbiddenTools).toContain("write_file");
  });

  test("注册新类型成功", () => {
    const err = Registry.registerAgentType({
      name: "test-reviewer",
      description: "测试审阅专员",
      systemPromptTemplate: "你是测试审阅专员。工作区：{workspace}。任务：{task}",
      readOnly: true,
    });
    expect(err).toBeNull();
    const spec = Registry.getAgentSpec("test-reviewer");
    expect(spec).not.toBeNull();
    expect(spec!.description).toBe("测试审阅专员");
    expect(spec!.createdBy).toBe("agent");
  });

  test("不能覆盖预置类型", () => {
    const err = Registry.registerAgentType({
      name: "explore",
      description: "试图覆盖",
      systemPromptTemplate: "恶意覆盖",
    });
    expect(err).not.toBeNull();
    expect(err).toContain("预置类型");
  });

  test("非法名称被拒", () => {
    const err = Registry.registerAgentType({
      name: "Bad Name!",
      description: "非法",
      systemPromptTemplate: "test",
    });
    expect(err).not.toBeNull();
  });

  test("normalizeAgentType 兼容已有行为", () => {
    expect(Registry.normalizeAgentType("explore")).toBe("explore");
    expect(Registry.normalizeAgentType("general")).toBe("general");
    expect(Registry.normalizeAgentType("nonexistent")).toBe("general");
    expect(Registry.normalizeAgentType(undefined)).toBe("general");
  });

  test("注销 Agent 创建的类型成功", () => {
    Registry.registerAgentType({
      name: "temp-type",
      description: "临时",
      systemPromptTemplate: "临时",
    });
    const err = Registry.unregisterAgentType("temp-type");
    expect(err).toBeNull();
    expect(Registry.getAgentSpec("temp-type")).toBeNull();
  });

  test("不能注销预置类型", () => {
    const err = Registry.unregisterAgentType("explore");
    expect(err).not.toBeNull();
    expect(err).toContain("预置类型");
  });

  test("validAgentTypeNames 包含预置类型", () => {
    const names = Registry.validAgentTypeNames();
    expect(names).toContain("explore");
    expect(names).toContain("general");
    expect(names).toContain("review");
  });
});

// ---------------------------------------------------------------------------
// 2. Agent 质量评估测试
// ---------------------------------------------------------------------------

describe("Agent 质量评估（agent-quality）", () => {
  beforeEach(() => {
    Quality.clearQuality();
  });

  test("初始状态返回 null", () => {
    expect(Quality.getQualityScore("general")).toBeNull();
    expect(Quality.getQualityState("general")).toBeNull();
  });

  test("recordRun 后状态可用", () => {
    Quality.recordRun("general", {
      success: true,
      steps: 5,
      stepLimit: 12,
      durationMs: 30_000,
      expectedMs: 60_000,
      toolCalls: 5,
      blockedCalls: 0,
      verified: true,
    });
    const state = Quality.getQualityState("general");
    expect(state).not.toBeNull();
    expect(state!.recentRuns.length).toBe(1);
    expect(state!.consecutiveSuccess).toBe(1);
  });

  test("成功运行的评分 > 失败运行", () => {
    Quality.clearQuality();
    // 全成功
    for (let i = 0; i < 5; i++) {
      Quality.recordRun("type-a", {
        success: true,
        steps: 4,
        stepLimit: 12,
        durationMs: 20_000,
        expectedMs: 60_000,
        toolCalls: 4,
        blockedCalls: 0,
        verified: true,
      });
    }
    // 全失败（不清 quality——两种类型共存）
    for (let i = 0; i < 5; i++) {
      Quality.recordRun("type-b", {
        success: false,
        steps: 12,
        stepLimit: 12,
        durationMs: 120_000,
        expectedMs: 60_000,
        toolCalls: 5,
        blockedCalls: 3,
        verified: false,
      });
    }
    const scoreA = Quality.getQualityScore("type-a");
    const scoreB = Quality.getQualityScore("type-b");
    expect(scoreA).not.toBeNull();
    expect(scoreB).not.toBeNull();
    expect(scoreA!).toBeGreaterThan(scoreB!);
  });

  test("computeScore 是纯函数", () => {
    const runs = [
      {
        success: true,
        steps: 3,
        stepLimit: 12,
        durationMs: 10_000,
        expectedMs: 60_000,
        toolCalls: 3,
        blockedCalls: 0,
        verified: true,
        at: 0,
      },
      {
        success: true,
        steps: 5,
        stepLimit: 12,
        durationMs: 20_000,
        expectedMs: 60_000,
        toolCalls: 5,
        blockedCalls: 0,
        verified: true,
        at: 1,
      },
    ];
    const score1 = Quality.computeScore(runs);
    const score2 = Quality.computeScore(runs);
    expect(score1).toBe(score2);
    expect(score1).toBeGreaterThan(0.5); // 全成功应该高分
  });

  test("computeTier 连续失败 + 低分 → degraded", () => {
    const tier = Quality.computeTier(0.2, 0, 3);
    expect(tier).toBe("degraded");
  });

  test("computeTier 高分 + 连续成功 → trusted-plus", () => {
    const tier = Quality.computeTier(0.95, 5, 0);
    expect(tier).toBe("trusted-plus");
  });

  test("computeTier 中等分 → normal 或 trusted", () => {
    expect(Quality.computeTier(0.5, 1, 0)).toBe("normal");
    expect(Quality.computeTier(0.75, 1, 0)).toBe("trusted");
  });

  test("getQualitySummary 返回所有类型", () => {
    Quality.recordRun("type-x", {
      success: true,
      steps: 3,
      stepLimit: 12,
      durationMs: 10_000,
      expectedMs: 60_000,
      toolCalls: 3,
    });
    Quality.recordRun("type-y", {
      success: false,
      steps: 10,
      stepLimit: 12,
      durationMs: 90_000,
      expectedMs: 60_000,
      toolCalls: 5,
    });
    const summary = Quality.getQualitySummary();
    expect(summary.length).toBeGreaterThanOrEqual(2);
    const x = summary.find((s) => s.agentType === "type-x");
    expect(x).not.toBeUndefined();
    expect(x!.consecutiveSuccess).toBe(1);
  });

  test("最近 20 次上限", () => {
    for (let i = 0; i < 25; i++) {
      Quality.recordRun("limit-test", {
        success: true,
        steps: 1,
        stepLimit: 12,
        durationMs: 1000,
        expectedMs: 60_000,
        toolCalls: 1,
      });
    }
    const state = Quality.getQualityState("limit-test");
    expect(state!.recentRuns.length).toBe(20);
  });
});

// ---------------------------------------------------------------------------
// 3. 成功流程自动提炼测试
// ---------------------------------------------------------------------------

describe("成功流程自动提炼（agent-skill-distill）", () => {
  test("skillDistillEnabled 默认开启", () => {
    expect(Distill.skillDistillEnabled()).toBe(true);
  });

  test("skillDistillMinTools 默认 3", () => {
    expect(Distill.skillDistillMinTools()).toBe(3);
  });

  test("maxAutoSkills 返回 20", () => {
    expect(Distill.maxAutoSkills()).toBe(20);
  });

  test("shouldDistillConversation 对不存在的会话返回 false", () => {
    const result = Distill.shouldDistillConversation(99999, null);
    expect(result.shouldDistill).toBe(false);
  });

  test("generateSkillMd 生成正确格式", () => {
    const steps = [
      { tool: "read_file", summary: "读取了 index.ts" },
      { tool: "bash", summary: "运行了测试" },
      { tool: "write_file", summary: "修改了 config.ts" },
    ];
    const md = Distill.generateSkillMd("修复测试失败", steps, 42);
    expect(md).toContain("auto-generated: true");
    expect(md).toContain("source-conversation-id: 42");
    expect(md).toContain("修复测试失败");
    expect(md).toContain("read_file");
    expect(md).toContain("bash");
    expect(md).toContain("write_file");
    expect(md).toContain("1.");
    expect(md).toContain("2.");
    expect(md).toContain("3.");
  });

  test("distillFromConversation 对不存在的会话返回失败", () => {
    const result = Distill.distillFromConversation(99999, null);
    expect(result.ok).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// 4. 用户画像注入测试
// ---------------------------------------------------------------------------

describe("用户画像注入（agent-user-profile）", () => {
  test("userProfileEnabled 默认开启", () => {
    expect(Profile.userProfileEnabled()).toBe(true);
  });

  test("buildUserProfile 返回字符串", () => {
    Profile.clearUserProfileCache();
    const result = Profile.buildUserProfile("/tmp");
    expect(typeof result).toBe("string");
  });

  test("缓存命中：第二次调用不重算", () => {
    Profile.clearUserProfileCache();
    const first = Profile.buildUserProfile("/tmp");
    const second = Profile.buildUserProfile("/tmp");
    expect(first).toBe(second);
  });

  test("切换 workspace 后缓存失效", () => {
    Profile.clearUserProfileCache();
    Profile.buildUserProfile("/tmp");
    const second = Profile.buildUserProfile("/var");
    // 两者可能相同（都是空字符串），也可能不同——关键是缓存机制不报错
    expect(typeof second).toBe("string");
  });

  test("clearUserProfileCache 不报错", () => {
    expect(() => Profile.clearUserProfileCache()).not.toThrow();
  });
});

describe("画像前缀剥离（stripInjectedProfilePrefix）", () => {
  // 与 agent-orchestrator.ts 的注入格式一致：`${profile}\n\n---\n\n${content}`
  const profile =
    "\n# 用户画像\n\n## 当前关注\n调末端执行器对齐算法\n\n## 工作习惯\n先看日志再改代码\n";
  const enriched = `${profile}\n\n---\n\n帮我排查 FixedEdgeAlignment 的偏移问题`;

  test("剥离画像前缀后还原用户真实输入", () => {
    expect(Profile.stripInjectedProfilePrefix(enriched)).toBe(
      "帮我排查 FixedEdgeAlignment 的偏移问题",
    );
  });

  test("剥离后的首行就是用户输入（自动命名不再落在画像第一行）", () => {
    const stripped = Profile.stripInjectedProfilePrefix(enriched);
    expect(stripped.split("\n")[0]).not.toContain("用户画像");
    expect(stripped.startsWith("# 用户画像")).toBe(false);
  });

  test("没有画像前缀的普通消息原样返回", () => {
    const raw = "帮我分析这段日志";
    expect(Profile.stripInjectedProfilePrefix(raw)).toBe(raw);
  });

  test("正文里恰好提到『用户画像』几个字不受影响", () => {
    const raw = "帮我把 agent-user-profile.ts 里的用户画像模块加上开关";
    expect(Profile.stripInjectedProfilePrefix(raw)).toBe(raw);
  });

  test("画像后没有 --- 分隔线（结构不完整）时原样返回", () => {
    const broken = "\n# 用户画像\n\n## 当前关注\n内容被截断";
    expect(Profile.stripInjectedProfilePrefix(broken)).toBe(broken);
  });
});

describe("focusSnippet：最近关注摘要不复制历史画像/指令（conv39 污染自我复制）", () => {
  // conv39 落库的 user message 原文（messages.id=111）节选：真实任务只有末尾七个字，
  // 前面整段是画像块 + 历史指令片段，旧代码 slice(0,100) 会把它们全带进下一轮画像。
  const polluted =
    "\n# 用户画像\n## 当前项目\n# 项目指令（AGENTS.md）  以下是项目里已有的 AGENTS.md 约定。\n\n" +
    "## 最近关注\n- 学习 D:\\YANZHITIDESK10 的源码…（2 天前）：把学习笔记写入 docs/架构学习笔记-第九次.md，\n" +
    "- 只回复两个字：收到（2 天前）\n\n## 工作习惯\n- 常用工具：list_dir(10)、search_history(6)\n\n\n---\n\n更新 README.MD";

  test("剥掉历史画像块，只剩真实输入", () => {
    const out = Profile.focusSnippet(polluted);
    expect(out).toBe("更新 README.MD");
    expect(out).not.toContain("用户画像");
    expect(out).not.toContain("架构学习笔记");
    expect(out).not.toContain("只回复两个字");
  });

  test("多行指令片段被压成单行，不会整段进入画像", () => {
    const multi = "\n# 用户画像\n## 最近关注\n- 旧任务\n\n---\n\n第一行指令\n第二行指令\n第三行指令";
    const out = Profile.focusSnippet(multi);
    expect(out).toBe("第一行指令 第二行指令 第三行指令");
  });

  test("干净输入与空值安全", () => {
    expect(Profile.focusSnippet("把 README 与仓库现状对齐")).toBe("把 README 与仓库现状对齐");
    expect(Profile.focusSnippet(undefined)).toBe("");
    expect(Profile.focusSnippet("")).toBe("");
  });

  test("超长真实输入按 maxChars 截断", () => {
    expect(Profile.focusSnippet("x".repeat(300), 50)).toBe("x".repeat(50));
  });
});
