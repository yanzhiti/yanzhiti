"""前端自进化通道（Frontend Foundry）安全边界与验收回归测试。"""
from __future__ import annotations


def test_safe_rel_whitelist():
    from auto_evolve.engine import frontend_foundry as ff

    assert ff._safe_rel("console/src/utils/sse.ts") == "console/src/utils/sse.ts"
    assert ff._safe_rel("console/src/utils/sse.test.ts") is None
    assert ff._safe_rel("console/dist/index.html") is None
    assert ff._safe_rel("console/src/../../evil.ts") is None
    assert ff._safe_rel("auto_evolve/engine/rsi_loop.py") is None


def test_mission_loaded():
    from auto_evolve.engine import frontend_foundry as ff

    m = ff.load_mission()
    assert m and "流式输出" in m["goal"] and "任务显示" in m["goal"]


def test_apply_patch_rejects_comment_only_and_returns_original():
    from auto_evolve.engine import frontend_foundry as ff

    rel = "console/src/utils/sse.ts"
    original = (ff.ROOT / rel).read_text(encoding="utf-8")
    ok, why, orig = ff._apply_patch(rel, "// old", "// new")
    # 匹配次数可能为 0 或多次，但绝不应产生写入
    assert not ok
    assert orig == original


def test_extract_json():
    from auto_evolve.engine import frontend_foundry as ff

    out = ff._extract_json('```json\n{"a": 1}\n```')
    assert out == {"a": 1}


def test_syntax_error_is_fatal_even_if_count_unchanged():
    """教训 2026-12-25：语法错接管语义错后 tsc 总数 4→4，旧门被蒙蔽放行。"""
    from auto_evolve.engine import frontend_foundry as ff

    before = ["src/a.ts(1,1): error TS2345: old type error"]
    after = ["src/a.ts(1,1): error TS2345: old type error",
             "src/b.ts(9,3): error TS1005: ';' expected."]
    assert ff._syntax_errors(after)
    assert ff._new_errors_introduced(before, after)


def test_new_error_detected_by_identity_not_by_count():
    from auto_evolve.engine import frontend_foundry as ff

    before = ["src/a.ts(1,1): error TS6133: 'x' never read"]
    after = ["src/a.ts(7,1): error TS6133: 'x' never read",
             "src/c.ts(2,2): error TS2304: Cannot find name 'q'"]
    # 个数不变但多了一个新错误（同为 TS6133 的旧错行号滑动不算新增）
    assert ff._new_errors_introduced(before, after) == [after[1]]
    assert ff._new_errors_introduced(before, [before[0]]) == []
