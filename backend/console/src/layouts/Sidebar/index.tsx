/**
 * Sidebar — 主侧边栏组件。
 * 编排子 hooks（auth/mobile/inbox）与子组件（CollapsedNav/AccountModal），
 * 渲染 Sider 主体。行为与原 Sidebar.tsx 完全一致。
 */
import { Layout, Menu, Button, Form } from "@/components/ui";
import { useState, Suspense } from "react";
import { useNavigate, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useNavigationModal } from "../../contexts/NavigationModalContext";
import {
  SparkChatTabFill,
  SparkSearchUserLine,
  SparkMenuExpandLine,
  SparkMenuFoldLine,
  SparkExitFullscreenLine,
} from "@/components/ui/spark-icons";
import { clearAuthToken } from "../../api/config";
import { usePlugins } from "../../plugins/PluginContext";
import { lazyWithRetry } from "../../utils/lazyWithRetry";
import { useCodingMode } from "../../stores/codingModeStore";
import styles from "../index.module.less";
import { useTheme } from "../../contexts/ThemeContext";
import { KEY_TO_PATH, DEFAULT_OPEN_KEYS } from "../constants";
import { NAV_CONFIG, navItemPath } from "../nav-config";
import { useAuthStatus } from "./useAuthStatus";
import { useMobileSidebar } from "./useMobileSidebar";
import { useInboxBadge } from "./useInboxBadge";
import {
  buildCollapsedNavItems,
  buildAgentMenuItems,
  buildSettingsMenuItems,
} from "./navItems";
import CollapsedNav from "./CollapsedNav";
// 账号弹窗为纯 Modal（关闭时不渲染），仅用户点击「账号」才打开，
// 懒加载把它自身逻辑移出首屏 entry；关闭态本就空白，无首屏闪烁。
const AccountModal = lazyWithRetry(() => import("./AccountModal"));

const { Sider } = Layout;

interface SidebarProps {
  selectedKey: string;
}

