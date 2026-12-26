import { useState, useEffect, useCallback, useRef, useDeferredValue, useMemo, type ChangeEvent } from "react";
import { Dropdown, Tooltip, Switch, Modal, Checkbox } from "@/components/ui";
import { useAppMessage } from "../../../hooks/useAppMessage";
import {
  CheckOutlined,
  LoadingOutlined,
  SearchOutlined,
  CloseCircleFilled,
  DownOutlined,
  UpOutlined,
  AppstoreOutlined,
  ThunderboltOutlined,
  LockOutlined,
  NodeIndexOutlined,
  StarOutlined,
  StarFilled,
  CopyOutlined,
} from "@/components/ui/icons";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { providerApi } from "../../../api/modules/provider";
import type { ProviderInfo, ActiveModelsInfo, ModelSlotConfig } from "../../../api/types";
import { useAgentStore } from "../../../stores/agentStore";
import { confirmFreeModelSwitch } from "@/utils/freeModelSwitchWarning";
import { ProviderIcon } from "../../Settings/Models/components/ProviderIconComponent";
import ModelsModal from "../../../components/ModelsModal";
import {
  isAutoModeEnabled,
  setAutoModeEnabled as persistAutoMode,
  AUTO_MODE_CHANGED_EVENT,
} from "../hooks/autoMode";
import { invalidateActiveModelsCache } from "../hooks/activeModelsCache";
import styles from "./index.module.less";

// ── Recently used models (localStorage cache) ──────────────────
const RECENT_MODELS_KEY = "yanzhiti_recent_models";
const RECENT_MODELS_MAX = 5;

interface RecentModelEntry {
  providerId: string;
  modelId: string;
  modelName: string;
  providerName: string;
  ts: number;
}

