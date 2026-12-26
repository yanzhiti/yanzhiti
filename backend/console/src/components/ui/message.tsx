/**
 * 衍智体 message 消息通知 API
 *
 * 自研实现，不依赖 antd。提供静态方法 message.success/error/warning/info
 * 以及通过 App.useApp() 获取的实例（与 antd 行为一致）。
 *
 * 同时支持：
 *  - 静态调用：message.success('xxx')
 *  - 上下文调用：const { message } = App.useApp();
 */
import React, {
  createContext,
  useCallback,
  useRef,
  useState,
} from "react";
import { createRoot, type Root } from "react-dom/client";

// ── 自包含样式注入（确保 message 通知始终可见）───────────────────────────────
let _styleInjected = false;
function injectMessageStyles() {
  if (_styleInjected || typeof document === "undefined") return;
  _styleInjected = true;
  const id = "yz-message-styles";
  if (document.getElementById(id)) return;
  const style = document.createElement("style");
  style.id = id;
  style.textContent = `
/* ── message 通知容器 ── */
.yanzhiti-message-container {
  position: fixed;
  top: 8px;
  left: 0;
  width: 100%;
  pointer-events: none;
  z-index: 10100;
  display: flex;
  justify-content: center;
}

/* ── 消息列表 ── */
.yz-message-list {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  pointer-events: auto;
}

/* ── 单条消息 ── */
.yz-message {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 9px 16px;
  border-radius: var(--yz-radius-md, 8px);
  background: var(--yz-color-bg-elevated, #fff);
  box-shadow: var(--yz-shadow-md, 0 6px 16px rgba(0,0,0,.08));
  font-size: var(--yz-font-size-base, 14px);
  line-height: 1.5;
  color: var(--yz-color-text, #111);
  pointer-events: auto;
  cursor: pointer;
  animation: yz-message-fade-in 0.3s var(--yz-ease, cubic-bezier(0.4,0,0.2,1));
  max-width: 480px;
  word-break: break-word;
}

/* ── 图标 ── */
.yz-message-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  font-size: 11px;
  font-weight: 700;
  flex-shrink: 0;
  line-height: 1;
}

.yz-message-icon-success {
  background: var(--yz-color-success, #00b42a);
  color: #fff;
}
.yz-message-icon-error {
  background: var(--yz-color-error, #f53f3f);
  color: #fff;
}
.yz-message-icon-warning {
  background: var(--yz-color-warning, #ff7d00);
  color: #fff;
}
.yz-message-icon-info {
  background: var(--yz-color-info, #0064fd);
  color: #fff;
}
.yz-message-icon-loading {
  background: var(--yz-color-primary, #0064fd);
  color: #fff;
  animation: yz-message-spin 1s linear infinite;
}

/* ── 内容 ── */
.yz-message-content {
  flex: 1;
  min-width: 0;
}

/* ── 入场动画 ── */
@keyframes yz-message-fade-in {
  from { opacity: 0; transform: translateY(-8px); }
  to   { opacity: 1; transform: translateY(0); }
}

/* ── loading 旋转 ── */
@keyframes yz-message-spin {
  from { transform: rotate(0deg); }
  to   { transform: rotate(360deg); }
}

/* ── 暗色模式 ── */
html.dark-mode .yz-message {
  background: var(--yz-color-bg-elevated, #262626);
  color: var(--yz-color-text, rgba(255,255,255,.85));
  box-shadow: var(--yz-shadow-md, 0 6px 16px rgba(0,0,0,.45));
}
`;
  document.head.appendChild(style);
}

export type MessageType = "success" | "error" | "warning" | "info" | "loading";

export interface MessageConfig {
  content: React.ReactNode;
  key?: string | number;
  duration?: number;
}

export interface MessageInstance {
  success: (content: any, duration?: number) => void;
  error: (content: any, duration?: number) => void;
  warning: (content: any, duration?: number) => void;
  info: (content: any, duration?: number) => void;
  loading: (content: any, duration?: number) => void;
  open: (config: MessageOptions) => void;
  destroy: (key?: string | number) => void;
  useMessage?: () => [MessageInstance, React.ReactElement];
}

