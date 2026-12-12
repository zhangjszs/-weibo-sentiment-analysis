#!/usr/bin/env python3
"""
爬虫管理 API
功能：提供爬虫概览、同步爬取、日志查询等接口
"""

import logging
import os
import threading
from datetime import datetime

from flask import Blueprint
from requests import RequestException
from sqlalchemy.exc import SQLAlchemyError

from config.settings import Config
from repositories.article_repository import ArticleRepository
from repositories.comment_repository import CommentRepository
from repositories.user_repository import UserRepository
from services.spider_task_service import query_spider_task_progress, submit_spider_task
from utils.api_response import error, ok
from utils.authz import admin_required
from utils.request_validation import get_bounded_str, get_int_arg, get_json_body

from ._shared import API_PREFIX

logger = logging.getLogger(__name__)

spider_bp = Blueprint("spider", __name__, url_prefix=API_PREFIX + "/spider")


def _article_repo() -> ArticleRepository:
    return ArticleRepository()


def _comment_repo() -> CommentRepository:
    return CommentRepository()


def _user_repo() -> UserRepository:
    return UserRepository()

# 爬虫任务状态（内存存储，进程级别）
_spider_state = {
    "running": False,
    "current_task": None,
    "current_task_id": None,
    "current_task_type": None,
    "last_finalized_task_id": None,
    "progress": 0,
    "message": "",
    "history": [],  # 最近的爬取记录
}
_spider_lock = threading.Lock()


def _add_history(action, status, detail="", count=0):
    """添加一条爬取历史记录"""
    record = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "action": action,
        "status": status,
        "detail": detail,
        "count": count,
    }
    with _spider_lock:
        _spider_state["history"].insert(0, record)
        # 只保留最近 50 条
        _spider_state["history"] = _spider_state["history"][:50]
    return record


def _progress_to_percent(progress_meta: dict) -> int:
    """∀ 输入：结果 ∈ [0, 100] 且不抛错（7806eb8 后续）。

    total>0 时按 current/total 计算并双向钳制；否则回退 progress 字段
    同样钳制——此前回退路径未钳制且非数值时 int() 直接抛错。
    """

    def _safe_int(value) -> int:
        if isinstance(value, bool) or value is None:
            return 0
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            try:
                return int(float(value))
            except (TypeError, ValueError, OverflowError):
                return 0

    if not isinstance(progress_meta, dict):
        return 0
    total = _safe_int(progress_meta.get("total", 0))
    if total > 0:
        current = _safe_int(progress_meta.get("current", 0))
        return max(0, min(100, int((current / total) * 100)))
    return max(0, min(100, _safe_int(progress_meta.get("progress", 0))))


def _extract_result_count(result: dict) -> int:
    if not isinstance(result, dict):
        return 0
    return int(
        result.get("imported")
        or result.get("total_articles")
        or result.get("processed_articles")
        or result.get("total_comments_pages")
        or 0
    )


def dispatch_spider_task(
    crawl_type: str, keyword: str = "", page_num: int = 3, article_limit: int = 50
):
    return submit_spider_task(
        crawl_type=crawl_type,
        keyword=keyword,
        page_num=page_num,
        article_limit=article_limit,
    )


def register_submitted_task(dispatch_result: dict) -> None:
    with _spider_lock:
        _spider_state["running"] = True
        _spider_state["current_task"] = dispatch_result["task_label"]
        _spider_state["current_task_type"] = dispatch_result["crawl_type"]
        _spider_state["current_task_id"] = dispatch_result["task_id"]
        _spider_state["progress"] = 0
        _spider_state["message"] = "任务已提交，等待执行..."


def _apply_in_progress_state(result: dict, state: str) -> None:
    """Apply PENDING or PROGRESS state to spider state."""
    _spider_state["running"] = True
    progress_meta = result.get("progress", {}) if state == "PROGRESS" else {}
    _spider_state["progress"] = (
        _progress_to_percent(progress_meta) if state == "PROGRESS" else 0
    )
    _spider_state["message"] = (
        progress_meta.get("status") if isinstance(progress_meta, dict) else ""
    ) or result.get("status", "任务执行中...")


def _finalize_task(task_id: str, result: dict, final_status: str) -> None:
    """Record history for a finished task if not already finalized."""
    if _spider_state.get("last_finalized_task_id") == task_id:
        return

    task_label = _spider_state.get("current_task") or "爬虫任务"
    if final_status == "success":
        task_result = result.get("result", {})
        _add_history(
            task_label,
            "success",
            f"task_id={task_id}",
            _extract_result_count(task_result),
        )
    else:
        error_msg = result.get("error", "任务失败")
        _add_history(
            task_label,
            "error",
            f"task_id={task_id}: {error_msg}",
            0,
        )

    _spider_state["last_finalized_task_id"] = task_id


def _clear_current_task() -> None:
    """Clear all current-task fields in spider state."""
    _spider_state["current_task_id"] = None
    _spider_state["current_task_type"] = None
    _spider_state["current_task"] = None


