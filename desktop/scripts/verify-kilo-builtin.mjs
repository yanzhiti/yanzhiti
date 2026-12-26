/**
 * 验证内置 KILO 免费配置端到端可用（node 运行，无需 bun）。
 * 模拟应用将发出的请求：Bearer anonymous + kilo-auto/free。
 */
const BASE = "https://api.kilo.ai/api/gateway";

async function checkModels() {
  const res = await fetch(`${BASE}/models`, { signal: AbortSignal.timeout(15000) });
  const text = await res.text();
  let ids = [];
  try {
    const json = JSON.parse(text);
    const items = Array.isArray(json) ? json : (json.data ?? json.models ?? []);
    ids = items.map((m) => m.id).filter(Boolean);
  } catch {}
  console.log(`[models] HTTP ${res.status}, 共 ${ids.length} 个模型`);
  for (const target of ["kilo-auto/free", "openrouter/free"]) {
    console.log(`  ${target}: ${ids.includes(target) ? "存在 ✓" : "不存在 ✗"}`);
  }
  return res.status;
}

async function checkChat() {
  const res = await fetch(`${BASE}/chat/completions`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: "Bearer anonymous" },
    body: JSON.stringify({
      model: "kilo-auto/free",
      messages: [{ role: "user", content: "回复两个字：成功" }],
      max_tokens: 16,
    }),
    signal: AbortSignal.timeout(30000),
  });
  const text = await res.text();
  console.log(`[chat] HTTP ${res.status}`);
  try {
    const json = JSON.parse(text);
    const content = json.choices?.[0]?.message?.content ?? "";
    const cost = json.usage?.cost ?? json.cost ?? "(未返回)";
    console.log(`  回复: ${JSON.stringify(content).slice(0, 80)}`);
    console.log(`  费用: ${cost}`);
    return res.status === 200;
  } catch {
    console.log(`  响应: ${text.slice(0, 200)}`);
    return false;
  }
}

console.log("=== 验证内置 KILO 配置 ===");
console.log(`Base URL: ${BASE}`);
console.log(`API Key: anonymous\n`);
await checkModels();
console.log("");
const ok = await checkChat();
console.log(`\n结论: ${ok ? "内置配置端到端可用 ✓" : "聊天请求失败 ✗"}`);
