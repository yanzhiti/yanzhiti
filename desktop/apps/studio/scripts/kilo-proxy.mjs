// Logging proxy: forwards to Kilo gateway, logs a COMPACT request summary
// (so we can see max_tokens / temperature / tools without the 6k-token body).
const UP = "https://api.kilo.ai/api/gateway/v1";

Bun.serve({
  port: 18765,
  async fetch(req) {
    const url = new URL(req.url);
    const now = new Date().toISOString();
    const method = req.method;
    const path = url.pathname + url.search;

    // health checks / model listing — just forward, log briefly
    if (method !== "POST") {
      const r = await fetch(UP + path, { method, headers: strip(req.headers) });
      const t = await r.text();
      console.log(`\n==== ${now} ${method} ${path} -> ${r.status} ====`);
      console.log("UPSTREAM_BODY_HEAD:", t.slice(0, 300));
      return new Response(t, { status: r.status, headers: corse(r.headers) });
    }

    const body = await req.text();
    let summary = "(unparseable)";
    try {
      const j = JSON.parse(body);
      const tools = Array.isArray(j.tools)
        ? j.tools.map((t) => t.function?.name).filter(Boolean)
        : [];
      const msgs = Array.isArray(j.messages) ? j.messages : [];
      const lastUser = [...msgs].reverse().find((m) => m.role === "user");
      summary = JSON.stringify(
        {
          model: j.model,
          max_tokens: j.max_tokens,
          temperature: j.temperature,
          top_p: j.top_p,
          stream: j.stream,
          n: j.n,
          presence_penalty: j.presence_penalty,
          frequency_penalty: j.frequency_penalty,
          reasoning_effort: j.reasoning_effort,
          tools_count: tools.length,
          tools: tools,
          messages_count: msgs.length,
          last_user_role: lastUser?.role,
          last_user_len:
            typeof lastUser?.content === "string" ? lastUser.content.length : "(non-string)",
        },
        null,
        0,
      );
    } catch {
      summary = "(parse error) " + body.slice(0, 200);
    }

    console.log(`\n==== ${now} POST ${path} ====`);
    console.log("REQ_SUMMARY:", summary);

    const r = await fetch(UP + path, {
      method: "POST",
      headers: { ...strip(req.headers), authorization: "Bearer " },
      body,
    });
    const t = await r.text();
    // capture usage + finish_reason from SSE
    const fin = t.match(/finish_reason":"([^"]+)"/g);
    const usage = t.match(/"usage":\{[^}]*\}/);
    console.log(`UPSTREAM_STATUS: ${r.status}`);
    console.log("UPSTREAM_FINISH:", fin ? fin.join(",") : "(none)");
    console.log("UPSTREAM_USAGE:", usage ? usage[0] : "(none)");
    console.log("UPSTREAM_HEAD:", t.slice(0, 400));
    return new Response(t, { status: r.status, headers: corse(r.headers) });
  },
});

function strip(h) {
  const o = {};
  for (const [k, v] of h.entries()) o[k] = v;
  delete o["authorization"];
  delete o["host"];
  return o;
}
function corse(h) {
  const o = {};
  for (const [k, v] of h.entries()) o[k] = v;
  return o;
}
console.log("kilo-proxy listening on :18765 -> " + UP);
