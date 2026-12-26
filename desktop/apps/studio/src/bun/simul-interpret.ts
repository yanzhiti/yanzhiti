import { eq } from "drizzle-orm";
import path from "path";

import { db } from "./db";
import { conversations, messages } from "./db/schema";
import { transcribeAudio, getAsrStatus, getASRProviderConfig, resolveModelPath } from "./asr";
import { DEFAULT_ASR_MODEL_FILE } from "../shared/modelscope";
import { getTTSProviderConfig, synthesizeCallSpeech } from "./voice";
import { callTtsLocalReady } from "./tts-local";
import { createConversation, getChatBaseUrl, streamChatTurn, type Conversation } from "./chat";
import { getChatModelLabel } from "./chat-model";
import { logEvent } from "./app-log";
import { runTranslation } from "./translate";
import { checkTranslationQuality } from "./translation-quality-gate";
import {
  runSimulMtTranslation,
  streamSimulMtTranslation,
  isSimulMtEnabled,
  simulMtPreflight,
} from "./simul-mt";
import { buildChatContext, mountedKbIds, listKnowledgeBases } from "./knowledge";
import type { KbCitation } from "../shared/knowledge";
import {
  isSimulAudioAvailable,
  getSimulAudioStatus,
  translateSimulAudio,
  onSimulAudioPhase,
} from "./simul-audio-pipeline";
import { getSetting } from "./db/settings";
import { detectSilence, SILENCE_MODEL_META } from "./silence-detector";
import { detectHallucination } from "./hallucination-detector";

import { shouldSplitAt, ALL_PUNCT as SPLIT_ALL_PUNCT } from "./split-detector";
import { detectChinese } from "./lang-detector";
import { predictTtsRate } from "./tts-rate-detector";

/**
 * 丢弃尚未 flush 的 aiPartial：对话回合失败时必须在 error 事件之前取消定时器，
 * 否则 40ms 后定时器仍会在 error 之后吐出半句字幕，且不会发 aiDone 收光标。
 */
export function discardAiPartial(state: { pending: string; timer: ReturnType<typeof setTimeout> | null }): void {
  if (state.timer) clearTimeout(state.timer);
  state.timer = null;
  state.pending = "";
}

// ---------------------------------------------------------------------------
// AI 实时同声传译：语音通话 + 翻译 + RAG 检索 + LLM 思考回答
//
// 与 voice-call.ts 的关系：
// - 复用 voice-call 的 ASR 转写、TTS 合成、streamChatTurn 对话管线
// - 新增多参与者语言配置：每个参与者说自己的语言，AI 分别翻译并回答
// - 新增 RAG 注入：在对话管线前先 buildChatContext 检索知识库
// - 新增多语种 TTS 分发：AI 回答翻译成每个参与者的语言后分别 TTS 推流
// ---------------------------------------------------------------------------

/**
 * 同传系统提示：告诉模型它是同声传译员 + 知识助手，
 * 需要理解多语言输入，基于 RAG 检索结果思考回答，
 * 回答用通用语言（中文）输出，由后端翻译分发到各参与者。
 */
const SIMUL_SYSTEM_PROMPT = [
  "你是一个正在参与多语言语音通话的 AI 同声传译员兼知识助手。",
  "通话中有多位参与者，各说自己的语言（如英语、俄语等）。",
  "系统已将各方发言翻译成中文提供给你。",
  "回答要求：",
  "1. 基于知识库检索到的资料（如有）和你的知识，用中文给出准确、简洁的回答。",
  "2. 口语化、自然，像真人对话一样，每次回答控制在 2 到 6 句。",
  "3. 直接给出最终回答，不要输出任何思考过程。",
  "4. 禁止使用 Markdown、列表、标题、代码块、表情符号或任何特殊符号，只输出纯文字正文。",
  "5. 如果检索到知识库资料，优先依据资料内容回答并自然地引用来源。",
].join("\n");

/** 参与者定义。 */
export type Participant = {
  id: string;
  name: string;
  /** 参与者说的语言代码（如 "en", "ru"）。 */
  speakLang: string;
  /** 参与者接收翻译的目标语言代码（如 "zh-CN"）。 */
  receiveLang: string;
};

/** 同传会话阶段。 */
export type SimulPhase = "idle" | "starting" | "listening" | "thinking" | "speaking" | "error";

/** 推送给前端的同传事件。 */
export type SimulOutgoing =
  | { type: "state"; phase: SimulPhase }
  /** 参与者实时转写（增量字幕）。 */
  | { type: "partial"; participantId: string; text: string }
  /** 参与者一句话定稿（原文）。 */
  | { type: "utterance"; participantId: string; messageId: number; text: string; lang: string }
  /** 参与者原文翻译成中文的结果。 */
  | { type: "translated"; participantId: string; text: string }
  /** 参与者原文翻译的流式增量（同传专用模型逐 token 输出）。 */
  | { type: "translationPartial"; participantId: string; delta: string }
  /** 参与者原文翻译的整段替换（translate_audio 增量模式，partial 是完整文本而非 delta）。 */
  | { type: "translationReplace"; participantId: string; text: string }
  /** AI 思考回答（流式）。 */
  | { type: "aiPartial"; text: string }
  /** AI 思考回答定稿。 */
  | { type: "aiDone"; messageId: number; text: string }
  /** RAG 检索的证据片段。 */
  | { type: "ragEvidence"; citations: KbCitation[] }
  /** AI 回答翻译成某参与者语言的结果。 */
  | { type: "aiTranslated"; participantId: string; text: string }
  /** 音频：某参与者语言的 TTS 合成结果。 */
  | { type: "audio"; participantId: string; wavBase64: string }
  /** 停止所有音频播放。 */
  | { type: "audioStop" }
  | { type: "modelReloading"; message: string }
  | { type: "modelReady" }
  /** 静音跳过转写提示（rms 低于阈值，不送 whisper）。 */
  | { type: "silence"; participantId: string; rms: number; threshold: number }
  | {
      type: "pipelineDebug";
      stage: string;
      event: string;
      data?: Record<string, unknown>;
      ts: number;
    }
  | { type: "error"; message: string };

