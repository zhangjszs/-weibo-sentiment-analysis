"""性能优化回归测试：零行为变更约束。

三项优化（分词 LRU、NDJSON 监控日志、单次 SnowNLP 复用）都不得改变
情感分析结果。本文件锁定：
1. seg 缓存命中/未命中结果完全一致（含 lru 语义）；
2. log_prediction NDJSON 追加 + 旧 JSON 数组兼容读取 + 保留上限压缩；
3. custom 模式 _finalize 只调用一次 snow.analyze（行为等价）。
"""

from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.unit

CORPUS = [
    "这个产品真的很不错，推荐大家购买！",
    "质量太差了，非常失望",
    "一般般吧",
    "服了，真是无语",
    "客服态度很好，物流很快",
]


# ---------------------------------------------------------------------------
# 1. 分词缓存：结果零漂移
# ---------------------------------------------------------------------------


class TestSegCache:
    def test_enable_is_idempotent(self):
        from services.sentiment_service import seg_cache

        seg_cache.seg_cache_enable()
        seg_cache.seg_cache_enable()
        import snownlp.seg

        assert snownlp.seg.seg is seg_cache._installed_seg

    def test_cached_seg_matches_original_output(self):
        import snownlp.seg

        from services.sentiment_service import seg_cache

        seg_cache.seg_cache_enable()
        text = "这个产品真的很不错，推荐大家购买！物流很快"
        direct = seg_cache._orig_seg(text)
        cached = snownlp.seg.seg(text)
        assert list(cached) == list(direct)
        # 二次调用走缓存
        assert list(snownlp.seg.seg(text)) == list(direct)

    def test_seg_cache_clear_resets(self):
        from services.sentiment_service import seg_cache

        seg_cache.seg_cache_enable()
        seg_cache.seg_cache_clear()
        assert seg_cache.seg_cache_stats()["currsize"] == 0

    def test_analyze_results_stable_with_cache(self):
        from services.sentiment_service.strategies import SnowNLPStrategy

        strategy = SnowNLPStrategy()
        first = [strategy.analyze(t).to_dict() for t in CORPUS]
        second = [strategy.analyze(t).to_dict() for t in CORPUS]
        for a, b in zip(first, second):
            assert a["score"] == b["score"]
            assert a["label"] == b["label"]
            assert a["emotion"] == b["emotion"]


# ---------------------------------------------------------------------------
# 2. ModelMonitor NDJSON 日志
# ---------------------------------------------------------------------------


class TestMonitorNDJSON:
    @pytest.fixture
    def monitor(self, tmp_path):
        from model.model_monitor import ModelMonitor

        return ModelMonitor(model_dir=str(tmp_path))

    def test_append_and_read_back(self, monitor):
        for i in range(5):
            monitor.log_prediction(f"样本{i}", "neutral", 0.5, 0.01)
        logs = monitor._load_request_logs()
        assert len(logs) == 5
        assert logs[0]["text"] == "样本0"
        assert logs[-1]["latency"] == 0.01

    def test_stats_shape_preserved(self, monitor):
        monitor.log_prediction("文本", "positive", 0.9, 0.2)
        stats = monitor.get_request_stats()
        assert stats["total_requests"] == 1
        assert stats["average_latency"] == 0.2
        assert stats["predictions"] == {"positive": 1}
        assert len(stats["recent_requests"]) == 1

    def test_legacy_json_array_still_readable(self, monitor):
        with open(monitor.request_logs_file, "w", encoding="utf-8") as f:
            json.dump(
                [{"timestamp": "t", "text": "旧格式", "prediction": "pos",
                  "score": 0.9, "latency": 0.1}], f
            )
        logs = monitor._load_request_logs()
        assert len(logs) == 1 and logs[0]["text"] == "旧格式"

    def test_compaction_keeps_recent_entries(self, monitor):
        monitor.REQUEST_LOG_KEEP = 10
        for i in range(40):
            monitor.log_prediction(f"压缩{i}", "neg", 0.2, 0.02)
        logs = monitor._load_request_logs()
        assert monitor.REQUEST_LOG_KEEP <= len(logs) <= 20
        assert logs[-1]["text"] == "压缩39"

    def test_log_prediction_is_fast(self, monitor, tmp_path):
        """追加写必须显著快于旧全量重写（回归门禁：>10x）。"""
        import time

        # 预填到保留上限，模拟生产规模
        for i in range(monitor.REQUEST_LOG_KEEP):
            monitor.log_prediction(f"填充{i}", "neutral", 0.5, 0.01)
        t0 = time.perf_counter()
        for i in range(100):
            monitor.log_prediction(f"计时{i}", "neutral", 0.5, 0.01)
        per_call = (time.perf_counter() - t0) / 100
        assert per_call < 0.001, f"log_prediction 单次 {per_call*1e3:.2f}ms，应 <1ms"


# ---------------------------------------------------------------------------
# 3. custom 模式单次 SnowNLP 复用
# ---------------------------------------------------------------------------


class TestSingleAnalyzeFinalize:
    def test_finalize_calls_snow_analyze_once(self, monkeypatch):
        from services.sentiment_service.strategies import (
            CustomModelStrategy,
            SnowNLPStrategy,
        )

        calls = {"n": 0}
        orig = SnowNLPStrategy.analyze

        def counting(self, text):
            calls["n"] += 1
            return orig(self, text)

        monkeypatch.setattr(SnowNLPStrategy, "analyze", counting)
        cm = CustomModelStrategy()
        snow = SnowNLPStrategy()
        result = cm._finalize_single_result(
            "这个产品很不错", "neutral", 0.5, 0.01, snow, "sklearn"
        )
        assert calls["n"] == 1
        assert result.label == "negative"  # 融合自 snow_result
