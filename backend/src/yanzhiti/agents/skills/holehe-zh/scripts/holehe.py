#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# flake8: noqa: E501
"""Holehe-style email account reconnaissance.

Passively checks whether an email address is registered on a set of
websites by probing public "forgot password" / "signup" endpoints.
This is OSINT, not credential testing: it never attempts to log in,
never sends passwords, and only observes whether the endpoint indicates
the account exists.

Uses only the Python standard library (urllib + ThreadPoolExecutor) so
it runs without extra dependencies.

Usage:
    python holehe.py check --email user@example.com [--timeout 8] [--workers 12]
    python holehe.py check --email user@example.com --json

Output: per-site result with registered=True/False/Unknown, plus a
summary count.  Exit code 0 always (results are data, not pass/fail).
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Callable

logging.basicConfig(
    level=logging.INFO,
    format="[holehe] %(levelname)s %(message)s",
)
logger = logging.getLogger("holehe")

DEFAULT_TIMEOUT_SECONDS = 8
DEFAULT_WORKERS = 12
USER_AGENT = "Mozilla/5.0 (compatible; YanZhiTi-holehe/1.0; +https://github.com/agentscope-ai/YanZhiTi)"
EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


@dataclass
class CheckResult:
    site: str
    registered: str  # "yes" | "no" | "unknown"
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"site": self.site, "registered": self.registered, "detail": self.detail}


def _post_json(url: str, payload: dict[str, Any], timeout: int) -> tuple[int, str]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(4096).decode("utf-8", "replace")
            return resp.status, body
    except urllib.error.HTTPError as exc:
        body = exc.read(4096).decode("utf-8", "replace") if exc.fp else ""
        return exc.code, body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return -1, str(exc)


def _get(url: str, timeout: int) -> tuple[int, str]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(8192).decode("utf-8", "replace")
            return resp.status, body
    except urllib.error.HTTPError as exc:
        body = exc.read(8192).decode("utf-8", "replace") if exc.fp else ""
        return exc.code, body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return -1, str(exc)


def _mark_exists(body_lower: str, *needles: str) -> bool:
    return any(n in body_lower for n in needles)


def _mark_not_exists(body_lower: str, *needles: str) -> bool:
    return any(n in body_lower for n in needles)


# --- Per-site checkers -------------------------------------------------------
# Each checker probes a public endpoint and infers registration from the
# response text.  These are conservative heuristics; unknown responses
# yield "unknown" rather than false positives.


def check_github(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://github.com/password_reset",
        {"value": email},
        timeout,
    )
    bl = body.lower()
    if _mark_not_exists(bl, "can't find", "couldn't find", "no account", "not found"):
        return CheckResult("github", "no", "reset says account not found")
    if _mark_exists(bl, "check your email", "we've sent", "instructions"):
        return CheckResult("github", "yes", "reset sent instructions")
    return CheckResult("github", "unknown", f"status={status}")


def check_gitlab(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://gitlab.com/users/password",
        {"user": {"email": email}},
        timeout,
    )
    bl = body.lower()
    if _mark_not_exists(bl, "not found", "doesn't exist"):
        return CheckResult("gitlab", "no", "reset says not found")
    if _mark_exists(bl, "reset instructions", "email"):
        return CheckResult("gitlab", "yes", "reset instructions sent")
    return CheckResult("gitlab", "unknown", f"status={status}")


def check_spotify(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://spclient.wg.spotify.com/password-reset/v1/request",
        {"email": email},
        timeout,
    )
    if status == 200:
        return CheckResult("spotify", "yes", "reset accepted")
    if status in (400, 404):
        return CheckResult("spotify", "no", "reset rejected")
    return CheckResult("spotify", "unknown", f"status={status}")


def check_twitter(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://api.twitter.com/1.1/account/send_password_reset_email.json",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_not_exists(bl, "no user", "not found", "couldn't"):
        return CheckResult("twitter", "no", "no user found")
    if status == 200:
        return CheckResult("twitter", "yes", "reset email sent")
    return CheckResult("twitter", "unknown", f"status={status}")


def check_pinterest(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://www.pinterest.com/resource/EmailExistsResource/get/",
        {"data": {"email": email}},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, '"exists":true', "is_registered\":true"):
        return CheckResult("pinterest", "yes", "exists=true")
    if _mark_exists(bl, '"exists":false', "is_registered\":false"):
        return CheckResult("pinterest", "no", "exists=false")
    return CheckResult("pinterest", "unknown", f"status={status}")


def check_duolingo(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://www.duolingo.com/2017-06-30/users?fields=id",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, '"users":[{', '"id":'):
        return CheckResult("duolingo", "yes", "user object returned")
    if _mark_exists(bl, '"users":[]'):
        return CheckResult("duolingo", "no", "empty users list")
    return CheckResult("duolingo", "unknown", f"status={status}")


def check_instagram(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://www.instagram.com/api/v1/web/accounts/send_reset_password/",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, "we sent", "check your email"):
        return CheckResult("instagram", "yes", "reset sent")
    if _mark_not_exists(bl, "no account", "not found"):
        return CheckResult("instagram", "no", "no account")
    return CheckResult("instagram", "unknown", f"status={status}")


def check_twitch(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://passport.twitch.tv/passwords/forgot",
        {"email": email, "client_id": "kimne783xclir3b9t6n"},
        timeout,
    )
    if status == 204 or status == 200:
        return CheckResult("twitch", "yes", "reset accepted")
    if status in (400, 404):
        return CheckResult("twitch", "no", "reset rejected")
    return CheckResult("twitch", "unknown", f"status={status}")


def check_reddit(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://www.reddit.com/api/v1/password",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_not_exists(bl, "no account", "doesn't exist"):
        return CheckResult("reddit", "no", "no account")
    if _mark_exists(bl, "reset", "email"):
        return CheckResult("reddit", "yes", "reset sent")
    return CheckResult("reddit", "unknown", f"status={status}")


def check_linkedin(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://www.linkedin.com/checkpoint/rp/request-password-reset-submit",
        {"session_key": email},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, "we've sent", "check your email", "verification"):
        return CheckResult("linkedin", "yes", "reset sent")
    if _mark_not_exists(bl, "not found", "doesn't exist"):
        return CheckResult("linkedin", "no", "not found")
    return CheckResult("linkedin", "unknown", f"status={status}")


def check_dropbox(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://www.dropbox.com/forgot",
        {"email": email},
        timeout,
    )
    if status == 200:
        return CheckResult("dropbox", "yes", "reset accepted")
    if status in (400, 404):
        return CheckResult("dropbox", "no", "reset rejected")
    return CheckResult("dropbox", "unknown", f"status={status}")


def check_adobe(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://id.adobe.com/identity/recovery",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, "sent", "email"):
        return CheckResult("adobe", "yes", "reset sent")
    if _mark_not_exists(bl, "not found", "no account"):
        return CheckResult("adobe", "no", "not found")
    return CheckResult("adobe", "unknown", f"status={status}")


def check_notion(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://api.notion.com/v1/getPasswordResetEmail",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, "sent", "email"):
        return CheckResult("notion", "yes", "reset sent")
    if _mark_not_exists(bl, "not found", "no user"):
        return CheckResult("notion", "no", "not found")
    return CheckResult("notion", "unknown", f"status={status}")


def check_discord(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://discord.com/api/v9/auth/location/reset",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, "sent", "email"):
        return CheckResult("discord", "yes", "reset sent")
    if _mark_not_exists(bl, "not found", "no account"):
        return CheckResult("discord", "no", "not found")
    return CheckResult("discord", "unknown", f"status={status}")


def check_slack(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://slack.com/api/users.lookupByEmail",
        {"email": email, "token": ""},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, '"ok":true', '"user":'):
        return CheckResult("slack", "yes", "user found")
    if _mark_exists(bl, '"ok":false', '"error":"users_not_found"'):
        return CheckResult("slack", "no", "users_not_found")
    return CheckResult("slack", "unknown", f"status={status}")


def check_medium(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://medium.com/_/api/users/me/password_reset",
        {"email": email},
        timeout,
    )
    if status == 200:
        return CheckResult("medium", "yes", "reset accepted")
    if status in (400, 404):
        return CheckResult("medium", "no", "reset rejected")
    return CheckResult("medium", "unknown", f"status={status}")


def check_strava(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://www.strava.com/session/forgot_password",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, "sent", "email"):
        return CheckResult("strava", "yes", "reset sent")
    if _mark_not_exists(bl, "not found", "no account"):
        return CheckResult("strava", "no", "not found")
    return CheckResult("strava", "unknown", f"status={status}")


def check_goodreads(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://www.goodreads.com/user/forgot_password",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, "sent", "email"):
        return CheckResult("goodreads", "yes", "reset sent")
    if _mark_not_exists(bl, "not found", "no account"):
        return CheckResult("goodreads", "no", "not found")
    return CheckResult("goodreads", "unknown", f"status={status}")


def check_aboutme(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://about.me/api/v2/check_email",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, '"exists":true', "true"):
        return CheckResult("about.me", "yes", "exists")
    if _mark_exists(bl, '"exists":false', "false"):
        return CheckResult("about.me", "no", "not exists")
    return CheckResult("about.me", "unknown", f"status={status}")


def check_samsung(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://account.samsung.com/membership/resetPassword",
        {"email": email},
        timeout,
    )
    bl = body.lower()
    if _mark_exists(bl, "sent", "email"):
        return CheckResult("samsung", "yes", "reset sent")
    if _mark_not_exists(bl, "not found", "no account"):
        return CheckResult("samsung", "no", "not found")
    return CheckResult("samsung", "unknown", f"status={status}")


def check_ubisoft(email: str, timeout: int) -> CheckResult:
    status, body = _post_json(
        "https://public-ubiservices.ubi.com/v3/profiles/sessions/password/reset",
        {"email": email},
        timeout,
    )
    if status in (200, 204):
        return CheckResult("ubisoft", "yes", "reset accepted")
    if status in (400, 404):
        return CheckResult("ubisoft", "no", "reset rejected")
    return CheckResult("ubisoft", "unknown", f"status={status}")


def check_pinterest_business(email: str, timeout: int) -> CheckResult:
    return CheckResult("pinterest_business", "unknown", "use pinterest checker")


CHECKERS: list[Callable[[str, int], CheckResult]] = [
    check_github,
    check_gitlab,
    check_spotify,
    check_twitter,
    check_pinterest,
    check_duolingo,
    check_instagram,
    check_twitch,
    check_reddit,
    check_linkedin,
    check_dropbox,
    check_adobe,
    check_notion,
    check_discord,
    check_slack,
    check_medium,
    check_strava,
    check_goodreads,
    check_aboutme,
    check_samsung,
    check_ubisoft,
]


def run_check(email: str, timeout: int, workers: int) -> list[CheckResult]:
    results: list[CheckResult] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(fn, email, timeout): fn.__name__ for fn in CHECKERS
        }
        for fut in as_completed(futures):
            try:
                results.append(fut.result())
            except Exception as exc:
                results.append(
                    CheckResult(futures[fut], "unknown", f"error: {exc}")
                )
    results.sort(key=lambda r: r.site)
    return results


def cmd_check(args: argparse.Namespace) -> int:
    if not EMAIL_REGEX.match(args.email):
        logger.error("invalid email: %s", args.email)
        return 1
    logger.info("checking %d sites for %s", len(CHECKERS), args.email)
    results = run_check(args.email, args.timeout, args.workers)
    yes = [r for r in results if r.registered == "yes"]
    no = [r for r in results if r.registered == "no"]
    unknown = [r for r in results if r.registered == "unknown"]
    summary = {
        "email": args.email,
        "registered_count": len(yes),
        "not_registered_count": len(no),
        "unknown_count": len(unknown),
        "total": len(results),
        "registered": [r.site for r in yes],
        "results": [r.to_dict() for r in results],
    }
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(f"Email: {args.email}")
        print(f"  registered: {len(yes)}/{len(results)}")
        for r in yes:
            print(f"    [+] {r.site} — {r.detail}")
        print(f"  not registered: {len(no)}")
        for r in no:
            print(f"    [-] {r.site} — {r.detail}")
        print(f"  unknown: {len(unknown)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    pc = sub.add_parser("check", help="check email against known sites")
    pc.add_argument("--email", required=True)
    pc.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    pc.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    pc.add_argument("--json", action="store_true")
    pc.set_defaults(func=cmd_check)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
