"""snownlp 分词结果进程内缓存（零行为变更的纯性能层）。

snownlp 的 ``sentiments``/``keywords`` 都以 ``seg.seg(text)`` 开头，其 TnT/HMM
标注在纯 Python 下占单次分析 90%+ 的耗时；同一文本在批量与多次刷新中被反复
分词。这里对 ``snownlp.seg.seg`` 做同线程透明 LRU 包装：

- 输入输出完全一致（缓存的是确定性纯函数的结果），不改变任何打分/标签；
- 命中时省去整段 HMM 解码（实测 warm 路径约 14x，见 docs 性能基准）；
- 仅缓存中文分词片段，容量 50k 条，可 ``seg_cache_clear()`` 重置。
"""

from __future__ import annotations

import functools
import logging

logger = logging.getLogger(__name__)

_SEG_CACHE_MAX = 50000

_orig_seg = None
_cached_seg = None


def seg_cache_enable() -> None:
    """对 ``snownlp.seg.seg`` 安装 LRU 缓存（幂等）。"""
    global _orig_seg, _cached_seg
    if _cached_seg is not None:
        return
    import snownlp.seg

    _orig_seg = snownlp.seg.seg
    _cached_seg = functools.lru_cache(maxsize=_SEG_CACHE_MAX)(_orig_seg)
    snownlp.seg.seg = _cached_seg
    logger.debug("snownlp seg cache enabled (maxsize=%d)", _SEG_CACHE_MAX)


def seg_cache_clear() -> None:
    """清空分词缓存（测试/内存回收用）。"""
    if _cached_seg is not None:
        _cached_seg.cache_clear()


def seg_cache_stats() -> dict:
    """返回 (hits, misses, currsize) 便于观测。"""
    if _cached_seg is None:
        return {"hits": 0, "misses": 0, "currsize": 0}
    info = _cached_seg.cache_info()
    return {"hits": info.hits, "misses": info.misses, "currsize": info.currsize}
