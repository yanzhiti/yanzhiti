import { request, stream } from "../request";

/** One interaction captured while the user demonstrates a task. */
export interface RecordedEvent {
  id: string;
  seq: number;
  ts: number;
  source: "console" | "browser";
  kind:
    | "click"
    | "input"
    | "submit"
    | "navigate"
    | "keypress"
    | "select"
    | "note"
    | "xhr"
    | "screenshot";
  url: string;
  title: string;
  selector: string;
  role: string;
  label: string;
  value: string;
  value_masked: boolean;
  method: string;
  status: number;
  request_summary: string;
  screenshot_path: string;
  note: string;
}

/** Payload sent by the collectors. */
export interface OutgoingEvent {
  kind: string;
  source?: "console" | "browser";
  ts?: number;
  url?: string;
  title?: string;
  selector?: string;
  selector_candidates?: string[];
  role?: string;
  label?: string;
  value?: string;
  field_name?: string;
  field_type?: string;
  is_password?: boolean;
  note?: string;
}

/** A reviewable step shown in the wizard. */
export interface DraftStep {
  id: string;
  order: number;
  title: string;
  detail: string;
  kind: "api" | "browser" | "manual";
  tool: string;
  tool_args: Record<string, unknown>;
  params: Array<{ name: string; value?: string }>;
  source_event_ids: string[];
  screenshot_path: string;
  enabled: boolean;
}

/** A parameter extracted from the demonstration. */
export interface SkillParam {
  name: string;
  desc: string;
  example: string;
}

/** A recording session and its analysis result. */
export interface RecordingSession {
  id: string;
  name: string;
  status: "recording" | "stopped" | "analyzing" | "analyzed" | "failed";
  created_at: number;
  updated_at: number;
  expires_at: number;
  event_count: number;
  masked_field_count: number;
  browser_started: boolean;
  intent: string;
  params: SkillParam[];
  draft_steps: DraftStep[];
  skill_markdown: string;
  analysis_fallback: boolean;
  error: string;
}

/** Progress frames streamed while the recording is analysed. */
export interface AnalyzeFrame {
  stage: "denoise" | "denoised" | "thinking" | "done" | "error";
  message?: string;
  count?: number;
  markdown?: string;
  steps?: DraftStep[];
  intent?: string;
  params?: SkillParam[];
  fallback?: boolean;
}

export interface RecorderCounters {
  event_count: number;
  masked_field_count: number;
  running?: boolean;
  accepted?: number;
  last_action?: string;
}

export const skillRecorderApi = {
  createSession: (name: string) =>
    request<{ session: RecordingSession }>("/skill-recorder/sessions", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),

  listSessions: (limit = 50) =>
    request<{ sessions: RecordingSession[] }>(
      `/skill-recorder/sessions?limit=${limit}`,
    ),

  getSession: (sessionId: string) =>
    request<{ session: RecordingSession; events: RecordedEvent[] }>(
      `/skill-recorder/sessions/${encodeURIComponent(sessionId)}`,
    ),

  deleteSession: (sessionId: string) =>
    request<{ deleted: boolean }>(
      `/skill-recorder/sessions/${encodeURIComponent(sessionId)}`,
      { method: "DELETE" },
    ),

  pushEvents: (sessionId: string, events: OutgoingEvent[]) =>
    request<RecorderCounters>(
      `/skill-recorder/sessions/${encodeURIComponent(sessionId)}/events`,
      {
        method: "POST",
        body: JSON.stringify({ events }),
      },
    ),

  addNote: (sessionId: string, note: string) =>
    request<{ added: boolean; event_count: number }>(
      `/skill-recorder/sessions/${encodeURIComponent(sessionId)}/notes`,
      {
        method: "POST",
        body: JSON.stringify({ note }),
      },
    ),

  openBrowser: (sessionId: string, url = "") =>
    request<{ started: boolean }>(
      `/skill-recorder/sessions/${encodeURIComponent(sessionId)}/browser/open`,
      {
        method: "POST",
        body: JSON.stringify({ url }),
      },
    ),

  syncBrowser: (sessionId: string) =>
    request<RecorderCounters>(
      `/skill-recorder/sessions/${encodeURIComponent(sessionId)}/browser/sync`,
      { method: "POST" },
    ),

  stopSession: (sessionId: string) =>
    request<{ session: RecordingSession; events: RecordedEvent[] }>(
      `/skill-recorder/sessions/${encodeURIComponent(sessionId)}/stop`,
      { method: "POST" },
    ),

  buildSkill: (
    sessionId: string,
    payload: {
      name?: string;
      intent?: string;
      steps?: Array<Partial<DraftStep>>;
      params?: Array<{ name: string; desc?: string; example?: string }>;
    },
  ) =>
    request<{
      skill_name: string;
      markdown: string;
      session: RecordingSession;
    }>(`/skill-recorder/sessions/${encodeURIComponent(sessionId)}/skill`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  /**
   * Stream the analysis progress.
   *
   * The stream always ends with a `done` frame carrying a valid SKILL.md,
   * even when the model is unavailable.
   */
  streamAnalyze: async function (
    sessionId: string,
    onFrame: (frame: AnalyzeFrame) => void,
    signal?: AbortSignal,
    language = "zh",
  ): Promise<void> {
    const response = await stream(
      `/skill-recorder/sessions/${encodeURIComponent(sessionId)}/analyze`,
      {
        method: "POST",
        body: JSON.stringify({ language }),
        signal,
      },
    );

    const reader = response.body?.getReader();
    if (!reader) {
      throw new Error("No reader available");
    }

    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (const line of lines) {
        if (!line.startsWith("data: ")) continue;
        const payload = line.slice(6).trim();
        if (!payload) continue;
        try {
          onFrame(JSON.parse(payload) as AnalyzeFrame);
        } catch {
          // Ignore malformed frames; the stream still ends with `done`.
        }
      }
    }
  },
};

export default skillRecorderApi;
