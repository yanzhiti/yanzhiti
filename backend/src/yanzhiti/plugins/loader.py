# -*- coding: utf-8 -*-
"""Plugin loader for discovering and loading plugins."""

import asyncio
import importlib.util
import inspect
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _dist_version
from packaging.requirements import Requirement

from .architecture import PluginManifest, PluginRecord
from .api import PluginApi
from .module_isolation import (
    build_plugin_builtins,
    get_namespace_finder,
    strip_plugin_sys_path,
    sweep_bare_tree_modules,
    unregister_namespace,
)
from .registry import PluginRegistry

logger = logging.getLogger(__name__)


def _norm_realpath(path: Any) -> str:
    return os.path.normcase(os.path.realpath(str(path)))

# Distribution name -> import name, for the common cases where they differ.
_IMPORT_NAME_OVERRIDES = {
    "pillow": "PIL",
    "pyyaml": "yaml",
    "beautifulsoup4": "bs4",
    "python-dateutil": "dateutil",
    "opencv-python": "cv2",
    "scikit-learn": "sklearn",
    "protobuf": "google.protobuf",
}


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _desktop_python() -> Optional[str]:
    """Bundled standalone CPython used to install plugin deps in the frozen
    desktop build. Its absolute path is injected by the Tauri shell."""
    path = os.environ.get("YANZHITI_DESKTOP_PY_RUNTIME", "").strip()
    return path if path and Path(path).is_file() else None


def _plugin_site_dir() -> Path:
    """User-writable, ABI-bucketed directory holding installed plugin deps."""
    from ..constant import WORKING_DIR

    bucket = (
        f"py{sys.version_info.major}.{sys.version_info.minor}"
        f"-{platform.system().lower()}-{platform.machine().lower()}"
    )
    site_dir = Path(WORKING_DIR) / "plugin_runtime" / bucket / "site"
    site_dir.mkdir(parents=True, exist_ok=True)
    return site_dir


def _ensure_plugin_site_on_path() -> None:
    """Put the plugin-deps site dir on ``sys.path`` (idempotent).

    Only relevant for the frozen desktop build, where plugin dependencies are
    installed into a user-writable target dir; in normal installs they go into
    the active environment, so this is a no-op.
    """
    if not _is_frozen():
        return
    try:
        site_dir = str(_plugin_site_dir())
    except Exception:
        return
    # Expose the dir so plugins that spawn the bundled Python (e.g. the pet
    # desktop window) can put their installed deps on the child's PYTHONPATH.
    os.environ["YANZHITI_PLUGIN_SITE"] = site_dir
    if site_dir in sys.path:
        return
    import site as _site

    _site.addsitedir(site_dir)
    if site_dir not in sys.path:
        sys.path.insert(0, site_dir)
    importlib.invalidate_caches()


