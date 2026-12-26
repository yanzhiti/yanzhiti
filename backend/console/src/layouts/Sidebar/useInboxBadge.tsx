/**
 * useInboxBadge — 轮询 inbox 未读事件 + push 待审批，汇总为 hasInboxUnread。
 * 每 6s 轮询一次，失败时保持上一次状态（静默退化保护）。
 * 根据 collapsed 派生 inboxLabel（展开态 Badge）。
 */
import { useState, useEffect } from "react";
import { Badge } from "@/components/ui";
import type React from "react";
import { consoleApi } from "../../api/modules/console";

const INBOX_BADGE_POLLING_MS = 6000;

import type { TFunction } from "i18next";

export interface UseInboxBadgeParams {
  collapsed: boolean;
  t: TFunction;
}

export interface UseInboxBadgeResult {
  hasInboxUnread: boolean;
  inboxLabel: React.ReactNode;
}

export function useInboxBadge({
  collapsed,
  t,
}: UseInboxBadgeParams): UseInboxBadgeResult {
  const [hasInboxUnread, setHasInboxUnread] = useState(false);

  useEffect(() => {
    const loadUnreadState = async () => {
      try {
        const [inboxRes, pushRes] = await Promise.all([
          consoleApi.getInboxEvents({
            unread_only: true,
            limit: 1,
          }),
          consoleApi.getPushMessages(),
        ]);
        const hasUnreadEvents = (inboxRes?.events?.length || 0) > 0;
        const hasPendingApprovals =
          (pushRes?.pending_approvals?.length || 0) > 0;
        setHasInboxUnread(hasUnreadEvents || hasPendingApprovals);
      } catch {
        // Keep previous state when polling fails.
      }
    };
    void loadUnreadState();
    const timer = window.setInterval(() => {
      void loadUnreadState();
    }, INBOX_BADGE_POLLING_MS);
    return () => window.clearInterval(timer);
  }, []);

  const inboxLabel = collapsed ? null : (
    <Badge dot={hasInboxUnread} color="rgba(255, 157, 77, 1)" offset={[5, 7]}>
      <span>{t("nav.inbox")}</span>
    </Badge>
  );

  return { hasInboxUnread, inboxLabel };
}
