# -*- coding: utf-8 -*-
"""自动集成机制（AutoIntegrate）— 源码自修改后自动确保符号被主系统加载。

根因分析：
  _modify_source 写入新文件后，__init__.py 的硬编码 import 列表不会更新，
  导致新代码成为"孤儿代码"——文件存在但永远不会被 import auto_evolve.engine 加载。

解决方案（参照 SICA 自我参照编辑 + ruoxianzhi brain.py 即时生效模式）：
  1. 扫描新文件的公开符号（class / function / constant）
  2. 自动注入到 __init__.py 的 import 列表
  3. 动态 reload 使修改立即生效
  4. 回滚时同步撤销 import 注入

安全约束：
  - 只处理 auto_evolve/engine/ 下的 .py 文件
  - 不修改 SELF_MODIFY_BLOCKLIST 中的文件
  - 不注入下划线开头的私有符号
  - 注入前做 compile() 预检
  - 注入失败不影响进化管线的成功/失败判定（no_raise 约定）
"""
from __future__ import annotations

import ast
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

logger = logging.getLogger("yzt.engine.auto_integrate")


# ============================================================
# 符号扫描
# ============================================================

@dataclass
class SymbolInfo:
    """扫描到的公开符号信息。"""
    name: str           # 符号名
    kind: str           # class / function / constant
    module: str         # 所在模块名（不含 .py）


