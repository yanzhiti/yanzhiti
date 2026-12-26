# -*- coding: utf-8 -*-
"""Android direct-connect bind listener.

Listens on the MQTT broker for bind-confirm messages published by the Android
APP after it scans the QR code. On confirm it marks the bind token as confirmed
(see :func:`confirm_android_bind` in ``qrcode_auth_handler``) and persists the
bound ``device_id`` into the agent's ``AndroidConfig`` (one-to-one: a newly
bound device kicks the previously bound one).

This is intentionally a *separate* lightweight client so it does not interfere
with the main :class:`MQTTChannel` message flow.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Optional

import paho.mqtt.client as mqtt

from ...config.utils import load_config, save_config
from .qrcode_auth_handler import (
    ANDROID_TOPIC_PREFIX,
    android_down_topic,
    confirm_android_bind,
)

logger = logging.getLogger(__name__)

_BIND_WILDCARD_TOPIC = f"{ANDROID_TOPIC_PREFIX}/+/bind"


class AndroidBindListener:
    """Background MQTT listener that confirms Android QR-code binds."""

    def __init__(self, mqtt_cfg) -> None:
        self._mqtt_cfg = mqtt_cfg
        self._client: Optional[mqtt.Client] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Connect to the broker and start the listener loop in a thread."""
        if not self._mqtt_cfg.host:
            logger.info("android bind listener: MQTT host not set, skip")
            return
        try:
            self._client = self._build_client()
        except Exception:
            logger.error("android bind listener: failed to build client", exc_info=True)
            return

        self._thread = threading.Thread(
            target=self._loop, name="android-bind-listener", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._client is not None:
            try:
                self._client.disconnect()
            except Exception:
                pass

    # -- internals ----------------------------------------------------------

    def _build_client(self) -> mqtt.Client:
        cfg = self._mqtt_cfg
        transport = cfg.transport or ("websockets" if cfg.tls_enabled else "tcp")
        client = mqtt.Client(
            client_id="yanzhiti-android-bind-listener",
            clean_session=cfg.clean_session,
            transport=transport,
        )
        if cfg.username:
            client.username_pw_set(cfg.username, cfg.password or "")
        if cfg.tls_enabled:
            client.tls_set(
                ca_certs=cfg.tls_ca_certs,
                certfile=cfg.tls_certfile,
                keyfile=cfg.tls_keyfile,
            )
        client.on_connect = self._on_connect
        client.on_message = self._on_message
        client.on_disconnect = self._on_disconnect
        return client

    def _loop(self) -> None:
        assert self._client is not None
        host = self._mqtt_cfg.host
        port = self._mqtt_cfg.port or (8883 if self._mqtt_cfg.tls_enabled else 1883)
        try:
            self._client.connect(host, port, keepalive=60)
            self._client.loop_forever(retry_first_connection=True)
        except Exception:
            logger.error("android bind listener: loop error", exc_info=True)

    def _on_connect(self, client, userdata, flags, rc, *args) -> None:
        if rc == 0:
            client.subscribe(_BIND_WILDCARD_TOPIC, qos=1)
            logger.info("android bind listener: connected, subscribed %s", _BIND_WILDCARD_TOPIC)
        else:
            logger.warning("android bind listener: connect failed rc=%s", rc)

    def _on_disconnect(self, client, userdata, rc, *args) -> None:
        if not self._stop.is_set():
            logger.warning("android bind listener: disconnected rc=%s", rc)

    def _on_message(self, client, userdata, msg) -> None:
        try:
            # topic: yanzhiti/android/<token>/bind
            parts = msg.topic.split("/")
            if len(parts) < 4:
                return
            token = parts[2]

            payload = json.loads(msg.payload.decode("utf-8", "replace"))
            if payload.get("type") != "confirm":
                return
            device_id = payload.get("device_id") or ""
            if not device_id:
                logger.warning("android bind: confirm without device_id, ignored")
                return

            if not confirm_android_bind(token, device_id):
                logger.info("android bind: token %s invalid/expired", token)
                return

            logger.info("android bind: confirmed token=%s device=%s", token, device_id)
            self._persist_bind(token, device_id)
        except Exception:
            logger.error("android bind listener: message handling error", exc_info=True)

    # -- persistence (one-to-one) ------------------------------------------

    def _persist_bind(self, token: str, device_id: str) -> None:
        """Persist the bound device into AndroidConfig; kick the old device."""
        try:
            config = load_config()
            channels = config.channels
            if channels is None:
                from ...config import ChannelConfig

                channels = ChannelConfig()
                config.channels = channels

            android_cfg = channels.android
            old_device = android_cfg.device_id
            old_token = android_cfg.bound_token

            # One-to-one: kick the previously bound device.
            if old_device and old_device != device_id and old_token:
                self._kick_old_device(old_token)

            android_cfg.device_id = device_id
            android_cfg.bound_token = token
            android_cfg.enabled = True

            save_config(config)
            logger.info(
                "android bind: persisted device=%s (replaced old=%s)",
                device_id,
                old_device,
            )
        except Exception:
            logger.error("android bind: failed to persist config", exc_info=True)

    def _kick_old_device(self, old_token: str) -> None:
        if self._client is None:
            return
        try:
            topic = android_down_topic(old_token)
            self._client.publish(
                topic,
                json.dumps({"type": "kick", "reason": "new_device_bound"}).encode("utf-8"),
                qos=1,
            )
            logger.info("android bind: kicked old device via %s", topic)
        except Exception:
            logger.warning("android bind: failed to kick old device", exc_info=True)
