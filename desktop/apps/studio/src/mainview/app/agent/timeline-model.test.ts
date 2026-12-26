import { describe, expect, test } from "bun:test";

import { buildTimelineItems, flushedTextChars, foldProcessRuns, toolLabel } from "./timeline-model";
import { translate } from "../../../shared/i18n";
import type { AgentEventRow } from "../../../bun/agent";

let nextId = 1;
function event(row: Partial<AgentEventRow> & Pick<AgentEventRow, "kind">): AgentEventRow {
  return {
    id: nextId++,
    conversationId: 1,
    messageId: 1,
    toolName: null,
    args: null,
    output: null,
    isError: 0,
    subagentId: null,
    toolCallId: null,
    createdAt: 0,
    ...row,
  };
}

describe("buildTimelineItems", () => {
  test("授权卡片插在工具调用中间时，工具行依然配到结果（不再永远转圈）", () => {
    const events = [
      event({ kind: "tool_start", toolName: "read_file", args: '{"path":"a.ts"}' }),
      event({ kind: "status", toolName: "permission_request", args: '{"id":"p1"}' }),
      event({
        kind: "status",
        toolName: "permission",
        args: '{"id":"p1","reply":"workspace"}',
        output: "已允许（写入工作区规则）",
      }),
      event({ kind: "tool_end", toolName: "read_file", output: "ok" }),
    ];

    const items = buildTimelineItems(events);
    const tool = items.find((item) => item.type === "tool") as Extract<
      (typeof items)[number],
      { type: "tool" }
    >;

    expect(tool).toBeDefined();
    expect(tool.end?.output).toBe("ok");
    // 授权卡片仍然成对展示（请求 + 结果）
    const permission = items.find((item) => item.type === "permission") as Extract<
      (typeof items)[number],
      { type: "permission" }
    >;
    expect(permission.settle?.output).toBe("已允许（写入工作区规则）");
  });

  test("status 行插在中间时同样能配对", () => {
    const events = [
      event({ kind: "tool_start", toolName: "bash", args: '{"command":"ls"}' }),
      event({ kind: "status", toolName: "compact", output: "上下文压缩" }),
      event({ kind: "tool_end", toolName: "bash", output: "done" }),
    ];

    const items = buildTimelineItems(events);
    const tools = items.filter((item) => item.type === "tool");
    expect(tools).toHaveLength(1);
    expect(tools[0]!.end?.output).toBe("done");
    expect(items.filter((item) => item.type === "status")).toHaveLength(1);
  });

  test("同一批里并行调用同名工具时各自配对（后进先出）", () => {
    const events = [
      event({ kind: "tool_start", toolName: "bash", args: '{"command":"a"}' }),
      event({ kind: "tool_start", toolName: "bash", args: '{"command":"b"}' }),
      event({ kind: "tool_end", toolName: "bash", output: "b done" }),
      event({ kind: "tool_end", toolName: "bash", output: "a done" }),
    ];

    const items = buildTimelineItems(events);
    const tools = items.filter((item) => item.type === "tool") as Extract<
      (typeof items)[number],
      { type: "tool" }
    >[];

    expect(tools).toHaveLength(2);
    expect(tools[0]!.start.args).toBe('{"command":"a"}');
    expect(tools[0]!.end?.output).toBe("a done");
    expect(tools[1]!.start.args).toBe('{"command":"b"}');
    expect(tools[1]!.end?.output).toBe("b done");
  });

  test("没有对应 start 的 tool_end 单独成行（不吞掉结果）", () => {
    const items = buildTimelineItems([event({ kind: "tool_end", toolName: "bash", output: "x" })]);
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({ type: "tool" });
    expect((items[0] as { start: AgentEventRow }).start.kind).toBe("tool_end");
  });

  test("子智能体的事件收进分组，不混进主线", () => {
    const events = [
      event({ kind: "subagent_start", toolName: "task", subagentId: "s1", output: "探索：找配置" }),
      event({ kind: "tool_start", toolName: "grep", subagentId: "s1" }),
      event({ kind: "tool_end", toolName: "grep", subagentId: "s1", output: "hit" }),
      event({ kind: "subagent_end", toolName: "task", subagentId: "s1", output: "完成：…" }),
    ];

    const items = buildTimelineItems(events);
    expect(items).toHaveLength(1);
    const group = items[0] as Extract<(typeof items)[number], { type: "subagent" }>;
    expect(group.type).toBe("subagent");
    expect(group.children).toHaveLength(2);
  });
});

