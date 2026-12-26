"""兜底端点健康探活的缓存判据与实际接线测试。

生产背景（2026-12-08 实测）：
  - 主端点 kilo-auto/free 探活 0.8s、chat 56s 产出正常；
  - 兜底 t1 指向未运行的 LM Studio（127.0.0.1:1234 拒连），
    旧 15s 缓存 < 30s 轮间隔 → 每轮白探 3 次约 8 秒。
本文件锁定「失败结果长缓存、成功结果短缓存」的判据与两处生产调用。
"""
import inspect

from auto_evolve.engine.llm_rsi import LlmClient


class TestFallbackProbeCache:
    def test_dead_cache_is_much_longer_than_alive(self):
        """失败端点不能每轮重复探；活着时要能及时感知模型卸载。"""
        assert LlmClient._fb_cache_ttl(True) == 15.0
        assert LlmClient._fb_cache_ttl(False) == LlmClient.FALLBACK_DEAD_CACHE_SEC
        assert LlmClient.FALLBACK_DEAD_CACHE_SEC >= 300.0
        assert LlmClient.FALLBACK_DEAD_CACHE_SEC > LlmClient._fb_cache_ttl(True) * 10

    def test_both_production_probe_sites_use_the_ttl(self):
        """两处探活（健康分支 + 兜底分支）都必须走统一 TTL 判据。"""
        src = inspect.getsource(LlmClient.chat)
        assert src.count("self._fb_cache_ttl(cached[1])") == 2, (
            "健康分支与兜底分支都必须使用失败长缓存判据"
        )

    def test_launcher_forwards_stdout_to_log_file(self):
        """生产 daemon 启动器必须把子进程 stdout/stderr 强制落盘。

        2026-12-22 真源迁移：daemon 不再经 rsi_detached_launch.py::spawn
        的 stdout_log 参数，而是由 rsi_daemon_launch_spec.py::spawn_daemon
        直接持有日志句柄传给 stdout/stderr（detached 下否则日志 0 字节）。
        """
        import importlib.util
        from pathlib import Path

        root = Path(__file__).resolve().parents[3]
        spec_path = root / "rsi_daemon_launch_spec.py"
        assert spec_path.is_file()
        spec = importlib.util.spec_from_file_location("_rsi_launch_spec", spec_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert mod.LOG_FILE, "生产日志路径不能为空"
        src = spec_path.read_text(encoding="utf-8")
        assert 'open(log_path, "ab", buffering=0)' in src
        assert "stdout=fh" in src and "stderr=fh" in src
        # launcher 与 watchdog 都必须走这个真源，不能各起一套
        for caller in ("rsi_detached_launch.py", "rsi_watchdog.py"):
            assert "spawn_daemon(" in (root / caller).read_text(encoding="utf-8"), (
                f"{caller} 未走 spawn_daemon 真源"
            )

    def test_production_cmd_is_pure_ascii_with_identical_commands(self):
        """生产启动脚本必须纯 ASCII，且命令与原中文注释版逐字一致。

        中文 REM 在 GBK 代码页下会被拆断成命令（生产日志实证），chcp 65001
        无效。纯 ASCII 版由原文件剔除 REM 生成，绝不能改变任何 set/启动命令。
        """
        from pathlib import Path

        root = Path(__file__).resolve().parents[3]
        original = (root / "start_rsi_kilo.cmd").read_bytes()
        ascii_copy = root / "start_rsi_kilo_ascii.cmd"
        assert ascii_copy.is_file()
        data = ascii_copy.read_bytes()
        assert all(b < 128 for b in data), "生产脚本含非 ASCII 字节，注释会被 cmd 误执行"

        def commands(raw: bytes) -> list[str]:
            text = raw.decode("utf-8", "replace")
            return [
                line.strip()
                for line in text.splitlines()
                if line.strip() and not line.strip().upper().startswith("REM")
            ]

        assert commands(data) == commands(original)
        # 生产 launcher 已改为 Python 直接调 rsi_daemon_launch_spec.spawn_daemon；
        # 纯 ASCII .cmd 只作辅助信号，不再由 DAEMON_CMD 引用。
        launcher = (root / "rsi_detached_launch.py").read_text(encoding="utf-8")
        assert "import rsi_daemon_launch_spec as spec" in launcher
        assert "spec.spawn_daemon(" in launcher

    def test_response_header_timeout_is_bounded_and_wired(self, monkeypatch):
        """等 HTTP 响应头不能用长生成预算（600s），否则主循环卡死十分钟。"""
        monkeypatch.delenv("YZT_LLM_RESPONSE_HEADER_TIMEOUT", raising=False)
        client = LlmClient(timeout=600)
        assert client._urlopen_timeout() == LlmClient.RESPONSE_HEADER_TIMEOUT_SEC
        assert client._urlopen_timeout() < client.timeout

        monkeypatch.setenv("YZT_LLM_RESPONSE_HEADER_TIMEOUT", "45")
        assert client._urlopen_timeout() == 45.0
        monkeypatch.setenv("YZT_LLM_RESPONSE_HEADER_TIMEOUT", "1200")
        assert client._urlopen_timeout() == client.timeout
        monkeypatch.setenv("YZT_LLM_RESPONSE_HEADER_TIMEOUT", "bad")
        assert client._urlopen_timeout() == LlmClient.RESPONSE_HEADER_TIMEOUT_SEC

        src = inspect.getsource(LlmClient._try_once)
        assert "urlopen(req, timeout=self._urlopen_timeout())" in src