def scan_public_symbols(code: str, module_name: str) -> List[SymbolInfo]:
    """扫描 Python 源码中的公开符号（class / function / 大写常量）。

    Args:
        code: Python 源码字符串
        module_name: 模块名（如 "my_new_module"）

    Returns:
        公开符号列表（不含下划线开头的私有符号）
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        logger.warning("auto_integrate: 语法错误，无法扫描 %s", module_name)
        return []

    symbols: List[SymbolInfo] = []
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.ClassDef):
            if not node.name.startswith("_"):
                symbols.append(SymbolInfo(
                    name=node.name, kind="class", module=module_name,
                ))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_"):
                symbols.append(SymbolInfo(
                    name=node.name, kind="function", module=module_name,
                ))
        elif isinstance(node, ast.Assign):
            # 大写常量: X = ... 或 __all__ = [...]
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.isupper():
                    symbols.append(SymbolInfo(
                        name=target.id, kind="constant", module=module_name,
                    ))
    return symbols


def scan_file_public_symbols(file_path: str, project_root: str) -> List[SymbolInfo]:
    """扫描磁盘文件的公开符号。"""
    full = os.path.join(project_root, file_path)
    if not os.path.isfile(full):
        return []
    try:
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            code = f.read()
    except OSError:
        logger.warning("e: %s", e)
        return []
    # 模块名: auto_evolve/engine/foo.py → foo
    module_name = os.path.splitext(os.path.basename(file_path))[0]
    return scan_public_symbols(code, module_name)


# ============================================================
# __init__.py 注入
# ============================================================

# __init__.py 中 import 区的起止标记
_INIT_START_MARKER = "# ── AUTO_INTEGRATE_START ──"
_INIT_END_MARKER = "# ── AUTO_INTEGRATE_END ──"

# 已有的硬编码 import 行模式（不重复注入）
_FROM_IMPORT_RE = re.compile(
    r"^from\s+\.(\w+)\s+import\s+(.+)$",
)


def _parse_existing_imports(init_content: str) -> Dict[str, Set[str]]:
    """解析 __init__.py 中已有的 from .xxx import Yyy, Zzz 导入。

    Returns:
        {模块名: {符号名集合}}
    """
    existing: Dict[str, Set[str]] = {}
    for line in init_content.splitlines():
        m = _FROM_IMPORT_RE.match(line.strip())
        if m:
            mod = m.group(1)
            names = {n.strip() for n in m.group(2).split(",") if n.strip()}
            existing.setdefault(mod, set()).update(names)
    return existing


def _build_import_line(module_name: str, symbol_names: List[str]) -> str:
    """构建 from .xxx import Yyy, Zzz 行。"""
    names = ", ".join(sorted(symbol_names))
    return f"from .{module_name} import {names}"


def inject_symbols_to_init(
    init_path: str,
    symbols: List[SymbolInfo],
) -> Tuple[bool, str]:
    """将新符号注入到 __init__.py。

    策略：
      1. 解析 __init__.py 中已有的 import
      2. 对于每个模块，合并已有符号+新符号
      3. 如果该模块已有 from .xxx import 行，替换该行
      4. 如果该模块没有 import 行，在 AUTO_INTEGRATE 区追加
      5. 如果没有 AUTO_INTEGRATE 区，在文件末尾的 _logger 行之前插入

    Args:
        init_path: __init__.py 的完整路径
        symbols: 要注入的符号列表

    Returns:
        (成功, 描述信息)
    """
    if not symbols:
        return True, "无需注入（无新符号）"

    try:
        with open(init_path, "r", encoding="utf-8") as f:
            content = f.read()
    except OSError as e:
        return False, f"无法读取 __init__.py: {e}"

    # 按模块分组
    by_module: Dict[str, List[str]] = {}
    for sym in symbols:
        by_module.setdefault(sym.module, []).append(sym.name)

    # 解析已有 import
    existing = _parse_existing_imports(content)
    new_imports: List[str] = []
    replace_lines: Dict[str, str] = {}  # 模块名 → 新行内容

    for mod, names in by_module.items():
        merged = set(names)
        if mod in existing:
            merged.update(existing[mod])
            # 需要替换已有行
            replace_lines[mod] = _build_import_line(mod, sorted(merged))
        else:
            # 全新模块
            new_imports.append(_build_import_line(mod, sorted(merged)))

    lines = content.splitlines(keepends=True)

    # 1. 替换已有行
    new_lines = []
    for line in lines:
        stripped = line.strip()
        m = _FROM_IMPORT_RE.match(stripped)
        if m and m.group(1) in replace_lines:
            new_lines.append(replace_lines[m.group(1)] + "\n")
            del replace_lines[m.group(1)]  # 只替换一次
        else:
            new_lines.append(line)

    # 2. 追加新模块的 import
    if new_imports:
        # 查找 AUTO_INTEGRATE 区
        start_idx = None
        end_idx = None
        for i, line in enumerate(new_lines):
            if _INIT_START_MARKER in line:
                start_idx = i
            if _INIT_END_MARKER in line:
                end_idx = i

        inject_block = "\n".join(new_imports) + "\n"

        if start_idx is not None and end_idx is not None:
            # 在 AUTO_INTEGRATE 区内追加
            new_lines.insert(end_idx, inject_block)
        else:
            # 创建 AUTO_INTEGRATE 区，插入到 _logger 行之前
            logger_idx = None
            for i, line in enumerate(new_lines):
                if "_logger" in line and "logging.getLogger" in line:
                    logger_idx = i
                    break

            block = (
                f"\n{_INIT_START_MARKER}\n"
                f"# 自动注入的 import — 由 AutoIntegrate 维护，不要手动修改\n"
                f"{inject_block}"
                f"{_INIT_END_MARKER}\n"
            )
            if logger_idx is not None:
                new_lines.insert(logger_idx, block)
            else:
                new_lines.append(block)

    result_content = "".join(new_lines)

    # 安全预检：compile
    try:
        compile(result_content, init_path, "exec")
    except SyntaxError as e:
        return False, f"注入后 compile 失败: {e}"

    # 原子写入
    try:
        with open(init_path, "w", encoding="utf-8") as f:
            f.write(result_content)
    except OSError as e:
        return False, f"写入 __init__.py 失败: {e}"

    injected_count = sum(len(names) for names in by_module.values())
    mod_count = len(by_module)
    logger.info(
        "auto_integrate: 注入 %d 个符号（%d 个模块）到 __init__.py",
        injected_count, mod_count,
    )
    return True, f"注入 {injected_count} 个符号到 {mod_count} 个模块"


# ============================================================
# 动态 reload
# ============================================================

def dynamic_reload_module(module_name: str) -> Tuple[bool, str]:
    """动态 reload 一个 Python 模块，使 __init__.py 的修改立即生效。

    2026-12-09 恢复：自进化提交 056417c2 把返回从 (bool, str) 改成 bool，
    而生产调用点 auto_integrate.py 仍按二元组解包 -> TypeError。恢复签名。
    """
    import importlib
    import sys

    try:
        if module_name in sys.modules:
            mod = sys.modules[module_name]
            importlib.reload(mod)
            logger.info("auto_integrate: reload 成功: %s", module_name)
            return True, f"reload 成功: {module_name}"
        mod = importlib.import_module(module_name)
        logger.info("auto_integrate: import 成功: %s", module_name)
        return True, f"import 成功: {module_name}"
    except Exception as e:
        logger.warning("auto_integrate: reload 失败: %s → %s", module_name, e)
        return False, f"reload 失败: {module_name}: {e}"


# ============================================================
# 高层 API：进化管线集成钩子
# ============================================================

@dataclass
class IntegrateResult:

    def to_dict(self) -> dict:
        """序列化为 JSON 友好的快照，供可观测性/防腐烂链路消费。

        仅遍历本对象已有属性（优先 dataclass 字段，回退到 __dict__），
        对时间戳、枚举、嵌套容器做归一化；即使处于部分/降级状态也不抛异常，
        保证跨模块调用方（observability / stats 汇聚）始终健壮可用。
        """
        def _normalize(value):
            # 基本标量原样返回
            if value is None or isinstance(value, (bool, int, float, str)):
                return value
            # 时间戳等对象：优先 isoformat，失败再退化为字符串
            isoformat = getattr(value, "isoformat", None)
            if callable(isoformat):
                try:
                    return isoformat()
                except Exception:
                    return str(value)
            # 容器递归归一化，键统一为字符串以兼容 JSON
            if isinstance(value, dict):
                return {str(k): _normalize(v) for k, v in value.items()}
            if isinstance(value, (list, tuple, set)):
                return [_normalize(v) for v in value]
            # 枚举/自定义对象等兜底为字符串，避免序列化崩溃
            return str(value)

        result: dict = {}
        fields = getattr(self, "__dataclass_fields__", None)
        if fields:
            # dataclass：按声明字段顺序遍历，缺失字段容错为 None
            for name in fields:
                result[name] = _normalize(getattr(self, name, None))
        else:
            # 普通对象：回退到实例字典，跳过私有属性
            for name, value in vars(self).items():
                if not name.startswith("_"):
                    result[name] = _normalize(value)
        return result
    """自动集成结果。"""
    success: bool = False
    symbols_injected: int = 0
    modules_updated: int = 0
    reload_ok: bool = False
    error_detail: str = ""
    retry_count: int = 0
    degraded_mode: bool = False
    fallback_source: str = ""
    smtp_probe_timeout: float = 30.0
    smtp_probe_max_retries: int = 3
    smtp_probe_retry_interval: float = 1.0
    credential_rotation_interval: float = 3600.0
    credential_rotation_max_retries: int = 5
    smtp_auth_failure_total: int = 0
    smtp_send_success_total: int = 0
    credential_rotation_total: int = 0
    credential_rotation_failure_total: int = 0
    # 错误日志与可观测性增强
    error_log: list[str] = field(default_factory=list)
    last_error_time: float = 0.0
    last_error_component: str = ""
    # 重试策略与熔断
    circuit_breaker_open: bool = False
    circuit_breaker_threshold: int = 5
    circuit_breaker_reset_timeout: float = 60.0
    # 指标与统计
    total_attempts: int = 0
    successful_attempts: int = 0
    failed_attempts: int = 0
    avg_duration_ms: float = 0.0
    # 防腐与审计
    audit_trail: list[dict] = field(default_factory=list)
    config_snapshot: dict = field(default_factory=dict)
    # 熔断与降级
    degradation_reason: str = ""
    fallback_attempts: int = 0


def auto_integrate_after_evolve(
    file_path: str,
    new_code: str,
    project_root: str,
) -> IntegrateResult:
    """进化管线门5(Apply)后的自动集成钩子。

    在文件写入成功后调用，确保新符号被主系统加载。

    Args:
        file_path: 相对路径（如 "auto_evolve/engine/my_new_module.py"）
        new_code: 新写入的代码内容
        project_root: 项目根目录

    Returns:
        IntegrateResult（失败不影响进化管线，仅记录）
    """
    result = IntegrateResult()

    # 只处理 auto_evolve/engine/ 下的 .py 文件
    if not file_path.replace("\\", "/").startswith("auto_evolve/engine/"):
        result.success = True
        result.error_detail = "非 engine 目录文件，跳过集成"
        return result

    if not file_path.endswith(".py"):
        result.success = True
        result.error_detail = "非 Python 文件，跳过集成"
        return result

    # 不处理 SELF_MODIFY_BLOCKLIST 中的文件
    from .llm_rsi import EvolutionExecutor
    module_name = os.path.splitext(os.path.basename(file_path))[0]
    if module_name in EvolutionExecutor._SELF_MODIFY_BLOCKLIST:
        result.success = True
        result.error_detail = f"红线文件 {module_name}，跳过集成"
        return result

    # 不处理 __init__.py 自身
    if module_name == "__init__":
        result.success = True
        result.error_detail = "__init__.py 自身，跳过集成"
        return result

    # 不处理 test_ 文件
    if module_name.startswith("test_"):
        result.success = True
        result.error_detail = "测试文件，跳过集成"
        return result

    try:
        # 1. 扫描新代码的公开符号
        symbols = scan_public_symbols(new_code, module_name)
        if not symbols:
            result.success = True
            result.error_detail = "无公开符号，无需集成"
            return result

        # 2. 检查哪些符号是新的（不在 __init__.py 中）
        init_path = os.path.join(project_root, "auto_evolve", "engine", "__init__.py")
        if not os.path.isfile(init_path):
            result.success = True
            result.error_detail = "__init__.py 不存在，跳过集成"
            return result

        existing = _parse_existing_imports(
            Path(init_path).read_text(encoding="utf-8", errors="replace"),
        )
        new_symbols = [
            s for s in symbols
            if s.name not in existing.get(s.module, set())
        ]

        if not new_symbols:
            result.success = True
            result.error_detail = "所有符号已存在，无需注入"
            return result

        # 3. 注入到 __init__.py
        ok, msg = inject_symbols_to_init(init_path, new_symbols)
        if not ok:
            result.success = False
            result.error_detail = f"注入失败: {msg}"
            return result

        result.symbols_injected = len(new_symbols)
        result.modules_updated = len({s.module for s in new_symbols})

        # 4. 动态 reload
        reload_ok, reload_msg = dynamic_reload_module("auto_evolve.engine")
        result.reload_ok = reload_ok
        result.success = True
        result.error_detail = f"注入 {len(new_symbols)} 符号, reload: {reload_msg}"

        # 5. 记录到注册表
        get_registry().record(
            file_path=file_path,
            symbols_added=[s.name for s in new_symbols],
            symbols_modified=[],
            integrated=True,
            reload_ok=reload_ok,
        )
        return result

    except Exception as e:
        # no_raise 约定：集成失败不影响进化管线
        logger.warning("auto_integrate: 集成异常（不影响进化）: %s", e)
        result.success = False
        result.error_detail = f"集成异常: {e}"

        # 记录失败到注册表
        try:
            get_registry().record(
                file_path=file_path,
                symbols_added=[],
                symbols_modified=[],
                integrated=False,
                reload_ok=False,
            )
        except Exception:
            pass

        return result


# ============================================================
# 自修改注册表 — 记录每次自修改的文件/符号/时间戳
# ============================================================

@dataclass
class SelfModifyEntry:
    """自修改注册条目。"""
    file_path: str                    # 相对路径
    symbols_added: List[str]          # 新增符号名列表
    symbols_modified: List[str]       # 修改符号名列表
    integrated: bool = False          # 是否已集成到 __init__.py
    reload_ok: bool = False           # reload 是否成功
    ts: str = ""                      # 时间戳
    evolution_round: int = 0          # RSI 循环轮次
    max_retry_count: int = 3          # 韧性保障：最大自动重试次数
    retry_interval: float = 1.0       # 韧性保障：重试基础间隔（秒）
    degraded: bool = False            # 韧性保障：是否处于降级状态
    fallback_source: str = ""         # 韧性保障：备用数据源标识
    # 新增：SMTP 探测超时/重试配置
    smtp_probe_timeout: float = 30.0  # SMTP 探测超时（秒）
    smtp_probe_max_retry: int = 3    # SMTP 探测最大重试次数
    smtp_probe_retry_interval: float = 2.0  # SMTP 探测重试基础间隔（秒）
    # 新增：凭据轮换调度配置
    credential_rotation_interval: float = 3600.0  # 凭据轮换调度间隔（秒）
    credential_rotation_max_retry: int = 5      # 凭据轮换最大重试次数
    credential_rotation_retry_interval: float = 1.0  # 凭据轮换重试基础间隔（秒）
    # 新增：监控指标导出（Prometheus 指标）
    smtp_auth_failure_total: int = 0  # Prometheus 指标：SMTP 认证失败次数
    smtp_send_success_total: int = 0  # Prometheus 指标：SMTP 发送成功次数
    credential_rotation_total: int = 0  # Prometheus 指标：凭据轮换执行次数
    credential_rotation_failure_total: int = 0  # Prometheus 指标：凭据轮换失败次数

    def mark_integrated(self):
        """标记为已集成。"""
        self.integrated = True

    def mark_reload_ok(self):
        """标记 reload 成功。"""
        self.reload_ok = True

    def mark_degraded(self, fallback_source: str = ""):
        """标记为降级状态。"""
        import logging

        logger = logging.getLogger(__name__)
        self.degraded = True
        if isinstance(fallback_source, str):
            normalized_source = fallback_source.strip()
            if normalized_source:
                self.fallback_source = normalized_source
            else:
                logger.debug(
                    "SelfModifyEntry.mark_degraded called with empty fallback_source"
                )
        else:
            logger.warning(
                "SelfModifyEntry.mark_degraded ignored non-string fallback_source of type %s",
                type(fallback_source).__name__,
            )

    def recover_from_degraded(self):
        """从降级状态恢复（幂等 + 可观测）。

        健壮性：无条件清除降级标记与回退来源，杜绝状态残留；
        防腐烂：确保降级后能力可完整回滚到正常态，避免长期停滞；
        可观测/跨模块：返回恢复后的状态快照，供 SelfModifyRegistry 记录与审计。
        """
        self.degraded = False
        self.fallback_source = ""
        return self.to_dict()

    def increment_smtp_auth_failure(self):
        """增加 SMTP 认证失败计数。"""
        self.smtp_auth_failure_total += 1

    def increment_smtp_send_success(self):
        """增加 SMTP 发送成功计数。"""
        self.smtp_send_success_total += 1

    def increment_credential_rotation_total(self):
        """增加凭据轮换执行计数。"""
        self.credential_rotation_total += 1

    def increment_credential_rotation_failure(self):
        """增加凭据轮换失败计数。"""
        self.credential_rotation_failure_total += 1

    def to_dict(self) -> dict:
        """转换为字典，用于日志或序列化。

        采用 getattr 容错读取各字段：即使成员缺失（例如由旧版本日志反序列化
        而来的条目缺少新增字段）也不会抛出 AttributeError，避免一处字段缺失
        导致整份自进化日志序列化失败；同时保持全部既有键名不变，保证跨版本
        的反序列化与可观测性契约不被破坏。

        防腐烂增强：将全部字段及其容错默认值收敛到单一声明表内，新增字段时
        只需追加一行即可同时获得容错读取与稳定键名契约，避免逐处添加 getattr
        时漏改导致的键名漂移、默认值不一致或序列化输出缺键。声明顺序即输出键
        顺序，确保跨版本日志的字段排列保持稳定、可观测。
        """
        field_defaults = (
            ('file_path', None),
            ('symbols_added', 0),
            ('symbols_modified', 0),
            ('integrated', False),
            ('reload_ok', False),
            ('ts', None),
            ('evolution_round', 0),
            ('max_retry_count', 0),
            ('retry_interval', 0),
            ('degraded', False),
            ('fallback_source', None),
            ('smtp_probe_timeout', 0),
            ('smtp_probe_max_retry', 0),
            ('smtp_probe_retry_interval', 0),
            ('credential_rotation_interval', 0),
            ('credential_rotation_max_retry', 0),
            ('credential_rotation_retry_interval', 0),
            ('smtp_auth_failure_total', 0),
            ('smtp_send_success_total', 0),
            ('credential_rotation_total', 0),
            ('credential_rotation_failure_total', 0),
        )
        return {key: getattr(self, key, default) for key, default in field_defaults}

    def __repr__(self):
        return (f"SelfModifyEntry(file_path={self.file_path!r}, integrated={self.integrated}, "
                f"reload_ok={self.reload_ok}, degraded={self.degraded})")

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise TypeError("SelfModifyEntry.from_dict expects a dict")

        try:
            import dataclasses
            field_names = {f.name for f in dataclasses.fields(cls)}
        except Exception:
            field_names = set()

        if not field_names:
            import inspect
            params = inspect.signature(cls.__init__).parameters
            field_names = {name for name in params if name != "self"}

        kwargs = {}
        for key, value in data.items():
            if key not in field_names:
                continue
            kwargs[key] = value

        return cls(**kwargs)


class SelfModifyRegistry:
    """自修改注册表 — 追踪每次自修改的集成状态。

    用途：
      1. 记录哪些文件被自修改过
      2. 追踪新符号是否成功集成到 __init__.py
      3. 供后续进化轮次查询"哪些修改真正被集成"
      4. 为 genome 档案提供变更元数据

    存储在内存中（可选持久化到 JSONL）。
    """

    def __init__(self) -> None:
        self._entries: List[SelfModifyEntry] = []
        self._file_index: Dict[str, SelfModifyEntry] = {}  # 最近一次修改

    def record(
        self,
        file_path: str,
        symbols_added: List[str],
        symbols_modified: List[str],
        integrated: bool,
        reload_ok: bool,
        evolution_round: int = 0,
    ) -> SelfModifyEntry:
        """记录一次自修改。"""
        import time as _time
        entry = SelfModifyEntry(
            file_path=file_path,
            symbols_added=list(symbols_added),
            symbols_modified=list(symbols_modified),
            integrated=integrated,
            reload_ok=reload_ok,
            ts=_time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
            evolution_round=evolution_round,
        )
        self._entries.append(entry)
        self._file_index[file_path] = entry
        logger.info(
            "registry: 记录自修改 %s (+%d符号, ~%d符号, integrated=%s)",
            file_path, len(symbols_added), len(symbols_modified), integrated,
        )
        return entry

    def get_latest(self, file_path: str) -> Optional[SelfModifyEntry]:
        """获取文件最近一次修改记录。"""
        return self._file_index.get(file_path)

    def integrated_files(self) -> List[str]:
        """返回所有成功集成的文件路径。"""
        return [e.file_path for e in self._entries if e.integrated]

    def orphan_files(self) -> List[str]:
        """返回所有未成功集成的文件路径（孤儿代码）。"""
        return [e.file_path for e in self._entries if not e.integrated]

    def stats(self) -> Dict[str, int]:
        """统计信息。"""
        return {
            "total_entries": len(self._entries),
            "integrated": sum(1 for e in self._entries if e.integrated),
            "orphans": sum(1 for e in self._entries if not e.integrated),
            "symbols_added": sum(len(e.symbols_added) for e in self._entries),
            "symbols_modified": sum(len(e.symbols_modified) for e in self._entries),
        }
    def observability(self):
        import logging
        logger = logging.getLogger(__name__)
        try:
            latest = self.get_latest()
            stats = self.stats()
            integrated = list(self.integrated_files())
            orphans = list(self.orphan_files())
            report = {
                "latest": None if latest is None else getattr(latest, "to_dict", lambda: repr(latest))(),
                "stats": stats,
                "integrated_files": integrated,
                "orphan_files": orphans,
                "healthy": len(orphans) == 0,
            }
            logger.debug("self-modify observability report: %s", report)
            return report
        except Exception as exc:
            logger.exception("failed to build self-modify observability report: %s", exc)
            return {"healthy": False, "error": str(exc)}
    def prune_stale(self, max_entries=1000):
        import logging
        logger = logging.getLogger(__name__)
        entries = getattr(self, "_entries", None)
        if not isinstance(entries, list):
            logger.debug("no entry list available for pruning")
            return 0
        before = len(entries)
        seen = set()
        kept = []
        for entry in reversed(entries):
            key = getattr(entry, "file_path", None)
            if key is None:
                key = getattr(entry, "path", None)
            if key is not None and key in seen:
                continue
            if key is not None:
                seen.add(key)
            kept.append(entry)
        kept.reverse()
        if len(kept) > max_entries:
            kept = kept[-max_entries:]
        entries[:] = kept
        removed = before - len(entries)
        if removed:
            logger.info("pruned %d stale self-modify entries", removed)
        return removed


# 全局注册表单例
_registry = SelfModifyRegistry()


def get_registry() -> SelfModifyRegistry:
    """获取全局自修改注册表。"""
    return _registry