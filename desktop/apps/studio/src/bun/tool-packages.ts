import { createHash } from "crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync, renameSync, rmSync } from "fs";
import { join } from "path";
import { eq } from "drizzle-orm";
import { db } from "./db";
import { toolPackages, type ToolPackageRow } from "./db/schema";
import { getDataDir } from "./paths";
import { safeJoin, safeName } from "./path-safety";
import { logEvent } from "./app-log";
import { createSkill } from "./skills/evolution";
import { deleteSkills, listSkills } from "./skills";
import { getCentralRepoDir } from "./skills/central-repo";
import { sanitizeSkillName } from "./skills/metadata";
import {
  deleteMcpServer,
  listMcpServers,
  setMcpServerEnabled,
  testMcpServer,
  upsertMcpServer,
  type McpServerConfig,
} from "./mcp";
import {
  logSandboxDegraded,
  resolveShell,
  sandboxMode,
  wrapShellCommand,
} from "./agent-sandbox";

/**
 * 自建 MCP 工具包（Creator Mode 的真实缺口）。
 *
 * 设计原则：**不新建插件运行时**。工具包最终就是一个普通的 MCP server 配置，
 * 落在 `mcp_servers` 表；自建元数据放在独立的 `tool_packages` 表（不改 mcp_servers 列，
 * 避免旧库 schema 兼容问题）。这样 Agent、插件页、网关、自动化四个消费端零改动消费。
 *
 * 安全边界：
 * - 工具包目录固定在数据目录 `tools/` 下，所有路径走 `safeJoin` + `safeName`；
 * - 生成内容有大小上限，防止把整个上下文倒进文件；
 * - **verify 不过不登记**（fail-closed），verify 在 agent-sandbox 内起进程（跟随用户沙箱模式），
 *   走现有 `testMcpServer` 的连接缓存与审计；
 * - 落盘走临时目录 + 一次 rename（任一文件失败不留半包、不卡重试）；
 * - 卸载走 `deleteToolPackage()` 唯一入口：server 行 + 工具包目录 + 自动生成的 skill 一次清掉，
 *   顺序是先停子进程再删目录；目录删不掉时不删登记，保留可重试状态而不是制造孤儿；
 * - skill.md 复用现有 `createSkill()`，注册在 generate 层完成（generate/import 共用一条路径），
 *   注册失败整体回滚，不重写注册/备份/审计逻辑。
 */

const TOOL_PACKAGE_ROOT = "tools";
const MANIFEST_FILE = "manifest.json";
const SERVER_FILE = "server.ts";
const SKILL_FILE = "SKILL.md";
const MAX_MANIFEST_CHARS = 16_000;
const MAX_SERVER_CHARS = 200_000;
const MAX_SKILL_CHARS = 16_000;

export type ToolPackageSource = "generated" | "imported";

export interface ToolManifest {
  id: string;
  name: string;
  version: string;
  description: string;
  /** stdio 工具的启动命令与参数；与 McpServerConfig 对齐。 */
  command: string;
  args: string[];
  env: Record<string, string>;
  /** 清单声明的工具名，仅用于展示与 verify 后的比对，不参与注入。 */
  tools: { name: string; description: string }[];
  /** 工具包运行需要的权限说明，仅作审计留痕。 */
  permissions: string[];
}

export interface GenerateToolPackageInput {
  id: string;
  manifest: ToolManifest;
  /** server.ts 正文。 */
  serverSource: string;
  /** 可选 skill.md 正文（含 frontmatter）。 */
  skillContent?: string;
  source?: ToolPackageSource;
}

export type ToolPackageResult =
  | { ok: true; id: string; dir: string; manifestHash: string; skillCreated: boolean }
  | { ok: false; reason: string };

function toolsRoot(): string {
  return getDataDir(TOOL_PACKAGE_ROOT);
}

