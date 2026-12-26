/**
 * NavigationModalContext — intercepts navigation requests from the Chat page
 * and opens the target page inside a modal instead of navigating away.
 *
 * When the Chat page is active, it provides a `openPageModal(path)` function
 * via context. Sidebar / AgentSelector / other components check for this
 * context: if available, they call `openPageModal(path)` instead of
 * `navigate(path)`, keeping the user on the chat page.
 */
import { createContext, useContext, useState, useCallback, type ReactNode } from "react";
import { Modal } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { lazyWithRetry } from "../utils/lazyWithRetry";
import { Suspense } from "react";

// ── Lazy-loaded page components (same as AdminLayout) ──────────────────

const ChannelsPage = lazyWithRetry(() => import("../pages/Control/Channels"), "../pages/Control/Channels");
const SessionsPage = lazyWithRetry(() => import("../pages/Control/Sessions"), "../pages/Control/Sessions");
const CronJobsPage = lazyWithRetry(() => import("../pages/Control/CronJobs"), "../pages/Control/CronJobs");
const HeartbeatPage = lazyWithRetry(() => import("../pages/Control/Heartbeat"), "../pages/Control/Heartbeat");
const AgentConfigPage = lazyWithRetry(() => import("../pages/Agent/Config"), "../pages/Agent/Config");
const SkillsPage = lazyWithRetry(() => import("../pages/Agent/Skills"), "../pages/Agent/Skills");
const SkillPoolPage = lazyWithRetry(() => import("../pages/Settings/SkillPool"), "../pages/Settings/SkillPool");
const MarketPage = lazyWithRetry(() => import("../pages/Settings/Market"), "../pages/Settings/Market");
const ToolsPage = lazyWithRetry(() => import("../pages/Agent/Tools"), "../pages/Agent/Tools");
const WorkspacePage = lazyWithRetry(() => import("../pages/Agent/Workspace"), "../pages/Agent/Workspace");
const MCPPage = lazyWithRetry(() => import("../pages/Agent/MCP"), "../pages/Agent/MCP");
const ACPPage = lazyWithRetry(() => import("../pages/Agent/ACP"), "../pages/Agent/ACP");
const ModelsPage = lazyWithRetry(() => import("../pages/Settings/Models"), "../pages/Settings/Models");
const EnvironmentsPage = lazyWithRetry(() => import("../pages/Settings/Environments"), "../pages/Settings/Environments");
const SecurityPage = lazyWithRetry(() => import("../pages/Settings/Security"), "../pages/Settings/Security");
const TokenUsagePage = lazyWithRetry(() => import("../pages/Settings/TokenUsage"), "../pages/Settings/TokenUsage");
const AgentStatsPage = lazyWithRetry(() => import("../pages/Settings/AgentStats"), "../pages/Settings/AgentStats");
const VoiceTranscriptionPage = lazyWithRetry(() => import("../pages/Settings/VoiceTranscription"), "../pages/Settings/VoiceTranscription");
const TeamCollaborationPage = lazyWithRetry(() => import("../pages/Settings/TeamCollaboration"), "../pages/Settings/TeamCollaboration");
const AgentsPage = lazyWithRetry(() => import("../pages/Settings/Agents"), "../pages/Settings/Agents");
const DebugPage = lazyWithRetry(() => import("../pages/Settings/Debug"), "../pages/Settings/Debug");
const BackupsPage = lazyWithRetry(() => import("../pages/Settings/Backups"), "../pages/Settings/Backups");
const PluginManagerPage = lazyWithRetry(() => import("../pages/Settings/PluginManager"), "../pages/Settings/PluginManager");
const LoopStudioPage = lazyWithRetry(() => import("../pages/Agent/Loop"), "../pages/Agent/Loop");

// ── Path → Component mapping ───────────────────────────────────────────

