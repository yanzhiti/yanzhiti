// Test convertMessages logic
const msgs = [
  {
    id: 'msg0',
    role: 'system',
    type: 'message',
    content: [{ type: 'text', text: '<system-hint>\n[Growth Lens Review...]\n</system-hint>' }],
    metadata: {
      original_id: 'cc0d628dd7fd4c47b8f17b6e1cc811d3',
      original_name: 'system',
      metadata: { yanzhiti_tag: 'yanzhiti_growth_guidance_hint' },
      timestamp: '2026-08-18T11:56:45.571351+08:00',
    },
  },
  {
    id: 'msg1',
    role: 'user',
    type: 'message',
    content: [{ type: 'text', text: '测试' }],
    metadata: { timestamp: '2026-08-18T11:56:46+08:00' },
  },
  {
    id: 'msg2',
    role: 'assistant',
    type: 'reasoning',
    content: [{ type: 'text', text: '用户发来测试...' }],
    metadata: { timestamp: '2026-08-18T11:56:47+08:00' },
  },
  {
    id: 'msg3',
    role: 'assistant',
    type: 'message',
    content: [{ type: 'text', text: '好的，我已准备好尝试。' }],
    metadata: { timestamp: '2026-08-18T11:56:48+08:00' },
  },
];

// Simulate convertMessages
const ROLE_USER = 'user';
const result = [];
let i = 0;
while (i < msgs.length) {
  if (msgs[i].role === ROLE_USER) {
    // push user card
    result.push({ code: 'UserCard', data: { input: msgs[i].content[0].text } });
    i++;
  } else {
    const outputMsgs = [];
    while (i < msgs.length && msgs[i].role !== ROLE_USER) {
      // Skip reasoning
      if (msgs[i].type === 'reasoning') {
        i++;
        continue;
      }
      // Skip system hint
      const meta = msgs[i].metadata;
      const innerMeta = meta?.metadata;
      if (msgs[i].role === 'system' && innerMeta && typeof innerMeta === 'object' && 'yanzhiti_tag' in innerMeta) {
        i++;
        continue;
      }
      outputMsgs.push(msgs[i]);
      i++;
    }
    if (outputMsgs.length) {
      result.push({ code: 'ResponseCard', data: { output: outputMsgs } });
    }
  }
}

console.log('Result cards:');
result.forEach((c, idx) => {
  console.log(`  [${idx}] code=${c.code}`);
  if (c.code === 'UserCard') {
    console.log(`       text=${c.data.input}`);
  } else {
    console.log(`       output=${JSON.stringify(c.data.output.map(m => m.content?.[0]?.text || ''))}`);
  }
});
console.log(`\nTotal cards: ${result.length}`);
