"""API 蓝图统一注册入口（A3）。

``_shared.bp`` 是唯一的 api 蓝图（name="api"，prefix="/api"）；
各领域蓝图已收敛为 ``domain_bp`` 命名（alert_bp, platform_bp 等），
避免同名 ``bp`` 在 ``__init__`` 集中导入时产生 F811/覆盖。

本模块暴露 :func:`register_api` 供 ``src/app.py:create_app`` 调用，
集中完成 ``app.register_blueprint`` 与 ``csrf.exempt``。

结构约定
--------
- 所有 ``/api/*`` 蓝图位于本包内（``views/api/``）：``data_api``（数据可视化）
  与各领域 ``*_api`` / ``*_routes`` 并列，不再单独占用 ``views/data`` 包。
- ``_shared.py`` 持有共享蓝图与共享服务单例（``article_service`` /
  ``auth_service`` / ``comment_service`` / ``user_repo``）；``*_routes`` 子模块
  导入时通过 ``@bp.route`` 把路由挂到该共享蓝图上。
"""

from __future__ import annotations


def register_api(app, csrf=None):  # type: ignore[no-untyped-def]
    """统一注册所有 ``/api/*`` 蓝图并做 CSRF 豁免。

    Args:
        app: Flask 应用实例
        csrf: ``CSRFProtect`` 实例（可选），提供则对所有 API 蓝图做 ``exempt``

    Returns:
        已注册的蓝图列表（按注册顺序）
    """
    # 导入即注册路由：各 *_routes 子模块在导入时通过 @bp.route 把路由挂到
    # _shared.bp 上（共享蓝图 + 共享服务单例）。
    # isort: off
    from . import (  # noqa: F401  导入即注册路由（见上）
        auth_routes,
        data_routes,
        ml_routes,
        spider_routes,
        user_routes,
    )
    # isort: on

    from ._shared import bp as api_bp
    from .alert_api import alert_bp
    from .audit_api import audit_bp
    from .bigscreen_api import bigscreen_bp
    from .favorites_api import favorites_bp
    from .platform_api import platform_bp
    from .propagation_api import propagation_bp
    from .report_api import report_bp
    from .spider_api import spider_bp
    from .v1_analysis import v1_analysis_bp

    # 数据蓝图导入失败不再静默跳过——ImportError 打 ERROR 日志后降级，
    # 其他异常直接抛给 create_app fail-fast，避免整组接口消失无告警。
    try:
        from views.api.data_api import db as data_bp
    except ImportError as exc:  # pragma: no cover - 缺失依赖时降级为不注册
        import logging as _logging

        _logging.getLogger(__name__).exception("数据蓝图导入失败，已跳过注册: %s", exc)
        data_bp = None

    # 注册顺序保持与原 src/app.py 一致，便于 diff 与日志比对
    blueprints = [
        api_bp,
        data_bp,
        spider_bp,
        alert_bp,
        propagation_bp,
        report_bp,
        platform_bp,
        favorites_bp,
        audit_bp,
        bigscreen_bp,
        v1_analysis_bp,
    ]
    # 过滤 None（data_bp 导入失败时）
    blueprints = [bp for bp in blueprints if bp is not None]

    registered = []
    for bp in blueprints:
        # 避免在同一进程内重复注册同一 name（测试中 create_app 多次调用）
        if bp.name in app.blueprints:
            # 已注册则仅确保 CSRF 豁免
            if csrf is not None:
                try:
                    csrf.exempt(bp)
                except Exception:
                    pass
            continue
        app.register_blueprint(bp)
        if csrf is not None:
            try:
                csrf.exempt(bp)
            except Exception:
                pass
        registered.append(bp)

    return registered


__all__ = ["register_api"]
