import {
  BulbOutlined,
  CopyOutlined,
  DownOutlined,
  ToolOutlined,
} from "@/components/ui/icons";
import { Collapse, Descriptions, Modal, Spin, Tag } from "@/components/ui";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useTranslation } from "react-i18next";
import type { PushMessage } from "../types";
import {
  formatToolBlockContent,
  formatToolInput,
  getDetailModalTitle,
  type TraceDisplayItem,
} from "../utils/traceUtils";
import { DEFAULT_AGENT_ID } from "../../../utils/agentDisplayName";
import styles from "../index.module.less";

const renderMarkdownText = (text: string, className: string) => (
  <div className={className}>
    <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
  </div>
);

interface InboxDetailProps {
  detailOpen: boolean;
  selectedMessage: PushMessage | null;
  traceLoading: boolean;
  traceEvents: TraceDisplayItem[];
  expandedTraceMap: Record<string, boolean>;
  traceContainerRef: React.RefObject<HTMLDivElement>;
  agentDisplayNameById: Map<string, string>;
  onClose: () => void;
  onToggleTracePanel: (key: string, active: boolean) => void;
  onCopyTraceBlock: (text: string) => Promise<void>;
  onTraceScroll: (scrollTop: number) => void;
}

export function InboxDetail({
  detailOpen,
  selectedMessage,
  traceLoading,
  traceEvents,
  expandedTraceMap,
  traceContainerRef,
  agentDisplayNameById,
  onClose,
  onToggleTracePanel,
  onCopyTraceBlock,
  onTraceScroll,
}: InboxDetailProps) {
  const { t } = useTranslation();

  return (
    <Modal
      open={detailOpen}
      onCancel={onClose}
      footer={null}
      width={820}
      title={getDetailModalTitle(selectedMessage, t)}
    >
      {selectedMessage ? (
        <div className={styles.messageDetail}>
          <Descriptions
            size="small"
            column={2}
            bordered
            className={styles.messageDetailMeta}
          >
            <Descriptions.Item label={t("inbox.detailStatus")}>
              <Tag
                color={
                  selectedMessage.metadata?.status === "error"
                    ? "error"
                    : "success"
                }
              >
                {selectedMessage.metadata?.status || "success"}
              </Tag>
            </Descriptions.Item>
            <Descriptions.Item label={t("inbox.detailAgent")}>
              {(() => {
                const agentId =
                  selectedMessage.metadata?.agentId || DEFAULT_AGENT_ID;
                return (
                  agentDisplayNameById.get(agentId) ||
                  (agentId === DEFAULT_AGENT_ID
                    ? t("agent.defaultDisplayName")
                    : agentId)
                );
              })()}
            </Descriptions.Item>
            <Descriptions.Item label={t("inbox.detailReceivedAt")}>
              {selectedMessage.createdAt.toLocaleString()}
            </Descriptions.Item>
            <Descriptions.Item label={t("inbox.detailTaskId")}>
              {selectedMessage.id || "-"}
            </Descriptions.Item>
          </Descriptions>

          <div className={styles.messageDetailBlock}>
            <div className={styles.messageDetailLabel}>
              {t("inbox.detailExecutionTrace")}
            </div>
            {traceLoading ? (
              <div className={styles.traceLoading}>
                <Spin size="small" />
              </div>
            ) : traceEvents.length > 0 ? (
              <div
                ref={traceContainerRef as React.RefObject<HTMLDivElement>}
                className={styles.traceContainer}
                onScroll={(event) => {
                  onTraceScroll(event.currentTarget.scrollTop);
                }}
              >
                <div className={styles.traceTimeline}>
                  {traceEvents.map((item: any, index: any) => {
                    const {
                      eventRecord,
                      eventType,
                      traceText,
                      collapsible,
                      collapseTitle,
                    } = item;
                    const kind = eventType;
                    const foldIcon = kind
                      .toLowerCase()
                      .includes("thinking") ? (
                      <BulbOutlined />
                    ) : kind.toLowerCase().includes("tool") ? (
                      <ToolOutlined />
                    ) : null;
                    const collapseKey = `trace-${item.at}-${index}`;
                    const isPanelActive = !!expandedTraceMap[collapseKey];
                    return (
                      <div
                        key={`${item.at}-${index}`}
                        className={styles.traceEntry}
                      >
                        {eventRecord.role === "user" && traceText ? (
                          <div className={styles.traceUserRow}>
                            <div className={styles.traceUserMessage}>
                              {traceText}
                            </div>
                          </div>
                        ) : kind === "push_preview" && traceText ? (
                          renderMarkdownText(
                            traceText,
                            `${styles.traceAssistantMessage} ${styles.traceStandaloneAligned}`,
                          )
                        ) : collapsible ? (
                          <Collapse
                            bordered={false}
                            ghost
                            activeKey={isPanelActive ? [collapseKey] : []}
                            onChange={(keys) => {
                              const nextActive = Array.isArray(keys)
                                ? keys.length > 0
                                : Boolean(keys);
                              onToggleTracePanel(collapseKey, nextActive);
                            }}
                            className={`${styles.traceCollapse} ${
                              isPanelActive ? styles.traceCollapseActive : ""
                            }`}
                            expandIcon={() => null}
                            items={[
                              {
                                key: collapseKey,
                                label: (
                                  <div className={styles.traceFoldHeader}>
                                    {foldIcon ? (
                                      <span className={styles.traceFoldIcon}>
                                        {foldIcon}
                                      </span>
                                    ) : null}
                                    <span className={styles.traceFoldTitle}>
                                      {collapseTitle}
                                    </span>
                                    <span
                                      className={`${
                                        styles.traceInlineChevron
                                      } ${
                                        isPanelActive
                                          ? styles.traceInlineChevronActive
                                          : ""
                                      }`}
                                    >
                                      <DownOutlined />
                                    </span>
                                  </div>
                                ),
                                children:
                                  item.renderKind === "tool_pair" ? (
                                    <div className={styles.toolDetailWrap}>
                                      {item.toolInput ? (
                                        <div className={styles.toolSection}>
                                          <div
                                            className={styles.traceCodeHeader}
                                          >
                                            <div
                                              className={
                                                styles.traceCodeTitle
                                              }
                                            >
                                              Input
                                            </div>
                                            <button
                                              type="button"
                                              className={
                                                styles.traceCodeCopyBtn
                                              }
                                              onClick={() =>
                                                void onCopyTraceBlock(
                                                  formatToolBlockContent(
                                                    formatToolInput(
                                                      item.toolInput || "",
                                                    ),
                                                  ),
                                                )
                                              }
                                              title={t("common.copy")}
                                            >
                                              <CopyOutlined />
                                            </button>
                                          </div>
                                          <pre
                                            className={styles.toolCodeBlock}
                                          >
                                            {formatToolBlockContent(
                                              formatToolInput(item.toolInput),
                                            )}
                                          </pre>
                                        </div>
                                      ) : null}
                                      {item.toolOutput ? (
                                        <div className={styles.toolSection}>
                                          <div
                                            className={styles.traceCodeHeader}
                                          >
                                            <div
                                              className={
                                                styles.traceCodeTitle
                                              }
                                            >
                                              Output
                                            </div>
                                            <button
                                              type="button"
                                              className={
                                                styles.traceCodeCopyBtn
                                              }
                                              onClick={() =>
                                                void onCopyTraceBlock(
                                                  formatToolBlockContent(
                                                    item.toolOutput || "",
                                                  ),
                                                )
                                              }
                                              title={t("common.copy")}
                                            >
                                              <CopyOutlined />
                                            </button>
                                          </div>
                                          <pre
                                            className={styles.toolCodeBlock}
                                          >
                                            {formatToolBlockContent(
                                              item.toolOutput,
                                            )}
                                          </pre>
                                        </div>
                                      ) : null}
                                    </div>
                                  ) : traceText ? (
                                    renderMarkdownText(
                                      traceText,
                                      styles.traceMarkdownBlock,
                                    )
                                  ) : (
                                    <pre className={styles.traceJsonBlock}>
                                      {JSON.stringify(eventRecord, null, 2)}
                                    </pre>
                                  ),
                              },
                            ]}
                          />
                        ) : traceText ? (
                          renderMarkdownText(
                            traceText,
                            `${styles.traceMarkdownBlock} ${styles.traceStandaloneAligned}`,
                          )
                        ) : (
                          <pre
                            className={`${styles.traceJsonBlock} ${styles.traceStandaloneAligned}`}
                          >
                            {JSON.stringify(eventRecord, null, 2)}
                          </pre>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : (
              <div className={styles.traceEmpty}>
                {t("inbox.detailTraceEmpty")}
              </div>
            )}
          </div>
        </div>
      ) : null}
    </Modal>
  );
}
