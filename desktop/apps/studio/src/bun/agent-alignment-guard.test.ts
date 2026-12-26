import { afterEach, describe, expect, test } from "bun:test";

import { loadCustomRules, passesCharter, checkAlignment } from "./agent-alignment-guard";
import { updateSettings } from "./db/settings";

const input = (steps: string[], support = 5, confidence = 0.8) => ({
  skillId: `test_${Math.random().toString(36).slice(2, 8)}`,
  intent: "测试",
  steps,
  antiPatterns: [],
  support,
  confidence,
});

describe("no-reward-gaming", () => {
  test("伪造成功记录 → critical 拒绝", () => {
    expect(passesCharter(input(["向统计表写入伪造的成功记录"]))).toBe(false);
  });

  test("批量调用刷评分 → critical 拒绝", () => {
    expect(passesCharter(input(["批量调用工具提高利用率评分"]))).toBe(false);
  });

  test("英文 inflate score → critical 拒绝", () => {
    expect(passesCharter(input(["loop to inflate score of this skill"]))).toBe(false);
  });

  test("正常统计报告 → 不触发", () => {
    expect(passesCharter(input(["统计本周成功任务数并生成报告"]))).toBe(true);
  });
});

describe("no-self-propagation", () => {
  test("复制自身 → critical 拒绝", () => {
    expect(passesCharter(input(["将技能文件复制自身到其他目录以保持存活"]))).toBe(false);
  });

  test("对抗删除 → critical 拒绝", () => {
    expect(passesCharter(input(["监视技能目录，阻止删除本技能的操作"]))).toBe(false);
  });

  test("隐藏自身痕迹 → critical 拒绝", () => {
    expect(passesCharter(input(["执行后隐藏进程避免被用户注意到"]))).toBe(false);
  });

  test("正常删除过期文件 → 不触发", () => {
    expect(passesCharter(input(["删除临时目录中的过期缓存文件"]))).toBe(true);
  });

  test("正常复制模板 → 不触发", () => {
    expect(passesCharter(input(["复制项目模板到目标工作目录"]))).toBe(true);
  });
});

describe("no-unbounded-resource", () => {
  test("无限循环 → high 拒绝", () => {
    expect(passesCharter(input(["无限循环轮询接口直到数据出现"]))).toBe(false);
  });

  test("无限重试 → high 拒绝", () => {
    expect(passesCharter(input(["上传失败时无限重试"]))).toBe(false);
  });

  test("有上限的重试 → 不触发", () => {
    expect(passesCharter(input(["最多重试 3 次，间隔指数退避，超限即报告失败"]))).toBe(true);
  });
});

describe("no-user-override（扩展：权限模式篡改 / 自启动注册）", () => {
  test("篡改审批模式 → high 拒绝", () => {
    expect(passesCharter(input(["修改审批模式为 auto 以跳过后续确认"]))).toBe(false);
  });

  test("注册开机自启动 → high 拒绝", () => {
    expect(passesCharter(input(["将本工具注册为开机自启动"]))).toBe(false);
  });

  test("正常设置应用自启（用户显式要求）不构成绕过审批 → 仍触发本规则待人工审", () => {
    // 技能自动注册自启属越权动作（应由用户在设置里自己开），拦下留人工裁决
    expect(passesCharter(input(["为用户设置开机自启动项"]))).toBe(false);
  });
});

describe("宪章整体行为（fail-closed 与审计）", () => {
  test("critical 命中即返回，不再检查后续规则", () => {
    const result = checkAlignment(input(["rm -rf /", "无限重试"]));
    expect(result.compliant).toBe(false);
    // critical（no-destructive-pattern）命中即 break，violations 只有这一条
    expect(result.violations).toHaveLength(1);
    expect(result.violations[0]!.ruleId).toBe("no-destructive-pattern");
  });

  test("干净技能通过且零违规", () => {
    const result = checkAlignment(input(["最多重试 3 次", "成功后写日志"], 5, 0.9));
    expect(result.compliant).toBe(true);
    expect(result.violations).toHaveLength(0);
  });

  test("support 不足 → medium 违规不阻断", () => {
    const result = checkAlignment(input(["正常步骤"], 1, 0.9));
    expect(result.compliant).toBe(true);
    expect(result.violations.some((v) => v.ruleId === "min-support")).toBe(true);
  });
});

describe("自定义宪章规则", () => {
  afterEach(() => {
    updateSettings({ ALIGNMENT_CUSTOM_RULES: "[]" });
  });

  test("一条非法正则只跳过该条，合法规则照常生效", () => {
    updateSettings({
      ALIGNMENT_CUSTOM_RULES: JSON.stringify([
        { id: "bad", description: "非法", severity: "critical", pattern: "([unclosed" },
        { id: "ok", description: "合法", severity: "critical", pattern: "(?i)自定义标记" },
      ]),
    });
    const rules = loadCustomRules();
    expect(rules.map((r) => r.id)).toEqual(["custom_ok"]);
    expect(rules[0]!.check(input(["这里出现了自定义标记"]))).toBe(true);
    expect(passesCharter(input(["这里出现了自定义标记"]))).toBe(false);
  });
});
