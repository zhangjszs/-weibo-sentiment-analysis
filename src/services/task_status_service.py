#!/usr/bin/env python3
"""
统一任务状态查询服务
优先查询远程 Spider/NLP 服务，无法命中时回退本地 Celery 结果后端。
"""

from __future__ import annotations

import logging
from typing import Any

from celery.result import AsyncResult
from requests import HTTPError

from config.settings import Config
from services.nlp_task_service import _query_remote_task as query_nlp_remote
from services.spider_task_service import _query_remote_task as query_spider_remote
from tasks.celery_config import celery_app

logger = logging.getLogger(__name__)


class TaskStatusUnavailable(Exception):
    """任务结果后端不可用（如 Redis 连接失败）。

    AsyncResult 访问后端失败此前裸抛（redis.exceptions.ConnectionError），
    Werkzeug 渲染成 HTML 调试页 500，破坏 /api 统一 envelope 契约；统一转
    本领域异常，由路由层转 503 envelope。
    """


def _is_not_found_error(exc: Exception) -> bool:
    if not isinstance(exc, HTTPError):
        return False
    response = exc.response
    return bool(response is not None and response.status_code == 404)


def _safe_progress_int(value) -> int:
    """任务进度计数安全 coercion：bool/None/非数值串一律 0，永不抛错。"""
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        try:
            return int(float(value))
        except (TypeError, ValueError, OverflowError):
            return 0


def _clamped_progress(current, total) -> int:
    """∀ current/total：结果 ∈ [0, 100]；total<=0 或非法计数 → 0（#7806eb8 后续）。"""
    current_int = _safe_progress_int(current)
    total_int = _safe_progress_int(total)
    if total_int <= 0:
        return 0
    return max(0, min(100, int(current_int / total_int * 100)))


def _query_local_task(task_id: str) -> dict[str, Any]:
    try:
        result = AsyncResult(task_id, app=celery_app)
        state = result.state
    except Exception as exc:
        raise TaskStatusUnavailable(str(exc)) from exc
    payload: dict[str, Any] = {
        "task_id": task_id,
        "state": state,
        "progress": 0,
        "message": "",
        "result": {},
    }

    if state == "PENDING":
        payload["message"] = "任务等待中..."
    elif state == "PROGRESS":
        info = result.info or {}
        # total=0 表示任务尚未开始处理，progress 应为 0 而非除零；current>total
        # （重复计数）或负数时钳制到 [0, 100]，非法计数按 0（7806eb8 后续）
        payload["progress"] = _clamped_progress(info.get("current", 0), info.get("total", 0))
        payload["message"] = str(info.get("status", ""))
    elif state == "SUCCESS":
        payload["progress"] = 100
        payload["result"] = result.result or {}
        payload["message"] = "任务完成"
    elif state == "FAILURE":
        payload["message"] = str(result.info)

    return payload


def query_task_progress(task_id: str) -> dict[str, Any]:
    if Config.SPIDER_SERVICE_ENABLED:
        try:
            return query_spider_remote(task_id)
        except Exception as exc:
            if not _is_not_found_error(exc):
                logger.warning("Spider 远程任务状态查询失败: %s", exc)

    if Config.NLP_SERVICE_ENABLED:
        try:
            return query_nlp_remote(task_id)
        except Exception as exc:
            if not _is_not_found_error(exc):
                logger.warning("NLP 远程任务状态查询失败: %s", exc)

    return _query_local_task(task_id)
