/**
 * 测试：技能写入中央库。
 */
import { describe, test, expect } from "bun:test";
import { existsSync } from "fs";
import { join } from "path";
import { validateSkillId, writeSkillToCentralRepo, getCentralRepoDir } from "./skill-writer";
import { setCentralRepoPath } from "../skills/central-repo";
import { useIsolatedCentralRepo } from "../test-support/isolated-central-repo";

/** 隔离用的中央技能库目录（测试产物只能落在这里）。 */
const isolatedRepo = useIsolatedCentralRepo();

describe("skill-writer", () => {
  test("validateSkillId: 合法 ID", () => {
    expect(validateSkillId("deploy-app")).toBe(true);
    expect(validateSkillId("test123")).toBe(true);
    expect(validateSkillId("a")).toBe(true);
  });

  test("validateSkillId: 非法 ID", () => {
    expect(validateSkillId("Deploy-App")).toBe(false); // 大写
    expect(validateSkillId("deploy_app")).toBe(false); // 下划线
    expect(validateSkillId("deploy/app")).toBe(false); // 斜杠
    expect(validateSkillId("../etc")).toBe(false); // 路径遍历
    expect(validateSkillId("-deploy")).toBe(false); // 开头连字符
    expect(validateSkillId("deploy-")).toBe(false); // 结尾连字符
  });

  test("getCentralRepoDir: 设置覆盖时返回覆盖目录", () => {
    expect(getCentralRepoDir()).toBe(isolatedRepo);
  });

  test("getCentralRepoDir: 未设置覆盖时返回 ~/.agents/skills", () => {
    // 清掉覆盖才能验默认路径；验完立刻装回来，别影响后续用例。
    setCentralRepoPath("");
    try {
      const dir = getCentralRepoDir();
      expect(dir).toContain(".agents");
      expect(dir).toContain("skills");
    } finally {
      setCentralRepoPath(isolatedRepo);
    }
  });

  test("writeSkillToCentralRepo: 写入技能", () => {
    const content = "# 测试技能\n\n> 这是一个测试\n\n## 步骤\n\n1. 做事 A\n2. 做事 B\n";
    const result = writeSkillToCentralRepo("test-skill-001", "测试技能", content);
    expect(result.ok).toBe(true);
    // 产物必须落在隔离目录里，不能写进用户真实的 ~/.agents/skills
    expect(existsSync(join(isolatedRepo, "test-skill-001", "SKILL.md"))).toBe(true);
  });

  test("writeSkillToCentralRepo: 拒绝非法 ID", () => {
    const result = writeSkillToCentralRepo("../etc/passwd", "恶意", "# evil");
    expect(result.ok).toBe(false);
    expect(result.error).toBeDefined();
  });
});
