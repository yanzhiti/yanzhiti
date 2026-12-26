/**
 * 测试：指挥录制 → Work2Skill 归纳 交汇点。
 */
import { describe, test, expect } from "bun:test";
import { CommandRecorder } from "./command-recording";

describe("command-recording", () => {
  test("CommandRecorder: 记录输入事件并转换为步骤", () => {
    const recorder = new CommandRecorder("test-session");

    recorder.recordInput({ type: "mouse-click", x: 100, y: 200, button: "left" });
    recorder.recordInput({ type: "key-type", text: "hello world" });
    recorder.recordScreenshot("screenshot-1.png");
    recorder.recordVoice("请打开记事本");
    recorder.recordNote("这是一个测试备注");

    const recording = recorder.finish("测试指挥录制");

    expect(recording.title).toBe("测试指挥录制");
    expect(recording.steps.length).toBeGreaterThan(0);
    expect(recording.startedAt).toBeGreaterThan(0);
    expect(recording.endedAt).toBeGreaterThanOrEqual(recording.startedAt);

    // 至少有一个步骤包含操作描述
    const allCommands = recording.steps.map((s) => s.command).join(" ");
    expect(allCommands).toContain("点击");
    expect(allCommands).toContain("输入");
  });

  test("CommandRecorder: 空录制返回零步", () => {
    const recorder = new CommandRecorder("test-session-2");
    const recording = recorder.finish("空录制");
    expect(recording.steps.length).toBe(0);
  });

  test("CommandRecorder: 语音转写出现在输出中", () => {
    const recorder = new CommandRecorder("test-session-3");
    recorder.recordVoice("请检查服务器状态");
    const recording = recorder.finish("语音测试");

    const allOutputs = recording.steps.map((s) => s.output).join(" ");
    expect(allOutputs).toContain("请检查服务器状态");
  });
});
