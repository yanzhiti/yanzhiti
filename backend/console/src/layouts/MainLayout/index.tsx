import { Suspense } from "react";
import { Layout } from "@/components/ui";
import { Routes, Route, Navigate, useLocation } from "react-router-dom";
import Header from "../Header";
import Sidebar from "../Sidebar";
import ConsolePollService from "../../components/ConsolePollService";
import { PageBoundary } from "../../components/PageBoundary";
import { useSyncCodingMode } from "../../stores/useSyncCodingMode";
import { useSyncSpeedMode } from "../../stores/useSyncSpeedMode";
import { useCodingMode } from "../../stores/codingModeStore";
import { useSidebarStore } from "../../stores/sidebarStore";
import { NavigationModalProvider } from "../../contexts/NavigationModalContext";
import { lazyWithRetry } from "../../utils/lazyWithRetry";
import { KEY_TO_PATH } from "../constants";
import styles from "../index.module.less";

const { Content } = Layout;

// Lazily load page bundles so Chat and Coding ship as separate chunks,
// reducing first-paint bundle size. Both are wrapped in <Suspense> below.
const Chat = lazyWithRetry(() => import("../../pages/Chat"), "../../pages/Chat");
const CodingPage = lazyWithRetry(() => import("../../pages/Coding"), "../../pages/Coding");
const CodeGraphPage = lazyWithRetry(() => import("../../pages/CodeGraph"), "../../pages/CodeGraph");
const MCPPage = lazyWithRetry(() => import("../../pages/Agent/MCP"), "../../pages/Agent/MCP");
const ChannelsPage = lazyWithRetry(() => import("../../pages/Control/Channels"), "../../pages/Control/Channels");
const InboxPage = lazyWithRetry(() => import("../../pages/Inbox"), "../../pages/Inbox");
const OrgIntelligencePage = lazyWithRetry(() => import("../../pages/OrgIntelligence"), "../../pages/OrgIntelligence");
const DAGEditorPage = lazyWithRetry(() => import("../../pages/DAGEditor"), "../../pages/DAGEditor");

// Route "/" lands here. Waits for useSyncCodingMode to populate the store
// from the backend before deciding where to send the user.
function DefaultRedirect() {
  const { codingMode, initialized } = useCodingMode();
  if (!initialized) {
    return null;
  }
  return <Navigate to={codingMode ? "/coding" : "/chat"} replace />;
}

function useMainSelectedKey(pathname: string) {
  // 将当前路径映射到 Sidebar 菜单 key；chat 同时匹配 /chat 与 /coding
  return (
    Object.entries(KEY_TO_PATH).find(([, path]) => {
      if (path === "/chat") {
        return pathname === "/chat" || pathname.startsWith("/chat/");
      }
      if (path === "/coding") {
        return pathname === "/coding" || pathname.startsWith("/coding/");
      }
      return pathname === path || pathname.startsWith(`${path}/`);
    })?.[0] || ""
  );
}

export default function MainLayout() {
  // Backend is the source of truth for Coding Mode state
  useSyncCodingMode();
  // Backend is the source of truth for Speed Mode state
  useSyncSpeedMode();

  const location = useLocation();
  const isCodingRoute = location.pathname === "/coding" || location.pathname.startsWith("/coding/");
  const selectedKey = useMainSelectedKey(location.pathname);
  const { hidden: sidebarHidden } = useSidebarStore();

  return (
    <NavigationModalProvider>
      <Layout className={styles.mainLayout}>
        {/* Sidebar only — hidden independently of the header banner. */}
        {!sidebarHidden && !isCodingRoute && <Sidebar selectedKey={selectedKey} />}
        <Layout>
          {/* Header (logo banner) is always shown, even when sidebar is hidden. */}
          {!isCodingRoute && <Header />}
          <Content
            className={styles.chatContent}
            style={isCodingRoute ? { height: "100vh", flex: "none" } : undefined}
          >
            <ConsolePollService />
            <Suspense fallback={null}>
              <Routes>
                <Route path="/" element={<DefaultRedirect />} />
                <Route
                  path="/chat/*"
                  element={
                    <PageBoundary resetKey="chat">
                      <Chat />
                    </PageBoundary>
                  }
                />
                <Route
                  path="/coding"
                  element={
                    <PageBoundary resetKey="coding">
                      <CodingPage />
                    </PageBoundary>
                  }
                />
                <Route
                  path="/code-graph"
                  element={
                    <PageBoundary resetKey="code-graph">
                      <CodeGraphPage />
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
                  path="/channels"
                  element={
                    <PageBoundary resetKey="channels">
                      <ChannelsPage />
                    </PageBoundary>
                  }
                />
                <Route
                  path="/inbox"
                  element={
                    <PageBoundary resetKey="inbox">
                      <InboxPage />
                    </PageBoundary>
                  }
                />
                <Route
                  path="/org-intelligence"
                  element={
                    <PageBoundary resetKey="org-intelligence">
                      <OrgIntelligencePage />
                    </PageBoundary>
                  }
                />
                <Route
                  path="/dag-editor"
                  element={
                    <PageBoundary resetKey="dag-editor">
                      <DAGEditorPage />
                    </PageBoundary>
                  }
                />
              </Routes>
            </Suspense>
          </Content>
        </Layout>
      </Layout>
    </NavigationModalProvider>
  );
}
