import { create } from "zustand";

import { rpcClient } from "@lib/rpc";
import type { VipStatus, VipTier } from "@/shared/vip";
import type { ActivationSnapshot, ActivationStatus } from "../../bun/activation";

/** 解锁判定：VIP 名单机器或网络激活的机器都算「开发者模式」。 */
export const isUnlocked = (s: Pick<VipState, "isVip" | "activated">): boolean =>
  s.isVip || s.activated;

type VipState = {
  isVip: boolean;
  tier: VipTier | null;
  machineName: string;
  machineId: string;
  expiresAt: number | null;
  source: VipStatus["source"] | null;
  checkedAt: number | null;
  note?: string;
  error?: string;
  loading: boolean;
  /** 是否已完成过至少一次检查（用于首屏避免闪烁）。 */
  initialized: boolean;
  /**
   * 网络激活（开发者模式）：激活服务器审批通过且未撤销。与 isVip 任一为真
   * 即解锁全部开发者功能（创作工作区、设置页高级分区、/vip 命令等）。
   */
  activated: boolean;
  /** 激活流程状态（none/pending/denied/revoked/error 会话态；approved 同 activated）。 */
  activationStatus: ActivationStatus;
  /** 激活流程最近一次人类可读消息（拒绝原因 / 网络错误）。 */
  activationMessage: string | null;
  /** 拉取服务端名单并刷新授权状态；force=true 忽略本地缓存。 */
  refresh: (force?: boolean) => Promise<VipStatus | null>;
  /** 用缓存（不联网）快速回填界面：启动时先按已知状态渲染高级栏。 */
  applySync: (status: VipStatus) => void;
  /** 启动时读取激活状态快照（主进程持久化 + 轮询都在它那侧）。 */
  refreshActivation: () => Promise<void>;
  /** 主进程 push（提交 / 通过 / 拒绝 / 撤销 / 刷新后补推）。 */
  applyActivationPush: (payload: {
    activated: boolean;
    status: ActivationStatus;
    message: string | null;
  }) => void;
  /**
   * 顶栏提交激活申请；note 为必填的「申请人」，主进程原样发给激活站点作为用户备注，
   * 编译期就挡住不带申请人的调用。返回最新快照供弹窗展示。
   */
  requestActivation: (opts: { note: string; licenseId?: string }) => Promise<ActivationSnapshot>;
};

/**
 * VIP 机器授权 + 网络激活状态。主进程是唯一裁决方（私钥不下发），这里只是把
 * `checkVip` 与激活快照缓存到内存，供布局 / 门控读取：`isUnlocked(state)`
 * 决定创作工作区、设置页高级分区与 /vip 命令是否可见。
 */
export const useVipStore = create<VipState>((set, get) => ({
  isVip: false,
  tier: null,
  machineName: "",
  machineId: "",
  expiresAt: null,
  source: null,
  checkedAt: null,
  loading: false,
  initialized: false,
  activated: false,
  activationStatus: "none",
  activationMessage: null,

  refresh: async (force = false) => {
    set({ loading: true });
    try {
      const status = await rpcClient.checkVip({ force });
      set({
        isVip: status.isVip,
        tier: status.tier,
        machineName: status.machineName,
        machineId: status.machineId,
        expiresAt: status.expiresAt,
        source: status.source,
        checkedAt: status.checkedAt,
        note: status.note,
        error: status.error,
        loading: false,
        initialized: true,
      });
      return status;
    } catch (e) {
      set({
        loading: false,
        initialized: true,
        error: e instanceof Error ? e.message : String(e),
      });
      return null;
    }
  },

  applySync: (status) => {
    if (get().initialized) return;
    set({
      isVip: status.isVip,
      tier: status.tier,
      machineName: status.machineName,
      machineId: status.machineId,
      expiresAt: status.expiresAt,
      source: status.source,
      checkedAt: status.checkedAt,
      note: status.note,
      error: status.error,
      initialized: true,
    });
  },

  refreshActivation: async () => {
    try {
      const snapshot = await rpcClient.getActivationState(undefined);
      set({
        activated: snapshot.activated,
        activationStatus: snapshot.status,
        activationMessage: snapshot.message,
      });
    } catch {
      // 拿不到就当未激活：隐藏态是默认安全侧。
    }
  },

  applyActivationPush: ({ activated, status, message }) => {
    set({ activated, activationStatus: status, activationMessage: message });
  },

  requestActivation: async (opts) => {
    const snapshot = await rpcClient.requestActivation({
      licenseId: opts.licenseId,
      note: opts.note,
    });
    set({
      activated: snapshot.activated,
      activationStatus: snapshot.status,
      activationMessage: snapshot.message,
    });
    return snapshot;
  },
}));
