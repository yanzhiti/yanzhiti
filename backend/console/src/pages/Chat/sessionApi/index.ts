import {
  IAgentScopeRuntimeWebUISession,
  IAgentScopeRuntimeWebUISessionAPI,
  IAgentScopeRuntimeWebUIMessage,
} from "@/components/chatRuntime";
import api, {
  type ChatSpec,
  type Message,
} from "../../../api";
import type { CustomWindow, ExtendedSession } from "./types";
import {
  DEFAULT_CHANNEL,
  DEFAULT_SESSION_NAME,
  DEFAULT_USER_ID,
  ROLE_USER,
} from "./types";
import {
  buildUserCard,
  chatSpecToSession,
  convertMessages,
  extractTextFromContent,
} from "./messageConverters";
import {
  clearPendingUserMessage,
  loadPendingUserMessage,
  savePendingUserMessage,
} from "./pendingUserMessages";
import { isGenerating, isLocalTimestamp, resolveRealId } from "./sessionUtils";

// Module-scoped typed `window` declaration (kept at use-site: `declare const`
// is not exported across modules, so moving it to types.ts would hide it here).
declare const window: CustomWindow;

class SessionApi implements IAgentScopeRuntimeWebUISessionAPI {
  private sessionList: IAgentScopeRuntimeWebUISession[] = [];

  /** Pending realId resolvers (event-driven instead of setTimeout busy-wait). */
  private realIdResolvers: Map<string, Array<() => void>> = new Map();

  /** Notify any pending waiters that a session's realId has been resolved. */
  private notifyRealIdResolved(sessionId: string): void {
    const resolvers = this.realIdResolvers.get(sessionId);
    if (resolvers) {
      this.realIdResolvers.delete(sessionId);
      for (const resolve of resolvers) resolve();
    }
  }

  /** When set, the first getSessionList call moves this session to the front,
   *  so the library's useMount auto-selects it instead of sessions[0]. */
  preferredChatId: string | null = null;

  // Session switch lock (issue #4557): blocks all clicks until the current
  // switch completes (data loaded + URL updated) to prevent infinite loops.
  isSessionSwitching = false;

  /** Short-lived result cache so the library's subsequent getSession call
   *  (setCurrentSessionId → useAsyncEffect) reuses the fetched session. */
  private sessionResultCache: Map<string, IAgentScopeRuntimeWebUISession> =
    new Map();

  /** Pre-load a session BEFORE setting currentSessionId, so the library's
   *  automatic getSession call hits the result cache. Returns realId. */
  async preloadSession(sessionId: string): Promise<{
    session: IAgentScopeRuntimeWebUISession;
    realId: string | null;
  }> {
    this.isSessionSwitching = true;
    try {
      const session = await this.getSession(sessionId);
      const extendedSession = session as ExtendedSession;
      const realId = extendedSession.realId || null;

      this.sessionResultCache.set(sessionId, session);
      if (realId) {
        this.sessionResultCache.set(realId, session);
      }
      setTimeout(() => {
        this.sessionResultCache.delete(sessionId);
        if (realId) this.sessionResultCache.delete(realId);
      }, 3000);

      return { session, realId };
    } catch (error) {
      this.isSessionSwitching = false;
      throw error;
    }
  }

  /** Called after navigate + setCurrentSessionId are both done. */
  finishSessionSwitch(): void {
    this.isSessionSwitching = false;
  }

  /** Cache the latest user message so it can be patched into history during
   *  reconnect (backend only persists it after generation completes). */
  setLastUserMessage(sessionId: string, text: string): void {
    if (!sessionId || !text) return;
    savePendingUserMessage(sessionId, text);
  }

  /** Deduplicates concurrent getSessionList calls (one network request). */
  private sessionListRequest: Promise<IAgentScopeRuntimeWebUISession[]> | null =
    null;

  /** Deduplicates concurrent getSession calls for the same sessionId. */
  private sessionRequests: Map<
    string,
    Promise<IAgentScopeRuntimeWebUISession>
  > = new Map();

  /** Called when a temp timestamp session id resolves to a real backend UUID. */
  onSessionIdResolved: ((tempId: string, realId: string) => void) | null = null;

  /** Called after a session is removed (consumers clear the URL id). */
  onSessionRemoved: ((removedId: string) => void) | null = null;

  /** Called when a session is selected (consumers update the URL). */
  onSessionSelected:
    | ((sessionId: string | null | undefined, realId: string | null) => void)
    | null = null;

  /** Last chatId onSessionSelected navigated to (avoids re-triggering
   *  setCurrentSessionId for a URL change already handled — issue #4557). */
  lastNavigatedChatId: string | null = null;

