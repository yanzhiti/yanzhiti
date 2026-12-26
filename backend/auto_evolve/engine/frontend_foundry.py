# -*- coding: utf-8 -*-
"""前端自进化通道（Frontend Foundry）—— 让引擎自己诊断并重构 console/。

与 Python 引擎的 12 门管线隔离，使用前端自己的可执行验收门：
  * tsc -b --noEmit：错误数不得增加（差分门，容忍存量债务）；
  * vitest run：相关用例 + 自进化新增用例必须全绿；
  * 真实净代码 diff（不得纯注释/空白/等价改写）；
  * 写前 git 检查点，失败自动回滚。

任务来源：``auto_evolve/engine/data/frontend_mission.json``（由用户/导师下发，
不会被 mentor_goal 的「单文件成功即交付」机制误清）。

DGM 式闭环：读自身代码与评估输出 → 诊断问题 → 小步补丁 → 真实验收 → 归档，
下一轮带着上一轮诊断继续，直至任务被标记为完成或人工叫停。
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("yzt.engine.frontend_foundry")

ROOT = Path(__file__).resolve().parents[2]
CONSOLE = ROOT / "console"
SRC = CONSOLE / "src"
DATA_DIR = Path(__file__).resolve().parent / "data"
MISSION_PATH = DATA_DIR / "frontend_mission.json"
LEDGER_PATH = DATA_DIR / "frontend_foundry.jsonl"
REPORT_PATH = DATA_DIR / "frontend_diagnosis.md"
ALLOWED_PREFIX = "console/src/"
MAX_FILE_BYTES = 400_000
MAX_PATCH_LINES = 180

# 关键线索文件（给诊断器起步，不限制它自己继续探索）
SEED_FILES = (
    "console/src/utils/sse.ts",
    "console/src/pages/Chat/hooks/useChatFetch.ts",
    "console/src/components/chatRuntime/RuntimeWebUI.tsx",
    "console/src/pages/Settings/RSI/index.tsx",
    "console/src/pages/Settings/RSI/EvolutionConsole.tsx",
    "console/src/api/modules/rsi.ts",
    "console/src/api/modules/chat.ts",
)
VITEST_BIN = CONSOLE / "node_modules" / ".bin" / "vitest.cmd"
TSC_BIN = CONSOLE / "node_modules" / ".bin" / "tsc.cmd"
VITE_BIN = CONSOLE / "node_modules" / ".bin" / "vite.cmd"
TS_ERROR_RE = re.compile(r"^.+?\((\d+),(\d+)\): error (TS\d+):", re.M)
#: 语法错误码（TS1005/TS1109/TS1128 等 TS1xxx）：一旦出现就是「文件级不可用」，
#: 哪怕错误总数没变也必须拒绝。实测教训（2026-12-25 21:25）：文件带语法错后
#: tsc 只报语法错、不再报该文件语义错 → 总数 4→4 看似不变，门限被蒙蔽，
#: 后续 4 笔补丁全部“通过”却把前端构建弄挂（import 不存在的 ./rsi、组件重复声明）。
SYNTAX_ERROR_RE = re.compile(r"error TS1\d{3}:")


def _error_key(line: str) -> str:
    """错误身份：文件 + 错误码（行号会随补丁滑动，不计）。"""
    m = TS_ERROR_RE.match(line)
    if not m:
        return line[:120]
    head = line.split("(", 1)[0].strip()
    return f"{head}|{m.group(3)}"


def _new_errors_introduced(before: List[str], after: List[str]) -> List[str]:
    """after 中而 before 中没有的错误（按文件+错误码身份）。"""
    b = {_error_key(e) for e in before}
    return [e for e in after if _error_key(e) not in b]


def _syntax_errors(errs: List[str]) -> List[str]:
    return [e for e in errs if SYNTAX_ERROR_RE.search(e)]


def enabled() -> bool:
    return os.environ.get("YZT_FRONTEND_FOUNDRY", "1").strip() not in ("0", "false", "no")


def every_rounds() -> int:
    try:
        return max(1, int(os.environ.get("YZT_FRONTEND_FOUNDRY_EVERY", "4")))
    except ValueError:
        return 4


def load_mission() -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(MISSION_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not d or d.get("completed"):
        return None
    return d


def _append_ledger(rec: Dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with LEDGER_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def _safe_rel(rel: str) -> Optional[str]:
    r = str(rel or "").replace("\\", "/").lstrip("./")
    if not r.startswith(ALLOWED_PREFIX) or ".." in r.split("/"):
        return None
    if ".test." in r or r.endswith((".d.ts", ".css", ".json")):
        return None
    p = ROOT / r
    if not p.is_file() or p.stat().st_size > MAX_FILE_BYTES:
        return None
    return r


def _seed_index() -> str:
    """只给文件清单与行数，避免一次性喂 14K 字符撑爆输出预算。"""
    lines: List[str] = []
    for rel in SEED_FILES:
        p = ROOT / rel
        if p.is_file():
            lines.append(f"- {rel} ({len(p.read_text(encoding='utf-8', errors='replace').splitlines())} 行)")
    return "\n".join(lines)


def _recent_diagnosis() -> str:
    try:
        lines = LEDGER_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
        out: List[str] = []
        for line in lines[-12:]:
            d = json.loads(line)
            if d.get("diagnosis"):
                out.append(f"- [{d.get('round','')}] 诊断: {d['diagnosis'][:300]} → {d.get('file','')}")
            if d.get("status") != "adopted" and d.get("reason"):
                out.append(f"- [{d.get('round','')}] 被拒原因（勿重犯）: {str(d['reason'])[:260].replace(chr(10),' ')}")
        return "\n".join(out[-10:])
    except Exception:  # noqa: BLE001
        return ""


def _tsc_errors() -> Tuple[int, List[str]]:
    try:
        proc = subprocess.run(
            [str(TSC_BIN), "-b", "--noEmit"], cwd=str(CONSOLE),
            capture_output=True, text=True, timeout=180,
            env={**os.environ, "NODE_OPTIONS": "--max-old-space-size=4096"},
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        errs = [ln for ln in out.splitlines() if TS_ERROR_RE.match(ln)]
        return len(errs), errs[:40]
    except Exception as exc:  # noqa: BLE001
        return -1, [f"tsc 执行异常: {exc}"]


def _vitest() -> Tuple[bool, str]:
    try:
        cmd = [str(VITEST_BIN), "run", "src/utils/sse.test.ts",
               "src/api/modules/chat.test.ts", "--reporter=dot"]
        proc = subprocess.run(
            cmd, cwd=str(CONSOLE), capture_output=True, text=True, timeout=240,
            env={**os.environ, "NODE_OPTIONS": "--max-old-space-size=4096"},
        )
        return proc.returncode == 0, (proc.stdout + "\n" + proc.stderr)[-1500:]
    except Exception as exc:  # noqa: BLE001
        return False, f"vitest 执行异常: {exc}"


def _vite_build() -> Tuple[bool, str]:
    """落袋后重建 console/dist，使 8665 服务立刻提供新前端（跳过存量 tsc 错误）。"""
    try:
        proc = subprocess.run(
            [str(VITE_BIN), "build"], cwd=str(CONSOLE),
            capture_output=True, text=True, timeout=240,
            env={**os.environ, "NODE_OPTIONS": "--max-old-space-size=4096"},
        )
        return proc.returncode == 0, (proc.stdout + "\n" + proc.stderr)[-600:]
    except Exception as exc:  # noqa: BLE001
        return False, f"vite build 异常: {exc}"


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    s = (text or "").strip()
    m = re.search(r"```(?:json)?\s*\n(.*?)```", s, re.S)
    if m:
        s = m.group(1).strip()
    start = s.find("{")
    end = s.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(s[start:end + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _recent_files() -> str:
    try:
        lines = LEDGER_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
        out: List[str] = []
        for line in lines[-30:]:
            d = json.loads(line)
            if d.get("file") and d.get("status") == "adopted":
                out.append(f"{d['file']} ({d.get('diagnosis','')[:60]})")
        return "\n".join(out[-8:]) or "（无）"
    except Exception:  # noqa: BLE001
        return "（无）"


def _paths_hint() -> str:
    """目录/导入路径速查：实测模型反复凭空写 `./rsi`（不存在）而撞 TS2307。"""
    try:
        rs_dir = ROOT / "console" / "src" / "pages" / "Settings" / "RSI"
        names = sorted(p.name for p in rs_dir.glob("*.tsx"))[:12]
        return (
            "## 目录/导入路径速查（必须照实写 import，别凭空造路径）\n"
            "- console/src/pages/Settings/RSI/ 下的文件: " + ", ".join(names) + "\n"
            "- 从 console/src/pages/Settings/RSI/*.tsx 引 api 模块写: \"../../../api/modules/rsi\"\n"
            "- 同目录互引写: \"./EvolutionConsole\" ; 不要写 \"./rsi\"（该文件不在 RSI 目录里）\n"
        )
    except Exception:  # noqa: BLE001
        return ""


def _diagnose(llm, mission: Dict[str, Any], feedback: str = "") -> Optional[Dict[str, Any]]:
    """阶段 1：读自身代码线索，产出简短诊断 + 选定一个目标文件。"""
    fb = (
        f"\n## 本轮上一次尝试被拒的确切原因（必须避开）\n{feedback[:1200]}\n"
        "若是 tsc 新增错误：不要重复同样的改动，换一个更小的改法或换目标成员。\n"
        if feedback else ""
    )
    prompt = f"""你是 YANZHITI 前端的自进化重构智能体。请自己诊断问题，输出简短 JSON。

