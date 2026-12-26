/**
 * 太阳位置 / 昼夜判定（shared 层纯函数，主进程与岛 webview 共用）。
 *
 * 灵动岛的「白天 / 天黑」是**自然天色**，不再复用桌宠 TTS 深夜静音的
 * 22–08 作息窗口：TTS 静音是「声音会不会吵到人」，岛的昼夜是「外面天黑没黑」，
 * 两者本就不是同一件事。桌宠窗夜景、TTS 门控、拖岛台词静音仍由
 * `pet.ts::isPetQuietHour` 独家决定，本文件不参与。
 *
 * 位置来源（由 bun/island-location.ts 决定，本文件只消费 lat/lon）：
 *   1. Windows 系统定位（用户允许时）；
 *   2. 本机系统时区 / 区域离线推断（不联网、不要权限）；
 *   3. 都拿不到 → `daylight = null`，回退固定 6:00–18:00。
 *
 * 日出 / 日落算法取 SunCalc 的太阳位置模型（NOAA 同源，误差约 1 分钟）：
 * 高度角 -0.833° = 太阳**上边缘**越过地平线，含大气折射与日面半径，
 * 对应「严格日出 / 日落」而不是民用暮光。极昼 / 极夜用 ±Infinity 表达，
 * 判定式不需要额外分支。
 */

/** 岛昼夜用的位置（东经 / 北纬为正，单位度）。 */
export type SolarLocationSource = "system" | "timezone" | "region";
export type SolarLocation = {
  lat: number;
  lon: number;
  source: SolarLocationSource;
};

/** 当地当天的日出 / 日落（epoch ms）。 */
export type Daylight = {
  /** 极昼为 -Infinity，极夜为 +Infinity。 */
  sunriseAt: number;
  /** 极昼为 +Infinity，极夜为 -Infinity。 */
  sunsetAt: number;
};

/** 无位置信息时的兜底：固定 6:00–18:00 为白天（本地时钟）。 */
export const SOLAR_FALLBACK = { dayStartHour: 6, dayEndHour: 18 } as const;

const RAD = Math.PI / 180;
const DAY_MS = 86_400_000;
const J1970 = 2_440_588;
const J2000 = 2_451_545;
const OBLIQUITY = 23.4397 * RAD;
/** -0.833°：标准日出/日落（太阳上边缘 + 大气折射）。 */
const SUNRISE_SUNSET_ALTITUDE = -0.833 * RAD;

function toJulian(at: number): number {
  return at / DAY_MS - 0.5 + J1970;
}
function toDays(at: number): number {
  return toJulian(at) - J2000;
}
function fromJulian(j: number): number {
  return (j + 0.5 - J1970) * DAY_MS;
}
function solarMeanAnomaly(d: number): number {
  return RAD * (357.5291 + 0.98560028 * d);
}
function eclipticLongitude(M: number): number {
  const C = RAD * (1.9148 * Math.sin(M) + 0.02 * Math.sin(2 * M) + 0.0003 * Math.sin(3 * M));
  const P = RAD * 102.9372;
  return M + C + P + OBLIQUITY + Math.PI;
}
/** 太阳过中天（julian day）。 */
function solarTransitJ(ds: number, M: number, L: number): number {
  return J2000 + ds + 0.0053 * Math.sin(M) - 0.0069 * Math.sin(2 * L);
}
function approxTransit(Ht: number, lw: number, n: number): number {
  return 0.0009 + (Ht + lw) / (2 * Math.PI) + n;
}
function julianCycle(d: number, lw: number): number {
  return Math.round(d - 0.0009 - lw / (2 * Math.PI));
}

/**
 * 计算 `atMs` 所在**本地日历日**的日出 / 日落。
 *
 * 用本地正午做基准日：julianCycle 会把时刻归到最近的太阳中天周期，
 * 正午不会跨到前后的日历日（东西十二区边界也不会）。
 * 入参非法 / 经纬度越界返回 null，由调用方走 6–18 兜底。
 */