type Listener = (msg: SimulOutgoing) => void;

const listeners = new Set<Listener>();

function emit(msg: SimulOutgoing) {
  for (const cb of listeners) {
    try {
      cb(msg);
    } catch {
      /* ignore */
    }
  }
}

function emitDebug(stage: string, event: string, data?: Record<string, unknown>): void {
  emit({ type: "pipelineDebug", stage, event, data, ts: Date.now() });
}

export function onSimulEvent(cb: Listener): () => void {
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}

onSimulAudioPhase((phase, msg) => {
  if (phase === "reloading") {
    emit({ type: "modelReloading", message: msg });
  } else if (phase === "ready") {
    emit({ type: "modelReady" });
  }
});

function simulLog(line: string): void {
  logEvent({ level: "debug", source: "tts", event: "simul-interpret", message: line });
}

// ---------------------------------------------------------------------------
// 16k PCM → WAV
// ---------------------------------------------------------------------------

const SAMPLE_BYTES_PER_SEC = 32_000;
const PARTIAL_WINDOW_BYTES = SAMPLE_BYTES_PER_SEC * 6;
const MAX_UTTERANCE_BYTES = SAMPLE_BYTES_PER_SEC * 30;
const MIN_UTTERANCE_BYTES = SAMPLE_BYTES_PER_SEC * 0.5;
const PARTIAL_DEBOUNCE_MS = 80;
const PARTIAL_TRANSLATE_INTERVAL_BYTES = SAMPLE_BYTES_PER_SEC * 3;
const MIN_PARTIAL_TRANSLATE_BYTES = SAMPLE_BYTES_PER_SEC * 0.5;

function pcm16ToWav(pcm: Buffer, sampleRate = 16000): Buffer {
  const header = Buffer.alloc(44);
  header.write("RIFF", 0, "ascii");
  header.writeUInt32LE(36 + pcm.length, 4);
  header.write("WAVE", 8, "ascii");
  header.write("fmt ", 12, "ascii");
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20);
  header.writeUInt16LE(1, 22);
  header.writeUInt32LE(sampleRate, 24);
  header.writeUInt32LE(sampleRate * 2, 28);
  header.writeUInt16LE(2, 32);
  header.writeUInt16LE(16, 34);
  header.write("data", 36, "ascii");
  header.writeUInt32LE(pcm.length, 40);
  return Buffer.concat([header, pcm]);
}

/** 从 16k/16bit 单声道 WAV 里剥离文件头，返回裸 PCM16。 */
function wavToPcm16(wav: Buffer): Buffer {
  if (wav.length < 44) return wav;
  if (wav.toString("ascii", 0, 4) !== "RIFF" || wav.toString("ascii", 8, 12) !== "WAVE") return wav;
  let pos = 12;
  while (pos + 8 <= wav.length) {
    const id = wav.toString("ascii", pos, pos + 4);
    const size = wav.readUInt32LE(pos + 4);
    if (id === "data") return wav.subarray(pos + 8, pos + 8 + size);
    pos += 8 + size + (size % 2);
  }
  return Buffer.alloc(0);
}

// ---------------------------------------------------------------------------
// 句子切分（用于逐句 TTS）
// ---------------------------------------------------------------------------

const MAX_UNIT_CHARS = 80;

function splitSentences(buf: string): { sentences: string[]; rest: string } {
  const sentences: string[] = [];
  let rest = buf;
  for (let i = 0; i < rest.length; i++) {
    const ch = rest[i]!;
    if (SPLIT_ALL_PUNCT.has(ch)) {
      const decision = shouldSplitAt(rest, i, i);
      if (decision.shouldSplit) {
        sentences.push(rest.slice(0, i + 1));
        rest = rest.slice(i + 1);
        return { sentences, rest };
      }
    }
  }
  if (rest.length >= MAX_UNIT_CHARS) {
    const cut = rest.lastIndexOf(" ", MAX_UNIT_CHARS - 1);
    if (cut > 40) {
      sentences.push(rest.slice(0, cut));
      rest = rest.slice(cut + 1);
    }
  }
  return { sentences, rest };
}

function stripMarkdownText(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, (m) => m.replace(/^```\w*\s*/m, "").replace(/```$/m, ""))
    .replace(/`([^`]*)`/g, "$1")
    .replace(/<\/?[a-zA-Z][^>]*>/g, "")
    .replace(/^#{1,6}\s*/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/__([^_]+)__/g, "$1")
    .replace(/\*([^*\n]+)\*/g, "$1")
    .replace(/_([^_\n]+)_/g, "$1")
    .replace(/~~([^~]+)~~/g, "$1")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/^\s*\|[\s|:-]+\|\s*$/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/^\s*>\s?/gm, "")
    .replace(/^\s*(\d+)[.)]\s+/gm, "$1 ")
    .replace(/[#*_~`|<>]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * 检测 whisper 幻觉：噪声/静音下 whisper 会产生常见训练数据片段（字幕水印等）。
 * 这些不是真实语音，必须丢弃，否则 AI 会回答幻觉文本。
 *
 * 用逻辑回归分类器（hallucination-detector.ts）替代原硬编码正则，
 * 泛化到繁简/大小写/标点变体（11/11 vs 正则 4/11），准确率 99.33%。
 */
function isHallucination(text: string): boolean {
  return detectHallucination(text).isHallucination;
}

function hasSpeakableText(text: string): boolean {
  return /[\p{L}\p{N}]/u.test(text);
}

// ---------------------------------------------------------------------------
// 会话状态
// ---------------------------------------------------------------------------

type ParticipantSession = {
  participantId: string;
  name: string;
  /** 该参与者说的语言（translate code，如 "en"/"ru"/"zh-CN"；"auto" 表示自动检测）。 */
  speakLang: string;
  /** 该参与者接收翻译的目标语言（translate code，如 "zh-CN"/"en"）。 */
  receiveLang: string;
  /** 当前这段话音的完整 16k PCM。 */
  utterance: Buffer;
  asrInFlight: Promise<void> | null;
  asrTimer: ReturnType<typeof setTimeout> | null;
  liveText: string;
  /** 增量翻译是否在执行中（防重入）。 */
  partialTranslateInFlight: boolean;
  /** 上次增量翻译时的音频字节数（用于判断是否够间隔再翻一次）。 */
  lastPartialTranslateBytes: number;
};

