/**
 * 端到端测试：Work2Skill 完整流程。
 *
 * 模拟：创建录制 → 添加步骤 → 保存 → 构建证据索引 → 生成提示词。
 * （不调网关，因为测试环境没有 03 网关运行。）
 */
import { describe, test, expect } from "bun:test";
import { existsSync } from "fs";
import { join } from "path";
import { createStep, createRecording, loadRecording } from "./work2skill/recorder/terminal-history";
import { buildEvidenceIndex } from "./work2skill/recorder/evidence-index";
import { buildInductionPrompt } from "./work2skill/induction/prompt";
import { validateSkillId, writeSkillToCentralRepo } from "./work2skill/skill-writer";
import { useIsolatedCentralRepo } from "./test-support/isolated-central-repo";

/** 隔离用的中央技能库目录（测试产物只能落在这里）。 */
const isolatedRepo = useIsolatedCentralRepo();

describe("Work2Skill 端到端", () => {
  test("完整流程: 录制 → 证据 → 提示词 → 技能写入", () => {
    // 1. 模拟终端操作录制
    const steps = [
      createStep("cd /project", "", Date.now(), 100, 0),
      createStep("git pull origin main", "Updating... Fast-forward", Date.now(), 2000, 0),
      createStep("bun install", "Resolving... Saved lockfile", Date.now(), 5000, 0),
      createStep("bun run build", "Build successful", Date.now(), 3000, 0),
      createStep("bun test", "10 tests passed", Date.now(), 4000, 0),
    ];

    // 2. 创建录制
    const recording = createRecording(
      `e2e-test-${Date.now()}`,
      "项目构建部署流程",
      steps,
      Date.now() - 15000,
    );
    expect(recording.steps.length).toBe(5);
    expect(recording.title).toBe("项目构建部署流程");

    // 3. 构建证据索引
    const evidence = buildEvidenceIndex(recording.steps);
    expect(evidence.totalSteps).toBe(5);
    expect(evidence.allSignals).toContain("success");
    expect(evidence.failedSteps.length).toBe(0); // 全部成功

    // 4. 生成归纳提示词
    const { system, user } = buildInductionPrompt(evidence, recording.title);
    expect(system).toContain("技能归纳专家");
    expect(user).toContain("git pull");
    expect(user).toContain("bun install");
    expect(user).toContain("bun test");
    expect(user).toContain("项目构建部署流程");

    // 5. 模拟归纳输出（不调网关）
    const skillContent = `# 项目构建部署

> 从 git 拉取代码并构建测试的标准化流程

## 适用场景
- 需要更新项目代码并验证构建
- CI/CD 流程的本地预检

## 步骤
1. 进入项目目录: \`cd <项目目录>\`
2. 拉取最新代码: \`git pull origin <分支名>\`
3. 安装依赖: \`bun install\`
4. 构建项目: \`bun run build\`
5. 运行测试: \`bun test\`

## 完成检查
- git pull 输出 "Fast-forward" 或 "Already up to date"
- bun install 输出 "Saved lockfile"
- bun run build 输出 "Build successful"
- bun test 输出 "tests passed"

## 常见问题
- 如果 git pull 失败：检查分支名和网络
- 如果 bun install 失败：检查 package.json 依赖版本
`;

    // 6. 写入中央技能库（模拟人工批准后）
    const skillId = "project-build-deploy";
    expect(validateSkillId(skillId)).toBe(true);
    const writeResult = writeSkillToCentralRepo(skillId, "项目构建部署", skillContent);
    expect(writeResult.ok).toBe(true);
    // 产物必须落在隔离目录里，不能写进用户真实的 ~/.agents/skills
    expect(existsSync(join(isolatedRepo, skillId, "SKILL.md"))).toBe(true);

    // 7. 验证录制可重新加载
    const loaded = loadRecording(recording.id);
    expect(loaded).not.toBeNull();
    expect(loaded!.steps.length).toBe(5);
  });

  test("失败步骤也能被正确归纳", () => {
    const steps = [
      createStep("npm install", "added 100 packages", Date.now(), 1000, 0),
      createStep("npm run build", "Error: Cannot find module 'foo'", Date.now(), 1000, 1),
      createStep("npm install foo", "added 1 package", Date.now(), 500, 0),
      createStep("npm run build", "Build successful", Date.now(), 2000, 0),
    ];

    const evidence = buildEvidenceIndex(steps);
    expect(evidence.failedSteps).toContain(1);
    expect(evidence.allSignals).toContain("error");
    expect(evidence.allSignals).toContain("success");

    const { user } = buildInductionPrompt(evidence, "修复构建失败");
    expect(user).toContain("失败步骤");
  });
});