export function solarDaylight(atMs: number, lat: number, lon: number): Daylight | null {
  if (
    !Number.isFinite(atMs) ||
    !Number.isFinite(lat) ||
    !Number.isFinite(lon) ||
    lat < -90 ||
    lat > 90 ||
    lon < -180 ||
    lon > 180
  ) {
    return null;
  }
  const day = new Date(atMs);
  if (Number.isNaN(day.getTime())) return null;
  const localNoon = new Date(
    day.getFullYear(),
    day.getMonth(),
    day.getDate(),
    12,
    0,
    0,
    0,
  ).getTime();

  const lw = RAD * -lon;
  const phi = RAD * lat;
  const d = toDays(localNoon);
  const n = julianCycle(d, lw);
  const ds = approxTransit(0, lw, n);
  const M = solarMeanAnomaly(ds);
  const L = eclipticLongitude(M);
  const dec = Math.asin(Math.sin(L) * Math.sin(OBLIQUITY));
  const Jnoon = solarTransitJ(ds, M, L);

  const cosH =
    (Math.sin(SUNRISE_SUNSET_ALTITUDE) - Math.sin(phi) * Math.sin(dec)) /
    (Math.cos(phi) * Math.cos(dec));
  // cosH > 1：太阳整天升不到地平线上（极夜）；< -1：整天不落（极昼）。
  if (cosH > 1) {
    return { sunriseAt: Number.POSITIVE_INFINITY, sunsetAt: Number.NEGATIVE_INFINITY };
  }
  if (cosH < -1) {
    return { sunriseAt: Number.NEGATIVE_INFINITY, sunsetAt: Number.POSITIVE_INFINITY };
  }
  const w = Math.acos(cosH);
  const Jset = solarTransitJ(approxTransit(w, lw, n), M, L);
  const Jrise = Jnoon - (Jset - Jnoon);
  const sunriseAt = fromJulian(Jrise);
  const sunsetAt = fromJulian(Jset);
  if (!Number.isFinite(sunriseAt) || !Number.isFinite(sunsetAt)) return null;
  return { sunriseAt, sunsetAt };
}

/**
 * 现在是不是「天黑」。
 *
 * `daylight === null` = 没有可用位置 → 固定 6:00–18:00 为白天。
 * 极昼 / 极夜由 ±Infinity 自然落位，无需特判。
 */
export function isNightAt(nowMs: number, daylight: Daylight | null): boolean {
  if (!daylight) {
    const h = new Date(nowMs).getHours();
    return h < SOLAR_FALLBACK.dayStartHour || h >= SOLAR_FALLBACK.dayEndHour;
  }
  return nowMs < daylight.sunriseAt || nowMs >= daylight.sunsetAt;
}

/** 本地时区的**标准** UTC 偏移（分钟，与 getTimezoneOffset 同号）。取 1 月 / 7 月较大值以避开 DST。 */
export function standardOffsetMinutes(atMs: number = Date.now()): number {
  const d = new Date(atMs);
  return Math.max(
    new Date(d.getFullYear(), 0, 1).getTimezoneOffset(),
    new Date(d.getFullYear(), 6, 1).getTimezoneOffset(),
  );
}

/** Intl locale（如 "zh-Hans-CN"）里的区域码。 */
export function localeRegion(locale: string): string {
  const parts = locale.split("-");
  return parts.length > 1 ? parts[parts.length - 1]!.toUpperCase() : "";
}

/**
 * IANA 时区 → 该时区代表城市坐标（比「国家中心」准，尤其跨多个时区的国家）。
 * 只放**有实际城市含义**的常用区；不在表里的时区走下面的「区域纬度 + 标准子午线」通用规则。
 */
