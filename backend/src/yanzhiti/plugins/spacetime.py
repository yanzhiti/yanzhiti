"""时空可组合性（Spatiotemporal Composability）插件层。

这是为"会自我进化的 AI Agent"专门补的机制。当前插件体系支持热加载/卸载，
但卸载时只执行插件自己的 shutdown 钩子，并不记录或回滚它在运行期造成的
"效应"（注册表写入、tools.__all__ 追加、配置落盘、HTTP 路由挂载、技能目录
复制……）。没有可逆效应 + 响应式协效应，"自进化 Agent"连安全地换零件都做不到。

本模块提供两个核心机制：

1. **可逆效应（Reversible Effects）** —— 任何对运行期状态的改动都登记为一条
   ``Effect``，携带 ``on_undo`` 回滚函数。卸载或加载失败时可按"后进先出"逆序
   无损回滚，实现"一键回滚失败升级"。

2. **响应式协效应（Reactive Co-effects）** —— 插件声明它对运行期资源的依赖
   （``provides`` / ``requires``）。系统据此做冲突预检与依赖解析，保证热替换时
   不会踩掉别的插件正在使用的器官。

设计原则：零侵入。已有插件无需改动即可被本层包裹；新插件可通过
``PluginApi.__spacetime__.effect(on_undo=...)`` 主动登记可逆效应。
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional, Sequence

logger = __import__("logging").getLogger("yanzhiti.plugins.spacetime")


# ---------------------------------------------------------------------------
# 1. 可逆效应
# ---------------------------------------------------------------------------

EffectFn = Callable[[], Awaitable[None] | None]


@dataclass
class Effect:
    """一条可逆效应：对运行期状态的一次改动 + 它的回滚方式。

    ``label`` 用于诊断日志；``on_undo`` 是在撤销时必须执行的逻辑（如从注册表
    删除条目、删除落盘文件）。``seq`` 为提交序号，回滚时逆序执行。
    """

    label: str
    on_undo: EffectFn
    seq: int = 0
    meta: dict = field(default_factory=dict)


class EffectLedger:
    """效应账本：记录某次事务（一次插件加载/卸载）产生的所有效应。"""

    def __init__(self, owner: str) -> None:
        self.owner = owner
        self._effects: "OrderedDict[int, Effect]" = OrderedDict()
        self._counter = 0
        self._lock = asyncio.Lock()

    def add(self, label: str, on_undo: EffectFn, meta: dict | None = None) -> Effect:
        effect = Effect(label=label, on_undo=on_undo, seq=self._counter, meta=meta or {})
        self._counter += 1
        self._effects[effect.seq] = effect
        logger.info(
            "[Spacetime] register effect owner=%s seq=%d label=%s",
            self.owner,
            effect.seq,
            label,
        )
        return effect

    def __len__(self) -> int:
        return len(self._effects)

    async def rollback(self) -> None:
        """按后进先出逆序回滚所有效应，保证"无损"。"""
        if not self._effects:
            return
        logger.warning(
            "[Spacetime] rollback owner=%s effects=%d", self.owner, len(self._effects)
        )
        # 逆序
        for effect in reversed(list(self._effects.values())):
            try:
                result = effect.on_undo()
                if asyncio.iscoroutine(result):
                    await result
                logger.info(
                    "[Spacetime] rolled back seq=%d label=%s", effect.seq, effect.label
                )
            except Exception as exc:  # 单条失败不能阻断其余回滚
                logger.error(
                    "[Spacetime] undo failed seq=%d label=%s: %s",
                    effect.seq,
                    effect.label,
                    exc,
                )
        self._effects.clear()


# ---------------------------------------------------------------------------
# 2. 响应式协效应（依赖/冲突声明）
# ---------------------------------------------------------------------------

@dataclass
class CoEffectSpec:
    """插件对运行期资源的协效应声明。

    ``provides``：本插件"长出"的器官（如 ``tool:search_web`` / ``model:gpt5``）。
    ``requires``：本插件"依赖"的器官（缺失则加载失败，避免半残状态）。
    """

    provides: Sequence[str] = ()
    requires: Sequence[str] = ()


class SpacetimeResolver:
    """全局协效应解析器：维护"运行时器官 → 提供它的插件"映射，做冲突预检。

    扩展点 ``effect_channels``：除静态的 ``provides``/``requires`` 器官依赖外，
    还支持**数据流级的效应链**——某器官产出的结果会被另一器官消费（如
    ``video-edit`` 渲染产物喂给 ``edu-agent`` 做教学切片）。当上游器官被卸载/
    失效时，下游消费方应收到级联失效通知，避免悬空引用。
    """

    def __init__(self) -> None:
        # organ -> set(plugin_id)
        self._providers: dict[str, set[str]] = {}
        # 效应链：src_organ -> set(dst_organ)（上游产出被下游消费）
        self._channels: dict[str, set[str]] = {}
        self._lock = asyncio.Lock()

    async def check_and_reserve(
        self, plugin_id: str, spec: CoEffectSpec
    ) -> Sequence[str]:
        """预检协效应。返回冲突器官列表（非空即应中止加载）。"""
        async with self._lock:
            conflicts: list[str] = []
            for organ in spec.provides:
                existing = self._providers.get(organ, set())
                # 同插件重复提供不算冲突；其它插件已提供则冲突
                others = existing - {plugin_id}
                if others:
                    conflicts.append(organ)
            return conflicts

    async def check_requires(
        self, plugin_id: str, spec: CoEffectSpec
    ) -> Sequence[str]:
        """预检依赖器官是否已被其它已加载插件提供。返回缺失器官列表（非空即
        应拒绝加载，避免"半残状态"上线）。

        时序陷阱：本方法在 ``load_plugin_from_path`` 中于 install 之前调用，
        此时 ``_providers`` 仅含**已 commit 的其他插件**。当前插件自身尚未
        commit，不会出现在 ``_providers`` 中，故不会误报自身依赖缺失。若某
        依赖器官恰由当前插件自己 ``provides``，那属于自包含（provides==requires），
        应由调用方在误报时豁免——此处只查"是否已被某个*其它*插件提供"。
        """
        async with self._lock:
            missing: list[str] = []
            for organ in spec.requires:
                owners = self._providers.get(organ, set())
                # 仅当没有任何*其它*插件提供该器官时才算缺失
                others = owners - {plugin_id}
                if not others:
                    missing.append(organ)
            return missing

    async def commit(self, plugin_id: str, spec: CoEffectSpec) -> None:
        """加载成功后登记器官归属。"""
        async with self._lock:
            for organ in spec.provides:
                self._providers.setdefault(organ, set()).add(plugin_id)
            logger.info(
                "[Spacetime] co-effect committed plugin=%s provides=%s requires=%s",
                plugin_id,
                list(spec.provides),
                list(spec.requires),
            )

    async def release(self, plugin_id: str) -> None:
        """卸载时释放器官归属。"""
        async with self._lock:
            for organ, owners in list(self._providers.items()):
                owners.discard(plugin_id)
                if not owners:
                    del self._providers[organ]

    def snapshot(self) -> dict[str, list[str]]:
        """当前器官分布快照（用于诊断 / 前端展示）。"""
        return {k: sorted(v) for k, v in self._providers.items() if v}

    # -- 效应链（数据流级协效应）------------------------------------------

    async def declare_channel(self, src_organ: str, dst_organ: str) -> None:
        """声明一条效应链：``src_organ`` 的产出会被 ``dst_organ`` 消费。

        例：``video-edit`` 渲染的产物被 ``edu-agent`` 切片消费::

            await resolver.declare_channel(
                "tool:qwenmm.render_video", "skill:edu_agent.cut")

        声明本身不强制依赖存在（允许时间上错开的异步组合），仅用于卸载时的
        级联失效通知。重复声明幂等。
        """
        async with self._lock:
            self._channels.setdefault(src_organ, set()).add(dst_organ)
            logger.info(
                "[Spacetime] effect channel declared src=%s dst=%s",
                src_organ,
                dst_organ,
            )

    async def invalidate_downstream(self, src_organ: str) -> list[str]:
        """上游 ``src_organ`` 即将失效时，返回应被级联失效的下游器官列表。

        返回所有直接或间接消费 ``src_organ`` 的下游器官（广度优先展开），供
        调用方决定暂停/重建对应插件。
        """
        async with self._lock:
            visited: list[str] = []
            frontier = list(self._channels.get(src_organ, set()))
            seen: set[str] = set(frontier)
            while frontier:
                cur = frontier.pop(0)
                visited.append(cur)
                for nxt in self._channels.get(cur, set()):
                    if nxt not in seen:
                        seen.add(nxt)
                        frontier.append(nxt)
            return visited

    async def drop_channels_of(self, plugin_id: str, organs: Sequence[str]) -> None:
        """插件卸载时，清理它声明/提供的器官相关的效应链边。

        ``organs`` 为该插件 ``provides`` 的器官集合；与这些器官相关的出边
        （src 或 dst 命中）一并移除，避免残留悬空边。
        """
        async with self._lock:
            organ_set = set(organs)
            for src in list(self._channels.keys()):
                if src in organ_set:
                    del self._channels[src]
                    continue
                self._channels[src] = {
                    d for d in self._channels[src] if d not in organ_set
                }


# ---------------------------------------------------------------------------
# 3. 事务上下文：把可逆效应 + 协效应绑到一次插件操作上
# ---------------------------------------------------------------------------

class SpacetimeContext:
    """在一次插件加载/卸载事务内可用的能力，注入到 ``PluginApi.__spacetime__``。"""

    def __init__(
        self, owner: str, ledger: EffectLedger, resolver: SpacetimeResolver
    ) -> None:
        self.owner = owner
        self._ledger = ledger
        self._resolver = resolver

    def effect(self, label: str, on_undo: EffectFn, meta: dict | None = None) -> Effect:
        """插件主动登记一条可逆效应。

        例::

            api.__spacetime__.effect(
                "mount_http_route",
                on_undo=lambda: app.routes.remove(route),
            )
        """
        return self._ledger.add(label, on_undo, meta)

    async def reserve(self, spec: CoEffectSpec) -> Sequence[str]:
        return await self._resolver.check_and_reserve(self.owner, spec)

    async def commit_coeffects(self, spec: CoEffectSpec) -> None:
        await self._resolver.commit(self.owner, spec)

    @property
    def ledger(self) -> EffectLedger:
        return self._ledger


# 全局解析器（单例）。进程级器官归属表。
_RESOLVER = SpacetimeResolver()


def get_resolver() -> SpacetimeResolver:
    return _RESOLVER


def new_ledger(owner: str) -> EffectLedger:
    return EffectLedger(owner)


def new_context(owner: str) -> SpacetimeContext:
    return SpacetimeContext(owner, new_ledger(owner), _RESOLVER)


def parse_coeffects(manifest_meta: Optional[dict]) -> CoEffectSpec:
    """从 plugin.json 的 ``meta.spacetime`` 解析协效应声明。

    例::

        "meta": {
          "spacetime": {
            "provides": ["tool:search_web", "model:gpt5"],
            "requires": ["model:base"]
          }
        }
    """
    if not manifest_meta:
        return CoEffectSpec()
    st = manifest_meta.get("spacetime") or {}
    if not isinstance(st, dict):
        return CoEffectSpec()
    return CoEffectSpec(
        provides=tuple(st.get("provides") or ()),
        requires=tuple(st.get("requires") or ()),
    )
