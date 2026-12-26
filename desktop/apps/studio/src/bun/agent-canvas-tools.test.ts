import { describe, expect, test } from "bun:test";

import { buildAsrTools } from "./agent-asr";
import { buildImageEditTools } from "./agent-image-edit";
import { permissionRequestForTool } from "./permissions";
import type { ToolContext } from "./agent-tools";

const ctx = { workspace: process.cwd(), allowShell: true } as ToolContext;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

describe("transcribe_audio 工具（录音转写技能的基础）", () => {
  test("buildAsrTools 注册 transcribe_audio", () => {
    const tools = buildAsrTools(ctx);
    expect(tools.length).toBe(1);
    expect(tools[0]!.name).toBe("transcribe_audio");
  });

  test("缺少 audio 参数时给出下一步指引", async () => {
    const tool = buildAsrTools(ctx)[0]!;
    const result = await tool.execute("t1", {}, undefined);
    expect(textOf(result)).toContain("audio");
    expect(textOf(result)).toContain("工作区");
  });

  test("非音频扩展名被拒绝并列出支持格式", async () => {
    const tool = buildAsrTools(ctx)[0]!;
    const result = await tool.execute("t1", { audio: "notes.txt" }, undefined);
    expect(textOf(result)).toContain("不是支持");
    expect(textOf(result)).toContain("m4a");
  });

  test("权限层把 transcribe_audio 翻译成 media 请求", () => {
    const req = permissionRequestForTool({
      toolCallId: "t1",
      toolName: "transcribe_audio",
      args: { audio: "meeting/day1.m4a" },
    } as never)!;
    expect(req.permission).toBe("media");
    expect(req.pattern).toBe("transcribe_audio");
  });
});

describe("image_edit remove_bg（抠图技能的基础）", () => {
  test("可用 action 列表包含 remove_bg / rembg_status / rembg_install", async () => {
    const tool = buildImageEditTools(ctx)[0]!;
    const result = await tool.execute(
      "t1",
      { action: "fly", input: "a.png", output: "b.png" },
      undefined,
    );
    const text = textOf(result);
    expect(text).toContain("remove_bg");
    expect(text).toContain("rembg_status");
    expect(text).toContain("rembg_install");
  });

  test("remove_bg 输出非 PNG 时拒绝（透明通道需要 PNG）", async () => {
    // 造一个真实存在的输入文件，穿过路径/存在性校验后命中格式检查
    const fs = await import("fs");
    const os = await import("os");
    const path = await import("path");
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "yanzhiti-rembg-test-"));
    const input = path.join(dir, "in.png");
    fs.writeFileSync(input, Buffer.from([0x89, 0x50, 0x4e, 0x47]));
    try {
      const localCtx = { ...ctx, workspace: dir } as ToolContext;
      const localTool = buildImageEditTools(localCtx)[0]!;
      const result = await localTool.execute(
        "t1",
        { action: "remove_bg", input: "in.png", output: "out.jpg" },
        undefined,
      );
      expect(textOf(result)).toContain("必须输出 PNG");
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });
});