const TIMEZONE_COORDS: Record<string, readonly [number, number]> = {
  // 中国
  "Asia/Shanghai": [31.2304, 121.4737],
  "Asia/Chongqing": [29.563, 106.5516],
  "Asia/Urumqi": [43.8256, 87.6168],
  "Asia/Harbin": [45.8038, 126.5349],
  "Asia/Kashgar": [39.4704, 75.9898],
  "Asia/Hong_Kong": [22.3193, 114.1694],
  "Asia/Macau": [22.1987, 113.5439],
  "Asia/Taipei": [25.033, 121.5654],
  // 东亚 / 东南亚 / 南亚
  "Asia/Tokyo": [35.6762, 139.6503],
  "Asia/Seoul": [37.5665, 126.978],
  "Asia/Singapore": [1.3521, 103.8198],
  "Asia/Bangkok": [13.7563, 100.5018],
  "Asia/Jakarta": [-6.2088, 106.8456],
  "Asia/Manila": [14.5995, 120.9842],
  "Asia/Kuala_Lumpur": [3.139, 101.6869],
  "Asia/Ho_Chi_Minh": [10.8231, 106.6297],
  "Asia/Hanoi": [21.0278, 105.8342],
  "Asia/Phnom_Penh": [11.5564, 104.9282],
  "Asia/Vientiane": [17.9757, 102.6331],
  "Asia/Yangon": [16.8661, 96.1951],
  "Asia/Dhaka": [23.8103, 90.4125],
  "Asia/Kathmandu": [27.7172, 85.324],
  "Asia/Kolkata": [22.5726, 88.3639],
  "Asia/Colombo": [6.9271, 79.8612],
  "Asia/Male": [4.1755, 73.5093],
  "Asia/Karachi": [24.8607, 67.0011],
  "Asia/Tashkent": [41.2995, 69.2401],
  "Asia/Almaty": [43.222, 76.8512],
  // 西亚
  "Asia/Dubai": [25.2048, 55.2708],
  "Asia/Riyadh": [24.7136, 46.6753],
  "Asia/Tehran": [35.6892, 51.389],
  "Asia/Baghdad": [33.3152, 44.3661],
  "Asia/Jerusalem": [31.7683, 35.2137],
  "Asia/Beirut": [33.8938, 35.5018],
  "Asia/Amman": [31.9454, 35.9284],
  "Asia/Baku": [40.4093, 49.8671],
  "Asia/Tbilisi": [41.7151, 44.8271],
  "Asia/Yerevan": [40.1792, 44.4991],
  // 欧洲
  "Europe/London": [51.5074, -0.1278],
  "Europe/Dublin": [53.3498, -6.2603],
  "Europe/Paris": [48.8566, 2.3522],
  "Europe/Berlin": [52.52, 13.405],
  "Europe/Madrid": [40.4168, -3.7038],
  "Europe/Rome": [41.9028, 12.4964],
  "Europe/Amsterdam": [52.3676, 4.9041],
  "Europe/Brussels": [50.8503, 4.3517],
  "Europe/Zurich": [47.3769, 8.5417],
  "Europe/Vienna": [48.2082, 16.3738],
  "Europe/Prague": [50.0755, 14.4378],
  "Europe/Warsaw": [52.2297, 21.0122],
  "Europe/Budapest": [47.4979, 19.0402],
  "Europe/Bucharest": [44.4268, 26.1025],
  "Europe/Sofia": [42.6977, 23.3219],
  "Europe/Athens": [37.9838, 23.7275],
  "Europe/Istanbul": [41.0082, 28.9784],
  "Europe/Lisbon": [38.7223, -9.1393],
  "Europe/Stockholm": [59.3293, 18.0686],
  "Europe/Oslo": [59.9139, 10.7522],
  "Europe/Copenhagen": [55.6761, 12.5683],
  "Europe/Helsinki": [60.1699, 24.9384],
  "Europe/Moscow": [55.7558, 37.6173],
  "Europe/Kyiv": [50.4501, 30.5234],
  "Europe/Minsk": [53.9006, 27.559],
  // 美洲
  "America/New_York": [40.7128, -74.006],
  "America/Chicago": [41.8781, -87.6298],
  "America/Denver": [39.7392, -104.9903],
  "America/Los_Angeles": [34.0522, -118.2437],
  "America/Phoenix": [33.4484, -112.074],
  "America/Anchorage": [61.2181, -149.9003],
  "America/Toronto": [43.6532, -79.3832],
  "America/Vancouver": [49.2827, -123.1207],
  "America/Edmonton": [53.5461, -113.4938],
  "America/Winnipeg": [49.8951, -97.1384],
  "America/Halifax": [44.6488, -63.5752],
  "America/Mexico_City": [19.4326, -99.1332],
  "America/Bogota": [4.711, -74.0721],
  "America/Lima": [-12.0464, -77.0428],
  "America/Santiago": [-33.4489, -70.6693],
  "America/Argentina/Buenos_Aires": [-34.6037, -58.3816],
  "America/Sao_Paulo": [-23.5505, -46.6333],
  "Pacific/Honolulu": [21.3099, -157.8581],
  // 大洋洲 / 非洲
  "Australia/Sydney": [-33.8688, 151.2093],
  "Australia/Melbourne": [-37.8136, 144.9631],
  "Australia/Brisbane": [-27.4698, 153.0251],
  "Australia/Perth": [-31.9505, 115.8605],
  "Australia/Adelaide": [-34.9285, 138.6007],
  "Pacific/Auckland": [-36.8485, 174.7633],
  "Africa/Cairo": [30.0444, 31.2357],
  "Africa/Johannesburg": [-26.2041, 28.0473],
  "Africa/Lagos": [6.5244, 3.3792],
  "Africa/Nairobi": [-1.2921, 36.8219],
  "Africa/Casablanca": [33.5731, -7.5898],
  "Africa/Algiers": [36.7538, 3.0588],
};

