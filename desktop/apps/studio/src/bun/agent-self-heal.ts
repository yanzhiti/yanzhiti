/**
 * 失败自愈（对齐 YANZHITI07 的 `self_heal`：失败聚类 → 反思根因 → 给出修正）。
 *
 * 为什么需要：Agent 是反应式循环 —— 工具失败一次，模型看到一段报错文本，然后
 * **原样再试一次同样的调用**。同样的错会在一轮里重复三四遍，把步数和上下文都
 * 烧光，最后任务超时。模型不是不想改，而是它看到的只是一条孤立报错，没有
 * "这一类错我已经犯过 N 次了"这个信息。
 *
 * 这里补的就是这一层：
 * 1. **聚类**：把失败按「工具 + 错误类别」归一化成指纹，同名同类归成一簇；
 * 2. **反思**：同一簇重复到阈值后，产出一条**给模型看的修正建议**（根因 + 怎么做），
 *    置信度随重复次数增长但**封顶** —— 重复得再多也只是"很可能"，不能假装确定；
 * 3. **采纳**：建议注入上下文（`adopt`），同一指纹只采纳一次，避免刷屏。
 *
 * 刻意的边界：**不自动改代码、不自动改工具**。系统的定位是辅助工程师，不自作主张
 * 替他裁决；这里只把"你在这类错上反复栽跟头，试试这样"讲给模型听，改不改由它
 * （最终仍由人）决定。
 */

/** 错误类别：决定给什么建议。 */
export type FailureClass =
  | "command_not_found"
  | "file_not_found"
  | "permission_denied"
  | "sandbox_blocked"
  | "timeout"
  | "network"
  | "unknown";

/** 一条工具失败记录。 */
export type ToolFailure = {
  toolName: string;
  message: string;
  /** 发生时刻（默认取当前时间）。 */
  at?: number;
};

/** 一簇失败（同一指纹聚合后的结果）。 */
export type FailureCluster = {
  fingerprint: string;
  toolName: string;
  failureClass: FailureClass;
  count: number;
  /** 最近一次的原始报错（给模型看具体信息）。 */
  sample: string;
  lastAt: number;
};

/** 反思产出的一条修正建议。 */
export type FixCandidate = {
  fingerprint: string;
  toolName: string;
  failureClass: FailureClass;
  /** 人话版的根因判断。 */
  rootCause: string;
  /** 给模型的具体建议（"下一步该怎么做"）。 */
  hint: string;
  /**
   * 置信度：随重复次数增长但**封顶** CAP。
   * 重复 N 次只能说明"这一类错确实在反复发生"，不能证明根因判断一定对。
   */
  confidence: number;
  occurrences: number;
  /** 最近一次的原始报错（截断后），给模型看具体信息。 */
  sample: string;
};

/** 置信度上限：再多次重复也不假装确定。 */
export const CONFIDENCE_CAP = 0.95;

/** 触发建议的重复次数：一次是意外，两次以上就是模式了。 */
export const HEAL_THRESHOLD = 2;

import { getSelfHealParams } from "./self-heal-params-detector";

/**
 * 给模型看的建议里，同类错误只取最近 N 条样本，避免把长报错整段搬进上下文。
 */
const MAX_SAMPLE_CHARS = 200;

const PATTERNS: { failureClass: FailureClass; pattern: RegExp }[] = [
  // Windows 的 cmd 报的是 "不是内部或外部命令"，POSIX 报 "command not found" / 127。
  {
    failureClass: "command_not_found",
    pattern:
      /command not found|not recognized as an internal or external command|exit code 127|ENOENT.*spawn|spawn .* ENOENT/i,
  },
  { failureClass: "file_not_found", pattern: /no such file or directory|ENOENT|EISDIR/i },
  {
    failureClass: "permission_denied",
    pattern: /permission denied|EACCES|EPERM|read-only file system/i,
  },
  {
    failureClass: "sandbox_blocked",
    pattern: /operation not permitted|sandbox|seatbelt|landlock|bwrap|deny file-write/i,
  },
  { failureClass: "timeout", pattern: /timed? ?out|ETIMEDOUT|timeout/i },
  {
    failureClass: "network",
    pattern: /ECONNREFUSED|ENOTFOUND|EAI_AGAIN|network|fetch failed|proxy/i,
  },
];

/** 把一条报错归到错误类别；认不出来就是 unknown（仍能按工具名聚类）。 */
export function classifyFailure(message: string): FailureClass {
  const text = message || "";
  // 沙箱 / 权限这类要优先于泛化的 ENOENT 匹配，所以按表顺序取首个命中。
  for (const entry of PATTERNS) {
    if (entry.pattern.test(text)) return entry.failureClass;
  }
  return "unknown";
}

/**
 * 失败指纹：**工具名 + 错误类别**，不掺具体路径 / 数字。
 *
 * 掺了具体信息就聚不成簇（`/a.ts` 与 `/b.ts` 变成两簇），而不掺又会把完全
 * 不同的错混在一起 —— 错误类别是这两者之间的平衡点。
 */
export function failureFingerprint(toolName: string, message: string): string {
  return `${toolName || "tool"}:${classifyFailure(message)}`;
}

