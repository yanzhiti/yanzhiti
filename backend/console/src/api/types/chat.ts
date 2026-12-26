export type ChatStatus = "running" | "finished" | "error" | "idle";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  createdAt?: string;
  meta?: Record<string, unknown>;
}

export interface ChatSession {
  id: string;
  realId?: string;
  name: string;
  channel?: string;
  createdAt?: string | null;
  status?: ChatStatus;
  generating?: boolean;
  pinned?: boolean;
}

/** Chat specification as returned by the backend (mirrors Python ChatSpec). */
export interface ChatSpec {
  id: string;
  name: string;
  session_id: string;
  user_id: string;
  channel: string;
  created_at: string;
  updated_at: string;
  meta: Record<string, unknown>;
  status: string;
  pinned: boolean;
}

/** Mutable chat fields accepted by the update API (mirrors Python ChatUpdate). */
export interface ChatUpdateRequest {
  name?: string | null;
  pinned?: boolean | null;
}

/** Complete chat view with messages (mirrors Python ChatHistory). */
export interface ChatHistory {
  messages: Message[];
  status: string;
  compressed_summary?: string;
}

/** A single message in a chat (mirrors yanzhiti_runtime Message). */
export interface Message {
  id: string;
  object?: string;
  type?: string;
  status?: string;
  role?: string | null;
  content?: unknown;
  code?: string | null;
  message?: string | null;
  usage?: Record<string, unknown> | null;
  metadata?: Record<string, unknown> | null;
}

/** Response from deleting a chat. */
export interface ChatDeleteResponse {
  deleted: boolean;
}

/**
 * Session type used by the Control/Sessions page.
 * Extends ChatSpec with an optional display name override.
 */
export interface Session extends Omit<ChatSpec, "name"> {
  name?: string;
}
