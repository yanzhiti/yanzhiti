/**
 * 难度感知模型路由器（agent-difficulty-router.ts）单测。
 *
 * 复用 agent-router.test.ts 的 mock 姿势：在路由端口段基线（19783）上起
 * mock llama-server，/v1/models 自报 yanzhiti-router，走 adopted 复用分支。
 *
 * label → token id 映射：mock /tokenize 把每个字符映射为 charCode + 1000，
 * 单字符标签天然单 token；/completion 按注入的 labelLogprobs 返回 top_logprobs。
 */
import { afterAll, beforeAll, beforeEach, describe, expect, test } from "bun:test";
import { tmpdir } from "os";
import { join } from "path";

import { updateSettings } from "./db/settings";
import {
  classifyDifficulty,
  difficultyMode,
  difficultyModelFor,
  parseModelRef,
  resetDifficultyCache,
  routeDifficulty,
  getDifficultyRouterState,
} from "./agent-difficulty-router";

const ROUTER_PORT = 19783;
const FAKE_GGUF = join(tmpdir(), `difficulty-router-test-${Date.now()}.gguf`);

let mockServer: ReturnType<typeof Bun.serve>;
/** label 字符 → logprob，测试里注入以控制胜出档位。 */
let labelLogprobs: Record<string, number> = {};

beforeAll(async () => {
  await Bun.write(FAKE_GGUF, "fake gguf");
  updateSettings({
    ROUTER_MODE: "trim",
    ROUTER_MODEL_PATH: FAKE_GGUF,
    ROUTER_TIMEOUT_MS: "800",
  });
  mockServer = Bun.serve({
    port: ROUTER_PORT,
    hostname: "127.0.0.1",
    async fetch(req) {
      const url = new URL(req.url);
      const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;
      if (url.pathname === "/v1/models") {
        return Response.json({ data: [{ id: "yanzhiti-router" }] });
      }
      if (url.pathname === "/tokenize") {
        const content = String(body.content ?? "");
        return Response.json({ tokens: [...content].map((c) => c.charCodeAt(0) + 1000) });
      }
      if (url.pathname === "/apply-template") {
        return Response.json({ prompt: `PROMPT:${String(url.searchParams.get("x") ?? "")}` });
      }
      if (url.pathname === "/completion") {
        const top = Object.entries(labelLogprobs).map(([ch, logprob]) => ({
          id: ch.charCodeAt(0) + 1000,
          logprob,
        }));
        return Response.json({ completion_probabilities: [{ top_logprobs: top }] });
      }
      return new Response("not found", { status: 404 });
    },
  });
});

afterAll(() => {
  mockServer.stop(true);
});

beforeEach(() => {
  resetDifficultyCache();
  labelLogprobs = {};
});

describe("difficultyMode 设置读取", () => {
  test("非法值回落 off", () => {
    updateSettings({ DIFFICULTY_MODE: "bogus" });
    expect(difficultyMode()).toBe("off");
    updateSettings({ DIFFICULTY_MODE: "route" });
    expect(difficultyMode()).toBe("route");
    updateSettings({ DIFFICULTY_MODE: "off" });
  });
});

describe("difficultyModelFor", () => {
  test("读取三档模型引用", () => {
    updateSettings({
      DIFFICULTY_MODEL_EASY: "local:abc",
      DIFFICULTY_MODEL_MEDIUM: "cloud:p1:m1",
      DIFFICULTY_MODEL_HARD: "",
    });
    expect(difficultyModelFor("easy")).toBe("local:abc");
    expect(difficultyModelFor("medium")).toBe("cloud:p1:m1");
    expect(difficultyModelFor("hard")).toBe("");
  });
});

