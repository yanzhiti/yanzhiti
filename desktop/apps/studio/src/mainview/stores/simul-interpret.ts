import { create } from "zustand";
import type { KbCitation } from "../../shared/knowledge";

export type SimulPhase = "idle" | "starting" | "listening" | "thinking" | "speaking" | "error";

export type Participant = {
  id: string;
  name: string;
  speakLang: string;
  receiveLang: string;
};

export type SimulEntry = {
  id: string;
  participantId: string;
  kind: "utterance" | "translated" | "ai" | "aiTranslated";
  text: string;
  lang?: string;
  ts: number;
};

export type AudioEntry = {
  participantId: string;
  base64: string;
};

interface SimulState {
  phase: SimulPhase;
  conversationId: number | null;
  participants: Participant[];
  /** 每个参与者的实时转写字幕。 */
  partials: Record<string, string>;
  /** 每个参与者的流式翻译字幕（同传专用模型逐 token 输出）。 */
  translationPartials: Record<string, string>;
  /** 对话流（原文 + 译文 + AI 回答 + AI 译文）。 */
  entries: SimulEntry[];
  /** RAG 证据。 */
  citations: KbCitation[];
  /** AI 流式回答（正在生成中）。 */
  aiPartial: string;
  /** 待播放音频队列。 */
  audioQueue: AudioEntry[];
  /** 模型正在重载（KV cache 重置）。 */
  modelReloading: boolean;
  modelReloadMessage: string;
  /** VAD 灵敏度 1-10，默认 5。越高越容易触发（阈值越低）。 */
  vadSensitivity: number;
  /** VAD 调试信息（实时显示在界面上，帮助排查麦克风问题）。 */
  vadDebug: {
    rms: number;
    threshold: number;
    noiseFloor: number;
    speaking: boolean;
    started: boolean;
    chunks: number;
  } | null;
  /** 静音跳过转写提示（rms 低于阈值时由后端推送，显示在界面上）。 */
  silenceHint: { participantId: string; rms: number; threshold: number; ts: number } | null;
  /** 管线调试日志（最近 30 条，帮助排查 ASR/翻译/AI/TTS 各阶段问题）。 */
  pipelineDebug: { stage: string; event: string; data?: Record<string, unknown>; ts: number }[];
  error: string | null;

  setPhase: (phase: SimulPhase) => void;
  setConversationId: (id: number | null) => void;
  setParticipants: (p: Participant[]) => void;
  setPartial: (participantId: string, text: string) => void;
  clearPartial: (participantId: string) => void;
  appendTranslationPartial: (participantId: string, delta: string) => void;
  setTranslationPartial: (participantId: string, text: string) => void;
  clearTranslationPartial: (participantId: string) => void;
  addEntry: (e: SimulEntry) => void;
  setCitations: (c: KbCitation[]) => void;
  appendAiPartial: (text: string) => void;
  commitAiDone: (messageId: number, text: string) => void;
  clearAiPartial: () => void;
  enqueueAudio: (e: AudioEntry) => void;
  clearAudio: () => void;
  setModelReloading: (message: string) => void;
  clearModelReloading: () => void;
  setVadSensitivity: (v: number) => void;
  setVadDebug: (d: SimulState["vadDebug"]) => void;
  setSilenceHint: (h: SimulState["silenceHint"]) => void;
  addPipelineDebug: (d: {
    stage: string;
    event: string;
    data?: Record<string, unknown>;
    ts: number;
  }) => void;
  setError: (e: string | null) => void;
  reset: () => void;
}

export const useSimulStore = create<SimulState>((set, get) => ({
  phase: "idle",
  conversationId: null,
  participants: [],
  partials: {},
  translationPartials: {},
  entries: [],
  citations: [],
  aiPartial: "",
  audioQueue: [],
  modelReloading: false,
  modelReloadMessage: "",
  vadSensitivity: 5,
  vadDebug: null,
  silenceHint: null,
  pipelineDebug: [],
  error: null,

  setPhase: (phase) => {
    if (get().phase === phase) return;
    set({ phase });
  },
  setConversationId: (conversationId) => set({ conversationId }),
  setParticipants: (participants) => set({ participants }),
  setPartial: (participantId, text) => {
    set({ partials: { ...get().partials, [participantId]: text } });
  },
  clearPartial: (participantId) => {
    const next = { ...get().partials };
    delete next[participantId];
    set({ partials: next });
  },
  appendTranslationPartial: (participantId, delta) => {
    const cur = get().translationPartials[participantId] ?? "";
    set({ translationPartials: { ...get().translationPartials, [participantId]: cur + delta } });
  },
  setTranslationPartial: (participantId, text) => {
    set({ translationPartials: { ...get().translationPartials, [participantId]: text } });
  },
  clearTranslationPartial: (participantId) => {
    const next = { ...get().translationPartials };
    delete next[participantId];
    set({ translationPartials: next });
  },
  addEntry: (e) => {
    set({ entries: [...get().entries, e] });
  },
  setCitations: (citations) => set({ citations }),
  appendAiPartial: (text) => set({ aiPartial: get().aiPartial + text }),
  commitAiDone: (_messageId, text) => {
    const entry: SimulEntry = {
      id: `ai-${Date.now()}`,
      participantId: "__ai",
      kind: "ai",
      text,
      ts: Date.now(),
    };
    set({ aiPartial: "", entries: [...get().entries, entry] });
  },
  clearAiPartial: () => set({ aiPartial: "" }),
  enqueueAudio: (e) => set({ audioQueue: [...get().audioQueue, e] }),
  clearAudio: () => {
    if (get().audioQueue.length === 0) return;
    set({ audioQueue: [] });
  },
  setModelReloading: (message) => {
    set({ modelReloading: true, modelReloadMessage: message });
  },
  clearModelReloading: () => {
    set({ modelReloading: false, modelReloadMessage: "" });
  },
  setVadSensitivity: (v) => set({ vadSensitivity: Math.min(10, Math.max(1, Math.round(v))) }),
  setVadDebug: (vadDebug) => set({ vadDebug }),
  setSilenceHint: (silenceHint) => set({ silenceHint }),
  addPipelineDebug: (d) => {
    const prev = get().pipelineDebug;
    set({ pipelineDebug: [...prev.slice(-29), d] });
  },
  setError: (error) => set({ error }),
  reset: () =>
    set({
      phase: "idle",
      conversationId: null,
      participants: [],
      partials: {},
      translationPartials: {},
      entries: [],
      citations: [],
      aiPartial: "",
      audioQueue: [],
      modelReloading: false,
      modelReloadMessage: "",
      vadSensitivity: 5,
      vadDebug: null,
      silenceHint: null,
      pipelineDebug: [],
      error: null,
    }),
}));