  /** Called when a new session is created (consumers update the URL). */
  onSessionCreated: ((sessionId: string) => void) | null = null;

  /** 会话切换前调用（新建聊天 / 切换到其它会话）。消费者应在此终止在飞的
   *  生成流并复位输入区，否则「正在生成」状态会跨会话残留，导致新会话的
   *  输入框仍被禁用、「停止生成」按钮也不消失。 */
  onBeforeSessionSwitch: (() => void) | null = null;

  /** When reconnecting to a running conversation, the backend history may not
   *  include the latest user message. If generating, patch the cached text in.
   *  When not generating, clear the cached entry. */
  private patchLastUserMessage(
    messages: IAgentScopeRuntimeWebUIMessage[],
    generating: boolean,
    backendSessionId: string,
  ): void {
    if (!generating) {
      clearPendingUserMessage(backendSessionId);
      return;
    }

    const cachedText = loadPendingUserMessage(backendSessionId);
    if (!cachedText) return;

    const lastMsg = messages[messages.length - 1];
    if (lastMsg?.role === ROLE_USER) {
      const text = extractTextFromContent(
        lastMsg?.cards?.[0]?.data?.input?.[0]?.content,
      );
      if (!text) {
        lastMsg.cards = buildUserCard({
          content: [{ type: "text", text: cachedText }],
          role: ROLE_USER,
        } as Message).cards;
      }
    } else {
      messages.push(
        buildUserCard({
          content: [{ type: "text", text: cachedText }],
          role: ROLE_USER,
        } as Message),
      );
    }
  }

  private createEmptySession(sessionId: string): ExtendedSession {
    window.currentSessionId = sessionId;
    window.currentUserId = DEFAULT_USER_ID;
    window.currentChannel = DEFAULT_CHANNEL;
    return {
      id: sessionId,
      name: DEFAULT_SESSION_NAME,
      sessionId,
      userId: DEFAULT_USER_ID,
      channel: DEFAULT_CHANNEL,
      messages: [],
      meta: {},
    } as ExtendedSession;
  }

  private updateWindowVariables(session: ExtendedSession): void {
    window.currentSessionId = session.sessionId || "";
    window.currentUserId = session.userId || DEFAULT_USER_ID;
    window.currentChannel = session.channel || DEFAULT_CHANNEL;
  }

  private getLocalSession(sessionId: string): IAgentScopeRuntimeWebUISession {
    const local = this.sessionList.find((s) => s.id === sessionId);
    if (local) {
      this.updateWindowVariables(local as ExtendedSession);
      return local;
    }
    return this.createEmptySession(sessionId);
  }

  /** Returns the real backend UUID for a session id (or null if unresolved). */
  getRealIdForSession(sessionId: string): string | null {
    const s = this.sessionList.find((x) => x.id === sessionId) as
      | ExtendedSession
      | undefined;
    return s?.realId ?? null;
  }

  /** Apply listChats to sessionList; merge realId and generating by session_id. */
  private applyChatsToSessionList(
    chats: ChatSpec[],
  ): IAgentScopeRuntimeWebUISession[] {
    const newList = chats
      .filter((c) => c.id && c.id !== "undefined" && c.id !== "null")
      .map(chatSpecToSession)
      .reverse();

    // Track matched existing sessions so sessions sharing the same sessionId
    // (channel:user_id) don't all resolve to one entry — root cause of #3843.
    const matchedExistingIds = new Set<string>();

    this.sessionList = newList.map((s) => {
      const sExt = s as ExtendedSession;

      // 1) Exact match by backend UUID: s.id matches existing.id or realId
      let existing = this.sessionList.find((e) => {
        if (matchedExistingIds.has(e.id)) return false;
        const eExt = e as ExtendedSession;
        return e.id === s.id || (eExt.realId != null && eExt.realId === s.id);
      }) as ExtendedSession | undefined;

      // 2) Fallback: match by sessionId, only claim the first unmatched one
      if (!existing) {
        existing = this.sessionList.find((e) => {
          if (matchedExistingIds.has(e.id)) return false;
          return (e as ExtendedSession).sessionId === sExt.sessionId;
        }) as ExtendedSession | undefined;
      }

      if (!existing) return s;

      matchedExistingIds.add(existing.id);

      const next = { ...s } as ExtendedSession;
      if (existing.realId) {
        next.id = existing.id;
        next.realId = existing.realId;
      }
      // Only carry over generating=true when backend hasn't reported idle.
      // Previously inherited unconditionally → permanent spinner (#4903).
      if (existing.generating && sExt.status !== "idle") {
        next.generating = existing.generating;
      }
      return next as IAgentScopeRuntimeWebUISession;
    });
    if (this.preferredChatId) {
      const preferredId = this.preferredChatId;
      this.preferredChatId = null;
      const idx = this.sessionList.findIndex((s) => s.id === preferredId);
      if (idx > 0) {
        const [preferred] = this.sessionList.splice(idx, 1);
        this.sessionList.unshift(preferred);
      }
    }
    return [...this.sessionList];
  }

