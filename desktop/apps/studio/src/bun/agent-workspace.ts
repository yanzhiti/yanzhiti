/**
 * Agent 工作区解析（从 agent.ts 平移出来的纯解析层）。
 *
 * 独立成模块的原因：chat 路径（chat.ts）的记忆召回也要用**同一个**工作区解析结果做
 * 记忆 scope 隔离（记忆丢失审计 P0-1），但 agent.ts 反向 import chat.ts，chat.ts 再
 * import agent.ts 会成环。把「算出工作区路径」这段无依赖逻辑放在两边都能安全引用的
 * 小模块里，是唯一让 chat / agent 两条路径拿到同一个 scope 字符串的办法 ——
 * scope 字符串不一致时，项目级记忆会在两条路径间互相泄漏。
 *
 * ⚠️ 只做解析与必要的目录确保；不要在这里 import agent.ts / chat.ts（会成环）。
 */

import { existsSync, mkdirSync, renameSync } from "fs";
import os from "os";
import path from "path";
import { eq } from "drizzle-orm";
import { db } from "./db";
import { conversations } from "./db/schema";
import { getSetting } from "./db/settings";

/**
 * YANZHITI DESK 在用户主目录下的隐藏根目录。
 *
 * 特意用带产品后缀的 `.yanzhiti-desk`，而不是看起来更"干净"的 `.yanzhiti`：
 * `~/.yanzhiti` 是**另一个**衍智体应用（不是本项目）的数据目录，实测开发机上已存在且仍在
 * 写入（`yanzhiti.log` / `衍智体.log` / `token_usage.json` / 钉钉·飞书·matrix 状态等）。
 * 用它当根目录有两个后果：一是往别人家的目录里塞文件，二是会让下面的迁移逻辑把
 * "新目录已存在"判成真，于是旧工作区不搬、用户以为文件丢了。
 */
export const WORKSPACE_ROOT_DIR = ".yanzhiti-desk";
/** 默认工作区：~/.yanzhiti-desk/workspace */
export const DEFAULT_WORKSPACE_NAME = "workspace";
/**
 * 改名前用的历史根目录（产品曾叫 LlamaDesk）。
 *
 * 这个目录里放的是用户 Agent 的工作文件，**必须带迁移**：只改常量不搬目录，用户升级后
 * 打开 Agent 会发现自己的文件"全没了"（其实还躺在旧目录里），这种"看起来像数据丢失"
 * 的改动比留一个旧名字糟糕得多。
 *
 * ⚠️ 这个字面量**不是**要改掉的旧品牌名，而是"用户磁盘上真实存在的那个目录名"：
 * 历史上有一次全仓品牌批量改名把它一起改成了 `.yanzhiti-desk`，结果 legacy === current，
 * `resolveWorkspaceRoot` 里的 `existsSync(current)` 恒为真，整个迁移变成死代码 ——
 * 老用户的 `~/.llamadesk` 再也不会被搬走，界面上看起来就是"工作文件全丢了"。
 * 所以它被特意导出，配了一条"不许和新目录同名"的测试（`agent-workspace-root.test.ts`）
 * 守着，任何改名脚本都不该碰这一行。
 */
export const LEGACY_ROOT_DIR = ".llamadesk";

/**
 * 把历史根目录搬到新名字下，返回当前应当使用的根目录。
 *
 * 只在「新目录还不存在」且「旧目录存在」时动手：
 *   - 两个都在 → 用新的，旧的原地不动（不合并、不删除，用户自己决定怎么处理）；
 *   - 迁移失败（跨卷 / 目录被占用 / 无权限）→ **退回用旧目录**，而不是新建一个空目录。
 *     rename 在同卷上是原子的，正常情况下不会出现"文件搬一半"的中间态。
 */
export function resolveWorkspaceRoot(home: string): string {
  const current = path.join(home, WORKSPACE_ROOT_DIR);
  const legacy = path.join(home, LEGACY_ROOT_DIR);
  if (existsSync(current) || !existsSync(legacy)) return current;
  try {
    renameSync(legacy, current);
    return current;
  } catch {
    return legacy;
  }
}

/**
 * 确保默认工作区存在：~/.yanzhiti/workspace。
 * 用当前用户权限创建（mkdir 继承进程 umask），失败时回落到用户主目录。
 */
function ensureDefaultWorkspace(): string {
  const home = os.homedir();
  try {
    const root = resolveWorkspaceRoot(home);
    const workspace = path.join(root, DEFAULT_WORKSPACE_NAME);
    if (!existsSync(root)) mkdirSync(root, { recursive: true });
    if (!existsSync(workspace)) mkdirSync(workspace, { recursive: true });
    return workspace;
  } catch {
    return home;
  }
}

/** 确保给定目录存在（工作区可能被用户删掉了）。 */
function ensureDir(target: string): string {
  const resolved = path.resolve(target);
  if (!existsSync(resolved)) {
    try {
      mkdirSync(resolved, { recursive: true });
    } catch {
      // 创建失败时仍然返回该路径，让工具层给出明确的写入错误。
    }
  }
  return resolved;
}

/**
 * 当前生效的工作区：
 * 1. 设置里指定的目录（AGENT_WORKSPACE）—— 用户在界面上自己选的，目录不存在时自动创建；
 * 2. 否则用默认工作区 ~/.yanzhiti-desk/workspace。
 */
export function getAgentWorkspace(): string {
  const configured = getSetting("AGENT_WORKSPACE").trim();
  if (configured) {
    const resolved = path.resolve(configured);
    if (!existsSync(resolved)) {
      try {
        mkdirSync(resolved, { recursive: true });
      } catch {
        // 创建失败时仍然返回该路径，让工具层给出明确的写入错误。
      }
    }
    return resolved;
  }
  return ensureDefaultWorkspace();
}

/**
 * 会话的工作区：会话自己指定过就用它（同一份会话列表可以横跨多个项目），
 * 否则回落到全局设置 / 默认工作区。
 */
export function workspaceForConversation(conversationId: number): string {
  try {
    const row = db
      .select({ workspace: conversations.workspace })
      .from(conversations)
      .where(eq(conversations.id, conversationId))
      .get();
    if (row?.workspace?.trim()) return ensureDir(row.workspace);
  } catch {
    // 表缺少列（旧库）时回落
  }
  return getAgentWorkspace();
}
