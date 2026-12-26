/**
 * 真实命令录制 → 归纳全链路测试。
 *
 * 不再构造数据：真实 spawn 命令（bun --version 等），
 * 捕获真实输出/退出码/耗时，走完整 录制→执行→归纳→复核 入库。
 */
import { describe, test, expect, beforeAll, afterAll } from "bun:test";
import { executeCommandStep } from "./work2skill/recorder/command-runner";
import { createRecording, createStep } from "./work2skill/recorder/terminal-history";
import { buildEvidenceIndex, formatEvidenceForPrompt } from "./work2skill/recorder/evidence-index";
import { induceSkill } from "./work2skill/induction/induce";
import { approveDraft } from "./work2skill/review/pending";
import { updateSettings, getSetting } from "./db/settings";
import { existsSync, readFileSync } from "fs";
import { join } from "path";
import { useIsolatedCentralRepo } from "./test-support/isolated-central-repo";

/** 隔离用的中央技能库目录（测试产物只能落在这里）。 */
const isolatedRepo = useIsolatedCentralRepo();

const MOCK_PORT = 19852;
let mockServer: ReturnType<typeof Bun.serve>;
const previousUrl = getSetting("GATEWAY_URL");

/**
 * 拿当前运行的 bun 可执行文件绝对路径当「真实外部命令」。
 * 不写裸 `bun --version`：命令走 `cmd /c`，依赖 PATH 里有 bun ——
 * dev 机器（bun 装在 ~/.bun/bin 但没进 PATH）会直接把测试打红，
 * 而这里要验的是「真实 spawn + 捕获输出」，不是机器的 PATH 配置。
 * 不加引号：Bun.spawn 在 Windows 会把 argv 里的 `"` 按 C 运行时规则转义成
 * `\"`，cmd 不认（报 not recognized）；bun.exe 的安装路径不含空格，裸路径可用。
 */
const BUN_VERSION_CMD = `${process.execPath} --version`;

beforeAll(() => {
  mockServer = Bun.serve({
    port: MOCK_PORT,
    hostname: "127.0.0.1",
    fetch(req) {
      const url = new URL(req.url);
      if (url.pathname === "/v1/chat/completions" && req.method === "POST") {
        // 把请求里的证据回显进技能内容，验证真实输出进入了提示词
        return req.json().then((body: any) => {
          const userContent = body.messages?.find((m: any) => m.role === "user")?.content ?? "";
          const sawBunVersion = userContent.includes("Bun v") || userContent.includes("bun");
          return Response.json({
            model: body.model ?? "mock-model",
            choices: [
              {
                index: 0,
                message: {
                  role: "assistant",
                  content: `# 技能：真实命令验证\n\n## 证据回显\n- 收到真实命令证据: ${sawBunVersion}\n\n## 步骤\n1. \`bun --version\`\n2. \`echo ok\`\n\n## 完成检查\n- 版本号输出以 Bun 开头\n`,
                },
                finish_reason: "stop",
              },
            ],
            usage: { prompt_tokens: 20, completion_tokens: 10 },
          });
        });
      }
      return Response.json({ ok: true });
    },
  });
  updateSettings({ GATEWAY_URL: `http://127.0.0.1:${MOCK_PORT}` });
});

afterAll(() => {
  mockServer.stop();
  if (previousUrl) updateSettings({ GATEWAY_URL: previousUrl });
});

describe("真实命令录制 → 归纳全链路", () => {
  test("真实执行命令并捕获输出/退出码/耗时", async () => {
    const step = await executeCommandStep(BUN_VERSION_CMD);
    expect(step.command).toBe(BUN_VERSION_CMD);
    expect(step.output).toMatch(/1\.\d+\.\d+/);
    expect(step.exitCode).toBe(0);
    expect(step.duration).toBeGreaterThanOrEqual(0);
    expect(step.timestamp).toBeLessThanOrEqual(Date.now());
  });

  test("失败命令捕获非零退出码", async () => {
    const step = await executeCommandStep("exit 3");
    expect(step.exitCode).toBe(3);
  });

  test("空命令被拒绝", async () => {
    try {
      await executeCommandStep("   ");
      expect.unreachable();
    } catch (e) {
      expect(e instanceof Error).toBe(true);
    }
  });

  test("真实步骤录制 → 证据索引 → 归纳 → 批准入库", async () => {
    // 1. 真实执行三步操作
    const steps = [
      await executeCommandStep(BUN_VERSION_CMD),
      await executeCommandStep("echo hello-from-real-exec"),
      await executeCommandStep("exit 0"),
    ];
    expect(steps[1]!.output).toContain("hello-from-real-exec");

    // 2. 保存录制
    const id = `real-e2e-${Date.now().toString(36)}`;
    const recording = createRecording(id, "真实命令验证流程", steps, Date.now() - 10_000);
    expect(recording.steps.length).toBe(3);

    // 3. 证据索引带真实输出
    const evidence = buildEvidenceIndex(steps);
    expect(evidence.totalSteps).toBe(3);
    const promptText = formatEvidenceForPrompt(evidence);
    expect(promptText).toContain("--version");
    expect(promptText).toContain("hello-from-real-exec");

    // 4. 归纳（真调 mock 网关，证据进入提示词）
    const draft = await induceSkill(recording, "mock-skill-model");
    expect(draft.content).toContain("真实命令验证");
    expect(draft.content).toContain("收到真实命令证据: true");

    // 5. 批准入库，SKILL.md 真实落盘
    const approved = approveDraft(draft.id, "real-command-induce-e2e", undefined);
    expect(approved.ok).toBe(true);
    const skillPath = join(isolatedRepo, "real-command-induce-e2e", "SKILL.md");
    expect(existsSync(skillPath)).toBe(true);
    expect(readFileSync(skillPath, "utf8")).toContain("真实命令验证");
  });

  test("createStep 手动补录路径仍可用", () => {
    const step = createStep("git status", "nothing to commit", Date.now(), 50, 0);
    expect(step.command).toBe("git status");
    expect(step.exitCode).toBe(0);
  });
});
