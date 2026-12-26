import { describe, expect, test } from "bun:test";

import { parseXmlToolCalls, stripXmlToolCalls } from "./agent-xml-toolcall";

describe("parseXmlToolCalls（Qwen XML 工具调用兜底解析）", () => {
  test("解析单个带换行的完整调用", () => {
    const text = `<tool_call>
<function=list_dir>
<parameter=path>apps/studio/src/bun/rpc</parameter>
</function>
</tool_call>`;
    const r = parseXmlToolCalls(text);
    expect(r.toolCalls).toEqual([
      { name: "list_dir", arguments: { path: "apps/studio/src/bun/rpc" } },
    ]);
    expect(r.consumed).toHaveLength(1);
  });

  test("解析紧凑空格格式的调用（真实日志样本）", () => {
    const text =
      "<tool_call> <function=read_file> <parameter=path> AGENTS.md </parameter> </function> </tool_call>";
    const r = parseXmlToolCalls(text);
    expect(r.toolCalls).toEqual([{ name: "read_file", arguments: { path: "AGENTS.md" } }]);
  });

  test("解析多参数：多行的值被 strip，函数名带点号", () => {
    const text = `<tool_call>
<function=read_file>
<parameter=path>
docs/architecture.md
</parameter>
<parameter=offset>
120
</parameter>
<parameter=limit>
260
</parameter>
</function>
</tool_call>`;
    const r = parseXmlToolCalls(text);
    expect(r.toolCalls).toEqual([
      {
        name: "read_file",
        arguments: { path: "docs/architecture.md", offset: 120, limit: 260 },
      },
    ]);
  });

  test("多个连续 tool_call 全部解析", () => {
    const text =
      "<tool_call><function=list_dir><parameter=path>a</parameter></function></tool_call>" +
      "<tool_call><function=bash><parameter=command>echo hi</parameter></function></tool_call>";
    const r = parseXmlToolCalls(text);
    expect(r.toolCalls).toEqual([
      { name: "list_dir", arguments: { path: "a" } },
      { name: "bash", arguments: { command: "echo hi" } },
    ]);
    expect(r.consumed).toHaveLength(2);
  });

  test("正文里夹带 XML 调用：只消费 XML 段，保留其余文字", () => {
    const text =
      "先看一下结构。<tool_call><function=list_dir><parameter=path>x</parameter></function></tool_call>再汇总。";
    const r = parseXmlToolCalls(text);
    expect(r.toolCalls).toHaveLength(1);
    expect(stripXmlToolCalls(text, r.consumed)).toBe("先看一下结构。再汇总。");
  });

  test("无闭合标签 → 不解析（视为正文，避免误伤）", () => {
    const text = "<tool_call>\n<function=bash>\n<parameter=command>echo hi";
    const r = parseXmlToolCalls(text);
    expect(r.toolCalls).toHaveLength(0);
  });

  test("有 tool_call 壳但没有 function= → 不解析", () => {
    const text = "<tool_call>这不是一个真的调用</tool_call>";
    const r = parseXmlToolCalls(text);
    expect(r.toolCalls).toHaveLength(0);
  });

  test("普通正文/完成语不误判", () => {
    expect(parseXmlToolCalls("我已经完成了所有修改。").toolCalls).toHaveLength(0);
    expect(parseXmlToolCalls("<tool_call> 是工具调用的标签").toolCalls).toHaveLength(0);
  });

  test("参数值中的布尔/null/JSON 对象按类型解析", () => {
    const text =
      '<tool_call><function=set_flag><parameter=force>true</parameter><parameter=opts>{"a":1}</parameter></function></tool_call>';
    const r = parseXmlToolCalls(text);
    expect(r.toolCalls[0]!.arguments).toEqual({ force: true, opts: { a: 1 } });
  });

  test("空输入安全", () => {
    expect(parseXmlToolCalls("").toolCalls).toHaveLength(0);
    expect(parseXmlToolCalls("hello").toolCalls).toHaveLength(0);
  });
});
