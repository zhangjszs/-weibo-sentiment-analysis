#!/usr/bin/env python3
"""
报告 provenance 契约测试（来源 / 数据范围 / 局限性 / 生成时间）。

依据 docs/DATA_GOVERNANCE.md 合规要求：
- #4 演示数据必须带 is_demo 标识和局限性说明
- #5 报告必须包含来源、数据范围、局限性和生成时间

本文件锁定**在用的**实现 utils.data_provenance。此前并行的
services.report_contracts（ReportMeta / build_report_meta）是同一语义的
第二套实现且无任何生产调用方，已随重复实现一并删除；通用机制本身的覆盖
仍在 tests/test_data_provenance.py。
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.unit

from utils.data_provenance import demo_meta, real_meta


def _ts(day: int) -> datetime:
    return datetime(2026, 7, day, tzinfo=UTC)


class TestReportProvenanceContract:
    """报告 meta 必须同时携带来源、数据范围、局限性与生成时间。"""

    def test_real_meta_contains_all_governance_fields(self):
        meta = real_meta(topic="AI", data_count=100, time_range=(_ts(1), _ts(8)))
        d = meta.to_dict()
        assert d["source_type"] == "real"
        assert d["data_count"] == 100
        assert d["time_range"]["start"] is not None
        assert d["time_range"]["end"] is not None
        assert isinstance(d["generated_at"], str)
        assert isinstance(d["model_version"], str)
        assert isinstance(d["limitations"], list)

    def test_demo_meta_carries_is_demo_and_limitation(self):
        """合规要求 #4：演示数据必须带 is_demo 标识和局限性说明。"""
        meta = demo_meta(topic="demo", data_count=50, time_range=(_ts(1), _ts(8)))
        d = meta.to_dict()
        assert d["source_type"] == "demo"
        assert d["is_demo"] is True
        assert len(d["limitations"]) > 0
        assert any("演示" in lim for lim in d["limitations"])

    def test_time_range_is_required_when_data_present(self):
        """有数据时必须声明数据范围——缺失即为契约违规。"""
        with pytest.raises(ValueError, match="time_range"):
            real_meta(topic="test", data_count=100, time_range=None)

    def test_empty_report_may_omit_time_range(self):
        meta = real_meta(topic="empty", data_count=0)
        d = meta.to_dict()
        assert d["data_count"] == 0
        assert d["time_range"]["start"] is None
        assert d["time_range"]["end"] is None

    def test_to_dict_key_set_is_stable(self):
        meta = real_meta(topic="x", data_count=1, time_range=(_ts(1), _ts(2)))
        assert set(meta.to_dict().keys()) == {
            "source_type",
            "source_name",
            "is_demo",
            "model_name",
            "model_version",
            "time_range",
            "data_count",
            "generated_at",
            "limitations",
        }

    def test_to_dict_time_range_structure(self):
        meta = real_meta(topic="x", data_count=1, time_range=(_ts(1), _ts(2)))
        tr = meta.to_dict()["time_range"]
        assert set(tr.keys()) == {"start", "end"}
        assert tr["start"] == _ts(1).isoformat()
        assert tr["end"] == _ts(2).isoformat()
