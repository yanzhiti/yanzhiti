import { useCallback, useEffect, useRef, useState } from "react";
import { MessageSquarePlusIcon, MessagesSquareIcon } from "lucide-react";

import { selectionQuoteTarget, type SelectionQuote } from "@lib/selection-quote";
import { useT } from "@stores/ui-lang";

/** 工具条的估算尺寸（px）：只参与居中 / 翻转的几何计算，clamp 保证极端选区也不出视口。 */
const TOOLBAR_W = 240;
const TOOLBAR_H = 36;
/** 工具条与选区 / 视口边缘的最小间距。 */
const MARGIN = 8;

/**
 * 会话内划词引用的浮动工具条：在消息正文（[data-quote-root]）里选中一段文字后
 * 浮出「添加到会话 / 添加到新会话」两个动作，动作本身由父级（agent-screen）接通。
 *
 * 显示与隐藏完全由 document 的 selectionchange 驱动（与 message.tsx 的
 * hasSelectionIn 同一写法），选区必须完整落在某条消息里才显示 —— 归属校验
 * 在 selectionQuoteTarget 里，这里只管取结果与定位。
 * 不用 portal：position: fixed 以视口坐标定位，挂在会话视图顶层就够了。
 */
export function SelectionQuoteToolbar({
  onAddToConversation,
  onAddToNewSession,
}: {
  onAddToConversation: (quote: { text: string; messageId: string | null }) => void;
  onAddToNewSession: (quote: { text: string; messageId: string | null }) => void;
}) {
  const t = useT();
  const [target, setTarget] = useState<SelectionQuote | null>(null);
  const toolbarRef = useRef<HTMLDivElement>(null);

  const hide = useCallback(() => setTarget(null), []);

  // 选区变化 → 有效则记录并显示，无效（折叠 / 不在任何消息里 / 跨消息）则隐藏。
  useEffect(() => {
    const onSelectionChange = () => setTarget(selectionQuoteTarget());
    document.addEventListener("selectionchange", onSelectionChange);
    return () => document.removeEventListener("selectionchange", onSelectionChange);
  }, []);

  // 在工具条外按下鼠标即隐藏；工具条内部按下不隐藏，否则按钮还没等到 click 就被拆掉了。
  useEffect(() => {
    const onMouseDown = (event: MouseEvent) => {
      const node = event.target as Node | null;
      if (node && toolbarRef.current?.contains(node)) return;
      hide();
    };
    document.addEventListener("mousedown", onMouseDown);
    return () => document.removeEventListener("mousedown", onMouseDown);
  }, [hide]);

  // 滚动即隐藏：消息列表在 .thread-scroll 容器里滚，scroll 事件不冒泡，
  // 必须 capture 才能在 document 上收到任何内层容器的滚动。
  useEffect(() => {
    const onScroll = () => hide();
    document.addEventListener("scroll", onScroll, { capture: true });
    return () => document.removeEventListener("scroll", onScroll, { capture: true });
  }, [hide]);

  // Esc 关掉；窗口 resize 后选区矩形已不可信，直接隐藏比重算简单可靠。
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") hide();
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", hide);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", hide);
    };
  }, [hide]);

  if (!target) return null;

  // 横向以选区矩形中心对齐并 clamp 在视口内；纵向优先放选区上方，不够放翻到下方。
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const left = Math.max(
    MARGIN,
    Math.min(target.rect.left + target.rect.width / 2 - TOOLBAR_W / 2, vw - TOOLBAR_W - MARGIN),
  );
  const above = target.rect.top - MARGIN - TOOLBAR_H;
  const top =
    above >= MARGIN
      ? above
      : Math.min(target.rect.bottom + MARGIN, Math.max(MARGIN, vh - TOOLBAR_H - MARGIN));

  /** 点按钮：先取选中文本与来源消息 id 再隐藏，然后交给父级回调。 */
  const run = (action: (quote: { text: string; messageId: string | null }) => void) => {
    action({ text: target.text, messageId: target.messageId });
    hide();
  };

  return (
    <div
      ref={toolbarRef}
      className="selection-quote-toolbar"
      style={{ left: `${left}px`, top: `${top}px` }}
    >
      {/* onMouseDown preventDefault：浏览器默认在 mousedown 时清掉文档选区，那会先触发
          selectionchange → 工具条在 click 响应之前就被拆掉，按钮永远点不到。 */}
      <button
        type="button"
        className="selection-quote-btn"
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => run(onAddToConversation)}
      >
        <MessagesSquareIcon size={13} aria-hidden />
        {t("agent.quote.addToConversation")}
      </button>
      <button
        type="button"
        className="selection-quote-btn"
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => run(onAddToNewSession)}
      >
        <MessageSquarePlusIcon size={13} aria-hidden />
        {t("agent.quote.addToNewConversation")}
      </button>
    </div>
  );
}
