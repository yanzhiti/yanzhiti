import { describe, it, expect } from "bun:test";

type Participant = {
  id: string;
  name: string;
  speakLang: string;
  receiveLang: string;
};

function makeParticipant(n: number): Participant {
  return {
    id: `p${n}`,
    name: `说话人 ${String.fromCharCode(64 + n)}`,
    speakLang: "en",
    receiveLang: "en",
  };
}

function runBatched(
  initial: Participant[],
  calls: ((prev: Participant[]) => Participant[])[],
): Participant[] {
  let state = initial;
  const queue: ((prev: Participant[]) => Participant[])[] = [];
  for (const fn of calls) queue.push(fn);
  for (const fn of queue) state = fn(state);
  return state;
}

function runStale(
  initial: Participant[],
  calls: ((prev: Participant[]) => Participant[])[],
): Participant[] {
  let state = initial;
  const queue: Participant[][] = [];
  for (const fn of calls) queue.push(fn(initial));
  if (queue.length > 0) state = queue[queue.length - 1]!;
  return state;
}

describe("simul-interpret participants 批量更新", () => {
  it("updater 形式：同一 tick 连续 addParticipant 两次 → 两个参与者", () => {
    let seq = 0;
    const initial: Participant[] = [];
    const calls: ((prev: Participant[]) => Participant[])[] = [];

    for (let i = 0; i < 2; i++) {
      seq += 1;
      const n = seq;
      calls.push((prev) => [...prev, makeParticipant(n)]);
    }

    const result = runBatched(initial, calls);
    expect(result.length).toBe(2);
    expect(result[0]?.id).toBe("p1");
    expect(result[1]?.id).toBe("p2");
  });

  it("stale 形式（旧 bug）：同一 tick 连续 addParticipant 两次 → 只剩最后一个", () => {
    let seq = 0;
    const initial: Participant[] = [];
    const calls: ((prev: Participant[]) => Participant[])[] = [];

    for (let i = 0; i < 2; i++) {
      seq += 1;
      const n = seq;
      calls.push((prev) => [...prev, makeParticipant(n)]);
    }

    const result = runStale(initial, calls);
    expect(result.length).toBe(1);
    expect(result[0]?.id).toBe("p2");
  });

  it("updater 形式：同一 tick 连续 addParticipant 5 次 → 5 个参与者", () => {
    let seq = 0;
    const initial: Participant[] = [];
    const calls: ((prev: Participant[]) => Participant[])[] = [];

    for (let i = 0; i < 5; i++) {
      seq += 1;
      const n = seq;
      calls.push((prev) => [...prev, makeParticipant(n)]);
    }

    const result = runBatched(initial, calls);
    expect(result.length).toBe(5);
    for (let i = 0; i < 5; i++) {
      expect(result[i]?.id).toBe(`p${i + 1}`);
    }
  });

  it("updater 形式：同一 tick add + update + remove 不丢数据", () => {
    const initial: Participant[] = [makeParticipant(1), makeParticipant(2)];
    const calls: ((prev: Participant[]) => Participant[])[] = [];

    calls.push((prev) => [...prev, makeParticipant(3)]);
    calls.push((prev) => prev.map((x) => (x.id === "p1" ? { ...x, name: "改" } : x)));
    calls.push((prev) => prev.filter((x) => x.id !== "p2"));

    const result = runBatched(initial, calls);
    expect(result.length).toBe(2);
    expect(result[0]?.id).toBe("p1");
    expect(result[0]?.name).toBe("改");
    expect(result[1]?.id).toBe("p3");
  });

  it("updater 形式：同一 tick 连续 removeParticipant 两个 → 两个都被删", () => {
    const initial: Participant[] = [
      makeParticipant(1),
      makeParticipant(2),
      makeParticipant(3),
      makeParticipant(4),
    ];
    const calls: ((prev: Participant[]) => Participant[])[] = [];

    calls.push((prev) => prev.filter((x) => x.id !== "p1"));
    calls.push((prev) => prev.filter((x) => x.id !== "p2"));

    const result = runBatched(initial, calls);
    expect(result.length).toBe(2);
    expect(result[0]?.id).toBe("p3");
    expect(result[1]?.id).toBe("p4");
  });

  it("stale 形式（旧 bug）：同一 tick 连续 removeParticipant 两个 → 只删一个", () => {
    const initial: Participant[] = [
      makeParticipant(1),
      makeParticipant(2),
      makeParticipant(3),
      makeParticipant(4),
    ];
    const calls: ((prev: Participant[]) => Participant[])[] = [];

    calls.push((prev) => prev.filter((x) => x.id !== "p1"));
    calls.push((prev) => prev.filter((x) => x.id !== "p2"));

    const result = runStale(initial, calls);
    expect(result.length).toBe(3);
    expect(result.some((x) => x.id === "p1")).toBe(true);
  });
});