export interface MessageOptions {
  type?: MessageType;
  content: React.ReactNode | null;
  duration?: number;
  key?: string | number;
}

interface MessageItem extends MessageOptions {
  id: number;
  duration: number;
}

// ── 内部 context：让 App.useApp() 能获取到实例 ─────────────────────────────
export const MessageContext = createContext<MessageInstance | null>(null);

function useCreateMessage(): MessageInstance {
  const [items, setItems] = useState<MessageItem[]>([]);
  const idRef = useRef(0);
  const containerRef = useRef<HTMLDivElement | null>(null);

  if (typeof document !== "undefined" && !containerRef.current) {
    injectMessageStyles();
    let el = document.getElementById("yanzhiti-message-container");
    if (!el) {
      el = document.createElement("div");
      el.id = "yanzhiti-message-container";
      el.className = "yanzhiti-message-container";
      document.body.appendChild(el);
    }
    containerRef.current = el as HTMLDivElement;
  }

  const remove = useCallback((id: number) => {
    setItems((prev) => prev.filter((it) => it.id !== id));
  }, []);

  const open = useCallback(
    (config: MessageOptions) => {
      const id = ++idRef.current;
      const duration = config.duration ?? (config.type === "loading" ? 0 : 3);
      setItems((prev) => [...prev, { ...config, id, duration }]);
      if (duration > 0) {
        window.setTimeout(() => remove(id), duration * 1000);
      }
      return id;
    },
    [remove],
  );

  const api: any = {
    success: (content: any, duration?: number) =>
      open(typeof content === "object" && "content" in content ? { type: "success", content: String((content as any).content ?? ""), key: (content as any).key, duration: (content as any).duration } : { type: "success", content: ((content ?? "") as any), duration }),
    error: (content: any, duration?: number) =>
      open(typeof content === "object" && "content" in content ? { type: "error", content: String((content as any).content ?? ""), key: (content as any).key, duration: (content as any).duration } : { type: "error", content: ((content ?? "") as any), duration }),
    warning: (content: any, duration?: number) =>
      open(typeof content === "object" && "content" in content ? { type: "warning", content: String((content as any).content ?? ""), key: (content as any).key, duration: (content as any).duration } : { type: "warning", content: ((content ?? "") as any), duration }),
    info: (content: any, duration?: number) =>
      open(typeof content === "object" && "content" in content ? { type: "info", content: String((content as any).content ?? ""), key: (content as any).key, duration: (content as any).duration } : { type: "info", content: ((content ?? "") as any), duration }),
    loading: (content: any, duration?: number) =>
      open(typeof content === "object" && "content" in content ? { type: "loading", content: String((content as any).content ?? ""), key: (content as any).key, duration: (content as any).duration } : { type: "loading", content: ((content ?? "") as any), duration }),
    open,
    destroy: () => setItems([]),
  };

  // 渲染消息到 portal
  if (containerRef.current && typeof document !== "undefined") {
    let root = (containerRef.current as any).__messageRoot as Root | undefined;
    if (!root) {
      root = createRoot(containerRef.current);
      (containerRef.current as any).__messageRoot = root;
    }
    root.render(<MessageRenderer items={items} onClose={remove} />);
  }

  return api;
}

const ICONS: Record<MessageType, string> = {
  success: "✓",
  error: "✕",
  warning: "!",
  info: "i",
  loading: "◌",
};

const MessageRenderer: React.FC<{
  items: MessageItem[];
  onClose: (id: number) => void;
}> = ({ items, onClose }) => {
  return (
    <div className="yz-message-list">
      {items.map((it) => (
        <div
          key={it.id}
          className={`yz-message yz-message-${it.type}`}
          onClick={() => onClose(it.id)}
        >
          <span className={`yz-message-icon yz-message-icon-${it.type}`}>
            {ICONS[it.type ?? "info"]}
          </span>
          <span className="yz-message-content">{it.content}</span>
        </div>
      ))}
    </div>
  );
};

/** Hook 形式（供 App.useApp() 内部使用）。 */
export function useMessage(): MessageInstance {
  return useCreateMessage();
}

