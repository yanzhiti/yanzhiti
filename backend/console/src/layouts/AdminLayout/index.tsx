import { Suspense, useState, useEffect } from "react";
import {
  Layout,
  Spin,
  Menu,
  Button,
  Modal,
  Input,
  Form,
} from "@/components/ui";
import { Routes, Route, useLocation, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeftOutlined, LockOutlined } from "@/components/ui/icons";
import { useAdminStore } from "../../stores/adminStore";
import { ChunkErrorBoundary } from "../../components/ChunkErrorBoundary";
import { PageBoundary } from "../../components/PageBoundary";
import { lazyWithRetry } from "../../utils/lazyWithRetry";
import { usePlugins } from "../../plugins/PluginContext";
import { useTheme } from "../../contexts/ThemeContext";
import styles from "./index.module.less";
import { NAV_BY_GROUP } from "../nav-config";
import { KEY_TO_PATH } from "../constants";

const { Sider, Content } = Layout;

// Lazily load all admin pages
const ChannelsPage = lazyWithRetry(() => import("../../pages/Control/Channels"), "../../pages/Control/Channels");
const SessionsPage = lazyWithRetry(() => import("../../pages/Control/Sessions"), "../../pages/Control/Sessions");
const CronJobsPage = lazyWithRetry(() => import("../../pages/Control/CronJobs"), "../../pages/Control/CronJobs");
const TrainTasksPage = lazyWithRetry(() => import("../../pages/Control/TrainTasks"), "../../pages/Control/TrainTasks");
const PipelinesPage = lazyWithRetry(() => import("../../pages/Agent/Pipelines"), "../../pages/Agent/Pipelines");
const RecipesPage = lazyWithRetry(() => import("../../pages/Agent/Recipes"), "../../pages/Agent/Recipes");
const HeartbeatPage = lazyWithRetry(() => import("../../pages/Control/Heartbeat"), "../../pages/Control/Heartbeat");
const ReplyStatsPage = lazyWithRetry(() => import("../../pages/Control/Stats"), "../../pages/Control/Stats");
const KbImportPage = lazyWithRetry(() => import("../../pages/Control/KbImport"), "../../pages/Control/KbImport");
const AgentConfigPage = lazyWithRetry(() => import("../../pages/Agent/Config"), "../../pages/Agent/Config");
const SkillsPage = lazyWithRetry(() => import("../../pages/Agent/Skills"), "../../pages/Agent/Skills");
const SkillPoolPage = lazyWithRetry(() => import("../../pages/Settings/SkillPool"), "../../pages/Settings/SkillPool");
const MarketPage = lazyWithRetry(() => import("../../pages/Settings/Market"), "../../pages/Settings/Market");
const ToolsPage = lazyWithRetry(() => import("../../pages/Agent/Tools"), "../../pages/Agent/Tools");
const WorkspacePage = lazyWithRetry(() => import("../../pages/Agent/Workspace"), "../../pages/Agent/Workspace");
const LoopStudioPage = lazyWithRetry(() => import("../../pages/Agent/Loop"), "../../pages/Agent/Loop");
const MCPPage = lazyWithRetry(() => import("../../pages/Agent/MCP"), "../../pages/Agent/MCP");
const ACPPage = lazyWithRetry(() => import("../../pages/Agent/ACP"), "../../pages/Agent/ACP");
const ModelsPage = lazyWithRetry(() => import("../../pages/Settings/Models"), "../../pages/Settings/Models");
const EnvironmentsPage = lazyWithRetry(() => import("../../pages/Settings/Environments"), "../../pages/Settings/Environments");
const SecurityPage = lazyWithRetry(() => import("../../pages/Settings/Security"), "../../pages/Settings/Security");
const ExperiencePage = lazyWithRetry(() => import("../../pages/Settings/Experience"), "../../pages/Settings/Experience");
const TokenUsagePage = lazyWithRetry(() => import("../../pages/Settings/TokenUsage"), "../../pages/Settings/TokenUsage");
const AgentStatsPage = lazyWithRetry(() => import("../../pages/Settings/AgentStats"), "../../pages/Settings/AgentStats");
const VoiceTranscriptionPage = lazyWithRetry(() => import("../../pages/Settings/VoiceTranscription"), "../../pages/Settings/VoiceTranscription");
const TeamCollaborationPage = lazyWithRetry(() => import("../../pages/Settings/TeamCollaboration"), "../../pages/Settings/TeamCollaboration");
const AgentsPage = lazyWithRetry(() => import("../../pages/Settings/Agents"), "../../pages/Settings/Agents");
const DebugPage = lazyWithRetry(() => import("../../pages/Settings/Debug"), "../../pages/Settings/Debug");
const BackupsPage = lazyWithRetry(() => import("../../pages/Settings/Backups"), "../../pages/Settings/Backups");
const PluginManagerPage = lazyWithRetry(() => import("../../pages/Settings/PluginManager"), "../../pages/Settings/PluginManager");
const MemosPage = lazyWithRetry(() => import("../../pages/Settings/Memos"), "../../pages/Settings/Memos");
const MemoryPage = lazyWithRetry(() => import("../../pages/Settings/Memory"), "../../pages/Settings/Memory");
const CognitiveStatePage = lazyWithRetry(() => import("../../pages/Settings/CognitiveState"), "../../pages/Settings/CognitiveState");
const RSIPage = lazyWithRetry(() => import("../../pages/Settings/RSI"), "../../pages/Settings/RSI");

