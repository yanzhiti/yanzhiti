/** 读取 Python 生成的 feature_probe.json，对比 Bun 端特征数值。 */
// @ts-nocheck
import { extractSilenceFeatures } from "../../src/bun/silence-detector";
import { readFileSync } from "fs";

const probe = JSON.parse(
  readFileSync("scripts/silence-detector/feature_probe.json", "utf-8"),
) as Array<{
  id: number;
  pcm_bytes: string;
  features: Record<string, number>;
}>;

const names = ["rms", "zcr", "spectral_flatness", "energy_variance", "crest_factor"];
let maxRelErr = 0;
for (const s of probe) {
  const pcm = Buffer.from(s.pcm_bytes, "hex");
  const got = extractSilenceFeatures(pcm);
  console.log(`\nsample ${s.id}:`);
  for (let i = 0; i < 5; i++) {
    const py = s.features[names[i]];
    const bun = got[i];
    const rel = Math.abs(bun - py) / (Math.abs(py) + 1e-9);
    maxRelErr = Math.max(maxRelErr, rel);
    console.log(
      `  ${names[i].padEnd(18)} py=${py.toExponential(6)}  bun=${bun.toExponential(6)}  relErr=${(rel * 100).toFixed(3)}%`,
    );
  }
}
console.log(`\n最大相对误差: ${(maxRelErr * 100).toFixed(3)}%`);
if (maxRelErr < 0.05) {
  console.log("PASS: 特征对齐 (< 5%)");
  process.exit(0);
} else {
  console.log("FAIL: 特征未对齐 (>= 5%)");
  process.exit(1);
}
