/**
 * Qwen4-35B-A3B（MoE + 外挂 Engram 查找表）本地启动支持。
 *
 * 这个模型跟普通 GGUF 有两个关键不同，必须靠本模块补齐，否则用通用的
 * llama-server 启动参数起不来（或悄悄退化成纯 CPU / 丢掉 Engram 表）：
 *
 *  1. 主权重之外还有一张 Engram n-gram 查找表（`*-engram-*.gguf_file`），
 *     必须经 `--ple` 外挂，并用 `--lazy-mode on` + `-ot per_layer_token_embd=CPU`
 *     按需读行、放系统内存，16GB 内存的机器才装得下。
 *  2. MoE 专家放不进显存时要用 `--moe-cache-mib` 在 GPU 里缓存热点专家；
 *     MTP 投机解码走内置头（`--spec-type draft-mtp`），不需要草稿文件。
 *
 * 这里只放「识别 + 拼参数 + 找 Engram 文件」的纯逻辑，真正的进程启动仍由
 * runtimes/llama.ts 负责。函数尽量保持纯函数，便于单测钉全矩阵。
 */

import { existsSync, readdirSync } from "fs";
import path from "path";

/** Engram 查找表可选档位（档位越大越准、越占内存）。 */
export const QWEN4_ENGRAM_QUANTS = ["IQ4_NL", "Q5_1", "Q8_0"] as const;
export type Qwen4EngramQuant = (typeof QWEN4_ENGRAM_QUANTS)[number];

/** 思考模式开关取值。 */
export const QWEN4_REASONING_MODES = ["on", "off", "auto"] as const;
export type Qwen4Reasoning = (typeof QWEN4_REASONING_MODES)[number];

/**
 * 判断一个本地模型路径是不是 Qwen4。
 *
 * 文件名形如 `Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf`；仓库目录名
 * `qwen4-35b-a3b` 也带 qwen4。按 basename 匹配，避免用户数据目录路径里
 * 恰好出现 qwen4 字样时误伤别的模型。
 */
export function isQwen4Model(modelPath: string): boolean {
  return /qwen4/i.test(path.basename(modelPath));
}

/**
 * 从主权重路径就近找 Engram 查找表文件。
 *
 * 磁盘布局（本次部署）：
 *   <repo>/models/qwen4-35b-a3b/
 *     UD-IQ2_XXS/Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf   ← 主权重
 *     engram/Qwen4-35B-A3B-engram-IQ4_NL.gguf_file               ← 查找表
 *
 * 从模型所在目录向上最多找 4 层（覆盖「量化子目录 → 模型根」），在每一层的
 * `engram/` 子目录里匹配 `*-engram-<quant>.gguf_file`。找不到指定档位时
 * 退而取第一个 engram 文件，保证用户选错档位也不会直接启动失败。
 * 返回 null 表示磁盘上没有表 —— 上层据此跳过 `--ple`，让模型至少能裸跑。
 */
export function resolveQwen4Engram(modelPath: string, quant: string): string | null {
  let dir = path.dirname(modelPath);
  const suffix = `-engram-${quant.toLowerCase()}.gguf_file`;
  for (let i = 0; i < 4; i += 1) {
    const engramDir = path.join(dir, "engram");
    try {
      const names = readdirSync(engramDir).filter((n) =>
        /-engram-.*\.gguf_file$/i.test(n),
      );
      if (names.length) {
        const exact = names.find((n) => n.toLowerCase().endsWith(suffix));
        return path.join(engramDir, exact ?? names.sort()[0]!);
      }
    } catch {
      // 该层没有 engram/ 目录，继续向上
    }
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

/**
 * 从主权重路径就近找仓库自带的 nightly llama-server（Qwen4 只有它支持）。
 * 部署布局：`<repo>/models/llama.cpp/llama-server.exe` 与
 * `<repo>/models/qwen4-35b-a3b/...` 同级。向上找 3 层内的 `llama.cpp/` 子目录。
 * 返回 null 表示没找到 —— 上层回落到应用内置/PATH 引擎。
 */
export function resolveQwen4Binary(modelPath: string): string | null {
  const exeName = process.platform === "win32" ? "llama-server.exe" : "llama-server";
  let dir = path.dirname(modelPath);
  for (let i = 0; i < 3; i += 1) {
    const candidate = path.join(dir, "llama.cpp", exeName);
    if (existsSync(candidate)) return candidate;
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

export type Qwen4ArgsInput = {
  /** `--ple` 要挂的 Engram 表绝对路径；null = 磁盘上没有，不注入。 */
  engramPath: string | null;
  /** MoE 专家 GPU 缓存 MiB；<=0 不注入。 */
  moeCacheMib: number;
  /** MTP 投机深度；<=0 不注入。 */
  mtpDepth: number;
  /** on / off / auto；非法值退化为 auto。 */
  reasoning: string;
  /** 是否关闭视觉投影器（--no-mmproj）。 */
  noVision: boolean;
  /** Engram 按需读行（--lazy-mode on）。 */
  lazyMode: boolean;
  /** min-p 采样；空串不注入（默认 0.0 由调用方传入）。 */
  minP: string;
};

/**
 * 拼出 Qwen4 专属的 llama-server 参数（追加在通用参数之后）。
 *
 * 顺序设计：`--ple` 必须在最前（加载阶段就要知道外挂分片）；`--lazy-mode`
 * 与 `-ot` 跟着 Engram 走；MoE 缓存与 MTP 独立。所有值都来自设置，调用方
 * 负责把本函数结果插到 `SERVER_EXTRA_ARGS` 之前，让用户显式写的 extra 参数
 * 仍然能够覆盖（llama.cpp getopt 后出现的同名 flag 覆盖先出现的）。
 */
export function buildQwen4Args(input: Qwen4ArgsInput): string[] {
  const args: string[] = [];
  if (input.engramPath) {
    args.push("--ple", input.engramPath);
    // mmap + 按需读行是 16GB 内存机器能装下 11.5GB Engram 表的关键。
    args.push("--load-mode", "mmap");
    if (input.lazyMode) args.push("--lazy-mode", "on");
    args.push("-ot", "per_layer_token_embd=CPU");
  }
  if (Number.isFinite(input.moeCacheMib) && input.moeCacheMib > 0) {
    args.push("--moe-cache-mib", String(Math.floor(input.moeCacheMib)));
  }
  const reasoning = (QWEN4_REASONING_MODES as readonly string[]).includes(input.reasoning)
    ? input.reasoning
    : "auto";
  args.push("--reasoning", reasoning);
  if (input.minP.trim()) args.push("--min-p", input.minP.trim());
  if (Number.isFinite(input.mtpDepth) && input.mtpDepth > 0) {
    args.push("--spec-type", "draft-mtp", "--spec-draft-n-max", String(Math.floor(input.mtpDepth)));
  }
  if (input.noVision) args.push("--no-mmproj");
  return args;
}
