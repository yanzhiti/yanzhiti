import { useMemo } from "react";
import { Button, Checkbox, Popconfirm, Select } from "@/components/ui";
import { useTranslation } from "react-i18next";
import type { PushMessage } from "../types";
import { DEFAULT_AGENT_ID } from "../../../utils/agentDisplayName";
import styles from "../index.module.less";

interface InboxFilterBarProps {
  selectedAgentFilter: string | undefined;
  onAgentFilterChange: (value: string | undefined) => void;
  pushMessages: PushMessage[];
  filteredPushMessages: PushMessage[];
  agentDisplayNameById: Map<string, string>;
  batchMode: boolean;
  allCurrentPageSelected: boolean;
  selectedCount: number;
  currentPageEmpty: boolean;
  unreadCount: number;
  markAllReading: boolean;
  onToggleSelectAll: (checked: boolean) => void;
  onBatchDelete: () => void;
  onEnterBatch: () => void;
  onExitBatch: () => void;
  onMarkAllRead: () => void;
}

export function InboxFilterBar({
  selectedAgentFilter,
  onAgentFilterChange,
  pushMessages,
  filteredPushMessages,
  agentDisplayNameById,
  batchMode,
  allCurrentPageSelected,
  selectedCount,
  currentPageEmpty,
  unreadCount,
  markAllReading,
  onToggleSelectAll,
  onBatchDelete,
  onEnterBatch,
  onExitBatch,
  onMarkAllRead,
}: InboxFilterBarProps) {
  const { t } = useTranslation();
  const agentOptions = useMemo(() => {
    const ids = new Set<string>(
      filteredPushMessages.map(
        (message) => message.metadata?.agentId || DEFAULT_AGENT_ID,
      ),
    );
    pushMessages.forEach((message) => {
      ids.add(message.metadata?.agentId || DEFAULT_AGENT_ID);
    });
    const options = Array.from(ids)
      .filter(Boolean)
      .sort((a: any, b: any) => a.localeCompare(b))
      .map((id: any) => ({
        value: id,
        label:
          agentDisplayNameById.get(id) ||
          (id === DEFAULT_AGENT_ID ? t("agent.defaultDisplayName") : id),
      }));
    return options;
  }, [agentDisplayNameById, filteredPushMessages, pushMessages, t]);

  return (
    <div className={styles.messagesToolbar}>
      <div className={styles.messagesSelectionTools}>
        <Select
          size="middle"
          value={selectedAgentFilter}
          onChange={(value: any) => onAgentFilterChange(value)}
          allowClear
          options={agentOptions}
          style={{ width: 180 }}
          placeholder={t("inbox.filterByAgent")}
        />
      </div>
      <div className={styles.messagesSelectionTools}>
        {batchMode ? (
          <>
            <Checkbox
              checked={allCurrentPageSelected}
              onChange={(checked) => onToggleSelectAll(checked)}
              disabled={currentPageEmpty}
            >
              {t("inbox.selectAllCurrentPage")}
            </Checkbox>
            <span className={styles.selectedCountText}>
              {t("inbox.selectedItems", {
                count: selectedCount,
              })}
            </span>
            <Popconfirm
              title={t("inbox.batchDeleteConfirm", {
                count: selectedCount,
              })}
              onConfirm={() => void onBatchDelete()}
              okText={t("common.confirm")}
              cancelText={t("common.cancel")}
              disabled={selectedCount <= 0}
            >
              <Button danger disabled={selectedCount <= 0}>
                {t("inbox.batchDeleteButton")}
              </Button>
            </Popconfirm>
            <Button onClick={onExitBatch}>
              {t("inbox.exitBatch")}
            </Button>
          </>
        ) : (
          <>
            <Button onClick={onEnterBatch}>
              {t("inbox.batchOperation")}
            </Button>
            <Button
              onClick={() => void onMarkAllRead()}
              loading={markAllReading}
              disabled={unreadCount <= 0}
            >
              {t("inbox.markAllRead")}
            </Button>
          </>
        )}
      </div>
    </div>
  );
}