/** 工具包目录，非法 id 或越界返回 null。 */
export function toolPackageDir(id: string): string | null {
  const safe = safeName(id);
  if (!safe || !/^[a-zA-Z0-9][a-zA-Z0-9_-]*$/.test(safe)) return null;
  return safeJoin(toolsRoot(), safe);
}

/**
 * manifest 序列化 + hash 的唯一入口（generate 与 register 必须共用）。
 * 旧版两处各写各的：generate 用 pretty JSON、register 用 compact JSON，
 * 同一包得到两个 hash，导致 hash 无法用于回滚/比对。
 */
export function manifestJson(manifest: ToolManifest): string {
  return JSON.stringify(manifest, null, 2);
}

export function manifestHashOf(manifest: ToolManifest): string {
  return createHash("sha256").update(manifestJson(manifest), "utf8").digest("hex");
}

function validateManifest(manifest: ToolManifest): string | null {
  if (!manifest || typeof manifest !== "object") return "manifest 缺失";
  if (!/^[a-zA-Z0-9][a-zA-Z0-9_-]*$/.test(manifest.id ?? "")) return "manifest.id 不合法";
  if (typeof manifest.name !== "string" || !manifest.name.trim()) return "manifest.name 为空";
  if (typeof manifest.command !== "string" || !manifest.command.trim())
    return "manifest.command 为空";
  if (!Array.isArray(manifest.args) || manifest.args.some((a) => typeof a !== "string"))
    return "manifest.args 必须是字符串数组";
  if (!Array.isArray(manifest.tools)) return "manifest.tools 必须是数组";
  // env 来自导入包，可能缺字段或值不是字符串；不校验会在 spawn 阶段才炸。
  if (manifest.env !== undefined) {
    if (!manifest.env || typeof manifest.env !== "object" || Array.isArray(manifest.env))
      return "manifest.env 必须是对象";
    if (Object.values(manifest.env).some((v) => typeof v !== "string"))
      return "manifest.env 的值必须是字符串";
  }
  if (manifest.permissions !== undefined && !Array.isArray(manifest.permissions))
    return "manifest.permissions 必须是数组";
  return null;
}

/** 把 `{dir}` 占位符替换成工具包目录（command / args / env 都支持）。 */
function resolveDirTokens(text: string, dir: string): string {
  return text.split("{dir}").join(dir);
}

/**
 * env 也要替换：manifest 注释与文档都承诺 `{dir}` 全字段支持，但旧实现只处理
 * command/args，`env: { TOOL_HOME: "{dir}" }` 会原样写进 mcp_servers，工具启动后
 * 拿到的是一个字面量 `{dir}` 路径。verify 与 register 必须共用这一处。
 */
function resolveEnvTokens(env: Record<string, string> | undefined, dir: string): Record<string, string> {
  if (!env) return {};
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(env)) out[k] = resolveDirTokens(v, dir);
  return out;
}

/** 回滚删除：失败只记录，不让清理异常盖掉原始错误（Windows 上刚起过进程的目录可能 EBUSY）。 */
function removeDirQuietly(dir: string, id: string, phase: string): void {
  try {
    rmSync(dir, { recursive: true, force: true });
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.tool_package.rollback_failed",
      message: `工具包 ${id} ${phase}回滚失败，目录残留需手动清理：${dir}`,
      detail: { id, phase, error: e instanceof Error ? e.message : String(e) },
    });
  }
}

function parseManifestFile(dir: string): ToolManifest | null {
  const file = join(dir, MANIFEST_FILE);
  if (!existsSync(file)) return null;
  try {
    const parsed = JSON.parse(readFileSync(file, "utf8")) as ToolManifest;
    return validateManifest(parsed) ? null : parsed;
  } catch {
    return null;
  }
}

