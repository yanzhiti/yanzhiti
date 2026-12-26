/**
 * 被控端输入执行器测试。
 *
 * 关键点：**绝不真的注入**——这里替换掉 inputSink，只断言"该执行的执行了、
 * 不该执行的被拒了"，以及坐标换算、撤销后立刻停手、限流与事件校验。
 */
import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import {
  CONTROL_GRANT_TTL_MS,
  applyRemoteInput,
  controlChannelStatus,
  getRoomControlGrant,
  grantRoomControl,
  parseRemoteInput,
  resetControlChannel,
  revokeRoomControl,
  setInputRateLimitForTest,
  setInputSinkForTest,
  setScreenBoundsProviderForTest,
} from "./control-channel";
import type { InputEvent } from "../input/simulator";

const ROOM = "org:test-org:room-control";
const CONTROLLER = "commander-account";
const CONTROLLEE = "controllee-account";

let applied: InputEvent[] = [];

beforeEach(() => {
  applied = [];
  resetControlChannel();
  setInputRateLimitForTest({ capacity: 240, refillPerSecond: 120 });
  setScreenBoundsProviderForTest(async () => ({ width: 1000, height: 500 }));
  setInputSinkForTest(async (event) => {
    applied.push(event);
    return { ok: true };
  });
});

afterAll(() => {
  resetControlChannel();
  setInputSinkForTest(null);
  setScreenBoundsProviderForTest(null);
});

/** 清空注入串行队列：让上一轮的 promise 链跑完再断言。 */
async function flushQueue(): Promise<void> {
  for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 5));
}

describe("控制通道：授权门禁", () => {
  test("没有授权时一律拒绝，且不会碰输入", async () => {
    const r = await applyRemoteInput({
      roomId: ROOM,
      fromAccountId: CONTROLLER,
      raw: { type: "mouse-click", nx: 0.5, ny: 0.5, button: "left" },
    });
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.code).toBe("not_granted");
    await flushQueue();
    expect(applied.length).toBe(0);
  });

  test("授权后执行，非授权账号发来的事件被拒", async () => {
    grantRoomControl({ roomId: ROOM, controllerAccountId: CONTROLLER, controlleeAccountId: CONTROLLEE });

    const ok = await applyRemoteInput({
      roomId: ROOM,
      fromAccountId: CONTROLLER,
      raw: { type: "mouse-click", nx: 0.5, ny: 0.5, button: "left" },
    });
    expect(ok.ok).toBe(true);

    const stranger = await applyRemoteInput({
      roomId: ROOM,
      fromAccountId: "someone-else",
      raw: { type: "mouse-click", nx: 0.1, ny: 0.1, button: "left" },
    });
    expect(stranger.ok).toBe(false);
    if (!stranger.ok) expect(stranger.code).toBe("not_controller");

    await flushQueue();
    expect(applied.length).toBe(1);
    // 归一化坐标按注入的屏幕尺寸换算：0.5×1000, 0.5×500
    expect(applied[0]).toEqual({ type: "mouse-click", x: 500, y: 250, button: "left", doubleClick: false });
  });

  test("过期授权自动失效，状态查询也如实回答", async () => {
    const now = Date.now();
    grantRoomControl({
      roomId: ROOM,
      controllerAccountId: CONTROLLER,
      controlleeAccountId: CONTROLLEE,
      ttlMs: 1000,
      now: now - 5000,
    });
    expect(getRoomControlGrant(ROOM, now)).toBeNull();
    expect(controlChannelStatus(ROOM).active).toBe(false);

    const r = await applyRemoteInput({
      roomId: ROOM,
      fromAccountId: CONTROLLER,
      raw: { type: "key-type", text: "hi" },
    });
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.code).toBe("not_granted");
  });

  test("撤销后立刻停手：排队中的事件也不会落地", async () => {
    grantRoomControl({ roomId: ROOM, controllerAccountId: CONTROLLER, controlleeAccountId: CONTROLLEE });
    // 先把队列占住，再撤销，最后放行——撤销后的那条不应注入。
    let release!: () => void;
    setInputSinkForTest(
      (event) =>
        new Promise((resolve) => {
          applied.push(event);
          release = () => resolve({ ok: true });
        }),
    );

    const first = applyRemoteInput({
      roomId: ROOM,
      fromAccountId: CONTROLLER,
      raw: { type: "mouse-move", nx: 0.2, ny: 0.2 },
    });
    for (let i = 0; i < 50 && !release; i++) await new Promise((r) => setTimeout(r, 5));
    expect(typeof release).toBe("function");
    const second = applyRemoteInput({
      roomId: ROOM,
      fromAccountId: CONTROLLER,
      raw: { type: "mouse-move", nx: 0.8, ny: 0.8 },
    });
    await Promise.all([first, second]);
    revokeRoomControl(ROOM);
    release();
    await flushQueue();

    expect(applied.length).toBe(1);
  });

  test("限流：超过每秒额度后拒绝注入", async () => {
    grantRoomControl({ roomId: ROOM, controllerAccountId: CONTROLLER, controlleeAccountId: CONTROLLEE });
    setInputRateLimitForTest({ capacity: 2, refillPerSecond: 0.01 });

    const mk = () =>
      applyRemoteInput({
        roomId: ROOM,
        fromAccountId: CONTROLLER,
        raw: { type: "key-press", key: "A" },
      });
    expect((await mk()).ok).toBe(true);
    expect((await mk()).ok).toBe(true);
    const third = await mk();
    expect(third.ok).toBe(false);
    if (!third.ok) expect(third.code).toBe("too_fast");
    await flushQueue();
    expect(applied.length).toBe(2);
  });
});

