/**
 * 灵动岛昼夜用的「本机位置」解析。
 *
 * 规则（shared/solar.ts 是纯计算，这里是取数）：
 * - **不联网**：不发公网 IP 给任何第三方服务；
 * - **不落盘**：结果只留在本进程内存，每次启动重新解析；
 * - **开箱即用**：先用系统时区 / 区域离线推断出坐标，岛立刻就能按真实天色画；
 * - **可选升级**：Windows 位置服务已开启时，后台再问一次 WinRT Geolocator，
 *   成功才覆盖离线坐标；失败（权限关闭 / 超时 / 无 GPS）保持离线结果并留日志；
 * - 全部拿不到 → `null`，由 `isNightAt` 回退固定 6:00–18:00。
 *
 * 为什么系统定位是「可选升级」而不是主路径：桌面应用要拿到 WinRT 定位，
 * 需要用户在 Windows 设置里同时打开「位置服务」与「允许桌面应用访问位置」；
 * 实测默认机器两处都是 Deny。把主路径押在它上面会让绝大多数安装直接退回
 * 6–18，「按真实日出日落」形同虚设。离线推断是确定性的，系统定位只是精度加成。
 */

import { logEvent } from "./app-log";
import { spawn } from "./proc";
import {
  inferSystemLocation,
  localeRegion,
  standardOffsetMinutes,
  type SolarLocation,
} from "../shared/solar";

/** undefined = 还没解析过；null = 解析过但拿不到坐标。 */
let current: SolarLocation | null | undefined;
let probeStarted = false;
const listeners = new Set<(loc: SolarLocation) => void>();

/** 岛快照取位置：首次调用同步做离线推断，之后复用进程内结果。 */
export function islandSolarLocation(): SolarLocation | null {
  if (current === undefined) {
    try {
      const resolved = Intl.DateTimeFormat().resolvedOptions();
      const timeZone = resolved.timeZone ?? "";
      const region = localeRegion(resolved.locale ?? "");
      current = inferSystemLocation(timeZone, standardOffsetMinutes(), region);
      logEvent({
        level: "info",
        source: "app",
        event: "island.solar_location",
        message: current
          ? `岛昼夜位置：${current.source} 推断 (${current.lat.toFixed(3)}, ${current.lon.toFixed(3)})`
          : "岛昼夜位置：本机信息不足，回退固定 6:00–18:00",
        detail: { timeZone, region, location: current },
      });
    } catch (e) {
      current = null;
      logEvent({
        level: "warn",
        source: "app",
        event: "island.solar_location_failed",
        message: "读取本机时区 / 区域失败，岛昼夜回退固定 6:00–18:00",
        detail: { error: String(e) },
      });
    }
  }
  return current;
}

