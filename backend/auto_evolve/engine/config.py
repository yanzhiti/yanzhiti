# -*- coding: utf-8 -*-
"""引擎全局配置。

集中管理文件路径、开关与阈值，便于在后端 / console 接入时统一覆盖。
借鉴早期 EDA 原型项目 negentropy/config.py 的设计：用 dataclass + 单例 _CONFIG。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class EngineConfig:
    """自进化引擎配置。

    所有路径默认落在 auto_evolve/engine/data 下，确保对仓库零侵入。
    """

    #: 数据存储根目录（JSONL / 日志）。可用环境变量覆盖。
    data_dir: str = field(
        default_factory=lambda: os.environ.get(
            "YZT_ENGINE_DATA",
            os.path.join(os.path.dirname(__file__), "data"),
        )
    )

    # ---- 反馈闭环 ----
    #: 一条对话轮次被判定为"差评"的评分阈值（<= 该值记为负样本）
    negative_rating_threshold: float = 2.0
    #: 工具返回错误时是否自动记为 D1 负反馈
    auto_tool_failure_feedback: bool = True

    # ---- 失败自愈 ----
    #: 连续失败多少次触发自愈循环（反思 -> 提炼候选）
    fail_trigger_count: int = 3
    #: 自愈循环最大尝试次数，避免死循环
    max_heal_attempts: int = 5

    # ---- 技能提炼 ----
    #: 同一类成功模式出现多少次后提炼为正式 Skill
    skill_min_support: int = 3
    #: 提炼出的 Skill 候选进入正式库的置信度阈值
    skill_confidence_threshold: float = 0.6

    # ---- 自动出题 / Curriculum（借鉴 EnvHarness 任务生成器）----
    #: 练习题难度上限（0~1）：避免一上来出远超能力边界的题，渐进式爬升。
    task_max_difficulty: float = 0.7
    #: 每次自动出题的默认数量。
    task_batch_size: int = 3

    # ---- Test-Then-Update (NeSy-Spatial) ----
    #: When True, execution records are buffered before updating metrics,
    #: preventing the current sample's feedback from patching its own answer.
    strict_test_then_update: bool = False
    #: Number of execution records to accumulate before triggering a batch update.
    update_buffer_size: int = 20

    # ---- Skill Pruning (NeSy-Spatial) ----
    #: Minimum calls before a skill is eligible for pruning evaluation.
    prune_min_calls: int = 5
    #: Base error rate threshold for pruning.
    prune_error_rate_threshold: float = 0.4
    #: Inactivity threshold in episodes (approx 60s per episode).
    prune_inactivity_episodes: int = 100
    #: Longevity protection factor (0.0-1.0, higher = more protection).
    prune_longevity_factor: float = 0.5
    #: Whether auto-pruning runs on a schedule (disabled by default).
    auto_prune_enabled: bool = False

    # ---- 记忆压缩可靠性 ----
    #: 注入静默丢失防护的"关键指令"标记前缀
    critical_marker: str = "[CRITICAL]"
    #: 压缩后保留率低于该值则告警
    compaction_keep_rate_warn: float = 0.9

    # ---- 意图契约 / 副作用护栏 ----
    #: 需要显式确认的危险工具前缀（参考早期 EDA 原型项目 tool_guard 的副作用分级）
    dangerous_tool_prefixes: tuple = (
        "delete_",
        "remove_",
        "drop_",
        "send_",
        "pay_",
        "exec_",
        "git_push",
        "shutdown",
    )
    #: 确认弹窗超时自动拒绝秒数（F2；仅对非危险常规工具生效，危险前缀永不超时自动放行）
    confirm_auto_approve_timeout: int = 60
    #: 免弹窗白名单（允许用户放行特定工具；**不得**包含 dangerous_tool_prefixes 命中的工具，
    #: 由 InvariantGuard.no_intent_guard_bypass 与本模块硬性排除共同守护）
    confirm_whitelist: tuple = ()

    # ---- 混合架构路由 ----
    #: 单轮预算上限（单位：令牌估算值），超出则降级到轻模型
    budget_token_limit: int = 8000
    #: 重型模型连续错误多少次后切到本地兜底
    heavy_failover_count: int = 2

    # ---- RSI 循环（递归自进化） ----
    #: RSI 使用的 LLM base_url（持久化，覆盖 active model，避免重启回退本地慢模型）
    rsi_llm_base_url: str = ""
    #: RSI 使用的 LLM model 名（持久化；与 base_url 配对）
    rsi_llm_model: str = ""
    #: RSI 使用的 LLM api_key（持久化）
    rsi_llm_api_key: str = ""
    #: RSI 循环每轮最大处理数
    rsi_max_rounds_per_cycle: int = 10
    #: RSI 循环轮间休眠秒数
    rsi_sleep_between_rounds: float = 60.0
    #: RSI 循环每周期 token 预算上限
    rsi_budget_tokens_per_cycle: int = 50000
    #: 每 N 轮暂停等待人工审查
    rsi_human_review_every: int = 10
    #: RSI 候选验证置信度阈值
    rsi_validation_confidence_threshold: float = 0.6
    #: 是否启用 LLM 成本追踪（B10；false 时 /rsi/costs 返回空结构，零额外开销）
    cost_tracking_enabled: bool = True
    #: 是否启用进化仪表盘观测（B2；false 时 /rsi/dashboard 返回空结构）
    dashboard_enabled: bool = True

    # ---- Agent 驱动大功能自进化（agent_dev.py）----
    #: 是否启用 Agent 驱动的大功能自进化（由 LLM 用 read/grep/glob 工具感知源码树，
    #: 生成多文件 feature patch，再经 12 门验证管线落地）。关掉则退回裸 LLM 单文件 diff。
    agent_dev_enabled: bool = True
    #: 每 N 轮 RSI 主循环触发一次 agent 大改进（连续自进化：间隔收紧，真实改源码更频繁）。
    source_refactor_every_rounds: int = 3
    #: 单轮 agent 大改进允许改动的文件数上限（防止一次性多文件失控）。
    agent_dev_max_files: int = 4
    #: 单次 agent 感知循环内最大工具调用步数（防止无限感知死循环）。
    agent_dev_max_steps: int = 16

    # ---- 元认知自感知（self_knowledge.py）----
    #: 元认知回看近 N 条 archive 采纳/拒绝与效果（limit），用于提炼方向与避免重复犯错。
    self_knowledge_lookback_n: int = 15
    #: 元认知输出落盘文件名（默认存在 data_dir 下）。
    self_knowledge_filename: str = "self_knowledge.json"

    # ---- 主动自训练（EnvHarness 式出题→沙箱真练→回灌）----
    #: 是否在 RSI 每轮循环后自动跑一次主动自训练（默认关，由 --practice 开启）。
    practice_enabled: bool = False
    #: 每次 RSI 循环后执行的练习题数量（受 task_batch_size 影响但独立可配）。
    practice_per_rsi_round: int = 3

    # ---- PAW 资产提升（高频 PAW → 底层源码）----
    #: 是否启用 PAW 自动提升（高频使用的程序资产自动进化为底层源码实现）
    paw_promote_enabled: bool = True
    #: PAW 资产提升的最小挂载次数门槛（被使用了多少次才考虑提升）
    paw_promote_min_mounts: int = 5
    #: PAW 资产提升的最小健康分数门槛 [0, 1]
    paw_promote_min_health: float = 0.6
    #: PAW 资产提升的最小验证分数门槛 [0, 1]
    paw_promote_min_score: float = 0.6
    #: PAW 资产提升每次扫描最多返回多少条候选
    paw_promote_top_n: int = 5

    # ---- ModelPool 模型池（model_pool.py）----
    #: 连续失败多少次标记模型为 FAILED（触发冷却和切换）。
    model_pool_fail_threshold: int = 3
    #: FAILED 模型基础冷却秒数（指数退避：cooldown = base * 2^(fail_count - threshold)）。
    model_pool_cooldown_base: float = 60.0
    #: 冷却时间上限（秒），默认 30 分钟。
    model_pool_cooldown_cap: float = 1800.0
    #: 连续成功多少次从 DEGRADED 恢复为 HEALTHY。
    model_pool_recover_threshold: int = 2
    #: 重探测间隔秒数（定期刷新可用模型列表）。
    model_pool_refresh_interval: float = 300.0
    #: 每 N 次 report_ok（无状态转换时）周期性保存模型池状态。
    model_pool_save_interval: int = 50

    def ensure_dirs(self) -> None:
        """确保数据目录存在（幂等）。"""
        os.makedirs(self.data_dir, exist_ok=True)

    #: RSI LLM 持久化配置文件（存放 rsi_llm_* 字段，重启不丢）
    @property
    def rsi_llm_config_path(self) -> str:
        return os.path.join(self.data_dir, "rsi_llm.json")

    def load_rsi_llm_from_disk(self) -> None:
        """从磁盘加载 RSI LLM 配置（幂等，文件不存在则跳过）。"""
        import json

        try:
            with open(self.rsi_llm_config_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        if not self.rsi_llm_base_url:
            self.rsi_llm_base_url = str(data.get("base_url", "") or "")
        if not self.rsi_llm_model:
            self.rsi_llm_model = str(data.get("model", "") or "")
        if not self.rsi_llm_api_key:
            self.rsi_llm_api_key = str(data.get("api_key", "") or "")

    def save_rsi_llm_to_disk(self) -> None:
        """把当前 RSI LLM 配置持久化到磁盘（幂等）。"""
        import json

        self.ensure_dirs()
        data = {
            "base_url": self.rsi_llm_base_url,
            "model": self.rsi_llm_model,
            "api_key": self.rsi_llm_api_key,
        }
        try:
            with open(self.rsi_llm_config_path, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass


#: 进程内单例配置，接入方可 `engine_config().data_dir = ...` 覆盖。
_CONFIG: "EngineConfig | None" = None


def engine_config() -> EngineConfig:
    """返回（必要时创建）全局引擎配置单例。"""
    global _CONFIG
    if _CONFIG is None:
        _CONFIG = EngineConfig()
        _CONFIG.ensure_dirs()
        # 初始化时加载持久化的 RSI LLM 配置（若存在）
        try:
            _CONFIG.load_rsi_llm_from_disk()
        except Exception:
            pass
    return _CONFIG
