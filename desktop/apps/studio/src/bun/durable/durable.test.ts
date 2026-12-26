/**
 * pi-durable 集成测试：桥接层 + 后台子代理 + 持久化。
 * 全部走真实链路（真实 BuiltTool、真实 pi-durable Harness、faux 模型），不 mock 内部。
 */

import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { BACKGROUND_CONTEXT } from "@earendil-works/chord/context";
import { createModels } from "@earendil-works/pi-ai/models";
import {
  fauxAssistantMessage,
  fauxProvider,
  fauxToolCall,
} from "@earendil-works/pi-ai/providers/faux";
import { Harness, MemoryStorage, createRegistry } from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "@earendil-works/pi-durable/storage/sqlite/node";
import { buildReadOnlyTools } from "../agent-tools";
import { bridgeBuiltTools } from "./durable-tools";
import { defineSubagentsExtension } from "./durable-subagent";
import { rmTree } from "../test-support/rm-tree";

const context = BACKGROUND_CONTEXT;

let workspace: string;
let harness: Harness;

beforeAll(() => {
  workspace = mkdtempSync(join(tmpdir(), "durable-test-"));
  writeFileSync(join(workspace, "hello.txt"), "你好，世界", "utf8");
  writeFileSync(join(workspace, "data.json"), JSON.stringify({ pi: 3.14 }), "utf8");
});

afterAll(async () => {
  try {
    await rmTree(workspace);
  } catch {
    // Windows 句柄延迟释放，忽略
  }
});

/** 构造 faux models + registry（只读工具桥接 + subagents 扩展）。 */
function makeHarness(models: ReturnType<typeof createModels>, registry = createRegistry()) {
  const tools = buildReadOnlyTools({ workspace, allowShell: false, vision: false });
  registry.install({ name: "builtin", tools: bridgeBuiltTools(tools) } as never);
  registry.install(defineSubagentsExtension());
  return Harness.open(new MemoryStorage(), { models, registry }, context);
}

/** faux provider + models。 */
function makeFaux() {
  const faux = fauxProvider();
  const models = createModels();
  models.setProvider(faux.provider);
  return { faux, models };
}

/** 提取 transcript 的 kind 序列。 */
async function entryKinds(conv: Awaited<ReturnType<Harness["root"]>>) {
  const view = await conv.viewState(context);
  const kinds = view.value.entries.map((e) => e.kind);
  view.dispose();
  return kinds;
}

/** 提取最后一条 assistant 的文本。 */
async function lastAssistantText(conv: Awaited<ReturnType<Harness["root"]>>) {
  const view = await conv.viewState(context);
  const last = view.value.entries.filter((e) => e.kind === "pi.assistant").at(-1);
  const model = last?.model as
    | Array<{ role: string; content: Array<{ type: string; text?: string }> }>
    | undefined;
  const text = model?.[0]?.content?.map((c) => c.text ?? "").join("");
  view.dispose();
  return text;
}

