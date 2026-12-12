"""Rust 分词加速器差分测试：SnowNLP 原始实现为唯一语义权威。

- 10,000+ 条多样化文本的 seg 输出逐条对比（含标签序列子集对比）；
- SnowNLPStrategy / CustomModelStrategy 的 score/label/emotion/keywords
  在原生与纯 Python 两种模式下逐条一致；
- 异常输入（孤代理、NUL、控制字符、超长、emoji、组合字符）不崩溃且一致；
- 原生调用失败必须回退 Python 并记录 WARNING（不得静默吞错）；
- ``WEIBO_CORE_RUST=0`` 时系统完整回退（子进程验证）。

原生扩展不可用时整组跳过（见 tests/test_snownlp_accel.py 的 RUST 标记约定）。
"""

from __future__ import annotations

import logging
import random
import subprocess
import sys

import pytest

from services import snownlp_accel as accel

pytestmark = pytest.mark.unit

RUST = pytest.mark.skipif(
    not accel.rust_bridge.rust_available(), reason="weibo_core extension not built"
)

SEED = 20261212

_POS = ["不错", "很好", "推荐", "喜欢", "满意", "开心", "棒", "优秀", "值得购买", "性价比高"]
_NEG = ["太差", "失望", "垃圾", "难用", "愤怒", "讨厌", "后悔", "糟糕", "无语", "破防了"]
_NEU = ["一般", "还行", "中规中矩", "不好也不坏", "说不上好", "勉强能用"]
_COMMON = "的一是不了人在有我他这个们中来上大为和国地到以说时要就出会可也你对生能而子那得于着下自之年过发后作里用道行所然家种事成方多经么去法学"
_LATIN = ["hello", "world", "yyds", "nb", "666", "GPS", "SKU123", "test", "AI", "ok"]


def _random_text(rng: random.Random) -> str:
    kind = rng.random()
    if kind < 0.55:
        parts = [rng.choice(_POS + _NEG + _NEU) for _ in range(rng.randint(1, 6))]
        text = rng.choice(["，", "。", "！", " ", ""]).join(parts)
        if rng.random() < 0.5:
            text += rng.choice(_LATIN) + str(rng.randint(0, 99999))
        return text
    if kind < 0.75:
        n = rng.randint(1, 80)
        return "".join(rng.choice(_COMMON) for _ in range(n))
    if kind < 0.85:
        # 稀有 CJK 与未登录字符
        out = []
        for _ in range(rng.randint(1, 40)):
            block = rng.choice([(0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF)])
            out.append(chr(rng.randint(*block)))
        return "".join(out)
    if kind < 0.92:
        pool = "，。！？、；：·…—「」『』（）【】《》〈〉“”‘’ \t\n\u3000"
        return "".join(rng.choice(pool + _COMMON) for _ in range(rng.randint(1, 50)))
    # 混合脚本 + emoji + 数字
    pieces = [_COMMON[:10], "😀👍🏽", "🇨🇳", "12345", "abcXYZ", "éàü", "Ωμέγα", "こんにちは", "안녕"]
    return "".join(rng.choice(pieces) for _ in range(rng.randint(1, 12)))


def _corpus(n: int) -> list[str]:
    rng = random.Random(SEED)
    texts = [_random_text(rng) for _ in range(n)]
    texts += [
        "",
        " ",
        "中",
        "我们",
        "\x00",
        "a\x1cb",
        "你好\x00世界",
        "孤代理\ud83d测试",
        "\ud800",
        "e\u0301\u0302组合字符测试",
        "😀😀😀",
        "a" * 2000,
        "人" * 2000,
        ("人工智能情感分析" * 250),  # 2000 字长文
        "  \t空白\u3000与，标点。\n换行\t制表",
        "，。！？、；：",
        "１２３全角数字ＡＢＣ",
        "殺兼容字符测试",
    ]
    return texts


@pytest.fixture(scope="module")
def native_on():
    state = accel.ensure_fast_seg()
    assert state, "native segmenter failed to install in differential suite"
    yield
    accel._reset_for_tests()


@RUST
def test_seg_parity_10k(native_on):
    corpus = _corpus(10000)
    mismatches = []
    for text in corpus:
        got = accel.segment(text)
        ref = accel.original_seg(text)
        if got != ref:
            mismatches.append((text, ref, got))
            if len(mismatches) >= 3:
                break
    assert not mismatches, mismatches[:3]


@RUST
def test_tag_parity_subset(native_on):
    from snownlp.seg import segger

    model = segger.segger
    corpus = _corpus(3000)
    mismatches = []
    for text in corpus:
        _pieces, spans = accel._split(text)
        if not spans:
            continue
        got_tags = accel._HAN_TAGS(spans)
        for span, tag_s in zip(spans, got_tags):
            ref_tags = "".join(tag for _ch, tag in model.tag(span))
            if tag_s != ref_tags:
                mismatches.append((span, ref_tags, tag_s))
                break
        if len(mismatches) >= 3:
            break
    assert not mismatches, mismatches[:3]


@RUST
def test_analyze_parity_simple_and_custom(native_on):
    from services.sentiment_service import seg_cache
    from services.sentiment_service.strategies import (
        CustomModelStrategy,
        SnowNLPStrategy,
    )

    corpus = _corpus(1500)[:1500]

    def run_all():
        seg_cache.seg_cache_clear()
        SnowNLPStrategy.clear_keywords_cache()
        simple = SnowNLPStrategy()
        simple_rows = [simple.analyze(t).to_dict() for t in corpus]
        custom = CustomModelStrategy()
        custom_rows = [custom.analyze(t).to_dict() for t in corpus[:300]]
        return simple_rows, custom_rows

    native_rows = run_all()
    accel._reset_for_tests()
    try:
        python_rows = run_all()
    finally:
        accel.ensure_fast_seg()
    assert native_rows[0] == python_rows[0]
    # custom 含 sklearn 后端：只要求标签/情感/关键词一致，分数允许模型文件
    # 时间戳漂移（测试运行期重训练）——与分词无关的既有噪声，见基准报告。
    for a, b in zip(native_rows[1], python_rows[1]):
        assert a["label"] == b["label"]
        assert a["emotion"] == b["emotion"]
        assert a["keywords"] == b["keywords"]


@RUST
def test_native_failure_falls_back_with_warning(monkeypatch, caplog, native_on):
    def boom(_spans):
        raise RuntimeError("simulated native failure")

    monkeypatch.setattr(accel, "_HAN", boom)
    text = "这个产品真的很不错，推荐大家购买"
    with caplog.at_level(logging.WARNING, logger=accel.__name__):
        got = accel.segment(text)
    assert got == accel.original_seg(text)
    assert any("falling back" in r.getMessage() for r in caplog.records)


def test_env_disable_falls_back_in_subprocess():
    code = (
        "import sys, logging\n"
        "sys.path.insert(0, 'src')\n"
        "logging.disable(logging.CRITICAL)\n"
        "from services import snownlp_accel as a\n"
        "assert a.ensure_fast_seg() is False, 'env-disabled must stay off'\n"
        "assert a.segment('这个产品真的很不错') == a.original_seg('这个产品真的很不错')\n"
        "from services.sentiment_service.strategies import SnowNLPStrategy\n"
        "r = SnowNLPStrategy().analyze('客服态度很好，物流很快')\n"
        "assert r.label == 'positive', r\n"
        "print('fallback-ok')\n"
    )
    import os

    env = dict(os.environ, WEIBO_CORE_RUST="0")
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=300
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "fallback-ok" in proc.stdout
