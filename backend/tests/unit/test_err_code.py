# -*- coding: utf-8 -*-
"""TDD tests for ErrCode enum and error-code registry (#011).

Error codes are currently scattered as string literals across
``exceptions.py``, ``envelope.py``, ``task_tracker.py`` and
``console/channel.py``.  This has already caused one spelling drift:
``RUN_ERROR`` (console/channel.py:531) vs ``RUNTIME_ERROR``
(envelope.py:73).

A central ``ErrCode`` StrEnum is the single source of truth.  Because
``StrEnum`` members *are* plain strings, existing call sites that accept
``str`` keep working unchanged — the enum only adds compile-time safety
for new code and a registry for contract tests.
"""

from __future__ import annotations

import pytest

from yanzhiti.exceptions import ErrCode, is_known_error_code


class TestErrCodeEnum:
    def test_is_strenum(self):
        import enum

        assert issubclass(ErrCode, enum.StrEnum)

    def test_known_codes_exist(self):
        """Every error code currently emitted by the runtime must be
        a member of ErrCode — otherwise the registry is incomplete and
        contract tests would give a false green."""
        expected = {
            "MODEL_EXECUTION_ERROR",
            "MODEL_TIMEOUT",
            "UNAUTHORIZED_MODEL_ACCESS",
            "MODEL_QUOTA_EXCEEDED",
            "MODEL_CONTEXT_LENGTH_EXCEEDED",
            "UNKNOWN_AGENT_ERROR",
            "EXTERNAL_SERVICE_ERROR",
            "MODEL_NOT_FOUND",
            "RATE_LIMIT_EXCEEDED",
            "PROVIDER_ERROR",
            "MODEL_FORMATTER_ERROR",
            "SYSTEM_COMMAND_ERROR",
            "AGENT_STATE_ERROR",
            "SKILLS_ERROR",
            "HOOK_CYCLE_ERROR",
            "SANDBOX_VIOLATION",
            "BACKUP_CONFLICT",
            "PRD_VALIDATION_ERROR",
            "COMMAND_EXECUTION_ERROR",
            "PROCESS_LAUNCH_ERROR",
            "DIRECT_URL_DOWNLOAD_REJECTED",
            "LSP_ERROR",
            "RUNTIME_ERROR",
            "STREAM_ERROR",
            "AUTO_MODE_NO_MODEL",
            "AUTO_MODE_EXECUTION_ERROR",
        }
        for code in expected:
            assert hasattr(ErrCode, code), (
                f"ErrCode missing member: {code}"
            )

    def test_member_value_equals_name(self):
        """StrEnum members must equal their string name so existing
        string-literal call sites remain compatible."""
        assert ErrCode.MODEL_EXECUTION_ERROR == "MODEL_EXECUTION_ERROR"
        assert ErrCode.RUNTIME_ERROR == "RUNTIME_ERROR"
        assert str(ErrCode.RUNTIME_ERROR) == "RUNTIME_ERROR"

    def test_no_typo_for_runtime_error(self):
        """The ``RUN_ERROR`` typo must NOT be a valid code — it should
        be ``RUNTIME_ERROR``.  This test documents the canonical spelling."""
        assert not hasattr(ErrCode, "RUN_ERROR")
        assert is_known_error_code("RUNTIME_ERROR") is True
        assert is_known_error_code("RUN_ERROR") is False

    def test_unknown_code_not_known(self):
        assert is_known_error_code("TOTALLY_MADE_UP") is False
        assert is_known_error_code("") is False

    def test_known_code_is_known(self):
        assert is_known_error_code("MODEL_QUOTA_EXCEEDED") is True
        assert is_known_error_code("SANDBOX_VIOLATION") is True


class TestSseErrorEnvelopeContract:
    """Contract test (#053): every error SSE envelope emitted by
    ``_build_error_envelope_sse`` must carry a code that exists in
    ``ErrCode``.  This catches future typos like ``RUN_ERROR``."""

    def test_envelope_with_known_code(self):
        from yanzhiti.app.task_tracker import _build_error_envelope_sse

        sse = _build_error_envelope_sse(
            ErrCode.MODEL_QUOTA_EXCEEDED,
            "quota exhausted",
        )
        # The envelope must embed the code verbatim.
        assert '"code": "MODEL_QUOTA_EXCEEDED"' in sse
        assert '"message": "quota exhausted"' in sse

    def test_envelope_with_unknown_code_raises(self):
        """Passing a code not in ErrCode must raise ValueError, so
        typos are caught at the call site instead of leaking to the
        frontend as an undefined error title."""
        from yanzhiti.app.task_tracker import _build_error_envelope_sse

        with pytest.raises(ValueError, match="unknown error code"):
            _build_error_envelope_sse("RUN_ERROR", "boom")