const ROOT_CAUSES: Record<FailureClass, { rootCause: string; hint: string }> = {
  command_not_found: {
    rootCause: "命令或可执行文件不存在（多半是命令与当前平台不匹配）",
    hint: "别再原样重试。先确认平台：Windows 上 `ls`/`grep`/`cat` 这类 POSIX 命令默认不存在，改用 cmd 内建（`dir`/`findstr`/`type`）或已安装的工具；路径含空格要加引号。",
  },
  file_not_found: {
    rootCause: "路径不存在或指向了目录",
    hint: "别再猜路径。先用 `list_dir` / `glob` 确认真实路径与文件名（注意大小写与相对路径基准是工作区根），确认后再读写。",
  },
  permission_denied: {
    rootCause: "没有权限（文件系统权限或只读挂载）",
    hint: "别硬闯。换到工作区内的可写路径，或把结论先写进文件而不是直接改目标；确需越权就向用户申请，不要尝试提权。",
  },
  sandbox_blocked: {
    rootCause: "被命令沙箱拦下（写到了工作区之外或读了凭据目录）",
    hint: "这不是权限问题，硬试多少次都会被拦。要么把输出落在工作区内，要么申请跳过沙箱重试一次；不要改成往别处写来绕过。",
  },
  timeout: {
    rootCause: "命令执行超时或一直没退出",
    hint: "别整条重跑。拆成更小的步骤，给命令加显式超时/非交互参数（如 `--yes`、`-y`），避免跑起后台进程后一直等输入。",
  },
  network: {
    rootCause: "网络不可达（服务没起、DNS 失败或代理设置不对）",
    hint: "先确认目标服务在本机是否已启动、端口是否正确；外部地址走系统代理设置。不要反复重试同一个地址。",
  },
  unknown: {
    rootCause: "未归类错误",
    hint: "同一类失败已重复多次，换一种做法或换一个工具，不要在原地重试。",
  },
};

/** 置信度随重复次数增长，但封顶（重复再多也只是"很可能"）。 */
export function confidenceFor(count: number, failureClass?: FailureClass): number {
  const { base, step } = getSelfHealParams(failureClass);
  return Math.min(CONFIDENCE_CAP, base + step * Math.max(0, count - 1));
}

/** 把一簇失败反思成一条建议。 */
export function reflect(cluster: FailureCluster): FixCandidate {
  const { rootCause, hint } = ROOT_CAUSES[cluster.failureClass];
  return {
    fingerprint: cluster.fingerprint,
    toolName: cluster.toolName,
    failureClass: cluster.failureClass,
    rootCause,
    hint,
    confidence: confidenceFor(cluster.count, cluster.failureClass),
    occurrences: cluster.count,
    sample: clip(cluster.sample),
  };
}

function clip(text: string): string {
  const oneLine = text.replace(/\s+/g, " ").trim();
  return oneLine.length <= MAX_SAMPLE_CHARS ? oneLine : `${oneLine.slice(0, MAX_SAMPLE_CHARS)}…`;
}

/**
 * 失败账本：按指纹累计，产出达到阈值的建议；已采纳的指纹不再重复注入。
 *
 * 会话级对象（一个 conversation 一个），随会话重建而清空 —— 它是"这一轮里
 * 反复犯的错"，不是跨会话的长期记忆，持久化了反而会让旧会话的判断影响新任务。
 */
export class ErrorLedger {
  private failures: ToolFailure[] = [];
  /** 已注入过上下文的指纹：同一类错只提醒一次，避免每步都刷同一句话。 */
  private adopted = new Set<string>();

  /** 记一次失败。空消息也记（聚类靠类别，没消息就归 unknown）。 */
  record(failure: ToolFailure): void {
    this.failures.push({ ...failure, at: failure.at ?? Date.now() });
  }

  /** 当前累计的失败簇（按最近发生时间倒序）。 */
  clusters(): FailureCluster[] {
    const byFingerprint = new Map<string, FailureCluster>();
    for (const failure of this.failures) {
      const message = failure.message ?? "";
      const fingerprint = failureFingerprint(failure.toolName, message);
      const existing = byFingerprint.get(fingerprint);
      const at = failure.at ?? 0;
      if (existing) {
        existing.count += 1;
        existing.sample = message;
        existing.lastAt = Math.max(existing.lastAt, at);
        continue;
      }
      byFingerprint.set(fingerprint, {
        fingerprint,
        toolName: failure.toolName || "tool",
        failureClass: classifyFailure(message),
        count: 1,
        sample: message,
        lastAt: at,
      });
    }
    return [...byFingerprint.values()].sort((a, b) => b.lastAt - a.lastAt);
  }

  /** 达到阈值、且还没采纳过的建议。 */
  candidates(threshold: number = HEAL_THRESHOLD): FixCandidate[] {
    return this.clusters()
      .filter((cluster) => cluster.count >= threshold && !this.adopted.has(cluster.fingerprint))
      .map(reflect);
  }

  /** 标记某条建议已注入上下文（之后不再重复提醒）。 */
  adopt(fingerprint: string): void {
    this.adopted.add(fingerprint);
  }

  /** 累计失败次数（诊断 / 状态展示用）。 */
  get size(): number {
    return this.failures.length;
  }
}

/**
 * 把若干条建议拼成一段注入模型的正文。
 *
 * 没有建议时返回空串 —— 调用方据此决定要不要插消息，正常路径上一句话都不多说。
 */
export function healingHintText(candidates: FixCandidate[]): string {
  if (candidates.length === 0) return "";
  const lines = ["（失败自愈）下面这几类错误你已经重复犯过，别再原样重试，按建议换个做法："];
  for (const candidate of candidates) {
    lines.push(
      `- ${candidate.toolName} ×${candidate.occurrences}：${candidate.rootCause}（置信度 ${candidate.confidence.toFixed(2)}）`,
    );
    lines.push(`  建议：${candidate.hint}`);
    if (candidate.sample) lines.push(`  最近一次报错：${candidate.sample}`);
  }
  return lines.join("\n");
}
