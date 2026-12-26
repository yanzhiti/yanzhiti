# -*- coding: utf-8 -*-
"""
Console Channel Unit Tests - Simple Channel Template

This serves as the reference implementation for testing simple channels.
For complex channels with external dependencies (HTTP, WebSocket), see
 test_dingtalk.py for advanced patterns.

Key patterns demonstrated:
1. Basic initialization testing
2. Output capture (for console-based channels)
3. Lifecycle testing (start/stop)
4. Simple mocking (no external dependencies)
"""
# pylint: disable=redefined-outer-name,reimported,protected-access
# pylint: disable=unused-argument
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from yanzhiti.app.channels.console.channel import ConsoleChannel


class TestConsoleChannelUnit:
    """
    Unit tests for ConsoleChannel.

    These complement the contract tests by verifying internal behavior,
    such as enabled/disabled state and output formatting.
    """

    @pytest.fixture
    def mock_process(self):
        """Create mock process handler."""

        async def mock_handler(*_args, **_kwargs):
            event = MagicMock()
            event.object = "message"
            event.status = "completed"
            yield event

        return AsyncMock(side_effect=mock_handler)

    @pytest.fixture
    def channel(self, mock_process):
        """Create ConsoleChannel instance."""
        return ConsoleChannel(
            process=mock_process,
            enabled=True,
            bot_prefix="[BOT] ",
            show_tool_details=False,
            filter_tool_messages=False,
            filter_thinking=False,
        )

    def test_init_stores_enabled_flag(self, mock_process):
        """Constructor should store the enabled flag."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        ch = ConsoleChannel(
            process=mock_process,
            enabled=False,
            bot_prefix="[TEST] ",
        )

        assert ch.enabled is False
        assert ch.bot_prefix == "[TEST] "

    @pytest.mark.asyncio
    async def test_send_prints_to_stdout(self, channel, capsys):
        """send() should print message to stdout when enabled."""
        await channel.send("user123", "Hello World", meta={})

        captured = capsys.readouterr()
        assert "Hello World" in captured.out
        assert "[BOT]" in captured.out or "user123" in captured.out

    @pytest.mark.asyncio
    async def test_send_disabled_does_nothing(self, mock_process, capsys):
        """send() should do nothing when disabled."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        ch = ConsoleChannel(
            process=mock_process,
            enabled=False,
            bot_prefix="[BOT] ",
        )

        await ch.send("user123", "Hello World", meta={})

        captured = capsys.readouterr()
        assert captured.out == ""

    @pytest.mark.asyncio
    async def test_send_includes_prefix(self, mock_process, capsys):
        """send() should include bot_prefix before message."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        ch = ConsoleChannel(
            process=mock_process,
            enabled=True,
            bot_prefix=">> ",
        )

        await ch.send("user123", "Test message", meta={})

        captured = capsys.readouterr()
        # Prefix should appear before or with message
        assert ">> " in captured.out
        assert "Test message" in captured.out

    @pytest.mark.asyncio
    async def test_start_when_enabled(self, channel):
        """start() should complete without error when enabled."""
        # Should not raise
        await channel.start()

    @pytest.mark.asyncio
    async def test_start_when_disabled(self, mock_process):
        """start() should handle disabled channel gracefully."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        ch = ConsoleChannel(
            process=mock_process,
            enabled=False,
            bot_prefix="",
        )

        # Should not raise
        await ch.start()

    @pytest.mark.asyncio
    async def test_stop_when_enabled(self, channel):
        """stop() should complete without error when enabled."""
        await channel.start()
        await channel.stop()
        # Should not raise

    @pytest.mark.asyncio
    async def test_stop_when_disabled(self, mock_process):
        """stop() should handle disabled channel gracefully."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        ch = ConsoleChannel(
            process=mock_process,
            enabled=False,
            bot_prefix="",
        )

        # Should not raise
        await ch.stop()

    @pytest.mark.asyncio
    async def test_send_content_parts_combines_text(
        self,
        mock_process,
        capsys,
    ):
        """send_content_parts() should combine multiple text parts."""
        from yanzhiti.app.channels.base import TextContent, ContentType

        ch = ConsoleChannel(
            process=mock_process,
            enabled=True,
            bot_prefix="",
        )

        parts = [
            TextContent(type=ContentType.TEXT, text="Line 1"),
            TextContent(type=ContentType.TEXT, text="Line 2"),
        ]

        await ch.send_content_parts("user123", parts, meta={})

        captured = capsys.readouterr()
        assert "Line 1" in captured.out
        assert "Line 2" in captured.out


class TestConsoleChannelFromEnv:
    """Tests for from_env factory method."""

    @pytest.fixture
    def mock_process(self):
        return AsyncMock()

    def test_from_env_reads_enabled(self, mock_process, monkeypatch):
        """from_env should read CONSOLE_CHANNEL_ENABLED from environment."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        monkeypatch.setenv("CONSOLE_CHANNEL_ENABLED", "0")

        channel = ConsoleChannel.from_env(mock_process)

        assert channel.enabled is False

    def test_from_env_reads_bot_prefix(self, mock_process, monkeypatch):
        """from_env should read CONSOLE_BOT_PREFIX from environment."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        monkeypatch.setenv("CONSOLE_BOT_PREFIX", "[TEST] ")

        channel = ConsoleChannel.from_env(mock_process)

        assert channel.bot_prefix == "[TEST] "

    def test_from_env_defaults(self, mock_process, monkeypatch):
        """from_env should use sensible defaults."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        # Clear environment
        monkeypatch.delenv("CONSOLE_CHANNEL_ENABLED", raising=False)
        monkeypatch.delenv("CONSOLE_BOT_PREFIX", raising=False)
        monkeypatch.delenv("CONSOLE_MEDIA_DIR", raising=False)

        channel = ConsoleChannel.from_env(mock_process)

        assert channel.enabled is True  # Default enabled
        assert channel.bot_prefix == ""  # Default is empty string


