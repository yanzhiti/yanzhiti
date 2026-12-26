# -*- coding: utf-8 -*-
"""Track D: record the user's actions inside an embedded browser.

A headed Chromium window is opened for the user.  An init script is injected
into every page so that clicks, inputs and navigations are reported back to
the recorder through an exposed binding.  Nothing is replayed here; this
module only observes.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from .models import RecordedEvent
from .selector import mask_value, pick_best_selector, rank_selectors


logger = logging.getLogger(__name__)


BINDING_NAME = "__yzRecorderEmit"


# Injected into every frame. Pure DOM, no dependencies.
PAGE_SCRIPT = """
(() => {
  if (window.__yzRecorderInstalled) return;
  window.__yzRecorderInstalled = true;

  const emit = (payload) => {
    try {
      if (typeof window.__yzRecorderEmit === 'function') {
        window.__yzRecorderEmit(payload);
      }
    } catch (e) { /* never break the page */ }
  };

  const RANDOM = [
    /^css-[a-z0-9]+$/i, /^sc-[a-zA-Z0-9]{5,}$/, /^_[a-zA-Z0-9]{5,}$/,
    /^jsx-\\d+$/, /^[a-zA-Z0-9]{8,}$/
  ];
  const isRandom = (s) => !s || RANDOM.some((r) => r.test(s));

  const cssEscape = (v) => (window.CSS && CSS.escape)
    ? CSS.escape(v) : String(v).replace(/["\\\\]/g, '\\\\$&');

  const labelOf = (el) => {
    if (!el) return '';
    const aria = el.getAttribute && el.getAttribute('aria-label');
    if (aria) return aria.trim().slice(0, 60);
    const ph = el.getAttribute && el.getAttribute('placeholder');
    if (ph) return ph.trim().slice(0, 60);
    const title = el.getAttribute && el.getAttribute('title');
    if (title) return title.trim().slice(0, 60);
    if (el.id) {
      const lab = document.querySelector(
        'label[for="' + cssEscape(el.id) + '"]');
      if (lab && lab.textContent) return lab.textContent.trim().slice(0, 60);
    }
    const text = (el.innerText || el.textContent || '').trim();
    if (text && text.length <= 40) return text;
    const name = el.getAttribute && el.getAttribute('name');
    return name ? name.trim().slice(0, 60) : '';
  };

  const candidatesOf = (el) => {
    const out = [];
    if (!el || !el.getAttribute) return out;
    const testAttrs = ['data-testid', 'data-test-id', 'data-test', 'data-cy'];
    for (const a of testAttrs) {
      const v = el.getAttribute(a);
      if (v) out.push('[' + a + '="' + v + '"]');
    }
    if (el.id && !isRandom(el.id)) out.push('#' + cssEscape(el.id));
    const aria = el.getAttribute('aria-label');
    if (aria) out.push('[aria-label="' + aria + '"]');
    const nm = el.getAttribute('name');
    if (nm) {
      out.push(el.tagName.toLowerCase() + '[name="' + cssEscape(nm) + '"]');
    }
    const role = el.getAttribute('role') || implicitRole(el);
    const lb = labelOf(el);
    if (role && lb) out.push('role=' + role + '[name="' + lb + '"]');
    const txt = (el.innerText || '').trim();
    if (txt && txt.length <= 40) out.push('text="' + txt + '"');
    out.push(cssPath(el));
    return out.filter(Boolean);
  };

  const implicitRole = (el) => {
    const tag = (el.tagName || '').toLowerCase();
    if (tag === 'button') return 'button';
    if (tag === 'a') return 'link';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      if (t === 'checkbox') return 'checkbox';
      if (t === 'radio') return 'radio';
      if (['button', 'submit', 'reset'].indexOf(t) >= 0) return 'button';
      return 'textbox';
    }
    return '';
  };

  const cssPath = (el) => {
    const parts = [];
    let node = el;
    let depth = 0;
    while (node && node.nodeType === 1 && depth < 3) {
      let seg = node.tagName.toLowerCase();
      const cls = (node.className && typeof node.className === 'string')
        ? node.className.trim().split(/\\s+/).filter((c) => !isRandom(c))
        : [];
      if (cls.length) seg += '.' + cssEscape(cls[0]);
      parts.unshift(seg);
      node = node.parentElement;
      depth += 1;
    }
    return parts.join(' > ');
  };

  const base = (el, kind) => ({
    kind: kind,
    url: location.href,
    title: document.title || '',
    role: el ? (el.getAttribute('role') || implicitRole(el)) : '',
    label: labelOf(el),
    selector_candidates: candidatesOf(el),
    tag: el ? (el.tagName || '').toLowerCase() : '',
    field_name: el && el.getAttribute ? (el.getAttribute('name') || '') : '',
    field_type: el && el.getAttribute ? (el.getAttribute('type') || '') : '',
    ts: Date.now() / 1000
  });

  document.addEventListener('click', (ev) => {
    const el = ev.target;
    if (!el || el.nodeType !== 1) return;
    emit(base(el, 'click'));
  }, true);

  document.addEventListener('change', (ev) => {
    const el = ev.target;
    if (!el || el.nodeType !== 1) return;
    const tag = (el.tagName || '').toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'password') {
      const p = base(el, 'input');
      p.value = '';
      p.is_password = true;
      emit(p);
      return;
    }
    const payload = base(el, tag === 'select' ? 'select' : 'input');
    payload.value = String(el.value == null ? '' : el.value).slice(0, 300);
    emit(payload);
  }, true);

  document.addEventListener('submit', (ev) => {
    emit(base(ev.target, 'submit'));
  }, true);

  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' || ev.key === 'Escape' || ev.key === 'Tab') {
      const p = base(ev.target, 'keypress');
      p.value = ev.key;
      emit(p);
    }
  }, true);

  let lastUrl = location.href;
  const reportNav = () => {
    if (location.href === lastUrl) return;
    lastUrl = location.href;
    emit({
      kind: 'navigate', url: location.href, title: document.title || '',
      selector_candidates: [], ts: Date.now() / 1000
    });
  };
  const wrap = (fn) => function () {
    const r = fn.apply(this, arguments);
    setTimeout(reportNav, 0);
    return r;
  };
  history.pushState = wrap(history.pushState);
  history.replaceState = wrap(history.replaceState);
  window.addEventListener('popstate', reportNav);
  window.addEventListener('hashchange', reportNav);

  emit({
    kind: 'navigate', url: location.href, title: document.title || '',
    selector_candidates: [], ts: Date.now() / 1000
  });
})();
"""


class BrowserRecorder:
    """Own one headed browser used to record a demonstration."""

    def __init__(self, session_id: str) -> None:
        """Initialise the recorder.

        Args:
            session_id: Session this recorder feeds.
        """
        self.session_id = session_id
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._events: list[RecordedEvent] = []
        self._seq = 0
        self._masked = 0
        self._lock = asyncio.Lock()
        self._running = False

    @property
    def running(self) -> bool:
        """Return True while the browser is open."""
        return self._running

    @property
    def masked_count(self) -> int:
        """Return how many sensitive fields were skipped."""
        return self._masked

    async def start(self, url: str = "") -> None:
        """Launch the browser and install the recording hooks.

        Args:
            url: Optional page to open first.

        Raises:
            RuntimeError: When Playwright is unavailable.
        """
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover - env dependent
            raise RuntimeError(
                "浏览器录制需要 Playwright，请先安装：pip install playwright "
                "&& playwright install chromium",
            ) from exc

        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=False)
        self._context = await self._browser.new_context()
        await self._context.expose_binding(
            BINDING_NAME,
            lambda source, payload: self._on_event(payload),
        )
        await self._context.add_init_script(PAGE_SCRIPT)
        self._page = await self._context.new_page()
        self._running = True
        if url:
            try:
                await self._page.goto(url, wait_until="domcontentloaded")
            except Exception as exc:
                logger.warning("Recorder failed to open %s: %s", url, exc)

    def _on_event(self, payload: Any) -> None:
        """Handle one event reported by the page script."""
        if not isinstance(payload, dict):
            return
        try:
            self._events.append(self._build_event(payload))
        except Exception as exc:  # never break the page
            logger.debug("Recorder dropped an event: %s", exc)

    def _build_event(self, payload: dict) -> RecordedEvent:
        """Convert a raw page payload into a RecordedEvent."""
        candidates = rank_selectors(
            [str(c) for c in (payload.get("selector_candidates") or [])],
        )
        selector = pick_best_selector(candidates)
        kind = str(payload.get("kind") or "click")

        value = str(payload.get("value") or "")
        masked = False
        if kind in ("input", "select", "keypress"):
            if payload.get("is_password"):
                value, masked = "***", True
            else:
                value, masked = mask_value(
                    value,
                    name=str(payload.get("field_name") or ""),
                    field_type=str(payload.get("field_type") or ""),
                    label=str(payload.get("label") or ""),
                    selector=selector,
                )
        if masked:
            self._masked += 1

        event = RecordedEvent(
            session_id=self.session_id,
            seq=self._seq,
            ts=float(payload.get("ts") or time.time()),
            source="browser",
            kind=kind,  # type: ignore[arg-type]
            url=str(payload.get("url") or ""),
            title=str(payload.get("title") or ""),
            selector=selector,
            selector_candidates=candidates[:5],
            role=str(payload.get("role") or ""),
            label=str(payload.get("label") or ""),
            value=value,
            value_masked=masked,
        )
        self._seq += 1
        return event

    async def drain(self) -> list[RecordedEvent]:
        """Return and clear the buffered events."""
        async with self._lock:
            buffered = self._events
            self._events = []
        return buffered

    async def screenshot(self, path: str) -> bool:
        """Capture the current page.

        Args:
            path: Destination file path.

        Returns:
            True on success.
        """
        if not self._page:
            return False
        try:
            await self._page.screenshot(path=path, full_page=False)
            return True
        except Exception as exc:
            logger.warning("Recorder screenshot failed: %s", exc)
            return False

    async def stop(self) -> list[RecordedEvent]:
        """Close the browser and return any remaining events."""
        self._running = False
        remaining = await self.drain()
        for closer in (self._context, self._browser):
            try:
                if closer is not None:
                    await closer.close()
            except Exception:
                pass
        try:
            if self._playwright is not None:
                await self._playwright.stop()
        except Exception:
            pass
        self._context = None
        self._browser = None
        self._page = None
        self._playwright = None
        return remaining


class BrowserRecorderRegistry:
    """Track the live browser recorders keyed by session id."""

    def __init__(self) -> None:
        """Create an empty registry."""
        self._recorders: dict[str, BrowserRecorder] = {}

    def get(self, session_id: str) -> BrowserRecorder | None:
        """Return the recorder of a session, if any."""
        return self._recorders.get(session_id)

    async def start(self, session_id: str, url: str = "") -> BrowserRecorder:
        """Start (or reuse) a recorder for a session.

        Args:
            session_id: Owning session.
            url: Optional first page.

        Returns:
            The running recorder.
        """
        existing = self._recorders.get(session_id)
        if existing is not None and existing.running:
            return existing
        recorder = BrowserRecorder(session_id)
        await recorder.start(url)
        self._recorders[session_id] = recorder
        return recorder

    async def stop(self, session_id: str) -> list[RecordedEvent]:
        """Stop a recorder and return its trailing events."""
        recorder = self._recorders.pop(session_id, None)
        if recorder is None:
            return []
        return await recorder.stop()


registry = BrowserRecorderRegistry()
