/**
 * 闭环回归测试：模拟后端 GET /chats/{id} 返回的真实消息结构，
 * 验证 convertMessages 在"刷新后重新加载历史"场景下不会丢失内容
 * （历史上曾表现为前端只剩 "…" 三个点）。
 *
 * 后端 getChat 返回的 content 是 ContentItem 数组，形如
 * [{ type: "text", text: "..." }]。这里循环 100 轮（多轮深聊）构造这种
 * 结构，断言每轮 user/assistant 文本都能被完整提取、卡片数量与角色顺序正确。
 */
import { describe, it, expect } from "vitest";

import {
  convertMessages,
  buildUserCard,
  buildResponseCard,
  toOutputMessage,
} from "../messageConverters";
import type { Message } from "@/api";

// 后端真实 content 结构：ContentItem 数组
const textContent = (text: string) =>
  [{ type: "text", text, status: "completed" }] as unknown as Message["content"];

// 从一张 user 卡片中还原用户文本（与前端 MessageCard 的提取逻辑等价）
function extractUserText(card: ReturnType<typeof buildUserCard>): string {
  const input = card.cards?.[0].data?.input;
  if (!input) return "";
  return input
    .map((m: any) => {
      const c = m.content;
      if (typeof c === "string") return c;
      if (Array.isArray(c)) {
        return c
          .map((item) =>
            item && typeof item === "object" && "text" in item
              ? ((item as { text?: string }).text || "")
              : "",
          )
          .join("");
      }
      if (c && typeof c === "object" && "text" in c) {
        return (c as { text?: string }).text || "";
      }
      return "";
    })
    .join("");
}

// 从一张 assistant 卡片中还原助手文本
function extractAssistantText(
  card: ReturnType<typeof buildResponseCard>,
): string {
  const output = card.cards?.[0].data?.output;
  if (!Array.isArray(output)) return "";
  return output
    .map((m) => {
      const c = (m as { content?: unknown }).content;
      if (typeof c === "string") return c;
      if (Array.isArray(c)) {
        return c
          .map((item) =>
            item && typeof item === "object" && "text" in item
              ? ((item as { text?: string }).text || "")
              : "",
          )
          .join("");
      }
      return "";
    })
    .join("");
}

describe("convertMessages 刷新后历史加载闭环（100 轮）", () => {
  it("100 轮对话：content 为 ContentItem 数组时不丢失任何文本", () => {
    const rounds = 100;
    const backendMessages: Message[] = [];

    for (let i = 1; i <= rounds; i++) {
      backendMessages.push({
        id: `u-${i}`,
        role: "user",
        content: textContent(`用户第 ${i} 轮问题，包含中文与标点。`),
      } as Message);
      backendMessages.push({
        id: `a-${i}`,
        role: "assistant",
        content: textContent(
          `助手第 ${i} 轮回复，这是一段较长的回答内容，用于验证刷新后历史完整渲染，绝不降级成 "…"。`,
        ),
      } as Message);
    }

    const cards = convertMessages(backendMessages);

    // 每轮 user/assistant 交替，应产生 2*rounds 张卡片。
    expect(cards.length).toBe(rounds * 2);

    for (let i = 1; i <= rounds; i++) {
      const userCard = cards[(i - 1) * 2];
      const assistantCard = cards[(i - 1) * 2 + 1];

      expect(userCard.role).toBe("user");
      const userText = extractUserText(
        userCard as ReturnType<typeof buildUserCard>,
      );
      expect(userText).toContain(`用户第 ${i} 轮问题`);
      expect(userText).not.toBe("");
      expect(userText).not.toBe("…");

      expect(assistantCard.role).toBe("assistant");
      const assistantText = extractAssistantText(
        assistantCard as ReturnType<typeof buildResponseCard>,
      );
      expect(assistantText).toContain(`助手第 ${i} 轮回复`);
      expect(assistantText).not.toBe("");
      expect(assistantText).not.toBe("…");
    }
  });

  it("混合长内容 + 空文本边界：空 content 不应静默降级成字面 '…'", () => {
    const msgs: Message[] = [
      {
        id: "u1",
        role: "user",
        content: textContent("正常问题"),
      } as Message,
      {
        id: "a1",
        role: "assistant",
        content: [
          { type: "image", image_url: "/x.png" },
        ] as unknown as Message["content"],
      } as Message,
      {
        id: "a2",
        role: "assistant",
        content: textContent("第二条助手回复") as unknown as Message["content"],
      } as Message,
    ];

    const cards = convertMessages(msgs);
    expect(cards.length).toBe(2); // user + 合并的 assistant 卡片
    const assistantText = extractAssistantText(
      cards[1] as ReturnType<typeof buildResponseCard>,
    );
    // 第一条 assistant 无文本（仅图片），第二条有文本
    expect(assistantText).toBe("第二条助手回复");
    expect(toOutputMessage(msgs[2]).role).toBe("assistant");
  });
});
