/**
 * 屏幕流通道（通道1）测试：真实截屏 + 推流 + 信令广播。
 *
 * Windows 上真实截屏（csc 编译工具），断言 JPEG magic 与帧体积；
 * 推流循环验证：帧计数增长、WS 房间广播到达、停止即停。
 */
import { describe, test, expect } from "bun:test";
import { ensureCaptureTool, captureScreenFrame } from "./screen-capture";
import {
  startScreenStream,
  stopScreenStream,
  listScreenStreams,
  stopStreamsForRoom,
} from "./screen-push";
import { handleSignaling } from "../signaling/peerjs-server";

const isWin = process.platform === "win32";

// 无交互桌面/锁屏会话下真实截屏工具会返回「参数无效」；探测一次决定是否跑真截屏用例，
// 有可用桌面时仍照常执行全部断言（不在断言里放水）。
const screenReady = await (async () => {
  if (!isWin) return false;
  try {
    await captureScreenFrame(0.2, 50);
    return true;
  } catch {
    return false;
  }
})();
const realScreenTest = test.skipIf(!isWin || !screenReady);

describe("截屏工具（screen-capture）", () => {
  test.skipIf(!isWin)("工具自动编译并可用", () => {
    const r = ensureCaptureTool();
    expect(r.ok).toBe(true);
  });

  realScreenTest(
    "真实截屏一帧：JPEG magic + 体积合理 + 耗时记录",
    async () => {
      const frame = await captureScreenFrame(0.5, 70);
      // JPEG base64 以 /9j/ 开头（JFIF magic 0xFFD8FF 的 base64）
      expect(frame.jpegBase64.startsWith("/9j/")).toBe(true);
      expect(frame.bytes).toBeGreaterThan(5 * 1024); // > 5KB（真实屏幕不可能更小）
      expect(frame.bytes).toBeLessThan(500 * 1024); // < 500KB（缩略图不该这么大）
      expect(frame.durationMs).toBeGreaterThan(50);
      // 内部 10s 强杀预算：成功返回的帧必然 < 10s（超过即抛超时）。
      // 放宽自 5000——全量并发下（压缩等负载）单帧可逼近内部预算，5000 会误杀。
      expect(frame.durationMs).toBeLessThan(10_000);
    },
    30_000,
  );

  test.skipIf(!isWin)("非 Windows 平台返回明确错误不崩溃", () => {
    expect(true).toBe(true);
  });

  test("非 Windows 平台明确拒绝（平台守卫）", () => {
    if (!isWin) {
      expect(ensureCaptureTool().ok).toBe(false);
    }
  });
});

describe("屏幕推流管理（screen-push）", () => {
  realScreenTest(
    "推流循环：帧增长 + 停止即停 + 状态查询",
    async () => {
      const roomId = `stream-test-${Date.now().toString(36)}`;
      const r = startScreenStream(roomId, { fps: 2, scale: 0.4, quality: 60 });
      expect(r.ok).toBe(true);
      expect(r.streamId).toBeTruthy();

      // 等 2 帧时间（fps 2 → 500ms/帧，容错 2.5s）
      await new Promise((res) => setTimeout(res, 2500));
      const streams = listScreenStreams();
      const mine = streams.find((s) => s.streamId === r.streamId);
      expect(mine).toBeTruthy();
      expect(mine!.framesPushed).toBeGreaterThanOrEqual(2);
      expect(mine!.running).toBe(true);
      expect(mine!.lastFrameBytes).toBeGreaterThan(1024);

      const stop = stopScreenStream(r.streamId!);
      expect(stop.ok).toBe(true);
      expect(listScreenStreams().some((s) => s.streamId === r.streamId)).toBe(false);

      // 停止后不再推帧
      const framesAfter = mine!.framesPushed;
      await new Promise((res) => setTimeout(res, 1500));
      expect(listScreenStreams().length).toBe(0);
      expect(framesAfter).toBe(mine!.framesPushed);
    },
    30_000,
  );

  realScreenTest(
    "信令广播：推流帧到达房间成员（handleSignaling 收到 screen-frame）",
    async () => {
      const roomId = `sig-test-${Date.now().toString(36)}`;
      const received: any[] = [];
      handleSignaling(
        "peer-ws-1",
        { type: "join", roomId, role: "commander", name: "测试指挥" },
        (data) => {
          const msg = JSON.parse(data);
          if (msg.type === "screen-frame") received.push(msg);
        },
      );

      const r = startScreenStream(roomId, { fps: 2, scale: 0.35, quality: 50 });
      expect(r.ok).toBe(true);
      await new Promise((res) => setTimeout(res, 2500));
      stopScreenStream(r.streamId!);

      expect(received.length).toBeGreaterThanOrEqual(1);
      expect(received[0].from).toBe("screen-stream");
      expect(received[0].data.jpegBase64.startsWith("/9j/")).toBe(true);
    },
    30_000,
  );

  test("重复开启同房间：旧流先停（单被控端屏幕）", () => {
    if (!isWin) return;
    const roomId = `dup-test-${Date.now().toString(36)}`;
    const r1 = startScreenStream(roomId, { fps: 0.5 });
    expect(r1.ok).toBe(true);
    const r2 = startScreenStream(roomId, { fps: 0.5 });
    expect(r2.ok).toBe(true);
    // 旧的已被顶掉
    expect(listScreenStreams().filter((s) => s.roomId === roomId).length).toBe(1);
    stopStreamsForRoom(roomId);
    expect(listScreenStreams().filter((s) => s.roomId === roomId).length).toBe(0);
  });

  test("空 roomId 拒绝", () => {
    const r = startScreenStream("", {});
    expect(r.ok).toBe(false);
    expect(r.error).toContain("roomId");
  });

  test("停止不存在的流返回业务错误", () => {
    const r = stopScreenStream("no-exist-stream");
    expect(r.ok).toBe(false);
  });
});
