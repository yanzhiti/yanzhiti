/**
 * 统一的 Python 环境探测（LIE-01）。
 *
 * 仓库里曾有 4+ 处各自实现的"找系统 Python"（ppocr / jev-engine /
 * simul-audio-pipeline / mlx-gen），逻辑高度重复但版本约束和平台候选各不相同。
 * 这里收成一个带参数的 {@link detectPython}，既有调用点改为复用它。
 */
import path from "node:path";
import { spawnSync } from "./proc";

/** Python 解释器探测结果。 */
export type PythonInfo = {
  /** 可执行文件绝对路径。 */
  path: string;
  /** 完整版本字符串，如 `"3.12.1"`。 */
  version: string;
  /** minor 版本（3.x 中的 x），如 `12`。 */
  minor: number;
};

/** 扩展 PATH：GUI 进程的 PATH 可能缺少用户级 bin 目录。 */
export function augmentedPythonPath(): string {
  const home = process.env.HOME ?? process.env.USERPROFILE ?? "";
  const extra =
    process.platform === "win32"
      ? [
          home ? `${home}\\Scripts` : "",
          home ? `${home}\\AppData\\Roaming\\uv` : "",
          home ? `${home}\\.local\\bin` : "",
        ]
      : [
          "/opt/homebrew/bin",
          "/usr/local/bin",
          home ? `${home}/.local/bin` : "",
          home ? `${home}/bin` : "",
        ];
  const current = process.env.PATH ?? "";
  return [...extra.filter(Boolean), current].join(path.delimiter);
}

/**
 * 解析 Python `--version` 输出，提取完整版本和 minor。
 * 兼容 `Python 3.12.1` 和 `Python 3.13.0rc1` 等格式。
 * 解析失败返回 `null`。
 */
export function parsePythonVersion(
  stdout: string,
  stderr: string,
): { version: string; minor: number } | null {
  const m = `${stdout} ${stderr}`.match(/Python\s+3\.(\d+)\.(\d+)/);
  if (!m) return null;
  const minor = Number(m[1]);
  const patch = Number(m[2]);
  if (Number.isNaN(minor) || Number.isNaN(patch)) return null;
  return { version: `3.${minor}.${patch}`, minor };
}

/** 获取某个 Python 二进制的版本信息。 */
export function getPythonVersion(bin: string): { version: string; minor: number } | null {
  try {
    // spawnSync 是阻塞调用，PATH 里的异常 python 脚本会卡住事件循环；加 5s 超时兜底。
    const proc = spawnSync([bin, "--version"], { stdout: "pipe", stderr: "pipe", timeout: 5_000 });
    return parsePythonVersion(proc.stdout.toString(), proc.stderr.toString());
  } catch {
    return null;
  }
}

/**
 * 探测系统 Python。
 *
 * 按平台候选列表逐个尝试 `Bun.which`，找到后校验版本是否在 `[minMinor, maxMinor]` 区间。
 * 返回第一个满足约束的 {@link PythonInfo}；都不满足时返回 `null`。
 *
 * @param opts.minMinor 最小 minor 版本（含），默认 0（不设下限）
 * @param opts.maxMinor 最大 minor 版本（含），默认 `Infinity`（不设上限）
 * @param opts.extraCandidates 额外候选名（追加到默认列表前）
 */
export async function detectPython(opts?: {
  minMinor?: number;
  maxMinor?: number;
  extraCandidates?: string[];
}): Promise<PythonInfo | null> {
  const minMinor = opts?.minMinor ?? 0;
  const maxMinor = opts?.maxMinor ?? Infinity;
  const extra = opts?.extraCandidates ?? [];

  const defaultCandidates =
    process.platform === "win32"
      ? ["python", "py"]
      : ["python3.13", "python3.12", "python3.11", "python3.10", "python3"];

  const candidates = [...extra, ...defaultCandidates];
  const searchPath = augmentedPythonPath();

  for (const name of candidates) {
    const p = Bun.which(name, { PATH: searchPath });
    if (!p) continue;
    const v = getPythonVersion(p);
    if (!v) continue;
    if (v.minor >= minMinor && v.minor <= maxMinor) {
      return { path: p, version: v.version, minor: v.minor };
    }
  }
  return null;
}

/**
 * 检测 `uv`（Astral 的 Python 包管理器）是否可用。
 * vLLM / SGLang 一键安装用它建 venv，有它比裸 pip 快得多。
 */
export function detectUv(): string | null {
  return Bun.which("uv", { PATH: augmentedPythonPath() });
}