/** 写工具包到数据目录。目录已存在时拒绝覆盖（与 createSkill 的语义一致）。 */
export function generateToolPackage(input: GenerateToolPackageInput): ToolPackageResult {
  const badManifest = validateManifest(input.manifest);
  if (badManifest) return { ok: false, reason: badManifest };
  if (input.manifest.id !== input.id)
    return { ok: false, reason: "manifest.id 与 id 不一致" };
  if (typeof input.serverSource !== "string" || !input.serverSource.trim())
    return { ok: false, reason: "serverSource 为空" };
  if (input.serverSource.length > MAX_SERVER_CHARS)
    return { ok: false, reason: `serverSource 超过 ${MAX_SERVER_CHARS} 字符上限` };
  if (input.skillContent && input.skillContent.length > MAX_SKILL_CHARS)
    return { ok: false, reason: `skillContent 超过 ${MAX_SKILL_CHARS} 字符上限` };

  const dir = toolPackageDir(input.id);
  if (!dir) return { ok: false, reason: `工具包 id 不合法：${input.id}` };
  if (existsSync(join(dir, MANIFEST_FILE)))
    return { ok: false, reason: `工具包 ${input.id} 已存在（不覆盖，请换 id）` };
  // 只认 manifest 判断"已存在"是不够的：旧版非原子写可能留下无 manifest 的半包目录，
  // 此时 rename 会失败（目标非空），用户只会看到一条底层 EPERM，不知道该怎么办。
  if (existsSync(dir))
    return {
      ok: false,
      reason: `目标目录已存在但缺少 ${MANIFEST_FILE}（可能是历史半包）：${dir}。请先删除该目录再重试`,
    };

  const manifestText = manifestJson(input.manifest);
  if (manifestText.length > MAX_MANIFEST_CHARS)
    return { ok: false, reason: `manifest 超过 ${MAX_MANIFEST_CHARS} 字符上限` };

  // 原子落盘（方案 §4.3）：先写临时目录，全部文件就位后一次 rename。
  // 任一文件写失败只删临时目录，目标目录绝不会出现"只有 manifest 没有 server"的半包；
  // 旧版顺序 writeFileSync 会留下半包，且下次 generate 因"目录已存在"永久卡死。
  const staging = join(toolsRoot(), `.staging-${input.id}-${process.pid}-${Date.now()}`);
  const fail = (e: unknown, phase: string): ToolPackageResult => {
    try {
      rmSync(staging, { recursive: true, force: true });
    } catch {
      // 清理失败也要如实记录，但不掩盖原始错误
    }
    logEvent({
      level: "error",
      source: "agent",
      event: "agent.tool_package.generate_failed",
      message: `工具包 ${input.id} ${phase}失败`,
      detail: { error: e instanceof Error ? e.message : String(e), phase },
    });
    return { ok: false, reason: e instanceof Error ? e.message : String(e) };
  };
  try {
    mkdirSync(staging, { recursive: true });
    writeFileSync(join(staging, MANIFEST_FILE), manifestText, "utf8");
    writeFileSync(join(staging, SERVER_FILE), input.serverSource, "utf8");
    if (input.skillContent) writeFileSync(join(staging, SKILL_FILE), input.skillContent, "utf8");
    renameSync(staging, dir);
  } catch (e) {
    return fail(e, "写盘");
  }

  // skill 注册下沉到这里：generate 与 import 走同一条路径，避免"只在 generate 工具里接了"的遗漏。
  // 注册失败视为整体失败并回滚已落盘目录——否则半包会卡住重试（同原子落盘的理由）。
  if (input.skillContent) {
    try {
      const skill = createToolPackageSkill(input.id, input.skillContent, {
        description: input.manifest.description,
        reason: `随自建工具包 ${input.id} 生成（source=${input.source ?? "generated"}）`,
      });
      if (!skill.ok) {
        removeDirQuietly(dir, input.id, "skill 注册失败");
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.tool_package.skill_register_failed",
          message: `工具包 ${input.id} 的 SKILL.md 注册失败，已回滚工具包`,
          detail: { id: input.id, reason: skill.reason },
        });
        return { ok: false, reason: `SKILL.md 注册失败：${skill.reason}` };
      }
    } catch (e) {
      removeDirQuietly(dir, input.id, "skill 注册异常");
      return fail(e, "skill 注册");
    }
  }

  const manifestHash = manifestHashOf(input.manifest);
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.tool_package.generated",
    message: `工具包 ${input.id} 已生成`,
    detail: { id: input.id, manifestHash, hasSkill: Boolean(input.skillContent) },
  });
  return { ok: true, id: input.id, dir, manifestHash, skillCreated: Boolean(input.skillContent) };
}

