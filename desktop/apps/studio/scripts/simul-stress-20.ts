import os from "os";
import path from "path";
import { mkdirSync } from "fs";

process.env.YANZHITI_DATA_DIR = "C:/Users/User/AppData/Local/com.xze.yanzhitidesk/dev";
process.env.YANZHITI_DB_PATH =
  "C:/Users/User/AppData/Local/com.xze.yanzhitidesk/dev/yanzhiti-desk.db";

const tmp = path.join(os.tmpdir(), "simul-stress20");
mkdirSync(tmp, { recursive: true });
const FFMPEG =
  "C:/Users/User/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-8.1-full_build/bin/ffmpeg.exe";
const SRC = "E:/Git/YANZHITIDESK07/apps/studio/src/bun";

async function sapiWav(text: string, voice: string): Promise<Buffer> {
  const out = path.join(tmp, `sapi-${Date.now()}-${Math.random().toString(36).slice(2, 6)}.wav`);
  const script = `Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; try { $s.SelectVoice('${voice}') } catch {}; $s.SetOutputToWaveFile('${out.replace(/\\/g, "\\\\")}'); $s.Speak('${text.replace(/'/g, "''")}'); $s.Dispose()`;
  await Bun.spawn(["powershell", "-Command", script], { stdout: "ignore", stderr: "ignore" })
    .exited;
  return Buffer.from(await Bun.file(out).arrayBuffer());
}

async function to16kWav(raw: Buffer): Promise<string> {
  const rawPath = path.join(tmp, `raw-${Date.now()}.wav`);
  const out = path.join(tmp, `16k-${Date.now()}.wav`);
  await Bun.write(rawPath, raw);
  await Bun.spawn([FFMPEG, "-y", "-i", rawPath, "-ar", "16000", "-ac", "1", "-f", "wav", out], {
    stdout: "ignore",
    stderr: "ignore",
  }).exited;
  return out;
}

const SENTENCES = [
  "你好，请问火车站怎么走？",
  "我想去最近的医院，麻烦告诉我地址。",
  "今天天气真不错，适合出门散步。",
  "请问去机场需要多长时间？",
  "谢谢你帮了我很大的忙。",
  "这个菜很好吃，你们觉得呢？",
  "我们明天几点出发比较合适？",
  "请问附近有什么好玩的景点吗？",
  "我需要买一张去北京的火车票。",
  "刚才那句话能再说一遍吗？我没听清楚。",
];

const ROUNDS: string[] = [];
for (let cycle = 0; cycle < 2; cycle++) {
  for (const s of SENTENCES) ROUNDS.push(s);
}

type RoundResult = {
  round: number;
  input: string;
  pass: boolean;
  asrText: string;
  aiText: string;
  audioCount: number;
  identityLeak: boolean;
  error: string | null;
  latencyMs: number;
  rssMb: number;
};

async function runRound(simul: any, round: number, input: string): Promise<RoundResult> {
  const events: any[] = [];
  const unsub = simul.onSimulEvent((msg: any) => {
    events.push(msg);
  });

  const raw = await sapiWav(input, "Microsoft Huihui Desktop");
  const wav = await to16kWav(raw);
  const b64 = Buffer.from(await Bun.file(wav).arrayBuffer()).toString("base64");

  const t0 = Date.now();
  const participant = { id: "p1", name: "用户", speakLang: "zh-CN", receiveLang: "en-US" };
  const start = await simul.startSimul({ participants: [participant] });
  if (!start.ok) {
    unsub();
    return {
      round,
      input,
      pass: false,
      asrText: "",
      aiText: "",
      audioCount: 0,
      identityLeak: false,
      error: "startSimul failed",
      latencyMs: Date.now() - t0,
      rssMb: Math.round(process.memoryUsage().rss / 1024 / 1024),
    };
  }
  const convId = start.conversation!.id;
  simul.pushSimulAudio({
    conversationId: convId,
    participantId: participant.id,
    wavBase64: b64,
    format: "wav",
  });
  const endR = await simul.endSimulUtterance({
    conversationId: convId,
    participantId: participant.id,
  });

  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    if (events.some((e) => e.type === "error")) break;
    if (events.some((e) => e.type === "aiDone")) {
      const subDeadline = Date.now() + 5_000;
      let lastEventTime = Date.now();
      while (Date.now() < subDeadline) {
        if (events.length > 0 && Date.now() - lastEventTime > 1000) break;
        await new Promise((r) => setTimeout(r, 100));
        if (events.some((e) => e.type === "audio" && e.participantId === participant.id))
          lastEventTime = Date.now();
      }
      break;
    }
    await new Promise((r) => setTimeout(r, 100));
  }
  const latencyMs = Date.now() - t0;
  const rssMb = Math.round(process.memoryUsage().rss / 1024 / 1024);
  unsub();
  simul.stopSimul(convId);

  const aiDone = events.filter((e) => e.type === "aiDone").map((e: any) => e.text);
  const audios = events.filter((e) => e.type === "audio");
  const errors = events.filter((e) => e.type === "error").map((e: any) => e.message);
  const aiText = aiDone[0] ?? "";

  const identityLeak = /YANZHITI|衍智体|行自迩|XINGZIER/i.test(aiText);
  const pass =
    !!endR.text?.trim() &&
    aiDone.length > 0 &&
    audios.length > 0 &&
    errors.length === 0 &&
    !identityLeak;

  return {
    round,
    input,
    pass,
    asrText: endR.text?.trim() ?? "",
    aiText: aiText.slice(0, 100),
    audioCount: audios.length,
    identityLeak,
    error: errors[0] ?? null,
    latencyMs,
    rssMb,
  };
}