/** 时区不在表里时的通用回落：区域代表纬度（国家中心纬度，不依赖网络）。 */
const REGION_LATITUDE: Record<string, number> = {
  CN: 35.0,
  HK: 22.3,
  MO: 22.2,
  TW: 23.7,
  JP: 36.2,
  KR: 36.5,
  SG: 1.35,
  TH: 15.9,
  VN: 16.0,
  ID: -2.5,
  PH: 12.9,
  MY: 4.2,
  IN: 22.0,
  PK: 30.0,
  BD: 23.7,
  NP: 28.0,
  LK: 7.9,
  MM: 21.0,
  KH: 12.6,
  LA: 18.0,
  MN: 46.9,
  KZ: 48.0,
  UZ: 41.0,
  AE: 24.0,
  SA: 24.0,
  IR: 32.0,
  IQ: 33.0,
  IL: 31.5,
  TR: 39.0,
  RU: 61.5,
  UA: 49.0,
  BY: 53.7,
  GB: 54.0,
  IE: 53.3,
  FR: 46.6,
  DE: 51.2,
  ES: 40.2,
  IT: 42.8,
  PT: 39.4,
  NL: 52.1,
  BE: 50.6,
  CH: 46.8,
  AT: 47.5,
  CZ: 49.8,
  PL: 52.0,
  SE: 62.0,
  NO: 61.0,
  DK: 56.0,
  FI: 64.0,
  GR: 39.1,
  RO: 45.9,
  HU: 47.2,
  US: 39.8,
  CA: 56.1,
  MX: 23.6,
  BR: -10.8,
  AR: -35.4,
  CL: -35.7,
  CO: 4.6,
  PE: -9.2,
  AU: -25.3,
  NZ: -41.5,
  ZA: -29.0,
  EG: 26.8,
  NG: 9.1,
  KE: 0.0,
  MA: 31.8,
  DZ: 28.0,
};

/**
 * 从本机系统设置离线推断经纬度（不联网、不要权限）。
 *
 * - 已知 IANA 时区 → 直接用代表城市坐标（最准）；
 * - 否则：经度取该时区**标准子午线**（UTC+8 → 东经 120°，UTC+5:30 → 东经 82.5°），
 *   纬度取区域中心纬度。标准子午线比「国家中心经度」更贴近人口聚居地。
 * - 区域也认不出 → null，交给 `isNightAt` 走 6–18 兜底。
 */
export function inferSystemLocation(
  timeZone: string,
  standardOffsetMin: number,
  region: string,
): SolarLocation | null {
  const exact = TIMEZONE_COORDS[timeZone];
  if (exact) return { lat: exact[0], lon: exact[1], source: "timezone" };

  const lat = REGION_LATITUDE[region];
  if (lat == null || !Number.isFinite(standardOffsetMin)) return null;
  const lon = -standardOffsetMin / 4; // 每 4 分钟 = 1 度经度
  if (lon < -180 || lon > 180) return null;
  return { lat, lon, source: "region" };
}
