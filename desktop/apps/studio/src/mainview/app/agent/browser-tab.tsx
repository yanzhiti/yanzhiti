import { useEffect, useRef, useState } from "react";
import {
  BotIcon,
  ExternalLinkIcon,
  GlobeIcon,
  Loader2Icon,
  MousePointerClickIcon,
  PlusIcon,
  RefreshCwIcon,
  ShieldAlertIcon,
  TriangleAlertIcon,
  XIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { PANEL_GUARD_SCRIPT } from "@lib/panel-guard";
import {
  formatPickQuote,
  PANEL_PICKER_SCRIPT,
  parsePanelPickMessage,
  pickerSetExpression,
  type PanelPickPayload,
} from "@lib/panel-picker";
import { useT } from "@stores/ui-lang";
import { useBrowserPanelStore } from "@stores/browser-panel";
import { useChatStore } from "@stores/chat";
import { PiTip } from "./pi-tip";

/**
 * 面板浏览器的原生子视图元素（Electrobun preload 注册的 `<electrobun-webview>`）。
 * 类型只描述这里用到的那几个成员；真实实现见 .hutch/devkit 的 preload/webviewTag.ts。
 */
type ElectrobunWebviewElement = HTMLElement & {
  webviewId: number | null;
  on(event: string, listener: (event: CustomEvent) => void): void;
  executeJavascript(js: string): void;
  /** 原生子视图显示 / 隐藏；常驻视图靠它代替销毁重建。 */
  toggleHidden(hidden: boolean): void;
};

const PARTITION = "persist:panel";
const BIND_TIMEOUT_MS = 4000;

/** 守卫脚本通过 host-message 上报的弹窗请求（detail 可能是 JSON 字符串或对象）。 */
function parsePanelPopupMessage(detail: unknown): { url: string; gesture: boolean } | null {
  let raw: unknown = detail;
  if (typeof raw === "string") {
    try {
      raw = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  if (!raw || typeof raw !== "object") return null;
  const payload = raw as { kind?: unknown; url?: unknown; gesture?: unknown };
  if (payload.kind !== "panel-popup" || typeof payload.url !== "string") return null;
  return { url: payload.url, gesture: payload.gesture !== false };
}

/**
 * 单个面板网页的原生子视图（常驻）。
 *
 * 所有页签的视图同时挂载，只有激活页签 `toggleHidden(false)`；切标签不再销毁重建，
 * 页面状态（滚动位置、未提交的表单、登录态）因此得以保留。面板收起 / 切到非浏览器
 * 功能页时统一 `toggleHidden(true)`，视图仍然存活。
 *
 * 创建失败（4s 内拿不到 webviewId / 绑定被拒）上报主进程，由主进程把该页签标记为
 * nativeFailed；随后这里改用 iframe 渲染同一地址（功能降级但绝不白屏）。
 */
function PanelWebview({
  tabId,
  hidden,
  pickActive,
  onPick,
  onPickCancel,
  onFallback,
}: {
  tabId: string;
  hidden: boolean;
  /** 选择元素模式只作用于激活页签；导航重注入后由这里的 ref 重新同步。 */
  pickActive: boolean;
  onPick: (payload: PanelPickPayload) => void;
  onPickCancel: () => void;
  onFallback: () => void;
}) {
  const ref = useRef<ElectrobunWebviewElement | null>(null);
  const guardBound = useRef<ElectrobunWebviewElement | null>(null);
  const hiddenRef = useRef(hidden);
  const pickRef = useRef(pickActive);
  const onPickRef = useRef(onPick);
  const onPickCancelRef = useRef(onPickCancel);
  const [failed, setFailed] = useState(false);
  hiddenRef.current = hidden;
  pickRef.current = pickActive;
  onPickRef.current = onPick;
  onPickCancelRef.current = onPickCancel;

  const applyHidden = (el: ElectrobunWebviewElement | null) => {
    if (!el) return;
    try {
      el.toggleHidden(hiddenRef.current);
    } catch {
      // 原生视图还没创建好：绑定成功后会再对齐一次。
    }
  };

  /** 把拾取模式开关同步进页面（注入后 / 模式切换 / 换页签时都要跑一次）。 */
  const syncPick = (el: ElectrobunWebviewElement | null) => {
    if (!el) return;
    try {
      el.executeJavascript(pickerSetExpression(pickRef.current));
    } catch {
      // 视图可能已卸载：下一次导航重注入时还会同步。
    }
  };

  /**
   * 页面守卫：拦截 `window.open` / `target=_blank`，交给主进程决定面板内落点；
   * 同时常驻注入「选择元素」脚本（见 panel-picker.ts）。
   * `executeJavascript` 只作用于当前文档，所以每次提交导航后重注入一次。
   */
  const bindGuard = (el: ElectrobunWebviewElement | null) => {
    if (!el || guardBound.current === el) return;
    guardBound.current = el;
    const inject = () => {
      try {
        el.executeJavascript(PANEL_GUARD_SCRIPT);
        el.executeJavascript(PANEL_PICKER_SCRIPT);
        // 重注入后脚本是全新的：按面板侧的当前模式重新打开。
        el.executeJavascript(pickerSetExpression(pickRef.current));
      } catch {
        // 视图可能已卸载 / 尚未就绪，下一次导航还会重试。
      }
    };
    el.on("did-commit-navigation", inject);
    el.on("dom-ready", inject);
    el.on("host-message", (event) => {
      const popup = parsePanelPopupMessage(event.detail);
      if (popup) {
        void rpcClient
          .browserPanelPopup({ tabId, url: popup.url, gesture: popup.gesture })
          .catch(() => undefined);
        return;
      }
      const pick = parsePanelPickMessage(event.detail);
      if (pick === "cancel") onPickCancelRef.current();
      else if (pick) onPickRef.current(pick);
    });
    inject();
  };

  useEffect(() => {
    let cancelled = false;
    let timer: number | null = null;
    const started = Date.now();

    const reportFailed = () => {
      if (cancelled || failed) return;
      setFailed(true);
      onFallback();
    };

    const tick = async () => {
      if (cancelled) return;
      const el = ref.current;
      if (el && typeof el.webviewId === "number") {
        const res = await rpcClient.browserPanelBind({ tabId, webviewId: el.webviewId });
        if (cancelled) return;
        if (!res.ok) reportFailed();
        // 视图建好后立刻对齐可见性（首帧的 toggleHidden 可能早于原生视图存在）。
        applyHidden(el);
        return;
      }
      if (Date.now() - started > BIND_TIMEOUT_MS) {
        reportFailed();
        return;
      }
      timer = window.setTimeout(tick, 60);
    };

    timer = window.setTimeout(tick, 0);
    return () => {
      cancelled = true;
      if (timer != null) window.clearTimeout(timer);
    };
    // failed 作为依赖会导致失败后立刻重跑；用闭包里的 failed 判断即可。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tabId]);

  // 激活页签 / 面板收起状态变化时同步隐藏态，视图本身不销毁。
  useEffect(() => {
    applyHidden(ref.current);
  }, [hidden]);

  // 拾取模式开关变化 / 换页签时把状态同步进当前文档（脚本已在注入时常驻）。
  useEffect(() => {
    syncPick(ref.current);
  }, [pickActive, tabId]);

  if (failed) return null;

  return (
    <electrobun-webview
      ref={(node) => {
        const el = node as ElectrobunWebviewElement | null;
        // sandbox 在 tag 上是只读 getter：React 直接赋属性会抛 TypeError，所以用 attribute 设置。
        if (el && !el.hasAttribute("sandbox")) el.setAttribute("sandbox", "");
        ref.current = el;
        bindGuard(el);
        applyHidden(el);
      }}
      partition={PARTITION}
      src="about:blank"
      style={{ width: "100%", height: "100%", display: "block" }}
    />
  );
}

/** iframe 回退：原生子视图创建失败时仍然能看到页面（Agent 无法操作）。 */
function FallbackFrame({ url }: { url: string }) {
  if (!url) return null;
  return (
    <iframe
      className="wp-browser-frame"
      src={url}
      title={url}
      referrerPolicy="no-referrer"
      // 不给 allow-popups：回退渲染也不能把新窗口弹到面板外。
      // 不同时给 allow-scripts + allow-same-origin：二者同存会让 iframe 脚本
      // 访问父页面 DOM（绕过同源隔离），加载的外部页面可攻击宿主，属安全反模式。
      sandbox="allow-scripts allow-forms"
    />
  );
}

function normalizeInput(raw: string): string {
  const value = raw.trim();
  if (!value) return "";
  if (/^[a-z][a-z0-9+.-]*:/i.test(value)) return value;
  return `http://${value}`;
}

/**
 * 右侧「浏览器」页签：地址栏 + 多标签 + 主进程托管的原生子视图。
 *
 * 页签列表 / URL / 激活项全部来自主进程 tab registry（browserPanelChanged 推送），
 * 这里只做展示与命令下发；localStorage 里只记「右侧面板有哪些功能页签」。
 */
export function BrowserTab({ visible }: { visible: boolean }) {
  const t = useT();
  const enabled = useBrowserPanelStore((s) => s.enabled);
  const tabs = useBrowserPanelStore((s) => s.tabs);
  const activeTabId = useBrowserPanelStore((s) => s.activeTabId);
  const notices = useBrowserPanelStore((s) => s.notices);
  const activeTab = tabs.find((tab) => tab.id === activeTabId) ?? null;

  const [draft, setDraft] = useState(activeTab?.url ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pickMode, setPickMode] = useState(false);
  const focusedRef = useRef(false);

  // 首帧从主进程拉一次状态：推送可能早于本组件挂载（例如 Agent 先开了页签）。
  useEffect(() => {
    let cancelled = false;
    void rpcClient
      .browserPanelState()
      .then((state) => {
        if (!cancelled) useBrowserPanelStore.getState().setSnapshot(state);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  // 地址栏跟随激活页；用户正在输入时不覆盖。
  useEffect(() => {
    if (!focusedRef.current) setDraft(activeTab?.url ?? "");
  }, [activeTab?.id, activeTab?.url]);

  // 常驻视图：视图由每个页签自己的 tag 挂载（非激活页只是隐藏）。这里只在
  // 「激活页签还没有绑定」时请主进程重置 4s 兜底计时器，避免绑定失败一直空白。
  useEffect(() => {
    if (!visible || !activeTabId) return;
    const tab = useBrowserPanelStore.getState().tabs.find((item) => item.id === activeTabId);
    if (!tab || tab.webviewId != null || tab.nativeFailed) return;
    void rpcClient.browserPanelActivate({ tabId: activeTabId }).catch(() => undefined);
  }, [visible, activeTabId]);

  // 整体停用后关掉遗留页签（关闭即销毁原生视图，端口随之回收）。
  useEffect(() => {
    if (enabled || tabs.length === 0) return;
    for (const tab of tabs)
      void rpcClient.browserPanelClose({ tabId: tab.id }).catch(() => undefined);
  }, [enabled, tabs]);

  const submit = async () => {
    const target = normalizeInput(draft);
    if (!target || busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = activeTab
        ? await rpcClient.browserPanelNavigate({ tabId: activeTab.id, url: target })
        : await rpcClient.browserPanelCreate({ url: target, owner: "user" });
      if (!result.ok) setError(result.error);
      else {
        setDraft(target);
        if (activeTab) useBrowserPanelStore.getState().clearNotice(activeTab.id);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const newTab = async () => {
    if (!enabled) return;
    setError(null);
    const result = await rpcClient.browserPanelCreate({ url: "", owner: "user" }).catch(() => null);
    if (result && !result.ok) setError(result.error);
    setDraft("");
  };

  const closeTab = (tabId: string) => {
    useBrowserPanelStore.getState().clearNotice(tabId);
    void rpcClient.browserPanelClose({ tabId }).catch(() => undefined);
  };

  // 刷新：主进程会 loadURL 当前地址；原生视图已在绑定流程里维护，不需要前端持有句柄。
  const refresh = () => {
    if (activeTab?.url) {
      void rpcClient
        .browserPanelNavigate({ tabId: activeTab.id, url: activeTab.url })
        .catch(() => undefined);
    }
  };

  // 唯一允许交给系统浏览器的入口：显式按钮，且主进程会再过一遍门禁。
  const openExternal = async () => {
    if (!activeTab) return;
    setError(null);
    const result = await rpcClient
      .browserPanelOpenExternal({ tabId: activeTab.id })
      .catch(() => null);
    if (result && !result.ok) setError(result.error ?? "系统浏览器调用失败");
  };

  const notice = activeTab ? notices[activeTab.id] : undefined;
  const agentBusy = activeTab?.agentBusy ?? false;

  // 选择元素模式：视图回退（iframe）时不可用 —— iframe 里没有注入脚本。
  const pickAvailable = enabled && activeTab != null && !activeTab.nativeFailed;
  // 页签切换 / 关闭时模式跟着失效，避免对不存在的页签保持开启状态。
  useEffect(() => {
    if (!pickAvailable) setPickMode(false);
  }, [pickAvailable]);

  // 拾取结果 → Agent 输入框引用胶囊：chip 只显示紧凑短标签（标签名 + 文本头），
  // 完整引用块留在 text 里，发送时才拼进正文。
  const handlePick = (payload: PanelPickPayload) => {
    const head = payload.text.replace(/\s+/g, " ").trim().slice(0, 12);
    useChatStore.getState().setPendingQuote({
      label: `网页元素引用 · ${payload.tag}${head ? `「${head}」` : ""}`,
      text: formatPickQuote(payload),
    });
  };

  return (
    <div className="wp-browser-root">
      <div className="wp-browser-tabs">
        {tabs.map((tab) => {
          const active = tab.id === activeTabId;
          const title = tab.title || tab.url || t("agent.browser.tabNew");
          return (
            <div key={tab.id} className={`wp-browser-tab${active ? " active" : ""}`}>
              <button
                type="button"
                className="wp-browser-tab-btn"
                title={title}
                onClick={() =>
                  void rpcClient.browserPanelActivate({ tabId: tab.id }).catch(() => undefined)
                }
              >
                {tab.agentBusy ? (
                  <Loader2Icon size={11} className="animate-spin" aria-hidden />
                ) : (
                  <GlobeIcon size={11} aria-hidden />
                )}
                <span className="wp-browser-tab-label">{title}</span>
              </button>
              <button
                type="button"
                className="wp-browser-tab-close"
                aria-label={t("agent.browser.tabClose")}
                onClick={() => closeTab(tab.id)}
              >
                <XIcon size={11} aria-hidden />
              </button>
            </div>
          );
        })}
        <PiTip label={t("agent.browser.tabNew")}>
          <button
            type="button"
            className="wp-browser-tab-add"
            aria-label={t("agent.browser.tabNew")}
            disabled={!enabled}
            onClick={() => void newTab()}
          >
            <PlusIcon size={12} aria-hidden />
          </button>
        </PiTip>
      </div>

      <div className="wp-browser-bar">
        <PiTip label={t("agent.browser.refresh")}>
          <button
            type="button"
            className="wp-action-btn"
            aria-label={t("agent.browser.refresh")}
            disabled={!activeTab}
            onClick={refresh}
          >
            <RefreshCwIcon size={13} aria-hidden />
          </button>
        </PiTip>
        <PiTip label={t("agent.browser.pickMode")}>
          <button
            type="button"
            className={`wp-action-btn${pickMode ? " active" : ""}`}
            aria-label={t("agent.browser.pickMode")}
            disabled={!pickAvailable}
            onClick={() => setPickMode((on) => !on)}
          >
            <MousePointerClickIcon size={13} aria-hidden />
          </button>
        </PiTip>
        <PiTip label={t("agent.browser.openExternal")}>
          <button
            type="button"
            className="wp-action-btn"
            aria-label={t("agent.browser.openExternal")}
            disabled={!activeTab?.url}
            onClick={() => void openExternal()}
          >
            <ExternalLinkIcon size={13} aria-hidden />
          </button>
        </PiTip>
        <input
          className="wp-browser-url"
          value={draft}
          spellCheck={false}
          placeholder={t("agent.browser.placeholder")}
          disabled={!enabled}
          onFocus={() => {
            focusedRef.current = true;
          }}
          onBlur={() => {
            focusedRef.current = false;
            setDraft(activeTab?.url ?? draft);
          }}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              void submit();
            }
          }}
        />
        {busy ? <Loader2Icon size={13} className="animate-spin" aria-hidden /> : null}
        {activeTab?.owner === "agent" ? (
          <span className="wp-browser-chip" title={t("agent.browser.agentOwned")}>
            <BotIcon size={11} aria-hidden />
          </span>
        ) : null}
        {agentBusy ? (
          <span className="wp-browser-chip busy" title={t("agent.browser.agentBusy")}>
            <BotIcon size={11} aria-hidden />
            <Loader2Icon size={10} className="animate-spin" aria-hidden />
          </span>
        ) : null}
      </div>

      {error ? <div className="wp-browser-notice denied">{error}</div> : null}

      {!enabled ? (
        <div className="wp-empty">
          <span className="wp-empty-mark">
            <ShieldAlertIcon size={18} aria-hidden />
          </span>
          <p className="wp-empty-title">{t("agent.browser.disabled")}</p>
        </div>
      ) : tabs.length === 0 ? (
        <div className="wp-empty">
          <span className="wp-empty-mark">
            <GlobeIcon size={18} aria-hidden />
          </span>
          <p className="wp-empty-title">{t("agent.browser.empty")}</p>
          <p className="wp-empty-hint">{t("agent.browser.emptyHint")}</p>
        </div>
      ) : (
        <>
          {visible && activeTab?.loading ? (
            <div className="wp-browser-reload-hint" role="status">
              <Loader2Icon size={11} className="animate-spin" aria-hidden />
              <span>{t("agent.browser.rebuilding")}</span>
            </div>
          ) : null}

          {pickMode && activeTab ? (
            <div className="wp-browser-reload-hint pick" role="status">
              <MousePointerClickIcon size={11} aria-hidden />
              <span>{t("agent.browser.pickHint")}</span>
            </div>
          ) : null}

          {notice ? (
            <div className={`wp-browser-notice ${notice.kind}`}>
              <TriangleAlertIcon size={13} aria-hidden />
              <span className="wp-browser-notice-text">{notice.message}</span>
              <button
                type="button"
                className="wp-browser-tab-close"
                aria-label={t("agent.browser.dismiss")}
                onClick={() => useBrowserPanelStore.getState().clearNotice(activeTab!.id)}
              >
                <XIcon size={11} aria-hidden />
              </button>
            </div>
          ) : null}

          <div className="wp-browser-pages">
            {tabs.map((tab) => {
              // 常驻视图：所有页签同时挂载，非激活 / 面板收起只隐藏不卸载。
              const shown = visible && tab.id === activeTabId;
              return (
                <div key={tab.id} className="wp-browser-page" hidden={!shown}>
                  {tab.nativeFailed ? (
                    <FallbackFrame url={tab.url} />
                  ) : (
                    <PanelWebview
                      key={tab.id}
                      tabId={tab.id}
                      hidden={!shown}
                      pickActive={shown && pickMode}
                      onPick={handlePick}
                      onPickCancel={() => setPickMode(false)}
                      onFallback={() => {
                        void rpcClient
                          .browserPanelNativeFailed({ tabId: tab.id, reason: "bind-failed" })
                          .catch(() => undefined);
                      }}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
