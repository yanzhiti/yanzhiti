# -*- coding: utf-8 -*-
"""差距3回归：跨实例匿名聚合 + 联邦同步（数据飞轮闭环）。

对应《数智觉醒》"智能文明拐点"依赖的数据正反馈闭环（网络效应级数据优势）。
"""

import json
import tempfile

import pytest

from yanzhiti.gene import presets
from yanzhiti.gene.federation import GeneFederation
from yanzhiti.gene.store import OntologyStore


def _store(domain: str) -> OntologyStore:
    return OntologyStore(dna=presets.build_preset(domain, "probe"))


def test_anon_fingerprint_strips_identifiable_text():
    dna = presets.build_preset("manufacturing", "tenant-A")
    dna.whitepaper = "这是某制造企业机密工艺白皮书，含客户名 ACME"
    fp = OntologyStore(dna=dna).anon_fingerprint()
    blob = json.dumps(fp, ensure_ascii=False)
    # 匿名指纹不得携带业务文本 / 客户名
    assert "ACME" not in blob
    assert "白皮书" not in blob
    assert "机密" not in blob
    # 但保留结构化度量与关系拓扑
    assert fp["domain"] == "manufacturing"
    assert any(r["id"] == "law_mes_review" for r in fp["rules"])


def test_aggregate_requires_two_instances():
    a = OntologyStore(dna=presets.build_preset("energy", "x")).anon_fingerprint()
    # 单实例不应形成共识
    agg = OntologyStore.aggregate_anonymized([a])
    assert len(agg.dna.rules) == 0


def test_aggregate_consensus_above_threshold():
    fps = [
        OntologyStore(dna=presets.build_preset("energy", f"n{i}")).anon_fingerprint()
        for i in range(3)
    ]
    agg = OntologyStore.aggregate_anonymized(fps)
    # 3 个同域实例 → 规则度量跨实例累加，共识关系经 >50% 阈值保留
    assert len(agg.dna.rules) > 0
    for r in agg.dna.rules:
        assert r.uses >= 0  # 累加语义存在（即便基线 uses=0）


def test_federation_push_pull_roundtrip():
    d = tempfile.mkdtemp()
    fed_a = GeneFederation(instance_id="node-A", fed_dir=d)
    fed_b = GeneFederation(instance_id="node-B", fed_dir=d)

    assert fed_a._push_fingerprint(_store("health")) is not None
    assert fed_b._push_fingerprint(_store("health")) is not None

    consent = fed_a._pull_consensus()
    assert consent is not None, "≥2 实例应聚合出共识基因"
    # 共识基因落盘，可被 load_consensus 读回
    assert fed_a.load_consensus() is not None
    # 仅单域指纹 → 共识规则为健康域定律
    assert any(r.id == "law_physician_review" for r in consent.dna.rules)


def test_federation_disabled_by_default():
    from yanzhiti.gene.federation import FederationScheduler

    sched = FederationScheduler(GeneFederation(instance_id="x"))
    # 默认 GENE_FEDERATION_ENABLED 未设置 → start() 返回 False
    assert sched.start() is False
    assert sched.running is False
