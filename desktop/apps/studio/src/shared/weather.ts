/**
 * 真实天气的类型与纯推导（岛民世界的「天上有什么」）。
 *
 * 数据源：wttr.in 免费接口（无 key、无账号、只收经纬度；实测国内直连可达，
 * Open-Meteo 在无代理环境不可达）。取数在 bun/island-weather.ts。
 * 本文件只做三件事：
 * 1. `IslandWeather` / `IslandSkyCategory` 的类型契约（快照与 webview 共用）；
 * 2. WWO weather code → 天象分类的纯映射（wttr.in 的 current_condition.weatherCode）；
 * 3. 过期阈值常量。
 *
 * 设计约束（shared/island.ts 的「无事件不渲染」同一条铁律）：
 * - 分类在**取数适配层**算好随快照下发（`category`），derive 只做新鲜度判定 ——
 *   换天气源不用动渲染层；认不出的码 → null，只画昼夜天色；
 * - 昼夜权威是 shared/solar.ts 的日出日落（与岛现有 night 一致），
 *   不用天气源的时刻 —— 两处时钟来源不同会产生边界闪烁。
 */

/** 天象分类（世界层渲染只认这七类 + null = 不画）。 */
export type IslandSkyCategory =
  | "clear" // 晴
  | "partly" // 少云 / 多云
  | "overcast" // 阴
  | "fog" // 雾 / 霾
  | "rain" // 雨（含毛毛雨 / 阵雨 / 冻雨 / 冰粒）
  | "snow" // 雪（含阵雪 / 吹雪）
  | "storm"; // 雷暴

/** 一次真实天气快照（主进程拉取，随岛快照下发）。 */
export type IslandWeather = {
  /** 气温（℃）。 */
  tempC: number;
  /** 天气源的原始码（wttr.in = WWO weather code，保留供诊断）。 */
  code: number;
  /** 取数层按 WWO 码归好的天象分类；认不出 = null（只画昼夜天色）。 */
  category: IslandSkyCategory | null;
  /** 拉取成功的时间（ms epoch）。过期判定见 WEATHER_TTL_MS。 */
  fetchedAt: number;
};

/**
 * 天气数据的有效期：超过即视为失效（按「无数据」处理，不画天象）。
 * 拉取周期 30min；2h 拿不到新数据说明网络长期不可用，宁可退回纯昼夜天色。
 */
export const WEATHER_TTL_MS = 2 * 60 * 60_000;

/**
 * WWO weather code（wttr.in 的 weatherCode）→ 天象分类。
 *
 * WWO 全表：113 晴；116 局部多云；119 多云；122 阴；143 薄雾；179 局部小雪；
 * 182/185 雨夹雪；200 雷暴前兆；227/230 吹雪/暴雪；248 雾；260 冻雾；
 * 263/266/281/283/284 毛毛雨/冻毛毛雨；293-308 小雨~大雨；311/314 冻雨；
 * 317/320 雨夹雪；323-338 雪；350/374/377 冰粒；353/356/359 阵雨；
 * 362/365 阵性雨夹雪；368/371 阵雪；386/392/393/396/399 雷暴。
 * 表外 / 非法值 → null。
 */
export function wwoCategory(code: number): IslandSkyCategory | null {
  if (!Number.isInteger(code) || code < 0 || code > 399) return null;
  if (code === 113) return "clear";
  if (code === 116) return "partly";
  if (code === 119 || code === 122) return "overcast";
  if (code === 143 || code === 248 || code === 260) return "fog";
  if (code === 200 || code === 386 || code === 392 || code === 393 || code === 396 || code === 399)
    return "storm";
  if (
    code === 179 ||
    code === 227 ||
    code === 230 ||
    (code >= 323 && code <= 338) ||
    code === 368 ||
    code === 371
  )
    return "snow";
  if (
    code === 176 || // 局部零星小雨（实测上海就报这个码，漏了它全城「无天象」）
    (code >= 263 && code <= 284) ||
    (code >= 293 && code <= 308) ||
    code === 182 ||
    code === 185 || // 雨夹雪（182/185）：按雨渲染，比误判成雪好
    code === 311 ||
    code === 314 || // 冻雨
    code === 317 ||
    code === 320 || // 雨夹雪：按雨渲染
    code === 350 ||
    (code >= 353 && code <= 359) ||
    (code >= 362 && code <= 365) ||
    code === 374 ||
    code === 377
  ) {
    return "rain";
  }
  return null;
}
