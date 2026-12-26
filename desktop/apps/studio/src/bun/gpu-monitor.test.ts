import { describe, expect, test } from "bun:test";
import { parseNvidiaSmiCsv, parseWmicOutput } from "./gpu-monitor";

describe("parseNvidiaSmiCsv", () => {
  test("单 GPU 正常解析", () => {
    const out = "0, NVIDIA GeForce RTX 4090, 2048, 24564, 5, 45, 15.5, 450.0";
    const gpus = parseNvidiaSmiCsv(out);
    expect(gpus).toHaveLength(1);
    expect(gpus[0]!.index).toBe(0);
    expect(gpus[0]!.name).toBe("NVIDIA GeForce RTX 4090");
    expect(gpus[0]!.vramUsed).toBe(2048 * 1024 * 1024);
    expect(gpus[0]!.vramTotal).toBe(24564 * 1024 * 1024);
    expect(gpus[0]!.utilization).toBe(5);
    expect(gpus[0]!.temperature).toBe(45);
    expect(gpus[0]!.powerDraw).toBe(15.5);
    expect(gpus[0]!.powerLimit).toBe(450.0);
    expect(gpus[0]!.source).toBe("nvidia-smi");
  });

  test("多 GPU", () => {
    const out = [
      "0, NVIDIA GeForce RTX 4090, 2048, 24564, 5, 45, 15.5, 450.0",
      "1, NVIDIA GeForce RTX 4090, 1024, 24564, 0, 38, 10.0, 450.0",
    ].join("\n");
    const gpus = parseNvidiaSmiCsv(out);
    expect(gpus).toHaveLength(2);
    expect(gpus[0]!.index).toBe(0);
    expect(gpus[1]!.index).toBe(1);
    expect(gpus[1]!.temperature).toBe(38);
  });

  test("[N/A] 值解析为 null", () => {
    const out = "0, NVIDIA GeForce RTX 4090, 2048, 24564, [N/A], [N/A], [N/A], [N/A]";
    const gpus = parseNvidiaSmiCsv(out);
    expect(gpus).toHaveLength(1);
    expect(gpus[0]!.utilization).toBeNull();
    expect(gpus[0]!.temperature).toBeNull();
    expect(gpus[0]!.powerDraw).toBeNull();
    expect(gpus[0]!.powerLimit).toBeNull();
  });

  test("空输出", () => {
    expect(parseNvidiaSmiCsv("")).toEqual([]);
    expect(parseNvidiaSmiCsv("\n\n")).toEqual([]);
  });

  test("缺列跳过", () => {
    const out = "0, NVIDIA GeForce RTX 4090";
    expect(parseNvidiaSmiCsv(out)).toEqual([]);
  });

  test("CRLF 行尾", () => {
    const out = "0, NVIDIA GeForce RTX 4090, 2048, 24564, 5, 45, 15.5, 450.0\r\n";
    const gpus = parseNvidiaSmiCsv(out);
    expect(gpus).toHaveLength(1);
    expect(gpus[0]!.name).toBe("NVIDIA GeForce RTX 4090");
  });
});

describe("parseWmicOutput", () => {
  test("单 GPU 正常解析", () => {
    const out = "AdapterRAM=2147483648\r\nName=NVIDIA GeForce RTX 3050\r\n\r\n";
    const gpus = parseWmicOutput(out);
    expect(gpus).toHaveLength(1);
    expect(gpus[0]!.name).toBe("NVIDIA GeForce RTX 3050");
    expect(gpus[0]!.vramTotal).toBe(2147483648);
    expect(gpus[0]!.source).toBe("wmic");
    expect(gpus[0]!.utilization).toBeNull();
  });

  test("多 GPU", () => {
    const out = [
      "AdapterRAM=2147483648",
      "Name=NVIDIA GeForce RTX 3050",
      "",
      "AdapterRAM=1073741824",
      "Name=Intel(R) UHD Graphics",
      "",
    ].join("\r\n");
    const gpus = parseWmicOutput(out);
    expect(gpus).toHaveLength(2);
    expect(gpus[0]!.name).toBe("NVIDIA GeForce RTX 3050");
    expect(gpus[1]!.name).toBe("Intel(R) UHD Graphics");
    expect(gpus[1]!.index).toBe(1);
  });

  test("uint32 溢出（≥4GB）置 0", () => {
    // 16GB = 17179869184, uint32 回绕 → 0
    const out = "AdapterRAM=0\r\nName=Intel(R) Arc(TM) 130V Graphics\r\n\r\n";
    const gpus = parseWmicOutput(out);
    expect(gpus).toHaveLength(1);
    expect(gpus[0]!.vramTotal).toBe(0);
    expect(gpus[0]!.name).toBe("Intel(R) Arc(TM) 130V Graphics");
  });

  test("3.5GB 以下视为可信", () => {
    const ram = Math.floor(3 * 1024 * 1024 * 1024); // 3GB
    const out = `AdapterRAM=${ram}\r\nName=Some GPU\r\n\r\n`;
    const gpus = parseWmicOutput(out);
    expect(gpus[0]!.vramTotal).toBe(ram);
  });

  test("空输出", () => {
    expect(parseWmicOutput("")).toEqual([]);
  });

  test("无 AdapterRAM 行", () => {
    const out = "Name=Microsoft Basic Render Driver\r\n\r\n";
    const gpus = parseWmicOutput(out);
    expect(gpus).toHaveLength(1);
    expect(gpus[0]!.vramTotal).toBe(0);
  });
});
