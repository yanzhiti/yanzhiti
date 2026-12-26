import { forwardRef, useEffect, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BugIcon,
  ChevronRightIcon,
  CircleUserRoundIcon,
  ExternalLinkIcon,
  Loader2Icon,
  LogInIcon,
  LogOutIcon,
  MailIcon,
  MessageSquareIcon,
  PaletteIcon,
  RefreshCwIcon,
  Settings2Icon,
  SparklesIcon,
  ZapIcon,
} from "lucide-react";

import { Popover, PopoverContent, PopoverTrigger } from "@ui/popover";
import { Button } from "@ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@ui/dialog";
import { rpcClient } from "@lib/rpc";
import { useUpdateStore } from "@lib/update-store";
import { cn } from "@lib/utils";
import { useAuthStore } from "@stores/auth";
import { useRouter } from "@stores/router";
import { useT } from "@stores/ui-lang";
import { formatQuotaPoints } from "@/shared/cloud-providers";
import { pickActiveQuota, planProgressPercent, timeLabel, useQuotaStatus } from "../quota-pill";
import { PurchaseDialog } from "./purchase-dialog";
import { ThemeSkinPicker } from "../theme-skin-picker";
import { applyThemePreset, type ThemePresetOption } from "../../app/main-layout/prefs-tabs";
import { resolveThemePreset, themePresetIdFromSettings } from "@/shared/theme";

/**
 * Trae 风格账号小窗：锚定在侧栏账号按钮旁的 Popover（替代旧的居中 AccountPanel Dialog）。
 *
 * 受控组件 —— open / onOpenChange 由调用方（workspace-rail 的 accountOpen state）持有；
 * children 作为触发器渲染（PopoverTrigger asChild），点击切换开合。登录态无关：
 * 未登录时用户卡展示「未登录 + 登录按钮」（点击跳系统浏览器完成 Casdoor 授权），
 * 已登录展示头像 / 昵称 / 免费标签。占位入口（升级权益 / 积分用量 / 消息 /
 * 报告问题）统一禁用态，后续接上真实能力时逐项替换；「联系我们」是真实外链
 * （官网 CONTACT_URL，系统浏览器打开）。
 * 真实能力：登录、主题（面板内展开直接切换）、检查更新、退出登录。
 */

/** 「联系我们」目标地址（官网首页）。只在这里定义，避免在模板里散落硬编码。 */
const CONTACT_URL = "http://xingzier.com/";

/** 头像圈：有头像 URL 用图片，否则取显示名首字兜底。侧栏与账号小窗共用。 */
export function AuthAvatar({
  url,
  label,
  className,
}: {
  url: string;
  label: string;
  className?: string;
}) {
  if (url) {
    return (
      <img
        src={url}
        alt={label}
        className={className ?? "size-8 rounded-full object-cover"}
        referrerPolicy="no-referrer"
      />
    );
  }
  return (
    <span
      className={
        className ??
        "flex size-8 items-center justify-center rounded-full bg-primary/15 text-xs font-semibold text-primary select-none"
      }
      aria-hidden
    >
      {label.slice(0, 1).toUpperCase() || "?"}
    </span>
  );
}

/** 小窗内的一行菜单项。disabled = 占位禁用态（降不透明度、无 hover、不可点）。
 *  forwardRef + 透传 props：既作为普通按钮，也作为 PopoverTrigger asChild 的触发器
 *  （Radix 会把 onClick / aria-expanded / data-state 注入进来）。 */
const PopoverRow = forwardRef<
  HTMLButtonElement,
  React.ComponentProps<"button"> & {
    label: string;
    /** 右侧附加内容（徽章 / 箭头 / 状态文字）。 */
    right?: ReactNode;
    /** 行首图标（目前仅退出登录用）。 */
    icon?: ReactNode;
  }