/** translate 语言码 → whisper 识别语言码（zh-CN → zh；auto 透传交给 whisper 自动检测）。 */
export function asrLangOf(code: string): string {
  if (!code || code === "auto") return "auto";
  return code.split("-")[0]!;
}

type Session = {
  conversationId: number;
  active: boolean;
  phase: SimulPhase;
  participants: Map<string, ParticipantSession>;
  /** AI 生成侧。 */
  generation: Promise<unknown> | null;
  ctrl: AbortController | null;
  ttsTurn: number;
  sayBuf: string;
  speakQueue: string[];
  draining: boolean;
  agentDone: boolean;
  spoken: boolean;
  /** 多语种 TTS 分发队列：每个参与者一个队列。 */
  ttsQueues: Map<string, string[]>;
  ttsDraining: Map<string, boolean>;
};

const sessions = new Map<number, Session>();

function getSession(conversationId: number): Session | undefined {
  return sessions.get(conversationId);
}

function setPhase(session: Session, phase: SimulPhase) {
  if (session.phase === phase) return;
  session.phase = phase;
  emit({ type: "state", phase });
}

// ---------------------------------------------------------------------------
// 增量转写
// ---------------------------------------------------------------------------

async function runPartial(session: Session, ps: ParticipantSession): Promise<void> {
  const total = ps.utterance.length;
  if (total < MIN_UTTERANCE_BYTES) return;
  const start = Math.max(0, total - PARTIAL_WINDOW_BYTES);
  const buf = ps.utterance.subarray(start);
  const silence = detectSilence(buf);
  if (silence.isSilence) {
    emit({
      type: "silence",
      participantId: ps.participantId,
      rms: silence.features[0] ?? 0,
      threshold: SILENCE_MODEL_META.baselineThreshold,
    });
    return;
  }
  try {
    const res = await transcribeAudio({
      wavBase64: pcm16ToWav(buf).toString("base64"),
      language: asrLangOf(ps.speakLang),
    });
    const text = res.text.trim();
    if (text && !isHallucination(text) && text !== ps.liveText) {
      ps.liveText = text;
      emit({ type: "partial", participantId: ps.participantId, text });
    }
  } catch (e) {
    // 转写失败必须留痕，否则 ASR 引擎问题会导致同传静默无字幕、无任何诊断痕迹。
    logEvent({
      level: "warn",
      source: "tts",
      event: "simul.asr.partial_failed",
      message: `同传增量转写失败：${e instanceof Error ? e.message : String(e)}`,
      detail: { participantId: ps.participantId },
    });
  }
}

function schedulePartial(session: Session, ps: ParticipantSession): void {
  if (ps.asrInFlight || ps.asrTimer) return;
  ps.asrTimer = setTimeout(() => {
    ps.asrTimer = null;
    const p = runPartial(session, ps).finally(() => {
      ps.asrInFlight = null;
    });
    ps.asrInFlight = p;
  }, PARTIAL_DEBOUNCE_MS);
}

async function settleAsr(ps: ParticipantSession): Promise<void> {
  if (ps.asrInFlight) {
    try {
      await ps.asrInFlight;
    } catch {
      /* ignore */
    }
  }
  if (ps.asrTimer) {
    clearTimeout(ps.asrTimer);
    ps.asrTimer = null;
  }
}

// ---------------------------------------------------------------------------
// AI 回合：RAG 检索 → LLM 思考 → 多语种翻译 → 逐句 TTS 分发
// ---------------------------------------------------------------------------

