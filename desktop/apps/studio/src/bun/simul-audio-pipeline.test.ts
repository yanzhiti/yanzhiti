import { expect, test } from "bun:test";
import { getSimulAudioStatus, getSimulAudioPaths, onSimulAudioPhase } from "./simul-audio-pipeline";
import { updateSettings, invalidateSettingsCache } from "./db/settings";

test("getSimulAudioStatus: 无 worker 时返回 idle", () => {
  const status = getSimulAudioStatus();
  expect(status.workerRunning).toBe(false);
  expect(status.phase).toBe("idle");
});

test("getSimulAudioPaths: 返回 gguf/audioTower/config 三个路径", () => {
  const paths = getSimulAudioPaths();
  expect(paths.gguf).toBeTruthy();
  expect(paths.audioTower).toBeTruthy();
  expect(paths.config).toBeTruthy();
  expect(paths.gguf).toContain(".gguf");
  expect(paths.audioTower).toContain(".safetensors");
  expect(paths.config).toContain("config.json");
});

test("getSimulAudioPaths: 默认路径包含 SimulMT", () => {
  const paths = getSimulAudioPaths();
  expect(paths.gguf).toContain("SimulMT");
  expect(paths.audioTower).toContain("SimulMT");
});

test("getSimulAudioPaths: setting 覆盖默认路径", () => {
  updateSettings({
    SIMUL_AUDIO_GGUF: "/custom/model.gguf",
    SIMUL_AUDIO_TOWER: "/custom/tower.safetensors",
    SIMUL_AUDIO_CONFIG: "/custom/config.json",
  });
  const paths = getSimulAudioPaths();
  expect(paths.gguf).toBe("/custom/model.gguf");
  expect(paths.audioTower).toBe("/custom/tower.safetensors");
  expect(paths.config).toBe("/custom/config.json");
  updateSettings({
    SIMUL_AUDIO_GGUF: "",
    SIMUL_AUDIO_TOWER: "",
    SIMUL_AUDIO_CONFIG: "",
  });
  invalidateSettingsCache();
});

test("onSimulAudioPhase: 返回取消订阅函数", () => {
  let called = false;
  const unsubscribe = onSimulAudioPhase(() => {
    called = true;
  });
  expect(typeof unsubscribe).toBe("function");
  unsubscribe();
  expect(called).toBe(false);
});

test("onSimulAudioPhase: 多个监听器独立注册和取消", () => {
  let count = 0;
  const unsub1 = onSimulAudioPhase(() => {
    count++;
  });
  const unsub2 = onSimulAudioPhase(() => {
    count++;
  });
  unsub1();
  unsub2();
  expect(count).toBe(0);
});