class TestConsoleChannelFromConfig:
    """Tests for from_config factory method."""

    @pytest.fixture
    def mock_process(self):
        return AsyncMock()

    def test_from_config_uses_config_values(self, mock_process):
        """from_config should use values from config object."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel
        from yanzhiti.config.config import ConsoleConfig

        config = ConsoleConfig(
            enabled=False,
            bot_prefix="[CFG] ",
        )

        channel = ConsoleChannel.from_config(
            process=mock_process,
            config=config,
        )

        assert channel.enabled is False
        assert channel.bot_prefix == "[CFG] "


# =============================================================================
# P2: Console Output Formatting (_safe_print, _print_parts, _parts_to_text)
# =============================================================================


class TestConsolePrinting:
    """
    Console output formatting and printing tests.

    Covers _safe_print, _print_parts, _parts_to_text methods.
    """

    @pytest.fixture
    def channel_for_print(self):
        """Create channel for testing print methods."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        return ConsoleChannel(
            process=AsyncMock(),
            enabled=True,
            bot_prefix=">> ",
        )

    def test_safe_print_outputs_text(self, channel_for_print, capsys):
        """_safe_print should output text to stdout."""
        channel_for_print._safe_print("Hello World")

        captured = capsys.readouterr()
        assert "Hello World" in captured.out

    def test_print_parts_formats_text_content(
        self,
        channel_for_print,
        capsys,
    ):
        """_print_parts should format and print text content."""
        from yanzhiti.app.channels.base import TextContent, ContentType

        parts = [TextContent(type=ContentType.TEXT, text="Test message")]
        channel_for_print._print_parts(parts, ev_type="message.completed")

        captured = capsys.readouterr()
        assert ">> Test message" in captured.out
        assert "Bot" in captured.out

    def test_print_parts_formats_refusal_content(
        self,
        channel_for_print,
        capsys,
    ):
        """_print_parts should format refusal content."""
        from yanzhiti.app.channels.base import RefusalContent, ContentType

        parts = [
            RefusalContent(
                type=ContentType.REFUSAL,
                refusal="I cannot do that",
            ),
        ]
        channel_for_print._print_parts(parts)

        captured = capsys.readouterr()
        assert "Refusal" in captured.out
        assert "I cannot do that" in captured.out

    def test_print_parts_formats_image_content(
        self,
        channel_for_print,
        capsys,
    ):
        """_print_parts should format image content."""
        from yanzhiti.app.channels.base import ImageContent, ContentType

        parts = [
            ImageContent(
                type=ContentType.IMAGE,
                image_url="http://example.com/image.jpg",
            ),
        ]
        channel_for_print._print_parts(parts)

        captured = capsys.readouterr()
        assert "Image" in captured.out
        assert "http://example.com/image.jpg" in captured.out

    def test_print_parts_formats_video_content(
        self,
        channel_for_print,
        capsys,
    ):
        """_print_parts should format video content."""
        from yanzhiti.app.channels.base import VideoContent, ContentType

        parts = [
            VideoContent(
                type=ContentType.VIDEO,
                video_url="http://example.com/video.mp4",
            ),
        ]
        channel_for_print._print_parts(parts)

        captured = capsys.readouterr()
        assert "Video" in captured.out

    def test_print_error_formats_error(self, channel_for_print, capsys):
        """_print_error should format error message."""
        channel_for_print._print_error("Something went wrong")

        captured = capsys.readouterr()
        assert "Error" in captured.out
        assert "Something went wrong" in captured.out

    def test_parts_to_text_combines_text_parts(self, channel_for_print):
        """_parts_to_text should combine multiple text parts."""
        from yanzhiti.app.channels.base import TextContent, ContentType

        parts = [
            TextContent(type=ContentType.TEXT, text="Line 1"),
            TextContent(type=ContentType.TEXT, text="Line 2"),
        ]

        result = channel_for_print._parts_to_text(parts, meta={})

        assert "Line 1" in result
        assert "Line 2" in result

    def test_parts_to_text_includes_prefix(self, channel_for_print):
        """_parts_to_text should include bot_prefix."""
        from yanzhiti.app.channels.base import TextContent, ContentType

        parts = [TextContent(type=ContentType.TEXT, text="Hello")]

        result = channel_for_print._parts_to_text(parts, meta={})

        assert ">> " in result

    def test_parts_to_text_skips_empty_parts(self, channel_for_print):
        """_parts_to_text should skip empty text parts."""
        from yanzhiti.app.channels.base import TextContent, ContentType

        parts = [
            TextContent(type=ContentType.TEXT, text=""),
            TextContent(type=ContentType.TEXT, text="Valid"),
        ]

        result = channel_for_print._parts_to_text(parts)

        assert "Valid" in result


