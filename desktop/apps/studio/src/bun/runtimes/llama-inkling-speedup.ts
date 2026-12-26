/**
 * Inkling-2-Mini 专属提速参数（内置自仓库根目录《Inkling-2-Mini-Arc130V-提速报告.md》）。
 *
 * 实测机器：Intel Arc 130V 16GB 核显 + 32GB 内存，Q4_K_M 权重 15.46 GiB 几乎占满
 * 共享显存。默认参数（32K ctx / q8_0 KV / b256）会死在 compute pp buffer 分配，
 * 而调参后 pp512 69.5→193.5 t/s、tg128 9.87→11.9 t/s，代码能力未降级。
 *
 * 这里只放纯函数：识别模型 → 产出 flag。真正的参数拼装在 runtimes/llama.ts，
 * SERVER_EXTRA_ARGS 里显式写的同名 flag 一律优先（追加在最后，llama.cpp 后者覆盖）。
 */
import os from "os";
import { isDflash2FileName, isDsparkFileName } from "../../shared/modelscope";

const INKLING_MINI_RE = /inkling[\s._-]*2[\s._-]*mini/i;

/** 路径/别名/HF ref 只要末段文件名匹配就算（目录名无关，避免误伤整个路径）。 */
export function isInklingMiniModel(pathOrRef: string): boolean {
  const normalized = pathOrRef.replace(/\\/g, "/");
  const base = normalized.split("/").filter(Boolean).pop() ?? normalized;
  return INKLING_MINI_RE.test(base);
}

type TunedFlag = {
  /** 显式覆盖判据：extra 里出现其中任一个就不再注入。 */
  names: readonly string[];
  args: readonly string[];
};

/**
 * 「稳妥高速」档：不带草稿模型。采样参数一并按模型官方推荐归位
 *（temp=1 / top_p=1 / top_k=0 / min_p=0 / repeat_penalty=1），避免应用默认值
 * 悄悄改变思考链分布。flash-attn / jinja 由现有 compatFlagsForArgs 负责注入。
 *
 * --ctx-size 不在此表：它由 inklingFastCtxSize 按机器内存动态给出（见下），
 * 追加位置与原来相同（profile 值之后、extra 之前，llama.cpp 后者覆盖）。
 */
export const INKLING_FAST_FLAGS: readonly TunedFlag[] = [
  { names: ["--fit"], args: ["--fit", "on"] },
  { names: ["-fitt", "--fit-target"], args: ["-fitt", "2048"] },
  { names: ["--batch-size", "-b"], args: ["--batch-size", "512"] },
  { names: ["--ubatch-size", "-ub"], args: ["--ubatch-size", "512"] },
  { names: ["--n-gpu-layers", "-ngl"], args: ["--n-gpu-layers", "99"] },
  { names: ["--cache-type-k", "-ctk"], args: ["--cache-type-k", "q4_0"] },
  { names: ["--cache-type-v", "-ctv"], args: ["--cache-type-v", "q4_0"] },
  { names: ["--cache-ram", "-cram"], args: ["--cache-ram", "0"] },
  { names: ["--no-reasoning-preserve", "--reasoning-preserve"], args: ["--no-reasoning-preserve"] },
  { names: ["--reasoning-effort"], args: ["--reasoning-effort", "low"] },
  { names: ["--parallel", "-np"], args: ["--parallel", "1"] },
  { names: ["--temp"], args: ["--temp", "1.0"] },
  { names: ["--top-p"], args: ["--top-p", "1.0"] },
  { names: ["--top-k"], args: ["--top-k", "0"] },
  { names: ["--min-p"], args: ["--min-p", "0"] },
  { names: ["--repeat-penalty"], args: ["--repeat-penalty", "1.0"] },
  { names: ["--repeat-last-n"], args: ["--repeat-last-n", "0"] },
];

/** 把 extra 拆成 flag 名集合（支持 `--flag=value`），路径里的同名子串不算显式指定。 */
function explicitFlagNames(extra: string): Set<string> {
  const names = new Set<string>();
  for (const token of extra.trim().split(/\s+/)) {
    if (!token) continue;
    const eq = token.indexOf("=");
    names.add(eq >= 0 ? token.slice(0, eq) : token);
  }
  return names;
}