describe("控制通道：事件校验与坐标", () => {
  test("坐标越界夹到屏幕内，归一化与绝对像素都接受", async () => {
    const norm = await parseRemoteInput({ type: "mouse-move", nx: 1.5, ny: -0.2 });
    expect(norm.ok).toBe(false); // 归一化越界按"缺坐标"拒绝，不做猜测

    const abs = await parseRemoteInput({ type: "mouse-move", x: 99999, y: -50 });
    expect(abs.ok).toBe(true);
    if (abs.ok) expect(abs.event).toEqual({ type: "mouse-move", x: 999, y: 0 });
  });

  test("非法类型 / 超长文本 / 未知鼠标键一律拒绝", async () => {
    expect((await parseRemoteInput({ type: "shell-exec", cmd: "rm -rf /" })).ok).toBe(false);
    expect((await parseRemoteInput({ type: "key-type", text: "x".repeat(2001) })).ok).toBe(false);
    expect((await parseRemoteInput({ type: "mouse-click", x: 1, y: 1, button: "thumb" })).ok).toBe(false);
    expect((await parseRemoteInput(null)).ok).toBe(false);
  });

  test("滚轮增量被夹住，修饰键白名单化", async () => {
    const wheel = await parseRemoteInput({ type: "mouse-scroll", x: 10, y: 10, deltaY: 9999 });
    expect(wheel.ok).toBe(true);
    if (wheel.ok && wheel.event.type === "mouse-scroll") expect(wheel.event.deltaY).toBe(50);

    const key = await parseRemoteInput({ type: "key-press", key: "Enter", modifiers: ["ctrl", "definitely-not"] });
    expect(key.ok).toBe(true);
    if (key.ok && key.event.type === "key-press") expect(key.event.modifiers).toEqual(["ctrl"]);
  });
});

describe("控制通道：授权元数据", () => {
  test("默认 TTL 为 30 分钟，状态里带账号与到期时间", () => {
    const now = Date.now();
    const grant = grantRoomControl({
      roomId: ROOM,
      controllerAccountId: CONTROLLER,
      controlleeAccountId: CONTROLLEE,
      now,
    });
    expect(grant.expiresAt - now).toBe(CONTROL_GRANT_TTL_MS);
    const status = controlChannelStatus(ROOM);
    expect(status.active).toBe(true);
    expect(status.controllerAccountId).toBe(CONTROLLER);
    expect(status.expiresAt).toBe(grant.expiresAt);
  });
});
