# -*- coding: utf-8 -*-
"""UX 审计自主实践（固化为自进化引擎的一项可调度能力）。

把"前端体验巡检 → 检测三类体验缺陷 → 修复/产出修复候选"的方法论，
沉淀为引擎可直接调用、也能被 RSI 循环复用的自主实践：

    1. 确保 console 开发服务器在线（按需自起 vite，打完即关）；
    2. 运行 Playwright 审计脚本（console/ux_audit.mjs）遍历全部业务路由，
       在多种视口下检测：
         - horizontal-overflow   内容宽于视口但根节点 overflow:hidden（无横向滚动）
         - clipped-no-scroll     元素底部超出视口却找不到可滚动祖先（无滚动条被裁切）
         - fixed-overlay         position:fixed 大块压在视口中心（遮挡正文）
    3. 对「已验证安全」的修复模式直接应用（幂等，回归可自愈）；
       对未知问题产出「修复候选」落盘，供引擎热替换机制/人工采纳（只产候选、不直接热替换，
       与引擎安全契约一致）；
    4. 把本轮健康度写入运行日志，并可作为 D1 反馈回灌飞轮。

设计约定（与引擎一致）：
* 零三方依赖：仅用 Python 标准库；真实浏览器审计通过子进程调用 ``node`` 完成。
* 保守安全：直接自动修复仅限 KNOWN_FIXES 中人工验证过的模式；其余只产候选。
* 任何异常统一吞掉并打日志（no_raise），绝不影响调用方主流程。
* 数据落在 engine data_dir（可用 YZT_ENGINE_DATA 覆盖），不触碰仓库其他代码。

用法：
    # 作为库被引擎调用
    from auto_evolve.engine.ux_audit_practice import UXAuditPractice
    p = UXAuditPractice(data_dir)
    summary = p.run()

    # 也可独立运行（自起/自关 vite，产出候选并写日志）
    python -m auto_evolve.engine.ux_audit_practice
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
import urllib.request
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.ux_audit_practice")

#: 默认多分辨率（覆盖桌面标准/矮笔记本/小笔记本/移动端），逗号分隔 WxH。
DEFAULT_VIEWPORTS = "1440x900,1280x720,1024x768,390x844"

#: 已验证安全的自动修复（幂等）。每条 patch 在文件内做精确字符串替换；
#: 若 old 已不存在（说明已修或已演化），跳过——不会重复改、不会误改。
KNOWN_FIXES: dict[str, list[dict[str, str]]] = {
    "/code-graph": [
        {
            # 页面根 .page 用 height:100vh，但嵌在「视口−头部」的 .chatContent 里
            # → 比容器高 56px，底部图例/工具栏被裁切。改为 100% 填满内容区。
            "file": "src/pages/CodeGraph/index.module.less",
            "old": "  height: 100vh;\n  background: #0f1117;",
            "new": "  height: 100%;\n  min-height: 0;\n  background: #0f1117;",
            "desc": "code-graph 页面根 height:100vh 嵌在 100vh-header 容器内致底部裁切，改为 height:100%;min-height:0",
        },
    ],
}

#: 未知问题产出的修复候选落盘文件名（在 data_dir 下）。
CANDIDATES_FILE = "ux_fix_candidates.jsonl"
#: 本轮运行日志落盘文件名（在 data_dir 下）。
RUNS_FILE = "ux_audit_runs.jsonl"


class UXAuditPractice:
    """前端 UX 审计自主实践。

    Args:
        data_dir: 运行日志/候选落盘目录（默认 engine data_dir）。
        console_dir: console 前端根目录；默认按仓库结构自动推导（../../console）。
        node_bin: node 可执行名/路径（默认读 NODE_BIN 或 "node"）。
        audit_script: 审计脚本绝对/相对路径（默认 console_dir/ux_audit.mjs）。
        base_url: console 开发服务器地址（默认 YZT_DEV_URL 或 http://localhost:8655）。
        viewports: 逗号分隔的 WxH 列表（默认 YZT_UX_VIEWPORTS 或 DEFAULT_VIEWPORTS）。
        manage_server: 当 base_url 不可达时是否自起/自关 vite（默认 True）。
    """

    def __init__(
        self,
        data_dir: Optional[str] = None,
        console_dir: Optional[str] = None,
        node_bin: Optional[str] = None,
        audit_script: Optional[str] = None,
        base_url: Optional[str] = None,
        viewports: Optional[str] = None,
        manage_server: bool = True,
    ) -> None:
        #: 数据目录（落盘用）
        self.data_dir = data_dir or os.environ.get(
            "YZT_ENGINE_DATA",
            os.path.join(os.path.dirname(__file__), "data"),
        )
        #: console 前端根目录
        if console_dir:
            self.console_dir = console_dir
        else:
            env = os.environ.get("YZT_CONSOLE_DIR")
            self.console_dir = env or os.path.normpath(
                os.path.join(os.path.dirname(__file__), "..", "..", "console")
            )
        self.node_bin = node_bin or os.environ.get("NODE_BIN", "node")
        self.audit_script = audit_script or os.environ.get(
            "YZT_UX_AUDIT_SCRIPT"
        ) or os.path.join(self.console_dir, "ux_audit.mjs")
        self.base_url = base_url or os.environ.get(
            "YZT_DEV_URL", "http://localhost:8655"
        )
        self.viewports = viewports or os.environ.get(
            "YZT_UX_VIEWPORTS", DEFAULT_VIEWPORTS
        )
        self.manage_server = manage_server
        #: 最近一次运行摘要（供飞轮快照读取）
        self._last: dict[str, Any] = {}

    # ---------- 服务器自管理 ----------
    def _server_up(self) -> bool:
        try:
            with urllib.request.urlopen(self.base_url, timeout=2) as resp:
                return resp.status == 200
        except Exception:  # noqa: BLE001
            return False

    def _ensure_server(self) -> Optional[subprocess.Popen]:
        """确保开发服务器在线；不可达且 manage_server 时自起 vite，返回进程句柄（可能 None）。"""
        if self._server_up():
            return None
        if not self.manage_server:
            logger.warning("ux_audit: %s 不可达且 manage_server=False，跳过自起", self.base_url)
            return None
        vite = os.path.join(self.console_dir, "node_modules", "vite", "bin", "vite.js")
        if not os.path.exists(vite):
            logger.warning("ux_audit: 找不到 vite（%s），无法自起服务器", vite)
            return None
        try:
            proc = subprocess.Popen(
                [self.node_bin, vite, "--port", "8655", "--strictPort"],
                cwd=self.console_dir,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            logger.info("ux_audit: 已启动 vite (pid=%s)，等待就绪…", proc.pid)
            deadline = time.time() + 120
            while time.time() < deadline:
                if self._server_up():
                    logger.info("ux_audit: 服务器就绪 %s", self.base_url)
                    return proc
                time.sleep(2)
            logger.warning("ux_audit: vite 启动超时，审计可能失败")
            return proc  # 仍返回，由调用方在 finally 清理
        except Exception as exc:  # noqa: BLE001
            logger.warning("ux_audit: 自起 vite 失败: %s", exc)
            return None

    # ---------- 审计执行 ----------
    def _run_audit(self) -> tuple[int, str, str]:
        cmd = [self.node_bin, self.audit_script, self.base_url, self.viewports]
        logger.info("ux_audit: 运行 %s", " ".join(cmd))
        try:
            proc = subprocess.run(
                cmd,
                cwd=self.console_dir,
                capture_output=True,
                text=True,
                timeout=1800,
            )
            return proc.returncode, proc.stdout or "", proc.stderr or ""
        except Exception as exc:  # noqa: BLE001
            logger.warning("ux_audit: 子进程异常: %s", exc)
            return -1, "", str(exc)

    @staticmethod
    def _parse_report(console_dir: str) -> Optional[dict[str, Any]]:
        path = os.path.join(console_dir, "ux_audit_report.json")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception as exc:  # noqa: BLE001
            logger.warning("ux_audit: 读取报告失败: %s", exc)
            return None

    # ---------- 修复 ----------
    def _apply_known_fixes(self, apply: bool) -> list[dict[str, str]]:
        """对 KNOWN_FIXES 中已验证安全的模式做幂等精确替换。"""
        applied: list[dict[str, str]] = []
        for route, patches in KNOWN_FIXES.items():
            for p in patches:
                fpath = os.path.join(self.console_dir, p["file"])
                if not os.path.exists(fpath):
                    continue
                try:
                    with open(fpath, "r", encoding="utf-8") as fh:
                        content = fh.read()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("ux_audit: 读 %s 失败: %s", fpath, exc)
                    continue
                if p["old"] not in content:
                    # 已修复或已演化 → 跳过（幂等）
                    continue
                if not apply:
                    applied.append({"route": route, "file": p["file"], "status": "pending", "desc": p["desc"]})
                    continue
                new_content = content.replace(p["old"], p["new"], 1)
                try:
                    with open(fpath, "w", encoding="utf-8") as fh:
                        fh.write(new_content)
                    applied.append({"route": route, "file": p["file"], "status": "applied", "desc": p["desc"]})
                    logger.info("ux_audit: 已应用修复 %s @ %s", p["desc"], p["file"])
                except Exception as exc:  # noqa: BLE001
                    logger.warning("ux_audit: 写 %s 失败: %s", fpath, exc)
        return applied

    def _generate_candidates(self, routes_with_issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """对未知/未完全覆盖的问题产出修复候选（只落盘、不直接改源码，契合安全契约）。"""
        # 已被 KNOWN_FIXES 覆盖的路由集合
        covered = set(KNOWN_FIXES.keys())
        candidates: list[dict[str, Any]] = []
        for r in routes_with_issues:
            route = r.get("route", "")
            types = r.get("issues") or []
            if route in covered:
                continue
            suggestion = self._suggest_fix(route, types)
            cand = {
                "ts": _utc_now(),
                "route": route,
                "types": types,
                "suggestion": suggestion,
                "source": "ux_audit_practice",
                "adopted": False,
            }
            candidates.append(cand)
        if candidates:
            try:
                os.makedirs(self.data_dir, exist_ok=True)
                with open(os.path.join(self.data_dir, CANDIDATES_FILE), "a", encoding="utf-8") as fh:
                    for c in candidates:
                        fh.write(json.dumps(c, ensure_ascii=False) + "\n")
                logger.info("ux_audit: 产出 %d 条修复候选 -> %s", len(candidates), CANDIDATES_FILE)
            except Exception as exc:  # noqa: BLE001
                logger.warning("ux_audit: 写候选失败: %s", exc)
        return candidates

    @staticmethod
    def _suggest_fix(route: str, types: list[str]) -> str:
        """根据问题类型给出人类/RSI 可采纳的修复建议（通用方法论，不硬编码具体文件）。"""
        hints = []
        if "horizontal-overflow" in types:
            hints.append(
                "检查页面根/容器是否 height:100vh 或 overflow:hidden 导致横向裁切；"
                "长内容改用内部 overflow:auto 滚动，或改为 width:100%/min-width:0"
            )
        if "clipped-no-scroll" in types:
            hints.append(
                "某元素底部超出视口却无滚动祖先：把内容包进 .page-content/PageContainer 的 .body"
                "（overflow-y:auto），或页面根由 height:100vh 改为 height:100%;min-height:0"
            )
        if "fixed-overlay" in types:
            hints.append(
                "排除 antd 蒙层/弹窗 portal 误报后，检查 position:fixed 元素是否遮挡正文；"
                "非必要固定元素改为正常流或仅局部 sticky"
            )
        return "；".join(hints) or "人工复核该路由在各视口下的布局"

    # ---------- 主入口 ----------
    def run(self, apply_fixes: bool = True, generate_candidates: bool = True) -> dict[str, Any]:
        """跑一轮 UX 审计 + 修复/候选产出的完整实践。

        Returns:
            本轮摘要 dict（routes_scanned / routes_with_issues / issues_by_type /
            applied_fixes / candidates / success）。
        """
        server_proc = None
        try:
            server_proc = self._ensure_server()
            rc, _out, _err = self._run_audit()
            report = self._parse_report(self.console_dir)
            if report is None:
                summary = {
                    "success": False,
                    "error": "report-missing",
                    "audit_rc": rc,
                    "routes_scanned": 0,
                    "routes_with_issues": 0,
                    "issues_by_type": {},
                    "applied_fixes": [],
                    "candidates": [],
                    "ts": _utc_now(),
                }
                self._last = summary
                self._write_run_log(summary)
                return summary

            # 聚合：跨路由、跨视口的问题类型
            routes = report.get("routes", [])
            issues_by_type: dict[str, int] = {}
            routes_with_issues: list[dict[str, Any]] = []
            for r in routes:
                rtypes = set()
                for vp_issues in (r.get("byViewport") or {}).values():
                    for it in (vp_issues or []):
                        rtypes.add(it.get("type"))
                # 兼容旧格式（无 byViewport）
                for it in (r.get("issues") or []):
                    rtypes.add(it.get("type"))
                if rtypes:
                    routes_with_issues.append({"route": r.get("route", ""), "issues": sorted(rtypes)})
                for t in rtypes:
                    issues_by_type[t] = issues_by_type.get(t, 0) + 1

            applied = self._apply_known_fixes(apply_fixes)
            candidates = self._generate_candidates(routes_with_issues) if generate_candidates else []

            success = len(routes_with_issues) == 0
            summary = {
                "success": success,
                "base": report.get("base"),
                "viewports": [f"{v.get('w')}x{v.get('h')}" for v in (report.get("viewports") or [])],
                "routes_scanned": len(routes),
                "routes_with_issues": len(routes_with_issues),
                "issues_by_type": issues_by_type,
                "applied_fixes": applied,
                "candidates": candidates,
                "ts": _utc_now(),
            }
            self._last = summary
            self._write_run_log(summary)
            logger.info(
                "ux_audit: 完成 扫描=%d 有问题=%d 类型=%s 已修复=%d 候选=%d",
                summary["routes_scanned"], summary["routes_with_issues"],
                issues_by_type, len(applied), len(candidates),
            )
            return summary
        except Exception as exc:  # noqa: BLE001  no_raise
            logger.warning("ux_audit: run 异常: %s", exc)
            summary = {"success": False, "error": str(exc), "ts": _utc_now()}
            self._last = summary
            return summary
        finally:
            if server_proc is not None:
                try:
                    server_proc.terminate()
                    logger.info("ux_audit: 已关闭自起的 vite (pid=%s)", server_proc.pid)
                except Exception:  # noqa: BLE001
                    pass

    # ---------- 日志/快照 ----------
    def _write_run_log(self, summary: dict[str, Any]) -> None:
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            with open(os.path.join(self.data_dir, RUNS_FILE), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(summary, ensure_ascii=False) + "\n")
        except Exception as exc:  # noqa: BLE001
            logger.warning("ux_audit: 写运行日志失败: %s", exc)

    def last_summary(self) -> dict[str, Any]:
        """返回最近一次运行摘要；无则返回空结构。"""
        if self._last:
            return self._last
        return last_run_summary(self.data_dir)

    def summary(self) -> dict[str, Any]:
        """供引擎 flywheel_snapshot 调用（别名）。"""
        return self.last_summary()


def last_run_summary(data_dir: Optional[str] = None) -> dict[str, Any]:
    """读取最近一条 UX 审计运行日志（供飞轮快照，无需实例化）。"""
    if not data_dir:
        data_dir = os.environ.get(
            "YZT_ENGINE_DATA", os.path.join(os.path.dirname(__file__), "data")
        )
    path = os.path.join(data_dir, RUNS_FILE)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        if lines:
            return json.loads(lines[-1])
    except Exception:  # noqa: BLE001
        pass
    return {"success": None, "routes_scanned": 0, "routes_with_issues": 0, "issues_by_type": {}}


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


def _main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # 默认数据目录落到 engine/data（与引擎一致）；控制台输出便于人工/CI 查看。
    data_dir = os.environ.get("YZT_ENGINE_DATA", os.path.join(os.path.dirname(__file__), "data"))
    practice = UXAuditPractice(data_dir=data_dir)
    summary = practice.run()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary.get("success") else 1


if __name__ == "__main__":
    sys.exit(_main())
