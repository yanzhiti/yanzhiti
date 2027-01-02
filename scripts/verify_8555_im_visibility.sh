#!/usr/bin/env bash
# verify_8555_im_visibility.sh
#
# 验证「IM 渠道（群）里的消息在 8555 前端的会话列表里是否可见、历史是否读得出」。
#
# 依据的现有链路（D:/项目/YANZHITI/backend）：
#   渠道入站 -> channels/base.py:543 _consume_with_tracker
#            -> chat_manager.get_or_create_chat(session_id, user_id, channel)
#            -> chats.json 里多出一条 channel=<渠道> 的 ChatSpec
#   落盘     -> hooks/session/session_hook.py:78 SessionSaveHook
#            -> sessions/{channel}/{user}_{session}.json
#   列表     -> GET {api}/api/chats             （channel 为可选过滤，不传=全部）
#   历史     -> GET {api}/api/chats/{chat_id}
# 前端（console）实际调用：listChats() 不带 channel 参数。
#
# 本脚本只读，不改任何数据。退出码：
#   0 = PASS     非 console 会话在列表中，且历史里有消息
#   3 = PARTIAL  列表里能看到会话，但历史为空
#   4 = FAIL     列表里没有任何非 console 会话（或未命中 --channel）
#   2 = 环境/接口错误（连不上、401、404 等）
#
# 用法：
#   bash scripts/verify_8555_im_visibility.sh
#   bash scripts/verify_8555_im_visibility.sh --api http://127.0.0.1:18092 --token XXX --agent <agentId>
#   bash scripts/verify_8555_im_visibility.sh --channel wecom --limit 10
#   bash scripts/verify_8555_im_visibility.sh --id <chat_uuid或session_id>
#   bash scripts/verify_8555_im_visibility.sh --self-test     # 不联网，验证脚本自身解析逻辑
#
set -uo pipefail
export PYTHONUTF8=1

WEB="${VERIFY_WEB:-http://127.0.0.1:8555}"
API="${VERIFY_API:-}"
TOKEN="${YANZHITI_TOKEN:-}"
AGENT="${YANZHITI_AGENT:-}"
CHANNEL=""
CHAT_ID=""
LIMIT=5
PREVIEW=3
TIMEOUT=8
SELF_TEST=0

usage() {
  sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --web) WEB="${2:-}"; shift 2 ;;
    --api) API="${2:-}"; shift 2 ;;
    --token) TOKEN="${2:-}"; shift 2 ;;
    --agent) AGENT="${2:-}"; shift 2 ;;
    --channel) CHANNEL="${2:-}"; shift 2 ;;
    --id) CHAT_ID="${2:-}"; shift 2 ;;
    --limit) LIMIT="${2:-5}"; shift 2 ;;
    --preview) PREVIEW="${2:-3}"; shift 2 ;;
    --timeout) TIMEOUT="${2:-8}"; shift 2 ;;
    --self-test) SELF_TEST=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数: $1（--help 查看用法）"; exit 2 ;;
  esac
done

WEB="${WEB%/}"
if [ -z "$API" ]; then
  API="$WEB/api"
else
  API="${API%/}"
  case "$API" in
    */api) ;;
    *) API="$API/api" ;;
  esac
fi

BASE_TMP="${TMPDIR:-${TEMP:-/tmp}}"
BASE_TMP="${BASE_TMP//\\//}"
BASE_TMP="${BASE_TMP%/}"
TMP="$BASE_TMP/verify8555.$$"
mkdir -p "$TMP" || { echo "无法创建临时目录: $TMP"; exit 2; }
cleanup() { [ -d "$TMP" ] && rm -rf "$TMP" 2>/dev/null; }
trap cleanup EXIT

say() { printf '%s\n' "$*"; }

HDR=(-H "Accept: application/json")
[ -n "$TOKEN" ] && HDR+=(-H "Authorization: Bearer $TOKEN")
[ -n "$AGENT" ] && HDR+=(-H "X-Agent-Id: $AGENT")

