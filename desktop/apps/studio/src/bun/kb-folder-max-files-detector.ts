/**
 * 模型53：KB文件夹扫描上限自适应（规则模型，纯函数）。
 *
 * 替代 knowledge.ts 固定 KB_FOLDER_MAX_FILES=300。
 *
 * 特征：topLevelEntryCount（目录顶层条目数）。
 *
 * 规则：
 * - 顶层条目多(>50)→大项目→500文件
 * - 中等(10-50)→默认→300文件
 * - 少(<10)→小目录→150文件
 */

/**
 * 根据目录顶层条目数返回自适应扫描上限。
 *
 * @param topLevelEntryCount 目录顶层条目数
 * @returns 扫描文件上限
 */
export function getKbFolderMaxFiles(topLevelEntryCount: number): number {
  if (topLevelEntryCount > 50) {
    return 500;
  }
  if (topLevelEntryCount < 10) {
    return 150;
  }
  return 300;
}
