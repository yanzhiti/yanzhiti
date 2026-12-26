import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { buildAudioSeparateTools } from "./agent-audio-separate";
import {
  demucsVenvBin,
  runDemucsSeparation,
  stemOutputNames,
  stemRef,
} from "./demucs-engine";
import type { BuiltTool, ToolContext } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-demucs-"));
});

afterEach(async () => {
  await rmTree(workspace);
});

const ctx: ToolContext = {
  get workspace() {
    return workspace;
  },
  allowShell: true,
} as ToolContext;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

function findTool(tools: BuiltTool[], name: string): BuiltTool {
  const found = tools.find((t) => t.name === name);
  if (!found) throw new Error(`tool not found: ${name}`);
  return found;
}

describe("separate_audio 工具", () => {
  test("buildAudioSeparateTools 返回 separate_audio 工具", () => {
    const tools = buildAudioSeparateTools(ctx);
    expect(tools.length).toBe(1);
    expect(tools[0]!.name).toBe("separate_audio");
  });

  test("status 返回就绪状态（干净数据目录下未安装）", async () => {
    const tool = findTool(buildAudioSeparateTools(ctx), "separate_audio");
    const result = await tool.execute!("st-1", { action: "status" } as never);
    const parsed = JSON.parse(textOf(result as never));
    expect(parsed.ok).toBe(true);
    expect(parsed.installed).toBe(false);
    expect(typeof parsed.pythonFound).toBe("boolean");
    expect(parsed.modelHome).toContain(path.join("engines", "demucs", "models"));
  });

  test("separate 缺少 input 报错", async () => {
    const tool = findTool(buildAudioSeparateTools(ctx), "separate_audio");
    const result = await tool.execute!("sp-1", { action: "separate" } as never);
    expect(textOf(result as never)).toContain("input");
  });

  test("separate 输入文件不存在报错", async () => {
    const tool = findTool(buildAudioSeparateTools(ctx), "separate_audio");
    const result = await tool.execute!("sp-2", {
      action: "separate",
      input: "missing-song.mp3",
    } as never);
    expect(textOf(result as never)).toContain("不存在");
  });

  test("separate 不支持的扩展名报错", async () => {
    const { writeFileSync } = await import("fs");
    writeFileSync(path.join(workspace, "doc.txt"), "not audio");
    const tool = findTool(buildAudioSeparateTools(ctx), "separate_audio");
    const result = await tool.execute!("sp-3", {
      action: "separate",
      input: "doc.txt",
    } as never);
    expect(textOf(result as never)).toContain("不支持的文件类型");
  });

  test("引擎未安装时 separate 不 spawn worker 直接报错", async () => {
    const r = await runDemucsSeparation(
      path.join(workspace, "a.wav"),
      path.join(workspace, "out"),
      2,
    );
    expect(r.ok).toBe(false);
    expect(r.error).toContain("未安装");
  });
});

describe("demucs-engine 纯函数", () => {
  test("stemOutputNames：2 轨 / 4 轨", () => {
    expect(stemOutputNames(2)).toEqual(["vocals", "accompaniment"]);
    expect(stemOutputNames(4)).toEqual(["vocals", "drums", "bass", "other"]);
    expect(stemOutputNames(3 as never)).toEqual(["vocals", "accompaniment"]);
  });

  test("stemRef 与 ASR/TTS 的 audio/... ref 同构", () => {
    expect(stemRef("abc-123", "vocals")).toBe("audio/separate/abc-123/vocals.wav");
    expect(stemRef("abc-123", "accompaniment")).toBe(
      "audio/separate/abc-123/accompaniment.wav",
    );
  });

  test("demucsVenvBin 按平台落在 Scripts/（Windows）或 bin/（POSIX）", () => {
    const py = demucsVenvBin(process.platform === "win32" ? "python.exe" : "python3");
    const sub = process.platform === "win32" ? "Scripts" : "bin";
    expect(py).toContain(path.join("engines", "demucs", sub));
  });
});
