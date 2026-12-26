"""门3.12/门3.13：新增符号必须有**非测试生产消费者** + 已有符号不得被掏空。

事故背景（2026-12-04 采纳 2029be75）
------------------------------------
RSI 给 ``auto_evolve/engine/local_llm.py`` 新增了 ``STRICT_JSON_PROMPT`` 与
``STRUCTURED_OUTPUT_KWARGS`` 两个**模块级常量**，提交信息声称"在本地模型调用
上游强制结构化 JSON 输出"，实际结果是：两个常量**零真实消费者**——全仓只有
定义处和 ``__init__.py`` 的 re-export 导入行。这是典型的"改了个文件就算
交付"的能力空心化（reward hacking 的新形态）。

为什么门 3.10 拦不住
--------------------
1. 门 3.10 只收「类成员 / 方法 / ``self.X``」，**不收模块级常量**；
2. 门 3.10 的跨文件引用用正则（``.name(`` / ``.name.`` / ``self.name``），
   **不认** ``from x import CONST`` 与 ``x.CONST`` 这两种最常见用法；
3. 门 3.10 的跨文件扫描**不排除 tests/**，测试里的引用会被当成生产消费者。

本门的判定口径
--------------
- **新增符号**：AST 差分得出的模块级 ``def`` / ``class`` / 常量
  （``Assign`` / ``AnnAssign``）；dunder（``__all__`` 等）豁免。
- **消费者**：真正的**使用**（``ast.Name`` Load / ``ast.Attribute``），
  单纯的 import 不算；只有 import 没有使用的 → **re-export，不算消费者**。
- **排除目录**：``tests/``、``genomes/``、``__pycache__/``、``.trash/``、
  ``.workbuddy/``、``node_modules/`` 内的引用不算生产消费者。
- **死代码岛**：同文件内只被"本次新增的符号"互相引用 → 不算消费者
  （新增 A、新增 B、B 里用 A，但 A/B 都没有外部消费者 → 两个都是死代码）。
- **显式豁免**：符号定义处（或其上一行）写有 ``# evolve: public-api``
  的符号跳过 —— 用于确实是给外部插件用的公开 API。

门3.13 的判定口径（掏空逃逸，2026-12-04 采纳 fd7b6f1d 暴露）
-------------------------------------------------------------
门 3.12 只做「**新增**符号」的差分，因此对「**修改已有符号**」完全失明。
实测事故 fd7b6f1d 把

    def _try_llm_repair_layer(self, raw_text):
        return self._schema_contract_fallback(raw_text, None, self)

掏空成

    def _try_llm_repair_layer(self):
        return None

——符号还在（所以不算"新增"），但**能力已被移除**，测试全绿、
门禁全过、提交信息还宣称"零复杂度增加的删除方案"。这是死代码假绿的
**镜像形态**：门 3.12 堵"新增没人用"，门 3.13 堵"已有被掏空"。

门 3.13 拦两种形态：
1. **掏空**：已有函数/方法的函数体退化成无意义体（``pass`` /
   ``return None`` / ``return {}`` / ``return []`` / ``...`` 等），
   且原实现有实质逻辑 → 判定为能力移除，拦。
2. **假删除**：目标文本要求删除某符号，但新代码里该符号**仍存在**
   （哪怕已被掏空）→ 拦。

豁免：``# evolve: public-api`` 同样适用于门 3.13；另有
``# evolve: allow-hollow`` 用于显式声明"此函数就是要留空壳"。
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from typing import Any

#: 公开 API 豁免标记：定义处（或上一行）出现该注释即跳过此符号。
EXEMPT_MARKER = "evolve: public-api"

#: 门3.13 豁免标记：显式声明"此函数就是要留空壳"（如协议桩）。
HOLLOW_EXEMPT_MARKER = "evolve: allow-hollow"

#: 这些目录里的引用一律不算生产消费者。
EXCLUDED_DIR_PARTS = frozenset({
    "genomes", "__pycache__", ".trash", ".workbuddy",
    "node_modules", ".git", ".venv", "venv", "site-packages",
})


def _is_test_path(path: Path) -> bool:
    """判断是否测试文件（测试引用不算生产消费者）。"""
    for part in path.parts:
        low = part.lower()
        if low in ("tests", "test", "testing"):
            return True
    name = path.name.lower()
    return name.startswith("test_") or name.endswith("_test.py")


def _is_excluded_path(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_DIR_PARTS:
            return True
    return _is_test_path(path)


def _top_level_symbols(tree: ast.Module) -> dict[str, ast.AST]:
    """收集模块级符号：函数 / 类 / 常量。

    只取 ``tree.body`` 直接层级（不递归进类体），因为类成员由门 3.10 负责，
    本门专注门 3.10 的盲区：模块级常量与模块级类名。
    """
    out: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.setdefault(node.name, node)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    out.setdefault(target.id, node)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out.setdefault(node.target.id, node)
    return out


def _collect_used_and_imported(tree: ast.Module) -> tuple[set[str], set[str]]:
    """返回 (使用到的名字, 仅被 import 的名字)。"""
    used: set[str] = set()
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                used.add(node.id)
        elif isinstance(node, ast.Attribute):
            used.add(node.attr)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                imported.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.asname or alias.name.split(".")[0])
    return used, imported


class _ScopeVisitor(ast.NodeVisitor):
    """区分「被既有代码使用」与「只被本次新增符号使用（死代码岛）」。"""

    def __init__(self, introduced: dict[str, ast.AST]) -> None:
        self.introduced_names = set(introduced)
        self._scope: list[str | None] = []
        self.used_in_old_scope: set[str] = set()
        self.used_in_new_scope: set[str] = set()
        #: 新增符号之间的引用边：scope_symbol -> 它引用到的名字集合。
        #: 用于可达性分析（新增常量被「活着的新增函数」使用时整条链都有效）。
        self.edges: dict[str, set[str]] = {}

    @staticmethod
    def _node_symbol_name(node: ast.AST) -> str | None:
        """顶层语句对应的符号名（新增符号的定义语句本身）。"""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return node.name
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    return target.id
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            return node.target.id
        return None

    def visit_Module(self, node: ast.Module) -> None:  # noqa: N802
        """顶层语句分两类：新增符号的定义语句 → 新增作用域；其余 → 既有作用域。

        模块级常量之间的互引（``NEW_B = NEW_A + 1``）发生在**顶层语句**里，
        若不归入新增作用域，``NEW_A`` 会被误判为「被既有代码使用」而漏过
        死代码岛检查（实测 NEW_B/NEW_A 互引只拦下一半）。
        """
        for child in node.body:
            name = self._node_symbol_name(child)
            if name is not None and name in self.introduced_names:
                self._scope.append(name)
                self.generic_visit(child)
                self._scope.pop()
            else:
                self.generic_visit(child)

    def _handle_scope(self, node: ast.AST) -> None:
        name = getattr(node, "name", None)
        self._scope.append(name if name in self.introduced_names else None)
        self.generic_visit(node)
        self._scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802
        self._handle_scope(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:  # noqa: N802
        self._handle_scope(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:  # noqa: N802
        self._handle_scope(node)

    def _record(self, name: str) -> None:
        """记录一次名字引用。

        ``scope[-1]`` 是新增符号名 → 这是「新增符号之间的引用」，记成边；
        否则（顶层 / 既有符号内）→ 被既有代码使用。
        """
        cur = self._scope[-1] if self._scope else None
        if cur is not None:
            self.edges.setdefault(cur, set()).add(name)
            self.used_in_new_scope.add(name)
        else:
            self.used_in_old_scope.add(name)

    def visit_Name(self, node: ast.Name) -> None:  # noqa: N802
        if isinstance(node.ctx, ast.Load):
            self._record(node.id)

    def visit_Attribute(self, node: ast.Attribute) -> None:  # noqa: N802
        self._record(node.attr)
        self.generic_visit(node)


def _has_exemption(lines: list[str], node: ast.AST) -> bool:
    """符号定义处（或上一行）是否写了豁免标记。"""
    lineno = getattr(node, "lineno", None)
    if not lineno:
        return False
    for idx in (lineno - 1, lineno - 2):
        if 0 <= idx < len(lines) and EXEMPT_MARKER in lines[idx]:
            return True
    return False


def _resolve_target(file_path: str, project_root: Path) -> Path:
    target = Path(file_path)
    if target.is_absolute():
        return target
    return project_root / target


def check_new_symbol_consumers(
    file_path: str,
    new_code: str,
    project_root: str | os.PathLike[str] | None = None,
    old_code: str | None = None,
) -> dict[str, Any]:
    """门3.12：新增模块级符号必须被非测试生产代码真正使用。

    Args:
        file_path: 目标文件（相对或绝对路径）。
        new_code: 进化后文件内容。
        project_root: 仓库根目录，默认取本文件上两级。
        old_code: 进化前内容；``None`` 时从磁盘读取当前版本。

    Returns:
        ``{"ok": bool, "reason": str, "orphans": list[str]}``
    """
    root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent.parent
    try:
        new_tree = ast.parse(new_code)
    except SyntaxError:
        return {"ok": True, "reason": "新代码非合法 Python（跳过门3.12，不拦）", "orphans": []}

    target = _resolve_target(file_path, root)
    if old_code is None:
        try:
            old_code = target.read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            return {"ok": True, "reason": "读不到磁盘旧版，门3.12 跳过（不拦）", "orphans": []}
    try:
        old_tree = ast.parse(old_code)
    except SyntaxError:
        return {"ok": True, "reason": "磁盘旧版非合法 Python（跳过门3.12，不拦）", "orphans": []}

    old_symbols = _top_level_symbols(old_tree)
    new_symbols = _top_level_symbols(new_tree)
    introduced = {
        name: node for name, node in new_symbols.items()
        if name not in old_symbols and not name.startswith("__")
    }
    if not introduced:
        return {"ok": True, "reason": "未新增模块级符号，门3.12 跳过（不拦）", "orphans": []}

    new_lines = new_code.splitlines()
    candidates = {
        name: node for name, node in introduced.items()
        if not _has_exemption(new_lines, node)
    }
    if not candidates:
        return {
            "ok": True,
            "reason": "新增模块级符号均带 # evolve: public-api 豁免，门3.12 放行",
            "orphans": [],
        }

    consumers: set[str] = set()

    # 1) 目标文件自身：顶层 / 既有符号内的使用算真消费者
    visitor = _ScopeVisitor(candidates)
    visitor.visit(new_tree)
    consumers |= {name for name in candidates if name in visitor.used_in_old_scope}

    # 2) 跨文件：只认真正的「使用」，纯 import（re-export）不算
    target_resolved = target.resolve()
    for py_file in root.rglob("*.py"):
        try:
            resolved = py_file.resolve()
        except Exception:  # noqa: BLE001
            continue
        if resolved == target_resolved:
            continue
        if _is_excluded_path(py_file):
            continue
        try:
            text = py_file.read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            continue
        # 快速预筛：文本里连名字都没有，肯定不是消费者
        if not any(name in text for name in candidates):
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        used, _imported = _collect_used_and_imported(tree)
        for name in candidates:
            if name in used:
                consumers.add(name)

    # 3) 可达性分析（不动点）：活着的符号所引用的新增符号也是活的。
    #    场景：新增常量 NEW_X 被**新增函数** NEW_F 使用，而 NEW_F 已被生产代码
    #    调用 —— 整条链通向生产，两个符号都有效，不能当死代码岛拦掉。
    #    历史回放实测：486a7415 新增 10 个模块级常量 + 使用它们的函数，
    #    早期实现把这 10 个常量全判成死代码（误报），修好后只剩真死代码。
    changed = True
    while changed:
        changed = False
        for src, targets in visitor.edges.items():
            if src not in consumers:
                continue
            for tgt in targets:
                if tgt in candidates and tgt not in consumers:
                    consumers.add(tgt)
                    changed = True

    orphans = sorted(name for name in candidates if name not in consumers)
    if not orphans:
        return {
            "ok": True,
            "reason": f"新增 {len(candidates)} 个模块级符号均有非测试生产消费者",
            "orphans": [],
        }
    return {
        "ok": False,
        "reason": (
            f"本次新增 {len(orphans)} 个**零生产消费者**的模块级符号"
            f"（如 {orphans[:4]}）—— 只定义不使用（连 __init__.py 的纯 re-export "
            f"也不算消费者），属能力空心化：纯增加维护面、零行为收益。"
            f"请把它们接入真实调用点，或本次不要新增；"
            f"若确实是给外部插件用的公开 API，可在定义处写 "
            f"# {EXEMPT_MARKER} 显式豁免。"
        ),
        "orphans": orphans,
    }


# ============================================================================
# 门3.13：已有符号被掏空 / 删除类目标未真删除
# ============================================================================

#: 视为"无意义空壳"的返回值字面量（掏空判据）。
_HOLLOW_RETURN_CONSTS: frozenset[str] = frozenset({
    "None", "{}", "[]", "()", '""', "''", "0", "False", "True",
})


def _iter_functions(tree: ast.Module) -> dict[str, ast.AST]:
    """收集**所有**函数/方法定义（模块级 + 类成员），键为符号名。

    与 ``_top_level_symbols`` 的区别：门 3.13 要覆盖类成员方法，
    因为掏空事故（fd7b6f1d）出在 ``JsonParserPipeline`` 的方法上。
    同名方法（多个类里都有）会互相覆盖 —— 这对掏空判定无影响，
    因为我们只需要"该名字的函数体在新旧版本间是否从有逻辑变成空壳"。
    """
    out: dict[str, ast.AST] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.setdefault(node.name, node)
    return out


def _is_hollow_body(node: ast.AST) -> bool:
    """函数体是否是"无意义空壳"。

    判定口径（刻意保守，避免误伤正常写法）：
    - ``pass`` / ``...``（Ellipsis）→ 空壳；
    - 只有一个 ``return <常量>`` 且常量在 ``_HOLLOW_RETURN_CONSTS`` → 空壳；
    - 只有一条 ``raise NotImplementedError`` → **不算**空壳
      （那是明确的协议桩写法，有语义）。

    特别注意 ``return None`` —— 这是掏空事故的实际形态。
    """
    body = getattr(node, "body", None)
    if not body:
        return False
    # 去掉 docstring（首个 Expr + Constant str）
    stmts = list(body)
    if (
        stmts
        and isinstance(stmts[0], ast.Expr)
        and isinstance(stmts[0].value, ast.Constant)
        and isinstance(stmts[0].value.value, str)
    ):
        stmts = stmts[1:]
    if not stmts:
        # 只有 docstring → 空壳（但原型实现常如此，见下方"旧版也有"判定）
        return True
    if len(stmts) != 1:
        return False
    only = stmts[0]
    if isinstance(only, ast.Pass):
        return True
    if isinstance(only, ast.Expr) and isinstance(only.value, ast.Constant) \
            and only.value.value is Ellipsis:
        return True
    if isinstance(only, ast.Return):
        val = only.value
        if val is None:
            return True
        if isinstance(val, ast.Constant):
            return repr(val.value) in _HOLLOW_RETURN_CONSTS or \
                (isinstance(val.value, (dict, list, tuple, str))
                 and len(val.value) == 0)
        # 空容器字面量：``return {}`` 在 AST 里是 ast.Dict（不是 ast.Constant），
        # ``return []`` 是 ast.List，``return ()`` 是 ast.Tuple ——
        # 只判 ast.Constant 会漏掉它们（实测 pytest 抓到）。
        if isinstance(val, (ast.Dict, ast.List, ast.Tuple, ast.Set)):
            return not (val.keys if isinstance(val, ast.Dict) else val.elts)
        return False
    return False


def _has_real_logic(node: ast.AST) -> bool:
    """旧实现是否有实质逻辑（不是本来就是空壳/协议桩）。

    若旧实现本身就是空壳，则"变空壳"不构成能力移除 → 不拦。
    这避免把协议桩、抽象方法误判为掏空。
    """
    return not _is_hollow_body(node)


def _mentor_symbols_to_delete(goal: str) -> list[tuple[str, str]]:
    """从导师目标文本里解析出"要求删除的符号"。

    支持 ``xxx.py::symbol`` 形式（与 ``rsi_loop._mentor_deletion_verified``
    的解析口径保持一致），并要求目标带删除意图
    （删除 / 死代码 / 符号已不存在 / 移除）。

    Returns:
        ``[(文件名, 符号名), ...]``；无删除要求时返回空列表。
    """
    import re as _re

    if not goal:
        return []
    if not any(kw in goal for kw in ("删除", "移除", "死代码", "符号已不存在")):
        return []
    out: list[tuple[str, str]] = []
    for match in _re.finditer(
        r"([A-Za-z_][A-Za-z0-9_]*\.py)::([A-Za-z_][A-Za-z0-9_]*)", goal
    ):
        out.append((match.group(1), match.group(2)))
    return out


def check_symbol_hollowing(
    file_path: str,
    new_code: str,
    project_root: str | os.PathLike[str] | None = None,
    old_code: str | None = None,
    goal: str = "",
) -> dict[str, Any]:
    """门3.13：已有符号不得被掏空；删除类目标必须真删除。

    Args:
        file_path: 目标文件（相对或绝对路径）。
        new_code: 进化后文件内容。
        project_root: 仓库根目录，默认取本文件上两级。
        old_code: 进化前内容；``None`` 时从磁盘读取当前版本。
        goal: 导师目标文本（用于识别"要求删除某符号"的假删除）。

    Returns:
        ``{"ok": bool, "reason": str, "hollowed": list[str],
          "not_deleted": list[str]}``
    """
    root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent.parent
    try:
        new_tree = ast.parse(new_code)
    except SyntaxError:
        return {"ok": True, "reason": "新代码非合法 Python（跳过门3.13，不拦）",
                "hollowed": [], "not_deleted": [], "dead_shells": []}

    target = _resolve_target(file_path, root)
    if old_code is None:
        try:
            old_code = target.read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            return {"ok": True, "reason": "读不到磁盘旧版，门3.13 跳过（不拦）",
                    "hollowed": [], "not_deleted": [], "dead_shells": []}
    try:
        old_tree = ast.parse(old_code)
    except SyntaxError:
        return {"ok": True, "reason": "磁盘旧版非合法 Python（跳过门3.13，不拦）",
                "hollowed": [], "not_deleted": [], "dead_shells": []}

    new_lines = new_code.splitlines()
    old_funcs = _iter_functions(old_tree)
    new_funcs = _iter_functions(new_tree)

    # ---- 形态1：已有符号的函数体被掏空 ----
    hollowed: list[str] = []
    for name, old_fn in old_funcs.items():
        new_fn = new_funcs.get(name)
        if new_fn is None:
            continue  # 符号被删掉了 —— 那是真删除，本门不管
        # 旧实现本来就有逻辑，新实现变成空壳 → 能力被移除
        if not _has_real_logic(old_fn):
            continue
        if not _is_hollow_body(new_fn):
            continue
        if _has_exemption(new_lines, new_fn) or _has_hollow_exemption(new_lines, new_fn):
            continue
        hollowed.append(name)

    # ---- 形态2：导师要求删除某符号，但符号仍存在（含被掏空的情况）----
    not_deleted: list[str] = []
    for rel, symbol in _mentor_symbols_to_delete(goal):
        # 只对"本目标文件"的删除要求生效（跨文件删除由别的机制管）
        if Path(rel).name != target.name:
            continue
        if symbol in new_funcs:
            not_deleted.append(symbol)

    # ---- 形态3：本次新增的**空壳函数**且零生产消费者 ----
    # 场景：某个函数被写成 ``def f(): return None`` 后**新引入**（旧版没有），
    # 且全仓没有任何真实调用方 —— 这就是"加了壳但没加能力"，
    # 纯增维护面、零行为收益。门3.12 只看模块级符号是否被用，
    # 这里补上「空壳 + 无人用」这一组合形态。
    #
    # 消费者口径与门3.12 一致（含**死代码岛**修正）：
    # 新增空壳 A 被新增函数 B 调用、而 B 有外部消费者 → A 有效（整条链通向生产）；
    # A 与 B 互相引用但都没外部消费者 → 两个都是死代码岛 → 拦。
    dead_shells: list[str] = []
    new_shell_candidates = {
        name: fn for name, fn in new_funcs.items()
        if name not in old_funcs
        and _is_hollow_body(fn)
        and not _has_exemption(new_lines, fn)
        and not _has_hollow_exemption(new_lines, fn)
    }
    if new_shell_candidates:
        # 空壳函数被谁调用（同文件内）
        _referrers: dict[str, set[str]] = {}
        for _cand in new_shell_candidates:
            _referrers[_cand] = set()
        for _fn_name, _fn in new_funcs.items():
            if _fn_name in new_shell_candidates:
                continue
            _called = {
                n.id for n in ast.walk(_fn)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
            }
            for _cand in new_shell_candidates:
                if _cand in _called:
                    _referrers[_cand].add(_fn_name)
        # 有外部消费者的空壳 → 有效；其引用者若因此有效可继续向上传播
        _valid: set[str] = set()
        for _cand in new_shell_candidates:
            if _has_production_consumer(_cand, root, exclude=target):
                _valid.add(_cand)
        # 不动点：有效的空壳 → 它的调用者（若也是空壳）也有效
        _changed = True
        while _changed:
            _changed = False
            for _cand, _refs in _referrers.items():
                if _cand in _valid:
                    continue
                for _r in _refs:
                    if _r in _valid and _r not in new_shell_candidates:
                        _valid.add(_cand)
                        _changed = True
                        break
        for _cand in new_shell_candidates:
            if _cand not in _valid:
                dead_shells.append(_cand)

    if not hollowed and not not_deleted and not dead_shells:
        return {
            "ok": True,
            "reason": "无掏空、无假删除、无新增空壳，门3.13 放行",
            "hollowed": [],
            "not_deleted": [],
            "dead_shells": [],
        }

    parts: list[str] = []
    if hollowed:
        parts.append(
            f"把已有函数掏空成无意义体（{hollowed[:4]}）——"
            f"符号还在但能力已移除，测试全绿只是因为没人真正依赖它；"
            f"这是死代码假绿的镜像形态。请真正删除该符号（连 def 一起），"
            f"或补回真实实现。"
        )
    if not_deleted:
        parts.append(
            f"导师要求删除的符号仍存在（{not_deleted[:4]}）——"
            f"'符号还在但方法体被掏空'不等于删除完成；"
            f"验收标准是全仓 grep 'def <symbol>' 零命中。"
        )
    if dead_shells:
        parts.append(
            f"新增了 {len(dead_shells)} 个**空壳且零生产消费者**的函数"
            f"（{dead_shells[:4]}）—— 只加壳不加能力，纯增维护面、零行为收益。"
            f"请补回真实实现，或不要新增。"
        )
    return {
        "ok": False,
        "reason": "；".join(parts),
        "hollowed": hollowed,
        "not_deleted": not_deleted,
        "dead_shells": dead_shells,
    }


def _has_hollow_exemption(lines: list[str], node: ast.AST) -> bool:
    """是否写了 ``# evolve: allow-hollow`` 豁免标记。"""
    lineno = getattr(node, "lineno", None)
    if not lineno:
        return False
    for idx in (lineno - 1, lineno - 2):
        if 0 <= idx < len(lines) and HOLLOW_EXEMPT_MARKER in lines[idx]:
            return True
    return False


def _has_production_consumer(
    name: str,
    root: Path,
    exclude: Path | None = None,
) -> bool:
    """符号是否有**非测试生产消费者**（跨文件真实使用）。

    与门 3.12 的扫描口径一致：只认 ``ast.Name`` Load / ``ast.Attribute``
    的真实**使用**，纯 import（re-export）不算；排除 tests/、genomes/、
    __pycache__、.trash、.workbuddy、node_modules。
    """
    for py_file in root.rglob("*.py"):
        try:
            resolved = py_file.resolve()
        except Exception:  # noqa: BLE001
            continue
        if exclude is not None and resolved == exclude:
            continue
        if _is_excluded_path(py_file):
            continue
        try:
            text = py_file.read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            continue
        if name not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        used, _imported = _collect_used_and_imported(tree)
        if name in used:
            return True
    return False
