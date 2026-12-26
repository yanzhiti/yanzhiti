# -*- coding: utf-8 -*-
"""Tests for auto-captioning and train task management（P4 移植）。"""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import io
import json
import textwrap
import time
from urllib.error import URLError

import pytest

from yanzhiti.local_models import captioning, train_tasks


@pytest.fixture(autouse=True)
def _clean_caption_env(monkeypatch):
    for var in (
        "YANZHITI_CAPTION_BASE_URL",
        "YANZHITI_CAPTION_MODEL",
        "YANZHITI_CAPTION_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)


# ---------------------------------------------------------------------------
# captioning
# ---------------------------------------------------------------------------
class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_build_metadata_jsonl_with_fake_endpoint(tmp_path, monkeypatch):
    (tmp_path / "imgs").mkdir()
    fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
    for name in ("a.png", "b.jpg"):
        (tmp_path / "imgs" / name).write_bytes(fake_png)
    (tmp_path / "imgs" / "notes.txt").write_text("skip me", encoding="utf-8")

    calls: list[dict] = []

    class FakeClient(captioning.CaptionClient):
        def __init__(self):  # noqa: D107 - bypass config requirement
            pass

        def caption_image(self, path):
            calls.append({"name": path.name})
            if path.name == "b.jpg":
                raise captioning.CaptionError("boom")
            return f"描述 {path.name}"

    stats = __import__("asyncio").run(
        captioning.build_metadata_jsonl(
            tmp_path / "imgs",
            tmp_path / "metadata.jsonl",
            client=FakeClient(),
            concurrency=2,
        ),
    )

    assert [c["name"] for c in calls] == ["a.png", "b.jpg"]
    assert stats["captioned"] == 1
    assert stats["failed"][0]["file"] == "b.jpg"
    assert stats["skipped_count"] == 1  # notes.txt 跳过
    lines = [
        json.loads(ln)
        for ln in (tmp_path / "metadata.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert lines == [{"file": "a.png", "caption": "描述 a.png"}]


def test_missing_env_config_raises(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(captioning.CaptionError):
        __import__("asyncio").run(
            captioning.build_metadata_jsonl(
                tmp_path, tmp_path / "m.jsonl", client=None,
            ),
        )


def test_caption_client_retries_then_fails(monkeypatch, tmp_path):
    img = tmp_path / "x.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    def _fail(*args, **kwargs):
        raise URLError("down")

    monkeypatch.setattr(captioning.urllib.request, "urlopen", _fail)
    client = captioning.CaptionClient(
        base_url="http://x/v1",
        model="vl",
        max_retries=1,
        timeout=1,
    )
    with pytest.raises(captioning.CaptionError, match="caption failed"):
        client.caption_image(img)


# ---------------------------------------------------------------------------
# train tasks
# ---------------------------------------------------------------------------
STUB_CLI = textwrap.dedent(
    """
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode"); ap.add_argument("--corpus")
    ap.add_argument("--out"); ap.add_argument("--extra-flag", default="")
    args, _unknown = ap.parse_known_args()
    print(f"epoch 1 loss={0.5:.4f}", flush=True)
    print(f"epoch 2 loss={0.25:.4f}", flush=True)
    open(args.out, "w").write("ckpt")
    """
)


@pytest.fixture
def stub_cli(monkeypatch, tmp_path):
    cli = tmp_path / "stub_train_cli.py"
    cli.write_text(STUB_CLI, encoding="utf-8")
    monkeypatch.setattr(train_tasks, "TRAIN_CLI", cli)
    return cli


def test_create_task_rejects_bad_input(tmp_path):
    with pytest.raises(train_tasks.TrainTaskError, match="mode"):
        train_tasks.create_task("nope", corpus="c", out=tmp_path / "o.pt")
    with pytest.raises(train_tasks.TrainTaskError, match="corpus"):
        train_tasks.create_task(
            "lora", corpus=tmp_path / "missing.txt", out=tmp_path / "o.pt",
        )


def test_task_lifecycle_records_loss_and_settles(tmp_path, data_root, stub_cli):
    corpus = tmp_path / "corpus.txt"
    corpus.write_text("hello 训练语料\n" * 10, encoding="utf-8")
    ckpt = tmp_path / "out.pt"

    rec = train_tasks.create_task(
        mode="lora",
        corpus=corpus,
        out=ckpt,
        lora_rank=4,
        extra_args=["--extra-flag", "nf4-placeholder"],
    )
    tid = rec["task_id"]
    deadline = time.time() + 20
    status = rec["status"]
    while time.time() < deadline:
        status = train_tasks.get_task(tid)["status"]
        if status in ("done", "failed", "cancelled"):
            break
        time.sleep(0.3)
    task = train_tasks.get_task(tid)

    assert status == "done", task.get("error")
    assert task["returncode"] == 0
    assert len(task["loss_curve"]) == 2
    assert task["loss_curve"] == [0.5, 0.25]
    assert ckpt.read_text(encoding="utf-8") == "ckpt"
    assert any(t["task_id"] == tid for t in train_tasks.list_tasks())
    log_text = open(task["log"], encoding="utf-8").read()
    assert "loss=0.25" in log_text


def test_cancel_running_task(tmp_path, data_root, stub_cli):
    corpus = tmp_path / "corpus.txt"
    corpus.write_text("data\n" * 5, encoding="utf-8")
    slow_cli = stub_cli.with_name("slow_cli.py")
    slow_cli.write_text(
        "import time\nprint('loss=1.0', flush=True)\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    orig_cli = train_tasks.TRAIN_CLI
    train_tasks.TRAIN_CLI = slow_cli
    try:
        rec = train_tasks.create_task(
            mode="pretrain", corpus=corpus, out=tmp_path / "o.pt",
        )
        time.sleep(1.0)
        result = train_tasks.cancel_task(rec["task_id"])
    finally:
        train_tasks.TRAIN_CLI = orig_cli
    assert result["status"] == "cancelled"