/**
 * 把工具包的 stdio 启动命令按当前沙箱设置包一层（方案 §5 门禁）。
 *
 * 与 Agent 的 bash 工具走同一个 `wrapShellCommand`：模式 off 时原样返回，
 * 平台不支持时由它给出 degradedReason（如实记录，不假装沙箱生效）。
 * 与 bash 的差别只在入参形态：这里是把 manifest 的 argv 拼成命令字符串，
 * 再由包装器还原成 argv，MCP 客户端侧无需改动。
 */
function sandboxVerifyConfig(
  cfg: McpServerConfig,
  dir: string,
): { cfg: McpServerConfig; cleanup?: () => void; backend: string; mode: string; degradedReason?: string } {
  const mode = sandboxMode();
  if (mode === "off" || cfg.type !== "stdio") {
    return { cfg, backend: "none", mode };
  }
  // argv → 命令字符串：按平台正确转义，避免路径/参数含空格被 shell 拆开。
  const platform = process.platform;
  const quote = (s: string): string =>
    platform === "win32" ? `"${s.replace(/"/g, '""')}"` : `'${s.replace(/'/g, "'\\''")}'`;
  // command 也必须加引号：可执行文件路径常含空格（Windows 的 "C:\Program Files\..."、
  // nvm 下的 node 路径），不加会被 shell 拆成两段，verify 直接失败。
  const command = [cfg.command, ...cfg.args].map(quote).join(" ");
  const wrapped = wrapShellCommand(command, {
    workspace: dir,
    shell: resolveShell().shell,
    authorizedFolders: [dir],
  });
  if (wrapped.degradedReason) logSandboxDegraded(wrapped.degradedReason);
  // wrapShellCommand 保证 cmd 非空（off/降级时也返回 shell 命令）；仍做兜底防契约漂移。
  const [wrappedCommand, ...wrappedArgs] = wrapped.cmd;
  if (!wrappedCommand) {
    return { cfg, backend: "none", mode, degradedReason: "沙箱包装返回空命令，已回退未沙箱执行" };
  }
  return {
    cfg: {
      ...cfg,
      command: wrappedCommand,
      args: wrappedArgs,
      env: { ...(wrapped.env ?? cfg.env) },
    },
    cleanup: wrapped.cleanup,
    backend: wrapped.backend,
    mode: wrapped.mode,
    degradedReason: wrapped.degradedReason,
  };
}

/**
 * 验证工具包：复用现有 `testMcpServer` 起进程 + `tools/list`。
 * 只验证、不登记 —— 失败时调用方不得继续 register。
 *
 * 方案 §5 门禁：验证进程跑在 agent-sandbox 内（跟随用户的沙箱模式设置）。
 */
export async function verifyToolPackage(
  id: string,
): Promise<
  | { ok: true; tools: string[]; manifestHash: string }
  | { ok: false; reason: string }
