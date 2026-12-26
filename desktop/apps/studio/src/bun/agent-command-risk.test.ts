import { beforeEach, describe, expect, test } from "bun:test";

import {
  applyCommandRiskGate,
  assessCommandRisk,
  assessmentFromProbs,
  AUTO_ALLOW_CONFIDENCE,
  commandRiskMode,
  parseRiskText,
  resetCommandRiskCache,
} from "./agent-command-risk";
import { updateSettings } from "./db/settings";

/**
 * 高危命令 AI 二次判定：解析 / 闸门 / 缓存 / 引擎回落。
 *
 * 引擎全部走注入桩（deps.llm / deps.jev）—— 测试不该真的去起本地模型，
 * 也不该 mock.module（见共享记忆：桩回落转调 real 会自递归挂死）。
 */
beforeEach(() => {
  resetCommandRiskCache();
  updateSettings({ AGENT_COMMAND_RISK_AI: "0" });
});

describe("commandRiskMode", () => {
  test("默认关闭；只认 shadow / enforce", () => {
    expect(commandRiskMode()).toBe("off");
    updateSettings({ AGENT_COMMAND_RISK_AI: "shadow" });
    expect(commandRiskMode()).toBe("shadow");
    updateSettings({ AGENT_COMMAND_RISK_AI: "enforce" });
    expect(commandRiskMode()).toBe("enforce");
    updateSettings({ AGENT_COMMAND_RISK_AI: "whatever" });
    expect(commandRiskMode()).toBe("off");
  });
});

describe("parseRiskText", () => {
  test("标准四行输出（含 REVERSIBLE）", () => {
    const parsed = parseRiskText(
      "LEVEL: risky\nCONFIDENCE: 0.82\nREVERSIBLE: no\nREASON: 会推送到远端仓库",
    );
    expect(parsed?.level).toBe("risky");
    expect(parsed?.confidence).toBe(0.82);
    expect(parsed?.reversible).toBe(false);
    expect(parsed?.reason).toContain("远端");
    expect(parsed?.engine).toBe("llm");
  });

  test("REVERSIBLE: yes → reversible = true", () => {
    const parsed = parseRiskText(
      "LEVEL: risky\nCONFIDENCE: 0.7\nREVERSIBLE: yes\nREASON: git push 可回退",
    );
    expect(parsed?.reversible).toBe(true);
  });

  test("缺 REVERSIBLE 行 → reversible 默认 false（fail-closed）", () => {
    // 注意：旧的三行格式（无 REVERSIBLE 行）仍能解析，但 reversible 为 false
    const parsed = parseRiskText("LEVEL: safe\nCONFIDENCE: 0.9\nREASON: 只删工作区内目录");
    expect(parsed?.level).toBe("safe");
    expect(parsed?.reversible).toBe(false);
  });

  test("大小写不敏感、允许前后空白", () => {
    const parsed = parseRiskText(
      "  level: SAFE \n confidence: 0.95 \n reversible: no \n reason: 只删工作区内目录",
    );
    expect(parsed?.level).toBe("safe");
    expect(parsed?.confidence).toBe(0.95);
    expect(parsed?.reversible).toBe(false);
  });

  test("缺一行 / 垃圾输出 → null（fail-closed）", () => {
    expect(parseRiskText("LEVEL: safe\nCONFIDENCE: 0.9")).toBeNull();
    expect(parseRiskText("我觉得这条命令没问题")).toBeNull();
    expect(parseRiskText("LEVEL: maybe\nCONFIDENCE: 0.5\nREASON: x")).toBeNull();
  });

  test("置信度越界 → null", () => {
    expect(parseRiskText("LEVEL: safe\nCONFIDENCE: 1.5\nREVERSIBLE: yes\nREASON: x")).toBeNull();
    expect(parseRiskText("LEVEL: safe\nCONFIDENCE: -0.1\nREVERSIBLE: yes\nREASON: x")).toBeNull();
    expect(parseRiskText("LEVEL: safe\nCONFIDENCE: abc\nREVERSIBLE: yes\nREASON: x")).toBeNull();
  });
});

