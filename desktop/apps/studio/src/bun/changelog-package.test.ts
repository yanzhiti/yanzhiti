import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

/**
 * 发布链路门禁：更新说明必须**跟着安装包走**，且发布时必须自动归档版本段。
 *
 * 这两步都是"漏了不报错、用户那边只是弹窗空着"的静默失败，
 * 所以用文本门禁钉死：
 *   1. electrobun.config.ts 把 CHANGELOG 复制进载荷（bun/CHANGELOG.md）——
 *      漏了这条，打包应用里永远读不到更新说明；
 *   2. release.mjs 在构建之前归档 [Unreleased] —— 顺序反了，打出来的包
 *      里就没有当期版本段。
 */

const STUDIO_DIR = join(import.meta.dir, "..", "..");
const REPO_ROOT = join(STUDIO_DIR, "..", "..");

// 归档脚本是给 node 跑的 .mjs（发布脚本不能依赖 TS 运行时），
// 用动态导入绕开 TS 对包外路径的模块解析。
const archiveModule = await import(
  /* @vite-ignore */ `${join(REPO_ROOT, "scripts", "lib", "changelog-archive.mjs")}`
);
const archiveUnreleased = archiveModule.archiveUnreleased as (
  text: string,
  options: { version: string; date: string },
) => { text: string; archived: boolean; reason: string };

describe("打包配置（electrobun.config.ts）", () => {
  const config = readFileSync(join(STUDIO_DIR, "electrobun.config.ts"), "utf8");

  test("CHANGELOG 被复制到载荷的 bun/CHANGELOG.md", () => {
    expect(config).toMatch(/"\.changelog\/CHANGELOG\.md"\s*:\s*"bun\/CHANGELOG\.md"/);
  });

  test("构建期从仓库根同步 CHANGELOG，缺源文件时构建失败而不是静默降级", () => {
    expect(config).toContain("../../CHANGELOG.md");
    expect(config).toMatch(/existsSync\(CHANGELOG_SOURCE\)/);
    expect(config).toContain("copyFileSync(CHANGELOG_SOURCE, CHANGELOG_STAGED)");
  });
});

describe("发布脚本（release.mjs）", () => {
  const source = readFileSync(join(REPO_ROOT, "scripts", "release.mjs"), "utf8");

  test("归档步骤在构建之前执行（否则包里没有当期版本段）", () => {
    const archiveAt = source.indexOf("stepArchiveChangelog();");
    const buildAt = source.lastIndexOf("stepBuild();");
    expect(archiveAt).toBeGreaterThan(-1);
    expect(buildAt).toBeGreaterThan(-1);
    expect(archiveAt).toBeLessThan(buildAt);
  });

  test("归档结果会写回 CHANGELOG.md（dry-run 除外）", () => {
    expect(source).toContain("writeFileSync(changelogPath, result.text");
  });
});

describe("归档脚本（scripts/lib/changelog-archive.mjs）", () => {
  const SAMPLE = `# Changelog

## [Unreleased]

### Added / 新增

- **新功能**：说清楚。

## [0.2.5] - 2026-12-01

### Fixed / 修复

- 旧修复。
`;

  test("把 [Unreleased] 改写成 [版本] - 日期，并补一个空的 [Unreleased]", () => {
    const result = archiveUnreleased(SAMPLE, { version: "0.2.6", date: "2026-12-03" });
    expect(result.archived).toBe(true);
    expect(result.text).toContain("## [0.2.6] - 2026-12-03");
    expect(result.text).toContain("## [Unreleased]");
    expect(result.text.indexOf("## [Unreleased]")).toBeLessThan(
      result.text.indexOf("## [0.2.6] - 2026-12-03"),
    );
    // 内容搬到新标题下，旧版本段保持原样
    expect(result.text).toContain("- **新功能**：说清楚。");
    expect(result.text).toContain("## [0.2.5] - 2026-12-01");
  });

  test("幂等：该版本段已存在时不动文件", () => {
    const once = archiveUnreleased(SAMPLE, { version: "0.2.6", date: "2026-12-03" });
    const twice = archiveUnreleased(once.text, { version: "0.2.6", date: "2026-12-03" });
    expect(twice.archived).toBe(false);
    expect(twice.reason).toBe("already-archived");
    expect(twice.text).toBe(once.text);
  });

  test("[Unreleased] 为空：告警由调用方负责，脚本原样返回", () => {
    const result = archiveUnreleased("## [Unreleased]\n\n## [0.2.5] - 2026-12-01\n\n- 旧\n", {
      version: "0.2.6",
      date: "2026-12-03",
    });
    expect(result.archived).toBe(false);
    expect(result.reason).toBe("empty");
  });

  test("没有 [Unreleased] 段落时原样返回", () => {
    const result = archiveUnreleased("## [0.2.5] - 2026-12-01\n\n- 旧\n", {
      version: "0.2.6",
      date: "2026-12-03",
    });
    expect(result.archived).toBe(false);
    expect(result.reason).toBe("no-unreleased");
  });

  test("CRLF 文件归档后行尾仍是 CRLF（不制造整文件 diff）", () => {
    const crlf = "## [Unreleased]\r\n\r\n### Added\r\n\r\n- 新\r\n\r\n## [0.2.5] - 2026-12-01\r\n\r\n- 旧\r\n";
    const result = archiveUnreleased(crlf, { version: "0.2.6", date: "2026-12-03" });
    expect(result.archived).toBe(true);
    expect(result.text).toContain("## [0.2.6] - 2026-12-03\r\n");
    // 不能出现「孤立 \n」（即前面不是 \r 的换行）
    expect(/(^|[^\r])\n/.test(result.text)).toBe(false);
  });

  test("BOM 保留", () => {
    const withBom = "\uFEFF## [Unreleased]\n\n- 新\n\n## [0.2.5] - 2026-12-01\n\n- 旧\n";
    const result = archiveUnreleased(withBom, { version: "0.2.6", date: "2026-12-03" });
    expect(result.text.startsWith("\uFEFF")).toBe(true);
  });
});