async function runGeneration(
  session: Session,
  text: string,
  participantConfigs: Participant[],
): Promise<void> {
  const { conversationId } = session;
  if (session.generation) {
    session.ctrl?.abort();
    await session.generation.catch(() => {});
  }

  session.agentDone = false;
  session.ttsTurn += 1;
  session.spoken = false;
  const turn = session.ttsTurn;
  session.sayBuf = "";
  session.speakQueue = [];
  let fullAiText = "";
  // aiPartial 按 40ms 批量下发：逐 token emit 会让 webview 每秒重渲染 50+ 次，
  // 批量后降至 ≈25fps，IPC 与渲染开销降一个数量级，观感仍是"逐字"。
  const AI_PARTIAL_FLUSH_MS = 40;
  const aiPartial = { pending: "", timer: null as ReturnType<typeof setTimeout> | null };
  const flushAiPartial = () => {
    if (aiPartial.timer) { clearTimeout(aiPartial.timer); aiPartial.timer = null; }
    if (aiPartial.pending && session.ttsTurn === turn && session.active) {
      emit({ type: "aiPartial", text: aiPartial.pending });
      aiPartial.pending = "";
    }
  };
  // 重置多语种 TTS 队列
  for (const p of participantConfigs) {
    session.ttsQueues.set(p.id, []);
    session.ttsDraining.set(p.id, false);
  }
  const ctrl = new AbortController();
  session.ctrl = ctrl;
  setPhase(session, "thinking");

  // RAG 检索：注入知识库上下文
  let extraSystem = SIMUL_SYSTEM_PROMPT;
  const kbIds = mountedKbIds();
  if (kbIds.length > 0 && text.trim()) {
    try {
      const ctx = await buildChatContext(kbIds, text, { actor: "simul" });
      if (ctx.system) {
        extraSystem = ctx.system + "\n\n" + extraSystem;
        if (ctx.citations.length > 0) {
          emit({ type: "ragEvidence", citations: ctx.citations });
        }
      }
    } catch (e) {
      simulLog(`RAG retrieval failed: ${e instanceof Error ? e.message : String(e)}`);
    }
  }

  emitDebug("ai", "AI 回合启动", {
    input: text.trim().slice(0, 80),
    inputLen: text.trim().length,
    participants: participantConfigs.length,
  });
  const promise = streamChatTurn({
    conversationId,
    content: text,
    signal: ctrl.signal,
    extraSystem,
    disableThinking: true,
    onDelta: (delta) => {
      if (session.ttsTurn !== turn || !session.active) return;
      fullAiText += delta;
      session.sayBuf += delta;
      aiPartial.pending += delta;
      if (!aiPartial.timer) aiPartial.timer = setTimeout(flushAiPartial, AI_PARTIAL_FLUSH_MS);
      const { sentences, rest } = splitSentences(session.sayBuf);
      session.sayBuf = rest;
      for (const s of sentences) {
        if (!session.active) break;
        const clean = stripMarkdownText(s);
        if (!hasSpeakableText(clean)) continue;
        session.speakQueue.push(clean);
      }
      kickSpeak(session, turn, participantConfigs);
    },
  });
  session.generation = promise;
  let genResult: { ok: boolean; error?: string; assistantId?: number } | null = null;
  let genThrown: string | null = null;
  try {
    genResult = await promise;
  } catch (e) {
    genThrown = e instanceof Error ? e.message : String(e);
  } finally {
    if (session.generation === promise) session.generation = null;
    if (session.ctrl === ctrl) session.ctrl = null;
  }
  if (session.active && session.ttsTurn === turn) {
    // 对话模型失败（没启动 / 端口无服务 / 没加载模型 / 请求报错）必须告诉用户，
    // 否则就是"说了话，AI 一声不吭，计时器空走"的黑洞。
    const failErr = genResult && !genResult.ok ? genResult.error || "对话模型未就绪" : genThrown;
    if (failErr) {
      logEvent({
        level: "error",
        source: "tts",
        event: "simul.generation_failed",
        message: `同传对话回合失败：${failErr}`,
        detail: { conversationId, error: failErr },
      });
      emit({ type: "error", message: failErr });
      // 先于 error 丢弃未 flush 的增量：否则 40ms 后定时器会在报错之后又吐半句，
      // 且这个回合不会发 aiDone，前端流式光标一直不收。
      discardAiPartial(aiPartial);
      session.phase = "listening";
      return;
    }
    session.agentDone = true;
    // 收尾碎片
    const tail = stripMarkdownText(session.sayBuf);
    if (hasSpeakableText(tail) && session.speakQueue.length === 0) {
      session.speakQueue.push(tail);
    }
    session.sayBuf = "";
    kickSpeak(session, turn, participantConfigs);
    // flush 残留的 aiPartial 增量，再通知前端定稿。
    flushAiPartial();
    // 通知前端 AI 回答定稿，清掉流式光标。空回答不 emit（前端 aiPartial 本就是空）。
    if (fullAiText) {
      emit({ type: "aiDone", messageId: genResult?.assistantId ?? Date.now(), text: fullAiText });
      emitDebug("ai", "AI 回合完成", {
        output: fullAiText.trim().slice(0, 80),
        outputLen: fullAiText.trim().length,
        speakQueue: session.speakQueue.length,
      });
    }
  }
}

// ---------------------------------------------------------------------------
// 多语种逐句 TTS：每句中文 TTS 播放 + 翻译成各参与者语言后分别 TTS
// ---------------------------------------------------------------------------

function kickSpeak(session: Session, turn: number, participantConfigs: Participant[]): void {
  if (session.draining) return;
  session.draining = true;
  void (async () => {
    try {
      while (session.ttsTurn === turn && session.active && session.speakQueue.length > 0) {
        const text = session.speakQueue.shift()!;
        if (!text.trim()) continue;
        try {
          // 1. 中文 TTS（本机默认语音）
          const zhRate = predictTtsRate(text, session.speakQueue.length, turn).ratePercent;
          let zhTimer: ReturnType<typeof setTimeout> | undefined;
          const { buffer, engine } = await Promise.race([
            synthesizeCallSpeech(text, {
              language: "zh-CN",
              skipLocal: true,
              preferEdge: true,
              rate: zhRate,
            }),
            new Promise<never>((_, reject) => {
              zhTimer = setTimeout(() => reject(new Error("synthesize timeout")), 10_000);
            }),
          ]);
          if (zhTimer) clearTimeout(zhTimer);
          if (session.ttsTurn !== turn || !session.active) return;
          if (!session.spoken) {
            session.spoken = true;
            setPhase(session, "speaking");
          }
          emit({ type: "audio", participantId: "__ai_zh", wavBase64: buffer.toString("base64") });
          simulLog(`zh audio: engine=${engine} chars=${text.trim().length}`);

          // 2. 翻译并发 TTS 到各参与者语言
          for (const p of participantConfigs) {
            if (p.receiveLang.split("-")[0]!.toLowerCase() === "zh") continue; // 中文不重复翻译
            try {
              let tr: { text?: string; error?: string };
              if (isSimulMtEnabled()) {
                tr = await runSimulMtTranslation({ text, targetLang: p.receiveLang });
                if (!tr.text)
                  tr = await runTranslation({ text, targetLang: p.receiveLang, save: false });
              } else {
                tr = await runTranslation({ text, targetLang: p.receiveLang, save: false });
              }
              if (tr.text && session.active && session.ttsTurn === turn) {
                emit({ type: "aiTranslated", participantId: p.id, text: tr.text });
                const trRate = predictTtsRate(tr.text, session.speakQueue.length, turn).ratePercent;
                let trTimer: ReturnType<typeof setTimeout> | undefined;
                const ttsResult = await Promise.race([
                  synthesizeCallSpeech(tr.text, {
                    language: p.receiveLang,
                    skipLocal: true,
                    preferEdge: true,
                    rate: trRate,
                  }),
                  new Promise<never>((_, reject) => {
                    trTimer = setTimeout(() => reject(new Error("synthesize timeout")), 10_000);
                  }),
                ]);
                if (trTimer) clearTimeout(trTimer);
                if (session.active && session.ttsTurn === turn) {
                  emit({
                    type: "audio",
                    participantId: p.id,
                    wavBase64: ttsResult.buffer.toString("base64"),
                  });
                }
              }
            } catch (e) {
              simulLog(`TTS for ${p.id} (${p.receiveLang}) failed: ${String(e)}`);
            }
          }
        } catch (e) {
          simulLog(`sentence failed: ${String(e)}`);
          logEvent({
            level: "warn",
            source: "tts",
            event: "simul.tts.sentence_failed",
            message: `同传单句 TTS 合成失败：${e instanceof Error ? e.message : String(e)}`,
            detail: {
              conversationId: session.conversationId,
              turn,
              text: text.trim().slice(0, 60),
            },
          });
        }
      }
    } finally {
      session.draining = false;
      if (session.active && session.ttsTurn === turn) {
        if (session.speakQueue.length > 0) {
          kickSpeak(session, turn, participantConfigs);
        } else if (session.agentDone) {
          if (!session.spoken) {
            logEvent({
              level: "warn",
              source: "tts",
              event: "simul.generation_empty",
              message: "同传回合结束但全程无音频输出（模型空回复或内容全被过滤），继续监听",
              detail: { conversationId: session.conversationId, turn },
            });
          }
          setPhase(session, "listening");
        }
      }
    }
  })();
}