def _apply_success_state(task_id: str, result: dict) -> None:
    """Apply SUCCESS state to spider state."""
    _spider_state["running"] = False
    _spider_state["progress"] = 100
    _spider_state["message"] = "任务完成"
    _finalize_task(task_id, result, "success")
    _clear_current_task()


def _apply_failure_state(task_id: str, result: dict) -> None:
    """Apply FAILURE state to spider state."""
    _spider_state["running"] = False
    _spider_state["progress"] = 0
    _spider_state["message"] = str(result.get("error", "任务失败"))
    _finalize_task(task_id, result, "failure")
    _clear_current_task()


_STATE_HANDLERS = {
    "PENDING": lambda _task_id, result: _apply_in_progress_state(result, "PENDING"),
    "PROGRESS": lambda _task_id, result: _apply_in_progress_state(result, "PROGRESS"),
    "SUCCESS": _apply_success_state,
    "FAILURE": _apply_failure_state,
}


def _refresh_task_state() -> None:
    task_id = _spider_state.get("current_task_id")
    if not task_id:
        return

    try:
        result = query_spider_task_progress(task_id)
    except (RequestException, SQLAlchemyError, OSError) as e:
        logger.warning("查询任务状态失败: task_id=%s, error=%s", task_id, e)
        return

    state = result.get("state")
    handler = _STATE_HANDLERS.get(state)
    if handler:
        handler(task_id, result)


def _query_table_count(table_name: str) -> int:
    """Return the row count for *table_name*, or 0 on failure."""
    try:
        if table_name == "article":
            return _article_repo().count_total()
        elif table_name == "comments":
            return _comment_repo().count_total()
        elif table_name == "user":
            return _user_repo().count_total()
        else:
            return 0
    except Exception as e:
        logger.debug("查询 %s 数量失败: %s", table_name, e)
        return 0


def _query_latest_time(table_name: str, fallback: str = "暂无数据") -> str:
    """Return the latest `created_at` value for *table_name*."""
    try:
        if table_name == "article":
            latest_time = _article_repo().get_latest_update_time()
            return str(latest_time) if latest_time else fallback
        elif table_name == "comments":
            latest_time = _comment_repo().count_by_date_range()
            if latest_time:
                latest_entry = latest_time[-1] if latest_time else None
                return str(latest_entry.get("created_at")) if latest_entry else fallback
            return fallback
        else:
            return fallback
    except Exception as e:
        logger.debug("查询 %s 最新时间失败: %s", table_name, e)
        return fallback


def _query_daily_trend(table_name: str) -> list[dict]:
    """Return the 7-day daily count trend for *table_name*."""
    try:
        if table_name == "article":
            return _article_repo().count_by_date_range()
        elif table_name == "comments":
            return _comment_repo().get_recent_trend(days=7)
        else:
            return []
    except Exception as e:
        logger.debug("查询 %s 每日趋势失败: %s", table_name, e)
        return []


def _build_overview_response() -> dict:
    """Build the full overview payload (DB stats + spider state)."""
    return {
        "articleCount": _query_table_count("article"),
        "commentCount": _query_table_count("comments"),
        "userCount": _query_table_count("user"),
        "latestArticleTime": _query_latest_time("article"),
        "latestCommentTime": _query_latest_time("comments"),
        "isRunning": _spider_state["running"],
        "currentTask": _spider_state["current_task"],
        "currentTaskId": _spider_state["current_task_id"],
        "progress": _spider_state["progress"],
        "message": _spider_state["message"],
        "dailyTrend": _query_daily_trend("article"),
        "commentTrend": _query_daily_trend("comments"),
        "history": _spider_state["history"][:20],
    }


@spider_bp.route("/overview", methods=["GET"])
@admin_required
def spider_overview():
    """获取爬虫概览数据：文章/评论/用户总数、最近文章时间等"""
    try:
        _refresh_task_state()
        return ok(_build_overview_response()), 200
    except SQLAlchemyError as e:
        logger.error("获取爬虫概览失败 (DB): %s", e)
        return error(f"获取概览失败: {e}", code=500), 500
    except OSError as e:
        logger.error("获取爬虫概览失败 (IO): %s", e)
        return error(f"获取概览失败: {e}", code=500), 500


