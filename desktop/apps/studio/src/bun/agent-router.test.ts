/**
 * 工具路由器（agent-router.ts）单测。
 *
 * 不 spawn 真 llama-server：用 Bun.serve 在路由端口段基线（19783）上起一个
 * mock，/v1/models 自报 yanzhiti-router —— 正好走 ensureRouterServer 的
 * 「adopted 复用」分支，把端口探测、/tokenize、/apply-template、/completion
 * 整条分类链路都测到（与 real-command-recording.test.ts 同一套 mock 姿势）。
 *
 * label → token id 的映射约定：mock /tokenize 把每个字符映射为
 * charCode + 1000，单字符标签天然单 token，满足 llama-cpp-classify 的
 * labelTokens 校验；/completion 按测试注入的 labelLogprobs 返回
 * top_logprobs，从而控制每个工具的概率。
 */
import { afterAll, beforeAll, beforeEach, describe, expect, test } from "bun:test";
import { tmpdir } from "os";
import { join } from "path";

import { updateSettings } from "./db/settings";
import {
  CORE_TOOLS,
  classifyToolChoice,
  resetRouterCache,
  routeAgentTools,
  routerMode,
  trimToolsForOverflow,
} from "./agent-router";

const ROUTER_PORT = 19783;
const FAKE_GGUF = join(tmpdir(), `router-test-${Date.now()}.gguf`);

let mockServer: ReturnType<typeof Bun.serve>;
/** label 字符 → logprob，测试里注入以控制胜出工具。 */
let labelLogprobs: Record<string, number> = {};

const TOOLS = [
  ...CORE_TOOLS.map((name) => ({ name, description: `Tool ${name}` })),
  { name: "write_file", description: "Write a file" },
  { name: "bash", description: "Run a command" },
];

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
  resetRouterCache();
  labelLogprobs = {};
});

describe("routerMode 设置读取", () => {
  test("off/shadow/trim 均合法，非法值回落 trim（默认档）", () => {
    updateSettings({ ROUTER_MODE: "off" });
    expect(routerMode()).toBe("off");
    updateSettings({ ROUTER_MODE: "shadow" });
    expect(routerMode()).toBe("shadow");
    updateSettings({ ROUTER_MODE: "trim" });
    expect(routerMode()).toBe("trim");
    updateSettings({ ROUTER_MODE: "bogus" });
    expect(routerMode()).toBe("trim");
  });
});

describe("classifyToolChoice", () => {
  test("高概率标签胜出并带出概率分布", async () => {
    // 9 个工具 A-I + none=J：让 read_file（A）遥遥领先。
    labelLogprobs = {
      A: -0.1,
      B: -2,
      C: -2.5,
      D: -3,
      E: -3.5,
      F: -4,
      G: -4.5,
      H: -5,
      I: -5.5,
      J: -6,
    };
    const r = await classifyToolChoice({ task: "帮我看看这个文件", mode: "agent", tools: TOOLS });
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.topTool).toBe("read_file");
    expect(r.probs.read_file).toBeGreaterThan(0.5);
    expect(r.confidence).toBeGreaterThan(0);
    expect(Object.keys(r.probs)).toContain("none");
  });

  test("none 选项可以胜出", async () => {
    labelLogprobs = { J: -0.1, A: -3, B: -3.5, C: -4, D: -4, E: -4, F: -4, G: -4, H: -4, I: -4 };
    const r = await classifyToolChoice({ task: "就聊聊天", mode: "agent", tools: TOOLS });
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.topTool).toBe("none");
  });

  test("指纹缓存：同题二问命中 cached", async () => {
    labelLogprobs = {
      A: -0.1,
      B: -2,
      C: -2.5,
      D: -3,
      E: -3.5,
      F: -4,
      G: -4.5,
      H: -5,
      I: -5.5,
      J: -6,
    };
    const first = await classifyToolChoice({ task: "重复问题", mode: "agent", tools: TOOLS });
    const second = await classifyToolChoice({ task: "重复问题", mode: "agent", tools: TOOLS });
    expect(first.ok && second.ok).toBe(true);
    if (!first.ok || !second.ok) return;
    expect(second.cached).toBe(true);
    expect(second.topTool).toBe(first.topTool);
  });

  test("模型路径不存在 → fail（router_model_missing，永久性配置缺失）", async () => {
    updateSettings({ ROUTER_MODEL_PATH: "/definitely/not/here.gguf" });
    const r = await classifyToolChoice({ task: "x", mode: "agent", tools: TOOLS });
    expect(r.ok).toBe(false);
    if (r.ok) return;
    // 不再笼统归为 router_not_running：模型文件缺失是配置问题（路由日志按进程去重的前提）
    expect(r.code).toBe("router_model_missing");
    updateSettings({ ROUTER_MODEL_PATH: FAKE_GGUF });
  });
});

