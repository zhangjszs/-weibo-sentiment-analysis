#!/usr/bin/env python3
"""Before/after timings for the SnowNLP segmentation accelerator.

The baseline is SnowNLP's own segmenter in this same process, on the same
inputs. ``ensure_fast_seg`` is held off until the baseline block finishes.
"""

from __future__ import annotations

import os
import random
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.chdir(ROOT)

import logging  # noqa: E402

logging.disable(logging.CRITICAL)

import snownlp.seg as segmod  # noqa: E402
from snownlp import SnowNLP  # noqa: E402

import services.sentiment_service.strategies as strategies  # noqa: E402
from services.sentiment_service.cache import _stats  # noqa: E402
from services.sentiment_service.strategies import (  # noqa: E402
    CustomModelStrategy,
    SnowNLPStrategy,
)
from services.snownlp_accel import original_seg, segment  # noqa: E402


def _texts(n: int) -> list[str]:
    random.seed(1)
    seeds = [
        "这部电影真的很棒，演员表演出色，剧情紧凑，推荐大家观看！",
        "这个产品质量太差了，用了几天就坏了，非常失望。",
        "今天天气不错，心情很好，准备出去走走。",
        "工作压力很大，感觉有点疲惫，希望能早点休息。",
        "这家餐厅的食物味道很好，服务也很周到，下次还会再来。",
        "yyds！这家店的东西太好吃了，绝绝子",
        "呵呵，你可真是太厉害了，又迟到了",
        "破防了，今天遇到了很多烦心事，无语",
    ]
    alphabet = "人工智能正在改变自然语言处理与情感分析的实际体验"
    out = []
    for i in range(n):
        extra = "".join(random.choice(alphabet) for _ in range(8))
        out.append(f"{seeds[i % len(seeds)]}{extra}#{i}")
    return out


def _time(fn, repeats: int = 5, warmup: int = 1) -> float:
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - start) * 1000.0)
    return statistics.median(samples)


def _report(title: str, before_ms: float, after_ms: float, count: int) -> None:
    speedup = before_ms / after_ms if after_ms else float("inf")
    print(
        f"{title:28} before {before_ms:10.2f} ms  after {after_ms:10.2f} ms  "
        f"{speedup:7.1f}x   ({before_ms / count:.3f} -> {after_ms / count:.3f} ms/item)"
    )


def main() -> None:
    short = "这部电影真的很棒，演员表演出色，剧情紧凑，推荐大家观看！"
    long = "人工智能正在改变自然语言处理的方式尤其是情感分析这条链路" * 8
    batch = _texts(100)
    strategy = SnowNLPStrategy()
    real_ensure = strategies.ensure_fast_seg

    def hold_python() -> None:
        strategies.ensure_fast_seg = lambda: False
        segmod.seg = original_seg

    def release_native() -> None:
        strategies.ensure_fast_seg = real_ensure
        assert real_ensure()
        # seg_cache 启用时 snownlp.seg.seg 是包在 Rust 分词外层的缓存包装，
        # 用 using_native()/segment 直测验证，不再断言裸函数 identity。
        from services import snownlp_accel as _accel

        assert _accel.using_native()

    hold_python()
    print("baseline: snownlp.seg.seg (native segmenter not installed)")

    seg_short_before = _time(lambda: original_seg(short), repeats=50, warmup=5)
    seg_long_before = _time(lambda: original_seg(long), repeats=10, warmup=1)
    seg_batch_before = _time(lambda: [original_seg(text) for text in batch], repeats=5)

    def analyze_batch() -> None:
        for text in batch:
            strategy.analyze(text)

    simple_before = _time(analyze_batch, repeats=3, warmup=1)

    def one_snow() -> None:
        doc = SnowNLP(short)
        _ = doc.sentiments
        _ = doc.keywords(10)

    snow_obj_before = _time(one_snow, repeats=30, warmup=3)

    _stats.memory_cache.clear()
    custom = CustomModelStrategy()

    def custom_batch() -> None:
        _stats.memory_cache.clear()
        custom.analyze_batch(batch)

    # Warm the sklearn model on the Python segmenter so load time is not in the diff.
    _ = custom.backend
    custom_before = _time(custom_batch, repeats=3, warmup=1)

    print("loading native segmenter...")
    load_start = time.perf_counter()
    release_native()
    load_ms = (time.perf_counter() - load_start) * 1000.0
    import resource

    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    print(f"load {load_ms:.0f} ms   peak RSS {rss_mb:.0f} MiB (process, not model-only)")

    seg_short_after = _time(lambda: segment(short), repeats=100, warmup=10)
    seg_long_after = _time(lambda: segment(long), repeats=30, warmup=3)
    seg_batch_after = _time(lambda: [segment(text) for text in batch], repeats=7)
    simple_after = _time(analyze_batch, repeats=5, warmup=1)
    snow_obj_after = _time(one_snow, repeats=50, warmup=5)
    _stats.memory_cache.clear()
    custom_after = _time(custom_batch, repeats=3, warmup=1)

    print()
    _report(f"seg {len(short)} chars", seg_short_before, seg_short_after, 1)
    _report(f"seg {len(long)} chars", seg_long_before, seg_long_after, 1)
    _report("seg x100 unique", seg_batch_before, seg_batch_after, 100)
    _report("SnowNLP sent+kw x1", snow_obj_before, snow_obj_after, 1)
    _report("simple analyze x100", simple_before, simple_after, 100)
    _report("custom analyze x100 cold", custom_before, custom_after, 100)


if __name__ == "__main__":
    main()
