"""阶段 0.1 / 0.4：fitness 基线推进与净能力判据的回归测试。

背景（2026-12-07 实测）：
``fitness`` 报出的 IMPROVED 是**恒真的**。基线
``baseline_auto_evolve_153326738e.json`` 内部 ``ts=2026-11-17``，早于
12-04 新增的门3.13 测试 → 基线的 ``seen`` 里没有那批新用例 →
``added_cases = seen - seen_base`` 恒命中 → 今日 15 条 IMPROVED 全部是
**同一批 17 项的重复计数**（交叉核对：其中此前从未记录过的 = **0/17**）。

根因：``seen`` 集合**永不更新**。只要 ``seen_base`` 不动，
同一批新用例会在之后每一轮被反复算作「新增能力」。

修复（阶段 0.1）：评测成功后**推进基线的 seen**（并集推进），
于是"新增"只相对于上一次评测而言，同一批用例只会被记账一次。

同时验证（阶段 0.4）：净能力判据 —— 净能力 ≤ 0 时不得判 IMPROVED。

⚠️ 变异对照记录（2026-12-07 实测）：
  删掉 evaluate 里的 ``_advance_baseline`` 调用后，本文件的
  ``test_same_batch_not_recounted`` 会变红（第二��� seen 不变 →
  added_cases 再次命中 → 又是 IMPROVED）。
"""

from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)
))))

from auto_evolve.engine import fitness_judge as fj  # noqa: E402


# ── 三个测试用例标识，模拟一次评测跑到的用例集 ──
CASE_A = "tests.unit.auto_evolve.test_x.TestAlpha::test_one"
CASE_B = "tests.unit.auto_evolve.test_x.TestBeta::test_two"
CASE_C = "tests.unit.auto_evolve.test_y.TestGamma::test_three"


def _make_judge(tmp_path) -> fj.FitnessJudge:
    """构造一个指向临时目录的 FitnessJudge（不跑真实 pytest）。"""
    judge = fj.FitnessJudge(project_root=str(tmp_path))
    judge.results_dir = str(tmp_path / "fitness")
    os.makedirs(judge.results_dir, exist_ok=True)
    return judge


def _write_baseline(judge, scope_tag: str, seen: list, failures: list = None):
    """直接写入一份基线 JSON（避免真的跑 pytest 建基线）。

    ⚠️ 文件名必须用 ``baseline_path_for`` 生成 —— tag 由
    ``test_path + ignore_paths`` 决定，写死名字会与代码算出的路径不一致，
    导致读取不到（这正是本次首轮 5 项失败的根因）。

    ⚠️ 还必须与 ``evaluate(mode="fast")`` 用**完全相同**的
    ``test_path`` 与 ``ignore_paths``：fast 档会自动带上
    ``FAST_IGNORE_PATHS``，参数不同 → tag 不同 → 读不到同一个文件
    （第二轮失败的根因）。
    """
    path = judge.baseline_path_for(
        fj.FAST_TEST_DIR, ignore_paths=fj.FAST_IGNORE_PATHS,
    )
    with open(path, "w", encoding="utf-8") as f:
        json.dump({
            "failures": failures or [],
            "total": len(seen),
            "seen": sorted(seen),
            "scope": fj.FAST_TEST_DIR,
            "ts": "2026-01-01T00:00:00Z",
        }, f, ensure_ascii=False, indent=2)
    return path


class TestBaselineAdvance:
    """阶段 0.1：seen 集合的推进机制。"""

    def test_advance_merges_seen(self, tmp_path):
        """推进是**并集**：本轮没跑到的旧用例不得消失。

        消失会让它们在下一轮被当成"新增"重新记账 → 新的假 IMPROVED。
        """
        judge = _make_judge(tmp_path)
        path = _write_baseline(judge, "auto_evolve", [CASE_A])
        judge._advance_baseline(
            fj.FAST_TEST_DIR, fj.FAST_IGNORE_PATHS, {CASE_B}, "fp1",
        )
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        assert set(data["seen"]) == {CASE_A, CASE_B}
        assert data.get("fingerprint") == "fp1"
        assert data.get("seen_at")

    def test_advance_is_idempotent(self, tmp_path):
        """同一批用例推进两次，结果不变（不产生膨胀或丢失）。"""
        judge = _make_judge(tmp_path)
        path = _write_baseline(judge, "auto_evolve", [CASE_A])
        judge._advance_baseline(fj.FAST_TEST_DIR, fj.FAST_IGNORE_PATHS, {CASE_B}, "fp1")
        judge._advance_baseline(fj.FAST_TEST_DIR, fj.FAST_IGNORE_PATHS, {CASE_B}, "fp2")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        assert set(data["seen"]) == {CASE_A, CASE_B}

    def test_baseline_seen_reflects_advance(self, tmp_path):
        """baseline_seen() 读到的必须是推进后的集合。"""
        judge = _make_judge(tmp_path)
        _write_baseline(judge, "auto_evolve", [CASE_A])
        judge._advance_baseline(fj.FAST_TEST_DIR, fj.FAST_IGNORE_PATHS, {CASE_B}, "fp1")
        seen = judge.baseline_seen(
            fj.FAST_TEST_DIR, ignore_paths=fj.FAST_IGNORE_PATHS,
        )
        assert CASE_B in seen

    def test_advance_on_missing_file_is_safe(self, tmp_path):
        """基线文件不存在时推进不得抛异常（fail-soft）。"""
        judge = _make_judge(tmp_path)
        judge._advance_baseline(fj.FAST_TEST_DIR, fj.FAST_IGNORE_PATHS, {CASE_A}, "fp1")


