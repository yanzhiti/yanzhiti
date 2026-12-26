/**
 * nav-config — 导航单一事实来源（Single Source of Truth）。
 *
 * 此前导航项在 5 处重复声明：Sidebar/navItems.tsx 的 3 个工厂、
 * AdminLayout 的 adminMenuItems、constants.ts 的 KEY_TO_PATH。
 * 本文件统一声明每个导航项的 key / 文案 key / 图标 / 分组，
 * 其余所有菜单、KEY_TO_PATH、KEY_TO_LABEL 均从此派生，新增页面只改这里。
 *
 * 分组（group）对应原侧边栏的折叠分组：
 *   chat        — 对话入口（折叠态常驻）
 *   control     — 控制（渠道/会话/定时/心跳）
 *   agent       — 智能体（工作区/技能/工具/MCP/ACP/配置/统计/代码图谱）
 *   settings    — 设置（智能体/模型/技能池/市场/环境/安全/经验/认知态/用量/备份/语音/调试/插件）
 *
 * 注：path 前缀（/admin/* 统一）在阶段 1b 切换，本文件只持有 key，
 * 实际 path 由常量文件/布局层按 key 派生，避免重复硬编码。
 */
import type React from "react";
import {
  SparkChatTabFill,
  SparkWifiLine,
  SparkUserGroupLine,
  SparkDateLine,
  SparkVoiceChat01Line,
  SparkLocalFileLine,
  SparkMagicWandLine,
  SparkToolLine,
  SparkMcpMcpLine,
  SparkScanLine,
  SparkModifyLine,
  SparkBarChartLine,
  SparkAgentLine,
  SparkModePlazaLine,
  SparkOtherLine,
  SparkCardLine,
  SparkInternetLine,
  SparkBrowseLine,
  SparkDataLine,
  SparkSaveLine,
  SparkMicLine,
  SparkDebugLine,
  SparkEmailLine,
} from "@/components/ui/spark-icons";
import { Package, Network } from "lucide-react";

export type NavGroup = "chat" | "control" | "agent" | "settings";

export interface NavItem {
  key: string;
  labelKey: string;
  icon: React.ReactNode;
  group: NavGroup;
  /**
   * 是否属"管理区"（走 /admin/* 前缀，由 AdminLayout 渲染）。
   * false = 对话/工程区（走 /xxx，由 MainLayout 渲染，如 chat/channels/mcp/inbox/code-graph）。
   * 决定 MainLayout 侧栏点击跳转的路径前缀，是统一 /admin/* 单一路径的关键。
   */
  admin: boolean;
}

/**
 * 全量导航项声明。顺序即菜单内展示顺序。
 * 新增页面：在此追加一项即可；KEY_TO_PATH / KEY_TO_LABEL / 三菜单工厂自动同步。
 */
