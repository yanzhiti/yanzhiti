# -*- coding: utf-8 -*-
"""EntryGovernance 单元测试：身份映射 / 入口防护 / trace / 深链。"""
# pylint: disable=protected-access,redefined-outer-name
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from yanzhiti.app.channels.entry_governance import (
    ChannelGuard,
    EntryGovernance,
    IdentityMapper,
    append_deep_link,
    build_deep_link,
    get_web_base_url,
)


# =============================================================================
# IdentityMapper
# =============================================================================
class TestIdentityMapper:
    def test_map_resolve_roundtrip(self, tmp_path: Any) -> None:
        mapper = IdentityMapper(base_dir=tmp_path)
        assert mapper.resolve("wecom", "u1") is None
        mapper.map_user("wecom", "u1", "acct-a")
        assert mapper.resolve("wecom", "u1") == "acct-a"

    def test_reverse_lookup(self, tmp_path: Any) -> None:
        mapper = IdentityMapper(base_dir=tmp_path)
        mapper.map_user("wecom", "u1", "acct-a")
        mapper.map_user("feishu", "u2", "acct-a")
        users = mapper.users_of("acct-a")
        assert {u["channel"] for u in users} == {"wecom", "feishu"}
        assert mapper.users_of("acct-b") == []

    def test_unmap_via_empty_account(self, tmp_path: Any) -> None:
        mapper = IdentityMapper(base_dir=tmp_path)
        mapper.map_user("wecom", "u1", "acct-a")
        mapper.map_user("wecom", "u1", "")
        assert mapper.resolve("wecom", "u1") is None

    def test_persists_across_instances(self, tmp_path: Any) -> None:
        IdentityMapper(base_dir=tmp_path).map_user("qq", "u9", "acct-z")
        # 新实例（模拟进程重启）从磁盘读回
        assert IdentityMapper(base_dir=tmp_path).resolve("qq", "u9") == (
            "acct-z"
        )

    def test_corrupt_file_treated_as_empty(self, tmp_path: Any) -> None:
        target = tmp_path / "identity_map.json"
        target.write_text("not-json{", encoding="utf-8")
        mapper = IdentityMapper(base_dir=tmp_path)
        assert mapper.resolve("wecom", "u1") is None
        # 损坏后仍可正常写入
        mapper.map_user("wecom", "u1", "acct-a")
        assert mapper.resolve("wecom", "u1") == "acct-a"


# =============================================================================
# ChannelGuard
# =============================================================================
class TestChannelGuard:
    def test_duplicate_suppressed_within_ttl(self) -> None:
        guard = ChannelGuard(enabled=True, dedupe_ttl_s=60)
        first = guard.check("wecom", "u1", "你好")
        second = guard.check("wecom", "u1", "你好")
        assert first.allowed
        assert not second.allowed
        assert second.reason == "duplicate"

    def test_whitespace_normalized_for_dedupe(self) -> None:
        guard = ChannelGuard(enabled=True, dedupe_ttl_s=60)
        assert guard.check("wecom", "u1", "跑  一遍  测试").allowed
        verdict = guard.check("wecom", "u1", "跑 一遍 测试")
        assert not verdict.allowed and verdict.reason == "duplicate"

    def test_different_text_allowed(self) -> None:
        guard = ChannelGuard(enabled=True, dedupe_ttl_s=60)
        assert guard.check("wecom", "u1", "消息A").allowed
        assert guard.check("wecom", "u1", "消息B").allowed

    def test_user_rate_limited(self) -> None:
        guard = ChannelGuard(enabled=True, user_max_msgs=2)
        assert guard.check("wecom", "u1", "a").allowed
        assert guard.check("wecom", "u1", "b").allowed
        verdict = guard.check("wecom", "u1", "c")
        assert not verdict.allowed and verdict.reason == "user_rate_limited"

    def test_channel_rate_limited_across_users(self) -> None:
        guard = ChannelGuard(enabled=True, user_max_msgs=99, channel_max_msgs=2)
        assert guard.check("wecom", "u1", "a").allowed
        assert guard.check("wecom", "u2", "b").allowed
        verdict = guard.check("wecom", "u3", "c")
        assert not verdict.allowed
        assert verdict.reason == "channel_rate_limited"

    def test_channels_independent(self) -> None:
        guard = ChannelGuard(enabled=True)
        assert guard.check("wecom", "u1", "hi").allowed
        assert guard.check("feishu", "u1", "hi").allowed

    def test_disabled_allows_everything(self) -> None:
        guard = ChannelGuard(enabled=False)
        for i in range(100):
            assert guard.check("wecom", "u1", f"m{i}").allowed

    def test_reset_clears_state(self) -> None:
        guard = ChannelGuard(enabled=True, user_max_msgs=1)
        assert guard.check("wecom", "u1", "a").allowed
        assert not guard.check("wecom", "u1", "b").allowed
        guard.reset()
        assert guard.check("wecom", "u1", "b").allowed


