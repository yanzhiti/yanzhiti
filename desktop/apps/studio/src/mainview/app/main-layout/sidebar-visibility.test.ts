import { describe, expect, test } from "bun:test";

import { isFullPageRoute, shouldShowKbSidebar } from "./sidebar-visibility";
import type { AppId } from "@stores/app";

/**
 * 左侧栏回归：从 AGENT 和从知识库进入设置，界面必须一模一样。
 *
 * 曾经的真实故障：知识库侧栏的渲染条件只看 activeApp，点左下角「设置」后
 * 路由变了、activeApp 仍是 kb，库列表面板残留下来，和设置页自带的分类
 * 侧栏并排挂在左侧——而 AGENT 的会话侧栏在 AgentWindow 内部、进设置后
 * 整体卸载，所以两条路径看起来不一样。这里把规则钉死。
 */
describe("全页路由判定", () => {
  test("设置 / 模型详情 / 文档查看是全页路由", () => {
    expect(isFullPageRoute({ path: "settings" })).toBe(true);
    expect(isFullPageRoute({ path: "settings", tab: "store" })).toBe(true);
    expect(isFullPageRoute({ path: "model-detail" })).toBe(true);
    expect(isFullPageRoute({ path: "document", id: 1 })).toBe(true);
  });

  test("index 与遗留的 chat 路由算应用自己的界面", () => {
    expect(isFullPageRoute({ path: "index" })).toBe(false);
    expect(isFullPageRoute({ path: "chat" })).toBe(false);
  });
});

describe("知识库侧栏可见性", () => {
  test("知识库自己的界面（index）里出现", () => {
    expect(shouldShowKbSidebar("kb", { path: "index" })).toBe(true);
  });

  test("从知识库进设置 / 模型详情 / 文档查看时不残留库列表面板", () => {
    // 核心场景：点设置后左侧只能有设置页自己的分类侧栏，与从 AGENT 进入时一致。
    expect(shouldShowKbSidebar("kb", { path: "settings" })).toBe(false);
    expect(shouldShowKbSidebar("kb", { path: "settings", tab: "general" })).toBe(false);
    expect(shouldShowKbSidebar("kb", { path: "model-detail" })).toBe(false);
    expect(shouldShowKbSidebar("kb", { path: "document", id: 7 })).toBe(false);
  });

  test("其他应用在任何路由都不挂知识库侧栏", () => {
    const others: AppId[] = ["agent", "ocr", "voice"];
    for (const app of others) {
      expect(shouldShowKbSidebar(app, { path: "index" })).toBe(false);
      expect(shouldShowKbSidebar(app, { path: "settings" })).toBe(false);
    }
  });
});