function loadRecentModels(): RecentModelEntry[] {
  try {
    const raw = localStorage.getItem(RECENT_MODELS_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
}

function saveRecentModel(entry: RecentModelEntry): void {
  const list = loadRecentModels().filter(
    (r) => !(r.providerId === entry.providerId && r.modelId === entry.modelId),
  );
  list.unshift(entry);
  try {
    localStorage.setItem(
      RECENT_MODELS_KEY,
      JSON.stringify(list.slice(0, RECENT_MODELS_MAX)),
    );
  } catch {
    // localStorage full – ignore
  }
}

// ── Search highlight: wrap matched substring with <mark> ────────
function highlightMatch(text: string, query: string): React.ReactNode {
  if (!query) return text;
  const lower = text.toLowerCase();
  const idx = lower.indexOf(query.toLowerCase());
  if (idx < 0) return text;
  return (
    <>
      {text.slice(0, idx)}
      <mark className="hl-match">{text.slice(idx, idx + query.length)}</mark>
      {text.slice(idx + query.length)}
    </>
  );
}

// ── Fuzzy & pinyin search helpers ───────────────────────────────
/** Fuzzy match: query chars appear in order (not necessarily contiguous) */
function fuzzyMatch(text: string, query: string): boolean {
  if (!query) return true;
  const t = text.toLowerCase();
  const q = query.toLowerCase();
  let qi = 0;
  for (let ti = 0; ti < t.length && qi < q.length; ti++) {
    if (t[ti] === q[qi]) qi++;
  }
  return qi === q.length;
}

/** Minimal pinyin initial map for common Chinese chars in model/provider names */
const PINYIN_MAP: Record<string, string> = {
  智: "z", 谱: "p", 清: "q", 言: "y", 月: "y", 之: "z", 暗: "a", 面: "m",
  百: "b", 川: "c", 零: "l", 一: "y", 万: "w", 维: "w", 阿里: "al", 腾: "t",
  讯: "x", 飞: "f", 星: "x", 火: "h", 山: "s", 海: "h", 深: "s", 度: "d",
  跃: "y", 字: "z", 节: "j", 跳: "t", 动: "d", 商: "s", 汤: "t", 科: "k",
  大: "d", 模: "m", 型: "x", 开: "k", 放: "f", 免: "m", 费: "f",
};

function pinyinInitials(text: string): string {
  let result = "";
  for (const ch of text) {
    if (/[a-zA-Z0-9]/.test(ch)) {
      result += ch.toLowerCase();
    } else if (PINYIN_MAP[ch]) {
      result += PINYIN_MAP[ch];
    }
  }
  return result;
}

/** Combined search: substring OR fuzzy OR pinyin-initial match */
function searchMatch(text: string, query: string): boolean {
  if (!query) return true;
  const lower = text.toLowerCase();
  const q = query.toLowerCase();
  return (
    lower.includes(q) ||           // exact substring
    fuzzyMatch(lower, q) ||         // fuzzy (chars in order)
    pinyinInitials(text).includes(q) // pinyin initials
  );
}

/** Search relevance score: lower = better match */
function searchScore(text: string, query: string): number {
  if (!query) return 0;
  const lower = text.toLowerCase();
  const q = query.toLowerCase();
  if (lower === q) return 0;           // exact match
  if (lower.startsWith(q)) return 1;   // prefix match
  const idx = lower.indexOf(q);
  if (idx === 0) return 2;             // substring at start
  if (idx > 0) return 3;              // substring elsewhere
  if (fuzzyMatch(lower, q)) return 4;  // fuzzy match
  if (pinyinInitials(text).includes(q)) return 5; // pinyin
  return 6;                            // no match (shouldn't reach here)
}

// ── Favorited models (localStorage) ─────────────────────────────
const FAVORITES_KEY = "yanzhiti_favorite_models";

interface FavoriteModelEntry {
  providerId: string;
  modelId: string;
  modelName: string;
  providerName: string;
}

function loadFavorites(): FavoriteModelEntry[] {
  try {
    const raw = localStorage.getItem(FAVORITES_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch { return []; }
}

function saveFavorites(list: FavoriteModelEntry[]): void {
  try {
    localStorage.setItem(FAVORITES_KEY, JSON.stringify(list));
  } catch { /* ignore */ }
}

function toggleFavorite(entry: FavoriteModelEntry): FavoriteModelEntry[] {
  const list = loadFavorites();
  const idx = list.findIndex((f) => f.providerId === entry.providerId && f.modelId === entry.modelId);
  if (idx >= 0) {
    list.splice(idx, 1);
  } else {
    list.push(entry);
  }
  saveFavorites(list);
  return list;
}

function isFavorited(providerId: string, modelId: string): boolean {
  return loadFavorites().some((f) => f.providerId === providerId && f.modelId === modelId);
}

function formatRelativeTime(ts: number): string {
  const diff = Date.now() - ts;
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes}分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}小时前`;
  const days = Math.floor(hours / 24);
  return `${days}天前`;
}

// ── Collapsed providers persistence (localStorage) ──────────────
const COLLAPSED_KEY = "yanzhiti_collapsed_providers";

function loadCollapsedProviders(): Set<string> {
  try {
    const raw = localStorage.getItem(COLLAPSED_KEY);
    if (raw) {
      const arr: string[] = JSON.parse(raw);
      return new Set(arr);
    }
  } catch { /* ignore */ }
  return new Set();
}

function saveCollapsedProviders(set: Set<string>): void {
  try {
    localStorage.setItem(COLLAPSED_KEY, JSON.stringify([...set]));
  } catch { /* ignore */ }
}

// ── Search history (localStorage) ──────────────────────────────
const SEARCH_HISTORY_KEY = "yanzhiti_search_history";
const SEARCH_HISTORY_MAX = 8;

function loadSearchHistory(): string[] {
  try {
    const raw = localStorage.getItem(SEARCH_HISTORY_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch { return []; }
}

function saveSearchHistory(query: string): void {
  if (!query.trim()) return;
  try {
    const prev = loadSearchHistory().filter((q) => q !== query.trim());
    prev.unshift(query.trim());
    localStorage.setItem(SEARCH_HISTORY_KEY, JSON.stringify(prev.slice(0, SEARCH_HISTORY_MAX)));
  } catch { /* ignore */ }
}

// ── Flat navigable item for keyboard navigation ─────────────────
interface FlatNavItem {
  type: "provider" | "model" | "recent";
  providerId: string;
  modelId?: string;
  modelName?: string;
  providerName?: string;
}

interface EligibleProvider {
  id: string;
  name: string;
  base_url?: string;
  models: ProviderInfo["models"];
  extra_models: ProviderInfo["extra_models"];
  is_custom: boolean;
  is_free_tier: boolean;
}

export default function ModelSelector() {
  const { t } = useTranslation();
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [activeModels, setActiveModels] = useState<ActiveModelsInfo | null>(
    null,
  );
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [open, setOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [autoModeEnabled, setAutoModeEnabled] = useState(isAutoModeEnabled());
  // Fusion (multi-model ensemble) mode state
  const [fusionEnabled, setFusionEnabled] = useState(false);
  const [expertDraft, setExpertDraft] = useState<ModelSlotConfig[]>([]);
  const [expertOpen, setExpertOpen] = useState(false);
  // Collapsible provider groups: track which providers are collapsed
  const [collapsedProviders, setCollapsedProviders] = useState<Set<string>>(
    new Set(),
  );
  // Quick filter tag: "all" | "free" | "vision"
  const [filterTag, setFilterTag] = useState<"all" | "free" | "vision">("all");
  const savingRef = useRef(false);
  const searchInputRef = useRef<HTMLInputElement>(null);
  // Ref for searchQuery to avoid stale closure in handleKeyDown
  const searchQueryRef = useRef(searchQuery);
  searchQueryRef.current = searchQuery;
  // Search history
  const [searchHistory, setSearchHistory] = useState<string[]>(loadSearchHistory);
  const [searchFocused, setSearchFocused] = useState(false);
  const [panelPulse, setPanelPulse] = useState(false);
  const [selectFlashKey, setSelectFlashKey] = useState<string | null>(null);
  const [placeholderHint, setPlaceholderHint] = useState(0);
  // Recently used models
  const [recentModels, setRecentModels] = useState<RecentModelEntry[]>(loadRecentModels);
  // Favorited (pinned) models
  const [favorites, setFavorites] = useState<FavoriteModelEntry[]>(loadFavorites);
  // Keyboard navigation: index into flatItemsRef
  const [focusedIndex, setFocusedIndex] = useState(-1);
  // Auto-scroll ref for active model item
  const activeModelRef = useRef<HTMLDivElement>(null);
  // Context menu state for right-click on model/provider items
  const [contextMenu, setContextMenu] = useState<{
    x: number;
    y: number;
    type: "model" | "provider";
    providerId: string;
    providerName: string;
    modelId?: string;
    modelName?: string;
  } | null>(null);
  const contextMenuRef = useRef<HTMLDivElement>(null);

  // Close context menu on any click outside, scroll, or contextmenu outside
  useEffect(() => {
    if (!contextMenu) return;
    const close = () => setContextMenu(null);
    window.addEventListener("click", close);
    window.addEventListener("scroll", close, true);
    const handleContextMenu = (e: MouseEvent) => {
      if (contextMenuRef.current && !contextMenuRef.current.contains(e.target as Node)) {
        close();
      }
    };
    window.addEventListener("contextmenu", handleContextMenu);
    return () => {
      window.removeEventListener("click", close);
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("contextmenu", handleContextMenu);
    };
  }, [contextMenu]);

  // Adjust context menu position to stay within viewport
  useEffect(() => {
    if (!contextMenu || !contextMenuRef.current) return;
    const el = contextMenuRef.current;
    const rect = el.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let { x, y } = contextMenu;
    if (x + rect.width > vw) x = vw - rect.width - 8;
    if (y + rect.height > vh) y = vh - rect.height - 8;
    if (x < 0) x = 8;
    if (y < 0) y = 8;
    if (x !== contextMenu.x || y !== contextMenu.y) {
      setContextMenu({ ...contextMenu, x, y });
    }
  }, [contextMenu]);

  // Flat navigable items for keyboard navigation
  const flatItemsRef = useRef<FlatNavItem[]>([]);
  // Ref for list container to reset scroll on search
  const listContainerRef = useRef<HTMLDivElement>(null);
  // Refs for stable callback access to latest values
  const displayProvidersRef = useRef<EligibleProvider[]>([]);
  const activeProviderIdRef = useRef<string | undefined>(undefined);
  const location = useLocation();
  const { selectedAgent } = useAgentStore();
  const { message } = useAppMessage();

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const [provData, activeData] = await Promise.all([
        providerApi.listProviders(),
        providerApi.getActiveModels({
          scope: "effective",
          agent_id: selectedAgent,
        }),
      ]);
      if (Array.isArray(provData)) setProviders(provData);
      if (activeData) {
        setActiveModels(activeData);
        const fusion = activeData.fusion_models ?? [];
        setFusionEnabled(fusion.length > 0);
        setExpertDraft(fusion);
      }
    } catch (err) {
      console.error("ModelSelector: failed to load data", err);
    } finally {
      setLoading(false);
    }
  }, [selectedAgent]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  // Re-sync active model whenever the route switches back to /chat
  const prevPathRef = useRef(location.pathname);
  useEffect(() => {
    const prev = prevPathRef.current;
    const curr = location.pathname;
    prevPathRef.current = curr;
    const comingToChat = curr.startsWith("/chat") && !prev.startsWith("/chat");
    if (comingToChat) {
      providerApi
        .getActiveModels({
          scope: "effective",
          agent_id: selectedAgent,
        })
        .then((activeData) => {
          if (activeData) setActiveModels(activeData);
        })
        .catch(() => {});
    }
  }, [location.pathname, selectedAgent]);

  // Cross-component sync: listen for Auto Mode changes dispatched
  // from other UI (e.g. Settings page) so the switch stays in sync
  // without requiring a page refresh.
  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent).detail;
      if (typeof detail?.enabled === "boolean") {
        setAutoModeEnabled(detail.enabled);
      }
    };
    window.addEventListener(AUTO_MODE_CHANGED_EVENT, handler);
    return () => window.removeEventListener(AUTO_MODE_CHANGED_EVENT, handler);
  }, []);

  // Eligible providers: configured + has models
  const eligibleProviders: EligibleProvider[] = providers
    .filter((p) => {
      const hasModels =
        (p.models?.length ?? 0) + (p.extra_models?.length ?? 0) > 0;
      if (!hasModels) return false;
      if (p.require_api_key === false) return !!p.base_url;
      if (p.is_custom) return !!p.base_url;
      if (p.require_api_key ?? true) return !!p.api_key;
      return true;
    })
    .map((p) => ({
      id: p.id,
      name: p.name,
      base_url: p.base_url,
      // 合并静态 catalog 与实时发现的模型时按 model.id 去重：
      // KILO 等 support_model_discovery 的 provider 会在 p.models(静态) 与
      // p.extra_models(实时发现) 同时出现 kilo-auto/free，不去重会触发 React
      // "same key" 警告。实时发现优先保留。
      models: (() => {
        const seen = new Set<string>();
        const out: typeof p.models = [];
        for (const m of [...(p.extra_models ?? []), ...(p.models ?? [])]) {
          if (m.id && seen.has(m.id)) continue;
          if (m.id) seen.add(m.id);
          out.push(m);
        }
        return out;
      })(),
      extra_models: p.extra_models ?? [],
      is_custom: Boolean(p.is_custom),
      is_free_tier: Boolean(p.is_free_tier ?? p.meta?.is_free_tier),
    }));

  // All configured providers (including free-tier) show their full model
  // list so users can manually pick any available model — consistent with
  // the Settings page. When Auto Mode is ON, model rows are rendered as
  // "locked" (auto-scheduled) so users still understand the distinction.
  const displayProviders: EligibleProvider[] = eligibleProviders
    .filter((p) => p.models.length > 0);

  // Keep refs in sync for stable callback access
  displayProvidersRef.current = displayProviders;

  // Derived from active models state; declared BEFORE the memoized
  // callbacks below so they don't hit a temporal-dead-zone ReferenceError.
  const activeProviderId = activeModels?.active_llm?.provider_id;
  const activeModelId = activeModels?.active_llm?.model;

  // Filter providers/models by search query (substring + fuzzy + pinyin) + quick filter tag, then sort active provider first
  // Use deferred search value to avoid jank when typing fast with 160+ models
  const trimmedSearch = searchQuery.trim();
  const deferredSearch = useDeferredValue(trimmedSearch);
  const filteredProviders = useMemo(() => {
    let base = deferredSearch
      ? displayProviders
          .map((p) => ({
            ...p,
            models: p.models.filter(
              (m) =>
                searchMatch(m.name || m.id, deferredSearch) ||
                searchMatch(p.name, deferredSearch),
            ),
          }))
          .filter((p) => p.models.length > 0)
      : displayProviders;
    // Apply quick filter tag
    if (filterTag === "free") {
      base = base
        .map((p) => ({
          ...p,
          models: p.models.filter((m) => m.is_free),
        }))
        .filter((p) => p.models.length > 0);
    } else if (filterTag === "vision") {
      base = base
        .map((p) => ({
          ...p,
          models: p.models.filter(
            (m) => m.supports_image || m.supports_multimodal,
          ),
        }))
        .filter((p) => p.models.length > 0);
    }
    // Sort: active provider first, then by search relevance (when searching), then by model count
    // Also sort models within each provider by search relevance / alphabetically
    return [...base].sort((a, b) => {
      const aActive = a.id === activeProviderId ? 0 : 1;
      const bActive = b.id === activeProviderId ? 0 : 1;
      if (aActive !== bActive) return aActive - bActive;
      // When searching, sort providers by name match relevance
      if (deferredSearch) {
        const aScore = searchScore(a.name, deferredSearch);
        const bScore = searchScore(b.name, deferredSearch);
        if (aScore !== bScore) return aScore - bScore;
      }
      return b.models.length - a.models.length;
    }).map((p) => ({
      ...p,
      models: [...p.models].sort((a, b) => {
        // When searching, sort by search relevance
        if (deferredSearch) {
          const aScore = searchScore(a.name || a.id, deferredSearch);
          const bScore = searchScore(b.name || b.id, deferredSearch);
          if (aScore !== bScore) return aScore - bScore;
        }
        // When not searching: favorites first, then recent, then alphabetical
        if (!deferredSearch) {
          const aFav = isFavorited(p.id, a.id) ? 0 : 1;
          const bFav = isFavorited(p.id, b.id) ? 0 : 1;
          if (aFav !== bFav) return aFav - bFav;
          const recentModels = loadRecentModels();
          const aRecent = recentModels.some((r) => r.providerId === p.id && r.modelId === a.id) ? 0 : 1;
          const bRecent = recentModels.some((r) => r.providerId === p.id && r.modelId === b.id) ? 0 : 1;
          if (aRecent !== bRecent) return aRecent - bRecent;
        }
        const aName = (a.name || a.id).toLowerCase();
        const bName = (b.name || b.id).toLowerCase();
        return aName.localeCompare(bName);
      }),
    }));
  }, [deferredSearch, displayProviders, filterTag, activeProviderId]);

  // Focus search input when dropdown opens; preserve search query on close
  useEffect(() => {
    if (open) {
      setTimeout(() => searchInputRef.current?.focus(), 50);
      setFocusedIndex(-1);
    } else {
      // Keep search query for next open, just reset focus
      setFocusedIndex(-1);
      setFilterTag("all");
    }
  }, [open]);

  // Auto-scroll to active model when dropdown opens
  useEffect(() => {
    if (open && activeModelRef.current) {
      setTimeout(() => {
        activeModelRef.current?.scrollIntoView({
          block: "center",
          behavior: "smooth",
        });
        // Set focused index to the active model for keyboard navigation continuity
        const activeIdx = flatItemsRef.current.findIndex(
          (i) =>
            (i.type === "model" || i.type === "recent") &&
            i.providerId === activeProviderId &&
            i.modelId === activeModelId,
        );
        if (activeIdx >= 0) setFocusedIndex(activeIdx);
      }, 150);
    }
  }, [open, activeProviderId, activeModelId]);

  // Scroll keyboard-focused item into view
  useEffect(() => {
    if (focusedIndex < 0 || !open) return;
    const container = document.querySelector(`.${styles.listContainer}`);
    if (!container) return;
    const focused = container.querySelectorAll(
      `[data-focus-idx="${focusedIndex}"]`,
    )[0];
    focused?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [focusedIndex, open]);

  // Build flat navigable items for keyboard navigation
  useEffect(() => {
    if (!open) return;
    const items: FlatNavItem[] = [];
    // Favorites section (if any and not searching)
    if (!trimmedSearch && favorites.length > 0) {
      for (const fav of favorites) {
        items.push({
          type: "recent" as const, // reuse "recent" type for keyboard nav
          providerId: fav.providerId,
          modelId: fav.modelId,
          modelName: fav.modelName,
          providerName: fav.providerName,
        });
      }
    }
    // Recent models section (if any and not searching)
    if (!trimmedSearch && recentModels.length > 0) {
      for (const rm of recentModels) {
        items.push({
          type: "recent",
          providerId: rm.providerId,
          modelId: rm.modelId,
          modelName: rm.modelName,
          providerName: rm.providerName,
        });
      }
    }
    // Provider groups
    for (const provider of filteredProviders) {
      items.push({ type: "provider", providerId: provider.id });
      if (!collapsedProviders.has(provider.id)) {
        for (const model of provider.models) {
          items.push({
            type: "model",
            providerId: provider.id,
            modelId: model.id,
            modelName: model.name || model.id,
            providerName: provider.name,
          });
        }
      }
    }
    flatItemsRef.current = items;
  }, [open, trimmedSearch, filteredProviders, collapsedProviders, recentModels, favorites]);

  // Keep refs in sync for stable callback access
  activeProviderIdRef.current = activeProviderId;

  // When searching, expand all providers; when search cleared, re-collapse
  useEffect(() => {
    if (!open) return;
    if (trimmedSearch) {
      setCollapsedProviders(new Set());
    }
  }, [open, trimmedSearch]);

  // Reset scroll to top when search query or filter tag changes
  useEffect(() => {
    if (open && listContainerRef.current) {
      listContainerRef.current.scrollTop = 0;
    }
  }, [open, trimmedSearch, filterTag]);

  // Save/restore scroll position
  const SCROLL_POS_KEY = "yanzhiti_selector_scroll";
  useEffect(() => {
    if (open && listContainerRef.current) {
      const saved = localStorage.getItem(SCROLL_POS_KEY);
      if (saved) {
        const pos = parseInt(saved, 10);
        if (!isNaN(pos) && pos > 0) {
          requestAnimationFrame(() => {
            listContainerRef.current?.scrollTo({ top: pos, behavior: "instant" as ScrollBehavior });
          });
        }
        localStorage.removeItem(SCROLL_POS_KEY);
      }
    }
  }, [open]);

  // Cycle placeholder hints when panel is open and search is empty
  useEffect(() => {
    if (!open || searchFocused) return;
    const timer = setInterval(() => {
      setPlaceholderHint((prev) => (prev + 1) % 3);
    }, 3000);
    return () => clearInterval(timer);
  }, [open, searchFocused]);

  // Auto-focus first item when search results change
  useEffect(() => {
    if (open && deferredSearch && flatItemsRef.current.length > 0) {
      setFocusedIndex(0);
    } else if (open && !deferredSearch) {
      setFocusedIndex(-1);
    }
  }, [open, deferredSearch]);

  const handleToggleFavorite = useCallback((providerId: string, modelId: string, modelName: string, providerName: string) => {
    const wasFavorited = isFavorited(providerId, modelId);
    const updated = toggleFavorite({ providerId, modelId, modelName, providerName });
    setFavorites(updated);
    message.success(
      wasFavorited
        ? t("modelSelector.favRemoved", { model: modelName })
        : t("modelSelector.favAdded", { model: modelName }),
    );
  }, [message, t]);

  const toggleProviderCollapse = useCallback((providerId: string) => {
    setCollapsedProviders((prev) => {
      const next = new Set(prev);
      if (next.has(providerId)) {
        next.delete(providerId);
      } else {
        next.add(providerId);
      }
      saveCollapsedProviders(next);
      return next;
    });
  }, []);

  // Built-in free providers hide their identity: users only see the model
  // name (official models are uniformly scheduled by the system).
  const activeProvider = eligibleProviders.find(
    (p) => p.id === activeProviderId,
  );
  const hideActiveProviderIdentity = Boolean(
    activeProvider && !activeProvider.is_custom && activeProvider.is_free_tier,
  );

  // Display label for trigger button
  const activeModelName = (() => {
    if (autoModeEnabled) return t("modelSelector.autoMode");
    if (!activeProviderId || !activeModelId)
      return t("modelSelector.selectModel");
    for (const p of eligibleProviders) {
      if (p.id === activeProviderId) {
        const m = p.models.find((m) => m.id === activeModelId);
        if (m) return m.name || m.id;
      }
    }
    return activeModelId;
  })();

  const showActiveProviderIcon =
    Boolean(activeProviderId) && !hideActiveProviderIdentity;

  const handleAutoModeToggle = useCallback((enabled: boolean) => {
    setAutoModeEnabled(enabled);
    persistAutoMode(enabled);
  }, []);

  const handleOpenChange = useCallback(
    async (next: boolean) => {
      setOpen(next);
      if (!next) {
        // Clear search when panel closes for clean state on next open
        setSearchQuery("");
        setFocusedIndex(-1);
        setContextMenu(null);
        // Save scroll position for next open
        if (listContainerRef.current) {
          localStorage.setItem("yanzhiti_selector_scroll", String(listContainerRef.current.scrollTop));
        }
      }
      if (next) {
        // Restore collapsed state from localStorage; if none saved, default to
        // collapsing all except the active provider
        const currentProviders = displayProvidersRef.current;
        const currentActiveId = activeProviderIdRef.current;
        const saved = loadCollapsedProviders();
        if (saved.size > 0) {
          // Restore saved state; new providers default to collapsed unless active
          setCollapsedProviders(() => {
            const nextSet = new Set<string>();
            for (const p of currentProviders) {
              if (saved.has(p.id)) {
                nextSet.add(p.id); // respect saved preference
              } else if (p.id !== currentActiveId) {
                nextSet.add(p.id); // new provider: collapsed by default
              }
            }
            return nextSet;
          });
        } else {
          // No saved state: collapse all except the active provider
          setCollapsedProviders(() => {
            const nextSet = new Set<string>();
            for (const p of currentProviders) {
              if (p.id !== currentActiveId) {
                nextSet.add(p.id);
              }
            }
            return nextSet;
          });
        }
        // Re-fetch active model every time the dropdown opens
        try {
          const activeData = await providerApi.getActiveModels({
            scope: "effective",
            agent_id: selectedAgent,
          });
          if (activeData) setActiveModels(activeData);
        } catch {
          // ignore
        }
      }
    },
    [selectedAgent],
  );

  const handleSelect = async (providerId: string, modelId: string) => {
    if (autoModeEnabled) return;
    if (savingRef.current) return;
    if (providerId === activeProviderId && modelId === activeModelId) {
      setOpen(false);
      return;
    }

    const targetProvider = eligibleProviders.find(
      (provider) => provider.id === providerId,
    );
    const targetModel = targetProvider?.models.find(
      (model) => model.id === modelId,
    );

    // Record recently used model
    if (targetProvider && targetModel) {
      const entry: RecentModelEntry = {
        providerId,
        modelId,
        modelName: targetModel.name || targetModel.id,
        providerName: targetProvider.name,
        ts: Date.now(),
      };
      saveRecentModel(entry);
      setRecentModels(loadRecentModels());
    }

    // Save search history if there's an active search
    if (trimmedSearch) {
      saveSearchHistory(trimmedSearch);
      setSearchHistory(loadSearchHistory());
    }

    // Panel pulse feedback
    setPanelPulse(true);
    setTimeout(() => setPanelPulse(false), 200);

    // Model select flash feedback
    setSelectFlashKey(`${providerId}::${modelId}`);
    setTimeout(() => setSelectFlashKey(null), 400);

    setOpen(false);

    if (targetProvider && targetModel) {
      const confirmed = await confirmFreeModelSwitch({
        provider: targetProvider,
        model: targetModel,
        t,
      });
      if (!confirmed) return;
    }

    savingRef.current = true;
    setSaving(true);
    try {
      await providerApi.setActiveLlm({
        provider_id: providerId,
        model: modelId,
        scope: "agent",
        agent_id: selectedAgent,
        fusion_models: fusionEnabled ? expertDraft : [],
      });
      setActiveModels({
        active_llm: { provider_id: providerId, model: modelId },
        fusion_models: fusionEnabled ? expertDraft : [],
      });
      // Show success toast
      const switchedModelName = targetModel?.name || modelId;
      message.success(t("modelSelector.switchedTo", { model: switchedModelName }));
      // Invalidate the active-models validation cache so the next chat
      // request uses the freshly-switched model instead of a stale entry.
      invalidateActiveModelsCache(selectedAgent);
      // Notify ChatPage to refresh multimodal capabilities
      window.dispatchEvent(new CustomEvent("model-switched"));
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : t("modelSelector.switchFailed");
      message.error(msg);
    } finally {
      setSaving(false);
      savingRef.current = false;
    }
  };

  // Persist the fusion (multi-model ensemble) configuration. The active model
  // stays the aggregator; expert models are parallel callers.
  const saveFusion = useCallback(
    async (enabled: boolean, experts: ModelSlotConfig[]) => {
      if (savingRef.current || !activeProviderId || !activeModelId) return;
      savingRef.current = true;
      setSaving(true);
      try {
        await providerApi.setActiveLlm({
          provider_id: activeProviderId,
          model: activeModelId,
          scope: "agent",
          agent_id: selectedAgent,
          fusion_models: enabled ? experts : [],
        });
        setActiveModels((prev) => ({
          active_llm:
            prev?.active_llm ??
            { provider_id: activeProviderId, model: activeModelId },
          fusion_models: enabled ? experts : [],
        }));
        setFusionEnabled(enabled);
        setExpertDraft(experts);
        if (enabled && experts.length === 0) {
          message.warning(t("modelSelector.fusionNeedExperts"));
        } else {
          message.success(
            enabled
              ? t("modelSelector.fusionEnabled", { count: experts.length })
              : t("modelSelector.fusionDisabled"),
          );
        }
        window.dispatchEvent(new CustomEvent("model-switched"));
      } catch (err) {
        const msg =
          err instanceof Error ? err.message : t("modelSelector.switchFailed");
        message.error(msg);
      } finally {
        setSaving(false);
        savingRef.current = false;
      }
    },
    [activeProviderId, activeModelId, selectedAgent, t],
  );

  // ── Keyboard navigation handler ──────────────────────────────
  // Must be defined after handleSelect & toggleProviderCollapse
  const handleSelectRef = useRef(handleSelect);
  handleSelectRef.current = handleSelect;

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      // Ctrl+K / Cmd+K: focus search input
      if ((e.ctrlKey || e.metaKey) && e.key === "k") {
        e.preventDefault();
        searchInputRef.current?.focus();
        searchInputRef.current?.select();
        return;
      }
      const items = flatItemsRef.current;
      if (items.length === 0) return;

      switch (e.key) {
        case "ArrowDown": {
          e.preventDefault();
          setFocusedIndex((prev) =>
            prev < items.length - 1 ? prev + 1 : 0,
          );
          break;
        }
        case "ArrowUp": {
          e.preventDefault();
          setFocusedIndex((prev) =>
            prev > 0 ? prev - 1 : items.length - 1,
          );
          break;
        }
        case "Enter": {
          e.preventDefault();
          if (focusedIndex >= 0 && focusedIndex < items.length) {
            const item = items[focusedIndex];
            if (item.type === "provider") {
              toggleProviderCollapse(item.providerId);
            } else if (item.type === "model" || item.type === "recent") {
              handleSelectRef.current(item.providerId, item.modelId!);
            }
          }
          break;
        }
        case "Escape": {
          e.preventDefault();
          if (contextMenu) {
            setContextMenu(null);
          } else if (searchQueryRef.current) {
            setSearchQuery("");
            searchInputRef.current?.focus();
          } else {
            setOpen(false);
          }
          break;
        }
        case "F10": {
          if (e.shiftKey && focusedIndex >= 0 && focusedIndex < items.length) {
            e.preventDefault();
            const item = items[focusedIndex];
            if (item.type === "model" || item.type === "recent") {
              const el = document.querySelector(`[data-focus-idx="${focusedIndex}"]`);
              const rect = el?.getBoundingClientRect();
              setContextMenu({
                x: rect ? rect.right : 0,
                y: rect ? rect.top : 0,
                type: "model",
                providerId: item.providerId,
                modelId: item.modelId!,
                modelName: item.modelName || item.modelId!,
                providerName: item.providerName || "",
              });
            }
          }
          break;
        }
        case "s":
        case "S": {
          if (focusedIndex >= 0 && focusedIndex < items.length) {
            const item = items[focusedIndex];
            if (item.type === "model" || item.type === "recent") {
              e.preventDefault();
              handleToggleFavorite(
                item.providerId,
                item.modelId!,
                item.modelName || item.modelId!,
                item.providerName || "",
              );
            }
          }
          break;
        }
        case "Home": {
          e.preventDefault();
          setFocusedIndex(0);
          break;
        }
        case "End": {
          e.preventDefault();
          setFocusedIndex(items.length - 1);
          break;
        }
        case "Tab": {
          e.preventDefault();
          // Find all provider header indices
          const providerIndices = items
            .map((item, idx) => (item.type === "provider" ? idx : -1))
            .filter((idx) => idx >= 0);
          if (providerIndices.length > 0) {
            if (e.shiftKey) {
              // Shift+Tab: jump to previous provider
              const prevIdx = providerIndices.filter((idx) => idx < focusedIndex).pop();
              const targetIdx = prevIdx !== undefined ? prevIdx : providerIndices[providerIndices.length - 1];
              setFocusedIndex(targetIdx);
              document.querySelector(`[data-focus-idx="${targetIdx}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
            } else {
              // Tab: jump to next provider
              const nextIdx = providerIndices.find((idx) => idx > focusedIndex);
              const targetIdx = nextIdx !== undefined ? nextIdx : providerIndices[0];
              setFocusedIndex(targetIdx);
              document.querySelector(`[data-focus-idx="${targetIdx}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
            }
          }
          break;
        }
        case "PageUp": {
          e.preventDefault();
          setFocusedIndex(Math.max(0, focusedIndex - 5));
          const puIdx = Math.max(0, focusedIndex - 5);
          document.querySelector(`[data-focus-idx="${puIdx}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
          break;
        }
        case "PageDown": {
          e.preventDefault();
          const pdIdx = Math.min(items.length - 1, focusedIndex + 5);
          setFocusedIndex(pdIdx);
          document.querySelector(`[data-focus-idx="${pdIdx}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
          break;
        }
      }

      // Ctrl/Cmd+F: focus search box
      if ((e.ctrlKey || e.metaKey) && e.key === "f") {
        e.preventDefault();
        searchInputRef.current?.focus();
        searchInputRef.current?.select();
      }

      // Alphabet jump: when search input is NOT focused, press a letter key to
      // jump to the first provider whose name starts with that letter
      if (!searchFocused && !e.ctrlKey && !e.metaKey && !e.altKey && e.key.length === 1 && /[a-zA-Z]/.test(e.key)) {
        const letter = e.key.toLowerCase();
        const providerItem = items.find(
          (i) => i.type === "provider" && i.providerName?.toLowerCase().startsWith(letter),
        );
        if (providerItem) {
          const idx = items.indexOf(providerItem);
          setFocusedIndex(idx);
          const el = document.querySelector(`[data-focus-idx="${idx}"]`);
          el?.scrollIntoView({ block: "nearest", behavior: "smooth" });
        }
      }
    },
    [focusedIndex, toggleProviderCollapse, contextMenu, handleToggleFavorite, searchFocused],
  );

  const dropdownContent = (
    <div className={[styles.panel, panelPulse ? styles.panelPulse : ""].join(" ")}>
      <div className={styles.autoPanelHeader}>
        <span className={styles.autoPanelTitle}>
          {t("modelSelector.autoMode")}
        </span>
        <Switch
          size="small"
          checked={autoModeEnabled}
          onChange={handleAutoModeToggle}
          onClick={(_: any, e: any) => e.stopPropagation()}
          aria-label={t("modelSelector.autoModeTooltip")}
        />
      </div>
      <div className={styles.autoPanelHint}>
        {t("modelSelector.autoModePanelHint")}
      </div>
      <div className={styles.autoPanelDivider} />

      {/* Fusion (multi-model ensemble) mode */}
      <div className={styles.autoPanelHeader}>
        <span className={styles.autoPanelTitle}>
          <NodeIndexOutlined style={{ marginRight: 6 }} />
          {t("modelSelector.fusionMode")}
        </span>
        <Switch
          size="small"
          checked={fusionEnabled}
          disabled={autoModeEnabled || saving}
          onChange={(checked: any) => {
            if (checked && expertDraft.length === 0) {
              setExpertOpen(true);
            }
            void saveFusion(checked, expertDraft);
          }}
          onClick={(_: any, e: any) => e.stopPropagation()}
          aria-label={t("modelSelector.fusionModeTooltip")}
        />
      </div>
      <div className={styles.autoPanelHint}>
        {t("modelSelector.fusionModeHint")}
      </div>
      {fusionEnabled && (
        <div
          className={styles.fusionExpertButton}
          onClick={(e: any) => {
            e.stopPropagation();
            setExpertOpen(true);
          }}
        >
          <NodeIndexOutlined style={{ marginRight: 6 }} />
          {t("modelSelector.fusionExperts", { count: expertDraft.length })}
        </div>
      )}
      <div className={styles.autoPanelDivider} />
      <div className={styles.searchWrapper}>
        <SearchOutlined className={[styles.searchIcon, deferredSearch ? styles.searchIconActive : ""].join(" ")} />
        <input
          ref={searchInputRef}
          className={styles.searchInput}
          placeholder={
            placeholderHint === 0
              ? t("modelSelector.searchModelsHint", { count: displayProviders.reduce<number>((s, p) => s + p.models.length, 0) })
              : placeholderHint === 1
                ? t("modelSelector.searchHintShortcut")
                : t("modelSelector.searchHintPinyin")
          }
          value={searchQuery}
          onChange={(e: ChangeEvent<HTMLInputElement>) => setSearchQuery(e.target.value)}
          onFocus={() => setSearchFocused(true)}
          onBlur={() => setTimeout(() => setSearchFocused(false), 200)}
          onKeyDown={handleKeyDown}
        />
        {searchQuery && (
          <CloseCircleFilled
            className={styles.searchClear}
            onClick={(e: any) => {
              e.stopPropagation();
              setSearchQuery("");
              searchInputRef.current?.focus();
            }}
          />
        )}
        {deferredSearch && (
          <span className={styles.searchMatchCount}>
            {filteredProviders.reduce((s, p) => s + p.models.length, 0)}/{displayProviders.reduce((s, p) => s + p.models.length, 0)}
          </span>
        )}
      </div>
      {/* Search history chips - show when search is empty and input is focused */}
      {!searchQuery && searchFocused && searchHistory.length > 0 && (
        <div className={styles.searchHistory}>
          {searchHistory.map((q) => (
            <span key={q} className={styles.searchHistoryChipWrap}>
              <button
                className={styles.searchHistoryChip}
                onMouseDown={(e) => {
                  e.preventDefault();
                  setSearchQuery(q);
                  saveSearchHistory(q);
                }}
              >
                {q}
              </button>
              <button
                className={styles.searchHistoryChipDel}
                onMouseDown={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  const next = searchHistory.filter((h) => h !== q);
                  setSearchHistory(next);
                  localStorage.setItem(SEARCH_HISTORY_KEY, JSON.stringify(next));
                }}
                title={t("modelSelector.deleteSearchHistoryItem")}
              >
                ×
              </button>
            </span>
          ))}
          <button
            className={styles.searchHistoryClear}
            onMouseDown={(e) => {
              e.preventDefault();
              localStorage.removeItem(SEARCH_HISTORY_KEY);
              setSearchHistory([]);
            }}
          >
            {t("modelSelector.clearSearchHistory")}
          </button>
        </div>
      )}

      {/* Quick filter tags */}
      <div className={styles.filterTags}>
        {(["all", "free", "vision"] as const).map((tag) => (
          <button
            key={tag}
            className={[
              styles.filterTag,
              filterTag === tag ? styles.filterTagActive : "",
            ].join(" ")}
            onClick={(e) => {
              e.stopPropagation();
              setFilterTag(tag);
            }}
            role="tab"
            tabIndex={0}
            aria-selected={filterTag === tag}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                setFilterTag(tag);
              }
            }}
          >
            {t(`modelSelector.filter${tag.charAt(0).toUpperCase() + tag.slice(1)}`)}
          </button>
        ))}
      </div>

      {/* Model count summary */}
      {!loading && (
        <div
          className={styles.modelCountSummary}
          key={trimmedSearch ? `search-${filteredProviders.reduce((s, p) => s + p.models.length, 0)}` : "total"}
        >
          {trimmedSearch ? (
            <>{t("modelSelector.searchResultCount", { models: filteredProviders.reduce((s, p) => s + p.models.length, 0), providers: filteredProviders.length })}</>
          ) : (
            <>{t("modelSelector.totalModelCount", { models: displayProviders.reduce((s, p) => s + p.models.length, 0), providers: displayProviders.length })}</>
          )}
        </div>
      )}
      <div className={styles.listContainer} ref={listContainerRef} role="listbox" aria-label={t("modelSelector.modelList")}>
        {loading ? (
          <div className={styles.skeletonWrapper}>
            {[0, 1, 2].map((i) => (
              <div key={i} className={styles.skeletonRow}>
                <div className={styles.skeletonIcon} />
                <div className={styles.skeletonText} style={{ width: `${60 + i * 15}%` }} />
              </div>
            ))}
            {[0, 1].map((i) => (
              <div key={`g${i}`} className={styles.skeletonGroup}>
                <div className={styles.skeletonHeader} />
                {[0, 1, 2].map((j) => (
                  <div key={j} className={styles.skeletonRow}>
                    <div className={styles.skeletonIcon} />
                    <div className={styles.skeletonText} style={{ width: `${45 + j * 12}%` }} />
                  </div>
                ))}
              </div>
            ))}
          </div>
        ) : filteredProviders.length === 0 && (!recentModels.length || trimmedSearch) ? (
          <div className={styles.emptyTip}>
            {trimmedSearch ? (
              <>
                <div className={styles.emptyTipIcon}>🔍</div>
                <div className={styles.emptyTipTitle}>{t("modelSelector.noModelsFound")}</div>
                <div className={styles.emptyTipHint}>{t("modelSelector.searchHintPinyin")}</div>
                <div className={styles.emptyTipHint}>{t("modelSelector.searchHintSuggestion", { query: trimmedSearch })}</div>
                <div className={styles.emptyTipActions}>
                  {filterTag !== "all" && (
                    <button
                      className={styles.emptyTipAction}
                      onClick={(e) => {
                        e.stopPropagation();
                        setFilterTag("all");
                      }}
                    >
                      {t("modelSelector.clearFilter")}
                    </button>
                  )}
                  <button
                    className={styles.emptyTipAction}
                    onClick={(e) => {
                      e.stopPropagation();
                      setSearchQuery("");
                      searchInputRef.current?.focus();
                    }}
                  >
                    {t("modelSelector.clearSearch")}
                  </button>
                </div>
              </>
            ) : (
              t("modelSelector.noConfiguredModels")
            )}
          </div>
        ) : (
          <>
            {/* Favorites empty hint - show when no favorites and not searching */}
            {!trimmedSearch && favorites.length === 0 && recentModels.length === 0 && filteredProviders.length > 0 && (
              <div className={styles.favEmptyHint}>
                <span className={styles.favEmptyHintIcon}>☆</span>
                <span>{t("modelSelector.favEmptyHint")}</span>
              </div>
            )}
            {/* Favorited (pinned) models section */}
            {!trimmedSearch && favorites.length > 0 && (
              <div className={styles.favoritesSection}>
                <div className={styles.favoritesHeader}>
                  {t("modelSelector.favorites")}
                  <button
                    className={styles.favClearBtn}
                    onClick={(e) => {
                      e.stopPropagation();
                      localStorage.removeItem(FAVORITES_KEY);
                      setFavorites([]);
                    }}
                    title={t("modelSelector.clearFavorites")}
                  >
                    ×
                  </button>
                </div>
                {favorites.map((fav, idx) => {
                  const flatIdx = idx;
                  const isFocused = focusedIndex === flatIdx;
                  const isActive =
                    fav.providerId === activeProviderId &&
                    fav.modelId === activeModelId;
                  return (
                    <div
                      key={`fav-${fav.providerId}-${fav.modelId}`}
                      data-focus-idx={flatIdx}
                      className={[
                        styles.modelItem,
                        styles.favoriteItem,
                        isActive ? styles.modelItemActive : "",
                        isFocused ? styles.modelItemFocused : "",
                        autoModeEnabled ? styles.modelItemLocked : "",
                      ].join(" ")}
                      onClick={() => handleSelect(fav.providerId, fav.modelId)}
                      onMouseEnter={() => setFocusedIndex(flatIdx)}
                      title={`${fav.providerName} / ${fav.modelName} (${fav.modelId})`}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        setContextMenu({
                          x: e.clientX,
                          y: e.clientY,
                          type: "model",
                          providerId: fav.providerId,
                          modelId: fav.modelId,
                          modelName: fav.modelName,
                          providerName: fav.providerName,
                        });
                      }}
                    >
                      <ProviderIcon providerId={fav.providerId} size={16} />
                      <Tooltip
                        interactive
                        title={
                          <div className={styles.modelTooltip}>
                            <div className={styles.modelTooltipIdRow}>
                              <span className={styles.modelTooltipId}>{fav.modelId}</span>
                              <button
                                className={styles.modelTooltipCopy}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  navigator.clipboard.writeText(fav.modelId).then(() => message.success(t("common.copied"))).catch(() => {});
                                }}
                              >
                                {t("modelSelector.copyId")}
                              </button>
                            </div>
                          </div>
                        }
                        mouseEnterDelay={0.6}
                        placement="right"
                      >
                        <span className={styles.modelName}>{fav.modelName}</span>
                      </Tooltip>
                      <span className={styles.favProviderName}>{fav.providerName}</span>
                      <div className={styles.modelTags}>
                        <StarFilled
                          className={styles.favStarIcon}
                          onClick={(e) => {
                            e.stopPropagation();
                            handleToggleFavorite(fav.providerId, fav.modelId, fav.modelName, fav.providerName);
                          }}
                        />
                        {autoModeEnabled ? (
                          <Tooltip title={t("modelSelector.autoModeManaged")} mouseEnterDelay={0.4}>
                            <LockOutlined className={styles.lockIcon} />
                          </Tooltip>
                        ) : (
                          isActive && <CheckOutlined className={styles.checkIcon} />
                        )}
                      </div>
                    </div>
                  );
                })}
                <div className={styles.favDivider} />
              </div>
            )}
            {/* Recently used models section */}
            {!trimmedSearch && recentModels.length > 0 && (
              <div className={styles.recentSection}>
                <div className={styles.recentHeader}>
                  {t("modelSelector.recentlyUsed")}
                  <button
                    className={styles.recentClearBtn}
                    onClick={(e) => {
                      e.stopPropagation();
                      localStorage.removeItem(RECENT_MODELS_KEY);
                      setRecentModels([]);
                    }}
                    title={t("modelSelector.clearRecent")}
                  >
                    ×
                  </button>
                </div>
                {recentModels.map((rm, idx) => {
                  const flatIdx = idx;
                  const isFocused = focusedIndex === flatIdx;
                  const isActive =
                    rm.providerId === activeProviderId &&
                    rm.modelId === activeModelId;
                  return (
                    <div
                      key={`recent-${rm.providerId}-${rm.modelId}`}
                      ref={isActive ? activeModelRef : undefined}
                      data-focus-idx={flatIdx}
                      className={[
                        styles.modelItem,
                        styles.recentModelItem,
                        isActive ? styles.modelItemActive : "",
                        isFocused ? styles.modelItemFocused : "",
                        autoModeEnabled ? styles.modelItemLocked : "",
                      ].join(" ")}
                      onClick={() => handleSelect(rm.providerId, rm.modelId)}
                      onMouseEnter={() => setFocusedIndex(flatIdx)}
                      role="option"
                      aria-selected={isActive}
                      title={`${rm.providerName} / ${rm.modelName} (${rm.modelId})`}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        setContextMenu({
                          x: e.clientX,
                          y: e.clientY,
                          type: "model",
                          providerId: rm.providerId,
                          modelId: rm.modelId,
                          modelName: rm.modelName,
                          providerName: rm.providerName,
                        });
                      }}
                    >
                      <ProviderIcon providerId={rm.providerId} size={16} />
                      <Tooltip
                        interactive
                        title={
                          <div className={styles.modelTooltip}>
                            <div className={styles.modelTooltipIdRow}>
                              <span className={styles.modelTooltipId}>{rm.modelId}</span>
                              <button
                                className={styles.modelTooltipCopy}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  navigator.clipboard.writeText(rm.modelId).then(() => message.success(t("common.copied"))).catch(() => {});
                                }}
                              >
                                {t("modelSelector.copyId")}
                              </button>
                            </div>
                          </div>
                        }
                        mouseEnterDelay={0.6}
                        placement="right"
                      >
                        <span className={styles.modelName}>
                          {rm.modelName}
                        </span>
                      </Tooltip>
                      <span className={styles.recentProviderName}>
                        {rm.providerName}
                      </span>
                      {rm.ts && (
                        <span className={styles.recentTime}>{formatRelativeTime(rm.ts)}</span>
                      )}
                      <div className={styles.modelTags}>
                        {autoModeEnabled ? (
                          <Tooltip
                            title={t("modelSelector.autoModeManaged")}
                            mouseEnterDelay={0.4}
                          >
                            <LockOutlined className={styles.lockIcon} />
                          </Tooltip>
                        ) : (
                          <>
                            {isActive && (
                              <CheckOutlined className={styles.checkIcon} />
                            )}
                            {favorites.some((f) => f.providerId === rm.providerId && f.modelId === rm.modelId) ? (
                              <StarFilled
                                className={styles.favStarIcon}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleToggleFavorite(rm.providerId, rm.modelId, rm.modelName, rm.providerName);
                                }}
                              />
                            ) : (
                              <StarOutlined
                                className={styles.favStarOutline}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleToggleFavorite(rm.providerId, rm.modelId, rm.modelName, rm.providerName);
                                }}
                              />
                            )}
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}
                <div className={styles.recentDivider} />
              </div>
            )}
            {/* Provider groups header with expand/collapse all */}
            {filteredProviders.length > 1 && (
              <div className={styles.providerActions}>
                <button
                  className={styles.providerActionBtn}
                  onClick={(e) => {
                    e.stopPropagation();
                    setCollapsedProviders(new Set());
                    saveCollapsedProviders(new Set());
                  }}
                >
                  {t("modelSelector.expandAll")}
                </button>
                <span className={styles.providerActionSep}>|</span>
                <button
                  className={styles.providerActionBtn}
                  onClick={(e) => {
                    e.stopPropagation();
                    const allIds = new Set(filteredProviders.map((p) => p.id));
                    setCollapsedProviders(allIds);
                    saveCollapsedProviders(allIds);
                  }}
                >
                  {t("modelSelector.collapseAll")}
                </button>
              </div>
            )}
            {/* Provider groups */}
            {filteredProviders.map((provider) => {
              const isCollapsed = deferredSearch ? false : collapsedProviders.has(provider.id);
              const hasActiveModel =
                provider.id === activeProviderId;
              // Find flat index for this provider header
              const providerFlatIdx = flatItemsRef.current.findIndex(
                (i) =>
                  i.type === "provider" && i.providerId === provider.id,
              );
              return (
            <div key={provider.id} className={styles.providerGroup} role="group" aria-label={provider.name}>
              <div
                className={[
                  styles.providerHeader,
                  focusedIndex === providerFlatIdx
                    ? styles.providerHeaderFocused
                    : "",
                  deferredSearch && searchMatch(provider.name, deferredSearch)
                    ? styles.providerHeaderMatched
                    : "",
                ].join(" ")}
                data-focus-idx={providerFlatIdx >= 0 ? providerFlatIdx : undefined}
                onClick={(e) => {
                  e.stopPropagation();
                  toggleProviderCollapse(provider.id);
                }}
                onDoubleClick={(e) => {
                  e.stopPropagation();
                  if (isCollapsed) {
                    toggleProviderCollapse(provider.id);
                  }
                  // Scroll to active model in this provider, or first model
                  setTimeout(() => {
                    const items = flatItemsRef.current;
                    // Try active model first
                    const activeIdx = items.findIndex(
                      (i) => i.type === "model" && i.providerId === provider.id && i.modelId === activeModelId,
                    );
                    const targetIdx = activeIdx >= 0
                      ? activeIdx
                      : items.findIndex((i) => i.type === "model" && i.providerId === provider.id);
                    if (targetIdx >= 0) {
                      const el = document.querySelector(`[data-focus-idx="${targetIdx}"]`);
                      el?.scrollIntoView({ block: "center", behavior: "smooth" });
                      setFocusedIndex(targetIdx);
                    }
                  }, 50);
                }}
                onContextMenu={(e) => {
                  e.preventDefault();
                  setContextMenu({
                    x: e.clientX,
                    y: e.clientY,
                    type: "provider",
                    providerId: provider.id,
                    providerName: provider.name,
                  });
                }}
                role="button"
                tabIndex={0}
                aria-expanded={!isCollapsed}
                aria-label={`${provider.name} - ${isCollapsed ? t("modelSelector.expand") : t("modelSelector.collapse")}`}
              >
                <ProviderIcon providerId={provider.id} size={16} />
                {isCollapsed && hasActiveModel && (
                  <span className={styles.activeModelDot} />
                )}
                {isCollapsed && hasActiveModel && (() => {
                  const activeModel = provider.models.find((m) => m.id === activeModelId);
                  return activeModel ? (
                    <span className={styles.activeModelNameCollapsed}>
                      {activeModel.name || activeModel.id}
                    </span>
                  ) : null;
                })()}
                <span className={styles.providerHeaderName}>
                  {highlightMatch(provider.name, deferredSearch)}
                </span>
                {deferredSearch && isCollapsed && (() => {
                  const matchCount = provider.models.filter((m) => searchMatch(m.name || m.id, deferredSearch) || searchMatch(m.id, deferredSearch)).length;
                  return matchCount > 0 ? (
                    <span className={styles.matchCountBadge}>{matchCount}</span>
                  ) : null;
                })()}
                {provider.is_free_tier && (
                  <span className={styles.providerFreeBadge}>
                    {t("modelSelector.free")}
                  </span>
                )}
                <span className={styles.providerHeaderBadge}>
                  {t("modelSelector.provider")}
                </span>
                <Tooltip title={t("modelSelector.providerModelCountHint", { count: provider.models.length })} mouseEnterDelay={0.5}>
                  <span className={styles.providerModelCount}>
                    {deferredSearch && isCollapsed
                      ? `${provider.models.filter((m) => searchMatch(m.name || m.id, deferredSearch) || searchMatch(m.id, deferredSearch)).length}/${provider.models.length}`
                      : provider.models.length}
                  </span>
                </Tooltip>
                <DownOutlined className={[styles.collapseIcon, isCollapsed ? "" : styles.collapseIconExpanded].join(" ")} />
              </div>
              <div className={[styles.providerModels, isCollapsed ? styles.providerModelsCollapsed : ""].join(" ")}>
                <div className={styles.providerModelsInner}>
              {[...provider.models].sort((a, b) => {
                    const aFav = isFavorited(provider.id, a.id) ? 0 : 1;
                    const bFav = isFavorited(provider.id, b.id) ? 0 : 1;
                    return aFav - bFav;
                  }).map((model) => {
                const isActive =
                  provider.id === activeProviderId &&
                  model.id === activeModelId;
                // Find flat index for this model item
                const modelFlatIdx = flatItemsRef.current.findIndex(
                  (i) =>
                    i.type === "model" &&
                    i.providerId === provider.id &&
                    i.modelId === model.id,
                );
                const isFocused = focusedIndex === modelFlatIdx;
                return (
                  <div
                    key={model.id}
                    ref={isActive ? activeModelRef : undefined}
                    data-focus-idx={modelFlatIdx >= 0 ? modelFlatIdx : undefined}
                    className={[
                      styles.modelItem,
                      isActive ? styles.modelItemActive : "",
                      isFocused ? styles.modelItemFocused : "",
                      autoModeEnabled ? styles.modelItemLocked : "",
                      selectFlashKey === `${provider.id}::${model.id}` ? styles.modelItemFlash : "",
                    ].join(" ")}
                    role="option"
                    aria-selected={isActive}
                    aria-label={`${model.name || model.id} - ${provider.name}`}
                    title={`${provider.name} / ${model.name || model.id} (${model.id})`}
                    onClick={() => handleSelect(provider.id, model.id)}
                    onMouseEnter={() => setFocusedIndex(modelFlatIdx)}
                    onContextMenu={(e) => {
                      e.preventDefault();
                      setContextMenu({
                        x: e.clientX,
                        y: e.clientY,
                        type: "model",
                        providerId: provider.id,
                        modelId: model.id,
                        modelName: model.name || model.id,
                        providerName: provider.name,
                      });
                    }}
                  >
                    <ProviderIcon providerId={provider.id} size={16} />
                    <Tooltip
                      interactive
                      title={
                        <div className={styles.modelTooltip}>
                          <div className={styles.modelTooltipIdRow}>
                            <span className={styles.modelTooltipId}>{model.id}</span>
                            <button
                              className={styles.modelTooltipCopy}
                              onClick={(e) => {
                                e.stopPropagation();
                                navigator.clipboard.writeText(model.id).then(() => message.success(t("common.copied"))).catch(() => {});
                              }}
                            >
                              {t("modelSelector.copyId")}
                            </button>
                          </div>
                          {(model.is_free || model.supports_image || model.supports_multimodal) && (
                            <div className={styles.modelTooltipTags}>
                              {model.is_free && <span>{t("modelSelector.free")}</span>}
                              {model.supports_image && <span>{t("modelSelector.vision")}</span>}
                              {model.supports_multimodal && <span>Multimodal</span>}
                            </div>
                          )}
                        </div>
                      }
                      mouseEnterDelay={0.6}
                      placement="right"
                    >
                      <span className={styles.modelName}>
                        {highlightMatch(model.name || model.id, deferredSearch)}
                        {isFavorited(provider.id, model.id) && (
                          <span className={styles.favInlineTag}>★</span>
                        )}
                      </span>
                    </Tooltip>
                    <div className={styles.modelTags}>
                      {autoModeEnabled ? (
                        <Tooltip
                          title={t("modelSelector.autoModeManaged")}
                          mouseEnterDelay={0.4}
                        >
                          <LockOutlined className={styles.lockIcon} />
                        </Tooltip>
                      ) : (
                        <>
                          {model.is_free && (
                            <span className={styles.freeTag}>
                              {t("modelSelector.free")}
                            </span>
                          )}
                          {(model.supports_image ||
                            model.supports_multimodal) && (
                            <span className={styles.visionTag}>
                              {t("modelSelector.vision")}
                            </span>
                          )}
                          {isActive && (
                            <CheckOutlined className={styles.checkIcon} />
                          )}
                          <StarOutlined
                            className={[
                              styles.favStarOutline,
                              favorites.some((f) => f.providerId === provider.id && f.modelId === model.id)
                                ? styles.favStarHidden
                                : "",
                            ].join(" ")}
                            onClick={(e) => {
                              e.stopPropagation();
                              handleToggleFavorite(provider.id, model.id, model.name || model.id, provider.name);
                            }}
                          />
                          {favorites.some((f) => f.providerId === provider.id && f.modelId === model.id) && (
                            <StarFilled
                              className={styles.favStarIcon}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleToggleFavorite(provider.id, model.id, model.name || model.id, provider.name);
                              }}
                            />
                          )}
                          <CopyOutlined
                            className={styles.copyIdBtn}
                            onClick={(e) => {
                              e.stopPropagation();
                              navigator.clipboard.writeText(model.id).then(() => message.success(t("common.copied"))).catch(() => {});
                            }}
                            title={t("modelSelector.copyId")}
                          />
                        </>
                      )}
                    </div>
                  </div>
                );
              })}
                </div>
              </div>
            </div>
            );
          })}
          </>
        )}
      </div>
      {/* Keyboard shortcut hints */}
      <div className={styles.shortcutHints}>
        <span className={styles.shortcutHintItem}>
          <kbd>↑↓</kbd> {t("modelSelector.hintNavigate")}
        </span>
        <span className={styles.shortcutHintSep}>·</span>
        <span className={styles.shortcutHintItem}>
          <kbd>↵</kbd> {t("modelSelector.hintSelect")}
        </span>
        <span className={styles.shortcutHintSep}>·</span>
        <span className={styles.shortcutHintItem}>
          <kbd>⌘K</kbd> {t("modelSelector.hintSearch")}
        </span>
        <span className={styles.shortcutHintSep}>·</span>
        <span className={styles.shortcutHintItem}>
          <kbd>Esc</kbd> {t("modelSelector.hintClose")}
        </span>
        <span className={styles.shortcutHintSep}>·</span>
        <span className={styles.shortcutHintItem}>
          <kbd>⇧F10</kbd> {t("modelSelector.hintMenu")}
        </span>
        <span className={styles.shortcutHintSep}>·</span>
        <span className={styles.shortcutHintItem}>
          <kbd>S</kbd> {t("modelSelector.hintFavorite")}
        </span>
        <span className={styles.shortcutHintSep}>·</span>
        <span className={styles.shortcutHintItem}>
          <kbd>⇱⇲</kbd> {t("modelSelector.hintHomeEnd")}
        </span>
        <span className={styles.shortcutHintSep}>·</span>
        <span className={styles.shortcutHintItem}>
          <kbd>PgUp/Dn</kbd> {t("modelSelector.hintPageNav")}
        </span>
        <span className={styles.shortcutHintSep}>·</span>
        <span className={styles.shortcutHintItem}>
          <kbd>⇤⇥</kbd> {t("modelSelector.hintTabNav")}
        </span>
        <span className={styles.shortcutHintSep}>·</span>
        <span className={styles.shortcutHintItem}>
          <kbd>A-Z</kbd> {t("modelSelector.hintAlphaJump")}
        </span>
        <span className={styles.shortcutHintSep}>·</span>
        <span className={styles.shortcutHintItem}>
          <kbd>⌘F</kbd> {t("modelSelector.hintSearchFocus")}
        </span>
      </div>
      {/* Context menu for right-click */}
      {contextMenu && (
        <div
          ref={contextMenuRef}
          className={styles.contextMenu}
          style={{ top: contextMenu.y, left: contextMenu.x }}
          onClick={(e) => e.stopPropagation()}
        >
          {contextMenu.type === "model" ? (
            <>
              <div
                className={styles.contextMenuItem}
                onClick={() => {
                  navigator.clipboard.writeText(contextMenu.modelId!).then(() => message.success(t("common.copied"))).catch(() => {});
                  setContextMenu(null);
                }}
              >
                📋 {t("modelSelector.contextMenuCopy")}
              </div>
              <div
                className={styles.contextMenuItem}
                onClick={() => {
                  const newList = toggleFavorite({
                    providerId: contextMenu.providerId,
                    modelId: contextMenu.modelId!,
                    modelName: contextMenu.modelName!,
                    providerName: contextMenu.providerName,
                  });
                  setFavorites(newList);
                  setContextMenu(null);
                }}
              >
                {isFavorited(contextMenu.providerId, contextMenu.modelId!) ? "★" : "☆"}{" "}
                {isFavorited(contextMenu.providerId, contextMenu.modelId!)
                  ? t("modelSelector.contextMenuUnfav")
                  : t("modelSelector.contextMenuFav")}
              </div>
              <div
                className={styles.contextMenuItem}
                onClick={() => {
                  handleSelect(contextMenu.providerId, contextMenu.modelId!);
                  setContextMenu(null);
                }}
              >
                ▶ {t("modelSelector.contextMenuSelect")}
              </div>
            </>
          ) : (
            <>
              <div
                className={styles.contextMenuItem}
                onClick={() => {
                  const newCollapsed = new Set(filteredProviders.map((p) => p.id));
                  newCollapsed.delete(contextMenu.providerId);
                  setCollapsedProviders(newCollapsed);
                  saveCollapsedProviders(newCollapsed);
                  setContextMenu(null);
                }}
              >
                📦 {t("modelSelector.contextMenuCollapseOthers")}
              </div>
              <div
                className={styles.contextMenuItem}
                onClick={() => {
                  setCollapsedProviders(new Set());
                  saveCollapsedProviders(new Set());
                  setContextMenu(null);
                }}
              >
                📂 {t("modelSelector.contextMenuExpandAll")}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );

  return (
    <div className={styles.selectorRow}>
      <Dropdown
        open={open}
        onOpenChange={handleOpenChange}
        popupRender={() => dropdownContent}
        trigger={["click"]}
        placement="bottomLeft"
      >
        <div
          className={[
            styles.trigger,
            open ? styles.triggerActive : "",
            autoModeEnabled ? styles.autoModeTrigger : "",
          ].join(" ")}
        >
          {saving && (
            <LoadingOutlined style={{ fontSize: 11, color: "#0064FD" }} />
          )}
          {autoModeEnabled ? (
            <Tooltip
              title={t("modelSelector.autoModeHint")}
              mouseEnterDelay={0.5}
            >
              <ThunderboltOutlined />
            </Tooltip>
          ) : (
            showActiveProviderIcon &&
            activeProviderId && (
              <Tooltip
                title={t("chat.modelSelectTooltip")}
                mouseEnterDelay={0.5}
              >
                <ProviderIcon providerId={activeProviderId} size={16} />
              </Tooltip>
            )
          )}
          <span className={styles.triggerName}>{activeModelName}</span>
          {open ? <UpOutlined /> : <DownOutlined />}
          <span
            className={styles.triggerDivider}
            aria-hidden
            onClick={(e: any) => e.stopPropagation()}
          />
          <Tooltip
            title={t("modelSelector.manageModelsTooltip")}
            mouseEnterDelay={0.5}
          >
            <span
              role="button"
              aria-label={t("modelSelector.manageModelsTooltip")}
              className={styles.triggerSettings}
              onClick={(e: any) => {
                e.stopPropagation();
                setOpen(false);
                setSettingsOpen(true);
              }}
            >
              <AppstoreOutlined />
            </span>
          </Tooltip>
        </div>
      </Dropdown>
      <ModelsModal
        open={settingsOpen}
        onClose={() => {
          setSettingsOpen(false);
          fetchData();
          window.dispatchEvent(new CustomEvent("model-switched"));
        }}
      />
      <Modal
        title={t("modelSelector.fusionExpertsTitle")}
        open={expertOpen}
        onCancel={() => setExpertOpen(false)}
        onOk={() => {
          setExpertOpen(false);
          void saveFusion(true, expertDraft);
        }}
        okText={t("modelSelector.fusionSave")}
        cancelText={t("modelSelector.fusionCancel")}
        destroyOnClose
      >
        <div className={styles.fusionExpertHint}>
          {t("modelSelector.fusionExpertsHint")}
        </div>
        <div className={styles.fusionExpertList}>
          {displayProviders.flatMap((provider) =>
            provider.models.map((model) => {
              const key = `${provider.id}::${model.id}`;
              const isMain =
                provider.id === activeProviderId &&
                model.id === activeModelId;
              const checked = expertDraft.some(
                (e: any) => `${e.provider_id}::${e.model}` === key,
              );
              return (
                <div key={key} className={styles.fusionExpertItem}>
                  <Checkbox
                    checked={checked}
                    disabled={isMain}
                    onChange={(checked: any) => {
                      if (checked) {
                        setExpertDraft((prev) => [
                          ...prev,
                          { provider_id: provider.id, model: model.id },
                        ]);
                      } else {
                        setExpertDraft((prev) =>
                          prev.filter(
                            (x) =>
                              `${x.provider_id}::${x.model}` !== key,
                          ),
                        );
                      }
                    }}
                  >
                    <ProviderIcon providerId={provider.id} size={14} />
                    <span className={styles.fusionExpertName}>
                      {provider.name} / {model.name || model.id}
                    </span>
                    {isMain && (
                      <span className={styles.fusionMainTag}>
                        {t("modelSelector.fusionMainTag")}
                      </span>
                    )}
                  </Checkbox>
                </div>
              );
            }),
          )}
        </div>
      </Modal>
    </div>
  );
}