# =============================================================================
# 深链
# =============================================================================
class TestDeepLink:
    def test_no_base_url_returns_empty(self, monkeypatch: Any) -> None:
        monkeypatch.delenv("YANZHITI_WEB_BASE_URL", raising=False)
        assert build_deep_link(chat_id="c-1") == ""

    def test_no_chat_id_returns_empty(self, monkeypatch: Any) -> None:
        monkeypatch.setenv("YANZHITI_WEB_BASE_URL", "http://127.0.0.1:8555")
        assert build_deep_link(chat_id="") == ""
        assert build_deep_link() == ""

    def test_link_format_matches_frontend_route(
        self,
        monkeypatch: Any,
    ) -> None:
        # 前端路由为 /chat/{chat_id}，与侧边栏 navigate 一致
        monkeypatch.setenv("YANZHITI_WEB_BASE_URL", "http://127.0.0.1:8555/")
        link = build_deep_link(chat_id="abc-123")
        assert link == "http://127.0.0.1:8555/chat/abc-123"
        assert get_web_base_url() == "http://127.0.0.1:8555"

    def test_append_deep_link(self) -> None:
        text = append_deep_link("答案正文", "http://x/chat/1")
        assert text.startswith("答案正文")
        assert "http://x/chat/1" in text

    def test_append_without_link_noop(self) -> None:
        assert append_deep_link("正文", "") == "正文"


