import { describe, it, expect, beforeEach } from "bun:test";
import {
  useSimulStore,
  type Participant,
  type SimulEntry,
  type AudioEntry,
} from "./simul-interpret";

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

const PHASES = ["idle", "starting", "listening", "thinking", "speaking", "error"] as const;
const PIDS = ["p1", "p2", "p3"];

function randomParticipant(rng: () => number): Participant {
  return {
    id: PIDS[Math.floor(rng() * PIDS.length)]!,
    name: `user${Math.floor(rng() * 10)}`,
    speakLang: rng() > 0.5 ? "zh" : "en",
    receiveLang: rng() > 0.5 ? "zh" : "en",
  };
}

function randomEntry(rng: () => number): SimulEntry {
  const kinds = ["utterance", "translated", "ai", "aiTranslated"] as const;
  return {
    id: `e${Math.floor(rng() * 10000)}`,
    participantId: PIDS[Math.floor(rng() * PIDS.length)]!,
    kind: kinds[Math.floor(rng() * kinds.length)]!,
    text: `text${Math.floor(rng() * 100)}`,
    ts: Math.floor(rng() * 100000),
  };
}

describe("simul-interpret store 属性测试（1000条随机操作序列）", () => {
  beforeEach(() => {
    useSimulStore.getState().reset();
  });

  it("所有操作随机序列保持不变量", () => {
    for (let seed = 0; seed < 1000; seed++) {
      const rng = mulberry32(seed);
      useSimulStore.getState().reset();

      const ops = 30 + Math.floor(rng() * 30);
      for (let j = 0; j < ops; j++) {
        const op = Math.floor(rng() * 12);
        const s = useSimulStore.getState();

        if (op === 0) {
          s.setPhase(PHASES[Math.floor(rng() * PHASES.length)]!);
        } else if (op === 1) {
          s.setParticipants([randomParticipant(rng), randomParticipant(rng)]);
        } else if (op === 2) {
          const pid = PIDS[Math.floor(rng() * PIDS.length)]!;
          s.setPartial(pid, `partial${Math.floor(rng() * 100)}`);
        } else if (op === 3) {
          s.clearPartial(PIDS[Math.floor(rng() * PIDS.length)]!);
        } else if (op === 4) {
          s.addEntry(randomEntry(rng));
        } else if (op === 5) {
          s.appendAiPartial(`ai${Math.floor(rng() * 100)}`);
        } else if (op === 6) {
          s.commitAiDone(Math.floor(rng() * 100), `done${Math.floor(rng() * 100)}`);
        } else if (op === 7) {
          s.clearAiPartial();
        } else if (op === 8) {
          const e: AudioEntry = {
            participantId: PIDS[Math.floor(rng() * PIDS.length)]!,
            base64: `b64${Math.floor(rng() * 100)}`,
          };
          s.enqueueAudio(e);
        } else if (op === 9) {
          s.clearAudio();
        } else if (op === 10) {
          s.setError(rng() > 0.5 ? `err${Math.floor(rng() * 100)}` : null);
        } else {
          s.reset();
        }

        const after = useSimulStore.getState();
        expect(typeof after.aiPartial).toBe("string");
        expect(Array.isArray(after.entries)).toBe(true);
        expect(Array.isArray(after.audioQueue)).toBe(true);
        expect(Array.isArray(after.participants)).toBe(true);
      }
    }
  });

  it("setPhase 到相同值是 no-op", () => {
    useSimulStore.getState().setPhase("listening");
    const before = useSimulStore.getState();
    useSimulStore.getState().setPhase("listening");
    const after = useSimulStore.getState();
    expect(after).toBe(before);
  });

  it("addEntry 只追加不替换", () => {
    useSimulStore
      .getState()
      .addEntry({ id: "e1", participantId: "p1", kind: "utterance", text: "a", ts: 1 });
    expect(useSimulStore.getState().entries).toHaveLength(1);
    useSimulStore
      .getState()
      .addEntry({ id: "e2", participantId: "p1", kind: "translated", text: "b", ts: 2 });
    expect(useSimulStore.getState().entries).toHaveLength(2);
    expect(useSimulStore.getState().entries[0]!.text).toBe("a");
  });

  it("commitAiDone 清空 aiPartial 并添加 entry", () => {
    useSimulStore.getState().appendAiPartial("partial");
    useSimulStore.getState().commitAiDone(1, "final text");
    expect(useSimulStore.getState().aiPartial).toBe("");
    expect(useSimulStore.getState().entries).toHaveLength(1);
    expect(useSimulStore.getState().entries[0]!.kind).toBe("ai");
  });

  it("clearAudio 空队列是 no-op", () => {
    useSimulStore.getState().reset();
    const before = useSimulStore.getState();
    useSimulStore.getState().clearAudio();
    expect(useSimulStore.getState()).toBe(before);
  });

  it("reset 清空所有状态", () => {
    useSimulStore.getState().setPhase("listening");
    useSimulStore
      .getState()
      .setParticipants([{ id: "p1", name: "x", speakLang: "zh", receiveLang: "en" }]);
    useSimulStore.getState().setPartial("p1", "partial");
    useSimulStore
      .getState()
      .addEntry({ id: "e1", participantId: "p1", kind: "utterance", text: "a", ts: 1 });
    useSimulStore.getState().appendAiPartial("ai");
    useSimulStore.getState().enqueueAudio({ participantId: "p1", base64: "x" });
    useSimulStore.getState().setError("err");
    useSimulStore.getState().reset();
    const s = useSimulStore.getState();
    expect(s.phase).toBe("idle");
    expect(s.participants).toHaveLength(0);
    expect(s.entries).toHaveLength(0);
    expect(s.aiPartial).toBe("");
    expect(s.audioQueue).toHaveLength(0);
    expect(s.error).toBeNull();
    expect(s.partials).toEqual({});
  });

  it("clearPartial 删除指定参与者字幕", () => {
    useSimulStore.getState().setPartial("p1", "hello");
    useSimulStore.getState().setPartial("p2", "world");
    useSimulStore.getState().clearPartial("p1");
    expect(useSimulStore.getState().partials["p1"]).toBeUndefined();
    expect(useSimulStore.getState().partials["p2"]).toBe("world");
  });
});
