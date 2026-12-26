/**
 * 模型52：产物扫描限制自适应（规则模型，纯函数）。
 *
 * 替代 agent-artifacts.ts 固定 MAX_SCAN_FILES=20000 / MAX_REGISTER=50。
 *
 * 特征：topLevelEntryCount（工作区顶层目录条目数）。
 *
 * 规则：
 * - 顶层条目多(>20)→大项目→扫描30000+登记80（兜底别漏）
 * - 中等(5-20)→默认→扫描20000+登记50
 * - 少(<5)→小项目→扫描10000+登记30（快速完成）
 */

export type ArtifactScanLimits = {
  /** 扫描文件上限。 */
  maxScanFiles: number;
  /** 登记产物上限。 */
  maxRegister: number;
};

/**
 * 根据工作区顶层条目数返回自适应扫描限制。
 *
 * @param topLevelEntryCount 工作区顶层目录条目数
 * @returns 自适应限制
 */
export function getArtifactScanLimits(topLevelEntryCount: number): ArtifactScanLimits {
  if (topLevelEntryCount > 20) {
    return { maxScanFiles: 30000, maxRegister: 80 };
  }
  if (topLevelEntryCount < 5) {
    return { maxScanFiles: 10000, maxRegister: 30 };
  }
  return { maxScanFiles: 20000, maxRegister: 50 };
}