> {
  const dir = toolPackageDir(id);
  if (!dir) return { ok: false, reason: `工具包 id 不合法：${id}` };
  const manifest = parseManifestFile(dir);
  if (!manifest) return { ok: false, reason: `工具包 ${id} 的 manifest 缺失或非法` };
  if (!existsSync(join(dir, SERVER_FILE)))
    return { ok: false, reason: `工具包 ${id} 缺少 ${SERVER_FILE}` };

  const cfg: McpServerConfig = {
    name: `tool_${manifest.id}`,
    type: "stdio",
    command: resolveDirTokens(manifest.command, dir),
    args: manifest.args.map((a) => resolveDirTokens(a, dir)),
    url: "",
    headers: {},
    env: resolveEnvTokens(manifest.env, dir),
    enabled: true,
  };
  const wrapped = sandboxVerifyConfig(cfg, dir);
  let result;
  try {
    result = await testMcpServer(wrapped.cfg);
  } finally {
    // Windows ACL 沙箱结束后要恢复目录权限，异常路径也不能漏。
    wrapped.cleanup?.();
  }
  if (!result.ok) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.tool_package.verify_failed",
      message: `工具包 ${id} 验证失败，未登记`,
      detail: { id, error: result.error, sandbox: wrapped.backend, sandboxMode: wrapped.mode },
    });
    return { ok: false, reason: result.error ?? "连接失败" };
  }
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.tool_package.verified",
    message: `工具包 ${id} 验证通过（${result.tools.length} 个工具）`,
    detail: {
      id,
      tools: result.tools.map((t) => t.name),
      sandbox: wrapped.backend,
      sandboxMode: wrapped.mode,
      degradedReason: wrapped.degradedReason,
    },
  });

  // manifest 声明的工具必须真的存在：manifest.tools 的注释写着"用于 verify 后的比对"，
  // 但旧实现只把它当展示字段，声明与实际不符（生成的 server 少实现了工具）也能登记。
  const actual = result.tools.map((t) => t.name);
  const declared = (manifest.tools ?? []).map((t) => t.name).filter(Boolean);
  const missing = declared.filter((n) => !actual.includes(n));
  if (missing.length > 0) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.tool_package.verify_failed",
      message: `工具包 ${id} 声明的工具未由服务器暴露：${missing.join(", ")}`,
      detail: { id, declared, actual },
    });
    return {
      ok: false,
      reason: `manifest 声明了但服务器未暴露：${missing.join(", ")}（实际：${actual.join(", ") || "无"}）`,
    };
  }

  return { ok: true, tools: actual, manifestHash: manifestHashOf(manifest) };
}

/**
 * 登记工具包：写入现有 mcp_servers 表（带来源标记），默认 disabled。
 * 调用方必须已 verify 通过；这里再次检查 manifest 存在，双保险。
 *
 * 重复登记复用同一 MCP server 行：旧实现每次 insert 新行、把旧行留成孤儿
 * （插件页出现两条同名工具，旧行还失去自建标记）。
 * `expectedHash` 是 verify 时记下的 hash，用来保证"验证过的内容"和"登记的内容"是同一份。
 */