>(function PopoverRow({ label, right, icon, disabled = false, className, ...props }, ref) {
  return (
    <button
      ref={ref}
      type="button"
      disabled={disabled}
      className={cn(
        "flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm",
        disabled ? "cursor-not-allowed opacity-50" : "transition-colors hover:bg-muted",
        className,
      )}
      {...props}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {right}
    </button>
  );
});

/** 行右侧的小徽章（免费标签 / 限时特惠 / 已签到 共用样式）。 */
function MiniBadge({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        "shrink-0 rounded-full px-1.5 py-0.5 text-[10px] leading-none",
        className ?? "bg-muted text-muted-foreground",
      )}
    >
      {children}
    </span>
  );
}

/** 积分角标（Trae 式权益标识）：套餐名 · 剩余百分比；无基准回退缩写点数。 */
function QuotaBadge() {
  const t = useT();
  const { data } = useQuotaStatus();
  const active = pickActiveQuota(data?.providers ?? []);
  if (!active) {
    return (
      <span
        className="flex shrink-0 items-center gap-0.5 rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground"
        title={t("auth.popover.points")}
      >
        <SparklesIcon className="size-3" />—
      </span>
    );
  }
  if (!active.ok) {
    return (
      <span
        className="flex shrink-0 items-center gap-0.5 rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground"
        title={`${t("quota.error")}：${active.error ?? ""}`}
      >
        <SparklesIcon className="size-3 text-destructive" />—
      </span>
    );
  }
  const pct = planProgressPercent(active);
  const sub = active.subscription;
  return (
    <span
      className="flex shrink-0 items-center gap-0.5 rounded-full bg-amber-500/10 px-2 py-0.5 text-xs font-medium text-amber-600 dark:text-amber-400"
      title={
        sub && pct !== null && sub.totalPoints > 0
          ? `${sub.planTitle} · ${t("quota.balance")}: ${sub.remainingPoints.toLocaleString()} / ${sub.totalPoints.toLocaleString()}`
          : `${t("quota.balance")}: ${active.balanceQuota.toLocaleString()} (${t("quota.updatedAt", { time: timeLabel(active.fetchedAt) })})`
      }
    >
      <SparklesIcon className="size-3" />
      {sub ? sub.planTitle : formatQuotaPoints(active.balanceQuota)}
      {pct !== null ? <span className="tabular-nums">· {pct}%</span> : null}
    </span>
  );
}

/**
 * 订阅进度卡（Trae 式权益展开）：套餐名 + 进度条 + 剩余/总量 + 到期时间。
 * 只在拉取成功且**有活跃订阅**时渲染——没买订阅就不出现权益卡（只显示钱包
 * 余额）；不限量套餐（total=0）没有进度条，只显示剩余量与到期时间。
 */
function QuotaSubscriptionCard() {
  const t = useT();
  const { data } = useQuotaStatus();
  const active = pickActiveQuota(data?.providers ?? []);
  if (!active || !active.ok || !active.subscription) return null;
  const sub = active.subscription;
  const pct = planProgressPercent(active);
  return (
    <div className="mx-1 mt-1.5 rounded-lg border bg-muted/30 p-2">
      <div className="flex items-center justify-between gap-2">
        <span className="flex min-w-0 items-center gap-1 text-[13px] font-medium">
          <ZapIcon className="size-3.5 shrink-0 text-amber-500" />
          <span className="truncate">{sub.planTitle}</span>
        </span>
        <span className="shrink-0 text-[11px] text-muted-foreground">
          {t("quota.updatedAt", { time: timeLabel(active.fetchedAt) })}
        </span>
      </div>
      {pct !== null ? (
        <>
          <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-muted">
            <div className="h-full rounded-full bg-amber-500" style={{ width: `${pct}%` }} />
          </div>
          <div className="mt-1 flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
            <span className="font-mono tabular-nums">
              {sub.remainingPoints.toLocaleString()} / {sub.totalPoints.toLocaleString()}
            </span>
            <span className="tabular-nums">{pct}%</span>
          </div>
        </>
      ) : (
        <p className="mt-1 font-mono text-[11px] text-muted-foreground tabular-nums">
          {t("quota.balance")}:{" "}
          {sub.totalPoints > 0 ? sub.remainingPoints.toLocaleString() : t("quota.sub.unlimited")}
        </p>
      )}
      {sub.expiresAt > 0 ? (
        <p className="mt-0.5 text-[11px] text-muted-foreground">
          {t("quota.sub.expires", { date: new Date(sub.expiresAt).toLocaleDateString() })}
        </p>
      ) : null}
      <p className="mt-0.5 font-mono text-[11px] text-muted-foreground tabular-nums">
        {t("quota.month")}: {active.monthQuota.toLocaleString()}
      </p>
    </div>
  );
}