## 用户任务
{mission.get('goal','')[:600]}

## 既往诊断与被拒原因
{_recent_diagnosis() or '（无）'}
{fb}
## 已落袋改动（避免过度重复，请优先探索尚未改过的环节，尤其任务显示/进度/日志完整呈现）
{_recent_files()}

## 起步线索文件（可自行探索 console/src 其它文件）
{_seed_index()}

{_paths_hint()}
## 要求
只输出严格 JSON（≤ 250 字诊断），不要解释：
{{"diagnosis": "根因（指出文件/函数，聚焦流式输出或任务显示不全）", "file": "console/src/..."}}
"""
    try:
        obj = _extract_json(llm.chat(
            [{"role": "user", "content": prompt}], temperature=0.2, max_tokens=1200))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FrontendFoundry] 诊断调用失败: %s", exc)
        return None
    if not obj:
        return None
    rel = _safe_rel(obj.get("file", ""))
    if not rel:
        return None
    obj["file"] = rel
    return obj


def _plan_patch(llm, rel: str, diagnosis: str, feedback: str = "") -> Optional[Dict[str, Any]]:
    """阶段 2：只读目标文件的相关片段，产出精确文本替换补丁。"""
    fb = (
        f"\n## 上一轮被拒原因（必须避开，否则同样被拒）\n{feedback[:1000]}\n"
    ) if feedback else ""
    text = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    head = "\n".join(f"{i+1}: {ln}" for i, ln in enumerate(lines[:120]))
    # 按流式/任务关键词再补若干窗口，覆盖大文件中后段逻辑
    kw = re.compile(r"stream|sse|EventSource|getReader|read\(|slice\(-\|setSseLogs|lines\.push|EventStream|emit\(", re.I)
    hits = [i for i, ln in enumerate(lines) if kw.search(ln)]
    windows: List[str] = []
    shown = set(range(0, min(120, len(lines))))
    for i in hits[:8]:
        lo, hi = max(0, i - 12), min(len(lines), i + 18)
        if any(j in shown for j in range(lo, hi)):
            continue
        shown.update(range(lo, hi))
        windows.append("\n".join(f"{j+1}: {lines[j]}" for j in range(lo, hi)))
    snippet = head + "\n\n--- 相关片段 ---\n" + "\n...\n".join(windows)
    prompt = f"""为修复下述前端根因，请对**一个已存在文件**给出一个精确文本替换补丁。