describe("durable 桥接层（BuiltTool → ToolRegistration）", () => {
  test("真实只读工具经 faux 驱动的 durable conversation 调用", async () => {
    const { faux, models } = makeFaux();
    faux.setResponses([
      fauxAssistantMessage([fauxToolCall("read_file", { path: "hello.txt" })], {
        stopReason: "toolUse",
      }),
      fauxAssistantMessage("读到了"),
    ]);
    harness = await makeHarness(models);
    const root = await harness.root(context, {
      agent: { model: { provider: "faux", modelId: faux.models[0].id } },
    });
    const settled = await (
      await root.submit({ type: "input", content: "读 hello.txt" }, context)
    ).wait(context);
    expect(settled.status).toBe("done");
    // root(config) 时 tools 相对初始态发生了变更 → pi-durable 在首个 user 前插入 pi.system。
    expect(await entryKinds(root)).toEqual([
      "pi.user",
      "pi.system",
      "pi.assistant",
      "pi.tool-result",
      "pi.assistant",
    ]);
    // 工具结果里能拿到真实文件内容。
    const view = await root.viewState(context);
    const toolResult = view.value.entries.find((e) => e.kind === "pi.tool-result");
    const model = toolResult?.model as
      | Array<{ content: Array<{ type: string; text?: string }> }>
      | undefined;
    expect(model?.[0]?.content?.[0]?.text).toContain("你好，世界");
    view.dispose();
    await harness.close(context);
  });

  test("软失败映射：errorResult 的 details.error 桥接为 isError", async () => {
    const { faux, models } = makeFaux();
    faux.setResponses([
      fauxAssistantMessage([fauxToolCall("read_file", { path: "不存在.txt" })], {
        stopReason: "toolUse",
      }),
      fauxAssistantMessage("文件不存在，没事"),
    ]);
    harness = await makeHarness(models);
    const root = await harness.root(context, {
      agent: { model: { provider: "faux", modelId: faux.models[0].id } },
    });
    await (await root.submit({ type: "input", content: "读不存在.txt" }, context)).wait(context);
    const view = await root.viewState(context);
    const toolResult = view.value.entries.find((e) => e.kind === "pi.tool-result");
    const model = toolResult?.model as Array<{ isError?: boolean; content: unknown[] }> | undefined;
    expect(model?.[0]?.isError).toBe(true);
    view.dispose();
    await harness.close(context);
  });
});

describe("durable 后台子代理", () => {
  test("spawn → 工具立即返回 → wait 取回 child 回答", async () => {
    const { faux, models } = makeFaux();
    faux.setResponses([
      // 主 turn1：spawn（工具立即返回，不阻塞）
      fauxAssistantMessage(
        [fauxToolCall("subagents", { op: "spawn", name: "researcher", task: "研究一下" })],
        {
          stopReason: "toolUse",
        },
      ),
      // child：anchor task 在 tool-result 的 commit 内驱动，先于主 turn2 消费队列
      fauxAssistantMessage("子代理的研究结论"),
      // 主 turn2：确认启动
      fauxAssistantMessage("已启动"),
      // 主 turn3（第二个 run）：wait
      fauxAssistantMessage([fauxToolCall("subagents", { op: "wait", name: "researcher" })], {
        stopReason: "toolUse",
      }),
      // 主 turn4：总结
      fauxAssistantMessage("研究完成"),
    ]);
    harness = await makeHarness(models);
    const root = await harness.root(context, {
      agent: { model: { provider: "faux", modelId: faux.models[0].id } },
    });
    const first = await (
      await root.submit({ type: "input", content: "启动研究" }, context)
    ).wait(context);
    expect(first.status).toBe("done");
    expect(await lastAssistantText(root)).toBe("已启动");

    // anchor 在后台驱动 child；等它跑完再 wait。
    const second = await (
      await root.submit({ type: "input", content: "研究结果如何" }, context)
    ).wait(context);
    expect(second.status).toBe("done");
    expect(await lastAssistantText(root)).toBe("研究完成");

    // wait 工具的 tool-result 里带 child 的回答。
    const view = await root.viewState(context);
    const toolResults = view.value.entries.filter((e) => e.kind === "pi.tool-result");
    const waitResult = toolResults.at(-1)?.model as
      | Array<{ content: Array<{ type: string; text?: string }> }>
      | undefined;
    expect(waitResult?.[0]?.content?.[0]?.text).toContain("子代理的研究结论");
    view.dispose();
    await harness.close(context);
  });

  test("stop 注销 + list 反映状态", async () => {
    const { faux, models } = makeFaux();
    faux.setResponses([
      fauxAssistantMessage(
        [fauxToolCall("subagents", { op: "spawn", name: "temp", task: "临时任务" })],
        {
          stopReason: "toolUse",
        },
      ),
      fauxAssistantMessage("启动了"),
      fauxAssistantMessage("临时完成"),
      fauxAssistantMessage([fauxToolCall("subagents", { op: "stop", name: "temp" })], {
        stopReason: "toolUse",
      }),
      fauxAssistantMessage("停了"),
      fauxAssistantMessage([fauxToolCall("subagents", { op: "list" })], { stopReason: "toolUse" }),
      fauxAssistantMessage("空了"),
    ]);
    harness = await makeHarness(models);
    const root = await harness.root(context, {
      agent: { model: { provider: "faux", modelId: faux.models[0].id } },
    });
    await (await root.submit({ type: "input", content: "启动" }, context)).wait(context);
    await (await root.submit({ type: "input", content: "停掉" }, context)).wait(context);
    const third = await (
      await root.submit({ type: "input", content: "列一下" }, context)
    ).wait(context);
    expect(third.status).toBe("done");

    const view = await root.viewState(context);
    const toolResults = view.value.entries.filter((e) => e.kind === "pi.tool-result");
    const listResult = toolResults.at(-1)?.model as
      | Array<{ content: Array<{ type: string; text?: string }> }>
      | undefined;
    // stop 已注销 → list 应该显示空。
    expect(listResult?.[0]?.content?.[0]?.text).toContain("没有后台子代理");
    view.dispose();
    await harness.close(context);
  });
});