export const NAV_CONFIG: NavItem[] = [
  // ── chat（对话区，MainLayout 渲染）──
  { key: "chat", labelKey: "nav.chat", icon: <SparkChatTabFill size={18} />, group: "chat", admin: false },
  { key: "inbox", labelKey: "nav.inbox", icon: <SparkEmailLine size={18} />, group: "chat", admin: false },

  // ── control ──
  { key: "channels", labelKey: "nav.channels", icon: <SparkWifiLine size={16} />, group: "control", admin: false },
  { key: "sessions", labelKey: "nav.sessions", icon: <SparkUserGroupLine size={16} />, group: "control", admin: true },
  { key: "cron-jobs", labelKey: "nav.cronJobs", icon: <SparkDateLine size={16} />, group: "control", admin: true },
{ key: "train-tasks", labelKey: "nav.trainTasks", icon: <SparkToolLine size={16} />, group: "control", admin: true },
  { key: "heartbeat", labelKey: "nav.heartbeat", icon: <SparkVoiceChat01Line size={16} />, group: "control", admin: true },
  { key: "reply-stats", labelKey: "nav.replyStats", icon: <SparkBarChartLine size={16} />, group: "control", admin: true },
  { key: "kb-import", labelKey: "nav.kbImport", icon: <SparkLocalFileLine size={16} />, group: "control", admin: true },

  // ── agent ──
  { key: "workspace", labelKey: "nav.file", icon: <SparkLocalFileLine size={16} />, group: "agent", admin: true },
  { key: "skills", labelKey: "nav.skills", icon: <SparkMagicWandLine size={16} />, group: "agent", admin: true },
  { key: "tools", labelKey: "nav.tools", icon: <SparkToolLine size={16} />, group: "agent", admin: true },
  { key: "mcp", labelKey: "nav.mcp", icon: <SparkMcpMcpLine size={16} />, group: "agent", admin: false },
  { key: "acp", labelKey: "nav.acp", icon: <SparkScanLine size={16} />, group: "agent", admin: true },
  { key: "agent-config", labelKey: "nav.agentConfig", icon: <SparkModifyLine size={16} />, group: "agent", admin: true },
  { key: "agent-stats", labelKey: "nav.agentStats", icon: <SparkBarChartLine size={16} />, group: "agent", admin: true },
{ key: "pipelines", labelKey: "nav.pipelines", icon: <SparkDataLine size={16} />, group: "agent", admin: true },
{ key: "recipes", labelKey: "nav.recipes", icon: <SparkMagicWandLine size={16} />, group: "agent", admin: true },
  { key: "code-graph", labelKey: "nav.codeGraph", icon: <Network size={16} />, group: "agent", admin: false },
  { key: "dag-editor", labelKey: "nav.dagEditor", icon: <SparkDataLine size={16} />, group: "agent", admin: false },
  { key: "org-intelligence", labelKey: "nav.orgIntelligence", icon: <SparkAgentLine size={16} />, group: "agent", admin: false },

  // ── settings（全管理区）──
  { key: "agents", labelKey: "nav.agents", icon: <SparkAgentLine size={16} />, group: "settings", admin: true },
  { key: "models", labelKey: "nav.models", icon: <SparkModePlazaLine size={16} />, group: "settings", admin: true },
  { key: "skill-pool", labelKey: "nav.skillPool", icon: <SparkOtherLine size={16} />, group: "settings", admin: true },
  { key: "market", labelKey: "nav.market", icon: <SparkCardLine size={16} />, group: "settings", admin: true },
  { key: "environments", labelKey: "nav.environments", icon: <SparkInternetLine size={16} />, group: "settings", admin: true },
  { key: "security", labelKey: "nav.security", icon: <SparkBrowseLine size={16} />, group: "settings", admin: true },
  { key: "experience", labelKey: "nav.experience", icon: <SparkDataLine size={16} />, group: "settings", admin: true },
  { key: "cognitive-state", labelKey: "nav.cognitiveState", icon: <SparkAgentLine size={16} />, group: "settings", admin: true },
  { key: "rsi", labelKey: "nav.rsi", icon: <SparkAgentLine size={16} />, group: "settings", admin: true },
  { key: "memos", labelKey: "nav.memos", icon: <SparkDataLine size={16} />, group: "settings", admin: true },
  { key: "memory", labelKey: "nav.memory", icon: <SparkDataLine size={16} />, group: "settings", admin: true },
  { key: "token-usage", labelKey: "nav.tokenUsage", icon: <SparkDataLine size={16} />, group: "settings", admin: true },
  { key: "backups", labelKey: "nav.backups", icon: <SparkSaveLine size={16} />, group: "settings", admin: true },
  { key: "voice-transcription", labelKey: "nav.voiceTranscription", icon: <SparkMicLine size={16} />, group: "settings", admin: true },
  { key: "team-collaboration", labelKey: "nav.teamCollaboration", icon: <SparkAgentLine size={16} />, group: "settings", admin: true },
  { key: "debug", labelKey: "nav.debug", icon: <SparkDebugLine size={16} />, group: "settings", admin: true },
  { key: "plugin-manager", labelKey: "nav.pluginManager", icon: <Package size={16} />, group: "settings", admin: true },
];

/**
 * 计算某 nav item 在 MainLayout 侧栏点击时应跳转的路径：
 * 管理区 → /admin/<key>，对话/工程区 → /<key>。
 */
export function navItemPath(item: NavItem): string {
  return item.admin ? `/admin/${item.key}` : `/${item.key}`;
}

/** 按 group 索引，便于菜单工厂按分组生成 children。 */
export const NAV_BY_GROUP: Record<NavGroup, NavItem[]> = {
  chat: NAV_CONFIG.filter((i) => i.group === "chat"),
  control: NAV_CONFIG.filter((i) => i.group === "control"),
  agent: NAV_CONFIG.filter((i) => i.group === "agent"),
  settings: NAV_CONFIG.filter((i) => i.group === "settings"),
};

/** 由 NAV_CONFIG 构造 key→labelKey 映射，消除 constants.ts 的 KEY_TO_LABEL 重复。 */
export const NAV_KEY_TO_LABEL: Record<string, string> = Object.fromEntries(
  NAV_CONFIG.map((i) => [i.key, i.labelKey]),
);
