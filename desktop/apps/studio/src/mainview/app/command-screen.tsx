/**
 * 多屏指挥中心页（移植自 YANZHITI04 web 前端）。
 *
 * 两个页签：
 *   - 指挥中心：房间（多屏墙 + 真实屏幕共享 + 远程控制三道闸 + 审计日志）
 *   - Work2Skill 技能工坊：真实命令录制 → AI 归纳 → 人工复核入库
 *
 * 数据通道：直连 command-server（127.0.0.1:19784，HTTP+WS，后端已开 CORS）。
 * 文案为中文直写（04 原样，通俗说明降低使用门槛）；i18n 化另行跟进。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type * as React from "react";

import { Card, CardContent, CardHeader, CardTitle } from "@ui/card";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Badge } from "@ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@ui/tabs";
import { cn } from "@/mainview/lib/utils";

import {
  commandRpc as rpc,
  getCommandServerConfig,
  mainCommandRpc,
  refreshCommandServerConfig,
  SignalingClient,
  SCREEN_STREAM_PEER,
  type SignalingMessage,
} from "@lib/command-client";
import { useT } from "@stores/ui-lang";

import { keyInputPayload } from "./command-keys";

// ---------------------------------------------------------------------------
// 类型（与 shared/command-types 对齐的最小面）
// ---------------------------------------------------------------------------

type RecordingStep = {
  command: string;
  output: string;
  timestamp: number;
  duration: number;
  exitCode: number | null;
};

type Recording = {
  id: string;
  steps: RecordingStep[];
  startedAt: number;
  endedAt: number | null;
  title: string;
};

type SkillDraft = {
  id: string;
  recordingId: string;
  content: string;
  model: string;
  createdAt: number;
  status: "pending" | "approved" | "rejected" | "edited";
};

type CommandSession = {
  id: string;
  role: "commander" | "controllee";
  roomId: string;
  createdAt: number;
};

type AuditLogEntry = { id: number; ts: number; action: string; detail: string | null };

type ScreenStreamInfo = {
  streamId: string;
  roomId: string;
  fps: number;
  framesPushed: number;
  lastFrameBytes: number;
  lastCaptureMs: number;
  running: boolean;
  error?: string;
};

type RoomMember = {
  peerId: string;
  name: string;
  role: "commander" | "controllee";
  lastFrame?: string;
  lastFrameAt?: number;
};

// ---------------------------------------------------------------------------
// 指挥中心面板
// ---------------------------------------------------------------------------

function CommandCenterPanel({ signaling }: { signaling: SignalingClient }) {
  const t = useT();
  const [_sessions, setSessions] = useState<CommandSession[]>([]);
  const [roomName, setRoomName] = useState("");
  const [joinRoomId, setJoinRoomId] = useState("");
  const [activeRoom, setActiveRoom] = useState<string | null>(null);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [members, setMembers] = useState<RoomMember[]>([]);
  const [auditLog, setAuditLog] = useState<AuditLogEntry[]>([]);
  const [toast, setToast] = useState("");

  // 控制通道状态：谁被授权控制这个房间、谁是本机（闸2 状态栏 + 是否允许投递输入）。
  const [control, setControl] = useState<{
    active: boolean;
    controllerAccountId?: string;
    controlleeAccountId?: string;
    pending?: { controllerAccountId: string; expiresAt: number } | null;
  }>({ active: false });
  const me = useMemo(() => {
    const cfg = getCommandServerConfig();
    return cfg?.identity?.accountId || cfg?.localAccountId || "";
  }, []);
  const iAmController = control.active && Boolean(me) && control.controllerAccountId === me;
  const iAmControlled = control.active && Boolean(me) && control.controlleeAccountId === me;

  // 我在指挥端控别人：摘掉原生 Edit 菜单的 ⌘C/⌘V 加速键 —— macOS 原生菜单
  // accelerator 优先于 webview keydown，加速键在位时按键被菜单吃掉，转发就断了
  //（远控里按 ⌘C 变成往被控端敲了个 c）。菜单项本身保留，退出控制时恢复。
  const editingShortcutsRef = useRef(true);
  useEffect(() => {
    const enabled = !iAmController;
    if (editingShortcutsRef.current === enabled) return;
    editingShortcutsRef.current = enabled;
    void mainCommandRpc("setEditingShortcutsEnabled", { enabled });
    return () => {
      if (!editingShortcutsRef.current) {
        editingShortcutsRef.current = true;
        void mainCommandRpc("setEditingShortcutsEnabled", { enabled: true });
      }
    };
  }, [iAmController]);
  const isRemote = Boolean(getCommandServerConfig()?.remote);
  const [tlsServing, setTlsServing] = useState(() => Boolean(getCommandServerConfig()?.tls));

  const handleToggleTls = async () => {
    const r = await mainCommandRpc<{
      ok: boolean;
      error?: string;
      fingerprint?: string;
      tls?: boolean;
    }>("setCommandServerTls", { enabled: !tlsServing });
    if (r?.ok) {
      setTlsServing(Boolean(r.tls));
      // 服务被重启、scheme 可能变了：必须重拉配置，否则后续请求还指着旧的 http 地址。
      await refreshCommandServerConfig();
      signaling.reconnect();
      flash(
        r.tls
          ? t("command.screen.tls.enabled", { fingerprint: String(r.fingerprint ?? "") })
          : t("command.screen.tls.disabled"),
      );
    } else {
      flash(t("command.screen.tls.failed", { error: String(r?.error ?? "") }));
    }
  };

  const handleTrustRemoteCert = async () => {
    const r = await mainCommandRpc<{ ok: boolean; error?: string; fingerprint?: string }>(
      "trustRemoteCommandCert",
    );
    flash(
      r?.ok
        ? t("command.screen.tls.trusted", { fingerprint: String(r.fingerprint ?? "") })
        : t("command.screen.tls.failed", { error: String(r?.error ?? "") }),
    );
    if (r?.ok) {
      await refreshCommandServerConfig();
      signaling.reconnect();
    }
  };

  // 真实屏幕共享状态
  const [screenStreamId, setScreenStreamId] = useState<string | null>(null);
  const [shareStats, setShareStats] = useState<string>("");

  const flash = useCallback((text: string) => {
    setToast(text);
    setTimeout(() => setToast(""), 3000);
  }, []);

  const refreshSessions = useCallback(async () => {
    const r = await rpc("listCommandSessions");
    if (r.ok && r.sessions) setSessions(r.sessions);
  }, []);

  useEffect(() => {
    refreshSessions();
  }, [refreshSessions]);

  // 信令消息：成员加入/离开 + 屏幕帧（含服务器推流虚拟 peer）
  useEffect(() => {
    const off = signaling.onMessage((msg: SignalingMessage) => {
      if (msg.type === "join" && msg.from) {
        const from = msg.from;
        const d = (msg.data ?? {}) as { name?: string; role?: "commander" | "controllee" };
        setMembers((prev) => {
          if (prev.some((m) => m.peerId === from)) return prev;
          return [...prev, { peerId: from, name: d.name ?? from, role: d.role ?? "controllee" }];
        });
      }
      if (msg.type === "leave" && msg.from) {
        const from = msg.from;
        setMembers((prev) => prev.filter((m) => m.peerId !== from));
      }
      // join 发生在信令认证之前时，房间名是认证后才补上组织前缀的：以实际加入的为准。
      if (msg.type === "ping" && (msg.data as { local?: boolean; event?: string } | undefined)?.event === "room.scoped") {
        setActiveRoom((msg.data as { roomId: string }).roomId);
      }
      // 服务端拒绝：握手失败（令牌无效 / 被吊销）或房间拒绝（不在组织 / 归属不符）。
      // 连接可能还在，界面必须把房间状态退回去，否则显示"已在房间里"却收不到任何消息。
      if (msg.type === "auth-error") {
        const d = (msg.data ?? {}) as { error?: string; code?: string };
        flash(String(d.error ?? t("command.screen.common.failed", { error: "" })));
        setActiveRoom(null);
        setMembers([]);
      }
      // 输入被被控端拒绝（未授权 / 已撤销 / 太频繁 / 事件不合法）：必须让操作者看到，而不是静默没反应。
      if (msg.type === "control-error") {
        const d = (msg.data ?? {}) as { error?: string; code?: string };
        flash(t("command.screen.control.inputDenied", { error: String(d.error ?? d.code ?? "") }));
      }
      if (msg.type === "screen-frame" && msg.from) {        const from = msg.from;
        const d = (msg.data ?? {}) as { jpegBase64?: string };
        if (d.jpegBase64) {
          const frame = d.jpegBase64;
          setMembers((prev) => {
            if (!prev.some((m) => m.peerId === from)) {
              return [
                ...prev,
                {
                  peerId: from,
                  name: from === SCREEN_STREAM_PEER ? t("command.screen.peer.screenStream") : from,
                  role: "controllee",
                  lastFrame: frame,
                  lastFrameAt: Date.now(),
                },
              ];
            }
            return prev.map((m) =>
              m.peerId === from ? { ...m, lastFrame: frame, lastFrameAt: Date.now() } : m,
            );
          });
        }
      }
    });
    return off;
  }, [signaling, t, flash]);

  const stopSharing = useCallback(async () => {
    setScreenStreamId((current) => {
      if (current) void rpc("stopScreenStream", { streamId: current });
      return null;
    });
    setShareStats("");
  }, []);

  const handleShareScreen = async () => {
    if (!activeRoom) return flash(t("command.screen.room.needJoinFirst"));
    const r = await rpc("startScreenStream", {
      roomId: activeRoom,
      fps: 2,
      scale: 0.5,
      quality: 70,
    });
    if (r.ok && r.streamId) {
      setScreenStreamId(r.streamId);
      flash(t("command.screen.share.started", { fps: String(r.fps) }));
    } else {
      flash(t("command.screen.share.failed", { error: String(r.error) }));
    }
  };

  // 共享中每 3 秒刷新推流统计
  useEffect(() => {
    if (!screenStreamId) return;
    const timer = setInterval(async () => {
      const st = await rpc("getScreenStreamStatus");
      const mine: ScreenStreamInfo | undefined = st.streams?.find(
        (s: ScreenStreamInfo) => s.streamId === screenStreamId,
      );
      if (!mine) {
        setScreenStreamId(null);
        setShareStats("");
        return;
      }
      setShareStats(
        t("command.screen.share.stats", {
          frames: String(mine.framesPushed),
          kb: String(Math.round(mine.lastFrameBytes / 1024)),
          ms: String(mine.lastCaptureMs),
        }),
      );
    }, 3000);
    return () => clearInterval(timer);
  }, [screenStreamId, t]);

  const enterRoom = useCallback(
    (roomId: string, sessionId: string | null) => {
      if (!roomId) return;
      setActiveSessionId(sessionId);
      setMembers([]);
      // 以 join 实际加入的房间名为准（跨机时带 org:<orgId>: 前缀）：
      // 屏幕推流、成员列表都用同一个字符串，否则帧会广播到另一个房间。
      const joined = signaling.join(roomId, "commander", "desk05-commander") || roomId;
      setActiveRoom(joined);
      flash(t("command.screen.room.joined", { roomId: joined }));
    },
    [signaling, flash, t],
  );

  const handleCreate = async () => {
    const r = await rpc("createCommandSession", { roomName: roomName || undefined });
    if (r.ok && r.session) {
      await refreshSessions();
      enterRoom(r.session.roomId, r.session.id);
      setRoomName("");
    } else flash(t("command.screen.room.createFailed", { error: String(r.error) }));
  };

  const handleJoin = async () => {
    if (!joinRoomId) return flash(t("command.screen.room.needRoomId"));
    const r = await rpc("joinCommandSession", {
      roomId: joinRoomId,
      role: "commander",
      name: "desk05-commander",
    });
    if (r.ok && r.session) {
      await refreshSessions();
      enterRoom(r.session.roomId, r.session.id);
    } else flash(t("command.screen.room.joinFailed", { error: String(r.error) }));
  };

  const handleLeave = async () => {
    if (screenStreamId) await stopSharing();
    if (activeSessionId) await rpc("leaveCommandSession", { sessionId: activeSessionId });
    signaling.leaveRoom();
    setActiveRoom(null);
    setActiveSessionId(null);
    setMembers([]);
    setAuditLog([]);
    await refreshSessions();
    flash(t("command.screen.room.left"));
  };

  const handleRequestControl = async (member: RoomMember) => {
    if (!activeSessionId) return flash(t("command.screen.session.needFirst"));
    const r = await rpc("requestControl", {
      sessionId: activeSessionId,
      controlleeId: member.peerId,
    });
    flash(
      r.ok
        ? t("command.screen.control.requestSent", { name: member.name })
        : t("command.screen.common.failed", { error: String(r.error) }),
    );
  };

  // 控制授权状态：每 3 秒对一次（远端靠 HTTP RPC，本机就是本地 RPC）。
  useEffect(() => {
    if (!activeSessionId) {
      setControl({ active: false });
      return;
    }
    let cancelled = false;
    const tick = async () => {
      const r = await rpc("getControlChannelStatus", { sessionId: activeSessionId });
      if (cancelled) return;
      setControl(
        r?.ok
          ? {
              active: Boolean(r.status?.active),
              ...r.status,
              pending: r.pending ?? null,
            }
          : { active: false, pending: null },
      );
    };
    void tick();
    const timer = setInterval(tick, 3000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [activeSessionId]);

  const handleGrantControl = async () => {
    if (!activeSessionId) return flash(t("command.screen.session.needFirst"));
    const r = await rpc("grantControl", { sessionId: activeSessionId });
    flash(
      r.ok
        ? t("command.screen.control.granted")
        : t("command.screen.control.grantFailed", { error: String(r.error) }),
    );
  };

  const handleRevokeControl = async () => {
    if (!activeSessionId) return flash(t("command.screen.session.needFirst"));
    const r = await rpc("revokeControl", { sessionId: activeSessionId });
    flash(
      r.ok
        ? t("command.screen.control.revoked")
        : t("command.screen.common.failed", { error: String(r.error) }),
    );
  };

  const handleAudit = async () => {
    if (!activeSessionId) return flash(t("command.screen.session.needFirst"));
    const r = await rpc("getControlAuditLog", { sessionId: activeSessionId, limit: 20 });
    if (r.ok && r.logs) setAuditLog(r.logs);
  };

  // ── 指挥端投递输入 ───────────────────────────────────────────────
  // 坐标走归一化（0..1）：指挥端不需要知道被控端的真实分辨率，换算在被控端执行器里做。
  const lastMoveAt = useRef(0);
  const sendInput = useCallback(
    (data: Record<string, unknown>) => {
      // 输入事件绝不排队：断线期间缓存的点击会在重连后按旧坐标重新落下去，
      // 那可能点开完全不同的按钮。没连上就干脆不投。
      if (!signaling.isOpen()) return;
      signaling.send({ type: "input-event", data });
    },
    [signaling],
  );
  const normPoint = (el: HTMLElement, clientX: number, clientY: number) => {
    const rect = el.getBoundingClientRect();
    const clamp = (v: number) => Math.min(1, Math.max(0, v));
    return {
      nx: clamp(rect.width ? (clientX - rect.left) / rect.width : 0),
      ny: clamp(rect.height ? (clientY - rect.top) / rect.height : 0),
    };
  };
  const inputHandlers = (enabled: boolean) => {
    if (!enabled) return {};
    return {
      tabIndex: 0,
      onMouseMove: (e: React.MouseEvent<HTMLElement>) => {
        const now = Date.now();
        // 60fps 全发会被限流：33ms 采样足够顺滑，也留足余量给点击/滚轮。
        if (now - lastMoveAt.current < 33) return;
        lastMoveAt.current = now;
        sendInput({ type: "mouse-move", ...normPoint(e.currentTarget, e.clientX, e.clientY) });
      },
      onMouseDown: (e: React.MouseEvent<HTMLElement>) => {
        e.preventDefault();
        e.currentTarget.focus();
        sendInput({
          type: "mouse-click",
          ...normPoint(e.currentTarget, e.clientX, e.clientY),
          button: e.button === 2 ? "right" : e.button === 1 ? "middle" : "left",
        });
      },
      onContextMenu: (e: React.MouseEvent<HTMLElement>) => e.preventDefault(),
      onWheel: (e: React.WheelEvent<HTMLElement>) => {
        sendInput({
          type: "mouse-scroll",
          ...normPoint(e.currentTarget, e.clientX, e.clientY),
          deltaY: e.deltaY < 0 ? 1 : -1,
        });
      },
      onKeyDown: (e: React.KeyboardEvent<HTMLElement>) => {
        // 事件归一在 command-keys.ts：Ctrl/Cmd/Alt + 单字符必须整组转发成
        // key-press，不能按文本键入（那会丢修饰键，远端的 ⌘C 变成敲 c）。
        sendInput(keyInputPayload(e));
      },
    };
  };

  const handleCommandRecording = async () => {
    if (!activeSessionId) return flash(t("command.screen.session.needFirst"));
    const r = await rpc("recordCommandSession", { sessionId: activeSessionId });
    flash(
      r.ok
        ? t("command.screen.recording.started", { id: String(r.recordingId) })
        : t("command.screen.common.failed", { error: String(r.error) }),
    );
  };

  return (
    <div className="flex flex-col gap-4">
      {toast && (
        <div className="rounded-lg border border-border bg-muted/50 px-4 py-2 text-sm text-primary">
          {toast}
        </div>
      )}

      {/* 有待批准的控制请求：被控端要看到是谁在请求，而不是盲目点"批准" */}
      {control.pending && !iAmController && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-500/60 bg-amber-500/10 px-4 py-2 text-sm">
          <span>
            {t("command.screen.control.pending", {
              name: control.pending.controllerAccountId || "?",
            })}
          </span>
          <Button size="xs" onClick={handleGrantControl}>
            {t("command.screen.control.grant")}
          </Button>
        </div>
      )}

      {/* 闸2：被控期间常驻红色状态栏，不看页面也知道本机正被人操作 */}
      {iAmControlled && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-destructive bg-destructive/10 px-4 py-2 text-sm text-destructive">
          <span>{t("command.screen.control.banner", { name: control.controllerAccountId ?? "" })}</span>
          <Button variant="destructive" size="xs" onClick={handleRevokeControl}>
            {t("command.screen.control.revoke")}
          </Button>
        </div>
      )}
      {iAmController && (
        <div className="rounded-lg border border-border bg-muted/50 px-4 py-2 text-sm text-primary">
          {t("command.screen.control.youControl")}
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t("command.screen.session.title")}</CardTitle>
          <p className="text-xs text-muted-foreground">{t("command.screen.session.subtitle")}</p>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center gap-2">
          <Input
            inputSize="sm"
            className="w-56"
            placeholder={t("command.screen.room.namePlaceholder")}
            value={roomName}
            onChange={(e) => setRoomName(e.target.value)}
          />
          <Button size="sm" onClick={handleCreate}>{t("command.screen.room.create")}</Button>
          <span className="mx-1 text-muted-foreground">|</span>
          <Input
            inputSize="sm"
            className="w-52"
            placeholder={t("command.screen.room.idPlaceholder")}
            value={joinRoomId}
            onChange={(e) => setJoinRoomId(e.target.value)}
          />
          <Button variant="outline" size="sm" onClick={handleJoin}>
            {t("command.screen.room.join")}
          </Button>
        </CardContent>
      </Card>

      {activeRoom && (
        <Card>
          <CardHeader className="flex-row items-center justify-between space-y-0">
            <div>
              <CardTitle className="text-base">
                {t("command.screen.wall.title", { roomId: activeRoom })}
              </CardTitle>
              <p className="text-xs text-muted-foreground">{t("command.screen.wall.subtitle")}</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {screenStreamId ? (
                <>
                  <Badge>
                    {t("command.screen.share.sharingBadge")} {shareStats}
                  </Badge>
                  <Button variant="destructive" size="sm" onClick={stopSharing}>
                    {t("command.screen.share.stop")}
                  </Button>
                </>
              ) : (
                <Button size="sm" onClick={handleShareScreen}>
                  {t("command.screen.share.start")}
                </Button>
              )}
              <Button variant="outline" size="sm" onClick={handleCommandRecording}>
                {t("command.screen.recording.recordCommand")}
              </Button>
              {!isRemote ? (
                <Button variant="outline" size="sm" onClick={handleToggleTls}>
                  {tlsServing ? t("command.screen.tls.disable") : t("command.screen.tls.enable")}
                </Button>
              ) : (
                <Button variant="outline" size="sm" onClick={handleTrustRemoteCert}>
                  {t("command.screen.tls.trustRemote")}
                </Button>
              )}
              <Button variant="destructive" size="sm" onClick={handleLeave}>
                {t("command.screen.room.leave")}
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
              {members.length === 0 && (
                <p className="col-span-full py-6 text-center text-xs text-muted-foreground">
                  {t("command.screen.wall.emptyMembers")}
                </p>
              )}
              {members.map((m) => (
                <div key={m.peerId} className="overflow-hidden rounded-lg border border-border">
                  <div
                    className={cn(
                      "flex h-32 items-center justify-center bg-muted",
                      iAmController && "cursor-crosshair ring-2 ring-primary/40",
                    )}
                    title={iAmController ? t("command.screen.control.youControl") : undefined}
                    {...inputHandlers(iAmController && Boolean(m.lastFrame))}
                  >
                    {m.lastFrame ? (
                      <img
                        src={`data:image/jpeg;base64,${m.lastFrame}`}
                        alt={m.name}
                        className="h-full w-full object-cover"
                      />
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        {t("command.screen.wall.waitingFrame")}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center justify-between px-3 py-2">
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium">{m.name}</div>
                      <div className="text-xs text-muted-foreground">
                        {m.role === "commander"
                          ? t("command.screen.role.commander")
                          : t("command.screen.role.controllee")}
                        {m.lastFrameAt
                          ? t("command.screen.wall.frameAt", {
                              time: new Date(m.lastFrameAt).toLocaleTimeString(),
                            })
                          : ""}
                      </div>
                    </div>
                    {m.peerId !== SCREEN_STREAM_PEER && (
                      <Button variant="outline" size="xs" onClick={() => handleRequestControl(m)}>
                        {t("command.screen.control.request")}
                      </Button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t("command.screen.control.title")}</CardTitle>
          <p className="text-xs text-muted-foreground">{t("command.screen.control.subtitle")}</p>
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" onClick={handleGrantControl}>
              {t("command.screen.control.grant")}
            </Button>
            <Button variant="destructive" size="sm" onClick={handleRevokeControl}>
              {t("command.screen.control.revoke")}
            </Button>
            <Button variant="outline" size="sm" onClick={handleAudit}>
              {t("command.screen.control.audit")}
            </Button>
          </div>
          {auditLog.length > 0 && (
            <div className="max-h-40 overflow-auto rounded-lg bg-muted/50 p-2 font-mono text-xs text-muted-foreground">
              {auditLog.map((l) => (
                <div key={l.id}>
                  {new Date(l.ts).toLocaleTimeString()} [{l.action}] {l.detail ?? ""}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Work2Skill 面板
// ---------------------------------------------------------------------------

function Work2SkillPanel() {
  const t = useT();
  const [title, setTitle] = useState("");
  const [recordingId, setRecordingId] = useState<string | null>(null);
  const [liveSteps, setLiveSteps] = useState<RecordingStep[]>([]);
  const [command, setCommand] = useState("");
  const [running, setRunning] = useState(false);
  const [recordings, setRecordings] = useState<Recording[]>([]);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<SkillDraft[]>([]);
  const [inducing, setInducing] = useState(false);
  const [skillName, setSkillName] = useState("");
  const [toast, setToast] = useState("");

  const flash = useCallback((text: string) => {
    setToast(text);
    setTimeout(() => setToast(""), 4000);
  }, []);

  const refresh = useCallback(async () => {
    const [recs, drs] = await Promise.all([rpc("listRecordings"), rpc("listPendingDrafts")]);
    if (recs.ok && recs.recordings) setRecordings(recs.recordings);
    if (drs.ok && drs.drafts) setDrafts(drs.drafts);
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    if (!recordingId) return;
    const timer = setInterval(async () => {
      const r = await rpc("getLiveSteps", { recordingId });
      if (r.ok && r.steps) setLiveSteps(r.steps);
    }, 2000);
    return () => clearInterval(timer);
  }, [recordingId]);

  const handleStart = async () => {
    const r = await rpc("startRecording", { title: title || undefined });
    if (r.ok && r.recordingId) {
      setRecordingId(r.recordingId);
      setLiveSteps([]);
      flash(t("command.screen.draft.recordingStarted"));
    } else flash(t("command.screen.common.failed", { error: String(r.error) }));
  };

  const handleRun = async () => {
    if (!recordingId || !command.trim()) return;
    setRunning(true);
    try {
      const r = await rpc("executeRecordingStep", { recordingId, command });
      if (r.ok && r.step) {
        setLiveSteps(r.steps ?? []);
        setCommand("");
        flash(
          t("command.screen.draft.stepDone", {
            exitCode: String(r.step.exitCode ?? "?"),
            ms: String(r.step.duration),
          }),
        );
      } else flash(t("command.screen.draft.execFailed", { error: String(r.error) }));
    } finally {
      setRunning(false);
    }
  };

  const handleStop = async () => {
    if (!recordingId) return;
    const r = await rpc("stopRecording", { recordingId });
    if (r.ok) {
      flash(t("command.screen.draft.recordingComplete", { steps: String(r.steps?.length ?? 0) }));
      setRecordingId(null);
      setLiveSteps([]);
      setTitle("");
      await refresh();
    } else flash(t("command.screen.common.failed", { error: String(r.error) }));
  };

  const handleInduce = async (id: string) => {
    setInducing(true);
    try {
      const r = await rpc("induceSkill", { recordingId: id });
      if (r.ok && r.draft) {
        flash(t("command.screen.draft.induceDone"));
        await refresh();
      } else {
        flash(
          t("command.screen.draft.induceUnavailable", {
            error: String(r.error ?? t("command.screen.draft.unknownError")),
          }),
        );
      }
    } finally {
      setInducing(false);
    }
  };

  const handleApprove = async (d: SkillDraft) => {
    const r = await rpc("approveDraft", {
      draftId: d.id,
      skillName: skillName || `skill-${d.id.slice(0, 8)}`,
    });
    if (r.ok) {
      flash(
        r.skillId
          ? t("command.screen.draft.approvedWithId", { id: String(r.skillId) })
          : t("command.screen.draft.approved"),
      );
      await refresh();
    } else flash(t("command.screen.common.failed", { error: String(r.error) }));
  };

  const handleReject = async (d: SkillDraft) => {
    const r = await rpc("rejectDraft", {
      draftId: d.id,
      note: t("command.screen.draft.rejectNote"),
    });
    if (r.ok) {
      flash(t("command.screen.draft.rejected"));
      await refresh();
    } else flash(t("command.screen.common.failed", { error: String(r.error) }));
  };

  return (
    <div className="flex flex-col gap-4">
      {toast && (
        <div className="rounded-lg border border-border bg-muted/50 px-4 py-2 text-sm text-primary">
          {toast}
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t("command.screen.draft.terminalTitle")}</CardTitle>
          <p className="text-xs text-muted-foreground">
            {t("command.screen.draft.terminalSubtitle")}
          </p>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {recordingId ? (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge className="bg-destructive/10 text-destructive">
                  {t("command.screen.draft.recordingBadge")} {recordingId}
                </Badge>
                <Button variant="destructive" size="sm" onClick={handleStop}>
                  {t("command.screen.draft.stopAndSave")}
                </Button>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  inputSize="sm"
                  className="min-w-72 flex-1 font-mono"
                  placeholder={t("command.screen.draft.commandPlaceholder")}
                  value={command}
                  onChange={(e) => setCommand(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") handleRun();
                  }}
                  disabled={running}
                />
                <Button size="sm" onClick={handleRun} disabled={running || !command.trim()}>
                  {running
                    ? t("command.screen.draft.executing")
                    : t("command.screen.draft.runAndRecord")}
                </Button>
              </div>
              <div className="max-h-56 overflow-auto rounded-lg bg-zinc-900 p-3 font-mono text-xs text-zinc-100">
                {liveSteps.length === 0 && (
                  <p className="text-zinc-400">{t("command.screen.draft.noSteps")}</p>
                )}
                {liveSteps.map((s, i) => (
                  <div key={i} className="mb-2">
                    <div className={s.exitCode === 0 ? "text-success-strong" : "text-error-strong"}>
                      $ {s.command}{" "}
                      <span className="text-zinc-500">
                        ({s.duration}ms, exit={s.exitCode ?? "?"})
                      </span>
                    </div>
                    {s.output && (
                      <pre className="whitespace-pre-wrap text-zinc-300">
                        {s.output.slice(0, 800)}
                      </pre>
                    )}
                  </div>
                ))}
              </div>
            </>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <Input
                inputSize="sm"
                className="w-56"
                placeholder={t("command.screen.draft.titlePlaceholder")}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
              <Button size="sm" onClick={handleStart}>{t("command.screen.draft.start")}</Button>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle className="text-base">{t("command.screen.draft.historyTitle")}</CardTitle>
            <p className="text-xs text-muted-foreground">
              {t("command.screen.draft.historySubtitle")}
            </p>
          </div>
          <Button variant="outline" size="xs" onClick={refresh}>
            {t("command.screen.draft.refresh")}
          </Button>
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          {recordings.length === 0 && (
            <p className="py-4 text-center text-xs text-muted-foreground">
              {t("command.screen.draft.noRecordings")}
            </p>
          )}
          {recordings.map((r) => (
            <div key={r.id} className="rounded-lg border border-border">
              <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium">{r.title}</div>
                  <div className="text-xs text-muted-foreground">
                    {t("command.screen.draft.recordingMeta", {
                      count: String(r.steps.length),
                      time: new Date(r.startedAt).toLocaleString(),
                    })}
                  </div>
                </div>
                <div className="flex gap-2">
                  <Button
                    variant="outline"
                    size="xs"
                    onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                  >
                    {expandedId === r.id
                      ? t("command.screen.draft.collapse")
                      : t("command.screen.draft.view")}
                  </Button>
                  <Button size="xs" disabled={inducing} onClick={() => handleInduce(r.id)}>
                    {inducing
                      ? t("command.screen.draft.inducing")
                      : t("command.screen.draft.induce")}
                  </Button>
                </div>
              </div>
              {expandedId === r.id && (
                <div className="max-h-56 overflow-auto border-t border-border bg-muted/30 p-2 font-mono text-xs text-muted-foreground">
                  {r.steps.length === 0 && (
                    <p className="p-2">{t("command.screen.draft.emptySteps")}</p>
                  )}
                  {r.steps.map((s, i) => (
                    <div key={i} className="mb-2">
                      <div className="text-primary">$ {s.command}</div>
                      {s.output && (
                        <pre className="whitespace-pre-wrap">{s.output.slice(0, 500)}</pre>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t("command.screen.draft.reviewTitle")}</CardTitle>
          <p className="text-xs text-muted-foreground">
            {t("command.screen.draft.reviewSubtitle")}
          </p>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <Input
            inputSize="sm"
            className="w-56"
            placeholder={t("command.screen.draft.skillNamePlaceholder")}
            value={skillName}
            onChange={(e) => setSkillName(e.target.value)}
          />
          {drafts.length === 0 && (
            <p className="py-4 text-center text-xs text-muted-foreground">
              {t("command.screen.draft.noDrafts")}
            </p>
          )}
          {drafts.map((d) => (
            <div key={d.id} className="rounded-lg border border-border p-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs text-muted-foreground">
                  {t("command.screen.draft.draftMeta", {
                    id: d.id,
                    model: d.model,
                    time: new Date(d.createdAt).toLocaleString(),
                  })}
                </div>
                <div className="flex gap-2">
                  <Button size="xs" onClick={() => handleApprove(d)}>
                    {t("command.screen.draft.approve")}
                  </Button>
                  <Button variant="destructive" size="xs" onClick={() => handleReject(d)}>
                    {t("command.screen.draft.reject")}
                  </Button>
                </div>
              </div>
              <pre className="max-h-48 overflow-auto rounded-lg bg-muted/30 p-2 text-xs whitespace-pre-wrap text-muted-foreground">
                {d.content}
              </pre>
            </div>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 页面：页签 + 后端状态检测 + 信令连接
// ---------------------------------------------------------------------------

export function CommandScreen() {
  const t = useT();
  const [backendOk, setBackendOk] = useState<boolean | null>(null);
  const [wsOpen, setWsOpen] = useState(false);

  const signaling = useMemo(() => new SignalingClient(), []);

  useEffect(() => {
    let alive = true;
    const poll = async () => {
      try {
        const r = await rpc("ping");
        if (alive) setBackendOk(r.ok === true);
      } catch {
        if (alive) setBackendOk(false);
      }
    };
    poll();
    const timer = setInterval(poll, 5000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    const off = signaling.onMessage((m) => {
      const d = (m.data ?? {}) as { local?: boolean };
      if (m.type === "ping" && d.local) setWsOpen(true);
      if (m.type === "leave" && d.local) setWsOpen(false);
    });
    signaling.connect();
    return () => {
      off();
      signaling.close();
    };
  }, [signaling]);

  return (
    <div className="flex h-full flex-col overflow-auto px-6 pb-6">
      <div className="flex items-center gap-2 py-4">
        <h1 className="text-lg font-semibold">{t("command.screen.title")}</h1>
        {/* 副标题此前是 text-xs（12.5px）的灰字，贴在 18px 标题后面像脚注、几乎读不清；
            提到 text-sm 并允许截断，保证窄窗时先压副标题而不是把右侧状态徽标挤走。 */}
        <span className="min-w-0 truncate text-sm text-muted-foreground">
          {t("command.screen.subtitle")}
        </span>
        <div className="ml-auto flex shrink-0 items-center gap-2 text-xs">
          <Badge
            variant={backendOk ? "secondary" : "destructive"}
            className={cn(!backendOk && "animate-pulse")}
          >
            {t("command.screen.status.backend")}{" "}
            {backendOk === null
              ? t("command.screen.status.checking")
              : backendOk
                ? t("command.screen.status.online")
                : t("command.screen.status.offline")}
          </Badge>
          <Badge variant={wsOpen ? "secondary" : "outline"}>
            {t("command.screen.status.signaling")}{" "}
            {wsOpen
              ? t("command.screen.status.connected")
              : t("command.screen.status.disconnected")}
          </Badge>
        </div>
      </div>

      {backendOk === false && (
        <div className="mb-4 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-800 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-300">
          {t("command.screen.status.backendDown")}
        </div>
      )}

      <Tabs defaultValue="command">
        <TabsList>
          <TabsTrigger value="command">{t("command.screen.tab.command")}</TabsTrigger>
          <TabsTrigger value="work2skill">{t("command.screen.tab.work2skill")}</TabsTrigger>
        </TabsList>
        <TabsContent value="command">
          <CommandCenterPanel signaling={signaling} />
        </TabsContent>
        <TabsContent value="work2skill">
          <Work2SkillPanel />
        </TabsContent>
      </Tabs>
    </div>
  );
}
