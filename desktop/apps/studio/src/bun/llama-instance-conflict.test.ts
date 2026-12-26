/**
 * llama-server 外部实例冲突检测的纯逻辑单测。
 *
 * 钉住三件事：
 * 1. 命令行解析：-m / --model / --model= 三种写法，且不误吃 --mmproj 等参数；
 * 2. 路径比较：斜杠 / 大小写 / 引号 / basename 兜底，且能区分不同模型；
 * 3. 冲突判定 + 提示文案：命中同模型外部实例、排除自己 pid、不同模型不误报。
 *
 * 进程扫描（scanLlamaServerProcesses）依赖真实 OS，不在单测里跑——它失败时返回
 * 空数组（尽力而为），已在代码里保证不会因探测失败阻止正常启动。
 */
import { describe, expect, test } from "bun:test";

import {
  conflictMessage,
  extractModelPath,
  findConflictingLlamaInstances,
  sameModelPath,
  type LlamaInstance,
} from "./llama-instance-conflict";

const MODEL_A = "D:\\YANZHITIDESK10\\models\\qwen4-35b-a3b\\UD-IQ2_XXS\\Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf";
const MODEL_B = "D:\\Models\\Ternary-Bonsai-27B-Q2_0.gguf";

describe("extractModelPath（从命令行抽模型路径）", () => {
  test("-m 写法", () => {
    expect(extractModelPath(`llama-server.exe -m ${MODEL_A} --port 8080`)).toBe(MODEL_A);
  });

  test("--model 写法（空格）", () => {
    expect(extractModelPath(`llama-server --model ${MODEL_A} -ngl 999`)).toBe(MODEL_A);
  });

  test("--model= 写法", () => {
    expect(extractModelPath(`llama-server --model=${MODEL_A}`)).toBe(MODEL_A);
  });

  test("带引号的路径", () => {
    expect(extractModelPath(`llama-server -m "${MODEL_A}" --port 8080`)).toBe(`"${MODEL_A}"`);
  });

  test("不误吃 --mmproj / --alias 等参数（它们不是模型）", () => {
    const cmd = `llama-server --mmproj D:\\x\\mmproj.gguf --alias qwen4 --port 8080`;
    expect(extractModelPath(cmd)).toBeUndefined();
  });
});

describe("sameModelPath（同一文件判定）", () => {
  test("斜杠方向 / 大小写 / 尾斜杠都归一", () => {
    expect(sameModelPath(MODEL_A, MODEL_A.replace(/\\/g, "/").toUpperCase())).toBe(true);
  });

  test("带引号", () => {
    expect(sameModelPath(`"${MODEL_A}"`, MODEL_A)).toBe(true);
  });

  test("不同目录但同名文件也算冲突（保守防漏）", () => {
    expect(sameModelPath("C:\\a\\model.gguf", "D:\\b\\model.gguf")).toBe(true);
  });

  test("不同模型不误报", () => {
    expect(sameModelPath(MODEL_A, MODEL_B)).toBe(false);
  });

  test("空值不算冲突", () => {
    expect(sameModelPath(undefined, MODEL_A)).toBe(false);
    expect(sameModelPath("", MODEL_A)).toBe(false);
  });
});

describe("findConflictingLlamaInstances（冲突判定）", () => {
  const externalSame: LlamaInstance = {
    pid: 17344,
    commandLine: `llama-server -m ${MODEL_A} --port 8080`,
    modelPath: MODEL_A,
  };
  const externalDifferent: LlamaInstance = {
    pid: 20000,
    commandLine: `llama-server -m ${MODEL_B} --port 9090`,
    modelPath: MODEL_B,
  };

  test("命中同模型的外部实例", () => {
    const hit = findConflictingLlamaInstances([externalSame, externalDifferent], MODEL_A);
    expect(hit.map((h) => h.pid)).toEqual([17344]);
  });

  test("排除自己 pid（避免自查误报）", () => {
    const hit = findConflictingLlamaInstances([externalSame], MODEL_A, 17344);
    expect(hit).toEqual([]);
  });

  test("没有同模型实例 → 空", () => {
    expect(findConflictingLlamaInstances([externalDifferent], MODEL_A)).toEqual([]);
  });

  test("命令行没显式 modelPath 时从 commandLine 兜底解析", () => {
    const noField: LlamaInstance = {
      pid: 33333,
      commandLine: `llama-server -m ${MODEL_A} --port 7777`,
    };
    expect(findConflictingLlamaInstances([noField], MODEL_A).map((h) => h.pid)).toEqual([33333]);
  });
});

describe("conflictMessage（提示文案）", () => {
  test("无冲突 → 空串", () => {
    expect(conflictMessage([])).toBe("");
  });

  test("有冲突 → 含 pid、含模型重复与 OOM 关键词", () => {
    const msg = conflictMessage([
      { pid: 17344, commandLine: "", modelPath: MODEL_A },
    ]);
    expect(msg).toContain("#17344");
    expect(msg).toContain("同一模型");
    expect(msg.toLowerCase()).toMatch(/内存|oom|显存/);
  });
});
