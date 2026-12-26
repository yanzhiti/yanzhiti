/**
 * CommandCenter: 信令服务。
 *
 * 基于 WebSocket 的简单信令服务器，用于 WebRTC P2P 连接建立。
 * 不引入 PeerJS 依赖，自实现最小信令协议：
 *   - join: 加入房间
 *   - leave: 离开房间
 *   - offer/answer/candidate: WebRTC 协商消息转发
 *   - screen-frame: 屏幕帧数据转发（MVP 可不走 WebRTC video，直接 WebSocket 推帧）
 *
 * 星型拓扑：指挥端是汇合点，所有被控端连到信令服务器。
 *
 * 本模块只做房间与转发，不做身份判定——认证与房间授权在 command-server 的 WS 入口完成，
 * 那一层通过之后消息才会到这里。
 */
import { logEvent } from "../../app-log";

/** 房间声明的归属范围：由第一个进房的人声明，之后以服务端记录为准（不信后来的 join 自报）。 */
export type RoomScope = { departmentId?: string; projectId?: string };

export type SignalingMessage = {
  type:
    | "auth"
    | "auth-ok"
    | "auth-error"
    | "join"
    | "leave"
    | "offer"
    | "answer"
    | "candidate"
    | "screen-frame"
    | "input-event"
    | "voice-audio"
    | "control-request"
    | "control-grant"
    | "control-revoke"
    | "control-error"
    | "ping"
    | "pong";
  from?: string;
  to?: string;
  roomId?: string;
  role?: "commander" | "controllee";
  name?: string;
  departmentId?: string;
  projectId?: string;
  data?: unknown;
};

type Peer = {
  id: string;
  ws: { send: (data: string) => void; readyState: number };
  roomId: string;
  role: "commander" | "controllee";
  name: string;
};

/**
 * 连接的真实状态句柄。command-server 在认证通过时把它挂到 sendFn 上（`sendFn.socket`），
 * peer 据此读到真实的连接状态；直接调 handleSignaling 的单测没有句柄，退回"始终在线"。
 */
export type PeerSocket = { send: (data: string) => void; readyState: number };

type SendFn = ((data: string) => void) & { socket?: PeerSocket };
export type { SendFn };

const rooms = new Map<string, Map<string, Peer>>(); // roomId → (peerId → Peer）
const peers = new Map<string, Peer>();
const roomScopes = new Map<string, RoomScope>(); // roomId → 首个进房者声明的归属范围

const OPEN = 1; // WebSocket.OPEN

/** 房间空了就连同它的归属声明一起清掉：下次重建时由新的首个进房者重新声明。 */
function dropRoomIfEmpty(roomId: string): void {
  const room = rooms.get(roomId);
  if (room && room.size === 0) {
    rooms.delete(roomId);
    roomScopes.delete(roomId);
  }
}

/** 记录房间的归属范围（仅在尚未声明时生效，返回服务端最终采用的值）。 */
export function declareRoomScope(roomId: string, scope: RoomScope): RoomScope {
  const existing = roomScopes.get(roomId);
  if (existing) return existing;
  roomScopes.set(roomId, { ...scope });
  return roomScopes.get(roomId)!;
}

export function getRoomScope(roomId: string): RoomScope | undefined {
  return roomScopes.get(roomId);
}

