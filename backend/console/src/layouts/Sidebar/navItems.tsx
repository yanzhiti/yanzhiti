/**
 * navItems — 导航项工厂函数（折叠态扁平 nav + 展开态 Menu items）。
 * 所有导航项声明集中在 nav-config.ts（单一事实来源）；本文件只负责
 * 按布局需求（折叠/展开、分组）把 NAV_CONFIG 转换成对应结构，
 * 不再重复声明 key/label/icon。icon import 也集中在 nav-config.ts。
 */
import type { MenuProps } from "@/components/ui";
import { SparkEmailLine } from "@/components/ui/spark-icons";
import type { PluginRouteDeclaration } from "../../plugins/hostExternals";
import type { TFunction } from "i18next";

import { NAV_CONFIG, NAV_BY_GROUP, navItemPath } from "../nav-config";

type MenuItem = NonNullable<MenuProps["items"]>[number];

export interface CollapsedNavItem {
  key: string;
  icon: React.ReactNode;
  path: string;
  label: string;
}

// ── Collapsed nav items (all leaf pages) ──────────────────────────────

export function buildCollapsedNavItems(params: {
  t: TFunction;
  hasInboxUnread: boolean;
  pluginRoutes: PluginRouteDeclaration[];
  chatPath: string;
}): CollapsedNavItem[] {
  const { t, hasInboxUnread, pluginRoutes, chatPath } = params;

  // inbox 需要未读徽标，单独构造；其余直接从 NAV_CONFIG 取。
  const inboxItem: CollapsedNavItem = {
    key: "inbox",
    icon: (
      <span style={{ position: "relative", display: "inline-flex" }}>
        <SparkEmailLine size={18} />
        {hasInboxUnread && (
          <span
            style={{
              position: "absolute",
              top: -1,
              right: -3,
              width: 6,
              height: 6,
              borderRadius: "50%",
              background: "rgba(255, 157, 77, 1)",
            }}
          />
        )}
      </span>
    ),
    path: "/inbox",
    label: t("nav.inbox"),
  };

  // 折叠态显式包含 chat（常驻）+ 其余 NAV_CONFIG 项（跳过 inbox 单独处理）
  const baseItems: CollapsedNavItem[] = [
    { key: "chat", icon: undefined, path: chatPath, label: t("nav.chat") },
    ...NAV_CONFIG.filter((i) => i.key !== "chat" && i.key !== "inbox").map(
      (i) => ({
        key: i.key,
        icon: i.icon,
        path: navItemPath(i),
        label: t(i.labelKey),
      }),
    ),
    inboxItem,
  ];

  // Append plugin nav items dynamically
  const pluginItems: CollapsedNavItem[] = pluginRoutes.map((route) => ({
    key: route.path.replace(/^\//, ""),
    icon: <span style={{ fontSize: 18 }}>{route.icon}</span>,
    path: route.path,
    label: route.label,
  }));

  return [...baseItems, ...pluginItems];
}

// ── Menu items — agent-scoped (Chat + Control + Workspace) ──────────────

export function buildAgentMenuItems(params: {
  t: TFunction;
  collapsed: boolean;
  inboxLabel: React.ReactNode;
}): MenuProps["items"] {
  const { t, collapsed, inboxLabel } = params;
  const control = NAV_BY_GROUP.control;
  const agent = NAV_BY_GROUP.agent;

  return [
    {
      key: "inbox",
      label: inboxLabel,
      icon: <SparkEmailLine size={16} />,
    },
    {
      key: "control-group",
      label: collapsed ? null : t("nav.control"),
      children: control.map((i) => ({
        key: i.key,
        label: collapsed ? null : t(i.labelKey),
        icon: i.icon,
        path: navItemPath(i),
      })),
    },
    {
      key: "agent-group",
      label: collapsed ? null : t("nav.agent"),
      children: agent.map((i) => ({
        key: i.key,
        label: collapsed ? null : t(i.labelKey),
        icon: i.icon,
        path: navItemPath(i),
      })),
    },
  ];
}

// ── Menu items — global settings ──────────────────────────────────────

export function buildSettingsMenuItems(params: {
  t: TFunction;
  collapsed: boolean;
  pluginRoutes: PluginRouteDeclaration[];
}): MenuProps["items"] {
  const { t, collapsed, pluginRoutes } = params;
  const settings = NAV_BY_GROUP.settings;

  const items: MenuProps["items"] = [
    {
      key: "settings-group",
      label: collapsed ? null : t("nav.settings"),
      children: settings.map((i) => ({
        key: i.key,
        label: collapsed ? null : t(i.labelKey),
        icon: i.icon,
        path: navItemPath(i),
      })),
    },
  ];

  // Append plugin menu items as a group (only when there are plugins)
  if (pluginRoutes.length > 0) {
    items.push({
      key: "plugins-group",
      label: collapsed ? null : t("nav.plugins"),
      children: pluginRoutes.map((route) => ({
        key: route.path.replace(/^\//, ""),
        label: collapsed ? null : route.label,
        icon: <span style={{ fontSize: 16 }}>{route.icon}</span>,
        path: route.path,
      })),
    } as MenuItem);
  }

  return items;
}
