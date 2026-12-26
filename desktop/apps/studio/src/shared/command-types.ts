/**
 * YANZHITI04 CommandCenter + Work2Skill 的 RPC 契约类型。
 *
 * 叠加到 YANZHITIDESK05 后，这些类型独立于 05 原有的 RPC 契约，
 * 由 CommandCenter 和 Work2Skill 模块内部使用。
 */

// ── Work2Skill ──

export type RecordingStep = {
  command: string;
  output: string;
  timestamp: number;
  duration: number;
  exitCode: number | null;
};

export type Recording = {
  id: string;
  steps: RecordingStep[];
  startedAt: number;
  endedAt: number | null;
  title: string;
};

export type SkillDraft = {
  id: string;
  recordingId: string;
  content: string;
  model: string;
  createdAt: number;
  status: "pending" | "approved" | "rejected" | "edited";
  reviewNote?: string;
};

// ── CommandCenter ──

export type CommandSession = {
  id: string;
  role: "commander" | "controllee";
  roomId: string;
  controllees: ControlleeInfo[];
  permissionLevel: "view" | "control" | "voice";
  createdAt: number;
};

export type ControlleeInfo = {
  id: string;
  name: string;
  screenWidth: number;
  screenHeight: number;
  online: boolean;
  controlAuthorized: boolean;
};

export type AuditLogEntry = {
  id: number;
  ts: number;
  action: string;
  detail: string | null;
};
// ── CommandCenter: 屏幕流（通道1，真实截屏推流） ──

export type ScreenStreamInfo = {
  streamId: string;
  roomId: string;
  fps: number;
  scale: number;
  quality: number;
  framesPushed: number;
  lastFrameAt: number | null;
  lastFrameBytes: number;
  lastCaptureMs: number;
  running: boolean;
  error?: string;
};