/** 升级权益按钮：打开应用内购买弹窗（套餐选择 → 扫码支付），不再跳浏览器。 */
function UpgradeButton() {
  const t = useT();
  const [purchaseOpen, setPurchaseOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        onClick={() => setPurchaseOpen(true)}
        className="relative mt-1.5 flex w-full items-center justify-center rounded-lg bg-success-emphasis px-3 py-2 text-sm font-medium text-black transition-opacity hover:opacity-90"
      >
        <span>{t("auth.popover.upgrade")}</span>
        <MiniBadge className="absolute -top-1.5 right-2 rotate-3 bg-amber-300 text-amber-950">
          {t("auth.popover.limitedOffer")}
        </MiniBadge>
      </button>
      <PurchaseDialog open={purchaseOpen} onOpenChange={setPurchaseOpen} />
    </>
  );
}

export function AccountPopover({
  open,
  onOpenChange,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 触发器：侧栏账号按钮（需能接收 ref，Radix 锚定定位用）。 */
  children: ReactNode;
}) {
  const t = useT();
  const status = useAuthStore((s) => s.status);
  const user = useAuthStore((s) => s.user);
  const loggedIn = status === "loggedIn" && user !== null;
  const name = user ? user.displayName || user.name || t("auth.account.userLabel") : "";
  // 未登录态的登录动作：点击打开应用内 Casdoor 登录窗口，等待期间按钮转圈。
  const loginPending = useAuthStore((s) => s.loginPending);
  const loginError = useAuthStore((s) => s.loginError);
  const startLogin = useAuthStore((s) => s.startLogin);

  // 当前主题预设：与设置页共用 ["settings"] 查询缓存，由四轴反查预设 id。
  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const presetId = themePresetIdFromSettings(settingsData?.settings ?? {});

  // 主题选择浮层：点「主题」行在行右侧弹出一个独立小浮层（portal 到 body，
  // 不撑高账号面板、也不会被面板的 overflow 裁掉）。点选预设即写四轴并立即应用整套外观。
  const queryClient = useQueryClient();
  const [themeMenuOpen, setThemeMenuOpen] = useState(false);
  const themeMutation = useMutation({
    mutationFn: (next: ThemePresetOption) => {
      const p = resolveThemePreset(next);
      return rpcClient.updateSettings({
        settings: {
          UI_THEME: p.mode,
          UI_THEME_PACK: p.pack,
          UI_THEME_SURFACE: p.surface,
          UI_THEME_STYLE: p.style,
        },
      });
    },
    onSuccess: (_data, next) => {
      applyThemePreset(next);
      setThemeMenuOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
  });
  // 账号面板关闭时，浮层不能留在屏幕上。
  useEffect(() => {
    if (!open) setThemeMenuOpen(false);
  }, [open]);

  // 当前版本号：与设置 → 关于共用 ["about-info"] 缓存。主进程优先读 bundle 的 version.json
  //（dev 通道不跑更新，updateState.currentVersion 会停在占位 0.0.0）。
  const { data: aboutInfo } = useQuery({
    queryKey: ["about-info"],
    queryFn: () => rpcClient.getAboutInfo(),
  });
  const appVersion = aboutInfo?.version?.trim() ?? "";
  // "0.0.0" 是 updateState 的初始占位值，等同于未知版本，不展示成 v0.0.0。
  const hasVersion = appVersion !== "" && appVersion !== "0.0.0";

  // 检查更新：与关于页共用同一状态流（主进程推送写 useUpdateStore）。
  const checkMutation = useMutation({
    mutationFn: () => rpcClient.checkReleaseUpdate({ force: true }),
  });
  // 打开面板时读一次主进程已有的检查缓存（命中 10 分钟 TTL，不打穿 Gitee）。
  // 不用 force：这里只做回显，手动强刷走点击 / 关于页。
  const { data: lastCheck } = useQuery({
    queryKey: ["release-check"],
    queryFn: () => rpcClient.getReleaseCheck(),
    enabled: open,
  });
  // 有更新时点击直接走主进程内置更新器（检查 + 自动下载，状态经 updateStatus 推送）。
  const startUpdateMutation = useMutation({
    mutationFn: () => rpcClient.startAutoUpdate(),
  });
  // 下载就绪后重启安装（与更新横幅 / 关于页同一入口）。
  const applyMutation = useMutation({
    mutationFn: () => rpcClient.applyUpdate(),
  });
  const update = useUpdateStore((s) => s.updateState);
  // dev / 未打包环境无法自动更新时，点击的可见提示。
  const [devUpdateHint, setDevUpdateHint] = useState(false);
  useEffect(() => {
    if (!open) setDevUpdateHint(false);
  }, [open]);

  // 退出登录：点击先弹确认框（防误触），确认后执行并在完成后关闭小窗。
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const doLogout = async () => {
    setLoggingOut(true);
    try {
      await useAuthStore.getState().logout();
      setConfirmOpen(false);
      onOpenChange(false);
    } finally {
      setLoggingOut(false);
    }
  };

  // 就地状态文字：检查中… / 已是最新 · vX / 可更新 · vX / 下载中 / 可重启 / 检查失败。
  // 版本号未知（未取到 / 占位 0.0.0）时退回纯「已是最新」，避免出现 vundefined。
  const upToDateLabel = hasVersion
    ? t("auth.popover.upToDateWithVersion", { version: appVersion })
    : t("auth.popover.upToDate");
  // 本次手动检查优先，其次用打开面板时读到的缓存。
  const check = checkMutation.data ?? lastCheck ?? null;
  const updateAvailable = !!check?.latest && !check.upToDate;
  // dev / 未打包环境：更新器拿不到本地版本，currentVersion 停在占位 0.0.0。
  const canAutoUpdate = update.currentVersion !== "0.0.0";
  let updateLabel: string;
  if (update.status === "downloading") {
    // 下载中保持进度展示，不退回「可更新」。
    updateLabel =
      typeof update.progress === "number"
        ? t("updateBanner.downloading", {
            v: update.newVersion ?? "",
            p: String(Math.round(update.progress)),
          })
        : t("updateBanner.downloadingIndeterminate", { v: update.newVersion ?? "" });
  } else if (update.status === "update-ready") {
    updateLabel = t("settings.aboutTab.restartInstall");
  } else if (update.status === "applying") {
    updateLabel = t("updateBanner.applying");
  } else if (update.status === "error") {
    updateLabel = t("auth.popover.checkFailed");
  } else if (checkMutation.isPending) {
    updateLabel = t("auth.popover.checking");
  } else if (updateAvailable) {
    // 有更新且未在下载 / 安装：以 Gitee 检查结果为准（dev 下主进程自动更新被关闭，
    // update.status 会停在 no-update，不能用它盖住缓存里的真实结果）。
    updateLabel = t("auth.popover.updateAvailable", { version: check?.latest?.version ?? "" });
  } else if (check) {
    // 已是最新（含 update.status === "no-update"），或当前通道还没有 release
    updateLabel = upToDateLabel;
  } else {
    updateLabel = t("auth.popover.checkUpdate");
  }

  // 点击更新行：有更新 → 直接开始下载安装；dev / 无法自动更新 → 跳「关于」页并提示；
  // 下载中 / 应用中 / 可重启沿用现有语义，不重复触发。
  const onUpdateRowClick = () => {
    if (update.status === "downloading" || update.status === "applying") return;
    if (update.status === "update-ready") {
      if (!applyMutation.isPending) applyMutation.mutate();
      return;
    }
    if (updateAvailable) {
      if (canAutoUpdate) {
        setDevUpdateHint(false);
        startUpdateMutation.mutate();
        return;
      }
      setDevUpdateHint(true);
      useRouter.getState().setRoute({ path: "settings", tab: "about" });
      return;
    }
    // 无更新 / 尚未检查过：手动强刷一次。
    checkMutation.mutate();
  };

  return (
    <>
      <Popover open={open} onOpenChange={onOpenChange}>
        <PopoverTrigger asChild>{children}</PopoverTrigger>
        <PopoverContent
          side="right"
          align="start"
          sideOffset={8}
          className="max-h-[calc(100vh-1.5rem)] w-[280px] overflow-y-auto p-0"
          onScroll={() => setThemeMenuOpen(false)}
        >
          {/* 用户信息卡 / 未登录卡 + 升级权益 */}
          <div className="p-2">
            {loggedIn ? (
              <>
                <div className="flex items-center gap-2.5 px-1.5 py-1.5">
                  <AuthAvatar
                    url={user?.avatarUrl ?? ""}
                    label={name}
                    className="size-9 shrink-0 rounded-full object-cover"
                  />
                  <div className="flex min-w-0 flex-1 items-center gap-1.5">
                    <span className="truncate text-sm font-medium">{name}</span>
                    <MiniBadge>{t("auth.popover.free")}</MiniBadge>
                  </div>
                  {/* 积分角标（Trae 式权益标识）：套餐名 · 剩余百分比；没配积分统计保持「—」。
                    明细与进度看下方订阅卡 /「积分用量」入口。 */}
                  <QuotaBadge />
                </div>
                {/* 订阅进度卡：套餐名 + 进度条 + 剩余/总量 + 本月消耗（拉取失败时不渲染） */}
                <QuotaSubscriptionCard />
                {/* 升级权益：Trae 同款绿色通栏按钮；购买链接来自套餐档位配置，
                  未配置时置灰提示联系管理员（不再是永久占位）。 */}
                <UpgradeButton />
              </>
            ) : (
              // 未登录：登录动作收进小窗内（点击打开应用内 Casdoor 窗口），不再直达登录页
              <div className="flex flex-col gap-2 px-1.5 py-1.5">
                <div className="flex items-center gap-2.5">
                  <CircleUserRoundIcon className="size-9 shrink-0 text-muted-foreground" />
                  <p className="min-w-0 truncate text-sm font-medium">
                    {t("auth.account.notLoggedIn")}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={loginPending}
                  onClick={() => void startLogin()}
                  className="flex w-full items-center justify-center gap-2 rounded-lg bg-primary px-3 py-2 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary/90 disabled:opacity-50"
                >
                  {loginPending ? (
                    <Loader2Icon className="size-4 animate-spin" />
                  ) : (
                    <LogInIcon className="size-4" />
                  )}
                  {loginPending ? t("auth.gate.waiting") : t("auth.rail.login")}
                </button>
                {loginError ? <p className="text-xs text-destructive">{loginError}</p> : null}
              </div>
            )}
          </div>

          {/* 中间菜单 */}
          <div className="border-t p-1.5">
            <PopoverRow
              label={t("auth.popover.pointsUsage")}
              icon={<Settings2Icon className="size-4 shrink-0 text-muted-foreground" />}
              right={<ChevronRightIcon className="size-3.5 shrink-0 text-muted-foreground" />}
              onClick={() => {
                onOpenChange(false);
                // 积分用量 → 用量管理页（总可用积分 + 扣费明细），不再落到云服务配置页。
                useRouter.getState().setRoute({ path: "settings", tab: "pointsUsage" });
              }}
            />
            <PopoverRow
              label={t("auth.popover.messages")}
              disabled
              icon={<MessageSquareIcon className="size-4 shrink-0 text-muted-foreground" />}
            />
          </div>

          {/* 主题（右侧浮层选择）/ 检查更新（真实功能） */}
          <div className="border-t p-1.5">
            <Popover open={themeMenuOpen} onOpenChange={setThemeMenuOpen}>
              <PopoverTrigger asChild>
                <PopoverRow
                  label={t("auth.popover.theme")}
                  icon={<PaletteIcon className="size-4 shrink-0 text-muted-foreground" />}
                  right={
                    <span className="flex shrink-0 items-center gap-1 text-xs text-muted-foreground">
                      {t(`settings.appearance.themePreset.${presetId}`)}
                      <ChevronRightIcon
                        className={cn(
                          "size-3.5 transition-transform duration-150",
                          themeMenuOpen && "rotate-90",
                        )}
                      />
                    </span>
                  }
                />
              </PopoverTrigger>
              {/* portal 到 body：浮层盖在面板右侧，不撑高面板也不被面板 overflow 裁切 */}
              <PopoverContent
                side="right"
                align="center"
                sideOffset={6}
                role="menu"
                aria-label={t("auth.popover.theme")}
                className="w-72 p-2"
              >
                <ThemeSkinPicker
                  value={presetId}
                  onSelect={(id) => themeMutation.mutate(id)}
                  disabled={themeMutation.isPending}
                  compact
                />
              </PopoverContent>
            </Popover>
            <PopoverRow
              label={updateLabel}
              icon={<RefreshCwIcon className="size-4 shrink-0 text-muted-foreground" />}
              onClick={onUpdateRowClick}
              disabled={checkMutation.isPending}
              right={
                checkMutation.isPending || startUpdateMutation.isPending ? (
                  <Loader2Icon className="size-3.5 shrink-0 animate-spin text-muted-foreground" />
                ) : undefined
              }
            />
            {devUpdateHint ? (
              <p className="px-2.5 pt-1.5 pb-1 text-xs text-destructive">
                {t("auth.popover.updateDevUnavailable")}
              </p>
            ) : null}
          </div>

          {/* 外链：联系我们（真实跳转）+ 报告问题（占位） */}
          <div className="border-t p-1.5">
            <PopoverRow
              label={t("auth.popover.contact")}
              onClick={() => window.open(CONTACT_URL, "_blank")}
              icon={<MailIcon className="size-4 shrink-0 text-muted-foreground" />}
              right={<ExternalLinkIcon className="size-3.5 shrink-0 text-muted-foreground" />}
            />
            <PopoverRow
              label={t("auth.popover.reportIssue")}
              disabled
              icon={<BugIcon className="size-4 shrink-0 text-muted-foreground" />}
              right={<ExternalLinkIcon className="size-3.5 shrink-0 text-muted-foreground" />}
            />
          </div>

          {/* 退出登录：未登录时置灰不可点；点击先弹确认框 */}
          <div className="border-t p-1.5">
            <PopoverRow
              label={t("auth.popover.logout")}
              icon={<LogOutIcon className="size-4 shrink-0" />}
              disabled={!loggedIn}
              onClick={() => setConfirmOpen(true)}
            />
          </div>
        </PopoverContent>
      </Popover>

      {/* 退出登录确认弹窗 */}
      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent showCloseButton={false} className="max-w-sm">
          <DialogHeader>
            <DialogTitle>{t("auth.popover.logoutConfirmTitle")}</DialogTitle>
            <DialogDescription>{t("auth.popover.logoutConfirmDesc")}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmOpen(false)}>
              {t("common.cancel")}
            </Button>
            <Button variant="destructive" disabled={loggingOut} onClick={() => void doLogout()}>
              {loggingOut ? t("auth.gate.waiting") : t("auth.popover.logout")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
