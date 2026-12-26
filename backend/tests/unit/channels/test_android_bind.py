# -*- coding: utf-8 -*-
"""Unit tests for Android QR-code bind handler and listener."""
# pylint: disable=redefined-outer-name,protected-access
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from yanzhiti.app.channels.qrcode_auth_handler import (
    AndroidQRCodeAuthHandler,
    QRCODE_AUTH_HANDLERS,
    _ANDROID_BIND_TOKENS,
    confirm_android_bind,
)


def _make_agent_with_mqtt(host="broker.example.com", port=1883, tls=False):
    mqtt_cfg = MagicMock()
    mqtt_cfg.host = host
    mqtt_cfg.port = port
    mqtt_cfg.tls_enabled = tls
    mqtt_cfg.username = "u"
    mqtt_cfg.password = "p"
    channels = MagicMock()
    channels.mqtt = mqtt_cfg
    agent = MagicMock()
    agent.config.channels = channels
    return agent


@pytest.fixture
def android_handler():
    return AndroidQRCodeAuthHandler()


@pytest.fixture
def mock_request(monkeypatch):
    """Request whose agent config exposes a working MQTT channel."""
    agent = _make_agent_with_mqtt()
    import yanzhiti.app.agent_context as agent_ctx

    async def _fake(req):
        return agent

    monkeypatch.setattr(agent_ctx, "get_agent_for_request", _fake)
    return MagicMock()


@pytest.fixture
def mock_request_no_broker(monkeypatch):
    agent = _make_agent_with_mqtt(host="")
    import yanzhiti.app.agent_context as agent_ctx

    async def _fake(req):
        return agent

    monkeypatch.setattr(agent_ctx, "get_agent_for_request", _fake)
    return MagicMock()


class TestAndroidQRCodeAuthHandler:
    async def test_fetch_qrcode_encodes_mqtt_params(self, android_handler, mock_request):
        result = await android_handler.fetch_qrcode(mock_request)
        assert result.poll_token
        assert result.scan_url.startswith("android://bind?")
        # token present in both scan_url and poll_token
        assert f"t={result.poll_token}" in result.scan_url
        assert "host=broker.example.com" in result.scan_url
        assert "port=1883" in result.scan_url

    async def test_fetch_qrcode_no_broker_raises(self, android_handler, mock_request_no_broker):
        from fastapi import HTTPException

        with pytest.raises(HTTPException):
            await android_handler.fetch_qrcode(mock_request_no_broker)

    async def test_poll_status_lifecycle(self, android_handler, mock_request):
        fetch = await android_handler.fetch_qrcode(mock_request)
        token = fetch.poll_token

        # waiting before confirm
        waiting = await android_handler.poll_status(token, mock_request)
        assert waiting.status == "waiting"

        # confirm out-of-band
        assert confirm_android_bind(token, "device-abc") is True

        confirmed = await android_handler.poll_status(token, mock_request)
        assert confirmed.status == "confirmed"
        assert confirmed.credentials["device_id"] == "device-abc"

    async def test_poll_status_unknown_token_expired(self, android_handler, mock_request):
        res = await android_handler.poll_status("nope", mock_request)
        assert res.status == "expired"

    async def test_confirm_invalid_token_returns_false(self):
        assert confirm_android_bind("not-a-token", "d1") is False


class TestAndroidRegistry:
    def test_android_registered(self):
        assert "android" in QRCODE_AUTH_HANDLERS
        assert isinstance(QRCODE_AUTH_HANDLERS["android"], AndroidQRCodeAuthHandler)


class TestAndroidBindListener:
    def test_persist_bind_one_to_one_kicks_old(self):
        from yanzhiti.app.channels.android_bind_listener import AndroidBindListener

        # Build a minimal listener with a fake MQTT client.
        listener = AndroidBindListener.__new__(AndroidBindListener)
        listener._client = MagicMock()
        listener._mqtt_cfg = MagicMock()

        # Existing config with a bound old device.
        old_device = "old-device"
        old_token = "old-token"
        android_cfg = MagicMock()
        android_cfg.device_id = old_device
        android_cfg.bound_token = old_token
        channels = MagicMock()
        channels.android = android_cfg
        config = MagicMock()
        config.channels = channels

        with patch(
            "yanzhiti.app.channels.android_bind_listener.load_config",
            return_value=config,
        ), patch(
            "yanzhiti.app.channels.android_bind_listener.save_config",
        ) as save_mock:
            listener._persist_bind("new-token", "new-device")

        # New device persisted.
        assert android_cfg.device_id == "new-device"
        assert android_cfg.bound_token == "new-token"
        assert android_cfg.enabled is True
        # Old device kicked via its down topic.
        kicked_topic = listener._client.publish.call_args[0][0]
        assert kicked_topic.endswith("/old-token/down")
        save_mock.assert_called_once_with(config)

    def test_on_message_confirms_and_persists(self):
        from yanzhiti.app.channels.android_bind_listener import AndroidBindListener

        listener = AndroidBindListener.__new__(AndroidBindListener)
        listener._client = None
        listener._mqtt_cfg = MagicMock()

        captured = {}

        def fake_persist(token, device_id):
            captured["token"] = token
            captured["device"] = device_id

        listener._persist_bind = fake_persist

        # Pre-register the token as a pending bind (as fetch_qrcode would).
        _ANDROID_BIND_TOKENS["TOKEN123"] = {
            "created": __import__("time").time(),
            "confirmed": False,
            "device_id": None,
        }

        msg = MagicMock()
        msg.topic = "yanzhiti/android/TOKEN123/bind"
        msg.payload = json.dumps(
            {"type": "confirm", "device_id": "dev-1"}
        ).encode("utf-8")

        listener._on_message(None, None, msg)
        assert captured["token"] == "TOKEN123"
        assert captured["device"] == "dev-1"