// ---------------------------------------------------------------------------
// 对外 API
// ---------------------------------------------------------------------------

export type SimulPreflight = {
  model: { available: boolean; detail: string };
  simulMt: { available: boolean; detail: string; label: string };
  simulAudio: { available: boolean; running: boolean; detail: string };
  asr: { available: boolean; detail: string };
  tts: { available: boolean; mode: "local" | "provider" | "edge"; detail: string };
  kb: { mounted: boolean; count: number; names: string[] };
};

export async function simulPreflight(): Promise<SimulPreflight> {
  const modelLabel = getChatModelLabel();
  const modelDetail = modelLabel ? `模型：${modelLabel}` : "未配置对话模型，请先在设置中选择模型";
  const model = { available: !!modelLabel && !!getChatBaseUrl(), detail: modelDetail };

  let simulMt: SimulPreflight["simulMt"];
  try {
    simulMt = await simulMtPreflight();
  } catch {
    simulMt = { available: false, detail: "同传专用模型检测失败", label: "" };
  }

  let asr: SimulPreflight["asr"];
  try {
    const status = await getAsrStatus();
    const provider = getASRProviderConfig();
    const localModel = resolveModelPath();
    const localOk = status.engineInstalled && !!localModel;
    const modelLabel2 = (() => {
      if (!localModel) return "";
      return path.basename(localModel) === DEFAULT_ASR_MODEL_FILE
        ? "Whisper large-v3-turbo"
        : path.basename(localModel);
    })();
    asr =
      localOk || !!provider.base
        ? {
            available: true,
            detail: localOk ? `本地 whisper.cpp（${modelLabel2}）` : `远程：${provider.base}`,
          }
        : { available: false, detail: "未安装——点「去配置」可一键装好" };
  } catch {
    asr = { available: false, detail: "无法检测语音识别引擎" };
  }

  const ttsLocal = await callTtsLocalReady();
  const ttsProvider = getTTSProviderConfig();
  const tts: SimulPreflight["tts"] = ttsLocal.ready
    ? { available: true, mode: "local", detail: "本地合成（离线免费、开口最快）" }
    : ttsProvider.base
      ? { available: true, mode: "provider", detail: "远程合成（音色更自然）" }
      : { available: true, mode: "edge", detail: "Edge 合成（在线免密钥）" };

  const kbs = listKnowledgeBases();
  const mounted = mountedKbIds();
  const kbMounted = mounted.length > 0;
  const mountedKbs = kbs.filter((k) => mounted.includes(k.id));
  const kb = {
    mounted: kbMounted,
    count: mountedKbs.length,
    names: mountedKbs.map((k) => k.name),
  };

  const audioStatus = getSimulAudioStatus();
  const simulAudio = {
    available: isSimulAudioAvailable(),
    running: audioStatus.workerRunning,
    detail: isSimulAudioAvailable()
      ? audioStatus.workerRunning
        ? "音频同传已启动"
        : "音频同传就绪（未启动）"
      : "未配置——需要 YANZHITI-SimulMT GGUF + AudioTower 权重",
  };

  return { model, simulMt, simulAudio, asr, tts, kb };
}

export async function startSimul(opts: {
  conversationId?: number;
  participants: Participant[];
}): Promise<{ ok: boolean; conversation?: Conversation; error?: string }> {
  let conv: Conversation;
  if (opts.conversationId) {
    const existing = db
      .select()
      .from(conversations)
      .where(eq(conversations.id, opts.conversationId))
      .get();
    if (existing) conv = existing as Conversation;
    else return { ok: false, error: "会话不存在" };
  } else {
    conv = createConversation(undefined, "voicecall");
  }

  let session = sessions.get(conv.id);
  if (session?.active) return { ok: true, conversation: conv };
  if (session) sessions.delete(conv.id);

  session = {
    conversationId: conv.id,
    active: true,
    phase: "listening",
    participants: new Map(),
    generation: null,
    ctrl: null,
    ttsTurn: 0,
    sayBuf: "",
    speakQueue: [],
    draining: false,
    agentDone: true,
    spoken: false,
    ttsQueues: new Map(),
    ttsDraining: new Map(),
  };
  for (const p of opts.participants) {
    session.participants.set(p.id, {
      participantId: p.id,
      name: p.name,
      speakLang: p.speakLang || "auto",
      receiveLang: p.receiveLang || "zh-CN",
      utterance: Buffer.alloc(0),
      asrInFlight: null,
      asrTimer: null,
      liveText: "",
      partialTranslateInFlight: false,
      lastPartialTranslateBytes: 0,
    });
  }
  sessions.set(conv.id, session);
  emit({ type: "state", phase: "listening" });
  return { ok: true, conversation: conv };
}

/**
 * 推送参与者音频帧（16k PCM16 增量）。
 */
