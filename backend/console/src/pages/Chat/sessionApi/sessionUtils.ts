import type {
  IAgentScopeRuntimeWebUISession,
} from "@/components/chatRuntime";
import type { ChatHistory } from "../../../api";
import type { ExtendedSession } from "./types";

/** Returns true when id is a pure numeric local timestamp (not a backend UUID). */
export const isLocalTimestamp = (id: string): boolean => /^\d+$/.test(id);

/** Detect if backend is still generating content for this chat.
 *  Only trust the explicit `status` field from the backend.
 *  When status is missing (undefined) treat the chat as idle to avoid
 *  false-positive reconnects that cause infinite loading (issue #4903).
 */
export const isGenerating = (chatHistory: ChatHistory): boolean => {
  return chatHistory.status === "running";
};

/**
 * Resolve and persist the real backend UUID for a local timestamp session.
 * Stores the real UUID as realId while keeping the timestamp as id, so the
 * library's internal currentSessionId (timestamp) remains valid.
 * Returns the resolved real UUID, or null if not found.
 */
export const resolveRealId = (
  sessionList: IAgentScopeRuntimeWebUISession[],
  tempSessionId: string,
): { list: IAgentScopeRuntimeWebUISession[]; realId: string | null } => {
  // 1) Exact match: a session whose id already equals the temp timestamp
  //    (e.g. after applyChatsToSessionList merged it).
  let realSession = sessionList.find((s) => s.id === tempSessionId);

  // 2) Fallback: match by sessionId, but only consider sessions that have
  //    NOT yet been resolved (no realId) to avoid stealing another session's
  //    backend UUID — same class of bug as #3843.
  if (!realSession) {
    realSession = sessionList.find(
      (s) =>
        (s as ExtendedSession).sessionId === tempSessionId &&
        !(s as ExtendedSession).realId,
    );
  }

  if (!realSession) return { list: sessionList, realId: null };

  const realUUID = realSession.id;
  (realSession as ExtendedSession).realId = realUUID;
  realSession.id = tempSessionId;
  return {
    list: [realSession, ...sessionList.filter((s) => s !== realSession)],
    realId: realUUID,
  };
};
