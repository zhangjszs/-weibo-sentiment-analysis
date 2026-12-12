"""Faster SnowNLP segmentation with identical tokens.

The stock segmenter is a pure-Python Viterbi that copies its path on every
transition. ``SnowNLP.sentiments`` and ``SnowNLP.keywords`` both spend almost
all of their time there. This module loads that same character model into
``weibo_core`` and, after a parity check, replaces ``snownlp.seg.seg``.

SnowNLP remains the semantic source. Any native failure, a disabled
``WEIBO_CORE_RUST``, or a parity miss keeps the original function.
"""

from __future__ import annotations

import array
import logging
import struct
import sys
import threading

import snownlp.seg as _segmod
from snownlp.seg import segger as _segger

from . import rust_bridge

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_STATE = "uninit"  # uninit | on | off
_HAN = None
_HAN_TAGS = None
_ORIG_SEG = _segmod.seg
_RE_ZH = _segmod.re_zh
_TAGS = {"b": 0, "m": 1, "e": 2, "s": 3, "BOS": 255}
_CHECK = (
    "这部电影真的很棒，演员表演出色，剧情紧凑，推荐大家观看！",
    "这个产品质量太差了，用了几天就坏了，非常失望。",
    "yyds！这家店的东西太好吃了",
    "你好",
    "中",
    "我们",
    "a\x1cb，你好",
    "  空白  ",
    "",
    "人工智能正在改变自然语言处理尤其是没有标点的长句" * 3,
)


def original_seg(text: str) -> list[str]:
    """The SnowNLP segmenter captured before any patch."""
    return _ORIG_SEG(text)


def using_native() -> bool:
    return _STATE == "on"


def _le(values: array.array) -> bytes:
    if sys.byteorder != "little":
        values = array.array(values.typecode, values)
        values.byteswap()
    return values.tobytes()


def _cp(ch: str) -> int:
    if ch == "":
        return 0
    if len(ch) != 1:
        raise ValueError(f"snownlp ngram key is not one character: {ch!r}")
    return ord(ch)


def _tag(tag: str) -> int:
    try:
        return _TAGS[tag]
    except KeyError as exc:
        raise ValueError(f"unexpected snownlp tag {tag!r}") from exc


def _pack_model() -> bytes:
    model = _segger.segger
    if tuple(model.status) != ("b", "m", "e", "s"):
        raise ValueError(f"unexpected status order {model.status!r}")

    def pack_uni():
        cps = array.array("I")
        tags = bytearray()
        counts = array.array("d")
        for (ch, tag), count in model.uni.d.items():
            cps.append(_cp(ch))
            tags.append(_tag(tag))
            counts.append(float(count))
        n = len(counts)
        return struct.pack("<I", n) + _le(cps) + bytes(tags) + _le(counts)

    def pack_bi():
        c1 = array.array("I")
        t1 = bytearray()
        c2 = array.array("I")
        t2 = bytearray()
        counts = array.array("d")
        for (left, right), count in model.bi.d.items():
            c1.append(_cp(left[0]))
            t1.append(_tag(left[1]))
            c2.append(_cp(right[0]))
            t2.append(_tag(right[1]))
            counts.append(float(count))
        n = len(counts)
        return (
            struct.pack("<I", n) + _le(c1) + bytes(t1) + _le(c2) + bytes(t2) + _le(counts)
        )

    def pack_tri():
        c1 = array.array("I")
        t1 = bytearray()
        c2 = array.array("I")
        t2 = bytearray()
        c3 = array.array("I")
        t3 = bytearray()
        counts = array.array("d")
        for (a, b, c), count in model.tri.d.items():
            c1.append(_cp(a[0]))
            t1.append(_tag(a[1]))
            c2.append(_cp(b[0]))
            t2.append(_tag(b[1]))
            c3.append(_cp(c[0]))
            t3.append(_tag(c[1]))
            counts.append(float(count))
        n = len(counts)
        return (
            struct.pack("<I", n)
            + _le(c1)
            + bytes(t1)
            + _le(c2)
            + bytes(t2)
            + _le(c3)
            + bytes(t3)
            + _le(counts)
        )

    header = b"WSEG" + struct.pack(
        "<B4d",
        1,
        float(model.l1),
        float(model.l2),
        float(model.l3),
        float(model.uni.total),
    )
    return header + pack_uni() + pack_bi() + pack_tri()


