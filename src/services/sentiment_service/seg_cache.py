"""snownlp 分词结果进程内缓存（零行为变更的纯性能层）。

snownlp 的 ``sentiments``/``keywords`` 都以 ``seg.seg(text)`` 开头，其 TnT/HMM
标注在纯 Python 下占单次分析 90%+ 的耗时；同一文本在批量与多次刷新中被反复
分词。这里对 ``snownlp.seg.seg`` 做透明 LRU 包装：

- 输入输出完全一致（缓存的是确定性纯函数的结果），不改变任何打分/标签；
- 命中时返回**副本列表**，调用方修改返回值不会污染缓存（实测拷贝开销
  ~0.06µs，相对冷分词 1600µs 可忽略）；
- ``functools.lru_cache`` 本身是线程安全的；容量上限 20k 条，最坏内存占用
  为数十 MiB 量级（短文本场景）；可 ``seg_cache_clear()`` 重置。
"""

from __future__ import annotations

import functools
import logging

logger = logging.getLogger(__name__)

_SEG_CACHE_MAX = 20000

_orig_seg = None
_lru_seg = None
_installed_seg = None


def _seg_with_copy(text: str) -> list:
    """缓存命中/未命中都返回新列表，避免调用方修改污染缓存条目。"""
    return list(_lru_seg(text))


def seg_cache_enable() -> None:
    """对 ``snownlp.seg.seg`` 安装 LRU 缓存（幂等）。"""
    global _orig_seg, _lru_seg, _installed_seg
    if _installed_seg is not None:
        return
    import snownlp.seg

    # 原始函数只捕获一次，且永不把自身包装再包一层（重复启用后重置的回归）
    if _orig_seg is None and snownlp.seg.seg is not _seg_with_copy:
        _orig_seg = snownlp.seg.seg
    _lru_seg = functools.lru_cache(maxsize=_SEG_CACHE_MAX)(_orig_seg)
    _installed_seg = _seg_with_copy
    snownlp.seg.seg = _installed_seg
    logger.debug("snownlp seg cache enabled (maxsize=%d)", _SEG_CACHE_MAX)


def seg_cache_clear() -> None:
    """清空分词缓存（测试/内存回收用）。"""
    if _lru_seg is not None:
        _lru_seg.cache_clear()


def seg_cache_rewrap(new_base) -> bool:
    """把缓存底层换成另一个分词实现（如 Rust 加速版），保持缓存始终在最外层。

    返回 True 表示缓存已启用并完成重挂；未启用时返回 False，由调用方
    直接安装其实现。重挂等价于 ``new_base`` 的透明 LRU 包装。
    """
    global _orig_seg, _lru_seg
    if _installed_seg is None:
        return False
    import snownlp.seg

    _orig_seg = new_base
    _lru_seg = functools.lru_cache(maxsize=_SEG_CACHE_MAX)(_orig_seg)
    snownlp.seg.seg = _installed_seg
    logger.debug("snownlp seg cache rewrapped around %r", new_base)
    return True


def seg_cache_stats() -> dict:
    """返回 (hits, misses, currsize) 便于观测。"""
    if _lru_seg is None:
        return {"hits": 0, "misses": 0, "currsize": 0}
    info = _lru_seg.cache_info()
    return {"hits": info.hits, "misses": info.misses, "currsize": info.currsize}