  async getSessionList() {
    if (this.sessionListRequest) return this.sessionListRequest;

    this.sessionListRequest = (async () => {
      try {
        const chats = await api.listChats();
        const safeChats = Array.isArray(chats) ? chats : [];
        return this.applyChatsToSessionList(safeChats);
      } finally {
        this.sessionListRequest = null;
      }
    })();

    return this.sessionListRequest;
  }

  /** Tracks displayId + realId of the last selected session to avoid duplicate
   *  onSessionSelected calls (issue #4557). */
  private lastSelectedIds: Set<string> = new Set();

  async getSession(sessionId: string) {
    // "new" is the /chat/new sentinel — a brand-new conversation with no
    // backend id or history yet. Don't fetch, don't trigger selection/reconnect.
    if (sessionId === "new") {
      return this.createEmptySession("new");
    }

    const cached = this.sessionResultCache.get(sessionId);
    if (cached) return cached;

    const existingRequest = this.sessionRequests.get(sessionId);
    if (existingRequest) return existingRequest;

    const requestPromise = this._doGetSession(sessionId);
    this.sessionRequests.set(sessionId, requestPromise);

    try {
      const session = await requestPromise;
      const extendedSession = session as ExtendedSession;
      const realId = extendedSession.realId || null;

      // Only trigger onSessionSelected if neither displayId nor realId has
      // already been selected (prevents displayId/realId infinite loop).
      if (!this.lastSelectedIds.has(sessionId)) {
        this.lastSelectedIds.clear();
        this.lastSelectedIds.add(sessionId);
        if (realId) this.lastSelectedIds.add(realId);
        this.onSessionSelected?.(sessionId, realId);

        // The chat library never reconnects on its own when a session is (re)
        // opened — its `handleReconnect` only fires on a `handleReconnect`
        // document event that nothing dispatches. Without this, the page loads
        // history once and the live SSE stream is never consumed, so the UI
        // looks "stuck/disconnected" while the backend keeps running (or
        // starts a new run). Kick a reconnect unconditionally. We defer the
        // dispatch a tick so the library's `handleReconnect` listener (mounted
        // in a React effect) is guaranteed to be registered before the event
        // fires. The backend's reconnect generator attaches to an in-flight
        // run when one exists, otherwise it harmlessly emits idle heartbeats.
        const reconnectId = realId || sessionId;
        setTimeout(() => {
          document.dispatchEvent(
            new CustomEvent("handleReconnect", {
              detail: { session_id: reconnectId },
            }),
          );
        }, 600);
      }
      return session;
    } finally {
      this.sessionRequests.delete(sessionId);
    }
  }

  /** Fetch chat history from backend and build an ExtendedSession. */
  private async fetchAndBuildSession(
    displayId: string,
    backendId: string,
    listEntry: ExtendedSession | undefined,
  ): Promise<ExtendedSession> {
    const chatHistory = await api.getChat(backendId);
    const generating = isGenerating(chatHistory);
    const messages = convertMessages(
      chatHistory.messages || [],
      chatHistory.compressed_summary,
    );
    this.patchLastUserMessage(messages, generating, backendId);

    const session: ExtendedSession = {
      id: displayId,
      name: listEntry?.name || DEFAULT_SESSION_NAME,
      sessionId: listEntry?.sessionId || displayId,
      userId: listEntry?.userId || DEFAULT_USER_ID,
      channel: listEntry?.channel || DEFAULT_CHANNEL,
      messages,
      meta: listEntry?.meta || {},
      realId: listEntry?.realId,
      generating,
    };
    this.updateWindowVariables(session);
    return session;
  }

