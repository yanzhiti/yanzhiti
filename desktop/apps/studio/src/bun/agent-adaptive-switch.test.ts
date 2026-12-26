import { describe, expect, test, afterEach } from "bun:test";
import { like } from "drizzle-orm";

import { db } from "./db";
import { agentTrajectories } from "./db/schema";
import { detectToolIntent, recentFallbackPairs, fallbackPairsSince } from "./agent-adaptive-switch";

/**
 * chat 模式升级建议的规则式意图检测。
 *
 * 重点测两组语义：
 * 1. 命中 —— 用户在 chat 模式里说了"智能体的活儿"（跑命令 / 操作文件 /
 *    工程构建 / 自动化），提示条必须出现；
 * 2. 防误报 —— 纯聊天（问概念 / 闲聊）不该弹建议条，否则用户会觉得烦。
 *
 * 冷却逻辑用独立的 conversationId 隔离：模块级 Map 跨用例残留，
 * 每个用例用不同的会话号就不会互相污染。
 */
describe("detectToolIntent", () => {
  describe("tools 意图命中", () => {
    const toolsCases = [
      // 旧规则：请求句式 + 动词
      "帮我下载那个安装包",
      "能不能截图给我看看",
      // 直白祈使句（无"帮我"前缀）
      "运行测试脚本看看结果",
      "执行下面的命令：rm -rf build",
      "跑一下构建确认没挂",
      // 命令行本体
      "npm install express",
      "git push 到远端",
      "pip install requests",
      "在终端里查看日志",
      "打开命令行执行",
      // 文件系统操作
      "把这个文件删了",
      "将那个文件夹移动到桌面",
      "新建一个文件夹叫 dist",
      "删除这个目录",
      // 工程动作
      "重新编译项目",
      "部署到测试服务器",
      "构建一下这个应用",
      // 自动化任务
      "帮我设置一个定时任务",
      "这些图片批量重命名",
      "写个自动化的脚本处理",
    ];

    for (const [i, text] of toolsCases.entries()) {
      test(`tools: "${text}"`, () => {
        expect(detectToolIntent(text, 91_000 + i)).toBe("tools");
      });
    }
  });

  describe("kb_search 意图命中", () => {
    test("kb: 查自己的笔记", () => {
      expect(detectToolIntent("查一下我的笔记里有没有这条", 90_100)).toBe("kb_search");
    });

    test("kb: 提到知识库本体", () => {
      expect(detectToolIntent("知识库里存了什么", 90_101)).toBe("kb_search");
    });

    test("kb 优先于 tools：检索与工具并存时按 kb 报", () => {
      expect(detectToolIntent("根据我的笔记帮我整理一份文档", 90_102)).toBe("kb_search");
    });
  });

  describe("纯聊天不触发（防误报）", () => {
    const chatCases = [
      "你好",
      "给我讲个笑话",
      "Python 的 GIL 是什么",
      "跑得快是不是一种能力", // "跑"无对象词，不该命中
      "帮我想一个队名", // "帮我"后无工具动词
      "解释一下这段代码的意思",
      "用一句话总结这篇论文的观点",
    ];

    for (const [i, text] of chatCases.entries()) {
      test(`null: "${text}"`, () => {
        expect(detectToolIntent(text, 92_000 + i)).toBeNull();
      });
    }
  });

  describe("冷却", () => {
    test("同一会话 120 秒内第二次检测返回 null", () => {
      expect(detectToolIntent("运行测试脚本", 90_300)).toBe("tools");
      expect(detectToolIntent("npm install lodash", 90_300)).toBeNull();
    });

    test("不同会话不受彼此冷却影响", () => {
      expect(detectToolIntent("运行测试脚本", 90_301)).toBe("tools");
      expect(detectToolIntent("npm install lodash", 90_302)).toBe("tools");
    });
  });

  describe("边界", () => {
    test("空字符串返回 null", () => {
      expect(detectToolIntent("", 90_400)).toBeNull();
    });

    test("纯空白返回 null", () => {
      expect(detectToolIntent("   ", 90_401)).toBeNull();
    });

    test("不传 conversationId 时命中但不记冷却", () => {
      expect(detectToolIntent("运行测试脚本")).toBe("tools");
      expect(detectToolIntent("运行测试脚本")).toBe("tools");
    });
  });
});

/** 插入一条轨迹（steps 传数组自动 JSON 序列化，传字符串原样写入用于模拟坏数据）。
 * 兜底对测试共用：pairId 用 fbtest_ 前缀，方便 afterEach 按前缀清理。 */
function insertTrajectory(input: {
  pairId: string;
  role: "local_fail" | "cloud_success";
  steps: string[] | string;
  ok?: number;
  error?: string | null;
  intent?: string;
  createdAt: number;
}): void {
  db.insert(agentTrajectories)
    .values({
      intent: input.intent ?? "测试意图",
      steps: typeof input.steps === "string" ? input.steps : JSON.stringify(input.steps),
      ok: input.ok ?? 1,
      error: input.error ?? null,
      fallbackPairId: input.pairId,
      fallbackRole: input.role,
      createdAt: input.createdAt,
    })
    .run();
}

/**
 * recentFallbackPairs 必须返回**完整配对**的兜底数据。
 *
 * 这里守的是一条真实踩过的坑：旧实现只查 cloud_success 侧，localSteps 恒为空，
 * 调用方 analyzeGap([], cloudSteps) 把所有云端步骤误判为"本地缺失"——
 * 策略生成吃到的是假证据（差异分析全失真）。修复后委托
 * exportFallbackTrainingPairs 做真实关联查询 + 差异分析 + 脱敏，
 * 本组用例钉住：两侧步骤都在、敏感信息被清、单侧缺失能降级、坏 JSON 不抛。
 */