/** 系统定位升级成功后通知快照重推。返回取消订阅函数。 */
export function onIslandSolarLocationChange(fn: (loc: SolarLocation) => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function applySystemLocation(loc: SolarLocation): void {
  current = loc;
  logEvent({
    level: "info",
    source: "app",
    event: "island.solar_location_system",
    message: `Windows 系统定位生效 (${loc.lat.toFixed(4)}, ${loc.lon.toFixed(4)})`,
    detail: { location: loc },
  });
  for (const fn of listeners) {
    try {
      fn(loc);
    } catch (e) {
      logEvent({
        level: "warn",
        source: "app",
        event: "island.solar_location_listener_failed",
        message: "岛昼夜位置更新通知失败",
        detail: { error: String(e) },
      });
    }
  }
}

/**
 * Windows 系统定位探针（唯一一处外部进程调用）。
 *
 * 一次性、后台、固定脚本、无用户输入；不落盘、不联网。单进程且无子进程，
 * 超时直接 kill 即可（不需要按进程组回收，与推理引擎的子进程规则不同）。
 * 脚本先自检位置服务同意状态，Deny 时立刻退出，避免为拿不到的权限起 WinRT。
 * 非 Windows 平台直接跳过。
 */
const WINRT_PROBE_SCRIPT = [
  '$ErrorActionPreference = "Stop"',
  "$k = 'HKCU:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\location'",
  "$m = 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\location'",
  "try {",
  "  $cu = (Get-ItemProperty -Path $k -Name Value -ErrorAction SilentlyContinue).Value",
  "  $lm = (Get-ItemProperty -Path $m -Name Value -ErrorAction SilentlyContinue).Value",
  "  if ($cu -ne 'Allow' -or $lm -ne 'Allow') { exit 5 }",
  "  Add-Type -AssemblyName System.Runtime.WindowsRuntime | Out-Null",
  "  $T = [Windows.Devices.Geolocation.Geolocator, Windows.Devices.Geolocation, ContentType = WindowsRuntime]",
  "  $g = New-Object $T",
  "  $op = $g.GetGeopositionAsync()",
  "  $task = [System.WindowsRuntimeSystemExtensions]::AsTask($op)",
  "  if (-not $task.Wait(3500)) { exit 2 }",
  "  if ($task.Status -ne 5) { exit 3 }",
  "  $p = $task.Result.Coordinate.Point.Position",
  "  [pscustomobject]@{ lat = [double]$p.Latitude; lon = [double]$p.Longitude } | ConvertTo-Json -Compress",
  "} catch { exit 4 }",
].join("; ");

const PROBE_TIMEOUT_MS = 6_000;

async function probeWindowsLocation(): Promise<SolarLocation | null> {
  let proc: ReturnType<typeof spawn> | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  try {
    proc = spawn(
      [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-WindowStyle",
        "Hidden",
        "-Command",
        WINRT_PROBE_SCRIPT,
      ],
      { stdout: "pipe", stderr: "pipe" },
    );
    timer = setTimeout(() => {
      try {
        proc?.kill();
      } catch {
        // 已经退出。
      }
    }, PROBE_TIMEOUT_MS);
    // spawn（proc.ts）的 pipe 在类型上是 number(fd) | ReadableStream | undefined；
    // 显式收窄，别把 fd 当 body 传给 Response。stderr 一并抽干，避免子进程
    // 报错写满管道后卡住（不消费就永不退出）。
    const asBody = (v: number | ReadableStream<Uint8Array> | undefined | null) =>
      v && typeof v !== "number" ? v : null;
    const body = asBody(proc.stdout);
    const errBody = asBody(proc.stderr);
    const [text, , exitCode] = await Promise.all([
      body ? new Response(body).text() : Promise.resolve(""),
      errBody ? new Response(errBody).text() : Promise.resolve(""),
      proc.exited,
    ]);
    if (exitCode !== 0 || !body) return null;
    const parsed = JSON.parse(text.trim()) as { lat?: unknown; lon?: unknown };
    const lat = Number(parsed.lat);
    const lon = Number(parsed.lon);
    if (
      !Number.isFinite(lat) ||
      !Number.isFinite(lon) ||
      lat < -90 ||
      lat > 90 ||
      lon < -180 ||
      lon > 180
    ) {
      return null;
    }
    return { lat, lon, source: "system" };
  } catch {
    return null;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

/** 只在主进程启动时调用一次：离线坐标先就位，系统定位作为后台精度升级。 */
export function startIslandSolarLocationProbe(): void {
  if (probeStarted || process.platform !== "win32") return;
  probeStarted = true;
  // 先做一次离线解析（岛首帧快照不能等探针）。
  islandSolarLocation();
  void probeWindowsLocation()
    .then((loc) => {
      if (loc) {
        applySystemLocation(loc);
      } else {
        logEvent({
          level: "info",
          source: "app",
          event: "island.solar_location_system_unavailable",
          message: "Windows 系统定位不可用（权限关闭 / 超时 / 无定位），沿用本机时区推断",
        });
      }
    })
    .catch(() => {
      // 探针抛错（权限拒绝/异常）按「系统定位不可用」处理，沿用本机时区推断。
      logEvent({
        level: "info",
        source: "app",
        event: "island.solar_location_system_unavailable",
        message: "Windows 系统定位探针异常，沿用本机时区推断",
      });
    });
}
