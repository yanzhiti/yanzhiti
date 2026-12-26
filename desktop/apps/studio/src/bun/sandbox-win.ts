/**
 * Windows 命令沙箱（icacls ACL 拒写 + 环境变量清理）。
 *
 * 为什么用 icacls 而不是 AppContainer / Job Object：
 * - Windows 11 Home 没有 Hyper-V / WDAC，无法用虚拟化或策略做沙箱；
 * - AppContainer 需要创建 profile + 配置 SID + 目录 ACL，复杂且 UWP 遗留物文档混乱；
 * - Job Object 不限制文件系统访问（只管进程组 / 资源限额），要拦文件系统还得叠
 *   Low Integrity 或 AppContainer；
 * - Low Integrity via bun:ffi 需要手动调 CreateProcessAsUserW（struct 分配 / pipe /
 *   Unicode 字符串），调试成本高，且 Bun.spawn 不暴露 CREATE_SUSPENDED 无法绑 Job；
 * - **icacls 是 Windows 自带工具**（所有版本都有），不需要编译器 / FFI / 管理员权限，
 *   直接在凭据目录上加 deny-write ACE，命令结束后移除 —— 对"防 Agent 误写凭据"这个
 *   最核心的威胁模型已经够用。
 *
 * 限制（与 macOS Seatbelt / Linux bwrap 的差异）：
 * - 修改的是**持久 ACL**（不是临时的挂载命名空间），命令结束后要显式恢复；
 *   进程硬崩时 ACL 会残留，用户需手动跑 `icacls <dir> /remove:d <user>` 恢复；
 * - 只保护凭据目录 +（read-only 模式下）工作区，不是"工作区外一律不可写"；
 * - 不挡读（icacls deny 只加 W 位，读仍放行 —— 与 Landlock 同样的限制）；
 * - deny-write 对目录挡新建文件、对已有文件挡修改（先 dir\* /T 递归再 dir 两步走）。
 */
import { existsSync } from "fs";
import os from "os";
import path from "path";

import { logEvent } from "./app-log";
import { getDataDir } from "./paths";
import { spawnSync } from "./proc";

/** Windows 沙箱是否可用（icacls 在所有 Windows 上都有，不需要探测）。 */
export function windowsSandboxSupported(platform: string = process.platform): boolean {
  return platform === "win32";
}

/**
 * Windows 凭据目录列表（对齐 `sandboxCredentialPaths` 的 Windows 版）。
 * icacls 会在这些目录上加 deny-write ACE。
 */
export function windowsCredentialPaths(): string[] {
  const home = os.homedir();
  const appData = process.env.APPDATA ?? path.join(home, "AppData", "Roaming");
  const localAppData = process.env.LOCALAPPDATA ?? path.join(home, "AppData", "Local");
  const paths = [
    path.join(home, ".ssh"),
    path.join(home, ".aws"),
    path.join(home, ".gnupg"),
    path.join(home, ".kube"),
    path.join(home, ".netrc"),
    path.join(home, ".npmrc"),
    path.join(home, ".git-credentials"),
    path.join(home, ".codex"),
    path.join(home, ".claude"),
    path.join(appData, "GitHub"),
    path.join(appData, "Code"),
    path.join(localAppData, "GitHub"),
  ];
  // 本应用数据目录（存着全部云端 API Key）
  const dataDir = getDataDir();
  paths.push(dataDir);
  return paths;
}

/** 需要从环境变量中清除的凭据变量名（防 Agent 从 env 读密钥）。 */
const SENSITIVE_ENV_VARS = [
  "AWS_ACCESS_KEY_ID",
  "AWS_SECRET_ACCESS_KEY",
  "AWS_SESSION_TOKEN",
  "OPENAI_API_KEY",
  "ANTHROPIC_API_KEY",
  "GITHUB_TOKEN",
  "GH_TOKEN",
  "HF_TOKEN",
  "HUGGING_FACE_HUB_TOKEN",
  "AZURE_API_KEY",
  "AZURE_OPENAI_API_KEY",
  "GOOGLE_API_KEY",
  "GEMINI_API_KEY",
  "REPLICATE_API_TOKEN",
  "TOGETHER_API_KEY",
  "GROQ_API_KEY",
  "DEEPSEEK_API_KEY",
  "MISTRAL_API_KEY",
  "COHERE_API_KEY",
  "PERPLEXITY_API_KEY",
];

/**
 * 清理环境变量：清除凭据变量。
 * 不改 USERPROFILE / HOME —— 改了会让 git / npm 等工具找不到全局配置，
 * 副作用远大于收益（凭据保护靠 icacls，不靠环境变量重定向）。
 */
