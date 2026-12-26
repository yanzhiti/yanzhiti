import { expect, test } from "bun:test";
import {
  asrLangOf,
  discardAiPartial,
  startSimul,
  stopSimul,
  updateSimulParticipants,
  __testGetParticipantConfig,
  type Participant,
} from "./simul-interpret";

test("asrLangOf: translate 语言码 → whisper 识别语言码", () => {
  expect(asrLangOf("auto")).toBe("auto");
  expect(asrLangOf("")).toBe("auto");
  expect(asrLangOf("zh-CN")).toBe("zh");
  expect(asrLangOf("zh-TW")).toBe("zh");
  expect(asrLangOf("en")).toBe("en");
  expect(asrLangOf("ru")).toBe("ru");
  expect(asrLangOf("ja")).toBe("ja");
  expect(asrLangOf("pt")).toBe("pt");
});

test("startSimul 保存参与者完整语言配置（修复前 receiveLang 被硬编码成 zh-CN）", async () => {
  const participants: Participant[] = [
    { id: "p1", name: "Alice", speakLang: "en", receiveLang: "zh-CN" },
    { id: "p2", name: "Boris", speakLang: "ru", receiveLang: "en" },
  ];
  const res = await startSimul({ participants });
  expect(res.ok).toBe(true);
  expect(res.conversation).toBeDefined();
  const convId = res.conversation!.id;

  const p1 = __testGetParticipantConfig(convId, "p1");
  expect(p1?.name).toBe("Alice");
  expect(p1?.speakLang).toBe("en");
  expect(p1?.receiveLang).toBe("zh-CN");

  const p2 = __testGetParticipantConfig(convId, "p2");
  expect(p2?.name).toBe("Boris");
  expect(p2?.speakLang).toBe("ru");
  expect(p2?.receiveLang).toBe("en");

  stopSimul(convId);
});

test("startSimul 自由发言模式（auto 语种检测）单参与者配置", async () => {
  const participants: Participant[] = [
    { id: "__me", name: "发言人", speakLang: "auto", receiveLang: "zh-CN" },
  ];
  const res = await startSimul({ participants });
  const convId = res.conversation!.id;
  const me = __testGetParticipantConfig(convId, "__me");
  expect(me?.speakLang).toBe("auto");
  expect(me?.receiveLang).toBe("zh-CN");
  stopSimul(convId);
});

test("updateSimulParticipants 运行时更新已有参与者的语言配置", async () => {
  const participants: Participant[] = [
    { id: "p1", name: "A", speakLang: "en", receiveLang: "zh-CN" },
  ];
  const res = await startSimul({ participants });
  const convId = res.conversation!.id;

  updateSimulParticipants(convId, [{ id: "p1", name: "A", speakLang: "en", receiveLang: "ru" }]);
  const p1 = __testGetParticipantConfig(convId, "p1");
  expect(p1?.receiveLang).toBe("ru");

  stopSimul(convId);
});

test("生成失败时丢弃未 flush 的 aiPartial：报错后不再冒半句字幕", async () => {
  let flushed = false;
  const state = {
    pending: "半句译文",
    timer: setTimeout(() => { flushed = true; }, 5) as ReturnType<typeof setTimeout> | null,
  };
  discardAiPartial(state);
  expect(state.pending).toBe("");
  expect(state.timer).toBeNull();
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(flushed).toBe(false);
});