describe("durable SQLite 持久化（subagents 注册表）", () => {
  test("重开后 session doc 恢复，list 能看到重启前的子代理", async () => {
    const dbPath = join(workspace, `durable-${Date.now()}.sqlite`);
    const { faux, models } = makeFaux();
    faux.setResponses([
      fauxAssistantMessage(
        [fauxToolCall("subagents", { op: "spawn", name: "keeper", task: "长期任务" })],
        {
          stopReason: "toolUse",
        },
      ),
      fauxAssistantMessage("启动"),
      fauxAssistantMessage("长期任务完成"),
    ]);
    const registry = createRegistry();
    const storage = await openNodeSqliteStorage(dbPath);
    registry.install({
      name: "builtin",
      tools: bridgeBuiltTools(buildReadOnlyTools({ workspace, allowShell: false, vision: false })),
    } as never);
    registry.install(defineSubagentsExtension());
    const harness1 = await Harness.open(storage, { models, registry }, context);
    const root1 = await harness1.root(context, {
      agent: { model: { provider: "faux", modelId: faux.models[0].id } },
    });
    await (await root1.submit({ type: "input", content: "启动 keeper" }, context)).wait(context);
    await harness1.close(context);

    // 重开：新 harness、新 models，doc 应带着 keeper。
    const { faux: faux2, models: models2 } = makeFaux();
    faux2.setResponses([
      fauxAssistantMessage([fauxToolCall("subagents", { op: "list" })], { stopReason: "toolUse" }),
      fauxAssistantMessage("列表已取"),
    ]);
    const storage2 = await openNodeSqliteStorage(dbPath);
    const registry2 = createRegistry();
    registry2.install({
      name: "builtin",
      tools: bridgeBuiltTools(buildReadOnlyTools({ workspace, allowShell: false, vision: false })),
    } as never);
    registry2.install(defineSubagentsExtension());
    const harness2 = await Harness.open(
      storage2,
      { models: models2, registry: registry2 },
      context,
    );
    harness2.resume();
    const root2 = await harness2.root(context, {
      agent: { model: { provider: "faux", modelId: faux2.models[0].id } },
    });
    await (await root2.submit({ type: "input", content: "列一下子代理" }, context)).wait(context);
    const view = await root2.viewState(context);
    const toolResults = view.value.entries.filter((e) => e.kind === "pi.tool-result");
    const listResult = toolResults.at(-1)?.model as
      | Array<{ content: Array<{ type: string; text?: string }> }>
      | undefined;
    expect(listResult?.[0]?.content?.[0]?.text).toContain("keeper");
    view.dispose();
    await harness2.close(context);
  });
});
