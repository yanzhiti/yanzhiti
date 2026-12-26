import { existsSync } from "node:fs";
import type { GpuDeviceInfo } from "../shared/gpu-monitor";
import { getGpuCacheTtl } from "./gpu-cache-ttl-detector";
import { spawn } from "./proc";

const NVSMI = "C:\\Windows\\System32\\nvidia-smi.exe";
const WMIC = "C:\\Windows\\System32\\wbem\\wmic.exe";

let cache: { at: number; data: GpuDeviceInfo[] } | null = null;
/** 采集中的请求（并发去重：仪表盘 2s 轮询 + 多面板同开时共享同一趟采集）。 */
let inFlight: Promise<GpuDeviceInfo[]> | null = null;

function resolveNvidiaSmi(): string | null {
  if (existsSync(NVSMI)) return NVSMI;
  try {
    const p = Bun.which("nvidia-smi");
    if (p) return p;
  } catch {
    // ignore
  }
  return null;
}

/** 跑一条外部命令拿 stdout（异步 + 超时杀进程；失败返回 null）。 */
async function probeOut(cmd: string[], timeoutMs: number): Promise<string | null> {
  const proc = spawn(cmd, { stdout: "pipe", stderr: "pipe" });
  const timer = setTimeout(() => {
    try {
      proc.kill("SIGKILL");
    } catch {}
  }, timeoutMs);
  try {
    const [out, code] = await Promise.all([new Response(proc.stdout).text(), proc.exited]);
    return code === 0 ? out : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * 解析 `nvidia-smi --query-gpu=index,name,memory.used,memory.total,
 * utilization.gpu,temperature.gpu,power.draw,power.limit
 * --format=csv,noheader,nounits` 的输出。
 *
 * 每行一张卡，逗号分隔，单位：memory=MiB，utilization=%，temperature=°C，power=W。
 * 纯函数，便于单测。
 */
export function parseNvidiaSmiCsv(output: string): GpuDeviceInfo[] {
  const results: GpuDeviceInfo[] = [];
  for (const line of output.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const parts = trimmed.split(",").map((s) => s.trim());
    if (parts.length < 4) continue;
    const index = Number(parts[0]);
    const name = parts[1];
    if (!Number.isFinite(index) || !name) continue;
    const mibToBytes = (v: string | undefined): number => {
      if (v == null || v === "") return 0;
      const n = Number(v);
      return Number.isFinite(n) ? n * 1024 * 1024 : 0;
    };
    const optNum = (v: string | undefined): number | null => {
      if (v == null || v === "" || v === "[N/A]") return null;
      const n = Number(v);
      return Number.isFinite(n) ? n : null;
    };
    results.push({
      index,
      name,
      vramUsed: mibToBytes(parts[2]),
      vramTotal: mibToBytes(parts[3]),
      utilization: optNum(parts[4]),
      temperature: optNum(parts[5]),
      powerDraw: optNum(parts[6]),
      powerLimit: optNum(parts[7]),
      source: "nvidia-smi",
    });
  }
  return results;
}

/**
 * 解析 `wmic path Win32_VideoController get Name,AdapterRAM /value` 的输出。
 *
 * 注意：AdapterRAM 是 uint32，≥4GB 的卡会溢出回绕（16GB→0, 8GB→0, 6GB→2GB），
 * 因此 vramTotal 不可靠时置 0，由 UI 显示 "—"。仅 name 可信。
 */
export function parseWmicOutput(output: string): GpuDeviceInfo[] {
  const results: GpuDeviceInfo[] = [];
  const blocks = output.split(/\n\s*\n/);
  let index = 0;
  for (const block of blocks) {
    const nameMatch = /^Name=(.+)$/m.exec(block);
    if (!nameMatch) continue;
    const name = nameMatch[1]!.trim();
    if (!name) continue;
    const ramMatch = /^AdapterRAM=(\d+)$/m.exec(block);
    let vramTotal = 0;
    if (ramMatch?.[1]) {
      const ram = Number(ramMatch[1]!);
      // uint32 溢出检测：≥4GB 的卡回绕后通常 < 1GB 或 = 0，不可信 → 置 0。
      // 3.5GB 以下视为可信（核显共享内存通常报小值，也不影响）。
      if (Number.isFinite(ram) && ram > 0 && ram < 3.5 * 1024 * 1024 * 1024) {
        vramTotal = ram;
      }
    }
    results.push({
      index: index++,
      name,
      vramTotal,
      vramUsed: 0,
      utilization: null,
      temperature: null,
      powerDraw: null,
      powerLimit: null,
      source: "wmic",
    });
  }
  return results;
}

/** 虚拟适配器名（不展示在 GPU 监控里）。 */
const VIRTUAL_ADAPTER =
  /^(Microsoft Basic Render Driver|Microsoft Remote Display Adapter|Oray|AnyDesk|Parsec|DDrawWrapper)/i;

/**
 * 采集本机 GPU 运行时信息（VRAM / 利用率 / 温度 / 功耗）。
 *
 * 优先 nvidia-smi（全功能），无 NVIDIA 时 wmic 兜底（仅 name + 可能的 vramTotal）。
 * 2 秒内存缓存——仪表盘 2s 轮询，避免每次都 spawn 子进程；缓存过期后的采集是
 * **异步**的（旧版用 spawnSync 每次都同步冻结事件循环几十到几百 ms，GPU 越忙
 * TTL 越短，卡得越频繁），并发请求复用同一趟采集。
 * 任何失败都返回空数组，不抛异常（GPU 监控是锦上添花，不能搞崩仪表盘）。
 */
export async function getGpuInfo(): Promise<GpuDeviceInfo[]> {
  if (cache) {
    const avgUtil =
      cache.data.length > 0
        ? cache.data.reduce((sum, g) => sum + (g.utilization ?? 0), 0) / cache.data.length
        : null;
    const ttl = getGpuCacheTtl(avgUtil);
    if (Date.now() - cache.at < ttl) return cache.data;
  }
  if (inFlight) return inFlight;
  inFlight = probeGpuInfo().finally(() => {
    inFlight = null;
  });
  return inFlight;
}

async function probeGpuInfo(): Promise<GpuDeviceInfo[]> {
  let data: GpuDeviceInfo[] = [];

  const smi = resolveNvidiaSmi();
  if (smi) {
    const out = await probeOut(
      [
        smi,
        "--query-gpu=index,name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw,power.limit",
        "--format=csv,noheader,nounits",
      ],
      5000,
    );
    if (out !== null) data = parseNvidiaSmiCsv(out);
  }

  if (data.length === 0 && process.platform === "win32" && existsSync(WMIC)) {
    const out = await probeOut(
      [WMIC, "path", "Win32_VideoController", "get", "Name,AdapterRAM", "/value"],
      5000,
    );
    if (out !== null) {
      data = parseWmicOutput(out).filter((g) => !VIRTUAL_ADAPTER.test(g.name));
    }
  }

  cache = { at: Date.now(), data };
  return data;
}

/** 供测试使用：清缓存。 */
export function _clearGpuCache(): void {
  cache = null;
}
