import { describe, expect, test } from "bun:test";

import { gateSkillWrite } from "./write-gate";

/** 一个典型 SKILL.md：frontmatter（name/description/license）+ 三个章节。 */
const SAMPLE = `---
name: demo-skill
description: 用于门禁测试的示例技能
license: MIT
---

# 概述

这个技能演示门禁行为，包含足够的正文内容用于体量判定。

## 使用步骤

第一步，读取输入参数并校验合法性。
第二步，执行核心逻辑并记录结果。

## 注意事项

失败时最多重试 3 次，超过上限必须报告并停止。
`;

describe("G1 适用性", () => {
  test("新建文件（无原文）→ 内容门跳过直接放行", () => {
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: null,
      afterContent: "---\nname: fresh\n---\n\n# 新技能\n\n正文。\n",
    });
    expect(result.ok).toBe(true);
    expect(result.reasons).toEqual([]);
  });
});

describe("G2 frontmatter 完整（SKILL.md）", () => {
  test("正常改进（保留全部键与 name）→ 放行", () => {
    const improved = SAMPLE.replace(
      "第二步，执行核心逻辑并记录结果。",
      "第二步，执行核心逻辑，记录结果并附上耗时统计。",
    );
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: SAMPLE,
      afterContent: improved,
    });
    expect(result.ok).toBe(true);
  });

  test("frontmatter 键丢失（license 消失）→ 拒绝", () => {
    const stripped = SAMPLE.replace("license: MIT\n", "");
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: SAMPLE,
      afterContent: stripped,
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("frontmatter 键丢失");
    expect(result.reasons.join("")).toContain("license");
  });

  test("name 改名（冻结区）→ 拒绝", () => {
    const renamed = SAMPLE.replace("name: demo-skill", "name: renamed-skill");
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: SAMPLE,
      afterContent: renamed,
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("name 不许改");
  });

  test("frontmatter 未闭合 → 拒绝", () => {
    const broken = "---\nname: demo-skill\n# 概述\n\n正文\n";
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: SAMPLE,
      afterContent: broken,
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("frontmatter");
  });

  test("原文无 frontmatter、新文新增 → 放行（只拦丢失不拦新增）", () => {
    const plain = "# 概述\n\n正文若干。\n";
    const withFm = "---\nname: x\ndescription: y\n---\n\n# 概述\n\n正文若干。\n";
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: plain,
      afterContent: withFm,
    });
    expect(result.ok).toBe(true);
  });
});

describe("G3 章节保全（SKILL.md）", () => {
  test("章节凭空消失 → 拒绝", () => {
    const dropped = SAMPLE.split("## 注意事项")[0]! + "---\n";
    // 去掉尾部残留的 ---（来自 frontmatter 截断），只留两个章节
    const trimmed = SAMPLE.replace(/## 注意事项[\s\S]*$/, "").trimEnd();
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: SAMPLE,
      afterContent: trimmed,
    });
    void dropped;
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("章节凭空消失");
    expect(result.reasons.join("")).toContain("注意事项");
  });

  test("章节被掏成空壳（标题还在、内容没了）→ 拒绝", () => {
    const hollowed = SAMPLE.replace(/## 注意事项[\s\S]*?$/, "## 注意事项\n\n（待补充）\n");
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: SAMPLE,
      afterContent: hollowed,
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("空壳");
  });

  test("章节内容增补 + 新增章节 → 放行", () => {
    const enriched =
      SAMPLE.trimEnd() +
      "\n\n## 常见问题\n\n网络超时时应先检查本地代理配置，再检查远端服务状态。\n";
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: SAMPLE,
      afterContent: enriched,
    });
    expect(result.ok).toBe(true);
  });
});

describe("G4 体量保全（全部文本文件）", () => {
  test("复刻 poll_rsi 事故：35 行技能被截断重写成 4 行残骸 → 多门命中拒绝", () => {
    const wreck = "---\nname: demo-skill\n---\n\n（内容略）\n";
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: SAMPLE,
      afterContent: wreck,
    });
    expect(result.ok).toBe(false);
    const reasons = result.reasons.join("");
    expect(reasons).toContain("章节凭空消失");
    expect(reasons).toContain("缩水");
    // 体量门给出具体的缩水数字（对应 YANZHITI07 事故的"35 → 4 行"形态）
    expect(result.stats.beforeLines).toBeGreaterThan(result.stats.afterLines);
  });

  test("非 md 文件（脚本）行数缩水超 40% → 拒绝", () => {
    const before = Array.from({ length: 30 }, (_, i) => `print("step ${i}")`).join("\n");
    const after = Array.from({ length: 10 }, (_, i) => `print("step ${i}")`).join("\n");
    const result = gateSkillWrite({
      targetRel: "scripts/run.py",
      beforeContent: before,
      afterContent: after,
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("缩水");
  });

  test("非 md 文件正常修改（行数基本持平）→ 放行", () => {
    const before = Array.from({ length: 30 }, (_, i) => `print("step ${i}")`).join("\n");
    const after = Array.from({ length: 25 }, (_, i) => `print("step ${i} done")`).join("\n");
    const result = gateSkillWrite({
      targetRel: "scripts/run.py",
      beforeContent: before,
      afterContent: after,
    });
    expect(result.ok).toBe(true);
  });
});

describe("stats 与门明细", () => {
  test("结果携带行数与章节数统计（审计/前端展示用）", () => {
    const result = gateSkillWrite({
      targetRel: "SKILL.md",
      beforeContent: SAMPLE,
      afterContent: SAMPLE,
    });
    expect(result.ok).toBe(true);
    expect(result.stats.beforeLines).toBe(result.stats.afterLines);
    expect(result.stats.beforeSections).toBe(3); // 概述 / 使用步骤 / 注意事项
    expect(result.stats.afterSections).toBe(3);
    expect(result.checks.length).toBeGreaterThan(0);
    expect(result.checks.every((c) => c.ok)).toBe(true);
  });
});
