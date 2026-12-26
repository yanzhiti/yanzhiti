import { describe, expect, test } from "bun:test";
import {
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import path from "node:path";
import { tmpdir } from "node:os";

import { canCreateSymlink } from "./test-mocks";

/**
 * 建不出真软链的环境（Windows 上 `symlinkSync` 会静默建出 0 字节文件）里，
 * 这条用例测不到任何东西 —— 跳过，而不是留一条永远红的用例。
 */
const symlinkTest = canCreateSymlink() ? test : test.skip;

import {
  MAX_SPILLS_PER_CONVERSATION,
  MAX_TOOL_RESULT_CHARS,
  MAX_TOOL_OUTPUT_CHARS,
  capToolResultText,
  clearConversationSpills,
  conversationSpillDir,
  isSpillPath,
  pruneSpills,
  spillRoot,
  spillToolOutput,
  truncateForModel,
  foldRepeats,
  isDirectoryListingTool,
} from "./agent-spill";

describe("truncateForModel", () => {
  test("没超限就原样返回", () => {
    const result = truncateForModel("短输出");
    expect(result.truncated).toBe(false);
    expect(result.text).toBe("短输出");
  });

  test("超限时写清三件事：被截了、还差多少、去哪儿找原文", () => {
    const text = "x".repeat(MAX_TOOL_OUTPUT_CHARS + 500);
    const result = truncateForModel(text, { spillPath: "/data/tool-output/7/a.txt" });
    expect(result.truncated).toBe(true);
    expect(result.text).toContain("输出被截断");
    expect(result.text).toContain("500 个字符");
    expect(result.text).toContain("不要");
    expect(result.text).toContain("/data/tool-output/7/a.txt");
    expect(result.text).toContain("read_file");
    // 前半段必须原样保留：模型要基于它继续推理。
    expect(result.text.startsWith(text.slice(0, 100))).toBe(true);
  });

  test("转存失败（没有路径）时退化成旧文案，但不撒谎说原文还在", () => {
    const text = "y".repeat(MAX_TOOL_OUTPUT_CHARS + 1);
    const result = truncateForModel(text, { spillPath: null });
    expect(result.truncated).toBe(true);
    expect(result.text).toContain("输出被截断");
    expect(result.text).not.toContain("已经存到");
    // 仍然给出可执行的下一步（缩小范围重试）。
    expect(result.text).toContain("grep");
  });

  test("折叠把超限输出压进窗口时，仍要写明省略与转存路径（不然转存成了暗盘）", () => {
    // 1..20000 形态：相似行折叠后只剩几十个字符，截断分支永远不会走。
    const text = Array.from({ length: 20_000 }, (_, index) => String(index + 1)).join("\n");
    expect(text.length).toBeGreaterThan(MAX_TOOL_OUTPUT_CHARS);
    const result = truncateForModel(text, { spillPath: "/data/tool-output/7/n.txt" });
    expect(result.truncated).toBe(false);
    expect(result.text).toContain("[省略");
    expect(result.text).toContain("不要");
    expect(result.text).toContain("完整输出已经存到 /data/tool-output/7/n.txt");
    expect(result.text).toContain("read_file");
    // 折叠没发生时不加戏：原样返回。
    const plain = truncateForModel("a\nb\nc\nd", { spillPath: "/data/tool-output/7/n.txt" });
    expect(plain.text).toBe("a\nb\nc\nd");
  });
});

describe("capToolResultText", () => {
  test("硬上限之内原样返回", () => {
    expect(capToolResultText("abc")).toBe("abc");
  });

  test("超过内存硬上限时丢尾部并说明原因（bash 输出在读之前不知道有多大）", () => {
    const huge = "z".repeat(1000);
    const capped = capToolResultText(huge, 100);
    expect(capped.startsWith("z".repeat(100))).toBe(true);
    expect(capped).toContain("输出过大");
    expect(capped.length).toBeLessThan(huge.length);
  });

  test("默认硬上限比展示上限大两个量级（先落盘、再截断给模型看）", () => {
    expect(MAX_TOOL_RESULT_CHARS).toBeGreaterThan(MAX_TOOL_OUTPUT_CHARS * 10);
  });
});

describe("spillToolOutput", () => {
  test("写到会话目录、能原样读回，并带上工具名", () => {
    const text = `完整输出 ${"x".repeat(50)}`;
    const spill = spillToolOutput({ conversationId: 91_001, toolName: "bash", text });
    expect(spill).not.toBeNull();
    expect(spill!.path.startsWith(conversationSpillDir(91_001))).toBe(true);
    expect(spill!.path).toContain("bash");
    expect(spill!.path.endsWith(".txt")).toBe(true);
    expect(readFileSync(spill!.path, "utf8")).toBe(text);
    expect(spill!.truncated).toBe(false);
    clearConversationSpills(91_001);
    expect(existsSync(spill!.path)).toBe(false);
  });

  test("工具名进文件名前消毒（含路径分隔符也不会跑出目录）", () => {
    const spill = spillToolOutput({
      conversationId: 91_002,
      toolName: "../../etc/passwd",
      text: "hi",
    });
    expect(spill).not.toBeNull();
    expect(spill!.path.startsWith(conversationSpillDir(91_002))).toBe(true);
    expect(spill!.path).not.toContain("..");
    clearConversationSpills(91_002);
  });

  test("超过写盘上限时截断，并在结果里如实标注", () => {
    const spill = spillToolOutput({
      conversationId: 91_003,
      toolName: "bash",
      text: "a".repeat(50),
      maxBytes: 10,
    });
    expect(spill!.truncated).toBe(true);
    expect(readFileSync(spill!.path, "utf8")).toBe("a".repeat(10));
    clearConversationSpills(91_003);
  });

  test("只保留最近 N 个转存文件", () => {
    const dir = conversationSpillDir(91_004);
    const written: string[] = [];
    for (let index = 0; index < MAX_SPILLS_PER_CONVERSATION + 5; index += 1) {
      // 文件名以时间戳开头，同一毫秒内会重名 —— 这里靠循环里的小延迟拉开。
      const spill = spillToolOutput({
        conversationId: 91_004,
        toolName: `tool${index}`,
        text: String(index),
      });
      written.push(spill!.path);
      Bun.sleepSync(2);
    }
    const kept = readdirSync(dir).filter((name) => name.endsWith(".txt"));
    expect(kept.length).toBeLessThanOrEqual(MAX_SPILLS_PER_CONVERSATION);
    // 最新的那个一定还在（清理只针对更早的）。
    expect(existsSync(written[written.length - 1]!)).toBe(true);
    clearConversationSpills(91_004);
  });

  test("目录里没有 .txt 时清理不动手", () => {
    expect(pruneSpills("/definitely/not/a/dir")).toBe(0);
  });
});

describe("isSpillPath（那两处窄口子的边界）", () => {
  test("字面在转存目录里就算（写之前文件还不存在）", () => {
    const dir = conversationSpillDir(91_777);
    mkdirSync(dir, { recursive: true });
    try {
      expect(isSpillPath(path.join(dir, "还没写出来的.txt"))).toBe(true);
      expect(isSpillPath(dir)).toBe(true);
    } finally {
      clearConversationSpills(91_777);
    }
  });

  test("目录外的路径不算，别处也不被认成转存", () => {
    expect(isSpillPath("/tmp/whatever.txt")).toBe(false);
    expect(isSpillPath(path.join(spillRoot(), "..", "settings.db"))).toBe(false);
  });

  symlinkTest("软链接指向凭据文件时不算：否则三道门一起被绕过", () => {
    // `tool-output/<会话>/x` 若是软链，光比字面路径会放行：凭据黑名单
    // （agent-tools）、工作区外读取授权（permissions）本来都靠这个函数开口子，
    // 于是"看起来在转存目录里"变成一张通行证。bash 工具自己就能建这个软链。
    const dir = conversationSpillDir(91_778);
    mkdirSync(dir, { recursive: true });
    const secret = path.join(tmpdir(), `yanzhiti-desk-not-secret-${process.pid}.txt`);
    writeFileSync(secret, "凭据");
    const link = path.join(dir, "sneaky.txt");
    try {
      rmSync(link, { force: true });
      symlinkSync(secret, link);
      expect(isSpillPath(link)).toBe(false);
      // 会话目录本身指向别处（整目录替换）同样不算。
      const linkedDir = path.join(spillRoot(), "91_779");
      rmSync(linkedDir, { recursive: true, force: true });
      symlinkSync(tmpdir(), linkedDir);
      expect(isSpillPath(path.join(linkedDir, "x.txt"))).toBe(false);
    } finally {
      rmSync(link, { force: true });
      rmSync(path.join(spillRoot(), "91_779"), { force: true });
      rmSync(secret, { force: true });
      clearConversationSpills(91_778);
    }
  });
});
describe("foldRepeats (06-4 日志折叠)", () => {
  test("连续相同行折叠为首行 + [重复 N 次]", () => {
    const text = [
      "warning: deprecation",
      "warning: deprecation",
      "warning: deprecation",
      "warning: deprecation",
      "done",
    ].join("\n");
    const folded = foldRepeats(text);
    expect(folded).toContain("[上一行重复 3 次]");
    expect(folded).not.toMatch(/deprecation.*deprecation.*deprecation/s);
    expect(folded.length).toBeLessThan(text.length);
  });

  test("相似行（仅数字变化）折叠为首尾 + [省略 M 行]", () => {
    const lines = [
      "progress: 10%",
      "progress: 20%",
      "progress: 30%",
      "progress: 40%",
      "progress: 50%",
      "progress: 60%",
      "progress: 100%",
    ];
    const folded = foldRepeats(lines.join("\n"));
    expect(folded).toContain("[省略");
    expect(folded.length).toBeLessThan(lines.join("\n").length);
  });

  test("短文本（<4 行）不折叠", () => {
    const text = "a\nb\nc";
    expect(foldRepeats(text)).toBe(text);
  });

  test("无重复的文本原样返回", () => {
    const text = "line1\nline2\nline3\nline4";
    expect(foldRepeats(text)).toBe(text);
  });

  test("折叠后更长则回退原文本", () => {
    const text = "a\nb\nc\nd";
    expect(foldRepeats(text)).toBe(text);
  });
});

/**
 * 大文件分页读取不再碎裂：54KB 文件分页读回时，每一页带行号常 >10000 字符，
 * 旧上限 10000 会把每页都拦腰截断，模型拿不到任何一页完整内容（conv25/26/27）。
 */
describe("大文件分页读取不碎裂（54KB 场景）", () => {
  // 一页带行号文本：每行骨架各异（字母主干随行变化），避免触发 foldRepeats 的
  // 相似行折叠——要确保红的来源是"超过展示上限被截断"，而不是被折叠。
  const onePage = (page: number) =>
    Array.from({ length: 220 }, (_, i) => {
      const n = page * 220 + i + 1;
      const ch = String.fromCharCode(97 + (i % 26));
      const ch2 = String.fromCharCode(65 + (Math.floor(i / 26) % 26));
      return `${String(n).padStart(5, " ")} | const v_${ch}${ch2} = lookup("k_${ch}${ch2}", ${n} + ${i}); // group-${ch}${ch2}`;
    }).join("\n");

  test("单页（带行号、约 18KB）整页保留，不被展示上限截断", () => {
    const page = onePage(0);
    expect(page.length).toBeGreaterThan(10_000); // 确认这页确实超过旧上限
    expect(page.length).toBeLessThan(60_000); // 但仍小于整份文件 60KB 上限 → 属正常一页
    const result = truncateForModel(page, { spillPath: null });
    expect(result.truncated).toBe(false);
    expect(result.text).toBe(page); // 整页原文完整留存，一字不缺
  });

  test("整份 60KB 读取仍超限转存（上调上限不等于让单条吃满窗口）", () => {
    const whole = "x".repeat(60_000);
    expect(truncateForModel(whole, { spillPath: "/data/tool-output/7/big.txt" }).truncated).toBe(
      true,
    );
  });
});

/**
 * 第七批调整 M2a/M2b（对比研究 D5）：目录类结果（list_dir/glob/grep 命中列表）
 * 被截断时，头部必须声明"只是部分命中、不能当作 X 不存在"，并给出条数、路径、
 * 行动提示三件事。否则弱模型会把"前 2000 字符里没有"当成"文件不存在"（K1 类假 not-found）。
 */
describe("目录类结果截断头部（M2a/M2b）", () => {
  // 每行骨架各异，避免触发 foldRepeats 相似行折叠（确保红的来源是截断而非折叠）。
  const listing = Array.from({ length: 600 }, (_, i) => {
    const a = String.fromCharCode(97 + (i % 26));
    const b = String.fromCharCode(65 + (Math.floor(i / 26) % 26));
    return `src/${a}${b}/symbol_${a}${b}_${i}.ts`;
  }).join("\n");
  const spillPath = "/data/tool-output/7/listing.txt";

  test("被截断的目录类结果头部含三项：条数说明 + 路径 + 行动提示", () => {
    const result = truncateForModel(listing, {
      maxChars: 2000,
      spillPath,
      directoryListing: true,
    });
    expect(result.truncated).toBe(true);
    // ① 条数说明：共 N 条、仅显示前 M 条
    expect(result.text).toContain("共 600 条");
    expect(result.text).toContain("仅显示前");
    // 不能作为"X 不存在"的依据
    expect(result.text).toContain("不能");
    expect(result.text).toContain("不存在");
    // ② 路径
    expect(result.text).toContain(spillPath);
    // ③ 行动提示：read_file 分页 + 更精确的 glob/grep
    expect(result.text).toContain("read_file");
    expect(result.text).toContain("glob");
    expect(result.text).toContain("grep");
  });

  test("非目录类结果不注入条数说明（通用截断行为不变）", () => {
    const text = "log line ".repeat(500);
    const result = truncateForModel(text, { maxChars: 2000, spillPath });
    expect(result.truncated).toBe(true);
    expect(result.text).not.toContain("共 " );
    expect(result.text).not.toContain("仅显示前");
    expect(result.text).not.toContain("不存在");
  });

  test("目录类工具名识别：list_dir/glob/grep 为真，其它为假", () => {
    expect(isDirectoryListingTool("list_dir")).toBe(true);
    expect(isDirectoryListingTool("glob")).toBe(true);
    expect(isDirectoryListingTool("grep")).toBe(true);
    expect(isDirectoryListingTool("read_file")).toBe(false);
    expect(isDirectoryListingTool("bash")).toBe(false);
  });
});