async function main() {
  console.log(`=== 同传 ${ROUNDS.length} 轮长时间稳定性压力测试 ===\n`);
  const simul = await import(`${SRC}/simul-interpret.ts`);

  const results: RoundResult[] = [];
  for (const [i, input] of ROUNDS.entries()) {
    process.stdout.write(`[轮 ${i + 1}/${ROUNDS.length}] "${input.slice(0, 20)}..." ... `);
    const r = await runRound(simul, i + 1, input);
    results.push(r);
    const tag = r.pass ? "PASS" : "FAIL";
    const leak = r.identityLeak ? " ⚠️身份泄露" : "";
    console.log(
      `${tag} ${r.latencyMs}ms rss=${r.rssMb}MB asr="${r.asrText.slice(0, 25)}" ai="${r.aiText.slice(0, 35)}" audio=${r.audioCount}${leak}${r.error ? " err=" + r.error : ""}`,
    );
  }

  const passed = results.filter((r) => r.pass).length;
  const leaked = results.filter((r) => r.identityLeak).length;
  const avgLatency = Math.round(results.reduce((s, r) => s + r.latencyMs, 0) / results.length);
  const successRate = (passed / results.length) * 100;

  const half = Math.floor(results.length / 2);
  const firstHalfLat = results.slice(0, half).reduce((s, r) => s + r.latencyMs, 0) / half;
  const secondHalfLat =
    results.slice(half).reduce((s, r) => s + r.latencyMs, 0) / (results.length - half);
  const latDegradation = (((secondHalfLat - firstHalfLat) / firstHalfLat) * 100).toFixed(1);

  const firstHalfMem = results.slice(0, half).reduce((s, r) => s + r.rssMb, 0) / half;
  const secondHalfMem =
    results.slice(half).reduce((s, r) => s + r.rssMb, 0) / (results.length - half);
  const memGrowth = (((secondHalfMem - firstHalfMem) / firstHalfMem) * 100).toFixed(1);

  console.log("\n=== 汇总 ===");
  console.log(`成功率: ${passed}/${results.length} = ${successRate.toFixed(1)}%`);
  console.log(`身份泄露: ${leaked} 轮`);
  console.log(`平均延迟: ${avgLatency}ms`);
  console.log(`\n=== 趋势分析 ===`);
  console.log(`前 ${half} 轮平均延迟: ${Math.round(firstHalfLat)}ms`);
  console.log(`后 ${results.length - half} 轮平均延迟: ${Math.round(secondHalfLat)}ms`);
  console.log(`延迟退化: ${latDegradation}%`);
  console.log(`前 ${half} 轮平均内存: ${Math.round(firstHalfMem)}MB`);
  console.log(`后 ${results.length - half} 轮平均内存: ${Math.round(secondHalfMem)}MB`);
  console.log(`内存增长: ${memGrowth}%`);
  console.log(`\n目标: 成功率 ≥ 90%, 身份泄露 = 0, 延迟退化 < 20%, 内存增长 < 30%`);

  const ok =
    successRate >= 90 &&
    leaked === 0 &&
    parseFloat(latDegradation) < 20 &&
    parseFloat(memGrowth) < 30;
  console.log(`\n${ok ? "PASS" : "FAIL"}: 长时间稳定性测试${ok ? "" : " — 未达标"}`);

  if (!ok) {
    const failed = results.filter((r) => !r.pass);
    if (failed.length > 0) console.log("\n失败轮详情:", JSON.stringify(failed, null, 2));
    process.exit(1);
  }
}

main().catch((e) => {
  console.error("FAIL:", e instanceof Error ? e.message : String(e));
  if (e instanceof Error && e.stack) console.error(e.stack.slice(0, 800));
  process.exit(1);
});