// ── 静态 API（无需 App 上下文）──────────────────────────────────────────────
let staticApi: MessageInstance = null as unknown as MessageInstance;
function getStaticApi(): MessageInstance {
  if (!staticApi) {
    // 惰性创建（在浏览器环境中）
    const holder = createContextHolder();
    staticApi = holder;
  }
  return staticApi;
}

function createContextHolder(): any {
  // 极简静态实现：直接操作 DOM
  const ensureContainer = () => {
    injectMessageStyles();
    let el = document.getElementById("yanzhiti-message-container");
    if (!el) {
      el = document.createElement("div");
      el.id = "yanzhiti-message-container";
      el.className = "yanzhiti-message-container";
      document.body.appendChild(el);
    }
    return el as HTMLDivElement;
  };

  const renderItems = (items: MessageItem[]) => {
    const container = ensureContainer();
    let root = (container as any).__messageRoot as Root | undefined;
    if (!root) {
      root = createRoot(container);
      (container as any).__messageRoot = root;
    }
    root.render(
      <MessageRenderer items={items} onClose={(id: any) => {
        const next = itemsRef.current.filter((i) => i.id !== id);
        itemsRef.current = next;
        renderItems(next);
      }} />,
    );
  };

  const itemsRef: { current: MessageItem[] } = { current: [] };
  let idc = 0;

  const open = (config: MessageOptions) => {
    const id = ++idc;
    const duration = config.duration ?? (config.type === "loading" ? 0 : 3);
    const item: MessageItem = { ...config, id, duration };
    itemsRef.current = [...itemsRef.current, item];
    renderItems(itemsRef.current);
    if (duration > 0) {
      window.setTimeout(() => {
        itemsRef.current = itemsRef.current.filter((i) => i.id !== id);
        renderItems(itemsRef.current);
      }, duration * 1000);
    }
  };

  return {
    success: (content: any, duration?: number) =>
      open(typeof content === "object" && "content" in content ? { type: "success", content: String((content as any).content ?? ""), key: (content as any).key, duration: (content as any).duration } : { type: "success", content: ((content ?? "") as any), duration }),
    error: (content: any, duration?: number) =>
      open(typeof content === "object" && "content" in content ? { type: "error", content: String((content as any).content ?? ""), key: (content as any).key, duration: (content as any).duration } : { type: "error", content: ((content ?? "") as any), duration }),
    warning: (content: any, duration?: number) =>
      open(typeof content === "object" && "content" in content ? { type: "warning", content: String((content as any).content ?? ""), key: (content as any).key, duration: (content as any).duration } : { type: "warning", content: ((content ?? "") as any), duration }),
    info: (content: any, duration?: number) =>
      open(typeof content === "object" && "content" in content ? { type: "info", content: String((content as any).content ?? ""), key: (content as any).key, duration: (content as any).duration } : { type: "info", content: ((content ?? "") as any), duration }),
    loading: (content: any, duration?: number) =>
      open(typeof content === "object" && "content" in content ? { type: "loading", content: String((content as any).content ?? ""), key: (content as any).key, duration: (content as any).duration } : { type: "loading", content: ((content ?? "") as any), duration }),
    open,
    destroy: () => {
      itemsRef.current = [];
      renderItems([]);
    },
  };
}

export const message: any = {
  success: (c: React.ReactNode, d?: number) => getStaticApi().success(c, d),
  error: (c: React.ReactNode, d?: number) => getStaticApi().error(c, d),
  warning: (c: React.ReactNode, d?: number) => getStaticApi().warning(c, d),
  info: (c: React.ReactNode, d?: number) => getStaticApi().info(c, d),
  loading: (c: React.ReactNode, d?: number) => getStaticApi().loading(c, d),
  open: (cfg: MessageOptions) => getStaticApi().open(cfg),
  destroy: () => getStaticApi().destroy(),
};

/** Hook 形式：const [messageApi] = message.useMessage() */
message.useMessage = function useMessage(): [MessageInstance, React.ReactElement] {
  const [api] = React.useState<MessageInstance>(() => createContextHolder());
  return [api, React.createElement(React.Fragment)];
};
