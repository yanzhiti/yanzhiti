/**
 * 压缩守卫单测：抽指令、比对缺失、补回文案。
 *
 * 与 `agent-compaction.test.ts` 同一约定 —— 纯函数、喂普通对象，不碰数据库。
 */
import { describe, expect, test } from "bun:test";

import {
  extractKeyInstructions,
  findMissingInstructions,
  instructionKey,
  keyInstructionAnchor,
  keyInstructionReminder,
  mergeRecoveredInstructions,
  messageText,
  newlyLostInstructions,
  type RoughMessage,
} from "./agent-compaction-guard";

/** 把纯文本包装成一条 user 消息（正文用 [{type:"text"}] 形态，与运行时一致）。 */
const user = (text: string): RoughMessage => ({ role: "user", content: [{ type: "text", text }] });
const assistant = (text: string): RoughMessage => ({
  role: "assistant",
  content: [{ type: "text", text }],
});

describe("messageText：两种 content 形态都能取到文本", () => {
  test("字符串与 text 块都算数", () => {
    expect(messageText({ role: "user", content: "直接是字符串" })).toBe("直接是字符串");
    expect(messageText({ role: "user", content: [{ type: "text", text: "块形态" }] })).toBe(
      "块形态",
    );
  });

  test("缺字段 / 非文本块退化成空串而不是抛错", () => {
    expect(messageText({})).toBe("");
    expect(messageText({ role: "user", content: [{ type: "toolCall" }] })).toBe("");
  });
});

describe("extractKeyInstructions：抽出任务陈述与硬约束", () => {
  test("第一条用户消息是任务陈述", () => {
    const items = extractKeyInstructions([user("把项目跑起来"), user("继续")]);
    expect(items[0]).toEqual({ kind: "task", text: "把项目跑起来" });
  });

  test("带约束信号词的整句被识别为约束", () => {
    const items = extractKeyInstructions([user("重构这个模块。不要修改数据库 schema。")]);
    const constraints = items.filter((item) => item.kind === "constraint");
    expect(constraints).toHaveLength(1);
    expect(constraints[0]!.text).toBe("不要修改数据库 schema");
  });

  test("英文约束 likewise 认得（never / must / only）", () => {
    const items = extractKeyInstructions([user("Refactor it. never touch the database.")]);
    expect(items.some((item) => item.kind === "constraint" && /never/i.test(item.text))).toBe(true);
  });

  test("没有约束词的用户消息不产出约束（避免整段搬回去）", () => {
    const items = extractKeyInstructions([user("看一下这个文件讲了什么")]);
    expect(items.filter((item) => item.kind === "constraint")).toHaveLength(0);
  });

  test("助手消息里的指令不算（只认用户说的）", () => {
    const items = extractKeyInstructions([assistant("必须保证兼容")]);
    expect(items.filter((item) => item.kind === "constraint")).toHaveLength(0);
  });

  test("同一句重复出现只留一条", () => {
    const items = extractKeyInstructions([user("不要动数据库"), user("再说一遍：不要动数据库")]);
    expect(items.filter((item) => item.kind === "constraint")).toHaveLength(1);
  });
});

describe("findMissingInstructions：比对压缩前后", () => {
  test("压缩后指令还在 → 判定没丢", () => {
    const before = [user("把项目跑起来。不要修改数据库。")];
    const after = [user("把项目跑起来。不要修改数据库。"), assistant("好的")];
    expect(findMissingInstructions(before, after)).toHaveLength(0);
  });

  test("压缩把任务陈述整段丢了 → 判定丢失", () => {
    const before = [user("把项目跑起来"), user("继续")];
    const after = [user("继续"), assistant("好的")];
    const missing = findMissingInstructions(before, after);
    expect(missing.some((item) => item.kind === "task")).toBe(true);
  });

  test("摘要改写成同义说法也会判丢（宁可多补，不可漏判）", () => {
    const before = [user("不要修改数据库 schema")];
    const after = [user("之前要求保持数据结构稳定"), assistant("明白")];
    const missing = findMissingInstructions(before, after);
    expect(missing.some((item) => item.kind === "constraint")).toBe(true);
  });

  test("压缩后上下文为空 → 全部算丢", () => {
    const before = [user("把项目跑起来。不要动数据库。")];
    expect(findMissingInstructions(before, [])).toHaveLength(2);
  });
});