# ---------------------------------------------------------------- python 片段
# PY_SUMMARY <channel_filter> <limit>   统计 + 打印非 console 会话表
PY_SUMMARY=$(cat <<'PY'
import json, sys
raw = sys.stdin.read()
target = sys.argv[1] if len(sys.argv) > 1 else ""
limit = int(sys.argv[2]) if len(sys.argv) > 2 else 5
try:
    chats = json.loads(raw)
except Exception:
    print("  [FAIL] 返回不是合法 JSON，前 200 字符: " + raw[:200].replace("\n", " "))
    sys.exit(1)
if isinstance(chats, dict):
    chats = chats.get("chats") or chats.get("data") or []
counts = {}
for c in chats:
    ch = c.get("channel") or ""
    counts[ch] = counts.get(ch, 0) + 1
print("  HTTP 200，共 %d 条会话" % len(chats))
print("  按 channel 分布: " + (", ".join("%s=%d" % (k or "<empty>", v) for k, v in sorted(counts.items(), key=lambda kv: -kv[1])) or "(空)"))
cands = [c for c in chats if (c.get("channel") or "") not in ("", "console")]
if target:
    cands = [c for c in cands if (c.get("channel") or "") == target]
print("  非 console 会话: %d 条%s" % (len(cands), ("（筛选 channel=%s）" % target) if target else ""))
if cands:
    print("  %-10s %-10s %-34s %-20s %s" % ("ID", "CHANNEL", "SESSION_ID", "UPDATED_AT", "NAME"))
    for c in cands[:limit]:
        sid = c.get("session_id") or ""
        name = (c.get("name") or "").replace("\n", " ")[:28]
        print("  %-10s %-10s %-34s %-20s %s" % (
            (c.get("id") or "")[:8], c.get("channel") or "", sid[:34],
            (c.get("updated_at") or "")[:19].replace("T", " "), name))
    if len(cands) > limit:
        print("  ... 其余 %d 条省略（--limit 调整）" % (len(cands) - limit))
PY
)

# PY_IDS <channel_filter> <limit>   输出待检查候选（TSV: id \t channel \t session_id）
PY_IDS=$(cat <<'PY'
import json, sys
target = sys.argv[1] if len(sys.argv) > 1 else ""
limit = int(sys.argv[2]) if len(sys.argv) > 2 else 5
chats = json.loads(sys.stdin.read())
if isinstance(chats, dict):
    chats = chats.get("chats") or chats.get("data") or []
cands = [c for c in chats if (c.get("channel") or "") not in ("", "console")]
if target:
    cands = [c for c in cands if (c.get("channel") or "") == target]
cands.sort(key=lambda c: c.get("updated_at") or "", reverse=True)
for c in cands[:limit]:
    print("\t".join([c.get("id") or c.get("session_id") or "", c.get("channel") or "", c.get("session_id") or ""]))
PY
)

# PY_HIST <channel> <chat_id> <preview_n>   打印单会话历史摘要（末行带 __MSG_COUNT__）
PY_HIST=$(cat <<'PY'
import json, sys
chan = sys.argv[1] if len(sys.argv) > 1 else "?"
cid = sys.argv[2] if len(sys.argv) > 2 else "?"
n = int(sys.argv[3]) if len(sys.argv) > 3 else 3
raw = sys.stdin.read()
try:
    d = json.loads(raw)
except Exception:
    print("    [FAIL] 历史返回不是 JSON，前 160 字符: " + raw[:160].replace("\n", " "))
    sys.exit(1)
msgs = d.get("messages") or []

def text_of(m):
    c = m.get("content")
    if isinstance(c, str):
        return c
    out = []
    if isinstance(c, list):
        for p in c:
            if isinstance(p, dict):
                if p.get("text"):
                    out.append(str(p.get("text")))
                elif p.get("type"):
                    out.append("<%s>" % p.get("type"))
            elif isinstance(p, str):
                out.append(p)
    return " ".join(out)

print("    会话 %s | channel=%s | status=%s | 消息 %d 条" % (cid[:8], chan, d.get("status") or "?", len(msgs)))
if not msgs:
    print("    (空历史：列表里有这条，但 (session_id,user_id,channel) 对应的 session 文件没有内容)")
else:
    for m in msgs[-n:]:
        t = text_of(m).replace("\n", " ").strip()
        if len(t) > 80:
            t = t[:80] + "…"
        print("    [%s] %s" % (m.get("role") or m.get("type") or "?", t))
print("__MSG_COUNT__=%d" % len(msgs))
PY
)

# ---------------------------------------------------------------- self-test
if [ "$SELF_TEST" = "1" ]; then
  cat > "$TMP/chats.json" <<'JSON'
