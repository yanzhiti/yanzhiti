/**
 * .lnk AUMID 字节级实现的回归测试 ——「任务栏显示 Bun」这道防线的自动化判据。
 *
 * 为什么必须要有这些测试：这个 bug 反复出现过几次，每次都靠用户截图才发现，
 * 而且错误方向（改 VERSIONINFO / 注册表 DisplayName）也曾被当成修复提交过。
 * 现在把「快捷方式里是否真写了 AUMID」变成 CI 里跑得到的断言：
 * 任何一次改动把属性块写坏、把追加第二个 PropertyStoreDataBlock 的老毛病带回来、
 * 或让幂等失效，都会在这里先红，而不是等发布后用户报。
 *
 * 测试用**合成的最小合法 ShellLink**（header 0x4C + 可选 HasName StringData +
 * ExtraData 块链 + 4 字节 ChainTerminal），不依赖 Windows、不依赖真机 .lnk。
 * 结构定义与 MS-SHLLINK / 真样本（TRAE CN.lnk、Windows COM 产物）逐字节对过。
 */
import { describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { APP_AUMID } from "../shared/app-identity";
import {
  candidateShortcuts,
  ensureShortcutAumid,
  injectShortcutAumid,
  readShortcutAumid,
} from "./shortcut-aumid";

const BLOCK_SIG = 0xa0000009;
const SPS_VERSION = 0x53505331;
const FMTID = Buffer.from("55284c9f799f394ba8d0e1d42de1d5f3", "hex");
// 真实 .lnk 里常见的另一段属性（SID）用的 fmtid，用来验证「别丢别人的属性」。
const SID_FMTID = Buffer.from("b1166d44ad8d7048a748402ea43d788c", "hex");
const VT_LPWSTR = 0x1f;
const VT_BSTR = 0x08;

const TERMINAL = Buffer.alloc(4);

/** 最小 ShellLink 头。HasName 时追加一段 StringData（chars:2 + UTF-16LE）。 */
function makeLnk(extraBlocks: Buffer[], opts: { name?: string } = {}): Buffer {
  const head = Buffer.alloc(0x4c);
  head.writeUInt32LE(0x4c, 0); // HeaderSize
  Buffer.from("0114020000000000c000000000000046", "hex").copy(head, 4); // LinkCLSID
  head.writeUInt32LE(opts.name ? 0x04 : 0, 0x14); // LinkFlags: HasName
  const parts: Buffer[] = [head];
  if (opts.name) {
    const s = Buffer.alloc(2 + opts.name.length * 2);
    s.writeUInt16LE(opts.name.length, 0);
    Buffer.from(opts.name, "utf16le").copy(s, 2);
    parts.push(s);
  }
  parts.push(...extraBlocks, TERMINAL); // ChainTerminal
  return Buffer.concat(parts);
}

function makeEntry(pid: number, text: string, vt: number): Buffer {
  const t = Buffer.from(`${text}\0`, "utf16le");
  const e = Buffer.alloc(17 + t.length + 2);
  e.writeUInt32LE(e.length, 0); // ValueSize
  e.writeUInt32LE(pid, 4); // Id
  e[8] = 0; // Reserved
  e[9] = vt;
  // cb 字段：VT_LPWSTR 记 WCHAR 数，VT_BSTR 记字节数 —— 读取端不能信它。
  e.writeUInt32LE(vt === VT_BSTR ? t.length : text.length + 1, 13);
  t.copy(e, 17);
  return e;
}

/** 一段 SerializedPropertyStorage：头 24 字节 + 若干 entry + 4 字节终止符。 */
function makeSps(fmtid: Buffer, entries: Buffer[]): Buffer {
  const body = Buffer.concat([...entries, TERMINAL]);
  const head = Buffer.alloc(24);
  head.writeUInt32LE(24 + body.length, 0); // StorageSize
  head.writeUInt32LE(SPS_VERSION, 4);
  fmtid.copy(head, 8);
  return Buffer.concat([head, body]);
}

function makePropertyStoreBlock(segments: Buffer[]): Buffer {
  const payload = Buffer.concat([...segments, TERMINAL]);
  const head = Buffer.alloc(8);
  head.writeUInt32LE(8 + payload.length, 0);
  head.writeUInt32LE(BLOCK_SIG, 4);
  return Buffer.concat([head, payload]);
}

function countPropertyStoreBlocks(data: Buffer): number {
  const sig = Buffer.alloc(4);
  sig.writeUInt32LE(BLOCK_SIG, 0);
  let count = 0;
  let i = 0;
  while ((i = data.indexOf(sig, i)) >= 0) {
    count++;
    i += 4;
  }
  return count;
}

describe("readShortcutAumid / injectShortcutAumid", () => {
  test("无属性块的快捷方式读出 null（路径里的同名字符串不算属性）", () => {
    // name 里就含 AUMID 字符串 —— 早期用字节扫描找字符串会在这里假阳性。
    const lnk = makeLnk([], { name: APP_AUMID });
    expect(readShortcutAumid(lnk)).toBeNull();
  });

  test("完全没有 PropertyStoreDataBlock 时插入一段，读回正确", () => {
    const lnk = makeLnk([]);
    const next = injectShortcutAumid(lnk, APP_AUMID);
    expect(next).not.toBeNull();
    expect(readShortcutAumid(next!)).toBe(APP_AUMID);
    expect(next!.subarray(-4).equals(TERMINAL)).toBe(true);
    expect(countPropertyStoreBlocks(next!)).toBe(1);
  });

  test("已有 SID 属性块时插进同一个块，不追加第二个块、不丢原属性", () => {
    const sidSps = makeSps(SID_FMTID, [makeEntry(2, "S-1-5-21-1234", VT_LPWSTR)]);
    const lnk = makeLnk([makePropertyStoreBlock([sidSps])]);
    const next = injectShortcutAumid(lnk, APP_AUMID)!;
    // 关键回归点：Windows 只读第一个 0xA0000009 块，追加第二个会被静默忽略。
    expect(countPropertyStoreBlocks(next)).toBe(1);
    expect(next.includes(sidSps)).toBe(true);
    expect(readShortcutAumid(next)).toBe(APP_AUMID);
  });

  test("已有正确 AUMID 时字节完全不变（幂等）", () => {
    const once = injectShortcutAumid(makeLnk([]), APP_AUMID)!;
    const twice = injectShortcutAumid(once, APP_AUMID)!;
    expect(twice.equals(once)).toBe(true);
  });

  test("已有过期/错误 AUMID 时替换为新值，且不留下重复段", () => {
    const wrong = injectShortcutAumid(makeLnk([]), "com.other.oldapp")!;
    const fixed = injectShortcutAumid(wrong, APP_AUMID)!;
    expect(readShortcutAumid(fixed)).toBe(APP_AUMID);
    const wrongUtf16 = Buffer.from("com.other.oldapp", "utf16le");
    expect(fixed.includes(wrongUtf16)).toBe(false);
    const ours = Buffer.from(APP_AUMID, "utf16le");
    expect(fixed.indexOf(ours)).toBe(fixed.lastIndexOf(ours));
  });

  test("兼容 VT_BSTR 变体（TRAE CN.lnk 的写法，cb 是字节数）", () => {
    const sps = makeSps(FMTID, [makeEntry(5, "ByteDance.TraeCN", VT_BSTR)]);
    const lnk = makeLnk([makePropertyStoreBlock([sps])]);
    expect(readShortcutAumid(lnk)).toBe("ByteDance.TraeCN");
  });

  test("损坏/截断的 .lnk 不抛异常，inject 返回 null", () => {
    const broken = Buffer.alloc(10);
    expect(() => readShortcutAumid(broken)).not.toThrow();
    expect(readShortcutAumid(broken)).toBeNull();
    expect(() => injectShortcutAumid(broken, APP_AUMID)).not.toThrow();
    expect(injectShortcutAumid(broken, APP_AUMID)).toBeNull();
  });
});

describe("ensureShortcutAumid（安装期/启动期/运行期共用入口）", () => {
  test("显式 dirs 下写盘、幂等、排除卸载器与别人的快捷方式、不留临时文件", () => {
    const dir = mkdtempSync(join(tmpdir(), "yanzhiti-shortcut-"));
    try {
      const ours = join(dir, "YANZHITI DESK.lnk");
      const uninstaller = join(dir, "卸载 YANZHITI DESK.lnk");
      const someoneElse = join(dir, "OtherApp.lnk");
      const sample = makeLnk([], { name: "YANZHITI DESK" });
      writeFileSync(ours, sample);
      writeFileSync(uninstaller, sample);
      writeFileSync(someoneElse, sample);

      expect(candidateShortcuts([dir])).toEqual([ours]);

      const first = ensureShortcutAumid(APP_AUMID, { dirs: [dir] });
      expect(first.checked).toBe(1);
      expect(first.written).toBe(1);
      expect(first.errors).toEqual([]);
      expect(readShortcutAumid(readFileSync(ours))).toBe(APP_AUMID);
      expect(readShortcutAumid(readFileSync(uninstaller))).toBeNull();
      expect(readShortcutAumid(readFileSync(someoneElse))).toBeNull();
      expect(existsSync(`${ours}.yanzhiti-tmp`)).toBe(false);

      const afterFirst = readFileSync(ours);
      const second = ensureShortcutAumid(APP_AUMID, { dirs: [dir] });
      expect(second.written).toBe(0);
      // 第二次一个字节都不该写（不是「写了同样的内容」）。
      expect(readFileSync(ours).equals(afterFirst)).toBe(true);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("不是我们的 .lnk 即使同名也不盖章", () => {
    const dir = mkdtempSync(join(tmpdir(), "yanzhiti-shortcut-"));
    try {
      const lnk = join(dir, "YANZHITI.lnk");
      // 内容里既无 APP_ID 也无 YANZHITI 字样（合成头全是 0）。
      writeFileSync(lnk, makeLnk([]));
      const result = ensureShortcutAumid(APP_AUMID, { dirs: [dir] });
      expect(result.written).toBe(0);
      expect(result.errors).toEqual([]);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