/**
 * 工具行分组：同家族的**相邻**调用收成一行「查阅 · 2 搜索, 1 列表」。
 *
 * 已发生的问题：一次调研十几个 read / grep，一个调用占一行，时间轴被过程铺满 ——
 * 真实会话里四十行工具里三十行是 read_file，模型说的话反而要翻半天。
 * 分组只并"同家族且相邻"：中间夹了正文、状态行、终端命令或子智能体就断成两组，
 * 顺序与因果都还读得出来；单独一次调用不成组（那一行带着参数，比计数有信息量）。
 */
describe("工具行分组", () => {
  /** 一次完整的调用（start + end）。 */
  const call = (toolName: string, args: string | null = null, output = "ok") => [
    event({ kind: "tool_start", toolName, args }),
    event({ kind: "tool_end", toolName, output }),
  ];

  test("相邻的读取 / 搜索收成一组（family = 查阅）", () => {
    const items = buildTimelineItems([
      ...call("read_file", '{"path":"a.ts"}'),
      ...call("grep", '{"pattern":"x"}'),
      ...call("list_dir", '{"path":"src"}'),
    ]);

    expect(items).toHaveLength(1);
    const group = items[0] as Extract<(typeof items)[number], { type: "toolGroup" }>;
    expect(group.type).toBe("toolGroup");
    expect(group.family).toBe("browse");
    expect(group.tools).toHaveLength(3);
    // 组内每一对 start/end 仍然配好（展开后每行还是原来那一行）
    expect(group.tools[0]!.end?.output).toBe("ok");
  });

  test("正文打断分组：说 → 读两次 → 说 → 读两次 = 两个组", () => {
    const items = buildTimelineItems([
      ...call("read_file"),
      ...call("read_file"),
      event({ kind: "text", output: "先看一眼。" }),
      ...call("grep"),
      ...call("grep"),
    ]);
    expect(items.map((item) => item.type)).toEqual(["toolGroup", "text", "toolGroup"]);
  });

  test("不同家族不并：读取 + 终端 + 读取 = 三行（终端每条命令自带信息）", () => {
    const items = buildTimelineItems([
      ...call("read_file"),
      ...call("bash", '{"command":"ls"}'),
      ...call("read_file"),
    ]);
    expect(items.map((item) => item.type)).toEqual(["tool", "tool", "tool"]);
  });

  test("单独一次调用不成组：保留「动作名 + 参数」那一行", () => {
    const items = buildTimelineItems([...call("read_file", '{"path":"a.ts"}')]);
    expect(items.map((item) => item.type)).toEqual(["tool"]);
    expect((items[0] as { start: AgentEventRow }).start.args).toBe('{"path":"a.ts"}');
  });

  test("未知工具（MCP / 外部接入）不并进相邻的组里", () => {
    const items = buildTimelineItems([
      ...call("read_file"),
      ...call("mcp__github__search"),
      ...call("read_file"),
    ]);
    expect(items.map((item) => item.type)).toEqual(["tool", "tool", "tool"]);
  });

  test("授权卡片打断分组（并排的两个组各自成组）", () => {
    const items = buildTimelineItems([
      ...call("edit_file"),
      ...call("edit_file"),
      event({ kind: "status", toolName: "permission_request", args: '{"id":"p1"}' }),
      event({ kind: "status", toolName: "permission", args: '{"id":"p1"}', output: "已允许" }),
      ...call("edit_file"),
      ...call("edit_file"),
    ]);
    expect(items.map((item) => item.type)).toEqual(["toolGroup", "permission", "toolGroup"]);
  });

  test("编辑家族单独成族（写入 / 编辑 / 补丁 并在一组）", () => {
    const items = buildTimelineItems([...call("write_file"), ...call("apply_patch")]);
    const group = items[0] as Extract<(typeof items)[number], { type: "toolGroup" }>;
    expect(group.family).toBe("edit");
    expect(group.tools).toHaveLength(2);
  });

  test("子智能体的事件不进主线，它自己的调用收在自己的分组里", () => {
    const items = buildTimelineItems([
      ...call("read_file"),
      event({ kind: "subagent_start", toolName: "task", subagentId: "s1", output: "探索：找配置" }),
      event({ kind: "tool_start", toolName: "read_file", subagentId: "s1" }),
      event({ kind: "tool_end", toolName: "read_file", subagentId: "s1", output: "ok" }),
      event({ kind: "subagent_end", toolName: "task", subagentId: "s1", output: "完成" }),
      ...call("read_file"),
    ]);

    // 子智能体分组画在**最后**（既有行为：它自己的事件不进主线的顺序里）——
    // 于是主线上前后两次读取在渲染顺序上相邻，收成一组。
    expect(items.map((item) => item.type)).toEqual(["toolGroup", "subagent"]);
    expect((items[0] as Extract<(typeof items)[number], { type: "toolGroup" }>).tools).toHaveLength(
      2,
    );
    // 子智能体那次读取收在它自己的分组里，没有被主线的组吞掉
    expect(
      (items[1] as Extract<(typeof items)[number], { type: "subagent" }>).children,
    ).toHaveLength(2);
  });
});