@spider_bp.route("/crawl", methods=["POST"])
@admin_required
def spider_crawl():
    """
    触发异步爬取任务（统一通过 Celery 编排）
    Body:
        type: 'hot' | 'search' | 'comments'
        keyword: 搜索关键词（type=search 时必填）
        pageNum: 爬取页数（默认 3）
    """
    _refresh_task_state()

    with _spider_lock:
        if _spider_state["running"]:
            return ok(
                {
                    "currentTask": _spider_state["current_task"],
                    "progress": _spider_state["progress"],
                    "task_id": _spider_state["current_task_id"],
                },
                msg="已有爬虫任务正在运行，请等待完成",
                code=409,
            ), 409

    data = get_json_body()
    crawl_type = get_bounded_str(data.get("type", "hot"), max_length=20) or "hot"
    keyword = get_bounded_str(data.get("keyword", ""), max_length=100)
    try:
        page_num = max(1, min(int(data.get("pageNum", 3)), 10))
    except (TypeError, ValueError):
        return error("pageNum 必须为整数", code=400), 400
    try:
        article_limit = max(1, min(int(data.get("article_limit", 50)), 200))
    except (TypeError, ValueError):
        return error("article_limit 必须为整数", code=400), 400

    try:
        dispatch_result = dispatch_spider_task(
            crawl_type=crawl_type,
            keyword=keyword,
            page_num=page_num,
            article_limit=article_limit,
        )
    except ValueError as ve:
        return error(str(ve), code=400), 400
    except ConnectionError as e:
        # broker（Redis）不可用：service 层已转内建 ConnectionError（#47）
        logger.error("任务队列服务不可用: %s", e)
        return error("任务队列服务暂不可用", code=503), 503
    except (RequestException, SQLAlchemyError, OSError, RuntimeError) as e:
        logger.error("提交爬虫任务失败: %s", e)
        return error("任务提交失败", code=500), 500

    register_submitted_task(dispatch_result)

    return ok(
        {
            "type": dispatch_result["crawl_type"],
            "keyword": dispatch_result["keyword"],
            "pageNum": dispatch_result["page_num"],
            "article_limit": dispatch_result["article_limit"],
            "task_id": dispatch_result["task_id"],
            "check_url": f"/api/tasks/{dispatch_result['task_id']}/status",
        },
        msg=f"爬虫任务已提交: {dispatch_result['task_label']}",
    ), 200


@spider_bp.route("/quick-crawl", methods=["POST"])
@admin_required
def spider_quick_crawl():
    """
    快速爬取接口（仅管理员可用，与 /crawl 一致）。
    触发爬虫消耗服务端资源，未收紧前任意登录用户可调用，现已收敛为 admin。
    Body:
        type: 'hot' | 'search' | 'comments'
        keyword: 搜索关键词（type=search 时必填）
        pageNum: 爬取页数（默认 3）
    """
    _refresh_task_state()

    with _spider_lock:
        if _spider_state["running"]:
            return ok(
                {
                    "currentTask": _spider_state["current_task"],
                    "progress": _spider_state["progress"],
                },
                msg="已有爬虫任务正在运行，请等待完成",
                code=409,
            ), 409

    data = get_json_body()
    crawl_type = get_bounded_str(data.get("type", "hot"), max_length=20) or "hot"
    keyword = get_bounded_str(data.get("keyword", ""), max_length=100)
    try:
        page_num = max(1, min(int(data.get("pageNum", 3)), 10))
    except (TypeError, ValueError):
        return error("pageNum 必须为整数", code=400), 400

    try:
        dispatch_result = dispatch_spider_task(
            crawl_type=crawl_type,
            keyword=keyword,
            page_num=page_num,
        )
    except ValueError as ve:
        return error(str(ve), code=400), 400
    except ConnectionError as e:
        # broker（Redis）不可用：service 层已转内建 ConnectionError（#47）
        logger.error("任务队列服务不可用: %s", e)
        return error("任务队列服务暂不可用", code=503), 503
    except (RequestException, SQLAlchemyError, OSError, RuntimeError) as e:
        logger.error("提交快速爬虫任务失败: %s", e)
        return error("任务提交失败", code=500), 500

    register_submitted_task(dispatch_result)

    return ok(
        {
            "type": dispatch_result["crawl_type"],
            "keyword": dispatch_result.get("keyword", ""),
            "task_id": dispatch_result["task_id"],
        },
        msg=f"爬虫任务已提交: {dispatch_result['task_label']}",
    ), 200


def _read_log_tail(path: str, lines_num: int) -> list[str]:
    """Return the last *lines_num* non-empty lines from *path*."""
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            all_lines = f.readlines()
    except OSError as e:
        return [f"[读取日志失败: {path}] {e}"]

    return [line.strip() for line in all_lines[-lines_num:] if line.strip()]


@spider_bp.route("/logs", methods=["GET"])
@admin_required
def spider_logs():
    """获取爬虫运行日志（读取日志文件最近 N 行）"""
    lines_num = get_int_arg("lines", 100, min_value=1, max_value=500)

    log_paths = [
        os.path.join(Config.LOG_DIR, "app.log"),
        os.path.join(Config.BASE_DIR, "spider", "weibo_spider.log"),
    ]

    log_lines: list[str] = []
    for lp in log_paths:
        if os.path.exists(lp):
            log_lines.extend(_read_log_tail(lp, lines_num))

    # 按时间倒序（最新在前）
    log_lines.reverse()

    return ok({"logs": log_lines[:lines_num], "total": len(log_lines)}), 200


@spider_bp.route("/status", methods=["GET"])
@admin_required
def spider_status():
    """获取当前爬虫运行状态"""
    _refresh_task_state()
    return ok(
        {
            "isRunning": _spider_state["running"],
            "currentTask": _spider_state["current_task"],
            "currentTaskId": _spider_state["current_task_id"],
            "progress": _spider_state["progress"],
            "message": _spider_state["message"],
        }
    ), 200



