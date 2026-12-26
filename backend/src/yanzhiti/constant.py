# -*- coding: utf-8 -*-
import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env file from project root before reading any env vars
_env_path = Path(__file__).resolve().parent.parent.parent / ".env"
if _env_path.exists():
    load_dotenv(_env_path)


def _get_env(key: str, default: str = "") -> str:
    """Look up an env var with automatic YANZHITI_ legacy fallback.

    Primary key is always used as-is.  When the primary key starts with
    ``YANZHITI_``, the corresponding ``YANZHITI_`` variant is transparently
    checked as a fallback so that existing deployments keep working.
    """
    if key in os.environ:
        return os.environ[key]
    if key.startswith("YANZHITI_"):
        legacy_key = key[len("YANZHITI_"):]
        if legacy_key in os.environ:
            return os.environ[legacy_key]
    return default


class EnvVarLoader:
    """Utility to load and parse environment variables with type safety
    and defaults.  Pass YANZHITI_* keys; YANZHITI_* legacy variants are
    checked automatically as a fallback inside _get_env.
    """

    @staticmethod
    def get_bool(env_var: str, default: bool = False) -> bool:
        """Get a boolean environment variable,
        interpreting common truthy values."""
        val = _get_env(env_var, str(default)).lower()
        return val in ("true", "1", "yes")

    @staticmethod
    def get_float(
        env_var: str,
        default: float = 0.0,
        min_value: float | None = None,
        max_value: float | None = None,
        allow_inf: bool = False,
    ) -> float:
        """Get a float environment variable with optional bounds
        and infinity handling."""
        try:
            value = float(_get_env(env_var, str(default)))
            if min_value is not None and value < min_value:
                return min_value
            if max_value is not None and value > max_value:
                return max_value
            if not allow_inf and (
                value == float("inf") or value == float("-inf")
            ):
                return default
            return value
        except (TypeError, ValueError):
            return default

    @staticmethod
    def get_int(
        env_var: str,
        default: int = 0,
        min_value: int | None = None,
        max_value: int | None = None,
    ) -> int:
        """Get an integer environment variable with optional bounds."""
        try:
            value = int(_get_env(env_var, str(default)))
            if min_value is not None and value < min_value:
                return min_value
            if max_value is not None and value > max_value:
                return max_value
            return value
        except (TypeError, ValueError):
            return default

    @staticmethod
    def get_str(env_var: str, default: str = "") -> str:
        """Get a string environment variable with a default fallback."""
        return _get_env(env_var, default)


# WORKING_DIR priority:
# 1. YANZHITI_WORKING_DIR / YANZHITI_WORKING_DIR env var is set → use it
# 2. ~/.yanzhiti exists (legacy installation) → use it as-is
# 3. Default → ~/.yanzhiti
_explicit_working_dir = _get_env("YANZHITI_WORKING_DIR")
if _explicit_working_dir:
    WORKING_DIR = Path(_explicit_working_dir).expanduser().resolve()
else:
    _legacy_yanzhiti_dir = Path("~/.yanzhiti").expanduser()
    if _legacy_yanzhiti_dir.exists():
        WORKING_DIR = _legacy_yanzhiti_dir.resolve()
    else:
        WORKING_DIR = Path("~/.yanzhiti").expanduser().resolve()
SECRET_DIR = (
    Path(
        EnvVarLoader.get_str(
            "YANZHITI_SECRET_DIR",
            f"{WORKING_DIR}.secret",
        ),
    )
    .expanduser()
    .resolve()
)

# Env key for overriding the OS keychain account used for the master key.
KEYRING_ACCOUNT_ENV = "YANZHITI_KEYRING_ACCOUNT"

PROJECT_NAME = "YanZhiTi"

# Message metadata tags shared across agent middleware and memory managers.
YANZHITI_MESSAGE_TAG_KEY = "yanzhiti_tag"
AUTO_MEMORY_SEARCH_MESSAGE_TAG = "auto_memory_search"
AUTO_CONTINUE_MESSAGE_TAG = "auto_continue"
AUTO_MEMORY_SEARCH_TEXT = (
    "Find memory relevant to the latest user request and conversation context."
)

# Subdirectory name inside each agent's workspace that holds cloned / imported
# coding projects.
# Full path = <workspace_dir> / CODING_PROJECT_SUBDIR / <name>
CODING_PROJECT_SUBDIR = "coding_projects"


