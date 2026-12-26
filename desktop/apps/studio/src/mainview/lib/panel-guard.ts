/**
 * 注入到面板网页里的守卫脚本（每个文档生命周期都重新注入一次）。
 *
 * 为什么需要：Electrobun 2.0.6 没有接管 WebView2 的 `NewWindowRequested`，页面里的
 * `window.open` / `target="_blank"` 会直接建出一个原生顶层窗口 —— 它没有应用外壳、
 * 不随页签关闭，某些环境下还会被交给系统浏览器。这里在页面侧先把请求截下来，
 * 通过 host-message 交给主进程，由门禁决定落点（同页签 / 面板内新标签 / 拒绝）。
 *
 * 失败关闭：拿不到 host 通道时也必须 `preventDefault` —— 宁可什么都不开，也不弹窗。
 */
export const PANEL_GUARD_SCRIPT = String.raw`
(function () {
  if (window.__yanzhitiPanelGuard) return;
  window.__yanzhitiPanelGuard = true;

  var send = function (payload) {
    try {
      if (typeof window.__electrobunSendToHost === "function") {
        window.__electrobunSendToHost(payload);
        return true;
      }
    } catch (error) {
      /* 通道不可用时按"拒绝"处理 */
    }
    return false;
  };

  var absolute = function (raw) {
    try {
      return new URL(String(raw || ""), location.href).href;
    } catch (error) {
      return "";
    }
  };

  var notify = function (url, via, gesture) {
    var target = absolute(url);
    if (!target) return false;
    return send({ kind: "panel-popup", url: target, via: via, gesture: gesture !== false });
  };

  /**
   * 脚本主动弹窗（没有用户手势）按浏览器的弹窗拦截规则丢弃 —— 否则广告 / 统计
   * iframe 会在页面加载时刷出一堆面板页签，把用户正在看的页面顶走。
   * 点击链接触发的 window.open 仍处于 transient activation 内，会正常上报。
   *
   * 为什么不直接用 navigator.userActivation.isActive：WebView2 里这个标志在
   * 自动化 / 长驻页面中会长期保持 true（实测闲置 60s 以上仍为 true），广告脚本
   * 会因此把面板刷满页签。这里自己记账：只有最近 3s 内发生过真实输入才算手势。
   */
  var lastGestureAt = 0;
  var noteGesture = function (event) {
    if (event && event.isTrusted === false) return; // 合成事件不算用户手势
    lastGestureAt = Date.now();
  };
  window.addEventListener("pointerdown", noteGesture, true);
  window.addEventListener("keydown", noteGesture, true);
  window.addEventListener("touchstart", noteGesture, true);

  var hasGesture = function () {
    return Date.now() - lastGestureAt < 3000;
  };

  // 1) window.open：不建原生窗口，交给主进程决定落点。
  try {
    window.open = function (url) {
      if (url == null || String(url) === "") return null; // window.open() = about:blank，不建空窗口
      notify(url, "window.open", hasGesture());
      return null;
    };
  } catch (error) {
    /* 页面已锁定 window.open 时只能靠主进程的 target 兜底 */
  }

  // 2) target=_blank / 命名目标（含中键点击）。
  var handleClick = function (event) {
    if (event.defaultPrevented) return;
    if (event.button !== 0 && event.button !== 1) return;
    // Ctrl/Cmd+点击由内置 preload 的 new-window-open 事件处理，避免重复上报。
    if (event.ctrlKey || event.metaKey) return;
    var node = event.target;
    if (!node || typeof node.closest !== "function") return;
    var anchor = node.closest("a[href]");
    if (!anchor) return;
    var target = String(anchor.getAttribute("target") || "").toLowerCase();
    if (!target || target === "_self" || target === "_parent" || target === "_top") return;
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    notify(anchor.href, "anchor-target", true);
  };
  window.addEventListener("click", handleClick, true);
  window.addEventListener("auxclick", handleClick, true);

  // 3) <form target="_blank">
  window.addEventListener(
    "submit",
    function (event) {
      var form = event.target;
      if (!form || form.tagName !== "FORM") return;
      var target = String(form.getAttribute("target") || "").toLowerCase();
      if (!target || target === "_self" || target === "_parent" || target === "_top") return;
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation();
      notify(form.getAttribute("action") || location.href, "form-target", true);
    },
    true,
  );
})();
`;