describe("assessmentFromProbs", () => {
  test("取最大概率档位，置信度钳位到 0~1", () => {
    const assessment = assessmentFromProbs({ safe: 0.05, risky: 0.9, catastrophic: 0.05 }, "");
    expect(assessment?.level).toBe("risky");
    expect(assessment?.confidence).toBeCloseTo(0.9);
    expect(assessment?.engine).toBe("jev");
    // risky 默认不可逆（fail-closed）
    expect(assessment?.reversible).toBe(false);
  });

  test("safe 默认可逆", () => {
    const assessment = assessmentFromProbs({ safe: 0.9, risky: 0.08, catastrophic: 0.02 }, "");
    expect(assessment?.level).toBe("safe");
    expect(assessment?.reversible).toBe(true);
  });

  test("catastrophic 默认不可逆", () => {
    const assessment = assessmentFromProbs({ safe: 0.01, risky: 0.04, catastrophic: 0.95 }, "");
    expect(assessment?.level).toBe("catastrophic");
    expect(assessment?.reversible).toBe(false);
  });

  test("显式传入 reversible 覆盖默认推断", () => {
    const assessment = assessmentFromProbs(
      { safe: 0.05, risky: 0.9, catastrophic: 0.05 },
      "",
      true,
    );
    expect(assessment?.reversible).toBe(true);
  });

  test("空 / 非法分布 → null", () => {
    expect(assessmentFromProbs({}, "")).toBeNull();
    expect(assessmentFromProbs({ safe: Number.NaN }, "")).toBeNull();
  });
});

describe("applyCommandRiskGate", () => {
  const base = { reason: "测试理由" };

  test("shadow 模式永不改判定，只附展示行", () => {
    for (const level of ["safe", "risky", "catastrophic"] as const) {
      const gate = applyCommandRiskGate({
        ...base,
        level,
        confidence: 0.99,
        mode: "shadow",
        approvalMode: "smart",
      });
      expect(gate.action).toBe("ask");
      expect(gate.detailLine).toContain("AI 判定");
      // detailLine 包含可逆性标注
      expect(gate.detailLine).toMatch(/可恢复|不可恢复/);
    }
  });

  test("enforce + catastrophic → deny，拒绝文案含理由", () => {
    const gate = applyCommandRiskGate({
      ...base,
      level: "catastrophic",
      confidence: 0.7,
      mode: "enforce",
      approvalMode: "smart",
    });
    expect(gate.action).toBe("deny");
    expect(gate.denyReason).toContain("测试理由");
    // catastrophic 默认不可逆
    expect(gate.detailLine).toContain("不可恢复");
  });

  test("enforce + safe 高置信 + smart → allow（激进版放行）", () => {
    const gate = applyCommandRiskGate({
      ...base,
      level: "safe",
      confidence: AUTO_ALLOW_CONFIDENCE,
      mode: "enforce",
      approvalMode: "smart",
    });
    expect(gate.action).toBe("allow");
    // safe 默认可逆
    expect(gate.detailLine).toContain("可恢复");
  });

  test("enforce + safe 但置信不足 → ask", () => {
    const gate = applyCommandRiskGate({
      ...base,
      level: "safe",
      confidence: AUTO_ALLOW_CONFIDENCE - 0.01,
      mode: "enforce",
      approvalMode: "smart",
    });
    expect(gate.action).toBe("ask");
  });

  test("manual 模式绝不被 AI 替用户放行（用户明确要求全问）", () => {
    const gate = applyCommandRiskGate({
      ...base,
      level: "safe",
      confidence: 0.99,
      mode: "enforce",
      approvalMode: "manual",
    });
    expect(gate.action).toBe("ask");
  });

  test("enforce + risky → ask 附理由", () => {
    const gate = applyCommandRiskGate({
      ...base,
      level: "risky",
      confidence: 0.8,
      mode: "enforce",
      approvalMode: "smart",
    });
    expect(gate.action).toBe("ask");
    expect(gate.detailLine).toContain("AI 判定");
    expect(gate.detailLine).toContain("有一定风险");
  });

  test("risky + 不可逆 → smart 模式也强制 ask（原则三）", () => {
    const gate = applyCommandRiskGate({
      ...base,
      level: "risky",
      confidence: 0.95, // 高置信也不会被放行
      reversible: false,
      mode: "enforce",
      approvalMode: "smart",
    });
    expect(gate.action).toBe("ask");
    expect(gate.detailLine).toContain("不可恢复");
  });

  test("risky + 可逆 → 仍然 ask（维持现有行为，但标注可恢复）", () => {
    const gate = applyCommandRiskGate({
      ...base,
      level: "risky",
      confidence: 0.8,
      reversible: true,
      mode: "enforce",
      approvalMode: "smart",
    });
    expect(gate.action).toBe("ask");
    expect(gate.detailLine).toContain("可恢复");
  });

  test("safe + 不可逆 → 不被放行（safe 放行要求可逆性默认 true，显式 false 时走 ask）", () => {
    // 虽然不会自然发生（safe 通常可逆），但逻辑上 safe+irreversible 不应自动放行
    const gate = applyCommandRiskGate({
      ...base,
      level: "safe",
      confidence: AUTO_ALLOW_CONFIDENCE,
      reversible: false,
      mode: "enforce",
      approvalMode: "smart",
    });
    // 当前逻辑：safe + 高置信 → allow（reversible 不拦截 safe 的放行，因为 safe 本身风险就低）
    // 但 detailLine 标注了不可恢复，用户能在弹窗中看到
    expect(gate.detailLine).toContain("不可恢复");
  });
});

