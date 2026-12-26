import React, { useEffect, useMemo, useRef } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useChatAnywhereSessionsState } from "@/components/chatRuntime";
import sessionApi from "../../sessionApi";

/**
 * URL chatId → context currentSessionId (one direction of bidirectional sync).
 *
 * Only reacts to URL or session list changes. currentSessionId is read via ref
 * to avoid triggering the effect when the context changes from the other direction
 * (context → URL via onSessionSelected), which would cause circular re-loads.
 *
 * IMPORTANT: sessions array reference changes (e.g. from polling in pinned drawer)
 * must NOT re-trigger setCurrentSessionId when the chatId hasn't changed, otherwise
 * it causes an infinite loop of getSession calls bouncing between two chat IDs.
 */
const ChatSessionInitializer: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const chatId = useMemo(() => {
    const match = location.pathname.match(/^\/chat\/(.+)$/);
    return match?.[1];
  }, [location.pathname]);

  const { sessions, currentSessionId, setCurrentSessionId } =
    useChatAnywhereSessionsState();

  const currentSessionIdRef = useRef(currentSessionId);
  currentSessionIdRef.current = currentSessionId;

  /** Guards the one-time "claim new session" effect below against re-entry
   *  (StrictMode double-invoke, polling re-renders, etc.). */
  const claimedNewRef = useRef(false);

  /** When the URL is the "new conversation" sentinel (/chat/new), claim a real
   *  local session immediately so the conversation gets a stable id. Without
   *  this, the backend runs under the literal id "new", never persists it, and
   *  a page refresh drops the whole chat. createSession allocates a local id
   *  and onSessionCreated navigates to /chat/{localId}. */
  useEffect(() => {
    if (chatId === "new") {
      // Once we've moved off "/chat/new", allow claiming again for the next
      // genuinely new conversation.
      if (claimedNewRef.current) return;
      claimedNewRef.current = true;
      claimFreshSession();
      return;
    }
    // Bare "/chat" (or "/") with no existing session to resume: claim a fresh
    // local session immediately. Without this, the first message is sent with
    // an empty session_id, which the backend collapses onto the SHARED
    // console:default ChatSpec — so every "new" conversation overwrites the
    // previous one, the URL never gets a unique id, and a reload can't restore
    // the right conversation. Claiming a real local id makes the conversation
    // addressable (URL /chat/{id}) and persist under its own ChatSpec.
    // Returning users with history keep their auto-selected session (handled
    // by onSessionSelected elsewhere), so we only claim when there is nothing
    // to resume.
    if (!chatId && sessions.length === 0 && !claimedNewRef.current) {
      claimedNewRef.current = true;
      claimFreshSession();
      return;
    }
    // Once we've moved off a claimable state, allow claiming again for the
    // next genuinely new conversation.
    claimedNewRef.current = false;
  }, [chatId, sessions]);

  /** Allocate a local session id and point the URL at it so the conversation
   *  is addressable and survives a reload. Centralised so both the
   *  "/chat/new" sentinel and the bare "/chat" fallback share identical
   *  behaviour. */
  function claimFreshSession() {
    // createSession allocates a local id (set on window.currentSessionId
    // synchronously) and notifies the session API; we then point the URL at
    // that id so the conversation is addressable and survives a reload. Doing
    // the navigation here (rather than relying on the onSessionCreated
    // callback) avoids ordering issues between this effect and the callback
    // registration in useChatSession.
    sessionApi.createSession({});
    const localId = window.currentSessionId;
    if (localId && localId !== "new") {
      navigate(`/chat/${localId}`, { replace: true });
    }
  }

  /** Track the last chatId for which we called setCurrentSessionId, so that
   *  subsequent sessions array reference changes (from polling in pinned drawer)
   *  don't re-trigger setCurrentSessionId and cause infinite getSession loops. */
  const lastAppliedChatIdRef = useRef<string | undefined>(undefined);

  useEffect(() => {
    if (!chatId || !sessions.length) return;

    // Issue #4557: Do NOT trigger setCurrentSessionId while a user-initiated
    // session switch is in progress. This breaks the infinite loop where
    // onSessionSelected → navigate → this effect → setCurrentSessionId →
    // library getSession → onSessionSelected → …
    if (sessionApi.isSessionSwitching) return;

    // If onSessionSelected already navigated to this chatId, skip.
    // This prevents the displayId→realId URL change from triggering
    // an unnecessary setCurrentSessionId(realId) that would cause
    // a redundant getSession call (issue #4557).
    if (sessionApi.lastNavigatedChatId === chatId) {
      lastAppliedChatIdRef.current = chatId;
      sessionApi.lastNavigatedChatId = null;
      return;
    }

    // If we already applied this exact chatId and the context is in sync, skip.
    // This prevents the polling-triggered sessions refresh (pinned drawer)
    // from re-calling setCurrentSessionId and causing circular getSession loops.
    if (chatId === lastAppliedChatIdRef.current) {
      return;
    }

    // Match by id OR sessionId: a backend ChatSpec's list entry id is the
    // backend UUID while its sessionId holds the local timestamp the URL uses
    // (see chatSpecToSession). A reload of /chat/{timestamp} must resolve via
    // sessionId, otherwise the URL id can never match and the chat stays blank.
    const matching = sessions.find(
      (s) => s.id === chatId || s.sessionId === chatId,
    );
    if (matching && currentSessionIdRef.current !== matching.id) {
      lastAppliedChatIdRef.current = chatId;
      setCurrentSessionId(matching.id);
    } else if (matching) {
      // Already in sync, just record that we've handled this chatId
      lastAppliedChatIdRef.current = chatId;
    }
    // Intentionally exclude currentSessionId from deps: only react to URL / session list changes.
    // currentSessionId is read via ref to avoid circular triggers.
  }, [chatId, sessions, setCurrentSessionId]);

  return null;
};

export default ChatSessionInitializer;
