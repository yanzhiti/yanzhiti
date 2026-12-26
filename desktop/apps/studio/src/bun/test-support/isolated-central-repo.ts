/**
 * 测试隔离：把中央技能库指向临时目录。
 *
 * 背景：中央技能库默认落在 ~/.agents/skills —— 用户真实目录。测试直接往那儿写有
 * 两个后果：
 * 1. 污染用户环境（覆盖同名技能，如 project-build-deploy / test-skill-001）；
 * 2. 多个测试文件并行写同一个目录互相干扰，全量跑时偶发失败。
 *
 * SKILLS_CENTRAL_PATH 是 device scope 设置，device DB 位于 test-preload 建的临时数据
 * 目录里，所以测试里改这个设置不会碰到用户真实配置。
 */
import { afterAll, beforeAll } from "bun:test";
import { mkdtempSync, rmSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { setCentralRepoPath } from "../skills/central-repo";

/**
 * 隔离中央技能库，返回隔离目录的绝对路径。
 *
 * 在测试文件顶层调用：beforeAll 把中央库指向临时目录，afterAll 清空设置并删除目录。
 * 产物断言一律用返回的路径，别再拼 homedir()。
 */
export function useIsolatedCentralRepo(prefix = "central-repo-"): string {
  const dir = mkdtempSync(join(tmpdir(), prefix));
  beforeAll(() => setCentralRepoPath(dir));
  afterAll(() => {
    setCentralRepoPath("");
    rmSync(dir, { recursive: true, force: true });
  });
  return dir;
}