/** 处理一条信令消息。 */
export function handleSignaling(
  peerId: string,
  msg: SignalingMessage,
  sendFn: SendFn,
): void {
  switch (msg.type) {
    case "join": {
      const roomId = msg.roomId;
      const role = msg.role;
      if (!roomId || (role !== "commander" && role !== "controllee")) {
        logEvent({
          source: "signaling",
          level: "warn",
          event: "join.invalid",
          message: `无效 join 消息: roomId=${roomId ?? "?"}, role=${role ?? "?"}`,
        });
        break;
      }
      const name = msg.name || peerId;

      const oldPeer = peers.get(peerId);
      if (oldPeer && oldPeer.roomId !== roomId) {
        const oldRoom = rooms.get(oldPeer.roomId);
        if (oldRoom) oldRoom.delete(peerId);
        dropRoomIfEmpty(oldPeer.roomId);
      }

      if (!rooms.has(roomId)) rooms.set(roomId, new Map());
      const peer: Peer = {
        id: peerId,
        ws: sendFn.socket ?? { send: sendFn, readyState: OPEN },
        roomId,
        role,
        name,
      };
      rooms.get(roomId)!.set(peerId, peer);
      peers.set(peerId, peer);

      logEvent({
        source: "signaling",
        event: "peer.joined",
        message: `${name} (${role}) 加入房间 ${roomId}`,
      });

      // 通知房间内其他人
      broadcastToRoom(roomId, peerId, {
        type: "join",
        from: peerId,
        data: { name, role },
      });

      // 告诉新加入者现有成员
      const room = rooms.get(roomId)!;
      for (const [otherId, other] of room) {
        if (otherId === peerId) continue;
        sendFn(
          JSON.stringify({
            type: "join",
            from: otherId,
            data: { name: other.name, role: other.role },
          }),
        );
      }
      break;
    }

    case "leave": {
      removePeer(peerId);
      break;
    }

    case "offer":
    case "answer":
    case "candidate":
    case "screen-frame":
    case "input-event":
    case "voice-audio":
    case "control-request":
    case "control-grant":
    case "control-revoke":
    case "ping":
    case "pong": {
      // 转发给目标 peer
      if (msg.to) {
        const target = peers.get(msg.to);
        if (target && target.ws.readyState === OPEN) {
          target.ws.send(JSON.stringify({ ...msg, from: peerId }));
        }
      } else if (msg.roomId) {
        // 广播到房间内所有人（除自己）
        broadcastToRoom(msg.roomId, peerId, { ...msg, from: peerId });
      }
      break;
    }
  }
}

function broadcastToRoom(roomId: string, excludePeerId: string, msg: SignalingMessage) {
  const room = rooms.get(roomId);
  if (!room) return;
  for (const [peerId, peer] of room) {
    if (peerId === excludePeerId) continue;
    if (peer.ws.readyState === OPEN) {
      peer.ws.send(JSON.stringify(msg));
    }
  }
}

/**
 * 清空信令层的全部内存状态：停服时调用。
 *
 * 房间归属声明（roomScopes）是模块级 Map，不随 socket 关闭自动消失；
 * 服务重启后如果沿用旧作用域，新会话里合法的成员会被上一轮的部门声明挡在门外。
 */
export function resetSignalingState(): void {
  rooms.clear();
  peers.clear();
  roomScopes.clear();
}

export function removePeer(peerId: string) {
  const peer = peers.get(peerId);
  if (!peer) return;
  const room = rooms.get(peer.roomId);
  if (room) {
    room.delete(peerId);
    // 通知其他人
    broadcastToRoom(peer.roomId, peerId, { type: "leave", from: peerId });
    dropRoomIfEmpty(peer.roomId);
  }
  peers.delete(peerId);
  logEvent({
    source: "signaling",
    event: "peer.left",
    message: `${peer.name} 离开房间 ${peer.roomId}`,
  });
}

/** 查询 peer 当前所在房间（跨机信令越权校验用；未加入返回 undefined）。 */
export function getPeerRoom(peerId: string): string | undefined {
  return peers.get(peerId)?.roomId;
}

/** 获取房间内所有 peer。 */
export function getRoomPeers(roomId: string): Peer[] {
  const room = rooms.get(roomId);
  if (!room) return [];
  return [...room.values()];
}

/**
 * 服务器侧向房间广播一条消息（所有在线 peer 都收到，无排除者）。
 *
 * 供后端子系统（如屏幕推流）以服务器虚拟 peer 身份（from: "screen-stream"）
 * 向房间注入帧/事件——不需要真实 WebSocket 连接。
 */
export function serverBroadcastToRoom(roomId: string, msg: SignalingMessage): void {
  broadcastToRoom(roomId, "\u0000server", msg);
}

/** 生成房间号。 */
export function generateRoomId(): string {
  return `room-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}
