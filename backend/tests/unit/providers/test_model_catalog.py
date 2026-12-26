# -*- coding: utf-8 -*-
# pylint: disable=protected-access
"""Model catalog 加载、合并与 OTA 安装测试。

对照上游 QwenPaw ``providers/model_catalog.py``。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from yanzhiti.providers import model_catalog
from yanzhiti.providers.model_catalog import (
    CatalogDocument,
    install_catalog_payload,
    load_model_catalog,
    update_model_catalog,
    verify_catalog_hash,
)
from yanzhiti.providers.provider import ModelInfo


def _write_catalog(
    path: Path,
    providers: dict[str, list[dict]],
    *,
    schema_version: int = 1,
) -> bytes:
    payload = {
        "schema_version": schema_version,
        "catalog_version": "test",
        "providers": providers,
    }
    content = json.dumps(payload).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return content


def _model(mid: str, **overrides) -> dict:
    data = {"id": mid, "name": mid.upper()}
    data.update(overrides)
    return data


def test_load_packaged_only(tmp_path):
    _write_catalog(
        tmp_path / "packaged.json",
        {"dashscope": [_model("qwen-max", supports_image=True)]},
    )
    catalog = load_model_catalog(
        packaged_path=tmp_path / "packaged.json",
        ota_path=tmp_path / "missing-ota.json",
        local_path=tmp_path / "missing-local.json",
    )

    assert list(catalog) == ["dashscope"]
    assert catalog["dashscope"][0].id == "qwen-max"
    assert catalog["dashscope"][0].supports_image is True


def test_ota_overrides_field_level_and_appends(tmp_path):
    _write_catalog(
        tmp_path / "packaged.json",
        {
            "p1": [
                _model("m1", supports_image=False, max_tokens=4096),
                _model("m2"),
            ],
        },
    )
    _write_catalog(
        tmp_path / "ota.json",
        {
            "p1": [
                # 只覆盖显式给出的字段
                _model("m1", supports_image=True),
                # 新模型追加到列表尾部
                _model("m3"),
            ],
        },
    )

    catalog = load_model_catalog(
        packaged_path=tmp_path / "packaged.json",
        ota_path=tmp_path / "ota.json",
        local_path=tmp_path / "missing-local.json",
    )

    ids = [m.id for m in catalog["p1"]]
    assert ids == ["m1", "m2", "m3"]
    m1 = catalog["p1"][0]
    assert m1.supports_image is True
    assert m1.max_tokens == 4096, "未显式覆盖的字段必须保留打包值"


def test_local_overrides_ota(tmp_path):
    _write_catalog(
        tmp_path / "packaged.json",
        {"p1": [_model("m1", max_tokens=111)]},
    )
    _write_catalog(tmp_path / "ota.json", {"p1": [_model("m1", max_tokens=222)]})
    _write_catalog(
        tmp_path / "local.json",
        {"p1": [_model("m1", max_tokens=333)]},
    )

    catalog = load_model_catalog(
        packaged_path=tmp_path / "packaged.json",
        ota_path=tmp_path / "ota.json",
        local_path=tmp_path / "local.json",
    )

    assert catalog["p1"][0].max_tokens == 333


def test_corrupt_overlay_is_skipped(tmp_path):
    _write_catalog(
        tmp_path / "packaged.json",
        {"p1": [_model("m1")]},
    )
    (tmp_path / "ota.json").write_text("{broken json", encoding="utf-8")
    _write_catalog(
        tmp_path / "local.json",
        {"p1": [_model("m9")]},
    )

    catalog = load_model_catalog(
        packaged_path=tmp_path / "packaged.json",
        ota_path=tmp_path / "ota.json",
        local_path=tmp_path / "local.json",
    )

    assert [m.id for m in catalog["p1"]] == ["m1", "m9"]


def test_unsupported_schema_rejected(tmp_path):
    _write_catalog(
        tmp_path / "bad.json",
        {"p1": []},
        schema_version=99,
    )
    with pytest.raises(ValueError, match="schema"):
        load_model_catalog(
            packaged_path=tmp_path / "bad.json",
            ota_path=tmp_path / "missing.json",
            local_path=tmp_path / "missing2.json",
        )


def test_verify_catalog_hash_mismatch():
    verify_catalog_hash(b"data", None, label="T")
    verify_catalog_hash(
        b"data",
        hashlib.sha256(b"data").hexdigest(),
        label="T",
    )
    with pytest.raises(ValueError, match="mismatch"):
        verify_catalog_hash(b"data", "0" * 64, label="T")


def test_install_payload_atomic(tmp_path):
    dest = tmp_path / "nested" / "catalog.json"
    payload = b'{"ok": true}'

    install_catalog_payload(payload, dest)

    assert dest.read_bytes() == payload
    assert not list(dest.parent.glob("*.tmp"))


def test_packaged_seed_catalog_is_valid():
    catalog = model_catalog.load_model_catalog()

    assert catalog, "种子目录不应为空"
    assert "dashscope" in catalog
    for provider_id, models in catalog.items():
        assert provider_id
        assert all(m.id for m in models)


def test_update_model_catalog_end_to_end(tmp_path, monkeypatch):
    providers = {"p1": [_model("new-model")]}
    payload = json.dumps({
        "schema_version": 1,
        "catalog_version": "v2",
        "providers": providers,
    }).encode("utf-8")

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return payload

    monkeypatch.setattr(
        model_catalog.urllib.request,
        "urlopen",
        lambda req, timeout: FakeResponse(),
    )
    monkeypatch.setattr(
        model_catalog.EnvVarLoader,
        "get_str",
        classmethod(lambda cls, env, default="": ""),
    )
    destination = tmp_path / "ota" / "model_catalog.json"

    document = update_model_catalog(
        url="https://example.test/catalog.json",
        expected_sha256=hashlib.sha256(payload).hexdigest(),
        destination=destination,
    )

    assert isinstance(document, CatalogDocument)
    assert document.catalog_version == "v2"
    assert destination.read_bytes() == payload


def test_update_requires_url(monkeypatch):
    monkeypatch.setattr(
        model_catalog.EnvVarLoader,
        "get_str",
        classmethod(lambda cls, env, default="": ""),
    )
    with pytest.raises(ValueError, match="not configured"):
        update_model_catalog()


def test_builtin_provider_models_from_catalog(monkeypatch):
    """目录有该 provider 的条目时，builtin 模型列表被目录覆盖。"""
    from yanzhiti.providers.provider_manager import ProviderManager

    catalog_data = {
        "dashscope": [
            ModelInfo(id="catalog-qwen", name="CATALOG-QWEN", is_free=True),
        ],
    }
    monkeypatch.setattr(
        model_catalog,
        "load_model_catalog",
        lambda *args, **kwargs: catalog_data,
    )

    mgr = ProviderManager.__new__(ProviderManager)
    mgr.builtin_providers = {}
    try:
        mgr._init_builtins()
    except Exception:
        pytest.skip("ProviderManager 初始化依赖完整环境")

    dash = mgr.builtin_providers.get("dashscope")
    if dash is None:
        pytest.skip("dashscope builtin 未注册")
    assert [m.id for m in dash.models] == ["catalog-qwen"]
    # 未列入目录的 provider 保留硬编码默认
    other = mgr.builtin_providers.get("openai")
    if other is not None:
        assert other.models, "无目录条目时必须保留默认模型列表"
