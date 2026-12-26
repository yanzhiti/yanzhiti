import React, { useEffect, useRef } from "react";
import { Input } from "@/components/ui";
import type { InputRef } from "@/components/ui/types";
import type { ChatStatus } from "../../../../api/types/chat";
import { ChannelIcon } from "../../../Control/Channels/components";
import styles from "./index.module.less";

interface ChatSessionItemProps {
  sessionId: string;
  name: string;
  time?: string;
  channelKey?: string;
  channelLabel?: string;
  chatStatus?: ChatStatus;
  generating?: boolean;
  pinned?: boolean;
  active: boolean;
  disabled?: boolean;
  editing?: boolean;
  editValue?: string;
  onClick: (sessionId: string) => void;
  onEdit?: (sessionId: string, currentName: string) => void;
  onDelete?: (sessionId: string) => void;
  onPin?: (sessionId: string) => void;
  onEditChange?: (value: string) => void;
  onEditSubmit?: () => void;
  onEditCancel?: () => void;
  onContextMenu?: (sessionId: string, event: React.MouseEvent) => void;
}

const ChatSessionItem: React.FC<ChatSessionItemProps> = (props) => {
  const inputRef = useRef<InputRef>(null);

  // Focus & select input when entering edit mode
  useEffect(() => {
    if (props.editing && inputRef.current) {
      inputRef.current.focus();
    }
  }, [props.editing]);

  const handleClick = () => {
    if (props.disabled) return;
    if (props.editing) return;
    props.onClick(props.sessionId);
  };

  const handleDoubleClick = (event: React.MouseEvent) => {
    if (props.disabled) return;
    if (props.editing) return;
    event.stopPropagation();
    props.onEdit?.(props.sessionId, props.name);
  };

  const handleContextMenu = (event: React.MouseEvent) => {
    if (props.disabled) return;
    if (props.editing) return;
    event.preventDefault();
    event.stopPropagation();
    props.onContextMenu?.(props.sessionId, event);
  };

  const renderStatusDot = () => {
    if (props.generating) {
      return <span className={styles.statusDotGenerating} />;
    }
    if (props.chatStatus === "running") {
      return <span className={styles.statusDotRunning} />;
    }
    if (props.chatStatus === "finished") {
      return <span className={styles.statusDotFinished} />;
    }
    if (props.chatStatus === "error") {
      return <span className={styles.statusDotError} />;
    }
    return null;
  };

  return (
    <div
      className={`${styles.item} ${props.active ? styles.active : ""} ${
        props.disabled ? styles.disabled : ""
      }`}
      onClick={handleClick}
      onDoubleClick={handleDoubleClick}
      onContextMenu={handleContextMenu}
      data-session-id={props.sessionId}
    >
      <div className={styles.iconCell}>
        {props.pinned && (
          <span
            className={styles.pinIndicator}
            title="Pinned"
            aria-label="pinned"
          />
        )}
      </div>
      <div className={styles.contentCell}>
        {props.editing ? (
          <Input
            ref={inputRef}
            size="small"
            value={props.editValue}
            onChange={(e: any) => props.onEditChange?.(e.target.value)}
            onPressEnter={props.onEditSubmit}
            onBlur={props.onEditSubmit}
            onKeyDown={(e: any) => {
              if (e.key === "Escape") {
                props.onEditCancel?.();
              }
            }}
            onClick={(e: any) => e.stopPropagation()}
            onDoubleClick={(e: any) => e.stopPropagation()}
          />
        ) : (
          <div className={styles.nameRow}>
            {props.channelKey && (
              <span
                className={styles.channelIcon}
                title={props.channelLabel}
                aria-label={props.channelLabel}
              >
                <ChannelIcon channelKey={props.channelKey} size={14} />
              </span>
            )}
            <span className={styles.name}>{props.name}</span>
            {renderStatusDot()}
          </div>
        )}
        {props.time && !props.editing && (
          <div className={styles.timeRow}>{props.time}</div>
        )}
      </div>
    </div>
  );
};

export default ChatSessionItem;