export function registerToolPackage(
  id: string,
  opts: { source?: ToolPackageSource; enable?: boolean; expectedHash?: string } = {},
): ToolPackageResult {
  const dir = toolPackageDir(id);
  if (!dir) return { ok: false, reason: `工具包 id 不合法：${id}` };
  const manifest = parseManifestFile(dir);
  if (!manifest) return { ok: false, reason: `工具包 ${id} 的 manifest 缺失或非法` };

  const manifestHash = manifestHashOf(manifest);
  if (opts.expectedHash && opts.expectedHash !== manifestHash) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.tool_package.verify_stale",
      message: `工具包 ${id} 的 manifest 在验证后被修改，拒绝登记`,
      detail: { id, verifiedHash: opts.expectedHash, currentHash: manifestHash },
    });
    return {
      ok: false,
      reason: `工具包 ${id} 的 manifest 在 verify 之后被修改（hash 不符），请重新 verify_tool_package`,
    };
  }

  const existing = db.select().from(toolPackages).where(eq(toolPackages.packageId, id)).get();
  const existingServer = existing
    ? listMcpServers().find((s) => s.id === existing.serverId)
    : undefined;

  const cfg: McpServerConfig = {
    name: `tool_${id}`,
    type: "stdio",
    command: resolveDirTokens(manifest.command, dir),
    args: manifest.args.map((a) => resolveDirTokens(a, dir)),
    url: "",
    headers: {},
    env: resolveEnvTokens(manifest.env, dir),
    ...(existingServer ? { id: existingServer.id } : {}),
    // 未显式要求启用时保持原有启用状态：重登记不该把已启用的工具悄悄关掉。
    enabled: opts.enable === true ? true : (existingServer?.enabled ?? false),
  };
  const saved = upsertMcpServer(cfg);
  db.insert(toolPackages)
    .values({
      packageId: id,
      serverId: saved.id!,
      source: opts.source ?? "generated",
      manifestHash,
      exposedViaGateway: 0,
    })
    .onConflictDoUpdate({
      target: toolPackages.packageId,
      set: {
        serverId: saved.id!,
        source: opts.source ?? "generated",
        manifestHash,
        updatedAt: Date.now(),
      },
    })
    .run();
  if (opts.enable) setMcpServerEnabled(saved.id!, true);

  logEvent({
    level: "info",
    source: "agent",
    event: "agent.tool_package.registered",
    message: `工具包 ${id} 已登记（默认未启用）`,
    detail: { id, serverId: saved.id, manifestHash, enabled: Boolean(opts.enable) },
  });
  return { ok: true, id, dir, manifestHash, skillCreated: false };
}

/** 列出所有自建工具包元数据。 */
export function listToolPackages(): ToolPackageRow[] {
  return db.select().from(toolPackages).all();
}

/**
 * 工具包 + 它对应的 MCP server 运行态（enabled / 行是否还在）。
 *
 * 自建元数据与 server 行分居两张表，消费端（Agent 自省、UI）都需要"能不能用"的结论，
 * 所以在这里做唯一一次联表，而不是让各消费端各自猜。
 */
export interface ToolPackageSummary extends ToolPackageRow {
  enabled: boolean;
  /** true = 元数据指向的 server 行已不存在（例如设备库被替换/还原）。 */
  serverMissing: boolean;
}

export function listToolPackageSummaries(): ToolPackageSummary[] {
  const servers = new Map(listMcpServers().map((s) => [s.id, s]));
  return listToolPackages().map((row) => {
    const server = servers.get(row.serverId);
    return { ...row, enabled: Boolean(server?.enabled), serverMissing: !server };
  });
}

/** 按 MCP server id 查工具包元数据。 */
export function toolPackageByServerId(serverId: number): ToolPackageRow | undefined {
  return db.select().from(toolPackages).where(eq(toolPackages.serverId, serverId)).get();
}

/** 逐个审批网关暴露：默认 false，只有显式调用才打开。 */
export function setGatewayExposure(serverId: number, exposed: boolean): boolean {
  const row = toolPackageByServerId(serverId);
  if (!row) return false;
  db.update(toolPackages)
    .set({ exposedViaGateway: exposed ? 1 : 0, updatedAt: Date.now() })
    .where(eq(toolPackages.packageId, row.packageId))
    .run();
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.tool_package.gateway_exposure",
    message: `工具包 ${row.packageId} 网关暴露设为 ${exposed}`,
    detail: { serverId, exposed },
  });
  return true;
}

/** 生成工具包时同步产出 skill.md，复用现有 createSkill（含校验/注册/热更新）。 */
export function createToolPackageSkill(
  id: string,
  skillContent: string,
  opts?: { description?: string; reason?: string },
): { ok: boolean; reason?: string } {
  const result = createSkill(`tool-${id}`, skillContent, opts);
  return result.ok ? { ok: true } : { ok: false, reason: result.reason };
}

