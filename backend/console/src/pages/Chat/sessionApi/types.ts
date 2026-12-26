import type {
  IAgentScopeRuntimeWebUISession,
} from "@/components/chatRuntime";
import type {
  ChatStatus,
  Message,
} from "../../../api";

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

export const DEFAULT_USER_ID = "default";
export const DEFAULT_CHANNEL = "console";
export const DEFAULT_SESSION_NAME = "New Chat";
export const ROLE_TOOL = "tool";
export const ROLE_USER = "user";
export const ROLE_ASSISTANT = "assistant";
export const TYPE_PLUGIN_CALL_OUTPUT = "plugin_call_output";
export const CARD_RESPONSE = "YanZhiTiRuntimeResponseCard";

// Per-session user message persistence key prefix (survives page refresh).
export const STORAGE_PREFIX = "yanzhiti_pending_user_msg_";

// ---------------------------------------------------------------------------
// Window globals
// ---------------------------------------------------------------------------

export interface CustomWindow extends Window {
  currentSessionId?: string;
  currentUserId?: string;
  currentChannel?: string;
}

// NOTE: `declare const window: CustomWindow;` lives in index.ts where the
// SessionApi class uses it. Declaring it here would be module-scoped and not
// visible to index.ts, so it is kept at the use-site to preserve behavior.

// ---------------------------------------------------------------------------
// Local helper types
// ---------------------------------------------------------------------------

/** A single item inside a message's content array. */
export interface ContentItem {
  type: string;
  text?: string;
  [key: string]: unknown;
}

/** A backend message after role-normalisation (output of toOutputMessage). */
export interface OutputMessage extends Omit<Message, "role"> {
  role: string;
  metadata?: Record<string, unknown> | null;
  sequence_number?: number;
}

/**
 * Extended session carrying extra fields that the library type does not define
 * but our backend / window globals require.
 */
export interface ExtendedSession extends IAgentScopeRuntimeWebUISession {
  /** Session identifier (channel:user_id format) */
  sessionId: string;
  /** User identifier */
  userId: string;
  /** Channel name */
  channel: string;
  /** Additional metadata */
  meta: Record<string, unknown>;
  /** Real backend UUID, used when id is overridden with a local timestamp. */
  realId?: string;
  /** Conversation status from backend. */
  status?: ChatStatus;
  /** ISO 8601 creation timestamp from backend. */
  createdAt?: string | null;
  /** Whether the backend is still generating a response for this session. */
  generating?: boolean;
  /** Whether the chat is pinned to the top. */
  pinned?: boolean;
}
