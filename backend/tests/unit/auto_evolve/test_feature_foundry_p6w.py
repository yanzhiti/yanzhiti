# -*- coding: utf-8 -*-
"""P6-W: FeatureFoundry 触发终态落账兜底（异常/提前返回且未落账时写 error 行）。"""

import json

from auto_evolve.engine import feature_foundry as ff
from auto_evolve.engine import feature_proposal as fp


def _rows(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def test_exception_path_writes_single_error_terminal_row(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)

    def _boom(*args, **kwargs):
        raise RuntimeError("p6w simulated trigger failure")

    monkeypatch.setattr(fp, "propose_feature", _boom)
    try:
        ff.run_once(object(), round_num=8232)
        assert False, "run_once should propagate trigger exception"
    except RuntimeError as exc:
        assert "p6w simulated trigger failure" in str(exc)

    rows = _rows(ledger)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["round"] == 8232
    assert row["status"] == "error"
    assert "p6w simulated trigger failure" in row["error"]
    assert row["reason"].startswith("terminal_fallback:")
    assert isinstance(row["ts"], float)


def test_normal_path_writes_one_terminal_row_without_duplicate(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setattr(fp, "propose_feature", lambda *args, **kwargs: None)

    result = ff.run_once(object(), round_num=8244)
    assert result is None

    rows = _rows(ledger)
    assert len(rows) == 1, rows
    assert rows[0]["round"] == 8244
    assert rows[0]["status"] == "no_spec"
    assert all(r.get("status") != "error" for r in rows)