/**
 * 自建包自动生成的技能 id（与 createSkill 的净化链路完全一致）。
 * createSkill 内部是 safeName → sanitizeSkillName（转 kebab-case、截 80 字符），
 * 技能目录与 DB 行都用净化后的名字，卸载时必须用同一套算法，否则删不中。
 */
export function toolPackageSkillId(id: string): string | null {
  const raw = safeName(`tool-${id}`);
  if (!raw) return null;
  return sanitizeSkillName(raw) || null;
}

const REMOVE_RETRIES = 6;
const REMOVE_DELAY_MS = 150;

/**
 * 删目录并重试：Windows 上刚退出的子进程会短暂占住目录（EBUSY/EPERM），
 * 一次 rmSync 失败就放弃会留下"文件还在、条目没了"的残留。
 */
async function removeDirWithRetry(dir: string): Promise<{ ok: boolean; error?: string }> {
  let last: unknown;
  for (let attempt = 0; attempt < REMOVE_RETRIES; attempt++) {
    try {
      if (!existsSync(dir)) return { ok: true };
      rmSync(dir, { recursive: true, force: true });
      if (!existsSync(dir)) return { ok: true };
    } catch (e) {
      last = e;
    }
    await new Promise((resolve) => setTimeout(resolve, REMOVE_DELAY_MS));
  }
  return { ok: false, error: last instanceof Error ? last.message : String(last) };
}

export interface ToolPackageUninstallResult {
  ok: boolean;
  reason?: string;
  removed: { server: boolean; dir: boolean; skill: boolean };
  /** 已卸载但仍有残留（或部分清理失败）时如实列出，不假装干净。 */
  warnings: string[];
}

/**
 * 卸载自建工具包：**唯一入口**，一次清掉三样东西。
 *
 * 1. MCP server 行（含打开的子进程/连接）
 * 2. `<数据目录>/tools/<id>` 工具包目录
 * 3. 自动生成的 `tool-<id>` 技能（目录 + DB 行）
 *
 * 顺序有意为之：先停用（关子进程）再删目录，否则 Windows 会占住文件；
 * 目录删不掉时**不删 server 行**，保留"可重试"的状态，而不是制造孤儿。
 */
