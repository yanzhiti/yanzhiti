import type {
  IAgentScopeRuntimeWebUIMessage,
} from "@/components/chatRuntime";
import type {
  ChatSpec,
  Message,
} from "../../../api";
import { toDisplayUrl } from "../utils";
import type {
  ContentItem,
  ExtendedSession,
  OutputMessage,
} from "./types";
import {
  CARD_RESPONSE,
  DEFAULT_SESSION_NAME,
  ROLE_ASSISTANT,
  ROLE_TOOL,
  ROLE_USER,
  TYPE_PLUGIN_CALL_OUTPUT,
} from "./types";

// ---------------------------------------------------------------------------
// Message conversion helpers: backend flat messages → card-based UI format
// ---------------------------------------------------------------------------

export function generateId(): string {
  return `${Date.now()}-${Math.random().toString(36).substring(2, 11)}`;
}

/** Parse metadata.timestamp string (e.g. "2026-05-27 10:44:53.362") to unix seconds. */
export const parseTimestamp = (msg: {
  metadata?: Record<string, unknown> | null;
}): number => {
  const ts = (msg.metadata as Record<string, unknown>)?.timestamp;
  if (!ts || typeof ts !== "string") return 0;
  const ms = new Date(ts.replace(" ", "T")).getTime();
  return Number.isNaN(ms) ? 0 : Math.floor(ms / 1000);
};

/** Extract plain text from a message's content array. */
export const extractTextFromContent = (content: unknown): string => {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return String(content || "");
  return (content as ContentItem[])
    .filter((c) => c.type === "text")
    .map((c) => c.text || "")
    .filter(Boolean)
    .join("\n");
};

export function resolveContentItemUrl(c: ContentItem): ContentItem {
  if (c.type === "image" && c.image_url) {
    return { ...c, image_url: toDisplayUrl(c.image_url as string) };
  }
  if (c.type === "audio" && c.data) {
    return { ...c, data: toDisplayUrl(c.data as string) };
  }
  if (c.type === "video" && c.video_url) {
    return { ...c, video_url: toDisplayUrl(c.video_url as string) };
  }
  if (c.type === "file" && (c.file_url || c.file_id)) {
    return {
      ...c,
      file_url: toDisplayUrl((c.file_url as string) || (c.file_id as string)),
      file_name: (c.filename as string) || (c.file_name as string) || "file",
    };
  }
  return c;
}

/** Map backend message content to request card content (text + image + file). */
export function contentToRequestParts(
  content: unknown,
): Array<Record<string, unknown>> {
  if (typeof content === "string") {
    return [{ type: "text", text: content, status: "created" }];
  }
  if (!Array.isArray(content)) {
    return [{ type: "text", text: String(content || ""), status: "created" }];
  }
  const parts = (content as ContentItem[])
    .map(resolveContentItemUrl)
    .map((c) => ({ ...c, status: "created" }));

  if (parts.length === 0) {
    return [{ type: "text", text: "", status: "created" }];
  }

  return parts;
}

/** Tags injected by internal mechanisms (auto-continue, etc.) that must
 *  never be visible to end users. */
const INTERNAL_TAG_PATTERNS: RegExp[] = [
  /<channel-thought>[\s\S]*?<\/channel-thought>/g,
  /<system-hint>[\s\S]*?<\/system-hint>/g,
  /<previous-assistant-tail>[\s\S]*?<\/previous-assistant-tail>/g,
];

/** Strip all internal/internal-only tags from a text string. */
const stripInternalTags = (text: string): string => {
  let result = text;
  for (const pattern of INTERNAL_TAG_PATTERNS) {
    result = result.replace(pattern, "");
  }
  return result.trim();
};

export function normalizeOutputMessageContent(content: unknown): unknown {
  if (typeof content === "string") {
    return stripInternalTags(content);
  }
  if (!Array.isArray(content)) return content;
  return (content as ContentItem[]).map((c) => {
    if (c.type === "file") {
      return {
        ...c,
        file_name: (c.filename as string) || (c.file_name as string) || "file",
      };
    }
    if (c.type === "text" && typeof c.text === "string") {
      return { ...c, text: stripInternalTags(c.text) };
    }
    return c;
  });
}

/**
 * Convert a backend message to a response output message.
 * Maps system + plugin_call_output → role "tool" and strips metadata.
 */
export const toOutputMessage = (msg: Message): OutputMessage => ({
  ...msg,
  role:
    msg.type === TYPE_PLUGIN_CALL_OUTPUT && msg.role === "system"
      ? ROLE_TOOL
      : (msg.role ?? "assistant"),
  metadata: msg.metadata ?? null,
});

/** Build a user card (AgentScopeRuntimeRequestCard) from a user message. */
export function buildUserCard(msg: Message): IAgentScopeRuntimeWebUIMessage {
  const contentParts = contentToRequestParts(msg.content);
  return {
    id: (msg.id as string) || generateId(),
    role: "user",
    cards: [
      {
        code: "AgentScopeRuntimeRequestCard",
        data: {
          created_at: parseTimestamp(msg),
          input: [
            {
              role: "user",
              type: "message",
              content: contentParts,
            },
          ],
        },
      },
    ],
  };
}

/**
 * Build an assistant response card (AgentScopeRuntimeResponseCard)
 * wrapping a group of consecutive non-user output messages.
 * If `thought` is provided, it is rendered as a collapsible reasoning
 * section above the final reply text.
 */