/**
 * 状态行折叠：相邻的状态行收成一组「过程 · N 条」（见 timeline.tsx 的 StatusGroupRow）。
 *
 * 已发生的问题：压缩流水线每轮打三条状态（去重 / 语义预筛 / 压缩守卫），两轮工具
 * 之间能连出六条灰色过程行，正文被挤得看不见。收组只并**相邻且非错误**的状态行 ——
 * 错误是要一眼看见的，单独一条折叠起来反而多一层点击。
 */
describe("状态行折叠", () => {
  const status = (toolName: string, output: string) => event({ kind: "status", toolName, output });

  test("相邻 ≥2 条状态收成一组，组内事件保序", () => {
    const items = buildTimelineItems([
      status("prune", "上下文去重"),
      status("semantic-prescreen", "语义预筛"),
      status("compact-guard", "压缩守卫"),
    ]);
    expect(items).toHaveLength(1);
    const group = items[0] as Extract<(typeof items)[number], { type: "statusGroup" }>;
    expect(group.type).toBe("statusGroup");
    expect(group.events.map((event) => event.output)).toEqual([
      "上下文去重",
      "语义预筛",
      "压缩守卫",
    ]);
  });

  test("单独一条不折叠（保留原来的一行灰字）", () => {
    const items = buildTimelineItems([status("compact", "上下文压缩")]);
    expect(items.map((item) => item.type)).toEqual(["status"]);
  });

  test("错误状态不进组：把相邻的组从中间断开", () => {
    const items = buildTimelineItems([
      status("prune", "上下文去重"),
      event({ kind: "error", toolName: null, output: "请求失败" }),
      status("compact-guard", "压缩守卫"),
    ]);
    expect(items.map((item) => item.type)).toEqual(["status", "status", "status"]);
  });

  test("正文与工具行打断状态分组（顺序即因果）", () => {
    const items = buildTimelineItems([
      status("prune", "上下文去重"),
      event({ kind: "text", output: "先说结论。" }),
      event({ kind: "tool_start", toolName: "bash", args: '{"command":"ls"}' }),
      event({ kind: "tool_end", toolName: "bash", output: "ok" }),
      status("compact-guard", "压缩守卫"),
    ]);
    expect(items.map((item) => item.type)).toEqual(["status", "text", "tool", "status"]);
  });

  test("空输出的状态行不进组（渲染时本来就不画）", () => {
    const items = buildTimelineItems([
      event({ kind: "status", toolName: "prune", output: "" }),
      status("compact-guard", "压缩守卫"),
    ]);
    // 空输出的那条单独留在时间轴上（StatusLine 渲染为 null），有正文的那条不成组
    expect(items.map((item) => item.type)).toEqual(["status", "status"]);
  });
});

/**
 * 过程块折叠：非正文条目（工具 / 终端 / 网页 / 状态行 / 子智能体）收进一个折叠块。
 *
 * 用户要求：正文中间夹着的终端命令、网页抓取、状态行……一律默认收起，主线只留
 * 一行摘要 —— 单条工具行也要折叠（那是用户明确点名的场景）。正文与授权 / 提问
 * 卡片是断点：正文保持混排，卡片要用户当场处理，绝不折叠。
 */
