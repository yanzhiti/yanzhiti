// Gitee Release 版本检查：主进程（release-check.ts）与前端（about-tab）共用。

/**
 * 上游仓库（`owner/name`）。**这是发布链路唯一的仓库地址来源**：
 * 应用内更新检查、`yanzhiti update`、打包时的 release baseUrl
 * （electrobun.config.ts）、关于页链接、以及发布产物上传（scripts/release.mjs）
 * 都从这里取，不要再各自硬编码一份。
 *
 * ⚠️ 改这个值之前先确认目标仓库**真的存在且有 release**：
 * 更新检查会去打 `gitee.com/api/v5/repos/<它>/releases`，仓库不存在就是 404 ——
 * 「检查更新」会直接显示失败。要换成自有仓库时，这里是第一处、也是唯一一处代码改动；
 * 另外还有三处不在代码里、需要同步改的地方：
 *   - package.json 与 apps/studio/package.json 的 repository.url（元数据，不影响运行）
 *   - README.md / README.en.md 的「下载」链接
 */
export const RELEASE_REPO = "minglinli/yanzhiti";

export const RELEASE_REPO_URL = `https://gitee.com/${RELEASE_REPO}`;

/**
 * 人工下载 / 发布页。注意：Electrobun Updater 的 baseUrl 不走 raw 直链 ——
 * Gitee raw 对大文件（实测 >50MB）强制登录，匿名 403；更新器产物挂在固定
 * tag `stable` 的 Release 附件上（匿名可下，releases/download/{tag}/{file}，
 * 302 到签名 CDN 地址），baseUrl 在 electrobun.config.ts 里单独拼。
 * release.mjs 每次发布时对该 Release 删旧附件 → 传新附件。
 */
export const RELEASES_URL = `${RELEASE_REPO_URL}/releases`;

/** 更新器产物流（update.json + tar.zst）所在的固定 Release tag。 */
export const UPDATER_RELEASE_TAG = "stable";

export interface ReleaseInfo {
  version: string;
  name: string;
  body: string;
  htmlUrl: string;
  publishedAt: string;
}

export interface ReleaseCheckResult {
  currentVersion: string;
  channel: "stable" | "beta";
  /** true = 已是当前通道下最新版本（仓库没有 release 时为 false）。 */
  upToDate: boolean;
  /** 当前通道下最新 release；仓库还没有发布时为 null。 */
  latest: ReleaseInfo | null;
  checkedAt: number;
  error?: string;
}
