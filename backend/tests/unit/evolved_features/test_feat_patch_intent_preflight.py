import pytest

from auto_evolve.engine import feature_registry


SOURCE = "def target(x):\n    return x\n\ndef other(y):\n    return y\n"
INTENT = {"function": "target"}


def _call(source, patch, intent):
    return feature_registry.call("patch_intent_preflight", source, patch, intent)


def test_executable_branch_in_intent_function_continues_and_is_pure():
    patch = (
        "diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n"
        "@@ -1,2 +1,4 @@\n def target(x):\n+    if x > 0:\n+        return x + 1\n     return x\n"
    )
    snapshot = dict(source := {"mod.py": SOURCE})
    first = _call(source, patch, INTENT)
    second = _call(dict(source), patch, dict(INTENT))
    assert first == second
    assert source == snapshot
    assert first["ok"] is True
    assert first["decision"] == "continue"
    assert first["reasons"] == []
    assert "target" in first["target_functions"]


@pytest.mark.parametrize(
    "patch,intent,reason",
    [
        (
            "diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n@@ -1,2 +1,3 @@\n def target(x):\n+    # only a comment\n     return x\n",
            INTENT,
            "trivial_or_no_net_code_diff",
        ),
        ("", INTENT, "no_py_target_files"),
        (
            "diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1,2 @@\n hi\n+hello\n",
            INTENT,
            "no_py_target_files",
        ),
        (
            "diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n@@ -4,2 +4,3 @@\n def other(y):\n+    y = y + 1\n     return y\n",
            INTENT,
            "intent_function_not_modified",
        ),
    ],
)
def test_rejections_have_expected_reasons(patch, intent, reason):
    result = _call({"mod.py": SOURCE}, patch, intent)
    assert result["ok"] is False
    assert result["decision"] in ("rewrite", "discard")
    assert reason in result["reasons"]
    assert isinstance(result["target_functions"], list)
