import { describe, expect, test } from "bun:test";

import { detectMemoryDuplicate } from "./memory-dedup-detector";

describe("detectMemoryDuplicate", () => {
  test("短记忆+高重叠 → duplicate", () => {
    expect(detectMemoryDuplicate(0.95, 0.5, 5, 5).isDuplicate).toBe(true);
  });

  test("短记忆+中重叠 → unique", () => {
    expect(detectMemoryDuplicate(0.88, 0.9, 5, 5).isDuplicate).toBe(false);
  });

  test("中等记忆+原阈值 → duplicate", () => {
    expect(detectMemoryDuplicate(0.85, 0.5, 20, 20).isDuplicate).toBe(true);
  });

  test("中等记忆+刚好低于阈值 → unique", () => {
    expect(detectMemoryDuplicate(0.84, 0.89, 20, 20).isDuplicate).toBe(false);
  });

  test("长记忆+宽松阈值 → duplicate", () => {
    expect(detectMemoryDuplicate(0.82, 0.5, 50, 50).isDuplicate).toBe(true);
  });

  test("长记忆+刚好低于宽松阈值 → unique", () => {
    expect(detectMemoryDuplicate(0.76, 0.81, 50, 50).isDuplicate).toBe(false);
  });

  test("低重叠 → unique", () => {
    expect(detectMemoryDuplicate(0.5, 0.5, 10, 10).isDuplicate).toBe(false);
  });

  test("完全相同 → duplicate", () => {
    expect(detectMemoryDuplicate(1.0, 1.0, 10, 10).isDuplicate).toBe(true);
  });

  test("短记忆+高overlap低vector → duplicate", () => {
    expect(detectMemoryDuplicate(0.92, 0.5, 8, 8).isDuplicate).toBe(true);
  });

  test("短记忆+低overlap高vector → duplicate", () => {
    expect(detectMemoryDuplicate(0.5, 0.93, 8, 8).isDuplicate).toBe(true);
  });

  test("极短+高信号 → duplicate", () => {
    expect(detectMemoryDuplicate(0.93, 0.5, 3, 3).isDuplicate).toBe(true);
  });

  test("极短+中高信号 → unique", () => {
    expect(detectMemoryDuplicate(0.9, 0.9, 3, 3).isDuplicate).toBe(false);
  });

  test("长记忆+混合信号 → duplicate", () => {
    const r = detectMemoryDuplicate(0.78, 0.83, 40, 40);
    expect(r.isDuplicate).toBe(true);
    expect(r.reason).toBe("combined");
  });

  test("短记忆+混合信号 → unique", () => {
    expect(detectMemoryDuplicate(0.88, 0.91, 5, 5).isDuplicate).toBe(false);
  });
});