describe("过程块折叠", () => {
  /** 一次完整的调用（start + end），先过 buildTimelineItems 再喂给折叠。 */
  const call = (toolName: string, args: string | null = null, output = "ok") =>
    buildTimelineItems([
      event({ kind: "tool_start", toolName, args }),
      event({ kind: "tool_end", toolName, output }),
    ]);

  test("连续的过程条目（工具 + 状态 + 子智能体）收进一块，块内保序", () => {
    const items = foldProcessRuns([
      ...call("bash", '{"command":"ls"}'),
      { type: "status", event: event({ kind: "status", toolName: "prune", output: "上下文去重" }) },
      ...buildTimelineItems([
        event({
          kind: "subagent_start",
          toolName: "task",
          subagentId: "s1",
          output: "探索：找配置",
        }),
        event({ kind: "subagent_end", toolName: "task", subagentId: "s1", output: "完成" }),
      ]),
    ]);
    expect(items).toHaveLength(1);
    expect(items[0]!.type).toBe("process");
    expect((items[0] as { items: { type: string }[] }).items.map((item) => item.type)).toEqual([
      "tool",
      "status",
      "subagent",
    ]);
  });

  test("单条工具也折叠（终端 / 网页一行不留）", () => {
    const items = foldProcessRuns(call("bash", '{"command":"ls"}'));
    expect(items.map((item) => item.type)).toEqual(["process"]);
    expect((items[0] as { items: unknown[] }).items).toHaveLength(1);
  });

  test("正文是断点：过程 → 正文 → 过程 = 两块夹一段正文", () => {
    const items = foldProcessRuns([
      ...call("bash"),
      { type: "text", event: event({ kind: "text", output: "先说结论。" }) },
      ...call("web_fetch", '{"url":"https://x"}'),
    ]);
    expect(items.map((item) => item.type)).toEqual(["process", "text", "process"]);
  });

  test("授权 / 提问卡片不进块，并把相邻的块断开", () => {
    const ask = event({ kind: "status", toolName: "permission_request", args: '{"id":"p1"}' });
    const items = foldProcessRuns([...call("bash"), { type: "permission", ask }, ...call("grep")]);
    expect(items.map((item) => item.type)).toEqual(["process", "permission", "process"]);
  });

  test("整条消息只有过程时收成一块（没有正文也不丢内容）", () => {
    const items = foldProcessRuns([...call("read_file"), ...call("grep")]);
    expect(items).toHaveLength(1);
    expect((items[0] as { items: unknown[] }).items).toHaveLength(2);
  });
});

/**
 * 工具行的动作名：缺词条时退回工具名，不把 key 画到界面上。
 *
 * 已发生的问题：记忆工具的行显示成 `agent.tool.memory_search`（截图里就是这一串）——
 * `t()` 缺键时返回 key，而 MCP / 外部工具永远不会有词条，所以这里必须兜住。
 */
describe("toolLabel", () => {
  test("有词条时用词条", () => {
    const t = (key: string) => translate("zh", key);
    expect(toolLabel(t, "agent.tool.bash", "bash")).toBe("bash"); // bash 走的是 terminal 词条
    expect(toolLabel(t, "agent.tool.terminal", "bash")).toBe("终端");
    expect(toolLabel(t, "agent.tool.memory_search", "memory_search")).toBe("检索记忆");
  });

  test("缺词条时退回工具名本身（MCP 工具不会画出 agent.tool.xxx）", () => {
    const missing = (key: string) => key; // 等价于 t() 在缺键时的返回值
    expect(toolLabel(missing, "agent.tool.mcp__github__search", "mcp__github__search")).toBe(
      "mcp__github__search",
    );
    expect(toolLabel(missing, "agent.tool.brand_new_tool", "brand_new_tool")).toBe(
      "brand_new_tool",
    );
  });
});

/**
 * 时间轴混排：模型说的话（`text` 事件）与工具调用同序，以及"尾巴切片"的长度。
 *
 * 顺序只能靠事件还原：一条助手消息的正文在库里是整轮拼接的一整块，
 * 没有"这句话说在哪次工具调用之前"的信息（见 agent.ts 的 flushStepText）。
 */
describe("时间轴混排", () => {
  test("text 事件按发生顺序与工具行交错", () => {
    const events = [
      event({ kind: "text", output: "先看一眼工作区。" }),
      event({ kind: "tool_start", toolName: "bash" }),
      event({ kind: "tool_end", toolName: "bash", output: "ok" }),
      event({ kind: "text", output: "看完了，目录就这些。" }),
    ];
    expect(buildTimelineItems(events).map((item) => item.type)).toEqual(["text", "tool", "text"]);
  });

  test("子智能体说的话不进主时间轴（它归在那个子任务分组里）", () => {
    const events = [
      event({ kind: "subagent_start", toolName: "task", subagentId: "s1" }),
      event({ kind: "text", output: "子智能体内部的自言自语", subagentId: "s1" }),
      event({ kind: "subagent_end", toolName: "task", subagentId: "s1", output: "结论" }),
    ];
    const items = buildTimelineItems(events);
    expect(items.map((item) => item.type)).toEqual(["subagent"]);
  });

  test("flushedTextChars：只算已落成事件的主线正文（尾巴切片的起点）", () => {
    expect(flushedTextChars([])).toBe(0);
    expect(
      flushedTextChars([
        event({ kind: "text", output: "abc" }),
        event({ kind: "tool_start", toolName: "bash" }),
        event({ kind: "text", output: "内部的话", subagentId: "s1" }),
      ]),
    ).toBe(3);
  });
});