export function pushSimulAudio(opts: {
  conversationId: number;
  participantId: string;
  wavBase64: string;
  format?: "wav" | "pcm";
}): { ok: boolean } {
  const session = getSession(opts.conversationId);
  if (!session?.active) return { ok: false };
  const ps = session.participants.get(opts.participantId);
  if (!ps) return { ok: false };

  const raw = Buffer.from(opts.wavBase64, "base64");
  const pcm = opts.format === "wav" ? wavToPcm16(raw) : raw;
  if (pcm.length) {
    ps.utterance = ps.utterance.length === 0 ? pcm : Buffer.concat([ps.utterance, pcm]);
  }

  // 音频直传增量翻译：累积音频，每 2s 用 translate_audio 翻译整段，推送实时译文
  const audioDirectMode = getSetting("SIMUL_AUDIO_DIRECT") === "true" && isSimulAudioAvailable();
  if (audioDirectMode && pcm.length) {
    schedulePartialTranslate(session, ps, opts.participantId);
  }

  if (ps.utterance.length > MAX_UTTERANCE_BYTES) {
    void endSimulUtterance({
      conversationId: session.conversationId,
      participantId: opts.participantId,
    });
    return { ok: true };
  }
  if (!audioDirectMode) schedulePartial(session, ps);
  return { ok: true };
}

/** 增量翻译：对累积音频调用 translate_audio，推送整段译文替换。 */
function schedulePartialTranslate(
  _session: Session,
  ps: ParticipantSession,
  participantId: string,
): void {
  if (ps.partialTranslateInFlight) return;
  if (ps.utterance.length < MIN_PARTIAL_TRANSLATE_BYTES) return;
  if (ps.utterance.length - ps.lastPartialTranslateBytes < PARTIAL_TRANSLATE_INTERVAL_BYTES) return;

  ps.partialTranslateInFlight = true;
  const audioCopy = Buffer.from(ps.utterance);
  const direction = ps.speakLang?.startsWith("en") ? "en-zh" : "zh-en";

  void (async () => {
    try {
      const wavB64 = pcm16ToWav(audioCopy).toString("base64");
      const result = await translateSimulAudio(wavB64, direction, (partial) => {
        emit({ type: "translationReplace", participantId, text: partial });
      });
      if (result.target.trim()) {
        emit({ type: "translationReplace", participantId, text: result.target });
      }
      ps.lastPartialTranslateBytes = audioCopy.length;
    } catch (e) {
      logEvent({
        level: "warn",
        source: "simul",
        event: "partial_translate_failed",
        message: `增量翻译失败：${e instanceof Error ? e.message : String(e)}`,
      });
    } finally {
      ps.partialTranslateInFlight = false;
    }
  })();
}

/**
 * 参与者一句话结束：转写 → 翻译成中文 → 触发 AI 回合。
 */