export default function Sidebar({ selectedKey }: SidebarProps) {
  const navigate = useNavigate();
  const location = useLocation();
  const { t } = useTranslation();
  const { isDark } = useTheme();
  const { pluginRoutes } = usePlugins();
  const navModal = useNavigationModal();
  // When coding mode is on, the sidebar "Chat" entry should land on /coding
  // (FileTree + Editor + Chat panel) rather than the bare Chat page.
  const { codingMode } = useCodingMode();
  const chatPath = codingMode ? "/coding" : "/chat";

  // Whether the user is currently on the Chat page — if so, sidebar
  // navigation should open modals instead of navigating away.
  const isOnChatPage =
    location.pathname === "/chat" || location.pathname.startsWith("/chat/");

  /**
   * Navigate or open modal depending on context.
   * On the Chat page, non-chat paths open in a modal to avoid interrupting
   * the conversation. On other pages, normal navigation is used.
   */
  const navigateOrModal = (path: string) => {
    if (isOnChatPage && navModal && path !== "/chat" && path !== "/coding") {
      navModal.openPageModal(path);
    } else {
      navigate(path);
    }
  };

  const { authEnabled } = useAuthStatus();
  const { isMobile, collapsed, setCollapsed } = useMobileSidebar();
  const { hasInboxUnread, inboxLabel } = useInboxBadge({ collapsed, t });

  const [accountModalOpen, setAccountModalOpen] = useState(false);
  const [accountForm] = Form.useForm();

  // ── Build nav structures ──────────────────────────────────────────────

  const collapsedNavItems = buildCollapsedNavItems({
    t,
    hasInboxUnread,
    pluginRoutes,
    chatPath,
  });

  const agentMenuItems = buildAgentMenuItems({
    t,
    collapsed,
    inboxLabel,
  });

  const settingsMenuItems = buildSettingsMenuItems({
    t,
    collapsed,
    pluginRoutes,
  });

  // ── Render ────────────────────────────────────────────────────────────

  const siderWidth = collapsed ? (isMobile ? 56 : 56) : 200;

  return (
    <Sider
      width={siderWidth}
      className={`${styles.sider}${
        collapsed ? ` ${styles.siderCollapsed}` : ""
      }${isDark ? ` ${styles.siderDark}` : ""}`}
    >
      {collapsed ? (
        <CollapsedNav
          items={collapsedNavItems}
          selectedKey={selectedKey}
          navigateOrModal={navigateOrModal}
        />
      ) : (
        <>
          {/* Agent-scoped section: Chat + Control + Workspace */}
          <div className={styles.agentScopedSection}>
            <div className={styles.agentSelectorContainer}>
              {/* Chat entry — sticky at top of agent section */}
              <button
                className={`${styles.stickyChatButton}${
                  selectedKey === "chat"
                    ? ` ${styles.stickyChatButtonActive}`
                    : ""
                }`}
                onClick={() => navigateOrModal(chatPath)}
              >
                <SparkChatTabFill size={16} />
                <span>{t("nav.chat")}</span>
              </button>
            </div>
            <Menu
              mode="inline"
              selectedKeys={[selectedKey]}
              openKeys={DEFAULT_OPEN_KEYS}
              onClick={({ key }) => {
                const item = NAV_CONFIG.find((i) => i.key === String(key));
                const path = item
                  ? navItemPath(item)
                  : (KEY_TO_PATH[String(key)] ?? `/${String(key)}`);
                navigateOrModal(path);
              }}
              items={agentMenuItems}
              theme={isDark ? "dark" : "light"}
              className={styles.sideMenu}
            />
          </div>

          {/* Global settings section */}
          <Menu
            mode="inline"
            selectedKeys={[selectedKey]}
            openKeys={[
              ...DEFAULT_OPEN_KEYS,
              ...(pluginRoutes.length > 0 ? ["plugins-group"] : []),
            ]}
            onClick={({ key }) => {
              const item = NAV_CONFIG.find((i) => i.key === String(key));
              const path = item
                ? navItemPath(item)
                : (KEY_TO_PATH[String(key)] ?? `/${String(key)}`);
              navigateOrModal(path);
            }}
            items={settingsMenuItems}
            theme={isDark ? "dark" : "light"}
            className={styles.sideMenu}
          />
        </>
      )}

      {authEnabled && !collapsed && (
        <div className={styles.authActions}>
          <Button
            type="text"
            icon={<SparkSearchUserLine size={16} />}
            onClick={() => {
              accountForm.resetFields();
              setAccountModalOpen(true);
            }}
            block
            className={`${styles.authBtn} ${
              collapsed ? styles.authBtnCollapsed : ""
            }`}
          >
            {!collapsed && t("account.title")}
          </Button>
          <Button
            type="text"
            icon={<SparkExitFullscreenLine size={16} />}
            onClick={() => {
              clearAuthToken();
              window.location.href = "/login";
            }}
            block
            className={`${styles.authBtn} ${
              collapsed ? styles.authBtnCollapsed : ""
            }`}
          >
            {!collapsed && t("login.logout")}
          </Button>
        </div>
      )}

      <div className={styles.collapseToggleContainer}>
        <Button
          type="text"
          icon={
            collapsed ? (
              <SparkMenuExpandLine size={20} />
            ) : (
              <SparkMenuFoldLine size={20} />
            )
          }
          onClick={() => setCollapsed(!collapsed)}
          className={styles.collapseToggle}
          aria-label={
            collapsed ? t("nav.expandSidebar") : t("nav.collapseSidebar")
          }
          title={
            collapsed ? t("nav.expandSidebar") : t("nav.collapseSidebar")
          }
        />
      </div>

      <Suspense fallback={null}>
        <AccountModal
          open={accountModalOpen}
          onCancel={() => setAccountModalOpen(false)}
          form={accountForm}
          t={t}
        />
      </Suspense>
    </Sider>
  );
}
