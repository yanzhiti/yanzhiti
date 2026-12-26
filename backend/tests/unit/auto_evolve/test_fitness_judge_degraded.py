# -*- coding: utf-8 -*-
"""acceptance 裁判劣化检测契约测试（2026-12-21）。

背景：daemon 长跑后 subprocess 进入不可逆的「所有子进程 rc=5、stdout/stderr
全空」状态，acceptance pytest 秒退被下游误判 acceptance_not_reproducible，
把 22 条真实任务全部烧成 failed。

本测试验证类自身契约：
  1. 秒退特征（无 xml + rc=5 + 空输出 + 极短耗时）→ _last_run_degraded=True，
     且 summary 带 JUDGE_DEGRADED 标记；
  2. 真 pytest 失败（rc=1 + 有 xml）→ 不标 degraded；
  3. rc=5 但有输出（pytest "no tests collected"）→ 不标 degraded（真失败，
     文件不存在等，不能被误判为进程劣化）；
  4. evaluate_acceptance 把 degraded 透出到 out dict，下游据此不烧队列。

生产接线（daemon self-heal + requeue_degraded）由活体验证，本测试只测契约。
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from auto_evolve.engine.fitness_judge import FitnessJudge


def _judge(tmp_path):
    return FitnessJudge(
        project_root=str(_PROJECT_ROOT),
        data_dir=str(tmp_path),
        python_exe=sys.executable,
    )


def _proc(rc, out="", err=""):
    return SimpleNamespace(returncode=rc, stdout=out, stderr=err)


def test_second_kill_detected_as_degraded(tmp_path):
    """绉掗€€鐗瑰緛 鈫?degraded 鏍囪銆?"""
    j = _judge(tmp_path)
    junit = str(tmp_path / "no_xml.xml")
    with patch.dict(os.environ, {"YZT_FITNESS_DEGRADED_RETRY_DELAY": "0"}):
        with patch("auto_evolve.engine.fitness_judge.subprocess.run",
                   return_value=_proc(5, "", "")):
            ok, summary = j._run_pytest("some_node", junit)
    assert not ok
    assert j._last_run_degraded is True
    assert "JUDGE_DEGRADED" in summary


def test_timeout_returns_fail_closed_and_writes_diag(tmp_path):
    """subprocess 超时 → fail-closed（False+超时摘要），并落盘 TIMEOUT diag。"""
    import subprocess as _sp
    j = _judge(tmp_path)
    junit = str(tmp_path / "timeout.xml")
    with patch("auto_evolve.engine.fitness_judge.subprocess.run",
               side_effect=_sp.TimeoutExpired(cmd="pytest", timeout=420)):
        ok, summary = j._run_pytest("some_node", junit, timeout=420)
    assert ok is False
    assert "超时" in summary and "420" in summary
    diag = tmp_path / "timeout.diag.txt"
    assert diag.exists() and "TIMEOUT" in diag.read_text(encoding="utf-8")


def test_junit_normal_path_returns_ok_and_stdout(tmp_path):
    """正常路径：产出 junit xml → True + stdout 摘要，不标 degraded。"""
    j = _judge(tmp_path)
    junit = tmp_path / "ok.xml"
    junit.write_text("<testsuite tests='1'/>", encoding="utf-8")
    with patch("auto_evolve.engine.fitness_judge.subprocess.run",
               return_value=_proc(0, "1 passed in 0.01s", "")):
        ok, summary = j._run_pytest("some_node", str(junit))
    assert ok is True
    assert "1 passed" in summary
    assert j._last_run_degraded is False


def test_real_test_failure_not_degraded(tmp_path):
    """rc=1 + 有 xml = 真测试失败，不算劣化。"""
    j = _judge(tmp_path)
    junit = tmp_path / "result.xml"
    junit.write_text("<testsuite/>", encoding="utf-8")
    with patch("auto_evolve.engine.fitness_judge.subprocess.run",
               return_value=_proc(1, "1 failed", "")):
        ok, summary = j._run_pytest("some_node", str(junit))
    assert ok  # 有 xml 就算产出成功，失败由 junit 判
    assert j._last_run_degraded is False


def test_rc5_with_output_not_degraded(tmp_path):
    """rc=5 但 stdout 有内容（pytest 未收集到用例）= 真失败，不算劣化。"""
    j = _judge(tmp_path)
    junit = str(tmp_path / "no_xml.xml")
    with patch("auto_evolve.engine.fitness_judge.subprocess.run",
               return_value=_proc(5, "no tests ran in 0.01s", "")):
        ok, summary = j._run_pytest("some_node", junit)
    assert not ok
    assert j._last_run_degraded is False
    assert "JUDGE_DEGRADED" not in summary


def test_evaluate_acceptance_exposes_degraded(tmp_path):
    """evaluate_acceptance 把 degraded 透出到 out dict。"""
    j = _judge(tmp_path)
    # 造一个存在的测试文件，通过前置校验
    test_file = tmp_path / "fake_test.py"
    test_file.write_text("def test_x(): pass\n", encoding="utf-8")
    node = str(test_file) + "::test_x"
    # project_root 下相对路径校验：用真实存在的文件 node
    real_node = "tests/unit/auto_evolve/test_fitness_judge_degraded.py::test_real_test_failure_not_degraded"
    with patch.object(j, "_run_pytest", return_value=(False, "JUDGE_DEGRADED:subprocess 秒退")):
        j._last_run_degraded = True
        out = j.evaluate_acceptance([real_node])
    assert out.get("degraded") is True
    assert "裁判进程失效" in out["summary"]