[
  {"id":"c0000000-0000-0000-0000-000000000001","name":"控制台会话","session_id":"console:u1","user_id":"u1","channel":"console","updated_at":"2027-01-02T05:00:00Z"},
  {"id":"w0000000-0000-0000-0000-000000000002","name":"报销标准咨询","session_id":"wecom:group_42","user_id":"zhangsan","channel":"wecom","updated_at":"2027-01-02T06:10:00Z"}
]
JSON
  cat > "$TMP/hist_ok.json" <<'JSON'
{"status":"idle","messages":[
  {"role":"user","content":[{"type":"text","text":"群里问一句：出差报销标准是多少？"}]},
  {"role":"assistant","content":[{"type":"text","text":"按差旅制度，一线城市住宿 600/晚。"}]}
]}
JSON
  cat > "$TMP/hist_empty.json" <<'JSON'
{"status":"idle","messages":[]}
JSON
  ok=0
  out1=$(cat "$TMP/chats.json" | python -c "$PY_SUMMARY" "" "5") || ok=1
  echo "$out1"
  echo "$out1" | grep -q "非 console 会话: 1 条" || ok=1
  ids=$(cat "$TMP/chats.json" | python -c "$PY_IDS" "wecom" "5")
  echo "[self-test] candidates: $(echo "$ids" | tr '\t' ' ')"
  echo "$ids" | grep -q "^w0000000" || ok=1
  out2=$(cat "$TMP/hist_ok.json" | python -c "$PY_HIST" "wecom" "w0000000" "3")
  echo "$out2"
  echo "$out2" | grep -q "^__MSG_COUNT__=2$" || ok=1
  out3=$(cat "$TMP/hist_empty.json" | python -c "$PY_HIST" "wecom" "w0000000" "3")
  echo "$out2" | grep -q "报销标准" || ok=1
  echo "$out3" | grep -q "^__MSG_COUNT__=0$" || ok=1
  if [ "$ok" = "0" ]; then echo "[self-test] PASS"; exit 0; else echo "[self-test] FAIL"; exit 1; fi
fi

# ---------------------------------------------------------------- 0 头部
say "== 8555 IM 可见性验证 =="
say "  web: $WEB"
say "  api: $API"
[ -n "$AGENT" ] || say "  提示: 未指定 --agent（X-Agent-Id）。多 agent 场景下，若 8555 当前选中的不是默认 agent，结果可能假阴性（会话列表按 agent workspace 隔离）。"
[ -n "$TOKEN" ] || say "  提示: 未指定 --token（Authorization: Bearer）。后端开鉴权时 /api/chats 会 401。"
[ -n "$CHANNEL" ] && say "  范围: 只看 channel=$CHANNEL"

# ---------------------------------------------------------------- 1 连通性
say ""
say "[1/4] 前端连通性  GET $WEB/"
rc=0
code=$(curl -sS -m "$TIMEOUT" -o "$TMP/web.html" -w '%{http_code}' "$WEB/" 2>"$TMP/curl.err") || rc=$?
if [ "$rc" -ne 0 ]; then
  say "  [FAIL] 连不上 8555: $(head -1 "$TMP/curl.err" | tr -d '\r')"
  say "         → 8555 当前没有监听或拒绝连接；先把 8555 拉起来再跑。"
  exit 2
fi
title=$(grep -io '<title>[^<]*' "$TMP/web.html" 2>/dev/null | head -1 | sed 's/<[Tt][Ii][Tt][Ll][Ee]>//' | tr -d '\r')
say "  OK  HTTP $code${title:+  title=$title}"

# ---------------------------------------------------------------- 2 API 探活
say ""
say "[2/4] API 探活  GET $API/healthz"
rc=0
code=$(curl -sS -m "$TIMEOUT" -o "$TMP/health.json" -w '%{http_code}' "${HDR[@]}" "$API/healthz" 2>"$TMP/curl.err") || rc=$?
if [ "$rc" -ne 0 ]; then
  say "  [FAIL] 连不上 API: $(head -1 "$TMP/curl.err" | tr -d '\r')"
  say "         → 8555 的前端可能没有反代 /api，或后端在别的端口：请加 --api http://127.0.0.1:<后端端口>"
  exit 2
fi
say "  HTTP $code  $(head -c 120 "$TMP/health.json" | tr -d '\n')"

# ---------------------------------------------------------------- 3 会话列表
say ""
say "[3/4] 会话列表  GET $API/chats"
rc=0
code=$(curl -sS -m "$TIMEOUT" -o "$TMP/chats.json" -w '%{http_code}' "${HDR[@]}" "$API/chats" 2>"$TMP/curl.err") || rc=$?
if [ "$rc" -ne 0 ]; then
  say "  [FAIL] 请求失败: $(head -1 "$TMP/curl.err" | tr -d '\r')"
  exit 2
fi
case "$code" in
  200) ;;
  401|403)
    say "  [FAIL] HTTP $code 未鉴权/无权限：加 --token <Bearer token>（浏览器 localStorage 的 yanzhiti_auth_token）"
    exit 2 ;;
  404)
    say "  [FAIL] HTTP 404：$API/chats 不存在。这个 8555 可能不是本仓 console 这套接口，或 --api 基址不对（应为 <host:port>/api）"
    say "         返回: $(head -c 160 "$TMP/chats.json" | tr -d '\n')"
    exit 2 ;;
  *)
    say "  [FAIL] HTTP $code: $(head -c 200 "$TMP/chats.json" | tr -d '\n')"
    exit 2 ;;
