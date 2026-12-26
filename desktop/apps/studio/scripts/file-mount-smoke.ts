/**
 * 文件挂载冒烟：临时数据目录 → mountFileFromContent → 去重 → listMounts
 * → resolveMountPath → unmountFile → clearMounts → onMountsChanged 事件
 * → CLI 命令（yanzhiti mount list/unmount/clear）→ Agent resolvePath 解析。
 *
 * 跑法：bun run scripts/file-mount-smoke.ts（或 YANZHITI_DATA_DIR=… 指定目录保留现场）
 */
import { existsSync, mkdirSync, mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";
import { cleanupDataDir } from "./cleanup-data-dir";

const providedDataDir = process.env.YANZHITI_DATA_DIR;
const dataDir = providedDataDir ?? mkdtempSync(path.join(tmpdir(), "yanzhiti-mount-smoke-"));
mkdirSync(dataDir, { recursive: true });
process.env.YANZHITI_DATA_DIR = dataDir;

let failed = 0;
const check = (name: string, ok: boolean, detail?: string) => {
  console.log(`${ok ? "✓" : "✗"} ${name}${ok ? "" : ` — ${detail ?? ""}`}`);
  if (!ok) failed++;
};

const FileMount = await import("../src/bun/file-mount");

// 1. mountFileFromContent：从内容挂载
const content1 = Buffer.from("Hello, mount world!");
const m1 = FileMount.mountFileFromContent("hello.txt", content1);
check("mountFileFromContent 返回 mountId", m1.mountId.startsWith("m_"));
check("挂载项 name 正确", m1.name === "hello.txt");
check("挂载项 size 正确", m1.size === content1.length);
check("挂载项 virtualPath 格式正确", m1.virtualPath === `/mounts/${m1.mountId}/hello.txt`);
check("挂载文件实际存在", existsSync(path.join(dataDir, "mounts", m1.mountId, "hello.txt")));

// 2. SHA-256 去重：相同内容复用同一 mountId
const m1Dup = FileMount.mountFileFromContent("hello-copy.txt", content1);
check("相同内容去重复用 mountId", m1Dup.mountId === m1.mountId);
check("去重后 name 保持原始", m1Dup.name === "hello.txt");

// 3. 不同内容创建新挂载
const content2 = Buffer.from("Different content here");
const m2 = FileMount.mountFileFromContent("data.json", content2);
check("不同内容创建新 mountId", m2.mountId !== m1.mountId);
check("第二个挂载 name 正确", m2.name === "data.json");

// 4. listMounts：列出所有挂载项
const all = FileMount.listMounts();
check("listMounts 返回 2 个挂载", all.length === 2);
check("listMounts 按 mountedAt 排序", all[0]!.mountedAt <= all[1]!.mountedAt);

// 5. resolveMountPath：虚拟路径解析
const resolved1 = FileMount.resolveMountPath(`/mounts/${m1.mountId}/hello.txt`);
check("resolveMountPath 解析到实际路径", resolved1 !== null && existsSync(resolved1!));
const resolvedNotFound = FileMount.resolveMountPath(`/mounts/${m1.mountId}/nonexistent.txt`);
check("resolveMountPath 不存在的文件返回 null", resolvedNotFound === null);
const resolvedBadFormat = FileMount.resolveMountPath("/mounts/onlyid");
check("resolveMountPath 格式不对返回 null", resolvedBadFormat === null);
const resolvedNonMount = FileMount.resolveMountPath("/other/path/file.txt");
check("resolveMountPath 非 /mounts/ 前缀返回 null", resolvedNonMount === null);

// 5b. 路径逃逸防护：`..` 段解析到 mounts 目录之外必须返回 null
const resolvedEscape = FileMount.resolveMountPath(`/mounts/${m1.mountId}/../../../etc/passwd`);
check("resolveMountPath `..` 逃逸到 mounts 外返回 null", resolvedEscape === null);
const resolvedEscape2 = FileMount.resolveMountPath(`/mounts/../logs/app.log`);
check("resolveMountPath mountId 为 `..` 返回 null", resolvedEscape2 === null);
// 正常挂载不受影响（回圈确认既有行为未被误伤）
const resolvedStillOk = FileMount.resolveMountPath(`/mounts/${m1.mountId}/hello.txt`);
check("防逃逸校验后正常解析仍可用", resolvedStillOk !== null && existsSync(resolvedStillOk!));

// 6. Windows 反斜杠路径也能解析
const resolvedWin = FileMount.resolveMountPath(`\\mounts\\${m1.mountId}\\hello.txt`);
check("resolveMountPath 支持反斜杠路径", resolvedWin !== null && existsSync(resolvedWin!));

// 7. mountFile：从本地文件路径挂载
const tempFile = path.join(dataDir, "temp-source.txt");
writeFileSync(tempFile, "From a real file");
const m3 = FileMount.mountFile(tempFile);
check("mountFile 从路径挂载成功", m3.mountId.startsWith("m_"));
check("mountFile name 取 basename", m3.name === "temp-source.txt");
check("mountFile originalPath 记录源路径", m3.originalPath === tempFile);

// 8. mountFile 去重
const m3Dup = FileMount.mountFile(tempFile);
check("mountFile 相同文件去重", m3Dup.mountId === m3.mountId);

// 9. onMountsChanged 事件监听
let eventCount = 0;
const unsubscribe = FileMount.onMountsChanged(() => {
  eventCount++;
});
const m4 = FileMount.mountFileFromContent("event-test.txt", Buffer.from("trigger event"));
check("onMountsChanged 在挂载时触发", eventCount >= 1);
FileMount.unmountFile(m4.mountId);
check("onMountsChanged 在卸载时触发", eventCount >= 2);
unsubscribe();

// 10. unmountFile：卸载单个挂载
const beforeCount = FileMount.listMounts().length;
const unmountOk = FileMount.unmountFile(m3.mountId);
check("unmountFile 返回 true", unmountOk === true);
check("卸载后数量减少", FileMount.listMounts().length === beforeCount - 1);
check("卸载后目录被删除", !existsSync(path.join(dataDir, "mounts", m3.mountId)));

// 11. unmountFile 不存在的 mountId
const unmountNotFound = FileMount.unmountFile("m_nonexistent");
check("unmountFile 不存在的返回 false", unmountNotFound === false);

// 12. clearMounts：清空所有挂载
const clearCount = FileMount.clearMounts();
check("clearMounts 返回清除数量", clearCount >= 2);
check("clearMounts 后列表为空", FileMount.listMounts().length === 0);
check(
  "clearMounts 后 mounts 目录为空或不存在",
  !existsSync(path.join(dataDir, "mounts")) || FileMount.listMounts().length === 0,
);

// 13. Agent resolvePath 解析 /mounts/ 路径
const { resolvePath } = await import("../src/bun/agent-tools");
const agentMount = FileMount.mountFileFromContent(
  "agent-read.txt",
  Buffer.from("Agent will read this"),
);
const agentResolved = resolvePath(
  "/fake/workspace",
  `/mounts/${agentMount.mountId}/agent-read.txt`,
);
check("resolvePath 把 /mounts/ 解析到实际路径", existsSync(agentResolved));
check("resolvePath 解析结果不在 fake workspace 下", !agentResolved.startsWith("/fake/workspace"));

// 14. authorizedFoldersOf 包含 mounts 目录
const { authorizedFoldersOf } = await import("../src/bun/agent-tools");
const folders = authorizedFoldersOf({ workspace: "/fake/workspace", allowShell: false });
check(
  "authorizedFoldersOf 包含 mounts 目录",
  folders.some((f) => f.includes("mounts")),
);

// 15. CLI 命令测试（应用未运行 → 走 fallback 直连文件系统）
const yanzhitiEntry = path.join(import.meta.dir, "..", "bin", "yanzhiti.ts");
const runCli = async (...args: string[]) => {
  const proc = Bun.spawn([process.execPath, "run", yanzhitiEntry, "mount", ...args], {
    stdin: "ignore",
    stdout: "pipe",
    stderr: "pipe",
    env: { ...process.env, YANZHITI_DATA_DIR: dataDir },
  });
  const [stdout, stderr, exitCode] = await Promise.all([
    new Response(proc.stdout).text(),
    new Response(proc.stderr).text(),
    proc.exited,
  ]);
  return { stdout, stderr, exitCode };
};

// 先挂载几个文件供 CLI 操作
const cliMount1 = FileMount.mountFileFromContent("cli-test-1.txt", Buffer.from("CLI test 1"));

const cliList = await runCli("list");
check("yanzhiti mount list 输出包含文件名", cliList.stdout.includes("cli-test-1.txt"));
check("yanzhiti mount list 输出包含 mountId", cliList.stdout.includes(cliMount1.mountId));
check("yanzhiti mount list 输出包含虚拟路径", cliList.stdout.includes("/mounts/"));

const cliUnmount = await runCli("unmount", cliMount1.mountId);
check("yanzhiti mount unmount 成功", cliUnmount.exitCode === 0);
check("yanzhiti mount unmount 输出确认", cliUnmount.stdout.includes("已卸载"));
check("unmount 后列表减少", !FileMount.listMounts().some((m) => m.mountId === cliMount1.mountId));

const cliUnmountNotFound = await runCli("unmount", "m_nonexistent");
check("yanzhiti mount unmount 不存在的 ID", cliUnmountNotFound.stdout.includes("没有找到"));

const cliClear = await runCli("clear");
check("yanzhiti mount clear 成功", cliClear.exitCode === 0);
check("yanzhiti mount clear 输出数量", cliClear.stdout.includes("已清空"));
check("clear 后列表为空", FileMount.listMounts().length === 0);

// 16. CLI 无子命令时显示帮助
const cliNoSub = await runCli();
check(
  "yanzhiti mount 无子命令显示帮助",
  cliNoSub.exitCode !== 0 && cliNoSub.stderr.includes("缺少子命令"),
);

// 17. CLI 未知子命令时显示帮助
const cliBadSub = await runCli("foobar");
check(
  "yanzhiti mount 未知子命令报错",
  cliBadSub.exitCode !== 0 && cliBadSub.stderr.includes("未知子命令"),
);

// 18. CLI help 子命令
const cliHelp = await runCli("help");
check(
  "yanzhiti mount help 输出帮助文本",
  cliHelp.stdout.includes("文件挂载") || cliHelp.stdout.includes("list"),
);

// 只清理自己建的临时目录；调用方显式指定 YANZHITI_DATA_DIR 时保留现场。
if (!providedDataDir) {
  try {
    await cleanupDataDir();
  } catch {}
}

console.log(failed === 0 ? "\nFile mount smoke 全部通过" : `\n${failed} 项失败`);
process.exit(failed === 0 ? 0 : 1);