## 诊断
{diagnosis[:500]}
## 文件 {rel} 前 220 行（带行号，仅作定位；old_text 写**不带行号**的原文）
{snippet[:10000]}

{fb}
{_paths_hint()}
## 硬性要求
- old_text 必须逐字符出现在该文件且唯一（从上面的行号内容中复制原文，去掉行号前缀）；
- 只改这一处，新增/修改行数 ≤ {MAX_PATCH_LINES}；
- 必须产生真实逻辑/行为改动，禁止纯注释、空白、格式化；
- 必须保持现有测试（尤其 src/utils/sse.test.ts 与 src/api/modules/chat.test.ts）全部通过；
- 不得改变已有公开函数的兼容行为（如 parseSSEEventLine 对裸 JSON 与 `data:` 前缀的解析）；
- 只输出严格 JSON，不要解释：
{{"old_text": "...", "new_text": "..."}}
"""
    try:
        obj = _extract_json(llm.chat(
            [{"role": "user", "content": prompt}], temperature=0.2, max_tokens=3500))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FrontendFoundry] 补丁调用失败: %s", exc)
        return None
    if not obj:
        return None
    old_t, new_t = str(obj.get("old_text") or ""), str(obj.get("new_text") or "")
    if not old_t.strip() or not new_t.strip() or old_t == new_t:
        return None
    if len(new_t.splitlines()) > MAX_PATCH_LINES:
        return None
    return {"file": rel, "old_text": old_t, "new_text": new_t}


def _diagnose_and_plan(llm, mission: Dict[str, Any], feedback: str = "") -> Optional[Dict[str, Any]]:
    diag = _diagnose(llm, mission, feedback=feedback)
    if not diag:
        return None
    patch = _plan_patch(llm, diag["file"], diag.get("diagnosis", ""), feedback=feedback)
    if not patch:
        return None
    patch["diagnosis"] = diag.get("diagnosis", "")
    return patch


def _apply_patch(rel: str, old_t: str, new_t: str) -> Tuple[bool, str, str]:
    p = ROOT / rel
    text = p.read_text(encoding="utf-8")
    cnt = text.count(old_t)
    if cnt != 1:
        return False, f"old_text 匹配 {cnt} 次（需唯一）", text
    updated = text.replace(old_t, new_t, 1)
    # 纯注释/空白变化拒绝
    strip_c = lambda s: "\n".join(
        ln for ln in s.splitlines() if ln.strip() and not ln.strip().startswith(("//", "/*", "*"))
    )
    if strip_c(text) == strip_c(updated):
        return False, "纯注释/空白改动（无实质代码差异）", text
    p.write_text(updated, encoding="utf-8")
    return True, "", text


def _rollback(rel: str, original: Optional[str] = None) -> None:
    """优先写回写前原文（不破坏工作树其它未提交改动），否则退回 git。"""
    try:
        if original is not None:
            (ROOT / rel).write_text(original, encoding="utf-8")
            return
        subprocess.run(["git", "checkout", "--", rel], cwd=str(ROOT),
                       capture_output=True, timeout=60)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FrontendFoundry] 回滚异常 %s: %s", rel, exc)


def run_once(llm, round_num: int = 0) -> Optional[Dict[str, Any]]:
    """跑一轮前端自进化：诊断 → 小步补丁 → 前端真验收 → 落袋/回滚。"""
    if not enabled():
        return None
    mission = load_mission()
    if mission is None:
        return None
    rec: Dict[str, Any] = {
        "ts": time.time(), "round": round_num, "status": "started",
        "mission": mission.get("goal", "")[:300],
    }
    try:
        base_err_n, base_errs = _tsc_errors()
        if base_err_n < 0:
            raise RuntimeError("tsc 基线不可用")
        feedback = ""
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            plan = _diagnose_and_plan(llm, mission, feedback=feedback)
            if plan is None:
                feedback = ("上一次输出没产出合法 JSON 精确补丁"
                            "（需 file/old_text/new_text），请重新输出严格 JSON。")
                continue
            rel, old_t, new_t = plan["file"], plan["old_text"], plan["new_text"]
            rec["file"] = rel
            rec["diagnosis"] = plan.get("diagnosis", "")[:1000]

            ok, why, original_text = _apply_patch(rel, old_t, new_t)
            if not ok:
                feedback = f"补丁无法应用：{why}。请给出唯一的 old_text（逐字符复制原文）"
                continue

            # 验收 1：tsc 不得新增错误（按文件+错误码身份，不信个数——
            # 实测计数会被「语法错接管语义错」蒙蔽，4→4 也能把构建弄挂）
            new_err_n, new_errs = _tsc_errors()
            if new_err_n < 0:
                _rollback(rel, original_text)
                feedback = "tsc 执行失败，本轮无法验收；请换个更小的改动重试"
                continue
            syntax = _syntax_errors(new_errs)
            introduced = _new_errors_introduced(base_errs, new_errs)
            if syntax or introduced:
                _rollback(rel, original_text)
                shown = (syntax or introduced)[:5]
                rec["tsc_errors"] = shown
                feedback = ("tsc 新增错误（必须消除）: " + " | ".join(e[:200] for e in shown)
                            + f" （总数 {base_err_n}→{new_err_n}）")
                continue
            # 验收 2：vitest 相关测试全绿
            v_ok, v_out = _vitest()
            if not v_ok:
                _rollback(rel, original_text)
                feedback = "vitest 失败: " + v_out[-400:]
                continue

            rec.update(status="adopted", tsc_errors_before=base_err_n,
                       tsc_errors_after=new_err_n,
                       vitest="passed", diagnostics=plan.get("diagnosis", "")[:1000])
            # 验收 3：vite 真构建（esbuild 解析依赖）。构建不过 → 回滚。
            # 实测 7048–7064 四笔「落袋」因这步只告警不回滚，把 RSI 页面改成 import
            # 不存在的 ./rsi + 组件重复声明，站点无法构建（dist 卡在 19:56）。
            b_ok, b_out = _vite_build()
            if not b_ok:
                _rollback(rel, original_text)
                feedback = "vite build 失败: " + b_out[-300:].replace(chr(10), " ")
                rec.update(status="rejected",
                           reason="vite build 失败: " + b_out[-400:].replace(chr(10), " "))
                continue
            rec["dist_build"] = "passed"
            _append_ledger(rec)
            # 把诊断与落地写进可读报告，方便人/引擎复盘
            try:
                REPORT_PATH.write_text(
                    "# 前端自进化诊断报告" + chr(10) + chr(10) + "任务：" + mission.get("goal", "") + chr(10) + chr(10)
                    + chr(10).join(
                        "## %s · %s · %s" % (r.get("ts", ""), r.get("status", ""), r.get("file", ""))
                        + chr(10) + str(r.get("diagnosis", "")) + chr(10)
                        for r in (json.loads(x) for x in LEDGER_PATH.read_text(encoding="utf-8").splitlines() if x.strip())
                    ),
                    encoding="utf-8",
                )
            except Exception:  # noqa: BLE001
                pass
            logger.info("[FrontendFoundry] 前端重构落袋: %s (tsc %d→%d, vitest passed)",
                        rel, base_err_n, new_err_n)
            return rec

        rec.update(status="rejected",
                   reason=f"{max_attempts} 次尝试均未通过验收；最后一次：{feedback[:400]}")
        _append_ledger(rec)
        return rec
    except Exception as exc:  # noqa: BLE001
        rec.update(status="error", reason=str(exc)[:500])
        _append_ledger(rec)
        logger.warning("[FrontendFoundry] 本轮异常: %s", exc)
        return rec
