/**
 * 真实天气拉取（岛民世界的「天上有什么」取数层）。
 *
 * 规则（与 island-location.ts 的立场一脉相承）：
 * - **数据源**：wttr.in 免费接口 —— 无 key、无账号、只收经纬度（`wttr.in/{lat},{lon}?format=j1`）。
 *   选它而非 Open-Meteo：实测国内直连环境 Open-Meteo 不可达，wttr.in 可达；
 *   请求里带的坐标来自 `islandSolarLocation()`（时区推断的城市级坐标，非 GPS 精确位置）；
 * - **内存态**：结果只留进程内存，不落盘；随岛快照下发；
 * - **节律**：成功后 30min 刷新；失败 5min 退避（断网时不打接口洪流）；
 *   12s 超时（wttr.in 冷启动 DNS/首包偏慢）；系统定位升级（坐标更准）立即重拉；
 * - **门禁**：`ISLAND_WEATHER` 设置（默认开）。关掉 = 不发任何网络请求，
 *   岛退回纯昼夜天色（shared/solar.ts）。
 *
 * 走 `bun/proxy.ts` 包装过的 global fetch，出网自动跟随用户的代理设置。
 */

import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import { islandSolarLocation, onIslandSolarLocationChange } from "./island-location";
import { wwoCategory, type IslandWeather } from "../shared/weather";

const REFRESH_MS = 30 * 60_000;
const RETRY_MS = 5 * 60_000;
/** 关闭态的慢速轮询：只为「重新打开后 ≤1min 恢复拉取」，期间不发任何网络请求。 */
const DISABLED_CHECK_MS = 60_000;
const TIMEOUT_MS = 12_000;

let current: IslandWeather | null = null;
let loopStarted = false;
let inFlight = false;
let timer: ReturnType<typeof setTimeout> | null = null;
const listeners = new Set<() => void>();

/** 岛快照取天气。null = 没拉到过 / 已关闭。过期判定在 deriveIslandWorld。 */
export function islandWeather(): IslandWeather | null {
  return current;
}

/** 天气更新后通知快照重推（island-state 订阅）。 */
export function onIslandWeatherChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function weatherEnabled(): boolean {
  return (getSetting("ISLAND_WEATHER") ?? "1") !== "0";
}

function notifyChanged(): void {
  for (const fn of listeners) {
    try {
      fn();
    } catch (e) {
      logEvent({
        level: "warn",
        source: "app",
        event: "island.weather_listener_failed",
        message: "岛天气更新通知失败",
        detail: { error: String(e) },
      });
    }
  }
}

async function fetchWeather(): Promise<void> {
  if (inFlight) return;
  if (!weatherEnabled()) {
    // 用户关闭：立即清空（岛退回纯昼夜天色）+ 慢速轮询守门，不发网络请求。
    if (current != null) {
      current = null;
      notifyChanged();
    }
    schedule(DISABLED_CHECK_MS);
    return;
  }
  const loc = islandSolarLocation();
  if (!loc) {
    schedule(RETRY_MS); // 没有坐标：无处可查，等定位解析再说。
    return;
  }
  inFlight = true;
  try {
    const url = `https://wttr.in/${loc.lat.toFixed(4)},${loc.lon.toFixed(4)}?format=j1`;
    const res = await fetch(url, { signal: AbortSignal.timeout(TIMEOUT_MS) });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const json = (await res.json()) as {
      current_condition?: Array<{ temp_C?: string; weatherCode?: string | number }>;
    };
    const cur = json.current_condition?.[0];
    const tempC = Number(cur?.temp_C);
    const code = Number(cur?.weatherCode);
    if (!Number.isFinite(tempC) || !Number.isFinite(code)) {
      throw new Error(`bad payload: ${JSON.stringify(json).slice(0, 200)}`);
    }
    const next: IslandWeather = {
      tempC,
      code,
      category: wwoCategory(code),
      fetchedAt: Date.now(),
    };
    const changed =
      current == null ||
      current.category !== next.category ||
      Math.abs(current.tempC - next.tempC) >= 0.5;
    current = next;
    logEvent({
      level: "info",
      source: "app",
      event: "island.weather_updated",
      message: `岛天气更新：code=${code} (${next.category ?? "未归类"}) ${tempC.toFixed(1)}℃`,
      detail: { location: loc, weather: next, changed },
    });
    if (changed) {
      notifyChanged();
    }
    schedule(REFRESH_MS);
  } catch (e) {
    // 失败保留旧值（derive 层按 TTL 判过期），退避重试。
    logEvent({
      level: "info",
      source: "app",
      event: "island.weather_failed",
      message: "拉取岛天气失败，稍后重试",
      detail: { error: String(e), retryMs: RETRY_MS },
    });
    schedule(RETRY_MS);
  } finally {
    inFlight = false;
  }
}

function schedule(delayMs: number): void {
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => {
    timer = null;
    void fetchWeather();
  }, delayMs);
}

/** 只在主进程启动时调用一次：位置先就位（islandSolarLocation 同步推断），随后拉第一笔天气。 */
export function startIslandWeatherLoop(): void {
  if (loopStarted) return;
  loopStarted = true;
  // Windows 系统定位升级（权限被允许时）→ 坐标更准 → 立即重拉。
  onIslandSolarLocationChange(() => void fetchWeather());
  void fetchWeather();
}