def _split(text: str) -> tuple[list[tuple[str, object]], list[str]]:
    """Mirror ``snownlp.seg.seg``'s Han / non-Han split, without tagging."""
    pieces: list[tuple[str, object]] = []
    spans: list[str] = []
    for part in _RE_ZH.split(text):
        part = part.strip()
        if not part:
            continue
        if _RE_ZH.match(part):
            pieces.append(("h", len(spans)))
            spans.append(part)
        else:
            for word in part.split():
                word = word.strip()
                if word:
                    pieces.append(("w", word))
    return pieces, spans


def _assemble(text: str, han_words: list[list[str]]) -> list[str]:
    pieces, spans = _split(text)
    if len(han_words) != len(spans):
        raise RuntimeError(
            f"segment_han returned {len(han_words)} spans, expected {len(spans)}"
        )
    out: list[str] = []
    for kind, value in pieces:
        if kind == "h":
            out.extend(han_words[value])
        else:
            out.append(value)
    return out


def segment(text: str) -> list[str]:
    """Segment ``text`` the way ``snownlp.seg.seg`` does."""
    if _STATE != "on" or _HAN is None:
        return _ORIG_SEG(text)
    try:
        pieces, spans = _split(text)
        if not spans:
            han_words: list[list[str]] = []
        else:
            han_words = _HAN(spans)
        if len(han_words) != len(spans):
            raise RuntimeError(
                f"segment_han returned {len(han_words)} spans, expected {len(spans)}"
            )
        out: list[str] = []
        for kind, value in pieces:
            if kind == "h":
                out.extend(han_words[value])
            else:
                out.append(value)
        return out
    except Exception as exc:
        logger.warning("weibo_core.segment_han failed, falling back: %s", exc)
        return _ORIG_SEG(text)


def _parity_ok() -> bool:
    if _HAN is None or _HAN_TAGS is None:
        return False
    model = _segger.segger
    for text in _CHECK:
        _, spans = _split(text)
        try:
            han_words = _HAN(spans) if spans else []
            got_tags = _HAN_TAGS(spans) if spans else []
        except Exception:
            return False
        try:
            assembled = _assemble(text, han_words)
        except Exception:
            return False
        if assembled != _ORIG_SEG(text):
            return False
        if len(got_tags) != len(spans):
            return False
        for span, tags in zip(spans, got_tags):
            ref = "".join(tag for _ch, tag in model.tag(span))
            if tags != ref:
                return False
    return True


def ensure_fast_seg() -> bool:
    """Load the native segmenter once. False means SnowNLP's own seg stays."""
    global _STATE, _HAN, _HAN_TAGS
    if _STATE == "on":
        return True
    if _STATE == "off":
        return False
    with _LOCK:
        if _STATE == "on":
            return True
        if _STATE == "off":
            return False
        han = rust_bridge.rust_entrypoint("segment_han")
        tags = rust_bridge.rust_entrypoint("segment_han_tags")
        load = rust_bridge.rust_entrypoint("load_seg_model")
        if han is None or tags is None or load is None:
            _STATE = "off"
            return False
        try:
            load(_pack_model())
        except Exception as exc:
            logger.warning("weibo_core.load_seg_model failed, falling back: %s", exc)
            _STATE = "off"
            return False
        _HAN = han
        _HAN_TAGS = tags
        if not _parity_ok():
            logger.warning(
                "snownlp accel parity check failed; keeping the Python segmenter"
            )
            _HAN = None
            _HAN_TAGS = None
            _STATE = "off"
            return False
        _STATE = "on"
        # 若进程内 seg 缓存已启用，让它包在 Rust 分词外层（缓存仍在最外层）；
        # 未启用时直接安装，与原行为一致。延迟导入避免循环依赖。
        try:
            from .sentiment_service.seg_cache import seg_cache_rewrap

            rewrapped = seg_cache_rewrap(segment)
        except Exception:  # pragma: no cover - 缓存模块不可用时直装
            rewrapped = False
        if not rewrapped:
            _segmod.seg = segment
        return True


def _reset_for_tests() -> None:
    """Drop the native segmenter so a test can re-run installation."""
    global _STATE, _HAN, _HAN_TAGS
    with _LOCK:
        _STATE = "uninit"
        _HAN = None
        _HAN_TAGS = None
        try:
            from .sentiment_service.seg_cache import seg_cache_rewrap

            rewrapped = seg_cache_rewrap(_ORIG_SEG)
        except Exception:  # pragma: no cover
            rewrapped = False
        if not rewrapped:
            _segmod.seg = _ORIG_SEG
