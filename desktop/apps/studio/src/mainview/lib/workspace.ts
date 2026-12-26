/**
 * 工作区（Agent 的文件夹）有两处会去选它：输入框上的工作区选择器、侧栏的项目段。
 * 展示名与「最近工作区」设置的解析 / 合并放在这里给两边共用 —— 各写一份的话，
 * 去重与条数上限迟早会不一致，于是"我在侧栏打开过的文件夹，选择器里找不到"。
 */

/** 最近工作区（AGENT_WORKSPACES）里保留几条。 */
const RECENTS_LIMIT = 8;

/** 路径展示名：最后一段目录名，当"项目名"用。Windows 反斜杠路径也要能正确切分。 */
export function workspaceLabel(path: string): string {
  const parts = path.split(/[/\\]/).filter(Boolean);
  return parts[parts.length - 1] ?? path;
}

/** 解析最近工作区设置：坏 JSON 与非字符串项一律丢掉 —— 菜单里少一条，好过整块炸掉。 */
export function parseWorkspaceRecents(raw: string | undefined | null): string[] {
  try {
    const parsed: unknown = JSON.parse(raw ?? "[]");
    return Array.isArray(parsed)
      ? parsed.filter((item): item is string => typeof item === "string")
      : [];
  } catch {
    return [];
  }
}

/**
 * 把工作区路径整理成存储形式：去掉末尾分隔符、Windows 盘符统一大写。
 * 保留原生分隔符（Windows 反斜杠、Unix 正斜杠）让显示自然 —— 真正的归一化在比较时做。
 */
function tidyWorkspacePath(path: string): string {
  if (!path) return path;
  const p = path.replace(/\/+$/, "").replace(/\\+$/, "");
  return p.replace(/^([a-z]):/i, (_, letter) => `${letter.toUpperCase()}:`);
}

/**
 * 两个工作区路径是否指向同一目录：容忍分隔符（`\` vs `/`）、末尾斜杠、Windows 盘符大小写差异。
 *
 * **Why:** 原生目录对话框返回的路径（如 `D:/GIT/foo`）与后端 `path.resolve` 标准化后的路径
 * （如 `D:\GIT\foo`）字符串不相等，导致列表项 `p === workspace` 严格比较失败，
 * 刚"打开文件夹"选中的目录加进了列表却不高亮、不显示勾号。
 */
export function sameWorkspace(a: string, b: string): boolean {
  if (!a && !b) return true;
  const key = (p: string) =>
    p
      .replace(/\\/g, "/")
      .replace(/\/+$/, "")
      .replace(/^([a-zA-Z]):/, (_, letter) => `${letter.toUpperCase()}:`);
  return key(a) === key(b);
}

/** 把一个工作区提到"最近"的首位：去重（宽松比较）+ 截到上限。 */
export function withRecentWorkspace(current: string[], path: string): string[] {
  const tidy = tidyWorkspacePath(path);
  return [tidy, ...current.filter((item) => !sameWorkspace(item, tidy))].slice(0, RECENTS_LIMIT);
}
