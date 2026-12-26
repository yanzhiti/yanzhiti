import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "fs";
import { join, resolve, sep } from "path";
import { logEvent } from "./app-log";
import { pathCaseFold } from "./paths";

/**
 * 更新载荷（retained tar）在**应用侧**的完整性校验。
 *
 * 背景：SDK 的下载链路只检查「文件存在且 size > 0」就把 tar 发布为 prepared
 * （devkit Updater.ts downloadUpdateOperation），没有内容校验。2026-10-30 的现场：
 * GitCode 限流窗口里下载的 0.1.4 包损坏，helper 在 validating_payload 阶段以
 * InvalidUpdatePath 拒绝——而点「立即更新」后应用已退出（不可回头），helper 失败
 * 又没有任何兜底，用户看到的就是「应用关闭后再也不打开」。
 *
 * 本模块把同类校验提前到**退出之前**执行：
 *   1. prepared 记录可读、retained tar 存在且位于数据目录内；
 *   2. tar 逐条目解析到结束块（截断/损坏的包在这里现形）；
 *   3. 条目路径安全：拒绝绝对路径、盘符、反斜杠、`..` 穿越和链接类条目；
 *   4. 布局符合安装载荷约定：所有真实条目都在平台对应的顶层目录下
 *      （win/linux → `YANZHITI/`，macos → `YANZHITI.app/`，按记录 platform 推导）；
 *   5. 载荷自带平台对应位置的 version.json 且与 prepared 记录的
 *      identifier/channel/version/hash 一致。
 * 任何一条不过都拒绝应用更新，把流程拦在「还能弹横幅、还能重新下载」的阶段，
 * 而不是退出去赌 helper。
 *
 * tar 布局依据：win/linux 载荷 0.1.3 retained tar 实测 932 条，全部位于 YANZHITI/
 * 下；macOS 载荷（electrobun 2.0.6）实测 1173 条，全部位于 YANZHITI.app/ 下。
 * ustar magic，typeflag 仅 '0'（普通文件）与 '5'（目录）。校验规则与之对齐，
 * 避免比 helper 更严或更松。
 */

export interface PreparedUpdateRecord {
  schema_version: number;
  identifier: string;
  channel: string;
  version: string;
  hash: string;
  platform: string;
  arch: string;
  retained_tar_path: string;
  artifact_file: string;
}

export type VerifyResult = { ok: true } | { ok: false; error: string };

const SELF_EXTRACTION_DIR = "self-extraction";
const PREPARED_UPDATE_FILE = ".electrobun-prepared-update.json";
/** 应用侧已对账过的 helper 事务：失败提示只弹一次，避免每次启动重复通知。 */
const OBSERVED_RESULTS_FILE = ".yanzhiti-observed-update-results.json";
/**
 * 载荷布局随平台而异（electrobun 2.0.6 实测）：
 * - win / linux：tar 顶层目录为 `YANZHITI/`，version.json 在根 `Resources/`；
 * - macos：tar 顶层目录为 `YANZHITI.app/`，version.json 在 `Contents/Resources/`。
 * 依据 prepared 记录的 platform 字段（源自 update.json，恒为 win/macos/linux）
 * 推导，防止把 A 平台的载荷套到 B 平台的记录上。
 */
export function payloadLayout(platform: string | undefined): {
  root: string;
  versionJson: string;
} {
  if (platform === "macos") {
    return {
      root: "YANZHITI.app",
      versionJson: "YANZHITI.app/Contents/Resources/version.json",
    };
  }
  return { root: "YANZHITI", versionJson: "YANZHITI/Resources/version.json" };
}
/** version.json 合理上限，防止异常条目拖爆内存。 */
const MAX_VERSION_JSON_BYTES = 64 * 1024;
/** 条目数上限：0.1.3 实测 932 条，留足余量，防损坏包导致的失控循环。 */
const MAX_TAR_ENTRIES = 20_000;
/** 允许的 typeflag：普通文件（'0' 与传统补齐的 '\0'）、目录、pax 元数据（跳过）。 */
const REGULAR_TYPE = 0x30; // '0'
const OLD_REGULAR_TYPE = 0x00; // '\0'
const DIR_TYPE = 0x35; // '5'
const PAX_EXTENDED_TYPE = 0x78; // 'x'
const PAX_GLOBAL_TYPE = 0x67; // 'g'

export function preparedUpdateRecordPath(channelRoot: string): string {
  return join(channelRoot, SELF_EXTRACTION_DIR, PREPARED_UPDATE_FILE);
}

