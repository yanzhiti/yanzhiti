# -*- coding: utf-8 -*-
"""小补丁生成协议 + 守护轮次停滞检测的单测（2026-12-08）。

背景：生产 27 条失败中 20 条死于复杂度/diff 超门；旧 prompt 只给静态清单，
弱模型仍一次生成 358~430 行 diff。同时 watchdog 只看 timestamp，而 60s
保活线程持续刷新，主循环卡死 11 分钟仍被判健康。

本文件锁定两条修复：
1. _build_evolve_prompt 注入「小补丁协议」且门限值取自 MetaEvolutionGate 真源；
2. rsi_watchdog.round_stalled 纯函数判据 + main 生产接线，且 timestamp 刷新不影响判据。
"""
import importlib.util
import inspect
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)


def _load_watchdog():
    spec = importlib.util.spec_from_file_location(
        "rsi_watchdog_uut", os.path.join(ROOT, "rsi_watchdog.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestBackendWatchdog:
    """后端（8665）健康探测 + 自动回收判据（2026-12-20）。"""

    def test_health_ok_reads_version(self):
        """生产路径：真实后端在跑时 /api/version 返回 200 + version。

        8665 上没有后端在听时直接 skip：本用例验的是「后端在跑时的探测/解析」，
        不是「服务没起也必须绿」；其它失败（HTTP 非 200 / 缺 version）照旧报错。
        """
        ww = _load_watchdog()
        ok, detail = ww.backend_health_ok()
        if not ok and detail.startswith("ConnectionRefusedError"):
            pytest.skip(f"真实后端未在运行（{detail}）")
        assert ok is True, detail
        assert "version=" in detail

    @pytest.mark.parametrize("threshold,cooldown_sec,expected", [
        (3, 600, True),   # 达阈值 + 过宽限 + 过冷却 → 重启
        (4, 600, False),  # 未达阈值
    ])
    def test_restart_needed_threshold(self, threshold, cooldown_sec, expected):
        ww = _load_watchdog()
        assert ww.backend_restart_needed(3, threshold, True, 700, cooldown_sec) is expected

    def test_grace_period_does_not_restart(self):
        """启动期 / 重启后的宽限内不误杀正在启动的后端。"""
        ww = _load_watchdog()
        assert ww.backend_restart_needed(3, 3, False, 700, 600) is False

    def test_cooldown_does_not_restart(self):
        """冷却期内不反复 kill，避免与启动中的后端打架。"""
        ww = _load_watchdog()
        assert ww.backend_restart_needed(3, 3, True, 10, 600) is False

    def test_health_check_uses_http_not_bare_port(self):
        """判据必须读 /api/version，端口在听但服务未就绪不算健康。"""
        ww = _load_watchdog()
        # 一个只 accept 不返回 HTTP 的 socket：端口在听但健康探测必须失败
        import socket
        import threading
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def _serve():
            try:
                conn, _ = srv.accept()
                time.sleep(0.3)
                conn.close()
            except OSError:
                pass

        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        try:
            ok, detail = ww.backend_health_ok(port=port, timeout=1)
            assert ok is False, f"裸端口不应判健康: {detail}"
        finally:
            srv.close()

    def test_main_wires_backend_watchdog(self):
        """生产接线：main 必须真的启动后端监控线程，而非只定义函数。"""
        import inspect
        ww = _load_watchdog()
        src = inspect.getsource(ww.main)
        assert "backend_watch_loop" in src, "main 未启动后端监控线程"
        assert "threading.Thread" in src


class TestDaemonFreshnessGuard:
    """daemon 代码新鲜度守卫（2026-12-21）：跑旧代码/旧模型自动重启到最新。"""

    def test_stale_source_detected(self):
        ww = _load_watchdog()
        # daemon 启动于 1000，源码更新于 1100 → 旧代码
        assert ww.daemon_code_stale(1000.0, 1100.0, tolerance=3) is True

    def test_fresh_source_not_stale(self):
        ww = _load_watchdog()
        # daemon 启动于 1200，源码 1100 → 新代码
        assert ww.daemon_code_stale(1200.0, 1100.0, tolerance=3) is False

    def test_tolerance_absorbs_timestamp_jitter(self):
        ww = _load_watchdog()
        # 源码只比进程新 1s，落在容差内 → 不判旧，避免重启风暴
        assert ww.daemon_code_stale(1000.0, 1001.0, tolerance=3) is False

    def test_no_process_not_stale(self):
        ww = _load_watchdog()
        # 进程不存在由现有重启路径处理，新鲜度判据不重复触发
        assert ww.daemon_code_stale(None, 1100.0, tolerance=3) is False

    def test_start_cmd_model_matches_expected(self):
        ww = _load_watchdog()
        ok, detail = ww.start_cmd_model_ok()
        assert ok is True, detail
        assert ww.EXPECTED_DAEMON_MODEL in detail

    def test_start_cmd_model_mismatch_detected(self):
        ww = _load_watchdog()
        # 用临时脚本模拟被改回旧模型 → 必须判失败
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".cmd", delete=False,
                                         encoding="utf-8") as f:
            f.write('set "YZT_RSI_LLM_MODEL=kilo-auto/free"\n'
                    '--model kilo-auto/free ^\n')
            p = f.name
        try:
            ok, detail = ww.start_cmd_model_ok(path=p)
            assert ok is False
            assert "kilo-auto/free" in detail
        finally:
            os.unlink(p)

    def test_daemon_started_ts_reads_real_process(self):
        """生产路径：真实 daemon 在跑时 daemon_started_ts 必须返回 epoch 秒。

        回归锁：PS 5.1 的 CIM DateTime 无 ToUnixTimeSeconds() 方法，
        曾导致 subprocess 解码崩溃 + 返回 None → 守卫静默失效。
        """
        ww = _load_watchdog()
        pids = ww.find_daemon_pids()
        if not pids:
            pytest.skip("无运行中的 daemon，跳过真实进程探测")
        ts = ww.daemon_started_ts(pids)
        assert ts is not None, "真实 daemon 在跑但取不到启动时间（守卫会静默失效）"
        assert ts > 1_600_000_000, f"启动时间不合理: {ts}"

    def test_main_wires_freshness_guard(self):
        """生产接线：main 必须真的调用新鲜度守卫，而非只定义函数。"""
        import inspect
        ww = _load_watchdog()
        src = inspect.getsource(ww.main)
        assert "daemon_code_stale" in src, "main 未调用 daemon_code_stale"
        assert "start_cmd_model_ok" in src, "main 未校验启动脚本模型"
        assert "restart_daemon" in src, "main 未在旧代码时重启到最新"


class TestSingleInstanceRaceFix:
    """2026-12-26 修复 watchdog 在心跳未更新时重复拉起 daemon 的竞态。"""

    def test_no_duplicate_launch_before_heartbeat_updates(self, monkeypatch, tmp_path):
        ww = _load_watchdog()
        monkeypatch.setattr(ww, "LOG", str(tmp_path / "watchdog.log"))
        old_pid, new_pid = 111111, 222222
        monkeypatch.setattr(ww, "_read_heartbeat", lambda: {"pid": old_pid})
        monkeypatch.setattr(ww, "_pid_alive", lambda pid: pid == new_pid)
        ww._record_spawned_pid(new_pid)
        pids = ww.find_daemon_pids()
        assert pids == [new_pid], "最近拉起且存活的 pid 必须被视为 daemon，防重复拉起"

    def test_recent_spawn_dead_is_not_counted(self, monkeypatch, tmp_path):
        ww = _load_watchdog()
        monkeypatch.setattr(ww, "LOG", str(tmp_path / "watchdog.log"))
        monkeypatch.setattr(ww, "_read_heartbeat", lambda: {"pid": 111111})
        monkeypatch.setattr(ww, "_pid_alive", lambda pid: False)
        ww._record_spawned_pid(333333)
        assert ww.find_daemon_pids() == []

    def test_kill_daemons_kills_heartbeat_and_recent_spawns(self, monkeypatch, tmp_path):
        ww = _load_watchdog()
        monkeypatch.setattr(ww, "LOG", str(tmp_path / "watchdog.log"))
        hb_pid, spawned_pid = 111111, 222222
        monkeypatch.setattr(ww, "_read_heartbeat", lambda: {"pid": hb_pid})
        monkeypatch.setattr(ww, "_pid_alive",
                            lambda pid: pid in (hb_pid, spawned_pid))
        ww._record_spawned_pid(spawned_pid)
        killed = []

        def fake_run(cmd, **kw):
            killed.append(cmd)
            return object()

        monkeypatch.setattr(ww.subprocess, "run", fake_run)
        n = ww.kill_daemons()
        assert n == 2
        assert sorted(c[2] for c in killed) == sorted(
            [str(hb_pid), str(spawned_pid)])
        assert ww._recent_daemon_pids() == []

    def test_restart_daemon_records_spawned_pid(self, monkeypatch, tmp_path):
        ww = _load_watchdog()
        monkeypatch.setattr(ww, "LOG", str(tmp_path / "watchdog.log"))
        old_pid, new_pid = 111111, 444444
        monkeypatch.setattr(ww, "_read_heartbeat", lambda: {"pid": old_pid})
        monkeypatch.setattr(ww, "_pid_alive", lambda pid: pid == new_pid)
        monkeypatch.setattr(ww.time, "sleep", lambda _s: None)
        monkeypatch.setattr(ww.subprocess, "run", lambda *a, **kw: object())
        import rsi_daemon_launch_spec as spec

        monkeypatch.setattr(spec, "spawn_daemon",
                            lambda tag="daemon": new_pid)
        ww.restart_daemon("test")
        assert ww.find_daemon_pids() == [new_pid], (
            "重启后新 pid 必须被记录，心跳旧 pid 不导致再拉起")

    def test_recent_spawned_pids_uses_injected_now(self, monkeypatch, tmp_path):
        """now 注入必须生效：TTL 计算不得偷偷回退到 time.time()。"""
        ww = _load_watchdog()
        monkeypatch.setattr(ww, "LOG", str(tmp_path / "watchdog.log"))
        monkeypatch.setattr(ww, "_pid_alive", lambda pid: True)
        monkeypatch.setattr(ww.time, "time", lambda: 9_999_999.0)
        ww._record_spawned_pid(222222, now=1000.0)
        assert ww._recent_spawned_pids(now=1001.0) == [222222]
        expired = 1000.0 + ww.RECENT_SPAWN_TTL_SEC + 1.0
        assert ww._recent_spawned_pids(now=expired) == []

    def test_restart_daemon_returns_pid_and_rejects_invalid(
            self, monkeypatch, tmp_path):
        ww = _load_watchdog()
        monkeypatch.setattr(ww, "LOG", str(tmp_path / "watchdog.log"))
        monkeypatch.setattr(ww, "_read_heartbeat", lambda: {})
        monkeypatch.setattr(ww, "_pid_alive", lambda pid: True)
        monkeypatch.setattr(ww.time, "sleep", lambda _s: None)
        monkeypatch.setattr(ww.subprocess, "run", lambda *a, **kw: object())
        import rsi_daemon_launch_spec as spec
        monkeypatch.setattr(spec, "spawn_daemon", lambda tag="daemon": 555555)
        assert ww.restart_daemon("test", now=1000.0) == 555555
        assert ww._recent_spawned_pids(now=1001.0) == [555555]

        monkeypatch.setattr(spec, "spawn_daemon", lambda tag="daemon": 0)
        ww._clear_recent_daemon_pids()
        assert ww.restart_daemon("bad", now=2000.0) == 0
        assert ww._recent_spawned_pids(now=2001.0) == []

    def test_heartbeat_new_pid_differs_from_spawn_still_recognized(
            self, monkeypatch, tmp_path):
        """真换了新 pid（心跳已更新）不算重复，仍能识别为 daemon。"""
        ww = _load_watchdog()
        monkeypatch.setattr(ww, "LOG", str(tmp_path / "watchdog.log"))
        spawned_pid, new_hb_pid = 222222, 666666
        monkeypatch.setattr(ww, "_read_heartbeat", lambda: {"pid": new_hb_pid})
        monkeypatch.setattr(ww, "_pid_alive", lambda pid: pid == new_hb_pid)
        ww._record_spawned_pid(spawned_pid, now=1000.0)
        assert ww.find_daemon_pids(now=1001.0) == [new_hb_pid]

    def test_main_loop_spawns_only_once_per_round(
            self, monkeypatch, tmp_path):
        """同一轮循环内 freshness 触发 spawn 后，missing 分支不得二次拉起。"""
        ww = _load_watchdog()
        monkeypatch.setattr(ww, "LOG", str(tmp_path / "watchdog.log"))
        monkeypatch.setattr(ww, "ROOT", str(tmp_path))
        monkeypatch.setattr(ww, "_prevent_windows_sleep", lambda: None)

        class _StopLoop(Exception):
            pass

        class _NoThread:
            def __init__(self, *a, **kw):
                pass

            def start(self):
                pass

        monkeypatch.setattr(ww.threading, "Thread", _NoThread)
        old_pid, new_pid = 111111, 777777
        monkeypatch.setattr(ww, "_read_heartbeat", lambda: {"pid": old_pid})
        monkeypatch.setattr(ww, "read_heartbeat_ts", lambda: None)
        monkeypatch.setattr(ww, "read_heartbeat_round", lambda: None)
        monkeypatch.setattr(ww, "read_heartbeat_status", lambda: "")
        monkeypatch.setattr(ww, "_pid_alive", lambda pid: False)
        monkeypatch.setattr(ww, "start_cmd_model_ok", lambda: (False, "bad model"))
        monkeypatch.setattr(ww, "newest_source_mtime", lambda: 0.0)
        monkeypatch.setattr(ww.time, "time", lambda: 1000.0)
        monkeypatch.setattr(ww.subprocess, "run", lambda *a, **kw: object())

        import rsi_daemon_launch_spec as spec
        spawns = []

        def fake_spawn(tag="daemon"):
            spawns.append(tag)
            return new_pid

        monkeypatch.setattr(spec, "spawn_daemon", fake_spawn)

        sleep_calls = []

        def fake_sleep(sec):
            sleep_calls.append(sec)
            if len(sleep_calls) >= 3:
                raise _StopLoop()

        monkeypatch.setattr(ww.time, "sleep", fake_sleep)
        with pytest.raises(_StopLoop):
            ww.main()
        assert spawns == ["watchdog"], f"同一轮重复拉起 daemon: {spawns}"


class TestSmallPatchProtocol:
    """小补丁协议注入 evolve prompt（生产消费者 = generate_evolution_actions）。"""

    def test_prompt_contains_granularity_protocol(self):
        from auto_evolve.engine.llm_rsi import _build_evolve_prompt
        prompt = _build_evolve_prompt(
            adopted_proposals=[{"name": "x", "target": "a.py", "remedy": "y"}],
            system_context="test",
        )
        assert "小补丁生成协议" in prompt
        assert "先量后写" in prompt
        assert "优先复用现有调用点" in prompt
        assert "逐项自检" in prompt

    def test_prompt_gate_limits_match_gate_source(self):
        """门限值必须来自 MetaEvolutionGate 类常量，不能写死漂移。"""
        from auto_evolve.engine.llm_rsi import _build_evolve_prompt
        from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate as G
        prompt = _build_evolve_prompt(adopted_proposals=[], system_context="t")
        assert f"diff 总行数（增+删）必须 ≤ {G.MAX_DIFF_LINES} 行" in prompt
        assert f"新增函数圈复杂度 ≤ {G.MAX_CYCLOMATIC_NEW}" in prompt

    def test_zero_tolerance_says_no_increase(self):
        """CC_INCREASE_TOLERANCE=0 时，必须明确「不得增加」而非给增量预算。"""
        from auto_evolve.engine.llm_rsi import _build_evolve_prompt
        from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate as G
        prompt = _build_evolve_prompt(adopted_proposals=[], system_context="t")
        if G.CC_INCREASE_TOLERANCE <= 0:
            assert "不得增加" in prompt
            assert "ΔCC ≤ 0" in prompt

    def test_protocol_has_concrete_good_bad_example(self):
        """弱模型需要正反例，不能只有抽象条款。"""
        from auto_evolve.engine.llm_rsi import _build_evolve_prompt
        prompt = _build_evolve_prompt(adopted_proposals=[], system_context="t")
        assert "反例" in prompt and "正例" in prompt
        assert "parse_json" in prompt  # 来自生产真实失败样本


class TestRoundStallPredicate:
    """轮次停滞纯函数判据。"""

    def test_round_advancing_not_stalled(self):
        ww = _load_watchdog()
        stalled, _ = ww.round_stalled(
            current_round=10, last_round=9, last_change_ts=100.0,
            now=6400.0, stall_sec=5400,
        )
        assert stalled is False

    def test_round_frozen_past_threshold_is_stalled(self):
        ww = _load_watchdog()
        stalled, reason = ww.round_stalled(
            current_round=10, last_round=10, last_change_ts=100.0,
            now=5600.0, stall_sec=5400,
        )
        assert stalled is True
        assert "round 停滞在 10" in reason

    def test_round_frozen_within_threshold_not_stalled(self):
        """慢轮 p95=10min、最坏 75min，阈值 90min 内不应误杀。"""
        ww = _load_watchdog()
        stalled, _ = ww.round_stalled(
            current_round=10, last_round=10, last_change_ts=100.0,
            now=100.0 + 80 * 60, stall_sec=5400,
        )
        assert stalled is False

    def test_unreadable_round_fails_open(self):
        """round 读不到时放行，交给 timestamp 判据兜底，避免误杀。"""
        ww = _load_watchdog()
        stalled, _ = ww.round_stalled(
            current_round=None, last_round=10, last_change_ts=0.0,
            now=99999.0, stall_sec=5400,
        )
        assert stalled is False

    def test_restart_round_reset_not_stalled(self):
        """守护重启 round 归零，不应判为停滞。"""
        ww = _load_watchdog()
        stalled, _ = ww.round_stalled(
            current_round=1, last_round=50, last_change_ts=0.0,
            now=99999.0, stall_sec=5400,
        )
        assert stalled is False


class TestWatchdogProductionWiring:
    """判据必须在生产主循环里真被调用，且阈值 > 实测最坏慢轮。"""

    def test_main_uses_round_signal(self):
        ww = _load_watchdog()
        src = inspect.getsource(ww.main)
        assert "read_heartbeat_round" in src, "main 未读 round = 判据没接线"
        assert "round_stalled(" in src, "main 未调用判据"

    def test_timestamp_refresh_does_not_reset_round_clock(self):
        """回归核心：保活刷新 timestamp 不得重置 round 停滞计时。"""
        ww = _load_watchdog()
        src = inspect.getsource(ww.main)
        # last_round_change_ts 只在 round != last_round 时赋值
        assert "hb_round != last_round" in src

    def test_stall_threshold_above_worst_observed_slow_round(self):
        """实测最坏慢轮 75.7min，阈值须大于它，否则误杀。"""
        ww = _load_watchdog()
        assert ww.ROUND_STALL_SEC > 75.7 * 60

    def test_launcher_injects_same_round_stall_value(self):
        """生产实际值由启动器注入；必须与 watchdog 默认判据一致，防漂移睡着。"""
        import re
        ww = _load_watchdog()
        launcher = open(os.path.join(ROOT, "rsi_detached_launch.py"),
                        encoding="utf-8").read()
        m = re.search(r'"RSI_WATCHDOG_ROUND_STALL_SEC":\s*"(\d+)"', launcher)
        assert m, "启动器未注入 ROUND_STALL_SEC，生产判据值不可见"
        assert int(m.group(1)) == ww.ROUND_STALL_SEC, (
            f"启动器注入 {m.group(1)}s != watchdog 默认 {ww.ROUND_STALL_SEC}s，判据会漂移"
        )