export async function deleteToolPackage(packageId: string): Promise<ToolPackageUninstallResult> {
  const removed = { server: false, dir: false, skill: false };
  const warnings: string[] = [];
  const dir = toolPackageDir(packageId);
  if (!dir) return { ok: false, reason: `工具包 id 不合法：${packageId}`, removed, warnings };

  const meta = db.select().from(toolPackages).where(eq(toolPackages.packageId, packageId)).get();

  // 待删的 server 行：元数据指向的那条，外加"按命名约定认出来"的孤儿行
  // （元数据可能因设备库被替换而丢失，但 server 行还在，不认出来就会留下一条指向空目录的条目）。
  const serverIds = new Set<number>();
  if (meta) serverIds.add(meta.serverId);
  for (const server of listMcpServers()) {
    if (server.id && server.name === `tool_${packageId}`) serverIds.add(server.id);
  }

  // 1) 停用：invalidateConnection 会关掉子进程，目录才删得掉。
  for (const serverId of serverIds) {
    try {
      setMcpServerEnabled(serverId, false);
    } catch (e) {
      warnings.push(`停用 MCP server ${serverId} 失败：${e instanceof Error ? e.message : String(e)}`);
    }
  }

  // 2) 工具包目录。失败就返回可重试状态（元数据/技能都不动）。
  if (existsSync(dir)) {
    const result = await removeDirWithRetry(dir);
    if (!result.ok) {
      logEvent({
        level: "error",
        source: "agent",
        event: "agent.tool_package.uninstall_failed",
        message: `工具包 ${packageId} 目录删除失败，已停止该工具但保留登记以便重试`,
        detail: { id: packageId, dir, error: result.error },
      });
      return {
        ok: false,
        reason: `工具包目录仍被占用，未能删除：${dir}（${result.error ?? "未知"}）。已停止该工具，请稍后重试卸载。`,
        removed,
        warnings,
      };
    }
    // removed 表示"本次真正删掉了什么"，而不是"最终它不存在"。
    // 否则重复卸载会谎报删了目录，调用方（Agent 文案 / UI / 日志）都会误判。
    removed.dir = true;
  }

  // 3) 自动生成的技能：目录 + DB 行一起删，否则技能库会继续描述一个不存在的工具。
  //    先判断是否真的存在，避免重复卸载时谎报删过技能。
  const skillId = toolPackageSkillId(packageId);
  if (skillId) {
    const skillDir = join(getCentralRepoDir(), skillId);
    const hadSkill = existsSync(skillDir) || listSkills().some((s) => s.id === skillId);
    if (hadSkill) {
      const skillResult = deleteSkills([skillId]);
      if (skillResult.ok) {
        removed.skill = true;
      } else {
        warnings.push(`技能 ${skillId} 未完全删除：${skillResult.errors.join("; ")}`);
      }
    }
  }

  // 4) server 行 + 元数据（deleteMcpServer 内部同步清 tool_packages 并断开连接）。
  for (const serverId of serverIds) {
    deleteMcpServer(serverId);
    removed.server = true;
  }
  // 兜底再删一次元数据：卸载的契约是"不留残留"，不能把正确性完全外包给被调方
  // （deleteMcpServer 是通用路径，未来改动可能不再管自建元数据）。重复删除无害。
  db.delete(toolPackages).where(eq(toolPackages.packageId, packageId)).run();

  logEvent({
    level: "info",
    source: "agent",
    event: "agent.tool_package.uninstalled",
    message: `工具包 ${packageId} 已卸载`,
    detail: { id: packageId, removed, warnings },
  });
  return { ok: true, removed, warnings };
}

/** 导出工具包为可迁移的 JSON（manifest + server 源码 + 可选 skill）。 */
export function exportToolPackage(id: string): { ok: true; json: string } | { ok: false; reason: string } {
  const dir = toolPackageDir(id);
  if (!dir) return { ok: false, reason: `工具包 id 不合法：${id}` };
  const manifest = parseManifestFile(dir);
  if (!manifest) return { ok: false, reason: `工具包 ${id} 的 manifest 缺失或非法` };
  const serverFile = join(dir, SERVER_FILE);
  const skillFile = join(dir, SKILL_FILE);
  try {
    return {
      ok: true,
      json: JSON.stringify(
        {
          format: "yanzhiti-tool-package",
          version: 1,
          manifest,
          serverSource: readFileSync(serverFile, "utf8"),
          skillContent: existsSync(skillFile) ? readFileSync(skillFile, "utf8") : undefined,
        },
        null,
        2,
      ),
    };
  } catch (e) {
    return { ok: false, reason: e instanceof Error ? e.message : String(e) };
  }
}

/** 从导出的 JSON 导入工具包（落为新目录，仍需 verify + register）。 */
export function importToolPackage(json: string): ToolPackageResult {
  let parsed: {
    format?: string;
    version?: number;
    manifest?: ToolManifest;
    serverSource?: string;
    skillContent?: string;
  };
  try {
    parsed = JSON.parse(json);
  } catch {
    return { ok: false, reason: "不是合法 JSON" };
  }
  if (parsed.format !== "yanzhiti-tool-package" || parsed.version !== 1) {
    return { ok: false, reason: "不支持的工具包格式" };
  }
  if (!parsed.manifest) return { ok: false, reason: "缺少 manifest" };
  return generateToolPackage({
    id: parsed.manifest.id,
    manifest: parsed.manifest,
    serverSource: parsed.serverSource ?? "",
    skillContent: parsed.skillContent,
    source: "imported",
  });
}

/** 工具包目录里实际有的文件（供 UI 展示，不含绝对路径）。 */