/** 读取并基本校验 prepared 记录；损坏 / 缺失一律返回 ok:false（调用方据此跳过或报错）。 */
export function loadPreparedUpdateRecord(
  channelRoot: string,
): { ok: true; record: PreparedUpdateRecord } | { ok: false; error: string } {
  const recordPath = preparedUpdateRecordPath(channelRoot);
  if (!existsSync(recordPath)) {
    return { ok: false, error: "prepared 记录不存在" };
  }
  let raw: string;
  try {
    raw = readFileSync(recordPath, "utf8");
  } catch (err: any) {
    return { ok: false, error: `prepared 记录读取失败：${err?.message ?? err}` };
  }
  let record: PreparedUpdateRecord;
  try {
    record = JSON.parse(raw);
  } catch (err: any) {
    return { ok: false, error: `prepared 记录不是有效 JSON：${err?.message ?? err}` };
  }
  if (
    !record ||
    typeof record.retained_tar_path !== "string" ||
    typeof record.version !== "string" ||
    typeof record.hash !== "string"
  ) {
    return { ok: false, error: "prepared 记录缺少必要字段（retained_tar_path/version/hash）" };
  }
  return { ok: true, record };
}

/** resolved 路径必须落在 channelRoot 内——prepared 记录虽由 SDK 写入，仍按不可信输入对待。 */
function isInsideChannelRoot(channelRoot: string, target: string): boolean {
  // Windows 上大小写不敏感文件系统：大小写变体必须与真实路径归并（pathCaseFold），
  // 否则 prepared 记录里换个大小写就能把载荷路径"挪出"数据目录骗过校验。
  const root = pathCaseFold(resolve(channelRoot));
  const resolved = pathCaseFold(resolve(target));
  return resolved === root || resolved.startsWith(root + sep);
}

/**
 * 校验 prepared 更新载荷。record.retained_tar_path 必须位于 channelRoot 内；
 * tar 需完整解析、路径安全、布局符合约定、version.json 与记录一致。
 */
export async function verifyPreparedUpdatePayload(
  channelRoot: string,
  record: PreparedUpdateRecord,
): Promise<VerifyResult> {
  if (!isInsideChannelRoot(channelRoot, record.retained_tar_path)) {
    return { ok: false, error: `载荷路径越出数据目录：${record.retained_tar_path}` };
  }
  if (!existsSync(record.retained_tar_path)) {
    return { ok: false, error: `载荷文件不存在：${record.retained_tar_path}` };
  }
  let stat;
  try {
    stat = statSync(record.retained_tar_path);
  } catch (err: any) {
    return { ok: false, error: `载荷文件不可访问：${err?.message ?? err}` };
  }
  if (!stat.isFile() || stat.size < 1024) {
    return { ok: false, error: `载荷文件不是普通文件或明显过小（${stat.size} 字节）` };
  }

  const file = Bun.file(record.retained_tar_path);
  const size = file.size;
  const decoder = new TextDecoder();
  const layout = payloadLayout(record.platform);
  let pos = 0;
  let entries = 0;
  let sawEndArchive = false;
  let versionJson: string | undefined;

  while (pos + 512 <= size) {
    if (entries > MAX_TAR_ENTRIES) {
      return { ok: false, error: `条目数超过 ${MAX_TAR_ENTRIES}，疑似损坏` };
    }
    const header = new Uint8Array(await file.slice(pos, pos + 512).arrayBuffer());
    if (header.every((b) => b === 0)) {
      sawEndArchive = true;
      break;
    }
    entries++;

    const nameField = decoder.decode(header.subarray(0, 100)).replace(/\0.*$/, "");
    const prefixField = decoder.decode(header.subarray(345, 500)).replace(/\0.*$/, "");
    const fullName = prefixField ? `${prefixField}/${nameField}` : nameField;
    const typeflag = header[156] ?? OLD_REGULAR_TYPE;
    const sizeField = decoder.decode(header.subarray(124, 136)).replace(/[\0 ]/g, "");
    const dataSize = Number.parseInt(sizeField || "0", 8);
    if (!Number.isFinite(dataSize) || dataSize < 0) {
      return { ok: false, error: `条目 ${fullName || "(unnamed)"} 的大小字段非法` };
    }
    const dataBegin = pos + 512;
    if (dataBegin + dataSize > size) {
      return { ok: false, error: `条目 ${fullName} 的数据超出文件末尾（载荷被截断）` };
    }

    const isPax = typeflag === PAX_EXTENDED_TYPE || typeflag === PAX_GLOBAL_TYPE;
    if (!isPax) {
      // 只允许普通文件与目录：符号链接 / 硬链接 / 设备文件在安装载荷里没有合法位置
      if (typeflag !== REGULAR_TYPE && typeflag !== OLD_REGULAR_TYPE && typeflag !== DIR_TYPE) {
        return {
          ok: false,
          error: `条目 ${fullName} 类型不被允许（typeflag=${String.fromCharCode(typeflag)}）`,
        };
      }
      const pathError = checkEntryPath(fullName, layout.root);
      if (pathError) return { ok: false, error: pathError };
      if (
        fullName === layout.versionJson &&
        (typeflag === REGULAR_TYPE || typeflag === OLD_REGULAR_TYPE)
      ) {
        if (dataSize > MAX_VERSION_JSON_BYTES) {
          return { ok: false, error: "version.json 条目异常过大" };
        }
        versionJson = decoder.decode(
          await file.slice(dataBegin, dataBegin + dataSize).arrayBuffer(),
        );
      }
    } else if (typeflag === PAX_EXTENDED_TYPE) {
      // pax 扩展头可能改写后续条目的路径/大小；本载荷从未用到，但为稳妥起见
      // 出现即拒绝——比 helper 更早暴露差异，也不至于误放行被改写的路径。
      return { ok: false, error: "载荷包含 pax 扩展头（超出已知布局约定）" };
    }

    pos = dataBegin + Math.ceil(dataSize / 512) * 512;
  }

  if (!sawEndArchive) {
    return { ok: false, error: "tar 未以结束块收尾，载荷被截断或损坏" };
  }
  if (entries === 0) {
    return { ok: false, error: "载荷没有任何条目" };
  }
  if (versionJson === undefined) {
    return { ok: false, error: `载荷缺少 ${layout.versionJson}` };
  }
  let payloadIdentity: { version?: string; hash?: string; identifier?: string; channel?: string };
  try {
    payloadIdentity = JSON.parse(versionJson);
  } catch (err: any) {
    return { ok: false, error: `载荷 version.json 不是有效 JSON：${err?.message ?? err}` };
  }
  for (const key of ["version", "hash", "identifier", "channel"] as const) {
    if (payloadIdentity[key] !== record[key]) {
      return {
        ok: false,
        error: `载荷身份不一致：${key} 期望 ${String(record[key])}，实际 ${String(payloadIdentity[key])}`,
      };
    }
  }
  return { ok: true };
}