describe("keyInstructionReminder：补回文案", () => {
  test("没有缺失时返回空串（不要凭空插一句废话）", () => {
    expect(keyInstructionReminder([])).toBe("");
  });

  test("文案里原样带上任务与约束，且标明来源", () => {
    const text = keyInstructionReminder([
      { kind: "task", text: "把项目跑起来" },
      { kind: "constraint", text: "不要修改数据库 schema" },
    ]);
    expect(text).toContain("压缩守卫");
    expect(text).toContain("把项目跑起来");
    expect(text).toContain("不要修改数据库 schema");
  });
});

describe("守卫锚定：跨请求只报一次警", () => {
  // 2026-11-19 用户日志的实机场景：摘要路径把任务陈述整段改写掉，守卫每轮
  // 重新发现同一条"丢失"，12 分钟刷了 10 条 guard_recovered（全是同一对）。
  const missing = [
    { kind: "task" as const, text: "把项目跑起来" },
    { kind: "constraint" as const, text: "不要修改数据库 schema" },
  ];

  test("首次丢失：没有台账时全部算新丢", () => {
    expect(newlyLostInstructions(missing, undefined)).toHaveLength(2);
    expect(newlyLostInstructions(missing, [])).toHaveLength(2);
  });

  test("已补回过的不再算新丢（不再重复报警）", () => {
    const recovered = mergeRecoveredInstructions(undefined, missing);
    expect(newlyLostInstructions(missing, recovered)).toHaveLength(0);
  });

  test("同一条指令换写法（空白/标点/大小写）仍算同一条", () => {
    const recovered = [{ kind: "constraint" as const, text: "不要修改数据库schema！" }];
    expect(
      newlyLostInstructions([{ kind: "constraint", text: "不要修改数据库 schema" }], recovered),
    ).toHaveLength(0);
  });

  test("新约束进来照常算新丢，已有条目不受影响", () => {
    const recovered = mergeRecoveredInstructions(undefined, missing);
    const next = [...missing, { kind: "constraint" as const, text: "只在 src/ 下改动" }];
    const newly = newlyLostInstructions(next, recovered);
    expect(newly).toHaveLength(1);
    expect(newly[0]!.text).toBe("只在 src/ 下改动");
    expect(mergeRecoveredInstructions(recovered, next)).toHaveLength(3);
  });

  test("merge 对空 missing 是恒等的（不凭空造条目）", () => {
    const recovered = [{ kind: "task" as const, text: "任务" }];
    expect(mergeRecoveredInstructions(recovered, [])).toBe(recovered);
    expect(mergeRecoveredInstructions(undefined, [])).toEqual([]);
  });

  test("锚定区文案：任务与约束原样保留、标明来源", () => {
    const text = keyInstructionAnchor(missing);
    expect(text).toContain("压缩守卫锚定");
    expect(text).toContain("原始任务：把项目跑起来");
    expect(text).toContain("约束：不要修改数据库 schema");
  });

  test("锚定区文案：空清单返回空串（摘要消息不加尾巴）", () => {
    expect(keyInstructionAnchor(undefined)).toBe("");
    expect(keyInstructionAnchor([])).toBe("");
  });

  test("锚定后的指令在压缩后上下文里能被守卫认出（闭合循环）", () => {
    // 锚定区拼进摘要消息 → findMissingInstructions 对同一批 before 不再报丢。
    // 走真实抽取（task 的原文本是整条首条消息，不是手写的短句）。
    const before = [user("把项目跑起来。不要修改数据库 schema。")];
    const lost = findMissingInstructions(before, [user("## 目标\n（无）")]);
    expect(lost.length).toBeGreaterThan(0);
    const summaryMessage = `（上下文自动压缩：…）\n## 目标\n（无）\n\n${keyInstructionAnchor(lost)}`;
    expect(
      findMissingInstructions(before, [{ role: "user", content: summaryMessage }]),
    ).toHaveLength(0);
  });

  test("instructionKey 的种类参与判重（task 与 constraint 不互吞）", () => {
    expect(instructionKey({ kind: "task", text: "跑" })).not.toBe(
      instructionKey({ kind: "constraint", text: "跑" }),
    );
  });
});
