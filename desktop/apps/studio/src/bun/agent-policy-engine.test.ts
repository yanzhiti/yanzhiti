/**
 * 外置策略引擎（agent-policy-engine.ts）单测。
 *
 * 测条件匹配、规则评估、模式切换。
 */
import { beforeAll, describe, expect, test } from "bun:test";

import { updateSettings } from "./db/settings";
import {
  evaluatePolicy,
  loadPolicyRules,
  matchesCondition,
  policyMode,
  savePolicyRules,
  getPolicyEngineState,
  type PolicyRule,
} from "./agent-policy-engine";

const TEST_RULES: PolicyRule[] = [
  {
    id: "no-rm-rf-root",
    description: "禁止递归删除根目录",
    enabled: true,
    condition: { tool: "bash", paramPattern: { command: "rm\\s+-rf?\\s+/" } },
    action: "deny",
    message: "禁止递归删除根目录",
  },
  {
    id: "ask-before-delete",
    description: "删除文件前需要确认",
    enabled: true,
    condition: { tool: "delete_file" },
    action: "ask",
    message: "删除文件需要确认",
  },
];

beforeAll(() => {
  savePolicyRules(TEST_RULES);
});

describe("policyMode", () => {
  test("默认 off", () => {
    updateSettings({ POLICY_ENGINE_MODE: "off" });
    expect(policyMode()).toBe("off");
  });

  test("enforce 模式", () => {
    updateSettings({ POLICY_ENGINE_MODE: "enforce" });
    expect(policyMode()).toBe("enforce");
    updateSettings({ POLICY_ENGINE_MODE: "off" });
  });
});

describe("matchesCondition", () => {
  test("工具名匹配", () => {
    expect(matchesCondition({ tool: "bash", params: {} }, { tool: "bash" })).toBe(true);
    expect(matchesCondition({ tool: "bash", params: {} }, { tool: "read_file" })).toBe(false);
  });

  test("参数模式匹配", () => {
    expect(
      matchesCondition(
        { tool: "bash", params: { command: "rm -rf /" } },
        { tool: "bash", paramPattern: { command: "rm\\s+-rf?\\s+/" } },
      ),
    ).toBe(true);
    expect(
      matchesCondition(
        { tool: "bash", params: { command: "ls -la" } },
        { tool: "bash", paramPattern: { command: "rm\\s+-rf?\\s+/" } },
      ),
    ).toBe(false);
  });

  test("无工具名条件匹配所有", () => {
    expect(matchesCondition({ tool: "any", params: {} }, {})).toBe(true);
  });
});

describe("evaluatePolicy", () => {
  test("off 模式始终 allow", () => {
    updateSettings({ POLICY_ENGINE_MODE: "off" });
    const decision = evaluatePolicy({ tool: "bash", params: { command: "rm -rf /" } });
    expect(decision.action).toBe("allow");
    expect(decision.ruleId).toBeNull();
  });

  test("enforce 模式匹配 deny 规则", () => {
    updateSettings({ POLICY_ENGINE_MODE: "enforce" });
    const decision = evaluatePolicy({ tool: "bash", params: { command: "rm -rf /" } });
    expect(decision.action).toBe("deny");
    expect(decision.ruleId).toBe("no-rm-rf-root");
    updateSettings({ POLICY_ENGINE_MODE: "off" });
  });

  test("enforce 模式匹配 ask 规则", () => {
    updateSettings({ POLICY_ENGINE_MODE: "enforce" });
    const decision = evaluatePolicy({ tool: "delete_file", params: { path: "/tmp/test" } });
    expect(decision.action).toBe("ask");
    expect(decision.ruleId).toBe("ask-before-delete");
    updateSettings({ POLICY_ENGINE_MODE: "off" });
  });

  test("enforce 模式无匹配返回 allow", () => {
    updateSettings({ POLICY_ENGINE_MODE: "enforce" });
    const decision = evaluatePolicy({ tool: "read_file", params: { path: "/tmp/test" } });
    expect(decision.action).toBe("allow");
    expect(decision.ruleId).toBeNull();
    updateSettings({ POLICY_ENGINE_MODE: "off" });
  });

  test("shadow 模式始终 allow 但记录匹配", () => {
    updateSettings({ POLICY_ENGINE_MODE: "shadow" });
    const decision = evaluatePolicy({ tool: "bash", params: { command: "rm -rf /" } });
    expect(decision.action).toBe("allow");
    expect(decision.ruleId).toBe("no-rm-rf-root");
    updateSettings({ POLICY_ENGINE_MODE: "off" });
  });
});

describe("loadPolicyRules / savePolicyRules", () => {
  test("保存和加载", () => {
    const rules: PolicyRule[] = [
      {
        id: "test-rule",
        description: "测试规则",
        enabled: true,
        condition: { tool: "bash" },
        action: "deny",
      },
    ];
    savePolicyRules(rules);
    const loaded = loadPolicyRules();
    expect(loaded.length).toBeGreaterThanOrEqual(1);
    expect(loaded.some((r) => r.id === "test-rule")).toBe(true);
  });
});

describe("getPolicyEngineState", () => {
  test("返回完整状态", () => {
    updateSettings({ POLICY_ENGINE_MODE: "enforce" });
    const state = getPolicyEngineState();
    expect(state.mode).toBe("enforce");
    expect(state.ruleCount).toBeGreaterThan(0);
    updateSettings({ POLICY_ENGINE_MODE: "off" });
  });
});
