import { describe, expect, it } from "bun:test";
import { detectEvidenceBudget } from "./evidence-budget-detector";

describe("detectEvidenceBudget", () => {
  it("默认场景（2000字答案 10条证据）= 12000", () => {
    const b = detectEvidenceBudget({ answerChars: 2000, partCount: 10 });
    expect(b).toBe(12_000);
  });

  it("短答案少证据 = 6400", () => {
    const b = detectEvidenceBudget({ answerChars: 100, partCount: 1 });
    // 6000 + 200 + 200 = 6400
    expect(b).toBe(6_400);
  });

  it("零答案零证据给 base 6000", () => {
    const b = detectEvidenceBudget({ answerChars: 0, partCount: 0 });
    expect(b).toBe(6_000);
  });

  it("长答案多证据取上限 20000", () => {
    const b = detectEvidenceBudget({ answerChars: 10_000, partCount: 50 });
    expect(b).toBe(20_000);
  });

  it("答案越长预算越多", () => {
    const short = detectEvidenceBudget({ answerChars: 500, partCount: 5 });
    const long = detectEvidenceBudget({ answerChars: 5000, partCount: 5 });
    expect(long).toBeGreaterThan(short);
  });

  it("证据越多预算越多", () => {
    const few = detectEvidenceBudget({ answerChars: 2000, partCount: 3 });
    const many = detectEvidenceBudget({ answerChars: 2000, partCount: 20 });
    expect(many).toBeGreaterThan(few);
  });
});