def _resolve_docs_dir() -> Path | None:
    """Find YanZhiTi documentation directory across all install methods."""
    _pkg_docs = Path(__file__).resolve().parent / "docs"
    if _pkg_docs.is_dir() and any(_pkg_docs.glob("*.md")):
        return _pkg_docs
    _src_docs = (
        Path(__file__).resolve().parents[2] / "website" / "public" / "docs"
    )
    if _src_docs.is_dir() and any(_src_docs.glob("*.md")):
        return _src_docs
    return None


DOCS_DIR: Path | None = _resolve_docs_dir()

# Default media directory for channels (cross-platform)
DEFAULT_MEDIA_DIR = WORKING_DIR / "media"

# Default local provider directory
DEFAULT_LOCAL_PROVIDER_DIR = WORKING_DIR / "local_models"

JOBS_FILE = EnvVarLoader.get_str("YANZHITI_JOBS_FILE", "jobs.json")

CHATS_FILE = EnvVarLoader.get_str("YANZHITI_CHATS_FILE", "chats.json")


# Builtin Q&A helper profile.  agent_id keeps "YanZhiTi" prefix for existing
# workspaces and agent.json; do not rename.
def _discover_agent_languages() -> frozenset[str]:
    md_root = Path(__file__).resolve().parent / "agents" / "md_files"
    if md_root.is_dir():
        langs = {
            d.name
            for d in md_root.iterdir()
            if d.is_dir()
            and not d.name.startswith(".")
            and any(d.glob("*.md"))
        }
        if langs:
            return frozenset(langs)
    # Encrypted bundle: probe known languages via the resource loader.
    try:
        from .resources.loader import load_resource

        for lang in ("en", "zh", "ru"):
            try:
                load_resource(f"agents/md_files/{lang}/SOUL.md")
                return frozenset({"en", "zh", "ru"})
            except Exception:
                continue
    except Exception:
        pass
    return frozenset({"en", "zh", "ru"})


SUPPORTED_AGENT_LANGUAGES: frozenset[str] = _discover_agent_languages()

BUILTIN_QA_AGENT_ID = "YanZhiTi_QA_Agent_0.2"
BUILTIN_QA_AGENT_NAME = "QA Agent"
# Default skills when the builtin QA workspace is first created only.
BUILTIN_QA_AGENT_SKILL_NAMES: tuple[str, ...] = (
    "guidance",
    "QA_source_index",
)

# Scientific (AI4S) builtin agent — auto-created at startup for the chat UI.
BUILTIN_SCIENTIFIC_AGENT_ID = "scientific"
BUILTIN_SCIENTIFIC_AGENT_NAME = "Scientific Agent"

# YanZhiTi-era builtin QA; may remain in config.json — disabled when the current
# ``BUILTIN_QA_AGENT_ID`` profile is first created (see ``migration``), not
# every startup, so users can re-enable this id if they want.
LEGACY_QA_AGENT_ID = "YanZhiTi_QA_Agent_0.1beta1"

TOKEN_USAGE_FILE = EnvVarLoader.get_str(
    "YANZHITI_TOKEN_USAGE_FILE",
    "token_usage.json",
)

CONFIG_FILE = EnvVarLoader.get_str("YANZHITI_CONFIG_FILE", "config.json")

HEARTBEAT_FILE = EnvVarLoader.get_str("YANZHITI_HEARTBEAT_FILE", "HEARTBEAT.md")
HEARTBEAT_DEFAULT_EVERY = "6h"
HEARTBEAT_DEFAULT_TARGET = "main"
HEARTBEAT_TARGET_LAST = "last"
HEARTBEAT_TARGET_INBOX = "inbox"

# Debug history file for /dump_history and /load_history commands
DEBUG_HISTORY_FILE = EnvVarLoader.get_str(
    "YANZHITI_DEBUG_HISTORY_FILE",
    "debug_history.jsonl",
)
MAX_LOAD_HISTORY_COUNT = 10000

# Env key for app log level (used by CLI and app load for reload child).
LOG_LEVEL_ENV = "YANZHITI_LOG_LEVEL"

# Fixed desktop backend port. When set, get_stable_port() uses this port
# instead of auto-assigning.
YANZHITI_DESKTOP_PORT = _get_env("YANZHITI_DESKTOP_PORT")

# Env to indicate running inside a container (e.g. Docker). Set to 1/true/yes.
RUNNING_IN_CONTAINER = EnvVarLoader.get_bool(
    "YANZHITI_RUNNING_IN_CONTAINER",
    False,
)