export function cleanWindowsEnv(env: Record<string, string>): Record<string, string> {
  const cleaned = { ...env };
  for (const key of SENSITIVE_ENV_VARS) {
    delete cleaned[key];
  }
  return cleaned;
}

/**
 * 拒写的 ACE 权限串。
 *
 * **不能用 `(W)`**：icacls 的简单权限 W 会连带拒掉 READ_CONTROL（Windows 的
 * "write" 标准权限包含 READ_CONTROL），于是之后 `/remove:d` 连 DACL 都读不到，
 * 清理必然失败 —— 工作区被永久锁死（冒烟里表现为「允许跳过沙箱重试」仍然
 * 拒绝访问，收尾 rm 报 EPERM）。这里逐项列出要拒的文件权限：
 *   WD 写数据 / AD 追加（建文件、建子目录）/ WEA 写扩展属性 / WA 写属性 /
 *   DC 删子项 / DE 删除。都不含 READ_CONTROL。
 */
const DENY_RIGHTS = "WD,AD,WEA,WA,DC,DE";

/**
 * 应用 Windows 沙箱 ACL：在凭据目录（+ read-only 模式下的工作区）上加 deny-write ACE。
 * 返回 cleanup 函数，调用方在命令结束后调它恢复 ACL。
 *
 * 设计：
 * - 用 `icacls <dir> /deny <user>:(WD,AD,WEA,WA,DC,DE) /T /C`：递归（/T）+ 出错继续（/C）；
 * - 只对**存在的目录**操作，不创建；
 * - icacls 失败不阻断（沙箱是"尽力而为"），只记日志；
 * - cleanup 也用 /C：即使部分文件被锁，也尽量恢复其余的。
 *
 * 已知限制：进程硬崩时 ACL 残留。用户可手动跑
 *   `icacls <dir> /remove:d <username> /T /C`
 * 恢复。cleanup 失败会记 app.log。
 */
export function applyWindowsSandbox(
  workspace: string,
  mode: "workspace-write" | "read-only",
  opts: { credentialPaths?: string[] } = {},
): { cleanup: () => void } {
  const user = os.userInfo().username;
  const rights = `${user}:(${DENY_RIGHTS})`;
  const credPaths = opts.credentialPaths ?? windowsCredentialPaths();

  const denyDirs: string[] = [];
  for (const dir of credPaths) {
    if (existsSync(dir)) denyDirs.push(dir);
  }
  // read-only 模式：工作区也拒写（只拒根目录，不递归 —— 大仓库 /T 太慢）
  if (mode === "read-only" && existsSync(workspace)) {
    denyDirs.push(workspace);
  }

  const applied: string[] = [];
  for (const dir of denyDirs) {
    try {
      // 先递归对子项加 deny-write（dir\* 通配 + /T 遍历子树），再对目录本身加（挡新建文件）。
      // /T 必须放在第一步：根目录被 deny 后 icacls 再遍历会 Access is denied。
      // 不加 /T 时只保护第一层，子目录里的敏感文件（如 .gnupg/private-keys-v1.d/*.key、
      // AppData/Code/User/settings.json）仍可被修改。
      const r1 = spawnSync({
        cmd: ["icacls", path.join(dir, "*"), "/deny", rights, "/T", "/C"],
        stdout: "ignore",
        stderr: "ignore",
        timeout: 30_000,
      });
      const r2 = spawnSync({
        cmd: ["icacls", dir, "/deny", rights, "/C"],
        stdout: "ignore",
        stderr: "pipe",
        timeout: 15_000,
      });
      if (r1.exitCode === 0 || r2.exitCode === 0) {
        applied.push(dir);
      } else {
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.sandbox.win.icacls-failed",
          message: `icacls 拒写失败（exit ${r1.exitCode}/${r2.exitCode}）：${dir}`,
        });
      }
    } catch {
      // icacls 不存在 / 超时 —— 不阻断
    }
  }

  logEvent({
    level: "info",
    source: "agent",
    event: "agent.sandbox.win.applied",
    message: `Windows 沙箱已应用：${applied.length} 个目录拒写（模式 ${mode}）`,
    detail: { mode, appliedCount: applied.length, user },
  });

  return {
    cleanup: () => {
      for (const dir of applied) {
        try {
          spawnSync({
            cmd: ["icacls", dir, "/remove:d", user, "/T", "/C"],
            stdout: "ignore",
            stderr: "ignore",
            timeout: 15_000,
          });
        } catch {
          logEvent({
            level: "warn",
            source: "agent",
            event: "agent.sandbox.win.cleanup-failed",
            message: `Windows 沙箱 ACL 清理失败：${dir}（手动恢复：icacls "${dir}" /remove:d ${user} /T /C）`,
          });
        }
      }
    },
  };
}