describe("routeAgentTools", () => {
  test("off 模式返回 null", async () => {
    updateSettings({ ROUTER_MODE: "off" });
    const route = await routeAgentTools({
      task: "x",
      mode: "agent",
      tools: TOOLS,
      usedTools: [],
      accumulated: new Set<string>(),
    });
    expect(route).toBeNull();
    updateSettings({ ROUTER_MODE: "trim" });
  });

  test("trim：核心全保 + 预判并入累积集 + 用过的不丢", async () => {
    // write_file 是第 8 个工具 → label H。
    labelLogprobs = {
      H: -0.1,
      A: -2,
      B: -2.5,
      C: -3,
      D: -3.5,
      E: -4,
      F: -4.5,
      G: -5,
      I: -5.5,
      J: -6,
    };
    const accumulated = new Set<string>();
    const route = await routeAgentTools({
      task: "创建一个新文件",
      mode: "agent",
      tools: TOOLS,
      usedTools: ["bash"],
      accumulated,
    });
    expect(route?.kind).toBe("trim");
    if (route?.kind !== "trim") return;
    for (const name of CORE_TOOLS) expect(route.allow.has(name)).toBe(true);
    expect(route.allow.has("bash")).toBe(true);
    expect(route.allow.has("write_file")).toBe(true);
    expect(route.from).toBe(TOOLS.length);
    expect(route.to).toBe(TOOLS.length);
    expect(accumulated.has("write_file")).toBe(true);
  });

  test("trim：无预判时只留核心 + 用过的，非核心被裁掉", async () => {
    // none（J）领先 → 不新增预判。
    labelLogprobs = {
      J: -0.1,
      A: -2,
      B: -2.5,
      C: -3,
      D: -3.5,
      E: -4,
      F: -4.5,
      G: -5,
      H: -5.5,
      I: -6,
    };
    const route = await routeAgentTools({
      task: "随便聊聊",
      mode: "agent",
      tools: TOOLS,
      usedTools: [],
      accumulated: new Set<string>(),
    });
    expect(route?.kind).toBe("trim");
    if (route?.kind !== "trim") return;
    expect(route.to).toBe(CORE_TOOLS.length);
    expect(route.allow.has("write_file")).toBe(false);
    expect(route.allow.has("bash")).toBe(false);
  });

  test("shadow：只报告不累积不裁剪", async () => {
    updateSettings({ ROUTER_MODE: "shadow" });
    labelLogprobs = {
      H: -0.1,
      A: -2,
      B: -2.5,
      C: -3,
      D: -3.5,
      E: -4,
      F: -4.5,
      G: -5,
      I: -5.5,
      J: -6,
    };
    const accumulated = new Set<string>();
    const route = await routeAgentTools({
      task: "创建一个新文件",
      mode: "agent",
      tools: TOOLS,
      usedTools: [],
      accumulated,
    });
    expect(route?.kind).toBe("shadow");
    expect(accumulated.size).toBe(0);
    updateSettings({ ROUTER_MODE: "trim" });
  });

  test("分类失败 → fail-open 返回 null", async () => {
    updateSettings({ ROUTER_MODEL_PATH: "/definitely/not/here.gguf" });
    const route = await routeAgentTools({
      task: "x",
      mode: "agent",
      tools: TOOLS,
      usedTools: [],
      accumulated: new Set<string>(),
    });
    expect(route).toBeNull();
    updateSettings({ ROUTER_MODEL_PATH: FAKE_GGUF });
  });

  test("累积集有上限：超过 routerMaxTools 后不再并入预判", async () => {
    labelLogprobs = {
      H: -0.1,
      A: -2,
      B: -2.5,
      C: -3,
      D: -3.5,
      E: -4,
      F: -4.5,
      G: -5,
      I: -5.5,
      J: -6,
    };
    // 预填 16 个（默认上限）已累积工具名。
    const accumulated = new Set<string>(Array.from({ length: 16 }, (_, i) => `prev_${i}`));
    const before = accumulated.size;
    const route = await routeAgentTools({
      task: "创建一个新文件",
      mode: "agent",
      tools: TOOLS,
      usedTools: [],
      accumulated,
    });
    expect(route?.kind).toBe("trim");
    expect(accumulated.size).toBe(before);
  });
});

describe("trimToolsForOverflow（超窗兜底的确定性工具裁剪，不依赖路由模型）", () => {
  test("工具多时：保留核心工具 + 本轮已用，裁掉其余", () => {
    const many = Array.from({ length: 50 }, (_, i) => ({ name: `tool_${i}` }));
    const full = [...CORE_TOOLS.map((n) => ({ name: n })), ...many];
    const result = trimToolsForOverflow(full, ["tool_3", "tool_7"]);
    expect(result).not.toBeNull();
    const names = new Set(result!.map((t) => t.name));
    for (const core of CORE_TOOLS) expect(names.has(core)).toBe(true);
    expect(names.has("tool_3")).toBe(true);
    expect(names.has("tool_7")).toBe(true);
    expect(names.has("tool_20")).toBe(false); // 没用过的被裁
    expect(result!.length).toBeLessThan(full.length);
  });

  test("工具少（≤12）不裁，避免能力损失", () => {
    const few = Array.from({ length: 10 }, (_, i) => ({ name: `t${i}` }));
    expect(trimToolsForOverflow(few, [])).toBeNull();
  });

  test("保留集会削到 <4 个时不裁（别把工具集削空）", () => {
    const tools = [{ name: "read_file" }, { name: "weird1" }, { name: "weird2" }];
    // 3 个工具 ≤12，本来就不裁；这里验证不会返回空集
    expect(trimToolsForOverflow(tools, [])).toBeNull();
  });
});
