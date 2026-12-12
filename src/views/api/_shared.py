"""API 蓝图共享层。

本模块持有所有路由子模块共享的对象：
- ``bp``：唯一的 api 蓝图（name="api"，prefix="/api"）
- ``logger``：统一日志器（保留 "api" logger 名以兼容现有日志过滤/告警）
- 4 个 service/repo 实例：在进程内只创建一次，路由模块按引用导入。
  测试通过 ``monkeypatch.setattr(api_module.auth_service, "login", ...)``
  打补丁时，由于所有路由模块引用的是同一个实例，patch 对全部引用方生效。
- ``_require_authenticated_user``：跨 auth/user 域使用的小工具，放这里避免循环导入。
"""

import logging

from flask import Blueprint, request

from repositories.article_repository import ArticleRepository
from repositories.comment_repository import CommentRepository
from repositories.user_repository import UserRepository
from services.article_service import ArticleService
from services.auth_service import AuthService
from services.comment_service import CommentService
from utils.api_response import error
from utils.log_sanitizer import SafeLogger

logger = SafeLogger("api", logging.INFO)

API_PREFIX = "/api"

# 服务实例（进程内单例，按引用共享给各路由子模块）
article_service = ArticleService()
auth_service = AuthService()
comment_service = CommentService()
user_repo = UserRepository()


def article_repo() -> ArticleRepository:
    """每请求新建仓库实例（各路由模块以 ``_article_repo`` 别名导入，
    保持 ``monkeypatch.setattr(module, "_article_repo", ...)`` 补丁点不变。）"""
    return ArticleRepository()


def comment_repo() -> CommentRepository:
    return CommentRepository()

bp = Blueprint("api", __name__, url_prefix="/api")


def _require_authenticated_user():
    """Return the current user dict or an error response tuple."""
    user = getattr(request, "current_user", None)
    if not user:
        return None, (error("未认证", code=401), 401)
    return user, None


def _coerce_bool(value, default: bool = False) -> bool:
    """宽松布尔解析：None 回退 default，truthy 字符串集合与各路由原实现一致。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def parse_demo_mode(default: bool = False) -> bool:
    """解析 ``?demo=`` 查询参数（platform/propagation/report 路由共用）。"""
    return _coerce_bool(request.args.get("demo"), default)
