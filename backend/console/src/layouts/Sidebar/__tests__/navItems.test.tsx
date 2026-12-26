/**
 * 行为规范：navItems 工厂函数
 *
 * 期望值与 nav-config.tsx（单一事实来源）保持同步：
 *   NAV_CONFIG 共 38 个固定项：
 *     chat(2) + control(7) + agent(12) + settings(17)。
 * buildCollapsedNavItems：折叠态扁平导航，38 个固定项 + pluginRoutes 动态追加。
 * buildAgentMenuItems：展开态 agent 区，顶层 inbox + control-group(7) + agent-group(12)。
 * buildSettingsMenuItems：展开态设置区，settings-group(17)，pluginRoutes>0 时追加 plugins-group。
 * collapsed=true 时分组 label 为 null（仅图标）。
 */
import { describe, it, expect } from "vitest";
import React from "react";
import type { TFunction } from "i18next";
import {
  buildCollapsedNavItems,
  buildAgentMenuItems,
  buildSettingsMenuItems,
} from "../navItems";
import type { PluginRouteDeclaration } from "@/plugins/hostExternals";

interface MenuGroupItem {
  key: string;
  label: React.ReactNode;
  children?: MenuGroupItem[];
}

const t = ((key: string, fallback?: string) => fallback ?? key) as unknown as TFunction;

function makeRoute(path: string, label: string): PluginRouteDeclaration {
  return {
    path,
    component: (() => null) as React.ComponentType,
    label,
  };
}

