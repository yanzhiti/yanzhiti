/**
 * WorkspaceSwitcher — 顶部工作区切换器（对话 / 工程 / 管理 / 集成）。
 * 贯穿所有 Layout 的独立顶栏元素，把发散的功能收口为 4 个清晰心智模型，
 * 替代此前扁平侧边栏导致的"找不到功能"问题。
 *
 * 单一事实来源：工作区 → 入口路径 映射在此定义，新增工作区只改这里。
 */
import { useLocation, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import {
  SparkChatTabFill,
  SparkLocalFileLine,
  SparkModePlazaLine,
  SparkWifiLine,
} from "@/components/ui/spark-icons";
import styles from "./WorkspaceSwitcher.module.less";

export type WorkspaceId = "chat" | "engineering" | "admin" | "integration";

interface WorkspaceDef {
  id: WorkspaceId;
  labelKey: string;
  icon: React.ReactNode;
  /** 工作区入口路径 */
  entry: string;
  /** 命中该工作区的路径前缀 */
  match: (path: string) => boolean;
}

const WORKSPACES: WorkspaceDef[] = [
  {
    id: "chat",
    labelKey: "workspace.chat",
    icon: <SparkChatTabFill size={16} />,
    entry: "/chat",
    match: (p) => !p.startsWith("/admin") && !p.startsWith("/coding") && !p.startsWith("/code-graph"),
  },
  {
    id: "engineering",
    labelKey: "workspace.engineering",
    icon: <SparkLocalFileLine size={16} />,
    entry: "/coding",
    match: (p) => p.startsWith("/coding") || p.startsWith("/code-graph"),
  },
  {
    id: "admin",
    labelKey: "workspace.admin",
    icon: <SparkModePlazaLine size={16} />,
    entry: "/admin/agents",
    match: (p) => p.startsWith("/admin/agents") || p.startsWith("/admin/skills") || p.startsWith("/admin/models"),
  },
  {
    id: "integration",
    labelKey: "workspace.integration",
    icon: <SparkWifiLine size={16} />,
    entry: "/admin/channels",
    match: (p) =>
      p.startsWith("/admin/channels") ||
      p.startsWith("/admin/mcp") ||
      p.startsWith("/admin/sessions") ||
      p.startsWith("/inbox"),
  },
];

export default function WorkspaceSwitcher() {
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const path = location.pathname;

  const activeId: WorkspaceId =
    WORKSPACES.find((w) => w.match(path))?.id ?? "chat";

  return (
    <nav className={styles.switcher} aria-label={t("workspace.label")}>
      {WORKSPACES.map((w) => (
        <button
          key={w.id}
          type="button"
          className={`${styles.item} ${activeId === w.id ? styles.active : ""}`}
          onClick={() => navigate(w.entry)}
          aria-current={activeId === w.id ? "page" : undefined}
        >
          <span className={styles.icon}>{w.icon}</span>
          <span className={styles.label}>{t(w.labelKey)}</span>
        </button>
      ))}
    </nav>
  );
}