class PluginLoader:
    """Plugin loader for discovering and loading plugins."""

    def __init__(self, plugin_dirs: List[Path]):
        """Initialize plugin loader.

        Args:
            plugin_dirs: List of directories to search for plugins
        """
        self.plugin_dirs = [Path(d) for d in plugin_dirs]
        self.registry = PluginRegistry()
        self._loaded_plugins: Dict[str, PluginRecord] = {}
        # 单模块多插件挂载点：模块路径 -> 返回插件实例列表的 callable。
        # 用于内建/打包式插件（如 Qwen-MM-Plugins 一个文件含多个 capability）。
        self._builtin_modules: List[tuple] = []

    def register_builtin_plugin_module(self, module_path: str, get_plugins_fn) -> None:
        """注册一个"单模块多插件"来源。

        ``get_plugins_fn`` 返回一个插件实例列表，每个实例须含 ``manifest``
        属性（``PluginManifest``）与 ``register``/``load``/``unload`` 方法。
        这些插件将并入 ``discover_plugins`` 的结果，并完整走 spacetime 流程。
        """
        self._builtin_modules.append((module_path, get_plugins_fn))

    def discover_plugins(self) -> List[Tuple[PluginManifest, Path]]:
        """Discover all plugins in plugin directories.

        Returns:
            List of (manifest, plugin_dir) tuples
        """
        discovered = []

        # 内置单模块多插件来源（如 Qwen-MM-Plugins）。
        for module_path, get_plugins_fn in self._builtin_modules:
            try:
                for plugin in get_plugins_fn():
                    discovered.append((plugin.manifest, Path(module_path)))
                    logger.info(f"Discovered builtin plugin: {plugin.manifest.id}")
            except Exception as e:
                logger.error(
                    f"Failed to collect builtin plugins from {module_path}: {e}",
                    exc_info=True,
                )

        for plugin_dir in self.plugin_dirs:
            if not plugin_dir.exists():
                logger.debug(f"Plugin directory not found: {plugin_dir}")
                continue

            logger.info(f"Scanning plugin directory: {plugin_dir}")

            for item in plugin_dir.iterdir():
                if not item.is_dir():
                    continue

                manifest_path = item / "plugin.json"
                if not manifest_path.exists():
                    continue

                try:
                    manifest = self._load_manifest(manifest_path)
                    discovered.append((manifest, item))
                    logger.info(f"Discovered plugin: {manifest.id}")
                except Exception as e:
                    logger.error(
                        f"Failed to load manifest from {manifest_path}: {e}",
                        exc_info=True,
                    )

        return discovered

    def _load_manifest(self, manifest_path: Path) -> PluginManifest:
        """Load plugin manifest from JSON file.

        Args:
            manifest_path: Path to plugin.json

        Returns:
            PluginManifest instance

        Raises:
            json.JSONDecodeError: If manifest is invalid JSON
            KeyError: If required fields are missing
        """
        with open(manifest_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return PluginManifest.from_dict(data)

    @staticmethod
    def _is_requirement_satisfied(req: Requirement) -> bool:
        """Return True if *req* is already available.

        Two complementary probes are combined so neither environment causes a
        spurious reinstall on every launch:

        * ``importlib.metadata`` — authoritative for deps installed via
          ``pip install --target`` (they keep a proper ``.dist-info``) and the
          only way to honour version specifiers. It is keyed by *distribution*
          name, so import-name/dist-name mismatches (``pillow`` -> ``PIL``)
          never cause false negatives.
        * ``find_spec`` import probe — covers deps already bundled into the
          frozen desktop build, whose ``.dist-info`` is often stripped, so they
          are not misreported as missing (issue #5209).
        """
        # 1) Metadata probe: reliable for --target installs and version checks.
        try:
            installed = _dist_version(req.name)
        except PackageNotFoundError:
            installed = None
        if installed is not None:
            if not req.specifier:
                return True
            try:
                return req.specifier.contains(installed)
            except Exception:
                return True
        # 2) Import probe: frozen-bundled deps that lack ``.dist-info``.
        dist = req.name.lower().replace("_", "-")
        import_name = _IMPORT_NAME_OVERRIDES.get(
            dist,
            req.name.replace("-", "_"),
        )
        top = import_name.split(".")[0]
        try:
            return importlib.util.find_spec(top) is not None
        except (ImportError, ValueError):
            return False

    @staticmethod
    def _check_dependencies_satisfied(
        requirements_file: Path,
    ) -> List[str]:
        """Return requirement lines that are not importable / out of spec."""
        if not requirements_file.exists():
            return []

        missing: List[str] = []
        for line in requirements_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("-"):
                continue
            try:
                req = Requirement(line)
            except Exception:
                continue
            if not PluginLoader._is_requirement_satisfied(req):
                missing.append(line)

        return missing

    async def _ensure_dependencies_installed(
        self,
        source_path: Path,
        plugin_id: str,
    ) -> None:
        """Check and install missing dependencies for a plugin.

        Inspects ``requirements.txt`` in the plugin directory; if any
        packages are missing or version-incompatible, installs them via
        pip/uv before the plugin module is imported.

        Args:
            source_path: Plugin directory containing requirements.txt
            plugin_id: Plugin identifier (for log messages)
        """
        # Previously installed plugin deps live in a user-writable site dir;
        # ensure it is importable before checking and before plugin import.
        _ensure_plugin_site_on_path()

        requirements_file = source_path / "requirements.txt"
        missing_deps = self._check_dependencies_satisfied(requirements_file)
        if not missing_deps:
            return
        logger.info(
            "Plugin '%s' has %d unsatisfied dependency(ies): %s. "
            "Installing...",
            plugin_id,
            len(missing_deps),
            ", ".join(missing_deps),
        )
        await asyncio.to_thread(
            self._install_requirements,
            requirements_file,
            plugin_id,
        )

    async def load_plugin(
        self,
        manifest: PluginManifest,
        source_path: Path,
        config: Optional[Dict] = None,
    ) -> PluginRecord:
        """Load a single plugin.

        Args:
            manifest: Plugin manifest
            source_path: Path to plugin directory
            config: Optional plugin configuration

        Returns:
            PluginRecord instance

        Raises:
            FileNotFoundError: If entry point not found
            AttributeError: If plugin module doesn't export required objects
            Exception: If plugin registration fails
        """
        plugin_id = manifest.id

        if plugin_id in self._loaded_plugins:
            logger.warning(f"Plugin '{plugin_id}' already loaded")
            return self._loaded_plugins[plugin_id]

        # Ensure plugin dependencies are installed before loading
        await self._ensure_dependencies_installed(source_path, plugin_id)

        # Load backend module (if declared and exists)
        backend_entry = manifest.entry.backend
        frontend_entry = manifest.entry.frontend
        backend_entry_file = (
            source_path / backend_entry if backend_entry else None
        )
        frontend_entry_file = (
            source_path / frontend_entry if frontend_entry else None
        )
        plugin_def = None

        if backend_entry_file is None and frontend_entry_file is None:
            raise FileNotFoundError(
                f"Plugin '{plugin_id}' has no entry points declared "
                f"(entry.backend or entry.frontend)",
            )

        backend_exists = (
            backend_entry_file is not None and backend_entry_file.exists()
        )
        frontend_exists = (
            frontend_entry_file is not None and frontend_entry_file.exists()
        )

        if not backend_exists and not frontend_exists:
            raise FileNotFoundError(
                f"Plugin '{plugin_id}' entry point files not found: "
                + (f"{backend_entry_file}" if backend_entry_file else "")
                + (f", {frontend_entry_file}" if frontend_entry_file else ""),
            )

        if not backend_exists:
            # Frontend-only plugin — skip backend loading
            logger.info(
                f"Plugin '{plugin_id}' has no backend entry point "
                f"— loading as frontend-only plugin",
            )
        else:
            try:
                # Dynamic import of plugin module
                # Use unique module name to avoid conflicts
                module_name = f"plugin_{plugin_id.replace('-', '_')}"
                plugin_dir_str = str(source_path)
                # Nested-entry plugins (e.g. ``backend/main.py``) resolve
                # bare imports against the entry file's directory; it must
                # be searchable alongside the plugin root, and win over a
                # same-named module in the root.
                entry_dir_str = str(backend_entry_file.parent)
                search_paths = [entry_dir_str]
                if _norm_realpath(entry_dir_str) != _norm_realpath(
                    plugin_dir_str,
                ):
                    search_paths.append(plugin_dir_str)

                # submodule_search_locations enables relative imports
                # within plugin without polluting global sys.path
                spec = importlib.util.spec_from_file_location(
                    module_name,
                    backend_entry_file,
                    submodule_search_locations=search_paths,
                )
                if spec is None or spec.loader is None:
                    raise ImportError(
                        f"Failed to load module spec for {backend_entry_file}",
                    )

                module = importlib.util.module_from_spec(spec)

                # Redirect bare absolute imports (``import utils``) into
                # the plugin's private namespace so plugins cannot claim
                # each other's top-level module names (#6683).
                plugin_builtins = build_plugin_builtins(
                    module_name,
                    search_paths,
                    entry_file=backend_entry_file,
                )
                module.__dict__["__builtins__"] = plugin_builtins
                get_namespace_finder().register(module_name, plugin_builtins)

                sys.modules[module_name] = module

                # Set __package__ and __path__ to enable relative imports
                module.__package__ = module_name
                module.__path__ = search_paths

                spec.loader.exec_module(module)

                # Get plugin definition
                if not hasattr(module, "plugin"):
                    raise AttributeError(
                        "Plugin module must export 'plugin' object",
                    )

                plugin_def = module.plugin

                # Create plugin API instance with manifest
                manifest_dict = {
                    "id": manifest.id,
                    "name": manifest.name,
                    "version": manifest.version,
                    "description": manifest.description,
                    "author": manifest.author,
                    "dependencies": manifest.dependencies,
                    "min_version": manifest.min_version,
                    "meta": manifest.meta,
                }
                api = PluginApi(plugin_id, config or {}, manifest_dict)
                api.set_registry(self.registry)

                # Register plugin manifest to registry
                self.registry.register_plugin_manifest(
                    plugin_id,
                    manifest_dict,
                )

                # 时空可组合：manifest 注册视作一条可逆效应，register 失败即回滚。
                # 关键修正：使用 api.__spacetime__.ledger 作为权威本——插件在
                # register/load 期间经 api.__spacetime__.effect(...) 登记的效应
                # 都落在这一本上。loader 此前自造空 ledger 导致插件登记的
                # on_undo（如删技能目录、杀 uvx 进程）卸载时永远不触发。
                _ledger = api.__spacetime__.ledger
                _ledger.add(
                    "register_plugin_manifest",
                    on_undo=lambda pid=plugin_id: self.registry.unregister_plugin(
                        pid
                    ),
                )

                # Call plugin's register method (support both sync and async)
                if hasattr(plugin_def, "register"):
                    result = plugin_def.register(api)
                    if inspect.iscoroutine(result) or inspect.isawaitable(
                        result,
                    ):
                        await result
                else:
                    raise AttributeError(
                        "Plugin must implement 'register(api)' method",
                    )

                # 生命周期闭环：register 之后激活插件（spawn 进程、挂技能等
                # 真实副作用都在 load() 里）。此前 loader 主路径从不调 load，
                # 导致 qwen_mm 等插件的 uvx 进程/技能目录永远不初始化，卸载
                # 也无从清理。load 失败 → 异常外抛，外层 rollback 一并冲销。
                if hasattr(plugin_def, "load"):
                    load_result = plugin_def.load(api)
                    if inspect.iscoroutine(load_result) or inspect.isawaitable(
                        load_result,
                    ):
                        await load_result

                # 注册+加载成功 → 保留 ledger（含 load 期间登记的 uvx/技能等
                # 效应），供 unload 时逆序冲销。EffectLedger 无 commit 方法，
                # 加载成功即视作已生效，不做清空。

            except Exception as e:
                logger.error(
                    f"Failed to load plugin '{plugin_id}': {e}",
                    exc_info=True,
                )
                # 失败清理：先摘 sys.modules 前缀，再注销导入重定向，
                # 避免窗口期内并发惰性导入绕过命名空间。
                _fail_module_name = f"plugin_{plugin_id.replace('-', '_')}"
                _fail_prefix = _fail_module_name + "."
                for k in [
                    k
                    for k in sys.modules
                    if k == _fail_module_name
                    or k.startswith(_fail_prefix)
                ]:
                    sys.modules.pop(k, None)
                unregister_namespace(_fail_module_name)
                # 加载中途失败 → 无损回滚已登记的效应（如 register 残留的
                # unregister、load 半途 spawn 的进程），避免运行期器官悬空。
                try:
                    await api.__spacetime__.ledger.rollback()
                except Exception as rb_exc:  # noqa: BLE001
                    logger.error(
                        f"Rollback failed for '{plugin_id}': {rb_exc}",
                        exc_info=True,
                    )
                raise
            finally:
                # 插件加载后不再需要它插入的 sys.path 条目；清扫其源码树
                # 下的路径与裸名模块残留，防止污染后续插件的导入。
                strip_plugin_sys_path(source_path)
                sweep_bare_tree_modules(source_path)

        # Create plugin record
        record = PluginRecord(
            manifest=manifest,
            source_path=source_path,
            enabled=True,
            instance=plugin_def,
            ledger=api.__spacetime__.ledger,
        )

        self._loaded_plugins[plugin_id] = record
        logger.info(f"✓ Loaded plugin '{plugin_id}' successfully")

        return record

    async def load_all_plugins(
        self,
        configs: Optional[Dict[str, Dict]] = None,
    ) -> Dict[str, PluginRecord]:
        """Discover and load all plugins.

        Args:
            configs: Optional dictionary of plugin_id -> config

        Returns:
            Dictionary of plugin_id -> PluginRecord
        """
        discovered = self.discover_plugins()

        for manifest, plugin_dir in discovered:
            config = configs.get(manifest.id) if configs else None

            try:
                await self.load_plugin(manifest, plugin_dir, config)
            except Exception as e:
                logger.error(f"Failed to load plugin '{manifest.id}': {e}")

        return self._loaded_plugins

    @staticmethod
    def _find_uv() -> Optional[str]:
        """Return the path to the ``uv`` binary, or ``None`` if not found.

        Checks PATH first, then well-known install locations for both
        Unix (``~/.local/bin/uv``, ``~/.cargo/bin/uv``) and
        Windows (``%LOCALAPPDATA%\\Programs\\uv\\uv.exe``,
        ``%USERPROFILE%\\.cargo\\bin\\uv.exe``).
        """
        # shutil.which honours PATHEXT on Windows and handles .exe
        if found := shutil.which("uv"):
            return found

        home = Path.home()
        candidates = [
            home / ".local" / "bin" / "uv",  # Linux/macOS script install
            home / ".cargo" / "bin" / "uv",  # Linux/macOS cargo install
        ]
        # Windows-specific locations
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(
                Path(local_app_data) / "Programs" / "uv" / "uv.exe",
            )
        candidates.append(home / ".cargo" / "bin" / "uv.exe")

        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
        return None

    @staticmethod
    def _run_subprocess_with_streaming_log(
        cmd: list[str],
        *,
        timeout: int,
        plugin_id: str,
    ) -> subprocess.CompletedProcess:
        """Run *cmd*; stream stdout/stderr to debug logs in real time."""
        logger.debug(
            "Running install command for plugin '%s': %s",
            plugin_id,
            " ".join(cmd),
        )
        output_lines: List[str] = []
        with subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        ) as proc:

            def _read_output() -> None:
                assert proc.stdout is not None
                for line in proc.stdout:
                    stripped = line.rstrip("\n\r")
                    if stripped:
                        output_lines.append(stripped)
                        logger.debug("[%s] %s", plugin_id, stripped)

            reader = threading.Thread(target=_read_output, daemon=True)
            reader.start()
            try:
                returncode = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                reader.join(timeout=2)
                raise
            reader.join(timeout=2)

        combined = "\n".join(output_lines)
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=returncode,
            stdout=combined,
            stderr="",
        )

    def _install_requirements(
        self,
        requirements_file: Path,
        plugin_id: str,
    ) -> None:
        """Install Python dependencies for a plugin (blocking).

        Tries ``python -m pip`` first (conda / pip-installed envs).
        If pip is not available in the current interpreter — which is
        the case for uv-managed venvs created by the YanZhiTi script
        installer — falls back to ``uv pip install``.

        Intended to be called via ``asyncio.to_thread`` so that the
        package-manager call does not block the event loop.

        Args:
            requirements_file: Path to requirements.txt
            plugin_id: Plugin identifier (for log messages)

        Raises:
            RuntimeError: If all install attempts fail or time out
        """
        logger.info(
            f"Installing dependencies for plugin '{plugin_id}'...",
        )
        req = str(requirements_file)
        timeout = 300

        # In a frozen desktop build ``sys.executable`` is the backend binary,
        # not a Python interpreter; install via the bundled runtime instead.
        if _is_frozen():
            self._install_requirements_frozen(req, plugin_id, timeout)
            return

        # ── Attempt 1: python -m pip ──────────────────────────────────
        try:
            result = self._run_subprocess_with_streaming_log(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "--no-input",
                    "-r",
                    req,
                ],
                timeout=timeout,
                plugin_id=plugin_id,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Dependency installation timed out for '{plugin_id}' "
                f"(300 s limit exceeded)",
            ) from exc

        if result.returncode == 0:
            logger.info(
                f"Dependencies installed for plugin '{plugin_id}'"
                " (via pip)",
            )
            return

        # If pip itself is missing, try uv as a fallback.
        pip_missing = (
            "No module named pip" in result.stderr
            or "No module named pip" in result.stdout
        )
        if not pip_missing:
            raise RuntimeError(
                f"Dependency installation failed for '{plugin_id}': "
                f"{result.stderr}",
            )

        # ── Attempt 2: uv pip install ─────────────────────────────────
        uv = self._find_uv()
        if uv is None:
            raise RuntimeError(
                f"pip is not available in the current Python environment "
                f"and 'uv' was not found on PATH.  Install dependencies "
                f"manually: pip install -r {req}",
            )

        logger.info(
            f"pip not available; retrying with uv for plugin '{plugin_id}'",
        )
        try:
            uv_result = self._run_subprocess_with_streaming_log(
                [
                    uv,
                    "pip",
                    "install",
                    "--python",
                    sys.executable,
                    "-r",
                    req,
                ],
                timeout=timeout,
                plugin_id=plugin_id,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Dependency installation timed out for '{plugin_id}' "
                f"(300 s limit exceeded, via uv)",
            ) from exc

        if uv_result.returncode != 0:
            raise RuntimeError(
                f"Dependency installation failed for '{plugin_id}' "
                f"(via uv): {uv_result.stderr}",
            )
        logger.info(
            f"Dependencies installed for plugin '{plugin_id}' (via uv)",
        )

    def _install_requirements_frozen(
        self,
        req: str,
        plugin_id: str,
        timeout: int,
    ) -> None:
        """Install plugin deps in the frozen desktop build.

        Uses the bundled standalone CPython (same ``X.Y``/arch as the frozen
        runtime) to ``pip install --target`` into a user-writable, ABI-bucketed
        directory. Never runs ``sys.executable`` — that is the frozen backend
        binary, and invoking it re-launches the backend and crash-loops the
        desktop app (issue #5209).
        """
        python = _desktop_python()
        if python is None:
            raise RuntimeError(
                f"Cannot install dependencies for plugin '{plugin_id}': the "
                "bundled Python runtime is unavailable "
                "(YANZHITI_DESKTOP_PY_RUNTIME not set). Reinstall YanZhiTi "
                "Desktop, or install the plugin's dependencies manually.",
            )
        target = str(_plugin_site_dir())
        try:
            result = self._run_subprocess_with_streaming_log(
                [
                    python,
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "--no-input",
                    "--target",
                    target,
                    "-r",
                    req,
                ],
                timeout=timeout,
                plugin_id=plugin_id,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Dependency installation timed out for '{plugin_id}' "
                f"(300 s limit exceeded)",
            ) from exc

        if result.returncode != 0:
            raise RuntimeError(
                f"Dependency installation failed for '{plugin_id}': "
                f"{result.stdout}",
            )
        importlib.invalidate_caches()
        logger.info(
            "Dependencies installed for plugin '%s' into %s",
            plugin_id,
            target,
        )

    async def spacetime_precheck(self, source_path: Path) -> Dict[str, Any]:
        """协效应冲突预检：读取磁盘插件声明的器官，判断上线是否会碰撞。

        仅在加载前做只读检查，不改动任何运行期状态。供 AutoEvolver 在热进化
        前确认安全。
        """
        from .spacetime import get_resolver, parse_coeffects

        manifest_path = Path(source_path) / "plugin.json"
        if not manifest_path.exists():
            return {"safe_to_load": False, "conflicts": [], "reason": "no plugin.json"}
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            return {"safe_to_load": False, "conflicts": [], "reason": str(exc)}
        plugin_id = raw.get("id", Path(source_path).name)
        spec = parse_coeffects(raw.get("meta"))
        conflicts = await get_resolver().check_and_reserve(plugin_id, spec)
        return {
            "plugin_id": plugin_id,
            "provides": list(spec.provides),
            "requires": list(spec.requires),
            "conflicts": list(conflicts),
            "safe_to_load": not conflicts,
        }

    async def load_plugin_from_path(
        self,
        source_path: Path,
        config: Optional[Dict] = None,
        install_dir: Optional[Path] = None,
    ) -> PluginRecord:
        """Copy plugin files, install deps, and load plugin at runtime.

        The plugin directory is copied into ``install_dir`` (defaults
        to the first entry of ``self.plugin_dirs``) when it is not
        already located there.  Python dependencies listed in
        ``requirements.txt`` are installed before loading.

        Args:
            source_path: Directory that contains ``plugin.json``
            config: Optional plugin configuration dict
            install_dir: Target plugins directory.  Defaults to the
                first directory in ``self.plugin_dirs``.

        Returns:
            Loaded PluginRecord

        Raises:
            FileNotFoundError: If ``plugin.json`` not found
            ValueError: If the plugin is already loaded
            RuntimeError: If dependency installation fails
        """
        source_path = Path(source_path).resolve()
        manifest_path = source_path / "plugin.json"
        if not manifest_path.exists():
            raise FileNotFoundError(
                f"plugin.json not found in {source_path}",
            )

        manifest = self._load_manifest(manifest_path)
        plugin_id = manifest.id

        if plugin_id in self._loaded_plugins:
            raise ValueError(
                f"Plugin '{plugin_id}' is already loaded. "
                "Uninstall it first before reinstalling.",
            )

        # ---- 时空可组合：响应式协效应预检 ----
        # 插件声明它"长出"的器官（provides）。若与已加载插件冲突，直接拒绝，
        # 避免运行时互相踩掉器官（如两个插件都提供 tool:search_web）。
        from .spacetime import get_resolver, parse_coeffects

        resolver = get_resolver()
        co_spec = parse_coeffects(manifest.meta)
        conflicts = await resolver.check_and_reserve(plugin_id, co_spec)
        if conflicts:
            raise ValueError(
                f"Plugin '{plugin_id}' conflicts on organs: "
                f"{sorted(conflicts)}. Another plugin already provides them. "
                "Unload the conflicting plugin first.",
            )

        # 依赖预检：插件声明它"需要"的器官（requires）必须已由其它已加载
        # 插件提供，否则拒绝上线，避免半残状态（如 uvx 进程未起、基础模型
        # 未加载却强行激活）。此时 _providers 仅含已 commit 的其它插件，当前
        # 插件自身尚未登记，不会误报自身依赖缺失。
        missing = await resolver.check_requires(plugin_id, co_spec)
        if missing:
            raise ValueError(
                f"Plugin '{plugin_id}' requires organs not yet provided: "
                f"{sorted(missing)}. Load the dependency plugins first.",
            )

        # Determine target directory
        if install_dir is None:
            if not self.plugin_dirs:
                raise RuntimeError("No plugin directories configured")
            install_dir = self.plugin_dirs[0]
        install_dir = Path(install_dir).resolve()
        target_dir = (install_dir / plugin_id).resolve()

        # Guard against path-traversal in plugin_id (e.g. "../../etc")
        if not target_dir.is_relative_to(install_dir):
            raise ValueError(
                f"Plugin id '{plugin_id}' resolves outside the plugin "
                f"directory ({install_dir}). Refusing to install.",
            )

        # Copy files when source is not already the target
        if source_path != target_dir:
            if target_dir.exists():
                shutil.rmtree(target_dir)
            shutil.copytree(source_path, target_dir)
            logger.info(
                f"Copied plugin '{plugin_id}' to {target_dir}",
            )

        # Install Python dependencies (off the event loop).
        # Use the satisfaction-aware path: if every requirement is already
        # present (importable / in-spec) we skip installation entirely, so a
        # plugin that only needs a package already in the environment does
        # not trigger a (potentially failing) pip call. This also keeps the
        # loader working in network-restricted or PEP 668 environments.
        await self._ensure_dependencies_installed(target_dir, plugin_id)

        # Re-read manifest from the installed location so that
        # source_path in the record points to the correct directory
        installed_manifest = self._load_manifest(target_dir / "plugin.json")
        record = await self.load_plugin(installed_manifest, target_dir, config)

        # 加载成功 → 登记器官归属（响应式协效应承诺生效）。
        await resolver.commit(plugin_id, co_spec)
        return record

    async def unload_plugin(
        self,
        plugin_id: str,
        delete_files: bool = False,
    ) -> None:
        """Unload a plugin from memory and optionally remove its files.

        Executes any registered shutdown hooks, removes the plugin
        module from ``sys.modules``, cleans up the plugin registry, and
        removes the plugin's tools from ``yanzhiti.agents.tools``.

        Args:
            plugin_id: Plugin identifier to unload
            delete_files: When ``True``, delete the plugin directory
                from disk after unloading.

        Raises:
            KeyError: If the plugin is not currently loaded
        """
        record = self._loaded_plugins.get(plugin_id)
        if record is None:
            raise KeyError(
                f"Plugin '{plugin_id}' is not loaded",
            )

        # ---- 时空可组合：用插件加载时持有的权威账本做无损回滚 ----
        # 关键修正：此前 loader 自造一张空 ledger 并 rollback 空本子，插件在
        # register/load 期间经 api.__spacetime__ 登记的真实 on_undo（杀 uvx 进程、
        # 删技能目录）从不触发。现改用 loader.load_plugin 持有的 record.ledger。
        from .spacetime import get_resolver

        resolver = get_resolver()

        # 调插件的 unload()（级联失效：invalidate_downstream / drop_channels_of）。
        # 需重建一个同源 plugin_id 的 PluginApi（与 load 时同源即可）。
        try:
            if record.instance is not None and hasattr(record.instance, "unload"):
                from .api import PluginApi

                _api = PluginApi(plugin_id, {}, {})
                _api.set_registry(self.registry)
                _unload = record.instance.unload(_api)
                if inspect.iscoroutine(_unload) or inspect.isawaitable(_unload):
                    await _unload
        except Exception as exc:
            logger.error(
                f"Error in plugin.unload for '{plugin_id}': {exc}",
                exc_info=True,
            )

        # Execute shutdown hooks registered by this plugin
        shutdown_hooks = [
            h
            for h in self.registry.get_shutdown_hooks()
            if h.plugin_id == plugin_id
        ]
        for hook in shutdown_hooks:
            try:
                result = hook.callback()
                if inspect.iscoroutine(result) or inspect.isawaitable(
                    result,
                ):
                    await result
            except Exception as exc:
                logger.error(
                    f"Error in shutdown hook '{hook.hook_name}' "
                    f"for plugin '{plugin_id}': {exc}",
                )

        # Execute uninstall hooks (only run on explicit unload/remove)
        uninstall_hooks = [
            h
            for h in self.registry.get_uninstall_hooks()
            if h.plugin_id == plugin_id
        ]
        for hook in uninstall_hooks:
            try:
                result = hook.callback(
                    plugin_id=plugin_id,
                    delete_files=delete_files,
                )
                if inspect.iscoroutine(result) or inspect.isawaitable(
                    result,
                ):
                    await result
            except Exception as exc:
                logger.error(
                    f"Error in uninstall hook '{hook.hook_name}' "
                    f"for plugin '{plugin_id}': {exc}",
                    exc_info=True,
                )

        # Remove Python module and all sub-modules so the next import
        # gets a fresh copy (e.g. plugin_foo.utils must not be reused).
        module_name = f"plugin_{plugin_id.replace('-', '_')}"
        prefix = module_name + "."
        stale = [
            k for k in sys.modules if k == module_name or k.startswith(prefix)
        ]
        for k in stale:
            sys.modules.pop(k, None)

        # 注销导入重定向（在 sys.modules 清扫之后，避免窗口期绕过），
        # 并清扫插件源码树残留的裸名模块与 sys.path 条目。
        unregister_namespace(module_name)
        strip_plugin_sys_path(record.source_path)
        sweep_bare_tree_modules(record.source_path)

        # Clear all in-memory registry entries for this plugin
        self.registry.unregister_plugin(plugin_id)

        # Remove from the loaded-plugins dict
        del self._loaded_plugins[plugin_id]

        # Remove tools that this plugin registered in agents.tools
        self._cleanup_plugin_tools(plugin_id, record)

        # Optionally delete files from disk
        if delete_files:
            source_path = record.source_path
            if source_path.exists():
                shutil.rmtree(source_path)
                logger.info(
                    f"Deleted plugin files at {source_path}",
                )

        # 释放器官归属（响应式协效应）。
        await resolver.release(plugin_id)

        # 逆序冲销插件 register/load 期间登记的全部效应（杀 uvx 进程、删技能
        # 目录、unregister 等）。record.ledger 即加载时持有的权威本；若插件
        # 走旧路径无 ledger，则跳过（仅靠 shutdown hooks 兜底）。
        if record.ledger is not None:
            try:
                await record.ledger.rollback()
            except Exception as exc:
                logger.error(
                    f"Failed to rollback spacetime ledger for '{plugin_id}': {exc}",
                    exc_info=True,
                )
        logger.info(f"Unloaded plugin '{plugin_id}'")

    def _cleanup_plugin_tools(
        self,
        plugin_id: str,
        record: PluginRecord,
    ) -> None:
        """Remove plugin tools from ``yanzhiti.agents.tools``.

        Uses ``sys.modules`` directly to avoid the parent-package
        attribute cache that would bypass any test/runtime overrides.

        Args:
            plugin_id: Plugin identifier (for logging)
            record: PluginRecord whose tools should be removed
        """
        try:
            tools_module = sys.modules.get("yanzhiti.agents.tools")
            if tools_module is None:
                return

            meta: Dict = record.manifest.meta or {}
            tool_names: List[str] = []

            # Legacy single-tool format: meta.tool_name
            old_name = meta.get("tool_name")
            if old_name and isinstance(old_name, str):
                tool_names.append(old_name)

            # Multi-tool format: meta.tools[].name
            for tool in meta.get("tools", []):
                if isinstance(tool, dict) and tool.get("name"):
                    tool_names.append(tool["name"])

            for tool_name in tool_names:
                if hasattr(tools_module, tool_name):
                    delattr(tools_module, tool_name)
                if tool_name in tools_module.__all__:
                    tools_module.__all__.remove(tool_name)

            if tool_names:
                logger.info(
                    f"Removed tools {tool_names} from agents.tools "
                    f"for plugin '{plugin_id}'",
                )
        except Exception as exc:
            logger.warning(
                f"Failed to clean up tools for plugin '{plugin_id}': "
                f"{exc}",
            )

    def get_loaded_plugin(self, plugin_id: str) -> Optional[PluginRecord]:
        """Get loaded plugin record.

        Args:
            plugin_id: Plugin identifier

        Returns:
            PluginRecord or None if not found
        """
        return self._loaded_plugins.get(plugin_id)

    def get_all_loaded_plugins(self) -> Dict[str, PluginRecord]:
        """Get all loaded plugin records.

        Returns:
            Dictionary of plugin_id -> PluginRecord
        """
        return self._loaded_plugins.copy()