export async function endSimulUtterance(opts: {
  conversationId: number;
  participantId: string;
}): Promise<{ ok: boolean; text?: string; error?: string }> {
  const session = getSession(opts.conversationId);
  if (!session?.active) return { ok: false, error: "同传未开始" };
  const ps = session.participants.get(opts.participantId);
  if (!ps) return { ok: false, error: "参与者不存在" };

  await settleAsr(ps);
  const rawUtterance = ps.utterance;
  // 截断超长音频：whisper-server 在 >30s（≈960KB）的大 chunk 上容易 OOM 崩溃（ECONNRESET）。
  // 保留最近的 MAX_UTTERANCE_BYTES 字节（对话末尾最相关）。
  let utterance = rawUtterance;
  if (rawUtterance.length > MAX_UTTERANCE_BYTES) {
    utterance = rawUtterance.subarray(rawUtterance.length - MAX_UTTERANCE_BYTES);
    logEvent({
      level: "warn",
      source: "tts",
      event: "simul.asr.utterance_truncated",
      message: `端句音频截断：${rawUtterance.length} → ${utterance.length} 字节（保留最近 ${MAX_UTTERANCE_BYTES} 字节）`,
      detail: { participantId: opts.participantId },
    });
    emitDebug(
      "asr",
      `音频截断 ${Math.round(rawUtterance.length / SAMPLE_BYTES_PER_SEC)}s → ${Math.round(utterance.length / SAMPLE_BYTES_PER_SEC)}s`,
      { originalBytes: rawUtterance.length, truncatedBytes: utterance.length },
    );
  }
  const total = utterance.length;
  let text = ps.liveText;
  let asrError: string | null = null;

  // 音频直传模式：跳过 ASR，直接用 Hy-SimulMT 音频同传模型翻译
  const audioDirectMode = getSetting("SIMUL_AUDIO_DIRECT") === "true" && isSimulAudioAvailable();
  if (audioDirectMode && total >= MIN_UTTERANCE_BYTES) {
    try {
      const direction = ps.speakLang?.startsWith("en") ? "en-zh" : "zh-en";

      // 等待在途增量翻译完成
      while (ps.partialTranslateInFlight) {
        await new Promise((r) => setTimeout(r, 50));
      }

      // 清除实时字幕，做最终翻译
      emit({ type: "translationReplace", participantId: opts.participantId, text: "" });

      const wavB64 = pcm16ToWav(utterance).toString("base64");
      const result = await translateSimulAudio(wavB64, direction, (partial) => {
        emit({ type: "translationReplace", participantId: opts.participantId, text: partial });
      });
      const sourceText = result.source;
      const targetText = result.target;

      if (ps.utterance === utterance) ps.utterance = Buffer.alloc(0);
      ps.liveText = "";

      if (!sourceText.trim() && !targetText.trim()) {
        return { ok: true, text: "" };
      }

      // 落库用户消息（原文）
      const inserted = db
        .insert(messages)
        .values({
          conversationId: session.conversationId,
          role: "user",
          content: sourceText.trim(),
        })
        .returning({ id: messages.id })
        .get();
      emit({
        type: "utterance",
        participantId: opts.participantId,
        messageId: inserted.id,
        text: sourceText.trim(),
        lang: ps.speakLang || "auto",
      });

      // 推送翻译结果（生成后质量门禁：不改译文，只提示低质量）
      if (targetText.trim()) {
        emit({ type: "translated", participantId: opts.participantId, text: targetText.trim() });
        try {
          const q = checkTranslationQuality(sourceText, targetText, {
            participantId: opts.participantId,
            direction,
            conversationId: session.conversationId,
          });
          if (q.checked && q.isPoorQuality) {
            emitDebug("translate", `译文质量提示：${q.reason}`, {
              participantId: opts.participantId,
              probability: q.probability,
            });
          }
        } catch {
          /* 质量门禁失败不影响译文推送 */
        }
      }

      // 译文 TTS 语音输出（异步，不阻塞主流程）
      if (targetText.trim()) {
        const ttsLang = direction === "zh-en" ? "en-US" : "zh-CN";
        void (async () => {
          try {
            const directRate = predictTtsRate(targetText.trim(), 0, 0).ratePercent;
            let ttsTimer: ReturnType<typeof setTimeout> | undefined;
            const ttsResult = await Promise.race([
              synthesizeCallSpeech(targetText.trim(), {
                language: ttsLang,
                skipLocal: true,
                preferEdge: true,
                rate: directRate,
              }),
              new Promise<never>((_, reject) => {
                ttsTimer = setTimeout(() => reject(new Error("tts timeout")), 10_000);
              }),
            ]);
            if (ttsTimer) clearTimeout(ttsTimer);
            emit({
              type: "audio",
              participantId: opts.participantId,
              wavBase64: ttsResult.buffer.toString("base64"),
            });
          } catch (e) {
            logEvent({
              level: "warn",
              source: "tts",
              event: "simul.audio_direct_tts_failed",
              message: `音频直传译文 TTS 失败：${e instanceof Error ? e.message : String(e)}`,
              detail: { participantId: opts.participantId, text: targetText.trim().slice(0, 60) },
            });
          }
        })();
      }

      // 触发 AI 回合
      const participantConfigs: Participant[] = [];
      for (const [id, ps2] of session.participants) {
        participantConfigs.push({
          id,
          name: ps2.name,
          speakLang: ps2.speakLang,
          receiveLang: ps2.receiveLang,
        });
      }
      void runGeneration(session, targetText.trim() || sourceText.trim(), participantConfigs);
      return { ok: true, text: sourceText.trim() };
    } catch (e) {
      asrError = e instanceof Error ? e.message : String(e);
      logEvent({
        level: "error",
        source: "simul",
        event: "simul.audio_direct_failed",
        message: `音频直传翻译失败，回退到 ASR 模式：${asrError}`,
        detail: { participantId: opts.participantId, bytes: total },
      });
      // 回退到 ASR 模式继续执行
    }
  }

  if (total >= MIN_UTTERANCE_BYTES) {
    const silence = detectSilence(utterance);
    if (silence.isSilence) {
      emit({
        type: "silence",
        participantId: opts.participantId,
        rms: silence.features[0] ?? 0,
        threshold: SILENCE_MODEL_META.baselineThreshold,
      });
      logEvent({
        level: "info",
        source: "simul",
        event: "simul.asr.silence_skipped",
        message: `端句静音跳过转写（模型概率 ${silence.probability.toFixed(4)}，RMS ${(silence.features[0] ?? 0).toFixed(4)}）`,
        detail: {
          participantId: opts.participantId,
          bytes: total,
          rms: silence.features[0] ?? 0,
          prob: silence.probability,
        },
      });
    } else {
      try {
        const res = await transcribeAudio({
          wavBase64: pcm16ToWav(utterance).toString("base64"),
          language: asrLangOf(ps.speakLang),
        });
        const candidate = res.text.trim();
        emitDebug("asr", "端句转写", {
          text: candidate.slice(0, 80),
          engine: res.engine,
          bytes: total,
          textLen: candidate.length,
        });
        if (candidate && !isHallucination(candidate)) {
          text = candidate;
        } else if (candidate) {
          logEvent({
            level: "info",
            source: "simul",
            event: "simul.asr.hallucination_skipped",
            message: `端句转写疑似 whisper 幻觉，已丢弃：${candidate.slice(0, 60)}`,
            detail: { participantId: opts.participantId, bytes: total },
          });
        }
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        if (msg === "转写结果为空") {
          // whisper 返回空文本（音频太短/无语音内容），不是错误，静默继续监听
          logEvent({
            level: "info",
            source: "tts",
            event: "simul.asr.utterance_empty",
            message: "端句转写结果为空，静默丢弃",
            detail: { participantId: opts.participantId, bytes: total },
          });
        } else {
          asrError = msg;
          logEvent({
            level: "error",
            source: "tts",
            event: "simul.asr.utterance_failed",
            message: `同传端句转写失败：${asrError}`,
            detail: { participantId: opts.participantId, bytes: total },
          });
        }
      }
    }
  }
  if (ps.utterance === utterance) ps.utterance = Buffer.alloc(0);
  ps.liveText = "";
  if (!text.trim()) {
    // 有音频却没识别出文字、增量字幕也空 → 转写真的失败了，告诉用户。
    if (asrError && total >= MIN_UTTERANCE_BYTES) {
      const errMsg = `语音识别失败：${asrError}`;
      emit({ type: "error", message: errMsg });
      session.phase = "listening";
      return { ok: false, error: errMsg };
    }
    return { ok: true, text: "" };
  }

  const speakLang = ps.speakLang || "auto";

  // 落库用户消息
  const inserted = db
    .insert(messages)
    .values({ conversationId: session.conversationId, role: "user", content: text.trim() })
    .returning({ id: messages.id })
    .get();
  emit({
    type: "utterance",
    participantId: opts.participantId,
    messageId: inserted.id,
    text: text.trim(),
    lang: speakLang,
  });

  // 翻译成中文（仅用于前端显示，不阻塞 AI 回答）—— 并行执行
  const isChinese = detectChinese(text).isChinese;
  if (!isChinese) {
    void (async () => {
      // 生成后质量门禁：译文照常推送，仅低质量时记日志 + 推 pipelineDebug 提示。
      const emitTranslatedChecked = (target: string) => {
        if (!target.trim()) return;
        emit({ type: "translated", participantId: opts.participantId, text: target });
        try {
          const q = checkTranslationQuality(text, target, {
            participantId: opts.participantId,
            direction: `${asrLangOf(speakLang)}->zh-CN`,
            conversationId: session.conversationId,
          });
          if (q.checked && q.isPoorQuality) {
            emitDebug("translate", `译文质量提示：${q.reason}`, {
              participantId: opts.participantId,
              probability: q.probability,
            });
          }
        } catch {
          /* 质量门禁失败不影响译文推送 */
        }
      };
      try {
        if (isSimulMtEnabled()) {
          // 同传专用模型：流式翻译，逐 token 推送给前端实时显示
          const tr = await streamSimulMtTranslation({
            text: text.trim(),
            sourceLang: asrLangOf(speakLang),
            targetLang: "zh-CN",
            onDelta: (delta) => {
              emit({ type: "translationPartial", participantId: opts.participantId, delta });
            },
          });
          if (tr.text) {
            emitTranslatedChecked(tr.text);
          } else if (tr.error) {
            // 同传模型失败（空译文/不支持的语言对），回退到通用翻译
            const fallback = await runTranslation({
              text: text.trim(),
              sourceLang: asrLangOf(speakLang),
              targetLang: "zh-CN",
              save: false,
            });
            if (fallback.text) emitTranslatedChecked(fallback.text);
          }
        } else {
          const tr = await runTranslation({
            text: text.trim(),
            sourceLang: asrLangOf(speakLang),
            targetLang: "zh-CN",
            save: false,
          });
          if (tr.text) emitTranslatedChecked(tr.text);
        }
      } catch (e) {
        logEvent({
          level: "warn",
          source: "tts",
          event: "simul.translate_failed",
          message: `同传翻译失败（并行）：${e instanceof Error ? e.message : String(e)}`,
          detail: { participantId: opts.participantId },
        });
      }
    })();
  }

  // 触发 AI 回合：用原文直接启动（AI 可直接理解多语言，无需等翻译完成）
  const participantConfigs: Participant[] = [];
  for (const [id, ps2] of session.participants) {
    participantConfigs.push({
      id,
      name: ps2.name,
      speakLang: ps2.speakLang,
      receiveLang: ps2.receiveLang,
    });
  }

  logEvent({
    level: "info",
    source: "tts",
    event: "simul.generation_kickoff",
    message: `触发 AI 回合：originalText="${text.trim().slice(0, 80)}" participants=${participantConfigs.length}`,
    detail: { conversationId: session.conversationId, textLen: text.trim().length },
  });
  emitDebug("ai", "AI 回合启动", {
    input: text.trim().slice(0, 80),
    inputLen: text.trim().length,
    participants: participantConfigs.length,
  });
  void runGeneration(session, text.trim(), participantConfigs);
  return { ok: true, text: text.trim() };
}

