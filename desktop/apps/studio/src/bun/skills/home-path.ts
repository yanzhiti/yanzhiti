// 跨平台路径解析纯函数（规范：docs/spec-skills-home-path.md）。
// store.ts 的适配器路径运算必须经由这里，禁止自行假设 "/" 分隔符。

/** 绝对路径判断：POSIX `/...`、Windows 盘符 `X:\`/`X:/`、UNC `\\server`。 */
export function isAbsoluteLike(p: string): boolean {
  if (p.startsWith("/")) return true;
  if (p.startsWith("\\\\")) return true;
  return /^[a-zA-Z]:[\\/]/.test(p);
}

/**
 * abs 在 home 之下时返回正斜杠形式的 home 相对路径；否则原样返回 abs。
 * 正斜杠归一是本模块的核心约定：下游 detectDir 的 split("/") 只对它成立。
 */
export function toHomeRelative(abs: string, home: string): string {
  const a = abs.replace(/\\/g, "/");
  const h = home.replace(/\\/g, "/").replace(/\/+$/, "");
  if (a === h) return "";
  const prefix = h === "" ? "/" : h + "/";
  if (a.startsWith(prefix)) return a.slice(prefix.length);
  return abs;
}

/** 父目录（输入必须是已归一为正斜杠的路径）；不含 / 时原样返回。 */
export function parentDirOf(p: string): string {
  return p.includes("/") ? p.split("/").slice(0, -1).join("/") : p;
}

/** `~/x`、`~\x`、`~` 的剥离；非 tilde 开头返回 undefined。 */
export function stripTildePrefix(p: string): string | undefined {
  if (p.startsWith("~/") || p.startsWith("~\\")) return p.slice(2);
  if (p === "~") return "";
  return undefined;
}
