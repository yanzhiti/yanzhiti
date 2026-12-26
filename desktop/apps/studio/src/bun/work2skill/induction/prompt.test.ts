/**
 * 测试：归纳提示词构建。
 */
import { describe, test, expect } from "bun:test";
import { buildInductionPrompt } from "./prompt";
import { buildEvidenceIndex } from "../recorder/evidence-index";
import { createStep } from "../recorder/terminal-history";

describe("induction prompt", () => {
  test("buildInductionPrompt: 生成系统提示和用户提示", () => {
    const steps = [
      createStep(
        "git clone https://example.com/repo.git",
        "Cloning into repo...",
        Date.now(),
        2000,
        0,
      ),
      createStep("cd repo && bun install", "Resolving... Saved lockfile", Date.now(), 3000, 0),
      createStep("bun test", "3 tests passed", Date.now(), 5000, 0),
    ];
    const evidence = buildEvidenceIndex(steps);
    const { system, user } = buildInductionPrompt(evidence, "项目初始化流程");

    expect(system).toContain("技能归纳专家");
    expect(system).toContain("泛化实例值");
    expect(system).toContain("保留关系规则");

    expect(user).toContain("项目初始化流程");
    expect(user).toContain("git clone");
    expect(user).toContain("bun install");
    expect(user).toContain("bun test");
  });
});
