import { useEffect, useMemo, useState } from "react";
import { Badge, Empty, Tabs, message } from "@/components/ui";
import { Bell, PackageOpen } from "lucide-react";
import { useTranslation } from "react-i18next";
import { PageHeader } from "@/components/PageHeader";
import { PageContainer } from "@/components/PageContainer";
import { useApprovalContext } from "../../contexts/ApprovalContext";
import { useInboxData } from "./hooks/useInboxData";
import { useTraceViewer } from "./hooks/useTraceViewer";
import { useAgentStore } from "../../stores/agentStore";
import {
  DEFAULT_AGENT_ID,
  getAgentDisplayName,
} from "../../utils/agentDisplayName";
import {
  ApprovalList,
  InboxDetail,
  InboxFilterBar,
  InboxList,
} from "./components";
import styles from "./index.module.less";

type TabKey = "approvals" | "messages";
const INBOX_TAB_STORAGE_KEY = "yanzhiti.inbox.activeTab";
const PUSH_MESSAGES_PAGE_SIZE = 5;

const resolveInitialTab = (): TabKey => {
  if (typeof window === "undefined") {
    return "messages";
  }
  const stored = window.localStorage.getItem(INBOX_TAB_STORAGE_KEY);
  if (stored === "approvals" || stored === "messages") {
    return stored;
  }
  return "messages";
};

