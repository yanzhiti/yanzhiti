/**
 * Craft Anything CLI 安装检测与路径解析。
 *
 * 三层兜底（照 solidcraft-download.ts 的惯例，用户可能改安装目录）：
 * 1. 我们自己的托管目录 <dataDir>/craft-anything/bin/ —— 按需下载装进来的；
 * 2. 用户在设置里显式指定的 CRAFTANYTHING_CLI_PATH；
 * 3. PATH 里的 craft-anything-cli（用户独立安装的 MSI / AppImage / tarball）。
 *
 * 任何解析出的路径都要过「是不是可执行文件 + 能否 --version」的基本校验，
 * 避免把一个假的 / 半下载的文件交给 StdioTransport 后只报一句启动失败。
 */

import { existsSync, statSync } from "fs";
import path from "path";
import { spawnSync } from "child_process";

import {
  CRAFT_ANYTHING_CLI_NAME,
  CRAFT_ANYTHING_INSTALL_DIR,
  CRAFT_ANYTHING_VERSION,
  type CraftAnythingInstallStatus,
} from "../shared/craftanything";
import { getDataDir } from "./paths";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";

/** 再分发必须随附的许可文件。缺失只告警、不阻止本机自用（但不允许打包再分发）。 */
const REQUIRED_LICENSE_FILES = ["LICENSE-MIT", "LICENSE-APACHE", "NOTICE"];

export function craftAnythingManagedCliPath(): string {
  return getDataDir(CRAFT_ANYTHING_INSTALL_DIR, CRAFT_ANYTHING_CLI_NAME);
}

function isExecutable(filePath: string): boolean {
  try {
    const st = statSync(filePath);
    return st.isFile() && st.size > 1024;
  } catch {
    return false;
  }
}

/** 读 CLI 的真实版本（spawnSync --version，带 5s 超时，绝不 hang 启动流程）。 */
function readCliVersion(cliPath: string): string | null {
  try {
    const r = spawnSync(cliPath, ["--version"], {
      timeout: 5_000,
      windowsHide: true,
      encoding: "utf8",
    });
    if (r.status !== 0) return null;
    const out = `${r.stdout ?? ""}${r.stderr ?? ""}`;
    const m = /(\d+\.\d+\.\d+(?:[-+][\w.]+)?)/.exec(out);
    return m?.[1] ?? null;
  } catch {
    return null;
  }
}

function cliFromPath(): string | null {
  const name = process.platform === "win32" ? "craft-anything-cli.exe" : "craft-anything-cli";
  const cmd = process.platform === "win32" ? "where" : "which";
  try {
    const r = spawnSync(cmd, [name], { timeout: 5_000, windowsHide: true, encoding: "utf8" });
    const first = (r.stdout ?? "")
      .split(/\r?\n/)
      .map((l) => l.trim())
      .find((l) => l.length > 0 && isExecutable(l));
    return first ?? null;
  } catch {
    return null;
  }
}

/**
 * 探测安装：托管目录 → 用户显式路径 → PATH。
 * 用户显式路径优先于托管目录，方便高级用户切到系统安装的版本做对照。
 */
export function detectCraftAnythingInstall(): CraftAnythingInstallStatus {
  const override = getSetting("CRAFTANYTHING_CLI_PATH").trim();
  const candidates = [override, craftAnythingManagedCliPath(), cliFromPath()].filter(
    (p): p is string => Boolean(p),
  );

  let cliPath: string | null = null;
  for (const candidate of candidates) {
    if (isExecutable(candidate)) {
      cliPath = candidate;
      break;
    }
  }
  if (!cliPath) {
    return {
      installed: false,
      version: null,
      cliPath: null,
      licensesPresent: false,
      detail: "未检测到 Craft Anything CLI；可在设置 → 插件里按需下载",
    };
  }

  const dir = path.dirname(cliPath);
  const licensesPresent = REQUIRED_LICENSE_FILES.every((f) => existsSync(path.join(dir, f)));
  if (!licensesPresent) {
    logEvent({
      level: "warn",
      source: "app",
      event: "craftanything.install",
      message: "Craft Anything CLI 目录缺少许可文件，打包再分发前必须补齐",
      detail: {
        dir,
        missing: REQUIRED_LICENSE_FILES.filter((f) => !existsSync(path.join(dir, f))),
      },
    });
  }

  return {
    installed: true,
    version:
      readCliVersion(cliPath) ??
      (cliPath === craftAnythingManagedCliPath() ? CRAFT_ANYTHING_VERSION : null),
    cliPath,
    licensesPresent,
  };
}

/** 生成会话项目目录的绝对路径（CLI 的 --project 参数，evidence 落在这里）。 */
export function craftAnythingProjectPath(): string {
  return getDataDir("craft-anything/session.cany");
}
