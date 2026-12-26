import { canonicalCommand } from "./permissions";

export type DestructiveOpType =
  | "file_delete"
  | "dir_delete"
  | "workspace_change_discard"
  | "file_overwrite"
  | "file_clear"
  | "db_table_drop"
  | "db_data_delete"
  | "cross_drive_move"
  | "package_unlink"
  | "cache_clean"
  | "build_config_change"
  | "process_kill";

export type RiskLevel = "high" | "medium" | "low";

export interface DestructiveRecognitionResult {
  isDestructive: boolean;
  opType?: DestructiveOpType;
  riskLevel?: RiskLevel;
  affectedPaths: string[];
  affectedCount?: number;
  estimatedSizeBytes?: number;
  recoverable: boolean;
  scenarioIds: number[];
  intentClarification?: { userSaid: string; agentUnderstood: string; alternatives: string[] };
}

interface DestructiveCommandRule {
  pattern: RegExp;
  opType: DestructiveOpType;
  riskLevel: RiskLevel;
  scenarioIds: number[];
  platform?: "win32";
  extractPaths?: (match: RegExpMatchArray) => string[];
}

const DESTRUCTIVE_COMMAND_RULES: DestructiveCommandRule[] = [
  {
    pattern: /\brm\s+(-[a-z-]+\s+)*-[a-z]*[rf][a-z]*\b/i,
    opType: "dir_delete",
    riskLevel: "high",
    scenarioIds: [1, 15],
    extractPaths: (m) =>
      m.input
        ? m.input
            .split(/\s+/)
            .slice(2)
            .filter((t) => !t.startsWith("-"))
        : [],
  },
  {
    pattern: /\bgit\s+clean\s+-[a-z]*f/i,
    opType: "file_delete",
    riskLevel: "medium",
    scenarioIds: [3],
  },
  {
    pattern: /\bgit\s+reset\s+--hard\b/i,
    opType: "workspace_change_discard",
    riskLevel: "high",
    scenarioIds: [6],
  },
  {
    pattern: /\bgit\s+checkout\s+\.(?:\s|$)/i,
    opType: "workspace_change_discard",
    riskLevel: "high",
    scenarioIds: [7],
  },
  {
    pattern: /\bgit\s+restore\s+\.(?:\s|$)/i,
    opType: "workspace_change_discard",
    riskLevel: "high",
    scenarioIds: [7],
  },
  {
    pattern: /\bfind\b.*\s-delete\b/i,
    opType: "file_delete",
    riskLevel: "medium",
    scenarioIds: [5],
  },
  {
    pattern: /\bfind\b.*\s-exec\s+rm\b/i,
    opType: "file_delete",
    riskLevel: "medium",
    scenarioIds: [5],
  },
  {
    pattern: /\btruncate\s+-s\s+0\b/i,
    opType: "file_clear",
    riskLevel: "medium",
    scenarioIds: [9],
  },
  { pattern: /\bkill(all)?\s+-9\b/i, opType: "process_kill", riskLevel: "high", scenarioIds: [10] },
  {
    pattern: /\b(mkfs(?:\.\w+)?|dd)\s/i,
    opType: "file_clear",
    riskLevel: "high",
    scenarioIds: [16],
  },
  {
    pattern: /\bformat\s+/i,
    opType: "file_clear",
    riskLevel: "high",
    scenarioIds: [16],
    platform: "win32",
  },
  {
    pattern: /\bdiskpart\s+clean\b/i,
    opType: "file_clear",
    riskLevel: "high",
    scenarioIds: [16],
    platform: "win32",
  },
  {
    pattern: /\bnpm\s+unlink\b/i,
    opType: "package_unlink",
    riskLevel: "medium",
    scenarioIds: [18],
  },
  {
    pattern: /\b(npm|pnpm|yarn)\s+cache\s+clean\b/i,
    opType: "cache_clean",
    riskLevel: "low",
    scenarioIds: [20],
  },
  {
    pattern: /\bbun\s+pm\s+cache\s+rm\b/i,
    opType: "cache_clean",
    riskLevel: "low",
    scenarioIds: [20],
  },
  {
    pattern: /\bdel\s+\/[a-z]*s/i,
    opType: "file_delete",
    riskLevel: "high",
    scenarioIds: [12],
    platform: "win32",
  },
  {
    pattern: /\brd\s+\/[a-z]*s/i,
    opType: "dir_delete",
    riskLevel: "high",
    scenarioIds: [12],
    platform: "win32",
  },
  {
    pattern: /\bmv\s+\S+\s+\S+/i,
    opType: "cross_drive_move",
    riskLevel: "low",
    scenarioIds: [11, 19],
  },
];

