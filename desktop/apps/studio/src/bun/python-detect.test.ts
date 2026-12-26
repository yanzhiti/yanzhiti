import { describe, test, expect } from "bun:test";
import { parsePythonVersion, augmentedPythonPath, detectPython, detectUv } from "./python-detect";

describe("parsePythonVersion", () => {
  test("标准格式 Python 3.12.1", () => {
    expect(parsePythonVersion("Python 3.12.1", "")).toEqual({ version: "3.12.1", minor: 12 });
  });

  test("stderr 输出（部分版本把版本写到 stderr）", () => {
    expect(parsePythonVersion("", "Python 3.11.4")).toEqual({ version: "3.11.4", minor: 11 });
  });

  test("预发布版本 Python 3.13.0rc1", () => {
    expect(parsePythonVersion("Python 3.13.0rc1", "")).toEqual({ version: "3.13.0", minor: 13 });
  });

  test("带环境前缀", () => {
    expect(parsePythonVersion("Python 3.10.12 (main, Sep 11 2023)", "")).toEqual({
      version: "3.10.12",
      minor: 10,
    });
  });

  test("无法解析返回 null", () => {
    expect(parsePythonVersion("not a python", "")).toBeNull();
    expect(parsePythonVersion("", "")).toBeNull();
  });
});

describe("augmentedPythonPath", () => {
  test("包含当前 PATH", () => {
    const result = augmentedPythonPath();
    expect(result).toContain(process.env.PATH ?? "");
  });

  test("非 Windows 包含 /usr/local/bin", () => {
    if (process.platform !== "win32") {
      expect(augmentedPythonPath()).toContain("/usr/local/bin");
    }
  });
});

describe("detectPython", () => {
  test("返回满足版本约束的 Python", async () => {
    const result = await detectPython({ minMinor: 0, maxMinor: Infinity });
    // 测试环境应该有某种 Python
    if (result) {
      expect(result.path).toBeTruthy();
      expect(result.version).toMatch(/^3\.\d+\.\d+/);
      expect(result.minor).toBeGreaterThanOrEqual(0);
    }
  });

  test("版本约束排除不满足的 Python", async () => {
    // minMinor=99 不可能满足
    const result = await detectPython({ minMinor: 99, maxMinor: Infinity });
    expect(result).toBeNull();
  });

  test("maxMinor 约束", async () => {
    const result = await detectPython({ minMinor: 0, maxMinor: 0 });
    // Python 3.0 不存在
    expect(result).toBeNull();
  });
});

describe("detectUv", () => {
  test("返回 string 或 null", () => {
    const result = detectUv();
    expect(typeof result === "string" || result === null).toBe(true);
  });
});
