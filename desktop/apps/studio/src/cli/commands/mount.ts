import { optString, type ParsedArgs } from "../args";
import { controlRequest } from "../client";
import { resolveDataDir } from "../data-dir";
import { formatBytes, printTable } from "../format";
import { helpFor } from "../help";
import type { MountInfo } from "../../bun/file-mount";

type FileMountModule = typeof import("../../bun/file-mount");

let fileMountMod: FileMountModule | null = null;

async function loadFileMount(): Promise<FileMountModule> {
  if (fileMountMod) return fileMountMod;
  const dataDir = resolveDataDir();
  process.env.YANZHITI_DATA_DIR = dataDir;
  fileMountMod = await import("../../bun/file-mount");
  return fileMountMod;
}

function printMounts(mounts: MountInfo[]): void {
  if (mounts.length === 0) {
    console.log("（无挂载文件）");
    return;
  }
  printTable(
    ["mountId", "文件名", "大小", "类型", "虚拟路径", "挂载时间"],
    mounts.map((m) => [
      m.mountId,
      m.name,
      formatBytes(m.size),
      m.type,
      m.virtualPath,
      new Date(m.mountedAt).toLocaleString(),
    ]),
  );
}

export async function cmdMount(parsed: ParsedArgs): Promise<void> {
  const sub = parsed.positionals[0];
  switch (sub) {
    case "list":
    case "ls":
      return cmdList(parsed);
    case "unmount":
    case "rm":
      return cmdUnmount(parsed);
    case "clear":
      return cmdClear(parsed);
    case "help":
      console.log(helpFor(["mount", parsed.positionals[1]]));
      return;
    default:
      console.error(sub ? `未知子命令：mount ${sub}` : "缺少子命令：mount <list|unmount|clear>");
      console.log(helpFor(["mount"]));
      process.exitCode = 1;
  }
}

async function cmdList(_parsed: ParsedArgs): Promise<void> {
  const res = await controlRequest("mountsList", undefined, 10_000);
  if (res.connected && res.ok) {
    printMounts((res.data as { mounts: MountInfo[] }).mounts);
    return;
  }
  if (res.connected) {
    console.error(res.error ?? "读取失败");
    process.exit(1);
  }
  const fm = await loadFileMount();
  printMounts(fm.listMounts());
}

async function cmdUnmount(parsed: ParsedArgs): Promise<void> {
  const mountId = parsed.positionals[1] ?? optString(parsed.options, "id");
  if (!mountId) {
    console.error("缺少挂载 ID：yanzhiti mount unmount <mountId>（ID 见 yanzhiti mount list）");
    process.exit(1);
  }
  const res = await controlRequest("mountsUnmount", { mountId }, 10_000);
  if (res.connected && res.ok) {
    console.log(
      (res.data as { ok: boolean }).ok ? `已卸载挂载 ${mountId}` : `没有找到挂载 ${mountId}`,
    );
    return;
  }
  if (res.connected) {
    console.error(res.error ?? "卸载失败");
    process.exit(1);
  }
  const fm = await loadFileMount();
  console.log(fm.unmountFile(mountId) ? `已卸载挂载 ${mountId}` : `没有找到挂载 ${mountId}`);
}

async function cmdClear(_parsed: ParsedArgs): Promise<void> {
  const res = await controlRequest("mountsClear", undefined, 10_000);
  if (res.connected && res.ok) {
    console.log(`已清空 ${(res.data as { count: number }).count} 个挂载项`);
    return;
  }
  if (res.connected) {
    console.error(res.error ?? "清空失败");
    process.exit(1);
  }
  const fm = await loadFileMount();
  console.log(`已清空 ${fm.clearMounts()} 个挂载项`);
}
