// Test convertMessages logic with role=user hint
const msgs = [
  {
    id: 'msg0',
    role: 'user',  // <-- NOTE: role is 'user', not 'system'!
    type: 'message',
    content: [{ type: 'text', text: '<system-hint>\n[Growth Lens Review...]\n</system-hint>' }],
    metadata: {
      metadata: { yanzhiti_tag: 'yanzhiti_growth_guidance_hint' },
      timestamp: '2026-08-22T08:48:46+08:00',
    },
  },
  {
    id: 'msg1',
    role: 'user',
    type: 'message',
    content: [{ type: 'text', text: '测试' }],
    metadata: { timestamp: '2026-08-22T08:48:47+08:00' },
  },
  {
    id: 'msg2',
    role: 'assistant',
    type: 'reasoning',
    content: [{ type: 'text', text: '用户发来测试...' }],
    metadata: { timestamp: '2026-08-22T08:48:48+08:00' },
  },
  {
    id: 'msg3',
    role: 'assistant',
    type: 'message',
    content: [{ type: 'text', text: '收到 Growth Lens Review 系统提示...' }],
    metadata: { timestamp: '2026-08-22T08:48:49+08:00' },
  },
];

// Simulate the NEW convertMessages logic
const ROLE_USER = 'user';
const result = [];
let i = 0;
while (i < msgs.length) {
  // NEW: Skip tagged messages regardless of role
  const meta0 = msgs[i].metadata;
  const innerMeta0 = meta0?.metadata;
  if (innerMeta0 && typeof innerMeta0 === 'object' && 'yanzhiti_tag' in innerMeta0) {
    i++;
    continue;
  }

  if (msgs[i].role === ROLE_USER) {
    result.push({ code: 'UserCard', data: { input: msgs[i].content[0].text } });
    i++;
  } else {
    const outputMsgs = [];
    while (i < msgs.length && msgs[i].role !== ROLE_USER) {
      if (msgs[i].type === 'reasoning') { i++; continue; }
      const meta = msgs[i].metadata;
      const innerMeta = meta?.metadata;
      if (innerMeta && typeof innerMeta === 'object' && 'yanzhiti_tag' in innerMeta) { i++; continue; }
      outputMsgs.push(msgs[i]);
      i++;
    }
    if (outputMsgs.length) {
      result.push({ code: 'ResponseCard', data: { output: outputMsgs } });
    }
  }
}

console.log('Result cards (NEW logic):');
result.forEach((c, idx) => {
  console.log(`  [${idx}] code=${c.code}`);
  if (c.code === 'UserCard') {
    console.log(`       text=${c.data.input}`);
  } else {
    console.log(`       output=${JSON.stringify(c.data.output.map(m => m.content?.[0]?.text || ''))}`);
  }
});
console.log(`\nTotal cards: ${result.length}`);
console.log('\nExpected: 2 cards (UserCard "测试" + ResponseCard)');