/**
 * 提速档的上下文档位：按机器物理内存分档。
 *
 * 原档位是固定 1024（提速报告在 16GB 核显机上实测），但它让 Agent 完全不可用：
 * Agent 的系统提示 + 工具定义就有 ~6K tokens，1024 的窗口连第一次请求都装不下
 *（实测：应用按 32768 记账、服务器实际 n_ctx=1024，11597 tokens 连续 400 七次）。
 * 报告里 32K 之所以 OOM，是默认参数（q8_0 KV + b256、未开 flash-attn）下 pp buffer
 * 随 ctx 线性膨胀；现在 compatFlagsForArgs 默认注入 --flash-attn（pp buffer 常量级）、
 * KV 已是 q4_0，同量级窗口的 KV 只有百 MiB 级。按总内存分档给回合理窗口，
 * 真放不下时仍有 isVramOomFailure → reduceArgsForVram 的 OOM 降档兜底。
 *
 * 关键约束：这个值必须**静态可复算**（只依赖机器总内存，不依赖启动瞬间的空闲内存）
 * —— Agent 侧记账（agent-context.ts 的 contextWindowTokens）调用同一个函数，
 * 保证「服务器实际生效的 ctx」与「应用假设的窗口」永远同口径。
 */
export function inklingFastCtxTier(totalMemBytes: number): number {
  const gib = totalMemBytes > 0 ? totalMemBytes / 2 ** 30 : 0;
  if (gib <= 0 || gib < 20) return 8192;
  if (gib < 64) return 16384;
  return 32768;
}

/**
 * 提速档会注入的 --ctx-size；未命中（开关关 / 模型不匹配 / extra 显式写了
 * --ctx-size 或 -c）返回 null，表示没有覆盖，服务器用 profile 值。
 * 与 inklingFastArgs 共用同一套判定，两处永远不会分叉。
 */
export function inklingFastCtxSize(opts: {
  modelPathOrRef: string;
  enabled: boolean;
  extra: string;
  totalMemBytes?: number;
}): number | null {
  if (!opts.enabled || !isInklingMiniModel(opts.modelPathOrRef)) return null;
  const explicit = explicitFlagNames(opts.extra);
  if (explicit.has("--ctx-size") || explicit.has("-c")) return null;
  return inklingFastCtxTier(opts.totalMemBytes ?? os.totalmem());
}

export function inklingFastArgs(opts: {
  modelPathOrRef: string;
  enabled: boolean;
  extra: string;
  totalMemBytes?: number;
}): string[] {
  if (!opts.enabled || !isInklingMiniModel(opts.modelPathOrRef)) return [];
  const explicit = explicitFlagNames(opts.extra);
  const args: string[] = [];
  for (const flag of INKLING_FAST_FLAGS) {
    if (flag.names.some((name) => explicit.has(name))) continue;
    args.push(...flag.args);
  }
  const ctx = inklingFastCtxSize(opts);
  if (ctx !== null) args.push("--ctx-size", String(ctx));
  return args;
}

/** 草稿文件名 → llama.cpp 的 spec-type。DFlash2 与 DSpark 不能混用。 */
export type DraftSpec = "draft-dflash2" | "draft-dspark";

export function draftSpecFor(fileName: string): DraftSpec {
  return isDflash2FileName(fileName) ? "draft-dflash2" : "draft-dspark";
}

/**
 * DFlash2 需显式开启（短提示词接受率只有 0.30，反而变慢）；DSpark 沿用现有默认开。
 * 同时存在两种草稿时，按开关选更合适的那个，不靠目录排序碰运气。
 */
export function selectDraftFile(fileNames: string[], dflash2Enabled: boolean): string | null {
  const sorted = [...fileNames].sort();
  if (dflash2Enabled) {
    const dflash = sorted.find(isDflash2FileName);
    if (dflash) return dflash;
  }
  return sorted.find(isDsparkFileName) ?? null;
}

/** DFlash2 的验证式解码参数（n_max=7 是本机代码题接受率 0.54-0.61 的实测档）。 */
export function draftSpecArgs(spec: DraftSpec, extra: string): string[] {
  const explicit = explicitFlagNames(extra);
  const args: string[] = [];
  const add = (names: string[], flag: string, value: string) => {
    if (!names.some((name) => explicit.has(name))) args.push(flag, value);
  };
  if (spec === "draft-dflash2") {
    add(["--spec-draft-n-max", "-smax"], "--spec-draft-n-max", "7");
    add(["--spec-draft-n-min", "-smin"], "--spec-draft-n-min", "0");
    add(["-ngld", "--n-gpu-layers-draft"], "-ngld", "99");
    add(["-ctkd", "--cache-type-k-draft"], "-ctkd", "q4_0");
    add(["-ctvd", "--cache-type-v-draft"], "-ctvd", "q4_0");
  } else {
    add(["--spec-draft-n-max", "-smax"], "--spec-draft-n-max", "15");
  }
  return args;
}
