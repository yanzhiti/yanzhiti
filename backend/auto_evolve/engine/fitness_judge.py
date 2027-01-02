"""真 fitness 裁判 —— 把「记账进化」变成「真进化」的核心模块。

## 为什么存在（这是 YANZHITI 真进化的唯一卡点）

原第 13 门`_compute_current_score`（`source_evolution.py:1421`）的"改进分数"是：
    架构过 +0.3 / 编译过 +0.3 / **非空行>10 就 +0.2** / docstring 覆盖率 × 0.2
→ **写长文件 + 加docstring 就能加分，与功能正确性完全无关**。
这机制性地解释了坏进化为何被采纳（事故 a63acea 把 `parse()` 掏空仍落地）。

本模块提供**外部裁判**：改前改后各跑一次真实测试，用**通过数**和
**失败集合差分**判定优劣。这是 DGM（arXiv 2505.22954，20%→50%）真进化的核心机制。

## 三条铁律

1. **只看失败集合差分，不看计数**。全量套件有大量预存在失败（环境依赖等），
   「失败数从 30 降到 28」无法区分「修好 2 个」与「环境失败消失 2 个」。
   判据是：new_failures = after - before 必须为 **0**。

2. **只测与被改文件无关的 held-out 集**。若用被改文件自己的测试当裁判，
   进化系统会学会「讨好评测」——改测试来通过比改代码便宜得多。
   （依据 arXiv 2606.28374 Held-Out Selection）

3. **裁判必须可复现**。同一份代码跑两次结果必须一致，否则不采信任何结论。

## 诚实边界

`tests/unit` 全量 5039 用例、跑一次数十秒。**不适合放进每轮进化的同步路径**。
本模块的定位是「裁判服务」：
    - 快速档：只跑与被改文件**相关**的少量测试（秒级，用于门禁快速否决）
    - 完整档：全量重测（数十秒，用于最终裁决与基线更新）
真正的 per-round 同步全量重测不现实，那是工程问题不是判定问题。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.fitness")

# P6-S：进程内全局互斥锁。FeatureFoundry 与 SourceEvolution 各自 new
# FitnessJudge 实例，但共用本模块级锁 → 同一时刻只有一个真 fitness 评估
# 在跑 pytest，避免并发争抢导致 >300s fail-closed 误拒。
_FITNESS_EVAL_LOCK = threading.Lock()


# ── 结构化 FitnessResult 上穿捕获槽（2026-12-18 step2）──
# 生产链：rsi_loop → executor.execute → SourceCodeEvolutionExecutor.evolve()
#   → FitnessJudge.evaluate() 真跑 pytest 产出 FitnessResult，但 evolve() 把
#   结果转成字符串（"源码进化成功..."）后逸出，RegressionGate 永远读不到
#   结构化的 new_failures/fixed。这里用模块级槽把每次裁决留给同轮门消费。
# 单进程 daemon 串行执行；并发场景请用 reset/get 各取快照。
_CAPTURED_FITNESS: list[FitnessResult] = []


def reset_fitness_capture() -> None:
    """清空本轮捕获槽（在源码改动执行前调用）。"""
    _CAPTURED_FITNESS.clear()


def get_fitness_capture() -> list[FitnessResult]:
    """返回本轮捕获到的结构化裁决快照（不要修改返回列表）。"""
    return list(_CAPTURED_FITNESS)


def aggregate_fitness_capture(results: list[FitnessResult]) -> Optional[dict[str, Any]]:
    """把本轮多次裁决（fast/frozen/heldout）合并成门可用的单一结构。

    并集取 new_failures/fixed；verdict 取最差（REJECT 优先），
    这样任一档否决都不会被另一档的 ACCEPT 掩盖。
    """
    if not results:
        return None
    new_failures = sorted({f for r in results for f in (r.new_failures or [])})
    fixed = sorted({f for r in results for f in (r.fixed or [])})
    rank = {"REJECT": 0, "UNKNOWN": 1, "NEUTRAL": 2, "IMPROVED": 3, "ACCEPT": 4}
    worst = min(results, key=lambda r: rank.get(r.verdict, 1))
    return {
        "verdict": worst.verdict,
        "new_failures": new_failures,
        "fixed": fixed,
        "net_gain": len(fixed) - len(new_failures),
        "ok": all(r.ok for r in results),
        "modes": sorted({r.mode for r in results if r.mode}),
        "reasons": [r.reason for r in results if r.reason][:6],
        "count": len(results),
    }


#: 全量测试目录（相对项目根）
FULL_TEST_DIR = "tests/unit"

#: 快速档测试集（相对项目根）。**实测 37 用例 / 约 21 秒**，
#: 而全量是 5050 用例 / 11 分 42 秒（702倍耗时差）。
#: 门5.9 每轮同步裁决必须用快速档，否则一轮进化要跑十几分钟，
#: 与守护的轮间休眠严重冲突（整个循环会被拖死）。
FAST_TEST_DIR = "tests/unit/auto_evolve"

#: 自进化自主造功能产生的隔离测试目录（不属于 FAST_TEST_DIR 文件计数，
#: 但由快档显式纳入同一次 pytest 调用，使新能力计入 added_capability → IMPROVED）。
EVOLVED_FEATURE_TEST_DIR = "tests/unit/evolved_features"

#: fast 档排除的慢集成测试（相对项目根）。
#: **pytest 嵌套 pytest**：test_evolution_enhancer.py 内部跑子进程 pytest
#: benchmark（explore/run_benchmark_gate），单文件即可拖垮 300s 超时
#: （2026-11-16 R657 实测：元进化首次落地被 fitness 以 TIMEOUT 回滚）。
#: test_evolution_smoke_contracts.py 含 baseline(test_path=FAST_TEST_DIR)
#: 调用（line 231），会递归触发嵌套 pytest，同样必须排除。
#: baseline 与 evaluate 必须排除同一批（铁律二：差分只在同范围内做）；
#: baseline_path_for 的 tag 含 ignore 集，旧基线自动失效。
#: 排除后 fast 档实测 288 用例 / 18.65s（2026-11-16）。
FAST_IGNORE_PATHS = (
    "tests/unit/auto_evolve/test_evolution_enhancer.py",
    "tests/unit/auto_evolve/test_evolution_smoke_contracts.py",
)

#: 活数据漂移 flaky 用例（junit ident 格式）：不参与 new_fail/fixed 差分。
#: 2026-12-25 实测：这 3 条直接读活的 evolution_archive.jsonl /
#: evolution_state.jsonl，daemon 每次回写都会让阈值断言 PASS↔FAIL 漂移；
#: 已用「换回 .bak 原版代码」对照复现同样失败，证明与代码改动无关。
#: 让它们参与差分会每分钟冤枉一个本无回归的补丁（真 fitness 连续 REJECT，
#: 12:35–12:42 8 次全部栽在同一条），是典型的假阴性噪声源。
#: 仅从**差分裁决**剔除，pytest 仍照常运行它们，不削弱其余 743 条用例把关。
FLAKY_LIVE_DATA_IDENTS = frozenset({
    "tests.unit.auto_evolve.test_context_distiller::"
    "test_real_archive_errors_produce_nontrivial_cluster",
    "tests.unit.auto_evolve.test_evolution_credit.TestRealDataAttribution::"
    "test_multi_tool_targets_become_attributable",
    "tests.unit.auto_evolve.test_target_terms_token_norm.TestGetByTargetTokenNorm::"
    "test_real_data_attribution_now_nonzero",
})

#: 基线漂移自愈（对标 SWE-bench P2P 基线差分 + 环境噪声隔离）：
#: 静态基线 JSON 一旦过期（如 2026-12-27 的基线只有 2 条失败，而 12-30
#: 工作树已有 43 条稳定预存在失败），evaluate() 会把所有预存在失败算成
#: "本次改动引入的新失败" → REJECT → _advance_baseline 因 REJECT 不推进
#: → 基线永远过期，形成死锁。实测 43 条中 42 条在最近 36 次裁决里出现
#: 9~36 次（其中 17 条全勤），绝大多数是 safe-delete 守卫/批量夹具污染
#: 在批量 pytest 下的环境性失败，单跑反而通过。
#: 只有「在最近多次独立裁决中反复出现」的失败才被认定为预存在失败；
#: 首次出现的新失败绝不豁免，保证真实回归仍被 REJECT 拦下。
BASELINE_DRIFT_LOOKBACK = 10
# 3 次独立裁决出现同一失败即可认定为预存在：每次真回归都会被回滚，
# 连续 3 个不同补丁引入完全相同的失败概率极低；而 12-30 实测一条新
# 产生的 evolved_features 隔离测试在 3 次不同补丁中反复误拒（阈值 5
# 时反应太慢），降到 3 可及时止损，同时仍不豁免首次出现的新失败。
BASELINE_DRIFT_MIN_RUNS = 3
BASELINE_DRIFT_PASS_RATIO = 0.3


def recurring_preexisting_failures(
    history_path: str,
    lookback: int = BASELINE_DRIFT_LOOKBACK,
    min_runs: int = BASELINE_DRIFT_MIN_RUNS,
    pass_ratio: float = BASELINE_DRIFT_PASS_RATIO,
    mode: Optional[str] = None,
) -> set[str]:
    """从近期 fitness 裁决历史中提取「稳定预存在失败」集合。

    判据（保守，对标 SWE-bench 用多次重放一致性排除环境噪声）：
    在最近 ``lookback`` 次评测中至少出现 ``min_runs`` 次，且出现比例
    ≥ ``pass_ratio``。不同补丁不可能反复引入完全相同的失败，因此满足
    该条件的失败几乎必然是改动前就存在的基线漂移/环境守卫噪声。

    仅用于补齐 ``baseline_fails``（P2P 回归护栏），不参与 ``fixed`` 的
    正向收益记账，也不影响 ``seen`` / ``added_capability`` 逻辑。
    """
    if not os.path.exists(history_path):
        return set()
    rows: list[dict] = []
    try:
        with open(history_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        obj = json.loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    if not isinstance(obj, dict) or not isinstance(obj.get("new_failures"), list):
                        continue
                    # 铁律二：差分只在同档范围内做。fast 档的预存在失败
                    # 与 heldout/frozen 档的用例集完全不同，跨档合并基线
                    # 会把 fast 的噪声写入 heldout 基线，反而污染独立复核。
                    if mode is not None and obj.get("mode") != mode:
                        continue
                    rows.append(obj)
    except Exception:  # noqa: BLE001
        return set()
    sub = rows[-lookback:]
    if len(sub) < 4:
        return set()
    counts: dict[str, int] = {}
    for row in sub:
        for ident in set(row["new_failures"]):
            if isinstance(ident, str):
                counts[ident] = counts.get(ident, 0) + 1
    threshold = max(min_runs, int(len(sub) * pass_ratio + 0.9999))
    return {ident for ident, n in counts.items() if n >= threshold}

#: 真 held-out 集：**与被改模块无关**的测试子集，用于最终裁决。
#: 依据arXiv 2606.28374：若用被改文件自己的测试当裁判，进化系统会学会
#: 「讨好评测」——改测试比改代码便宜得多。
HELDOUT_TEST_DIR = "tests/unit/agents"

#: 冻结留出基准（2026-12-13，对标 AIDE² 的私有留出集）。
#: 与 HELDOUT_TEST_DIR 的区别：heldout 是「目录级启发式划分」，测试内容仍可
#: 被进化修改；这里是**独立的不变量契约集**，只断言「不该被改坏」的 ground
#: truth，且整目录列入宪法保护，daemon 不可修改。
#: 关键语义：**不参与 fast 选版**，只在快速档 ACCEPT/IMPROVED 之后复核——
#: 否则进化会学会讨好这个基准（与 arXiv 2606.28374 的结论同构）。
FROZEN_HOLDOUT_TEST_DIR = "tests/unit/frozen_holdout"

#: 裁判结果落盘目录
RESULTS_DIRNAME = "fitness"


def _test_fingerprint(test_path: str, ignore_paths: Optional[tuple] = None) -> str:
    """计算测试集的**内容指纹**（阶段 0.1）。

    **为什么需要**（2026-12-07 实测）：
    ``baseline_path_for`` 的 tag 只哈希 ``test_path + ignore_paths``，
    **不含测试集内容**。于是新增/修改测试文件后，旧基线**不会失效**，
    ``baseline_seen`` 里永远缺新用例 → ``added_cases = seen - seen_base``
    恒命中 → fitness 恒判 ``IMPROVED``。

    实测：基线 ``ts=2026-11-17``，而门3.13 的 19 个新用例是 12-04 才加的；
    今日 15 条 IMPROVED 全部是同一批用例的重复计数（**其中此前从未
    记录过的 = 0/17**）—— 报告的是基线过期导致的固定增益，不是真实进化。

    指纹算法：对范围内每个测试文件取 ``(相对路径, mtime_ns, size)``，
    排序后取 md5。
      - 用 **mtime+size** 而非内容哈希：测试文件动辄几百个，全量读内容
        每次评测都要几百毫秒到数秒；而 ``mtime+size`` 足以在文件被
        增删改时立刻改变（唯一漏网是"改内容但保持 mtime 与 size"，
        这种情况由 git 提交时的 mtime 更新覆盖）。
      - **忽略 ignore_paths 里的文件**：它们不参与本档评测，
        变了也不该让基线失效。

    Args:
        test_path: 相对项目根的测试目录
        ignore_paths: 该档排除的测试文件（相对路径）

    Returns:
        16 位十六进制指纹；目录不存在时返回 ``""``（表示不可判定）
    """
    import hashlib

    root = Path(os.getcwd())
    tdir = root / test_path
    if not tdir.is_dir():
        return ""
    ignored = set()
    for ip in (ignore_paths or ()):
        ignored.add(str(ip).replace("\\", "/").lstrip("./"))
    items: list[str] = []
    try:
        for p in sorted(tdir.rglob("test_*.py")):
            rel = p.relative_to(root).as_posix()
            if rel in ignored:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            items.append(f"{rel}:{st.st_mtime_ns}:{st.st_size}")
    except OSError:
        return ""
    if not items:
        return ""
    return hashlib.md5("\n".join(items).encode("utf-8")).hexdigest()[:16]


@dataclass
class FitnessResult:
    """一次真 fitness 评测的结果。"""

    ok: bool                              # 是否有结果（false=评测本身失败）
    pass_count: int = 0
    total_count: int = 0
    new_failures: list[str] = field(default_factory=list)
    fixed: list[str] = field(default_factory=list)
    #: 本次实际跑到的全部失败用例标识（供调用方作为改动前快照传给后续 evaluate）
    failures: list[str] = field(default_factory=list)
    pre_existing_failures: int = 0
    verdict: str = "UNKNOWN"              # ACCEPT / IMPROVED / REJECT / NEUTRAL / UNKNOWN
    reason: str = ""
    elapsed_sec: float = 0.0
    mode: str = ""                        # full / targeted
    ts: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    # ── 新增能力记账（2026-12-04 任务25）──
    #: 本次新增且全部通过的用例（新增了带测试的新覆盖面）
    added_cases: list[str] = field(default_factory=list)
    #: 其中构成「能力增量」的（新增了测试类/文件，而非既有类的参数化实例）
    added_capability: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def delta_pass(self) -> int:
        """相对基线的通过数变化（由调用方填 baseline 后计算）。"""
        return getattr(self, "_delta", 0)


class FitnessJudge:
    """外部裁判：跑真实测试，用通过数 + 失败集合差分判生死。

        judge = FitnessJudge(project_root)
        # 1) 拿基线（首次会自动跑全量并落盘）
        baseline = judge.baseline()
        # 2) 改动落地后重测
        res = judge.evaluate(baseline=baseline)
        if not res.verdict == "ACCEPT":
            rollback()
    """

    _TIMEOUT_OK: Optional[bool] = None

    @classmethod
    def _pytest_timeout_available(cls) -> bool:
        """检测 pytest-timeout 插件是否可用（缓存一次）。"""
        if cls._TIMEOUT_OK is None:
            try:
                import pytest_timeout  # noqa: F401
                cls._TIMEOUT_OK = True
            except Exception:  # noqa: BLE001
                cls._TIMEOUT_OK = False
        return bool(cls._TIMEOUT_OK)

    def __init__(
        self,
        project_root: str,
        python_exe: Optional[str] = None,
        data_dir: Optional[str] = None,
        enabled: bool = True,
    ) -> None:
        self.project_root = os.path.abspath(project_root)
        self.python_exe = python_exe or sys.executable
        self.enabled = enabled
        if data_dir is None:
            # 优先用项目根的 .yanzhiti-data（运行时数据的真实落点）。
            # 注意：engine_config().data_dir 在本仓库指向包内
            # auto_evolve/engine/data（与根/.yanzhiti-data 并存的既存不一致），
            # 而项目铁律要求运行数据不进源码树，故这里不用它。
            root_data = os.path.join(self.project_root, ".yanzhiti-data")
            data_dir = root_data if os.path.isdir(root_data) else os.path.join(
                self.project_root, ".yanzhiti-data")
        self.results_dir = os.path.join(data_dir, RESULTS_DIRNAME)
        self.baseline_path = os.path.join(self.results_dir, "baseline_fails.json")
        try:
            os.makedirs(self.results_dir, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fitness 目录创建失败: %s", exc)

    # ------------------------------------------------------------------
    # 跑测试
    # ------------------------------------------------------------------
    def _run_pytest(
        self,
        test_path: str,
        junit_out: str,
        timeout: int = 900,
        ignore_paths: Optional[tuple] = None,
    ) -> tuple[bool, str]:
        """跑 pytest 并落 junit xml。返回 (是否产出 xml, 摘要)。

        ``ignore_paths``：需 ``--ignore`` 排除的慢测试（相对项目根），
        baseline 与 evaluate 必须传同一批（铁律二）。
        """
        env = dict(os.environ)
        # 隔离守护进程的 YZT_* 运行时环境变量（铁律三：裁判必须可复现）。
        # 守护通过 start_rsi_kilo.cmd 设置 YZT_LLM_REASONING_ONLY_TIMEOUT=600 等
        # 运行时参数，这些变量会覆盖代码默认值，导致 reasoning 超时相关测试
        # 在守护内全部失败（基线在干净 shell 建立，无这些变量）。
        # 实测 2026-11-18：V16 改动 apex_layer.py 通过全部结构门，但 fitness
        # 因继承 YZT_LLM_REASONING_ONLY_TIMEOUT=600 误判引入 10 个新失败。
        for _k in list(env.keys()):
            if _k.startswith("YZT_"):
                del env[_k]
        # 绝设--basetemp（会造出大批假结果）；-p no:tmpdir 会废掉 tmp_path
        env["PYTHONUNBUFFERED"] = "1"
        # 守护是长期运行进程：其 os.environ 可能已被改坏（PATH/项目根相关），
        # 直接继承会让子 pytest **秒退且 tests=0**（实测守护内 0.003s 返回空xml，
        # 而同一命令在干净 shell 里需 11 分钟）。故显式校正两项必需环境：
        #   PYTHONPATH 含项目根 → conftest / tests 包可导入
        #   PYTHONIOENCODING=utf-8 → Windows 下中文输出不炸管道
        py_path = env.get("PYTHONPATH", "")
        if self.project_root not in py_path.split(os.pathsep):
            env["PYTHONPATH"] = (
                self.project_root + os.pathsep + py_path if py_path
                else self.project_root
            )
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        cmd = [
            self.python_exe, "-m", "pytest", test_path,
            "-q", "--junitxml=" + junit_out,
        ]
        if test_path == FAST_TEST_DIR and self._pytest_timeout_available():
            # 单体用例挂死时按 120s 直接失败，避免整档被拖到 >300s 超时（P1-H）。
            cmd.append("--timeout=120")
        if test_path == FAST_TEST_DIR and os.path.isdir(
                os.path.join(self.project_root, EVOLVED_FEATURE_TEST_DIR)):
            # 与快档同一次 pytest 调用 → 同一份 junit，新增能力可被
            # added_capability 正确识别；且不改变 FAST_TEST_DIR 文件数契约。
            cmd.insert(-2, EVOLVED_FEATURE_TEST_DIR)
        for ig in (ignore_paths or ()):
            cmd.append("--ignore=" + ig)
        # 进程劣化标记：daemon 内 subprocess 会进入「所有子进程 rc=5、
        # stdout/stderr 全空」的状态（2026-12-21 实测：连 `python -c print()`、
        # `cmd /c exit 7`、os.system 都 rc=5 空输出）。
        # **根因不在我们的代码**：捕获形态矩阵显示管道/重定向文件/不传 env/
        # CREATE_NO_WINDOW/shell=True 全部一样失败，且同样的脱离探针在别的
        # 时段完全正常 → 是**环境层对进程创建的瞬时拒绝**（退出码 5 =
        # ERROR_ACCESS_DENIED），会自行恢复。
        # → 因此必须**重试**而不是立刻判死：立刻判死会让 daemon 自愈退出、
        # 自进化整轮被打断（实测一个窗口就足以烧掉一轮）。
        self._last_run_degraded = False
        attempts = max(1, int(os.environ.get("YZT_FITNESS_DEGRADED_RETRIES", "3")))
        retry_delay = float(os.environ.get("YZT_FITNESS_DEGRADED_RETRY_DELAY", "20"))
        _attempt = 0
        proc = None
        _t0 = time.monotonic()
        while True:
            try:
                proc = subprocess.run(
                    cmd, cwd=self.project_root, env=env,
                    capture_output=True, text=True, timeout=timeout,
                )
            except subprocess.TimeoutExpired:
                self._dump_diag(junit_out, test_path, "", "TIMEOUT")
                return False, f"pytest 超时（>{timeout}s）"
            except Exception as exc:  # noqa: BLE001
                self._dump_diag(junit_out, test_path, "", f"EXC: {exc}")
                return False, f"pytest 调用失败: {exc}"
            if os.path.exists(junit_out):
                break
            # 秒退特征：无 xml + rc=5 + stdout/stderr 全空 + 耗时 < 2s。
            # 真实测试失败会产出 xml；pytest 未收集到用例 rc=5 但仍会输出
            # "no tests ran" 到 stdout。三者同时满足才是进程劣化。
            _elapsed = time.monotonic() - _t0
            _degraded = (
                proc.returncode == 5
                and not (proc.stdout or "").strip()
                and not (proc.stderr or "").strip()
                and _elapsed < 2.0
            )
            if not _degraded:
                break
            _attempt += 1
            if _attempt < attempts:
                logger.warning(
                    "[fitness] 子进程被环境瞬时拒绝（rc=5 空输出，耗时 %.2fs）："
                    "%ds 后重试（%d/%d）——环境恢复后即可正常判定",
                    _elapsed, retry_delay, _attempt, attempts,
                )
                time.sleep(retry_delay)
                _t0 = time.monotonic()
                continue
            # 重试用尽 → 落盘诊断 + 分层探针 + 判死（本轮不判测试失败）
            self._last_run_degraded = True
            _sysroot = next(
                (v for k, v in env.items() if k.upper() == "SYSTEMROOT"), "<none>"
            )
            _diag_env = (
                f"returncode={proc.returncode}\n"
                f"cmd={cmd!r}\n"
                f"PYTHONPATH={env.get('PYTHONPATH', '<none>')}\n"
                f"PYTHONHOME={env.get('PYTHONHOME', '<none>')}\n"
                f"SystemRoot={_sysroot}\n"
                f"PATH={env.get('PATH', '<none>')[:500]}\n"
                f"stdout_len={len(proc.stdout or '')} stderr_len={len(proc.stderr or '')}\n"
                + "--- ENV_BUILT_FROM_OS_ENVIRON ---\n"
                + "\n".join(f"{k}={v[:300]}" for k, v in sorted(env.items())) + "\n"
            )
            self._dump_diag(junit_out, test_path, proc.stdout, proc.stderr,
                            extra=_diag_env)
            # 分层子进程探针（2026-12-21 落地，此前只有注释没有实现）：
            # 必须区分三层——「Python 子进程本身起不来」「pytest 模块坏」
            # 「pytest 收集阶段坏」。探针结果写进同一份 diag，
            # 否则 daemon 内的秒退只有 rc=5 一个数字，无法定位。
            probe_txt = self._probe_subprocess_layers(env)
            try:
                with open(self._diag_path(junit_out), "a", encoding="utf-8") as _pf:
                    _pf.write(probe_txt)
            except Exception:  # noqa: BLE001
                pass
            logger.error(
                "[fitness] 裁判进程劣化（subprocess 秒退 rc=5 空输出，"
                "耗时 %.2fs，重试 %d 次仍失败）：需重启 daemon 恢复，本轮不判测试失败",
                _elapsed, attempts,
            )
            return False, (f"JUDGE_DEGRADED:subprocess 秒退 rc=5 空输出"
                           f"（{_elapsed:.2f}s，重试 {attempts} 次）")
        if not os.path.exists(junit_out):
            # 记录 returncode + 关键环境，供 daemon 内秒退事后取证。
            # 2026-12-21 追加分层子进程探针：daemon 内 pytest 恒 rc=5 且
            # stdout/stderr 全空，而已证伪 env 构造 / YZT_* / PATH / 模块遮蔽。
            # 必须区分「Python 子进程本身坏」「pytest 模块坏」「收集阶段坏」。
            _sysroot = next(
                (v for k, v in env.items() if k.upper() == "SYSTEMROOT"), "<none>"
            )
            _diag_env = (
                f"returncode={proc.returncode}\n"
                f"cmd={cmd!r}\n"
                f"PYTHONPATH={env.get('PYTHONPATH', '<none>')}\n"
                f"PYTHONHOME={env.get('PYTHONHOME', '<none>')}\n"
                f"SystemRoot={_sysroot}\n"
                f"PATH={env.get('PATH', '<none>')[:500]}\n"
                f"stdout_len={len(proc.stdout or '')} stderr_len={len(proc.stderr or '')}\n"
                + "--- ENV_BUILT_FROM_OS_ENVIRON ---\n"
                + "\n".join(f"{k}={v[:300]}" for k, v in sorted(env.items())) + "\n"
            )
            self._dump_diag(junit_out, test_path, proc.stdout, proc.stderr,
                            extra=_diag_env)
            return False, f"未产出 junit xml（returncode={proc.returncode}）"
        # 绝不 grep stdout 取失败数（summary 可能被吞 → 假绿）；
        # 失败判据一律走 junit xml。
        return True, (proc.stdout or "")[-300:]

    def _probe_subprocess_layers(self, env: dict) -> str:
        """分层子进程探针：定位「秒退 rc=5」到底坏在哪一层。

        2026-12-21 实测现象：daemon 内跑 acceptance pytest 恒 rc=5、
        stdout/stderr 全空、耗时 < 0.2s；而同一命令在独立进程里完全正常
        （rc=1 + 正常 xml）。判定「进程劣化」只能看到 rc=5 一个数字，
        必须逐层打穿才有根因：

        L1 ``python -c print()``      → Python 子进程本身能否启动
        L2 ``python -m pytest --version`` → pytest 模块能否 import
        L3 ``python -m pytest <目标> --collect-only -q``
                                        → 收集阶段能否完成（用例是否存在）

        三层全绿说明「子进程能力正常」，问题在更上层（调用方状态）；
        某一层红就锁定了那一层。探针自身失败不抛异常——诊断代码不能
        把被诊断的流程搞崩。

        2026-12-21 追加「捕获形态对照」：区分两种完全不同的故障
            (a) 子进程**根本没起来**（内存/配额/句柄不足 → 秒退无输出）
            (b) 子进程起来了，但 **管道捕获** 这一步坏掉（stdout 丢失）
        对照手段：同一个 ``python -c print`` 分别用
            管道(capture_output=True) / 继承父进程 stdout / 重定向到文件 /
            shell=True / os.system 跑，rc 与产物各不相同即为答案。
        """
        import subprocess as _sp

        lines = ["--- LAYERED PROBE ---"]
        _probes = [
            ("L1 python -c print", [self.python_exe, "-c", "print('probe-ok')"]),
            ("L2 pytest --version", [self.python_exe, "-m", "pytest", "--version"]),
        ]
        for label, pcmd in _probes:
            try:
                r = _sp.run(pcmd, cwd=self.project_root, env=env,
                            capture_output=True, text=True, timeout=30)
                lines.append(
                    f"{label}: rc={r.returncode} "
                    f"stdout={(r.stdout or '')[:200]!r} "
                    f"stderr={(r.stderr or '')[:200]!r}"
                )
            except Exception as exc:  # noqa: BLE001
                lines.append(f"{label}: EXC {type(exc).__name__}: {exc}")

        # ── 捕获形态对照（区分「没起来」vs「管道坏」）──
        lines.append("--- CAPTURE SHAPE MATRIX ---")
        _nowin = getattr(_sp, "CREATE_NO_WINDOW", 0x08000000) \
            if os.name == "nt" else 0
        _marker = os.path.join(self.results_dir, "_probe_marker.txt")
        _cases = [
            ("M1 继承父stdout(无捕获)", dict(capture_output=False), None),
            ("M2 stdout重定向到文件", dict(stdout="__FILE__"), None),
            ("M3 不传env(直接继承)", dict(capture_output=True), "NOENV"),
            ("M4 CREATE_NO_WINDOW", dict(capture_output=True), "NOWIN"),
            ("M5 shell=True", dict(capture_output=True), "SHELL"),
        ]
        for label, kwargs, mode in _cases:
            try:
                cmd = [self.python_exe, "-c", "print('shape-ok')"]
                use_env = env
                if mode == "NOENV":
                    use_env = None
                    kwargs = dict(kwargs)
                    kwargs.pop("env", None)
                if mode == "NOWIN":
                    kwargs = dict(kwargs)
                    kwargs["creationflags"] = _nowin
                if mode == "SHELL":
                    cmd = '"%s" -c "print(\'shape-ok\')"' % self.python_exe
                _fh = None
                if kwargs.get("stdout") == "__FILE__":
                    kwargs = dict(kwargs)
                    kwargs["stdout"] = _fh = open(_marker, "wb")
                    kwargs["stderr"] = _sp.STDOUT
                t0 = time.monotonic()
                try:
                    r = _sp.run(cmd, cwd=self.project_root,
                                env=use_env, timeout=30, **kwargs)
                finally:
                    if _fh is not None:
                        _fh.close()
                _dt = time.monotonic() - t0
                if mode == "M2":
                    try:
                        with open(_marker, "rb") as _rf:
                            _body = _rf.read(200).decode("utf-8", "replace")
                    except Exception:
                        _body = "<no-file>"
                    lines.append(f"{label}: rc={r.returncode} dur={_dt:.2f}s "
                                 f"file={_body!r}")
                else:
                    lines.append(f"{label}: rc={r.returncode} dur={_dt:.2f}s "
                                 f"stdout={(getattr(r, 'stdout', '') or '')[:120]!r}")
            except Exception as exc:  # noqa: BLE001
                lines.append(f"{label}: EXC {type(exc).__name__}: {exc}")
        try:
            # os.system 走 cmd.exe，完全绕开 Python 的管道实现
            _rc = os.system("echo shape-ok-os-system")
            lines.append(f"M6 os.system: rc={_rc}")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"M6 os.system: EXC {exc}")

        try:
            import sys as _sys

            lines.append(
                f"parent: pid={os.getpid()} cwd={os.getcwd()} "
                f"executable={_sys.executable} "
                f"pytest_in_parent={'pytest' in _sys.modules} "
                f"subprocess_patched={getattr(_sp, '__file__', '')} "
                f"threads={_sys._current_frames() and len(_sys._current_frames())}"
            )
        except Exception as exc:  # noqa: BLE001
            lines.append(f"parent info: EXC {exc}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _diag_path(junit_out: str) -> str:
        """诊断文件路径（与 _dump_diag 保持同一规则）。"""
        return junit_out.replace(".xml", ".diag.txt")

    def _dump_diag(
        self,
        junit_out: str,
        test_path: str,
        stdout: str,
        stderr: str,
        extra: str = "",
    ) -> None:
        """评测异常时把子进程输出落盘 —— 否则「tests=0」这类静默失败无从查证。

        ``extra`` 携带 returncode / env 诊断（2026-12-21 加）：daemon 内曾出现
        acceptance pytest 秒退且 stdout/stderr 全空，无 returncode 时无法区分
        「pytest 没收集到用例」与「子进程根本没启动」。这些信息是定位根因的
        唯一现场证据，必须落盘。
        """
        try:
            path = junit_out.replace(".xml", ".diag.txt")
            with open(path, "w", encoding="utf-8", errors="replace") as f:
                f.write(f"test_path={test_path}\n")
                f.write(f"cwd={self.project_root}\n")
                f.write(f"python_exe={self.python_exe}\n")
                if extra:
                    f.write(f"--- EXTRA ---\n{extra}\n")
                f.write(f"--- STDOUT ---\n{stdout or ''}\n")
                f.write(f"--- STDERR ---\n{stderr or ''}\n")
            logger.warning("fitness 诊断已落盘: %s", path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fitness 诊断落盘失败: %s", exc)

    @staticmethod
    def _load_failures(junit_path: str) -> tuple[set[str], int, set[str]]:
        """从 junit xml 提取失败用例集合。返回 (失败标识集, 总数, 实际跑过的集合)。

        标识用 `类::方法`（剥掉参数化编号），避免参数化实例互相干扰。
        **必须同时返回「实际跑过的用例集」**：差分只能在同范围内做，否则
        快速档只跑 4 个用例会把它没跑到的 49 条基线失败全算成「修复了」——
        这正是假 ACCEPT 的来源（2026-10-07 实测踩到）。
        """
        tree = ET.parse(junit_path)
        root = tree.getroot()
        suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
        failed: set[str] = set()
        seen: set[str] = set()
        for suite in suites:
            for case in suite.iter("testcase"):
                cls = case.get("classname") or ""
                name = (case.get("name") or "").split("[")[0]
                ident = f"{cls}::{name}" if cls else name
                seen.add(ident)
                if case.find("failure") is not None or case.find("error") is not None:
                    failed.add(ident)
        return failed, len(seen), seen

    # ------------------------------------------------------------------
    # 基线
    # ------------------------------------------------------------------
    def baseline_path_for(
        self, test_path: str, ignore_paths: Optional[tuple] = None,
    ) -> str:
        """按测试范围分档的基线路径。

        **每档必须有各自的基线**：用全量基线去差分快速档的结果，等于把
        没跑到的失败全算成「修复」（2026-10-07 的假 ACCEPT 即此）。
        路径用测试范围的 md5，避免非法字符。
        **ignore_paths 参与 tag**：fast 档加排除集后范围变了，旧基线
        （含慢测试范围）必须自动失效（2026-11-16 R657 超时回滚教训）。
        """
        import hashlib
        tag_src = test_path + ("|" + ",".join(ignore_paths) if ignore_paths else "")
        # 阶段 0.1（2026-12-07）：**刻意不把测试集指纹放进路径**。
        # 直觉做法是"指纹变了就换路径 → 旧基线失效 → 重建"，但重建发生在
        # **改动已落盘之后**（门5.9 在 evaluate() 里才建基线），会把本次进化
        # 新增的测试一并吸收进新基线 → ``added_cases = seen - seen_base``
        # 恒为空 → **IMPROVED 检测能力被彻底摧毁**（比原缺陷更糟）。
        #
        # 正确做法：**路径保持稳定**，改为「评测成功后推进基线的 seen 集合」
        # （见 ``_advance_baseline``）。这样同一批新用例只会被记账一次，
        # 而不会在之后每一轮被重复算作「新增能力」。
        tag = hashlib.md5(tag_src.encode("utf-8")).hexdigest()[:10]
        scope = "full" if test_path == FULL_TEST_DIR else os.path.basename(
            test_path.rstrip("/\\")
        )
        scope = "".join(ch for ch in scope if ch.isalnum() or ch in "._-")[:40]
        return os.path.join(self.results_dir, f"baseline_{scope}_{tag}.json")

    def baseline(
        self,
        refresh: bool = False,
        test_path: str = FAST_TEST_DIR,
        timeout: int = 1800,
        allow_full: bool = False,
        record_seen: bool = True,
    ) -> Optional[set[str]]:
        """取该档的预存在失败基线；首次（或 refresh）自动跑并落盘。

        分档基线是「差分只在同范围内做」的前提（铁律二）。
        **默认与 ``evaluate`` 的默认档一致（fast）** —— 早先默认全量，
        导致「随手调baseline()」就会触发 11 分钟全量跑。
        全量需显式传 ``test_path=FULL_TEST_DIR, allow_full=True``。

        Args:
            record_seen: 是否把本次跑到的用例全集写进基线的 ``seen``。
                **阶段 0.1（2026-12-07）新增**：``evaluate()`` 在改动**已落盘**
                之后才兜底建基线（此时基线文件缺失），那次跑的 pytest 看到的是
                **改动后**的代码 —— 若把它的 seen 写进基线，本次进化新增的
                测试就会被当成"基线里本来就有" → ``added_cases`` 恒为空 →
                IMPROVED 检测能力被摧毁。故 evaluate 兜底建基线时传
                ``record_seen=False``：seen 只由 ``_advance_baseline`` 在
                评测成功后写入。

                显式调用 ``baseline()`` 建基线（改动前）时保持默认 True ——
                那才是"基线应该反映的状态"。
        """
        if not self.enabled:
            return None
        if test_path == FULL_TEST_DIR and not allow_full:
            logger.warning(
                "fitness：拒绝无显式许可的全量基线（%s，约 11 分钟）。"
                "确需建立请传 allow_full=True。", test_path,
            )
            return None
        # fast 档自动排除慢集成测试（与 evaluate 保持一致——铁律二）
        ignore_paths = FAST_IGNORE_PATHS if test_path == FAST_TEST_DIR else None
        path = self.baseline_path_for(test_path, ignore_paths=ignore_paths)
        if not refresh and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    return set(json.load(f).get("failures", []))
            except Exception as exc:  # noqa: BLE001
                logger.warning("fitness 基线读取失败(%s)，重跑", exc)
        junit = os.path.join(
            self.results_dir,
            f"baseline_{os.path.basename(path).replace('.json', '')}.xml",
        )
        logger.info("fitness：建立基线（%s）…", test_path)
        ok, summary = self._run_pytest(
            test_path, junit, timeout=timeout, ignore_paths=ignore_paths,
        )
        if not ok:
            logger.error("fitness 基线建立失败（%s）：%s", test_path, summary)
            return None
        fails, total, _seen = self._load_failures(junit)
        try:
            with open(path, "w", encoding="utf-8") as f:
                _payload = {
                    "failures": sorted(fails),
                    "total": total,
                    # 2026-12-04（任务25）：保存基线**用例全集**。
                    # 只有 failures 无法区分「原有用例仍失败」与「新增用例全过」
                    # —— 后者是真实进化的信号（新增了带测试的能力），
                    # 前者是存量问题。没有用例全集就永远判不出「新增能力」。
                    "scope": test_path,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
                if record_seen:
                    _payload["seen"] = sorted(_seen)
                    _payload["fingerprint"] = _test_fingerprint(
                        test_path, ignore_paths
                    )
                else:
                    # 兜底建基线（改动已落盘）：**不写本次 seen**，
                    # 避免把本次进化新增的测试当成"基线里本来就有"。
                    # 但要**保留历史 seen**（若存在）—— 清空会让
                    # added_cases 恒空 → IMPROVED 永远判不出（比原缺陷更糟）。
                    _old_seen = []
                    try:
                        with open(path, encoding="utf-8") as _rf:
                            _old_seen = (json.load(_rf) or {}).get("seen", []) or []
                    except Exception:  # noqa: BLE001
                        _old_seen = []
                    _payload["seen"] = sorted(_old_seen)
                    _payload["seen_note"] = (
                        "兜底建基线：保留历史 seen，未记录本次（改动后状态）"
                    )
                json.dump(_payload, f, ensure_ascii=False, indent=2)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fitness 基线落盘失败: %s", exc)
        logger.info("fitness 基线建立[%s]：%d/%d 通过，%d 预存在失败",
                    test_path, total - len(fails), total, len(fails))
        return fails

    def _baseline_failures_for_eval(
        self,
        test_path: str,
        timeout: int = 1800,
        mode: Optional[str] = None,
    ) -> tuple[Optional[set[str]], set[str]]:
        """取差分基线，并用历史稳定失败自愈过期的基线 JSON。

        返回 ``(baseline_fails, recovered)``；基线无法建立时返回 ``(None, set())``。
        自愈只合并「历史反复出现」的预存在失败，**绝不吸收首次出现的新失败**，
        也不触碰 ``seen`` / ``fingerprint``，因此不会破坏 IMPROVED 检测。
        """
        base = self.baseline(
            test_path=test_path, timeout=timeout, record_seen=False,
        )
        if base is None:
            return None, set()
        try:
            recovered = recurring_preexisting_failures(
                os.path.join(self.results_dir, "history.jsonl"), mode=mode,
            ) - base
        except Exception:  # noqa: BLE001
            return base, set()
        # recovered 本身已要求「≥3 次独立裁决反复出现」，单条也足以证明
        # 是预存在失败；不再要求批量 ≥3 条，避免单条稳定噪声反复误拒。
        if not recovered:
            return base, set()
        merged = base | recovered
        ignore_paths = FAST_IGNORE_PATHS if test_path == FAST_TEST_DIR else None
        path = self.baseline_path_for(test_path, ignore_paths=ignore_paths)
        try:
            with open(path, encoding="utf-8") as f:
                payload = json.load(f)
            payload["failures"] = sorted(merged)
            payload["drift_recovered_at"] = time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
            )
            payload["drift_recovered_count"] = len(recovered)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            logger.info(
                "fitness 基线漂移自愈：补入 %d 条历史稳定预存在失败（%s）",
                len(recovered), path,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("fitness 基线自愈落盘失败（不影响本次裁决）: %s", exc)
        return merged, recovered

    def baseline_seen(self, test_path: str, ignore_paths: Optional[tuple] = None) -> set:
        """读基线记录的**用例全集**（2026-12-04 任务25 新增）。

        基线 JSON 里现在保存 ``seen``（当年实际跑到的所有用例标识）。
        老基线（2026-12-04 之前建的）没有这个字段 → 返回空集，
        此时「新增能力」判定自动降级为「不可判定」，不误报。
        """
        path = self.baseline_path_for(test_path, ignore_paths=ignore_paths)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:  # noqa: BLE001
            return set()
        return set(data.get("seen", []) or [])

    def _advance_baseline(
        self, test_path: str, ignore_paths: Optional[tuple],
        seen: set, fingerprint: str,
    ) -> None:
        """评测成功后**推进基线的 seen 集合**（阶段 0.1，2026-12-07）。

        **要解决的问题**：``added_cases = seen_now - seen_base``。
        若 ``seen_base`` 永不更新，那么**同一批新用例会在之后每一轮被
        反复算作「新增能力」**。实测：12-07 的 15 条 IMPROVED 全部是
        同一批 17 项的重复计数（其中此前从未记录过的 = **0/17**）——
        fitness 报的不是真实进化，是记账重复。

        **为什么不用「指纹进路径 → 失效重建」**：重建发生在改动落盘**之后**
        （门5.9 在 ``evaluate()`` 内建基线），会把本次进化新增的测试
        一并吸收进新基线 → ``added_cases`` 恒为空 → IMPROVED 检测能力
        被彻底摧毁（比原缺陷更糟）。

        **本方法的语义**：基线是「上一次评测时点」的状态。评测成功跑完后，
        把它推进到本次实际跑到的集合 —— 于是"新增"只相对于**上一次评测**
        而言，同一批用例只会被记账一次。

        ⚠️ **seen 用并集而非覆盖**：本轮没跑到的用例（分档差异、临时跳过）
        不能从基线里消失 —— 否则它们会在下一轮被当成"新增"重新记账，
        制造新的假 IMPROVED。故 ``seen_new = seen_base ∪ seen_now``。

        同时记录 ``fingerprint``（测试集内容指纹）与 ``seen_at``（推进时间），
        供诊断"测试集是否在评测期间发生变化"。

        ⚠️ 只有**评测成功且判定非 REJECT** 时才推进：REJECT 意味着改动被
        回滚，此刻的 seen 不代表"已落盘的能力"，推进会掩盖真实的新增。
        """
        path = self.baseline_path_for(test_path, ignore_paths=ignore_paths)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:  # noqa: BLE001
            return
        # 并集推进：保留历史上跑到的用例，避免它们在下一轮被当成"新增"
        prev_seen = set(data.get("seen", []) or [])
        data["seen"] = sorted(prev_seen | set(seen))
        data["fingerprint"] = fingerprint
        data["seen_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fitness 基线推进失败: %s", exc)

    # ------------------------------------------------------------------
    # 验收测试（真实任务专用，与选版基线物理隔离）
    # ------------------------------------------------------------------
    def evaluate_acceptance(
        self,
        node_ids: list[str],
        timeout: int = 120,
    ) -> dict[str, Any]:
        """独立跑真实任务的 acceptance_test，不写 FAST 基线、不推进 seen。

        与选版用的 fast 档严格隔离：独立 junit 文件、不进 baseline、不调
        ``_advance_baseline``。否则把验收用例混进 ``FAST_TEST_DIR`` 会改变
        每轮差分指纹，形成「自己写测试给自己判」的假绿。

        Returns:
            `{ok, node_ids, failed, seen, total, all_passed, coverage_gap, summary}`
            失败标识格式同 ``_load_failures``（``类::方法``）。
        """
        ids = [
            str(n).strip().replace("\\", "/")
            for n in (node_ids or []) if str(n).strip()
        ]
        out: dict[str, Any] = {
            "ok": False, "node_ids": ids, "failed": [], "seen": [],
            "total": 0, "all_passed": False, "coverage_gap": [],
            "summary": "", "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if not ids:
            out["summary"] = "acceptance node_ids 为空"
            return out

        # 前置校验：目标测试文件必须存在。2026-12-21 事故中 rollback 误删了
        # 验收测试文件，pytest returncode=5（no tests collected）且 stdout 空，
        # 被下游误判 acceptance_not_reproducible（"测试陈旧"），掩盖了"文件被删"
        # 这一事实。这里显式报错，让根因在 summary 里一眼可见。
        missing = []
        for nid in ids:
            fpath = nid.split("::", 1)[0]
            if not os.path.isfile(os.path.join(self.project_root, fpath)):
                missing.append(fpath)
        if missing:
            out["summary"] = (
                f"acceptance 测试文件不存在（可能被误删）: {sorted(set(missing))}"
            )
            out["coverage_gap"] = sorted(set(missing))
            return out

        stamp = hashlib.md5("\n".join(ids).encode("utf-8")).hexdigest()[:10]
        junit = os.path.join(
            self.results_dir,
            f"acceptance_{int(time.time())}_{stamp}.xml",
        )
        ok, summary = self._run_pytest(
            " ".join(ids), junit, timeout=timeout, ignore_paths=None,
        )
        out["summary"] = summary
        if getattr(self, "_last_run_degraded", False):
            # 裁判进程失效，不是测试失败：下游必须把它与 not_reproducible
            # 严格区分，否则会把有效任务当"测试陈旧"烧掉（2026-12-21 事故）。
            out["degraded"] = True
            out["summary"] = f"acceptance 裁判进程失效（非测试失败）: {summary}"
            return out
        if not ok:
            out["summary"] = f"acceptance pytest 未产出结果: {summary}"
            return out
        try:
            failed, total, seen = self._load_failures(junit)
        except Exception as exc:  # noqa: BLE001
            out["summary"] = f"acceptance junit 解析失败: {exc}"
            return out

        # 覆盖率：请求的每个测试方法都必须真的跑到（拼错 node id 不得假通过）
        want = {n.split("::")[-1].split("[")[0] for n in ids}
        got = {s.split("::")[-1] for s in seen}
        gap = sorted(want - got)
        out.update({
            "ok": True,
            "failed": sorted(failed),
            "seen": sorted(seen),
            "total": total,
            "coverage_gap": gap,
            # 全过 = 跑到了、零失败、且请求的 node 全部被覆盖
            "all_passed": bool(total > 0 and not failed and not gap),
        })
        if gap:
            out["summary"] += f"；未覆盖 node: {gap}"
        return out

    # ------------------------------------------------------------------
    # 评测
    # ------------------------------------------------------------------
    def evaluate(
        self,
        baseline_fails: Optional[set[str]] = None,
        mode: str = "fast",
        test_path: Optional[str] = None,
        timeout: Optional[int] = None,
        allow_full: bool = False,
    ) -> FitnessResult:
        """包装层：调用真裁决并把结构化结果写进捕获槽（上穿 RegressionGate）。

        原 evaluate 有 6 个 return 出口，逐处插桩必漏；改名 _evaluate_inner
        后在此统一捕获，任何出口都经过这里。捕获失败绝不影响裁决本身。
        """
        with _FITNESS_EVAL_LOCK:
            res = self._evaluate_inner(
                baseline_fails=baseline_fails, mode=mode, test_path=test_path,
                timeout=timeout, allow_full=allow_full,
            )
        try:
            _CAPTURED_FITNESS.append(res)
        except Exception as exc:  # noqa: BLE001
            logger.debug("fitness 捕获槽写入失败（不影响裁决）: %s", exc)
        return res

    def _evaluate_inner(
        self,
        baseline_fails: Optional[set[str]] = None,
        mode: str = "fast",
        test_path: Optional[str] = None,
        timeout: Optional[int] = None,
        allow_full: bool = False,
    ) -> FitnessResult:
        """跑测试并与基线比对本次改动的真实收益/退化。

        默认 **fast 档**（``tests/unit/auto_evolve``，约 21s/46 用例）。
        全量档（11 分 42 秒）只用于最终裁决——放在每轮同步路径上会把
        进化循环拖死（实测一轮 ≈ 12 分钟 vs 守护 90~120 秒轮间休眠）。

        ``full`` 档必须显式传 ``allow_full=True``：它有两个已实测的坑
        （① 11 分钟拖死循环；② 在守护的长期进程里曾出现 0.003 秒返回
        ``tests=0`` 的静默失败）。默认拒绝，让误用显式暴露而不是静默降级。
        """
        if not self.enabled:
            return FitnessResult(ok=False, verdict="UNKNOWN", reason="fitness 判定器已禁用")
        if mode == "full" and not allow_full:
            return FitnessResult(
                ok=False, verdict="REJECT", mode=mode,
                reason=("拒绝使用 full 档：单次约 11 分 42 秒（实测5050 用例），"
                        "会拖死进化循环；且在守护长期进程内曾出现 0.003s 返回 "
                        "tests=0 的静默失败。确需全量复核请显式传 allow_full=True。"),
            )

        t0 = time.monotonic()
        if mode == "fast":
            target = test_path or FAST_TEST_DIR
            # P6-AF 实测（2026-12-26）：fast 档已增长到 1200+ 用例；修复
            # test_fitness_judge_degraded 里 40s 真实 sleep 后单次约 172s
            # （修复前 212s，守护负载下历史峰值 291s）。原 300s 余量过窄，
            # 调至 420s 留足 ~2.4x 余量；仍保留 fail-closed 与 junit 校验。
            default_timeout = 420
        elif mode == "frozen":
            # 冻结留出基准：用例少、全是不变量断言，秒级完成。
            # 独立于 fast 档的基线路径（baseline_path_for 按 test_path 分档），
            # 保证「选版用的测试」与「复核用的测试」物理隔离。
            target = test_path or FROZEN_HOLDOUT_TEST_DIR
            default_timeout = 300
        elif mode == "heldout":
            target = test_path or HELDOUT_TEST_DIR
            default_timeout = 600
        else:
            target = test_path or FULL_TEST_DIR
            default_timeout = 1800
        # 运维可按机器性能调速（2027-01-02 round 897 实测：弱机负载下
        # fast 档评测峰值 291s、默认 420s 偏紧的机器可放宽；探针窗口短
        # 的环境可收紧）。仅覆盖未显式传 timeout 的调用，fail-closed 语义不变。
        try:
            env_timeout = int(os.environ.get(
                f"YZT_FITNESS_{mode.upper()}_TIMEOUT", "0") or "0")
        except ValueError:
            env_timeout = 0
        timeout = timeout or env_timeout or default_timeout
        # fast 档自动排除慢集成测试（与 baseline 保持一致——铁律二）
        ignore_paths = FAST_IGNORE_PATHS if target == FAST_TEST_DIR else None

        _recovered: set[str] = set()
        if baseline_fails is None:
            # 阶段 0.1：record_seen=False —— 此刻改动已落盘，
            # 建基线跑到的 seen 是"改动后"的状态，写进基线会把本次进化
            # 新增的测试当成基线原有 → added_cases 恒空 → IMPROVED 检测
            # 能力被摧毁。seen 只由评测成功后的 _advance_baseline 推进。
            # 基线漂移自愈：若静态基线过期，用历史稳定失败补齐 P2P 护栏，
            # 避免把预存在失败/环境守卫噪声误判为本次改动引入的回归。
            baseline_fails, _recovered = self._baseline_failures_for_eval(
                target, timeout=timeout, mode=mode,
            )
            if baseline_fails is None:
                return FitnessResult(ok=False, verdict="UNKNOWN",
                                     reason="无法建立基线，拒绝裁决（fail-closed）")

        junit = os.path.join(self.results_dir, f"eval_{mode}_{int(t0)}.xml")
        ok, summary = self._run_pytest(
            target, junit, timeout=timeout, ignore_paths=ignore_paths,
        )
        elapsed = time.monotonic() - t0
        if not ok:
            return FitnessResult(ok=False, verdict="REJECT", mode=mode,
                                 elapsed_sec=elapsed,
                                 reason=f"测试未跑出结果，拒绝裁决（fail-closed）：{summary}")

        after_fails, total, seen = self._load_failures(junit)

        # ---- 铁律：差分必须限定在**本次实际跑到的范围**内 ----
        # 否则快速档只跑 N 个用例会把它没跑到的基线失败全算成「修复」，
        # 产生假 ACCEPT（2026-10-07 实测：4 个用例的评测声称"修复了 49 个"）。
        base_in_scope = baseline_fails & seen
        after_in_scope = after_fails & seen
        new_fail = sorted((after_in_scope - base_in_scope) - FLAKY_LIVE_DATA_IDENTS)
        fixed = sorted((base_in_scope - after_in_scope) - FLAKY_LIVE_DATA_IDENTS)
        not_covered = len(baseline_fails - seen)

        # ── 新增能力识别（2026-12-04 任务25）──
        # 旧口径只看「失败用例减少」，于是**新增能力永远判 NEUTRAL**：
        # 12-04 实测 12 次落地，pass_count 443→460 看似进步，实为
        # total_count 445→462 同步上涨（分母涨、分子同步涨），失败集合逐用例
        # 比对完全相同 —— 净收益为零，但「新增了带测试的能力」这件事
        # 在旧口径里**不可见**，真实进化无法被记账（ACCEPT 自 10-07 冻结）。
        #
        # 新口径：把「本次新增且通过」的用例单独记为能力增量。
        #   - 基线用例集来自 baseline JSON 的 ``seen`` 字段；
        #   - 老基线没有该字段 → seen_base 为空 → 增量不可判定（不误报）；
        #   - 新增用例**全部通过**才算能力增量（新增了失败用例已被 REJECT 拦）。
        seen_base = self.baseline_seen(target, ignore_paths=ignore_paths)
        added_cases: list = []
        if seen_base:
            added_cases = sorted(seen - seen_base)
        added_passing = [c for c in added_cases if c not in after_in_scope]
        # 能力增量只认「新增测试文件/类」带来的新覆盖面，纯参数化实例
        # （同一 class+method 的不同 [param]）不计入。
        added_capability = sorted({
            c for c in added_passing
            if c.split("::")[0] not in {
                x.split("::")[0] for x in seen_base
            }
        })

        # ---- 裁决铁律：新引入失败必须为 0；且不得「声称修复」范围外的东西 ----
        if new_fail:
            verdict = "REJECT"
            ok_flag = True   # 评测本身有效，确实测出了退化
            reason = (f"本次改动引入 {len(new_fail)} 个新失败"
                      f"（如 {new_fail[:3]}）")
        elif len(seen) == 0:
            # 零覆盖：评测**没有效**（ok=False），fail-closed 拒绝裁决。
            # ok 语义 = 「本次结果是否可用于决策」，零覆盖时不可用，
            # 否则调用方会把「什么都没测到」误读成「一切正常」。
            verdict = "UNKNOWN"
            ok_flag = False
            reason = "本次评测未覆盖任何用例，拒绝裁决（fail-closed）"
        else:
            # 新增能力也算收益：新增了带测试的新覆盖面且全部通过
            # → 判 IMPROVED（真实进化被记账）。
            # 注意不与 ACCEPT 混用：ACCEPT 保留给「修好了原本坏的」，
            # IMPROVED 表示「新增了原本没有的能力」——两者都是正收益，
            # 但语义不同，便于区分"修复型进化"与"扩展型进化"。
            #
            # ── 阶段 0.4：净能力判据（2026-12-07）──
            # 原口径只问"有没有新增用例"，不问"这次新增**净**赚了多少"。
            # 于是「新增 3 项能力」与「新增 3 项能力但同时新增 2 个失败」
            # 在 IMPROVED 这条分支上无法区分（后者已被 new_fail 分支拦，
            # 但**分母口径**仍缺失：新增用例数本身会抬高 pass_count，
            # 让"看起来通过数变多"）。净能力口径明确：
            #   净能力 = 新增且通过的能力项 − 新增失败项
            # 净能力 ≤ 0 时不得判 IMPROVED（宁可不报，也不误报）。
            _net_capability = len(added_capability) - len(new_fail)
            if fixed:
                verdict = "ACCEPT"
            elif added_capability and _net_capability > 0:
                verdict = "IMPROVED"
            else:
                verdict = "NEUTRAL"
            ok_flag = True
            reason = (f"在本次覆盖的 {len(seen)} 个用例内：新失败 0，"
                      f"修复 {len(fixed)} 个")
            if added_capability:
                reason += f"；新增能力 {len(added_capability)} 项"
            elif added_passing:
                reason += (f"；新增通过用例 {len(added_passing)} 个"
                           f"（均为既有类内的参数化实例，不计为能力增量）")
            if not_covered:
                # 明确写出覆盖缺口，避免把「没跑」读成「好了」
                reason += f"；另有 {not_covered} 个基线失败用例本次未覆盖（未判定）"

        if _recovered:
            reason += f"；基线自愈补入 {len(_recovered)} 条历史预存在失败"

        res = FitnessResult(
            ok=ok_flag,
            pass_count=total - len(after_in_scope),
            total_count=total,
            new_failures=new_fail,
            fixed=fixed,
            failures=sorted(after_fails),
            pre_existing_failures=len(after_in_scope & base_in_scope),
            verdict=verdict,
            reason=reason,
            elapsed_sec=elapsed,
            mode=mode,
            added_cases=added_passing,
            added_capability=added_capability,
        )
        self._record(res)
        logger.info("fitness 裁决=%s（%s）：通过 %d/%d，新失败 %d，修复 %d，用时 %.1fs",
                    verdict, reason, res.pass_count, res.total_count,
                    len(new_fail), len(fixed), elapsed)

        # ── 阶段 0.1：评测成功后推进基线 seen（防止同一批新用例被反复记账）──
        # 只在「评测有效 且 判定不是 REJECT」时推进：
        #   - REJECT 意味着改动会被回滚，此刻的 seen 不代表已落盘的能力；
        #   - UNKNOWN（零覆盖）意味着评测无效，seen 为空，推进会清空基线。
        # 推进后，"新增"只相对于**上一次评测**而言 → 同一批用例只记一次。
        if ok_flag and verdict != "REJECT" and seen:
            try:
                self._advance_baseline(
                    target, ignore_paths, seen,
                    _test_fingerprint(target, ignore_paths),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("fitness 基线推进异常（不影响裁决）: %s", exc)
        return res

    def _record(self, res: FitnessResult) -> None:
        path = os.path.join(self.results_dir, "history.jsonl")
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(res.to_dict(), ensure_ascii=False) + "\n")
        except Exception as exc:  # noqa: BLE001
            logger.warning("fitness 结果落盘失败: %s", exc)

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------
    def stats(self) -> dict:
        path = os.path.join(self.results_dir, "history.jsonl")
        rows: list[dict] = []
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            try:
                                rows.append(json.loads(line))
                            except Exception:  # noqa: BLE001
                                continue
            except Exception:  # noqa: BLE001
                pass
        by_verdict: dict[str, int] = {}
        for r in rows:
            v = str(r.get("verdict", "?"))
            by_verdict[v] = by_verdict.get(v, 0) + 1
        return {
            "evaluations": len(rows),
            "by_verdict": by_verdict,
            "has_baseline": os.path.exists(self.baseline_path_for(FULL_TEST_DIR)),
            "baseline_scopes": {
                os.path.basename(p): True
                for p in (
                    self.baseline_path_for(FULL_TEST_DIR),
                    self.baseline_path_for(FAST_TEST_DIR),
                    self.baseline_path_for(HELDOUT_TEST_DIR),
                    self.baseline_path_for(FROZEN_HOLDOUT_TEST_DIR),
                )
                if os.path.exists(p)
            },
            "results_dir": self.results_dir,
        }


# ----------------------------------------------------------------------
# 相关测试挑选：把被改文件映射到可能相关的测试（用于快速档）
# ----------------------------------------------------------------------
#: 把被改模块名映射到**测试文件名前缀**（而非任意子串）。
#: 用前缀匹配而非 `in`，避免 test_tag_parser.py 被 json_parser 命中这类假匹配。
_SRC_TO_TEST_HINT = (
    (re.compile(r"^json_parser$"), ("test_json_parser", "test_json_repo")),
    (re.compile(r"^skill_atoms$"), ("test_skill_atom", "test_github_skill_import")),
    (re.compile(r"^agent_dev$"), ("test_agent_dev", "test_evolution_hardening",
                                   "test_self_evolution_gaps")),
    (re.compile(r"^discovery_loop$"), ("test_discovery",)),
    (re.compile(r"^evolution_governance$"), ("test_governance",)),
    (re.compile(r"^evolution_dashboard$"), ("test_dashboard",)),
    (re.compile(r"^source_evolution$"), ("test_source_evolution", "test_evolution")),
    (re.compile(r"^orchestrator$"), ("test_orchestrator", "test_rsi")),
    (re.compile(r"^rsi_loop$"), ("test_rsi_loop", "test_rsi")),
    (re.compile(r"^archive$"), ("test_archive", "test_rsi")),
)


def related_test_paths(file_path: str, project_root: str,
                       max_results: int = 20) -> list[str]:
    """按**测试文件名前缀**挑选可能相关的测试（**仅用于快速档启发**）。

    诚实边界：这**不是**真正的 held-out 划分，只是加速用的启发式。
    真 held-out 需要人工划定与被改模块无关的测试子集并落盘配置。

    匹配用 `startswith`（前缀）而非子串包含：子串匹配会把
    ``test_tag_parser.py`` 误判为 ``json_parser.py`` 的相关测试。
    """
    base = os.path.basename(file_path)
    stem = os.path.splitext(base)[0]
    prefixes: list[str] = []
    for pat, pres in _SRC_TO_TEST_HINT:
        if pat.match(stem):
            prefixes = list(pres)
            break
    if not prefixes:
        return []
    unit = os.path.join(project_root, "tests", "unit")
    if not os.path.isdir(unit):
        return []
    out: list[str] = []
    for p in Path(unit).rglob("test_*.py"):
        low = p.name.lower()
        if any(low.startswith(pre) for pre in prefixes):
            out.append(os.path.relpath(str(p), project_root))
            if len(out) >= max_results:
                break
    return out
