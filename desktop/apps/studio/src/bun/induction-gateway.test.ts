/**
 * 归纳全链路测试（带 mock 网关）。
 *
 * 03 的真实网关深度耦合其桌面应用无法独立启动；
 * 这里起一个接口形状一致的临时 mock（OpenAI 兼容），
 * 验证 induceSkill → 草稿入库 → approveDraft 全链路。
 */
import { describe, test, expect, beforeAll, afterAll } from "bun:test";
import { chatCompletion } from "./gateway-client";
import { induceSkill, listPendingDrafts } from "./work2skill/induction/induce";
import { approveDraft } from "./work2skill/review/pending";
import { createRecording } from "./work2skill/recorder/terminal-history";
import { updateSettings, getSetting } from "./db/settings";
import { existsSync } from "fs";
import { join } from "path";
import { useIsolatedCentralRepo } from "./test-support/isolated-central-repo";

/** 隔离用的中央技能库目录（测试产物只能落在这里）。 */
const isolatedRepo = useIsolatedCentralRepo();

const MOCK_PORT = 19850;
const MOCK_URL = `http://127.0.0.1:${MOCK_PORT}`;
let mockServer: ReturnType<typeof Bun.serve>;
const previousUrl = getSetting("GATEWAY_URL");

beforeAll(() => {
  mockServer = Bun.serve({
    port: MOCK_PORT,
    hostname: "127.0.0.1",
    fetch(req) {
      const url = new URL(req.url);
      if (url.pathname === "/health") return Response.json({ ok: true });
      if (url.pathname === "/v1/chat/completions" && req.method === "POST") {
        return req.json().then((body: any) =>
          Response.json({
            model: body.model ?? "mock-model",
            choices: [
              {
                index: 0,
                message: {
                  role: "assistant",
                  content:
                    "# 技能：测试归纳\n\n## 步骤\n1. 安装依赖\n2. 跑测试\n\n## 完成检查\n- 0 fail\n",
                },
                finish_reason: "stop",
              },
            ],
            usage: { prompt_tokens: 10, completion_tokens: 5 },
          }),
        );
      }
      return new Response("Not Found", { status: 404 });
    },
  });
  updateSettings({ GATEWAY_URL: MOCK_URL });
});

afterAll(() => {
  mockServer.stop();
  if (previousUrl) updateSettings({ GATEWAY_URL: previousUrl });
});

describe("归纳全链路（mock 网关）", () => {
  test("chatCompletion 调用 mock 网关", async () => {
    const result = await chatCompletion({
      messages: [{ role: "user", content: "hi" }],
    });
    expect(result.content).toContain("测试归纳");
    expect(result.model).toBe("default");
  });

  test("induceSkill → 草稿 → approveDraft 入库全链路", async () => {
    // 1. 建一个含步骤的录制
    const recording = createRecording(
      `gw-e2e-${Date.now().toString(36)}`,
      "网关链路验证",
      [
        {
          command: "bun install",
          output: "Saved lockfile",
          timestamp: Date.now(),
          duration: 3000,
          exitCode: 0,
        },
        {
          command: "bun test",
          output: "all pass",
          timestamp: Date.now(),
          duration: 2000,
          exitCode: 0,
        },
      ],
      Date.now() - 5000,
    );

    // 2. 归纳（真调 mock 网关）
    const draft = await induceSkill(recording, "mock-skill-model");
    expect(draft.content).toContain("测试归纳");
    expect(draft.status).toBe("pending");
    expect(draft.recordingId).toBe(recording.id);

    // 3. 草稿出现在待复核列表
    const pending = listPendingDrafts();
    expect(pending.some((d) => d.id === draft.id)).toBe(true);

    // 4. 批准入库（skillId 固定测试值，可重复执行）
    const approved = approveDraft(draft.id, "gateway-induce-e2e", undefined);
    expect(approved.ok).toBe(true);
    // 产物必须落在隔离目录里，不能写进用户真实的 ~/.agents/skills
    expect(existsSync(join(isolatedRepo, "gateway-induce-e2e", "SKILL.md"))).toBe(true);

    // 5. 批准后移出待复核
    const pendingAfter = listPendingDrafts();
    expect(pendingAfter.some((d) => d.id === draft.id)).toBe(false);
  });

  test("网关不可达时 chatCompletion 抛错（优雅降级前置条件）", async () => {
    updateSettings({ GATEWAY_URL: "http://127.0.0.1:19851" });
    try {
      await chatCompletion({ messages: [{ role: "user", content: "x" }] });
      expect.unreachable();
    } catch (e) {
      expect(e instanceof Error).toBe(true);
    } finally {
      updateSettings({ GATEWAY_URL: MOCK_URL });
    }
  });
});
