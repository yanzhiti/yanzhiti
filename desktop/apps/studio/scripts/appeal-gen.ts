// 误报申诉材料包生成器（spec 5.4.1 规则2/3 / design.md D-MSIS-Q360）。
// 组装申诉材料包供安全负责人人工提交到 MSIS / 360 开放平台。
// MSIS / 360 无公开 API，本脚本只生成材料包，提交由人工完成。
//
// 用法：bun run scripts/appeal-gen.ts --version 0.0.10 --channel stable

import { existsSync, readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { join } from "node:path";
import { createHash } from "node:crypto";
import { generateBehaviorDeclaration } from "./behavior-decl";

const studioRoot = join(import.meta.dirname, "..");

export type AppealPackage = {
  product: string;
  version: string;
  channel: string;
  /** 产物 SHA-256 */
  productSha256: string;
  /** 签名状态（unsigned / 已签名证书主题） */
  signingStatus: string;
  /** VT 报告 URL */
  vtReportUrl?: string;
  /** VT 检出数 */
  vtDetectionCount?: number;
  /** 行为声明清单 */
  behaviorDeclaration: string;
  /** 申诉材料目录 */
  outputDir: string;
};

/**
 * 计算文件 SHA-256
 */
function sha256(filePath: string): string {
  if (!existsSync(filePath)) return "";
  const data = readFileSync(filePath);
  return createHash("sha256").update(data).digest("hex");
}

/**
 * 组装申诉材料包
 */
export function generateAppealPackage(opts: {
  version: string;
  channel: string;
  setupExePath?: string;
  vtReportUrl?: string;
  vtDetectionCount?: number;
  signingStatus?: string;
  outputDir?: string;
}): AppealPackage {
  const {
    version,
    channel,
    setupExePath,
    vtReportUrl,
    vtDetectionCount,
    signingStatus = "unsigned（未采购商业证书，走零成本治理路径）",
    outputDir,
  } = opts;

  const productSha256 = setupExePath ? sha256(setupExePath) : "";
  const behaviorDeclaration = generateBehaviorDeclaration();
  const dir = outputDir ?? join(studioRoot, "build", `appeal-${version}-${channel}`);

  // 创建材料目录
  mkdirSync(dir, { recursive: true });

  // 1) 行为声明清单
  writeFileSync(join(dir, "behavior-declaration.md"), behaviorDeclaration, "utf8");

  // 2) 申诉说明文档
  const readme = [
    "# YANZHITI DESK 误报申诉材料包",
    "",
    `> 版本：${version}  通道：${channel}`,
    `> 生成时间：${new Date().toISOString()}`,
    "",
    "## 1. 产品信息",
    "",
    `- 产品名：YANZHITI DESK`,
    `- 发布者：XINGZIER（深圳市行自迩科技有限公司）`,
    `- 版本：${version}`,
    `- 通道：${channel}`,
    `- 产物 SHA-256：\`${productSha256}\``,
    `- 签名状态：${signingStatus}`,
    "",
    "## 2. VirusTotal 报告",
    "",
    vtReportUrl ? `- 报告链接：${vtReportUrl}` : "- （未提供 VT 报告）",
    vtDetectionCount !== undefined ? `- 检出数：${vtDetectionCount}` : "",
    "",
    "## 3. 行为声明",
    "",
    "详见 `behavior-declaration.md`，列出应用所有子进程、网络源、端口、注册表写入。",
    "",
    "## 4. 公司资质",
    "",
    "- 法定主体：深圳市行自迩科技有限公司",
    "- 发布者标识：XINGZIER",
    "- 产品官网：（请补充）",
    "- 软件著作权：（请补充登记号）",
    "",
    "## 5. 逐引擎申诉指引",
    "",
    "### 微软引擎（Defender / SmartScreen）",
    "- 提交门户：https://www.microsoft.com/en-us/wdsi/filesubmission",
    "- 选择「误报检测」提交产物 + 本材料包",
    "- 时限：7 个自然日",
    "",
    "### 360 引擎",
    "- 提交门户：https://soft.360.cn（360 开放平台 / 软件误报申诉）",
    "- 提交产物 + 行为声明清单 + 公司资质",
    "- 时限：7 个自然日",
    "",
    "### 其他引擎",
    "- 根据检出引擎名，到对应厂商误报申诉门户提交",
    "- 引擎列表见 VT 报告",
    "",
    "## 6. 申诉记录",
    "",
    "提交后请在 `av_appeals` 表记录单号与状态。",
    "",
  ].join("\n");
  writeFileSync(join(dir, "README.md"), readme, "utf8");

  return {
    product: "YANZHITI DESK",
    version,
    channel,
    productSha256,
    signingStatus,
    vtReportUrl,
    vtDetectionCount,
    behaviorDeclaration,
    outputDir: dir,
  };
}

// CLI
if (import.meta.main) {
  const args = process.argv.slice(2);
  const versionIdx = args.indexOf("--version");
  const channelIdx = args.indexOf("--channel");
  const version = versionIdx >= 0 ? (args[versionIdx + 1] ?? "0.0.0") : "0.0.0";
  const channel = channelIdx >= 0 ? (args[channelIdx + 1] ?? "stable") : "stable";

  const setupExe = join(studioRoot, "build", `${channel}-win-x64`, "YANZHITI-Setup.exe");
  const pkg = generateAppealPackage({
    version,
    channel,
    setupExePath: existsSync(setupExe) ? setupExe : undefined,
  });
  console.log(`[appeal-gen] 申诉材料包已生成：${pkg.outputDir}`);
  console.log(`[appeal-gen] 产物 SHA-256: ${pkg.productSha256}`);
}
