/**
 * 测试：信令服务器。
 */
import { describe, test, expect } from "bun:test";
import {
  handleSignaling,
  generateRoomId,
  getRoomPeers,
  type SignalingMessage,
} from "./peerjs-server";

describe("signaling", () => {
  test("generateRoomId: 生成房间号", () => {
    const id1 = generateRoomId();
    const id2 = generateRoomId();
    expect(id1).toMatch(/^room-/);
    expect(id2).toMatch(/^room-/);
    expect(id1).not.toBe(id2);
  });

  test("handleSignaling: join 消息注册 peer", () => {
    const roomId = "test-room-1";
    const sentMessages: string[] = [];
    const sendFn = (data: string) => sentMessages.push(data);

    handleSignaling("peer-A", { type: "join", roomId, role: "commander", name: "Alice" }, sendFn);

    const peers = getRoomPeers(roomId);
    expect(peers.length).toBe(1);
    expect(peers[0]!.name).toBe("Alice");
    expect(peers[0]!.role).toBe("commander");
  });

  test("handleSignaling: 两个 peer join 后互相收到通知", () => {
    const roomId = "test-room-2";
    const sentA: string[] = [];
    const sentB: string[] = [];

    handleSignaling("peer-1", { type: "join", roomId, role: "commander", name: "Commander" }, (d) =>
      sentA.push(d),
    );
    handleSignaling("peer-2", { type: "join", roomId, role: "controllee", name: "Worker1" }, (d) =>
      sentB.push(d),
    );

    // peer-B join 后，peer-A 应该收到通知
    expect(sentA.length).toBeGreaterThan(0);
    const notifyMsg = JSON.parse(sentA[sentA.length - 1] ?? "{}") as SignalingMessage;
    expect(notifyMsg.type).toBe("join");
    expect(notifyMsg.from).toBe("peer-2");
  });

  test("handleSignaling: offer 转发给目标 peer", () => {
    const roomId = "test-room-3";
    const sentA: string[] = [];
    const sentB: string[] = [];

    handleSignaling("peer-A", { type: "join", roomId, role: "commander", name: "A" }, (d) =>
      sentA.push(d),
    );
    handleSignaling("peer-B", { type: "join", roomId, role: "controllee", name: "B" }, (d) =>
      sentB.push(d),
    );

    // A 发 offer 给 B
    sentB.length = 0;
    handleSignaling("peer-A", { type: "offer", to: "peer-B", data: { sdp: "test-sdp" } }, (d) =>
      sentA.push(d),
    );

    expect(sentB.length).toBe(1);
    const offer = JSON.parse(sentB[0] ?? "{}") as SignalingMessage;
    expect(offer.type).toBe("offer");
    expect(offer.from).toBe("peer-A");
  });
});
