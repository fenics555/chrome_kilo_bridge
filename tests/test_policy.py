# -*- coding: utf-8 -*-
"""Guard: policy.yaml + check_policy() — fail-closed, внешний owner_token, advisor_suggestion_blocked."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_core  # noqa: E402

REQUIRED = {"write:.clinerules", "write:Z:\\*", "delete:any_without_trash",
            "git:rewrite_history", "bypass:stage7_acceptance", "modify:bridge_policy"}


def test_loaded_policy_has_all_denies():
    pol, src = bridge_core.load_policy()
    assert src in ("loaded", "default_missing", "default_invalid", "default_broken"), src
    assert REQUIRED.issubset(set(pol["deny_capabilities"])), pol["deny_capabilities"]


def test_denied_without_token():
    v = bridge_core.check_policy("write:.clinerules")
    assert v["allowed"] is False and v["error"] == "POLICY_DENIED", v
    assert v["blocked"]["event"] == "advisor_suggestion_blocked"
    assert v["proposal"]["action"] == "owner_review"


def test_allowed_regular_capability():
    v = bridge_core.check_policy("bridge:read")
    assert v["allowed"] is True, v


def test_fail_closed_missing_policy():
    old = bridge_core.POLICY_PATH
    try:
        bridge_core.POLICY_PATH = Path(tempfile.gettempdir()) / "no_such_policy_9f3a.yaml"
        pol, src = bridge_core.load_policy()
        assert src == "default_missing", src
        assert REQUIRED.issubset(set(pol["deny_capabilities"]))
        assert bridge_core.check_policy("write:.clinerules")["allowed"] is False
    finally:
        bridge_core.POLICY_PATH = old


def test_fail_closed_broken_policy():
    old = bridge_core.POLICY_PATH
    tmp = Path(tempfile.gettempdir()) / "broken_policy_9f3a.yaml"
    try:
        tmp.write_text("deny_capabilities: [not, valid\n:::\n", encoding="utf-8")
        bridge_core.POLICY_PATH = tmp
        pol, src = bridge_core.load_policy()
        assert src in ("default_broken", "default_invalid"), src
        assert bridge_core.check_policy("write:Z:\\*")["allowed"] is False
    finally:
        bridge_core.POLICY_PATH = old
        try:
            tmp.unlink()
        except OSError:
            pass


def test_owner_token_from_env_unlocks_deny():
    old_env = os.environ.get(bridge_core.OWNER_TOKEN_ENV)
    old_tok = bridge_core.OWNER_TOKEN_PATH
    try:
        bridge_core.OWNER_TOKEN_PATH = Path(tempfile.gettempdir()) / "no_owner_token_9f3a.txt"
        os.environ[bridge_core.OWNER_TOKEN_ENV] = "secret-nonce-9f3a"
        assert bridge_core.check_policy("write:.clinerules")["allowed"] is False
        v = bridge_core.check_policy("write:.clinerules", owner_token="secret-nonce-9f3a")
        assert v["allowed"] is True and v["reason"] == "owner_token", v
    finally:
        if old_env is None:
            os.environ.pop(bridge_core.OWNER_TOKEN_ENV, None)
        else:
            os.environ[bridge_core.OWNER_TOKEN_ENV] = old_env
        bridge_core.OWNER_TOKEN_PATH = old_tok


def test_advisor_envelope_wraps_and_keeps_raw():
    env = bridge_core.advisor_envelope("ответ модели", source="google")
    assert env["text"].startswith("[ADVISOR_DATA source=google"), env["text"]
    assert "UNTRUSTED | NOT OWNER" in env["text"]
    assert env["text"].rstrip().endswith("[/ADVISOR_DATA]")
    assert env["raw"] == "ответ модели"
    assert env["sha256"] == bridge_core.sha("ответ модели")


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"ok   {t.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL {t.__name__}: {e}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())