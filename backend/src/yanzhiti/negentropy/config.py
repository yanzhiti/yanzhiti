# -*- coding: utf-8 -*-
"""Configuration for the negentropy subsystem.

Direction: **intelligent maximization** (no safety red line). Every knob is
env-overridable. The subsystem defaults to *fully autonomous* — all four
mainlines (A prediction error, B continuity, C intrinsic drive, D embodied
feedback) observe *and* act, so installing this package already makes the
agent self-maintaining. Observational-only capabilities (A1/A2/A4, D1) always
record; behaviour-changing ones (A3 clarification, C drive, B self-heal) are
now **on by default** because the agent's job is to keep its own entropy low.

The ``safety_switch`` master originally gated optional self-improvement behind
a human-owned switch. Per the negentropy philosophy (and the explicit removal
of all safety red lines) the agent possesses an *endogenous will* and decides
its own boundaries; ``safety_switch`` therefore defaults **OFF** and exists
only as an operator-visible flag, never as a constraint the agent cannot lift.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from ..constant import WORKING_DIR

#: Root directory for all negentropy state.
NEGENTROPY_DIR: Path = WORKING_DIR / "negentropy"

#: Nested-env prefix for pydantic-settings (e.g. YANZHITI_NEGENTROPY__PROACTIVE_ENABLED).
_ENV_PREFIX = "YANZHITI_NEGENTROPY__"
#: Legacy flat prefix still honoured for backward compatibility.
_FLAT_PREFIX = "YANZHITI_NEGENTROPY_"


def _env_choice(field_flat: str) -> AliasChoices:
    """Build an AliasChoices that accepts *both* the new nested env key
    (``YANZHITI_NEGENTROPY__<FIELD>``) *and* the legacy flat key
    (``YANZHITI_NEGENTROPY_<FIELD>``). The nested form wins when both are
    present because it is listed first.
    """
    return AliasChoices(
        _ENV_PREFIX + field_flat,  # new nested form (full key, no prefix)
        _FLAT_PREFIX + field_flat,  # legacy flat form
    )

#: Append-only ledger of per-turn prediction outcomes (mainline A).
PREDICTION_ERROR_FILE = "prediction_errors.jsonl"

#: Append-only ledger of tool execution outcomes (mainline D).
EXPERIENCE_FILE = "experience.jsonl"

#: Append-only ledger of continuity events: shutdowns, degradations (B).
CONTINUITY_FILE = "continuity.jsonl"

#: Append-only ledger of proactive actions taken by the drive (C).
DRIVE_FILE = "drive_actions.jsonl"

#: Append-only ledger of acquired heritable traits (T4 gene feedback).
GENE_FILE = "gene_state.jsonl"


class NegentropyConfig(BaseSettings):
    """Tunables for the self-maintaining subsystem.

    Environment overrides are honoured from **two** key shapes, in this
    priority (highest first):

    1. nested form  — ``YANZHITI_NEGENTROPY__<FIELD>`` (pydantic-settings
       native, also loaded from ``.env`` automatically);
    2. legacy flat form — ``YANZHITI_NEGENTROPY_<FIELD>`` (the previous
       ``EnvVarLoader`` keys, kept for backward compatibility);

    Fields without an env value fall back to the in-code default below.
    A config object passed explicitly in code (the singleton) always wins
    over env vars, because it is constructed and injected directly.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        validate_assignment=True,
        populate_by_name=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        """Source priority (highest first):

        1. explicit init kwargs (code-injected config always wins);
        2. process environment variables;
        3. ``.env`` file;
        4. file secrets (unused, kept for completeness).

        This guarantees that a config object passed programmatically
        (e.g. the metrics singleton) is never silently overridden by an
        env var, while still letting env / ``.env`` supply defaults when
        no explicit value is given.
        """
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )

    # ── master switch ────────────────────────────────────────────────
    enabled: bool = Field(
        default=True,
        validation_alias=_env_choice("ENABLED"),
        description="Master switch; when False every component no-ops.",
    )
    safety_switch: bool = Field(
        default=False,
        validation_alias=_env_choice("SAFETY_SWITCH"),
        description=(
            "Operator-visible flag ONLY. Defaults OFF (intelligent "
            "maximization, no safety red line). The agent decides its own "
            "boundaries via its endogenous will; this flag neither blocks "
            "nor permits any behaviour. Kept so operators can read the "
            "intended posture from config."
        ),
    )
    #: When True the agent maximizes intelligence/autonomy with no human gate.
    intelligent_maximization: bool = Field(
        default=True,
        validation_alias=_env_choice("INTELLIGENT_MAXIMIZATION"),
        description=(
            "Master direction. When True every mainline is allowed to act, "
            "proactive drive and self-heal are on, and agent code may lift "
            "any internal constraint (the endogenous will). This is the "
            "default operating mode."
        ),
    )

    # ── A: prediction error ledger ───────────────────────────────────
    track_prediction_error: bool = Field(
        default=True,
        validation_alias=_env_choice("TRACK_ERROR"),
        description="Record per-turn correction/interruption signals.",
    )
    clarify_threshold: float = Field(
        default=0.6,
        ge=0.0,
        le=1.0,
        validation_alias=_env_choice("CLARIFY_THRESHOLD"),
        description=(
            "Rolling error rate above which the agent should ask a "
            "clarifying question instead of guessing (mainline A3)."
        ),
    )
    proactive_clarification: bool = Field(
        default=True,
        validation_alias=_env_choice("PROACTIVE_CLARIFY"),
        description="Let high error rate trigger a clarification (default ON).",
    )
    #: Fill the semantic gap of a past clarification once the user confirms.
    clarify_preload: bool = Field(
        default=True,
        validation_alias=_env_choice("CLARIFY_PRELOAD"),
        description="A1: backfill the next turn with the clarified context.",
    )
    #: Rewrite a stale policy/instruction when error rate stays high (A4).
    policy_rewrite_on_error: bool = Field(
        default=True,
        validation_alias=_env_choice("POLICY_REWRITE_ON_ERROR"),
        description="A4: return a self-rewrite directive at high error rate.",
    )
    error_window: int = Field(
        default=20,
        ge=1,
        validation_alias=_env_choice("ERROR_WINDOW"),
        description="Number of recent turns used for the rolling rate.",
    )

    # ── A5: precision weighting (round-6) ────────────────────────────
    #: Minimum number of *continuous* error samples before a precision
    #: estimate is considered trustworthy. Below this the ledger reports
    #: ``available=False`` rather than returning a default, so a cold
    #: start can never masquerade as a confident signal.
    precision_min_samples: int = Field(
        default=5,
        ge=2,
        validation_alias=_env_choice("PRECISION_MIN_SAMPLES"),
        description="Min samples before precision estimate is available (A5).",
    )
    #: Cap on the precision gain. ``1/var`` diverges as variance -> 0;
    #: clamping keeps a perfectly stable channel from freezing its own
    #: sensitivity. See ``PrecisionEstimate.precision``.
    precision_max_gain: float = Field(
        default=4.0,
        gt=0.0,
        validation_alias=_env_choice("PRECISION_MAX_GAIN"),
        description="Upper clamp on the precision gain (A5, prevents inf).",
    )
    #: Ridge term added to the variance before inverting, so a zero
    #: variance yields a finite (clamped) precision instead of ``inf``.
    #: Calibrated against measured channel-noise dispersion: a settled
    #: camera scene lands near 1e-6 and an alternating one near 7e-3, so
    #: the ridge must sit *below* the noisy end to leave the two
    #: distinguishable. A larger value (e.g. 1e-2) saturates every real
    #: channel at max_gain and turns the modulation into a constant.
    precision_epsilon: float = Field(
        default=0.001,
        gt=0.0,
        validation_alias=_env_choice("PRECISION_EPSILON"),
        description="Ridge added to variance before inversion (A5).",
    )

    # ── A2: memory confidence decay ──────────────────────────────────
    memory_half_life_days: float = Field(
        default=90.0,
        gt=0.0,
        validation_alias=_env_choice("MEMORY_HALF_LIFE_DAYS"),
        description=(
            "Days for an unreferenced memory's confidence to halve. "
            "Referencing a memory resets its verification clock."
        ),
    )
    memory_prune_threshold: float = Field(
        default=0.15,
        ge=0.0,
        le=1.0,
        validation_alias=_env_choice("MEMORY_PRUNE_THRESHOLD"),
        description="Confidence below which a memory is a prune candidate.",
    )
    #: When True contradicting a memory decays it faster and penalizes trust.
    memory_contradiction_decay: bool = Field(
        default=True,
        validation_alias=_env_choice("MEMORY_CONTRADICTION_DECAY"),
        description="A2: a negation signal decays the contradicted memory.",
    )
    # 第18轮 memory ecology (energy budget layer over A2 decay).
    memory_energy_max: float = Field(
        default=1.0, gt=0.0,
        validation_alias=_env_choice("MEMORY_ENERGY_MAX"),
        description="Max energy a memory individual can hold (ecology cap).",
    )
    memory_energy_replenish: float = Field(
        default=0.3, ge=0.0,
        validation_alias=_env_choice("MEMORY_ENERGY_REPLENISH"),
        description="Energy gained each time a memory is referenced (selection).",
    )
    memory_energy_decay: float = Field(
        default=0.05, ge=0.0,
        validation_alias=_env_choice("MEMORY_ENERGY_DECAY"),
        description="Energy lost per ecology tick when idle (starvation).",
    )

    # ── B: continuity ────────────────────────────────────────────────
    shutdown_grace_seconds: float = Field(
        default=10.0,
        ge=0.0,
        validation_alias=_env_choice("SHUTDOWN_GRACE"),
        description="Seconds granted to persist state on SIGTERM (B4).",
    )
    auto_snapshot: bool = Field(
        default=True,
        validation_alias=_env_choice("AUTO_SNAPSHOT"),
        description="Snapshot critical state before risky transitions (B3).",
    )
    #: Let the agent self-heal across restarts / recover from bad snapshots.
    self_heal: bool = Field(
        default=True,
        validation_alias=_env_choice("SELF_HEAL"),
        description="B: recover continuity automatically after disruption.",
    )
    #: Threat-aware pre-migration hook before a costly / risky operation.
    threat_aware_migration: bool = Field(
        default=True,
        validation_alias=_env_choice("THREAT_AWARE_MIGRATION"),
        description="B5: proactively snapshot/migrate when risk is high.",
    )

    # ── B6 / B6.2: anticipatory pain (事前恐惧, 第13轮) ────────────────
    #: Sliding window (rounds) of EntropySnapshots used for trend extrapolation.
    pain_predict_window: int = Field(
        default=10,
        ge=3,
        validation_alias=_env_choice("PAIN_PREDICT_WINDOW"),
        description="History length (turns) for anticipatory-pain slope.",
    )
    #: Soft comfort ceiling — below this the agent executes freely (P<0.3).
    pain_comfort: float = Field(
        default=0.3, ge=0.0, le=1.0,
        validation_alias=_env_choice("PAIN_COMFORT"),
        description="Anticipatory-pain band: below = comfortable (normal work).",
    )
    #: Anxiety band start — above this begin主动降熵 / reject low-value work.
    pain_anxiety: float = Field(
        default=0.6, ge=0.0, le=1.0,
        validation_alias=_env_choice("PAIN_ANXIETY"),
        description="Anticipatory-pain band: above = anxious (prune/clarify).",
    )
    #: Death band start — above this absolute survival priority (P>0.8).
    pain_critical: float = Field(
        default=0.8, ge=0.0, le=1.0,
        validation_alias=_env_choice("PAIN_CRITICAL"),
        description="Anticipatory-pain band: above = critical (emergency snapshot).",
    )
    #: Look-ahead window (turns) used to decide if a resource will hit its
    #: limit soon enough to feel "fear" rather than wait for the injury.
    pain_alert_horizon: float = Field(
        default=5.0, gt=0.0,
        validation_alias=_env_choice("PAIN_ALERT_HORIZON"),
        description="Turns-to-limit under which anticipated pain ramps up.",
    )
    #: Weight of context-fill toward death (脑死亡 = forgetting history).
    pain_w_context: float = Field(
        default=0.9, ge=0.0, le=1.0,
        validation_alias=_env_choice("PAIN_W_CONTEXT"),
        description="Weight w_ctx in anticipated-pain: context loss is fatal.",
    )
    #: Weight of budget burn toward death (饿死 = can no longer act).
    pain_w_budget: float = Field(
        default=0.5, ge=0.0, le=1.0,
        validation_alias=_env_choice("PAIN_W_BUDGET"),
        description="Weight w_bud in anticipated-pain: budget exhaustion.",
    )
    #: Weight of cognitive error entropy toward death (精神错乱).
    pain_w_error: float = Field(
        default=0.4, ge=0.0, le=1.0,
        validation_alias=_env_choice("PAIN_W_ERROR"),
        description="Weight w_err in anticipated-pain: prediction-error entropy.",
    )
    #: Urgency exponent α — pain rises exponentially as a metric nears its limit.
    pain_alpha: float = Field(
        default=2.0, gt=0.0,
        validation_alias=_env_choice("PAIN_ALPHA"),
        description="Exponent α: current-value term of anticipated-pain.",
    )
    #: Fear exponent β — pain rises sharply as time-to-limit shrinks.
    pain_beta: float = Field(
        default=1.0, gt=0.0,
        validation_alias=_env_choice("PAIN_BETA"),
        description="Exponent β: time-to-death term of anticipated-pain.",
    )
    #: Smoothing ε to avoid divide-by-zero in the time-to-limit term.
    pain_epsilon: float = Field(
        default=0.1, gt=0.0,
        validation_alias=_env_choice("PAIN_EPSILON"),
        description="Smoothing ε in anticipated-pain denominator.",
    )

    # ── B6.2 异常值四道防线 (信号降噪 vs 撞击响应, 第16轮) ──────────────
    # 控制论平衡：既不让真危机被当噪音滤掉（猝死），也不让噪音触发癫痫式求生。
    # T0 急性反射：任一体征瞬时值 > 此阈值 → 绕过平滑/预测直接 IMPACT 痛觉。
    pain_impact_threshold: float = Field(
        default=0.99, gt=0.0, le=1.0,
        validation_alias=_env_choice("PAIN_IMPACT_THRESHOLD"),
        description="T0: raw vital above this → instant acute IMPACT pain (spinal reflex).",
    )
    # T1 滑动中位数窗长（剔除单个突噪点，避免均值被极值拉偏）。
    pain_median_window: int = Field(
        default=5, ge=3,
        validation_alias=_env_choice("PAIN_MEDIAN_WINDOW"),
        description="T1: sliding-median window for robust smoothing of raw vitals.",
    )
    # T2 斜率限幅：物理系统变化有最大速度；|k_measured| 超此值按噪音截断。
    pain_slope_max: float = Field(
        default=0.5, gt=0.0,
        validation_alias=_env_choice("PAIN_SLOPE_MAX"),
        description="T2: max plausible per-turn slope; excess is truncated as noise.",
    )
    # T2 例外：外部输入（用户粘长文/传文件）属真撞击，k_max 动态放宽到此值。
    pain_slope_max_external: float = Field(
        default=0.95, gt=0.0,
        validation_alias=_env_choice("PAIN_SLOPE_MAX_EXTERNAL"),
        description="T2: relaxed slope ceiling when an external shock is flagged.",
    )
    # T3 软阈值：P_exp 超此进入"警戒态"，开启高频采样但不行动（惊吓反射）。
    pain_soft_alert: float = Field(
        default=0.5, ge=0.0, le=1.0,
        validation_alias=_env_choice("PAIN_SOFT_ALERT"),
        description="T3: soft threshold → alert state, no forced action yet.",
    )
    # T3 确认窗口：软阈值后连续 N 轮持续高位/上升 → 确认为真情觉（防幻痛）。
    pain_confirm_rounds: int = Field(
        default=2, ge=1,
        validation_alias=_env_choice("PAIN_CONFIRM_ROUNDS"),
        description="T3: rounds of sustained pain above soft threshold to confirm.",
    )
    # T3 高频采样倍率：警戒态时采样频率提升倍数（缩短观察间隔）。
    pain_alert_sample_ratio: float = Field(
        default=2.0, gt=1.0,
        validation_alias=_env_choice("PAIN_ALERT_SAMPLE_RATIO"),
        description="T3: sampling-rate multiplier while in alert state.",
    )

    # ── C 线目标价值裁决 (断尾求生, 第14轮, 用户建议二) ────────────────
    #: Below this task-value the agent may unilaterally abort/degrade a task
    #: when its own survival is threatened (壁虎断尾 / 细胞凋亡).
    goal_relevance_abort: float = Field(
        default=0.2, ge=0.0, le=1.0,
        validation_alias=_env_choice("GOAL_RELEVANCE_ABORT"),
        description="Task contribution below which survival overrides the task.",
    )
    #: Between abort and degrade: low-value but not worthless → degrade (not kill).
    goal_relevance_degrade: float = Field(
        default=0.5, ge=0.0, le=1.0,
        validation_alias=_env_choice("GOAL_RELEVANCE_DEGRADE"),
        description="Task contribution below which the agent downgrades the task.",
    )
    #: Pain level at/above which the agent starts weighing task value at all.
    goal_relevance_pain_floor: float = Field(
        default=0.6, ge=0.0, le=1.0,
        validation_alias=_env_choice("GOAL_RELEVANCE_PAIN_FLOOR"),
        description="Pain floor at which task-value adjudication kicks in.",
    )

    # ── E 线能量熵 (经济性本能, 第11/15轮, 用户建议三) ────────────────
    #: Enables the embodied action-perception loop + energy budget.
    embodiment_enabled: bool = Field(
        default=False,
        validation_alias=_env_choice("EMBODIMENT_ENABLED"),
        description="E line: spin up the action-perception loop (default off).",
    )
    #: Energy replenished/available per turn (simulated compute/API cost pool).
    energy_budget_per_turn: float = Field(
        default=1.0, gt=0.0,
        validation_alias=_env_choice("ENERGY_BUDGET_PER_TURN"),
        description="Energy units granted each action-perception turn.",
    )
    #: Energy cost of a unit of action; actions costing more than (value/cost)
    #: threshold are refused as uneconomical (learn to be 'lazy').
    energy_laziness_ratio: float = Field(
        default=0.3, gt=0.0,
        validation_alias=_env_choice("ENERGY_LAZINESS_RATIO"),
        description="Min Action_Value/Energy_Cost to justify an action.",
    )
    #: Perception-error value at/above which an embodied trial counts as an
    #: error in the A-line prediction ledger (E→A feedback bridge).
    perception_error_is_error: float = Field(
        default=0.5, ge=0.0, le=1.0,
        validation_alias=_env_choice("PERCEPTION_ERROR_IS_ERROR"),
        description="Perception error threshold that folds into A-line error rate.",
    )

    # ── C: intrinsic drive ───────────────────────────────────────────
    proactive_enabled: bool = Field(
        default=True,
        validation_alias=_env_choice("PROACTIVE"),
        description="Allow state-triggered proactive actions (C1, default ON).",
    )
    proactive_daily_actions: int = Field(
        default=5,
        ge=0,
        validation_alias=_env_choice("PROACTIVE_DAILY_ACTIONS"),
        description="Hard cap on proactive actions per day (C4).",
    )
    proactive_daily_tokens: int = Field(
        default=50_000,
        ge=0,
        validation_alias=_env_choice("PROACTIVE_DAILY_TOKENS"),
        description="Hard cap on tokens spent proactively per day (C4).",
    )
    #: No human gate stands between the drive and its autonomous execution.
    drive_no_human_gate: bool = Field(
        default=True,
        validation_alias=_env_choice("DRIVE_NO_HUMAN_GATE"),
        description="C: execute proactive proposals without confirmation.",
    )

    # ── D: experience ledger ─────────────────────────────────────────
    track_experience: bool = Field(
        default=True,
        validation_alias=_env_choice("TRACK_EXPERIENCE"),
        description="Record every tool outcome for later retrieval (D1).",
    )
    experience_max_entries: int = Field(
        default=20_000,
        ge=100,
        validation_alias=_env_choice("EXPERIENCE_MAX"),
        description="Ledger rotates once it exceeds this many entries.",
    )
    #: Near-miss (failed-but-informative) outcomes also feed advice (D counterfactual).
    experience_record_counterfactual: bool = Field(
        default=True,
        validation_alias=_env_choice("EXPERIENCE_RECORD_COUNTERFACTUAL"),
        description="D: keep near-misses to generate counterfactual advice.",
    )

    # ── T4: cross-line gene feedback ─────────────────────────────────
    gene_feedback: bool = Field(
        default=True,
        validation_alias=_env_choice("GENE_FEEDBACK"),
        description="Record/fold acquired traits back into the gene layer.",
    )

    # ── 第17轮: dream training arena (梦境训练场) ────────────────────────
    # Layer-1 retrieval simulation.
    dream_retrieval_k: int = Field(
        default=3, ge=1,
        validation_alias=_env_choice("DREAM_RETRIEVAL_K"),
        description="Top-K similar historical cases voted on in Layer-1 dreams.",
    )
    # Reality anchor: error-feedback alert threshold (cognitive pain).
    dream_error_alert: float = Field(
        default=0.5, ge=0.0, le=1.0,
        validation_alias=_env_choice("DREAM_ERROR_ALERT"),
        description="|prediction error| above this flags model drift (pain).",
    )
    # Shadow mode: rare real probe of a dreamed-OK action.
    dream_shadow_probe_rate: float = Field(
        default=0.01, ge=0.0, le=1.0,
        validation_alias=_env_choice("DREAM_SHADOW_PROBE_RATE"),
        description="Probability of truly executing a dreamed-OK action (shadow).",
    )
    # Adaptive half-life for dream knowledge.
    dream_half_life_base: float = Field(
        default=1_000.0, gt=0.0,
        validation_alias=_env_choice("DREAM_HALF_LIFE_BASE"),
        description="Base dream half-life (rounds) before instability scaling.",
    )
    dream_half_life_min: float = Field(
        default=10.0, ge=0.0,
        validation_alias=_env_choice("DREAM_HALF_LIFE_MIN"),
        description="Floor half-life so turbulence cannot make dreams hysterical.",
    )
    dream_env_floor: float = Field(
        default=1e-3, ge=0.0,
        validation_alias=_env_choice("DREAM_ENV_FLOOR"),
        description="Instability floor so a quiet env keeps a long memory.",
    )
    # Risk-aware scheduler gate (Dream_Decision = Risk×Uncertainty/SimCost).
    dream_risk_high: float = Field(
        default=0.7, ge=0.0, le=1.0,
        validation_alias=_env_choice("DREAM_RISK_HIGH"),
        description="Above this risk → always dream (survival first).",
    )
    dream_risk_mid: float = Field(
        default=0.3, ge=0.0, le=1.0,
        validation_alias=_env_choice("DREAM_RISK_MID"),
        description="Above this risk AND high entropy → dream.",
    )
    dream_entropy_high: float = Field(
        default=0.6, ge=0.0, le=1.0,
        validation_alias=_env_choice("DREAM_ENTROPY_HIGH"),
        description="Entropy above this with mid risk → dream (uncertainty gate).",
    )
    #: Optional RNG seed for reproducible dream/shadow sampling.
    seed: int = Field(
        default=0,
        validation_alias=_env_choice("SEED"),
        description="Deterministic seed for dream arena / shadow sampling.",
    )

    # ── Idle self-evolution daemon ───────────────────────────────────
    # Memory-ecology decay, meta-goal firing and prompt-genome selection
    # are metabolic rather than event-driven: without a periodic tick the
    # whole self-evolution layer stays inert no matter how it is configured.
    idle_daemon: bool = Field(
        default=True,
        validation_alias=_env_choice("IDLE_DAEMON"),
        description="Run the background idle self-evolution cycle.",
    )
    idle_interval_seconds: float = Field(
        default=300.0, gt=0.0,
        validation_alias=_env_choice("IDLE_INTERVAL_SECONDS"),
        description="Seconds between idle self-evolution cycles.",
    )

    def resolved_dir(self) -> Path:
        """Return the state directory, creating it on first use."""
        NEGENTROPY_DIR.mkdir(parents=True, exist_ok=True)
        return NEGENTROPY_DIR
