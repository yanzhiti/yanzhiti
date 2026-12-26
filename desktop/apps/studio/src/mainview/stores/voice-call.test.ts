import { describe, it, expect, beforeEach } from "bun:test";
import {
  useVoiceCallStore,
  type CallPhase,
  type AudioEntry,
  type VoiceCallProvider,
} from "./voice-call";
import { useChatStore } from "./chat";

function mulberry32(seed: number): () => number {
  let s = seed;
  return () => {
    s |= 0;
    s = (s + 0x6d2b79f5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const PHASES: CallPhase[] = [
  "idle",
  "starting",
  "listening",
  "transcribing",
  "thinking",
  "speaking",
  "error",
];
const PROVIDERS: VoiceCallProvider[] = ["local", "cloud"];

describe("voice-call store 属性测试（1000条随机操作序列）", () => {
  beforeEach(() => {
    useVoiceCallStore.getState().endCall();
    useChatStore.setState({ activeConversationId: 1, activeMessages: [] });
  });

  it("所有操作随机序列保持不变量", () => {
    for (let seed = 0; seed < 1000; seed++) {
      const rng = mulberry32(seed);
      useVoiceCallStore.getState().endCall();
      useChatStore.setState({ activeConversationId: 1, activeMessages: [] });

      const ops = 20 + Math.floor(rng() * 30);
      for (let j = 0; j < ops; j++) {
        const op = Math.floor(rng() * 10);
        const s = useVoiceCallStore.getState();

        if (op === 0) {
          s.setPhase(PHASES[Math.floor(rng() * PHASES.length)]!);
        } else if (op === 1) {
          s.setMicLevel(rng());
        } else if (op === 2) {
          s.setLiveActive(rng() > 0.5);
        } else if (op === 3) {
          s.setLiveText(`text${Math.floor(rng() * 100)}`);
        } else if (op === 4) {
          s.setError(rng() > 0.5 ? `err${Math.floor(rng() * 100)}` : null);
        } else if (op === 5) {
          s.beginCall(Math.floor(rng() * 5) + 1, PROVIDERS[Math.floor(rng() * PROVIDERS.length)]!);
        } else if (op === 6) {
          s.endCall();
        } else if (op === 7) {
          s.commitUtterance(1, Math.floor(rng() * 10000), `utter${Math.floor(rng() * 100)}`);
        } else if (op === 8) {
          const e: AudioEntry = {
            conversationId: s.callConversationId ?? 1,
            base64: `b64${Math.floor(rng() * 100)}`,
            format: rng() > 0.5 ? "wav" : "pcm",
          };
          s.enqueueAudio(e);
        } else {
          s.clearAudio();
        }

        const after = useVoiceCallStore.getState();
        expect(typeof after.phase).toBe("string");
        expect(typeof after.liveText).toBe("string");
        expect(after.micLevel).toBeGreaterThanOrEqual(0);
        expect(Array.isArray(after.audioQueue)).toBe(true);
      }
    }
  });

  it("endCall 重置所有状态", () => {
    useVoiceCallStore.getState().beginCall(1, "local");
    useVoiceCallStore.getState().setPhase("speaking");
    useVoiceCallStore.getState().setLiveText("hello");
    useVoiceCallStore.getState().setMicLevel(0.5);
    useVoiceCallStore.getState().setError("err");
    useVoiceCallStore.getState().enqueueAudio({ conversationId: 1, base64: "x", format: "wav" });
    useVoiceCallStore.getState().endCall();
    const s = useVoiceCallStore.getState();
    expect(s.phase).toBe("idle");
    expect(s.callConversationId).toBeNull();
    expect(s.provider).toBeNull();
    expect(s.liveText).toBe("");
    expect(s.liveActive).toBe(false);
    expect(s.micLevel).toBe(0);
    expect(s.error).toBeNull();
    expect(s.audioQueue).toHaveLength(0);
  });

  it("beginCall 设 phase=listening 且清空 error 和 liveText", () => {
    useVoiceCallStore.getState().setError("old error");
    useVoiceCallStore.getState().setLiveText("old text");
    useVoiceCallStore.getState().beginCall(42, "cloud");
    const s = useVoiceCallStore.getState();
    expect(s.phase).toBe("listening");
    expect(s.callConversationId).toBe(42);
    expect(s.provider).toBe("cloud");
    expect(s.error).toBeNull();
    expect(s.liveText).toBe("");
  });

  it("setPhase 到相同值是 no-op", () => {
    useVoiceCallStore.getState().setPhase("listening");
    const before = useVoiceCallStore.getState();
    useVoiceCallStore.getState().setPhase("listening");
    expect(useVoiceCallStore.getState()).toBe(before);
  });

  it("enqueueAudio 拒绝不匹配的 conversationId", () => {
    useVoiceCallStore.getState().beginCall(1, "local");
    useVoiceCallStore.getState().enqueueAudio({ conversationId: 999, base64: "x", format: "wav" });
    expect(useVoiceCallStore.getState().audioQueue).toHaveLength(0);
    useVoiceCallStore.getState().enqueueAudio({ conversationId: 1, base64: "y", format: "wav" });
    expect(useVoiceCallStore.getState().audioQueue).toHaveLength(1);
  });

  it("commitUtterance 只在匹配会话时进消息", () => {
    useChatStore.setState({ activeConversationId: 1, activeMessages: [] });
    useVoiceCallStore.getState().commitUtterance(999, 100, "wrong session");
    expect(useChatStore.getState().activeMessages).toHaveLength(0);
    useVoiceCallStore.getState().commitUtterance(1, 101, "right session");
    expect(useChatStore.getState().activeMessages).toHaveLength(1);
  });

  it("commitUtterance 不重复添加相同 messageId", () => {
    useChatStore.setState({ activeConversationId: 1, activeMessages: [] });
    useVoiceCallStore.getState().commitUtterance(1, 200, "first");
    useVoiceCallStore.getState().commitUtterance(1, 200, "second");
    expect(useChatStore.getState().activeMessages).toHaveLength(1);
  });

  it("clearAudio 空队列是 no-op", () => {
    useVoiceCallStore.getState().endCall();
    const before = useVoiceCallStore.getState();
    useVoiceCallStore.getState().clearAudio();
    expect(useVoiceCallStore.getState()).toBe(before);
  });
});
