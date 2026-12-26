import { describe, expect, test } from "bun:test";

import { announceUpdateNotes } from "./release-notes-notice";

type Emitted = { kind: string; title: string; body: string; action: { type: string; since?: string; version?: string } };

/**
 * 依赖全部注入，不碰真实设置表 / 通知中心：
 * 这个函数的判定逻辑（首装 / 同版本 / 降级 / 升级）是这次功能的正确性核心，
 * 每条边界都值得一条独立用例。
 */
function harness(options: {
  current?: string;
  last?: string;
  lang?: "zh" | "en";
  writeThrows?: boolean;
  counts?: { category: "added" | "fixed"; count: number }[];
  /** 这台机器此前是否用过本应用（设置向导走完过）。 */
  runBefore?: boolean;
  /** 比当前版本旧的最新版本段（起点未知时用作 since）。 */
  previous?: string | null;
}) {
  const written: string[] = [];
  const emitted: Emitted[] = [];
  const result = announceUpdateNotes({
    currentVersion: () => options.current ?? "0.2.6",
    readLastRunVersion: () => options.last ?? "",
    writeLastRunVersion: (version) => {
      if (options.writeThrows) throw new Error("db is read-only");
      written.push(version);
    },
    hasRunBefore: () => options.runBefore ?? false,
    previousVersion: () => (options.previous === undefined ? "0.2.5" : options.previous),
    language: () => options.lang ?? "zh",
    summaryFor: () => ({ counts: options.counts ?? [{ category: "added", count: 2 }, { category: "fixed", count: 3 }], hint: "" }),
    emit: (input) => {
      emitted.push(input as Emitted);
    },
  });
  return { result, written, emitted };
}

describe("announceUpdateNotes", () => {
  test("全新安装（设置向导没走完过）：不提示，但记下当前版本", () => {
    const { result, written, emitted } = harness({ last: "", runBefore: false });
    expect(result.notified).toBe(false);
    expect(emitted).toHaveLength(0);
    expect(written).toEqual(["0.2.6"]);
  });

  test("老安装但没有版本标记（本功能上线后的第一次开机）：按上一版本当起点提示", () => {
    const { result, emitted } = harness({ last: "", runBefore: true, previous: "0.2.5" });
    expect(result.notified).toBe(true);
    expect(emitted).toHaveLength(1);
    expect(emitted[0]!.action).toEqual({ type: "changelog", since: "0.2.5", version: "0.2.6" });
    // 不知道从哪版升上来，不能编一个 from
    expect(result.from).toBeUndefined();
  });

  test("老安装且 CHANGELOG 里没有更早版本：since 缺省（列出全部），不崩", () => {
    const { result, emitted } = harness({ last: "", runBefore: true, previous: null });
    expect(result.notified).toBe(true);
    expect(emitted[0]!.action).toEqual({ type: "changelog", version: "0.2.6" });
  });

  test("同版本重启：不提示也不重复写盘", () => {
    const { result, written, emitted } = harness({ last: "0.2.6" });
    expect(result.notified).toBe(false);
    expect(emitted).toHaveLength(0);
    expect(written).toHaveLength(0);
  });

  test("升级：推送一条带 changelog 动作的通知（含升级前版本）", () => {
    const { result, emitted } = harness({ last: "0.2.4", current: "0.2.6" });
    expect(result).toEqual({ notified: true, from: "0.2.4", to: "0.2.6" });
    expect(emitted).toHaveLength(1);
    expect(emitted[0]!.kind).toBe("update");
    expect(emitted[0]!.title).toBe("已更新到 v0.2.6");
    expect(emitted[0]!.body).toBe("本次更新：新增 2、修复 3。点击查看详情。");
    expect(emitted[0]!.action).toEqual({ type: "changelog", since: "0.2.4", version: "0.2.6" });
  });

  test("降级 / 回滚：不提示（只说记录一次）", () => {
    const { result, written, emitted } = harness({ last: "0.2.6", current: "0.2.5" });
    expect(result.notified).toBe(false);
    expect(emitted).toHaveLength(0);
    expect(written).toEqual(["0.2.5"]);
  });

  test("源码运行（版本未知 / 0.0.0）：不提示也不写盘", () => {
    for (const current of ["", "0.0.0"]) {
      const { result, written, emitted } = harness({ current, last: "0.2.5" });
      expect(result.notified).toBe(false);
      expect(emitted).toHaveLength(0);
      expect(written).toHaveLength(0);
    }
  });

  test("写盘失败不阻断通知（通知只是锦上添花）", () => {
    const { result, emitted } = harness({ last: "0.2.4", writeThrows: true });
    expect(result.notified).toBe(true);
    expect(emitted).toHaveLength(1);
  });

  test("英文界面用英文文案", () => {
    const { emitted } = harness({ last: "0.2.4", lang: "en" });
    expect(emitted[0]!.title).toBe("Updated to v0.2.6");
    expect(emitted[0]!.body).toBe("What's new: 2 added · 3 fixed. Click for details.");
  });

  test("版本号带 v 前缀时按同一版本处理", () => {
    const { result } = harness({ last: "v0.2.6", current: "0.2.6" });
    expect(result.notified).toBe(false);
  });

  test("摘要认不出类别时退回一句话描述", () => {
    const written: string[] = [];
    const emitted: Emitted[] = [];
    announceUpdateNotes({
      currentVersion: () => "0.3.0",
      readLastRunVersion: () => "0.2.9",
      writeLastRunVersion: (version) => written.push(version),
      language: () => "zh",
      summaryFor: () => ({ counts: [], hint: "修复了扫码识别偶发失败" }),
      emit: (input) => emitted.push(input as Emitted),
    });
    expect(emitted[0]!.body).toBe("本次更新：修复了扫码识别偶发失败");
  });
});
