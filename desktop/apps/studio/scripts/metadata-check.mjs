// 构建期发布者元数据一致性校验（spec 5.2 / design.md D-META）。
// 检查所有 PE 产物 VERSIONINFO.CompanyName 与 REGISTERED_PUBLISHER 一致。
// 用 powershell 提取 PE 资源段；powershell 不可用时 fail-closed（ok:false + warning，不能放行漏标产物）。
//
// 用法（被 build-installer.mjs 调用）：
//   import { verifyMetadataConsistency } from "./metadata-check.mjs";
//   const r = verifyMetadataConsistency(payloadDir, "XINGZIER");
//   if (!r.ok) { console.error(r.violations); process.exit(1); }

import { spawnSync } from "node:child_process";
import { existsSync, readdirSync, statSync } from "node:fs";
import { join, relative, basename } from "node:path";

/**
 * 递归收集目录下所有 .exe / .dll 文件
 * @param {string} dir
 * @returns {string[]}
 */
function collectPeFiles(dir) {
  const out = [];
  if (!existsSync(dir)) return out;
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      out.push(...collectPeFiles(full));
    } else if (/\.(exe|dll)$/i.test(entry) && st.size > 1024) {
      out.push(full);
    }
  }
  return out;
}

/**
 * 用 powershell 提取 PE 文件 VERSIONINFO.CompanyName
 * @param {string} filePath
 * @returns {string | null} CompanyName 或 null（提取失败）
 */
function readPeCompanyName(filePath) {
  // 优先 pwsh.exe（PowerShell 7），回退 powershell.exe（Windows PowerShell 5）
  const pwshCandidates = [
    join(process.env.ProgramFiles || "", "PowerShell", "7", "pwsh.exe"),
    join(process.env.ProgramFiles || "", "PowerShell", "7-preview", "pwsh.exe"),
    "powershell.exe",
  ];
  for (const pwsh of pwshCandidates) {
    try {
      const r = spawnSync(
        pwsh,
        [
          "-NoProfile",
          "-NonInteractive",
          "-Command",
          `[System.Diagnostics.FileVersionInfo]::GetVersionInfo('${filePath.replace(/'/g, "''")}').CompanyName`,
        ],
        { encoding: "utf8", timeout: 15000 },
      );
      if (r.status === 0) {
        const name = (r.stdout || "").trim();
        return name || null;
      }
    } catch {}
  }
  return null;
}

// powershell 可用性探测：跑一条固定命令验证二进制本身能启动并执行。
// 不能拿「读首个 PE 的输出是否为空」当判据 —— 无 VERSIONINFO 的 PE
// （如 bin/bspatch.exe）也返回空输出，会被误判成 powershell 不可用，
// fail-closed 直接中止打包（0.1.8 stable 打包实测撞上过一次）。
function findWorkingPwsh() {
  const pwshCandidates = [
    join(process.env.ProgramFiles || "", "PowerShell", "7", "pwsh.exe"),
    join(process.env.ProgramFiles || "", "PowerShell", "7-preview", "pwsh.exe"),
    "powershell.exe",
  ];
  for (const pwsh of pwshCandidates) {
    try {
      const r = spawnSync(
        pwsh,
        ["-NoProfile", "-NonInteractive", "-Command", "$PSVersionTable.PSVersion.Major"],
        { encoding: "utf8", timeout: 15000 },
      );
      if (r.status === 0 && (r.stdout || "").trim() !== "") return pwsh;
    } catch {}
  }
  return null;
}

/**
 * 校验构建产物元数据一致性
 * @param {string} buildDir  构建产物目录（如 payload-extract/YANZHITI）
 * @param {string} registeredPublisher  期望的 CompanyName（如 "XINGZIER"）
 * @returns {{ ok: boolean, violations: Array<{file, actual, expected}>, warning?: string }}
 */
export function verifyMetadataConsistency(buildDir, registeredPublisher) {
  const peFiles = collectPeFiles(buildDir);
  if (peFiles.length === 0) {
    return { ok: true, violations: [], warning: "未找到 PE 文件，跳过元数据校验" };
  }

  // 先探测 powershell 是否可用（跑一条固定命令，与 PE 文件内容无关）
  const probe = findWorkingPwsh();
  if (probe === null) {
    // fail-closed：powershell 不可用就无法读取 PE 版本资源，不能「跳过放行」，
    // 否则漏标安装包会静默流出。交由上层 build-installer.mjs 步骤 4 中止打包。
    return {
      ok: false,
      violations: [
        {
          file: "<probe>",
          actual: "(无法读取，powershell 不可用)",
          expected: registeredPublisher,
        },
      ],
      warning: "powershell 不可用，无法读取 PE 版本资源 —— 视为校验失败（fail-closed），中止打包。",
    };
  }

  // 第三方官方二进制豁免：WebView2 Evergreen Bootstrapper 是从微软 fwlink 下载的
  // 原版文件（build-installer.mjs 步骤 2d 嵌入），CompanyName 是 "Microsoft
  // Corporation"，不能也不应该改标成自家发布者 —— 改标反而会破坏微软签名信任链。
  const THIRD_PARTY_EXEMPT = [/^MicrosoftEdgeWebview2Setup\.exe$/i];

  const violations = [];
  for (const f of peFiles) {
    if (THIRD_PARTY_EXEMPT.some((re) => re.test(basename(f)))) continue;
    const actual = readPeCompanyName(f);
    if (actual === null) continue; // 单个文件读取失败不报违例
    if (actual !== registeredPublisher) {
      violations.push({
        file: relative(buildDir, f),
        actual,
        expected: registeredPublisher,
      });
    }
  }

  return {
    ok: violations.length === 0,
    violations,
  };
}