describe("recentFallbackPairs（兜底对完整配对）", () => {
  // bun test 同进程共享 db 单例：本组用例插入的兜底对如果残留，
  // 会污染下游依赖"轨迹表为空"的用例（如 agent-distill-cascade 的
  // "无数据时返回空结果"）。用例结束后按专用前缀清理，只带走自己的数据。
  afterEach(() => {
    db.delete(agentTrajectories).where(like(agentTrajectories.fallbackPairId, "fbtest_%")).run();
  });

  test("完整配对：返回两侧步骤与真实差异分析", () => {
    const now = Date.now();
    const pairId = `fbtest_full_${now}`;
    insertTrajectory({
      pairId,
      role: "local_fail",
      steps: ["read_file", "edit_file"],
      ok: 0,
      error: "edit_file 调用失败",
      createdAt: now,
    });
    insertTrajectory({
      pairId,
      role: "cloud_success",
      steps: ["read_file", "run_bash", "write_file"],
      createdAt: now + 1,
    });

    const row = recentFallbackPairs(100).find((p) => p.pairId === pairId);
    expect(row).toBeDefined();
    expect(row!.localSteps).toEqual(["read_file", "edit_file"]);
    expect(row!.cloudSteps).toEqual(["read_file", "run_bash", "write_file"]);
    expect(row!.localError).toContain("edit_file 调用失败");
    // 真实差异：云端多了 run_bash/write_file，本地多了 edit_file ——
    // 旧实现（空本地侧）这里只会报"云端额外步骤"，且会把 edit_file 也误报进去。
    expect(row!.gapAnalysis).toContain("云端额外步骤: run_bash, write_file");
    expect(row!.gapAnalysis).toContain("本地多余步骤: edit_file");
  });

  test("localError 中的凭据被脱敏", () => {
    const now = Date.now();
    const pairId = `fbtest_sanitize_${now}`;
    insertTrajectory({
      pairId,
      role: "local_fail",
      steps: ["run_bash"],
      ok: 0,
      error: "auth failed: api_key = sk-secret123",
      createdAt: now + 10,
    });
    insertTrajectory({ pairId, role: "cloud_success", steps: ["run_bash"], createdAt: now + 11 });

    const row = recentFallbackPairs(100).find((p) => p.pairId === pairId);
    expect(row).toBeDefined();
    expect(row!.localError).not.toContain("sk-secret123");
    expect(row!.localError).toContain("[REDACTED_CREDENTIAL]");
  });

  test("local 侧缺失时降级：云端步骤全部视为缺失，不抛", () => {
    const now = Date.now();
    const pairId = `fbtest_onemissing_${now}`;
    insertTrajectory({ pairId, role: "cloud_success", steps: ["read_file"], createdAt: now + 20 });

    const row = recentFallbackPairs(100).find((p) => p.pairId === pairId);
    expect(row).toBeDefined();
    expect(row!.localSteps).toEqual([]);
    expect(row!.localError).toBe("");
    expect(row!.gapAnalysis).toContain("云端额外步骤: read_file");
  });

  test("steps JSON 损坏时解析为空数组，不抛", () => {
    const now = Date.now();
    const pairId = `fbtest_badjson_${now}`;
    insertTrajectory({
      pairId,
      role: "local_fail",
      steps: "not-json{",
      ok: 0,
      createdAt: now + 30,
    });
    insertTrajectory({ pairId, role: "cloud_success", steps: "also-bad[", createdAt: now + 31 });

    const row = recentFallbackPairs(100).find((p) => p.pairId === pairId);
    expect(row).toBeDefined();
    expect(row!.localSteps).toEqual([]);
    expect(row!.cloudSteps).toEqual([]);
    expect(row!.gapAnalysis).toContain("步骤序列相同");
  });
});

/**
 * fallbackPairsSince 是进化侧（behavior_contrast 策略）的消费判据：
 * 按时间水位过滤新增兜底对，与 distill 的训练导出标记完全独立。
 * 守住的语义：水位之后的对必须被数到，水位之前的必须被排除。
 */
describe("fallbackPairsSince（新增兜底对水位计数）", () => {
  afterEach(() => {
    db.delete(agentTrajectories).where(like(agentTrajectories.fallbackPairId, "fbtest_%")).run();
  });

  test("水位之后的对被计数，之前的被排除", () => {
    const now = Date.now();
    insertTrajectory({
      pairId: `fbtest_since_a_${now}`,
      role: "local_fail",
      steps: ["a"],
      ok: 0,
      createdAt: now,
    });
    insertTrajectory({
      pairId: `fbtest_since_a_${now}`,
      role: "cloud_success",
      steps: ["b"],
      createdAt: now,
    });
    insertTrajectory({
      pairId: `fbtest_since_b_${now}`,
      role: "local_fail",
      steps: ["c"],
      ok: 0,
      createdAt: now + 100,
    });
    insertTrajectory({
      pairId: `fbtest_since_b_${now}`,
      role: "cloud_success",
      steps: ["d"],
      createdAt: now + 100,
    });

    expect(fallbackPairsSince(0)).toBeGreaterThanOrEqual(2);
    expect(fallbackPairsSince(now + 50)).toBe(1);
    // 水位推到最后一批对之后：无新增
    expect(fallbackPairsSince(now + 101)).toBe(0);
  });
});