describe("parseModelRef", () => {
  test("local 引用", () => {
    const r = parseModelRef("local:my-instance");
    expect(r?.kind).toBe("local");
    if (r?.kind === "local") expect(r.servedId).toBe("my-instance");
  });

  test("cloud 引用", () => {
    const r = parseModelRef("cloud:provider1:model-1");
    expect(r?.kind).toBe("cloud");
    if (r?.kind === "cloud") {
      expect(r.providerId).toBe("provider1");
      expect(r.modelId).toBe("model-1");
    }
  });

  test("空串返回 null", () => {
    expect(parseModelRef("")).toBeNull();
    expect(parseModelRef("   ")).toBeNull();
  });

  test("非法格式返回 null", () => {
    expect(parseModelRef("foo:bar")).toBeNull();
    expect(parseModelRef("local:")).toBeNull();
    expect(parseModelRef("cloud:onlyone")).toBeNull();
    expect(parseModelRef("cloud::empty")).toBeNull();
  });
});

describe("classifyDifficulty", () => {
  test("easy 胜出", async () => {
    // easy=A, medium=B, hard=C
    labelLogprobs = { A: -0.1, B: -2, C: -3 };
    const r = await classifyDifficulty("帮我看看这个文件");
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.level).toBe("easy");
    expect(r.probs.easy).toBeGreaterThan(0.5);
    expect(r.confidence).toBeGreaterThan(0);
  });

  test("hard 胜出", async () => {
    labelLogprobs = { A: -3, B: -2, C: -0.1 };
    const r = await classifyDifficulty("重构整个微服务架构并迁移到事件驱动模型");
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.level).toBe("hard");
    expect(r.probs.hard).toBeGreaterThan(0.5);
  });

  test("空 task → fail", async () => {
    const r = await classifyDifficulty("");
    expect(r.ok).toBe(false);
    if (r.ok) return;
    expect(r.code).toBe("difficulty_bad_request");
  });

  test("缓存命中", async () => {
    labelLogprobs = { A: -0.1, B: -2, C: -3 };
    const first = await classifyDifficulty("缓存测试");
    const second = await classifyDifficulty("缓存测试");
    expect(first.ok && second.ok).toBe(true);
    if (!first.ok || !second.ok) return;
    expect(second.cached).toBe(true);
    expect(second.level).toBe(first.level);
  });
});

describe("routeDifficulty", () => {
  test("off 模式返回 null", async () => {
    updateSettings({ DIFFICULTY_MODE: "off" });
    const route = await routeDifficulty("test");
    expect(route).toBeNull();
  });

  test("shadow 模式只记录不切换", async () => {
    updateSettings({ DIFFICULTY_MODE: "shadow" });
    labelLogprobs = { A: -0.1, B: -2, C: -3 };
    const route = await routeDifficulty("简单问题");
    expect(route).not.toBeNull();
    expect(route?.kind).toBe("shadow");
    if (route?.kind === "shadow") {
      expect(route.level).toBe("easy");
    }
  });

  test("route 模式档位未配模型 → appliedRef 为 null", async () => {
    updateSettings({
      DIFFICULTY_MODE: "route",
      DIFFICULTY_MODEL_EASY: "",
      DIFFICULTY_MODEL_MEDIUM: "",
      DIFFICULTY_MODEL_HARD: "",
    });
    labelLogprobs = { A: -0.1, B: -2, C: -3 };
    const route = await routeDifficulty("简单问题");
    expect(route?.kind).toBe("route");
    if (route?.kind === "route") {
      expect(route.appliedRef).toBeNull();
      expect(route.restore).toBeNull();
    }
  });
});

describe("getDifficultyRouterState", () => {
  test("返回完整状态", () => {
    updateSettings({
      DIFFICULTY_MODE: "shadow",
      DIFFICULTY_MODEL_EASY: "local:easy-id",
      DIFFICULTY_MODEL_MEDIUM: "cloud:p:med",
      DIFFICULTY_MODEL_HARD: "local:hard-id",
    });
    const state = getDifficultyRouterState();
    expect(state.mode).toBe("shadow");
    expect(state.models.easy).toBe("local:easy-id");
    expect(state.models.medium).toBe("cloud:p:med");
    expect(state.models.hard).toBe("local:hard-id");
  });
});
