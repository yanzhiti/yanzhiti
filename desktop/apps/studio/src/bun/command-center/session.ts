/**
 * CommandCenter: 指挥会话管理。
 *
 * 创建/加入/退出指挥会话，被控端列表维护。
 */
import { db } from "../db";
import { commandSessions, controlleeInfo } from "../db/schema";
import { eq } from "drizzle-orm";
import { logEvent } from "../app-log";
import { generateRoomId } from "./signaling/peerjs-server";
import type { CommandSession, ControlleeInfo } from "../../shared/command-types";

/**
 * 创建指挥会话。
 */
export function createCommandSession(roomName?: string): CommandSession {
  const id = `cmd-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  const roomId = generateRoomId();

  db.insert(commandSessions)
    .values({
      id,
      roomId,
      role: "commander",
      name: roomName ?? `指挥会话 ${new Date().toLocaleString()}`,
      permissionLevel: "view",
    })
    .run();

  logEvent({
    source: "command-center",
    event: "session.created",
    message: `创建指挥会话: ${id}, room=${roomId}`,
  });

  return {
    id,
    role: "commander",
    roomId,
    controllees: [],
    permissionLevel: "view",
    createdAt: Date.now(),
  };
}

/**
 * 加入指挥会话（作为被控端）。
 */
export function joinCommandSession(
  roomId: string,
  role: "commander" | "controllee",
  name?: string,
): { ok: boolean; session?: CommandSession; error?: string } {
  const id = `peer-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;

  db.insert(commandSessions)
    .values({
      id,
      roomId,
      role,
      name: name ?? id,
      permissionLevel: "view",
    })
    .run();

  logEvent({
    source: "command-center",
    event: "session.joined",
    message: `${name ?? id} (${role}) 加入会话 room=${roomId}`,
  });

  // 查询房间内现有成员
  const controllees = getControlleesByRoomId(roomId);

  return {
    ok: true,
    session: {
      id,
      role,
      roomId,
      controllees,
      permissionLevel: "view",
      createdAt: Date.now(),
    },
  };
}

/**
 * 按 id 取会话原始行（控制授权要用它拿 roomId；不存在返回 undefined）。
 */
export function getCommandSessionRow(sessionId: string) {
  if (!sessionId) return undefined;
  return db.select().from(commandSessions).where(eq(commandSessions.id, sessionId)).get();
}

/**
 * 离开会话。
 */
export function leaveCommandSession(sessionId: string): { ok: boolean; error?: string } {
  const row = db.select().from(commandSessions).where(eq(commandSessions.id, sessionId)).get();
  if (!row) return { ok: false, error: "会话不存在" };

  db.update(commandSessions)
    .set({ endedAt: Date.now() })
    .where(eq(commandSessions.id, sessionId))
    .run();

  logEvent({
    source: "command-center",
    event: "session.left",
    message: `离开会话: ${sessionId}`,
  });

  return { ok: true };
}

/**
 * 列出所有活跃会话。
 */
export function listCommandSessions(): CommandSession[] {
  const rows = db
    .select()
    .from(commandSessions)
    .all()
    .filter((r) => r.endedAt === null);

  return rows.map((r) => ({
    id: r.id,
    role: r.role as "commander" | "controllee",
    roomId: r.roomId,
    controllees: getControlleesBySessionId(r.id),
    permissionLevel: r.permissionLevel as "view" | "control" | "voice",
    createdAt: r.createdAt ?? Date.now(),
  }));
}

/**
 * 注册被控端信息。
 */
export function registerControllee(
  sessionId: string,
  name: string,
  screenWidth = 1920,
  screenHeight = 1080,
): ControlleeInfo {
  const id = `ctrl-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  db.insert(controlleeInfo)
    .values({
      id,
      sessionId,
      name,
      screenWidth,
      screenHeight,
      online: 1,
      controlAuthorized: 0,
    })
    .run();

  return {
    id,
    name,
    screenWidth,
    screenHeight,
    online: true,
    controlAuthorized: false,
  };
}

function getControlleesBySessionId(sessionId: string): ControlleeInfo[] {
  return db
    .select()
    .from(controlleeInfo)
    .where(eq(controlleeInfo.sessionId, sessionId))
    .all()
    .map((r) => ({
      id: r.id,
      name: r.name,
      screenWidth: r.screenWidth,
      screenHeight: r.screenHeight,
      online: r.online === 1,
      controlAuthorized: r.controlAuthorized === 1,
    }));
}

function getControlleesByRoomId(roomId: string): ControlleeInfo[] {
  // 找到该 room 的所有 session，再找各自的 controllee
  const sessions = db
    .select()
    .from(commandSessions)
    .where(eq(commandSessions.roomId, roomId))
    .all();

  const result: ControlleeInfo[] = [];
  for (const s of sessions) {
    result.push(...getControlleesBySessionId(s.id));
  }
  return result;
}
