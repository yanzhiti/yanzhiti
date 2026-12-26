import os from "os";
import path from "path";

process.env.YANZHITI_DATA_DIR = "C:/Users/User/AppData/Local/com.xze.yanzhitidesk/dev";
process.env.YANZHITI_DB_PATH =
  "C:/Users/User/AppData/Local/com.xze.yanzhitidesk/dev/yanzhiti-desk.db";

const tmp = path.join(os.tmpdir(), "simul-profile");
const { mkdirSync } = await import("fs");
mkdirSync(tmp, { recursive: true });
const FFMPEG =
  "C:/Users/User/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-8.1-full_build/bin/ffmpeg.exe";
const SRC = "E:/Git/YANZHITIDESK07/apps/studio/src/bun";

async function sapiWav(text: string, voice: string): Promise<Buffer> {
  const out = path.join(tmp, `sapi-${Date.now()}.wav`);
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

async function main() {
  console.log("=== 同传延迟剖析 ===\n");

  const testText = "你好，请问火车站怎么走？";
  console.log(`[1/4] 生成测试音频："${testText}"`);
  const raw = await sapiWav(testText, "Microsoft Huihui Desktop");
  const wavPath = await to16kWav(raw);
  const wavBuf = Buffer.from(await Bun.file(wavPath).arrayBuffer());
  const b64 = wavBuf.toString("base64");
  console.log(
    `  音频：${(wavBuf.length / 1024).toFixed(1)}KB (${(wavBuf.length / 32000).toFixed(1)}s)\n`,
  );

  const { transcribeAudio } = await import(`${SRC}/asr.ts`);
  const { streamChatTurn } = await import(`${SRC}/chat.ts`);
  const { synthesizeCallSpeech } = await import(`${SRC}/voice.ts`);

  console.log("[2/4] 测量 ASR 延迟（whisper-server）...");
  const asrTimes: number[] = [];
  for (let i = 0; i < 3; i++) {
    const t0 = Date.now();
    const res = await transcribeAudio({ wavBase64: b64, language: "zh" });
    const dt = Date.now() - t0;
    asrTimes.push(dt);
    console.log(`  第 ${i + 1} 次：${dt}ms → "${res.text.trim()}" (engine=${res.engine})`);
  }
  console.log(
    `  ASR 平均：${Math.round(asrTimes.reduce((a, b) => a + b, 0) / asrTimes.length)}ms\n`,
  );

  console.log("[3/4] 测量 LLM 延迟（deepseek-v4-flash 流式生成）...");
  const { db } = await import(`${SRC}/db/index.ts`);
  const { conversations } = await import(`${SRC}/db/schema.ts`);

  const llmTimes: number[] = [];
  for (let i = 0; i < 3; i++) {
    const conv = db
      .insert(conversations)
      .values({ title: `profile-${Date.now()}`, model: "deepseek-v4-flash" })
      .returning({ id: conversations.id })
      .get();
    const t0 = Date.now();
    let firstDelta = 0;
    let fullText = "";
    try {
      const r = await streamChatTurn({
        conversationId: conv.id,
        content: "你好，请问火车站怎么走？",
        extraSystem: "用英语给出准确、简洁的回答。只能用英语输出，严禁混入任何其他语言。",
        disableThinking: true,
        skipIdentitySystem: true,
        onDelta: (delta: string) => {
          if (firstDelta === 0) firstDelta = Date.now() - t0;
          fullText += delta;
        },
      });
      const dt = Date.now() - t0;
      llmTimes.push(dt);
      console.log(
        `  第 ${i + 1} 次：首 token ${firstDelta}ms，完整 ${dt}ms → "${fullText.trim().slice(0, 50)}" (ok=${r.ok})`,
      );
    } catch (e) {
      console.log(`  第 ${i + 1} 次失败：${e instanceof Error ? e.message : String(e)}`);
    }
  }
  console.log(
    `  LLM 平均：${Math.round(llmTimes.reduce((a, b) => a + b, 0) / llmTimes.length)}ms\n`,
  );

  console.log("[4/4] 测量 TTS 延迟（外语 en-US + 中文 zh-CN）...");
  const ttsTimes: number[] = [];
  for (let i = 0; i < 3; i++) {
    const t0 = Date.now();
    try {
      const res = await synthesizeCallSpeech("Hello, how can I help you today?", {
        language: "en-US",
      });
      const dt = Date.now() - t0;
      ttsTimes.push(dt);
      console.log(
        `  en-US 第 ${i + 1} 次：${dt}ms (engine=${res.engine}, ${(res.buffer.length / 1024).toFixed(1)}KB)`,
      );
    } catch (e) {
      console.log(`  en-US 第 ${i + 1} 次失败：${e instanceof Error ? e.message : String(e)}`);
    }
  }
  for (let i = 0; i < 3; i++) {
    const t0 = Date.now();
    try {
      const res = await synthesizeCallSpeech("你好，我能帮你什么？", { language: "zh-CN" });
      const dt = Date.now() - t0;
      ttsTimes.push(dt);
      console.log(
        `  zh-CN 第 ${i + 1} 次：${dt}ms (engine=${res.engine}, ${(res.buffer.length / 1024).toFixed(1)}KB)`,
      );
    } catch (e) {
      console.log(`  zh-CN 第 ${i + 1} 次失败：${e instanceof Error ? e.message : String(e)}`);
    }
  }
  console.log(
    `  TTS 平均：${Math.round(ttsTimes.reduce((a, b) => a + b, 0) / ttsTimes.length)}ms\n`,
  );

  const asrAvg = Math.round(asrTimes.reduce((a, b) => a + b, 0) / asrTimes.length);
  const llmAvg = Math.round(llmTimes.reduce((a, b) => a + b, 0) / llmTimes.length);
  const ttsAvg = Math.round(ttsTimes.reduce((a, b) => a + b, 0) / ttsTimes.length);
  console.log("=== 汇总 ===");
  console.log(`ASR:  ${asrAvg}ms`);
  console.log(`LLM:  ${llmAvg}ms`);
  console.log(`TTS:  ${ttsAvg}ms`);
  console.log(`合计: ${asrAvg + llmAvg + ttsAvg}ms（串行理论值）`);
  console.log(`实际压力测试: ~17600ms`);
  console.log(`开销: ${17600 - asrAvg - llmAvg - ttsAvg}ms（IPC/翻译/落库/等待）`);
}

main().catch((e) => {
  console.error("FAIL:", e instanceof Error ? e.message : String(e));
  if (e instanceof Error && e.stack) console.error(e.stack.slice(0, 800));
  process.exit(1);
});
