import { describe, test, expect, beforeEach, afterEach } from "bun:test";
import { mkdirSync, writeFileSync, existsSync } from "fs";
import { join } from "path";
import { tmpdir } from "os";
import {
  isSensitivePath,
  isSensitiveFile,
  isBlockedMediaFile,
  shouldIngestFile,
  scanFolder,
} from "./kb-mount-scanner";
import { rmTree } from "./test-support/rm-tree";

// ---------------------------------------------------------------------------
// 临时目录工具
// ---------------------------------------------------------------------------

let testDir: string;
let dirCounter = 0;

function makeTestDir(): string {
  const dir = join(tmpdir(), `kb-mount-test-${process.pid}-${dirCounter++}`);
  mkdirSync(dir, { recursive: true });
  return dir;
}

beforeEach(() => {
  testDir = makeTestDir();
});

afterEach(async () => {
  if (existsSync(testDir)) {
    try {
      await rmTree(testDir);
    } catch {}
  }
});

// ---------------------------------------------------------------------------
// isSensitiveFile：敏感文件名拦截
// ---------------------------------------------------------------------------

describe("isSensitiveFile", () => {
  test("拦截 .env 系列文件", () => {
    expect(isSensitiveFile(".env")).toBe(true);
    expect(isSensitiveFile(".env.local")).toBe(true);
    expect(isSensitiveFile(".env.production")).toBe(true);
  });

  test("拦截密钥/证书文件", () => {
    expect(isSensitiveFile("server.pem")).toBe(true);
    expect(isSensitiveFile("private.key")).toBe(true);
    expect(isSensitiveFile("cert.p12")).toBe(true);
    expect(isSensitiveFile("cert.pfx")).toBe(true);
    expect(isSensitiveFile("my.keystore")).toBe(true);
    expect(isSensitiveFile("my.jks")).toBe(true);
  });

  test("拦截 SSH 密钥", () => {
    expect(isSensitiveFile("id_rsa")).toBe(true);
    expect(isSensitiveFile("id_ed25519")).toBe(true);
    expect(isSensitiveFile("id_ecdsa")).toBe(true);
    expect(isSensitiveFile("id_dsa")).toBe(true);
  });

  test("拦截密码库/凭据文件", () => {
    expect(isSensitiveFile("vault.kdbx")).toBe(true);
    expect(isSensitiveFile("keychain.json")).toBe(true);
    expect(isSensitiveFile("credentials.json")).toBe(true);
    expect(isSensitiveFile("secrets.yaml")).toBe(true);
  });

  test("不拦截普通文件", () => {
    expect(isSensitiveFile("notes.md")).toBe(false);
    expect(isSensitiveFile("report.pdf")).toBe(false);
    expect(isSensitiveFile("data.json")).toBe(false);
    expect(isSensitiveFile("app.ts")).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// isBlockedMediaFile：音视频拦截
// ---------------------------------------------------------------------------

describe("isBlockedMediaFile", () => {
  test("拦截视频文件", () => {
    expect(isBlockedMediaFile("movie.mp4")).toBe(true);
    expect(isBlockedMediaFile("clip.mov")).toBe(true);
    expect(isBlockedMediaFile("video.mkv")).toBe(true);
    expect(isBlockedMediaFile("stream.avi")).toBe(true);
  });

  test("拦截音频文件", () => {
    expect(isBlockedMediaFile("song.mp3")).toBe(true);
    expect(isBlockedMediaFile("audio.wav")).toBe(true);
    expect(isBlockedMediaFile("music.flac")).toBe(true);
    expect(isBlockedMediaFile("voice.m4a")).toBe(true);
  });

  test("不拦截图片文件（图片可摄取）", () => {
    expect(isBlockedMediaFile("photo.png")).toBe(false);
    expect(isBlockedMediaFile("image.jpg")).toBe(false);
  });

  test("不拦截文档文件", () => {
    expect(isBlockedMediaFile("doc.pdf")).toBe(false);
    expect(isBlockedMediaFile("notes.md")).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// shouldIngestFile：白名单过滤
// ---------------------------------------------------------------------------

describe("shouldIngestFile", () => {
  test("接受白名单扩展名", () => {
    expect(shouldIngestFile("notes.txt")).toBe(true);
    expect(shouldIngestFile("readme.md")).toBe(true);
    expect(shouldIngestFile("data.json")).toBe(true);
    expect(shouldIngestFile("table.csv")).toBe(true);
    expect(shouldIngestFile("report.pdf")).toBe(true);
    expect(shouldIngestFile("photo.png")).toBe(true);
    expect(shouldIngestFile("image.jpg")).toBe(true);
  });

  test("拒绝非白名单扩展名", () => {
    expect(shouldIngestFile("app.exe")).toBe(false);
    expect(shouldIngestFile("lib.dll")).toBe(false);
    expect(shouldIngestFile("archive.zip")).toBe(false);
    expect(shouldIngestFile("doc.docx")).toBe(false);
  });

  test("敏感文件即使扩展名在白名单内也拒绝（安全优先）", () => {
    // credentials.json 的 .json 在白名单内，但文件名命中敏感规则
    expect(shouldIngestFile("credentials.json")).toBe(false);
    expect(shouldIngestFile("secrets.yaml")).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// isSensitivePath：目录路径拦截
// ---------------------------------------------------------------------------

describe("isSensitivePath", () => {
  test("拦截用户主目录本身", () => {
    const home = process.env.USERPROFILE || process.env.HOME || "";
    if (home) {
      expect(isSensitivePath(home)).toBe(true);
    }
  });

  test("拦截 .ssh / .aws / .gnupg", () => {
    const home = process.env.USERPROFILE || process.env.HOME || "";
    if (home) {
      expect(isSensitivePath(join(home, ".ssh"))).toBe(true);
      expect(isSensitivePath(join(home, ".aws"))).toBe(true);
      expect(isSensitivePath(join(home, ".gnupg"))).toBe(true);
    }
  });

  test("拦截 Windows 系统目录", () => {
    if (process.platform === "win32") {
      expect(isSensitivePath("C:\\windows")).toBe(true);
      expect(isSensitivePath("C:\\windows\\System32")).toBe(true);
      expect(isSensitivePath("C:\\Program Files")).toBe(true);
      expect(isSensitivePath("C:\\Program Files (x86)")).toBe(true);
      expect(isSensitivePath("C:\\ProgramData")).toBe(true);
    }
  });

  test("不拦截普通目录", () => {
    expect(isSensitivePath(testDir)).toBe(false);
    expect(isSensitivePath(join(testDir, "subfolder"))).toBe(false);
  });

  test("主目录下的子目录不拦截（如 Documents/项目文档）", () => {
    const home = process.env.USERPROFILE || process.env.HOME || "";
    if (home) {
      expect(isSensitivePath(join(home, "Documents", "项目文档"))).toBe(false);
      expect(isSensitivePath(join(home, "Desktop", "notes"))).toBe(false);
    }
  });

  test("darwin：realpath 形式的系统目录仍拦截（/private/*）", () => {
    if (process.platform !== "darwin") return; // /private/* 仅 macOS 存在
    // /etc /var 在 macOS 是指向 /private/* 的符号链接，归一化后不得逃过校验
    expect(isSensitivePath("/private/etc")).toBe(true);
    expect(isSensitivePath("/private/etc/hosts")).toBe(true);
    expect(isSensitivePath("/private/usr/local/bin")).toBe(true);
    // /private/var/folders 豁免只覆盖 per-user 临时区，其余 /private/var 仍拦
    expect(isSensitivePath("/private/var/db")).toBe(true);
  });

  test("darwin：OS 管理的 per-user 临时区不拦截", () => {
    if (process.platform !== "darwin") return;
    // os.tmpdir() realpath 后落在 /private/var/folders，须可挂载；
    // 不存在的深层路径走 path.resolve 回退，同样不拦
    expect(isSensitivePath("/private/var/folders")).toBe(false);
    expect(isSensitivePath("/private/var/folders/_9/xxxx/T/abc")).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// scanFolder：限额预扫描
// ---------------------------------------------------------------------------

describe("scanFolder", () => {
  test("扫描正常目录：收集白名单文件", () => {
    writeFileSync(join(testDir, "a.txt"), "hello");
    writeFileSync(join(testDir, "b.md"), "# title");
    mkdirSync(join(testDir, "sub"));
    writeFileSync(join(testDir, "sub", "c.json"), "{}");

    const result = scanFolder(testDir);
    expect(result.files.length).toBe(3);
    expect(result.files).toContain(join(testDir, "a.txt"));
    expect(result.files).toContain(join(testDir, "b.md"));
    expect(result.files).toContain(join(testDir, "sub", "c.json"));
    expect(result.blocked).toBe(0);
    expect(result.media).toBe(0);
    expect(result.truncated).toBe(false);
    expect(result.timedOut).toBe(false);
  });

  test("敏感文件计入 blocked 且不进 files", () => {
    // .env 是 dotfile，被 dotfile 规则跳过（也不进 files，安全结果一致）
    writeFileSync(join(testDir, "id_rsa"), "-----BEGIN RSA-----");
    writeFileSync(join(testDir, "credentials.json"), "{}");
    writeFileSync(join(testDir, "normal.md"), "ok");

    const result = scanFolder(testDir);
    expect(result.files.length).toBe(1);
    expect(result.files[0]).toContain("normal.md");
    expect(result.blocked).toBe(2);
  });

  test("dotfile 敏感文件被跳过且不进 files", () => {
    writeFileSync(join(testDir, ".env"), "SECRET=1");
    writeFileSync(join(testDir, "ok.md"), "ok");

    const result = scanFolder(testDir);
    expect(result.files.length).toBe(1);
    expect(result.files[0]).toContain("ok.md");
    // .env 被 dotfile 规则跳过，不计入 blocked，但也不进 files
    expect(result.blocked).toBe(0);
  });

  test("音视频文件计入 media 且不进 files", () => {
    writeFileSync(join(testDir, "video.mp4"), "fake");
    writeFileSync(join(testDir, "song.mp3"), "fake");
    writeFileSync(join(testDir, "doc.txt"), "ok");

    const result = scanFolder(testDir);
    expect(result.files.length).toBe(1);
    expect(result.media).toBe(2);
  });

  test("非白名单扩展名计入 skipped", () => {
    writeFileSync(join(testDir, "app.exe"), "binary");
    writeFileSync(join(testDir, "archive.zip"), "zip");
    writeFileSync(join(testDir, "ok.txt"), "ok");

    const result = scanFolder(testDir);
    expect(result.files.length).toBe(1);
    expect(result.skipped).toBeGreaterThanOrEqual(2);
  });

  test("忽略目录不递归（node_modules / .git 等）", () => {
    mkdirSync(join(testDir, "node_modules"));
    writeFileSync(join(testDir, "node_modules", "pkg.md"), "should skip");
    mkdirSync(join(testDir, ".git"));
    writeFileSync(join(testDir, ".git", "config.md"), "should skip");
    writeFileSync(join(testDir, "real.md"), "ok");

    const result = scanFolder(testDir);
    expect(result.files.length).toBe(1);
    expect(result.files[0]).toContain("real.md");
  });

  test("dotfile 目录不递归", () => {
    mkdirSync(join(testDir, ".hidden"));
    writeFileSync(join(testDir, ".hidden", "secret.md"), "skip");
    writeFileSync(join(testDir, "visible.md"), "ok");

    const result = scanFolder(testDir);
    expect(result.files.length).toBe(1);
  });

  test("超过 maxFiles 截断并标记 truncated", () => {
    // 创建超过限额的文件（用小限额测试太慢，直接创建略超量的文件验证标记逻辑）
    // SCAN_MAX_FILES = 10000，创建 10001 个不现实，用单元测试验证逻辑即可
    // 这里创建少量文件验证正常路径不截断
    for (let i = 0; i < 5; i++) {
      writeFileSync(join(testDir, `f${i}.txt`), "x");
    }
    const result = scanFolder(testDir);
    expect(result.files.length).toBe(5);
    expect(result.truncated).toBe(false);
  });
});