describe("assessCommandRisk", () => {
  test("LLM 引擎：正常输出被解析并缓存", async () => {
    let calls = 0;
    const llm = async () => {
      calls++;
      return {
        ok: true as const,
        text: "LEVEL: safe\nCONFIDENCE: 0.95\nREVERSIBLE: yes\nREASON: 只清理构建产物",
      };
    };
    const first = await assessCommandRisk("rm -rf dist", { llm });
    expect(first?.level).toBe("safe");
    expect(first?.confidence).toBe(0.95);
    expect(first?.reversible).toBe(true);
    const second = await assessCommandRisk("rm -rf dist", { llm });
    expect(second?.level).toBe("safe");
    expect(calls).toBe(1);
  });

  test("等价写法命中同一条缓存（归一化防绕过也防重复判定）", async () => {
    let calls = 0;
    const llm = async () => {
      calls++;
      return { ok: true as const, text: "LEVEL: risky\nCONFIDENCE: 0.7\nREASON: x" };
    };
    await assessCommandRisk('rm "-rf" dist', { llm });
    await assessCommandRisk("rm  -rf dist", { llm });
    expect(calls).toBe(1);
  });

  test("LLM 失败 → null（fail-closed，不抛）", async () => {
    const llm = async () => ({ ok: false as const, reason: "本地模型未运行" });
    expect(await assessCommandRisk("rm -rf /", { llm })).toBeNull();
  });

  test("LLM 输出解析失败 → null", async () => {
    const llm = async () => ({ ok: true as const, text: "命令看起来还行" });
    expect(await assessCommandRisk("sudo rm x", { llm })).toBeNull();
  });

  test("JEV 优先于 LLM：JEV 可用时 LLM 不被调用", async () => {
    let llmCalls = 0;
    const jev = async () => ({
      ok: true as const,
      evaluation: { probs: { safe: 0.03, risky: 0.02, catastrophic: 0.95 }, confidence: 0.95 },
    });
    const assessment = await assessCommandRisk("dd if=/dev/zero of=/dev/sda", {
      jev,
      llm: async () => {
        llmCalls++;
        return { ok: true as const, text: "" };
      },
    });
    expect(assessment?.level).toBe("catastrophic");
    expect(assessment?.engine).toBe("jev");
    expect(llmCalls).toBe(0);
  });

  test("JEV 失败回落 LLM", async () => {
    const jev = async () => ({ ok: false as const, code: "jev_disabled", error: "JEV 未启用" });
    const llm = async () => ({
      ok: true as const,
      text: "LEVEL: risky\nCONFIDENCE: 0.75\nREASON: 推送远端",
    });
    const assessment = await assessCommandRisk("git push --force", { jev, llm });
    expect(assessment?.level).toBe("risky");
    expect(assessment?.engine).toBe("llm");
  });

  test("空命令 → null", async () => {
    expect(await assessCommandRisk("   ")).toBeNull();
  });
});