/** 打断。 */
export function interruptSimul(conversationId: number): { ok: boolean } {
  const session = getSession(conversationId);
  if (!session?.active) return { ok: false };
  session.ttsTurn += 1;
  session.sayBuf = "";
  session.speakQueue = [];
  session.agentDone = false;
  session.spoken = false;
  session.ctrl?.abort();
  for (const ps of session.participants.values()) {
    if (ps.asrTimer) {
      clearTimeout(ps.asrTimer);
      ps.asrTimer = null;
    }
  }
  emit({ type: "audioStop" });
  setPhase(session, "listening");
  return { ok: true };
}

/** 停止同传。 */
export function stopSimul(conversationId: number): { ok: boolean } {
  const session = getSession(conversationId);
  if (!session) return { ok: false };
  session.active = false;
  session.ttsTurn += 1;
  session.sayBuf = "";
  session.speakQueue = [];
  session.ctrl?.abort();
  session.ctrl = null;
  for (const ps of session.participants.values()) {
    if (ps.asrTimer) {
      clearTimeout(ps.asrTimer);
      ps.asrTimer = null;
    }
  }
  sessions.delete(conversationId);
  emit({ type: "audioStop" });
  emit({ type: "state", phase: "idle" });
  return { ok: true };
}

/** 同传是否进行中。 */
export function isSimulActive(conversationId: number): boolean {
  return sessions.get(conversationId)?.active ?? false;
}

/** 测试用：获取会话内某参与者的完整语言配置。 */
export function __testGetParticipantConfig(
  conversationId: number,
  participantId: string,
): Participant | null {
  const session = sessions.get(conversationId);
  if (!session) return null;
  const ps = session.participants.get(participantId);
  if (!ps) return null;
  return {
    id: ps.participantId,
    name: ps.name,
    speakLang: ps.speakLang,
    receiveLang: ps.receiveLang,
  };
}

/** 更新参与者配置（运行时动态增删参与者语言）。 */
export function updateSimulParticipants(
  conversationId: number,
  participants: Participant[],
): { ok: boolean } {
  const session = getSession(conversationId);
  if (!session?.active) return { ok: false };
  // 添加新参与者 / 更新已有参与者配置
  for (const p of participants) {
    const existing = session.participants.get(p.id);
    if (existing) {
      existing.name = p.name;
      existing.speakLang = p.speakLang || "auto";
      existing.receiveLang = p.receiveLang || "zh-CN";
    } else {
      session.participants.set(p.id, {
        participantId: p.id,
        name: p.name,
        speakLang: p.speakLang || "auto",
        receiveLang: p.receiveLang || "zh-CN",
        utterance: Buffer.alloc(0),
        asrInFlight: null,
        asrTimer: null,
        liveText: "",
        partialTranslateInFlight: false,
        lastPartialTranslateBytes: 0,
      });
    }
  }
  // 移除不再存在的参与者
  for (const id of [...session.participants.keys()]) {
    if (!participants.find((p) => p.id === id)) {
      const ps = session.participants.get(id)!;
      if (ps.asrTimer) clearTimeout(ps.asrTimer);
      session.participants.delete(id);
    }
  }
  return { ok: true };
}
