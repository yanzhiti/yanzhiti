# -*- coding: utf-8 -*-
"""kb_import package tests: pii / parsers / extractor / writer."""

from pathlib import Path

import pytest

from yanzhiti.kb_import import (
    commit_entries,
    detect_type,
    extract_candidates,
    mask_pii,
    pack_root,
    parse_content,
)

# ── PII ──────────────────────────────────────────────────────────────


def test_mask_phone():
    masked, hits = mask_pii("请联系 13812345678 客服")
    assert "13812345678" not in masked
    assert "[手机号]" in masked
    assert hits == 1


def test_mask_id_card_and_email():
    masked, hits = mask_pii("证件110101199003078515 邮箱 a@b.com")
    assert "110101199003078515" not in masked
    assert "a@b.com" not in masked
    assert "[证件号]" in masked and "[邮箱]" in masked
    assert hits == 2


def test_mask_wechat():
    masked, _ = mask_pii("加微信：abc_12345")
    assert "abc_12345" not in masked
    assert "[微信号]" in masked


def test_mask_clean_text_no_hits():
    masked, hits = mask_pii("这件衣服有XL码吗")
    assert masked == "这件衣服有XL码吗"
    assert hits == 0


# ── parsers ──────────────────────────────────────────────────────────


DIALOGUE_TXT = """客户: 这件外套有黑色M码吗？
客服: 有的，黑色M码现货，48小时内发货。
客户: 发顺丰吗 多少钱运费？
客服: 满99元包邮，不满收8元，默认中通可留言改顺丰。
在吗
"""


def test_detect_types():
    assert detect_type("chat.csv", "") == "csv"
    assert detect_type("faq.md", "") == "md_faq"
    assert detect_type("dump.txt", DIALOGUE_TXT) == "txt_dialogue"


def test_parse_txt_dialogue_pairs():
    segments = parse_content("dump.txt", DIALOGUE_TXT)
    speakers = [s.kind for s in segments]
    assert speakers.count("customer") >= 2
    assert speakers.count("agent") >= 2
    assert any("黑色M码" in s.text for s in segments if s.kind == "customer")


def test_parse_csv_with_headers():
    csv_content = "问题,答案\n怎么退货？,签收后7天内可无理由退货。\n"
    segments = parse_content("qa.csv", csv_content)
    assert len(segments) == 2
    assert segments[0].kind == "customer"
    assert "退货" in segments[0].text


FAQ_MD = """## 怎么开发票？
下单后联系客服提供抬头即可，电子发票24小时内开出。

### Q: 支持七天无理由吗？
A: 支持，吊牌完整不影响二次销售。
"""


def test_parse_md_faq_headings():
    segments = parse_content("faq.md", FAQ_MD)
    assert len(segments) == 2
    assert all(s.kind == "faq" for s in segments)
    assert any("发票" in s.text for s in segments)


# ── extractor ────────────────────────────────────────────────────────


def test_extract_from_dialogue():
    segments = parse_content("dump.txt", DIALOGUE_TXT)
    cands = extract_candidates(segments)
    assert len(cands) >= 2
    q1 = cands[0]
    assert "M码" in q1.question
    assert "发货" in q1.answer or "现货" in q1.answer
    assert q1.confidence in ("高", "中", "需复核")


def test_smalltalk_dropped():
    segments = parse_content("dump.txt", "客户: 在吗\n客服: 在的亲\n")
    assert extract_candidates(segments) == []


def test_pii_masked_in_candidates():
    content = (
        "客户: 可以发到 13912345678 这个手机吗？\n客服: 可以的，下单备注手机号即可。\n"
    )
    cands = extract_candidates(parse_content("x.txt", content))
    assert len(cands) == 1
    assert "13912345678" not in cands[0].question


def test_boundary_answer_flagged():
    content = "客户: 这个什么时候能到货呢？\n客服: 这个不确定，需要核实一下仓库。\n"
    cands = extract_candidates(parse_content("x.txt", content))
    assert len(cands) == 1
    assert cands[0].confidence == "需复核"
    assert cands[0].boundary


def test_duplicate_questions_merged():
    content = (
        "客户: 运费多少钱？\n客服: 满99包邮。\n"
        "客户: 运费多少钱？\n客服: 满99元包邮哦，偏远地区除外，具体以结算页为准。\n"
    )
    cands = extract_candidates(parse_content("x.txt", content))
    assert len(cands) == 1
    assert "偏远地区" in cands[0].answer


# ── writer ───────────────────────────────────────────────────────────


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "yanzhiti.constant.WORKING_DIR", tmp_path / "working", raising=False
    )
    return tmp_path / "working"


def test_pack_root_sanitized(workdir):
    root = pack_root("我的/包:测试")
    assert ":" not in root.name
    assert root.parent.name == "knowledge-pack"


def test_commit_writes_entries_and_tests(workdir):
    from yanzhiti.kb_import import CandidateQA

    entries = [
        CandidateQA(
            question="怎么退货？", answer="签收7天内无理由退货。", source="csv#row2"
        ),
        CandidateQA(
            question="发什么快递？",
            answer="默认中通。",
            boundary="偏远地区不发包邮",
            confidence="需复核",
        ),
    ]
    result = commit_entries(entries, pack="电商客服")
    assert result["committed"] == 2
    kb_file = Path(result["pack_root"]) / "知识条目" / "通用.md"
    test_file = Path(result["pack_root"]) / "测试集" / "标准问答.md"
    text = kb_file.read_text(encoding="utf-8")
    assert "标准答案: 签收7天内无理由退货。" in text
    assert "置信度: 需复核" in text
    assert "- Q: 怎么退货？" in test_file.read_text(encoding="utf-8")


def test_commit_is_idempotent_on_duplicates(workdir):
    from yanzhiti.kb_import import CandidateQA

    entry = [CandidateQA(question="怎么退款？", answer="1-3天原路退回。")]
    first = commit_entries(entry, pack="p1")
    second = commit_entries(entry, pack="p1")
    assert first["committed"] == 1
    assert second["committed"] == 0
    assert second["skipped_duplicate"] == 1
