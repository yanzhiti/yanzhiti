/**
 * 版本号比较：更新检查（`bun/updates.ts`）、release 检查（`bun/release-check.ts`）
 * 与更新日志区间筛选（`shared/changelog.ts`）必须用**同一条规则**。
 *
 * 历史上有两份各自实现的 compareVersions（一份不剥 `v` 前缀、一份剥），
 * 谁在哪儿用哪份决定了「这算不算升级」—— 三处各写一遍迟早走偏，
 * 而走偏的表现是「明明升级了却不提示」或「降级被当成升级」，都很难复现。
 */

/** 去掉首尾空白与 `v` / `V` 前缀（`v0.2.5` 与 `0.2.5` 视为同一版本）。 */
export function normalizeVersion(version: string | null | undefined): string {
  return String(version ?? "")
    .trim()
    .replace(/^[vV]/, "");
}

/**
 * 逐段数值比较：`a < b` 返回负数，相等返回 0，`a > b` 返回正数。
 *
 * 非数字段按 0 处理（`0.2.5.0` 与 `0.2.5` 只差一段 0，因此相等）；
 * 段数不同时短的一方按 0 补齐。`-canary.3` 这类预发布后缀不参与比较 ——
 * 通道区分由调用方按 tag 过滤，不在这里猜。
 */
export function compareVersions(a: string | null | undefined, b: string | null | undefined): number {
  const pa = normalizeVersion(a).split(".");
  const pb = normalizeVersion(b).split(".");
  const length = Math.max(pa.length, pb.length);
  for (let i = 0; i < length; i++) {
    const na = Number.parseInt(pa[i] ?? "0", 10);
    const nb = Number.parseInt(pb[i] ?? "0", 10);
    const x = Number.isNaN(na) ? 0 : na;
    const y = Number.isNaN(nb) ? 0 : nb;
    if (x !== y) return x < y ? -1 : 1;
  }
  return 0;
}

/** `a` 是否是比 `b` 更新的版本（严格大于）。 */
export function isNewerVersion(a: string | null | undefined, b: string | null | undefined): boolean {
  return compareVersions(a, b) > 0;
}
