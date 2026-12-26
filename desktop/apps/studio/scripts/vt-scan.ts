// VirusTotal v3 API 客户端（spec 5.4 规则1/4 / design.md D-VT）。
// 发布前对产物 PE 文件扫描，记录检出数时序，检出突增阻断 stable。
// API key 注册免费（4 请求/分钟、500 次/天），发布频率低够用。
// 请求经 bun/proxy.ts 全局 fetch（遵守用户代理设置）。
//
// 用法：bun run scripts/vt-scan.ts <filePath>
// 环境变量：YANZHITI_VT_API_KEY（VT API key）

import { existsSync, readFileSync } from "node:fs";
import { basename } from "node:path";

const VT_API_BASE = "https://www.virustotal.com/api/v3";
const POLL_INTERVAL_MS = 15_000;
const POLL_TIMEOUT_MS = 10 * 60_000; // spec 4.1.2 超时 10 分钟

export type VtScanResult = {
  ok: boolean;
  detectionCount: number;
  totalEngines: number;
  reportUrl: string;
  engines: Array<{ name: string; detected: boolean; result?: string }>;
  scanTime: number;
  warning?: string;
};

/**
 * 用 VirusTotal v3 API 扫描文件
 * @param filePath  待扫描文件路径
 * @param apiKey    VT API key
 * @param opts      可选配置
 */
export async function scanWithVirusTotal(
  filePath: string,
  apiKey: string,
  opts?: { timeoutMs?: number },
): Promise<VtScanResult> {
  if (!existsSync(filePath)) {
    return {
      ok: false,
      detectionCount: 0,
      totalEngines: 0,
      reportUrl: "",
      engines: [],
      scanTime: 0,
      warning: "文件不存在",
    };
  }
  if (!apiKey) {
    return {
      ok: false,
      detectionCount: 0,
      totalEngines: 0,
      reportUrl: "",
      engines: [],
      scanTime: 0,
      warning: "缺少 YANZHITI_VT_API_KEY",
    };
  }

  const timeoutMs = opts?.timeoutMs ?? POLL_TIMEOUT_MS;
  const start = Date.now();

  // 1) 上传文件
  const formData = new FormData();
  formData.append("file", new Blob([readFileSync(filePath)]), basename(filePath));

  const uploadRes = await fetch(`${VT_API_BASE}/files`, {
    method: "POST",
    headers: { "x-apikey": apiKey },
    body: formData,
  });

  if (!uploadRes.ok) {
    const text = await uploadRes.text();
    return {
      ok: false,
      detectionCount: 0,
      totalEngines: 0,
      reportUrl: "",
      engines: [],
      scanTime: Date.now() - start,
      warning: `上传失败 ${uploadRes.status}: ${text.slice(0, 200)}`,
    };
  }

  const uploadData = await uploadRes.json();
  const analysisId = uploadData?.data?.id;
  if (!analysisId) {
    return {
      ok: false,
      detectionCount: 0,
      totalEngines: 0,
      reportUrl: "",
      engines: [],
      scanTime: Date.now() - start,
      warning: "上传响应缺少 analysis id",
    };
  }

  // 2) 轮询分析结果
  const deadline = Date.now() + timeoutMs;
  let analysisData: any = null;
  while (Date.now() < deadline) {
    await Bun.sleep(POLL_INTERVAL_MS);
    const pollRes = await fetch(`${VT_API_BASE}/analyses/${analysisId}`, {
      headers: { "x-apikey": apiKey },
    });
    if (!pollRes.ok) continue;
    const pollJson = await pollRes.json();
    const status = pollJson?.data?.attributes?.status;
    if (status === "completed") {
      analysisData = pollJson;
      break;
    }
  }

  if (!analysisData) {
    return {
      ok: false,
      detectionCount: 0,
      totalEngines: 0,
      reportUrl: "",
      engines: [],
      scanTime: Date.now() - start,
      warning: "VT_SCAN_TIMEOUT（10 分钟内未完成，不阻塞发布但需事后补扫）",
    };
  }

  // 3) 提取各引擎检测结果
  const results = analysisData?.data?.attributes?.last_analysis_results ?? {};
  const engines: Array<{ name: string; detected: boolean; result?: string }> = [];
  let detectionCount = 0;
  for (const [name, info] of Object.entries(results) as Array<[string, any]>) {
    const detected = info?.category === "malicious" || !!info?.result;
    if (detected) detectionCount++;
    engines.push({ name, detected, result: info?.result });
  }
  const totalEngines = engines.length;

  // 4) 获取文件 hash 以构造报告 URL
  const fileHash = analysisData?.meta?.file_info?.sha256 ?? "";
  const reportUrl = fileHash ? `https://www.virustotal.com/gui/file/${fileHash}` : "";

  return {
    ok: true,
    detectionCount,
    totalEngines,
    reportUrl,
    engines: engines.filter((e) => e.detected),
    scanTime: Date.now() - start,
  };
}

// CLI 直接运行
if (import.meta.main) {
  const filePath = process.argv[2];
  const apiKey = process.env.YANZHITI_VT_API_KEY ?? "";
  if (!filePath) {
    console.error("用法: bun run scripts/vt-scan.ts <filePath>");
    process.exit(1);
  }
  console.log(`[vt-scan] 扫描 ${filePath} ...`);
  const result = await scanWithVirusTotal(filePath, apiKey);
  if (result.warning) console.warn(`[vt-scan] ⚠ ${result.warning}`);
  console.log(
    `[vt-scan] 检出: ${result.detectionCount}/${result.totalEngines}  耗时: ${result.scanTime}ms`,
  );
  if (result.reportUrl) console.log(`[vt-scan] 报告: ${result.reportUrl}`);
  if (result.engines.length > 0) {
    console.log(`[vt-scan] 检出引擎:`);
    for (const e of result.engines) console.log(`  - ${e.name}: ${e.result ?? "malicious"}`);
  }
  process.exit(result.ok ? 0 : 2);
}
