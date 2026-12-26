/**
 * CommandCenter 通道1：屏幕推流管理器。
 *
 * 被控端开启后，后端定时真实截屏（screen-capture）并把 JPEG 帧
 * 通过信令服务器广播到房间内所有在线 peer（含指挥端多屏墙）。
 *
 * 截屏实现走 csc.exe 编译的 capture-screen.exe（旧版 PowerShell 内联
 * 命令在本机被 AMSI 拦截"此脚本包含恶意内容"，实测迁回，详见
 * screen-capture.ts 模块头）。
 *
 * 帧率实现：串行递归 setTimeout 而非 setInterval——单帧截屏 ~360ms，
 * interval 会在慢帧上堆积请求；串行循环天然背压。
 * 服务器虚拟 peer 标识 SCREEN_STREAM_PEER = "screen-stream"，
 * 前端收到该 from 的 screen-frame 即渲染"被控端真实屏幕"卡片。
 */
import { captureScreenFrame, isCaptureAvailable, ensureCaptureTool } from "./screen-capture";
import { serverBroadcastToRoom } from "../signaling/peerjs-server";
import { logEvent } from "../../app-log";

export const SCREEN_STREAM_PEER = "screen-stream";

export type ScreenStreamOptions = {
  fps?: number;
  scale?: number;
  quality?: number;
};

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

type ScreenStream = ScreenStreamInfo & {
  timer: ReturnType<typeof setTimeout> | null;
  stopped: boolean;
};

const streams = new Map<string, ScreenStream>();

/** 帧率 → 截屏间隔。上限 3fps（截屏工具实测 ~360ms/帧）。 */
function intervalFor(fps: number): number {
  const clamped = Math.min(3, Math.max(0.5, fps));
  return Math.round(1000 / clamped);
}

async function pushLoop(stream: ScreenStream): Promise<void> {
  if (stream.stopped) return;
  try {
    const frame = await captureScreenFrame(stream.scale, stream.quality);
    if (stream.stopped) return;
    stream.framesPushed++;
    stream.lastFrameAt = Date.now();
    stream.lastFrameBytes = frame.bytes;
    stream.lastCaptureMs = frame.durationMs;
    serverBroadcastToRoom(stream.roomId, {
      type: "screen-frame",
      from: SCREEN_STREAM_PEER,
      data: { jpegBase64: frame.jpegBase64, width: frame.width, height: frame.height },
    });
    stream.error = undefined;
  } catch (e) {
    stream.error = e instanceof Error ? e.message : String(e);
    logEvent({
      level: "warn",
      source: "command-center",
      event: "screen-stream.frame-failed",
      message: `推帧失败 (${stream.streamId}): ${stream.error}`,
    });
  }
  if (!stream.stopped) {
    stream.timer = setTimeout(() => pushLoop(stream), intervalFor(stream.fps));
  }
}

/**
 * 开启一路屏幕推流到房间。
 *
 * @param roomId 目标房间（信令房间号，非 RPC 会话 id）
 */
export function startScreenStream(
  roomId: string,
  opts: ScreenStreamOptions = {},
): { ok: boolean; streamId?: string; error?: string; fps?: number } {
  if (!roomId) return { ok: false, error: "roomId 不能为空" };
  const tool = ensureCaptureTool();
  if (!tool.ok) return { ok: false, error: tool.error };
  // 同房间只允许一路流（单被控端屏幕），重复开启先停旧的
  for (const [id, s] of [...streams]) {
    if (s.roomId === roomId && !s.stopped) stopScreenStream(id);
  }

  const fps = Math.min(3, Math.max(0.5, opts.fps ?? 2));
  const streamId = `stream-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  const stream: ScreenStream = {
    streamId,
    roomId,
    fps,
    scale: opts.scale ?? 0.5,
    quality: opts.quality ?? 70,
    framesPushed: 0,
    lastFrameAt: null,
    lastFrameBytes: 0,
    lastCaptureMs: 0,
    running: true,
    timer: null,
    stopped: false,
  };
  streams.set(streamId, stream);
  logEvent({
    source: "command-center",
    event: "screen-stream.started",
    message: `屏幕推流开始: ${streamId} → 房间 ${roomId} (${fps}fps, scale=${stream.scale})`,
  });
  void pushLoop(stream);
  return { ok: true, streamId, fps };
}

export function stopScreenStream(streamId: string): { ok: boolean; error?: string } {
  const stream = streams.get(streamId);
  if (!stream) return { ok: false, error: "推流不存在或已停止" };
  stream.stopped = true;
  stream.running = false;
  if (stream.timer) clearTimeout(stream.timer);
  streams.delete(streamId);
  logEvent({
    source: "command-center",
    event: "screen-stream.stopped",
    message: `屏幕推流停止: ${streamId}（共推 ${stream.framesPushed} 帧）`,
  });
  return { ok: true };
}

/** 停掉某房间的所有流（房间销毁时用）。 */
export function stopStreamsForRoom(roomId: string): void {
  for (const [id, s] of [...streams]) {
    if (s.roomId === roomId) stopScreenStream(id);
  }
}

export function listScreenStreams(): ScreenStreamInfo[] {
  return [...streams.values()].map(({ timer: _t, stopped: _s, ...info }) => info);
}

/** 能力探测（供 RPC 状态查询）。 */
export function captureAvailable(): { ok: boolean; error?: string } {
  const tool = ensureCaptureTool();
  return tool.ok ? { ok: true } : { ok: false, error: tool.error };
}

export { isCaptureAvailable };