const DESTRUCTIVE_COMMAND_PREFIXES = new Set([
  "rm",
  "del",
  "rd",
  "git",
  "find",
  "truncate",
  "mv",
  "dd",
  "mkfs",
  "format",
  "diskpart",
  "npm",
  "pnpm",
  "yarn",
  "bun",
  "kill",
  "killall",
]);

function isDestructivePrefix(token: string): boolean {
  if (DESTRUCTIVE_COMMAND_PREFIXES.has(token)) return true;
  const dotIdx = token.indexOf(".");
  if (dotIdx > 0) {
    return DESTRUCTIVE_COMMAND_PREFIXES.has(token.slice(0, dotIdx));
  }
  return false;
}

const DATA_FILE_EXTENSIONS = new Set([".db", ".sqlite", ".sqlite3", ".wal", ".shm"]);

const SQL_DESTRUCTIVE_PATTERNS: RegExp[] = [
  /\bDROP\s+TABLE\b/i,
  /\bDROP\s+DATABASE\b/i,
  /\bTRUNCATE\s+(TABLE\s+)?\w+/i,
];

const SQL_DELETE_NO_WHERE = /\bDELETE\s+FROM\s+\w+(\s+AS\s+\w+)?\s*(;|$)/i;

const NON_DESTRUCTIVE_TOOLS = new Set([
  "knowledge_search",
  "memory_search",
  "media_search",
  "read_skill",
  "think",
  "todo_write",
  "ask_user",
  "get_context_remaining",
  "goal",
  "write_plan",
  "read_file",
  "list_files",
  "glob",
  "grep",
  "web_search",
  "web_fetch",
  "list_skills",
  "view_skill",
  "search_skill",
]);

function extractPathFromCommand(command: string): string[] {
  const tokens = command.split(/\s+/);
  const paths: string[] = [];
  for (let i = 1; i < tokens.length; i++) {
    const t = tokens[i]!;
    if (!t.startsWith("-") && !DESTRUCTIVE_COMMAND_PREFIXES.has(t) && t.length > 0) {
      paths.push(t);
    }
  }
  return paths;
}

function isDataFile(path: string): boolean {
  const lower = path.toLowerCase();
  for (const ext of DATA_FILE_EXTENSIONS) {
    if (lower.endsWith(ext)) return true;
  }
  return false;
}

function checkSqlDestructive(sql: string): { destructive: boolean; opType?: DestructiveOpType } {
  for (const pat of SQL_DESTRUCTIVE_PATTERNS) {
    if (pat.test(sql)) {
      if (/\bDROP\s+TABLE\b/i.test(sql)) return { destructive: true, opType: "db_table_drop" };
      return { destructive: true, opType: "db_data_delete" };
    }
  }
  if (SQL_DELETE_NO_WHERE.test(sql)) {
    return { destructive: true, opType: "db_data_delete" };
  }
  try {
    if (/\bDELETE\s+FROM\b/i.test(sql) && !/\bWHERE\b/i.test(sql)) {
      return { destructive: true, opType: "db_data_delete" };
    }
  } catch {
    return { destructive: true, opType: "db_data_delete" };
  }
  return { destructive: false };
}

function checkToolDestructive(
  toolName: string,
  args: Record<string, unknown>,
): DestructiveRecognitionResult | null {
  const notDestructive: DestructiveRecognitionResult = {
    isDestructive: false,
    affectedPaths: [],
    recoverable: false,
    scenarioIds: [],
  };

  if (toolName === "delete_file" || toolName === "remove_file" || toolName === "delete_directory") {
    const path =
      typeof args.path === "string"
        ? args.path
        : typeof args.target === "string"
          ? args.target
          : "";
    const recursive = args.recursive === true || args.recursive === "true";
    return {
      isDestructive: true,
      opType: recursive || toolName === "delete_directory" ? "dir_delete" : "file_delete",
      riskLevel: recursive ? "high" : "medium",
      affectedPaths: path ? [path] : [],
      recoverable: true,
      scenarioIds: [13],
    };
  }

  if (toolName === "write_file" || toolName === "edit_file" || toolName === "apply_patch") {
    const path =
      typeof args.path === "string"
        ? args.path
        : typeof args.file_path === "string"
          ? args.file_path
          : "";
    return {
      isDestructive: true,
      opType: "file_overwrite",
      riskLevel: "low",
      affectedPaths: path ? [path] : [],
      recoverable: false,
      scenarioIds: [8],
    };
  }

  if (toolName === "execute_sql" || toolName === "run_sql" || toolName === "db_execute") {
    const sql =
      typeof args.sql === "string" ? args.sql : typeof args.query === "string" ? args.query : "";
    const result = checkSqlDestructive(sql);
    if (result.destructive) {
      return {
        isDestructive: true,
        opType: result.opType!,
        riskLevel: "high",
        affectedPaths: [],
        recoverable: false,
        scenarioIds: [14],
      };
    }
    return notDestructive;
  }

  if (toolName === "build" || toolName === "build_copy" || toolName === "build_config") {
    const config = typeof args.config === "string" ? args.config : JSON.stringify(args);
    if (/exclude|omit|copy/i.test(config)) {
      return {
        isDestructive: true,
        opType: "build_config_change",
        riskLevel: "low",
        affectedPaths: [],
        recoverable: false,
        scenarioIds: [17],
      };
    }
    return notDestructive;
  }

  return null;
}

