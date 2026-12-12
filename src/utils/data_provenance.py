"""Data provenance utilities for analysis responses.

Provides structured metadata constructors (``real_meta``, ``demo_meta``,
``experimental_meta``) that every analysis API must include in its response
as a ``meta`` field.  This makes it possible for consumers to distinguish
production-grade real data from demo/simulated data and experimental
features at a glance.

Typical usage::

    from utils.data_provenance import real_meta

    @bp.route("/analysis")
    def analysis():
        data = {...}
        meta = real_meta(topic="test", data_count=42, time_range=(start, end))
        return ok({"data": data, "meta": meta.to_dict()})
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

# Default model identity — populated from the running config or fallback.
_DEFAULT_MODEL_NAME = os.getenv("ANALYSIS_MODEL_NAME", "snownlp + rule-based")
_DEFAULT_MODEL_VERSION = os.getenv("ANALYSIS_MODEL_VERSION", "1.0")
_DEFAULT_SOURCE_NAME = os.getenv("ANALYSIS_SOURCE_NAME", "weibo")


class AnalysisMeta:
    """Immutable metadata attached to every analysis response.

    Fields are read-only once constructed; serialisation is handled by
    :meth:`to_dict`.
    """

    __slots__ = (
        "source_type",
        "source_name",
        "is_demo",
        "model_name",
        "model_version",
        "time_range",
        "data_count",
        "generated_at",
        "limitations",
    )

    def __init__(
        self,
        *,
        source_type: str,
        source_name: str,
        is_demo: bool,
        model_name: str,
        model_version: str,
        time_range: tuple[datetime, datetime],
        data_count: int,
        generated_at: datetime,
        limitations: list[str],
    ) -> None:
        for k, v in {
            "source_type": source_type,
            "source_name": source_name,
            "model_name": model_name,
            "model_version": model_version,
            "time_range": time_range,
        }.items():
            object.__setattr__(self, k, v)

        object.__setattr__(self, "is_demo", is_demo)
        object.__setattr__(self, "data_count", data_count)
        object.__setattr__(self, "generated_at", generated_at)
        object.__setattr__(self, "limitations", limitations)

    def __setattr__(self, name, value):
        raise AttributeError(f"AnalysisMeta is immutable: cannot set {name}")

    def to_dict(self) -> dict:
        start, end = self.time_range
        return {
            "source_type": self.source_type,
            "source_name": self.source_name,
            "is_demo": self.is_demo,
            "model_name": self.model_name,
            "model_version": self.model_version,
            "time_range": {
                "start": start.isoformat() if start else None,
                "end": end.isoformat() if end else None,
            },
            "data_count": self.data_count,
            "generated_at": self.generated_at.isoformat(),
            "limitations": list(self.limitations),
        }


def derive_time_range(
    items: Iterable[Any],
    *keys: str,
) -> tuple[datetime, datetime]:
    """从记录列表推导 ``(start, end)`` 时间窗。

    依次尝试 *keys* 中的字段名，取所有可解析时间的最小/最大值。
    解析不出任何时间时退化为「当前时刻」窗口——合成数据与无时间粒度的
    采集载荷都没有更细的时间信息，以当前时刻表示其采集时点。

    provenance 契约要求 ``data_count > 0`` 时必须给出 ``time_range``，
    各 API 端点据此声明本次响应的数据窗口。
    """
    parsed: list[datetime] = []
    for item in items:
        raw: Any = None
        if isinstance(item, dict):
            for key in keys:
                if item.get(key):
                    raw = item[key]
                    break
        elif isinstance(item, (datetime, str)):
            raw = item
        if raw is None:
            continue
        if isinstance(raw, str):
            try:
                raw = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                continue
        if not isinstance(raw, datetime):
            continue
        parsed.append(raw if raw.tzinfo is not None else raw.replace(tzinfo=UTC))
    if not parsed:
        now = datetime.now(UTC)
        return (now, now)
    return (min(parsed), max(parsed))


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------
#

def _now() -> datetime:
    return datetime.now(UTC)


def _validate(
    *,
    data_count: int,
    time_range: tuple[datetime, datetime] | None,
) -> None:
    """Raise ``ValueError`` if the common provenance invariants are violated."""
    if isinstance(data_count, bool) or not isinstance(data_count, int) or data_count < 0:
        raise ValueError(f"data_count must be a non-negative integer, got {data_count!r}")
    if time_range is not None:
        if not isinstance(time_range, (tuple, list)) or len(time_range) != 2:
            raise ValueError(
                f"time_range must be a (start, end) tuple, got {time_range!r}"
            )
        start, end = time_range
        for endpoint in (start, end):
            if endpoint is not None and not isinstance(endpoint, datetime):
                raise ValueError(
                    f"time_range endpoints must be datetime or None, got {time_range!r}"
                )
        if start is not None and end is not None:
            try:
                reversed_range = start > end
            except TypeError:  # naive 与 aware 混排不可比较，同样视为非法窗口
                reversed_range = True
            if reversed_range:
                raise ValueError(f"time_range start must not exceed end, got {time_range!r}")
    elif data_count > 0:
        raise ValueError("time_range is required when data_count > 0")


# ---------------------------------------------------------------------------
# Public constructors
# ---------------------------------------------------------------------------


def real_meta(
    topic: str,
    data_count: int,
    time_range: tuple[datetime, datetime] | None = None,
    *,
    source_name: str = _DEFAULT_SOURCE_NAME,
    model_name: str = _DEFAULT_MODEL_NAME,
    model_version: str = _DEFAULT_MODEL_VERSION,
    limitations: list[str] | None = None,
    generated_at: datetime | None = None,
) -> AnalysisMeta:
    """Build provenance metadata for **real / production** data.

    *topic* is a human-readable label (not validated against any schema).
    *data_count* is the number of data points that contributed to the analysis.
    *time_range* is the (start, end) datetime window covered by the data.

    Real data never carries ``is_demo=True`` and has no default limitations.
    """
    _validate(data_count=data_count, time_range=time_range)
    return AnalysisMeta(
        source_type="real",
        source_name=source_name,
        is_demo=False,
        model_name=model_name,
        model_version=model_version,
        time_range=time_range or (None, None),
        data_count=data_count,
        generated_at=generated_at or _now(),
        limitations=limitations or [],
    )


def demo_meta(
    topic: str,
    data_count: int,
    time_range: tuple[datetime, datetime] | None = None,
    *,
    source_name: str = _DEFAULT_SOURCE_NAME,
    model_name: str = _DEFAULT_MODEL_NAME,
    model_version: str = _DEFAULT_MODEL_VERSION,
    limitations: list[str] | None = None,
    generated_at: datetime | None = None,
) -> AnalysisMeta:
    """Build provenance metadata for **demo / simulated** data.

    Demo data always carries ``is_demo=True`` and a default disclaimer in
    *limitations* unless overridden.
    """
    _validate(data_count=data_count, time_range=time_range)
    default_limitations = limitations or [
        "演示数据：此数据为模拟生成，不代表真实分析结果。"
    ]
    return AnalysisMeta(
        source_type="demo",
        source_name=source_name,
        is_demo=True,
        model_name=model_name,
        model_version=model_version,
        time_range=time_range or (None, None),
        data_count=data_count,
        generated_at=generated_at or _now(),
        limitations=default_limitations,
    )


def provenance_response(
    data: dict | None,
    meta: AnalysisMeta,
    *,
    msg: str = "success",
    code: int = 200,
):
    """Wrap ``ok()`` with provenance metadata.

    返回单个 ``Response``（HTTP 状态已设为 ``code``），调用方可直接
    ``return provenance_response(...)``，也可再拼 ``, 200``——两种写法都合法。
    之前返回 ``(Response, code)`` 元组，调用方再拼 ``, 200`` 会形成嵌套元组，
    Flask 直接 500（HTML），故收敛为单 Response。
    """
    # Late import to avoid circular dependency at module level.
    from utils.api_response import ok as _ok

    payload = {"meta": meta.to_dict()}
    if data is not None:
        payload["data"] = data
    response = _ok(payload, msg=msg, code=code)
    response.status_code = code
    return response


def experimental_meta(
    topic: str,
    data_count: int,
    time_range: tuple[datetime, datetime] | None = None,
    *,
    source_name: str = _DEFAULT_SOURCE_NAME,
    model_name: str = _DEFAULT_MODEL_NAME,
    model_version: str = _DEFAULT_MODEL_VERSION,
    limitations: list[str] | None = None,
    generated_at: datetime | None = None,
) -> AnalysisMeta:
    """Build provenance metadata for **experimental** features.

    Experimental results carry ``source_type=experimental`` and a default
    disclaimer that the capability is not stable.  *source_name* should
    identify the experimental platform or model.
    """
    _validate(data_count=data_count, time_range=time_range)
    default_limitations = limitations or [
        "实验能力：此分析来自实验性功能，数据完整性和准确率不保证。"
    ]
    return AnalysisMeta(
        source_type="experimental",
        source_name=source_name,
        is_demo=False,
        model_name=model_name,
        model_version=model_version,
        time_range=time_range or (None, None),
        data_count=data_count,
        generated_at=generated_at or _now(),
        limitations=default_limitations,
    )