export const buildResponseCard = (
  outputMessages: OutputMessage[],
  thought?: string,
): IAgentScopeRuntimeWebUIMessage => {
  const fallbackNow = Math.floor(Date.now() / 1000);
  const maxSeq = outputMessages.reduce(
    (max: any, m: any) => Math.max(max, m.sequence_number || 0),
    0,
  );

  const firstTs = outputMessages.length
    ? parseTimestamp(outputMessages[0])
    : fallbackNow;
  const lastTs = outputMessages.length
    ? parseTimestamp(outputMessages[outputMessages.length - 1])
    : fallbackNow;

  const normalizedMessages = outputMessages.map((msg) => ({
    ...msg,
    content: normalizeOutputMessageContent(msg.content),
  }));

  return {
    id: generateId(),
    role: ROLE_ASSISTANT,
    cards: [
      {
        code: CARD_RESPONSE,
        data: {
          id: `response_${generateId()}`,
          output: normalizedMessages,
          thought: thought || undefined,
          object: "response",
          status: "completed",
          created_at: firstTs || fallbackNow,
          sequence_number: maxSeq + 1,
          error: null,
          completed_at: lastTs || fallbackNow,
          usage: null,
        },
      },
    ],
    msgStatus: "finished",
  };
};

/**
 * Build a summary card from compressed history summary.
 * This card is displayed at the top of the message list to show
 * context from earlier compressed messages.
 */
export const buildSummaryCard = (
  summary: string,
): IAgentScopeRuntimeWebUIMessage => {
  const summaryMsg: Message = {
    id: "compressed-summary",
    role: "assistant",
    content: summary,
    metadata: {
      timestamp: new Date().toISOString(),
    },
  };

  const outputMsg = toOutputMessage(summaryMsg);
  return buildResponseCard([outputMsg]);
};

/**
 * Convert flat backend messages into the card-based format expected by
 * the @agentscope-ai/chat component.
 *
 * - User messages → AgentScopeRuntimeRequestCard
 * - Consecutive non-user messages (assistant / system / tool) → grouped
 *   into a single AgentScopeRuntimeResponseCard with all output messages.
 */
export const convertMessages = (
  messages: Message[],
  compressedSummary?: string,
): IAgentScopeRuntimeWebUIMessage[] => {
  const result: IAgentScopeRuntimeWebUIMessage[] = [];

  // Prepend summary card if it exists
  if (compressedSummary && compressedSummary.trim()) {
    result.push(buildSummaryCard(compressedSummary));
  }

  let i = 0;
  while (i < messages.length) {
    // Skip any message tagged with yanzhiti_tag (growth hints, scroll
    // context, memory recall, etc.) regardless of role. These are internal
    // guidance injected by the backend, not user-visible conversation.
    // The <system-hint> tags are stripped by stripInternalTags, but if the
    // entire content is just a hint, the result is an empty card showing "…".
    const meta0 = messages[i].metadata as Record<string, unknown> | null;
    const innerMeta0 = meta0?.metadata as Record<string, unknown> | null;
    if (
      innerMeta0 &&
      typeof innerMeta0 === "object" &&
      "yanzhiti_tag" in innerMeta0
    ) {
      i++;
      continue;
    }

    if (messages[i].role === ROLE_USER) {
      result.push(buildUserCard(messages[i++]));
    } else {
      const outputMsgs: OutputMessage[] = [];
      const reasoningParts: string[] = [];
      while (i < messages.length && messages[i].role !== ROLE_USER) {
        // Collect reasoning messages (model's internal thinking process
        // from LM Studio / Qwen models). Their text is preserved as the
        // `thought` field on the ResponseCard so it can be displayed in a
        // collapsible section, but NOT mixed into the final reply text.
        if (messages[i].type === "reasoning") {
          const rText = extractTextFromContent(messages[i].content);
          if (rText && rText.trim()) reasoningParts.push(rText.trim());
          i++;
          continue;
        }
        // Skip tagged messages (also checked in the outer loop, but repeated
        // here for safety when consecutive non-user messages include hints).
        const meta = messages[i].metadata as Record<string, unknown> | null;
        const innerMeta = meta?.metadata as Record<string, unknown> | null;
        if (
          innerMeta &&
          typeof innerMeta === "object" &&
          "yanzhiti_tag" in innerMeta
        ) {
          i++;
          continue;
        }
        outputMsgs.push(toOutputMessage(messages[i++]));
      }
      const thought = reasoningParts.length
        ? reasoningParts.join("\n\n")
        : undefined;
      if (outputMsgs.length || thought) {
        result.push(buildResponseCard(outputMsgs, thought));
      }
    }
  }

  return result;
};

export const chatSpecToSession = (chat: ChatSpec): ExtendedSession =>
  ({
    id: chat.id,
    // The backend ChatSpec's stable id IS its real backend id. Carrying it on
    // `realId` is what makes a reload/click of a historical session resolvable:
    // without it, `realId` stays undefined, so `_doGetSession` can never fetch
    // the conversation (it only ever sees the local timestamp in `sessionId`)
    // and the `waitForRealId` path hangs forever, leaving the page blank.
    realId: chat.id,
    name: chat.name || DEFAULT_SESSION_NAME,
    sessionId: chat.session_id,
    userId: chat.user_id,
    channel: chat.channel,
    messages: [],
    meta: chat.meta || {},
    status: chat.status ?? "idle",
    createdAt: chat.created_at ?? null,
    pinned: chat.pinned ?? false,
  }) as ExtendedSession;
