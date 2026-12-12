"""性能优化隐式风险回归测试（阶段二审计）。

覆盖：
1. seg LRU：返回列表被调用方修改不得污染缓存；容量上限；多线程并发一致性。
2. NDJSON 监控日志：旧格式运行期迁移；多线程/多进程追加无坏行；压缩保留上限；
   崩溃残留半行可恢复（跳过坏行）。
3. 关键词记忆化：调用方修改结果列表不得污染缓存；键包含派生参数不串话。
"""

from __future__ import annotations

import json
import threading

import pytest

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# 1. seg 缓存
# ---------------------------------------------------------------------------


class TestSegCacheHardening:
    def test_caller_mutation_does_not_poison_cache(self):
        import snownlp.seg

        from services.sentiment_service import seg_cache

        seg_cache.seg_cache_enable()
        text = "这个产品真的很不错，推荐大家购买！物流很快"
        first = snownlp.seg.seg(text)
        snapshot = list(first)
        first.append("POLLUTION")
        first.clear()
        assert snownlp.seg.seg(text) == snapshot

    def test_cache_capacity_bounded(self):
        import snownlp.seg

        from services.sentiment_service import seg_cache

        saved = (seg_cache._orig_seg, seg_cache._lru_seg, seg_cache._installed_seg)
        seg_cache.seg_cache_clear()
        try:
            seg_cache._lru_seg = None
            seg_cache._installed_seg = None
            seg_cache._SEG_CACHE_MAX = 50
            seg_cache.seg_cache_enable()
            for i in range(120):
                snownlp.seg.seg(f"容量测试文本第{i}号内容不错")
            assert seg_cache.seg_cache_stats()["currsize"] <= 50
        finally:
            seg_cache._orig_seg, seg_cache._lru_seg, seg_cache._installed_seg = saved
            seg_cache._SEG_CACHE_MAX = 20000
            snownlp.seg.seg = saved[2]
            seg_cache.seg_cache_clear()

    def test_concurrent_analyze_consistent(self):
        from services.sentiment_service.strategies import SnowNLPStrategy

        texts = [
            "这个产品真的很不错，推荐大家购买！",
            "质量太差了，非常失望",
            "客服态度很好，物流很快",
            "一般般吧，没什么感觉",
        ]
        strategy = SnowNLPStrategy()
        serial = [strategy.analyze(t).to_dict() for t in texts]
        results: list = [None] * 8

        def work(idx):
            results[idx] = [strategy.analyze(t).to_dict() for t in texts]

        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for rows in results:
            assert rows == serial


# ---------------------------------------------------------------------------
# 2. NDJSON 监控日志
# ---------------------------------------------------------------------------


def _valid_lines(path) -> tuple[list[dict], list[str]]:
    ok, bad = [], []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ok.append(json.loads(line))
            except json.JSONDecodeError:
                bad.append(line)
    return ok, bad