describe("buildCollapsedNavItems", () => {
  it("pluginRoutes 为空时返回 38 个固定项", () => {
    const items = buildCollapsedNavItems({
      t,
      hasInboxUnread: false,
      pluginRoutes: [],
      chatPath: "/chat",
    });
    expect(items).toHaveLength(38);
  });

  it("pluginRoutes 有 N 项时返回 38 + N 项", () => {
    const routes = [
      makeRoute("/plugin/a", "A"),
      makeRoute("/plugin/b", "B"),
    ];
    const items = buildCollapsedNavItems({
      t,
      hasInboxUnread: false,
      pluginRoutes: routes,
      chatPath: "/chat",
    });
    expect(items).toHaveLength(40);
  });

  it("每个固定项包含 key/icon/path/label", () => {
    const items = buildCollapsedNavItems({
      t,
      hasInboxUnread: false,
      pluginRoutes: [],
      chatPath: "/chat",
    });
    for (const item of items) {
      expect(typeof item.key).toBe("string");
      expect(item.icon).not.toBeNull();
      expect(typeof item.path).toBe("string");
      expect(typeof item.label).toBe("string");
    }
  });

  it("chat 项使用 chatPath 作为 path", () => {
    const items = buildCollapsedNavItems({
      t,
      hasInboxUnread: false,
      pluginRoutes: [],
      chatPath: "/coding",
    });
    const chat = items.find((i) => i.key === "chat");
    expect(chat?.path).toBe("/coding");
  });

  it("包含全部 38 个固定 key（无重复）", () => {
    const items = buildCollapsedNavItems({
      t,
      hasInboxUnread: false,
      pluginRoutes: [],
      chatPath: "/chat",
    });
    const keys = items.map((i) => i.key);
    // 与 nav-config.tsx 的 NAV_CONFIG 同步：38 个固定 key。
    const expected = [
      "chat",
      // control
      "channels",
      "sessions",
      "cron-jobs",
      "train-tasks",
      "heartbeat",
      "reply-stats",
      "kb-import",
      // agent
      "workspace",
      "skills",
      "tools",
      "mcp",
      "acp",
      "agent-config",
      "agent-stats",
      "pipelines",
      "recipes",
      "code-graph",
      "dag-editor",
      "org-intelligence",
      // settings
      "agents",
      "models",
      "skill-pool",
      "market",
      "environments",
      "security",
      "experience",
      "cognitive-state",
      "rsi",
      "memos",
      "memory",
      "token-usage",
      "backups",
      "voice-transcription",
      "team-collaboration",
      "debug",
      "plugin-manager",
      // inbox 单独构造，置尾
      "inbox",
    ];
    expect(keys).toEqual(expected);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it("pluginRoutes 追加项 key 去除前导斜杠", () => {
    const routes = [makeRoute("/plugin/my-plugin", "My Plugin")];
    const items = buildCollapsedNavItems({
      t,
      hasInboxUnread: false,
      pluginRoutes: routes,
      chatPath: "/chat",
    });
    const pluginItem = items[items.length - 1];
    expect(pluginItem.key).toBe("plugin/my-plugin");
    expect(pluginItem.path).toBe("/plugin/my-plugin");
    expect(pluginItem.label).toBe("My Plugin");
  });
});

describe("buildAgentMenuItems", () => {
  it("顶层包含 inbox、control-group、agent-group", () => {
    const items = buildAgentMenuItems({
      t,
      collapsed: false,
      inboxLabel: <span>inbox</span>,
    });
    const keys = items?.map((i) => i?.key);
    expect(keys).toEqual(["inbox", "control-group", "agent-group"]);
  });

  it("control-group 包含 7 个子项", () => {
    const items = buildAgentMenuItems({
      t,
      collapsed: false,
      inboxLabel: <span>inbox</span>,
    });
    const control = items?.find((i) => i?.key === "control-group") as
      | MenuGroupItem
      | undefined;
    expect(control?.children).toHaveLength(7);
    const childKeys = control?.children?.map((c) => c?.key);
    expect(childKeys).toEqual([
      "channels",
      "sessions",
      "cron-jobs",
      "train-tasks",
      "heartbeat",
      "reply-stats",
      "kb-import",
    ]);
  });

  it("agent-group 包含 12 个子项", () => {
    const items = buildAgentMenuItems({
      t,
      collapsed: false,
      inboxLabel: <span>inbox</span>,
    });
    const agent = items?.find((i) => i?.key === "agent-group") as
      | MenuGroupItem
      | undefined;
    expect(agent?.children).toHaveLength(12);
    const childKeys = agent?.children?.map((c) => c?.key);
    expect(childKeys).toEqual([
      "workspace",
      "skills",
      "tools",
      "mcp",
      "acp",
      "agent-config",
      "agent-stats",
      "pipelines",
      "recipes",
      "code-graph",
      "dag-editor",
      "org-intelligence",
    ]);
  });

  it("collapsed=true 时分组 label 为 null", () => {
    const items = buildAgentMenuItems({
      t,
      collapsed: true,
      inboxLabel: <span>inbox</span>,
    });
    const control = items?.find((i) => i?.key === "control-group") as
      | MenuGroupItem
      | undefined;
    expect(control?.label).toBeNull();
  });
});

describe("buildSettingsMenuItems", () => {
  it("pluginRoutes 为空时只有 settings-group", () => {
    const items = buildSettingsMenuItems({
      t,
      collapsed: false,
      pluginRoutes: [],
    });
    expect(items).toHaveLength(1);
    expect(items?.[0]?.key).toBe("settings-group");
  });

  it("settings-group 包含 17 个子项", () => {
    const items = buildSettingsMenuItems({
      t,
      collapsed: false,
      pluginRoutes: [],
    });
    const settings = items?.[0] as MenuGroupItem | undefined;
    const childKeys = settings?.children?.map((c) => c?.key) ?? [];
    expect(childKeys).toHaveLength(17);
    expect(childKeys).toContain("team-collaboration");
    expect(childKeys).toContain("voice-transcription");
    expect(childKeys).toContain("plugin-manager");
  });

  it("pluginRoutes > 0 时追加 plugins-group", () => {
    const routes = [makeRoute("/plugin/a", "A")];
    const items = buildSettingsMenuItems({
      t,
      collapsed: false,
      pluginRoutes: routes,
    });
    expect(items).toHaveLength(2);
    const pluginsGroup = items?.[1] as MenuGroupItem | undefined;
    expect(pluginsGroup?.key).toBe("plugins-group");
    expect(pluginsGroup?.children).toHaveLength(1);
  });

  it("collapsed=true 时 settings-group label 为 null", () => {
    const items = buildSettingsMenuItems({
      t,
      collapsed: true,
      pluginRoutes: [],
    });
    const settingsGroup = items?.[0] as MenuGroupItem | undefined;
    expect(settingsGroup?.label).toBeNull();
  });
});