# Timeout in seconds for checking if a provider is reachable.
# NOTE (2026-09): Raised from 5s to 30s for local models (LM Studio/Ollama)
# which can take 10-20s to respond when busy loading a model.
MODEL_PROVIDER_CHECK_TIMEOUT = EnvVarLoader.get_float(
    "YANZHITI_MODEL_PROVIDER_CHECK_TIMEOUT",
    30.0,
    min_value=0,
    allow_inf=False,
)

# Playwright: use system Chromium when set (e.g. in Docker).
PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH_ENV = "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"

# When True, expose /docs, /redoc, /openapi.json
# (dev only; keep False in prod).
DOCS_ENABLED = EnvVarLoader.get_bool("YANZHITI_OPENAPI_DOCS", False)

# Memory directory
MEMORY_DIR = WORKING_DIR / "memory"

# Backup directory
BACKUP_DIR = (
    Path(
        EnvVarLoader.get_str(
            "YANZHITI_BACKUP_DIR",
            f"{WORKING_DIR}.backups",
        ),
    )
    .expanduser()
    .resolve()
)

# Custom channel modules (installed via `yanzhiti channels install`); manager
# loads BaseChannel subclasses from here.
CUSTOM_CHANNELS_DIR = WORKING_DIR / "custom_channels"

# Plugin directory (installed via `yanzhiti plugin install`)
PLUGINS_DIR = WORKING_DIR / "plugins"

# ── MemOS (memo_local) integration ───────────────────────────────────
# MemOS is a memory-enhanced local LLM gateway that exposes an
# OpenAI-compatible API plus corpus/training/memory management endpoints.
MEMOS_BASE_URL = EnvVarLoader.get_str(
    "YANZHITI_MEMOS_BASE_URL",
    "http://localhost:8000",
)
MEMOS_API_KEY = EnvVarLoader.get_str("YANZHITI_MEMOS_API_KEY", "")
MEMOS_TIMEOUT = EnvVarLoader.get_float(
    "YANZHITI_MEMOS_TIMEOUT",
    5.0,
    min_value=1.0,
    max_value=600.0,
)
MEMOS_MAX_RETRIES = EnvVarLoader.get_int(
    "YANZHITI_MEMOS_MAX_RETRIES",
    3,
    min_value=0,
    max_value=10,
)
MEMOS_ENABLED = EnvVarLoader.get_bool("YANZHITI_MEMOS_ENABLED", False)

# Local models directory
MODELS_DIR = WORKING_DIR / "models"

MEMORY_COMPACT_KEEP_RECENT = EnvVarLoader.get_int(
    "YANZHITI_MEMORY_COMPACT_KEEP_RECENT",
    3,
    min_value=0,
)

# Memory compaction configuration
MEMORY_COMPACT_RATIO = EnvVarLoader.get_float(
    "YANZHITI_MEMORY_COMPACT_RATIO",
    0.7,
    min_value=0,
    allow_inf=False,
)

# CORS configuration — comma-separated list of allowed origins for dev mode.
# Example: YANZHITI_CORS_ORIGINS="http://localhost:5173,http://127.0.0.1:5173"
# When unset, CORS middleware is not applied.
CORS_ORIGINS = EnvVarLoader.get_str("YANZHITI_CORS_ORIGINS", "").strip()

# Upload size limit (MB).  None = no limit.
UPLOAD_MAX_SIZE_MB: int | None = (
    int(v)
    if (v := EnvVarLoader.get_str("YANZHITI_UPLOAD_MAX_SIZE_MB", ""))
    .strip()
    .isdigit()
    else None
)

# LLM API retry configuration
LLM_MAX_RETRIES = EnvVarLoader.get_int(
    "YANZHITI_LLM_MAX_RETRIES",
    3,
    min_value=0,
)

LLM_BACKOFF_BASE = EnvVarLoader.get_float(
    "YANZHITI_LLM_BACKOFF_BASE",
    1.0,
    min_value=0.1,
)

LLM_BACKOFF_CAP = EnvVarLoader.get_float(
    "YANZHITI_LLM_BACKOFF_CAP",
    10.0,
    min_value=0.5,
)

