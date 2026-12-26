/**
 * 跨平台解包 zip / tar.gz 到目标目录。
 *
 * 关键坑（实测踩过，导致 Craft Anything / Reason Network 下载解包失败）：
 * 在 Windows 上，如果进程 PATH 里优先命中 Git 自带的 msys `tar.exe`
 * （通常是 `C:\Program Files\Git\usr\bin\tar.exe`，在 Git Bash 启动的进程里
 * 很容易排到前面），它会把归档路径里的 `C:` 当成「远程主机」语法，
 * 报 `tar: Cannot connect to C: resolve failed`（exit 128）。
 *
 * 修法：Windows 上强制使用系统原生的 `C:/Windows/System32/tar.exe`——
 * 那是 bsdtar（libarchive），原生处理 Windows 路径，不会做 msys 路径翻译。
 * 其它平台仍用 PATH 里的 `tar`。
 */

import { existsSync, mkdirSync } from "fs";
import { spawnSync } from "child_process";

function resolveTarBinary(): string {
  if (process.platform === "win32") {
    const sysTar = "C:/Windows/System32/tar.exe";
    if (existsSync(sysTar)) return sysTar;
  }
  return "tar";
}

const TAR_BIN = resolveTarBinary();

/**
 * 解包归档到 destDir。
 * @param archive 归档绝对路径（zip 或 tar.gz）
 * @param destDir 目标目录（不存在则创建）
 * @param kind    "zip" | "targz"
 */
export function extractArchive(archive: string, destDir: string, kind: "zip" | "targz"): void {
  mkdirSync(destDir, { recursive: true });
  const args = kind === "zip" ? ["-xf", archive, "-C", destDir] : ["-xzf", archive, "-C", destDir];
  const result = spawnSync(TAR_BIN, args, {
    timeout: 180_000,
    windowsHide: true,
    encoding: "utf8",
  });
  if (result.error || result.status !== 0) {
    throw new Error(
      `解包失败（tar exit ${result.status ?? "?"}）：${result.stderr?.slice(0, 300) ?? result.error?.message ?? ""}`,
    );
  }
}