export default function InboxPage() {
  const { t } = useTranslation();
  const [activeTab, setActiveTab] = useState<TabKey>(resolveInitialTab);
  const [markAllReading, setMarkAllReading] = useState(false);
  const [selectedAgentFilter, setSelectedAgentFilter] = useState<
    string | undefined
  >(undefined);
  const [messagesPage, setMessagesPage] = useState(1);
  const [selectedMessageIds, setSelectedMessageIds] = useState<string[]>([]);
  const [batchMode, setBatchMode] = useState(false);
  const agents = useAgentStore((state) => state.agents);
  const { approvals: pendingApprovals } = useApprovalContext();
  const {
    summary,
    pushMessages,
    markMessageAsRead,
    markAllMessagesAsRead,
    deleteMessage,
    deleteMessages,
  } = useInboxData();
  const agentDisplayNameById = useMemo(
    () =>
      new Map(agents.map((agent) => [agent.id, getAgentDisplayName(agent, t)])),
    [agents, t],
  );
  const filteredPushMessages = useMemo(() => {
    if (!selectedAgentFilter) {
      return pushMessages;
    }
    return pushMessages.filter(
      (message) =>
        (message.metadata?.agentId || DEFAULT_AGENT_ID) === selectedAgentFilter,
    );
  }, [pushMessages, selectedAgentFilter]);
  const urgentApprovalCount = useMemo(
    () =>
      pendingApprovals.filter((item: any) =>
        ["high", "critical"].includes(item.severity?.toLowerCase?.() || ""),
      ).length,
    [pendingApprovals],
  );
  const pagedPushMessages = useMemo(() => {
    const start = (messagesPage - 1) * PUSH_MESSAGES_PAGE_SIZE;
    return filteredPushMessages.slice(start, start + PUSH_MESSAGES_PAGE_SIZE);
  }, [filteredPushMessages, messagesPage]);
  const currentPageMessageIds = useMemo(
    () => pagedPushMessages.map((item: any) => item.id),
    [pagedPushMessages],
  );
  const allCurrentPageSelected = useMemo(
    () =>
      currentPageMessageIds.length > 0 &&
      currentPageMessageIds.every((id: any) => selectedMessageIds.includes(id)),
    [currentPageMessageIds, selectedMessageIds],
  );
  const totalMessagePages = Math.max(
    1,
    Math.ceil(filteredPushMessages.length / PUSH_MESSAGES_PAGE_SIZE),
  );
  const {
    detailOpen,
    selectedMessage,
    traceLoading,
    traceEvents,
    expandedTraceMap,
    traceContainerRef,
    openMessageDetail,
    closeDetail,
    toggleTracePanel,
    copyTraceBlock,
    handleTraceScroll,
  } = useTraceViewer(markMessageAsRead);

  useEffect(() => {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(INBOX_TAB_STORAGE_KEY, activeTab);
    }
  }, [activeTab]);

  useEffect(() => {
    if (messagesPage > totalMessagePages) {
      setMessagesPage(totalMessagePages);
    }
  }, [messagesPage, totalMessagePages]);

  useEffect(() => {
    const validIdSet = new Set(pushMessages.map((item: any) => item.id));
    setSelectedMessageIds((prev) => prev.filter((id: any) => validIdSet.has(id)));
  }, [pushMessages]);

  useEffect(() => {
    setMessagesPage(1);
  }, [selectedAgentFilter]);

  const handleViewMessage = (messageId: string) => {
    const found = pushMessages.find((item: any) => item.id === messageId);
    if (!found) {
      message.warning(t("inbox.messageNotFound"));
      return;
    }
    openMessageDetail(found);
  };

  const handleMarkAllRead = async () => {
    if (summary.pushMessages.unread <= 0) {
      message.info(t("inbox.markAllReadNoUnread"));
      return;
    }
    setMarkAllReading(true);
    try {
      const updated = await markAllMessagesAsRead();
      message.success(t("inbox.markAllReadSuccess", { count: updated }));
    } catch {
      message.error(t("common.operationFailed"));
    } finally {
      setMarkAllReading(false);
    }
  };

  const handleToggleMessageSelection = (
    messageId: string,
    checked: boolean,
  ) => {
    setSelectedMessageIds((prev) => {
      if (checked) {
        if (prev.includes(messageId)) return prev;
        return [...prev, messageId];
      }
      return prev.filter((id: any) => id !== messageId);
    });
  };

  const handleToggleSelectCurrentPage = (checked: boolean) => {
    setSelectedMessageIds((prev) => {
      const pageSet = new Set(currentPageMessageIds);
      if (checked) {
        const merged = new Set(prev);
        currentPageMessageIds.forEach((id: any) => merged.add(id));
        return Array.from(merged);
      }
      return prev.filter((id: any) => !pageSet.has(id));
    });
  };

  const handleBatchDeleteMessages = async () => {
    if (!selectedMessageIds.length) return;
    const deletedCount = await deleteMessages(selectedMessageIds);
    setSelectedMessageIds([]);
    if (deletedCount > 0) {
      message.success(t("inbox.batchDeleteSuccess", { count: deletedCount }));
    }
  };

  const tabItems = [
    {
      key: "messages",
      label: (
        <span className={styles.tabLabel}>
          <Bell size={16} />
          {t("inbox.tabPushMessages")}
          {summary.pushMessages.unread > 0 && (
            <Badge count={summary.pushMessages.unread} color="#0064fd" />
          )}
        </span>
      ),
      children: (
        <div className={styles.tabContent}>
          <InboxFilterBar
            selectedAgentFilter={selectedAgentFilter}
            onAgentFilterChange={(value: any) => setSelectedAgentFilter(value)}
            pushMessages={pushMessages}
            filteredPushMessages={filteredPushMessages}
            agentDisplayNameById={agentDisplayNameById}
            batchMode={batchMode}
            allCurrentPageSelected={allCurrentPageSelected}
            selectedCount={selectedMessageIds.length}
            currentPageEmpty={currentPageMessageIds.length <= 0}
            unreadCount={summary.pushMessages.unread}
            markAllReading={markAllReading}
            onToggleSelectAll={handleToggleSelectCurrentPage}
            onBatchDelete={handleBatchDeleteMessages}
            onEnterBatch={() => setBatchMode(true)}
            onExitBatch={() => {
              setBatchMode(false);
              setSelectedMessageIds([]);
            }}
            onMarkAllRead={handleMarkAllRead}
          />
          {filteredPushMessages.length > 0 ? (
            <InboxList
              messages={pagedPushMessages}
              onMarkAsRead={markMessageAsRead}
              onDelete={deleteMessage}
              onView={handleViewMessage}
              selectedIds={selectedMessageIds}
              batchMode={batchMode}
              onSelectChange={handleToggleMessageSelection}
              page={messagesPage}
              total={filteredPushMessages.length}
              pageSize={PUSH_MESSAGES_PAGE_SIZE}
              onPageChange={setMessagesPage}
            />
          ) : (
            <Empty description={t("inbox.emptyPush")} />
          )}
        </div>
      ),
    },
    {
      key: "approvals",
      label: (
        <span className={styles.tabLabel}>
          <PackageOpen size={16} />
          {t("inbox.tabApprovals")}
          {urgentApprovalCount > 0 && (
            <Badge count={urgentApprovalCount} color="#0064fd" />
          )}
        </span>
      ),
      children: <ApprovalList />,
    },
  ];

  return (
    <PageContainer
      className={styles.inboxPage}
      header={<PageHeader items={[{ title: t("inbox.title") }]} extra={null} />}
    >
      <div className={styles.pageContent}>
        <Tabs
          activeKey={activeTab}
          onChange={(key: any) => setActiveTab(key as TabKey)}
          items={tabItems}
          className={styles.inboxTabs}
        />
      </div>
      <InboxDetail
        detailOpen={detailOpen}
        selectedMessage={selectedMessage}
        traceLoading={traceLoading}
        traceEvents={traceEvents}
        expandedTraceMap={expandedTraceMap}
        traceContainerRef={traceContainerRef}
        agentDisplayNameById={agentDisplayNameById}
        onClose={closeDetail}
        onToggleTracePanel={toggleTracePanel}
        onCopyTraceBlock={copyTraceBlock}
        onTraceScroll={handleTraceScroll}
      />
    </PageContainer>
  );
}