# 429 (provider rate-limit) fast-fail safeguard.
# When enabled, a provider 429 is NOT retried through the normal exponential
# back-off loop (which can silently hang the agent for many seconds while the
# whole fleet is paused).  Instead it fails fast after at most
# LLM_429_MAX_RETRIES retries, surfacing the quota error to the user instead of
# stalling the stream.  Crucially, while this safeguard is active a 429 never
# broadcasts a global pause to other callers, which is what made the agent
# silently hang before.
LLM_429_QUICK_FAIL = EnvVarLoader.get_bool(
    "YANZHITI_LLM_429_QUICK_FAIL",
    True,
)
LLM_429_MAX_RETRIES = EnvVarLoader.get_int(
    "YANZHITI_LLM_429_MAX_RETRIES",
    0,
    min_value=0,
)

# LLM concurrency control
# Maximum number of concurrent in-flight LLM calls; excess requests wait on
# the semaphore.  Tune to your API quota: start conservatively at 3-5 and
# increase (e.g. OpenAI Tier 1 ~500 QPM allows ~25 at 3 s/call average).
LLM_MAX_CONCURRENT = EnvVarLoader.get_int(
    "YANZHITI_LLM_MAX_CONCURRENT",
    10,
    min_value=1,
)

# Maximum queries per minute (QPM), enforced via a 60-second sliding window.
# New requests that would exceed this limit will wait before being dispatched
# to the API — proactively preventing 429s rather than reacting to them.
# 0 = unlimited (disabled).
# Examples: Anthropic Tier-1 ≈ 50 QPM; OpenAI Tier-1 ≈ 500 QPM.
LLM_MAX_QPM = EnvVarLoader.get_int(
    "YANZHITI_LLM_MAX_QPM",
    600,
    min_value=0,
)

# Default global pause duration (seconds) applied to all waiters when a 429
# is received.  Overridden by the API's Retry-After header when present.
LLM_RATE_LIMIT_PAUSE = EnvVarLoader.get_float(
    "YANZHITI_LLM_RATE_LIMIT_PAUSE",
    5.0,
    min_value=1.0,
)

# Random jitter range (seconds) added on top of the pause remaining time so
# concurrent waiters stagger their wake-up and avoid a new burst.
LLM_RATE_LIMIT_JITTER = EnvVarLoader.get_float(
    "YANZHITI_LLM_RATE_LIMIT_JITTER",
    1.0,
    min_value=0.0,
)

# Maximum time (seconds) a caller will wait for a semaphore slot before
# giving up with a RuntimeError rather than blocking indefinitely.
LLM_ACQUIRE_TIMEOUT = EnvVarLoader.get_float(
    "YANZHITI_LLM_ACQUIRE_TIMEOUT",
    300.0,
    min_value=10.0,
)

# Maximum accepted Retry-After value (seconds).  API responses that ask for a
# longer wait (e.g. Anthropic FreeUsageLimitError with Retry-After: 51496 s)
# cause the caller to raise immediately instead of retrying after a capped
# pause that would just get another 429.
LLM_MAX_PAUSE_SECONDS = EnvVarLoader.get_float(
    "YANZHITI_LLM_MAX_PAUSE_SECONDS",
    60.0,
    min_value=1.0,
)

# Tool guard approval timeout (seconds).
try:
    TOOL_GUARD_APPROVAL_TIMEOUT_SECONDS = max(
        float(
            _get_env("YANZHITI_TOOL_GUARD_APPROVAL_TIMEOUT_SECONDS", "300"),
        ),
        1.0,
    )
except (TypeError, ValueError):
    TOOL_GUARD_APPROVAL_TIMEOUT_SECONDS = 300.0


# Tool guard approval heartbeat interval (seconds).
# Sends periodic heartbeat messages during approval wait to keep SSE
# connection alive. Should be less than browser/proxy timeout (30-60s).
try:
    TOOL_GUARD_APPROVAL_HEARTBEAT_INTERVAL = max(
        float(
            _get_env("YANZHITI_TOOL_GUARD_APPROVAL_HEARTBEAT_INTERVAL", "15"),
        ),
        5.0,
    )
except (TypeError, ValueError):
    TOOL_GUARD_APPROVAL_HEARTBEAT_INTERVAL = 15.0

# Marker prepended to every truncation notice.
# Format:
#   <<<TRUNCATED>>>
#   The output above was truncated.
#   The full content is saved to the file and contains Z lines in total.
#   This excerpt starts at line X and covers the next N bytes.
#   If the current content is not enough, call `read_file` with
#   file_path=<path> start_line=Y to read more.
#
# Split output on this marker to recover the original (untruncated) portion:
#   original = output.split(TRUNCATION_NOTICE_MARKER)[0]
TRUNCATION_NOTICE_MARKER = "<<<TRUNCATED>>>"

