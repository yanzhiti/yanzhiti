/**
 * 摘要压缩熔断单测：连续失败 ≥3 打开、成功复位、阈值边界。
 * 对齐 CodeArts agentkernel auto_compact 的 consecutive_failures 熔断。
 */
import { describe, expect, test } from "bun:test";

import {
  SUMMARY_CIRCUIT_COOLDOWN,
  SUMMARY_CIRCUIT_THRESHOLD,
  recordSummaryFailure,
  recordSummarySuccess,
  summaryCircuitHalfOpenProbe,
  summaryCircuitOpen,
  type SummaryCircuitHost,
} from "./agent-summary-circuit";

describe("summaryCircuitOpen", () => {
  test("无字段 / 少于阈值 → 不熔断", () => {
    expect(summaryCircuitOpen({})).toBe(false);
    expect(summaryCircuitOpen({ summaryFailCount: 0 })).toBe(false);
    expect(summaryCircuitOpen({ summaryFailCount: SUMMARY_CIRCUIT_THRESHOLD - 1 })).toBe(false);
  });

  test("达到阈值 → 熔断打开", () => {
    expect(summaryCircuitOpen({ summaryFailCount: SUMMARY_CIRCUIT_THRESHOLD })).toBe(true);
    expect(summaryCircuitOpen({ summaryFailCount: 10 })).toBe(true);
  });
});

describe("recordSummaryFailure", () => {
  test("连续失败累计：1/2 次 counting，第 3 次 just_opened，之后 already_open", () => {
    const host: SummaryCircuitHost = {};
    expect(recordSummaryFailure(host)).toBe("counting");
    expect(host.summaryFailCount).toBe(1);
    expect(recordSummaryFailure(host)).toBe("counting");
    expect(recordSummaryFailure(host)).toBe("just_opened");
    expect(summaryCircuitOpen(host)).toBe(true);
    // 已打开后再失败：仍累计，但状态是 already_open（不再重复报"打开"）
    expect(recordSummaryFailure(host)).toBe("already_open");
    expect(host.summaryFailCount).toBe(4);
  });

  test("从已有计数继续累计（host 可带初始值）", () => {
    const host: SummaryCircuitHost = { summaryFailCount: 2 };
    expect(recordSummaryFailure(host)).toBe("just_opened");
  });
});

describe("recordSummarySuccess", () => {
  test("成功清零计数", () => {
    const host: SummaryCircuitHost = { summaryFailCount: 2 };
    expect(recordSummarySuccess(host)).toBe(false); // 熔断本来没开，不算复位
    expect(host.summaryFailCount).toBe(0);
    expect(summaryCircuitOpen(host)).toBe(false);
  });

  test("熔断打开后一次成功即复位（返回 true 让调用方记复位事件）", () => {
    const host: SummaryCircuitHost = { summaryFailCount: 5 };
    expect(recordSummarySuccess(host)).toBe(true);
    expect(host.summaryFailCount).toBe(0);
    expect(summaryCircuitOpen(host)).toBe(false);
  });

  test("复位后再失败从零重新累计", () => {
    const host: SummaryCircuitHost = {};
    recordSummaryFailure(host);
    recordSummaryFailure(host);
    recordSummaryFailure(host); // just_opened
    recordSummarySuccess(host);
    expect(recordSummaryFailure(host)).toBe("counting"); // 从 1 重新数，不是 4
    expect(summaryCircuitOpen(host)).toBe(false);
  });
});

describe("summaryCircuitHalfOpenProbe（修复永久死锁）", () => {
  test("熔断未打开 → 不探针", () => {
    expect(summaryCircuitHalfOpenProbe({})).toBe(false);
    expect(summaryCircuitHalfOpenProbe({ summaryFailCount: SUMMARY_CIRCUIT_THRESHOLD - 1 })).toBe(false);
  });

  test("刚打开熔断的那几次不探针（让冷却先走）", () => {
    for (let i = 0; i < SUMMARY_CIRCUIT_COOLDOWN; i++) {
      expect(summaryCircuitHalfOpenProbe({ summaryFailCount: SUMMARY_CIRCUIT_THRESHOLD + i })).toBe(false);
    }
  });

  test("冷却窗口到点 → 放行一次探针，之后隔冷却再放", () => {
    expect(summaryCircuitHalfOpenProbe({ summaryFailCount: SUMMARY_CIRCUIT_THRESHOLD + SUMMARY_CIRCUIT_COOLDOWN })).toBe(true);
    expect(summaryCircuitHalfOpenProbe({ summaryFailCount: SUMMARY_CIRCUIT_THRESHOLD + SUMMARY_CIRCUIT_COOLDOWN + 1 })).toBe(false);
    expect(summaryCircuitHalfOpenProbe({ summaryFailCount: SUMMARY_CIRCUIT_THRESHOLD + SUMMARY_CIRCUIT_COOLDOWN * 2 })).toBe(true);
  });

  test("探针成功即复位，重新回到正常路径（不再永久裸裁）", () => {
    const host: SummaryCircuitHost = { summaryFailCount: SUMMARY_CIRCUIT_THRESHOLD + SUMMARY_CIRCUIT_COOLDOWN };
    expect(summaryCircuitHalfOpenProbe(host)).toBe(true);
    expect(recordSummarySuccess(host)).toBe(true);
    expect(summaryCircuitOpen(host)).toBe(false);
    expect(summaryCircuitHalfOpenProbe(host)).toBe(false);
  });
});
