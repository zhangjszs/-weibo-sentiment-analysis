"""Parity between SnowNLP's segmenter and the native Viterbi.

The Python implementation is the authority. When the extension is built,
tags and words must match it, and `SnowNLPStrategy.analyze` must return
the same result either way. A native failure has to be observable: these
tests do not accept a silent fallback (see #104).
"""

from __future__ import annotations

import logging
import random

import pytest

from services import snownlp_accel as accel

pytestmark = pytest.mark.unit

RUST = pytest.mark.skipif(not accel.rust_bridge.rust_available(), reason="weibo_core extension not built")


def _samples() -> list[str]:
    random.seed(0)
    alphabet = (
        "的一是不了人在有我他这个们中来上大为和国地到以说时要就出会可也你对"
        "生能而子那得于着下自之年过发后作里用道行所然家种事成方多经么去法学"
    )
    rare = [chr(code) for code in (0x4E00, 0x9FA5, 0x6C38, 0x9F98, 0x3400)]
    fixed = [
        "",
        " ",
        "中",
        "我们",
        "不是很好",
        "这部电影真的很棒，演员表演出色，剧情紧凑，推荐大家观看！",
        "yyds！这家店的东西太好吃了，绝绝子",
        "hello world 混合English文本123",
        "a\x1cb，你好",
        "  \t空白\u3000与，标点。",
        "，。？",
        "人工智能正在改变自然语言处理的方式尤其是情感分析这条链路",
    ]
    generated = []
    for n in (1, 2, 3, 8, 17, 40):
        for _ in range(6):
            generated.append("".join(random.choice(alphabet) for _ in range(n)))
    generated.append("".join(random.choice(alphabet) for _ in range(120)))
    generated.extend(rare)
    generated.append(rare[0] + "测试" + rare[1])
    return fixed + generated


@pytest.fixture(scope="module")
def native():
    assert accel.ensure_fast_seg()
    assert accel.using_native()
    return True


@RUST
def test_words_and_tags_match_snownlp(native):
    from snownlp.seg import segger

    model = segger.segger
    mismatches = []
    for text in _samples():
        got = accel.segment(text)
        ref = accel.original_seg(text)
        if got != ref:
            mismatches.append((text, ref, got))
            continue
        _pieces, spans = accel._split(text)
        if not spans:
            continue
        tags = accel._HAN_TAGS(spans)
        for span, tag_s in zip(spans, tags):
            ref_tags = "".join(tag for _ch, tag in model.tag(span))
            if tag_s != ref_tags:
                mismatches.append((span, ref_tags, tag_s))
    assert not mismatches, mismatches[:3]


@RUST
def test_native_path_does_not_fall_back(caplog, native):
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=accel.__name__):
        words = accel.segment("这部电影真的很棒，推荐观看")
    fallbacks = [r.getMessage() for r in caplog.records if "falling back" in r.getMessage()]
    assert words
    assert not fallbacks


@RUST
def test_analyze_matches_with_segmenter_disabled(monkeypatch, native):
    from services.sentiment_service.strategies import SnowNLPStrategy

    texts = [
        "这个产品非常好，我很喜欢！",
        "这个产品太差了，非常失望！",
        "今天天气一般。",
        "yyds！绝绝子，太棒了",
        "呵呵，你可真是太厉害了",
        "工作压力很大，感觉有点疲惫",
    ]
    strategy = SnowNLPStrategy()
    native_rows = [strategy.analyze(text).to_dict() for text in texts]

    monkeypatch.setattr(accel, "_STATE", "off")
    monkeypatch.setattr(accel._segmod, "seg", accel.original_seg)
    python_rows = [strategy.analyze(text).to_dict() for text in texts]
    assert native_rows == python_rows


def test_disabled_segment_is_the_python_reference(monkeypatch):
    monkeypatch.setattr(accel, "_STATE", "off")
    text = "你好，世界！hello"
    assert accel.segment(text) == accel.original_seg(text)


def test_ensure_is_idempotent():
    first = accel.ensure_fast_seg()
    second = accel.ensure_fast_seg()
    assert first == second