export function recognizeDestructive(input: {
  toolName: string;
  args: Record<string, unknown>;
  command?: string;
  workspace: string;
  conversationId?: number;
}): DestructiveRecognitionResult {
  const notDestructive: DestructiveRecognitionResult = {
    isDestructive: false,
    affectedPaths: [],
    recoverable: false,
    scenarioIds: [],
  };

  if (NON_DESTRUCTIVE_TOOLS.has(input.toolName)) {
    return notDestructive;
  }

  const toolResult = checkToolDestructive(input.toolName, input.args);
  if (toolResult) return toolResult;

  const bashCommand =
    input.command ??
    // 中间表达式在 args.command 非字符串时须返回 undefined（而非 ""），
    // 否则 "" 非 nullish 会让 ?? 短路，args.cmd 回退永远不可达。
    (typeof input.args.command === "string" ? input.args.command : undefined) ??
    (typeof input.args.cmd === "string" ? input.args.cmd : "");

  if (!bashCommand) return notDestructive;

  if (/>\s*\S/.test(bashCommand)) {
    const redirectMatch = bashCommand.match(/>\s*(\S+)/);
    const targetPath = redirectMatch?.[1] ?? "";
    if (targetPath && isDataFile(targetPath)) {
      return {
        isDestructive: true,
        opType: "file_clear",
        riskLevel: "high",
        affectedPaths: [targetPath],
        recoverable: false,
        scenarioIds: [9],
      };
    }
  }

  const firstToken = bashCommand.trim().split(/\s+/)[0] ?? "";
  if (!isDestructivePrefix(firstToken)) {
    return notDestructive;
  }

  let normalized = bashCommand;
  try {
    normalized = canonicalCommand(bashCommand);
  } catch {
    // 归一化失败按原始文本保守识别
  }

  const isWin32 = process.platform === "win32";
  for (const rule of DESTRUCTIVE_COMMAND_RULES) {
    if (rule.platform && !isWin32) continue;
    const match = normalized.match(rule.pattern) ?? bashCommand.match(rule.pattern);
    if (match) {
      let riskLevel = rule.riskLevel;
      let opType = rule.opType;

      if (opType === "file_clear" || rule.pattern.source.includes("truncate")) {
        const paths = rule.extractPaths
          ? rule.extractPaths(match)
          : extractPathFromCommand(normalized);
        if (paths.some((p) => isDataFile(p))) {
          riskLevel = "high";
        }
      }

      if (rule.opType === "cross_drive_move") {
        const tokens = normalized.split(/\s+/);
        if (tokens.length >= 3) {
          const src = tokens[1] ?? "";
          const dst = tokens[2] ?? "";
          const srcDrive = src.match(/^([A-Za-z]:)/)?.[1];
          const dstDrive = dst.match(/^([A-Za-z]:)/)?.[1];
          if (srcDrive && dstDrive && srcDrive.toLowerCase() !== dstDrive.toLowerCase()) {
            return {
              isDestructive: true,
              opType: "cross_drive_move",
              riskLevel: "medium",
              affectedPaths: [src, dst],
              recoverable: false,
              scenarioIds: [11],
            };
          }
        }

        if (tokens.length >= 3) {
          const dst = tokens[2] ?? "";
          return {
            isDestructive: true,
            opType: "cross_drive_move",
            riskLevel: "low",
            affectedPaths: [tokens[1] ?? "", dst],
            recoverable: true,
            scenarioIds: [19],
          };
        }
      }

      const paths = rule.extractPaths
        ? rule.extractPaths(match)
        : extractPathFromCommand(normalized);
      return {
        isDestructive: true,
        opType,
        riskLevel,
        affectedPaths: paths,
        recoverable:
          opType !== "file_clear" &&
          opType !== "workspace_change_discard" &&
          opType !== "process_kill" &&
          opType !== "db_table_drop" &&
          opType !== "db_data_delete",
        scenarioIds: rule.scenarioIds,
      };
    }
  }

  return notDestructive;
}

export { DESTRUCTIVE_COMMAND_RULES };