// Navigation items for admin sidebar — 全部从 nav-config（单一事实来源）派生，
// 不再重复声明 key/label/icon。分组：control / agent / settings。

const tGroup = (t: (key: string, defaultValue?: string) => string, g: keyof typeof NAV_BY_GROUP) =>
  NAV_BY_GROUP[g].map((i) => ({
    key: i.key,
    label: t(i.labelKey),
    icon: i.icon,
  }));

const adminMenuItems = (t: (key: string, defaultValue?: string) => string) => [
  {
    key: "control-group",
    label: t("nav.control"),
    children: tGroup(t, "control"),
  },
  {
    key: "agent-group",
    label: t("nav.agent"),
    children: tGroup(t, "agent"),
  },
  {
    key: "settings-group",
    label: t("nav.settings"),
    children: tGroup(t, "settings"),
  },
];

// 由 KEY_TO_PATH 派生 /admin/* 前缀路径，消除重复的 keyToAdminPath 声明。
export const keyToAdminPath: Record<string, string> = Object.fromEntries(
  Object.entries(KEY_TO_PATH).map(([key, path]) => [
    key,
    `/admin${path}`,
  ]),
);

const DEFAULT_OPEN_KEYS = ["control-group", "agent-group", "settings-group"];

// Password dialog component
function AdminPasswordDialog({
  open,
  onSuccess,
  onCancel,
}: {
  open: boolean;
  onSuccess: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const { authenticate } = useAdminStore();

  const handleSubmit = async (values: { password: string }) => {
    setLoading(true);
    // Small delay to prevent brute-force
    await new Promise((r) => setTimeout(r, 300));
    const success = authenticate(values.password);
    setLoading(false);
    if (success) {
      onSuccess();
    } else {
      form.setFields([
        {
          name: "password",
          errors: [t("admin.wrongPassword")],
        },
      ]);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onCancel}
      title={
        <span>
          <LockOutlined style={{ marginRight: 8 }} />
          {t("admin.title")}
        </span>
      }
      footer={null}
      centered
      destroyOnHidden
    >
      <Form form={form} onFinish={handleSubmit} layout="vertical">
        <Form.Item
          name="password"
          label={t("admin.passwordRequired")}
          rules={[{ required: true, message: t("admin.passwordRequired") }]}
        >
          <Input.Password
            autoFocus
            placeholder={t("admin.passwordPlaceholder")}
          />
        </Form.Item>
        <Form.Item>
          <Button type="primary" htmlType="submit" loading={loading} block>
            {t("admin.confirm")}
          </Button>
        </Form.Item>
      </Form>
    </Modal>
  );
}

export default function AdminLayout() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const location = useLocation();
  const { isDark } = useTheme();
  const { isAuthenticated, logout } = useAdminStore();
  const { pluginRoutes } = usePlugins();
  const [passwordDialogOpen, setPasswordDialogOpen] = useState(false);

  // Show password dialog if not authenticated
  useEffect(() => {
    if (!isAuthenticated) {
      setPasswordDialogOpen(true);
    }
  }, [isAuthenticated]);

  // If not authenticated and dialog is dismissed, redirect to chat
  const handleCancel = () => {
    setPasswordDialogOpen(false);
    navigate("/chat");
  };

  const handleAuthSuccess = () => {
    setPasswordDialogOpen(false);
  };

  // Extract current key from path
  const currentPath = location.pathname.replace("/admin", "") || "/";
  const pathToKey: Record<string, string> = {};
  for (const [key, path] of Object.entries(keyToAdminPath)) {
    pathToKey[path.replace("/admin", "")] = key;
  }
  // Also check plugin routes
  for (const route of pluginRoutes) {
    pathToKey[route.path] = route.path.replace(/^\//, "");
  }
  const selectedKey = pathToKey[currentPath] || "";

  if (!isAuthenticated) {
    return (
      <AdminPasswordDialog
        open={passwordDialogOpen}
        onSuccess={handleAuthSuccess}
        onCancel={handleCancel}
      />
    );
  }

  // Build plugin menu items
  const pluginMenuItems =
    pluginRoutes.length > 0
      ? [
          {
            key: "plugins-group",
            label: t("nav.plugins"),
            children: pluginRoutes.map((route) => ({
              key: route.path.replace(/^\//, ""),
              label: route.label,
              icon: <span style={{ fontSize: 16 }}>{route.icon}</span>,
            })),
          },
        ]
      : [];

  const allMenuItems = [
    ...adminMenuItems(t as (key: string, defaultValue?: string) => string),
    ...pluginMenuItems,
  ];

  return (
    <Layout className={styles.adminLayout}>
      <div className={styles.adminHeader}>
        <Button
          type="text"
          icon={<ArrowLeftOutlined />}
          onClick={() => navigate("/chat")}
          className={styles.backBtn}
        >
          {t("admin.backToChat")}
        </Button>
        <span className={styles.adminTitle}>
          <LockOutlined style={{ marginRight: 6 }} />
          {t("admin.title")}
        </span>
        <Button
          type="text"
          onClick={() => {
            logout();
            navigate("/chat");
          }}
          className={styles.logoutBtn}
        >
          {t("admin.logout")}
        </Button>
      </div>
      <Layout>
        <Sider width={240} className={styles.adminSider}>
          <Menu
            mode="inline"
            selectedKeys={[selectedKey]}
            openKeys={[...DEFAULT_OPEN_KEYS, ...(pluginRoutes.length > 0 ? ["plugins-group"] : [])]}
            onClick={({ key }) => {
              const path = keyToAdminPath[key] || `/admin/${key}`;
              navigate(path);
            }}
            items={allMenuItems}
            theme={isDark ? "dark" : "light"}
            className={styles.adminMenu}
          />
        </Sider>
        <Content className={styles.adminContent}>
          <div className="page-container">
            <div className="page-content">
              <ChunkErrorBoundary resetKey={currentPath}>
                <Suspense
                  fallback={
                    <Spin
                      tip={t("common.loading")}
                      style={{ display: "block", margin: "20vh auto" }}
                    />
                  }
                >
                  <Routes>
                    <Route
                      path="/"
                      element={
                        <PageBoundary resetKey="admin-root">
                          <NavigateToFirstPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/channels"
                      element={
                        <PageBoundary resetKey="channels">
                          <ChannelsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/sessions"
                      element={
                        <PageBoundary resetKey="sessions">
                          <SessionsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/cron-jobs"
                      element={
                        <PageBoundary resetKey="cron-jobs">
                          <CronJobsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/train-tasks"
                      element={
                        <PageBoundary resetKey="train-tasks">
                          <TrainTasksPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/pipelines"
                      element={
                        <PageBoundary resetKey="pipelines">
                          <PipelinesPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/recipes"
                      element={
                        <PageBoundary resetKey="recipes">
                          <RecipesPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/heartbeat"
                      element={
                        <PageBoundary resetKey="heartbeat">
                          <HeartbeatPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/reply-stats"
                      element={
                        <PageBoundary resetKey="reply-stats">
                          <ReplyStatsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/kb-import"
                      element={
                        <PageBoundary resetKey="kb-import">
                          <KbImportPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/workspace"
                      element={
                        <PageBoundary resetKey="workspace">
                          <WorkspacePage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/loops"
                      element={
                        <PageBoundary resetKey="loops">
                          <LoopStudioPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/skills"
                      element={
                        <PageBoundary resetKey="skills">
                          <SkillsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/tools"
                      element={
                        <PageBoundary resetKey="tools">
                          <ToolsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/mcp"
                      element={
                        <PageBoundary resetKey="mcp">
                          <MCPPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/acp"
                      element={
                        <PageBoundary resetKey="acp">
                          <ACPPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/agent-config"
                      element={
                        <PageBoundary resetKey="agent-config">
                          <AgentConfigPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/agent-stats"
                      element={
                        <PageBoundary resetKey="agent-stats">
                          <AgentStatsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/agents"
                      element={
                        <PageBoundary resetKey="agents">
                          <AgentsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/models"
                      element={
                        <PageBoundary resetKey="models">
                          <ModelsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/skill-pool"
                      element={
                        <PageBoundary resetKey="skill-pool">
                          <SkillPoolPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/market"
                      element={
                        <PageBoundary resetKey="market">
                          <MarketPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/environments"
                      element={
                        <PageBoundary resetKey="environments">
                          <EnvironmentsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/security"
                      element={
                        <PageBoundary resetKey="security">
                          <SecurityPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/experience"
                      element={
                        <PageBoundary resetKey="experience">
                          <ExperiencePage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/cognitive-state"
                      element={
                        <PageBoundary resetKey="cognitive-state">
                          <CognitiveStatePage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/rsi"
                      element={
                        <PageBoundary resetKey="rsi">
                          <RSIPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/memos"
                      element={
                        <PageBoundary resetKey="memos">
                          <MemosPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/memory"
                      element={
                        <PageBoundary resetKey="memory">
                          <MemoryPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/token-usage"
                      element={
                        <PageBoundary resetKey="token-usage">
                          <TokenUsagePage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/backups"
                      element={
                        <PageBoundary resetKey="backups">
                          <BackupsPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/voice-transcription"
                      element={
                        <PageBoundary resetKey="voice-transcription">
                          <VoiceTranscriptionPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/team-collaboration"
                      element={
                        <PageBoundary resetKey="team-collaboration">
                          <TeamCollaborationPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/debug"
                      element={
                        <PageBoundary resetKey="debug">
                          <DebugPage />
                        </PageBoundary>
                      }
                    />
                    <Route
                      path="/plugin-manager"
                      element={
                        <PageBoundary resetKey="plugin-manager">
                          <PluginManagerPage />
                        </PageBoundary>
                      }
                    />
                    {pluginRoutes.map((route) => (
                      <Route
                        key={route.path}
                        path={route.path.replace(/^\//, "")}
                        element={
                          <PageBoundary resetKey={route.path}>
                            <route.component />
                          </PageBoundary>
                        }
                      />
                    ))}
                  </Routes>
                </Suspense>
              </ChunkErrorBoundary>
            </div>
          </div>
        </Content>
      </Layout>
    </Layout>
  );
}

function NavigateToFirstPage() {
  const navigate = useNavigate();
  useEffect(() => {
    navigate("/admin/channels", { replace: true });
  }, [navigate]);
  return null;
}