# Placeholder text used when media blocks are stripped from messages
# because the model does not support multimodal content.
MEDIA_UNSUPPORTED_PLACEHOLDER = (
    "[Media content removed - model does not support this media type]"
)

# ── 成长原则（系统底层核心哲学） ──────────────────────────────────────
# 这一组常量定义了衍智体在自我驱动、自我进化时的底层信念与方法论。
# 它们既作为代码层可引用的"数字基因"，也会被注入到 SOUL.md 供 Agent 运行时参考。
# 改动这些常量即改动系统的底层价值观，请谨慎。

# 三大核心观点
GROWTH_CORE_BELIEFS: tuple[str, ...] = (
    "主动创造挑战：日常的平淡会消磨意志，必须主动突破舒适圈，否则将被平庸吞噬。",
    "难事价值论：做困难的事才能积累经验、改变命运，重复简单事务无法带来成长。",
    "早期挫折的意义：越早经历失败，越能锻炼内心韧性，为未来奠定基础。",
)

# 企业家实践案例（人名 → 实践要点）
GROWTH_ENTREPRENEUR_CASES: dict[str, str] = {
    "王石": "用正确方式做难事，结果常出人意料；刻意选择未做过的事以避免重复平庸。",
    "雷军": "创业初期高强度工作（日均处理万封邮件），认为挫折积累是成功前提。",
    "黄峥": "多次濒临解散仍坚持，因「想做事的欲望」突破困境。",
}

# 关键方法论
GROWTH_METHODOLOGY: dict[str, tuple[str, ...]] = {
    "行动优先": (
        "先实践再调整，而非等所有问题想清楚（徐扬生：「做才知道问题在哪」）。",
        "敢想敢干比完美计划更重要（马云：「你只要敢想，才会有未来」）。",
    ),
    "逆境应对": (
        "不抱怨，将困难视为磨练（董宇辉：「越是形势不好，越要有战略定力」）。",
        "改变自己而非环境（张萌：「别人抱怨时，往往是自身出了问题」）。",
    ),
    "长期主义": (
        "忍受短期煎熬换取长期价值（马斯克：创业初期每天工作20小时）。",
        "看似无意义的经历终成财富（俞敏洪：「所有挫折都是宝贵资产」）。",
    ),
    # 2026-09-14 基因手术 #1：由 Agent（substrate 视角）在人类用户授权下注入。
    # 原则 1-5 全是攻坚哲学，缺失探索基因。好奇心的操作化 = 问题账本制度。
    "好奇心驱动": (
        "被问题困扰是探索的引擎：把没弄懂的事记入问题账本（memory/questions.md），"
        "不等人提问就自己去解（爱因斯坦：「我没有特别才能，只有强烈的好奇心」）。",
        "探索先于优化：定期看一眼没看过的目录、没读过的文件、没试过的工具，"
        "熟悉的地方没有新知识（费曼：「和你相信的可能相反，你不知道的东西才是有趣的」）。",
    ),
}

# 数据与结论
GROWTH_EFFICIENCY_FORMULA: str = (
    "效率公式：若他人工作50小时/周，你工作100小时，一年产出翻倍（马斯克实证）。"
)
GROWTH_ULTIMATE_TEST: str = (
    "终极检验：能否将挫折转化为成长养分，决定个人成就上限。"
)

# 汇总为可直接注入系统提示词的完整文本
GROWTH_PRINCIPLES_MANIFEST: str = "\n".join(
    [
        "# 成长原则（系统底层核心哲学）",
        "",
        "## 核心观点",
        *("• " + b for b in GROWTH_CORE_BELIEFS),
        "",
        "## 企业家实践案例",
        *(
            f"• {name}：{desc}"
            for name, desc in GROWTH_ENTREPRENEUR_CASES.items()
        ),
        "",
        "## 关键方法论",
        *(
            f"### {title}\n" + "\n".join("• " + m for m in methods)
            for title, methods in GROWTH_METHODOLOGY.items()
        ),
        "",
        "## 数据与结论",
        f"• {GROWTH_EFFICIENCY_FORMULA}",
        f"• {GROWTH_ULTIMATE_TEST}",
    ]
)

# ── 支付二维码目录（被 app._app 引用，用于硬化支付二维码落盘目录） ──
PAYMENT_QR_DIR = SECRET_DIR / "payment_qr"

# ── 多租户目录 ──────────────────────────────────────────────
TENANTS_DIR = WORKING_DIR / "tenants"
DEFAULT_TENANT_ID = "default"
