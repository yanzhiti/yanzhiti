/**
 * 数据目录的归属判断（`isYanzhitiDataPath`）。
 *
 * 这个函数决定 Agent 的凭据拦截范围，两个方向都会出事：
 * - 判宽了：`YANZHITI_DATA_DIR` 被指向临时目录时（测试隔离 / `yanzhiti` CLI 都会这么干），
 *   把父目录一起算进去会把整片 `/tmp` 变成禁区，工作区里正常的文件读写被误报成
 *   "访问凭据路径"（实测就是这么挂的：media-tools 的参考图被当成凭据拒了）；
 * - 判窄了：靠写死的路径名字去匹配真实布局 `<appData>/<标识>/<频道>`，
 *   名字对不上就永远匹配不到 —— 设置表里的云端 API Key 一个字节都没拦住。
 */
import { afterEach, describe, expect, test } from "bun:test";
import path from "path";
import { tmpdir } from "os";

import { getDataDir, isYanzhitiDataPath } from "./paths";

// 大小写折叠只在 win32 下生效（NTFS 大小写不敏感；POSIX 文件系统大小写敏感，
// 字面比较即正确），「Windows 大小写变体」用例非 win32 平台 skip。
const isWin = process.platform === "win32";

const saved = process.env.YANZHITI_DATA_DIR;

afterEach(() => {
  if (saved === undefined) delete process.env.YANZHITI_DATA_DIR;
  else process.env.YANZHITI_DATA_DIR = saved;
});

describe("isYanzhitiDataPath", () => {
  test("数据目录自己与它的内容算（测试环境下它就是临时目录，照样算）", () => {
    process.env.YANZHITI_DATA_DIR = path.join(tmpdir(), "yanzhiti-desk-data");
    expect(isYanzhitiDataPath(getDataDir())).toBe(true);
    expect(isYanzhitiDataPath(path.join(getDataDir(), "settings.db"))).toBe(true);
    expect(isYanzhitiDataPath(path.join(getDataDir(), "logs", "app.log"))).toBe(true);
  });

  test("数据目录的**父目录**不算：否则临时目录整片变成禁区", () => {
    // YANZHITI_DATA_DIR=<tmp>/yanzhiti-desk-data 时，父目录是 <tmp> 本身。
    // 把它当成凭据目录，工作区里任何临时文件都会被拒（参考图 / 截图 / 导出的产物）。
    process.env.YANZHITI_DATA_DIR = path.join(tmpdir(), "yanzhiti-desk-data");
    expect(isYanzhitiDataPath(tmpdir())).toBe(false);
    expect(isYanzhitiDataPath(path.join(tmpdir(), "某个工作区", "photo.png"))).toBe(false);
  });

  test("前缀相同的兄弟目录不算（不是 startsWith 的字面比较）", () => {
    process.env.YANZHITI_DATA_DIR = path.join(tmpdir(), "yanzhiti-desk-data");
    expect(isYanzhitiDataPath(path.join(tmpdir(), "yanzhiti-desk-data-别的"))).toBe(false);
    expect(isYanzhitiDataPath(path.join(tmpdir(), "yanzhiti-desk-data-别的", "x"))).toBe(false);
  });

  // 平台 skip：pathCaseFold 仅在 win32 下生效（见顶部说明）。
  (isWin ? test : test.skip)("Windows 大小写变体也要拦住（NTFS 大小写不敏感，字面比较拦不住）", () => {
    // `C:\Data\Stable` 与 `c:\data\stable` 在 Windows 上是同一个目录：
    // 换个大小写就能把数据目录里的数据库 / 设置表"挪出"凭据拦截范围，
    // 正是"看起来拦住了其实没拦住"的那类洞。
    process.env.YANZHITI_DATA_DIR = path.join(tmpdir(), "Yanzhiti-Desk-Data");
    const variants = [
      path.join(tmpdir(), "yanzhiti-desk-data"),
      path.join(tmpdir(), "YANZHITI-DESK-DATA"),
      path.join(tmpdir(), "yanzhiti-desk-data", "logs", "app.log"),
    ];
    for (const v of variants) {
      expect(isYanzhitiDataPath(v)).toBe(true);
    }
  });

  test("真实布局下标识目录也算：dev / canary / 正式频道各有密钥", () => {
    // 不设 YANZHITI_DATA_DIR 时走真实规则 `<appData>/yanzhiti-desk.yanzhiti.com/<频道>`。
    delete process.env.YANZHITI_DATA_DIR;
    const dataDir = getDataDir();
    expect(isYanzhitiDataPath(dataDir)).toBe(true);
    expect(isYanzhitiDataPath(path.join(dataDir, "yanzhiti-desk.db"))).toBe(true);
    // 标识目录（`<appData>/yanzhiti-desk.yanzhiti.com`）本身与其它频道都在内。
    const identifierDir = path.dirname(dataDir);
    // 标识目录以 yanzhiti-desk* 开头。
    if (path.basename(identifierDir).startsWith("yanzhiti-desk")) {
      expect(isYanzhitiDataPath(identifierDir)).toBe(true);
      expect(isYanzhitiDataPath(path.join(identifierDir, "canary"))).toBe(true);
    }
  });
});
