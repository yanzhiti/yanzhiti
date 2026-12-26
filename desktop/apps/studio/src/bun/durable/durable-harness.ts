/**
 * pi-durable Harness 生命周期管理（主进程单例）。
 *
 * 打开 `<dataDir>/durable/agent.sqlite`（WAL + NORMAL，与主库同目录但独立文件——
 * 主库是 Drizzle 迁移管理的，pi-durable 自建表，混在一起会被迁移工具误伤）。
 * 一个进程只打开一个 storage（pi-durable 的约束）；registry 随时可变（install/
 * uninstall 即时生效），models 通过 MutableModels 实例原地热更新（换模型不重开）。
 *
 * 事件流（watch → 主进程推送）本期不做：UI 集成属于下一阶段，这里先把运行时立稳。
 */

import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { BACKGROUND_CONTEXT } from "@earendil-works/chord/context";
import { Harness, createRegistry } from "@earendil-works/pi-durable";
import type { Extension, Registry, ToolRegistration } from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "@earendil-works/pi-durable/storage/sqlite/node";
import { getDataDir } from "../paths";
import { createAgentModels, refreshAgentModels } from "../agent";
import { subagentsExtension } from "./durable-subagent";

const context = BACKGROUND_CONTEXT;

let current:
  | {
      harness: Harness;
      registry: Registry;
      models: ReturnType<typeof createAgentModels>["models"];
      storagePath: string;
    }
  | undefined;

/** durable storage 文件路径（测试经 YANZHITI_DATA_DIR 自动隔离）。 */
export function durableStoragePath(): string {
  return join(getDataDir(), "durable", "agent.sqlite");
}

/** 额外的扩展（工具集在调用方拼装后经此注入）。 */
export function installDurableExtension(extension: Extension<ToolRegistration>): void {
  if (current) current.registry.install(extension);
}

/**
 * 取（或惰性打开）durable Harness 单例。
 * models 用 createAgentModels() 的实例：后续模型切换调 refreshDurableModels()。
 */
export async function getDurableHarness(): Promise<Harness> {
  if (current) return current.harness;
  const storagePath = durableStoragePath();
  mkdirSync(join(storagePath, ".."), { recursive: true });
  const storage = await openNodeSqliteStorage(storagePath);
  const registry = createRegistry();
  registry.install(subagentsExtension);
  const { models } = createAgentModels();
  const harness = await Harness.open(storage, { models, registry }, context);
  harness.resume();
  current = { harness, registry, models, storagePath };
  return harness;
}

/** 模型 / 服务端设置变化后热刷新（换 provider 不换 Harness）。 */
export function refreshDurableModels(): void {
  if (current) refreshAgentModels(current.models);
}

/** 取根对话（首次调用按传入的 agent 选项创建）。 */
export async function getDurableRoot(agent?: Parameters<Harness["root"]>[1]) {
  const harness = await getDurableHarness();
  return harness.root(context, agent);
}

/** 关闭（应用退出时调用）。 */
export async function closeDurableHarness(): Promise<void> {
  if (!current) return;
  const { harness } = current;
  current = undefined;
  await harness.close(context);
}

/** 测试辅助：直接注入一个已构造的 harness（绕过 dataDir 单例）。 */
export function setDurableHarnessForTest(
  harness: Harness,
  registry: Registry,
  models: ReturnType<typeof createAgentModels>["models"],
): void {
  current = { harness, registry, models, storagePath: "" };
}
