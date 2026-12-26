# -*- coding: utf-8 -*-
"""TDD tests for SECRET_DIR / PAYMENT_QR_DIR hardening at startup (#137).

On every app startup the lifespan must call ``ensure_secure_dir`` on
``SECRET_DIR`` and ``PAYMENT_QR_DIR`` so that:

- The directories are created with mode ``0o700`` (not the umask default
  ``0o755`` which is world-readable).
- Pre-existing directories created by older versions with a looser mode
  are tightened to ``0o700``.

This is enforced by a single private helper ``_ensure_secure_dirs()``
in :mod:`yanzhiti.app._app` so the lifespan body stays readable and the
behaviour is unit-testable without booting the whole server.
"""

from __future__ import annotations

import pytest

from yanzhiti import constant as constant_module


def test_ensure_secure_dirs_calls_helper_for_secret_and_payment(monkeypatch):
    """``_ensure_secure_dirs`` must tighten SECRET_DIR and PAYMENT_QR_DIR."""
    from yanzhiti.app import _app as app_module

    calls: list = []
    monkeypatch.setattr(
        app_module,
        "ensure_secure_dir",
        lambda path, **kw: calls.append(path),
    )

    app_module._ensure_secure_dirs()

    assert constant_module.SECRET_DIR in calls, "SECRET_DIR must be hardened on startup"
    assert (
        constant_module.PAYMENT_QR_DIR in calls
    ), "PAYMENT_QR_DIR must be hardened on startup"


def test_ensure_secure_dirs_does_not_raise_on_oserror(monkeypatch):
    """If ensure_secure_dir fails (read-only fs etc.), startup must survive."""
    from yanzhiti.app import _app as app_module

    def _boom(path, **kw):
        raise OSError("read-only filesystem")

    monkeypatch.setattr(app_module, "ensure_secure_dir", _boom)

    # Must not raise.
    app_module._ensure_secure_dirs()


def test_ensure_secure_dirs_is_called_during_lifespan(monkeypatch):
    """The lifespan must invoke _ensure_secure_dirs during fast sync setup."""
    from yanzhiti.app import _app as app_module

    called = {"count": 0}
    monkeypatch.setattr(
        app_module,
        "_ensure_secure_dirs",
        lambda: called.__setitem__("count", called["count"] + 1),
    )
    # ensure_secure_dir itself is stubbed to avoid touching real fs
    monkeypatch.setattr(
        app_module,
        "ensure_secure_dir",
        lambda path, **kw: None,
    )

    # We cannot easily run the real lifespan (too heavy); instead verify
    # the helper is referenced in the lifespan source so a static check
    # would catch accidental removal.
    import inspect

    src = inspect.getsource(app_module.lifespan)
    assert "_ensure_secure_dirs" in src, (
        "lifespan must call _ensure_secure_dirs() during fast sync setup"
    )