/** 条目路径安全检查：拒绝绝对路径 / 盘符 / 反斜杠 / `..` 穿越与越出顶层目录的条目。 */
function checkEntryPath(fullName: string, payloadRoot: string): string | null {
  if (fullName.length === 0) return "存在无名条目";
  if (fullName.includes("\\")) return `条目路径包含反斜杠：${fullName}`;
  if (fullName.startsWith("/")) return `条目路径是绝对路径：${fullName}`;
  if (/^[a-zA-Z]:/.test(fullName)) return `条目路径带盘符：${fullName}`;
  const segments = fullName.split("/");
  if (segments.includes("..")) return `条目路径包含 .. 穿越：${fullName}`;
  if (segments[0] !== payloadRoot) {
    return `条目越出载荷顶层目录 ${payloadRoot}/：${fullName}`;
  }
  return null;
}

/**
 * 丢弃 prepared 更新（记录 + retained tar），让下一次检查更新重新下载。
 * 仅删除数据目录内的两个已知路径；目录里其他 .partial 残留给 SDK 自己清理。
 */
export function discardPreparedUpdate(channelRoot: string): void {
  const recordResult = loadPreparedUpdateRecord(channelRoot);
  const tarPath = recordResult.ok ? recordResult.record.retained_tar_path : undefined;
  try {
    rmSync(preparedUpdateRecordPath(channelRoot), { force: true });
  } catch {}
  if (tarPath && isInsideChannelRoot(channelRoot, tarPath)) {
    try {
      rmSync(tarPath, { force: true });
    } catch {}
  }
}

export interface HelperResultRecord {
  schema_version?: number;
  transaction_id?: string;
  success: boolean;
  phase?: string;
  message?: string;
  version?: string;
  hash?: string;
}

/**
 * 对账数据目录里的 helper 结果文件（.electrobun-update-*.result.json）。
 *
 * helper 独立于本进程运行：成功 / 失败都只写结果文件，应用侧从不读它 ——
 * 2026-10-30 的失败（validating_payload / InvalidUpdatePath）就是这么静默的。
 * 启动时扫一遍：成功记 info，失败记 warn 并返回给调用方做用户可见提示。
 */
