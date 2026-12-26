import { describe, it, expect } from "bun:test";
import { extractAgentUIBlocks, AGENT_UI_FENCE } from "./agent-ui";

describe("agent-ui extractAgentUIBlocks", () => {
  it("纯文本无 UI 块", () => {
    const { blocks, remaining } = extractAgentUIBlocks("hello world");
    expect(blocks.length).toBe(0);
    expect(remaining).toBe("hello world");
  });

  it("提取单个 card 块", () => {
    const text =
      "前面\n```" +
      AGENT_UI_FENCE +
      '\n{"type":"card","props":{"title":"T","content":"C"}}\n```\n后面';
    const { blocks, remaining } = extractAgentUIBlocks(text);
    expect(blocks.length).toBe(1);
    expect(blocks[0]!.type).toBe("card");
    expect((blocks[0]!.props as { title: string }).title).toBe("T");
    expect(remaining).toContain("前面");
    expect(remaining).toContain("后面");
    expect(remaining).not.toContain("agent-ui");
  });

  it("提取多个 UI 块", () => {
    const text =
      "```" +
      AGENT_UI_FENCE +
      '\n{"type":"badges","props":{"badges":[{"label":"a"}]}}\n```\n中间\n```' +
      AGENT_UI_FENCE +
      '\n{"type":"progress","props":{"value":50,"max":100}}\n```';
    const { blocks, remaining } = extractAgentUIBlocks(text);
    expect(blocks.length).toBe(2);
    expect(blocks[0]!.type).toBe("badges");
    expect(blocks[1]!.type).toBe("progress");
    expect(remaining).toContain("中间");
  });

  it("非法 JSON 降级为代码块", () => {
    const text = "```" + AGENT_UI_FENCE + "\nnot json\n```\n";
    const { blocks, remaining } = extractAgentUIBlocks(text);
    expect(blocks.length).toBe(0);
    expect(remaining).toContain("agent-ui");
    expect(remaining).toContain("not json");
  });

  it("缺少 type 字段降级", () => {
    const text = "```" + AGENT_UI_FENCE + '\n{"props":{}}\n```\n';
    const { blocks, remaining } = extractAgentUIBlocks(text);
    expect(blocks.length).toBe(0);
    expect(remaining).toContain("agent-ui");
  });

  it("table 块", () => {
    const text =
      "```" +
      AGENT_UI_FENCE +
      '\n{"type":"table","props":{"columns":["a","b"],"rows":[["1","2"]]}}\n```';
    const { blocks } = extractAgentUIBlocks(text);
    expect(blocks.length).toBe(1);
    expect(blocks[0]!.type).toBe("table");
    const props = blocks[0]!.props as { columns: string[]; rows: string[][] };
    expect(props.columns).toEqual(["a", "b"]);
    expect(props.rows[0]).toEqual(["1", "2"]);
  });

  it("空文本", () => {
    const { blocks, remaining } = extractAgentUIBlocks("");
    expect(blocks.length).toBe(0);
    expect(remaining).toBe("");
  });
});
