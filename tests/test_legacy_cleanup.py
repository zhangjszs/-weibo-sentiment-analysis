#!/usr/bin/env python3
"""
旧兼容模块清理测试
"""

import pytest

pytestmark = pytest.mark.unit

from pathlib import Path


def test_legacy_get_all_data_module_is_removed():
    """旧版兼容模块 utils.getAllData 已整体删除。

    原模块只为历史 import 路径保留一个空壳（allData / commentList 两个空列表
    + 惰性 re-export）。确认无任何引用方后整体删除比保留空壳更彻底：连
    「import 期触发全量文章/评论查询」的可能性都不复存在。
    """
    legacy_path = Path("src/utils/getAllData.py")
    assert not legacy_path.exists(), f"{legacy_path} should be removed"


def test_no_module_references_removed_legacy_get_all_data():
    """确保没有源码模块再引用旧兼容路径。

    只扫描 src/：utils.getPublicData 是仍在使用的实时查询模块，其 getAllData
    函数与本测试无关——两者名字相近但路径不同。
    """
    offenders = []
    for path in Path("src").rglob("*.py"):
        content = path.read_text(encoding="utf-8")
        if "utils.getAllData" in content:
            offenders.append(str(path))
    assert not offenders, f"still referencing legacy getAllData: {offenders}"