  private async _doGetSession(
    sessionId: string,
  ): Promise<IAgentScopeRuntimeWebUISession> {
    // --- Local timestamp ID (New Chat before first reply) ---
    if (isLocalTimestamp(sessionId)) {
      // Ensure the session list is loaded so we can match by sessionId. A
      // backend ChatSpec stores the local timestamp under `session_id` while
      // its list entry `id` is the backend UUID (see chatSpecToSession), so a
      // reload of /chat/{timestamp} must match by sessionId, never by id.
      if (this.sessionList.length === 0) {
        try {
          await this.getSessionList();
        } catch {
          /* list errors are non-fatal: fall through to an empty session */
        }
      }

      const findByLocalId = (s: IAgentScopeRuntimeWebUISession): boolean =>
        s.id === sessionId || (s as ExtendedSession).sessionId === sessionId;

      const fromList = this.sessionList.find(findByLocalId) as
        | ExtendedSession
        | undefined;

      // Backend already has this conversation: load its history.
      if (fromList?.realId) {
        return this.fetchAndBuildSession(sessionId, fromList.realId, fromList);
      }

      // List entry exists for this local id: load its history immediately.
      // The backend ChatSpec's resolvable id is `realId` (set by
      // chatSpecToSession) or, as a fallback, `id` — both are the backend
      // UUID — while `sessionId` holds the local timestamp. Resolve directly
      // instead of waiting on `waitForRealId`, which only fires for brand-new
      // sessions whose realId is announced via updateSession. Relying on it
      // here would hang forever for historical conversations (whose realId is
      // already known from the chat list), leaving the page permanently blank.
      if (fromList) {
        const backendId = fromList.realId || fromList.id;
        return this.fetchAndBuildSession(sessionId, backendId, fromList);
      }

      // No backend entry for this local id (e.g. a freshly claimed session the
      // user reloaded before/without ever sending a message). Return an empty
      // session so the page is usable instead of hanging forever on
      // waitForRealId — which otherwise leaves the UI permanently blank and
      // blocks the very first message from ever being sent.
      return this.getLocalSession(sessionId);
    }

    // --- No session selected (e.g. after delete) ---
    if (
      !sessionId ||
      sessionId === "undefined" ||
      sessionId === "null" ||
      // "new" is the /chat/new "create new conversation" sentinel set from the
      // URL. It has no backend history yet, so fetching it only yields a 404.
      // Treat it like an empty session instead of hitting the API.
      sessionId === "new"
    ) {
      return this.createEmptySession(
        sessionId === "new" ? "new" : Date.now().toString(),
      );
    }

    // --- Regular backend UUID ---
    const fromList = this.sessionList.find((s) => s.id === sessionId) as
      | ExtendedSession
      | undefined;

    return this.fetchAndBuildSession(sessionId, sessionId, fromList);
  }

  /** After fetching the latest session list, resolve a local timestamp session
   *  to its real backend UUID and notify listeners. */
  private resolveAndNotify(tempId: string): void {
    const { list, realId } = resolveRealId(this.sessionList, tempId);
    this.sessionList = list;
    if (realId) {
      this.notifyRealIdResolved(tempId);
      this.onSessionIdResolved?.(tempId, realId);
    }
  }

  async updateSession(session: Partial<IAgentScopeRuntimeWebUISession>) {
    session.messages = [];
    const index = this.sessionList.findIndex((s) => s.id === session.id);

    if (index > -1) {
      this.sessionList[index] = { ...this.sessionList[index], ...session };

      const existing = this.sessionList[index] as ExtendedSession;
      if (isLocalTimestamp(existing.id) && !existing.realId) {
        const tempId = existing.id;
        this.getSessionList().then(() => this.resolveAndNotify(tempId));
      }
    } else {
      const tempId = session.id!;
      await this.getSessionList().then(() => this.resolveAndNotify(tempId));
    }

    return [...this.sessionList];
  }

  async createSession(session: Partial<IAgentScopeRuntimeWebUISession>) {
    // 切换会话前先终止上一轮在飞的生成流并复位输入区，
    // 避免「正在生成」状态跨会话残留把新会话的输入区锁死。
    try {
      this.onBeforeSessionSwitch?.();
    } catch {
      /* 终止失败不应阻断新建会话 */
    }
    session.id = Date.now().toString();

    const extended: ExtendedSession = {
      ...session,
      sessionId: session.id,
      userId: DEFAULT_USER_ID,
      channel: DEFAULT_CHANNEL,
    } as ExtendedSession;

    this.updateWindowVariables(extended);
    this.onSessionCreated?.(session.id);
    return this.sessionList;
  }

  async removeSession(session: Partial<IAgentScopeRuntimeWebUISession>) {
    if (!session.id) return [...this.sessionList];

    const { id: sessionId } = session;

    const existing = this.sessionList.find((s) => s.id === sessionId) as
      | ExtendedSession
      | undefined;

    const deleteId =
      existing?.realId ?? (isLocalTimestamp(sessionId) ? null : sessionId);

    if (deleteId) await api.deleteChat(deleteId);

    this.sessionList = this.sessionList.filter((s) => s.id !== sessionId);

    const resolvedId = existing?.realId ?? sessionId;
    this.onSessionRemoved?.(resolvedId);

    return [...this.sessionList];
  }
}

export default new SessionApi();
