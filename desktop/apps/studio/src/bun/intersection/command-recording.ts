/**
 * 交汇点：指挥录制 → Work2Skill 归纳。
 *
 * 录制指挥过程（键鼠事件 + 屏幕截图 + 语音），
 * 转换为 Work2Skill 的 Recording 格式，
 * 然后走归纳 Agent → 复核 → 技能入库。
 *
 * 这使两项目的整体价值大于各自之和：
 * 指挥过程本身就是一种"人类演示"。
 */
import { createStep, createRecording } from "../work2skill/recorder/terminal-history";
import { induceSkill } from "../work2skill/induction/induce";
import { logEvent } from "../app-log";
import type { RecordingStep, Recording, SkillDraft } from "../../shared/command-types";

/** 指挥录制中的事件。 */
export type CommandRecordingEvent =
  | { type: "input"; event: { type: string; [key: string]: unknown }; timestamp: number }
  | { type: "screenshot"; dataRef: string; timestamp: number }
  | { type: "voice"; transcript: string; timestamp: number }
  | { type: "note"; text: string; timestamp: number };

/**
 * 指挥录制器。
 */
export class CommandRecorder {
  private events: CommandRecordingEvent[] = [];
  private startedAt: number;
  private sessionId: string;

  constructor(sessionId: string) {
    this.sessionId = sessionId;
    this.startedAt = Date.now();
  }

  /** 记录输入事件。 */
  recordInput(event: { type: string; [key: string]: unknown }): void {
    this.events.push({ type: "input", event, timestamp: Date.now() });
  }

  /** 记录截图。 */
  recordScreenshot(dataRef: string): void {
    this.events.push({ type: "screenshot", dataRef, timestamp: Date.now() });
  }

  /** 记录语音转写。 */
  recordVoice(transcript: string): void {
    this.events.push({ type: "voice", transcript, timestamp: Date.now() });
  }

  /** 记录手动备注。 */
  recordNote(text: string): void {
    this.events.push({ type: "note", text, timestamp: Date.now() });
  }

  /**
   * 结束录制，转换为 Work2Skill Recording。
   */
  finish(title: string): Recording {
    const steps = this.convertToSteps();
    const recordingId = `cmd-rec-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;

    logEvent({
      source: "recording",
      event: "command.recording.finished",
      message: `指挥录制结束: ${recordingId}, ${this.events.length} events → ${steps.length} steps`,
    });

    return createRecording(recordingId, title, steps, this.startedAt);
  }

  /**
   * 把指挥事件序列转换为 Work2Skill 步骤。
   *
   * 策略：按时间分组（相邻同类事件合并为一步），
   * 输入事件 → 命令，截图 → 输出证据，语音 → 备注输出。
   */
  private convertToSteps(): RecordingStep[] {
    const steps: RecordingStep[] = [];
    let currentCommands: string[] = [];
    let currentOutputs: string[] = [];
    let stepStart = this.startedAt;

    const flushStep = () => {
      if (currentCommands.length === 0 && currentOutputs.length === 0) return;
      const command = currentCommands.join("; ");
      const output = currentOutputs.join("\n");
      steps.push(createStep(command, output, stepStart, Date.now() - stepStart, 0));
      currentCommands = [];
      currentOutputs = [];
      stepStart = Date.now();
    };

    for (const evt of this.events) {
      switch (evt.type) {
        case "input":
          currentCommands.push(this.describeInputEvent(evt.event));
          break;
        case "screenshot":
          currentOutputs.push(`[截图 ${new Date(evt.timestamp).toLocaleTimeString()}]`);
          break;
        case "voice":
          currentOutputs.push(`[语音] ${evt.transcript}`);
          break;
        case "note":
          currentOutputs.push(`[备注] ${evt.text}`);
          break;
      }

      // 每 10 个事件或遇到 note 时切一步
      if (evt.type === "note" || currentCommands.length >= 10) {
        flushStep();
      }
    }
    flushStep();

    return steps;
  }

  private describeInputEvent(event: { type: string; [key: string]: unknown }): string {
    switch (event.type) {
      case "mouse-click":
        return `点击 (${event.x}, ${event.y}) ${event.button}`;
      case "mouse-move":
        return `移动到 (${event.x}, ${event.y})`;
      case "key-type":
        return `输入 "${event.text}"`;
      case "key-press":
        return `按键 ${event.key}`;
      case "mouse-scroll":
        return `滚动 (${event.deltaX}, ${event.deltaY})`;
      default:
        return event.type;
    }
  }
}

/**
 * 一站式：录制指挥会话 → 归纳技能。
 */
export async function recordAndInduce(
  recorder: CommandRecorder,
  title: string,
  model?: string,
): Promise<{ recording: Recording; draft: SkillDraft }> {
  const recording = recorder.finish(title);
  const draft = await induceSkill(recording, model);
  return { recording, draft };
}
