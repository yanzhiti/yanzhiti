import { describe, expect, test } from "bun:test";

import { useMarkdownDocStore } from "./markdown-doc";

describe("MD 编辑器的一次性内容传递", () => {
  test("从聊天消息带过来的内容只被消费一次", () => {
    useMarkdownDocStore.getState().openFromMessage({
      content: "# 来自消息",
      title: "消息标题",
      fromMessage: true,
    });
    const first = useMarkdownDocStore.getState().takePending();
    expect(first?.content).toBe("# 来自消息");
    expect(first?.fromMessage).toBe(true);

    // 第二次拿不到：刷新页面不会反复覆盖用户正在写的东西。
    expect(useMarkdownDocStore.getState().takePending()).toBeNull();
    expect(useMarkdownDocStore.getState().pending).toBeNull();
  });

  test("没有待传内容时返回 null", () => {
    useMarkdownDocStore.setState({ pending: null });
    expect(useMarkdownDocStore.getState().takePending()).toBeNull();
  });
});
