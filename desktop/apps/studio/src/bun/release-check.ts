import { Updater } from "electrobun";
import { getSetting } from "./db/settings";
import { getBundleVersion } from "./paths";
import {
  RELEASE_REPO,
  RELEASES_URL,
  type ReleaseCheckResult,
  type ReleaseInfo,
} from "../shared/release";
import { detectReleaseCacheTtl } from "./release-cache-ttl-detector";
import { compareVersions } from "../shared/version";

// Gitee 匿名 API 限流较低，检查结果缓存（TTL 自适应，模型68），避免反复切页触发限流。

let cached: ReleaseCheckResult | null = null;
let inflight: Promise<ReleaseCheckResult> | null = null;

interface GiteeRelease {
  tag_name?: string;
  name?: string;
  body?: string;
  html_url?: string;
  published_at?: string;
  prerelease?: boolean;
}

async function doCheck(): Promise<ReleaseCheckResult> {
  const channel: "stable" | "beta" = getSetting("UPDATE_CHANNEL") === "beta" ? "beta" : "stable";

  let currentVersion = "0.0.0";
  try {
    const localInfo = await Updater.getLocalInfo();
    if (localInfo.version) currentVersion = localInfo.version;
  } catch {
    // 拿不到本地版本时回落到 bundle 的 version.json（dev / 未打包环境没有该文件，
    // getBundleVersion 返回 null）。不能停留在 0.0.0：那会把任何已发布版本都当成更新。
  }
  // Updater 读不到版本（dev 下没有 ../Resources/version.json）时 currentVersion 仍是占位
  // 0.0.0，此时用 bundle 版本兜底，避免把版本号低于当前 bundle 的 release 误报成新版本。
  if (currentVersion === "0.0.0") currentVersion = getBundleVersion() ?? currentVersion;

  try {
    const res = await fetch(`https://gitee.com/api/v5/repos/${RELEASE_REPO}/releases?per_page=30`, {
      headers: { "User-Agent": "yanzhiti-desk" },
      signal: AbortSignal.timeout(15_000),
    });
    if (!res.ok) {
      throw new Error(`Gitee API 返回 HTTP ${res.status}`);
    }
    const releases = (await res.json()) as GiteeRelease[];
    // stable 通道跳过 prerelease / 带连字符的 tag（如 v0.0.6-canary.1），beta 通道取最新一条。
    // ⚠️ /releases 接口不保证按发布时间倒序返回（GitCode 上实测最早创建的 v0.0.10 排在最前），
    // 所以不能用 find 直接取第一条，否则「关于」页会把最旧的 release 当成最新版本。
    // 这里显式挑版本号最大的一条。
    const candidates = releases.filter(
      (r) =>
        !!r.tag_name &&
        (channel === "beta" || (!r.prerelease && !(r.tag_name ?? "").includes("-"))),
    );
    let pick: GiteeRelease | undefined;
    for (const r of candidates) {
      if (!pick || compareVersions(r.tag_name ?? "", pick.tag_name ?? "") > 0) {
        pick = r;
      }
    }

    const result: ReleaseCheckResult = {
      currentVersion,
      channel,
      upToDate: false,
      latest: null,
      checkedAt: Date.now(),
    };
    if (pick?.tag_name) {
      const version = pick.tag_name.replace(/^v/, "");
      const latest: ReleaseInfo = {
        version,
        name: pick.name || pick.tag_name,
        body: pick.body ?? "",
        htmlUrl: pick.html_url || RELEASES_URL,
        publishedAt: pick.published_at ?? "",
      };
      result.latest = latest;
      result.upToDate = compareVersions(version, currentVersion) <= 0;
    }
    cached = result;
    return result;
  } catch (err) {
    // 失败不写缓存，避免一次网络抖动阻塞 10 分钟内的重试。
    const result: ReleaseCheckResult = {
      currentVersion,
      channel,
      upToDate: false,
      latest: null,
      checkedAt: Date.now(),
      error: err instanceof Error ? err.message : String(err),
    };
    return result;
  }
}

/**
 * 检查 Gitee 仓库是否有新 release。10 分钟内的重复调用直接返回缓存，
 * force=true 跳过缓存（用户手动点「检查更新」时）。
 */
export function checkReleaseUpdate(force = false): Promise<ReleaseCheckResult> {
  if (
    !force &&
    cached &&
    Date.now() - cached.checkedAt < detectReleaseCacheTtl(!!cached.error, cached.upToDate)
  ) {
    return Promise.resolve(cached);
  }
  if (inflight) return inflight;
  inflight = doCheck().finally(() => {
    inflight = null;
  });
  return inflight;
}

/** 返回上次检查结果（供页面首屏展示），从未检查过为 null。 */
export function getReleaseCheckResult(): ReleaseCheckResult | null {
  return cached;
}