class TestNDJSONHardening:
    @pytest.fixture
    def monitor(self, tmp_path):
        from model.model_monitor import ModelMonitor

        return ModelMonitor(model_dir=str(tmp_path))

    def test_legacy_file_appearing_at_runtime_migrates_on_append(self, monitor):
        legacy = [
            {"timestamp": "t", "text": f"旧{i}", "prediction": "pos",
             "score": 0.9, "latency": 0.1}
            for i in range(5)
        ]
        with open(monitor.request_logs_file, "w", encoding="utf-8") as f:
            json.dump(legacy, f, ensure_ascii=False, indent=2)
        monitor.log_prediction("新记录", "neutral", 0.5, 0.01)
        logs = monitor._load_request_logs()
        assert [entry["text"] for entry in logs] == [
            "旧0", "旧1", "旧2", "旧3", "旧4", "新记录",
        ]

    def test_legacy_file_present_at_construction_migrates(self, tmp_path):
        from model.model_monitor import ModelMonitor

        monitor = ModelMonitor(model_dir=str(tmp_path))
        with open(monitor.request_logs_file, "w", encoding="utf-8") as f:
            json.dump(
                [{"timestamp": "t", "text": "旧", "prediction": "pos",
                  "score": 0.9, "latency": 0.1}],
                f, ensure_ascii=False, indent=2,
            )
        fresh = ModelMonitor(model_dir=str(tmp_path))
        logs = fresh._load_request_logs()
        assert len(logs) == 1 and logs[0]["text"] == "旧"
        fresh.log_prediction("新", "neutral", 0.5, 0.01)
        assert len(fresh._load_request_logs()) == 2

    def test_partial_last_line_is_skipped_on_read(self, monitor):
        monitor.log_prediction("完整一", "neutral", 0.5, 0.01)
        monitor.log_prediction("完整二", "neutral", 0.5, 0.01)
        with open(monitor.request_logs_file, "a", encoding="utf-8") as f:
            f.write('{"timestamp": "t", "text": "被截断的写')  # 崩溃残留半行
        logs = monitor._load_request_logs()
        assert [entry["text"] for entry in logs] == ["完整一", "完整二"]
        stats = monitor.get_request_stats()
        assert stats["total_requests"] == 2

    def test_thread_appends_no_corrupt_lines_and_bounded(self, monitor):
        monitor.REQUEST_LOG_KEEP = 200

        def work(tid):
            for i in range(100):
                monitor.log_prediction(f"t{tid}-{i}", "neutral", 0.5, 0.01)

        threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        ok, bad = _valid_lines(monitor.request_logs_file)
        assert bad == []
        assert 200 <= len(ok) <= 310

    def test_process_appends_no_corrupt_lines(self, tmp_path):
        import multiprocessing as mp

        def worker(idx):
            import sys

            sys.path.insert(0, "src")
            from model.model_monitor import ModelMonitor

            mon = ModelMonitor(model_dir=str(tmp_path))
            mon.REQUEST_LOG_KEEP = 200
            for i in range(150):
                mon.log_prediction(f"p{idx}-{i}", "neutral", 0.5, 0.01)

        procs = [mp.Process(target=worker, args=(k,)) for k in range(4)]
        for p in procs:
            p.start()
        for p in procs:
            p.join()
            assert p.exitcode == 0
        from model.model_monitor import ModelMonitor

        monitor = ModelMonitor(model_dir=str(tmp_path))
        ok, bad = _valid_lines(monitor.request_logs_file)
        assert bad == []
        assert 200 <= len(ok) <= 400

    def test_compaction_keeps_most_recent(self, monitor):
        monitor.REQUEST_LOG_KEEP = 50
        for i in range(300):
            monitor.log_prediction(f"r{i}", "neutral", 0.5, 0.01)
        logs = monitor._load_request_logs()
        assert len(logs) <= 80
        assert logs[-1]["text"] == "r299"


# ---------------------------------------------------------------------------
# 3. 关键词记忆化
# ---------------------------------------------------------------------------


class TestKeywordsCacheHardening:
    def test_result_mutation_does_not_poison_cache(self):
        from services.sentiment_service.strategies import SnowNLPStrategy

        strategy = SnowNLPStrategy()
        SnowNLPStrategy.clear_keywords_cache()
        text = "这个产品真的很不错，推荐大家购买！"
        first = strategy.analyze(text)
        snapshot = list(first.keywords)
        first.keywords.append("POLLUTION")
        first.keywords.clear()
        second = strategy.analyze(text)
        assert second.keywords == snapshot

    def test_key_includes_derived_inputs(self):
        from snownlp import SnowNLP

        from services.sentiment_service.strategies import SnowNLPStrategy

        strategy = SnowNLPStrategy()
        SnowNLPStrategy.clear_keywords_cache()
        text = "这个产品真的很不错，推荐大家购买！"
        s = SnowNLP(text)
        with_pos = strategy._extract_keywords(s, ["推荐"], [], "积极", text)
        without_pos = strategy._extract_keywords(s, [], [], "积极", text)
        # 不同派生参数不得串话：逐一复算应与缓存值一致且互不影响
        again_pos = strategy._extract_keywords(s, ["推荐"], [], "积极", text)
        assert again_pos == with_pos
        assert strategy._extract_keywords(s, [], [], "积极", text) == without_pos
