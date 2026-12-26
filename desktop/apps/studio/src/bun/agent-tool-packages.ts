/**
 * Agent 工具：自建 MCP 工具包（Creator Mode 缺口）。
 *
 * 五个工具，全部在现有 agent 模式内注册（不新增 AgentMode）：
 * - list_tool_packages  列出已登记的自建工具包（只读）
 * - generate_tool_package 写工具包到数据目录（gate：generate_tool_package）
 * - verify_tool_package   起进程 + tools/list（gate：verify_tool_package）
 * - register_tool_package 登记为 MCP server，默认不启用（gate：register_tool_package）
 * - export_tool_package   导出为可迁移 JSON（gate：export_tool_package）
 * - delete_tool_package   卸载：server 行 + 目录 + 自动生成的技能（gate：delete_tool_package）
 *
 * 设计上严格 fail-closed：register 只认已经 verify 通过的 id（进程内记录 hash），
 * 不承认"生成即登记"。skill.md 由 generate 阶段直接复用 createSkill() 产出。
 */
import { Type } from "typebox";
import {
  errorResult,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";
import {
  exportToolPackage,
  generateToolPackage,
  listToolPackageSummaries,
  registerToolPackage,
  verifyToolPackage,
  deleteToolPackage,
  type ToolManifest,
} from "./tool-packages";
import { logEvent } from "./app-log";

/** verify 通过的 id → manifest hash。只在本进程内有效；重启后需重新 verify。 */
const verified = new Map<string, string>();

function manifestFromParams(p: {
  id: string;
  name?: string;
  version?: string;
  description?: string;
  command: string;
  args?: string[];
  env?: Record<string, string>;
  tools?: { name: string; description: string }[];
  permissions?: string[];
}): ToolManifest {
  return {
    id: p.id,
    name: p.name ?? p.id,
    version: p.version ?? "1.0.0",
    description: p.description ?? "",
    command: p.command,
    args: p.args ?? ["{dir}/server.ts"],
    env: p.env ?? {},
    tools: p.tools ?? [],
    permissions: p.permissions ?? [],
  };
}

export function buildToolPackageTools(_ctx: ToolContext): BuiltTool[] {
  return [
    {
      name: "list_tool_packages",
      label: "List self-built tools",
      description:
        "List MCP tool packages created or imported in this workspace. " +
        "Each entry shows id, source, enabled state, and gateway exposure (off by default).",
      parameters: Type.Object({}),
      execute: async () => {
        const rows = listToolPackageSummaries();
        if (rows.length === 0) return textResult("还没有自建工具包。");
        const lines = rows.map((r) => {
          // enabled 在 mcp_servers 里，由数据层联表给出；工具描述承诺"显示 enabled"，
          // 旧输出没带，Agent 无法判断工具是否真的可用。
          const state = r.serverMissing
            ? "server 行缺失（需重新 register）"
            : r.enabled
              ? "已启用"
              : "未启用";
          return (
            `- ${r.packageId} [${r.source}] ${state} gateway=${r.exposedViaGateway === 1 ? "on" : "off"}` +
            ` serverId=${r.serverId} hash=${r.manifestHash.slice(0, 12)}`
          );
        });
        return textResult(`自建工具包（共 ${rows.length} 个）：\n\n${lines.join("\n")}`);
      },
    },
    {
      name: "generate_tool_package",
      label: "Generate tool package",
      description:
        "Generate a self-built MCP tool package into the app data directory. " +
        "Write manifest.json + server.ts (MCP stdio server), and optionally a SKILL.md " +
        "that is registered into the central skills repo immediately. " +
        "Generation does NOT enable anything — call verify_tool_package then register_tool_package next. " +
        "Use {dir} in args to refer to the package directory.",
      parameters: Type.Object({
        id: Type.String({ description: "Short id: letters/digits/hyphen/underscore, e.g. 'csv-summary'." }),
        name: Type.Optional(Type.String()),
        version: Type.Optional(Type.String()),
        description: Type.Optional(Type.String()),
        command: Type.String({ description: "stdio command, e.g. 'bun' or 'node'." }),
        args: Type.Optional(Type.Array(Type.String())),
        env: Type.Optional(Type.Record(Type.String(), Type.String())),
        tools: Type.Optional(
          Type.Array(
            Type.Object({ name: Type.String(), description: Type.Optional(Type.String()) }),
          ),
        ),
        permissions: Type.Optional(Type.Array(Type.String())),
        serverSource: Type.String({ description: "Full source of server.ts (MCP stdio server)." }),
        skillContent: Type.Optional(
          Type.String({ description: "Optional SKILL.md with YAML frontmatter; registered on generate." }),
        ),
      }),
      execute: async (
        _toolCallId,
        p: {
          id?: string;
          name?: string;
          version?: string;
          description?: string;
          command?: string;
          args?: string[];
          env?: Record<string, string>;
          tools?: { name: string; description?: string }[];
          permissions?: string[];
          serverSource?: string;
          skillContent?: string;
        },
      ) => {
        if (!p.id) return errorResult("generate_tool_package needs `id`.");
        if (!p.command) return errorResult("generate_tool_package needs `command`.");
        if (typeof p.serverSource !== "string" || !p.serverSource.trim())
          return errorResult("generate_tool_package needs non-empty `serverSource`.");
        const manifest = manifestFromParams({
          id: p.id,
          name: p.name,
          version: p.version,
          description: p.description,
          command: p.command,
          args: p.args,
          env: p.env,
          tools: (p.tools ?? []).map((t) => ({ name: t.name, description: t.description ?? "" })),
          permissions: p.permissions,
        });
        const result = generateToolPackage({
          id: p.id,
          manifest,
          serverSource: p.serverSource,
          skillContent: p.skillContent,
        });
        if (!result.ok) return errorResult(result.reason);
        verified.delete(p.id);
        // skill 注册已下沉到 generateToolPackage（generate/import 共用）：
        // 返回 ok 即代表包和 skill 都成功，失败已整体回滚；这里只如实转述结果。
        const skillLine = result.skillCreated ? " SKILL.md 已注册到中央技能库。" : "";
        return textResult(
          `工具包 ${p.id} 已生成（${result.dir}），manifest hash ${result.manifestHash.slice(0, 12)}。${skillLine}\n` +
            "下一步：verify_tool_package → register_tool_package（未验证不允许登记）。",
        );
      },
    },
    {
      name: "verify_tool_package",
      label: "Verify tool package",
      description:
        "Start the package's MCP server and run tools/list to verify it works. " +
        "Nothing is registered. Only a successful verify enables register_tool_package.",
      parameters: Type.Object({ id: Type.String() }),
      execute: async (_toolCallId, p: { id?: string }) => {
        if (!p.id) return errorResult("verify_tool_package needs `id`.");
        const result = await verifyToolPackage(p.id);
        if (!result.ok) {
          verified.delete(p.id);
          return errorResult(`验证失败（未登记）：${result.reason}`);
        }
        verified.set(p.id, result.manifestHash);
        return textResult(
          `工具包 ${p.id} 验证通过，工具：${result.tools.join(", ") || "(无)"}。可以 register_tool_package 了。`,
        );
      },
    },
    {
      name: "register_tool_package",
      label: "Register tool package",
      description:
        "Register a VERIFIED tool package as an MCP server. Requires a prior successful " +
        "verify_tool_package in this process. Registered packages are DISABLED by default; " +
        "enable them through the Plugins page. Gateway exposure is always OFF until explicitly approved.",
      parameters: Type.Object({
        id: Type.String(),
        enable: Type.Optional(Type.Boolean({ description: "Enable immediately (default false)." })),
      }),
      execute: async (_toolCallId, p: { id?: string; enable?: boolean }) => {
        if (!p.id) return errorResult("register_tool_package needs `id`.");
        const expectedHash = verified.get(p.id);
        if (!expectedHash) {
          return errorResult(
            `工具包 ${p.id} 尚未通过 verify_tool_package（或应用已重启），拒绝登记。`,
          );
        }
        // 传入 verify 时的 hash：manifest 在验证后被改过就拒绝，保证"验过的就是登记的"。
        const result = registerToolPackage(p.id, { enable: p.enable === true, expectedHash });
        if (!result.ok) return errorResult(result.reason);
        verified.delete(p.id);
        return textResult(
          `工具包 ${p.id} 已登记为 MCP server` +
            (p.enable === true ? "并已启用" : "（未显式启用；此前已启用的保持启用状态）") +
            "。网关暴露默认关闭，需在插件页逐个审批后打开。",
        );
      },
    },
    {
      name: "delete_tool_package",
      label: "Uninstall tool package",
      description:
        "Fully uninstall a self-built tool package: removes the MCP server entry, the package " +
        "directory on disk, and the auto-generated skill. Irreversible — export first if you " +
        "might want it back.",
      parameters: Type.Object({
        id: Type.String({ description: "Package id (same as used in generate_tool_package)." }),
      }),
      execute: async (_toolCallId, p: { id?: string }) => {
        if (!p.id) return errorResult("delete_tool_package needs `id`.");
        const result = await deleteToolPackage(p.id);
        // 进程内的 verify 记录必须一起清掉：包没了却还留着"已验证"，
        // 同名包重新生成后会被错误地当成已验过。
        verified.delete(p.id);
        if (!result.ok) return errorResult(result.reason ?? "卸载失败");
        const done = [
          result.removed.server ? "MCP server 条目" : null,
          result.removed.dir ? "工具包目录" : null,
          result.removed.skill ? "自动生成的技能" : null,
        ].filter(Boolean);
        const warn = result.warnings.length > 0 ? `\n注意：${result.warnings.join("；")}` : "";
        return textResult(
          `工具包 ${p.id} 已卸载（${done.join("、") || "无残留需要删除"}）。${warn}`,
        );
      },
    },
    {
      name: "export_tool_package",
      label: "Export tool package",
      description:
        "Export a self-built tool package as a portable JSON string (manifest + server source " +
        "+ optional skill). Import is available on the Plugins page.",
      parameters: Type.Object({ id: Type.String() }),
      execute: async (_toolCallId, p: { id?: string }) => {
        if (!p.id) return errorResult("export_tool_package needs `id`.");
        const result = exportToolPackage(p.id);
        if (!result.ok) return errorResult(result.reason);
        logEvent({
          level: "info",
          source: "agent",
          event: "agent.tool_package.exported",
          message: `工具包 ${p.id} 已导出`,
        });
        return textResult(result.json);
      },
    },
  ];
}
