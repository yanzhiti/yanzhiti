import { describe, it, expect } from "bun:test";
import { detectMaxTerminalTasks } from "./download-terminal-tasks-max-detector";

describe("detectMaxTerminalTasks", () => {
  it("returns 100 for < 100 terminal tasks", () => {
    expect(detectMaxTerminalTasks(0)).toBe(100);
    expect(detectMaxTerminalTasks(50)).toBe(100);
    expect(detectMaxTerminalTasks(99)).toBe(100);
  });

  it("returns 150 for 100-199 terminal tasks", () => {
    expect(detectMaxTerminalTasks(100)).toBe(150);
    expect(detectMaxTerminalTasks(150)).toBe(150);
    expect(detectMaxTerminalTasks(199)).toBe(150);
  });

  it("returns 250 for 200-399 terminal tasks", () => {
    expect(detectMaxTerminalTasks(200)).toBe(250);
    expect(detectMaxTerminalTasks(250)).toBe(250);
    expect(detectMaxTerminalTasks(399)).toBe(250);
  });

  it("returns 400 cap for 400+ terminal tasks", () => {
    expect(detectMaxTerminalTasks(400)).toBe(400);
    expect(detectMaxTerminalTasks(500)).toBe(400);
    expect(detectMaxTerminalTasks(1000)).toBe(400);
  });

  it("stable points: cap == count after prune", () => {
    expect(detectMaxTerminalTasks(150)).toBe(150);
    expect(detectMaxTerminalTasks(250)).toBe(250);
    expect(detectMaxTerminalTasks(400)).toBe(400);
  });

  it("is monotonically non-decreasing", () => {
    let prev = 0;
    for (let i = 0; i <= 500; i++) {
      const v = detectMaxTerminalTasks(i);
      expect(v).toBeGreaterThanOrEqual(prev);
      prev = v;
    }
  });
});