function loadObservedResults(channelRoot: string): Set<string> {
  try {
    const doc = JSON.parse(readFileSync(join(channelRoot, OBSERVED_RESULTS_FILE), "utf8"));
    if (Array.isArray(doc?.transactions)) {
      return new Set(doc.transactions.filter((id: unknown): id is string => typeof id === "string"));
    }
  } catch {
    // 首次启动 / 文件损坏：当作没有对账过。
  }
  return new Set();
}

function saveObservedResults(channelRoot: string, transactions: Set<string>): void {
  try {
    writeFileSync(
      join(channelRoot, OBSERVED_RESULTS_FILE),
      JSON.stringify({ schema_version: 1, transactions: [...transactions] }),
      "utf8",
    );
  } catch {
    // 标记写不进去时最坏是下次重复提示，不影响应用运行。
  }
}

export function reconcileHelperResults(
  channelRoot: string,
): Array<{ file: string; result: HelperResultRecord }> {
  let files: string[];
  try {
    files = readdirSync(channelRoot).filter((name) =>
      /^\.electrobun-update-[0-9a-f]{32}\.result\.json$/.test(name),
    );
  } catch {
    return [];
  }
  const observed = loadObservedResults(channelRoot);
  const entries: Array<{ name: string; result: HelperResultRecord; mtime: number }> = [];
  for (const name of files) {
    const fullPath = join(channelRoot, name);
    let result: HelperResultRecord;
    try {
      result = JSON.parse(readFileSync(fullPath, "utf8"));
    } catch (err: any) {
      logEvent({
        level: "warn",
        source: "update",
        event: "update.helper.result_unreadable",
        message: `helper 结果文件无法解析：${name}`,
        detail: { error: err?.message ?? String(err) },
      });
      continue;
    }
    let mtime = 0;
    try {
      mtime = statSync(fullPath).mtimeMs;
    } catch {
      // 读不到 mtime 的结果按最早处理。
    }
    entries.push({ name, result, mtime });
  }
  // 目录遍历顺序不等于时间顺序：必须让最新的结果决定要不要提示。
  // mtime 相同时加名字序作次级键，让排序对同一批文件永远给出同一结果。
  entries.sort((a, b) => b.mtime - a.mtime || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));

  const failures: Array<{ file: string; result: HelperResultRecord }> = [];
  let changed = false;
  for (const entry of entries) {
    const key = entry.result?.transaction_id || entry.name;
    if (observed.has(key)) continue;
    observed.add(key);
    changed = true;
    const { result, name } = entry;
    if (result?.success) {
      logEvent({
        level: "info",
        source: "update",
        event: "update.helper.result",
        message: `上次更新应用成功：v${result.version ?? "?"}（phase=${result.phase ?? "complete"}）`,
        detail: { transactionId: result.transaction_id, version: result.version },
      });
    } else {
      failures.push({ file: name, result });
      logEvent({
        level: "warn",
        source: "update",
        event: "update.helper.result_failed",
        message: `上次更新应用失败：v${result?.version ?? "?"} phase=${result?.phase ?? "?"}：${result?.message ?? "未知原因"}`,
        detail: {
          transactionId: result?.transaction_id,
          version: result?.version,
          phase: result?.phase,
        },
      });
    }
  }
  if (changed) saveObservedResults(channelRoot, observed);
  // 最新一次结果已经成功时就别再拿历史失败吓唬用户（旧结果文件可能还在）。
  // 但 Windows NTFS 的文件时间戳更新粒度粗（~15.6ms），两次快速写入完全可能
  // 落进同一 mtime 窗口 —— 那时分不清谁新谁旧。此时宁可保守把失败报出来，
  // 不要随机静默：2026-10-30 的教训就是失败被静默（用户点更新 → 关闭 → 再也不打开）。
  const topMtime = entries[0]?.mtime ?? 0;
  const successAtTop = entries[0]?.result?.success === true;
  const failureTiedAtTop = entries.some((e) => e.mtime === topMtime && !e.result?.success);
  if (successAtTop && !failureTiedAtTop) return [];
  return failures;
}

/** 确保 self-extraction 目录存在（写 fixture / 首次落盘用）。 */
export function ensureSelfExtractionDir(channelRoot: string): string {
  const dir = join(channelRoot, SELF_EXTRACTION_DIR);
  mkdirSync(dir, { recursive: true });
  return dir;
}