const PATH_TO_COMPONENT: Record<string, React.LazyExoticComponent<React.ComponentType<any>>> = {
  "/agents": AgentsPage,
  "/models": ModelsPage,
  "/security": SecurityPage,
  "/environments": EnvironmentsPage,
  "/channels": ChannelsPage,
  "/sessions": SessionsPage,
  "/cron-jobs": CronJobsPage,
  "/heartbeat": HeartbeatPage,
  "/workspace": WorkspacePage,
  "/skills": SkillsPage,
  "/skill-pool": SkillPoolPage,
  "/market": MarketPage,
  "/tools": ToolsPage,
  "/mcp": MCPPage,
  "/acp": ACPPage,
  "/agent-config": AgentConfigPage,
  "/agent-stats": AgentStatsPage,
  "/token-usage": TokenUsagePage,
  "/voice-transcription": VoiceTranscriptionPage,
  "/team-collaboration": TeamCollaborationPage,
  "/debug": DebugPage,
  "/backups": BackupsPage,
  "/plugin-manager": PluginManagerPage,
  "/loops": LoopStudioPage,
};

// ── Path → i18n title key ──────────────────────────────────────────────

const PATH_TO_TITLE_KEY: Record<string, string> = {
  "/agents": "nav.agents",
  "/models": "nav.models",
  "/security": "nav.security",
  "/environments": "nav.environments",
  "/channels": "nav.channels",
  "/sessions": "nav.sessions",
  "/cron-jobs": "nav.cronJobs",
  "/heartbeat": "nav.heartbeat",
  "/workspace": "nav.workspace",
  "/skills": "nav.skills",
  "/skill-pool": "nav.skillPool",
  "/market": "nav.market",
  "/tools": "nav.tools",
  "/mcp": "nav.mcp",
  "/acp": "nav.acp",
  "/agent-config": "nav.agentConfig",
  "/agent-stats": "nav.agentStats",
  "/token-usage": "nav.tokenUsage",
  "/voice-transcription": "nav.voiceTranscription",
  "/team-collaboration": "nav.teamCollaboration",
  "/debug": "nav.debug",
  "/backups": "nav.backups",
  "/plugin-manager": "nav.pluginManager",
  "/loops": "nav.loops",
};

// ── Context ────────────────────────────────────────────────────────────

interface NavigationModalContextValue {
  /** Open a page inside a modal. No-op if path is not supported. */
  openPageModal: (path: string) => void;
}

const NavigationModalContext = createContext<NavigationModalContextValue | null>(null);

/**
 * Check if a navigation modal context is available (i.e. we are inside
 * the Chat page). If so, return `openPageModal`; otherwise return `null`.
 */
export function useNavigationModal(): NavigationModalContextValue | null {
  return useContext(NavigationModalContext);
}

// ── Provider ───────────────────────────────────────────────────────────

export function NavigationModalProvider({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const [modalPath, setModalPath] = useState<string | null>(null);

  const openPageModal = useCallback((path: string) => {
    if (PATH_TO_COMPONENT[path]) {
      setModalPath(path);
    }
  }, []);

  const handleClose = useCallback(() => {
    setModalPath(null);
  }, []);

  const PageComponent = modalPath ? PATH_TO_COMPONENT[modalPath] : null;
  const titleKey = modalPath ? PATH_TO_TITLE_KEY[modalPath] : null;

  return (
    <NavigationModalContext.Provider value={{ openPageModal }}>
      {children}

      {PageComponent && (
        <Modal
          open={!!modalPath}
          onCancel={handleClose}
          title={titleKey ? t(titleKey) : ""}
          footer={null}
          destroyOnHidden
          width="90vw"
          centered
          styles={{
            body: {
              height: "75vh",
              overflow: "auto",
              padding: "16px 24px",
            },
          }}
        >
          <Suspense fallback={null}>
            <PageComponent />
          </Suspense>
        </Modal>
      )}
    </NavigationModalContext.Provider>
  );
}