# =============================================================================
# EntryGovernance 门面
# =============================================================================
class TestEntryGovernance:
    def _gov(self, tmp_path: Any) -> EntryGovernance:
        return EntryGovernance(
            identity=IdentityMapper(base_dir=tmp_path),
            guard=ChannelGuard(enabled=True),
        )

    def test_extract_channel_user_dict_keys(self) -> None:
        assert EntryGovernance.extract_channel_user({"user_id": "u"}) == "u"
        assert (
            EntryGovernance.extract_channel_user({"sender_id": "s"}) == "s"
        )
        assert EntryGovernance.extract_channel_user({"other": 1}) == ""

    def test_extract_channel_user_object_attr(self) -> None:
        req = SimpleNamespace(user_id="obj-user")
        assert EntryGovernance.extract_channel_user(req) == "obj-user"

    def test_guard_uses_extracted_user(self, tmp_path: Any) -> None:
        gov = self._gov(tmp_path)
        payload = {"user_id": "u1"}
        assert gov.guard_channel_message("wecom", payload, "hi").allowed
        verdict = gov.guard_channel_message("wecom", payload, "hi")
        assert verdict.reason == "duplicate"

    async def test_trace_roundtrip(self, tmp_path: Any, monkeypatch: Any) -> None:
        from yanzhiti.app import inbox_trace_store

        monkeypatch.setattr(inbox_trace_store, "_TRACE_DIR", tmp_path)
        gov = self._gov(tmp_path)
        run_id = await gov.begin_message_trace(
            "wecom",
            "wecom:u1",
            "u1",
            preview="群里的问题",
        )
        assert run_id
        trace = await inbox_trace_store.get_trace(run_id)
        assert trace["meta"]["channel"] == "wecom"
        assert trace["status"] == "running"
        await gov.finalize_message_trace(run_id, status="completed")
        trace = await inbox_trace_store.get_trace(run_id)
        assert trace["status"] == "completed"

    async def test_finalize_none_is_noop(self, tmp_path: Any) -> None:
        gov = self._gov(tmp_path)
        await gov.finalize_message_trace(None)  # 不应抛出

    def test_annotate_request(self, tmp_path: Any) -> None:
        from yanzhiti.app.channels.entry_governance import get_identity_mapper

        gov = self._gov(tmp_path)
        get_identity_mapper(tmp_path).map_user("wecom", "u1", "acct-a")
        req = SimpleNamespace(metadata={"existing": 1})
        gov.annotate_request(req, "trace-1", "wecom", "u1",
                             workspace_dir=tmp_path)
        assert req.metadata["trace_id"] == "trace-1"
        assert req.metadata["web_account"] == "acct-a"
        assert req.metadata["existing"] == 1

    def test_annotate_request_no_metadata_attr(self, tmp_path: Any) -> None:
        gov = self._gov(tmp_path)
        req = SimpleNamespace()
        gov.annotate_request(req, "trace-2", "wecom", "unknown-user",
                             workspace_dir=tmp_path)
        assert req.metadata.get("trace_id") == "trace-2"
        assert "web_account" not in req.metadata

    def test_augment_send_meta_uses_chat_id(
        self,
        tmp_path: Any,
        monkeypatch: Any,
    ) -> None:
        monkeypatch.setenv("YANZHITI_WEB_BASE_URL", "http://127.0.0.1:8555")
        gov = self._gov(tmp_path)
        req = SimpleNamespace(session_id="wecom:u1", chat_id="chat-uuid-9")
        meta = gov.augment_send_meta(req, {"session_webhook": "http://wh"})
        assert meta["deep_link"] == "http://127.0.0.1:8555/chat/chat-uuid-9"
        assert meta["session_webhook"] == "http://wh"

    def test_augment_send_meta_no_chat_id(
        self,
        tmp_path: Any,
        monkeypatch: Any,
    ) -> None:
        monkeypatch.setenv("YANZHITI_WEB_BASE_URL", "http://127.0.0.1:8555")
        gov = self._gov(tmp_path)
        req = SimpleNamespace(session_id="wecom:u1")
        meta = gov.augment_send_meta(req, {})
        assert "deep_link" not in meta

    def test_augment_send_meta_without_env(
        self,
        tmp_path: Any,
        monkeypatch: Any,
    ) -> None:
        monkeypatch.delenv("YANZHITI_WEB_BASE_URL", raising=False)
        gov = self._gov(tmp_path)
        meta = gov.augment_send_meta(
            SimpleNamespace(session_id="s", chat_id="c"),
            {},
        )
        assert "deep_link" not in meta

    def test_augment_send_meta_none_meta(self, tmp_path: Any) -> None:
        gov = self._gov(tmp_path)
        assert gov.augment_send_meta(SimpleNamespace(session_id=""), None) == {}


# =============================================================================
# workspace 级 IdentityMapper 缓存
# =============================================================================
class TestIdentityMapperCache:
    def test_same_dir_same_instance(self, tmp_path: Any) -> None:
        from yanzhiti.app.channels.entry_governance import get_identity_mapper

        a = get_identity_mapper(tmp_path)
        b = get_identity_mapper(str(tmp_path))
        assert a is b

    def test_different_dir_different_instance(self, tmp_path: Any) -> None:
        from yanzhiti.app.channels.entry_governance import get_identity_mapper

        a = get_identity_mapper(tmp_path / "ws1")
        b = get_identity_mapper(tmp_path / "ws2")
        assert a is not b

    def test_workspace_scoped_isolation(self, tmp_path: Any) -> None:
        from yanzhiti.app.channels.entry_governance import get_identity_mapper

        ws1 = get_identity_mapper(tmp_path / "ws1")
        ws2 = get_identity_mapper(tmp_path / "ws2")
        ws1.map_user("wecom", "u1", "acct-1")
        assert ws1.resolve("wecom", "u1") == "acct-1"
        assert ws2.resolve("wecom", "u1") is None

    def test_governance_uses_workspace_mapper(self, tmp_path: Any) -> None:
        from yanzhiti.app.channels.entry_governance import (
            ChannelGuard,
            EntryGovernance,
            IdentityMapper,
            get_identity_mapper,
        )

        gov = EntryGovernance(
            identity=IdentityMapper(base_dir=tmp_path / "default"),
            guard=ChannelGuard(enabled=True),
        )
        ws_dir = tmp_path / "ws-real"
        get_identity_mapper(ws_dir).map_user("wecom", "u1", "acct-ws")
        req = SimpleNamespace(metadata={})
        gov.annotate_request(req, "t", "wecom", "u1", workspace_dir=ws_dir)
        assert req.metadata["web_account"] == "acct-ws"