class TestNoRecount:
    """核心回归：同一批新用例不得被反复记为「新增能力」。"""

    def test_same_batch_not_recounted(self, tmp_path, monkeypatch):
        """第二轮评测同一批用例 → 不得再判 IMPROVED。

        这是本次修复的**承重断言**：修复前 seen 不变，
        每轮都命中 added_cases → 每轮都 IMPROVED。
        """
        judge = _make_judge(tmp_path)
        _write_baseline(judge, "auto_evolve", [CASE_A])

        # 模拟一次评测：跑到的用例 = A + B，C 是新出现的
        def _fake_run(junit_path, test_path, timeout=None, ignore_paths=None):
            return True, "ok"

        seen_now = {CASE_A, CASE_B, CASE_C}
        _written = []

        def _fake_load_failures(junit_path):
            return set(), 3, set(seen_now)

        monkeypatch.setattr(judge, "_run_pytest", _fake_run)
        monkeypatch.setattr(judge, "_load_failures", _fake_load_failures)

        # 第一轮：基线只有 A → C 是新增 → IMPROVED
        res1 = judge.evaluate(mode="fast", test_path=fj.FAST_TEST_DIR)
        assert res1.verdict == "IMPROVED", res1.reason
        assert CASE_C in res1.added_capability

        # 第二轮：同一批用例 → seen 已推进 → 不应再是新增
        res2 = judge.evaluate(mode="fast", test_path=fj.FAST_TEST_DIR)
        assert res2.verdict != "IMPROVED", (
            f"同一批用例被重复记账为新增能力：{res2.added_capability}"
        )
        assert res2.added_capability == []


class TestNetCapability:
    """阶段 0.4：净能力判据。"""

    def test_net_capability_gates_improved(self, tmp_path, monkeypatch):
        """净能力 ≤ 0 时不得判 IMPROVED。"""
        judge = _make_judge(tmp_path)
        # 基线含一个既有失败（PRE_FAIL），CASE_B 不在基线失败里
        # → CASE_B 本次失败即"新引入失败" → REJECT
        _write_baseline(
            judge, "auto_evolve", [CASE_A], failures=["tests.unit.pre::test_x"],
        )

        def _fake_run(junit_path, test_path, timeout=None, ignore_paths=None):
            return True, "ok"

        # 本次跑到 A + B（新增 B），且 B 失败 → new_fail 非空 → REJECT
        def _fake_load_failures(junit_path):
            return {CASE_B}, 2, {CASE_A, CASE_B}

        monkeypatch.setattr(judge, "_run_pytest", _fake_run)
        monkeypatch.setattr(judge, "_load_failures", _fake_load_failures)
        res = judge.evaluate(mode="fast", test_path=fj.FAST_TEST_DIR)
        assert res.verdict == "REJECT", (
            f"新引入失败未被检出：{res.verdict} / {res.reason}"
        )
        assert res.new_failures == [CASE_B]

    def test_reject_does_not_advance_seen(self, tmp_path, monkeypatch):
        """REJECT 时**不得**推进 seen —— 改动会被回滚，
        此刻的用例集不代表"已落盘的能力"。"""
        judge = _make_judge(tmp_path)
        path = _write_baseline(judge, "auto_evolve", [CASE_A])

        def _fake_run(junit_path, test_path, timeout=None, ignore_paths=None):
            return True, "ok"

        def _fake_load_failures(junit_path):
            return {CASE_B}, 2, {CASE_A, CASE_B}

        monkeypatch.setattr(judge, "_run_pytest", _fake_run)
        monkeypatch.setattr(judge, "_load_failures", _fake_load_failures)
        judge.evaluate(mode="fast", test_path=fj.FAST_TEST_DIR)
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        assert CASE_B not in set(data["seen"]), (
            "REJECT 时推进了 seen —— 会掩盖真实的新增能力"
        )


class TestFingerprint:
    """测试集指纹：用于诊断测试集在评测期间是否变化。"""

    def test_fingerprint_stable_without_changes(self, tmp_path):
        root = tmp_path / "tests" / "unit" / "auto_evolve"
        root.mkdir(parents=True)
        (root / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
        cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            fp1 = fj._test_fingerprint("tests/unit/auto_evolve")
            fp2 = fj._test_fingerprint("tests/unit/auto_evolve")
            assert fp1 == fp2
            assert fp1 != ""
        finally:
            os.chdir(cwd)

    def test_fingerprint_changes_on_new_test_file(self, tmp_path):
        root = tmp_path / "tests" / "unit" / "auto_evolve"
        root.mkdir(parents=True)
        (root / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
        cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            fp1 = fj._test_fingerprint("tests/unit/auto_evolve")
            (root / "test_b.py").write_text("def test_y(): pass\n", encoding="utf-8")
            fp2 = fj._test_fingerprint("tests/unit/auto_evolve")
            assert fp1 != fp2
        finally:
            os.chdir(cwd)

    def test_fingerprint_ignores_excluded_paths(self, tmp_path):
        """被排除的文件变了，不该让指纹变化（它们不参与本档评测）。"""
        root = tmp_path / "tests" / "unit" / "auto_evolve"
        root.mkdir(parents=True)
        (root / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")
        cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            fp1 = fj._test_fingerprint(
                "tests/unit/auto_evolve",
                ("tests/unit/auto_evolve/test_skipme.py",),
            )
            (root / "test_skipme.py").write_text("def test_z(): pass\n", encoding="utf-8")
            fp2 = fj._test_fingerprint(
                "tests/unit/auto_evolve",
                ("tests/unit/auto_evolve/test_skipme.py",),
            )
            assert fp1 == fp2
        finally:
            os.chdir(cwd)

    def test_fingerprint_empty_for_missing_dir(self, tmp_path):
        cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            assert fj._test_fingerprint("tests/unit/nonexistent") == ""
        finally:
            os.chdir(cwd)