# =============================================================================
# P2: Console Streaming (stream_one)
# =============================================================================


@pytest.mark.asyncio
class TestConsoleStreaming:
    """
    stream_one streaming process tests.

    Core streaming logic for queue/terminal consumption.
    """

    @pytest.fixture
    def stream_channel(self):
        """Create channel for stream testing."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        return ConsoleChannel(
            process=AsyncMock(),
            enabled=True,
            bot_prefix=">> ",
        )

    async def test_stream_one_yields_events(self, stream_channel):
        """stream_one should yield SSE-formatted events."""
        from yanzhiti.schemas import (
            RunStatus,
            Event,
            Message,
            MessageType,
            Role,
            TextContent,
            ContentType,
        )

        mock_event = Event(
            object="message",
            status=RunStatus.Completed,
            type="message.completed",
            id="ev-1",
            created_at=1234567890,
            message=Message(
                type=MessageType.MESSAGE,
                role=Role.ASSISTANT,
                content=[
                    TextContent(type=ContentType.TEXT, text="Hello"),
                ],
            ),
        )

        async def mock_process(request):
            yield mock_event

        stream_channel._process = mock_process

        payload = {
            "sender_id": "user123",
            "content_parts": [
                TextContent(
                    type=ContentType.TEXT,
                    text="Hello",
                ),
            ],
            "meta": {},
        }

        events = []
        async for event in stream_channel.stream_one(payload):
            events.append(event)
            break

        assert len(events) == 1
        assert "data:" in events[0]

    async def test_stream_one_handles_dict_payload(self, stream_channel):
        """stream_one should handle dict payload with debounce."""
        from yanzhiti.schemas import (
            RunStatus,
            Event,
            Message,
            MessageType,
            Role,
            TextContent,
            ContentType,
        )
        from unittest.mock import patch

        mock_event = Event(
            object="message",
            status=RunStatus.Completed,
            type="message.completed",
            id="ev-1",
            created_at=1234567890,
            message=Message(
                type=MessageType.MESSAGE,
                role=Role.ASSISTANT,
                content=[TextContent(type=ContentType.TEXT, text="Done")],
            ),
        )

        async def mock_process(request):
            yield mock_event

        stream_channel._process = mock_process

        # Payload with content_parts dict-style
        with patch.object(
            stream_channel,
            "_apply_no_text_debounce",
            return_value=(True, []),
        ):
            payload = {
                "sender_id": "user123",
                "content_parts": [],
                "meta": {},
            }

            events = []
            async for event in stream_channel.stream_one(payload):
                events.append(event)
                break

            assert len(events) == 1

    async def test_stream_one_falls_back_on_surrogate_json_error(
        self,
        stream_channel,
    ):
        """stream_one should fallback instead of crashing on bad surrogate."""
        from yanzhiti.schemas import (
            RunStatus,
            TextContent,
            ContentType,
        )

        class BrokenJsonEvent:
            object = "response"
            status = RunStatus.Completed
            type = "response.completed"
            output = []

            def model_dump_json(self):
                raise UnicodeEncodeError(
                    "utf-8",
                    "\ud83d",
                    0,
                    1,
                    "surrogates not allowed",
                )

            def model_dump(self, mode="python"):
                del mode
                return {
                    "object": "response",
                    "status": "completed",
                    "text": "\ud83d broken",
                }

        async def mock_process(_request):
            yield BrokenJsonEvent()

        stream_channel._process = mock_process

        payload = {
            "sender_id": "user123",
            "content_parts": [
                TextContent(
                    type=ContentType.TEXT,
                    text="Hello",
                ),
            ],
            "meta": {},
        }

        events = []
        async for event in stream_channel.stream_one(payload):
            events.append(event)
            break

        assert len(events) == 1
        assert events[0].startswith("data: ")
        assert "\\ud83d" not in events[0]
        assert "? broken" in events[0]

    async def test_stream_one_does_not_yield_turn_usage_sse(self, stream_channel):
        """stream_one must not emit turn_usage SSE events.

        Spec: The frontend ``AgentScopeRuntimeResponseBuilder.handle()``
        dispatcher routes any SSE payload without a recognized ``object``
        field (``response``/``message``/``content``) into ``handleError()``,
        which pushes an ERROR message with ``code: undefined``. This causes
        the UI to render a spurious "Answers have stopped" bubble after
        every successful response.

        The trailing ``turn_usage`` SSE event lacks an ``object`` field and
        thus triggers this bug. Fix: stop emitting it as SSE, but preserve
        terminal usage logging via ``_print_status_line``.
        """
        from unittest.mock import patch
        from yanzhiti.schemas import (
            RunStatus,
            Event,
            TextContent,
            ContentType,
        )

        mock_event = Event(
            object="response",
            status=RunStatus.Completed,
            type="response.completed",
            id="ev-1",
            created_at=1234567890,
            output=[],
        )

        async def mock_process(_request):
            yield mock_event

        stream_channel._process = mock_process

        with patch(
            "yanzhiti.token_usage.get_pending_usage_for_stream",
            return_value=(
                {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                },
                {
                    "estimated_tokens": 100,
                    "max_input_length": 1000,
                    "context_usage_ratio": 10.0,
                },
            ),
        ), patch(
            "yanzhiti.token_usage.reset_pending_usage_for_stream",
        ), patch.object(
            stream_channel,
            "_print_status_line",
        ) as mock_print_status:
            payload = {
                "sender_id": "user123",
                "content_parts": [
                    TextContent(type=ContentType.TEXT, text="Hello"),
                ],
                "meta": {},
            }

            events = []
            async for event in stream_channel.stream_one(payload):
                events.append(event)

        # No event should contain turn_usage — it triggers the frontend's
        # handleError path and shows "Answers have stopped".
        assert not any("turn_usage" in e for e in events), (
            "stream_one must not emit turn_usage SSE events; "
            "they cause the frontend to render a spurious error bubble"
        )

        # Terminal logging of usage must still happen.
        mock_print_status.assert_called_once()

    async def test_stream_one_yields_error_envelope_on_exception(
        self,
        stream_channel,
    ):
        """stream_one must yield a proper error SSE envelope when _process
        raises a generic exception.

        Spec: When the agent processing fails, the frontend must be
        notified so it can stop the "thinking" spinner and show the error.
        The error SSE must have ``object: "response"``, ``status:
        "failed"``, and ``error: {code, message}`` so the frontend
        ``AgentScopeRuntimeResponseBuilder`` renders it via ``Error.tsx``
        instead of falling back to the generic "Answers have stopped"
        title with ``code: undefined``.

        Previously the ``except Exception`` branch silently swallowed the
        error (only logged to terminal), leaving the frontend stuck in
        ``msgStatus='generating'`` forever — the user would wait
        indefinitely without knowing the run had failed.
        """
        import json as _json
        from unittest.mock import patch
        from yanzhiti.schemas import TextContent, ContentType

        async def mock_process(_request):
            raise RuntimeError("agent crashed")
            yield  # never reached, marks as async generator

        stream_channel._process = mock_process

        with patch(
            "yanzhiti.token_usage.reset_pending_usage_for_stream",
        ), patch.object(stream_channel, "_print_error"):
            payload = {
                "sender_id": "user123",
                "content_parts": [
                    TextContent(type=ContentType.TEXT, text="Hello"),
                ],
                "meta": {},
            }

            events = []
            async for event in stream_channel.stream_one(payload):
                events.append(event)

        # Must yield at least one error SSE
        assert len(events) >= 1, "stream_one must yield an error SSE on exception"

        # The last event should be the error envelope
        last_event = events[-1]
        assert last_event.startswith("data: "), "SSE must start with 'data: '"
        payload_json = _json.loads(last_event[len("data: "):].strip())

        assert payload_json.get("object") == "response", (
            "error SSE must have object='response' so the frontend "
            "response builder handles it correctly"
        )
        assert payload_json.get("status") == "failed", (
            "error SSE must have status='failed'"
        )
        err = payload_json.get("error")
        assert isinstance(err, dict), "error must be a {code, message} dict"
        assert err.get("code"), "error.code must be non-empty"
        assert err.get("message"), "error.message must be non-empty"

    async def test_stream_one_yields_error_envelope_on_rate_limit(
        self,
        stream_channel,
    ):
        """stream_one must yield a proper error SSE envelope when
        ModelQuotaExceededException is raised.

        Spec: The legacy ``rate_limited`` SSE payload had no ``object``
        field, so the frontend misinterpreted it as a generic error with
        ``code: undefined`` (showing "Answers have stopped" with no
        useful info). The fix: emit a standard error envelope with
        ``object: "response"``, ``status: "failed"``, and ``error:
        {code: "MODEL_QUOTA_EXCEEDED", message: ...}``.
        """
        import json as _json
        from unittest.mock import patch
        from yanzhiti.exceptions import ModelQuotaExceededException
        from yanzhiti.schemas import TextContent, ContentType

        async def mock_process(_request):
            raise ModelQuotaExceededException(model="test-model")
            yield  # never reached, marks as async generator

        stream_channel._process = mock_process

        with patch(
            "yanzhiti.token_usage.reset_pending_usage_for_stream",
        ), patch.object(stream_channel, "_print_error"), patch.object(
            stream_channel,
            "_get_free_model_alternatives",
            return_value=[],
        ):
            payload = {
                "sender_id": "user123",
                "content_parts": [
                    TextContent(type=ContentType.TEXT, text="Hello"),
                ],
                "meta": {},
            }

            events = []
            async for event in stream_channel.stream_one(payload):
                events.append(event)

        # Must NOT contain the legacy rate_limited payload
        assert not any("rate_limited" in e for e in events), (
            "stream_one must not emit the legacy rate_limited SSE; "
            "it lacks an 'object' field and causes frontend misinterpretation"
        )

        # Must yield a proper error envelope
        assert len(events) >= 1, "stream_one must yield an error SSE on rate limit"
        last_event = events[-1]
        payload_json = _json.loads(last_event[len("data: "):].strip())

        assert payload_json.get("object") == "response"
        assert payload_json.get("status") == "failed"
        err = payload_json.get("error")
        assert isinstance(err, dict)
        assert err.get("code"), "error.code must be non-empty"
        assert err.get("message"), "error.message must be non-empty"

    async def test_stream_one_yields_completed_envelope_when_no_response(
        self,
        stream_channel,
    ):
        """stream_one must yield a completed envelope when _process yields no
        response event.

        Spec: The frontend ``useChatRequest`` line 149 filter skips any SSE
        event whose ``output`` lacks messages with non-empty ``content``.
        When the agent produces no ``response`` event at all (only message
        events), ``onFinish()`` is never called and the UI stays in
        THINKING forever — the user thinks the run crashed.

        Fix: yield a terminal ``response.completed`` envelope with
        non-empty ``content`` so the frontend's ``onFinish()`` fires.
        """
        import json as _json
        from unittest.mock import patch
        from yanzhiti.schemas import Event, RunStatus, TextContent, ContentType

        # message event only, no response event
        mock_event = Event(
            object="message",
            status=RunStatus.Completed,
            type="message.completed",
            id="ev-1",
            created_at=1234567890,
            output=[],
        )

        async def mock_process(_request):
            yield mock_event

        stream_channel._process = mock_process

        with patch(
            "yanzhiti.token_usage.reset_pending_usage_for_stream",
        ), patch.object(stream_channel, "_print_status_line"), patch.object(
            stream_channel, "_print_parts"
        ):
            payload = {
                "sender_id": "user123",
                "content_parts": [
                    TextContent(type=ContentType.TEXT, text="Hello"),
                ],
                "meta": {},
            }

            events = []
            async for event in stream_channel.stream_one(payload):
                events.append(event)

        # Last event must be the fallback completed envelope
        last_event = events[-1]
        assert last_event.startswith("data: "), "SSE must start with 'data: '"
        payload_json = _json.loads(last_event[len("data: "):].strip())

        assert payload_json.get("object") == "response", (
            "completed envelope must have object='response'"
        )
        assert payload_json.get("status") == "completed", (
            "completed envelope must have status='completed'"
        )
        output = payload_json.get("output", [])
        assert isinstance(output, list) and len(output) > 0, (
            "completed envelope must have non-empty output"
        )
        # Frontend line 149: !res.output?.some(msg => msg.content?.length)
        # → need at least one msg with content.length > 0
        has_content = any(
            isinstance(msg.get("content"), list)
            and len(msg.get("content", [])) > 0
            for msg in output
        )
        assert has_content, (
            "completed envelope output must have a message with non-empty content"
        )

    async def test_stream_one_yields_completed_envelope_when_response_has_no_content(
        self,
        stream_channel,
    ):
        """stream_one must yield a completed envelope when the response event
        has no text content in its output.

        Spec: When the agent produces a tool-only turn, the real
        ``response.completed`` event has empty ``output`` (or messages
        without ``content``). The frontend ``useChatRequest`` line 149
        filter skips such events, so ``onFinish()`` is never called and
        the UI stays in THINKING forever — the user thinks the run
        crashed (the "异常停止不报错" bug).

        Fix: detect this case and yield a terminal ``response.completed``
        envelope with non-empty ``content`` so the frontend's
        ``onFinish()`` fires.
        """
        import json as _json
        from unittest.mock import patch
        from yanzhiti.schemas import Event, RunStatus, TextContent, ContentType

        # response.completed with empty output (tool-only turn)
        mock_event = Event(
            object="response",
            status=RunStatus.Completed,
            type="response.completed",
            id="ev-1",
            created_at=1234567890,
            output=[],
        )

        async def mock_process(_request):
            yield mock_event

        stream_channel._process = mock_process

        with patch(
            "yanzhiti.token_usage.reset_pending_usage_for_stream",
        ), patch.object(stream_channel, "_print_status_line"), patch.object(
            stream_channel, "_print_parts"
        ):
            payload = {
                "sender_id": "user123",
                "content_parts": [
                    TextContent(type=ContentType.TEXT, text="Hello"),
                ],
                "meta": {},
            }

            events = []
            async for event in stream_channel.stream_one(payload):
                events.append(event)

        # Must yield at least 2 events: the original response.completed
        # (empty output) + the fallback completed envelope
        assert len(events) >= 2, (
            "stream_one must yield a fallback completed envelope when the "
            "real response event has no content"
        )

        # The last event must be the fallback completed envelope
        last_event = events[-1]
        payload_json = _json.loads(last_event[len("data: "):].strip())

        assert payload_json.get("object") == "response"
        assert payload_json.get("status") == "completed"
        output = payload_json.get("output", [])
        assert isinstance(output, list) and len(output) > 0
        has_content = any(
            isinstance(msg.get("content"), list)
            and len(msg.get("content", [])) > 0
            for msg in output
        )
        assert has_content, (
            "fallback completed envelope must have a message with non-empty content"
        )

    async def test_stream_one_does_not_yield_extra_completed_envelope_when_response_has_content(
        self,
        stream_channel,
    ):
        """stream_one must NOT yield an extra completed envelope when the
        response event already has text content.

        Spec: When the real ``response.completed`` event has messages with
        non-empty ``content``, the frontend's line 149 filter lets it
        through and ``onFinish()`` fires normally. No fallback envelope is
        needed.

        Yielding a duplicate completed event would cause the frontend to
        render an extra empty response card or call ``onFinish()`` twice.
        """
        import json as _json
        from unittest.mock import patch
        from yanzhiti.schemas import (
            Event,
            RunStatus,
            Message,
            MessageType,
            TextContent,
            ContentType,
        )

        # response.completed with a message that has text content
        msg_with_content = Message(
            type=MessageType.MESSAGE,
            role="assistant",
            content=[TextContent(type=ContentType.TEXT, text="Hello back")],
            status=RunStatus.Completed,
        )
        mock_event = Event(
            object="response",
            status=RunStatus.Completed,
            type="response.completed",
            id="ev-1",
            created_at=1234567890,
            output=[msg_with_content],
        )

        async def mock_process(_request):
            yield mock_event

        stream_channel._process = mock_process

        with patch(
            "yanzhiti.token_usage.reset_pending_usage_for_stream",
        ), patch.object(stream_channel, "_print_status_line"), patch.object(
            stream_channel, "_print_parts"
        ):
            payload = {
                "sender_id": "user123",
                "content_parts": [
                    TextContent(type=ContentType.TEXT, text="Hello"),
                ],
                "meta": {},
            }

            events = []
            async for event in stream_channel.stream_one(payload):
                events.append(event)

        # Count completed envelopes with non-empty content
        completed_envelopes = []
        for e in events:
            if not e.startswith("data: "):
                continue
            data = _json.loads(e[len("data: "):].strip())
            if data.get("object") == "response" and data.get("status") == "completed":
                output = data.get("output", [])
                has_content = any(
                    isinstance(msg.get("content"), list)
                    and len(msg.get("content", [])) > 0
                    for msg in output
                )
                if has_content:
                    completed_envelopes.append(data)

        assert len(completed_envelopes) == 1, (
            "stream_one must not yield an extra completed envelope when the "
            "real response event already has text content; "
            f"found {len(completed_envelopes)}"
        )

    async def test_consume_one_drain_stream(self, stream_channel):
        """consume_one should drain stream_one."""
        from unittest.mock import patch, AsyncMock

        mock_stream = AsyncMock()
        mock_stream.__aiter__.return_value = ["event1", "event2"]

        with patch.object(
            stream_channel,
            "stream_one",
            return_value=mock_stream,
        ):
            await stream_channel.consume_one({"test": "payload"})


# =============================================================================
# P2: Console Media Handling
# =============================================================================


class TestConsoleMediaHandling:
    """
    Console media directory and handling tests.
    """

    @pytest.fixture
    def media_channel(self):
        """Create channel for media testing."""
        from yanzhiti.app.channels.console.channel import ConsoleChannel

        return ConsoleChannel(
            process=AsyncMock(),
            enabled=True,
            bot_prefix=">> ",
        )

    def test_media_dir_returns_path(self, media_channel):
        """media_dir should return a valid Path."""
        from pathlib import Path

        result = media_channel.media_dir

        assert isinstance(result, Path)
