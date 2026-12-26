# -*- coding: utf-8 -*-
"""后端 100 轮真实对话闭环测试（使用 LM Studio 本地模型）。

每轮通过 ``POST /api/console/chat`` 发送消息并流式收集完整助手回复，
然后调用 ``GET /chats/{id}`` 验证历史持久化完整（不丢、不渲染成 '…'）。
中途模拟"刷新"：用新连接读取同一会话历史，确认后端读回完整。
"""
import sys
import time
import json
import httpx

sys.stdout.reconfigure(encoding="utf-8")

BASE = "http://127.0.0.1:8665"
CHAT_URL = f"{BASE}/api/console/chat"
CHATS_URL = f"{BASE}/api/chats"
AGENT_ID = "default"
USER_ID = "loop100"
SESSION_ID = f"loop100-{int(time.time())}"

TOTAL_ROUNDS = int(sys.argv[1]) if len(sys.argv) > 1 else 100


def text_of(m):
    """提取前端消息格式（content 可能是 list[dict] 或 str）的纯文本。"""
    c = m.get("content") if isinstance(m, dict) else None
    if isinstance(c, list):
        return "".join(x.get("text", "") for x in c if isinstance(x, dict))
    if isinstance(c, str):
        return c
    return ""


def send_round(round_idx: int, max_retry: int = 3):
    """发送一轮对话，返回 (user_text, assistant_text, ok, info)。

    LM Studio 在长对话负载下偶发瞬态错误（Failed to resolve model metadata），
    重载后自愈。因此对 ERR/异常做最多 ``max_retry`` 次重试，避免单次瞬态
    错误浪费整轮。
    """
    user_text = f"第{round_idx}轮：请用一句话介绍你自己，并复述这是第{round_idx}轮。"
    body = {
        "input": [
            {"role": "user", "content": [{"type": "text", "text": user_text}]}
        ],
        "session_id": SESSION_ID,
        "user_id": USER_ID,
        "channel": "console",
        "stream": True,
    }
    last_err = ""
    for attempt in range(1, max_retry + 1):
        assistant_parts = []
        status_seen = set()
        try:
            client = httpx.Client(timeout=httpx.Timeout(connect=10, read=600, write=10, pool=10))
            with client.stream(
                "POST",
                CHAT_URL,
                headers={"Content-Type": "application/json", "X-Agent-Id": AGENT_ID},
                json=body,
            ) as r:
                if r.status_code != 200:
                    last_err = f"HTTP {r.status_code}"
                    continue
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        data = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    st = data.get("status")
                    if st:
                        status_seen.add(st)
                    for item in data.get("output", []):
                        if item.get("type") == "text":
                            assistant_parts.append(item.get("text", ""))
                        elif item.get("type") == "message":
                            for c in item.get("content", []):
                                if c.get("type") == "text":
                                    assistant_parts.append(c.get("text", ""))
                    err = data.get("error")
                    if err:
                        last_err = f"ERR {err}"
                        # 瞬态错误（模型元数据解析失败）重试
                        break
                else:
                    # 正常结束（未 break）视为成功
                    return user_text, "".join(assistant_parts), True, f"statuses={sorted(status_seen)}"
                # 走到这里说明 break（ERR）或 continue（HTTP != 200），重试
        except Exception as e:  # noqa: BLE001
            last_err = f"EXC {type(e).__name__}: {e}"
        if attempt < max_retry:
            time.sleep(5)
    return user_text, "".join(assistant_parts), False, last_err


def load_history():
    """读取会话历史，返回 (messages, ok, err)。"""
    try:
        with httpx.Client(timeout=30) as client:
            r = client.get(
                f"{CHATS_URL}/{SESSION_ID}",
                params={"user_id": USER_ID, "channel": "console"},
            )
            if r.status_code != 200:
                return None, False, f"HTTP {r.status_code}"
            data = r.json()
        # data 可能是 {"history": [...]} 或 {"messages": [...]}
        msgs = data.get("history") or data.get("messages") or data.get("data") or []
        return msgs, True, ""
    except Exception as e:  # noqa: BLE001
        return None, False, f"EXC {type(e).__name__}: {e}"


def main():
    print(f"SESSION_ID={SESSION_ID}")
    total_fail = 0
    consecutive_fail = 0
    for i in range(1, TOTAL_ROUNDS + 1):
        t0 = time.time()
        user_text, assistant_text, ok, info = send_round(i)
        dt = time.time() - t0
        if not ok:
            total_fail += 1
            consecutive_fail += 1
            print(f"[ROUND {i}] FAIL ({dt:.1f}s): {info}")
            print(f"    user: {user_text[:80]}")
            # 瞬态错误（如 LM Studio 偶发元数据解析失败）通常自愈，
            # 仅当连续失败过多时才停止，避免浪费整轮测试
            if consecutive_fail >= 10:
                print("连续失败过多，停止。")
                break
            continue
        consecutive_fail = 0
        # 校验助手文本非空且含轮次关键字（粗校验，忽略空格）
        has_round = f"第{i}轮" in assistant_text.replace(" ", "")
        flag = "" if (assistant_text.strip() and has_round) else "  ⚠内容疑似不全"
        print(f"[ROUND {i}] OK ({dt:.1f}s) len={len(assistant_text)}{flag} | {assistant_text[:60]!r}")
        # 每 10 轮校验持久化
        if i % 10 == 0:
            msgs, ok2, err2 = load_history()
            if not ok2:
                print(f"    [PERSIST CHECK] FAIL 读取历史: {err2}")
                total_fail += 1
            else:
                # 真实的助手回复是 role==assistant 且 type==message
                real_assist = [
                    m for m in msgs
                    if isinstance(m, dict)
                    and m.get("role") == "assistant"
                    and m.get("type") == "message"
                ]
                real_user = [
                    m for m in msgs
                    if isinstance(m, dict)
                    and m.get("role") == "user"
                    and m.get("type") == "message"
                ]
                # 助手回复不应有任何 content 为空（否则会渲染成 '…'）
                empty_assist = [
                    m for m in real_assist
                    if not text_of(m).strip()
                ]
                ok_persist = (len(real_assist) == i) and (len(empty_assist) == 0)
                print(f"    [PERSIST CHECK] 真实助手回复={len(real_assist)}/{i} "
                      f"真实用户={len(real_user)} 空助手={len(empty_assist)} "
                      f"-> {'OK' if ok_persist else '⚠不匹配/有空消息'}")
                sys.stdout.flush()
    # 最终刷新读回校验
    msgs, ok2, err2 = load_history()
    if ok2 and isinstance(msgs, list):
        real_assist = [m for m in msgs if isinstance(m, dict) and m.get("role") == "assistant" and m.get("type") == "message"]
        real_user = [m for m in msgs if isinstance(m, dict) and m.get("role") == "user" and m.get("type") == "message"]
        print(f"FINAL: 真实助手回复={len(real_assist)}/{TOTAL_ROUNDS} 真实用户={len(real_user)}")
    else:
        print(f"FINAL: 刷新读回失败 {err2}")
    print(f"DONE. 失败轮数={total_fail}")


if __name__ == "__main__":
    main()