esac

cat "$TMP/chats.json" | python -c "$PY_SUMMARY" "$CHANNEL" "$LIMIT" || exit 2
say ""
say "  对比：GET /chats?channel=console 的条数"
rc=0
code2=$(curl -sS -m "$TIMEOUT" -o "$TMP/console.json" -w '%{http_code}' "${HDR[@]}" "$API/chats?channel=console" 2>/dev/null) || rc=$?
if [ "$rc" -eq 0 ] && [ "$code2" = "200" ]; then
  n_console=$(cat "$TMP/console.json" | python -c "import json,sys
try:
    d=json.load(sys.stdin)
    print(len(d) if isinstance(d,list) else len(d.get('chats') or []))
except Exception:
    print('?')")
  n_all=$(cat "$TMP/chats.json" | python -c "import json,sys
try:
    d=json.load(sys.stdin)
    print(len(d) if isinstance(d,list) else len(d.get('chats') or []))
except Exception:
    print('?')")
  say "    channel=console: $n_console 条 / 全部: $n_all 条"
  if [ "$n_console" != "$n_all" ]; then
    say "    （两者不等：列表里混有非 console 会话）"
  else
    say "    （两者相等：列表里只有 console 会话）"
  fi
else
  say "    查询失败（HTTP ${code2:-?}），跳过该对比"
fi

# ---------------------------------------------------------------- 4 会话历史
say ""
say "[4/4] 会话历史  GET $API/chats/{id}"
if [ -n "$CHAT_ID" ]; then
  CAND=$(printf '%s\t%s\t%s\n' "$CHAT_ID" "?" "")
else
  CAND=$(cat "$TMP/chats.json" | python -c "$PY_IDS" "$CHANNEL" "$LIMIT")
fi

total=0
withmsg=0
empty=0
while IFS=$'\t' read -r cid cchan csess; do
  [ -z "${cid:-}" ] && continue
  total=$((total + 1))
  rc=0
  code=$(curl -sS -m "$TIMEOUT" -o "$TMP/hist.json" -w '%{http_code}' "${HDR[@]}" "$API/chats/$cid" 2>"$TMP/curl.err") || rc=$?
  if [ "$rc" -ne 0 ]; then
    say "  [FAIL] 会话 $cid 请求失败: $(head -1 "$TMP/curl.err" | tr -d '\r')"
    continue
  fi
  if [ "$code" != "200" ]; then
    say "  [WARN] 会话 ${cid:0:8} HTTP $code: $(head -c 160 "$TMP/hist.json" | tr -d '\n')"
    empty=$((empty + 1))
    continue
  fi
  OUT=$(cat "$TMP/hist.json" | python -c "$PY_HIST" "$cchan" "$cid" "$PREVIEW")
  printf '%s\n' "$OUT" | grep -v '^__MSG_COUNT__='
  cnt=$(printf '%s\n' "$OUT" | sed -n 's/^__MSG_COUNT__=\([0-9][0-9]*\)$/\1/p' | tail -1)
  if [ -n "$cnt" ] && [ "$cnt" -gt 0 ]; then
    withmsg=$((withmsg + 1))
  else
    empty=$((empty + 1))
  fi
done <<< "$CAND"

# ---------------------------------------------------------------- 结论
say ""
say "== 结论 =="
if [ "$total" -eq 0 ]; then
  say "  RESULT: FAIL —— 没有可检查的非 console 会话。"
  if [ -n "$CHANNEL" ]; then
    say "  · 指定 channel=$CHANNEL 未命中；去掉 --channel 先看全局 channel 分布。"
  fi
  say "  · 可能原因 1：渠道从未收到过消息（先往测试群 @ 机器人发一句再看）。"
  say "  · 可能原因 2：渠道挂在别的 agent 上，与本次查询的 workspace 不同（补 --agent <agentId>）。"
  say "  · 可能原因 3：这个 8555 的前端默认带 channel=console 过滤（本仓 console 不带，但你线上版本可能不同）。"
  exit 4
elif [ "$withmsg" -gt 0 ]; then
  say "  RESULT: PASS —— 群/渠道消息在 8555 的会话列表可见，历史可读（$withmsg/$total 条非空）。"
  exit 0
else
  say "  RESULT: PARTIAL —— 列表能看到 $total 条非 console 会话，但历史全空。"
  say "  · 列表来自 chats.json；历史来自 (session_id,user_id,channel) 对应的 session 文件（sessions/{channel}/）。"
  say "  · 重点核对 chat 记录里的 (session_id,user_id,channel) 三元组与磁盘上的 session 文件是否对得上。"
  exit 3
fi
